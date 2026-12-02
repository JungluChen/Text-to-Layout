"""Elmer FEM typed adapter: absent-tool honesty, AnalyticalTest execution, reference.

The deterministic tests run without Elmer installed: they exercise the
missing-binary path, the strict stdout parser on canned solver output,
the first-principles analytic-parabola reference, and the adapter's run
path behind stub ElmerSolver/ElmerGrid binaries that write the pinned
comparison lines. The stubs are POSIX scripts, so the stub-execution
tests skip on Windows (where Elmer runs natively, not via WSL, but no
stub is provided). The live test runs the adapter against the real
pinned Elmer 26.2 install; it runs only with TEXTLAYOUT_ELMER_LIVE=1
and skips (never fails) when the binaries are absent.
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
from textlayout.solvers.elmer_adapter import (
    BEAM_GRD_SHA256,
    CASE_SIF_SHA256,
    ELMER_COMMIT,
    ELMER_ENV_VAR,
    ELMER_RELEASE,
    ELMER_TAG,
    ELMER_VERSION,
    EXPECTED_TEST_COUNT,
    GATE_MAX_REL_NORM_ERROR,
    GATE_MAX_REL_SOLUTION_RMS_ERROR,
    REFERENCE_NORM,
    ElmerAdapter,
    analytic_max_temperature,
    analytic_rms_continuous,
    analytic_rms_nodes,
    analytic_temperature,
    assess_elmer_run,
    beam_grd_text,
    case_sif_text,
    default_input,
    discover_elmer_grid,
    discover_elmer_solver,
    elmer_available,
    elmer_version,
    parse_elmer_stdout,
    parse_test_passed,
    startinfo_text,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/progress/evidence/2026-12-02-184417"
RETAINED_RUN = EVIDENCE / "elmer_run.json"
RETAINED_GRID = EVIDENCE / "beam.grd"
RETAINED_SIF = EVIDENCE / "case.sif"
RETAINED_STDOUT = EVIDENCE / "elmer.stdout.txt"

# Filled from the retained real run (see docs/integrations/elmer-fem.md).
NORM = 0.090834052
REF_NORM = 0.09083405
REL_NORM_ERROR = 2.185219e-08
SOLUTION_RMS = 0.090834052
REF_SOLUTION_RMS = 0.090834052
ANALYTIC_RMS_NODES = 0.09083405198492468


def _neutralize_elmer_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient Elmer discovery surface for hermetic tests.

    Elmer is discovered from ``TEXTLAYOUT_ELMER``, the repository
    ``.tools`` tree, PATH, and the ``$HOME/.cache/textlayout-elmer``
    install. All four are neutralized here; the hermetic tests below
    must not depend on an Elmer install that happens to be installed
    on the machine running the suite.
    """

    monkeypatch.delenv(ELMER_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path))
    # ``discover_elmer_solver`` also consults $HOME/.cache/textlayout-elmer;
    # point HOME at the empty tmp dir so a real install on the test machine
    # cannot leak into the hermetic tests (USERPROFILE covers Windows).
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``ElmerAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="ElmerProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _write_stub_binaries(bin_dir: Path, *, failing: bool = False) -> None:
    """Write stub ElmerSolver/ElmerGrid binaries for adapter tests.

    ``ElmerSolver --version`` prints the pinned version; a bare
    ``ElmerSolver`` run writes ``TEST.PASSED`` with ``1`` and prints
    the pinned reference-comparison lines (norm equal to the
    reference norm, solution RMS equal to the analytic RMS, zero
    error). A failing stub exits 3 on the bare run without writing
    ``TEST.PASSED``. ``ElmerGrid 1 2 beam`` creates ``beam/`` with a
    dummy ``mesh.header``.
    """

    solver_script = (
        f"#!{sys.executable}\n"
        '"""Stub ElmerSolver for adapter tests (never a real solve)."""\n'
        "import os\n"
        "import sys\n"
        "\n"
        "if '--version' in sys.argv or '-v' in sys.argv:\n"
        "    print('MAIN: Version: 26.2-test (Rev: stub)')\n"
        "    raise SystemExit(0)\n"
        f"if {failing!r}:\n"
        "    print('stub ElmerSolver: simulated failure', file=sys.stderr)\n"
        "    raise SystemExit(3)\n"
        "with open(os.path.join(os.getcwd(), 'TEST.PASSED'), 'w', encoding='utf-8') as fh:\n"
        "    fh.write('1\\n')\n"
        "print('CompareToReferenceSolution: Solver 1 PASSED:  Norm ='\n"
        "      '  9.08340500E-02  RefNorm =  9.08340500E-02')\n"
        "print('CompareToReferenceSolution: Relative Error to reference norm:'\n"
        "      '  0.000000E+00')\n"
        "print('CompareToReferenceSolution: Solver 1 PASSED:  Solution ='\n"
        "      '  9.08340520E-02  RefSolution =  9.08340520E-02')\n"
        "print('CompareToReferenceSolution: PASSED all 1 tests!')\n"
        "print('MAIN: ElmerSolver finished')\n"
        "raise SystemExit(0)\n"
    )
    grid_script = (
        f"#!{sys.executable}\n"
        '"""Stub ElmerGrid for adapter tests (never a real mesh)."""\n'
        "import os\n"
        "import sys\n"
        "\n"
        "mesh_dir = os.path.join(os.getcwd(), 'beam')\n"
        "os.makedirs(mesh_dir, exist_ok=True)\n"
        "with open(os.path.join(mesh_dir, 'mesh.header'), 'w', encoding='utf-8') as fh:\n"
        "    fh.write('stub ElmerGrid mesh header\\n')\n"
        "print('stub ElmerGrid: mesh written')\n"
        "raise SystemExit(0)\n"
    )
    for name, script in (("ElmerSolver", solver_script), ("ElmerGrid", grid_script)):
        path = bin_dir / name
        path.write_text(script, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_elmer_is_an_executable_probe() -> None:
    spec = load_probe_specs()[17]
    assert spec.modules == ()
    assert spec.executables == ("ElmerSolver", "ElmerGrid")
    assert spec.env_var == ELMER_ENV_VAR
    assert spec.kind == "executable"


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_elmer_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 17)
    probe = probe_target(target, load_probe_specs()[17], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "executable"
    assert "not located" in probe.detail


def test_probe_reports_found_with_stub_solver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_elmer_discovery(tmp_path, monkeypatch)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_stub_binaries(bin_dir)
    monkeypatch.setenv(ELMER_ENV_VAR, str(bin_dir / "ElmerSolver"))
    target = next(t for t in load_targets() if t.id == 17)
    probe = probe_target(target, load_probe_specs()[17], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path == str(bin_dir / "ElmerSolver")


# --- Adapter shape and absent-binary honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = ElmerAdapter()
    assert adapter.name == "elmer"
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


def test_absent_binaries_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_elmer_discovery(tmp_path, monkeypatch)
    assert discover_elmer_solver() is None
    assert discover_elmer_grid() is None
    assert elmer_available() is False
    adapter = ElmerAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "elmer"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "elmer_smoke_input.json").is_file()
    assert (tmp_path / "probe-run" / "beam.grd").is_file()
    assert (tmp_path / "probe-run" / "case.sif").is_file()
    assert (tmp_path / "probe-run" / "ELMERSOLVER_STARTINFO").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_elmer_version"] == ELMER_VERSION
    assert evidence["required_elmer_release"] == ELMER_RELEASE
    assert evidence["source_pin"] == ELMER_COMMIT


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_elmer_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = ElmerAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_elmer_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="elmer", readiness_level=2, reason="no dir"
    )
    result = ElmerAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- First-principles reference (C5, no Elmer needed) ------------------------


def test_analytic_parabola_matches_first_principles_values() -> None:
    assert analytic_temperature(0.0) == pytest.approx(0.0)
    assert analytic_temperature(1.0) == pytest.approx(0.0)
    assert analytic_temperature(0.5) == pytest.approx(0.125)
    assert analytic_max_temperature() == pytest.approx(0.125)
    assert analytic_rms_continuous() == pytest.approx(math.sqrt(1.0 / 120.0), rel=1e-12)
    assert analytic_rms_nodes() == pytest.approx(ANALYTIC_RMS_NODES, rel=1e-12)
    # The upstream Reference Norm is the discrete RMS of the analytic
    # parabola over the mesh nodes, to the eight digits recorded.
    assert REFERENCE_NORM == pytest.approx(analytic_rms_nodes(), rel=1e-7)
    assert default_input().reference_norm == pytest.approx(REFERENCE_NORM, rel=1e-12)
    assert default_input().analytic_rms_nodes == pytest.approx(
        ANALYTIC_RMS_NODES, rel=1e-12
    )
    assert default_input().elmer_release == ELMER_RELEASE
    assert default_input().elmer_tag == ELMER_TAG
    assert default_input().elmer_commit == ELMER_COMMIT


def test_input_texts_follow_upstream() -> None:
    assert "Element Divisions 1 = 100" in beam_grd_text()
    assert "Element Divisions 2 = 2" in beam_grd_text()
    assert "Subcell Sizes 1 = 1" in beam_grd_text()
    assert "Equation = \"HeatEq\"" in case_sif_text()
    assert "Heat Source = 1.0" in case_sif_text()
    assert "Reference Norm = Real 9.083405E-02" in case_sif_text()
    assert "Real MATC \"0.5*tx*(1-tx)\"" in case_sif_text()
    assert startinfo_text() == "case.sif\n"


def test_input_texts_match_retained_evidence_inputs() -> None:
    assert RETAINED_GRID.read_text(encoding="utf-8") == beam_grd_text()
    assert RETAINED_SIF.read_text(encoding="utf-8") == case_sif_text()


def test_input_hashes_match_pinned_values() -> None:
    import hashlib

    assert (
        hashlib.sha256(beam_grd_text().encode("utf-8")).hexdigest()
        == BEAM_GRD_SHA256
    )
    assert (
        hashlib.sha256(case_sif_text().encode("utf-8")).hexdigest()
        == CASE_SIF_SHA256
    )


# --- Strict stdout parser (C4, no Elmer needed) -------------------------------


def _valid_stdout() -> str:
    return (
        "MAIN: ElmerSolver started\n"
        "CompareToReferenceSolution: Solver 1 PASSED:  Norm =  9.08340500E-02"
        "  RefNorm =  9.08340500E-02\n"
        "CompareToReferenceSolution: Relative Error to reference norm:"
        "  0.000000E+00\n"
        "CompareToReferenceSolution: Solver 1 PASSED:  Solution =  9.08340520E-02"
        "  RefSolution =  9.08340520E-02\n"
        "CompareToReferenceSolution: PASSED all 1 tests!\n"
    )


def test_parser_reads_valid_stdout() -> None:
    comparison = parse_elmer_stdout(_valid_stdout())
    assert comparison.norm == pytest.approx(0.09083405, rel=1e-12)
    assert comparison.ref_norm == pytest.approx(REFERENCE_NORM, rel=1e-12)
    assert comparison.rel_norm_error == pytest.approx(0.0)
    assert comparison.solution_rms == pytest.approx(0.090834052, rel=1e-12)
    assert comparison.ref_solution_rms == pytest.approx(0.090834052, rel=1e-12)
    assert comparison.tests_passed_count == EXPECTED_TEST_COUNT


def test_parser_rejects_failed_norm_line() -> None:
    text = _valid_stdout().replace(
        "Solver 1 PASSED:  Norm", "Solver 1 FAILED:  Norm"
    )
    with pytest.raises(ValueError, match="FAILED the reference-norm"):
        parse_elmer_stdout(text)


def test_parser_rejects_failed_solution_line() -> None:
    text = _valid_stdout().replace(
        "Solver 1 PASSED:  Solution", "Solver 1 FAILED:  Solution"
    )
    with pytest.raises(ValueError, match="FAILED the reference-solution"):
        parse_elmer_stdout(text)


def test_parser_rejects_missing_lines() -> None:
    with pytest.raises(ValueError, match="no reference-norm PASSED line"):
        parse_elmer_stdout("MAIN: nothing here\n")
    with pytest.raises(ValueError, match="no reference-solution PASSED line"):
        parse_elmer_stdout(
            "CompareToReferenceSolution: Solver 1 PASSED:  Norm =  9.08340500E-02"
            "  RefNorm =  9.08340500E-02\n"
        )


def test_parse_test_passed(tmp_path: Path) -> None:
    passed = tmp_path / "TEST.PASSED"
    passed.write_text("1\n", encoding="utf-8")
    assert parse_test_passed(passed) is True
    passed.write_text("0\n", encoding="utf-8")
    assert parse_test_passed(passed) is False
    with pytest.raises(ValueError, match="unexpected content"):
        passed.write_text("2\n", encoding="utf-8")
        parse_test_passed(passed)
    with pytest.raises(ValueError, match="missing or unreadable"):
        parse_test_passed(tmp_path / "absent")


# --- Stub-binary execution path (C4, deterministic, no real Elmer) -----------


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub Elmer binaries are POSIX scripts",
)
def test_stub_elmer_execute_path_passes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_elmer_discovery(tmp_path, monkeypatch)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_stub_binaries(bin_dir)
    monkeypatch.setenv(ELMER_ENV_VAR, str(bin_dir / "ElmerSolver"))
    assert elmer_version() == ELMER_VERSION
    assert elmer_available() is True
    assert discover_elmer_grid() == str(bin_dir / "ElmerGrid")
    adapter = ElmerAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["test_passed"] is True
    assert result.extracted_quantities["rel_norm_error"] == pytest.approx(0.0)
    assert result.extracted_quantities["norm"] == pytest.approx(
        REFERENCE_NORM, rel=1e-12
    )
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.test_passed is True
    assert assessment.return_code == 0
    assert assessment.solver_success is True


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub Elmer binaries are POSIX scripts",
)
def test_stub_elmer_failing_run_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_elmer_discovery(tmp_path, monkeypatch)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_stub_binaries(bin_dir, failing=True)
    monkeypatch.setenv(ELMER_ENV_VAR, str(bin_dir / "ElmerSolver"))
    adapter = ElmerAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "return code 3" in result.reason
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = ElmerAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.test_passed is True
    assert assessment.rel_norm_error <= GATE_MAX_REL_NORM_ERROR
    assert assessment.rel_solution_rms_error <= GATE_MAX_REL_SOLUTION_RMS_ERROR
    assert assessment.norm == pytest.approx(NORM, rel=1e-12)
    assert assessment.reference_norm == pytest.approx(REF_NORM, rel=1e-12)
    assert assessment.rel_norm_error == pytest.approx(REL_NORM_ERROR, rel=1e-12)
    assert assessment.solution_rms == pytest.approx(SOLUTION_RMS, rel=1e-12)
    assert assessment.ref_solution_rms == pytest.approx(REF_SOLUTION_RMS, rel=1e-12)
    assert assessment.analytic_rms_nodes == pytest.approx(
        ANALYTIC_RMS_NODES, rel=1e-12
    )


def test_parse_retained_stdout_matches_run_record() -> None:
    comparison = parse_elmer_stdout(RETAINED_STDOUT.read_text(encoding="utf-8"))
    assert comparison.norm == pytest.approx(NORM, rel=1e-12)
    assert comparison.ref_norm == pytest.approx(REF_NORM, rel=1e-12)
    assert comparison.rel_norm_error == pytest.approx(REL_NORM_ERROR, rel=1e-12)
    assert comparison.solution_rms == pytest.approx(SOLUTION_RMS, rel=1e-12)
    assert comparison.ref_solution_rms == pytest.approx(REF_SOLUTION_RMS, rel=1e-12)
    assert comparison.tests_passed_count == EXPECTED_TEST_COUNT


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["rel_norm_error"] = 0.5
    record["all_gates_pass"] = True
    assessment = assess_elmer_run(record)
    assert assessment.all_gates_pass is False


# --- Live test (real Elmer; opt-in only) --------------------------------------


def test_live_elmer_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the adapter against the real pinned Elmer 26.2, when present.

    Runs only with TEXTLAYOUT_ELMER_LIVE=1; skips (never fails) when
    the binaries are absent.
    """

    if os.environ.get("TEXTLAYOUT_ELMER_LIVE") != "1":
        pytest.skip("live Elmer test needs TEXTLAYOUT_ELMER_LIVE=1")
    if not elmer_available():
        pytest.skip("pinned Elmer 26.2 binaries not discovered")
    adapter = ElmerAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["rel_norm_error"] == pytest.approx(
        REL_NORM_ERROR, rel=1e-9
    )
    assert result.extracted_quantities["norm"] == pytest.approx(NORM, rel=1e-9)
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
