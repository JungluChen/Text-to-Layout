"""Typed Trimesh adapter: triangular-mesh volume/area/STL probe.

Trimesh (``github.com/mikedh/trimesh``) is the open-source, MIT-licensed
pure-Python library for loading and using triangular meshes: it loads,
creates, and analyses triangle meshes (STL/OBJ/PLY/GLTF and others),
computes mass properties (volume, surface area, centre of mass, moments
of inertia), checks watertightness and winding consistency, and exports
meshes back to disk. Unlike #036 Shapely -- a 2D floating-point geometry
engine on GEOS -- and #037 Clipper2 -- an integer-grid 2D clipping core --
Trimesh is the 3D mesh surface: the adapter drives Trimesh itself
(``trimesh.creation.box`` builds the meshes, ``mesh.volume`` /
``mesh.area`` / ``mesh.is_watertight`` / ``mesh.euler_number`` report on
them, ``mesh.export`` writes STL, ``trimesh.load`` re-reads it).

The bounded scope is the one deterministic mesh surface that can be
executed on this machine and checked against predeclared truth with an
independent re-read: build a 2 x 3 x 4 um box and a 1 x 1 x 1 um unit
cube, both centred on the origin; report each mesh's volume, surface
area, watertightness, winding consistency, Euler number, vertex/face
counts, bounds, and centre of mass; export the box as binary STL
(``TrimeshProbe.stl``); and compare the independently re-read STL
triangles (a stdlib-only binary-STL parser recomputing volume by the
divergence theorem and area from triangle cross products) against the
predeclared analytic truth, against Trimesh's own reported
volume/area, and against Trimesh's own ``load`` re-read of the written
file. All smoke-case coordinates are exact in binary floating point
(halves and integers), so every volume and area is exact and every
comparison is exact, not approximate; the 1e-9 gates sit far above the
observed errors (exactly 0.0) while still rejecting a wrong geometry,
case, or install. No boolean operations, convex hulls, ray queries,
voxelisation, smoothing, subdivision, scene graphs, or full-toolkit
claim is covered.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import os
import struct
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact

TRIMESH_SOURCE = "https://github.com/mikedh/trimesh"
#: Pinned release: trimesh 4.12.2, the version the repository's
#: ``uv.lock`` resolves (``trimesh>=4.0`` in ``pyproject.toml``). The
#: pin is the lockfile version on purpose, so the live test executes
#: in CI (the same reason #033 KLayout pins its uv.lock version
#: 0.30.9): CI installs from the lockfile, so the exact-version gate
#: passes there. A local dev venv that drifted to a newer trimesh
#: (this machine's ttl-venv has 5.2.2) makes the live test skip
#: there, never fail.
TRIMESH_VERSION = "4.12.2"
#: GitHub tag ``4.12.2`` (lightweight tag, points directly at the commit).
TRIMESH_PIN = "c2f5a3b5b3260c670641cb2bf3804b117f3ffa97"
#: PyPI wheel ``trimesh-4.12.2-py3-none-any.whl`` (741,043 bytes), the
#: pinned install artifact; hash verified before install against the
#: downloaded file and against ``uv.lock`` (identical value).
TRIMESH_WHEEL_SHA256 = (
    "b5b5afa63c5272345f2858f7676bc8c217dc8a89f4fadf6193fe10a81b5ff2aa"
)
#: PyPI sdist ``trimesh-4.12.2.tar.gz`` (842,220 bytes), per ``uv.lock``.
TRIMESH_SDIST_SHA256 = (
    "c8ca31571ac00b112e4e160e66a2d4c3491df321f056bd33806be0485d1af9d9"
)
#: Upstream latest at review time (release 2026-11-22). The pinned
#: 4.12.2 is the lockfile version, not the upstream latest; the gap
#: is recorded here and in ``docs/integrations/trimesh.md`` rather
#: than silently upgraded, and a move to 5.2.2 (with a lockfile bump)
#: is remaining scope.
TRIMESH_UPSTREAM_VERSION = "5.2.2"
TRIMESH_UPSTREAM_TAG = "5.2.2"
#: GitHub tag ``5.2.2`` (lightweight tag, points directly at the commit).
TRIMESH_UPSTREAM_PIN = "28802bd988de46663ed599de475f72f3315f5d7c"
TRIMESH_LICENSE = "MIT"
TRIMESH_ENV_VAR = "TEXTLAYOUT_TRIMESH"
TRIMESH_CACHE_DIRNAME = "textlayout-trimesh"

#: Fixed smoke case: the box is the 2 x 3 x 4 um rectangular box
#: centred on the origin (bounds (-1, -1.5, -2)-(1, 1.5, 2)); the cube
#: is the 1 x 1 x 1 um unit cube centred on the origin (bounds
#: (-0.5, -0.5, -0.5)-(0.5, 0.5, 0.5)). Analytic truth: box volume
#: 2*3*4 = 24.0 um^3, box area 2*(6+8+12) = 52.0 um^2; cube volume
#: 1.0 um^3, cube area 6.0 um^2; total volume 25.0 um^3. Both meshes
#: have 8 vertices, 12 triangular faces, Euler number 2, are
#: watertight with consistent winding, and have centre of mass at
#: the origin. The box is exported as binary STL: 84-byte header +
#: 12 triangles of 50 bytes = 684 bytes.
COMPONENT_NAME = "TrimeshProbe"
STL_FILE = "TrimeshProbe.stl"
BOX_EXTENTS_UM = (2.0, 3.0, 4.0)
CUBE_EXTENTS_UM = (1.0, 1.0, 1.0)
EXPECTED_VOLUME_BOX_UM3 = 24.0
EXPECTED_AREA_BOX_UM2 = 52.0
EXPECTED_VOLUME_CUBE_UM3 = 1.0
EXPECTED_AREA_CUBE_UM2 = 6.0
EXPECTED_TOTAL_VOLUME_UM3 = 25.0
EXPECTED_BOUNDS_BOX_UM = (-1.0, -1.5, -2.0, 1.0, 1.5, 2.0)
EXPECTED_BOUNDS_CUBE_UM = (-0.5, -0.5, -0.5, 0.5, 0.5, 0.5)
EXPECTED_VERTEX_COUNT = 8
EXPECTED_FACE_COUNT = 12
EXPECTED_EULER_NUMBER = 2
EXPECTED_STL_TRIANGLE_COUNT = 12
EXPECTED_STL_BYTES = 684
EXPECTED_CENTER_MASS_UM = (0.0, 0.0, 0.0)
EXPECTED_BOX_VERTICES_UM = frozenset(
    {
        (-1.0, -1.5, -2.0),
        (-1.0, -1.5, 2.0),
        (-1.0, 1.5, -2.0),
        (-1.0, 1.5, 2.0),
        (1.0, -1.5, -2.0),
        (1.0, -1.5, 2.0),
        (1.0, 1.5, -2.0),
        (1.0, 1.5, 2.0),
    }
)
EXPECTED_CUBE_VERTICES_UM = frozenset(
    {
        (-0.5, -0.5, -0.5),
        (-0.5, -0.5, 0.5),
        (-0.5, 0.5, -0.5),
        (-0.5, 0.5, 0.5),
        (0.5, -0.5, -0.5),
        (0.5, -0.5, 0.5),
        (0.5, 0.5, -0.5),
        (0.5, 0.5, 0.5),
    }
)

#: Acceptance gates, set after the isolated 4.12.2 run on this machine
#: (see ``docs/integrations/trimesh.md``). Every observed error is
#: exactly 0.0 (exact binary coordinates, exact analytic values); the
#: 1e-9 gates sit far above that while still rejecting a wrong
#: geometry, case, or install.
GATE_MAX_REL_ERROR = 1e-9


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(value)


class TrimeshInput(BaseModel):
    """Explicit inputs for the fixed box/cube/STL smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    trimesh_version: str = Field(default=TRIMESH_VERSION, pattern=r"^4\.12\.2$")
    wheel_sha256: str = Field(
        default=TRIMESH_WHEEL_SHA256, min_length=64, max_length=64
    )
    sdist_sha256: str = Field(
        default=TRIMESH_SDIST_SHA256, min_length=64, max_length=64
    )
    git_pin: str = Field(default=TRIMESH_PIN, pattern=r"^[0-9a-f]{40}$")
    trimesh_upstream_version: str = Field(default=TRIMESH_UPSTREAM_VERSION)
    trimesh_upstream_tag: str = Field(default=TRIMESH_UPSTREAM_TAG)
    trimesh_upstream_pin: str = Field(
        default=TRIMESH_UPSTREAM_PIN, pattern=r"^[0-9a-f]{40}$"
    )
    component_name: str = Field(default=COMPONENT_NAME)
    stl_file: str = Field(default=STL_FILE)
    box_extents_um: tuple[float, float, float] = Field(default=BOX_EXTENTS_UM)
    cube_extents_um: tuple[float, float, float] = Field(default=CUBE_EXTENTS_UM)
    expected_volume_box_um3: float = Field(default=EXPECTED_VOLUME_BOX_UM3, gt=0)
    expected_area_box_um2: float = Field(default=EXPECTED_AREA_BOX_UM2, gt=0)
    expected_volume_cube_um3: float = Field(default=EXPECTED_VOLUME_CUBE_UM3, gt=0)
    expected_area_cube_um2: float = Field(default=EXPECTED_AREA_CUBE_UM2, gt=0)
    expected_total_volume_um3: float = Field(
        default=EXPECTED_TOTAL_VOLUME_UM3, gt=0
    )
    expected_bounds_box_um: tuple[float, float, float, float, float, float] = (
        Field(default=EXPECTED_BOUNDS_BOX_UM)
    )
    expected_bounds_cube_um: tuple[float, float, float, float, float, float] = (
        Field(default=EXPECTED_BOUNDS_CUBE_UM)
    )
    command: str = Field(
        default=(
            "TrimeshProbe: creation.box extents (2,3,4) um and "
            "(1,1,1) um, both centred on the origin; volume/area/"
            "watertight/winding/Euler/vertex/face/bounds/centre-of-mass "
            "report; box exported as binary STL 'TrimeshProbe.stl'; "
            "trimesh reports volume/area, and trimesh.load re-reads "
            "the written file"
        )
    )


class TrimeshRunAssessment(BaseModel):
    """Strict reading of a ``trimesh_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.trimesh-box-run\.v1$",
    )
    volume_box_um3: float = Field(gt=0)
    area_box_um2: float = Field(gt=0)
    volume_cube_um3: float = Field(gt=0)
    area_cube_um2: float = Field(gt=0)
    total_volume_um3: float = Field(gt=0)
    expected_total_volume_um3: float = Field(gt=0)
    rel_total_volume_error: float = Field(ge=0)
    rel_volume_box_error: float = Field(ge=0)
    rel_area_box_error: float = Field(ge=0)
    rel_volume_cube_error: float = Field(ge=0)
    rel_area_cube_error: float = Field(ge=0)
    bounds_box_um: tuple[float, float, float, float, float, float]
    bounds_cube_um: tuple[float, float, float, float, float, float]
    trimesh_box_volume_um3: float = Field(gt=0)
    trimesh_box_area_um2: float = Field(gt=0)
    trimesh_reread_volume_um3: float = Field(gt=0)
    trimesh_reread_area_um2: float = Field(gt=0)
    independent_stl_volume_um3: float = Field(gt=0)
    independent_stl_area_um2: float = Field(gt=0)
    stl_triangle_count: int = Field(gt=0)
    stl_bytes: int = Field(gt=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> TrimeshInput:
    """The one predeclared smoke case, from the module-level truth."""

    return TrimeshInput()


# --- Binary STL reading (stdlib only) -------------------------------------


#: One triangle: three vertices, each (x, y, z) in um.
Triangle = tuple[
    tuple[float, float, float],
    tuple[float, float, float],
    tuple[float, float, float],
]


def parse_stl_binary(data: bytes) -> list[Triangle]:
    """Parse a binary STL file into its triangles.

    Layout: 80-byte header, uint32 triangle count, then 50 bytes per
    triangle (normal 3 x float32, vertices 3 x 3 x float32, uint16
    attribute). The byte length must match the header count exactly,
    so an ASCII STL (or a truncated file) is a hard failure, never a
    silent partial read. Normals are ignored: volume and area are
    recomputed from the vertices alone.
    """

    if len(data) < 84:
        raise ValueError(f"STL file too short for a binary header: {len(data)} bytes")
    (count,) = struct.unpack_from("<I", data, 80)
    if len(data) != 84 + 50 * count:
        raise ValueError(
            f"STL byte length {len(data)} does not match binary layout "
            f"for {count} triangles (expected {84 + 50 * count})"
        )
    triangles: list[Triangle] = []
    offset = 84
    for _ in range(count):
        values = struct.unpack_from("<12fH", data, offset)
        offset += 50
        triangles.append(
            (
                (float(values[3]), float(values[4]), float(values[5])),
                (float(values[6]), float(values[7]), float(values[8])),
                (float(values[9]), float(values[10]), float(values[11])),
            )
        )
    return triangles


def _cross(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def stl_volume_um3(triangles: list[Triangle]) -> float:
    """Enclosed volume by the divergence theorem.

    Sum over triangles of dot(a, cross(b, c)) / 6; the absolute value
    is the enclosed volume for a consistently wound closed mesh.
    """

    total = 0.0
    for a, b, c in triangles:
        total += _dot(a, _cross(b, c)) / 6.0
    return abs(total)


def stl_area_um2(triangles: list[Triangle]) -> float:
    """Surface area as the sum of 0.5 * |cross(b - a, c - a)|."""

    total = 0.0
    for a, b, c in triangles:
        cross = _cross(_sub(b, a), _sub(c, a))
        total += 0.5 * (cross[0] ** 2 + cross[1] ** 2 + cross[2] ** 2) ** 0.5
    return total


def stl_bounds_um(
    triangles: list[Triangle],
) -> tuple[float, float, float, float, float, float]:
    """Bounding box (xmin, ymin, zmin, xmax, ymax, zmax) over all vertices."""

    xs = [v[0] for tri in triangles for v in tri]
    ys = [v[1] for tri in triangles for v in tri]
    zs = [v[2] for tri in triangles for v in tri]
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def stl_vertices_um(triangles: list[Triangle]) -> frozenset[tuple[float, float, float]]:
    """Unique vertices over all triangles."""

    return frozenset(v for tri in triangles for v in tri)


def mesh_geometry_sha(triangles: list[Triangle]) -> str:
    """Canonical hash of the STL triangles (triangle order excluded)."""

    parts = []
    for tri in sorted(triangles):
        parts.append(
            ";".join(f"{x!r},{y!r},{z!r}" for (x, y, z) in sorted(tri))
        )
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def mesh_bounds_um(
    bounds: Any,
) -> tuple[float, float, float, float, float, float]:
    """Trimesh ``mesh.bounds`` (2 x 3) as a flat (min, max) 6-tuple."""

    rows = [[float(v) for v in row] for row in bounds]
    if len(rows) != 2 or any(len(row) != 3 for row in rows):
        raise ValueError(f"unexpected mesh bounds shape: {bounds!r}")
    return (
        rows[0][0],
        rows[0][1],
        rows[0][2],
        rows[1][0],
        rows[1][1],
        rows[1][2],
    )


def mesh_record(
    key: str,
    *,
    trimesh_volume_um3: float,
    trimesh_area_um2: float,
    trimesh_bounds_um: tuple[float, float, float, float, float, float],
    trimesh_vertices: frozenset[tuple[float, float, float]],
    vertex_count: int,
    face_count: int,
    euler_number: int,
    is_watertight: bool,
    is_winding_consistent: bool,
    is_volume: bool,
    center_mass_um: tuple[float, float, float],
    expected_volume_um3: float,
    expected_area_um2: float,
    expected_bounds_um: tuple[float, float, float, float, float, float],
    expected_vertices: frozenset[tuple[float, float, float]],
) -> dict[str, Any]:
    """One mesh's record: Trimesh's numbers next to the predeclared truth."""

    _ = key
    return {
        "trimesh_volume_um3": trimesh_volume_um3,
        "trimesh_area_um2": trimesh_area_um2,
        "trimesh_bounds_um": list(trimesh_bounds_um),
        "trimesh_vertices_um": sorted([list(point) for point in trimesh_vertices]),
        "vertex_count": vertex_count,
        "face_count": face_count,
        "euler_number": euler_number,
        "is_watertight": is_watertight,
        "is_winding_consistent": is_winding_consistent,
        "is_volume": is_volume,
        "center_mass_um": list(center_mass_um),
        "expected_volume_um3": expected_volume_um3,
        "expected_area_um2": expected_area_um2,
        "expected_bounds_um": list(expected_bounds_um),
        "expected_vertices_um": sorted([list(point) for point in expected_vertices]),
        "rel_volume_error_vs_expected": rel_err(
            trimesh_volume_um3, expected_volume_um3
        ),
        "rel_area_error_vs_expected": rel_err(trimesh_area_um2, expected_area_um2),
    }


def gate_results(
    *,
    trimesh_version: str,
    cube_volume_um3: float,
    cube_area_um2: float,
    cube_is_watertight: bool,
    cube_is_winding_consistent: bool,
    cube_is_volume: bool,
    cube_euler_number: int,
    cube_vertex_count: int,
    cube_face_count: int,
    cube_bounds_um: tuple[float, float, float, float, float, float],
    cube_center_mass_um: tuple[float, float, float],
    box_volume_um3: float,
    box_area_um2: float,
    box_is_watertight: bool,
    box_is_winding_consistent: bool,
    box_is_volume: bool,
    box_euler_number: int,
    box_vertex_count: int,
    box_face_count: int,
    box_bounds_um: tuple[float, float, float, float, float, float],
    box_center_mass_um: tuple[float, float, float],
    stl_triangle_count: int,
    stl_bytes: int,
    independent_stl_volume_um3: float,
    independent_stl_area_um2: float,
    independent_stl_bounds_um: tuple[float, float, float, float, float, float],
    trimesh_reread_volume_um3: float,
    trimesh_reread_area_um2: float,
    trimesh_reread_is_watertight: bool,
    trimesh_reread_triangle_count: int,
    total_volume_um3: float,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    return {
        "trimesh_version_is_4.12.2": trimesh_version == TRIMESH_VERSION,
        "cube_volume_within_1e-9": (
            rel_err(cube_volume_um3, EXPECTED_VOLUME_CUBE_UM3)
            <= GATE_MAX_REL_ERROR
        ),
        "cube_area_within_1e-9": (
            rel_err(cube_area_um2, EXPECTED_AREA_CUBE_UM2)
            <= GATE_MAX_REL_ERROR
        ),
        "cube_is_watertight": cube_is_watertight is True,
        "cube_is_winding_consistent": cube_is_winding_consistent is True,
        "cube_is_volume": cube_is_volume is True,
        "cube_euler_is_2": cube_euler_number == EXPECTED_EULER_NUMBER,
        "cube_vertex_count_is_8": cube_vertex_count == EXPECTED_VERTEX_COUNT,
        "cube_face_count_is_12": cube_face_count == EXPECTED_FACE_COUNT,
        "cube_bounds_exact": cube_bounds_um == EXPECTED_BOUNDS_CUBE_UM,
        "cube_center_mass_is_origin": cube_center_mass_um == EXPECTED_CENTER_MASS_UM,
        "box_volume_within_1e-9": (
            rel_err(box_volume_um3, EXPECTED_VOLUME_BOX_UM3)
            <= GATE_MAX_REL_ERROR
        ),
        "box_area_within_1e-9": (
            rel_err(box_area_um2, EXPECTED_AREA_BOX_UM2) <= GATE_MAX_REL_ERROR
        ),
        "box_is_watertight": box_is_watertight is True,
        "box_is_winding_consistent": box_is_winding_consistent is True,
        "box_is_volume": box_is_volume is True,
        "box_euler_is_2": box_euler_number == EXPECTED_EULER_NUMBER,
        "box_vertex_count_is_8": box_vertex_count == EXPECTED_VERTEX_COUNT,
        "box_face_count_is_12": box_face_count == EXPECTED_FACE_COUNT,
        "box_bounds_exact": box_bounds_um == EXPECTED_BOUNDS_BOX_UM,
        "box_center_mass_is_origin": box_center_mass_um == EXPECTED_CENTER_MASS_UM,
        "stl_triangle_count_is_12": (
            stl_triangle_count == EXPECTED_STL_TRIANGLE_COUNT
        ),
        "stl_bytes_are_684": stl_bytes == EXPECTED_STL_BYTES,
        "independent_stl_volume_within_1e-9": (
            rel_err(independent_stl_volume_um3, EXPECTED_VOLUME_BOX_UM3)
            <= GATE_MAX_REL_ERROR
        ),
        "independent_stl_area_within_1e-9": (
            rel_err(independent_stl_area_um2, EXPECTED_AREA_BOX_UM2)
            <= GATE_MAX_REL_ERROR
        ),
        "independent_stl_bounds_exact": (
            independent_stl_bounds_um == EXPECTED_BOUNDS_BOX_UM
        ),
        "trimesh_reread_volume_within_1e-9": (
            rel_err(trimesh_reread_volume_um3, EXPECTED_VOLUME_BOX_UM3)
            <= GATE_MAX_REL_ERROR
        ),
        "trimesh_reread_area_within_1e-9": (
            rel_err(trimesh_reread_area_um2, EXPECTED_AREA_BOX_UM2)
            <= GATE_MAX_REL_ERROR
        ),
        "trimesh_reread_is_watertight": trimesh_reread_is_watertight is True,
        "trimesh_reread_triangle_count_is_12": (
            trimesh_reread_triangle_count == EXPECTED_STL_TRIANGLE_COUNT
        ),
        "total_volume_within_1e-9": (
            rel_err(total_volume_um3, EXPECTED_TOTAL_VOLUME_UM3)
            <= GATE_MAX_REL_ERROR
        ),
    }


def assess_trimesh_run(run: dict[str, Any]) -> TrimeshRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded numbers, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag. The independent
    STL volume and area are recomputed from the recorded STL
    triangles, never trusted from the record's own independent
    section.
    """

    try:
        geometries = run["geometries"]
        results = run["results"]
        reread = run["trimesh_reread"]
        independent = run["independent"]
        triangles = [
            (
                (float(tri[0][0]), float(tri[0][1]), float(tri[0][2])),
                (float(tri[1][0]), float(tri[1][1]), float(tri[1][2])),
                (float(tri[2][0]), float(tri[2][1]), float(tri[2][2])),
            )
            for tri in run["stl_triangles_um"]
        ]
        recomputed_stl_volume = stl_volume_um3(triangles)
        recomputed_stl_area = stl_area_um2(triangles)
        recomputed_stl_bounds = stl_bounds_um(triangles)
        recomputed_total = float(results["total_volume_um3"])
        expected_total = float(results["expected_total_volume_um3"])
        consistency = {
            "recorded_independent_volume_matches_recomputed": (
                rel_err(
                    float(independent["stl_volume_um3"]), recomputed_stl_volume
                )
                <= GATE_MAX_REL_ERROR
            ),
            "recorded_independent_area_matches_recomputed": (
                rel_err(float(independent["stl_area_um2"]), recomputed_stl_area)
                <= GATE_MAX_REL_ERROR
            ),
            "recorded_independent_bounds_match_recomputed": (
                tuple(float(v) for v in independent["stl_bounds_um"])
                == recomputed_stl_bounds
            ),
            "recorded_total_volume_matches_sum": (
                rel_err(
                    recomputed_total,
                    float(geometries["box"]["trimesh_volume_um3"])
                    + float(geometries["cube"]["trimesh_volume_um3"]),
                )
                <= GATE_MAX_REL_ERROR
            ),
        }
        box = geometries["box"]
        cube = geometries["cube"]
        gates = gate_results(
            trimesh_version=str(run["trimesh_version"]),
            cube_volume_um3=float(cube["trimesh_volume_um3"]),
            cube_area_um2=float(cube["trimesh_area_um2"]),
            cube_is_watertight=bool(cube["is_watertight"]),
            cube_is_winding_consistent=bool(cube["is_winding_consistent"]),
            cube_is_volume=bool(cube["is_volume"]),
            cube_euler_number=int(cube["euler_number"]),
            cube_vertex_count=int(cube["vertex_count"]),
            cube_face_count=int(cube["face_count"]),
            cube_bounds_um=tuple(float(v) for v in cube["trimesh_bounds_um"]),  # type: ignore[arg-type]
            cube_center_mass_um=tuple(float(v) for v in cube["center_mass_um"]),  # type: ignore[arg-type]
            box_volume_um3=float(box["trimesh_volume_um3"]),
            box_area_um2=float(box["trimesh_area_um2"]),
            box_is_watertight=bool(box["is_watertight"]),
            box_is_winding_consistent=bool(box["is_winding_consistent"]),
            box_is_volume=bool(box["is_volume"]),
            box_euler_number=int(box["euler_number"]),
            box_vertex_count=int(box["vertex_count"]),
            box_face_count=int(box["face_count"]),
            box_bounds_um=tuple(float(v) for v in box["trimesh_bounds_um"]),  # type: ignore[arg-type]
            box_center_mass_um=tuple(float(v) for v in box["center_mass_um"]),  # type: ignore[arg-type]
            stl_triangle_count=int(run["stl_triangle_count"]),
            stl_bytes=int(run["stl_bytes"]),
            independent_stl_volume_um3=recomputed_stl_volume,
            independent_stl_area_um2=recomputed_stl_area,
            independent_stl_bounds_um=recomputed_stl_bounds,
            trimesh_reread_volume_um3=float(reread["volume_um3"]),
            trimesh_reread_area_um2=float(reread["area_um2"]),
            trimesh_reread_is_watertight=bool(reread["is_watertight"]),
            trimesh_reread_triangle_count=int(reread["triangle_count"]),
            total_volume_um3=recomputed_total,
        )
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and all(gates.values())
            and all(consistency.values())
        )
        box_bounds = tuple(float(v) for v in box["trimesh_bounds_um"])
        cube_bounds = tuple(float(v) for v in cube["trimesh_bounds_um"])
        return TrimeshRunAssessment(
            record_schema=run["schema"],
            volume_box_um3=float(box["trimesh_volume_um3"]),
            area_box_um2=float(box["trimesh_area_um2"]),
            volume_cube_um3=float(cube["trimesh_volume_um3"]),
            area_cube_um2=float(cube["trimesh_area_um2"]),
            total_volume_um3=recomputed_total,
            expected_total_volume_um3=expected_total,
            rel_total_volume_error=rel_err(recomputed_total, expected_total),
            rel_volume_box_error=rel_err(
                float(box["trimesh_volume_um3"]), EXPECTED_VOLUME_BOX_UM3
            ),
            rel_area_box_error=rel_err(
                float(box["trimesh_area_um2"]), EXPECTED_AREA_BOX_UM2
            ),
            rel_volume_cube_error=rel_err(
                float(cube["trimesh_volume_um3"]), EXPECTED_VOLUME_CUBE_UM3
            ),
            rel_area_cube_error=rel_err(
                float(cube["trimesh_area_um2"]), EXPECTED_AREA_CUBE_UM2
            ),
            bounds_box_um=(
                box_bounds[0],
                box_bounds[1],
                box_bounds[2],
                box_bounds[3],
                box_bounds[4],
                box_bounds[5],
            ),
            bounds_cube_um=(
                cube_bounds[0],
                cube_bounds[1],
                cube_bounds[2],
                cube_bounds[3],
                cube_bounds[4],
                cube_bounds[5],
            ),
            trimesh_box_volume_um3=float(box["trimesh_volume_um3"]),
            trimesh_box_area_um2=float(box["trimesh_area_um2"]),
            trimesh_reread_volume_um3=float(reread["volume_um3"]),
            trimesh_reread_area_um2=float(reread["area_um2"]),
            independent_stl_volume_um3=recomputed_stl_volume,
            independent_stl_area_um2=recomputed_stl_area,
            stl_triangle_count=int(run["stl_triangle_count"]),
            stl_bytes=int(run["stl_bytes"]),
            return_code=int(results["return_code"]),
            solver_success=bool(results["solver_success"]),
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"trimesh run record is missing required fields: {exc}"
        ) from exc


# --- Discovery (lazy; never imports trimesh at module top level) ---------


def trimesh_version() -> str | None:
    """Installed ``trimesh`` distribution version, or None.

    Trimesh exposes ``__version__`` (``"4.12.2"``), so that is read
    first; the distribution metadata is the fallback. The module must
    be discoverable first: distribution metadata alone (visible on
    ``sys.path``) must not report a version for a module that
    discovery has neutralised.
    """

    try:
        spec = importlib.util.find_spec("trimesh")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None:
        return None
    try:
        module = importlib.import_module("trimesh")
    except Exception:
        return None
    version = getattr(module, "__version__", None)
    if isinstance(version, str):
        return version
    try:
        return importlib.metadata.version("trimesh")
    except importlib.metadata.PackageNotFoundError:
        return None


def discover_trimesh(explicit: str | None = None) -> str | None:
    """Return the installed ``trimesh`` package location, or None.

    Order: explicit path, ``TEXTLAYOUT_TRIMESH``, then the importable
    ``trimesh`` module. Discovery never installs, downloads, or
    executes any Trimesh workload beyond the version import.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(TRIMESH_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_dir():
            if (candidate / "trimesh" / "__init__.py").is_file():
                return str(candidate)
            if candidate.name == "trimesh" and (
                candidate / "__init__.py"
            ).is_file():
                return str(candidate.parent)
    try:
        spec = importlib.util.find_spec("trimesh")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def trimesh_available(explicit: str | None = None) -> bool:
    """True only when the pinned trimesh 4.12.2 is present."""

    if discover_trimesh(explicit) is None:
        return False
    return trimesh_version() == TRIMESH_VERSION


def _mesh_numbers(mesh: Any) -> dict[str, Any]:
    """Read one Trimesh mesh's report as plain Python values.

    The adapter never assumes NumPy scalars: every value is coerced
    through ``float``/``int``/``bool`` here, so the same code runs
    against the real trimesh and against the test doubles.
    """

    return {
        "volume_um3": float(mesh.volume),
        "area_um2": float(mesh.area),
        "bounds_um": mesh_bounds_um(mesh.bounds),
        "vertices_um": frozenset(
            (float(v[0]), float(v[1]), float(v[2])) for v in mesh.vertices
        ),
        "vertex_count": len(mesh.vertices),
        "face_count": len(mesh.faces),
        "euler_number": int(mesh.euler_number),
        "is_watertight": bool(mesh.is_watertight),
        "is_winding_consistent": bool(mesh.is_winding_consistent),
        "is_volume": bool(mesh.is_volume),
        "center_mass_um": tuple(float(v) for v in mesh.center_mass),
    }


@dataclass(frozen=True, slots=True)
class TrimeshAdapter:
    """Fixed-probe Trimesh adapter satisfying ``SolverAdapter``."""

    name: str = "trimesh"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_trimesh(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return trimesh_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed box/cube/STL smoke-case input; no build is run here.

        ``spec``/``geometry``/``technology`` are accepted for protocol
        conformance only: the bounded scope is one fixed probe, so they do
        not alter the prepared inputs. ``output_dir`` must not exist yet;
        the preparation contract never reuses an existing directory.
        """

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="trimesh",
                readiness_level=0,
                reason=f"trimesh probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="trimesh",
                readiness_level=0,
                reason=f"trimesh probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / "trimesh_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="trimesh",
            readiness_level=2,
            reason="trimesh box/cube/STL probe input prepared; no build run.",
            output_dir=out,
            artifacts={"input": str(payload)},
            warnings=(
                "Prepared inputs are not solver evidence.",
                "Runtime identity is NOT_VERIFIED until execution.",
            ),
        )

    def execute(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        """Build the probe meshes with Trimesh, write STL, re-read it."""

        _ = (executable, timeout_seconds)
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="trimesh",
                readiness_level=prepared.readiness_level,
                reason="Prepared trimesh run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = TrimeshInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="trimesh",
                readiness_level=prepared.readiness_level,
                reason=f"trimesh probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="trimesh",
                readiness_level=prepared.readiness_level,
                reason=(
                    "trimesh 4.12.2 is not installed; "
                    "returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        try:
            # Static imports would make mypy resolve the optional
            # ``trimesh`` package, which is a core dependency but at
            # a version the lockfile pins (4.12.2) that a drifted dev
            # venv may not have; importlib keeps the discovery lazy
            # and the adapter type-checkable.
            trimesh_module = importlib.import_module("trimesh")
        except ImportError as exc:
            return SimulationResult(
                status="skipped",
                solver="trimesh",
                readiness_level=prepared.readiness_level,
                reason=(
                    "trimesh is not importable "
                    f"({type(exc).__name__}: {exc}); returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            version = trimesh_version() or ""
            box = trimesh_module.creation.box(extents=list(inputs.box_extents_um))
            cube = trimesh_module.creation.box(extents=list(inputs.cube_extents_um))
            box_numbers = _mesh_numbers(box)
            cube_numbers = _mesh_numbers(cube)
            box_volume = box_numbers["volume_um3"]
            box_area = box_numbers["area_um2"]
            cube_volume = cube_numbers["volume_um3"]
            cube_area = cube_numbers["area_um2"]
            total_volume = box_volume + cube_volume
            stl_path = out / inputs.stl_file
            box.export(str(stl_path))
            require_artifact(stl_path, "trimesh probe output")
            stl_bytes = stl_path.read_bytes()
            triangles = parse_stl_binary(stl_bytes)
            independent_volume = stl_volume_um3(triangles)
            independent_area = stl_area_um2(triangles)
            independent_bounds = stl_bounds_um(triangles)
            # Trimesh's own re-read of the file it just wrote, as a
            # second opinion next to the independent stdlib parser
            # above.
            reread_mesh = trimesh_module.load(str(stl_path), force="mesh")
            if not hasattr(reread_mesh, "volume"):
                raise ValueError(
                    "trimesh.load did not return a mesh for the written STL"
                )
            reread_numbers = _mesh_numbers(reread_mesh)
            gates = gate_results(
                trimesh_version=version,
                cube_volume_um3=cube_volume,
                cube_area_um2=cube_area,
                cube_is_watertight=cube_numbers["is_watertight"],
                cube_is_winding_consistent=cube_numbers["is_winding_consistent"],
                cube_is_volume=cube_numbers["is_volume"],
                cube_euler_number=cube_numbers["euler_number"],
                cube_vertex_count=cube_numbers["vertex_count"],
                cube_face_count=cube_numbers["face_count"],
                cube_bounds_um=cube_numbers["bounds_um"],
                cube_center_mass_um=cube_numbers["center_mass_um"],
                box_volume_um3=box_volume,
                box_area_um2=box_area,
                box_is_watertight=box_numbers["is_watertight"],
                box_is_winding_consistent=box_numbers["is_winding_consistent"],
                box_is_volume=box_numbers["is_volume"],
                box_euler_number=box_numbers["euler_number"],
                box_vertex_count=box_numbers["vertex_count"],
                box_face_count=box_numbers["face_count"],
                box_bounds_um=box_numbers["bounds_um"],
                box_center_mass_um=box_numbers["center_mass_um"],
                stl_triangle_count=len(triangles),
                stl_bytes=len(stl_bytes),
                independent_stl_volume_um3=independent_volume,
                independent_stl_area_um2=independent_area,
                independent_stl_bounds_um=independent_bounds,
                trimesh_reread_volume_um3=reread_numbers["volume_um3"],
                trimesh_reread_area_um2=reread_numbers["area_um2"],
                trimesh_reread_is_watertight=reread_numbers["is_watertight"],
                trimesh_reread_triangle_count=reread_numbers["face_count"],
                total_volume_um3=total_volume,
            )
            stl_sha = hashlib.sha256(stl_bytes).hexdigest()
            rel_total = rel_err(total_volume, EXPECTED_TOTAL_VOLUME_UM3)
            record: dict[str, Any] = {
                "schema": "textlayout.trimesh-box-run.v1",
                "engine": (
                    "trimesh 4.12.2 TrimeshProbe: creation.box extents "
                    "(2,3,4) um and (1,1,1) um, both centred on the "
                    "origin; volume/area/watertight/winding/Euler/"
                    "vertex/face/bounds/centre-of-mass report; box "
                    "exported as binary STL 'TrimeshProbe.stl'; "
                    "trimesh reports volume/area, and trimesh.load "
                    "re-reads the written file"
                ),
                "producer": (
                    "textlayout.solvers.trimesh_adapter."
                    "TrimeshAdapter.execute"
                ),
                "trimesh_version": TRIMESH_VERSION,
                "trimesh_upstream_version": TRIMESH_UPSTREAM_VERSION,
                "trimesh_upstream_tag": TRIMESH_UPSTREAM_TAG,
                "wheel_sha256": TRIMESH_WHEEL_SHA256,
                "sdist_sha256": TRIMESH_SDIST_SHA256,
                "git_pin": TRIMESH_PIN,
                "trimesh_upstream_pin": TRIMESH_UPSTREAM_PIN,
                "component_name": inputs.component_name,
                "stl_file": inputs.stl_file,
                "stl_sha256": stl_sha,
                "stl_bytes": len(stl_bytes),
                "stl_triangle_count": len(triangles),
                "geometry_sha256": mesh_geometry_sha(triangles),
                "geometries": {
                    "box": mesh_record(
                        "box",
                        trimesh_volume_um3=box_volume,
                        trimesh_area_um2=box_area,
                        trimesh_bounds_um=box_numbers["bounds_um"],
                        trimesh_vertices=box_numbers["vertices_um"],
                        vertex_count=box_numbers["vertex_count"],
                        face_count=box_numbers["face_count"],
                        euler_number=box_numbers["euler_number"],
                        is_watertight=box_numbers["is_watertight"],
                        is_winding_consistent=box_numbers["is_winding_consistent"],
                        is_volume=box_numbers["is_volume"],
                        center_mass_um=box_numbers["center_mass_um"],
                        expected_volume_um3=EXPECTED_VOLUME_BOX_UM3,
                        expected_area_um2=EXPECTED_AREA_BOX_UM2,
                        expected_bounds_um=EXPECTED_BOUNDS_BOX_UM,
                        expected_vertices=EXPECTED_BOX_VERTICES_UM,
                    ),
                    "cube": mesh_record(
                        "cube",
                        trimesh_volume_um3=cube_volume,
                        trimesh_area_um2=cube_area,
                        trimesh_bounds_um=cube_numbers["bounds_um"],
                        trimesh_vertices=cube_numbers["vertices_um"],
                        vertex_count=cube_numbers["vertex_count"],
                        face_count=cube_numbers["face_count"],
                        euler_number=cube_numbers["euler_number"],
                        is_watertight=cube_numbers["is_watertight"],
                        is_winding_consistent=cube_numbers["is_winding_consistent"],
                        is_volume=cube_numbers["is_volume"],
                        center_mass_um=cube_numbers["center_mass_um"],
                        expected_volume_um3=EXPECTED_VOLUME_CUBE_UM3,
                        expected_area_um2=EXPECTED_AREA_CUBE_UM2,
                        expected_bounds_um=EXPECTED_BOUNDS_CUBE_UM,
                        expected_vertices=EXPECTED_CUBE_VERTICES_UM,
                    ),
                },
                "stl_triangles_um": [
                    [list(point) for point in tri] for tri in triangles
                ],
                "independent": {
                    "stl_volume_um3": independent_volume,
                    "stl_area_um2": independent_area,
                    "stl_bounds_um": list(independent_bounds),
                    "stl_vertex_count": len(stl_vertices_um(triangles)),
                    "stl_vertices_um": sorted(
                        [list(point) for point in stl_vertices_um(triangles)]
                    ),
                },
                "trimesh_reread": {
                    "volume_um3": reread_numbers["volume_um3"],
                    "area_um2": reread_numbers["area_um2"],
                    "bounds_um": list(reread_numbers["bounds_um"]),
                    "is_watertight": reread_numbers["is_watertight"],
                    "triangle_count": reread_numbers["face_count"],
                    "vertex_count": reread_numbers["vertex_count"],
                    "euler_number": reread_numbers["euler_number"],
                },
                "results": {
                    "volume_box_um3": box_volume,
                    "area_box_um2": box_area,
                    "volume_cube_um3": cube_volume,
                    "area_cube_um2": cube_area,
                    "total_volume_um3": total_volume,
                    "expected_total_volume_um3": EXPECTED_TOTAL_VOLUME_UM3,
                    "rel_total_volume_error": rel_total,
                    "rel_volume_box_error": rel_err(
                        box_volume, EXPECTED_VOLUME_BOX_UM3
                    ),
                    "rel_area_box_error": rel_err(
                        box_area, EXPECTED_AREA_BOX_UM2
                    ),
                    "rel_volume_cube_error": rel_err(
                        cube_volume, EXPECTED_VOLUME_CUBE_UM3
                    ),
                    "rel_area_cube_error": rel_err(
                        cube_area, EXPECTED_AREA_CUBE_UM2
                    ),
                    "bounds_box_um": list(box_numbers["bounds_um"]),
                    "bounds_cube_um": list(cube_numbers["bounds_um"]),
                    "return_code": 0,
                    "solver_success": True,
                    "runtime_seconds": time.perf_counter() - started,
                },
                "gates": {
                    "max_rel_error": GATE_MAX_REL_ERROR,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    inputs.stl_file: stl_sha,
                    "trimesh_smoke_input.json": hashlib.sha256(
                        Path(artifacts["input"]).read_bytes()
                    ).hexdigest(),
                },
                "output_file_hashes": {
                    inputs.stl_file: stl_sha,
                },
            }
            run_path = out / "trimesh_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "trimesh run record")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="trimesh",
                readiness_level=prepared.readiness_level,
                reason=f"trimesh box probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "volume_box_um3": box_volume,
            "area_box_um2": box_area,
            "volume_cube_um3": cube_volume,
            "area_cube_um2": cube_area,
            "total_volume_um3": total_volume,
            "expected_total_volume_um3": EXPECTED_TOTAL_VOLUME_UM3,
            "rel_total_volume_error": rel_total,
            "rel_volume_box_error": rel_err(box_volume, EXPECTED_VOLUME_BOX_UM3),
            "rel_area_box_error": rel_err(box_area, EXPECTED_AREA_BOX_UM2),
            "rel_volume_cube_error": rel_err(
                cube_volume, EXPECTED_VOLUME_CUBE_UM3
            ),
            "rel_area_cube_error": rel_err(cube_area, EXPECTED_AREA_CUBE_UM2),
            "bounds_box_um": list(box_numbers["bounds_um"]),
            "bounds_cube_um": list(cube_numbers["bounds_um"]),
            "trimesh_box_volume_um3": box_volume,
            "trimesh_box_area_um2": box_area,
            "trimesh_reread_volume_um3": reread_numbers["volume_um3"],
            "trimesh_reread_area_um2": reread_numbers["area_um2"],
            "independent_stl_volume_um3": independent_volume,
            "independent_stl_area_um2": independent_area,
            "stl_triangle_count": len(triangles),
            "stl_bytes": len(stl_bytes),
            "all_gates_pass": all_pass,
            "trimesh_version": TRIMESH_VERSION,
            "wheel_sha256": TRIMESH_WHEEL_SHA256,
            "git_pin": TRIMESH_PIN,
        }
        artifacts.update(
            {
                "run": str(out / "trimesh_run.json"),
                "stl": str(out / inputs.stl_file),
            }
        )
        return SimulationResult(
            status="executed",
            solver="trimesh",
            readiness_level=4 if all_pass else 3,
            reason=(
                "trimesh 4.12.2 box/cube/STL probe executed; "
                "independently re-read STL volume and area agree with "
                "the predeclared analytic values within the gates, "
                "and with Trimesh's own reported volume/area and its "
                "own load re-read of the written file."
                if all_pass
                else "trimesh 4.12.2 box/cube/STL probe executed; "
                "a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                total_volume,
                EXPECTED_TOTAL_VOLUME_UM3,
                GATE_MAX_REL_ERROR * 100.0,
                "total mesh volume vs predeclared 25.0 um^3",
            ),
            warnings=(
                "Fixed box/cube/STL probe only; not a boolean, convex "
                "hull, ray-query, voxelisation, smoothing, scene, or "
                "full-toolkit claim.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"trimesh {TRIMESH_VERSION}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(
            prepared, executable=executable, timeout_seconds=timeout_seconds
        )

    def parse(self, output: Path) -> TrimeshRunAssessment:
        """Read a ``trimesh_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "trimesh_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(
                f"trimesh run record is missing or invalid: {exc}"
            ) from exc
        if not isinstance(record, dict):
            raise ValueError("trimesh run record is not a JSON object")
        return assess_trimesh_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "trimesh"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the trimesh 4.12.2 box/cube/STL probe
        (a 2 x 3 x 4 um box and a 1 x 1 x 1 um unit cube, both centred
        on the origin, with volume/area/watertight/winding/Euler/
        vertex/face/bounds/centre-of-mass reports, the box exported
        as binary STL) writes a binary STL file whose independently
        re-read triangles, recomputed volume/area, and bounds agree
        with the predeclared analytic values and with Trimesh's own
        reported volume/area and its own load re-read of the written
        file within the stated gates. No boolean, convex-hull,
        ray-query, voxelisation, smoothing, scene, or full-toolkit
        claim is implied.
        """

        if result.status == "skipped":
            status = EvidenceStatus.SKIPPED_SOLVER_ABSENT
        elif result.status == "prepared":
            status = EvidenceStatus.SIMULATION_INPUT_PREPARED
        elif result.status == "failed":
            status = EvidenceStatus.FAILED
        elif self.verify(result):
            status = EvidenceStatus.PHYSICS_VERIFIED
        elif result.status == "executed":
            status = EvidenceStatus.SIMULATION_INVALID
        else:
            status = EvidenceStatus.FAILED
        return {
            "schema": "textlayout.trimesh-adapter-evidence.v1",
            "solver": "trimesh",
            "required_trimesh_version": TRIMESH_VERSION,
            "trimesh_version": TRIMESH_VERSION,
            "trimesh_upstream_version": TRIMESH_UPSTREAM_VERSION,
            "wheel_sha256": TRIMESH_WHEEL_SHA256,
            "sdist_sha256": TRIMESH_SDIST_SHA256,
            "source_pin": TRIMESH_PIN,
            "trimesh_upstream_pin": TRIMESH_UPSTREAM_PIN,
            "quantity": "box/cube/STL-probe total mesh volume vs the "
            "predeclared 25.0 um^3, with per-mesh volume, surface "
            "area, watertightness, winding, Euler number, vertex/face "
            "counts, bounds, and centre of mass, plus the binary STL "
            "independently re-read (stdlib parser) and Trimesh's own "
            "load re-read of the written file",
            "gates": {
                "max_rel_error": GATE_MAX_REL_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.trimesh_adapter.TrimeshAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "BOX_EXTENTS_UM",
    "COMPONENT_NAME",
    "CUBE_EXTENTS_UM",
    "EXPECTED_AREA_BOX_UM2",
    "EXPECTED_AREA_CUBE_UM2",
    "EXPECTED_BOUNDS_BOX_UM",
    "EXPECTED_BOUNDS_CUBE_UM",
    "EXPECTED_BOX_VERTICES_UM",
    "EXPECTED_CENTER_MASS_UM",
    "EXPECTED_CUBE_VERTICES_UM",
    "EXPECTED_EULER_NUMBER",
    "EXPECTED_FACE_COUNT",
    "EXPECTED_STL_BYTES",
    "EXPECTED_STL_TRIANGLE_COUNT",
    "EXPECTED_TOTAL_VOLUME_UM3",
    "EXPECTED_VERTEX_COUNT",
    "EXPECTED_VOLUME_BOX_UM3",
    "EXPECTED_VOLUME_CUBE_UM3",
    "GATE_MAX_REL_ERROR",
    "STL_FILE",
    "TRIMESH_CACHE_DIRNAME",
    "TRIMESH_ENV_VAR",
    "TRIMESH_LICENSE",
    "TRIMESH_PIN",
    "TRIMESH_SDIST_SHA256",
    "TRIMESH_SOURCE",
    "TRIMESH_UPSTREAM_PIN",
    "TRIMESH_UPSTREAM_TAG",
    "TRIMESH_UPSTREAM_VERSION",
    "TRIMESH_VERSION",
    "TRIMESH_WHEEL_SHA256",
    "TrimeshAdapter",
    "TrimeshInput",
    "TrimeshRunAssessment",
    "assess_trimesh_run",
    "default_input",
    "discover_trimesh",
    "gate_results",
    "mesh_bounds_um",
    "mesh_geometry_sha",
    "mesh_record",
    "parse_stl_binary",
    "rel_err",
    "stl_area_um2",
    "stl_bounds_um",
    "stl_vertices_um",
    "stl_volume_um3",
    "trimesh_available",
    "trimesh_version",
]
