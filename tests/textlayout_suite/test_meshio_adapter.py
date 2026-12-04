"""Meshio typed adapter: absent-tool honesty, mesh I/O execution, reference.

The deterministic tests run without Meshio installed: they exercise
the missing-module path, the strict VTK legacy UNSTRUCTURED_GRID and
Gmsh 4.1 ASCII parsers on canned strings and the retained real files,
the divergence-theorem volume and triangle-area recomputation, the
predeclared geometry truth, and the adapter's run path behind a fake
``meshio`` module whose writer emits the retained real meshes. The
live test runs the adapter against the real pinned Meshio 5.3.5; it
runs whenever the pinned package is importable (Meshio is a ``dev``
extra locked at 5.3.5 in ``uv.lock``, so CI installs it) and skips
(never fails) when it is absent.
"""

from __future__ import annotations

import dataclasses
import hashlib
import importlib.machinery
import importlib.util
import json
import subprocess
import sys
import types
from pathlib import Path
from typing import Any, TypedDict

import pytest

from textlayout.integrations import load_targets
from textlayout.integrations.inventory import (
    FOUND,
    MISSING,
    ToolProbeSpec,
    load_probe_specs,
    probe_target,
)
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult
from textlayout.solvers.meshio_adapter import (
    BOX_AREA_UM2,
    BOX_BOUNDS_UM,
    BOX_BOUNDS_XYZ_UM,
    BOX_N_CELLS,
    BOX_N_POINTS,
    BOX_POINTS,
    BOX_TRIANGLES,
    BOX_VOLUME_UM3,
    COMPONENT_NAME,
    GATE_MAX_REL_BOX_ERROR,
    GATE_MAX_REL_REREAD_ERROR,
    GMSH_TRIANGLE_TYPE,
    MESHIO_ENV_VAR,
    MESHIO_PIN,
    MESHIO_SDIST_SHA256,
    MESHIO_TARBALL_SHA256,
    MESHIO_VERSION,
    MESHIO_WHEEL_SHA256,
    MSH_FILE,
    NUMPY_VERSION,
    RICH_VERSION,
    VTK_FILE,
    VTK_TRIANGLE_TYPE,
    MeshioAdapter,
    MeshioInput,
    assess_meshio_run,
    default_input,
    discover_meshio,
    gate_results,
    mesh_area_um2,
    mesh_bounds_um,
    mesh_sha,
    mesh_volume_um3,
    meshio_available,
    meshio_version,
    parse_gmsh41_ascii,
    parse_vtk_unstructured_ascii,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-05-025600"
RETAINED_RUN = EVIDENCE_DIR / "meshio_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "meshio_smoke_input.json"
RETAINED_VTK = EVIDENCE_DIR / "MeshioProbe.vtk"
RETAINED_MSH = EVIDENCE_DIR / "MeshioProbe.msh"
#: The #091 retained PyVista POLYDATA file Meshio must refuse.
POLYDATA_VTK = (
    ROOT / "docs/progress/evidence/2026-12-05-011013/PyVistaProbe.vtk"
)

REAL_VTK_SHA256 = (
    "81960aafc270dcbeb455629bed557f4e042c49b126cffbe8a3e6c0c50daf55c9"
)
REAL_MSH_SHA256 = (
    "52ae2751e4205b078bce276c23d21bcfc0de7f730b311ef8f6fc38fd03358323"
)
REAL_MESH_SHA256 = (
    "d1ac795830612e3ef1ad8967bc0e2cbeca3a7cab12ef4ad88261241f068d26d4"
)
REAL_POLYDATA_SHA256 = (
    "1999418fcd5e550b19543eda0011e6e6092ab841ac3681d5a3005e5ee013d5c4"
)

#: The retained meshes' points and triangles, in file order.
EXPECTED_POINTS = list(BOX_POINTS)
EXPECTED_TRIANGLES = list(BOX_TRIANGLES)

#: Classic-form VTK tetrahedron: (0,0,0), (60,0,0), (0,50,0), (0,0,10).
#: Volume |det|/6 = 5000.0 um^3; faces 1500 + 300 + 250 + 1550 = 3600.0 um^2.
TETRA_VTK_TEXT = (
    "# vtk DataFile Version 5.1\n"
    "vtk output\n"
    "ASCII\n"
    "DATASET UNSTRUCTURED_GRID\n"
    "POINTS 4 float\n"
    "0 0 0 60 0 0 0 50 0 0 0 10\n"
    "CELLS 4 16\n"
    "3 0 2 1 3 0 1 3 3 0 3 2 3 1 2 3\n"
    "CELL_TYPES 4\n"
    "5 5 5 5\n"
)

#: Gmsh 4.1 ASCII tetrahedron with the same 4 points and 4 faces.
TETRA_MSH_TEXT = (
    "$MeshFormat\n"
    "4.1 0 8\n"
    "$EndMeshFormat\n"
    "$Nodes\n"
    "1 4 1 4\n"
    "3 0 0 4\n"
    "1\n"
    "2\n"
    "3\n"
    "4\n"
    "0.0 0.0 0.0\n"
    "60.0 0.0 0.0\n"
    "0.0 50.0 0.0\n"
    "0.0 0.0 10.0\n"
    "$EndNodes\n"
    "$Elements\n"
    "1 4 1 4\n"
    "2 0 2 4\n"
    "1 1 3 2\n"
    "2 1 2 4\n"
    "3 1 4 3\n"
    "4 2 3 4\n"
    "$EndElements\n"
)


def _neutralize_meshio_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient Meshio discovery surface for hermetic tests.

    Meshio is discovered from ``TEXTLAYOUT_MESHIO`` and from the
    importable ``meshio`` module. Both are neutralized here; the
    hermetic tests below must not depend on a Meshio install that
    happens to be installed on the machine running the suite.
    ``sys.modules["meshio"] = None`` makes ``find_spec`` raise
    ``ModuleNotFoundError``, which discovery reports as absent.
    """

    monkeypatch.delenv(MESHIO_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "meshio", None)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``MeshioAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="MeshioProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Fake meshio module (C4, deterministic, no real Meshio) ------------------


class _FakeMesh:
    """A meshio.Mesh with the predeclared probe points and triangles."""

    def __init__(
        self,
        points: list[list[float]],
        cells: list[tuple[str, list[list[int]]]],
    ) -> None:
        self.points = points
        self.cells_dict = {kind: rows for kind, rows in cells}


def _fake_box_mesh(*, wrong: bool = False) -> _FakeMesh:
    points = [[float(v) for v in p] for p in BOX_POINTS]
    if wrong:
        # Halve the box in x: volume 15000.0 um^3, not 30000.0.
        points[1][0] = 30.0
        points[3][0] = 30.0
        points[5][0] = 30.0
        points[7][0] = 30.0
    return _FakeMesh(points, [("triangle", [list(t) for t in BOX_TRIANGLES])])


def _install_fake_meshio(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, wrong: bool = False
) -> types.ModuleType:
    """Install a fake ``meshio`` module with real probe semantics.

    The fake mirrors the real 5.3.5 semantics the adapter depends on:
    ``Mesh(points, cells)`` builds a mesh holding them; ``write``
    emits the retained real ASCII VTK / Gmsh text for the probe box;
    ``read`` returns the predeclared box mesh (or the halved box when
    ``wrong``). The fake reports the pinned Meshio 5.3.5 version.
    """

    pkg_dir = tmp_path / "meshio"
    pkg_dir.mkdir(exist_ok=True)
    pkg_init = pkg_dir / "__init__.py"
    pkg_init.write_text('"""Fake meshio package."""\n', encoding="utf-8")
    # The adapter inserts the discovered location on sys.path; keep
    # that mutation test-local by snapshotting the list for
    # monkeypatch to restore. Without this, the on-disk stub package
    # (docstring only) would shadow the real Meshio in later tests --
    # including the live test, which must run the real 5.3.5.
    monkeypatch.setattr(sys, "path", list(sys.path))

    fake = types.ModuleType("meshio")
    fake.__version__ = "5.3.5"
    fake.__spec__ = importlib.machinery.ModuleSpec(
        "meshio", loader=None, origin=str(pkg_init)
    )
    fake.__path__ = [str(pkg_dir)]
    fake.Mesh = _FakeMesh

    vtk_text = RETAINED_VTK.read_text(encoding="utf-8")
    msh_text = RETAINED_MSH.read_text(encoding="utf-8")

    def _write(
        filename: Any, mesh: Any, file_format: Any = None, **kwargs: Any
    ) -> None:
        _ = (mesh, kwargs)
        if file_format == "vtk":
            Path(filename).write_text(vtk_text, encoding="utf-8")
        elif file_format == "gmsh":
            Path(filename).write_text(msh_text, encoding="utf-8")
        else:
            raise ValueError(f"fake meshio.write only supports vtk/gmsh: {file_format}")

    def _read(filename: Any) -> _FakeMesh:
        _ = filename
        return _fake_box_mesh(wrong=wrong)

    fake.write = _write
    fake.read = _read
    monkeypatch.setitem(sys.modules, "meshio", fake)
    return fake


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_meshio_is_a_python_only_probe() -> None:
    spec = load_probe_specs()[92]
    assert spec.modules == ("meshio",)
    assert spec.executables == ()
    assert spec.env_var is None
    assert spec.kind == "python"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 92)
    spec = ToolProbeSpec(target_id=92, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(MESHIO_ENV_VAR, raising=False)
    _install_fake_meshio(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 92)
    probe = probe_target(target, load_probe_specs()[92], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None and probe.path.endswith("__init__.py")


# --- Adapter shape and absent-module honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = MeshioAdapter()
    assert adapter.name == "meshio"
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


def test_absent_meshio_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_meshio_discovery(monkeypatch)
    assert discover_meshio() is None
    assert meshio_version() is None
    assert meshio_available() is False
    adapter = MeshioAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "meshio"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "meshio_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_meshio_version"] == MESHIO_VERSION
    assert evidence["wheel_sha256"] == MESHIO_WHEEL_SHA256
    assert evidence["source_pin"] == MESHIO_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_meshio_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = MeshioAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_meshio_discovery(monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="meshio", readiness_level=2, reason="no dir"
    )
    result = MeshioAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


def test_execute_with_failing_read_is_failed_not_a_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A meshio.read that sys.exit(1)s must fail gracefully.

    Real Meshio calls ``sys.exit(1)`` on a failed read instead of
    raising; the adapter converts that to a failed result.
    """
    monkeypatch.delenv(MESHIO_ENV_VAR, raising=False)
    fake = _install_fake_meshio(monkeypatch, tmp_path)

    def _read_exits(filename: Any) -> Any:
        _ = filename
        raise SystemExit(1)

    fake.read = _read_exits
    adapter = MeshioAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "meshio could not read" in result.reason
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "FAILED"


# --- Exact mesh reference (C5, no Meshio needed) -----------------------------


def test_exact_reference_matches_predeclared_values() -> None:
    assert BOX_POINTS == (
        (0.0, 0.0, 0.0),
        (60.0, 0.0, 0.0),
        (0.0, 50.0, 0.0),
        (60.0, 50.0, 0.0),
        (0.0, 0.0, 10.0),
        (60.0, 0.0, 10.0),
        (0.0, 50.0, 10.0),
        (60.0, 50.0, 10.0),
    )
    assert BOX_TRIANGLES == (
        (0, 2, 1),
        (1, 2, 3),
        (4, 5, 6),
        (5, 7, 6),
        (0, 1, 4),
        (1, 5, 4),
        (2, 6, 3),
        (3, 6, 7),
        (0, 4, 2),
        (2, 4, 6),
        (1, 3, 5),
        (3, 7, 5),
    )
    assert BOX_BOUNDS_UM == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
    assert BOX_VOLUME_UM3 == 30000.0
    assert BOX_AREA_UM2 == 8200.0
    assert BOX_BOUNDS_XYZ_UM == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
    assert BOX_N_POINTS == 8
    assert BOX_N_CELLS == 12
    assert GMSH_TRIANGLE_TYPE == 2
    assert VTK_TRIANGLE_TYPE == 5
    assert GATE_MAX_REL_BOX_ERROR == 1e-9
    assert GATE_MAX_REL_REREAD_ERROR == 1e-9
    assert MESHIO_VERSION == "5.3.5"
    assert NUMPY_VERSION == "2.5.5"
    assert RICH_VERSION == "15.0.0"
    assert MESHIO_PIN == "b2ee99842e119901349fdeee06b5bf61e01f450a"
    assert MESHIO_WHEEL_SHA256 == (
        "0736c6e34ecc768f62f2cde5d8233a3529512a9399b25c68ea2ca0d5900cdc10"
    )
    assert MESHIO_SDIST_SHA256 == (
        "f21f01abd9f29ba06ea119304b3d39e610421cfe93b9dd23362834919f87586d"
    )
    assert MESHIO_TARBALL_SHA256 == (
        "a80b429cdea29626972d4febd8391b11621a33497d07cde0f8a3259af1f89a61"
    )
    assert COMPONENT_NAME == "MeshioProbe"
    assert VTK_FILE == "MeshioProbe.vtk"
    assert MSH_FILE == "MeshioProbe.msh"
    # First-principles check: box 60x50x10, area 2*(3000+600+500).
    assert 60.0 * 50.0 * 10.0 == BOX_VOLUME_UM3
    assert 2.0 * (60.0 * 50.0 + 60.0 * 10.0 + 50.0 * 10.0) == BOX_AREA_UM2
    # The triangle orientations are outward: the signed divergence
    # sum is +6*volume, so the unsigned volume is exact.
    assert mesh_volume_um3(
        [tuple(p) for p in BOX_POINTS], [tuple(t) for t in BOX_TRIANGLES]
    ) == pytest.approx(BOX_VOLUME_UM3, rel=1e-12)
    assert mesh_area_um2(
        [tuple(p) for p in BOX_POINTS], [tuple(t) for t in BOX_TRIANGLES]
    ) == pytest.approx(BOX_AREA_UM2, rel=1e-12)
    assert default_input().meshio_version == MESHIO_VERSION
    assert default_input().wheel_sha256 == MESHIO_WHEEL_SHA256
    assert default_input().git_pin == MESHIO_PIN
    assert default_input().component_name == COMPONENT_NAME
    assert default_input().vtk_file == VTK_FILE
    assert default_input().msh_file == MSH_FILE
    assert default_input().box_bounds_um == BOX_BOUNDS_UM


def test_retained_input_parses_as_default_input() -> None:
    parsed = MeshioInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert parsed == default_input()
    assert RETAINED_INPUT.read_text(encoding="utf-8") == (
        default_input().model_dump_json(indent=2) + "\n"
    )


# --- Strict VTK legacy UNSTRUCTURED_GRID reader (C4, no Meshio needed) ------


def test_vtk_parser_reads_retained_vtk() -> None:
    text = RETAINED_VTK.read_text(encoding="utf-8")
    assert hashlib.sha256(RETAINED_VTK.read_bytes()).hexdigest() == REAL_VTK_SHA256
    assert RETAINED_VTK.stat().st_size == 412
    parsed = parse_vtk_unstructured_ascii(text)
    points = parsed["points"]
    triangles = parsed["triangles"]
    assert points == EXPECTED_POINTS
    assert triangles == EXPECTED_TRIANGLES
    assert len(points) == BOX_N_POINTS
    assert len(triangles) == BOX_N_CELLS
    assert mesh_volume_um3(points, triangles) == BOX_VOLUME_UM3
    assert mesh_area_um2(points, triangles) == BOX_AREA_UM2
    assert mesh_bounds_um(points) == BOX_BOUNDS_XYZ_UM
    assert mesh_sha(points, triangles) == REAL_MESH_SHA256


def test_vtk_parser_reads_classic_form_tetrahedron() -> None:
    parsed = parse_vtk_unstructured_ascii(TETRA_VTK_TEXT)
    points = parsed["points"]
    triangles = parsed["triangles"]
    assert len(points) == 4
    assert len(triangles) == 4
    assert mesh_volume_um3(points, triangles) == pytest.approx(5000.0, rel=1e-12)
    assert mesh_area_um2(points, triangles) == pytest.approx(3600.0, rel=1e-12)
    assert mesh_bounds_um(points) == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)


def test_vtk_parser_rejects_binary() -> None:
    with pytest.raises(ValueError, match="not ASCII"):
        parse_vtk_unstructured_ascii(
            "# vtk DataFile Version 5.1\nvtk output\nBINARY\n"
            "DATASET UNSTRUCTURED_GRID\n"
        )


def test_vtk_parser_rejects_polydata() -> None:
    with pytest.raises(ValueError, match="not UNSTRUCTURED_GRID"):
        parse_vtk_unstructured_ascii(
            "# vtk DataFile Version 5.1\nvtk output\nASCII\nDATASET POLYDATA\n"
        )


def test_vtk_parser_rejects_non_triangle() -> None:
    with pytest.raises(ValueError, match="must be triangulated"):
        parse_vtk_unstructured_ascii(
            "# vtk DataFile Version 5.1\nvtk output\nASCII\n"
            "DATASET UNSTRUCTURED_GRID\n"
            "POINTS 4 float\n0 0 0 60 0 0 0 50 0 0 0 10\n"
            "CELLS 1 5\n4 0 1 2 3\n"
            "CELL_TYPES 1\n9\n"
        )


def test_vtk_parser_rejects_wrong_cell_type() -> None:
    with pytest.raises(ValueError, match="VTK cell type"):
        parse_vtk_unstructured_ascii(
            "# vtk DataFile Version 5.1\nvtk output\nASCII\n"
            "DATASET UNSTRUCTURED_GRID\n"
            "POINTS 4 float\n0 0 0 60 0 0 0 50 0 0 0 10\n"
            "CELLS 1 4\n3 0 1 2\n"
            "CELL_TYPES 1\n9\n"
        )


def test_vtk_parser_rejects_out_of_range_index() -> None:
    with pytest.raises(ValueError, match="out of range"):
        parse_vtk_unstructured_ascii(
            "# vtk DataFile Version 5.1\nvtk output\nASCII\n"
            "DATASET UNSTRUCTURED_GRID\n"
            "POINTS 4 float\n0 0 0 60 0 0 0 50 0 0 0 10\n"
            "CELLS 1 4\n3 0 1 9\n"
            "CELL_TYPES 1\n5\n"
        )


def test_vtk_parser_rejects_truncated_points() -> None:
    with pytest.raises(ValueError, match="unexpected end"):
        parse_vtk_unstructured_ascii(
            "# vtk DataFile Version 5.1\nvtk output\nASCII\n"
            "DATASET UNSTRUCTURED_GRID\n"
            "POINTS 8 float\n0 0 0 60 0 0\n"
        )


# --- Strict Gmsh 4.1 ASCII reader (C4, no Meshio needed) ---------------------


def test_gmsh_parser_reads_retained_msh() -> None:
    text = RETAINED_MSH.read_text(encoding="utf-8")
    assert hashlib.sha256(RETAINED_MSH.read_bytes()).hexdigest() == REAL_MSH_SHA256
    assert RETAINED_MSH.stat().st_size == 777
    parsed = parse_gmsh41_ascii(text)
    points = parsed["points"]
    triangles = parsed["triangles"]
    assert points == EXPECTED_POINTS
    assert triangles == EXPECTED_TRIANGLES
    assert len(points) == BOX_N_POINTS
    assert len(triangles) == BOX_N_CELLS
    assert mesh_volume_um3(points, triangles) == BOX_VOLUME_UM3
    assert mesh_area_um2(points, triangles) == BOX_AREA_UM2
    assert mesh_bounds_um(points) == BOX_BOUNDS_XYZ_UM
    assert mesh_sha(points, triangles) == REAL_MESH_SHA256


def test_gmsh_parser_reads_tetrahedron() -> None:
    parsed = parse_gmsh41_ascii(TETRA_MSH_TEXT)
    points = parsed["points"]
    triangles = parsed["triangles"]
    assert len(points) == 4
    assert len(triangles) == 4
    assert mesh_volume_um3(points, triangles) == pytest.approx(5000.0, rel=1e-12)
    assert mesh_area_um2(points, triangles) == pytest.approx(3600.0, rel=1e-12)
    assert mesh_bounds_um(points) == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)


def test_gmsh_parser_rejects_binary() -> None:
    with pytest.raises(ValueError, match="not ASCII"):
        parse_gmsh41_ascii(
            "$MeshFormat\n4.1 1 8\n$EndMeshFormat\n$Nodes\n1 1 1 1\n"
        )


def test_gmsh_parser_rejects_wrong_version() -> None:
    with pytest.raises(ValueError, match="not 4.1"):
        parse_gmsh41_ascii(
            "$MeshFormat\n2.2 0 8\n$EndMeshFormat\n$Nodes\n1 1 1 1\n"
        )


def test_gmsh_parser_rejects_non_triangle_element() -> None:
    with pytest.raises(ValueError, match="element type"):
        parse_gmsh41_ascii(
            "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
            "$Nodes\n1 4 1 4\n3 0 0 4\n1\n2\n3\n4\n"
            "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
            "$Elements\n1 1 1 1\n3 0 3 1\n1 1 2 3 4\n$EndElements\n"
        )


def test_gmsh_parser_rejects_out_of_range_node() -> None:
    with pytest.raises(ValueError, match="out of range"):
        parse_gmsh41_ascii(
            "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
            "$Nodes\n1 4 1 4\n3 0 0 4\n1\n2\n3\n4\n"
            "0 0 0\n1 0 0\n0 1 0\n0 0 1\n$EndNodes\n"
            "$Elements\n1 1 1 1\n2 0 2 1\n1 1 2 9\n$EndElements\n"
        )


def test_gmsh_parser_rejects_missing_elements() -> None:
    with pytest.raises(ValueError, match="\\$Elements section not found"):
        parse_gmsh41_ascii(
            "$MeshFormat\n4.1 0 8\n$EndMeshFormat\n"
            "$Nodes\n1 1 1 1\n3 0 0 1\n1\n0 0 0\n$EndNodes\n"
        )


def test_gmsh_parser_skips_unknown_sections() -> None:
    text = TETRA_MSH_TEXT.replace(
        "$Elements\n",
        "$PhysicalNames\n1\n2 1 \"box\"\n$EndPhysicalNames\n$Elements\n",
    )
    parsed = parse_gmsh41_ascii(text)
    assert len(parsed["points"]) == 4
    assert len(parsed["triangles"]) == 4
    assert mesh_volume_um3(parsed["points"], parsed["triangles"]) == pytest.approx(
        5000.0, rel=1e-12
    )


def test_gate_results_match_real_run() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    meshio_numbers = record["meshio"]
    results = record["results"]
    gates = gate_results(
        meshio_version=record["meshio_version"],
        vtk_volume_um3=meshio_numbers["vtk_volume_um3"],
        vtk_area_um2=meshio_numbers["vtk_area_um2"],
        vtk_bounds_um=tuple(meshio_numbers["vtk_bounds_um"]),
        vtk_n_points=meshio_numbers["vtk_n_points"],
        vtk_n_cells=meshio_numbers["vtk_n_cells"],
        msh_volume_um3=meshio_numbers["msh_volume_um3"],
        msh_area_um2=meshio_numbers["msh_area_um2"],
        msh_bounds_um=tuple(meshio_numbers["msh_bounds_um"]),
        msh_n_points=meshio_numbers["msh_n_points"],
        msh_n_cells=meshio_numbers["msh_n_cells"],
        reread_vtk_volume_um3=results["reread_vtk_volume_um3"],
        reread_vtk_area_um2=results["reread_vtk_area_um2"],
        reread_vtk_bounds_um=tuple(results["reread_vtk_bounds_um"]),
        reread_vtk_n_points=results["reread_vtk_n_points"],
        reread_vtk_n_cells=results["reread_vtk_n_cells"],
        reread_msh_volume_um3=results["reread_msh_volume_um3"],
        reread_msh_area_um2=results["reread_msh_area_um2"],
        reread_msh_bounds_um=tuple(results["reread_msh_bounds_um"]),
        reread_msh_n_points=results["reread_msh_n_points"],
        reread_msh_n_cells=results["reread_msh_n_cells"],
    )
    assert len(gates) == 25
    assert all(gates.values())


# --- Fake-module execution path (C4, deterministic, no real Meshio) ----------


def test_fake_meshio_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(MESHIO_ENV_VAR, raising=False)
    _install_fake_meshio(monkeypatch, tmp_path)
    assert meshio_available() is True
    assert meshio_version() == MESHIO_VERSION
    assert discover_meshio() is not None
    adapter = MeshioAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["vtk_volume_um3"] == BOX_VOLUME_UM3
    assert result.extracted_quantities["vtk_area_um2"] == BOX_AREA_UM2
    assert result.extracted_quantities["vtk_bounds_um"] == [0.0, 60.0, 0.0, 50.0, 0.0, 10.0]
    assert result.extracted_quantities["vtk_n_points"] == BOX_N_POINTS
    assert result.extracted_quantities["vtk_n_cells"] == BOX_N_CELLS
    assert result.extracted_quantities["msh_volume_um3"] == BOX_VOLUME_UM3
    assert result.extracted_quantities["msh_area_um2"] == BOX_AREA_UM2
    assert result.extracted_quantities["reread_vtk_volume_um3"] == BOX_VOLUME_UM3
    assert result.extracted_quantities["reread_vtk_area_um2"] == BOX_AREA_UM2
    assert result.extracted_quantities["reread_msh_volume_um3"] == BOX_VOLUME_UM3
    assert result.extracted_quantities["reread_msh_area_um2"] == BOX_AREA_UM2
    assert result.extracted_quantities["rel_vtk_volume_error"] == 0.0
    assert result.extracted_quantities["rel_reread_msh_volume_error"] == 0.0
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_meshio_version"] == MESHIO_VERSION
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.vtk_volume_um3 == BOX_VOLUME_UM3
    assert assessment.vtk_area_um2 == BOX_AREA_UM2
    assert assessment.vtk_n_points == BOX_N_POINTS
    assert assessment.vtk_n_cells == BOX_N_CELLS
    assert assessment.reread_vtk_volume_um3 == BOX_VOLUME_UM3
    assert assessment.reread_msh_volume_um3 == BOX_VOLUME_UM3
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    # A second build in the same process works: the fake has no
    # global-state guard, and the adapter builds fresh objects per run.
    prepared2 = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run-2")
    result2 = adapter.execute(prepared2)
    assert result2.status == "executed"
    assert result2.extracted_quantities["all_gates_pass"] is True


def test_fake_meshio_wrong_volume_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(MESHIO_ENV_VAR, raising=False)
    _install_fake_meshio(monkeypatch, tmp_path, wrong=True)
    adapter = MeshioAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.extracted_quantities["vtk_volume_um3"] == pytest.approx(
        15000.0, rel=1e-12
    )
    assert result.readiness_level == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = MeshioAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.vtk_volume_um3 == BOX_VOLUME_UM3
    assert assessment.vtk_area_um2 == BOX_AREA_UM2
    assert assessment.vtk_bounds_um == BOX_BOUNDS_XYZ_UM
    assert assessment.vtk_n_points == BOX_N_POINTS
    assert assessment.vtk_n_cells == BOX_N_CELLS
    assert assessment.msh_volume_um3 == BOX_VOLUME_UM3
    assert assessment.msh_area_um2 == BOX_AREA_UM2
    assert assessment.msh_bounds_um == BOX_BOUNDS_XYZ_UM
    assert assessment.reread_vtk_volume_um3 == BOX_VOLUME_UM3
    assert assessment.reread_vtk_area_um2 == BOX_AREA_UM2
    assert assessment.reread_vtk_bounds_um == BOX_BOUNDS_XYZ_UM
    assert assessment.reread_msh_volume_um3 == BOX_VOLUME_UM3
    assert assessment.reread_msh_area_um2 == BOX_AREA_UM2
    assert assessment.reread_msh_bounds_um == BOX_BOUNDS_XYZ_UM
    assert assessment.rel_vtk_volume_error == 0.0
    assert assessment.rel_vtk_area_error == 0.0
    assert assessment.rel_msh_volume_error == 0.0
    assert assessment.rel_msh_area_error == 0.0
    assert assessment.rel_reread_vtk_volume_error == 0.0
    assert assessment.rel_reread_vtk_area_error == 0.0
    assert assessment.rel_reread_msh_volume_error == 0.0
    assert assessment.rel_reread_msh_area_error == 0.0
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_files_match_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert record["vtk_sha256"] == REAL_VTK_SHA256
    assert record["vtk_bytes"] == RETAINED_VTK.stat().st_size
    assert record["msh_sha256"] == REAL_MSH_SHA256
    assert record["msh_bytes"] == RETAINED_MSH.stat().st_size
    assert record["mesh_sha256"] == REAL_MESH_SHA256
    assert record["msh_mesh_sha256"] == REAL_MESH_SHA256
    assert record["meshio_version"] == "5.3.5"
    assert record["numpy_version"] == "2.5.5"
    assert record["rich_version"] == "15.0.0"
    parsed_vtk = parse_vtk_unstructured_ascii(RETAINED_VTK.read_text(encoding="utf-8"))
    assert record["mesh"]["points"] == [list(p) for p in parsed_vtk["points"]]
    assert record["mesh"]["triangles"] == [list(t) for t in parsed_vtk["triangles"]]
    parsed_msh = parse_gmsh41_ascii(RETAINED_MSH.read_text(encoding="utf-8"))
    assert record["msh_mesh"]["points"] == [list(p) for p in parsed_msh["points"]]
    assert record["msh_mesh"]["triangles"] == [list(t) for t in parsed_msh["triangles"]]
    assert record["input_file_hashes"]["meshio_smoke_input.json"] == (
        hashlib.sha256(RETAINED_INPUT.read_bytes()).hexdigest()
    )
    assert record["output_file_hashes"][VTK_FILE] == REAL_VTK_SHA256
    assert record["output_file_hashes"][MSH_FILE] == REAL_MSH_SHA256


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["mesh"]["points"][0] = [99999.0, 50000.0, 0.0]
    record["all_gates_pass"] = True
    assessment = assess_meshio_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_recorded_volume() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["meshio"]["vtk_volume_um3"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_meshio_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_reread_volume() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["reread_msh_volume_um3"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_meshio_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_msh_mesh() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["msh_mesh"]["points"][0] = [99999.0, 50000.0, 0.0]
    record["all_gates_pass"] = True
    assessment = assess_meshio_run(record)
    assert assessment.all_gates_pass is False


# --- Live test (real Meshio; runs when the pinned package is present) --------


def test_live_meshio_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned Meshio 5.3.5.

    Meshio is a ``dev`` extra locked at 5.3.5 in ``uv.lock``, so
    this runs in CI (which installs from the lockfile) and wherever
    the pinned isolated install is present; it skips (never fails)
    when Meshio is absent.
    """

    if not meshio_available():
        pytest.skip("pinned Meshio 5.3.5 not importable")
    adapter = MeshioAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["vtk_volume_um3"] == pytest.approx(
        BOX_VOLUME_UM3, rel=GATE_MAX_REL_BOX_ERROR
    )
    assert result.extracted_quantities["reread_vtk_volume_um3"] == pytest.approx(
        BOX_VOLUME_UM3, rel=GATE_MAX_REL_REREAD_ERROR
    )
    assert result.extracted_quantities["reread_msh_volume_um3"] == pytest.approx(
        BOX_VOLUME_UM3, rel=GATE_MAX_REL_REREAD_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "live-run")
    assert assessment.all_gates_pass is True


def test_live_meshio_refuses_polydata_vtk() -> None:
    """Meshio 5.3.5 cannot read the #091 POLYDATA file (exit code 1).

    The retained #091 ``PyVistaProbe.vtk`` is a ``POLYDATA`` file;
    Meshio's VTK reader accepts only UNSTRUCTURED_GRID /
    STRUCTURED_POINTS / STRUCTURED_GRID / RECTILINEAR_GRID, prints
    the refusal, and calls ``sys.exit(1)`` -- so the read runs in a
    subprocess, never in-process.
    """

    if not meshio_available():
        pytest.skip("pinned Meshio 5.3.5 not importable")
    if not POLYDATA_VTK.is_file():
        pytest.skip("retained #091 PyVistaProbe.vtk not present")
    assert (
        hashlib.sha256(POLYDATA_VTK.read_bytes()).hexdigest()
        == REAL_POLYDATA_SHA256
    )
    proc = subprocess.run(
        [sys.executable, "-c", f"import meshio; meshio.read({str(POLYDATA_VTK)!r})"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 1
    assert "not POLYDATA" in proc.stdout
    assert "Couldn't read file" in proc.stderr


# --- P1: verify/to_evidence must not trust the cached flag --------------------


def _fake_execute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[MeshioAdapter, Any]:
    """Run the fake-module probe once and return (adapter, executed result)."""

    monkeypatch.delenv(MESHIO_ENV_VAR, raising=False)
    _install_fake_meshio(monkeypatch, tmp_path)
    adapter = MeshioAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    return adapter, result


def test_verify_rejects_deleted_vtk_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _fake_execute(tmp_path, monkeypatch)
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assert adapter.to_evidence(result)["quantity_evidence"] is not None
    Path(result.artifacts["vtk"]).unlink()
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SIMULATION_INVALID"
    assert evidence["quantity_evidence"] is None


def test_verify_rejects_deleted_msh_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _fake_execute(tmp_path, monkeypatch)
    Path(result.artifacts["msh"]).unlink()
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_verify_rejects_deleted_run_record_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _fake_execute(tmp_path, monkeypatch)
    Path(result.artifacts["run"]).unlink()
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_verify_rejects_tampered_volume_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _fake_execute(tmp_path, monkeypatch)
    # The flag still reads True; the recomputed gate must catch the lie.
    result.extracted_quantities["vtk_volume_um3"] = 1.0
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_verify_rejects_nonfinite_volume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _fake_execute(tmp_path, monkeypatch)
    result.extracted_quantities["vtk_volume_um3"] = float("inf")
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_verify_rejects_tampered_bounds_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Bounds are acceptance gates: moving a bound while volumes,
    # areas, and the cached flag still read correctly must not verify.
    adapter, result = _fake_execute(tmp_path, monkeypatch)
    result.extracted_quantities["vtk_bounds_um"] = [0.0, 60.0, 0.0, 50.0, 0.0, 9.0]
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_verify_rejects_tampered_counts_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Point / cell counts are acceptance gates too.
    adapter, result = _fake_execute(tmp_path, monkeypatch)
    result.extracted_quantities["vtk_n_points"] = 7
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_verify_rejects_replaced_vtk_content_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Replacing the retained VTK file with a different *valid* mesh
    # (the canned tetrahedron: 5000.0 um^3) must not verify: the
    # retained files are re-parsed and must match the claimed numbers.
    adapter, result = _fake_execute(tmp_path, monkeypatch)
    Path(result.artifacts["vtk"]).write_text(TETRA_VTK_TEXT, encoding="utf-8")
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_verify_rejects_garbage_vtk_content_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _fake_execute(tmp_path, monkeypatch)
    Path(result.artifacts["vtk"]).write_text("not a vtk file\n", encoding="utf-8")
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_verify_rejects_tampered_run_record_despite_pass_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The retained run record is re-judged from its recorded meshes;
    # moving one recorded point breaks its mesh sha and gates.
    adapter, result = _fake_execute(tmp_path, monkeypatch)
    run_path = Path(result.artifacts["run"])
    record = json.loads(run_path.read_text(encoding="utf-8"))
    record["mesh"]["points"][0][0] += 1.0
    run_path.write_text(json.dumps(record), encoding="utf-8")
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_verify_rejects_result_without_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _fake_execute(tmp_path, monkeypatch)
    bare = dataclasses.replace(result, artifacts={})
    assert bare.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(bare) is False
    assert adapter.to_evidence(bare)["status"] == "SIMULATION_INVALID"


def test_to_evidence_includes_validated_quantity_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _fake_execute(tmp_path, monkeypatch)
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    quantity = evidence["quantity_evidence"]
    assert quantity is not None
    assert quantity["status"] == "PHYSICS_VERIFIED"
    assert quantity["target_value"] == BOX_VOLUME_UM3
    assert quantity["extracted_value"] == BOX_VOLUME_UM3
    assert quantity["error_percent"] == 0.0
    assert quantity["output_files"] == [
        result.artifacts["run"],
        result.artifacts["vtk"],
        result.artifacts["msh"],
    ]


# --- P2: discovery must select the installation that runs --------------------


def _clean_meshio_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop any ambient/in-memory meshio so discovery decides alone.

    The submodules go too: a cached ``meshio._helpers`` from the real
    install would otherwise satisfy a later relative import from a
    different package (and the wrong ``MARKER`` breaks that import).
    """

    for key in [
        name
        for name in sys.modules
        if name == "meshio" or name.startswith("meshio.")
    ]:
        monkeypatch.delitem(sys.modules, key, raising=False)
    monkeypatch.delenv(MESHIO_ENV_VAR, raising=False)
    # The adapter inserts the discovered location on sys.path; keep that
    # mutation test-local by snapshotting the list for monkeypatch to restore.
    monkeypatch.setattr(sys, "path", list(sys.path))


def _write_minimal_isolated_install(tmp_path: Path) -> Path:
    """A minimal on-disk meshio install (version only)."""

    root = tmp_path / "isolated"
    (root / "meshio").mkdir(parents=True)
    (root / "meshio" / "__init__.py").write_text(
        '"""Minimal isolated meshio."""\n__version__ = "5.3.5"\n',
        encoding="utf-8",
    )
    return root


def test_discovered_isolated_install_is_used_for_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Absence portion: neutralise discovery (sys.modules holds None)
    # so an ambient Meshio install in the suite interpreter cannot
    # satisfy these assertions -- that is precisely the
    # optional-dependency environment the live probe is meant for.
    _neutralize_meshio_discovery(monkeypatch)
    assert meshio_version() is None
    assert discover_meshio() is None
    assert meshio_available() is False
    # Presence portion: drop the neutralising entries and point at
    # the minimal on-disk install.
    monkeypatch.delitem(sys.modules, "meshio", raising=False)
    root = _write_minimal_isolated_install(tmp_path)
    monkeypatch.setenv(MESHIO_ENV_VAR, str(root))
    assert discover_meshio() == str(root / "meshio")
    assert meshio_version() == "5.3.5"
    assert meshio_available() is True


#: Self-contained fake meshio package, written to disk for the P2
#: execute test. Same predeclared probe numbers, same ASCII VTK /
#: Gmsh save texts as the retained real files. Kept as source text
#: (rather than reusing the in-memory fake) because the point of the
#: test is a real on-disk package discovered through TEXTLAYOUT_MESHIO.
#: ``__VTK_TEXT__`` / ``__MSH_TEXT__`` are replaced with ``repr()`` of
#: the retained files.
_ISOLATED_MESHIO_INIT = '''
"""Isolated fake meshio package (P2 discovery test)."""

from pathlib import Path

__version__ = "5.3.5"
VTK_TEXT = __VTK_TEXT__
MSH_TEXT = __MSH_TEXT__
POINTS = __POINTS__
TRIANGLES = __TRIANGLES__


class Mesh:
    def __init__(self, points, cells):
        self.points = points
        self.cells_dict = {kind: rows for kind, rows in cells}


def write(filename, mesh, file_format=None, **kwargs):
    if file_format == "vtk":
        Path(filename).write_text(VTK_TEXT, encoding="utf-8")
    elif file_format == "gmsh":
        Path(filename).write_text(MSH_TEXT, encoding="utf-8")
    else:
        raise ValueError(f"fake meshio.write only supports vtk/gmsh: {file_format}")


def read(filename):
    return Mesh(
        [[float(v) for v in p] for p in POINTS],
        [("triangle", [list(t) for t in TRIANGLES])],
    )
'''


def test_execute_uses_discovered_isolated_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clean_meshio_modules(monkeypatch)
    root = tmp_path / "isolated"
    (root / "meshio").mkdir(parents=True)
    (root / "meshio" / "__init__.py").write_text(
        _ISOLATED_MESHIO_INIT.replace(
            "__VTK_TEXT__", repr(RETAINED_VTK.read_text(encoding="utf-8"))
        )
        .replace("__MSH_TEXT__", repr(RETAINED_MSH.read_text(encoding="utf-8")))
        .replace("__POINTS__", repr([list(p) for p in BOX_POINTS]))
        .replace("__TRIANGLES__", repr([list(t) for t in BOX_TRIANGLES])),
        encoding="utf-8",
    )
    monkeypatch.setenv(MESHIO_ENV_VAR, str(root))
    try:
        adapter = MeshioAdapter()
        prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
        result = adapter.execute(prepared)
        assert result.status == "executed"
        assert result.extracted_quantities["all_gates_pass"] is True
        assert adapter.verify(result) is True
        assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
        # The module that ran is the isolated on-disk package.
        assert sys.modules["meshio"].__file__ == str(
            root / "meshio" / "__init__.py"
        )
    finally:
        # The adapter imports the isolated package into sys.modules;
        # drop it so later tests (and the live test) decide alone.
        sys.modules.pop("meshio", None)


def test_switching_installations_evicts_cached_submodules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Codex review round 1: deleting only ``meshio`` left ``meshio.*``
    # cached, so the selected package's initializer could reuse the
    # previous installation's helpers while reporting the selected
    # package's version.
    _clean_meshio_modules(monkeypatch)
    first = tmp_path / "first"
    (first / "meshio").mkdir(parents=True)
    (first / "meshio" / "__init__.py").write_text(
        '"""First meshio."""\nfrom ._helpers import MARKER\n__version__ = "5.3.5"\n',
        encoding="utf-8",
    )
    (first / "meshio" / "_helpers.py").write_text(
        '"""First helpers."""\nMARKER = "first"\n', encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(first))
    import meshio  # noqa: PLC0415 - the import under test

    import meshio._helpers  # noqa: F401,PLC0415 - populates the submodule cache

    assert meshio._helpers.MARKER == "first"  # noqa: SLF001
    second = _write_minimal_isolated_install(tmp_path / "second")
    monkeypatch.setenv(MESHIO_ENV_VAR, str(second))
    try:
        assert meshio_version() == "5.3.5"
        assert sys.modules["meshio"].__file__ == str(
            second / "meshio" / "__init__.py"
        )
        # The first installation's submodule must not survive the switch.
        assert "meshio._helpers" not in sys.modules
    finally:
        for key in [
            name
            for name in sys.modules
            if name == "meshio" or name.startswith("meshio.")
        ]:
            sys.modules.pop(key, None)
