"""MFEM typed adapter: absent-tool honesty, ex1 execution, comparison.

The deterministic tests run without MFEM installed: they exercise the
missing-binary path, the strict stdout parser on canned solver
output, the independent mesh / grid-function parsers on a small
synthetic mesh, the first-principles Fourier-series reference, and
the adapter's run path behind a stub ``ex1`` binary that writes a
full 129 x 129 refined mesh with analytic solution values. The stub
is a POSIX script, so the stub-execution tests skip on Windows
(where MFEM runs natively, not via WSL, but no stub is provided).
The live test runs the adapter against the real pinned MFEM 4.10
install; it runs only with TEXTLAYOUT_MFEM_LIVE=1 and skips (never
fails) when the binary is absent.
"""

from __future__ import annotations

import json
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
from textlayout.solvers.mfem_adapter import (
    EXACT_CENTER_VALUE,
    EXACT_L2_NORM,
    EXPECTED_ELEMENTS,
    EXPECTED_TRUE_DOFS,
    EXPECTED_VERTICES,
    GATE_MAX_REL_CENTER_ERROR,
    GATE_MAX_REL_L2_ERROR,
    INLINE_QUAD_MESH_SHA256,
    MFEM_COMMIT,
    MFEM_ENV_VAR,
    MFEM_RELEASE,
    MFEM_TAG,
    MFEM_VERSION,
    MfemAdapter,
    assess_mfem_run,
    default_input,
    discrete_l2_norm,
    discover_mfem_ex1,
    exact_center_value,
    exact_l2_norm,
    exact_solution,
    inline_quad_mesh_text,
    mfem_available,
    mfem_ex1_identity,
    parse_ex1_stdout,
    parse_mfem_gridfunction,
    parse_mfem_mesh,
    solution_center_value,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "docs/progress/evidence/2026-12-03-050517"
RETAINED_RUN = EVIDENCE / "mfem_run.json"
RETAINED_MESH = EVIDENCE / "inline-quad.mesh"
RETAINED_STDOUT = EVIDENCE / "mfem.stdout.txt"
RETAINED_REFINED = EVIDENCE / "refined.mesh"
RETAINED_SOLUTION = EVIDENCE / "sol.gf"

# Filled from the retained real run (see docs/integrations/mfem.md).
CENTER_VALUE = 0.073674896
L2_NORM = 0.04126358018806985


def _neutralize_mfem_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient MFEM discovery surface for hermetic tests.

    MFEM is discovered from ``TEXTLAYOUT_MFEM``, the repository
    ``.tools`` tree, PATH, and the ``$HOME/.cache/textlayout-mfem``
    install. All four are neutralized here; the hermetic tests below
    must not depend on an MFEM install that happens to be installed
    on the machine running the suite.
    """

    monkeypatch.delenv(MFEM_ENV_VAR, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TEXTLAYOUT_TOOLS_DIR", str(tmp_path))
    # ``discover_mfem_ex1`` also consults $HOME/.cache/textlayout-mfem;
    # point HOME at the empty tmp dir so a real install on the test machine
    # cannot leak into the hermetic tests (USERPROFILE covers Windows).
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``MfemAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="MfemProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _small_mesh_text() -> str:
    """A 2 x 2 quadrilateral mesh on the unit square (synthetic, for parser tests)."""

    return (
        "MFEM mesh v1.0\n"
        "\n"
        "dimension\n"
        "2\n"
        "\n"
        "elements\n"
        "4\n"
        "1 3 0 1 4 3\n"
        "1 3 1 2 5 4\n"
        "1 3 3 4 7 6\n"
        "1 3 4 5 8 7\n"
        "\n"
        "boundary\n"
        "8\n"
        "1 0 1\n"
        "1 1 2\n"
        "1 2 5\n"
        "1 5 8\n"
        "1 8 7\n"
        "1 7 6\n"
        "1 6 3\n"
        "1 3 0\n"
        "\n"
        "vertices\n"
        "9\n"
        "2\n"
        "0 0\n"
        "0.5 0\n"
        "1 0\n"
        "0 0.5\n"
        "0.5 0.5\n"
        "1 0.5\n"
        "0 1\n"
        "0.5 1\n"
        "1 1\n"
    )


def _small_solution_text() -> str:
    """Grid-function values on the small mesh: the exact solution at the nodes."""

    values = [
        exact_solution(x, y)
        for (x, y) in (
            (0.0, 0.0),
            (0.5, 0.0),
            (1.0, 0.0),
            (0.0, 0.5),
            (0.5, 0.5),
            (1.0, 0.5),
            (0.0, 1.0),
            (0.5, 1.0),
            (1.0, 1.0),
        )
    ]
    lines = [
        "FiniteElementSpace",
        "FiniteElementCollection: H1_2D_P1",
        "VDim: 1",
        "Ordering: 0",
    ]
    lines.extend(repr(value) for value in values)
    return "\n".join(lines) + "\n"


def _write_stub_ex1(bin_dir: Path, *, failing: bool = False) -> None:
    """Write a stub ``ex1`` binary for adapter tests.

    ``ex1 -h`` prints the usage markers the identity probe looks
    for. A bare ``ex1`` run writes ``refined.mesh`` (129 x 129
    vertices, 16,384 quadrilaterals) and ``sol.gf`` with the analytic
    solution evaluated at every vertex (21 odd modes per direction;
    the truncation error against the 400-mode reference is 1.6e-4
    relative at the centre, inside the gates) and prints the pinned
    size lines. A failing stub exits 3 without writing outputs.
    """

    stub_script = (
        f"#!{sys.executable}\n"
        '"""Stub ex1 for adapter tests (never a real solve)."""\n'
        "import math\n"
        "import os\n"
        "import sys\n"
        "\n"
        "if '-h' in sys.argv or '--help' in sys.argv:\n"
        "    print('Usage: ex1 [options]')\n"
        "    print('   -m, --mesh <string>')\n"
        "    print('      Mesh file to use.')\n"
        "    print('   -o, --order <int>')\n"
        "    print('      Finite element order (polynomial degree).')\n"
        "    raise SystemExit(0)\n"
        f"if {failing!r}:\n"
        "    print('stub ex1: simulated failure', file=sys.stderr)\n"
        "    raise SystemExit(3)\n"
        "n = 129\n"
        "verts = [(i / 128.0, j / 128.0) for j in range(n) for i in range(n)]\n"
        "with open(os.path.join(os.getcwd(), 'refined.mesh'), 'w', encoding='utf-8') as fh:\n"
        "    fh.write('MFEM mesh v1.0\\n\\ndimension\\n2\\n\\nelements\\n16384\\n')\n"
        "    for j in range(128):\n"
        "        for i in range(128):\n"
        "            v0 = j * 129 + i\n"
        "            fh.write(f'1 3 {v0} {v0 + 1} {v0 + 130} {v0 + 129}\\n')\n"
        "    fh.write('\\nboundary\\n512\\n')\n"
        "    for i in range(128):\n"
        "        fh.write(f'1 {i} {i + 1}\\n')\n"
        "        fh.write(f'1 {128 * 129 + i} {128 * 129 + i + 1}\\n')\n"
        "        fh.write(f'1 {i * 129} {(i + 1) * 129}\\n')\n"
        "        fh.write(f'1 {i * 129 + 128} {(i + 1) * 129 + 128}\\n')\n"
        "    fh.write('\\nvertices\\n16641\\n2\\n')\n"
        "    for (x, y) in verts:\n"
        "        fh.write(f'{x!r} {y!r}\\n')\n"
        "modes = list(range(1, 22, 2))\n"
        "with open(os.path.join(os.getcwd(), 'sol.gf'), 'w', encoding='utf-8') as fh:\n"
        "    fh.write('FiniteElementSpace\\n')\n"
        "    fh.write('FiniteElementCollection: H1_2D_P1\\n')\n"
        "    fh.write('VDim: 1\\n')\n"
        "    fh.write('Ordering: 0\\n')\n"
        "    for (x, y) in verts:\n"
        "        total = 0.0\n"
        "        for m in modes:\n"
        "            sm = math.sin(m * math.pi * x)\n"
        "            for nn in modes:\n"
        "                total += sm * math.sin(nn * math.pi * y) / (m * nn * (m * m + nn * nn))\n"
        "        fh.write(repr(16.0 * total / math.pi ** 4) + '\\n')\n"
        "print('Number of finite element unknowns: 16641')\n"
        "print('Size of linear system: 16641')\n"
        "raise SystemExit(0)\n"
    )
    path = bin_dir / "ex1"
    path.write_text(stub_script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_mfem_is_an_executable_probe() -> None:
    spec = load_probe_specs()[18]
    assert spec.modules == ()
    assert spec.executables == ("ex1",)
    assert spec.env_var == MFEM_ENV_VAR
    assert spec.kind == "executable"


def test_probe_reports_missing_without_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mfem_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 18)
    probe = probe_target(target, load_probe_specs()[18], roots=[tmp_path])
    assert probe.status == MISSING
    assert probe.kind == "executable"
    assert "not located" in probe.detail


def test_probe_reports_found_with_stub_ex1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mfem_discovery(tmp_path, monkeypatch)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_stub_ex1(bin_dir)
    monkeypatch.setenv(MFEM_ENV_VAR, str(bin_dir / "ex1"))
    target = next(t for t in load_targets() if t.id == 18)
    probe = probe_target(target, load_probe_specs()[18], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path == str(bin_dir / "ex1")


# --- Adapter shape and absent-binary honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = MfemAdapter()
    assert adapter.name == "mfem"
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


def test_absent_binary_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mfem_discovery(tmp_path, monkeypatch)
    assert discover_mfem_ex1() is None
    assert mfem_available() is False
    assert mfem_ex1_identity() is False
    adapter = MfemAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "mfem"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "mfem_smoke_input.json").is_file()
    assert (tmp_path / "probe-run" / "inline-quad.mesh").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_mfem_version"] == MFEM_VERSION
    assert evidence["required_mfem_release"] == MFEM_RELEASE
    assert evidence["source_pin"] == MFEM_COMMIT


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mfem_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = MfemAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mfem_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="mfem", readiness_level=2, reason="no dir"
    )
    result = MfemAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- First-principles reference (C5, no MFEM needed) -------------------------


def test_exact_solution_matches_first_principles_values() -> None:
    assert exact_solution(0.0, 0.5) == pytest.approx(0.0)
    assert exact_solution(0.5, 0.0) == pytest.approx(0.0)
    assert exact_solution(1.0, 0.5) == pytest.approx(0.0)
    assert exact_solution(0.5, 1.0) == pytest.approx(0.0)
    assert exact_solution(0.5, 0.5) == pytest.approx(EXACT_CENTER_VALUE, rel=1e-12)
    assert exact_center_value() == pytest.approx(EXACT_CENTER_VALUE, rel=1e-12)
    assert exact_l2_norm() == pytest.approx(EXACT_L2_NORM, rel=1e-12)
    # The series is converged at 400 modes: the 200-mode centre value
    # agrees to 1.9e-07 relative and the L2 norm to 1.4e-12 relative;
    # the 800-mode centre value differs from the 400-mode value by
    # 2.4e-08 relative, so the 400-mode tail is ~3e-08 at most.
    assert exact_center_value(200) == pytest.approx(EXACT_CENTER_VALUE, rel=1e-6)
    assert exact_l2_norm(200) == pytest.approx(EXACT_L2_NORM, rel=1e-9)
    assert default_input().exact_center_value == pytest.approx(
        EXACT_CENTER_VALUE, rel=1e-12
    )
    assert default_input().exact_l2_norm == pytest.approx(EXACT_L2_NORM, rel=1e-12)
    assert default_input().mfem_release == MFEM_RELEASE
    assert default_input().mfem_tag == MFEM_TAG
    assert default_input().mfem_commit == MFEM_COMMIT


def test_input_text_follows_upstream() -> None:
    assert inline_quad_mesh_text().startswith("MFEM INLINE mesh v1.0")
    assert "type = quad" in inline_quad_mesh_text()
    assert "nx = 4" in inline_quad_mesh_text()
    assert "ny = 4" in inline_quad_mesh_text()
    assert "sx = 1.0" in inline_quad_mesh_text()
    assert "sy = 1.0" in inline_quad_mesh_text()


def test_input_text_matches_retained_evidence_input() -> None:
    assert RETAINED_MESH.read_text(encoding="utf-8") == inline_quad_mesh_text()


def test_input_hash_matches_pinned_value() -> None:
    import hashlib

    assert (
        hashlib.sha256(inline_quad_mesh_text().encode("utf-8")).hexdigest()
        == INLINE_QUAD_MESH_SHA256
    )


# --- Strict stdout parser (C4, no MFEM needed) -------------------------------


def _valid_stdout() -> str:
    return (
        "options:\n"
        "   --mesh <string> (default: ../data/star.mesh)\n"
        "Number of finite element unknowns: 16641\n"
        "Size of linear system: 16641\n"
    )


def test_parser_reads_valid_stdout() -> None:
    sizes = parse_ex1_stdout(_valid_stdout())
    assert sizes.unknowns == EXPECTED_TRUE_DOFS
    assert sizes.linear_system_size == EXPECTED_TRUE_DOFS


def test_parser_rejects_missing_lines() -> None:
    with pytest.raises(ValueError, match="no 'Number of finite element unknowns'"):
        parse_ex1_stdout("Size of linear system: 16641\n")
    with pytest.raises(ValueError, match="no 'Size of linear system'"):
        parse_ex1_stdout("Number of finite element unknowns: 16641\n")


# --- Independent mesh / grid-function parsers (C4/C5, no MFEM needed) -------


def test_mesh_and_solution_parsers_on_small_mesh(tmp_path: Path) -> None:
    mesh_path = tmp_path / "small.mesh"
    mesh_path.write_text(_small_mesh_text(), encoding="utf-8")
    sol_path = tmp_path / "small.gf"
    sol_path.write_text(_small_solution_text(), encoding="utf-8")
    mesh = parse_mfem_mesh(mesh_path)
    assert len(mesh.elements) == 4
    assert len(mesh.vertices) == 9
    assert mesh.vertices[4] == pytest.approx((0.5, 0.5))
    solution = parse_mfem_gridfunction(sol_path)
    assert solution.collection == "H1_2D_P1"
    assert len(solution.values) == 9
    # Boundary values are exactly zero for the Dirichlet problem.
    for index in (0, 1, 2, 3, 5, 6, 7, 8):
        assert solution.values[index] == pytest.approx(0.0, abs=1e-15)
    assert solution_center_value(mesh, solution) == pytest.approx(
        EXACT_CENTER_VALUE, rel=1e-12
    )
    # The trapezoid L2 norm on the 2 x 2 grid is coarse (10.7% low: the
    # trapezoid rule on h = 1/2 under-resolves u^2) but bounded.
    assert discrete_l2_norm(mesh, solution) == pytest.approx(
        EXACT_L2_NORM, rel=0.15
    )


def test_mesh_parser_rejects_bad_header(tmp_path: Path) -> None:
    mesh_path = tmp_path / "bad.mesh"
    mesh_path.write_text("not an MFEM mesh\n", encoding="utf-8")
    with pytest.raises(ValueError, match="does not start with 'MFEM mesh v1.0'"):
        parse_mfem_mesh(mesh_path)


def test_gridfunction_parser_rejects_wrong_collection(tmp_path: Path) -> None:
    sol_path = tmp_path / "bad.gf"
    sol_path.write_text(
        "FiniteElementSpace\n"
        "FiniteElementCollection: H1_2D_P2\n"
        "VDim: 1\n"
        "Ordering: 0\n"
        "0.0\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="expected 'H1_2D_P1'"):
        parse_mfem_gridfunction(sol_path)


def test_center_value_requires_matching_counts(tmp_path: Path) -> None:
    mesh_path = tmp_path / "small.mesh"
    mesh_path.write_text(_small_mesh_text(), encoding="utf-8")
    mesh = parse_mfem_mesh(mesh_path)
    sol_path = tmp_path / "short.gf"
    sol_path.write_text(
        "FiniteElementSpace\n"
        "FiniteElementCollection: H1_2D_P1\n"
        "VDim: 1\n"
        "Ordering: 0\n"
        "0.0\n0.0\n",
        encoding="utf-8",
    )
    solution = parse_mfem_gridfunction(sol_path)
    with pytest.raises(ValueError, match="values for .* mesh vertices"):
        solution_center_value(mesh, solution)
    with pytest.raises(ValueError, match="values for .* mesh vertices"):
        discrete_l2_norm(mesh, solution)


# --- Stub-binary execution path (C4, deterministic, no real MFEM) -----------


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub ex1 binary is a POSIX script",
)
def test_stub_ex1_execute_path_passes_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mfem_discovery(tmp_path, monkeypatch)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_stub_ex1(bin_dir)
    monkeypatch.setenv(MFEM_ENV_VAR, str(bin_dir / "ex1"))
    assert mfem_ex1_identity() is True
    assert mfem_available() is True
    assert discover_mfem_ex1() == str(bin_dir / "ex1")
    adapter = MfemAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["elements"] == EXPECTED_ELEMENTS
    assert result.extracted_quantities["vertices"] == EXPECTED_VERTICES
    assert result.extracted_quantities["true_dofs"] == EXPECTED_TRUE_DOFS
    assert result.extracted_quantities["rel_center_error"] <= GATE_MAX_REL_CENTER_ERROR
    assert result.extracted_quantities["rel_l2_error"] <= GATE_MAX_REL_L2_ERROR
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.return_code == 0
    assert assessment.solver_success is True


@pytest.mark.skipif(
    os.name == "nt",
    reason="stub ex1 binary is a POSIX script",
)
def test_stub_ex1_failing_run_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_mfem_discovery(tmp_path, monkeypatch)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_stub_ex1(bin_dir, failing=True)
    monkeypatch.setenv(MFEM_ENV_VAR, str(bin_dir / "ex1"))
    adapter = MfemAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "return code 3" in result.reason
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = MfemAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.rel_center_error <= GATE_MAX_REL_CENTER_ERROR
    assert assessment.rel_l2_error <= GATE_MAX_REL_L2_ERROR
    assert assessment.center_value == pytest.approx(CENTER_VALUE, rel=1e-9)
    assert assessment.exact_center_value == pytest.approx(
        EXACT_CENTER_VALUE, rel=1e-12
    )
    assert assessment.l2_norm == pytest.approx(L2_NORM, rel=1e-9)
    assert assessment.exact_l2_norm == pytest.approx(EXACT_L2_NORM, rel=1e-12)
    assert assessment.elements == EXPECTED_ELEMENTS
    assert assessment.vertices == EXPECTED_VERTICES
    assert assessment.true_dofs == EXPECTED_TRUE_DOFS


def test_parse_retained_stdout_matches_run_record() -> None:
    sizes = parse_ex1_stdout(RETAINED_STDOUT.read_text(encoding="utf-8"))
    assert sizes.unknowns == EXPECTED_TRUE_DOFS
    assert sizes.linear_system_size == EXPECTED_TRUE_DOFS


def test_parse_retained_outputs_reproduce_run_record() -> None:
    mesh = parse_mfem_mesh(RETAINED_REFINED)
    solution = parse_mfem_gridfunction(RETAINED_SOLUTION)
    assert len(mesh.elements) == EXPECTED_ELEMENTS
    assert len(mesh.vertices) == EXPECTED_VERTICES
    assert solution_center_value(mesh, solution) == pytest.approx(
        CENTER_VALUE, rel=1e-9
    )
    assert discrete_l2_norm(mesh, solution) == pytest.approx(L2_NORM, rel=1e-9)


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["rel_center_error"] = 0.5
    record["all_gates_pass"] = True
    assessment = assess_mfem_run(record)
    assert assessment.all_gates_pass is False


# --- Live test (real MFEM; opt-in only) --------------------------------------


def test_live_mfem_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the adapter against the real pinned MFEM 4.10, when present.

    Runs only with TEXTLAYOUT_MFEM_LIVE=1; skips (never fails) when
    the binary is absent.
    """

    if os.environ.get("TEXTLAYOUT_MFEM_LIVE") != "1":
        pytest.skip("live MFEM test needs TEXTLAYOUT_MFEM_LIVE=1")
    if not mfem_available():
        pytest.skip("pinned MFEM 4.10 ex1 binary not discovered")
    adapter = MfemAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["center_value"] == pytest.approx(
        CENTER_VALUE, rel=1e-9
    )
    assert result.extracted_quantities["l2_norm"] == pytest.approx(L2_NORM, rel=1e-9)
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
