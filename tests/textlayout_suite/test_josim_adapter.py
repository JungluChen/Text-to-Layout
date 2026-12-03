"""josim typed adapter: absent-tool honesty, single-JJ RSJ execution, reference.

The deterministic tests run without josim-cli installed: they
exercise the missing-binary path, the predeclared RSJ truth, the
CSV parse and gate logic on the retained real trace, and the
adapter's run path behind a fake ``josim-cli`` executable whose
``-v`` banner reports the pinned 3.1.0 and which writes the
retained real CSV bytes (the fake is a POSIX script, so the
fake-execution tests skip on Windows; the probe, parse, gate, and
assess tests run everywhere). The live test runs the adapter
against the real pinned josim-cli 3.1.0; it runs whenever the
pinned binary is discoverable and skips (never fails) when it is
absent or a different version (josim-cli is an external binary
installed isolated under ``$HOME/.cache/textlayout-josim``, not in
any pyproject extra or ``uv.lock`` -- so the live test skips in
every CI test job, which installs from the lockfile; the isolated
install is verified in ``docs/progress/evidence/2026-12-03-161740/``).
"""

from __future__ import annotations

import hashlib
import json
import os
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
from textlayout.solvers.josim_adapter import (
    BIAS_CURRENT_UA,
    COMPONENT_NAME,
    CRITICAL_CURRENT_UA,
    EXPECTED_MEAN_VOLTAGE_V,
    EXPECTED_SAMPLE_COUNT,
    EXPECTED_V_MAX_V,
    EXPECTED_V_MIN_V,
    EXPECTED_WINDOW_SAMPLE_COUNT,
    GATE_MAX_REL_ERROR,
    INPUT_FILE,
    JOSIM_CACHE_DIRNAME,
    JOSIM_ENV_VAR,
    JOSIM_PHI0_WB,
    JOSIM_PIN,
    JOSIM_TARBALL_SHA256,
    JOSIM_VERSION,
    NETLIST_FILE,
    NETLIST_TEXT,
    OUTPUT_CSV_FILE,
    JoSIMAdapter,
    JoSIMInput,
    analyse_trace,
    assess_josim_run,
    default_input,
    discover_josim,
    gate_results,
    josim_available,
    josim_commit,
    josim_version,
    parse_josim_csv,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-03-161740"
RETAINED_RUN = EVIDENCE_DIR / "josim_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "josim_smoke_input.json"
RETAINED_CSV = EVIDENCE_DIR / "JoSIMProbe.csv"
RETAINED_NETLIST = EVIDENCE_DIR / "JoSIMProbe.cir"

REAL_CSV_SHA256 = (
    "1e8bec9296a8dcbc5bbbe7c8f81e48bb34293c018fce64924853cc504ab7a5ea"
)
REAL_CSV_BYTES = 390020
REAL_MEAN_VOLTAGE_V = 0.0008660521319414926
REAL_REL_MEAN_ERROR = 3.0863017340073095e-05
REAL_REL_PULSE_ERROR = 3.912552424053604e-06
REAL_DELTA_PHASE_RAD = 1052.4844
REAL_INTEGRAL_VS = 3.4637755017e-13
REAL_PULSE_AREA_EXPECTED_VS = 3.4637890539562593e-13


def _neutralize_josim_discovery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Remove every ambient josim-cli discovery surface for hermetic tests.

    josim-cli is discovered from ``TEXTLAYOUT_JOSIM``, from
    ``josim-cli`` on ``PATH``, and from the repository ``.tools``
    tree plus every ``$HOME/.cache/textlayout-*`` directory. All
    three are neutralized here: the env var is deleted, ``PATH``
    points at an empty directory, and ``HOME`` points at an empty
    directory (so no cache root exists); ``TEXTLAYOUT_TOOLS_DIR``
    is deleted too. The hermetic tests below must not depend on a
    josim-cli install that happens to be on the machine running
    the suite.
    """

    monkeypatch.delenv(JOSIM_ENV_VAR, raising=False)
    monkeypatch.delenv("TEXTLAYOUT_TOOLS_DIR", raising=False)
    empty_home = tmp_path / "home"
    empty_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(empty_home))
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty_bin))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``JoSIMAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="JoSIMProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Fake josim-cli executable (C4, deterministic, no real binary) --------


FAKE_BANNER = "v3.1.0.098537c compiled on Nov  7 2026 at 07:48:28"


def _install_fake_josim_cli(
    tmp_path: Path, *, wrong_scale: bool = False
) -> Path:
    """Write a fake ``josim-cli`` that reports the pinned 3.1.0.

    The fake answers ``-v`` with the real pinned banner and, for a
    run invocation, writes the retained real CSV bytes to the path
    after ``-o`` (with the junction voltage doubled when
    ``wrong_scale`` is set, so the RSJ gates then fail while the run
    itself succeeds). It is a POSIX script and is only executed on
    non-Windows platforms (see the skip in the fake-execution tests).
    """

    csv_bytes = RETAINED_CSV.read_bytes()
    if wrong_scale:
        lines = csv_bytes.decode("utf-8").splitlines()
        header, *rows = lines
        doubled = [header]
        for row in rows:
            t, v, p = row.split(",")
            doubled.append(f"{t},{float(v) * 2.0:.6e},{p}")
        csv_bytes = ("\n".join(doubled) + "\n").encode("utf-8")
    fake_csv = tmp_path / "fake-josim-output.csv"
    fake_csv.write_bytes(csv_bytes)
    script = tmp_path / "bin" / "josim-cli"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"BANNER = {FAKE_BANNER!r}\n"
        f"CSV = Path({str(fake_csv)!r})\n"
        "if '-v' in sys.argv:\n"
        "    print()\n"
        "    print('JoSIM: Josephson Junction Superconductive SPICE Circuit Simulator')\n"
        "    print('Copyright (C) 2020 by Johannes Delport (jdelport@sun.ac.za)')\n"
        "    print(BANNER)\n"
        "    raise SystemExit(0)\n"
        "out = Path(sys.argv[sys.argv.index('-o') + 1])\n"
        "out.write_bytes(CSV.read_bytes())\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


# --- Probe spec (C2) -------------------------------------------------------


def test_probe_spec_for_josim_is_an_executable_probe() -> None:
    spec = load_probe_specs()[41]
    assert spec.modules == ()
    assert spec.executables == ("josim-cli",)
    assert spec.env_var == "TEXTLAYOUT_JOSIM"
    assert spec.kind == "executable"


def test_probe_reports_missing_with_empty_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_josim_discovery(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 41)
    probe = probe_target(target, load_probe_specs()[41], roots=[])
    assert probe.status == MISSING
    assert probe.kind == "executable"
    assert probe.path is None
    assert probe.version is None
    assert probe.detail == "not located on PATH, .tools, or $HOME/.cache/textlayout-*"


def test_probe_reports_found_with_fake_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_josim_discovery(monkeypatch, tmp_path)
    fake = _install_fake_josim_cli(tmp_path)
    target = next(t for t in load_targets() if t.id == 41)
    probe = probe_target(target, load_probe_specs()[41], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None
    # Path-part check, not a "/"-joined suffix: on Windows the probe
    # path uses backslashes, so endswith("bin/josim-cli") is False
    # there (the #040 class of failure).
    assert Path(probe.path) == fake
    assert Path(probe.path).name == "josim-cli"
    # Executable probes never set a version (the inventory probe
    # records a version only for importable Python modules); the
    # pinned version is read from "josim-cli -v" by the adapter.
    assert probe.version is None


# --- Adapter shape and absent-binary honesty (C1) --------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = JoSIMAdapter()
    assert adapter.name == "josim"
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


def test_absent_josim_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_josim_discovery(monkeypatch, tmp_path)
    assert discover_josim() is None
    assert josim_version() is None
    assert josim_commit() is None
    assert josim_available() is False
    adapter = JoSIMAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "josim"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / INPUT_FILE).is_file()
    assert (tmp_path / "probe-run" / NETLIST_FILE).is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_josim_version"] == JOSIM_VERSION
    assert evidence["josim_pin"] == JOSIM_PIN
    assert evidence["josim_tarball_sha256"] == JOSIM_TARBALL_SHA256


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_josim_discovery(monkeypatch, tmp_path)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = JoSIMAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_josim_discovery(monkeypatch, tmp_path)
    orphan = SimulationResult(
        status="prepared", solver="josim", readiness_level=2, reason="no dir"
    )
    result = JoSIMAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact RSJ truth (C5, no josim-cli needed) ------------------------------


def test_rsj_truth_values() -> None:
    assert BIAS_CURRENT_UA == 200.0
    assert CRITICAL_CURRENT_UA == 100.0
    assert EXPECTED_MEAN_VOLTAGE_V == pytest.approx(
        866.0254037844386e-06, rel=1e-12
    )
    assert EXPECTED_V_MIN_V == pytest.approx(500e-06, rel=1e-12)
    assert EXPECTED_V_MAX_V == pytest.approx(1500e-06, rel=1e-12)
    assert JOSIM_PHI0_WB == 2.067833831170082e-15
    assert JOSIM_VERSION == "3.1.0"
    assert JOSIM_PIN == "098537c1e59f4e6ac68a207ba716155ce6cf8c34"
    assert JOSIM_TARBALL_SHA256 == (
        "ddb1eec2d577defd20c552dbdac2bd194b4d427fc340e69c8e071b5ebbb3a17a"
    )
    assert JOSIM_CACHE_DIRNAME == "textlayout-josim"
    assert COMPONENT_NAME == "JoSIMProbe"


def test_default_input_matches_retained_input() -> None:
    inputs = default_input()
    assert isinstance(inputs, JoSIMInput)
    retained = json.loads(RETAINED_INPUT.read_text(encoding="utf-8"))
    assert inputs.model_dump() == JoSIMInput.model_validate(retained).model_dump()
    assert inputs.netlist == NETLIST_TEXT
    assert inputs.netlist == RETAINED_NETLIST.read_text(encoding="utf-8")
    assert "IBIAS 0 1 DC 200u" in inputs.netlist
    assert ".model jjmod jj(rtype=0, icrit=100u, rn=5, r0=5, cap=0, vg=2.8m)" in inputs.netlist
    assert ".tran 0.05p 500p 0 0.05p DST" in inputs.netlist
    assert ".print V(1) P(B1)" in inputs.netlist


def test_parse_retained_csv_matches_truth() -> None:
    trace = parse_josim_csv(RETAINED_CSV.read_bytes())
    assert trace.sample_count == EXPECTED_SAMPLE_COUNT
    assert trace.times_s[0] == 0.0
    assert trace.times_s[-1] == pytest.approx(499.95e-12, rel=1e-12)
    assert trace.times_s[1] - trace.times_s[0] == pytest.approx(0.05e-12, rel=1e-9)
    analysis = analyse_trace(trace)
    assert analysis.sample_count == EXPECTED_SAMPLE_COUNT
    assert analysis.window_sample_count == EXPECTED_WINDOW_SAMPLE_COUNT
    assert analysis.mean_voltage_v == pytest.approx(REAL_MEAN_VOLTAGE_V, rel=1e-12)
    assert analysis.voltage_integral_vs == pytest.approx(REAL_INTEGRAL_VS, rel=1e-12)
    assert analysis.delta_phase_rad == pytest.approx(REAL_DELTA_PHASE_RAD, rel=1e-9)
    assert analysis.pulse_area_expected_vs == pytest.approx(
        REAL_PULSE_AREA_EXPECTED_VS, rel=1e-12
    )
    assert analysis.v_min_v == 0.0005
    assert analysis.v_max_v == 0.0015
    assert analysis.phase_monotonic is True
    gates = gate_results(analysis)
    assert len(gates) == 7
    assert all(gates.values())


def test_parse_josim_csv_rejects_bad_input() -> None:
    with pytest.raises(ValueError, match="missing columns"):
        parse_josim_csv(b"time,V(1)\n0.0,1e-3\n")
    with pytest.raises(ValueError, match="no data rows"):
        parse_josim_csv(b"time,\"V(1)\",\"P(B1)\"\n")
    with pytest.raises(ValueError, match="non-numeric"):
        parse_josim_csv(b"time,\"V(1)\",\"P(B1)\"\n0.0,abc,0.1\n")
    with pytest.raises(ValueError, match="not strictly increasing"):
        parse_josim_csv(
            b"time,\"V(1)\",\"P(B1)\"\n0.0,1e-3,0.1\n0.0,1e-3,0.2\n"
        )


# --- Fake-binary execution path (C4, deterministic, no real binary) --------


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake josim-cli is a POSIX script and cannot execute on Windows",
)
def test_fake_josim_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_josim_discovery(monkeypatch, tmp_path)
    fake = _install_fake_josim_cli(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    assert discover_josim() == str(fake)
    assert josim_version() == JOSIM_VERSION
    assert josim_commit() == JOSIM_PIN[:7]
    assert josim_available() is True
    adapter = JoSIMAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["sample_count"] == EXPECTED_SAMPLE_COUNT
    assert result.extracted_quantities["window_sample_count"] == (
        EXPECTED_WINDOW_SAMPLE_COUNT
    )
    assert result.extracted_quantities["mean_voltage_v"] == pytest.approx(
        REAL_MEAN_VOLTAGE_V, rel=1e-12
    )
    assert result.extracted_quantities["rel_mean_voltage_error"] == pytest.approx(
        REAL_REL_MEAN_ERROR, rel=1e-9
    )
    assert result.extracted_quantities["rel_pulse_area_error"] == pytest.approx(
        REAL_REL_PULSE_ERROR, rel=1e-9
    )
    assert result.extracted_quantities["v_min_v"] == 0.0005
    assert result.extracted_quantities["v_max_v"] == 0.0015
    assert result.extracted_quantities["csv_sha256"] == REAL_CSV_SHA256
    assert result.extracted_quantities["csv_bytes"] == REAL_CSV_BYTES
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert result.readiness_level == 4
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_josim_version"] == JOSIM_VERSION
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.mean_voltage_v == pytest.approx(REAL_MEAN_VOLTAGE_V, rel=1e-12)
    assert assessment.rel_mean_voltage_error == pytest.approx(
        REAL_REL_MEAN_ERROR, rel=1e-9
    )
    assert assessment.rel_pulse_area_error == pytest.approx(
        REAL_REL_PULSE_ERROR, rel=1e-9
    )
    assert assessment.sample_count == EXPECTED_SAMPLE_COUNT
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    # A second run in the same process works: the adapter builds fresh
    # objects per run.
    prepared2 = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run-2")
    result2 = adapter.execute(prepared2)
    assert result2.status == "executed"
    assert result2.extracted_quantities["all_gates_pass"] is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake josim-cli is a POSIX script and cannot execute on Windows",
)
def test_fake_josim_wrong_scale_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_josim_discovery(monkeypatch, tmp_path)
    fake = _install_fake_josim_cli(tmp_path, wrong_scale=True)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = JoSIMAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    # The doubled CSV is re-formatted to 6 significant figures, so the
    # doubled mean agrees with 2x the real mean only to ~1e-6 relative.
    assert result.extracted_quantities["mean_voltage_v"] == pytest.approx(
        REAL_MEAN_VOLTAGE_V * 2.0, rel=1e-6
    )
    assert result.readiness_level == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -----------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = JoSIMAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.josim_version == "3.1.0"
    assert assessment.josim_pin == JOSIM_PIN
    assert assessment.sample_count == EXPECTED_SAMPLE_COUNT
    assert assessment.window_sample_count == EXPECTED_WINDOW_SAMPLE_COUNT
    assert assessment.mean_voltage_v == pytest.approx(REAL_MEAN_VOLTAGE_V, rel=1e-12)
    assert assessment.expected_mean_voltage_v == pytest.approx(
        EXPECTED_MEAN_VOLTAGE_V, rel=1e-12
    )
    assert assessment.rel_mean_voltage_error == pytest.approx(
        REAL_REL_MEAN_ERROR, rel=1e-9
    )
    assert assessment.rel_pulse_area_error == pytest.approx(
        REAL_REL_PULSE_ERROR, rel=1e-9
    )
    assert assessment.v_min_v == 0.0005
    assert assessment.v_max_v == 0.0015
    assert assessment.csv_sha256 == REAL_CSV_SHA256
    assert assessment.csv_bytes == REAL_CSV_BYTES
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_csv_matches_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert record["csv_sha256"] == REAL_CSV_SHA256
    assert record["csv_bytes"] == len(RETAINED_CSV.read_bytes())
    assert record["csv_bytes"] == REAL_CSV_BYTES
    assert record["output_csv_file"] == OUTPUT_CSV_FILE
    assert record["netlist_file"] == NETLIST_FILE
    assert record["josim_version"] == "3.1.0"
    assert record["josim_pin"] == JOSIM_PIN
    assert record["josim_tarball_sha256"] == JOSIM_TARBALL_SHA256
    assert record["netlist_sha256"] == hashlib.sha256(
        RETAINED_NETLIST.read_bytes()
    ).hexdigest()
    assert record["input_file_hashes"][NETLIST_FILE] == record["netlist_sha256"]
    header = RETAINED_CSV.read_bytes().split(b"\n", 1)[0]
    assert header == b'time,"V(1)","P(B1)"'
    trace = parse_josim_csv(RETAINED_CSV.read_bytes())
    analysis = analyse_trace(trace)
    assert analysis.mean_voltage_v == record["results"]["mean_voltage_v"]
    assert analysis.voltage_integral_vs == record["results"]["voltage_integral_vs"]
    assert analysis.delta_phase_rad == record["delta_phase_rad"]
    assert analysis.v_min_v == record["results"]["v_min_v"]
    assert analysis.v_max_v == record["results"]["v_max_v"]


def test_assess_rejects_tampered_mean_voltage() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["mean_voltage_v"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_josim_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_rel_error() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["rel_mean_voltage_error"] = 0.0
    record["results"]["mean_voltage_v"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_josim_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["all_gates_pass"] = False
    assessment = assess_josim_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_entry() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["mean_voltage_within_1pct"] = False
    assessment = assess_josim_run(record)
    assert assessment.all_gates_pass is False


def test_parse_rejects_structurally_invalid_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    del record["results"]
    with pytest.raises(ValueError, match="missing or invalid"):
        assess_josim_run(record)


# --- Live test (real josim-cli; runs when the pinned binary is present) -----


def test_live_josim_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned josim-cli 3.1.0.

    josim-cli is an external binary installed isolated under
    ``$HOME/.cache/textlayout-josim``, not in any pyproject extra
    or ``uv.lock``, so this executes only where the pinned binary
    is discoverable. It skips (never fails) on a machine whose
    josim-cli is absent or a different version -- including every
    CI test job, which installs from the lockfile; the isolated
    install is verified in
    ``docs/progress/evidence/2026-12-03-161740/``.
    """

    if not josim_available():
        pytest.skip("pinned josim-cli 3.1.0 not discoverable")
    adapter = JoSIMAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["mean_voltage_v"] == pytest.approx(
        EXPECTED_MEAN_VOLTAGE_V, rel=GATE_MAX_REL_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "live-run")
    assert assessment.all_gates_pass is True
