"""WRspice typed solver adapter: absent-tool honesty, single-JJ RSJ execution, reference.

The deterministic tests run without WRspice installed: they exercise
the missing-binary path, the predeclared RSJ truth, the ASCII raw
parse and gate logic on the retained real trace, and the adapter's
run path behind a fake ``wrspice`` launcher whose ``--version`` probe
reports the pinned 4.3.24 and which writes the retained real raw
bytes (the fake is a POSIX script, so the fake-execution tests skip
on Windows; the probe, parse, gate, and assess tests run
everywhere). The live test runs the adapter against the real pinned
WRspice 4.3.24; it runs whenever the pinned binary is discoverable
and skips (never fails) when it is absent or a different version
(WRspice is an external tool installed isolated under
``$HOME/.cache/textlayout-wrspice``, not in any pyproject extra or
``uv.lock`` -- so the live test skips in every CI test job, which
installs from the lockfile; the isolated install is verified in
``docs/progress/evidence/2026-12-03-181845/``).

NOTE: ``tests/textlayout_suite/test_wrspice_adapter.py`` already
covers the older simulation-module adapter
(``textlayout.simulation.wrspice.WRspiceAdapter``, an IDC
LC-resonance check), so this file is named
``test_wrspice_solver_adapter.py`` for the typed ``SolverAdapter``
in ``textlayout.solvers.wrspice_adapter``. The two adapters share
only the tool name; see ``docs/integrations/wrspice.md``.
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
from textlayout.simulation.models import SimulationResult, target_comparison

from textlayout.solvers.wrspice_adapter import (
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
    MODEL_R0_OHM,
    MODEL_RN_OHM,
    NETLIST_FILE,
    NETLIST_TEXT,
    OUTPUT_RAW_FILE,
    RUN_RECORD_FILE,
    SHUNT_RESISTANCE_OHM,
    VSHUNT_UV,
    WRSPICE_CACHE_DIRNAME,
    WRSPICE_ENV_VAR,
    WRSPICE_LICENSE,
    WRSPICE_PIN,
    WRSPICE_TAG,
    WRSPICE_TARBALL_BYTES,
    WRSPICE_TARBALL_SHA256,
    WRSPICE_VERSION,
    WRspiceAdapter,
    WRspiceInput,
    analyse_trace,
    assess_wrspice_run,
    default_input,
    discover_wrspice,
    gate_results,
    parse_wrspice_raw,
    wrspice_available,
    wrspice_version,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-03-181845"
RETAINED_RUN = EVIDENCE_DIR / "wrspice_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "wrspice_smoke_input.json"
RETAINED_RAW = EVIDENCE_DIR / "WRspiceProbe.raw"
RETAINED_NETLIST = EVIDENCE_DIR / "WRspiceProbe.cir"

REAL_RAW_SHA256 = (
    "4ca61c55794243af18c7a0dee476be00a72cfb1928f90c8bf24c885ba6b054b5"
)
REAL_RAW_BYTES = 739162
REAL_NETLIST_SHA256 = (
    "875f082cea8f0f63659fc3f509ae259c6a298802c3363302784b69f365d80525"
)
REAL_MEAN_VOLTAGE_V = 0.0008657691743902656
REAL_REL_MEAN_ERROR = 0.0002958682194002166
REAL_REL_PULSE_ERROR = 1.2314964006381232e-07
REAL_DELTA_PHASE_RAD = 1052.2678098711226
REAL_INTEGRAL_VS = 3.463076697561567e-13
REAL_PULSE_EXPECTED_VS = 3.4630762710849707e-13
REAL_V_MIN_V = 0.0005001408635300466
REAL_V_MAX_V = 0.001498747357092553


def _neutralize_wrspice_discovery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Remove every ambient WRspice discovery surface for hermetic tests.

    WRspice is discovered from ``TEXTLAYOUT_WRSPICE``, from
    ``wrspice`` on ``PATH``, and from the repository ``.tools``
    tree plus every ``$HOME/.cache/textlayout-*`` directory. All
    three are neutralized here: the env var is deleted, ``PATH``
    points at an empty directory, and ``HOME`` points at an empty
    directory (so no cache root exists); ``TEXTLAYOUT_TOOLS_DIR``
    is deleted too. The hermetic tests below must not depend on a
    WRspice install that happens to be on the machine running
    the suite.
    """

    monkeypatch.delenv(WRSPICE_ENV_VAR, raising=False)
    monkeypatch.delenv("TEXTLAYOUT_TOOLS_DIR", raising=False)
    empty_home = tmp_path / "home"
    empty_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(empty_home))
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty_bin))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``WRspiceAdapter.prepare``.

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


# --- Fake wrspice launcher (C4, deterministic, no real binary) -------------


def _install_fake_wrspice(tmp_path: Path, *, wrong_scale: bool = False) -> Path:
    """Write a fake ``wrspice`` launcher that reports the pinned 4.3.24.

    The fake answers the ``--version`` probe with the real banner
    and, for a driver invocation, writes the retained real raw
    bytes to ``WRspiceProbe.raw`` in its working directory (with
    the junction voltage doubled when ``wrong_scale`` is set, so
    the RSJ gates then fail while the run itself succeeds). It is
    a POSIX script and is only executed on non-Windows platforms
    (see the skip in the fake-execution tests).
    """

    raw_bytes = RETAINED_RAW.read_bytes()
    if wrong_scale:
        lines = raw_bytes.decode("utf-8").splitlines()
        out: list[str] = []
        values_at = lines.index("Values:")
        out.extend(lines[: values_at + 1])
        body = lines[values_at + 1 :]
        # Each point is three lines: "idx<TAB>time", voltage, phase.
        for i in range(0, len(body), 3):
            out.append(body[i])
            out.append(f"\t{float(body[i + 1]) * 2.0:.15e}")
            out.append(body[i + 2])
        raw_bytes = ("\n".join(out) + "\n").encode("utf-8")
    fake_raw = tmp_path / "fake-wrspice-output.raw"
    fake_raw.write_bytes(raw_bytes)
    script = tmp_path / "bin" / "wrspice"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"RAW = Path({str(fake_raw)!r})\n"
        "if '--version' in sys.argv:\n"
        "    print('WRspice circuit simulation system, release 4.3.24, build 120326-095058')\n"
        "    raise SystemExit(0)\n"
        "Path('WRspiceProbe.raw').write_bytes(RAW.read_bytes())\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def _install_fake_wrspice_no_write(tmp_path: Path) -> Path:
    """Write a fake ``wrspice`` that reports 4.3.24 but writes no raw file.

    Used to prove a re-run never re-promotes a previous run's output:
    it exits 0 on a driver invocation without writing anything.
    """

    script = tmp_path / "bin-nowrite" / "wrspice"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "if '--version' in sys.argv:\n"
        "    print('WRspice circuit simulation system, release 4.3.24, build 120326-095058')\n"
        "    raise SystemExit(0)\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


# --- Probe spec (C2) -------------------------------------------------------


def test_probe_spec_for_wrspice_is_an_executable_probe() -> None:
    spec = load_probe_specs()[43]
    assert spec.modules == ()
    assert spec.executables == ("wrspice", "wrspice.exe")
    assert spec.env_var == "TEXTLAYOUT_WRSPICE"
    assert spec.kind == "executable"


def test_probe_reports_missing_with_empty_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_wrspice_discovery(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 43)
    probe = probe_target(target, load_probe_specs()[43], roots=[])
    assert probe.status == MISSING
    assert probe.kind == "executable"
    assert probe.path is None
    assert probe.version is None
    assert probe.detail == "not located on PATH, .tools, or $HOME/.cache/textlayout-*"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake wrspice is a POSIX script and cannot execute on Windows",
)
def test_discover_accepts_install_prefix_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_wrspice_discovery(monkeypatch, tmp_path)
    fake = _install_fake_wrspice(tmp_path)
    prefix = tmp_path / "prefix"
    target_dir = prefix / "xictools" / "bin"
    target_dir.mkdir(parents=True)
    (target_dir / "wrspice").write_bytes(fake.read_bytes())
    (target_dir / "wrspice").chmod(0o755)
    monkeypatch.setenv(WRSPICE_ENV_VAR, str(prefix))
    assert discover_wrspice() == str(target_dir / "wrspice")
    assert wrspice_version() == WRSPICE_VERSION
    assert wrspice_available() is True


def test_probe_reports_found_with_fake_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_wrspice_discovery(monkeypatch, tmp_path)
    fake = _install_fake_wrspice(tmp_path)
    target = next(t for t in load_targets() if t.id == 43)
    probe = probe_target(target, load_probe_specs()[43], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None
    # Path-part check, not a "/"-joined suffix: on Windows the probe
    # path uses backslashes, so endswith("bin/wrspice") is False
    # there (the #040 class of failure).
    assert Path(probe.path) == fake
    assert Path(probe.path).name == "wrspice"
    # Executable probes never set a version (the inventory probe
    # records a version only for importable Python modules); the
    # pinned version is read from the launcher's "--version" probe
    # by the adapter.
    assert probe.version is None


# --- Adapter shape and absent-binary honesty (C1) --------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = WRspiceAdapter()
    assert adapter.name == "wrspice"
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


def test_absent_wrspice_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_wrspice_discovery(monkeypatch, tmp_path)
    assert discover_wrspice() is None
    assert wrspice_version() is None
    assert wrspice_available() is False
    adapter = WRspiceAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "wrspice"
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
    assert evidence["required_wrspice_version"] == WRSPICE_VERSION
    assert evidence["wrspice_tarball_sha256"] == WRSPICE_TARBALL_SHA256
    # WRspice has a commit-SHA pin (unlike PSCAN2, whose source pin
    # is the tarball sha because no public repository exists).
    assert evidence["source_pin"] == WRSPICE_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_wrspice_discovery(monkeypatch, tmp_path)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = WRspiceAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_wrspice_discovery(monkeypatch, tmp_path)
    orphan = SimulationResult(
        status="prepared", solver="wrspice", readiness_level=2, reason="no dir"
    )
    result = WRspiceAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact RSJ truth (C5, no wrspice needed) --------------------------------


def test_rsj_truth_values() -> None:
    assert BIAS_CURRENT_UA == 200.0
    assert CRITICAL_CURRENT_UA == 100.0
    assert SHUNT_RESISTANCE_OHM == 5.0
    assert MODEL_R0_OHM == 500.0
    assert MODEL_RN_OHM == 5.0
    assert VSHUNT_UV == pytest.approx(495.04950495049505, rel=1e-12)
    assert EXPECTED_MEAN_VOLTAGE_V == pytest.approx(866.0254037844386e-06, rel=1e-12)
    assert EXPECTED_V_MIN_V == pytest.approx(500e-06, rel=1e-12)
    assert EXPECTED_V_MAX_V == pytest.approx(1500e-06, rel=1e-12)
    assert WRSPICE_VERSION == "4.3.24"
    assert WRSPICE_TAG == "xt-4.3.24"
    assert WRSPICE_PIN == "8591744a22359b14d7b7bcb015aa625f4fef43bc"
    assert WRSPICE_TARBALL_SHA256 == (
        "b71cf8d9dbf1b2f206cbf1a8114519cf66f3365e093331ea7410909a028c669c"
    )
    assert WRSPICE_TARBALL_BYTES == 112205607
    assert WRSPICE_LICENSE == "Apache-2.0"
    assert WRSPICE_CACHE_DIRNAME == "textlayout-wrspice"
    assert COMPONENT_NAME == "WRspiceProbe"


def test_default_input_matches_retained_input() -> None:
    inputs = default_input()
    assert isinstance(inputs, WRspiceInput)
    retained = json.loads(RETAINED_INPUT.read_text(encoding="utf-8"))
    assert inputs.model_dump() == WRspiceInput.model_validate(retained).model_dump()
    assert inputs.netlist == NETLIST_TEXT
    assert inputs.netlist == RETAINED_NETLIST.read_text(encoding="utf-8")
    assert ".model jjmod jj(level=1 rtype=0 icrit=100u rn=5 r0=500 cap=0 cpic=0 vg=2.8m)" in inputs.netlist
    assert "b1 1 0 101 jjmod ics=100u vshunt=495.04950495049505u" in inputs.netlist
    assert "i1 0 1 dc 200u" in inputs.netlist
    assert ".tran 0.05p 500p 0 0.05p uic" in inputs.netlist


def test_parse_retained_raw_matches_truth() -> None:
    trace = parse_wrspice_raw(RETAINED_RAW.read_bytes())
    assert trace.sample_count == EXPECTED_SAMPLE_COUNT
    assert trace.times_s[0] == 0.0
    assert trace.times_s[-1] == pytest.approx(500e-12, rel=1e-9)
    assert all(
        trace.times_s[i + 1] - trace.times_s[i] == pytest.approx(0.05e-12, rel=1e-9)
        for i in range(trace.sample_count - 1)
    )
    analysis = analyse_trace(trace)
    assert analysis.sample_count == EXPECTED_SAMPLE_COUNT
    assert analysis.window_sample_count == EXPECTED_WINDOW_SAMPLE_COUNT
    assert analysis.mean_voltage_v == pytest.approx(REAL_MEAN_VOLTAGE_V, rel=1e-12)
    assert analysis.voltage_integral_vs == pytest.approx(REAL_INTEGRAL_VS, rel=1e-12)
    assert analysis.delta_phase_rad == pytest.approx(REAL_DELTA_PHASE_RAD, rel=1e-9)
    assert analysis.pulse_area_expected_vs == pytest.approx(
        REAL_PULSE_EXPECTED_VS, rel=1e-12
    )
    assert analysis.v_min_v == pytest.approx(REAL_V_MIN_V, rel=1e-12)
    assert analysis.v_max_v == pytest.approx(REAL_V_MAX_V, rel=1e-12)
    assert analysis.phase_monotonic is True
    gates = gate_results(analysis)
    assert len(gates) == 7
    assert all(gates.values())


def test_parse_wrspice_raw_rejects_bad_input() -> None:
    good = RETAINED_RAW.read_bytes()

    with pytest.raises(ValueError, match="no 'Values:' section"):
        parse_wrspice_raw(b"Title: x\nNo. Variables: 3\nNo. Points: 1\n")
    with pytest.raises(ValueError, match="not real-valued"):
        parse_wrspice_raw(good.replace(b"Flags: real", b"Flags: complex"))
    with pytest.raises(ValueError, match="unexpected variables"):
        parse_wrspice_raw(good.replace(b"v(101)", b"v(102)"))
    with pytest.raises(ValueError, match="non-numeric"):
        parse_wrspice_raw(good.replace(b"5.001408635300466e-04", b"not-a-number", 1))
    with pytest.raises(ValueError, match="not strictly increasing"):
        lines = good.decode("utf-8").splitlines()
        values_at = lines.index("Values:")
        # Duplicate the first point's time on the second point,
        # keeping the second point's index so the time check fires.
        first_time = lines[values_at + 1].split("\t")[1]
        idx, _ = lines[values_at + 4].split("\t")
        lines[values_at + 4] = f"{idx}\t{first_time}"
        parse_wrspice_raw(("\n".join(lines) + "\n").encode("utf-8"))


# --- Fake-binary execution path (C4, deterministic, no real binary) --------


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake wrspice is a POSIX script and cannot execute on Windows",
)
def test_fake_wrspice_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_wrspice_discovery(monkeypatch, tmp_path)
    fake = _install_fake_wrspice(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    assert discover_wrspice() == str(fake)
    assert wrspice_version() == WRSPICE_VERSION
    assert wrspice_available() is True
    adapter = WRspiceAdapter()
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
    assert result.extracted_quantities["v_min_v"] == pytest.approx(
        REAL_V_MIN_V, rel=1e-12
    )
    assert result.extracted_quantities["v_max_v"] == pytest.approx(
        REAL_V_MAX_V, rel=1e-12
    )
    assert result.extracted_quantities["raw_sha256"] == REAL_RAW_SHA256
    assert result.extracted_quantities["raw_bytes"] == REAL_RAW_BYTES
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert result.readiness_level == 4
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_wrspice_version"] == WRSPICE_VERSION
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
    reason="the fake wrspice is a POSIX script and cannot execute on Windows",
)
def test_fake_wrspice_wrong_scale_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_wrspice_discovery(monkeypatch, tmp_path)
    fake = _install_fake_wrspice(tmp_path, wrong_scale=True)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = WRspiceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    # The doubled trace is re-serialised as ASCII, so the doubled mean
    # agrees with 2x the real mean to float-text precision.
    assert result.extracted_quantities["mean_voltage_v"] == pytest.approx(
        REAL_MEAN_VOLTAGE_V * 2.0, rel=1e-9
    )
    assert result.readiness_level == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Codex review regressions (PR #71) --------------------------------------


def test_verify_requires_real_evidence_not_just_flag() -> None:
    """A hand-built executed result is never PHYSICS_VERIFIED.

    The mutable ``all_gates_pass`` flag alone, even with an
    in-tolerance target comparison, must not mint a verified claim:
    verification also requires a finite extracted voltage and an
    existing non-empty solver output on disk (Codex P1).
    """

    adapter = WRspiceAdapter()
    comparison = target_comparison(
        REAL_MEAN_VOLTAGE_V, EXPECTED_MEAN_VOLTAGE_V, 1.0, "mean voltage"
    )
    assert comparison is not None and comparison["within_tolerance"] is True
    flag_only = SimulationResult(
        status="executed",
        solver="wrspice",
        readiness_level=4,
        reason="hand-built",
        extracted_quantities={"all_gates_pass": True},
        target_comparison=comparison,
    )
    assert adapter.verify(flag_only) is False
    assert adapter.to_evidence(flag_only)["status"] == "SIMULATION_INVALID"
    with_value_but_no_output = SimulationResult(
        status="executed",
        solver="wrspice",
        readiness_level=4,
        reason="hand-built",
        extracted_quantities={
            "all_gates_pass": True,
            "mean_voltage_v": REAL_MEAN_VOLTAGE_V,
        },
        target_comparison=comparison,
    )
    assert adapter.verify(with_value_but_no_output) is False
    assert (
        adapter.to_evidence(with_value_but_no_output)["status"]
        == "SIMULATION_INVALID"
    )


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake wrspice is a POSIX script and cannot execute on Windows",
)
def test_execute_rejects_stale_raw_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A re-run never re-promotes the previous run's trace (Codex P1).

    After a successful run, a second launch that exits 0 without
    writing a raw file must fail: the stale raw file and run record
    are removed before launching.
    """

    _neutralize_wrspice_discovery(monkeypatch, tmp_path)
    fake = _install_fake_wrspice(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = WRspiceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    first = adapter.execute(prepared)
    assert first.status == "executed"
    assert (tmp_path / "probe-run" / OUTPUT_RAW_FILE).is_file()
    assert (tmp_path / "probe-run" / RUN_RECORD_FILE).is_file()
    no_write = _install_fake_wrspice_no_write(tmp_path)
    monkeypatch.setenv(
        "PATH", str(no_write.parent) + os.pathsep + os.environ["PATH"]
    )
    second = adapter.execute(prepared)
    assert second.status == "failed"
    assert "missing or invalid" in second.reason
    assert not (tmp_path / "probe-run" / RUN_RECORD_FILE).is_file()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake wrspice is a POSIX script and cannot execute on Windows",
)
def test_execute_with_relative_output_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative output directory still executes (Codex P2).

    The netlist path recorded by prepare() is relative to the
    caller's working directory; execute() resolves it before
    launching the child with cwd set to the output directory.
    """

    _neutralize_wrspice_discovery(monkeypatch, tmp_path)
    fake = _install_fake_wrspice(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    monkeypatch.chdir(tmp_path)
    adapter = WRspiceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir="probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake wrspice is a POSIX script and cannot execute on Windows",
)
def test_execute_with_bare_executable_name_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bare PATH name is resolved before hashing (Codex P2).

    ``execute(prepared, executable="wrspice")`` used to keep the bare
    name, which made the binary-hash step raise FileNotFoundError.
    """

    _neutralize_wrspice_discovery(monkeypatch, tmp_path)
    fake = _install_fake_wrspice(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = WRspiceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="wrspice")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake wrspice is a POSIX script and cannot execute on Windows",
)
def test_execute_with_install_prefix_directory_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An install-prefix directory is resolved to its binary (Codex P2)."""

    _neutralize_wrspice_discovery(monkeypatch, tmp_path)
    fake = _install_fake_wrspice(tmp_path)
    prefix = tmp_path / "prefix"
    target_dir = prefix / "xictools" / "bin"
    target_dir.mkdir(parents=True)
    (target_dir / "wrspice").write_bytes(fake.read_bytes())
    (target_dir / "wrspice").chmod(0o755)
    adapter = WRspiceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable=str(prefix))
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake wrspice is a POSIX script and cannot execute on Windows",
)
def test_verify_unverifies_when_raw_output_deleted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleting the raw output after execution un-verifies the run."""

    _neutralize_wrspice_discovery(monkeypatch, tmp_path)
    fake = _install_fake_wrspice(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = WRspiceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True
    (tmp_path / "probe-run" / OUTPUT_RAW_FILE).unlink()
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake wrspice is a POSIX script and cannot execute on Windows",
)
def test_execute_with_relative_executable_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A relative executable path is resolved before launching (Codex P2).

    Discovery and the version probe succeed from the caller's
    directory, but the subprocess runs with cwd set to the output
    directory, so a relative ``bin/wrspice`` must be made absolute
    before probing, launching, and hashing.
    """

    _neutralize_wrspice_discovery(monkeypatch, tmp_path)
    fake = _install_fake_wrspice(tmp_path)
    monkeypatch.chdir(tmp_path)
    adapter = WRspiceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared, executable="bin/wrspice")
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True
    record = json.loads(
        (tmp_path / "probe-run" / RUN_RECORD_FILE).read_text(encoding="utf-8")
    )
    assert Path(record["wrspice_binary"]).resolve() == fake.resolve()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake wrspice is a POSIX script and cannot execute on Windows",
)
def test_verify_rejects_tampered_mean_voltage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A tampered extracted value must not stay PHYSICS_VERIFIED.

    The target comparison is a stale record of the run, so the error
    is recomputed from the extracted mean voltage itself: doubling
    the mean must un-verify the run even though the recorded
    comparison still claims to be within tolerance.
    """

    _neutralize_wrspice_discovery(monkeypatch, tmp_path)
    fake = _install_fake_wrspice(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = WRspiceAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert adapter.verify(result) is True
    result.extracted_quantities["mean_voltage_v"] *= 2.0
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -----------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = WRspiceAdapter().parse(RETAINED_RUN.parent)
    assert assessment.all_gates_pass is True
    assert assessment.wrspice_version == "4.3.24"
    assert assessment.wrspice_pin == WRSPICE_PIN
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
    assert assessment.v_min_v == pytest.approx(REAL_V_MIN_V, rel=1e-12)
    assert assessment.v_max_v == pytest.approx(REAL_V_MAX_V, rel=1e-12)
    assert assessment.raw_sha256 == REAL_RAW_SHA256
    assert assessment.raw_bytes == REAL_RAW_BYTES
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_raw_matches_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert record["raw_sha256"] == REAL_RAW_SHA256
    assert record["raw_bytes"] == len(RETAINED_RAW.read_bytes())
    assert record["raw_bytes"] == REAL_RAW_BYTES
    assert record["output_raw_file"] == OUTPUT_RAW_FILE
    assert record["netlist_file"] == NETLIST_FILE
    assert record["wrspice_version"] == "4.3.24"
    assert record["wrspice_pin"] == WRSPICE_PIN
    assert record["wrspice_tarball_sha256"] == WRSPICE_TARBALL_SHA256
    assert record["netlist_sha256"] == REAL_NETLIST_SHA256
    assert record["netlist_sha256"] == hashlib.sha256(
        RETAINED_NETLIST.read_bytes()
    ).hexdigest()
    assert record["input_file_hashes"][NETLIST_FILE] == record["netlist_sha256"]
    assert record["input_file_hashes"][INPUT_FILE] == hashlib.sha256(
        RETAINED_INPUT.read_bytes()
    ).hexdigest()
    assert record["output_file_hashes"][OUTPUT_RAW_FILE] == REAL_RAW_SHA256
    trace = parse_wrspice_raw(RETAINED_RAW.read_bytes())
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
    assessment = assess_wrspice_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_rel_error() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["rel_mean_voltage_error"] = 0.0
    record["results"]["mean_voltage_v"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_wrspice_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["all_gates_pass"] = False
    assessment = assess_wrspice_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_entry() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["mean_voltage_within_1pct"] = False
    assessment = assess_wrspice_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_phase_monotonic() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["phase_monotonic"] = False
    assessment = assess_wrspice_run(record)
    assert assessment.all_gates_pass is False


def test_parse_rejects_structurally_invalid_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    del record["results"]
    with pytest.raises(ValueError, match="missing or invalid"):
        assess_wrspice_run(record)


# --- Live test (real wrspice; runs when the pinned binary is present) ------


def test_live_wrspice_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned WRspice 4.3.24.

    WRspice is an external tool installed isolated under
    ``$HOME/.cache/textlayout-wrspice``, not in any pyproject extra
    or ``uv.lock``, so this executes only where the pinned binary
    is discoverable. It skips (never fails) on a machine whose
    WRspice is absent or a different version -- including every
    CI test job, which installs from the lockfile; the isolated
    install is verified in
    ``docs/progress/evidence/2026-12-03-181845/``.
    """

    if not wrspice_available():
        pytest.skip("pinned WRspice 4.3.24 not discoverable")
    adapter = WRspiceAdapter()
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
