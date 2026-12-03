"""scikit-rf typed adapter: absent-tool honesty, line/short execution, reference.

The deterministic tests run without scikit-rf installed: they exercise
the missing-Python path, the strict solution parser on canned solver
output, the exact transmission-line reference, and the adapter's run
path behind a stub scikit-rf-capable Python that prints a canned
solution record derived from the exact values. The stub is a POSIX
script, so the stub-execution tests skip on Windows. The live test
runs the adapter against the real pinned scikit-rf 2.3.0 Python; it
runs only with TEXTLAYOUT_SCIKIT_RF_LIVE=1 and skips (never fails)
when the Python is absent.
"""

from __future__ import annotations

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
from textlayout.solvers.skrf_adapter import (
    EXACT_S21_PHASE_DEG,
    EXACT_SHORT_S11_PHASE_DEG,
    F0_INDEX,
    GATE_MAX_S11_MAG,
    GATE_MAX_S21_MAG_ERROR,
    GATE_MAX_S21_PHASE_ERROR_DEG,
    GATE_MAX_SHORT_S11_MAG_ERROR,
    GATE_MAX_SHORT_S11_PHASE_ERROR_DEG,
    LENGTH_EIGHTH_M,
    LENGTH_QW_M,
    MEDIA_TUTORIAL_BLOB_SHA,
    NPOINTS,
    SKRF_COMMIT,
    SKRF_ENV_VAR,
    SKRF_VERSION,
    SKRF_WHEEL_SHA256,
    SkrfAdapter,
    assess_skrf_run,
    default_input,
    discover_skrf,
    exact_beta_length_eighth,
    exact_beta_length_qw,
    exact_s21,
    exact_short_s11,
    parse_solution_record,
    parse_skrf_stdout,
    parse_touchstone_ma,
    skrf_available,
    skrf_script_text,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-03-062041"
RETAINED_RUN = EVIDENCE_DIR / "skrf_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "skrf_probe.py"
RETAINED_SOLUTION = EVIDENCE_DIR / "skrf_solution.json"
RETAINED_LINE_S2P = EVIDENCE_DIR / "line.s2p"
RETAINED_SHORT_S1P = EVIDENCE_DIR / "dshort.s1p"

STUB_S11 = (1e-10, 0.0)
STUB_S21 = (6.123233995736766e-17, -0.9999999995)
STUB_S11_SHORT = (-1.7938038903913487e-16, 0.9999999995)


def _neutralize_skrf_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient scikit-rf discovery surface for hermetic tests.

    scikit-rf is discovered from ``TEXTLAYOUT_SCIKIT_RF``, the
    repository ``.tools`` tree, PATH, and the
    ``$HOME/.cache/textlayout-scikit-rf`` install record. All four are
    neutralized here; the hermetic tests below must not depend on a
    scikit-rf install that happens to be installed on the machine
    running the suite.
    """

    monkeypatch.delenv(SKRF_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path))
    # ``discover_skrf`` also consults $HOME/.cache/textlayout-scikit-rf;
    # point HOME at the empty tmp dir so a real install on the test machine
    # cannot leak into the hermetic tests (USERPROFILE covers Windows).
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``SkrfAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="SkrfProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _write_stub_python(path: Path, *, failing: bool = False) -> Path:
    """Write a stub scikit-rf-capable Python for adapter tests.

    ``-c "import skrf; ..."`` prints the pinned version; a
    ``skrf_probe.py`` run writes a canned ``skrf_solution.json``
    whose S-parameters sit just inside the adapter gates, the
    matching Touchstone files, and one ``skrf:`` line. A failing
    stub exits 3 without writing the solution file.
    """

    script = (
        # Use the running interpreter as the shebang: the hermetic tests
        # neutralize PATH (so no real scikit-rf can leak in), and
        # ``#!/usr/bin/env python3`` cannot resolve python3 under that
        # PATH, so the stub could never execute and skrf_available()
        # was always False in CI.
        f"#!{sys.executable}\n"
        '"""Stub scikit-rf Python for adapter tests (never a real solve)."""\n'
        "import json\n"
        "import math\n"
        "import os\n"
        "import sys\n"
        "\n"
        f"S11 = {STUB_S11!r}\n"
        f"S21 = {STUB_S21!r}\n"
        f"S11_SHORT = {STUB_S11_SHORT!r}\n"
        "if '-c' in sys.argv:\n"
        "    print('2.3.0')\n"
        "    raise SystemExit(0)\n"
        f"if {failing!r}:\n"
        "    print('stub skrf: simulated failure', file=sys.stderr)\n"
        "    raise SystemExit(3)\n"
        "s11 = complex(*S11)\n"
        "s21 = complex(*S21)\n"
        "s11_short = complex(*S11_SHORT)\n"
        "s11_mag = abs(s11)\n"
        "s21_mag = abs(s21)\n"
        "s21_phase = math.degrees(math.atan2(s21.imag, s21.real))\n"
        "short_mag = abs(s11_short)\n"
        "short_phase = math.degrees(math.atan2(s11_short.imag, s11_short.real))\n"
        "with open(os.path.join(os.getcwd(), 'skrf_solution.json'),\n"
        "            'w', encoding='utf-8') as fh:\n"
        "    json.dump({\n"
        "        'schema': 'textlayout.skrf-solution.v1',\n"
        "        'solver': 'skrf',\n"
        "        'skrf_version': '2.3.0',\n"
        "        'case': 'stub',\n"
        "        'frequency': {'start_ghz': 1.0, 'stop_ghz': 10.0,\n"
        "                      'npoints': 901, 'f0_ghz': 5.0, 'f0_index': 400},\n"
        "        'line': {'length_m': 299792458.0 / (4 * 5e9),\n"
        "                 's11': {'real': s11.real, 'imag': s11.imag},\n"
        "                 's21': {'real': s21.real, 'imag': s21.imag},\n"
        "                 's11_mag': s11_mag, 's21_mag': s21_mag,\n"
        "                 's21_phase_deg': s21_phase,\n"
        "                 'exact_s11': {'real': 0.0, 'imag': 0.0},\n"
        "                 'exact_s21': {'real': 0.0, 'imag': -1.0},\n"
        "                 'exact_s21_phase_deg': -90.0,\n"
        "                 'max_s11_mag': s11_mag,\n"
        "                 'max_s21_mag_error': abs(s21_mag - 1.0)},\n"
        "        'delay_short': {'length_m': 299792458.0 / (8 * 5e9),\n"
        "                      's11': {'real': s11_short.real, 'imag': s11_short.imag},\n"
        "                      's11_mag': short_mag, 's11_phase_deg': short_phase,\n"
        "                      'exact_s11': {'real': 0.0, 'imag': 1.0},\n"
        "                      'exact_s11_phase_deg': 90.0,\n"
        "                      'max_s11_mag_error': abs(short_mag - 1.0)},\n"
        "        'return_code': 0,\n"
        "        'solver_success': True,\n"
        "        'runtime_seconds': 0.05,\n"
        "    }, fh, indent=2)\n"
        "    fh.write('\\n')\n"
        "with open(os.path.join(os.getcwd(), 'line.s2p'),\n"
        "            'w', encoding='utf-8') as fh:\n"
        "    fh.write('# GHz S MA R 50.0 \\n')\n"
        "    fh.write('5.0 {} {} {} {} {} {} {} {}\\n'.format(\n"
        "        repr(s11_mag), repr(math.degrees(math.atan2(s11.imag, s11.real))),\n"
        "        repr(s21_mag), repr(s21_phase), repr(s21_mag), repr(s21_phase),\n"
        "        repr(s11_mag), repr(math.degrees(math.atan2(s11.imag, s11.real)))))\n"
        "with open(os.path.join(os.getcwd(), 'dshort.s1p'),\n"
        "            'w', encoding='utf-8') as fh:\n"
        "    fh.write('# GHz S MA R 50.0 \\n')\n"
        "    fh.write('5.0 {} {}\\n'.format(repr(short_mag), repr(short_phase)))\n"
        "print('skrf:, {}, {}, {}, {}, {}, {}, {}'.format(\n"
        "    repr(s11.real), repr(s11.imag), repr(s21.real), repr(s21.imag),\n"
        "    repr(s11_short.real), repr(s11_short.imag), repr(0.05)))\n"
        "raise SystemExit(0)\n"
    )
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_skrf_is_a_python_plus_executable_probe() -> None:
    spec = load_probe_specs()[21]
    assert spec.modules == ("skrf",)
    assert spec.executables == ("skrf",)
    assert spec.env_var == SKRF_ENV_VAR
    assert spec.kind == "python+executable"


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_skrf_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 21)
    probe = probe_target(target, load_probe_specs()[21], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "python+executable"
    assert "not located" in probe.detail


def test_probe_reports_found_with_stub_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_skrf_discovery(tmp_path, monkeypatch)
    stub = _write_stub_python(tmp_path / "python")
    monkeypatch.setenv(SKRF_ENV_VAR, str(stub))
    target = next(t for t in load_targets() if t.id == 21)
    probe = probe_target(target, load_probe_specs()[21], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path == str(stub)


# --- Adapter shape and absent-Python honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = SkrfAdapter()
    assert adapter.name == "skrf"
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
    _neutralize_skrf_discovery(tmp_path, monkeypatch)
    assert discover_skrf() is None
    assert skrf_available() is False
    adapter = SkrfAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "skrf"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "skrf_smoke_input.json").is_file()
    assert (tmp_path / "probe-run" / "skrf_probe.py").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_skrf_version"] == SKRF_VERSION
    assert evidence["source_pin"] == SKRF_COMMIT
    assert evidence["wheel_sha256"] == SKRF_WHEEL_SHA256


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_skrf_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = SkrfAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_skrf_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="skrf", readiness_level=2, reason="no dir"
    )
    result = SkrfAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact transmission-line reference (C5, no scikit-rf needed) -------------


def test_exact_reference_matches_first_principles_values() -> None:
    assert exact_beta_length_qw() == math.pi / 2
    assert exact_beta_length_eighth() == math.pi / 4
    assert exact_s21() == pytest.approx(-1j)
    assert exact_short_s11() == pytest.approx(1j)
    assert EXACT_S21_PHASE_DEG == -90.0
    assert EXACT_SHORT_S11_PHASE_DEG == 90.0
    assert default_input().skrf_commit == SKRF_COMMIT
    assert default_input().length_qw_m == LENGTH_QW_M
    assert default_input().length_eighth_m == LENGTH_EIGHTH_M
    assert default_input().f0_index == F0_INDEX
    assert default_input().npoints == NPOINTS
    # Independent re-derivation: beta*l at 5 GHz from c and f0 alone.
    c = 299792458.0
    f0 = 5e9
    beta = 2 * math.pi * f0 / c
    assert beta * (c / (4 * f0)) == pytest.approx(math.pi / 2)
    assert beta * (c / (8 * f0)) == pytest.approx(math.pi / 4)
    # Matched line: S21 = exp(-j*beta*l); shorted stub: S11 = -exp(-2j*beta*l).
    assert complex(math.cos(-math.pi / 2), math.sin(-math.pi / 2)) == pytest.approx(-1j)
    assert -complex(math.cos(-math.pi / 2), math.sin(-math.pi / 2)) == pytest.approx(1j)


def test_skrf_script_text_follows_tutorial() -> None:
    text = skrf_script_text()
    assert "DefinedGammaZ0" in text
    assert "media.line" in text
    assert "delay_short" in text
    assert "write_touchstone" in text
    assert "skrf_solution.json" in text
    assert "F0_HZ = 5e9" in text
    assert MEDIA_TUTORIAL_BLOB_SHA in text


def test_skrf_script_text_matches_retained_evidence_input() -> None:
    assert RETAINED_INPUT.read_text(encoding="utf-8") == skrf_script_text()


# --- Strict solution parser (C4, no scikit-rf needed) ------------------------


def _valid_solution_record() -> dict:
    return {
        "schema": "textlayout.skrf-solution.v1",
        "solver": "skrf",
        "skrf_version": "2.3.0",
        "case": "stub",
        "frequency": {
            "start_ghz": 1.0,
            "stop_ghz": 10.0,
            "npoints": 901,
            "f0_ghz": 5.0,
            "f0_index": 400,
        },
        "line": {
            "length_m": 0.0149896229,
            "s11": {"real": 0.0, "imag": 0.0},
            "s21": {"real": 6.123233995736766e-17, "imag": -1.0},
            "s11_mag": 0.0,
            "s21_mag": 1.0,
            "s21_phase_deg": -90.0,
            "exact_s11": {"real": 0.0, "imag": 0.0},
            "exact_s21": {"real": 0.0, "imag": -1.0},
            "exact_s21_phase_deg": -90.0,
            "max_s11_mag": 0.0,
            "max_s21_mag_error": 2.220446049250313e-16,
        },
        "delay_short": {
            "length_m": 0.00749481145,
            "s11": {"real": -1.7938038903913487e-16, "imag": 1.0},
            "s11_mag": 1.0,
            "s11_phase_deg": 90.00000000000001,
            "exact_s11": {"real": 0.0, "imag": 1.0},
            "exact_s11_phase_deg": 90.0,
            "max_s11_mag_error": 3.3306690738754696e-16,
        },
        "return_code": 0,
        "solver_success": True,
        "runtime_seconds": 0.05,
    }


def test_parser_reads_valid_solution_record() -> None:
    solution = parse_solution_record(_valid_solution_record())
    assert solution.s11_mag == 0.0
    assert solution.s21_mag == pytest.approx(1.0, rel=1e-12)
    assert solution.s21_phase_deg == pytest.approx(-90.0, abs=1e-12)
    assert solution.s11_short_mag == pytest.approx(1.0, rel=1e-12)
    assert solution.s11_short_phase_deg == pytest.approx(90.0, abs=1e-12)
    assert solution.max_s21_mag_error == pytest.approx(2.220446049250313e-16, rel=1e-12)


def test_parser_rejects_wrong_schema() -> None:
    record = _valid_solution_record()
    record["schema"] = "textlayout.other.v1"
    with pytest.raises(ValueError, match="unexpected scikit-rf solution schema"):
        parse_solution_record(record)


def test_parser_rejects_wrong_frequency_grid() -> None:
    record = _valid_solution_record()
    record["frequency"]["npoints"] = 101
    with pytest.raises(ValueError, match="frequency grid is not the smoke case"):
        parse_solution_record(record)


def test_parser_rejects_inconsistent_magnitude() -> None:
    record = _valid_solution_record()
    record["line"]["s11_mag"] = 0.5
    with pytest.raises(ValueError, match="magnitudes do not match"):
        parse_solution_record(record)


def test_parser_reads_valid_stdout_line() -> None:
    stdout = parse_skrf_stdout(
        "skrf:, 0.0, 0.0, 6.123233995736766e-17, -1.0, "
        "-1.7938038903913487e-16, 1.0, 0.33909205000009024\n"
    )
    assert stdout.s11_real == 0.0
    assert stdout.s21_imag == pytest.approx(-1.0, rel=1e-12)
    assert stdout.s11_short_imag == pytest.approx(1.0, rel=1e-12)
    assert stdout.runtime_seconds == pytest.approx(0.33909205000009024, rel=1e-12)


def test_parser_rejects_missing_stdout_line() -> None:
    with pytest.raises(ValueError, match="no 'skrf:' line"):
        parse_skrf_stdout("nothing here\n")


def test_touchstone_parser_reads_retained_files() -> None:
    line = parse_touchstone_ma(RETAINED_LINE_S2P, 5.0)
    assert line.s11_mag == 0.0
    assert line.s21_mag == pytest.approx(1.0, rel=1e-12)
    assert line.s21_phase_deg == pytest.approx(-90.0, abs=1e-12)
    short = parse_touchstone_ma(RETAINED_SHORT_S1P, 5.0)
    assert short.s11_mag == pytest.approx(1.0, rel=1e-12)
    assert short.s11_phase_deg == pytest.approx(90.00000000000001, abs=1e-12)
    assert short.s21_mag is None


def test_touchstone_parser_rejects_missing_frequency(
    tmp_path: Path,
) -> None:
    path = tmp_path / "line.s2p"
    path.write_text("# GHz S MA R 50.0 \n1.0 0.0 0.0 1.0 -18.0 1.0 -18.0 0.0 0.0\n")
    with pytest.raises(ValueError, match="no 5.0 GHz row"):
        parse_touchstone_ma(path, 5.0)


# --- Stub-Python execution path (C4, deterministic, no real scikit-rf) -------


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub scikit-rf Python is a POSIX script; on Windows scikit-rf runs via pip",
)
def test_stub_skrf_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_skrf_discovery(tmp_path, monkeypatch)
    stub = _write_stub_python(tmp_path / "python")
    monkeypatch.setenv(SKRF_ENV_VAR, str(stub))
    assert skrf_available() is True
    adapter = SkrfAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["s11_mag"] == pytest.approx(1e-10, rel=1e-6)
    assert result.extracted_quantities["s21_mag"] == pytest.approx(
        0.9999999995, rel=1e-9
    )
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.s21_mag == pytest.approx(0.9999999995, rel=1e-9)
    assert assessment.return_code == 0
    assert assessment.solver_success is True


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub scikit-rf Python is a POSIX script; on Windows scikit-rf runs via pip",
)
def test_stub_skrf_failing_run_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_skrf_discovery(tmp_path, monkeypatch)
    stub = _write_stub_python(tmp_path / "python", failing=True)
    monkeypatch.setenv(SKRF_ENV_VAR, str(stub))
    adapter = SkrfAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "return code 3" in result.reason
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = SkrfAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.s11_mag <= GATE_MAX_S11_MAG
    assert abs(assessment.s21_mag - 1.0) <= GATE_MAX_S21_MAG_ERROR
    assert abs(assessment.s21_phase_deg - EXACT_S21_PHASE_DEG) <= GATE_MAX_S21_PHASE_ERROR_DEG
    assert abs(assessment.s11_short_mag - 1.0) <= GATE_MAX_SHORT_S11_MAG_ERROR
    assert (
        abs(assessment.s11_short_phase_deg - EXACT_SHORT_S11_PHASE_DEG)
        <= GATE_MAX_SHORT_S11_PHASE_ERROR_DEG
    )
    assert assessment.s21_mag == pytest.approx(1.0, rel=1e-12)
    assert assessment.s21_phase_deg == pytest.approx(-90.0, abs=1e-12)
    assert assessment.s11_short_mag == pytest.approx(1.0, rel=1e-12)


def test_parse_retained_solution_matches_run_record() -> None:
    import json

    solution = parse_solution_record(
        json.loads(RETAINED_SOLUTION.read_text(encoding="utf-8"))
    )
    assert solution.s11_mag == 0.0
    assert solution.s21_mag == pytest.approx(1.0, rel=1e-12)
    assert solution.s21_phase_deg == pytest.approx(-90.0, abs=1e-12)
    assert solution.s11_short_mag == pytest.approx(1.0, rel=1e-12)
    assert solution.max_s21_mag_error == pytest.approx(2.220446049250313e-16, rel=1e-12)


def test_assess_rejects_tampered_gate_flag() -> None:
    import json

    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["s11_mag"] = 0.5
    record["all_gates_pass"] = True
    assessment = assess_skrf_run(record)
    assert assessment.all_gates_pass is False


# --- Live test (real scikit-rf; opt-in only) ---------------------------------


def test_live_skrf_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the adapter against the real pinned scikit-rf 2.3.0, when present.

    Runs only with TEXTLAYOUT_SCIKIT_RF_LIVE=1; skips (never fails) when
    the Python is absent.
    """

    if os.environ.get("TEXTLAYOUT_SCIKIT_RF_LIVE") != "1":
        pytest.skip("live scikit-rf test needs TEXTLAYOUT_SCIKIT_RF_LIVE=1")
    if not skrf_available():
        pytest.skip("pinned scikit-rf 2.3.0 Python not discovered")
    adapter = SkrfAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["s21_mag"] == pytest.approx(
        1.0, rel=GATE_MAX_S21_MAG_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
