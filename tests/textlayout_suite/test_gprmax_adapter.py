"""gprMax typed adapter: absent-tool honesty, A-scan execution, reference.

The deterministic tests run without gprMax installed: they exercise the
missing-Python path, the strict trace parser on canned solver output,
the first-principles travel-time reference, and the adapter's run path
behind a stub gprMax-capable Python that writes a canned trace record
derived from the analytic peak-time difference. The stub is a POSIX
script, so the stub-execution tests skip on Windows (where gprMax runs
via WSL, not natively). The live test runs the adapter against the real
pinned gprMax 4.0.2 Python; it runs only with TEXTLAYOUT_GPRMAX_LIVE=1
and skips (never fails) when the Python is absent.
"""

from __future__ import annotations

import json
import math
import os
import stat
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
from textlayout.solvers.gprmax_adapter import (
    EPS_R,
    GATE_MAX_REL_PEAK_TIME_DIFFERENCE_ERROR,
    GPRMAX_COMMIT,
    GPRMAX_ENV_VAR,
    GPRMAX_VERSION,
    GPRMAX_WHEEL_SHA256,
    PHASE_VELOCITY_M_PER_S,
    GprMaxAdapter,
    analytic_peak_time_difference_ns,
    assess_gprmax_run,
    default_input,
    direct_travel_time_ns,
    discover_gprmax,
    extract_trace_script_text,
    find_peaks,
    gprmax_available,
    input_file_text,
    parse_trace_record,
    phase_velocity_m_per_s,
    two_way_travel_time_ns,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/progress/evidence/2026-12-03-015256"
RETAINED_RUN = EVIDENCE / "gprmax_run.json"
RETAINED_INPUT = EVIDENCE / "cylinder_Ascan_2D.in"
RETAINED_EXTRACT = EVIDENCE / "extract_trace.py"
RETAINED_TRACE = EVIDENCE / "gprmax_trace.json"

DT_S = 4.717308673499368e-12
N_SAMPLES = 637
DIRECT_INDEX = 236
REFLECTED_INDEX = 472
DIRECT_TIME_NS = 1.113284846945851
REFLECTED_TIME_NS = 2.226569693891702
DIRECT_EZ = -1209.7994384765625
REFLECTED_EZ = 497.277099609375
REL_ERROR = 0.056348608040547206
ANALYTIC_DIFF_NS = 1.179762840845454


def _neutralize_gprmax_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient gprMax discovery surface for hermetic tests.

    gprMax is discovered from ``TEXTLAYOUT_GPRMAX``, the repository
    ``.tools`` tree, PATH, and the ``$HOME/.cache/textlayout-gprmax``
    install record. All four are neutralized here; the hermetic tests
    below must not depend on a gprMax install that happens to be
    installed on the machine running the suite.
    """

    monkeypatch.delenv(GPRMAX_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path))
    # ``discover_gprmax`` also consults $HOME/.cache/textlayout-gprmax;
    # point HOME at the empty tmp dir so a real install on the test machine
    # cannot leak into the hermetic tests (USERPROFILE covers Windows).
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``GprMaxAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="GprMaxProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _write_stub_python(path: Path, *, failing: bool = False) -> Path:
    """Write a stub gprMax-capable Python for adapter tests.

    ``-c "import gprMax; ..."`` prints the pinned version; a
    ``-m gprMax`` run writes a dummy ``.h5`` file; an
    ``extract_trace.py`` run writes a canned ``gprmax_trace.json``
    whose direct/reflected peaks sit at the retained-run times with
    the same peak-time difference (inside the adapter gate). A failing
    stub exits 3 on the ``-m gprMax`` run without writing the ``.h5``.
    """

    script = (
        # Use the running interpreter as the shebang: the hermetic tests
        # neutralize PATH (so no real gprMax can leak in), and
        # ``#!/usr/bin/env python3`` cannot resolve python3 under that
        # PATH, so the stub could never execute and gprmax_available()
        # was always False in CI.
        f"#!{sys.executable}\n"
        '"""Stub gprMax Python for adapter tests (never a real solve)."""\n'
        "import json\n"
        "import os\n"
        "import sys\n"
        "\n"
        f"DT_S = {DT_S!r}\n"
        f"N_SAMPLES = {N_SAMPLES}\n"
        f"DIRECT_INDEX = {DIRECT_INDEX}\n"
        f"REFLECTED_INDEX = {REFLECTED_INDEX}\n"
        "if '-c' in sys.argv:\n"
        "    print('4.0.2')\n"
        "    raise SystemExit(0)\n"
        "if any(a.endswith('extract_trace.py') for a in sys.argv):\n"
        "    times = [i * DT_S * 1e9 for i in range(N_SAMPLES)]\n"
        "    ez = [0.0] * N_SAMPLES\n"
        "    ez[DIRECT_INDEX] = -1000.0\n"
        "    ez[REFLECTED_INDEX] = 411.0\n"
        "    with open(os.path.join(os.getcwd(), 'gprmax_trace.json'),\n"
        "               'w', encoding='utf-8') as fh:\n"
        "        json.dump({\n"
        "            'schema': 'textlayout.gprmax-trace.v1',\n"
        "            'gprmax_version': '4.0.2',\n"
        "            'title': 'A-scan from a metal cylinder buried in a dielectric half-space',\n"
        "            'dt_s': DT_S,\n"
        "            'iterations': N_SAMPLES,\n"
        "            'times_ns': times,\n"
        "            'ez': ez,\n"
        "        }, fh, indent=2)\n"
        "        fh.write('\\n')\n"
        "    raise SystemExit(0)\n"
        f"if {failing!r}:\n"
        "    print('stub gprmax: simulated failure', file=sys.stderr)\n"
        "    raise SystemExit(3)\n"
        "with open(os.path.join(os.getcwd(), 'cylinder_Ascan_2D.h5'), 'wb') as fh:\n"
        "    fh.write(b'stub gprMax h5')\n"
        "print('stub gprMax: model complete')\n"
        "raise SystemExit(0)\n"
    )
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_gprmax_is_a_python_plus_executable_probe() -> None:
    spec = load_probe_specs()[16]
    assert spec.modules == ("gprMax",)
    assert spec.executables == ("gprmax",)
    assert spec.env_var == GPRMAX_ENV_VAR
    assert spec.kind == "python+executable"


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gprmax_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 16)
    probe = probe_target(target, load_probe_specs()[16], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "python+executable"
    assert "not located" in probe.detail


def test_probe_reports_found_with_stub_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gprmax_discovery(tmp_path, monkeypatch)
    stub = _write_stub_python(tmp_path / "python")
    monkeypatch.setenv(GPRMAX_ENV_VAR, str(stub))
    target = next(t for t in load_targets() if t.id == 16)
    probe = probe_target(target, load_probe_specs()[16], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path == str(stub)


# --- Adapter shape and absent-Python honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = GprMaxAdapter()
    assert adapter.name == "gprmax"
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


def test_absent_python_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gprmax_discovery(tmp_path, monkeypatch)
    assert discover_gprmax() is None
    assert gprmax_available() is False
    adapter = GprMaxAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "gprmax"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "gprmax_smoke_input.json").is_file()
    assert (tmp_path / "probe-run" / "cylinder_Ascan_2D.in").is_file()
    assert (tmp_path / "probe-run" / "extract_trace.py").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_gprmax_version"] == GPRMAX_VERSION
    assert evidence["source_pin"] == GPRMAX_COMMIT
    assert evidence["wheel_sha256"] == GPRMAX_WHEEL_SHA256


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gprmax_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = GprMaxAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gprmax_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="gprmax", readiness_level=2, reason="no dir"
    )
    result = GprMaxAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- First-principles reference (C5, no gprMax needed) ------------------------


def test_travel_time_reference_matches_first_principles_values() -> None:
    assert phase_velocity_m_per_s() == pytest.approx(122389758.47245947, rel=1e-12)
    assert phase_velocity_m_per_s() == pytest.approx(
        299792458.0 / math.sqrt(EPS_R), rel=1e-12
    )
    assert PHASE_VELOCITY_M_PER_S == pytest.approx(122389758.47245947, rel=1e-12)
    assert direct_travel_time_ns() == pytest.approx(0.32682473189945005, rel=1e-12)
    assert two_way_travel_time_ns() == pytest.approx(1.506587572744904, rel=1e-12)
    assert analytic_peak_time_difference_ns() == pytest.approx(
        ANALYTIC_DIFF_NS, rel=1e-12
    )
    assert default_input().analytic_peak_time_difference_ns == pytest.approx(
        ANALYTIC_DIFF_NS, rel=1e-12
    )


def test_input_file_text_follows_tutorial() -> None:
    text = input_file_text()
    assert "#domain_mode: TM" in text
    assert "#domain: 0.240 0.210 inf" in text
    assert "#material: 6 0 1 0 half_space" in text
    assert "#waveform: ricker 1 1.5e9 my_ricker" in text
    assert "#hertzian_dipole: z 0.100 0.170 inf my_ricker" in text
    assert "#rx: 0.140 0.170 inf" in text
    assert "#cylinder: 0.120 0.080 0 0.120 0.080 inf 0.010 pec" in text
    assert "#geometry_view" not in text


def test_input_file_text_matches_retained_evidence_input() -> None:
    assert RETAINED_INPUT.read_text(encoding="utf-8") == input_file_text()


def test_extract_trace_script_text_matches_retained_evidence_script() -> None:
    assert RETAINED_EXTRACT.read_text(encoding="utf-8") == extract_trace_script_text()


# --- Strict trace parser (C4, no gprMax needed) -------------------------------


def _valid_trace_record() -> dict:
    times = [i * DT_S * 1e9 for i in range(N_SAMPLES)]
    ez = [0.0] * N_SAMPLES
    ez[DIRECT_INDEX] = DIRECT_EZ
    ez[REFLECTED_INDEX] = REFLECTED_EZ
    return {
        "schema": "textlayout.gprmax-trace.v1",
        "gprmax_version": "4.0.2",
        "title": "A-scan from a metal cylinder buried in a dielectric half-space",
        "dt_s": DT_S,
        "iterations": N_SAMPLES,
        "times_ns": times,
        "ez": ez,
    }


def test_parser_reads_valid_trace_record() -> None:
    times, ez = parse_trace_record(_valid_trace_record())
    assert len(times) == N_SAMPLES
    assert len(ez) == N_SAMPLES
    assert times[0] == 0.0
    peaks = find_peaks(times, ez)
    assert peaks.direct_time_ns == pytest.approx(DIRECT_TIME_NS, rel=1e-12)
    assert peaks.direct_ez == pytest.approx(DIRECT_EZ, rel=1e-12)
    assert peaks.reflected_time_ns == pytest.approx(REFLECTED_TIME_NS, rel=1e-12)
    assert peaks.reflected_ez == pytest.approx(REFLECTED_EZ, rel=1e-12)
    assert peaks.observed_difference_ns == pytest.approx(
        DIRECT_TIME_NS, rel=1e-12
    )


def test_parser_rejects_wrong_schema() -> None:
    record = _valid_trace_record()
    record["schema"] = "textlayout.other.v1"
    with pytest.raises(ValueError, match="unexpected gprMax trace schema"):
        parse_trace_record(record)


def test_parser_rejects_wrong_version() -> None:
    record = _valid_trace_record()
    record["gprmax_version"] = "3.1.7"
    with pytest.raises(ValueError, match="unexpected gprMax trace version"):
        parse_trace_record(record)


def test_parser_rejects_wrong_length() -> None:
    record = _valid_trace_record()
    record["ez"] = record["ez"][:-1]
    with pytest.raises(ValueError, match="trace samples"):
        parse_trace_record(record)


def test_parser_rejects_non_finite_trace() -> None:
    record = _valid_trace_record()
    record["ez"][DIRECT_INDEX] = float("nan")
    with pytest.raises(ValueError, match="non-finite value"):
        parse_trace_record(record)


def test_parser_rejects_non_increasing_times() -> None:
    record = _valid_trace_record()
    record["times_ns"][10] = record["times_ns"][9]
    with pytest.raises(ValueError, match="not strictly increasing"):
        parse_trace_record(record)


def test_find_peaks_rejects_empty_window() -> None:
    times = [i * 0.01 for i in range(40)]
    ez = [0.0] * 40
    with pytest.raises(ValueError, match="no gprMax trace samples"):
        find_peaks(times, ez)


# --- Stub-Python execution path (C4, deterministic, no real gprMax) -----------


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub gprMax Python is a POSIX script; on Windows gprMax runs via WSL",
)
def test_stub_gprmax_execute_path_passes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gprmax_discovery(tmp_path, monkeypatch)
    stub = _write_stub_python(tmp_path / "python")
    monkeypatch.setenv(GPRMAX_ENV_VAR, str(stub))
    assert gprmax_available() is True
    adapter = GprMaxAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["rel_peak_time_difference_error"] == pytest.approx(
        REL_ERROR, rel=1e-6
    )
    assert result.extracted_quantities["direct_peak_time_ns"] == pytest.approx(
        DIRECT_TIME_NS, rel=1e-12
    )
    assert result.extracted_quantities["reflected_peak_time_ns"] == pytest.approx(
        REFLECTED_TIME_NS, rel=1e-12
    )
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.rel_peak_time_difference_error == pytest.approx(
        REL_ERROR, rel=1e-6
    )
    assert assessment.return_code == 0
    assert assessment.solver_success is True


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub gprMax Python is a POSIX script; on Windows gprMax runs via WSL",
)
def test_stub_gprmax_failing_run_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_gprmax_discovery(tmp_path, monkeypatch)
    stub = _write_stub_python(tmp_path / "python", failing=True)
    monkeypatch.setenv(GPRMAX_ENV_VAR, str(stub))
    adapter = GprMaxAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "return code 3" in result.reason
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = GprMaxAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.rel_peak_time_difference_error <= (
        GATE_MAX_REL_PEAK_TIME_DIFFERENCE_ERROR
    )
    assert assessment.direct_peak_time_ns == pytest.approx(
        DIRECT_TIME_NS, rel=1e-12
    )
    assert assessment.reflected_peak_time_ns == pytest.approx(
        REFLECTED_TIME_NS, rel=1e-12
    )
    assert assessment.analytic_peak_time_difference_ns == pytest.approx(
        ANALYTIC_DIFF_NS, rel=1e-12
    )
    assert assessment.rel_peak_time_difference_error == pytest.approx(
        REL_ERROR, rel=1e-12
    )


def test_parse_retained_trace_matches_run_record() -> None:
    trace = json.loads(RETAINED_TRACE.read_text(encoding="utf-8"))
    times, ez = parse_trace_record(trace)
    assert len(times) == N_SAMPLES
    peaks = find_peaks(times, ez)
    assert peaks.direct_time_ns == pytest.approx(DIRECT_TIME_NS, rel=1e-12)
    assert peaks.direct_ez == pytest.approx(DIRECT_EZ, rel=1e-12)
    assert peaks.reflected_time_ns == pytest.approx(REFLECTED_TIME_NS, rel=1e-12)
    assert peaks.reflected_ez == pytest.approx(REFLECTED_EZ, rel=1e-12)
    assert peaks.reflected_over_direct_amplitude == pytest.approx(
        0.4110409409972699, rel=1e-12
    )


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["rel_peak_time_difference_error"] = 0.5
    record["all_gates_pass"] = True
    assessment = assess_gprmax_run(record)
    assert assessment.all_gates_pass is False


# --- Live test (real gprMax; opt-in only) -------------------------------------


def test_live_gprmax_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the adapter against the real pinned gprMax 4.0.2, when present.

    Runs only with TEXTLAYOUT_GPRMAX_LIVE=1; skips (never fails) when
    the Python is absent.
    """

    if os.environ.get("TEXTLAYOUT_GPRMAX_LIVE") != "1":
        pytest.skip("live gprMax test needs TEXTLAYOUT_GPRMAX_LIVE=1")
    if not gprmax_available():
        pytest.skip("pinned gprMax 4.0.2 Python not discovered")
    adapter = GprMaxAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=1800)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["rel_peak_time_difference_error"] == pytest.approx(
        REL_ERROR, rel=1e-9
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
