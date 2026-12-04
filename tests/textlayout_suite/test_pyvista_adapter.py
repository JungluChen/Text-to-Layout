"""PyVista typed adapter: absent-tool honesty, mesh execution, reference.

The deterministic tests run without PyVista installed: they exercise
the missing-module path, the strict VTK legacy ASCII parser on canned
strings and the retained real file, the divergence-theorem volume and
triangle-area recomputation, the PNG IHDR reader, the predeclared
geometry truth, and the adapter's run path behind a fake ``pyvista``
module whose writer emits the retained real mesh. The live test runs
the adapter against the real pinned PyVista 0.49.3 (VTK 9.7.2); it
runs whenever the pinned package is importable and skips (never
fails) when it is absent (PyVista is an optional ``viz`` extra, not a
core dependency, so CI skips it).
"""

from __future__ import annotations

import dataclasses
import hashlib
import importlib.machinery
import importlib.util
import json
import struct
import sys
import types
import zlib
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
from textlayout.solvers.pyvista_adapter import (
    BOOL_A_BOUNDS_UM,
    BOOL_B1_BOUNDS_UM,
    BOOL_B1_DIFFERENCE_VOLUME_UM3,
    BOOL_B1_INTERSECTION_VOLUME_UM3,
    BOOL_B1_UNION_VOLUME_UM3,
    BOOL_B2_BOUNDS_UM,
    BOOL_B2_DIFFERENCE_VOLUME_UM3,
    BOOL_B2_INTERSECTION_VOLUME_UM3,
    BOOL_B2_UNION_VOLUME_UM3,
    BOX_AREA_UM2,
    BOX_BOUNDS_UM,
    BOX_BOUNDS_XYZ_UM,
    BOX_N_CELLS,
    BOX_N_POINTS,
    BOX_VOLUME_UM3,
    COMPONENT_NAME,
    GATE_MAX_REL_BOX_ERROR,
    GATE_MAX_REL_REREAD_ERROR,
    GATE_MAX_REL_SPHERE_ERROR,
    GATE_MAX_SPHERE_BOUNDS_DEVIATION_UM,
    GATE_MIN_BOOL_CONTROL_REL_ERROR,
    PNG_FILE,
    PYVISTA_ENV_VAR,
    PYVISTA_PIN,
    PYVISTA_SDIST_SHA256,
    PYVISTA_TARBALL_SHA256,
    PYVISTA_VERSION,
    PYVISTA_WHEEL_SHA256,
    SCREENSHOT_HEIGHT,
    SCREENSHOT_WIDTH,
    SPHERE_AREA_UM2,
    SPHERE_CENTER_UM,
    SPHERE_RADIUS_UM,
    SPHERE_RESOLUTION,
    SPHERE_VOLUME_UM3,
    VTK_FILE,
    VTK_VERSION,
    VTK_WHEEL_SHA256,
    PyVistaAdapter,
    PyVistaInput,
    assess_pyvista_run,
    default_input,
    discover_pyvista,
    gate_results,
    mesh_area_um2,
    mesh_bounds_um,
    mesh_sha,
    mesh_volume_um3,
    parse_vtk_legacy_ascii,
    png_dimensions,
    pyvista_available,
    pyvista_version,
    vtk_version,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-05-011013"
RETAINED_RUN = EVIDENCE_DIR / "pyvista_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "pyvista_smoke_input.json"
RETAINED_VTK = EVIDENCE_DIR / "PyVistaProbe.vtk"
RETAINED_PNG = EVIDENCE_DIR / "PyVistaProbe.png"

REAL_VTK_SHA256 = (
    "1999418fcd5e550b19543eda0011e6e6092ab841ac3681d5a3005e5ee013d5c4"
)
REAL_PNG_SHA256 = (
    "696f8e1e1035709ac88177a7cbc671b193226020c2e947c1b5a49d086827199c"
)
REAL_MESH_SHA256 = (
    "2b097051c5a2ec8b4a6b5e327686f3dd4c6c4fd7c4f2b5ea6d483e4cd02d1a11"
)

#: The retained .vtk file's points and triangles, in file order.
EXPECTED_POINTS = [
    (0.0, 0.0, 0.0),
    (60.0, 0.0, 0.0),
    (0.0, 50.0, 0.0),
    (60.0, 50.0, 0.0),
    (0.0, 0.0, 10.0),
    (60.0, 0.0, 10.0),
    (0.0, 50.0, 10.0),
    (60.0, 50.0, 10.0),
]
EXPECTED_TRIANGLES = [
    (0, 4, 2),
    (4, 6, 2),
    (5, 1, 7),
    (1, 3, 7),
    (0, 1, 4),
    (1, 5, 4),
    (6, 7, 2),
    (7, 3, 2),
    (1, 0, 3),
    (0, 2, 3),
    (4, 5, 6),
    (5, 7, 6),
]

#: Classic-form VTK tetrahedron: (0,0,0), (60,0,0), (0,50,0), (0,0,10).
#: Volume |det|/6 = 5000.0 um^3; faces 1500 + 300 + 250 + 1550 = 3600.0 um^2.
TETRA_VTK_TEXT = (
    "# vtk DataFile Version 5.1\n"
    "vtk output\n"
    "ASCII\n"
    "DATASET POLYDATA\n"
    "POINTS 4 float\n"
    "0 0 0 60 0 0 0 50 0 0 0 10\n"
    "POLYGONS 4 16\n"
    "3 0 2 1 3 0 1 3 3 0 3 2 3 1 2 3\n"
)


def _neutralize_pyvista_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient PyVista discovery surface for hermetic tests.

    PyVista is discovered from ``TEXTLAYOUT_PYVISTA`` and from the
    importable ``pyvista`` module. Both are neutralized here; the
    hermetic tests below must not depend on a PyVista install that
    happens to be installed on the machine running the suite.
    ``sys.modules["pyvista"] = None`` makes ``find_spec`` raise
    ``ModuleNotFoundError``, which discovery reports as absent.
    """

    monkeypatch.delenv(PYVISTA_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "pyvista", None)
    monkeypatch.setitem(sys.modules, "vtk", None)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``PyVistaAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="PyVistaProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _minimal_png(width: int, height: int) -> bytes:
    """A valid all-black PNG with the requested IHDR dimensions."""

    def chunk(typ: bytes, data: bytes) -> bytes:
        out = struct.pack(">I", len(data)) + typ + data
        return out + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\x00" * (width * 3) for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _box_vtk_text() -> str:
    """The predeclared box mesh as ASCII VTK (OFFSETS/CONNECTIVITY form)."""

    points = EXPECTED_POINTS
    triangles = EXPECTED_TRIANGLES
    flat = " ".join(f"{v:g}" for p in points for v in p)
    offsets = [3 * i for i in range(len(triangles) + 1)]
    conn = " ".join(str(i) for t in triangles for i in t)
    return "\n".join(
        [
            "# vtk DataFile Version 5.1",
            "vtk output",
            "ASCII",
            "DATASET POLYDATA",
            f"POINTS {len(points)} float",
            flat,
            f"POLYGONS {len(offsets)} {len(triangles) * 3}",
            "OFFSETS vtktypeint64",
            " ".join(str(v) for v in offsets),
            "CONNECTIVITY vtktypeint64",
            conn,
            "",
        ]
    )


# --- Fake pyvista module (C4, deterministic, no real PyVista) ----------------


class _FakeMesh:
    """A mesh reporting predeclared numbers; booleans use the control table."""

    def __init__(
        self,
        *,
        volume: float,
        area: float,
        bounds: tuple[float, float, float, float, float, float],
        n_points: int,
        n_cells: int,
        bounds_key: tuple[float, ...] | None = None,
        save_text: str | None = None,
    ) -> None:
        self.volume = volume
        self.area = area
        self.bounds = bounds
        self.n_points = n_points
        self.n_cells = n_cells
        self._bounds_key = bounds_key
        self._save_text = save_text

    def triangulate(self) -> _FakeMesh:
        return self

    def save(self, path: str, binary: bool = False) -> None:
        _ = binary
        if self._save_text is None:
            raise ValueError("fake mesh has no save text")
        Path(path).write_text(self._save_text, encoding="utf-8")

    def _boolean(self, op: str, other: Any) -> _FakeMesh:
        key = (self._bounds_key, other._bounds_key, op)
        if key not in _CONTROL_MESHES:
            raise ValueError(f"fake boolean only supports the probe pairs: {key}")
        return _CONTROL_MESHES[key]

    def boolean_union(self, other: Any) -> _FakeMesh:
        return self._boolean("union", other)

    def boolean_intersection(self, other: Any) -> _FakeMesh:
        return self._boolean("intersection", other)

    def boolean_difference(self, other: Any) -> _FakeMesh:
        return self._boolean("difference", other)


def _box_mesh(*, volume: float = 29999.999999999993) -> _FakeMesh:
    return _FakeMesh(
        volume=volume,
        area=BOX_AREA_UM2,
        bounds=BOX_BOUNDS_XYZ_UM,
        n_points=BOX_N_POINTS,
        n_cells=BOX_N_CELLS,
        bounds_key=BOX_BOUNDS_UM,
        save_text=_box_vtk_text(),
    )


def _sphere_mesh() -> _FakeMesh:
    return _FakeMesh(
        volume=4178.175601463019,
        area=1255.0442519717385,
        bounds=(
            -9.996456146240234,
            9.996456146240234,
            -9.996456146240234,
            9.996456146240234,
            -10.0,
            10.0,
        ),
        n_points=842,
        n_cells=1680,
    )


def _control_mesh(volume: float, area: float, bounds: tuple[float, ...]) -> _FakeMesh:
    return _FakeMesh(
        volume=volume,
        area=area,
        bounds=(bounds[0], bounds[1], bounds[2], bounds[3], bounds[4], bounds[5]),
        n_points=24,
        n_cells=28,
    )


#: The recorded wrong VTK-filter numbers for both boolean pairs.
_CONTROL_MESHES: dict[tuple[Any, Any, str], _FakeMesh] = {
    (BOX_BOUNDS_UM, BOOL_B1_BOUNDS_UM, "union"): _control_mesh(
        41428.57142857142, 10600.0, (0.0, 100.0, 0.0, 50.0, 0.0, 10.0)
    ),
    (BOX_BOUNDS_UM, BOOL_B1_BOUNDS_UM, "intersection"): _control_mesh(
        16666.666666666642, 5800.0, (40.0, 60.0, 0.0, 50.0, 0.0, 10.0)
    ),
    (BOX_BOUNDS_UM, BOOL_B1_BOUNDS_UM, "difference"): _control_mesh(
        12500.000000000007, 8200.0, (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
    ),
    (BOX_BOUNDS_UM, BOOL_B2_BOUNDS_UM, "union"): _control_mesh(
        55857.14285714287, 14250.0, (0.0, 100.0, 0.0, 60.0, 0.0, 15.0)
    ),
    (BOX_BOUNDS_UM, BOOL_B2_BOUNDS_UM, "intersection"): _control_mesh(
        3851.8518518518704, 2250.0, (40.0, 60.0, 10.0, 50.0, 5.0, 15.0)
    ),
    (BOX_BOUNDS_UM, BOOL_B2_BOUNDS_UM, "difference"): _control_mesh(
        26153.846153846163, 8250.0, (0.0, 60.0, 0.0, 50.0, 0.0, 15.0)
    ),
}


class _FakePlotter:
    """Off-screen plotter fake: screenshot writes a minimal valid PNG."""

    def __init__(self, *, off_screen: bool, window_size: Any) -> None:
        self.off_screen = off_screen
        self.window_size = window_size

    def add_mesh(self, mesh: Any, **kwargs: Any) -> None:
        _ = (mesh, kwargs)

    def add_axes(self) -> None:
        pass

    def screenshot(self, path: str) -> None:
        width, height = self.window_size
        Path(path).write_bytes(_minimal_png(int(width), int(height)))

    def close(self) -> None:
        pass


def _install_fake_pyvista(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, wrong_volume: bool = False
) -> types.ModuleType:
    """Install a fake ``pyvista`` (+ ``vtk``) module with real probe semantics.

    The fake mirrors the real 0.49.3 semantics the adapter depends on:
    ``Box(bounds=...)`` / ``Sphere(radius, center, theta/phi)`` build
    meshes reporting the predeclared probe numbers; ``read`` returns
    the predeclared box mesh; ``Plotter(off_screen=True)`` screenshots
    a minimal valid 640x480 PNG; the boolean methods return the
    recorded wrong VTK-filter numbers for the two probe pairs. The
    fake reports the pinned PyVista 0.49.3 / VTK 9.7.2 versions.
    """

    pkg_dir = tmp_path / "pyvista"
    pkg_dir.mkdir(exist_ok=True)
    pkg_init = pkg_dir / "__init__.py"
    pkg_init.write_text('"""Fake pyvista package."""\n', encoding="utf-8")
    vtk_init = tmp_path / "vtk.py"
    vtk_init.write_text('"""Fake vtk module."""\n', encoding="utf-8")

    fake = types.ModuleType("pyvista")
    fake.__version__ = "0.49.3"
    fake.__spec__ = importlib.machinery.ModuleSpec(
        "pyvista", loader=None, origin=str(pkg_init)
    )
    fake.__path__ = [str(pkg_dir)]

    def _box(bounds: Any, **kwargs: Any) -> _FakeMesh:
        _ = kwargs
        if tuple(bounds) != BOX_BOUNDS_UM and tuple(bounds) not in (
            BOOL_B1_BOUNDS_UM,
            BOOL_B2_BOUNDS_UM,
        ):
            raise ValueError(f"fake Box only supports the probe bounds: {bounds}")
        if tuple(bounds) == BOX_BOUNDS_UM:
            return _box_mesh(volume=1.0 if wrong_volume else 29999.999999999993)
        return _FakeMesh(
            volume=30000.0,
            area=BOX_AREA_UM2,
            bounds=BOX_BOUNDS_XYZ_UM,
            n_points=BOX_N_POINTS,
            n_cells=BOX_N_CELLS,
            bounds_key=tuple(bounds),
        )

    fake.Box = _box

    def _sphere(
        radius: Any, center: Any, theta_resolution: Any, phi_resolution: Any
    ) -> _FakeMesh:
        if (
            float(radius) != SPHERE_RADIUS_UM
            or tuple(center) != SPHERE_CENTER_UM
            or int(theta_resolution) != SPHERE_RESOLUTION
            or int(phi_resolution) != SPHERE_RESOLUTION
        ):
            raise ValueError("fake Sphere only supports the probe sphere")
        return _sphere_mesh()

    fake.Sphere = _sphere
    fake.read = lambda path: _box_mesh()
    fake.Plotter = _FakePlotter

    fake_vtk = types.ModuleType("vtk")
    fake_vtk.VTK_VERSION = "9.7.2"
    fake_vtk.__spec__ = importlib.machinery.ModuleSpec(
        "vtk", loader=None, origin=str(vtk_init)
    )

    monkeypatch.setitem(sys.modules, "pyvista", fake)
    monkeypatch.setitem(sys.modules, "vtk", fake_vtk)
    return fake


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_pyvista_is_a_python_only_probe() -> None:
    spec = load_probe_specs()[91]
    assert spec.modules == ("pyvista",)
    assert spec.executables == ()
    assert spec.env_var is None
    assert spec.kind == "python"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 91)
    spec = ToolProbeSpec(target_id=91, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(PYVISTA_ENV_VAR, raising=False)
    _install_fake_pyvista(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 91)
    probe = probe_target(target, load_probe_specs()[91], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None and probe.path.endswith("__init__.py")


# --- Adapter shape and absent-module honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = PyVistaAdapter()
    assert adapter.name == "pyvista"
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


def test_absent_pyvista_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pyvista_discovery(monkeypatch)
    assert discover_pyvista() is None
    assert pyvista_version() is None
    assert vtk_version() is None
    assert pyvista_available() is False
    adapter = PyVistaAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "pyvista"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "pyvista_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_pyvista_version"] == PYVISTA_VERSION
    assert evidence["required_vtk_version"] == VTK_VERSION
    assert evidence["wheel_sha256"] == PYVISTA_WHEEL_SHA256
    assert evidence["source_pin"] == PYVISTA_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pyvista_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = PyVistaAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_pyvista_discovery(monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="pyvista", readiness_level=2, reason="no dir"
    )
    result = PyVistaAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact mesh reference (C5, no PyVista needed) ----------------------------


def test_exact_reference_matches_predeclared_values() -> None:
    assert BOX_BOUNDS_UM == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
    assert BOX_VOLUME_UM3 == 30000.0
    assert BOX_AREA_UM2 == 8200.0
    assert BOX_BOUNDS_XYZ_UM == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
    assert BOX_N_POINTS == 8
    assert BOX_N_CELLS == 12
    assert SPHERE_RADIUS_UM == 10.0
    assert SPHERE_CENTER_UM == (0.0, 0.0, 0.0)
    assert SPHERE_RESOLUTION == 60
    assert SPHERE_VOLUME_UM3 == pytest.approx(4188.790204786391, rel=1e-12)
    assert SPHERE_AREA_UM2 == pytest.approx(1256.6370614359173, rel=1e-12)
    assert SCREENSHOT_WIDTH == 640
    assert SCREENSHOT_HEIGHT == 480
    assert BOOL_A_BOUNDS_UM == BOX_BOUNDS_UM
    assert BOOL_B1_BOUNDS_UM == (40.0, 100.0, 0.0, 50.0, 0.0, 10.0)
    assert BOOL_B1_UNION_VOLUME_UM3 == 50000.0
    assert BOOL_B1_INTERSECTION_VOLUME_UM3 == 10000.0
    assert BOOL_B1_DIFFERENCE_VOLUME_UM3 == 20000.0
    assert BOOL_B2_BOUNDS_UM == (40.0, 100.0, 10.0, 60.0, 5.0, 15.0)
    assert BOOL_B2_UNION_VOLUME_UM3 == 56000.0
    assert BOOL_B2_INTERSECTION_VOLUME_UM3 == 4000.0
    assert BOOL_B2_DIFFERENCE_VOLUME_UM3 == 26000.0
    assert GATE_MAX_REL_BOX_ERROR == 1e-9
    assert GATE_MAX_REL_REREAD_ERROR == 1e-9
    assert GATE_MAX_REL_SPHERE_ERROR == 1e-2
    assert GATE_MAX_SPHERE_BOUNDS_DEVIATION_UM == 0.1
    assert GATE_MIN_BOOL_CONTROL_REL_ERROR == 0.05
    assert PYVISTA_VERSION == "0.49.3"
    assert VTK_VERSION == "9.7.2"
    assert PYVISTA_PIN == "587a5b7873777fdf6b028bf34639038cf5abc261"
    assert PYVISTA_WHEEL_SHA256 == (
        "284f09c4b6d8cb2e2042f149a1deefef67adc09cab511535acdd11c1c74f1e63"
    )
    assert VTK_WHEEL_SHA256 == (
        "2a68d4c3fe9bc710cb27f59f32a1ed3aba6e1993a1f35fa9b8e0096f3e7c48b5"
    )
    assert PYVISTA_SDIST_SHA256 == (
        "459490c04201ac9126cb73e5e6788fd10d9839f6e1d7f177b6ba7ffa448070d3"
    )
    assert PYVISTA_TARBALL_SHA256 == (
        "6f9ffcbb71dae10dd9d6ed5bef8f24d20f1fa86546c49163605ec3ff766c2188"
    )
    assert COMPONENT_NAME == "PyVistaProbe"
    assert VTK_FILE == "PyVistaProbe.vtk"
    assert PNG_FILE == "PyVistaProbe.png"
    # First-principles check: box 60x50x10, sphere 4/3*pi*r^3 and 4*pi*r^2.
    assert 60.0 * 50.0 * 10.0 == BOX_VOLUME_UM3
    assert 2.0 * (60.0 * 50.0 + 60.0 * 10.0 + 50.0 * 10.0) == BOX_AREA_UM2
    assert 4.0 / 3.0 * 3.141592653589793 * 1000.0 == pytest.approx(
        SPHERE_VOLUME_UM3, rel=1e-12
    )
    assert 4.0 * 3.141592653589793 * 100.0 == pytest.approx(
        SPHERE_AREA_UM2, rel=1e-12
    )
    # Boolean truths: union counts the overlap once; pair 2 overlaps
    # 20 x 40 x 5 = 4000 um^3.
    assert 30000.0 + 30000.0 - 20.0 * 50.0 * 10.0 == BOOL_B1_UNION_VOLUME_UM3
    assert 20.0 * 50.0 * 10.0 == BOOL_B1_INTERSECTION_VOLUME_UM3
    assert 30000.0 - 10000.0 == BOOL_B1_DIFFERENCE_VOLUME_UM3
    assert 30000.0 + 30000.0 - 4000.0 == BOOL_B2_UNION_VOLUME_UM3
    assert 20.0 * 40.0 * 5.0 == BOOL_B2_INTERSECTION_VOLUME_UM3
    assert 30000.0 - 4000.0 == BOOL_B2_DIFFERENCE_VOLUME_UM3
    assert default_input().pyvista_version == PYVISTA_VERSION
    assert default_input().vtk_version == VTK_VERSION
    assert default_input().wheel_sha256 == PYVISTA_WHEEL_SHA256
    assert default_input().git_pin == PYVISTA_PIN
    assert default_input().component_name == COMPONENT_NAME
    assert default_input().vtk_file == VTK_FILE
    assert default_input().box_bounds_um == BOX_BOUNDS_UM
    assert default_input().sphere_radius_um == SPHERE_RADIUS_UM


def test_retained_input_parses_as_default_input() -> None:
    parsed = PyVistaInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert parsed == default_input()
    assert RETAINED_INPUT.read_text(encoding="utf-8") == (
        default_input().model_dump_json(indent=2) + "\n"
    )


# --- Strict VTK legacy ASCII reader (C4, no PyVista needed) ------------------


def test_vtk_parser_reads_retained_vtk() -> None:
    text = RETAINED_VTK.read_text(encoding="utf-8")
    assert hashlib.sha256(RETAINED_VTK.read_bytes()).hexdigest() == REAL_VTK_SHA256
    parsed = parse_vtk_legacy_ascii(text)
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
    parsed = parse_vtk_legacy_ascii(TETRA_VTK_TEXT)
    points = parsed["points"]
    triangles = parsed["triangles"]
    assert len(points) == 4
    assert len(triangles) == 4
    assert mesh_volume_um3(points, triangles) == pytest.approx(5000.0, rel=1e-12)
    assert mesh_area_um2(points, triangles) == pytest.approx(3600.0, rel=1e-12)
    assert mesh_bounds_um(points) == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)


def test_vtk_parser_rejects_binary() -> None:
    with pytest.raises(ValueError, match="not ASCII"):
        parse_vtk_legacy_ascii(
            "# vtk DataFile Version 5.1\nvtk output\nBINARY\nDATASET POLYDATA\n"
        )


def test_vtk_parser_rejects_non_polydata() -> None:
    with pytest.raises(ValueError, match="not POLYDATA"):
        parse_vtk_legacy_ascii(
            "# vtk DataFile Version 5.1\nvtk output\nASCII\nDATASET UNSTRUCTURED_GRID\n"
        )


def test_vtk_parser_rejects_non_triangle() -> None:
    with pytest.raises(ValueError, match="must be triangulated"):
        parse_vtk_legacy_ascii(
            "# vtk DataFile Version 5.1\nvtk output\nASCII\nDATASET POLYDATA\n"
            "POINTS 4 float\n0 0 0 60 0 0 0 50 0 0 0 10\n"
            "POLYGONS 1 5\n4 0 1 2 3\n"
        )


def test_vtk_parser_rejects_out_of_range_index() -> None:
    with pytest.raises(ValueError, match="out of range"):
        parse_vtk_legacy_ascii(
            "# vtk DataFile Version 5.1\nvtk output\nASCII\nDATASET POLYDATA\n"
            "POINTS 4 float\n0 0 0 60 0 0 0 50 0 0 0 10\n"
            "POLYGONS 1 4\n3 0 1 9\n"
        )


def test_vtk_parser_rejects_truncated_points() -> None:
    with pytest.raises(ValueError, match="unexpected end"):
        parse_vtk_legacy_ascii(
            "# vtk DataFile Version 5.1\nvtk output\nASCII\nDATASET POLYDATA\n"
            "POINTS 8 float\n0 0 0 60 0 0\n"
        )


def test_png_dimensions_read_retained_screenshot() -> None:
    data = RETAINED_PNG.read_bytes()
    assert hashlib.sha256(data).hexdigest() == REAL_PNG_SHA256
    assert png_dimensions(data) == (SCREENSHOT_WIDTH, SCREENSHOT_HEIGHT)


def test_png_dimensions_read_minimal_png() -> None:
    assert png_dimensions(_minimal_png(640, 480)) == (640, 480)
    assert png_dimensions(_minimal_png(320, 200)) == (320, 200)


def test_png_dimensions_rejects_non_png() -> None:
    with pytest.raises(ValueError, match="not a PNG"):
        png_dimensions(b"not a png file at all, just text........")


def test_gate_results_match_real_run() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    geometries = record["geometries"]
    gates = gate_results(
        pyvista_version=record["pyvista_version"],
        vtk_version=record["vtk_version"],
        box_volume_um3=geometries["box"]["pyvista_volume_um3"],
        box_area_um2=geometries["box"]["pyvista_area_um2"],
        box_bounds_um=tuple(geometries["box"]["pyvista_bounds_um"]),
        box_n_points=geometries["box"]["pyvista_n_points"],
        box_n_cells=geometries["box"]["pyvista_n_cells"],
        sphere_volume_um3=geometries["sphere"]["pyvista_volume_um3"],
        sphere_area_um2=geometries["sphere"]["pyvista_area_um2"],
        sphere_bounds_um=tuple(geometries["sphere"]["pyvista_bounds_um"]),
        reread_volume_um3=record["results"]["reread_volume_um3"],
        reread_area_um2=record["results"]["reread_area_um2"],
        reread_bounds_um=tuple(record["results"]["reread_bounds_um"]),
        reread_n_points=record["results"]["reread_n_points"],
        reread_n_cells=record["results"]["reread_n_cells"],
        pyvista_reread_volume_um3=record["pyvista_reread"]["volume_um3"],
        pyvista_reread_area_um2=record["pyvista_reread"]["area_um2"],
        pyvista_reread_bounds_um=tuple(record["pyvista_reread"]["bounds_um"]),
        screenshot_width=record["screenshot_width"],
        screenshot_height=record["screenshot_height"],
        screenshot_bytes=record["screenshot_bytes"],
        bool_control_union_rel_error=record["boolean_negative_control"][
            "pair1"
        ]["union_rel_volume_error"],
    )
    assert len(gates) == 25
    assert all(gates.values())


# --- Fake-module execution path (C4, deterministic, no real PyVista) ---------


def test_fake_pyvista_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(PYVISTA_ENV_VAR, raising=False)
    _install_fake_pyvista(monkeypatch, tmp_path)
    assert pyvista_available() is True
    assert pyvista_version() == PYVISTA_VERSION
    assert vtk_version() == VTK_VERSION
    assert discover_pyvista() is not None
    adapter = PyVistaAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["box_volume_um3"] == pytest.approx(
        29999.999999999993, rel=1e-12
    )
    assert result.extracted_quantities["box_area_um2"] == BOX_AREA_UM2
    assert result.extracted_quantities["box_bounds_um"] == [0.0, 60.0, 0.0, 50.0, 0.0, 10.0]
    assert result.extracted_quantities["box_n_points"] == BOX_N_POINTS
    assert result.extracted_quantities["box_n_cells"] == BOX_N_CELLS
    assert result.extracted_quantities["sphere_volume_um3"] == pytest.approx(
        4178.175601463019, rel=1e-12
    )
    assert result.extracted_quantities["sphere_area_um2"] == pytest.approx(
        1255.0442519717385, rel=1e-12
    )
    assert result.extracted_quantities["reread_volume_um3"] == BOX_VOLUME_UM3
    assert result.extracted_quantities["reread_area_um2"] == BOX_AREA_UM2
    assert result.extracted_quantities["pyvista_reread_volume_um3"] == pytest.approx(
        29999.999999999993, rel=1e-12
    )
    assert result.extracted_quantities["screenshot_width"] == SCREENSHOT_WIDTH
    assert result.extracted_quantities["screenshot_height"] == SCREENSHOT_HEIGHT
    assert result.extracted_quantities["screenshot_bytes"] > 0
    assert result.extracted_quantities["rel_box_volume_error"] == pytest.approx(
        2.4253192047278088e-16, rel=1e-9
    )
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_pyvista_version"] == PYVISTA_VERSION
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.box_volume_um3 == BOX_VOLUME_UM3
    assert assessment.box_area_um2 == BOX_AREA_UM2
    assert assessment.box_n_points == BOX_N_POINTS
    assert assessment.box_n_cells == BOX_N_CELLS
    assert assessment.reread_volume_um3 == BOX_VOLUME_UM3
    assert assessment.pyvista_reread_volume_um3 == pytest.approx(
        29999.999999999993, rel=1e-12
    )
    assert assessment.screenshot_width == SCREENSHOT_WIDTH
    assert assessment.screenshot_height == SCREENSHOT_HEIGHT
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    # A second build in the same process works: the fake has no
    # global-state guard, and the adapter builds fresh objects per run.
    prepared2 = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run-2")
    result2 = adapter.execute(prepared2)
    assert result2.status == "executed"
    assert result2.extracted_quantities["all_gates_pass"] is True


def test_fake_pyvista_wrong_volume_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(PYVISTA_ENV_VAR, raising=False)
    _install_fake_pyvista(monkeypatch, tmp_path, wrong_volume=True)
    adapter = PyVistaAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.readiness_level == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = PyVistaAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.box_volume_um3 == BOX_VOLUME_UM3
    assert assessment.box_area_um2 == BOX_AREA_UM2
    assert assessment.box_bounds_um == BOX_BOUNDS_XYZ_UM
    assert assessment.box_n_points == BOX_N_POINTS
    assert assessment.box_n_cells == BOX_N_CELLS
    assert assessment.sphere_volume_um3 == pytest.approx(4178.175601463019, rel=1e-12)
    assert assessment.sphere_area_um2 == pytest.approx(1255.0442519717385, rel=1e-12)
    assert assessment.sphere_bounds_um == (
        -9.996456146240234,
        9.996456146240234,
        -9.996456146240234,
        9.996456146240234,
        -10.0,
        10.0,
    )
    assert assessment.reread_volume_um3 == BOX_VOLUME_UM3
    assert assessment.reread_area_um2 == BOX_AREA_UM2
    assert assessment.reread_bounds_um == BOX_BOUNDS_XYZ_UM
    assert assessment.pyvista_reread_volume_um3 == pytest.approx(
        29999.999999999993, rel=1e-12
    )
    assert assessment.pyvista_reread_area_um2 == BOX_AREA_UM2
    assert assessment.pyvista_reread_bounds_um == BOX_BOUNDS_XYZ_UM
    assert assessment.screenshot_width == SCREENSHOT_WIDTH
    assert assessment.screenshot_height == SCREENSHOT_HEIGHT
    assert assessment.screenshot_bytes == 21760
    assert assessment.rel_box_volume_error == pytest.approx(
        2.4253192047278088e-16, rel=1e-9
    )
    assert assessment.rel_box_area_error == 0.0
    assert assessment.rel_sphere_volume_error == pytest.approx(
        0.002534049881811408, rel=1e-9
    )
    assert assessment.rel_sphere_area_error == pytest.approx(
        0.0012675174981380455, rel=1e-9
    )
    assert assessment.rel_reread_volume_error == 0.0
    assert assessment.rel_reread_area_error == 0.0
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_vtk_matches_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert record["vtk_sha256"] == REAL_VTK_SHA256
    assert record["vtk_bytes"] == RETAINED_VTK.stat().st_size
    assert record["screenshot_sha256"] == REAL_PNG_SHA256
    assert record["screenshot_bytes"] == RETAINED_PNG.stat().st_size
    assert record["mesh_sha256"] == REAL_MESH_SHA256
    assert record["pyvista_version"] == "0.49.3"
    assert record["vtk_version"] == "9.7.2"
    assert record["boolean_negative_control"]["pair1"]["union_rel_volume_error"] == (
        pytest.approx(0.1714285714285716, rel=1e-12)
    )
    assert record["boolean_negative_control"]["pair2"]["operations"][
        "intersection"
    ]["bounds_um"] == [40.0, 60.0, 10.0, 50.0, 5.0, 15.0]
    assert record["boolean_negative_control"]["excluded"] is True
    parsed = parse_vtk_legacy_ascii(RETAINED_VTK.read_text(encoding="utf-8"))
    assert record["mesh"]["points"] == [list(p) for p in parsed["points"]]
    assert record["mesh"]["triangles"] == [list(t) for t in parsed["triangles"]]
    assert record["input_file_hashes"]["pyvista_smoke_input.json"] == (
        hashlib.sha256(RETAINED_INPUT.read_bytes()).hexdigest()
    )
    assert record["output_file_hashes"][VTK_FILE] == REAL_VTK_SHA256


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["mesh"]["points"][0] = [99999.0, 50000.0, 0.0]
    record["all_gates_pass"] = True
    assessment = assess_pyvista_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_recorded_volume() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["geometries"]["box"]["pyvista_volume_um3"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_pyvista_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_reread_volume() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["results"]["reread_volume_um3"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_pyvista_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_pyvista_reread_volume() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["pyvista_reread"]["volume_um3"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_pyvista_run(record)
    assert assessment.all_gates_pass is False


# --- Live test (real PyVista; runs when the pinned package is present) -------


def test_live_pyvista_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned PyVista 0.49.3 (VTK 9.7.2).

    PyVista is an optional ``viz`` extra (absent from the locked core
    install), so this skips in CI (never fails) and runs wherever the
    pinned isolated install is present.
    """

    if not pyvista_available():
        pytest.skip("pinned PyVista 0.49.3 (VTK 9.7.2) not importable")
    adapter = PyVistaAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["box_volume_um3"] == pytest.approx(
        BOX_VOLUME_UM3, rel=GATE_MAX_REL_BOX_ERROR
    )
    assert result.extracted_quantities["reread_volume_um3"] == pytest.approx(
        BOX_VOLUME_UM3, rel=GATE_MAX_REL_REREAD_ERROR
    )
    assert result.extracted_quantities["sphere_volume_um3"] == pytest.approx(
        SPHERE_VOLUME_UM3, rel=GATE_MAX_REL_SPHERE_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "live-run")
    assert assessment.all_gates_pass is True


# --- P1: verify/to_evidence must not trust the cached flag --------------------


def _fake_execute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[PyVistaAdapter, Any]:
    """Run the fake-module probe once and return (adapter, executed result)."""

    monkeypatch.delenv(PYVISTA_ENV_VAR, raising=False)
    _install_fake_pyvista(monkeypatch, tmp_path)
    adapter = PyVistaAdapter()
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
    result.extracted_quantities["box_volume_um3"] = 1.0
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


def test_verify_rejects_nonfinite_volume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter, result = _fake_execute(tmp_path, monkeypatch)
    result.extracted_quantities["box_volume_um3"] = float("inf")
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
    assert quantity["extracted_value"] == pytest.approx(
        29999.999999999993, rel=1e-12
    )
    assert quantity["error_percent"] == pytest.approx(
        2.4253192047278088e-14, rel=1e-9
    )
    assert quantity["output_files"] == [
        result.artifacts["run"],
        result.artifacts["vtk"],
        result.artifacts["png"],
    ]


# --- P2: discovery must select the installation that runs --------------------


def _clean_pyvista_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop any ambient/in-memory pyvista/vtk so discovery decides alone."""

    monkeypatch.delitem(sys.modules, "pyvista", raising=False)
    monkeypatch.delitem(sys.modules, "vtk", raising=False)
    monkeypatch.delenv(PYVISTA_ENV_VAR, raising=False)
    # The adapter inserts the discovered location on sys.path; keep that
    # mutation test-local by snapshotting the list for monkeypatch to restore.
    monkeypatch.setattr(sys, "path", list(sys.path))


def _write_minimal_isolated_install(tmp_path: Path) -> Path:
    """A minimal on-disk pyvista+vtk install (versions only)."""

    root = tmp_path / "isolated"
    (root / "pyvista").mkdir(parents=True)
    (root / "pyvista" / "__init__.py").write_text(
        '"""Minimal isolated pyvista."""\n__version__ = "0.49.3"\n',
        encoding="utf-8",
    )
    (root / "vtk").mkdir()
    (root / "vtk" / "__init__.py").write_text(
        '"""Minimal isolated vtk."""\nVTK_VERSION = "9.7.2"\n',
        encoding="utf-8",
    )
    return root


def test_discovered_isolated_install_is_used_for_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Absence portion: neutralise discovery (sys.modules holds None)
    # so an ambient PyVista install in the suite interpreter cannot
    # satisfy these assertions -- that is precisely the
    # optional-dependency environment the live probe is meant for.
    _neutralize_pyvista_discovery(monkeypatch)
    assert pyvista_version() is None
    assert vtk_version() is None
    assert pyvista_available() is False
    # Isolated portion: drop the neutralising None entries so the
    # isolated package can be imported, and snapshot sys.path so the
    # adapter's insertion stays test-local.
    monkeypatch.delitem(sys.modules, "pyvista", raising=False)
    monkeypatch.delitem(sys.modules, "vtk", raising=False)
    monkeypatch.setattr(sys, "path", list(sys.path))
    root = _write_minimal_isolated_install(tmp_path)
    monkeypatch.setenv(PYVISTA_ENV_VAR, str(root))
    try:
        assert discover_pyvista() == str(root / "pyvista")
        assert pyvista_version() == PYVISTA_VERSION
        assert vtk_version() == VTK_VERSION
        assert pyvista_available() is True
        # The imported module really is the isolated one, not an ambient copy.
        assert sys.modules["pyvista"].__file__ == str(root / "pyvista" / "__init__.py")
        assert sys.modules["vtk"].__file__ == str(root / "vtk" / "__init__.py")
    finally:
        # The adapter imports the isolated package into sys.modules;
        # drop it so later tests (and the live test) decide alone.
        sys.modules.pop("pyvista", None)
        sys.modules.pop("vtk", None)


#: Self-contained fake pyvista package, written to disk for the P2
#: execute test. Same predeclared probe numbers, same recorded wrong
#: boolean numbers, same ASCII VTK save text and minimal-PNG
#: screenshot as the in-memory fake. Kept as source text (rather
#: than reusing the in-memory fake) because the point of the test is
#: a real on-disk package discovered through TEXTLAYOUT_PYVISTA.
#: ``__VTK_TEXT__`` is replaced with ``repr()`` of the retained VTK.
_ISOLATED_PYVISTA_INIT = '''
"""Isolated fake pyvista package (P2 discovery test)."""

import struct
import zlib
from pathlib import Path

__version__ = "0.49.3"
VTK_TEXT = __VTK_TEXT__


def _png(width, height):
    def chunk(typ, data):
        out = struct.pack(">I", len(data)) + typ + data
        return out + struct.pack(">I", zlib.crc32(typ + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\\x00" + b"\\x00" * (width * 3) for _ in range(height))
    return (
        b"\\x89PNG\\r\\n\\x1a\\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


class _Mesh:
    def __init__(self, volume, area, bounds, n_points, n_cells, key=None, save_text=None):
        self.volume = volume
        self.area = area
        self.bounds = bounds
        self.n_points = n_points
        self.n_cells = n_cells
        self._key = key
        self._save_text = save_text

    def triangulate(self):
        return self

    def save(self, path, binary=False):
        Path(path).write_text(self._save_text, encoding="utf-8")

    def _boolean(self, op, other):
        return _CONTROL[(self._key, other._key, op)]

    def boolean_union(self, other):
        return self._boolean("union", other)

    def boolean_intersection(self, other):
        return self._boolean("intersection", other)

    def boolean_difference(self, other):
        return self._boolean("difference", other)


def _control(volume, area, bounds):
    return _Mesh(volume, area, bounds, 24, 28)


_CONTROL = {
    ((0.0, 60.0, 0.0, 50.0, 0.0, 10.0), (40.0, 100.0, 0.0, 50.0, 0.0, 10.0), "union"): _control(
        41428.57142857142, 10600.0, (0.0, 100.0, 0.0, 50.0, 0.0, 10.0)
    ),
    ((0.0, 60.0, 0.0, 50.0, 0.0, 10.0), (40.0, 100.0, 0.0, 50.0, 0.0, 10.0), "intersection"): _control(
        16666.666666666642, 5800.0, (40.0, 60.0, 0.0, 50.0, 0.0, 10.0)
    ),
    ((0.0, 60.0, 0.0, 50.0, 0.0, 10.0), (40.0, 100.0, 0.0, 50.0, 0.0, 10.0), "difference"): _control(
        12500.000000000007, 8200.0, (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
    ),
    ((0.0, 60.0, 0.0, 50.0, 0.0, 10.0), (40.0, 100.0, 10.0, 60.0, 5.0, 15.0), "union"): _control(
        55857.14285714287, 14250.0, (0.0, 100.0, 0.0, 60.0, 0.0, 15.0)
    ),
    ((0.0, 60.0, 0.0, 50.0, 0.0, 10.0), (40.0, 100.0, 10.0, 60.0, 5.0, 15.0), "intersection"): _control(
        3851.8518518518704, 2250.0, (40.0, 60.0, 10.0, 50.0, 5.0, 15.0)
    ),
    ((0.0, 60.0, 0.0, 50.0, 0.0, 10.0), (40.0, 100.0, 10.0, 60.0, 5.0, 15.0), "difference"): _control(
        26153.846153846163, 8250.0, (0.0, 60.0, 0.0, 50.0, 0.0, 15.0)
    ),
}


def Box(bounds, **kwargs):
    if tuple(bounds) == (0.0, 60.0, 0.0, 50.0, 0.0, 10.0):
        return _Mesh(
            29999.999999999993, 8200.0, (0.0, 60.0, 0.0, 50.0, 0.0, 10.0), 8, 12,
            key=(0.0, 60.0, 0.0, 50.0, 0.0, 10.0), save_text=VTK_TEXT,
        )
    return _Mesh(
        30000.0, 8200.0, (0.0, 60.0, 0.0, 50.0, 0.0, 10.0), 8, 12, key=tuple(bounds)
    )


def Sphere(radius, center, theta_resolution, phi_resolution):
    return _Mesh(
        4178.175601463019, 1255.0442519717385,
        (-9.996456146240234, 9.996456146240234, -9.996456146240234, 9.996456146240234, -10.0, 10.0),
        842, 1680,
    )


def read(path):
    return _Mesh(29999.999999999993, 8200.0, (0.0, 60.0, 0.0, 50.0, 0.0, 10.0), 8, 12)


class Plotter:
    def __init__(self, off_screen, window_size):
        self.window_size = window_size

    def add_mesh(self, mesh, **kwargs):
        pass

    def screenshot(self, path):
        width, height = self.window_size
        Path(path).write_bytes(_png(int(width), int(height)))

    def close(self):
        pass
'''


def test_execute_uses_discovered_isolated_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clean_pyvista_modules(monkeypatch)
    root = tmp_path / "isolated"
    (root / "pyvista").mkdir(parents=True)
    (root / "pyvista" / "__init__.py").write_text(
        _ISOLATED_PYVISTA_INIT.replace(
            "__VTK_TEXT__", repr(RETAINED_VTK.read_text(encoding="utf-8"))
        ),
        encoding="utf-8",
    )
    (root / "vtk").mkdir()
    (root / "vtk" / "__init__.py").write_text(
        '"""Isolated fake vtk."""\nVTK_VERSION = "9.7.2"\n', encoding="utf-8"
    )
    monkeypatch.setenv(PYVISTA_ENV_VAR, str(root))
    try:
        adapter = PyVistaAdapter()
        prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
        result = adapter.execute(prepared)
        assert result.status == "executed"
        assert result.extracted_quantities["all_gates_pass"] is True
        assert adapter.verify(result) is True
        assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
        # The module that ran is the isolated on-disk package.
        assert sys.modules["pyvista"].__file__ == str(
            root / "pyvista" / "__init__.py"
        )
    finally:
        # The adapter imports the isolated package into sys.modules;
        # drop it so later tests (and the live test) decide alone.
        sys.modules.pop("pyvista", None)
        sys.modules.pop("vtk", None)
