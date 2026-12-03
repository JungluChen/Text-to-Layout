"""Xyce typed solver adapter: absent-tool honesty, RC AC + step execution, reference.

The deterministic tests run without Xyce installed: they exercise
the missing-binary path, the predeclared RC truth, the ``.prn``
parse and gate logic on the retained real traces, and the adapter's
run path behind a fake ``Xyce`` launcher whose version probe
reports the pinned 7.10.0 and which writes the retained real prn
bytes (the fake is a POSIX script, so the fake-execution tests skip
on Windows; the probe, parse, gate, and assess tests run
everywhere). The live test runs the adapter against the real
pinned Xyce 7.10.0; it runs whenever the pinned binary is
discoverable and skips (never fails) when it is absent or a
different version (Xyce is an external tool installed isolated
under ``$HOME/.cache/textlayout-xyce``, not in any pyproject extra
or ``uv.lock`` -- so the live test skips in every CI test job,
which installs from the lockfile; the isolated install is verified
in ``docs/progress/evidence/2026-12-03-<stamp>/``).

NOTE: Xyce has no native Josephson-junction device model, so this
adapter covers the general-purpose SPICE engine with a series-RC
low-pass probe (AC sweep + step response), not a JJ transient; the
JJ RSJ transient is covered by JoSIM (#041), PSCAN2 (#042) and
WRspice (#043). See ``docs/integrations/xyce.md``.
"""

from __future__ import annotations

import hashlib
import json
import math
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
from textlayout.simulation.models import SimulationResult, target_comparison

from textlayout.solvers.xyce_adapter import (
    AC_POINTS_PER_DECADE,
    AC_START_HZ,
    AC_STOP_HZ,
    CAPACITANCE_F,
    COMPONENT_NAME,
    CUTOFF_HZ,
    EXPECTED_AC_POINT_COUNT,
    GATE_AC_MAX_REL_ERROR,
    GATE_TRAN_MAX_REL_ERROR,
    INPUT_FILE,
    NETLIST_AC_FILE,
    NETLIST_AC_TEXT,
    NETLIST_TRAN_FILE,
    NETLIST_TRAN_TEXT,
    OUTPUT_AC_PRN_FILE,
    OUTPUT_TRAN_PRN_FILE,
    RC_SECONDS,
    RESISTANCE_OHM,
    RUN_RECORD_FILE,
    TRAN_STEP_US,
    TRAN_STOP_US,
    TRAN_TARGET_TIMES_US,
    XYCE_CACHE_DIRNAME,
    XYCE_ENV_VAR,
    XYCE_LICENSE,
    XYCE_TAG_COMMIT,
    XYCE_TARBALL_BYTES,
    XYCE_TARBALL_SHA256,
    XYCE_VERSION,
    XyceAdapter,
    XyceInput,
    ac_magnitude_exact,
    ac_phase_exact_rad,
    analyse_ac,
    analyse_traces,
    analyse_tran,
    assess_xyce_run,
    default_input,
    discover_xyce,
    gate_results,
    parse_xyce_prn_ac,
    parse_xyce_prn_tran,
    tran_step_exact,
    xyce_available,
    xyce_version,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-04-051400"
RETAINED_RUN = EVIDENCE_DIR / "xyce_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "xyce_smoke_input.json"
RETAINED_AC_PRN = EVIDENCE_DIR / "XyceProbe-ac.cir.FD.prn"
RETAINED_TRAN_PRN = EVIDENCE_DIR / "XyceProbe-tran.cir.prn"
RETAINED_NETLIST_AC = EVIDENCE_DIR / "XyceProbe-ac.cir"
RETAINED_NETLIST_TRAN = EVIDENCE_DIR / "XyceProbe-tran.cir"

# --- Real numbers from the pinned run (canonical run, 7.10.0 serial) -------
REAL_AC_PRN_SHA256 = "875549c99924b1c92d8b591f34450c02fa8a5e25b91ccf9f76faba5bec2de20b"
REAL_AC_PRN_BYTES = 2547
REAL_TRAN_PRN_SHA256 = (
    "89ee9bf2a89f7af93eeffe889069964b82c0a0acdc29b811294a2fbad9152c56"
)
REAL_TRAN_PRN_BYTES = 22287
REAL_TRAN_POINT_COUNT = 529
REAL_AC_NETLIST_SHA256 = (
    "3ce6ae00f8aecbc25e3ac6ec0d32d598fe26bfc3278101d51ac04c7c019334ce"
)
REAL_TRAN_NETLIST_SHA256 = (
    "6059520330af2fff8747823fdb1c7349ae9b0ff984a6e65d46043fb15770f641"
)
REAL_AC_WORST_REL_MAG_ERROR = 3.4891340303485084e-09
REAL_AC_WORST_PHASE_ERROR_RAD = 1.4800561887184926e-09
REAL_NEAREST_FC_FREQ_HZ = 15848.9319
REAL_NEAREST_FC_MAG = 0.7085869686255901
REAL_NEAREST_FC_REL_ERROR = 3.9293702679691176e-10
REAL_TRAN_WORST_REL_ERROR = 1.7856251270730438e-06
REAL_TRAN_VALUES_V = (
    0.6321194300982045,
    0.8646654289964919,
    0.95021360845245,
    0.981684762532346,
    0.993262333,
)
REAL_TRAN_EXACT_V = (
    0.6321205588285577,
    0.8646647167633872,
    0.950212931632136,
    0.9816843611112658,
    0.9932620530009145,
)


def _neutralize_xyce_discovery(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Remove every ambient Xyce discovery surface for hermetic tests.

    Xyce is discovered from ``TEXTLAYOUT_XYCE``, from ``Xyce`` on
    ``PATH``, and from the repository ``.tools`` tree plus every
    ``$HOME/.cache/textlayout-*`` directory. All three are neutralized
    here: the env var is deleted, ``PATH`` points at an empty
    directory, and ``HOME`` points at an empty directory (so no cache
    root exists); ``TEXTLAYOUT_TOOLS_DIR`` is deleted too. The
    hermetic tests below must not depend on an Xyce install that
    happens to be on the machine running the suite.
    """

    monkeypatch.delenv(XYCE_ENV_VAR, raising=False)
    monkeypatch.delenv("TEXTLAYOUT_TOOLS_DIR", raising=False)
    empty_home = tmp_path / "home"
    empty_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(empty_home))
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty_bin))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``XyceAdapter.prepare``.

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


# --- Fake Xyce launcher (C4, deterministic, no real binary) -----------------


def _double_value_lines(prn_bytes: bytes, *, columns: int) -> bytes:
    """Double every solver value in a retained Xyce prn file.

    Data rows are whitespace-separated ``index <x> <values...>``;
    the index (column 0) and the sweep coordinate (column 1) are kept,
    the remaining value columns are doubled. Doubling the values
    makes the AC magnitudes and the step response wrong by ~2x, so
    the gates fail while the run itself succeeds.
    """

    lines = prn_bytes.decode("utf-8").splitlines()
    out: list[str] = []
    for line in lines:
        tokens = line.split()
        if len(tokens) == columns and tokens[0].isdigit():
            doubled = [tokens[0], tokens[1]] + [
                f"{float(token) * 2.0:.15e}" for token in tokens[2:]
            ]
            out.append(" ".join(doubled))
        else:
            out.append(line)
    return ("\n".join(out) + "\n").encode("utf-8")


def _install_fake_xyce(tmp_path: Path, *, wrong_scale: bool = False) -> Path:
    """Write a fake ``Xyce`` launcher that reports the pinned 7.10.0.

    The fake answers the version probe (a trivial DC netlist) with
    the real banner and, for a driver invocation on a probe netlist,
    writes the retained real prn bytes for that analysis --
    ``XyceProbe-ac.cir.FD.prn`` for the AC netlist,
    ``XyceProbe-tran.cir.prn`` for the transient netlist -- in its
    working directory (with every solver value doubled when
    ``wrong_scale`` is set, so the RC gates then fail while the run
    itself succeeds). It is a POSIX script and is only executed on
    non-Windows platforms (see the skip in the fake-execution tests).
    """

    ac_bytes = RETAINED_AC_PRN.read_bytes()
    tran_bytes = RETAINED_TRAN_PRN.read_bytes()
    if wrong_scale:
        ac_bytes = _double_value_lines(ac_bytes, columns=4)
        tran_bytes = _double_value_lines(tran_bytes, columns=3)
    fake_ac = tmp_path / "fake-xyce-output-ac.prn"
    fake_ac.write_bytes(ac_bytes)
    fake_tran = tmp_path / "fake-xyce-output-tran.prn"
    fake_tran.write_bytes(tran_bytes)
    script = tmp_path / "bin" / "Xyce"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"AC = Path({str(fake_ac)!r})\n"
        f"TRAN = Path({str(fake_tran)!r})\n"
        "BANNER = '***** This is version Xyce Release 7.10.0-opensource'\n"
        "args = sys.argv[1:]\n"
        "if args and 'version-probe' in args[0]:\n"
        "    print(BANNER)\n"
        "    raise SystemExit(0)\n"
        "print(BANNER)\n"
        "if args and '-ac.cir' in args[0]:\n"
        "    Path('XyceProbe-ac.cir.FD.prn').write_bytes(AC.read_bytes())\n"
        "elif args and '-tran.cir' in args[0]:\n"
        "    Path('XyceProbe-tran.cir.prn').write_bytes(TRAN.read_bytes())\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def _install_fake_xyce_no_write(tmp_path: Path) -> Path:
    """Write a fake ``Xyce`` that reports 7.10.0 but writes no prn file.

    Used to prove a re-run never re-promotes a previous run's output:
    it exits 0 on a driver invocation without writing anything.
    """

    script = tmp_path / "bin-nowrite" / "Xyce"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "BANNER = '***** This is version Xyce Release 7.10.0-opensource'\n"
        "print(BANNER)\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


# --- Probe spec (C2) -------------------------------------------------------


def test_probe_spec_for_xyce_is_an_executable_probe() -> None:
    spec = load_probe_specs()[52]
    assert spec.modules == ()
    assert spec.executables == ("Xyce", "Xyce.exe")
    assert spec.env_var == "TEXTLAYOUT_XYCE"
    assert spec.kind == "executable"


def test_probe_reports_missing_with_empty_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xyce_discovery(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 52)
    probe = probe_target(target, load_probe_specs()[52], roots=[])
    assert probe.status == MISSING
    assert probe.kind == "executable"
    assert probe.path is None
    assert probe.version is None
    assert probe.detail == "not located on PATH, .tools, or $HOME/.cache/textlayout-*"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake Xyce is a POSIX script and cannot execute on Windows",
)
def test_discover_accepts_install_prefix_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xyce_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xyce(tmp_path)
    prefix = tmp_path / "prefix"
    target_dir = prefix / "bin"
    target_dir.mkdir(parents=True)
    (target_dir / "Xyce").write_bytes(fake.read_bytes())
    (target_dir / "Xyce").chmod(0o755)
    monkeypatch.setenv(XYCE_ENV_VAR, str(prefix))
    assert discover_xyce() == str(target_dir / "Xyce")
    assert xyce_version() == XYCE_VERSION
    assert xyce_available() is True


def test_probe_reports_found_with_fake_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xyce_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xyce(tmp_path)
    target = next(t for t in load_targets() if t.id == 52)
    probe = probe_target(target, load_probe_specs()[52], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None
    # Path-part check, not a "/"-joined suffix: on Windows the probe
    # path uses backslashes, so endswith("bin/Xyce") is False
    # there (the #040 class of failure).
    assert Path(probe.path) == fake
    assert Path(probe.path).name == "Xyce"
    # Executable probes never set a version (the inventory probe
    # records a version only for importable Python modules); the
    # pinned version is read from the launcher's banner probe
    # by the adapter.
    assert probe.version is None


# --- Adapter shape and absent-binary honesty (C1) --------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = XyceAdapter()
    assert adapter.name == "xyce"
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


def test_absent_xyce_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xyce_discovery(monkeypatch, tmp_path)
    assert discover_xyce() is None
    assert xyce_version() is None
    assert xyce_available() is False
    adapter = XyceAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "xyce"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / INPUT_FILE).is_file()
    assert (tmp_path / "probe-run" / NETLIST_AC_FILE).is_file()
    assert (tmp_path / "probe-run" / NETLIST_TRAN_FILE).is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_xyce_version"] == XYCE_VERSION
    assert evidence["xyce_tarball_sha256"] == XYCE_TARBALL_SHA256
    # Xyce's source pin is the release-tag codeload tarball sha256
    # (plus the tag commit in the run record): upstream releases are
    # distributed as tarballs, so the tarball sha256 is the source pin.
    assert evidence["source_pin"] == XYCE_TARBALL_SHA256


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xyce_discovery(monkeypatch, tmp_path)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = XyceAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xyce_discovery(monkeypatch, tmp_path)
    orphan = SimulationResult(
        status="prepared", solver="xyce", readiness_level=2, reason="no dir"
    )
    result = XyceAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact RC truth (C5, no Xyce needed) -----------------------------------


def test_rc_truth_values() -> None:
    assert RESISTANCE_OHM == 1000.0
    assert CAPACITANCE_F == pytest.approx(10e-9, rel=0)
    assert RC_SECONDS == pytest.approx(10e-6, rel=0)
    assert CUTOFF_HZ == pytest.approx(15915.494309189533, rel=1e-12)
    assert AC_POINTS_PER_DECADE == 10
    assert AC_START_HZ == 100.0
    assert AC_STOP_HZ == 1e6
    assert EXPECTED_AC_POINT_COUNT == 41
    assert TRAN_STEP_US == 0.1
    assert TRAN_STOP_US == 50.0
    assert TRAN_TARGET_TIMES_US == (10.0, 20.0, 30.0, 40.0, 50.0)
    assert ac_magnitude_exact(CUTOFF_HZ) == pytest.approx(
        1.0 / math.sqrt(2.0), rel=1e-12
    )
    assert ac_phase_exact_rad(CUTOFF_HZ) == pytest.approx(-math.pi / 4, rel=1e-12)
    assert tran_step_exact(10e-6) == pytest.approx(1.0 - math.exp(-1.0), rel=1e-12)
    assert tran_step_exact(50e-6) == pytest.approx(1.0 - math.exp(-5.0), rel=1e-12)
    assert XYCE_VERSION == "7.10.0"
    assert XYCE_TARBALL_SHA256 == (
        "b5a883196f0a2b3972fd13c541fecf04735bfabc7d124d7c7e17de707204f4e2"
    )
    assert XYCE_TAG_COMMIT == "f18ab3816fcab005f510d429898f1067d0420d36"
    assert XYCE_TARBALL_BYTES == 26494374
    assert XYCE_LICENSE == "GPL-3.0-or-later"
    assert XYCE_CACHE_DIRNAME == "textlayout-xyce"
    assert COMPONENT_NAME == "XyceProbe"


def test_default_input_matches_retained_input() -> None:
    inputs = default_input()
    assert isinstance(inputs, XyceInput)
    retained = json.loads(RETAINED_INPUT.read_text(encoding="utf-8"))
    assert inputs.model_dump() == XyceInput.model_validate(retained).model_dump()
    assert inputs.netlist_ac == NETLIST_AC_TEXT
    assert inputs.netlist_ac == RETAINED_NETLIST_AC.read_text(encoding="utf-8")
    assert inputs.netlist_tran == NETLIST_TRAN_TEXT
    assert inputs.netlist_tran == RETAINED_NETLIST_TRAN.read_text(encoding="utf-8")
    assert "vin in 0 dc 0 ac 1" in inputs.netlist_ac
    assert "vin in 0 dc 0 pulse(0 1 0 1p 1p 1 2)" in inputs.netlist_tran
    assert "r1 in out 1k" in inputs.netlist_ac
    assert "r1 in out 1k" in inputs.netlist_tran
    assert "c1 out 0 10n" in inputs.netlist_ac
    assert "c1 out 0 10n" in inputs.netlist_tran
    assert ".ac dec 10 100 1e6" in inputs.netlist_ac
    assert ".tran 0.1u 50u 0 0.1u" in inputs.netlist_tran
    assert ".print ac v(out)" in inputs.netlist_ac
    assert ".print tran v(out)" in inputs.netlist_tran


def test_parse_retained_prns_match_truth() -> None:
    ac_trace = parse_xyce_prn_ac(RETAINED_AC_PRN.read_bytes())
    assert ac_trace.sample_count == EXPECTED_AC_POINT_COUNT
    assert ac_trace.freqs_hz[0] == pytest.approx(100.0, rel=1e-9)
    assert ac_trace.freqs_hz[-1] == pytest.approx(1e6, rel=1e-9)
    ac = analyse_ac(ac_trace)
    assert ac.sample_count == EXPECTED_AC_POINT_COUNT
    assert ac.worst_rel_mag_error == pytest.approx(
        REAL_AC_WORST_REL_MAG_ERROR, rel=1e-9
    )
    assert ac.worst_phase_error_rad == pytest.approx(
        REAL_AC_WORST_PHASE_ERROR_RAD, rel=1e-9
    )
    assert ac.nearest_fc_freq_hz == pytest.approx(REAL_NEAREST_FC_FREQ_HZ, rel=1e-12)
    assert ac.nearest_fc_mag == pytest.approx(REAL_NEAREST_FC_MAG, rel=1e-12)
    assert ac.nearest_fc_rel_error == pytest.approx(
        REAL_NEAREST_FC_REL_ERROR, abs=1e-15
    )
    assert ac.mag_monotonic_decreasing is True
    tran_trace = parse_xyce_prn_tran(RETAINED_TRAN_PRN.read_bytes())
    assert tran_trace.sample_count == REAL_TRAN_POINT_COUNT
    assert tran_trace.times_s[0] == 0.0
    assert tran_trace.times_s[-1] == pytest.approx(50e-6, rel=1e-9)
    tran = analyse_tran(tran_trace)
    assert tran.sample_count == REAL_TRAN_POINT_COUNT
    assert tran.t_start_s == 0.0
    assert tran.t_end_s == pytest.approx(50e-6, rel=1e-9)
    assert tran.worst_rel_error == pytest.approx(REAL_TRAN_WORST_REL_ERROR, rel=1e-9)
    for got, want in zip(tran.target_values_v, REAL_TRAN_VALUES_V):
        assert got == pytest.approx(want, rel=1e-12)
    for got, want in zip(tran.target_exact_v, REAL_TRAN_EXACT_V):
        assert got == pytest.approx(want, rel=1e-12)
    analysis = analyse_traces(ac_trace, tran_trace)
    gates = gate_results(analysis)
    assert len(gates) == 7
    assert all(gates.values())


def test_parse_xyce_prn_rejects_bad_input() -> None:
    good_ac = RETAINED_AC_PRN.read_bytes()
    good_tran = RETAINED_TRAN_PRN.read_bytes()

    with pytest.raises(ValueError, match="no data points"):
        parse_xyce_prn_ac(b"Index FREQ Re(V(OUT)) Im(V(OUT))\n")
    with pytest.raises(ValueError, match="no data points"):
        parse_xyce_prn_tran(b"Index TIME V(OUT)\n")
    with pytest.raises(ValueError, match="unexpected header"):
        parse_xyce_prn_ac(good_ac.replace(b"V(OUT)", b"V(IN)", 1))
    with pytest.raises(ValueError, match="unexpected header"):
        parse_xyce_prn_tran(good_tran.replace(b"V(OUT)", b"V(IN)", 1))
    with pytest.raises(ValueError, match="non-numeric"):
        lines = good_tran.decode("utf-8").splitlines()
        data_at = next(
            i for i, ln in enumerate(lines) if ln.split() and ln.split()[0].isdigit()
        )
        tokens = lines[data_at].split()
        tokens[2] = "not-a-number"
        lines[data_at] = " ".join(tokens)
        parse_xyce_prn_tran(("\n".join(lines) + "\n").encode("utf-8"))
    with pytest.raises(ValueError, match="not strictly increasing"):
        lines = good_tran.decode("utf-8").splitlines()
        data_idx = [
            i for i, ln in enumerate(lines) if ln.split() and ln.split()[0].isdigit()
        ]
        first_time = lines[data_idx[0]].split()[1]
        tokens = lines[data_idx[1]].split()
        tokens[1] = first_time
        lines[data_idx[1]] = " ".join(tokens)
        parse_xyce_prn_tran(("\n".join(lines) + "\n").encode("utf-8"))


# --- Fake-binary execution path (C4, deterministic, no real binary) --------


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake Xyce is a POSIX script and cannot execute on Windows",
)
def test_fake_xyce_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xyce_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xyce(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    assert discover_xyce() == str(fake)
    assert xyce_version() == XYCE_VERSION
    assert xyce_available() is True
    adapter = XyceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["ac_point_count"] == EXPECTED_AC_POINT_COUNT
    assert result.extracted_quantities["tran_point_count"] == REAL_TRAN_POINT_COUNT
    assert result.extracted_quantities["ac_worst_rel_mag_error"] == pytest.approx(
        REAL_AC_WORST_REL_MAG_ERROR, rel=1e-9
    )
    assert result.extracted_quantities["ac_worst_phase_error_rad"] == pytest.approx(
        REAL_AC_WORST_PHASE_ERROR_RAD, rel=1e-9
    )
    assert result.extracted_quantities["ac_nearest_fc_mag"] == pytest.approx(
        REAL_NEAREST_FC_MAG, rel=1e-12
    )
    assert result.extracted_quantities["ac_nearest_fc_rel_error"] == pytest.approx(
        REAL_NEAREST_FC_REL_ERROR, abs=1e-15
    )
    assert result.extracted_quantities["tran_worst_rel_error"] == pytest.approx(
        REAL_TRAN_WORST_REL_ERROR, rel=1e-9
    )
    for got, want in zip(
        result.extracted_quantities["tran_target_values_v"], REAL_TRAN_VALUES_V
    ):
        assert got == pytest.approx(want, rel=1e-12)
    assert result.extracted_quantities["ac_prn_sha256"] == REAL_AC_PRN_SHA256
    assert result.extracted_quantities["ac_prn_bytes"] == REAL_AC_PRN_BYTES
    assert result.extracted_quantities["tran_prn_sha256"] == REAL_TRAN_PRN_SHA256
    assert result.extracted_quantities["tran_prn_bytes"] == REAL_TRAN_PRN_BYTES
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert result.readiness_level == 4
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_xyce_version"] == XYCE_VERSION
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.ac_nearest_fc_mag == pytest.approx(REAL_NEAREST_FC_MAG, rel=1e-12)
    assert assessment.ac_nearest_fc_rel_error == pytest.approx(
        REAL_NEAREST_FC_REL_ERROR, abs=1e-15
    )
    assert assessment.tran_worst_rel_error == pytest.approx(
        REAL_TRAN_WORST_REL_ERROR, rel=1e-9
    )
    assert assessment.ac_point_count == EXPECTED_AC_POINT_COUNT
    assert assessment.tran_point_count == REAL_TRAN_POINT_COUNT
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
    reason="the fake Xyce is a POSIX script and cannot execute on Windows",
)
def test_fake_xyce_wrong_scale_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_xyce_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xyce(tmp_path, wrong_scale=True)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = XyceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    # The doubled trace is re-serialised as ASCII, so the doubled
    # nearest-fc magnitude agrees with 2x the real magnitude to
    # float-text precision.
    assert result.extracted_quantities["ac_nearest_fc_mag"] == pytest.approx(
        REAL_NEAREST_FC_MAG * 2.0, rel=1e-9
    )
    assert result.extracted_quantities["tran_target_values_v"][0] == pytest.approx(
        REAL_TRAN_VALUES_V[0] * 2.0, rel=1e-9
    )
    assert result.readiness_level == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Evidence honesty regressions ------------------------------------------


def test_verify_requires_real_evidence_not_just_flag() -> None:
    """A hand-built executed result is never PHYSICS_VERIFIED.

    The mutable ``all_gates_pass`` flag alone, even with an
    in-tolerance target comparison, must not mint a verified claim:
    verification also requires a finite extracted magnitude and an
    existing non-empty solver output on disk.
    """

    adapter = XyceAdapter()
    comparison = target_comparison(
        REAL_NEAREST_FC_MAG, REAL_NEAREST_FC_MAG, 1e-4, "|H(f)| at fc"
    )
    assert comparison is not None and comparison["within_tolerance"] is True
    flag_only = SimulationResult(
        status="executed",
        solver="xyce",
        readiness_level=4,
        reason="hand-built",
        extracted_quantities={"all_gates_pass": True},
        target_comparison=comparison,
    )
    assert adapter.verify(flag_only) is False
    assert adapter.to_evidence(flag_only)["status"] == "SIMULATION_INVALID"
    with_value_but_no_output = SimulationResult(
        status="executed",
        solver="xyce",
        readiness_level=4,
        reason="hand-built",
        extracted_quantities={
            "all_gates_pass": True,
            "ac_nearest_fc_mag": REAL_NEAREST_FC_MAG,
            "ac_nearest_fc_exact": REAL_NEAREST_FC_MAG,
        },
        target_comparison=comparison,
    )
    assert adapter.verify(with_value_but_no_output) is False
    assert (
        adapter.to_evidence(with_value_but_no_output)["status"] == "SIMULATION_INVALID"
    )


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake Xyce is a POSIX script and cannot execute on Windows",
)
def test_execute_rejects_stale_prn_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A re-run never re-promotes the previous run's traces.

    After a successful run, a second launch that exits 0 without
    writing prn files must fail: the stale prn files and run record
    are removed before launching.
    """

    _neutralize_xyce_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xyce(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = XyceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    first = adapter.execute(prepared)
    assert first.status == "executed"
    assert (tmp_path / "probe-run" / OUTPUT_AC_PRN_FILE).is_file()
    assert (tmp_path / "probe-run" / OUTPUT_TRAN_PRN_FILE).is_file()
    assert (tmp_path / "probe-run" / RUN_RECORD_FILE).is_file()
    no_write = _install_fake_xyce_no_write(tmp_path)
    monkeypatch.setenv("PATH", str(no_write.parent) + os.pathsep + os.environ["PATH"])
    second = adapter.execute(prepared)
    assert second.status == "failed"
    assert "missing or invalid" in second.reason
    assert not (tmp_path / "probe-run" / RUN_RECORD_FILE).is_file()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake Xyce is a POSIX script and cannot execute on Windows",
)
def test_execute_with_relative_output_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative output directory still executes.

    The netlist path recorded by prepare() is relative to the
    caller's working directory; execute() resolves it before
    launching the child with cwd set to the output directory.
    """

    _neutralize_xyce_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xyce(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    monkeypatch.chdir(tmp_path)
    adapter = XyceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir="probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake Xyce is a POSIX script and cannot execute on Windows",
)
def test_execute_with_bare_executable_name_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bare PATH name is resolved before hashing.

    ``execute(prepared, executable="Xyce")`` used to keep the bare
    name, which made the binary-hash step raise FileNotFoundError.
    """

    _neutralize_xyce_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xyce(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = XyceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="Xyce")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake Xyce is a POSIX script and cannot execute on Windows",
)
def test_execute_with_install_prefix_directory_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An install-prefix directory is resolved to its binary."""

    _neutralize_xyce_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xyce(tmp_path)
    prefix = tmp_path / "prefix"
    target_dir = prefix / "bin"
    target_dir.mkdir(parents=True)
    (target_dir / "Xyce").write_bytes(fake.read_bytes())
    (target_dir / "Xyce").chmod(0o755)
    adapter = XyceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable=str(prefix))
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake Xyce is a POSIX script and cannot execute on Windows",
)
def test_verify_unverifies_when_prn_output_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleting the AC prn output after execution un-verifies the run."""

    _neutralize_xyce_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xyce(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = XyceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True
    (tmp_path / "probe-run" / OUTPUT_AC_PRN_FILE).unlink()
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake Xyce is a POSIX script and cannot execute on Windows",
)
def test_execute_with_relative_executable_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative executable path is resolved before launching.

    Discovery and the version probe succeed from the caller's
    directory, but the subprocess runs with cwd set to the output
    directory, so a relative ``bin/Xyce`` must be made absolute
    before probing, launching, and hashing.
    """

    _neutralize_xyce_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xyce(tmp_path)
    monkeypatch.chdir(tmp_path)
    adapter = XyceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="bin/Xyce")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True
    record = json.loads(
        (tmp_path / "probe-run" / RUN_RECORD_FILE).read_text(encoding="utf-8")
    )
    assert Path(record["xyce_binary"]).resolve() == fake.resolve()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake Xyce is a POSIX script and cannot execute on Windows",
)
def test_verify_rejects_tampered_magnitude(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tampered extracted value must not stay PHYSICS_VERIFIED.

    The target comparison is a stale record of the run, so the error
    is recomputed from the extracted magnitude itself: doubling
    the magnitude must un-verify the run even though the recorded
    comparison still claims to be within tolerance.
    """

    _neutralize_xyce_discovery(monkeypatch, tmp_path)
    fake = _install_fake_xyce(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = XyceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert adapter.verify(result) is True
    result.extracted_quantities["ac_nearest_fc_mag"] *= 2.0
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -----------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = XyceAdapter().parse(RETAINED_RUN.parent)
    assert assessment.all_gates_pass is True
    assert assessment.xyce_version == "7.10.0"
    assert assessment.ac_point_count == EXPECTED_AC_POINT_COUNT
    assert assessment.tran_point_count == REAL_TRAN_POINT_COUNT
    assert assessment.ac_worst_rel_mag_error == pytest.approx(
        REAL_AC_WORST_REL_MAG_ERROR, rel=1e-9
    )
    assert assessment.ac_worst_phase_error_rad == pytest.approx(
        REAL_AC_WORST_PHASE_ERROR_RAD, rel=1e-9
    )
    assert assessment.ac_nearest_fc_freq_hz == pytest.approx(
        REAL_NEAREST_FC_FREQ_HZ, rel=1e-12
    )
    assert assessment.ac_nearest_fc_mag == pytest.approx(REAL_NEAREST_FC_MAG, rel=1e-12)
    assert assessment.ac_nearest_fc_rel_error == pytest.approx(
        REAL_NEAREST_FC_REL_ERROR, abs=1e-15
    )
    assert assessment.tran_worst_rel_error == pytest.approx(
        REAL_TRAN_WORST_REL_ERROR, rel=1e-9
    )
    assert assessment.ac_prn_sha256 == REAL_AC_PRN_SHA256
    assert assessment.ac_prn_bytes == REAL_AC_PRN_BYTES
    assert assessment.tran_prn_sha256 == REAL_TRAN_PRN_SHA256
    assert assessment.tran_prn_bytes == REAL_TRAN_PRN_BYTES
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_prns_match_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert record["ac_prn_sha256"] == REAL_AC_PRN_SHA256
    assert record["ac_prn_bytes"] == len(RETAINED_AC_PRN.read_bytes())
    assert record["ac_prn_bytes"] == REAL_AC_PRN_BYTES
    assert record["tran_prn_sha256"] == REAL_TRAN_PRN_SHA256
    assert record["tran_prn_bytes"] == len(RETAINED_TRAN_PRN.read_bytes())
    assert record["tran_prn_bytes"] == REAL_TRAN_PRN_BYTES
    assert record["output_ac_prn_file"] == OUTPUT_AC_PRN_FILE
    assert record["output_tran_prn_file"] == OUTPUT_TRAN_PRN_FILE
    assert record["netlist_ac_file"] == NETLIST_AC_FILE
    assert record["netlist_tran_file"] == NETLIST_TRAN_FILE
    assert record["xyce_version"] == "7.10.0"
    assert record["xyce_tarball_sha256"] == XYCE_TARBALL_SHA256
    assert record["xyce_tag_commit"] == XYCE_TAG_COMMIT
    assert record["ac_netlist_sha256"] == REAL_AC_NETLIST_SHA256
    assert (
        record["ac_netlist_sha256"]
        == hashlib.sha256(RETAINED_NETLIST_AC.read_bytes()).hexdigest()
    )
    assert record["tran_netlist_sha256"] == REAL_TRAN_NETLIST_SHA256
    assert (
        record["tran_netlist_sha256"]
        == hashlib.sha256(RETAINED_NETLIST_TRAN.read_bytes()).hexdigest()
    )
    assert record["input_file_hashes"][NETLIST_AC_FILE] == record["ac_netlist_sha256"]
    assert (
        record["input_file_hashes"][NETLIST_TRAN_FILE] == record["tran_netlist_sha256"]
    )
    assert (
        record["input_file_hashes"][INPUT_FILE]
        == hashlib.sha256(RETAINED_INPUT.read_bytes()).hexdigest()
    )
    assert record["output_file_hashes"][OUTPUT_AC_PRN_FILE] == REAL_AC_PRN_SHA256
    assert record["output_file_hashes"][OUTPUT_TRAN_PRN_FILE] == REAL_TRAN_PRN_SHA256
    ac_trace = parse_xyce_prn_ac(RETAINED_AC_PRN.read_bytes())
    ac = analyse_ac(ac_trace)
    assert ac.nearest_fc_mag == record["results"]["ac_nearest_fc_mag"]
    assert ac.worst_rel_mag_error == record["results"]["ac_worst_rel_mag_error"]
    assert ac.worst_phase_error_rad == record["results"]["ac_worst_phase_error_rad"]
    tran_trace = parse_xyce_prn_tran(RETAINED_TRAN_PRN.read_bytes())
    tran = analyse_tran(tran_trace)
    assert tran.target_values_v == tuple(record["results"]["tran_target_values_v"])
    assert tran.worst_rel_error == record["results"]["tran_worst_rel_error"]


def test_assess_rejects_tampered_magnitude() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["ac_nearest_fc_mag"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_xyce_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_rel_error() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["ac_nearest_fc_rel_error"] = 0.0
    record["results"]["ac_nearest_fc_mag"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_xyce_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["all_gates_pass"] = False
    assessment = assess_xyce_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_entry() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["ac_mag_within_1e-6"] = False
    assessment = assess_xyce_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_monotonic_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["ac_mag_monotonic_decreasing"] = False
    assessment = assess_xyce_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_tran_coverage_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["tran_covers_0_to_50us"] = False
    assessment = assess_xyce_run(record)
    assert assessment.all_gates_pass is False


def test_parse_rejects_structurally_invalid_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    del record["results"]
    with pytest.raises(ValueError, match="missing or invalid"):
        assess_xyce_run(record)


# --- Live test (real Xyce; runs when the pinned binary is present) ---------


def test_live_xyce_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned Xyce 7.10.0.

    Xyce is an external tool installed isolated under
    ``$HOME/.cache/textlayout-xyce``, not in any pyproject extra
    or ``uv.lock``, so this executes only where the pinned binary
    is discoverable. It skips (never fails) on a machine whose
    Xyce is absent or a different version -- including every
    CI test job, which installs from the lockfile; the isolated
    install is verified in
    ``docs/progress/evidence/2026-12-04-051400/``.
    """

    if not xyce_available():
        pytest.skip("pinned xyce 7.10.0 not discoverable")
    adapter = XyceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["ac_nearest_fc_mag"] == pytest.approx(
        REAL_NEAREST_FC_MAG, rel=GATE_AC_MAX_REL_ERROR
    )
    assert (
        result.extracted_quantities["tran_worst_rel_error"] <= GATE_TRAN_MAX_REL_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "live-run")
    assert assessment.all_gates_pass is True
