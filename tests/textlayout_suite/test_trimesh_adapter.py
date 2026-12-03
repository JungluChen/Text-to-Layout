"""trimesh typed adapter: absent-tool honesty, box/cube/STL execution, reference.

The deterministic tests run without trimesh installed: they exercise
the missing-module path, the strict binary-STL parser on canned bytes
and the retained real STL file, the predeclared analytic truth, and
the adapter's run path behind a fake ``trimesh`` module whose writer
emits the retained real STL bytes. The live test runs the adapter
against the real pinned trimesh 4.12.2; it runs whenever the pinned
package is importable and skips (never fails) when it is absent or a
different version (trimesh is a core dependency at ``trimesh>=4.0``
pinned to 4.12.2 in ``uv.lock``, so the live test executes in CI and
skips on a dev venv that drifted to a newer trimesh).
"""

from __future__ import annotations

import hashlib
import importlib.machinery
import json
import struct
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
from textlayout.solvers.trimesh_adapter import (
    BOX_EXTENTS_UM,
    COMPONENT_NAME,
    CUBE_EXTENTS_UM,
    EXPECTED_AREA_BOX_UM2,
    EXPECTED_AREA_CUBE_UM2,
    EXPECTED_BOUNDS_BOX_UM,
    EXPECTED_BOUNDS_CUBE_UM,
    EXPECTED_BOX_VERTICES_UM,
    EXPECTED_CENTER_MASS_UM,
    EXPECTED_CUBE_VERTICES_UM,
    EXPECTED_EULER_NUMBER,
    EXPECTED_FACE_COUNT,
    EXPECTED_STL_BYTES,
    EXPECTED_STL_TRIANGLE_COUNT,
    EXPECTED_TOTAL_VOLUME_UM3,
    EXPECTED_VERTEX_COUNT,
    EXPECTED_VOLUME_BOX_UM3,
    EXPECTED_VOLUME_CUBE_UM3,
    GATE_MAX_REL_ERROR,
    STL_FILE,
    TRIMESH_ENV_VAR,
    TRIMESH_PIN,
    TRIMESH_SDIST_SHA256,
    TRIMESH_UPSTREAM_PIN,
    TRIMESH_UPSTREAM_TAG,
    TRIMESH_UPSTREAM_VERSION,
    TRIMESH_VERSION,
    TRIMESH_WHEEL_SHA256,
    TrimeshAdapter,
    TrimeshInput,
    assess_trimesh_run,
    default_input,
    discover_trimesh,
    gate_results,
    mesh_bounds_um,
    mesh_geometry_sha,
    parse_stl_binary,
    stl_area_um2,
    stl_bounds_um,
    stl_vertices_um,
    stl_volume_um3,
    trimesh_available,
    trimesh_version,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-03-142655"
RETAINED_RUN = EVIDENCE_DIR / "trimesh_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "trimesh_smoke_input.json"
RETAINED_STL = EVIDENCE_DIR / "TrimeshProbe.stl"

REAL_STL_SHA256 = (
    "09ecb0fe943709ccdc45156b8ee4947f17f48b6cbc0931782ea6df86d1efc37d"
)
REAL_GEOMETRY_SHA256 = (
    "0085ed6bee59437697fb547f0c81288d906e174808145f73d2e8073158ad25cb"
)


def _neutralize_trimesh_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient trimesh discovery surface for hermetic tests.

    trimesh is discovered from ``TEXTLAYOUT_TRIMESH`` and from the
    importable ``trimesh`` module. Both are neutralized here; the
    hermetic tests below must not depend on a trimesh install that
    happens to be installed on the machine running the suite.
    ``sys.modules["trimesh"] = None`` makes ``find_spec`` raise
    ``ModuleNotFoundError``, which discovery reports as absent.
    """

    monkeypatch.delenv(TRIMESH_ENV_VAR, raising=False)
    monkeypatch.setitem(sys.modules, "trimesh", None)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``TrimeshAdapter.prepare``.

    TypedDict so ``**`` unpacking type-checks under strict mypy.
    """

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="TrimeshProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(value)


# --- Fake trimesh module (C4, deterministic, no real trimesh) ---------------


def _install_fake_trimesh(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, wrong_volume: bool = False
) -> types.ModuleType:
    """Install a fake ``trimesh`` module with real box semantics.

    The fake mirrors the real 4.12.2 semantics the adapter depends on:
    ``creation.box(extents=...)`` returns a centred box mesh whose
    volume/area/bounds/vertices are computed analytically from the
    extents (8 vertices, 12 faces, Euler number 2, watertight with
    consistent winding, centre of mass at the origin); ``export``
    writes the retained real STL bytes; ``load`` returns the box mesh
    for the written file. With ``wrong_volume`` the box reports volume
    1.0, so the adapter's gates then fail on Trimesh's own reported
    volume. The fake reports the pinned version.
    """

    pkg_path = tmp_path / "trimesh"
    init_path = pkg_path / "__init__.py"
    init_path.parent.mkdir(parents=True, exist_ok=True)
    init_path.write_bytes(b"# fake trimesh package")

    fake = types.ModuleType("trimesh")
    fake.__version__ = "4.12.2"
    fake.__path__ = [str(pkg_path)]
    fake.__spec__ = importlib.machinery.ModuleSpec(
        "trimesh", loader=None, origin=str(init_path)
    )

    class _FakeMesh:
        def __init__(self, extents: tuple[float, float, float]) -> None:
            self._extents = tuple(float(v) for v in extents)

        @property
        def volume(self) -> float:
            if wrong_volume:
                return 1.0
            ex, ey, ez = self._extents
            return ex * ey * ez

        @property
        def area(self) -> float:
            ex, ey, ez = self._extents
            return 2.0 * (ex * ey + ey * ez + ez * ex)

        @property
        def bounds(self) -> list[list[float]]:
            ex, ey, ez = self._extents
            return [
                [-ex / 2.0, -ey / 2.0, -ez / 2.0],
                [ex / 2.0, ey / 2.0, ez / 2.0],
            ]

        @property
        def vertices(self) -> list[tuple[float, float, float]]:
            ex, ey, ez = self._extents
            return [
                (sx * ex / 2.0, sy * ey / 2.0, sz * ez / 2.0)
                for sx in (-1.0, 1.0)
                for sy in (-1.0, 1.0)
                for sz in (-1.0, 1.0)
            ]

        @property
        def faces(self) -> list[tuple[int, int, int]]:
            return [(0, 1, 2)] * 12

        @property
        def euler_number(self) -> int:
            return 2

        @property
        def is_watertight(self) -> bool:
            return True

        @property
        def is_winding_consistent(self) -> bool:
            return True

        @property
        def is_volume(self) -> bool:
            return True

        @property
        def center_mass(self) -> tuple[float, float, float]:
            return (0.0, 0.0, 0.0)

        def export(self, path: str) -> None:
            Path(path).write_bytes(RETAINED_STL.read_bytes())

    class _Creation:
        @staticmethod
        def box(*, extents: Any) -> _FakeMesh:
            return _FakeMesh(tuple(float(v) for v in extents))

    fake.creation = _Creation

    def _load(path: str, *, force: str = "mesh") -> _FakeMesh:
        _ = (path, force)
        return _FakeMesh(BOX_EXTENTS_UM)

    fake.load = _load
    monkeypatch.setitem(sys.modules, "trimesh", fake)
    return fake


def _make_binary_stl(triangles: list[Any]) -> bytes:
    """Build a binary STL from (a, b, c) vertex triples (test helper)."""

    out = bytearray(b"\x00" * 80)
    out += struct.pack("<I", len(triangles))
    for a, b, c in triangles:
        out += struct.pack(
            "<12fH",
            0.0, 0.0, 0.0,
            a[0], a[1], a[2],
            b[0], b[1], b[2],
            c[0], c[1], c[2],
            0,
        )
    return bytes(out)


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_trimesh_is_a_python_only_probe() -> None:
    spec = load_probe_specs()[38]
    assert spec.modules == ("trimesh",)
    assert spec.executables == ()
    assert spec.env_var is None
    assert spec.kind == "python"


def test_probe_reports_missing_for_unknown_module() -> None:
    target = next(t for t in load_targets() if t.id == 38)
    spec = ToolProbeSpec(target_id=38, modules=("definitely_not_a_real_module_xyz",))
    probe = probe_target(target, spec, roots=[])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_fake_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(TRIMESH_ENV_VAR, raising=False)
    _install_fake_trimesh(monkeypatch, tmp_path)
    target = next(t for t in load_targets() if t.id == 38)
    probe = probe_target(target, load_probe_specs()[38], roots=[tmp_path])
    assert probe.status == FOUND
    assert probe.path is not None and probe.path.endswith("__init__.py")


# --- Adapter shape and absent-module honesty (C1) ----------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = TrimeshAdapter()
    assert adapter.name == "trimesh"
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


def test_absent_trimesh_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_trimesh_discovery(monkeypatch)
    assert discover_trimesh() is None
    assert trimesh_version() is None
    assert trimesh_available() is False
    adapter = TrimeshAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "trimesh"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "trimesh_smoke_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_trimesh_version"] == TRIMESH_VERSION
    assert evidence["wheel_sha256"] == TRIMESH_WHEEL_SHA256
    assert evidence["source_pin"] == TRIMESH_PIN


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_trimesh_discovery(monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = TrimeshAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_trimesh_discovery(monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="trimesh", readiness_level=2, reason="no dir"
    )
    result = TrimeshAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Exact box/cube reference (C5, no trimesh needed) -------------------------


def test_exact_reference_matches_predeclared_values() -> None:
    assert BOX_EXTENTS_UM == (2.0, 3.0, 4.0)
    assert CUBE_EXTENTS_UM == (1.0, 1.0, 1.0)
    assert EXPECTED_VOLUME_BOX_UM3 == 24.0
    assert EXPECTED_AREA_BOX_UM2 == 52.0
    assert EXPECTED_VOLUME_CUBE_UM3 == 1.0
    assert EXPECTED_AREA_CUBE_UM2 == 6.0
    assert EXPECTED_TOTAL_VOLUME_UM3 == 25.0
    assert EXPECTED_BOUNDS_BOX_UM == (-1.0, -1.5, -2.0, 1.0, 1.5, 2.0)
    assert EXPECTED_BOUNDS_CUBE_UM == (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5)
    assert EXPECTED_VERTEX_COUNT == 8
    assert EXPECTED_FACE_COUNT == 12
    assert EXPECTED_EULER_NUMBER == 2
    assert EXPECTED_STL_TRIANGLE_COUNT == 12
    assert EXPECTED_STL_BYTES == 684
    assert EXPECTED_CENTER_MASS_UM == (0.0, 0.0, 0.0)
    assert EXPECTED_BOX_VERTICES_UM == {
        (-1.0, -1.5, -2.0),
        (-1.0, -1.5, 2.0),
        (-1.0, 1.5, -2.0),
        (-1.0, 1.5, 2.0),
        (1.0, -1.5, -2.0),
        (1.0, -1.5, 2.0),
        (1.0, 1.5, -2.0),
        (1.0, 1.5, 2.0),
    }
    assert EXPECTED_CUBE_VERTICES_UM == {
        (-0.5, -0.5, -0.5),
        (-0.5, -0.5, 0.5),
        (-0.5, 0.5, -0.5),
        (-0.5, 0.5, 0.5),
        (0.5, -0.5, -0.5),
        (0.5, -0.5, 0.5),
        (0.5, 0.5, -0.5),
        (0.5, 0.5, 0.5),
    }
    # First-principles check: box 2*3*4, area 2*(6+8+12); cube 1*1*1.
    assert 2.0 * 3.0 * 4.0 == EXPECTED_VOLUME_BOX_UM3
    assert 2.0 * (6.0 + 8.0 + 12.0) == EXPECTED_AREA_BOX_UM2
    assert 1.0 * 1.0 * 1.0 == EXPECTED_VOLUME_CUBE_UM3
    assert 6.0 * 1.0 * 1.0 == EXPECTED_AREA_CUBE_UM2
    assert EXPECTED_VOLUME_BOX_UM3 + EXPECTED_VOLUME_CUBE_UM3 == (
        EXPECTED_TOTAL_VOLUME_UM3
    )
    assert 84 + 50 * EXPECTED_STL_TRIANGLE_COUNT == EXPECTED_STL_BYTES
    assert TRIMESH_VERSION == "4.12.2"
    assert TRIMESH_PIN == "c2f5a3b5b3260c670641cb2bf3804b117f3ffa97"
    assert TRIMESH_UPSTREAM_VERSION == "5.2.2"
    assert TRIMESH_UPSTREAM_TAG == "5.2.2"
    assert TRIMESH_UPSTREAM_PIN == "28802bd988de46663ed599de475f72f3315f5d7c"
    assert TRIMESH_WHEEL_SHA256 == (
        "b5b5afa63c5272345f2858f7676bc8c217dc8a89f4fadf6193fe10a81b5ff2aa"
    )
    assert TRIMESH_SDIST_SHA256 == (
        "c8ca31571ac00b112e4e160e66a2d4c3491df321f056bd33806be0485d1af9d9"
    )
    assert default_input().trimesh_version == TRIMESH_VERSION
    assert default_input().wheel_sha256 == TRIMESH_WHEEL_SHA256
    assert default_input().sdist_sha256 == TRIMESH_SDIST_SHA256
    assert default_input().git_pin == TRIMESH_PIN
    assert default_input().trimesh_upstream_pin == TRIMESH_UPSTREAM_PIN
    assert default_input().component_name == COMPONENT_NAME
    assert default_input().stl_file == STL_FILE
    assert default_input().box_extents_um == BOX_EXTENTS_UM
    assert default_input().cube_extents_um == CUBE_EXTENTS_UM


def test_retained_input_parses_as_default_input() -> None:
    parsed = TrimeshInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert parsed == default_input()
    assert RETAINED_INPUT.read_text(encoding="utf-8") == (
        default_input().model_dump_json(indent=2) + "\n"
    )


# --- Strict binary-STL reader (C4, no trimesh needed) -------------------------


def test_stl_parser_reads_retained_stl() -> None:
    data = RETAINED_STL.read_bytes()
    assert len(data) == EXPECTED_STL_BYTES
    assert hashlib.sha256(data).hexdigest() == REAL_STL_SHA256
    triangles = parse_stl_binary(data)
    assert len(triangles) == EXPECTED_STL_TRIANGLE_COUNT
    assert stl_volume_um3(triangles) == EXPECTED_VOLUME_BOX_UM3
    assert stl_area_um2(triangles) == EXPECTED_AREA_BOX_UM2
    assert stl_bounds_um(triangles) == EXPECTED_BOUNDS_BOX_UM
    assert stl_vertices_um(triangles) == EXPECTED_BOX_VERTICES_UM
    assert mesh_geometry_sha(triangles) == REAL_GEOMETRY_SHA256
    assert mesh_geometry_sha(triangles) == json.loads(
        RETAINED_RUN.read_text()
    )["geometry_sha256"]


def test_stl_parser_rejects_short_file() -> None:
    with pytest.raises(ValueError, match="too short"):
        parse_stl_binary(b"\x00" * 10)


def test_stl_parser_rejects_length_mismatch() -> None:
    data = _make_binary_stl([((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))])
    with pytest.raises(ValueError, match="does not match binary layout"):
        parse_stl_binary(data[:-10])


def test_stl_volume_and_area_from_first_principles() -> None:
    # One right triangle in the z=0 plane: area 0.5, zero enclosed volume.
    triangles = parse_stl_binary(
        _make_binary_stl([((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))])
    )
    assert len(triangles) == 1
    assert stl_area_um2(triangles) == 0.5
    assert stl_volume_um3(triangles) == 0.0
    assert stl_bounds_um(triangles) == (0.0, 0.0, 0.0, 1.0, 1.0, 0.0)
    # A tetrahedron with vertices at the origin and the three unit
    # points: volume 1/6, area 0.5 + 0.5 + 0.5 + sqrt(3)/2.
    tetra = [
        ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0)),
        ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
        ((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 1.0, 0.0)),
        ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
    ]
    parsed = parse_stl_binary(_make_binary_stl(tetra))
    assert stl_volume_um3(parsed) == pytest.approx(1.0 / 6.0, rel=1e-12)
    assert stl_area_um2(parsed) == pytest.approx(
        1.5 + (3.0**0.5) / 2.0, rel=1e-12
    )


def test_mesh_bounds_um_rejects_bad_shape() -> None:
    with pytest.raises(ValueError, match="unexpected mesh bounds shape"):
        mesh_bounds_um([[0.0, 0.0], [1.0, 1.0]])


def test_gate_results_match_real_run() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    geometries = record["geometries"]
    gates = gate_results(
        trimesh_version=record["trimesh_version"],
        cube_volume_um3=geometries["cube"]["trimesh_volume_um3"],
        cube_area_um2=geometries["cube"]["trimesh_area_um2"],
        cube_is_watertight=geometries["cube"]["is_watertight"],
        cube_is_winding_consistent=geometries["cube"]["is_winding_consistent"],
        cube_is_volume=geometries["cube"]["is_volume"],
        cube_euler_number=geometries["cube"]["euler_number"],
        cube_vertex_count=geometries["cube"]["vertex_count"],
        cube_face_count=geometries["cube"]["face_count"],
        cube_bounds_um=tuple(geometries["cube"]["trimesh_bounds_um"]),
        cube_center_mass_um=tuple(geometries["cube"]["center_mass_um"]),
        box_volume_um3=geometries["box"]["trimesh_volume_um3"],
        box_area_um2=geometries["box"]["trimesh_area_um2"],
        box_is_watertight=geometries["box"]["is_watertight"],
        box_is_winding_consistent=geometries["box"]["is_winding_consistent"],
        box_is_volume=geometries["box"]["is_volume"],
        box_euler_number=geometries["box"]["euler_number"],
        box_vertex_count=geometries["box"]["vertex_count"],
        box_face_count=geometries["box"]["face_count"],
        box_bounds_um=tuple(geometries["box"]["trimesh_bounds_um"]),
        box_center_mass_um=tuple(geometries["box"]["center_mass_um"]),
        stl_triangle_count=record["stl_triangle_count"],
        stl_bytes=record["stl_bytes"],
        independent_stl_volume_um3=record["independent"]["stl_volume_um3"],
        independent_stl_area_um2=record["independent"]["stl_area_um2"],
        independent_stl_bounds_um=tuple(
            record["independent"]["stl_bounds_um"]
        ),
        trimesh_reread_volume_um3=record["trimesh_reread"]["volume_um3"],
        trimesh_reread_area_um2=record["trimesh_reread"]["area_um2"],
        trimesh_reread_is_watertight=record["trimesh_reread"]["is_watertight"],
        trimesh_reread_triangle_count=record["trimesh_reread"]["triangle_count"],
        total_volume_um3=record["results"]["total_volume_um3"],
    )
    assert len(gates) == 31
    assert all(gates.values())


# --- Fake-module execution path (C4, deterministic, no real trimesh) ----------


def test_fake_trimesh_execute_path_passes_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(TRIMESH_ENV_VAR, raising=False)
    _install_fake_trimesh(monkeypatch, tmp_path)
    assert trimesh_available() is True
    assert trimesh_version() == TRIMESH_VERSION
    assert discover_trimesh() is not None
    adapter = TrimeshAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["volume_box_um3"] == 24.0
    assert result.extracted_quantities["area_box_um2"] == 52.0
    assert result.extracted_quantities["volume_cube_um3"] == 1.0
    assert result.extracted_quantities["area_cube_um2"] == 6.0
    assert result.extracted_quantities["total_volume_um3"] == 25.0
    assert result.extracted_quantities["rel_total_volume_error"] == 0.0
    assert result.extracted_quantities["trimesh_box_volume_um3"] == 24.0
    assert result.extracted_quantities["trimesh_reread_volume_um3"] == 24.0
    assert result.extracted_quantities["trimesh_reread_area_um2"] == 52.0
    assert result.extracted_quantities["independent_stl_volume_um3"] == 24.0
    assert result.extracted_quantities["independent_stl_area_um2"] == 52.0
    assert result.extracted_quantities["stl_triangle_count"] == 12
    assert result.extracted_quantities["stl_bytes"] == 684
    assert result.extracted_quantities["bounds_box_um"] == [
        -1.0,
        -1.5,
        -2.0,
        1.0,
        1.5,
        2.0,
    ]
    assert result.extracted_quantities["bounds_cube_um"] == [
        -0.5,
        -0.5,
        -0.5,
        0.5,
        0.5,
        0.5,
    ]
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["required_trimesh_version"] == TRIMESH_VERSION
    assessment = adapter.parse(tmp_path / "probe-run")
    assert assessment.all_gates_pass is True
    assert assessment.volume_box_um3 == 24.0
    assert assessment.area_box_um2 == 52.0
    assert assessment.volume_cube_um3 == 1.0
    assert assessment.area_cube_um2 == 6.0
    assert assessment.total_volume_um3 == 25.0
    assert assessment.trimesh_box_volume_um3 == 24.0
    assert assessment.trimesh_reread_volume_um3 == 24.0
    assert assessment.trimesh_reread_area_um2 == 52.0
    assert assessment.independent_stl_volume_um3 == 24.0
    assert assessment.independent_stl_area_um2 == 52.0
    assert assessment.stl_triangle_count == 12
    assert assessment.stl_bytes == 684
    assert assessment.bounds_box_um == EXPECTED_BOUNDS_BOX_UM
    assert assessment.bounds_cube_um == EXPECTED_BOUNDS_CUBE_UM
    assert assessment.return_code == 0
    assert assessment.solver_success is True
    # A second build in the same process works: the fake has no
    # global-state guard, and the adapter builds fresh objects per run.
    prepared2 = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run-2")
    result2 = adapter.execute(prepared2)
    assert result2.status == "executed"
    assert result2.extracted_quantities["all_gates_pass"] is True


def test_fake_trimesh_wrong_volume_is_executed_but_fails_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(TRIMESH_ENV_VAR, raising=False)
    _install_fake_trimesh(monkeypatch, tmp_path, wrong_volume=True)
    adapter = TrimeshAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is False
    assert result.readiness_level == 3
    assert adapter.verify(result) is False
    assert adapter.to_evidence(result)["status"] == "SIMULATION_INVALID"


# --- Strict parsing of the retained real run output (C4/C5) -------------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = TrimeshAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.volume_box_um3 == 24.0
    assert assessment.area_box_um2 == 52.0
    assert assessment.volume_cube_um3 == 1.0
    assert assessment.area_cube_um2 == 6.0
    assert assessment.total_volume_um3 == 25.0
    assert assessment.expected_total_volume_um3 == 25.0
    assert assessment.rel_total_volume_error == 0.0
    assert assessment.rel_volume_box_error == 0.0
    assert assessment.rel_area_box_error == 0.0
    assert assessment.rel_volume_cube_error == 0.0
    assert assessment.rel_area_cube_error == 0.0
    assert assessment.bounds_box_um == EXPECTED_BOUNDS_BOX_UM
    assert assessment.bounds_cube_um == EXPECTED_BOUNDS_CUBE_UM
    assert assessment.trimesh_box_volume_um3 == 24.0
    assert assessment.trimesh_box_area_um2 == 52.0
    assert assessment.trimesh_reread_volume_um3 == 24.0
    assert assessment.trimesh_reread_area_um2 == 52.0
    assert assessment.independent_stl_volume_um3 == 24.0
    assert assessment.independent_stl_area_um2 == 52.0
    assert assessment.stl_triangle_count == 12
    assert assessment.stl_bytes == 684
    assert assessment.return_code == 0
    assert assessment.solver_success is True


def test_parse_retained_stl_matches_run_record() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    assert record["stl_sha256"] == REAL_STL_SHA256
    assert record["stl_bytes"] == len(RETAINED_STL.read_bytes())
    assert record["stl_triangle_count"] == 12
    assert record["geometries"]["box"]["trimesh_volume_um3"] == (
        EXPECTED_VOLUME_BOX_UM3
    )
    assert record["geometries"]["box"]["trimesh_area_um2"] == EXPECTED_AREA_BOX_UM2
    assert record["geometries"]["cube"]["trimesh_volume_um3"] == (
        EXPECTED_VOLUME_CUBE_UM3
    )
    assert record["geometries"]["cube"]["trimesh_area_um2"] == EXPECTED_AREA_CUBE_UM2
    assert record["input_file_hashes"][STL_FILE] == REAL_STL_SHA256
    assert record["trimesh_version"] == "4.12.2"
    assert record["geometry_sha256"] == REAL_GEOMETRY_SHA256
    parsed = parse_stl_binary(RETAINED_STL.read_bytes())
    recorded = [
        (
            (float(tri[0][0]), float(tri[0][1]), float(tri[0][2])),
            (float(tri[1][0]), float(tri[1][1]), float(tri[1][2])),
            (float(tri[2][0]), float(tri[2][1]), float(tri[2][2])),
        )
        for tri in record["stl_triangles_um"]
    ]
    assert sorted([sorted(tri) for tri in recorded]) == sorted(
        [sorted(tri) for tri in parsed]
    )


def test_assess_rejects_tampered_gate_flag() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["stl_triangles_um"][0][0] = [999.0, 999.0, 999.0]
    record["all_gates_pass"] = True
    assessment = assess_trimesh_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_recorded_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["independent"]["stl_area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_trimesh_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_trimesh_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["geometries"]["box"]["trimesh_area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_trimesh_run(record)
    assert assessment.all_gates_pass is False


def test_assess_rejects_tampered_trimesh_reread_area() -> None:
    record = json.loads(RETAINED_RUN.read_text(encoding="utf-8"))
    record["trimesh_reread"]["area_um2"] = 1.0
    record["all_gates_pass"] = True
    assessment = assess_trimesh_run(record)
    assert assessment.all_gates_pass is False


# --- Live test (real trimesh; runs when the pinned package is present) -------


def test_live_trimesh_run(tmp_path: Path) -> None:
    """Run the adapter against the real pinned trimesh 4.12.2.

    trimesh IS a core dependency (``trimesh>=4.0`` in pyproject.toml,
    pinned to 4.12.2 in uv.lock), so this executes in CI. It skips
    (never fails) on a machine whose trimesh is absent or a different
    version -- for example a dev venv that drifted to 5.2.2.
    """

    if not trimesh_available():
        pytest.skip("pinned trimesh 4.12.2 not importable")
    adapter = TrimeshAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared, timeout_seconds=600)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["total_volume_um3"] == pytest.approx(
        EXPECTED_TOTAL_VOLUME_UM3, rel=GATE_MAX_REL_ERROR
    )
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    assessment = adapter.parse(tmp_path / "live-run")
    assert assessment.all_gates_pass is True
