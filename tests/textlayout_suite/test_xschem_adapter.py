"""Xschem typed solver adapter: absent-tool honesty, schematic netlist, reference.

The deterministic tests run without xschem installed: they exercise
the missing-tool path, the predeclared RC truth, the generated-netlist
fidelity check and gate logic on the retained real artifacts, and the
adapter's run path behind a fake xschem binary (whose sha256 pin is
monkeypatched to the fake's hash) plus a fake ngspice 47 binary that
writes the retained real raw files (the fakes are Python scripts with
a ``sys.executable`` shebang, so the fake-execution tests skip on
Windows; the probe, parse, gate, and assess tests run everywhere).
The live test runs the adapter against the real pinned xschem 3.4.7
on its ngspice 47 loader; it runs whenever the pinned install is
discoverable and skips (never fails) when it is absent (xschem is an
external tool installed isolated under
``$HOME/.cache/textlayout-xschem``, not in any pyproject extra
or ``uv.lock`` -- so the live test skips in every CI test job,
which installs from the lockfile; the isolated install is verified
in ``docs/progress/evidence/2026-12-04-081657/``).

NOTE: xschem is a schematic editor, not a simulator: it draws the
series-RC schematic and generates the SPICE netlist. This adapter
covers xschem's own capability -- schematic capture and SPICE
netlisting in headless no-X mode -- on the series-RC probe, not a
JJ transient; the JJ RSJ transient is covered by JoSIM (#041),
PSCAN2 (#042) and WRspice (#043). The ngspice engine itself is
#051, the Python programmatic layer over it is #053, the
alternative simulator engine is Xyce (#052), and the Verilog-A
compiler is OpenVAF (#054). See ``docs/integrations/xschem.md``.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import TypedDict

import pytest
from textlayout.integrations import load_targets
from textlayout.integrations.inventory import (
    FOUND,
    MISSING,
    load_probe_specs,
    probe_target,
)
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult

import textlayout.solvers.xschem_adapter as xschem_adapter_module
from textlayout.solvers.xschem_adapter import (
    AC_START_HZ,
    AC_STOP_HZ,
    CAPACITANCE_F,
    COMPONENT_NAME,
    CUTOFF_HZ,
    EXPECTED_AC_POINT_COUNT,
    NGSPICE_BINARY_SHA256,
    NGSPICE_ENV_VAR,
    NGSPICE_VERSION,
    OUTPUT_AC_RAW_FILE,
    OUTPUT_TRAN_RAW_FILE,
    RC_SECONDS,
    RESISTANCE_OHM,
    RESULTS_FILE,
    RUN_RECORD_FILE,
    SCHEMATIC_TEXT,
    TRAN_TARGET_TIMES_US,
    XSCHEM_BINARY_NAME,
    XSCHEM_ENV_VAR,
    XSCHEM_LICENSE,
    XSCHEM_MASTER_TIP_COMMIT,
    XSCHEM_SOURCE,
    XSCHEM_TAG_COMMIT,
    XSCHEM_TARBALL_BYTES,
    XSCHEM_TARBALL_SHA256,
    XSCHEM_VERSION,
    XschemAdapter,
    XschemInput,
    analyse_xschem_run,
    assess_xschem_run,
    default_input,
    discover_ngspice,
    discover_xschem,
    gate_results,
    ngspice_available,
    ngspice_version,
    parse_xschem_netlist,
    xschem_available,
    xschem_runs,
    xschem_version,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-04-081657"
RETAINED_RUN = EVIDENCE_DIR / "xschem_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "xschem_smoke_input.json"
RETAINED_RESULTS = EVIDENCE_DIR / "xschem_probe_results.json"
RETAINED_SCHEMATIC = EVIDENCE_DIR / "rc_lowpass.sch"
RETAINED_NETLIST = EVIDENCE_DIR / "XschemProbe.spice"
RETAINED_AC_RAW = EVIDENCE_DIR / "XschemProbe-ac.raw"
RETAINED_TRAN_RAW = EVIDENCE_DIR / "XschemProbe-tran.raw"

# --- Real numbers from the pinned run (canonical run, xschem 3.4.7 / ngspice 47) ---
REAL_NETLIST_SHA256 = (
    "da2d70840269eec21981415d68a8ccff4222d2f2c1de3efeb914572511927c87"
)
REAL_NETLIST_BYTES = 477
REAL_AC_RAW_SHA256 = (
    "4579bcc44a8939ef26f491fa135cb909898217b19ff920f3ee74b0e9f4bcf618"
)
REAL_AC_RAW_BYTES = 4243
REAL_TRAN_RAW_SHA256 = (
    "e8ae02a213e7452259908d6669a302a85f18e2f26787bb8fe2cfd27765809203"
)
REAL_TRAN_RAW_BYTES = 27215
REAL_RESULTS_SHA256 = (
    "3345806e9eaac85393d5001629ca61cc962c2df411a590b0efac4430ea725f72"
)
REAL_RESULTS_BYTES = 1016
REAL_AC_POINT_COUNT = 41
REAL_TRAN_POINT_COUNT = 529
REAL_AC_WORST_REL_MAG_ERROR = 5.235987824221713e-16
REAL_AC_WORST_PHASE_ERROR_RAD = 2.220446049250313e-16
REAL_AC_NEAREST_FC_FREQ_HZ = 15848.93192461115
REAL_AC_NEAREST_FC_MAG = 0.7085869683561582
REAL_AC_NEAREST_FC_EXACT = 0.7085869683561582
REAL_AC_NEAREST_FC_REL_ERROR = 0.0
REAL_TRAN_WORST_REL_ERROR = 1.7845418765477088e-06
REAL_INPUT_SHA256 = (
    "5ab61384c1479254930b3cd24127305844582b32e80f5417ae652a0524971e3f"
)
REAL_SCHEMATIC_SHA256 = (
    "88309b9b147f9acb6b1acfc2cfb1eae960c0f2635af19b7617a38bb52cb3235b"
)
FAKE_NGSPICE_BANNER = (
    "******\n** ngspice-47 : Circuit level simulation program\n"
)


def _neutralize_xschem_discovery(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Remove every ambient xschem/ngspice discovery surface for hermetic tests.

    xschem is discovered from ``TEXTLAYOUT_XSCHEM``, from ``xschem``
    on ``PATH``, and from the repository ``.tools`` tree plus every
    ``$HOME/.cache/textlayout-*`` directory; ngspice the same way
    via ``TEXTLAYOUT_NGSPICE``. All are neutralized here: the env
    vars are deleted, ``PATH`` points at an empty directory, and
    ``HOME`` points at an empty directory (so no cache root exists);
    ``TEXTLAYOUT_TOOLS_DIR`` is deleted too. The hermetic tests below
    must not depend on an install that happens to be on the machine
    running the suite.
    """

    monkeypatch.delenv(XSCHEM_ENV_VAR, raising=False)
    monkeypatch.delenv(NGSPICE_ENV_VAR, raising=False)
    monkeypatch.delenv("TEXTLAYOUT_TOOLS_DIR", raising=False)
    empty_home = tmp_path / "home"
    empty_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(empty_home))
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty_bin))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``XschemAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="probe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Fake installs (deterministic, no real install) --------------------------


_FAKE_XSCHEM_SCRIPT = '''#!{sys_executable}
"""Fake xschem: -x -v prints the pinned version; a netlist run replays the retained netlist."""
import sys
from pathlib import Path

retained = Path({retained_netlist!r})
out_dir = None
out_name = None
args = sys.argv[1:]
if "-v" in args:
    print("xschem 3.4.7")
    raise SystemExit(0)
for i, arg in enumerate(args):
    if arg == "-o":
        out_dir = Path(args[i + 1])
    elif arg == "-N":
        out_name = args[i + 1]
text = retained.read_text(encoding="utf-8")
if {wrong_value!r}:
    text = text.replace("r1 in out 1k", "r1 in out 2k").replace("R1 in out 1k", "R1 in out 2k")
(out_dir / out_name).write_text(text, encoding="utf-8")
raise SystemExit(0)
'''

_FAKE_NGSPICE_SCRIPT = '''#!{sys_executable}
"""Fake ngspice 47: --version prints the banner; -b replays the retained raw files."""
import shutil
import sys
from pathlib import Path

ac_raw = Path({retained_ac_raw!r})
tran_raw = Path({retained_tran_raw!r})
args = sys.argv[1:]
if "--version" in args:
    print("******")
    print("** ngspice-47 : Circuit level simulation program")
    raise SystemExit(0)
shutil.copyfile(ac_raw, Path.cwd() / {ac_name!r})
shutil.copyfile(tran_raw, Path.cwd() / {tran_name!r})
raise SystemExit(0)
'''


def _install_fake_xschem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, wrong_value: bool = False
) -> Path:
    """Install a fake xschem 3.4.7 into a prefix dir; return the prefix."""

    prefix = tmp_path / "fake-xschem"
    bin_dir = prefix / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    script = _FAKE_XSCHEM_SCRIPT.format(
        sys_executable=sys.executable,
        retained_netlist=str(RETAINED_NETLIST),
        wrong_value=wrong_value,
    )
    fake = bin_dir / XSCHEM_BINARY_NAME
    fake.write_text(script, encoding="utf-8")
    fake.chmod(0o755)
    digest = hashlib.sha256(fake.read_bytes()).hexdigest()
    monkeypatch.setattr(xschem_adapter_module, "XSCHEM_BINARY_SHA256", digest)
    return prefix


def _install_fake_ngspice(tmp_path: Path) -> Path:
    """Install a fake ngspice 47; return the binary path."""

    prefix = tmp_path / "fake-ngspice"
    bin_dir = prefix / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    script = _FAKE_NGSPICE_SCRIPT.format(
        sys_executable=sys.executable,
        retained_ac_raw=str(RETAINED_AC_RAW),
        retained_tran_raw=str(RETAINED_TRAN_RAW),
        ac_name=OUTPUT_AC_RAW_FILE,
        tran_name=OUTPUT_TRAN_RAW_FILE,
    )
    fake = bin_dir / "ngspice"
    fake.write_text(script, encoding="utf-8")
    fake.chmod(0o755)
    return fake


def _install_fakes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, wrong_value: bool = False
) -> None:
    """Install both fakes and point the env vars at them."""

    prefix = _install_fake_xschem(tmp_path, monkeypatch, wrong_value=wrong_value)
    monkeypatch.setenv(XSCHEM_ENV_VAR, str(prefix))
    monkeypatch.setenv(NGSPICE_ENV_VAR, str(_install_fake_ngspice(tmp_path)))


def _prepared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, wrong_value: bool = False
) -> SimulationResult:
    """Prepare the probe with fakes installed; return the prepared result."""

    _neutralize_xschem_discovery(monkeypatch, tmp_path)
    _install_fakes(tmp_path, monkeypatch, wrong_value=wrong_value)
    prepared = XschemAdapter().prepare(
        **_spec_kwargs(), output_dir=tmp_path / "run"
    )
    assert prepared.status == "prepared"
    return prepared


def test_probe_spec_for_xschem_is_an_executable_probe() -> None:
    specs = load_probe_specs()
    spec = specs[55]
    assert spec.kind == "executable"
    assert spec.executables == ("xschem",)
    assert spec.env_var == XSCHEM_ENV_VAR
    assert "055-xschem.json" in (spec.note or "")


def test_probe_reports_missing_with_empty_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xschem_discovery(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 55)
    probe = probe_target(target, load_probe_specs()[55], roots=[])
    assert probe.status == MISSING
    assert probe.path is None
    assert probe.version is None


def test_probe_reports_found_with_fake_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xschem_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_xschem(tmp_path, monkeypatch)
    monkeypatch.setenv(XSCHEM_ENV_VAR, str(prefix / "bin" / "xschem"))
    target = next(t for t in load_targets() if t.id == 55)
    probe = probe_target(target, load_probe_specs()[55], roots=[])
    assert probe.status == FOUND
    assert probe.path == str(prefix / "bin" / "xschem")


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = XschemAdapter()
    assert adapter.name == "xschem"
    for method in (
        "discover",
        "available",
        "prepare",
        "execute",
        "run",
        "parse",
        "verify",
        "to_evidence",
    ):
        assert callable(getattr(adapter, method))


def test_absent_xschem_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xschem_discovery(monkeypatch, tmp_path)
    adapter = XschemAdapter()
    assert adapter.discover() is None
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["quantity_evidence"] is None


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xschem_discovery(monkeypatch, tmp_path)
    out = tmp_path / "run"
    out.mkdir()
    result = XschemAdapter().prepare(**_spec_kwargs(), output_dir=out)
    assert result.status == "failed"
    assert "already exists" in result.reason


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xschem_discovery(monkeypatch, tmp_path)
    prepared = SimulationResult(
        status="prepared",
        solver="xschem",
        readiness_level=2,
        reason="synthetic",
        output_dir=None,
    )
    result = XschemAdapter().execute(prepared)
    assert result.status == "failed"
    assert "no output directory" in result.reason


def test_probe_truth_values() -> None:
    assert RESISTANCE_OHM == 1000.0
    assert CAPACITANCE_F == 10e-9
    assert RC_SECONDS == pytest.approx(10e-6)
    assert CUTOFF_HZ == pytest.approx(15915.494309189533, rel=1e-12)
    assert AC_START_HZ == 100.0
    assert AC_STOP_HZ == 1e6
    assert EXPECTED_AC_POINT_COUNT == 41
    assert TRAN_TARGET_TIMES_US == (10.0, 20.0, 30.0, 40.0, 50.0)
    assert XSCHEM_VERSION == "3.4.7"
    assert XSCHEM_TAG_COMMIT == "92dd8fe5f4d5c1057489710d8a22f18fdc9d7ed0"
    assert XSCHEM_TARBALL_SHA256 == (
        "8f6c7165c38f528b6cbae8f9fae72cde3b765652df90597011a5f7b5e7fdb273"
    )
    assert XSCHEM_TARBALL_BYTES == 14790892
    assert XSCHEM_LICENSE == "GPL-2.0-or-later"
    assert XSCHEM_MASTER_TIP_COMMIT == "d319e03f1ad56d98e1d4d61c42a822f25c6224be"
    assert COMPONENT_NAME == "XschemProbe"
    assert XSCHEM_SOURCE == "https://github.com/StefanSchippers/xschem"
    assert NGSPICE_VERSION == "47"
    assert NGSPICE_BINARY_SHA256 == (
        "df0aa47f493a4118ab36de21ac42d0d526e6b5ac93be524f0101598ed28f158a"
    )


def test_default_input_matches_retained_input() -> None:
    retained = json.loads(RETAINED_INPUT.read_bytes())
    assert retained["xschem_version"] == XSCHEM_VERSION
    assert retained["tarball_sha256"] == XSCHEM_TARBALL_SHA256
    assert retained["schematic"] == SCHEMATIC_TEXT
    assert retained["cutoff_hz"] == pytest.approx(CUTOFF_HZ, rel=1e-12)
    assert XschemInput.model_validate(retained) == default_input()


def test_parse_retained_netlist_matches_truth() -> None:
    check = parse_xschem_netlist(RETAINED_NETLIST.read_text(encoding="utf-8"))
    assert check.all_ok
    assert check.v1_ok and check.r1_ok and check.c1_ok
    assert check.ac_ok and check.tran_ok and check.no_unresolved
    assert any(line.lower().startswith("r1 in out 1k") for line in check.device_lines)
    assert any(line.lower().startswith("c1 out 0 10n") for line in check.device_lines)


def test_parse_retained_raw_files_match_truth() -> None:
    analysis = analyse_xschem_run(
        RETAINED_NETLIST.read_text(encoding="utf-8"),
        RETAINED_AC_RAW.read_bytes(),
        RETAINED_TRAN_RAW.read_bytes(),
    )
    assert analysis.ac_point_count == REAL_AC_POINT_COUNT
    assert analysis.tran_point_count == REAL_TRAN_POINT_COUNT
    assert analysis.ac_worst_rel_mag_error == pytest.approx(
        REAL_AC_WORST_REL_MAG_ERROR, abs=1e-18
    )
    assert analysis.ac_worst_phase_error_rad == pytest.approx(
        REAL_AC_WORST_PHASE_ERROR_RAD, abs=1e-18
    )
    assert analysis.ac_nearest_fc_freq_hz == pytest.approx(
        REAL_AC_NEAREST_FC_FREQ_HZ, rel=1e-12
    )
    assert analysis.ac_nearest_fc_mag == pytest.approx(
        REAL_AC_NEAREST_FC_MAG, rel=1e-12
    )
    assert analysis.ac_nearest_fc_exact == pytest.approx(
        REAL_AC_NEAREST_FC_EXACT, rel=1e-12
    )
    assert analysis.ac_nearest_fc_rel_error == pytest.approx(
        REAL_AC_NEAREST_FC_REL_ERROR, abs=1e-18
    )
    assert analysis.tran_worst_rel_error == pytest.approx(
        REAL_TRAN_WORST_REL_ERROR, abs=1e-12
    )
    assert all(gate_results(analysis).values())


def test_parse_xschem_netlist_rejects_bad_input() -> None:
    with pytest.raises(ValueError, match="empty"):
        parse_xschem_netlist("")
    with pytest.raises(ValueError, match="no .end"):
        parse_xschem_netlist("v1 in 0 dc 0 ac 1\n")
    good = RETAINED_NETLIST.read_text(encoding="utf-8")
    wrong = good.replace("1k", "2k")
    check = parse_xschem_netlist(wrong)
    assert check.r1_ok is False
    assert check.all_ok is False


@pytest.mark.skipif(
    sys.platform == "win32", reason="fake executables are POSIX scripts"
)
def test_discover_accepts_install_prefix_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xschem_discovery(monkeypatch, tmp_path)
    prefix = _install_fake_xschem(tmp_path, monkeypatch)
    monkeypatch.setenv(NGSPICE_ENV_VAR, str(_install_fake_ngspice(tmp_path)))
    assert discover_xschem(str(prefix)) == str(prefix / "bin" / "xschem")
    assert xschem_version(str(prefix)) == XSCHEM_VERSION
    assert xschem_runs(str(prefix)) is True
    assert xschem_available(str(prefix)) is True
    assert discover_ngspice() is not None
    assert ngspice_version() == NGSPICE_VERSION
    assert ngspice_available() is True


@pytest.mark.skipif(
    sys.platform == "win32", reason="fake executables are POSIX scripts"
)
def test_fake_xschem_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prepared = _prepared(tmp_path, monkeypatch)
    adapter = XschemAdapter()
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["netlist_r1_ok"] is True
    assert result.extracted_quantities["ac_point_count"] == REAL_AC_POINT_COUNT
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity_evidence"] is not None
    assessment = adapter.parse(Path(result.output_dir) / RUN_RECORD_FILE)
    assert assessment.all_gates_pass is True
    assert assessment.ac_nearest_fc_mag == pytest.approx(
        REAL_AC_NEAREST_FC_MAG, rel=1e-12
    )


@pytest.mark.skipif(
    sys.platform == "win32", reason="fake executables are POSIX scripts"
)
def test_fake_xschem_wrong_netlist_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prepared = _prepared(tmp_path, monkeypatch, wrong_value=True)
    result = XschemAdapter().execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.extracted_quantities["netlist_r1_ok"] is False
    assert XschemAdapter().verify(result) is False
    assert XschemAdapter().to_evidence(result)["status"] == "SIMULATION_INVALID"


@pytest.mark.skipif(
    sys.platform == "win32", reason="fake executables are POSIX scripts"
)
def test_execute_rejects_stale_results_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prepared = _prepared(tmp_path, monkeypatch)
    out = Path(prepared.output_dir)
    (out / RESULTS_FILE).write_text("stale", encoding="utf-8")
    result = XschemAdapter().execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    fresh = json.loads((out / RESULTS_FILE).read_bytes())
    assert fresh["ac_point_count"] == REAL_AC_POINT_COUNT


@pytest.mark.skipif(
    sys.platform == "win32", reason="fake executables are POSIX scripts"
)
def test_verify_requires_real_evidence_not_just_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prepared = _prepared(tmp_path, monkeypatch)
    adapter = XschemAdapter()
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True
    # Deleting the results JSON after execution un-verifies the run:
    # the shared evidence contract requires existing non-empty output.
    (Path(result.output_dir) / RESULTS_FILE).unlink()
    assert adapter.verify(result) is False


def test_parse_retained_run_record_matches_truth() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    assert record["xschem_version"] == XSCHEM_VERSION
    assert record["ngspice_version"] == NGSPICE_VERSION
    assert record["netlist_bytes"] == REAL_NETLIST_BYTES
    assert record["ac_raw_bytes"] == REAL_AC_RAW_BYTES
    assert record["tran_raw_bytes"] == REAL_TRAN_RAW_BYTES
    assert record["results_bytes"] == REAL_RESULTS_BYTES
    assert record["input_file_hashes"]["xschem_smoke_input.json"] == REAL_INPUT_SHA256
    assert record["input_file_hashes"]["rc_lowpass.sch"] == REAL_SCHEMATIC_SHA256
    assessment = assess_xschem_run(record)
    assert assessment.all_gates_pass is True
    assert assessment.ac_point_count == REAL_AC_POINT_COUNT
    assert assessment.tran_point_count == REAL_TRAN_POINT_COUNT
    assert assessment.ac_worst_rel_mag_error == pytest.approx(
        REAL_AC_WORST_REL_MAG_ERROR, abs=1e-18
    )
    assert assessment.netlist_sha256 == REAL_NETLIST_SHA256
    assert assessment.ac_raw_sha256 == REAL_AC_RAW_SHA256
    assert assessment.tran_raw_sha256 == REAL_TRAN_RAW_SHA256
    assert assessment.results_sha256 == REAL_RESULTS_SHA256
    assert assessment.results_bytes == REAL_RESULTS_BYTES


def test_assess_rejects_tampered_record() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    record["results"]["ac_nearest_fc_mag"] = (
        record["results"]["ac_nearest_fc_mag"] * 1.5
    )
    assessment = assess_xschem_run(record)
    assert assessment.all_gates_pass is False


def test_live_xschem_execute_when_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run the real pinned xschem + ngspice when discoverable; skip otherwise."""

    monkeypatch.delenv(XSCHEM_ENV_VAR, raising=False)
    monkeypatch.delenv(NGSPICE_ENV_VAR, raising=False)
    if not xschem_available():
        pytest.skip("pinned xschem 3.4.7 with ngspice 47 is not installed")
    adapter = XschemAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True
