"""FEniCS typed adapter: absent-tool honesty, Poisson execution, reference.

The deterministic tests run without FEniCS installed: they exercise the
missing-Python path, the strict solution parser on canned solver output,
the exact sine reference, and the adapter's run path behind a stub
FEniCS-capable Python that prints a canned solution record derived from
the exact values. The stub is a POSIX script, so the
stub-execution tests skip on Windows (where FEniCS runs via WSL, not
natively). The live test runs the adapter against the real pinned
FEniCS 0.11.0 Python; it runs only with TEXTLAYOUT_FENICS_LIVE=1
and skips (never fails) when the Python is absent.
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
from textlayout.solvers.fenics_adapter import (
    DEMO_POISSON_BLOB_SHA,
    EXACT_CENTER_VALUE,
    EXACT_L2_NORM,
    EXPECTED_CELLS,
    EXPECTED_DOFS,
    EXPECTED_VERTICES,
    FENICS_COMMIT,
    FENICS_CONDA_SHA256,
    FENICS_ENV_VAR,
    FENICS_VERSION,
    GATE_MAX_REL_CENTER_ERROR,
    GATE_MAX_REL_L2_ERROR,
    GATE_MAX_REL_L2_ERROR_NORM,
    NX,
    NY,
    FenicsAdapter,
    assess_fenics_run,
    default_input,
    discover_fenics,
    exact_center_value,
    exact_l2_norm,
    fenics_available,
    parse_fenics_stdout,
    parse_solution_record,
    poisson_script_text,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_RUN = ROOT / "docs/progress/evidence/2026-12-03-055019/fenics_run.json"
RETAINED_INPUT = ROOT / "docs/progress/evidence/2026-12-03-055019/poisson.py"
RETAINED_SOLUTION = (
    ROOT / "docs/progress/evidence/2026-12-03-055019/fenics_solution.json"
)

STUB_CENTER_VALUE = 0.9992
STUB_L2_NORM = 0.4988
STUB_L2_ERROR = 0.00041


def _neutralize_fenics_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient FEniCS discovery surface for hermetic tests.

    FEniCS is discovered from ``TEXTLAYOUT_FENICS``, the repository
    ``.tools`` tree, PATH, and the ``$HOME/.cache/textlayout-fenics``
    install record. All four are neutralized here; the hermetic tests
    below must not depend on a FEniCS install that happens to be
    installed on the machine running the suite.
    """

    monkeypatch.delenv(FENICS_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path))
    # ``discover_fenics`` also consults $HOME/.cache/textlayout-fenics;
    # point HOME at the empty tmp dir so a real install on the test machine
    # cannot leak into the hermetic tests (USERPROFILE covers Windows).
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``FenicsAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="FenicsProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _write_stub_python(path: Path, *, failing: bool = False) -> Path:
    """Write a stub FEniCS-capable Python for adapter tests.

    ``-c "import dolfinx; ..."`` prints the pinned version; a
    ``poisson.py`` run writes a canned ``fenics_solution.json`` whose
    centre value is the exact value shifted by -8e-4, inside the
    adapter gates. A failing stub exits 3 without writing the solution
    file.
    """

    script = (
        # Use the running interpreter as the shebang: the hermetic tests
        # neutralize PATH (so no real FEniCS can leak in), and
        # ``#!/usr/bin/env python3`` cannot resolve python3 under that
        # PATH, so the stub could never execute and fenics_available()
        # was always False in CI.
        f"#!{sys.executable}\n"
        '"""Stub FEniCS Python for adapter tests (never a real solve)."""\n'
        "import json\n"
        "import os\n"
        "import sys\n"
        "\n"
        f"CENTER = {STUB_CENTER_VALUE!r}\n"
        f"L2 = {STUB_L2_NORM!r}\n"
        f"L2_ERROR = {STUB_L2_ERROR!r}\n"
        "if '-c' in sys.argv:\n"
        "    print('0.11.0')\n"
        "    raise SystemExit(0)\n"
        f"if {failing!r}:\n"
        "    print('stub fenics: simulated failure', file=sys.stderr)\n"
        "    raise SystemExit(3)\n"
        "rel_center = abs(CENTER - 1.0) / 1.0\n"
        "rel_l2 = abs(L2 - 0.5) / 0.5\n"
        "rel_l2_norm = L2_ERROR / 0.5\n"
        "with open(os.path.join(os.getcwd(), 'fenics_solution.json'),\n"
        "            'w', encoding='utf-8') as fh:\n"
        "    json.dump({\n"
        "        'schema': 'textlayout.fenics-solution.v1',\n"
        "        'solver': 'dolfinx',\n"
        "        'dolfinx_version': '0.11.0',\n"
        "        'case': 'stub',\n"
        "        'mesh': {'nx': 32, 'ny': 32, 'cells': 2048, 'vertices': 1089},\n"
        "        'dofs': 1089,\n"
        "        'center_value': CENTER,\n"
        "        'exact_center_value': 1.0,\n"
        "        'rel_center_error': rel_center,\n"
        "        'l2_norm': L2,\n"
        "        'exact_l2_norm': 0.5,\n"
        "        'rel_l2_error': rel_l2,\n"
        "        'l2_error': L2_ERROR,\n"
        "        'rel_l2_error_norm': rel_l2_norm,\n"
        "        'return_code': 0,\n"
        "        'solver_success': True,\n"
        "        'runtime_seconds': 0.05,\n"
        "    }, fh, indent=2)\n"
        "    fh.write('\\n')\n"
        "print('fenics:, 2048, 1089, 1089, {}, {}, {}, {}, {}'.format(\n"
        "    repr(CENTER), repr(L2), repr(L2_ERROR), repr(rel_center), repr(rel_l2)))\n"
        "raise SystemExit(0)\n"
    )
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_fenics_is_a_python_plus_executable_probe() -> None:
    spec = load_probe_specs()[20]
    assert spec.modules == ("dolfinx", "dolfin")
    assert spec.executables == ("fenicsx",)
    assert spec.env_var == FENICS_ENV_VAR
    assert spec.kind == "python+executable"


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fenics_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 20)
    probe = probe_target(target, load_probe_specs()[20], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "python+executable"
    assert "not located" in probe.detail


def test_probe_reports_found_with_stub_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fenics_discovery(tmp_path, monkeypatch)
    stub = _write_stub_python(tmp_path / "python")
    monkeypatch.setenv(FENICS_ENV_VAR, str(stub))
    target = next(t for t in load_targets() if t.id == 20)
    probe = probe_target(target, load_probe_specs()[20], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path == str(stub)


# --- Adapter shape and absent-Python honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = FenicsAdapter()
    assert adapter.name == "fenics"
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
    _neutralize_fenics_discovery(tmp_path, monkeypatch)
    assert discover_fenics() is None
    assert fenics_available() is False
    adapter = FenicsAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "fenics"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "fenics_smoke_input.json").is_file()
    assert (tmp_path / "probe-run" / "poisson.py").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_fenics_version"] == FENICS_VERSION
    assert evidence["source_pin"] == FENICS_COMMIT
    assert evidence["conda_sha256"] == FENICS_CONDA_SHA256


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fenics_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = FenicsAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fenics_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="fenics", readiness_level=2, reason="no dir"
    )
    result = FenicsAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact sine reference (C5, no FEniCS needed) ------------------------------


def test_exact_reference_matches_first_principles_values() -> None:
    assert exact_center_value() == 1.0
    assert exact_l2_norm() == 0.5
    assert EXACT_CENTER_VALUE == 1.0
    assert EXACT_L2_NORM == 0.5
    assert default_input().exact_center_value == 1.0
    assert default_input().exact_l2_norm == 0.5
    assert default_input().fenics_commit == FENICS_COMMIT
    assert default_input().expected_cells == EXPECTED_CELLS
    assert default_input().expected_vertices == EXPECTED_VERTICES
    assert default_input().expected_dofs == EXPECTED_DOFS
    # Independent Simpson quadrature of sin^2(pi*x)*sin^2(pi*y) over the
    # unit square agrees with the closed-form L2 norm 0.5.
    n = 200
    h = 1.0 / n

    def simpson_1d() -> float:
        total = math.sin(0.0) ** 2 + math.sin(math.pi) ** 2
        for i in range(1, n):
            weight = 4.0 if i % 2 == 1 else 2.0
            total += weight * math.sin(math.pi * i * h) ** 2
        return total * h / 3.0

    one_d = simpson_1d()
    assert one_d == pytest.approx(0.5, rel=1e-9)
    assert math.sqrt(one_d * one_d) == pytest.approx(0.5, rel=1e-9)


def test_poisson_script_text_follows_demo() -> None:
    text = poisson_script_text()
    assert f"NX = {NX}" in text
    assert f"NY = {NY}" in text
    assert "create_unit_square" in text
    assert "LinearProblem" in text
    assert '"ksp_type": "preonly"' in text
    assert '"pc_type": "lu"' in text
    assert "fenics_solution.json" in text
    assert "sin(pi" in text
    assert DEMO_POISSON_BLOB_SHA in text


def test_poisson_script_text_matches_retained_evidence_input() -> None:
    assert RETAINED_INPUT.read_text(encoding="utf-8") == poisson_script_text()


# --- Strict solution parser (C4, no FEniCS needed) ----------------------------


def _valid_solution_record() -> dict:
    return {
        "schema": "textlayout.fenics-solution.v1",
        "solver": "dolfinx",
        "dolfinx_version": "0.11.0",
        "case": "stub",
        "mesh": {"nx": 32, "ny": 32, "cells": 2048, "vertices": 1089},
        "dofs": 1089,
        "center_value": 0.9991971965178037,
        "exact_center_value": 1.0,
        "rel_center_error": 0.0008028034821963015,
        "l2_norm": 0.49879712256563274,
        "exact_l2_norm": 0.5,
        "rel_l2_error": 0.002405754868734511,
        "l2_error": 0.0004073877941059859,
        "rel_l2_error_norm": 0.0008147755882119718,
        "return_code": 0,
        "solver_success": True,
        "runtime_seconds": 0.05,
    }


def test_parser_reads_valid_solution_record() -> None:
    solution = parse_solution_record(_valid_solution_record())
    assert solution.cells == EXPECTED_CELLS
    assert solution.vertices == EXPECTED_VERTICES
    assert solution.dofs == EXPECTED_DOFS
    assert solution.center_value == pytest.approx(0.9991971965178037, rel=1e-12)
    assert solution.l2_norm == pytest.approx(0.49879712256563274, rel=1e-12)


def test_parser_rejects_wrong_schema() -> None:
    record = _valid_solution_record()
    record["schema"] = "textlayout.other.v1"
    with pytest.raises(ValueError, match="unexpected FEniCS solution schema"):
        parse_solution_record(record)


def test_parser_rejects_wrong_cells() -> None:
    record = _valid_solution_record()
    record["mesh"] = {"nx": 32, "ny": 32, "cells": 512, "vertices": 1089}
    with pytest.raises(ValueError, match="cells are 512"):
        parse_solution_record(record)


def test_parser_rejects_inconsistent_rel_error() -> None:
    record = _valid_solution_record()
    record["rel_center_error"] = 0.5
    with pytest.raises(ValueError, match="rel_center_error does not match"):
        parse_solution_record(record)


def test_parser_reads_valid_stdout_line() -> None:
    stdout = parse_fenics_stdout(
        "fenics:, 2048, 1089, 1089, 0.9991971965178037, 0.49879712256563274, "
        "0.0004073877941059859, 0.0008028034821963015, 0.002405754868734511\n"
    )
    assert stdout.cells == EXPECTED_CELLS
    assert stdout.center_value == pytest.approx(0.9991971965178037, rel=1e-12)
    assert stdout.rel_l2_error == pytest.approx(0.002405754868734511, rel=1e-12)


def test_parser_rejects_missing_stdout_line() -> None:
    with pytest.raises(ValueError, match="no 'fenics:' line"):
        parse_fenics_stdout("nothing here\n")


# --- Stub-Python execution path (C4, deterministic, no real FEniCS) -----------


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub FEniCS Python is a POSIX script; on Windows FEniCS runs via WSL",
)
def test_stub_fenics_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fenics_discovery(tmp_path, monkeypatch)
    stub = _write_stub_python(tmp_path / "python")
    monkeypatch.setenv(FENICS_ENV_VAR, str(stub))
    assert fenics_available() is True
    adapter = FenicsAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["rel_center_error"] == pytest.approx(
        8e-4, rel=1e-6
    )
    assert result.extracted_quantities["center_value"] == pytest.approx(
        STUB_CENTER_VALUE, rel=1e-12
    )
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.rel_center_error == pytest.approx(8e-4, rel=1e-6)
    assert assessment.return_code == 0
    assert assessment.solver_success is True


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub FEniCS Python is a POSIX script; on Windows FEniCS runs via WSL",
)
def test_stub_fenics_failing_run_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_fenics_discovery(tmp_path, monkeypatch)
    stub = _write_stub_python(tmp_path / "python", failing=True)
    monkeypatch.setenv(FENICS_ENV_VAR, str(stub))
    adapter = FenicsAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "return code 3" in result.reason
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = FenicsAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.rel_center_error <= GATE_MAX_REL_CENTER_ERROR
    assert assessment.rel_l2_error <= GATE_MAX_REL_L2_ERROR
    assert assessment.rel_l2_error_norm <= GATE_MAX_REL_L2_ERROR_NORM
    assert assessment.center_value == pytest.approx(0.9991971965178037, rel=1e-12)
    assert assessment.l2_norm == pytest.approx(0.49879712256563274, rel=1e-12)
    assert assessment.cells == EXPECTED_CELLS
    assert assessment.vertices == EXPECTED_VERTICES
    assert assessment.dofs == EXPECTED_DOFS


def test_parse_retained_solution_matches_run_record() -> None:
    import json

    solution = parse_solution_record(
        json.loads(RETAINED_SOLUTION.read_text(encoding="utf-8"))
    )
    assert solution.center_value == pytest.approx(0.9991971965178037, rel=1e-12)
    assert solution.l2_norm == pytest.approx(0.49879712256563274, rel=1e-12)
    assert solution.l2_error == pytest.approx(0.0004073877941059859, rel=1e-12)


def test_assess_rejects_tampered_gate_flag() -> None:
    import json

    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["rel_center_error"] = 0.5
    record["all_gates_pass"] = True
    assessment = assess_fenics_run(record)
    assert assessment.all_gates_pass is False


# --- Live test (real FEniCS; opt-in only) -------------------------------------


def test_live_fenics_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the adapter against the real pinned FEniCS 0.11.0, when present.

    Runs only with TEXTLAYOUT_FENICS_LIVE=1; skips (never fails) when
    the Python is absent.
    """

    if os.environ.get("TEXTLAYOUT_FENICS_LIVE") != "1":
        pytest.skip("live FEniCS test needs TEXTLAYOUT_FENICS_LIVE=1")
    if not fenics_available():
        pytest.skip("pinned FEniCS 0.11.0 Python not discovered")
    adapter = FenicsAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["center_value"] == pytest.approx(
        exact_center_value(), rel=GATE_MAX_REL_CENTER_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
