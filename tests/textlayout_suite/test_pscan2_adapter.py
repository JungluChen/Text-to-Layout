"""pscan2 typed adapter: absent-tool honesty, single-JJ RSJ execution, reference.

The deterministic tests run without pscan2 installed: they
exercise the missing-binary path, the predeclared RSJ truth, the
JSON trace parse and gate logic on the retained real trace, and the
adapter's run path behind a fake ``pscan2`` launcher whose ``-c``
version probe reports the pinned 1.0.33 and which writes the
retained real trace bytes (the fake is a POSIX script, so the
fake-execution tests skip on Windows; the probe, parse, gate, and
assess tests run everywhere). The live test runs the adapter
against the real pinned pscan2 1.0.33; it runs whenever the pinned
launcher is discoverable and skips (never fails) when it is
absent or a different version (pscan2 is an external tool
installed isolated under ``$HOME/.cache/textlayout-pscan2``, not
in any pyproject extra or ``uv.lock`` -- so the live test skips in
every CI test job, which installs from the lockfile; the isolated
install is verified in ``docs/progress/evidence/2026-12-03-170914/``).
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
from textlayout.solvers.pscan2_adapter import (
    BIAS_CURRENT_IU,
    COMPONENT_NAME,
    CRITICAL_CURRENT_IU,
    DRIVER_FILE,
    DRIVER_TEXT,
    EXPECTED_MEAN_VOLTAGE_V,
    EXPECTED_MEAN_VOLTAGE_VU,
    EXPECTED_SAMPLE_COUNT,
    EXPECTED_V_MAX_V,
    EXPECTED_V_MAX_VU,
    EXPECTED_V_MIN_V,
    EXPECTED_V_MIN_VU,
    EXPECTED_WINDOW_SAMPLE_COUNT,
    GATE_MAX_REL_ERROR,
    HDL_FILE,
    HDL_TEXT,
    INPUT_FILE,
    NETLIST_FILE,
    NETLIST_TEXT,
    PSCAN2_CACHE_DIRNAME,
    PSCAN2_ENV_VAR,
    PSCAN2_TARBALL_SHA256,
    PSCAN2_VERSION,
    SHUNT_RESISTANCE_RU,
    TRACE_FILE,
    VU_TO_V,
    PSCAN2Adapter,
    PSCAN2Input,
    analyse_trace,
    assess_pscan2_run,
    default_input,
    discover_pscan2,
    gate_results,
    parse_pscan2_trace,
    pscan2_available,
    pscan2_version,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-03-170914"
RETAINED_RUN = EVIDENCE_DIR / "pscan2_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "pscan2_smoke_input.json"
RETAINED_TRACE = EVIDENCE_DIR / "probe_trace.json"
RETAINED_NETLIST = EVIDENCE_DIR / "probe.cir"
RETAINED_HDL = EVIDENCE_DIR / "probe.hdl"
RETAINED_DRIVER = EVIDENCE_DIR / "run_pscan2_probe.py"

REAL_TRACE_SHA256 = (
    "93ed2f846ec2ddfd8eb1c6b770912793e5a8417f9410b2704de535d32ae30b53"
)
REAL_TRACE_BYTES = 882329
REAL_MEAN_VOLTAGE_VU = 1.2924608746054513
REAL_MEAN_VOLTAGE_V = 0.0008659487859856524
REAL_REL_MEAN_ERROR = 8.847061350776911e-05
REAL_REL_PULSE_ERROR = 4.994453097665052e-06
REAL_DELTA_PHASE_RAD = 1033.8446170855652
REAL_INTEGRAL_VU_TU = 1033.839453597115
REAL_V_MIN_VU = 0.7462686048402247
REAL_V_MAX_VU = 2.238809631879576


def _neutralize_pscan2_discovery(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Remove every ambient pscan2 discovery surface for hermetic tests.

    pscan2 is discovered from ``TEXTLAYOUT_PSCAN2``, from
    ``pscan2`` on ``PATH``, and from the repository ``.tools``
    tree plus every ``$HOME/.cache/textlayout-*`` directory. All
    three are neutralized here: the env var is deleted, ``PATH``
    points at an empty directory, and ``HOME`` points at an empty
    directory (so no cache root exists); ``TEXTLAYOUT_TOOLS_DIR``
    is deleted too. The hermetic tests below must not depend on a
    pscan2 install that happens to be on the machine running
    the suite.
    """

    monkeypatch.delenv(PSCAN2_ENV_VAR, raising=False)
    monkeypatch.delenv("TEXTLAYOUT_TOOLS_DIR", raising=False)
    empty_home = tmp_path / "home"
    empty_home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(empty_home))
    empty_bin = tmp_path / "bin"
    empty_bin.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty_bin))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``PSCAN2Adapter.prepare``.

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


# --- Fake pscan2 launcher (C4, deterministic, no real binary) --------------


def _install_fake_pscan2(tmp_path: Path, *, wrong_scale: bool = False) -> Path:
    """Write a fake ``pscan2`` launcher that reports the pinned 1.0.33.

    The fake answers the ``-c`` version probe with the real banner
    plus the bare ``1.0.33`` line and, for a driver invocation,
    writes the retained real trace bytes to ``probe_trace.json`` in
    its working directory (with the junction voltage doubled when
    ``wrong_scale`` is set, so the RSJ gates then fail while the
    run itself succeeds). It is a POSIX script and is only executed
    on non-Windows platforms (see the skip in the fake-execution
    tests).
    """

    trace_bytes = RETAINED_TRACE.read_bytes()
    if wrong_scale:
        payload = json.loads(trace_bytes)
        payload["trace"] = [
            [t, v * 2.0, p] for t, v, p in payload["trace"]
        ]
        trace_bytes = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
    fake_trace = tmp_path / "fake-pscan2-output.json"
    fake_trace.write_bytes(trace_bytes)
    script = tmp_path / "bin" / "pscan2"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"TRACE = Path({str(fake_trace)!r})\n"
        "if '-c' in sys.argv:\n"
        "    print('PSCAN2: Superconductor Circuit Simulator version 1.0.33')\n"
        "    print('Copyright (C) 2015,2016 by Pavel Shevchenko (pscan2sim@gmail.com)')\n"
        "    print('1.0.33')\n"
        "    raise SystemExit(0)\n"
        "Path('probe_trace.json').write_bytes(TRACE.read_bytes())\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


# --- Probe spec (C2) -------------------------------------------------------


def test_probe_spec_for_pscan2_is_an_executable_probe() -> None:
    spec = load_probe_specs()[42]
    assert spec.modules == ()
    assert spec.executables == ("pscan2",)
    assert spec.env_var == "TEXTLAYOUT_PSCAN2"
    assert spec.kind == "executable"


def test_probe_reports_missing_with_empty_roots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pscan2_discovery(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 42)
    probe = probe_target(target, load_probe_specs()[42], roots=[])
    assert probe.status == MISSING
    assert probe.kind == "executable"
    assert probe.path is None
    assert probe.version is None
    assert probe.detail == "not located on PATH, .tools, or $HOME/.cache/textlayout-*"


def test_probe_reports_found_with_fake_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pscan2_discovery(monkeypatch, tmp_path)
    fake = _install_fake_pscan2(tmp_path)
    target = next(t for t in load_targets() if t.id == 42)
    probe = probe_target(target, load_probe_specs()[42], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None
    # Path-part check, not a "/"-joined suffix: on Windows the probe
    # path uses backslashes, so endswith("bin/pscan2") is False
    # there (the #040 class of failure).
    assert Path(probe.path) == fake
    assert Path(probe.path).name == "pscan2"
    # Executable probes never set a version (the inventory probe
    # records a version only for importable Python modules); the
    # pinned version is read from the launcher's "-c" probe by the adapter.
    assert probe.version is None


# --- Adapter shape and absent-binary honesty (C1) --------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = PSCAN2Adapter()
    assert adapter.name == "pscan2"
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


def test_absent_pscan2_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pscan2_discovery(monkeypatch, tmp_path)
    assert discover_pscan2() is None
    assert pscan2_version() is None
    assert pscan2_available() is False
    adapter = PSCAN2Adapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "pscan2"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / INPUT_FILE).is_file()
    assert (tmp_path / "probe-run" / NETLIST_FILE).is_file()
    assert (tmp_path / "probe-run" / HDL_FILE).is_file()
    assert (tmp_path / "probe-run" / DRIVER_FILE).is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_pscan2_version"] == PSCAN2_VERSION
    assert evidence["pscan2_tarball_sha256"] == PSCAN2_TARBALL_SHA256
    assert evidence["source_pin"] == PSCAN2_TARBALL_SHA256


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pscan2_discovery(monkeypatch, tmp_path)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = PSCAN2Adapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pscan2_discovery(monkeypatch, tmp_path)
    orphan = SimulationResult(
        status="prepared", solver="pscan2", readiness_level=2, reason="no dir"
    )
    result = PSCAN2Adapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact RSJ truth (C5, no pscan2 needed) ---------------------------------


def test_rsj_truth_values() -> None:
    assert BIAS_CURRENT_IU == 2.0
    assert CRITICAL_CURRENT_IU == 1.0
    assert SHUNT_RESISTANCE_RU == pytest.approx(0.7462686567164178, rel=1e-12)
    assert EXPECTED_MEAN_VOLTAGE_VU == pytest.approx(1.2925752295290127, rel=1e-12)
    assert EXPECTED_MEAN_VOLTAGE_V == pytest.approx(866.0254037844386e-06, rel=1e-12)
    assert EXPECTED_V_MIN_VU == pytest.approx(0.7462686567164178, rel=1e-12)
    assert EXPECTED_V_MAX_VU == pytest.approx(2.2388059701492535, rel=1e-12)
    assert EXPECTED_V_MIN_V == pytest.approx(500e-06, rel=1e-12)
    assert EXPECTED_V_MAX_V == pytest.approx(1500e-06, rel=1e-12)
    assert VU_TO_V == 0.67e-3
    assert PSCAN2_VERSION == "1.0.33"
    assert PSCAN2_TARBALL_SHA256 == (
        "09ebd72267fdc6e8d5dd5c892686523a487372e49f8f50ffc00c5661047c49aa"
    )
    assert PSCAN2_CACHE_DIRNAME == "textlayout-pscan2"
    assert COMPONENT_NAME == "probe"


def test_default_input_matches_retained_input() -> None:
    inputs = default_input()
    assert isinstance(inputs, PSCAN2Input)
    retained = json.loads(RETAINED_INPUT.read_text(encoding="utf-8"))
    assert inputs.model_dump() == PSCAN2Input.model_validate(retained).model_dump()
    assert inputs.netlist == NETLIST_TEXT
    assert inputs.netlist == RETAINED_NETLIST.read_text(encoding="utf-8")
    assert inputs.hdl == HDL_TEXT
    assert inputs.hdl == RETAINED_HDL.read_text(encoding="utf-8")
    assert inputs.driver == DRIVER_TEXT
    assert inputs.driver == RETAINED_DRIVER.read_text(encoding="utf-8")
    assert "j1 1 0 rsj(j1, r1, c1)" in inputs.netlist
    assert "CIRCUIT probe()" in inputs.hdl
    assert "pscan2.TimeStep()" in inputs.driver


def test_parse_retained_trace_matches_truth() -> None:
    trace = parse_pscan2_trace(RETAINED_TRACE.read_bytes())
    assert trace.sample_count == EXPECTED_SAMPLE_COUNT
    assert trace.times_put[0] == 0.0
    assert trace.times_put[-1] == pytest.approx(1000.0, rel=1e-9)
    assert all(
        trace.times_put[i + 1] - trace.times_put[i] <= 0.1 + 1e-9
        for i in range(trace.sample_count - 1)
    )
    analysis = analyse_trace(trace)
    assert analysis.sample_count == EXPECTED_SAMPLE_COUNT
    assert analysis.window_sample_count == EXPECTED_WINDOW_SAMPLE_COUNT
    assert analysis.mean_voltage_vu == pytest.approx(REAL_MEAN_VOLTAGE_VU, rel=1e-12)
    assert analysis.mean_voltage_v == pytest.approx(REAL_MEAN_VOLTAGE_V, rel=1e-12)
    assert analysis.voltage_integral_vu_tu == pytest.approx(
        REAL_INTEGRAL_VU_TU, rel=1e-12
    )
    assert analysis.delta_phase_rad == pytest.approx(REAL_DELTA_PHASE_RAD, rel=1e-9)
    assert analysis.pulse_area_expected_vu_tu == pytest.approx(
        REAL_DELTA_PHASE_RAD, rel=1e-12
    )
    assert analysis.v_min_vu == pytest.approx(REAL_V_MIN_VU, rel=1e-12)
    assert analysis.v_max_vu == pytest.approx(REAL_V_MAX_VU, rel=1e-12)
    assert analysis.phase_monotonic is True
    gates = gate_results(analysis)
    assert len(gates) == 7
    assert all(gates.values())


def test_parse_pscan2_trace_rejects_bad_input() -> None:
    good = json.loads(RETAINED_TRACE.read_bytes())

    def _dump(payload: dict) -> bytes:
        return (json.dumps(payload) + "\n").encode("utf-8")

    bad = dict(good)
    bad["schema"] = "textlayout.other.v1"
    with pytest.raises(ValueError, match="unexpected schema"):
        parse_pscan2_trace(_dump(bad))
    bad = dict(good)
    bad["pscan2_version"] = "1.0.36"
    with pytest.raises(ValueError, match="unexpected version"):
        parse_pscan2_trace(_dump(bad))
    bad = dict(good)
    bad["trace"] = []
    with pytest.raises(ValueError, match="no data rows"):
        parse_pscan2_trace(_dump(bad))
    bad = json.loads(RETAINED_TRACE.read_bytes())
    bad["trace"][1][1] = "not-a-number"
    with pytest.raises(ValueError, match="non-numeric"):
        parse_pscan2_trace(_dump(bad))
    bad = json.loads(RETAINED_TRACE.read_bytes())
    bad["trace"][1][0] = bad["trace"][0][0]
    with pytest.raises(ValueError, match="not strictly increasing"):
        parse_pscan2_trace(_dump(bad))


# --- Fake-binary execution path (C4, deterministic, no real binary) --------


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the fake pscan2 is a POSIX script and cannot execute on Windows",
)
def test_fake_pscan2_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pscan2_discovery(monkeypatch, tmp_path)
    fake = _install_fake_pscan2(tmp_path)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    assert discover_pscan2() == str(fake)
    assert pscan2_version() == PSCAN2_VERSION
    assert pscan2_available() is True
    adapter = PSCAN2Adapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["sample_count"] == EXPECTED_SAMPLE_COUNT
    assert result.extracted_quantities["window_sample_count"] == (
        EXPECTED_WINDOW_SAMPLE_COUNT
    )
    assert result.extracted_quantities["mean_voltage_vu"] == pytest.approx(
        REAL_MEAN_VOLTAGE_VU, rel=1e-12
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
    assert result.extracted_quantities["v_min_vu"] == pytest.approx(
        REAL_V_MIN_VU, rel=1e-12
    )
    assert result.extracted_quantities["v_max_vu"] == pytest.approx(
        REAL_V_MAX_VU, rel=1e-12
    )
    assert result.extracted_quantities["trace_sha256"] == REAL_TRACE_SHA256
    assert result.extracted_quantities["trace_bytes"] == REAL_TRACE_BYTES
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert result.readiness_level == 4
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_pscan2_version"] == PSCAN2_VERSION
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.mean_voltage_vu == pytest.approx(REAL_MEAN_VOLTAGE_VU, rel=1e-12)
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
    reason="the fake pscan2 is a POSIX script and cannot execute on Windows",
)
def test_fake_pscan2_wrong_scale_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pscan2_discovery(monkeypatch, tmp_path)
    fake = _install_fake_pscan2(tmp_path, wrong_scale=True)
    monkeypatch.setenv("PATH", str(fake.parent) + os.pathsep + os.environ["PATH"])
    adapter = PSCAN2Adapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    # The doubled trace is re-serialised as JSON, so the doubled mean
    # agrees with 2x the real mean to full float precision.
    assert result.extracted_quantities["mean_voltage_vu"] == pytest.approx(
        REAL_MEAN_VOLTAGE_VU * 2.0, rel=1e-9
    )
    assert result.readiness_level == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -----------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = PSCAN2Adapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.pscan2_version == "1.0.33"
    assert assessment.pscan2_tarball_sha256 == PSCAN2_TARBALL_SHA256
    assert assessment.sample_count == EXPECTED_SAMPLE_COUNT
    assert assessment.window_sample_count == EXPECTED_WINDOW_SAMPLE_COUNT
    assert assessment.mean_voltage_vu == pytest.approx(REAL_MEAN_VOLTAGE_VU, rel=1e-12)
    assert assessment.expected_mean_voltage_vu == pytest.approx(
        EXPECTED_MEAN_VOLTAGE_VU, rel=1e-12
    )
    assert assessment.rel_mean_voltage_error == pytest.approx(
        REAL_REL_MEAN_ERROR, rel=1e-9
    )
    assert assessment.rel_pulse_area_error == pytest.approx(
        REAL_REL_PULSE_ERROR, rel=1e-9
    )
    assert assessment.v_min_vu == pytest.approx(REAL_V_MIN_VU, rel=1e-12)
    assert assessment.v_max_vu == pytest.approx(REAL_V_MAX_VU, rel=1e-12)
    assert assessment.trace_sha256 == REAL_TRACE_SHA256
    assert assessment.trace_bytes == REAL_TRACE_BYTES
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_trace_matches_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert record["trace_sha256"] == REAL_TRACE_SHA256
    assert record["trace_bytes"] == len(RETAINED_TRACE.read_bytes())
    assert record["trace_bytes"] == REAL_TRACE_BYTES
    assert record["trace_file"] == TRACE_FILE
    assert record["netlist_file"] == NETLIST_FILE
    assert record["hdl_file"] == HDL_FILE
    assert record["driver_file"] == DRIVER_FILE
    assert record["pscan2_version"] == "1.0.33"
    assert record["pscan2_tarball_sha256"] == PSCAN2_TARBALL_SHA256
    assert record["netlist_sha256"] == hashlib.sha256(
        RETAINED_NETLIST.read_bytes()
    ).hexdigest()
    assert record["input_file_hashes"][NETLIST_FILE] == record["netlist_sha256"]
    assert record["input_file_hashes"][HDL_FILE] == hashlib.sha256(
        RETAINED_HDL.read_bytes()
    ).hexdigest()
    assert record["input_file_hashes"][DRIVER_FILE] == hashlib.sha256(
        RETAINED_DRIVER.read_bytes()
    ).hexdigest()
    assert record["output_file_hashes"][TRACE_FILE] == REAL_TRACE_SHA256
    trace = parse_pscan2_trace(RETAINED_TRACE.read_bytes())
    analysis = analyse_trace(trace)
    assert analysis.mean_voltage_vu == record["results"]["mean_voltage_vu"]
    assert analysis.voltage_integral_vu_tu == record["results"]["voltage_integral_vu_tu"]
    assert analysis.delta_phase_rad == record["delta_phase_rad"]
    assert analysis.v_min_vu == record["results"]["v_min_vu"]
    assert analysis.v_max_vu == record["results"]["v_max_vu"]


def test_assess_rejects_tampered_mean_voltage() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["mean_voltage_vu"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_pscan2_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_rel_error() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["rel_mean_voltage_error"] = 0.0
    record["results"]["mean_voltage_vu"] *= 2.0
    record["all_gates_pass"] = True
    assessment = assess_pscan2_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["all_gates_pass"] = False
    assessment = assess_pscan2_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_gate_entry() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["gate_results"]["mean_voltage_within_1pct"] = False
    assessment = assess_pscan2_run(record)
    assert assessment.all_gates_pass is False


def test_parse_rejects_structurally_invalid_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    del record["results"]
    with pytest.raises(ValueError, match="missing or invalid"):
        assess_pscan2_run(record)


# --- Live test (real pscan2; runs when the pinned launcher is present) ------


def test_live_pscan2_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned pscan2 1.0.33.

    pscan2 is an external tool installed isolated under
    ``$HOME/.cache/textlayout-pscan2``, not in any pyproject extra
    or ``uv.lock``, so this executes only where the pinned launcher
    is discoverable. It skips (never fails) on a machine whose
    pscan2 is absent or a different version -- including every
    CI test job, which installs from the lockfile; the isolated
    install is verified in
    ``docs/progress/evidence/2026-12-03-170914/``.
    """

    if not pscan2_available():
        pytest.skip("pinned pscan2 1.0.33 not discoverable")
    adapter = PSCAN2Adapter()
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
