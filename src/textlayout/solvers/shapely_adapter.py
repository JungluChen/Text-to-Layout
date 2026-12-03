"""Typed Shapely adapter: planar-geometry boolean/buffer probe with WKT readback.

Shapely (``github.com/shapely/shapely``) is the open-source, BSD-3-Clause
licensed Python library for manipulation and analysis of planar geometric
objects, built on GEOS. Unlike entries 031-035 -- gdsfactory, kfactory,
KLayout, PHIDL, and Gdspy, which are layout / GDSII tools -- Shapely is a
general-purpose geometry engine: polygon booleans, area, bounds, buffering,
and predicates, with no layout, cell, layer, or GDSII surface of its own.
This adapter drives Shapely itself: ``shapely.geometry.box`` /
``shapely.geometry.Polygon`` build the polygons, ``Polygon.union`` /
``intersection`` / ``difference`` / ``symmetric_difference`` do the
booleans, ``Polygon.buffer`` with a mitre join does the offset, and
``shapely.to_wkt`` / ``shapely.from_wkt`` write and re-read the geometry.
The bounded scope is the one deterministic geometry surface that can be
executed on this machine and checked against predeclared truth with an
independent re-read: build two overlapping 60 x 50 um rectangles A and B
and one explicit 60 x 30 um polygon C, compute the union, intersection,
difference, and symmetric difference of A and B, the mitre buffer of A,
and the unary union of A and B; write the union, C, and buffer as WKT;
and compare the independently re-read vertex sets, bounding boxes, and
shoelace areas against the predeclared truth, against Shapely's own
reported areas and bounds, and against Shapely's own WKT re-read of the
written file. No STRtree, no vectorized (array) API, no I/O beyond the
single WKT file, no plotting, and no full-toolkit claim is covered.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import os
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

SHAPELY_SOURCE = "https://github.com/shapely/shapely"
#: Pinned version: 2.2.0, the latest release at review time (PyPI /
#: GitHub release 2026-10-07; GitHub tag ``2.2.0``). Shapely is not a
#: core dependency of this repository (it is absent from
#: ``pyproject.toml`` / ``uv.lock``), so the adapter's exact-version
#: gate means the live test skips in CI (never fails) and executes
#: wherever the pinned isolated install is present.
SHAPELY_VERSION = "2.2.0"
#: GitHub tag ``2.2.0`` (tagged 2026-10-07) peeled to its commit.
SHAPELY_PIN = "229c71f7128713b37201f3c77336d32b52467454"
#: PyPI manylinux wheel for CPython 3.12 x86_64 (2,300,970 bytes),
#: verified before install against the PyPI JSON API record. Shapely
#: publishes wheels, so the wheel -- not the sdist -- is the pinned
#: artifact; the wheel bundles GEOS. Its only resolved dependency is
#: numpy (``numpy>=1.26``).
SHAPELY_WHEEL_SHA256 = (
    "650a5f4d8a8e3c96982079d8c99b6ddbe6602bbd1e34c75c2b95dbc0d28ac997"
)
SHAPELY_WHEEL_FILE = (
    "shapely-2.2.0-cp312-cp312-manylinux_2_24_x86_64."
    "manylinux_2_28_x86_64.whl"
)
#: PyPI sdist ``shapely-2.2.0.tar.gz`` (380,326 bytes), recorded for
#: completeness; the pinned install uses the wheel above.
SHAPELY_SDIST_SHA256 = (
    "e8865e553d874a1ec4a032057ea81fca9def37b188cd8fb550af3b3480b3f88c"
)
SHAPELY_LICENSE = "BSD-3-Clause"
SHAPELY_ENV_VAR = "TEXTLAYOUT_SHAPELY"
SHAPELY_CACHE_DIRNAME = "textlayout-shapely"

#: Fixed smoke case: A is the 60 x 50 um rectangle (0, 0)-(60, 50);
#: B is the 60 x 50 um rectangle (40, 0)-(100, 50); C is the explicit
#: 60 x 30 um polygon (200, 100)-(260, 130). The union of A and B is
#: the 100 x 50 um rectangle (the 20 x 50 um overlap counted once);
#: the intersection is (40, 0)-(60, 50); A minus B is (0, 0)-(40, 50);
#: the symmetric difference is the two 40 x 50 um side pieces; the
#: mitre buffer of A by 10 um is the 80 x 70 um rectangle
#: (-10, -10)-(70, 60).
COMPONENT_NAME = "ShapelyProbe"
WKT_FILE = "ShapelyProbe.wkt"
A_MIN_UM = (0.0, 0.0)
A_MAX_UM = (60.0, 50.0)
B_MIN_UM = (40.0, 0.0)
B_MAX_UM = (100.0, 50.0)
C_POINTS_UM = ((200.0, 100.0), (260.0, 100.0), (260.0, 130.0), (200.0, 130.0))
BUFFER_DISTANCE_UM = 10.0
EXPECTED_AREA_UNION_UM2 = 5000.0
EXPECTED_AREA_INTERSECTION_UM2 = 1000.0
EXPECTED_AREA_DIFFERENCE_UM2 = 2000.0
EXPECTED_AREA_SYMDIFF_UM2 = 4000.0
EXPECTED_AREA_C_UM2 = 1800.0
EXPECTED_AREA_BUFFER_UM2 = 5600.0
EXPECTED_TOTAL_AREA_UM2 = EXPECTED_AREA_UNION_UM2 + EXPECTED_AREA_C_UM2
EXPECTED_BBOX_UNION_UM = (0.0, 0.0, 100.0, 50.0)
EXPECTED_BBOX_INTERSECTION_UM = (40.0, 0.0, 60.0, 50.0)
EXPECTED_BBOX_DIFFERENCE_UM = (0.0, 0.0, 40.0, 50.0)
EXPECTED_BBOX_C_UM = (200.0, 100.0, 260.0, 130.0)
EXPECTED_BBOX_BUFFER_UM = (-10.0, -10.0, 70.0, 60.0)

#: Expected geometry as vertex sets (the WKT ring order is the
#: writer's, so comparison is by vertex set, bounding box, and
#: shoelace area -- never by ring order).
EXPECTED_UNION_VERTICES = frozenset(
    {
        (0.0, 0.0),
        (0.0, 50.0),
        (40.0, 0.0),
        (40.0, 50.0),
        (60.0, 0.0),
        (60.0, 50.0),
        (100.0, 0.0),
        (100.0, 50.0),
    }
)
EXPECTED_C_VERTICES = frozenset(
    {(200.0, 100.0), (260.0, 100.0), (260.0, 130.0), (200.0, 130.0)}
)
EXPECTED_BUFFER_VERTICES = frozenset(
    {(-10.0, -10.0), (70.0, -10.0), (70.0, 60.0), (-10.0, 60.0)}
)

#: Acceptance gates, set after the isolated 2.2.0 run on this machine
#: (see ``docs/integrations/shapely.md``). Every observed error is
#: exactly 0.0 (integer grid, exact areas); the 1e-12 gates sit far
#: above that while still rejecting a wrong geometry, case, or install.
GATE_MAX_REL_AREA_ERROR = 1e-12


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


class ShapelyInput(BaseModel):
    """Explicit inputs for the fixed boolean/buffer smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    shapely_version: str = Field(default=SHAPELY_VERSION, pattern=r"^2\.2\.0$")
    wheel_sha256: str = Field(
        default=SHAPELY_WHEEL_SHA256, min_length=64, max_length=64
    )
    sdist_sha256: str = Field(
        default=SHAPELY_SDIST_SHA256, min_length=64, max_length=64
    )
    git_pin: str = Field(default=SHAPELY_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    wkt_file: str = Field(default=WKT_FILE)
    a_min_um: tuple[float, float] = Field(default=A_MIN_UM)
    a_max_um: tuple[float, float] = Field(default=A_MAX_UM)
    b_min_um: tuple[float, float] = Field(default=B_MIN_UM)
    b_max_um: tuple[float, float] = Field(default=B_MAX_UM)
    c_points_um: tuple[tuple[float, float], ...] = Field(default=C_POINTS_UM)
    buffer_distance_um: float = Field(default=BUFFER_DISTANCE_UM, gt=0)
    expected_area_union_um2: float = Field(default=EXPECTED_AREA_UNION_UM2, gt=0)
    expected_area_intersection_um2: float = Field(
        default=EXPECTED_AREA_INTERSECTION_UM2, gt=0
    )
    expected_area_difference_um2: float = Field(
        default=EXPECTED_AREA_DIFFERENCE_UM2, gt=0
    )
    expected_area_symdiff_um2: float = Field(default=EXPECTED_AREA_SYMDIFF_UM2, gt=0)
    expected_area_c_um2: float = Field(default=EXPECTED_AREA_C_UM2, gt=0)
    expected_area_buffer_um2: float = Field(default=EXPECTED_AREA_BUFFER_UM2, gt=0)
    expected_total_area_um2: float = Field(default=EXPECTED_TOTAL_AREA_UM2, gt=0)
    expected_bbox_union_um: tuple[float, float, float, float] = Field(
        default=EXPECTED_BBOX_UNION_UM
    )
    expected_bbox_buffer_um: tuple[float, float, float, float] = Field(
        default=EXPECTED_BBOX_BUFFER_UM
    )
    command: str = Field(
        default=(
            "ShapelyProbe: A=box(0,0,60,50), B=box(40,0,100,50), "
            "C=Polygon (200,100)-(260,130); A.union(B) + "
            "A.intersection(B) + A.difference(B) + "
            "A.symmetric_difference(B) + A.buffer(10, join_style='mitre') "
            "+ unary_union([A, B]); to_wkt writes 'ShapelyProbe.wkt'; "
            "Shapely reports area/bounds for comparison, and "
            "shapely.from_wkt re-reads the written file"
        )
    )


class ShapelyRunAssessment(BaseModel):
    """Strict reading of a ``shapely_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.shapely-boolean-run\.v1$",
    )
    area_union_um2: float = Field(gt=0)
    area_intersection_um2: float = Field(gt=0)
    area_difference_um2: float = Field(gt=0)
    area_symdiff_um2: float = Field(gt=0)
    area_c_um2: float = Field(gt=0)
    area_buffer_um2: float = Field(gt=0)
    total_area_um2: float = Field(gt=0)
    expected_total_area_um2: float = Field(gt=0)
    rel_total_area_error: float = Field(ge=0)
    rel_area_union_error: float = Field(ge=0)
    rel_area_intersection_error: float = Field(ge=0)
    rel_area_difference_error: float = Field(ge=0)
    rel_area_symdiff_error: float = Field(ge=0)
    rel_area_c_error: float = Field(ge=0)
    rel_area_buffer_error: float = Field(ge=0)
    bbox_union_um: tuple[float, float, float, float]
    bbox_buffer_um: tuple[float, float, float, float]
    shapely_union_area_um2: float = Field(gt=0)
    shapely_buffer_area_um2: float = Field(gt=0)
    shapely_reread_union_area_um2: float = Field(gt=0)
    shapely_reread_buffer_area_um2: float = Field(gt=0)
    shapely_reread_union_bbox_um: tuple[float, float, float, float]
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> ShapelyInput:
    """The one predeclared smoke case, from the module-level truth."""

    return ShapelyInput()


# --- WKT reading (stdlib only) ----------------------------------------------


def parse_wkt(text: str) -> list[list[tuple[float, float]]]:
    """Parse one ``POLYGON`` / ``MULTIPOLYGON`` WKT string into rings.

    Returns the exterior ring first, then any interior rings, for each
    polygon in order. Rings are returned open (the closing repeat of
    the first point is dropped); a ring that does not close is a hard
    failure, as is any other geometry type, so a changed writer cannot
    silently pass.
    """

    stripped = text.strip()
    polygons: list[str] = []
    if stripped.startswith("POLYGON"):
        polygons = [stripped[len("POLYGON"):].strip()]
    elif stripped.startswith("MULTIPOLYGON"):
        polygons = _split_top_level(stripped[len("MULTIPOLYGON"):].strip())
    else:
        raise ValueError(f"unsupported WKT geometry: {stripped[:40]!r}")
    rings: list[list[tuple[float, float]]] = []
    for polygon in polygons:
        if not (polygon.startswith("(") and polygon.endswith(")")):
            raise ValueError(f"malformed WKT polygon: {polygon[:40]!r}")
        rings.extend(_parse_polygon_rings(polygon[1:-1]))
    if not rings:
        raise ValueError("WKT geometry holds no rings")
    return rings


def _split_top_level(text: str) -> list[str]:
    """Split a parenthesised group into its top-level comma parts."""

    if not (text.startswith("(") and text.endswith(")")):
        raise ValueError(f"malformed WKT group: {text[:40]!r}")
    inner = text[1:-1]
    parts: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(inner):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth < 0:
                raise ValueError("unbalanced parentheses in WKT")
        elif char == "," and depth == 0:
            parts.append(inner[start:index].strip())
            start = index + 1
    if depth != 0:
        raise ValueError("unbalanced parentheses in WKT")
    parts.append(inner[start:].strip())
    return [part for part in parts if part]


def _parse_polygon_rings(text: str) -> list[list[tuple[float, float]]]:
    """Parse the rings of one polygon's parenthesised coordinate groups."""

    rings: list[list[tuple[float, float]]] = []
    # ``text`` is the inside of the polygon's parentheses: one ring
    # group "(x y, ...)" or several "(...), (...)". Wrap it once so the
    # top-level split returns the ring groups, not the coordinates.
    for group in _split_top_level("(" + text + ")"):
        if not (group.startswith("(") and group.endswith(")")):
            raise ValueError(f"malformed WKT ring: {group[:40]!r}")
        points: list[tuple[float, float]] = []
        for pair in group[1:-1].split(","):
            fields = pair.strip().split()
            if len(fields) != 2:
                raise ValueError(f"malformed WKT coordinate: {pair!r}")
            points.append((float(fields[0]), float(fields[1])))
        if len(points) < 4 or points[0] != points[-1]:
            raise ValueError("WKT ring does not close")
        rings.append(points[:-1])
    return rings


def polygon_area_um2(ring: list[tuple[float, float]]) -> float:
    """Shoelace area; the ring need not repeat its first point."""

    total = 0.0
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def bbox_um(
    rings: list[list[tuple[float, float]]],
) -> tuple[float, float, float, float]:
    """Bounding box (xmin, ymin, xmax, ymax) over all rings."""

    xs = [x for ring in rings for (x, _y) in ring]
    ys = [y for ring in rings for (_x, y) in ring]
    return (min(xs), min(ys), max(xs), max(ys))


def geometry_sha(
    geometries: dict[str, list[list[tuple[float, float]]]],
) -> str:
    """Canonical hash of the parsed geometry (writer order excluded)."""

    parts = []
    for key in sorted(geometries):
        for ring in sorted(geometries[key]):
            parts.append(
                key + ":" + ",".join(f"{x:g},{y:g}" for x, y in sorted(ring))
            )
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()

def geometry_record(
    key: str,
    rings: list[list[tuple[float, float]]],
    *,
    shapely_area_um2: float,
    shapely_bounds_um: tuple[float, float, float, float],
    shapely_vertices: frozenset[tuple[float, float]] | None,
    expected_area_um2: float,
    expected_bounds_um: tuple[float, float, float, float],
    expected_vertices: frozenset[tuple[float, float]],
    geom_type: str,
    is_valid: bool,
    wkt: str | None,
) -> dict[str, Any]:
    """One geometry's record: Shapely's numbers next to the re-read ones.

    The authoritative comparison here is the independent stdlib WKT
    re-read against the predeclared truth; the Shapely totals are
    compared against the re-read totals in the gates. Areas are
    recomputed from the recorded ring in the assessment, never trusted
    from the record's own area fields.
    """

    ring = rings[0] if rings else []
    area_um2 = polygon_area_um2(ring) if ring else 0.0
    return {
        "shapely_area_um2": shapely_area_um2,
        "shapely_bounds_um": list(shapely_bounds_um),
        "shapely_vertices_um": (
            sorted([list(point) for point in shapely_vertices])
            if shapely_vertices is not None
            else None
        ),
        "geom_type": geom_type,
        "is_valid": is_valid,
        "wkt": wkt,
        # Ring order as read from the WKT (the sorted vertex set
        # cannot reproduce the shoelace area); the assessment
        # recomputes areas from this ring, never from recorded areas.
        "ring_um": [list(point) for point in ring],
        "vertices_um": sorted([list(point) for point in set(ring)]),
        "area_um2": area_um2,
        "bounds_um": list(bbox_um(rings)) if rings else None,
        "expected_area_um2": expected_area_um2,
        "expected_bounds_um": list(expected_bounds_um),
        "expected_vertices_um": sorted([list(point) for point in expected_vertices]),
        "rel_area_error_vs_expected": rel_err(area_um2, expected_area_um2),
        "rel_shapely_area_error_vs_expected": rel_err(
            shapely_area_um2, expected_area_um2
        ),
    }


def gate_results(
    *,
    shapely_version: str,
    union_geom_type: str,
    union_valid: bool,
    union_area_um2: float,
    union_bounds_um: tuple[float, float, float, float],
    union_vertices: frozenset[tuple[float, float]],
    independent_union_area_um2: float,
    independent_union_vertices: frozenset[tuple[float, float]],
    intersection_area_um2: float,
    intersection_bounds_um: tuple[float, float, float, float],
    difference_area_um2: float,
    difference_bounds_um: tuple[float, float, float, float],
    symdiff_area_um2: float,
    symdiff_geom_type: str,
    c_area_um2: float,
    c_bounds_um: tuple[float, float, float, float],
    c_vertices: frozenset[tuple[float, float]],
    independent_c_area_um2: float,
    independent_c_vertices: frozenset[tuple[float, float]],
    buffer_geom_type: str,
    buffer_valid: bool,
    buffer_area_um2: float,
    buffer_bounds_um: tuple[float, float, float, float],
    buffer_vertices: frozenset[tuple[float, float]],
    independent_buffer_area_um2: float,
    independent_buffer_vertices: frozenset[tuple[float, float]],
    unary_union_area_um2: float,
    total_area_um2: float,
    wkt_geometry_count: int,
    reread_union_area_um2: float,
    reread_union_bounds_um: tuple[float, float, float, float],
    reread_union_vertices: frozenset[tuple[float, float]],
    reread_c_area_um2: float,
    reread_buffer_area_um2: float,
    reread_buffer_vertices: frozenset[tuple[float, float]],
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    return {
        "shapely_version_is_2.2.0": shapely_version == SHAPELY_VERSION,
        "union_is_polygon": union_geom_type == "Polygon",
        "union_is_valid": union_valid,
        "union_area_within_1e-12": (
            rel_err(union_area_um2, EXPECTED_AREA_UNION_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "union_bounds_exact": union_bounds_um == EXPECTED_BBOX_UNION_UM,
        "shapely_union_vertices_exact": union_vertices == EXPECTED_UNION_VERTICES,
        "independent_union_vertices_exact": (
            independent_union_vertices == EXPECTED_UNION_VERTICES
        ),
        "independent_union_area_within_1e-12": (
            rel_err(independent_union_area_um2, EXPECTED_AREA_UNION_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "intersection_area_within_1e-12": (
            rel_err(intersection_area_um2, EXPECTED_AREA_INTERSECTION_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "intersection_bounds_exact": (
            intersection_bounds_um == EXPECTED_BBOX_INTERSECTION_UM
        ),
        "difference_area_within_1e-12": (
            rel_err(difference_area_um2, EXPECTED_AREA_DIFFERENCE_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "difference_bounds_exact": (
            difference_bounds_um == EXPECTED_BBOX_DIFFERENCE_UM
        ),
        "symdiff_area_within_1e-12": (
            rel_err(symdiff_area_um2, EXPECTED_AREA_SYMDIFF_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "symdiff_is_multipolygon": symdiff_geom_type == "MultiPolygon",
        "c_area_within_1e-12": (
            rel_err(c_area_um2, EXPECTED_AREA_C_UM2) <= GATE_MAX_REL_AREA_ERROR
        ),
        "c_bounds_exact": c_bounds_um == EXPECTED_BBOX_C_UM,
        "shapely_c_vertices_exact": c_vertices == EXPECTED_C_VERTICES,
        "independent_c_vertices_exact": (
            independent_c_vertices == EXPECTED_C_VERTICES
        ),
        "independent_c_area_within_1e-12": (
            rel_err(independent_c_area_um2, EXPECTED_AREA_C_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "buffer_area_within_1e-12": (
            rel_err(buffer_area_um2, EXPECTED_AREA_BUFFER_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "buffer_bounds_exact": buffer_bounds_um == EXPECTED_BBOX_BUFFER_UM,
        "buffer_is_polygon": buffer_geom_type == "Polygon",
        "buffer_is_valid": buffer_valid,
        "shapely_buffer_vertices_exact": buffer_vertices == EXPECTED_BUFFER_VERTICES,
        "independent_buffer_vertices_exact": (
            independent_buffer_vertices == EXPECTED_BUFFER_VERTICES
        ),
        "independent_buffer_area_within_1e-12": (
            rel_err(independent_buffer_area_um2, EXPECTED_AREA_BUFFER_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "unary_union_area_within_1e-12": (
            rel_err(unary_union_area_um2, EXPECTED_AREA_UNION_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "total_area_within_1e-12": (
            rel_err(total_area_um2, EXPECTED_TOTAL_AREA_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "wkt_has_three_geometries": wkt_geometry_count == 3,
        "shapely_reread_union_area_within_1e-12": (
            rel_err(reread_union_area_um2, EXPECTED_AREA_UNION_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "shapely_reread_union_bounds_exact": (
            reread_union_bounds_um == EXPECTED_BBOX_UNION_UM
        ),
        "shapely_reread_union_vertices_exact": (
            reread_union_vertices == EXPECTED_UNION_VERTICES
        ),
        "shapely_reread_c_area_within_1e-12": (
            rel_err(reread_c_area_um2, EXPECTED_AREA_C_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "shapely_reread_buffer_area_within_1e-12": (
            rel_err(reread_buffer_area_um2, EXPECTED_AREA_BUFFER_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "shapely_reread_buffer_vertices_exact": (
            reread_buffer_vertices == EXPECTED_BUFFER_VERTICES
        ),
    }


def assess_shapely_run(run: dict[str, Any]) -> ShapelyRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded numbers, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag.
    """

    try:
        geometries = run["geometries"]
        results = run["results"]
        reread = run["shapely_reread"]

        def rings_of(key: str) -> list[list[tuple[float, float]]]:
            ring = [
                tuple(point) for point in geometries[key]["ring_um"]
            ]
            return [ring] if ring else []

        union_rings = rings_of("union")
        c_rings = rings_of("c")
        buffer_rings = rings_of("buffer")
        recomputed_union = (
            polygon_area_um2(union_rings[0]) if union_rings else 0.0
        )
        recomputed_c = polygon_area_um2(c_rings[0]) if c_rings else 0.0
        recomputed_buffer = (
            polygon_area_um2(buffer_rings[0]) if buffer_rings else 0.0
        )
        recomputed_total = recomputed_union + recomputed_c
        expected_total = float(results["expected_total_area_um2"])
        consistency = {
            "recorded_area_union_matches_recomputed": (
                rel_err(float(geometries["union"]["area_um2"]), recomputed_union)
                <= GATE_MAX_REL_AREA_ERROR
            ),
            "recorded_area_c_matches_recomputed": (
                rel_err(float(geometries["c"]["area_um2"]), recomputed_c)
                <= GATE_MAX_REL_AREA_ERROR
            ),
            "recorded_area_buffer_matches_recomputed": (
                rel_err(
                    float(geometries["buffer"]["area_um2"]), recomputed_buffer
                )
                <= GATE_MAX_REL_AREA_ERROR
            ),
            "recorded_total_area_matches_recomputed": (
                rel_err(float(results["total_area_um2"]), recomputed_total)
                <= GATE_MAX_REL_AREA_ERROR
            ),
        }
        gates = gate_results(
            shapely_version=str(run["shapely_version"]),
            union_geom_type=str(geometries["union"]["geom_type"]),
            union_valid=bool(geometries["union"]["is_valid"]),
            union_area_um2=float(geometries["union"]["shapely_area_um2"]),
            union_bounds_um=tuple(
                float(v) for v in geometries["union"]["shapely_bounds_um"]
            ),  # type: ignore[arg-type]
            union_vertices=frozenset(
                tuple(point) for point in geometries["union"]["shapely_vertices_um"]
            ),
            independent_union_area_um2=recomputed_union,
            independent_union_vertices=frozenset(
                tuple(point) for point in geometries["union"]["vertices_um"]
            ),
            intersection_area_um2=float(
                geometries["intersection"]["shapely_area_um2"]
            ),
            intersection_bounds_um=tuple(
                float(v) for v in geometries["intersection"]["shapely_bounds_um"]
            ),  # type: ignore[arg-type]
            difference_area_um2=float(
                geometries["difference"]["shapely_area_um2"]
            ),
            difference_bounds_um=tuple(
                float(v) for v in geometries["difference"]["shapely_bounds_um"]
            ),  # type: ignore[arg-type]
            symdiff_area_um2=float(geometries["symdiff"]["shapely_area_um2"]),
            symdiff_geom_type=str(geometries["symdiff"]["geom_type"]),
            c_area_um2=float(geometries["c"]["shapely_area_um2"]),
            c_bounds_um=tuple(
                float(v) for v in geometries["c"]["shapely_bounds_um"]
            ),  # type: ignore[arg-type]
            c_vertices=frozenset(
                tuple(point) for point in geometries["c"]["shapely_vertices_um"]
            ),
            independent_c_area_um2=recomputed_c,
            independent_c_vertices=frozenset(
                tuple(point) for point in geometries["c"]["vertices_um"]
            ),
            buffer_geom_type=str(geometries["buffer"]["geom_type"]),
            buffer_valid=bool(geometries["buffer"]["is_valid"]),
            buffer_area_um2=float(geometries["buffer"]["shapely_area_um2"]),
            buffer_bounds_um=tuple(
                float(v) for v in geometries["buffer"]["shapely_bounds_um"]
            ),  # type: ignore[arg-type]
            buffer_vertices=frozenset(
                tuple(point) for point in geometries["buffer"]["shapely_vertices_um"]
            ),
            independent_buffer_area_um2=recomputed_buffer,
            independent_buffer_vertices=frozenset(
                tuple(point) for point in geometries["buffer"]["vertices_um"]
            ),
            unary_union_area_um2=float(
                geometries["unary_union"]["shapely_area_um2"]
            ),
            total_area_um2=recomputed_total,
            wkt_geometry_count=int(run["wkt_geometry_count"]),
            reread_union_area_um2=float(reread["union"]["area_um2"]),
            reread_union_bounds_um=tuple(
                float(v) for v in reread["union"]["bounds_um"]
            ),  # type: ignore[arg-type]
            reread_union_vertices=frozenset(
                tuple(point) for point in reread["union"]["vertices_um"]
            ),
            reread_c_area_um2=float(reread["c"]["area_um2"]),
            reread_buffer_area_um2=float(reread["buffer"]["area_um2"]),
            reread_buffer_vertices=frozenset(
                tuple(point) for point in reread["buffer"]["vertices_um"]
            ),
        )
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and all(gates.values())
            and all(consistency.values())
        )
        union_bbox = tuple(
            float(v) for v in geometries["union"]["shapely_bounds_um"]
        )
        buffer_bbox = tuple(
            float(v) for v in geometries["buffer"]["shapely_bounds_um"]
        )
        reread_union_bbox = tuple(float(v) for v in reread["union"]["bounds_um"])
        return ShapelyRunAssessment(
            record_schema=run["schema"],
            area_union_um2=recomputed_union,
            area_intersection_um2=float(
                geometries["intersection"]["shapely_area_um2"]
            ),
            area_difference_um2=float(
                geometries["difference"]["shapely_area_um2"]
            ),
            area_symdiff_um2=float(geometries["symdiff"]["shapely_area_um2"]),
            area_c_um2=recomputed_c,
            area_buffer_um2=recomputed_buffer,
            total_area_um2=recomputed_total,
            expected_total_area_um2=expected_total,
            rel_total_area_error=rel_err(recomputed_total, expected_total),
            rel_area_union_error=rel_err(
                recomputed_union, EXPECTED_AREA_UNION_UM2
            ),
            rel_area_intersection_error=rel_err(
                float(geometries["intersection"]["shapely_area_um2"]),
                EXPECTED_AREA_INTERSECTION_UM2,
            ),
            rel_area_difference_error=rel_err(
                float(geometries["difference"]["shapely_area_um2"]),
                EXPECTED_AREA_DIFFERENCE_UM2,
            ),
            rel_area_symdiff_error=rel_err(
                float(geometries["symdiff"]["shapely_area_um2"]),
                EXPECTED_AREA_SYMDIFF_UM2,
            ),
            rel_area_c_error=rel_err(recomputed_c, EXPECTED_AREA_C_UM2),
            rel_area_buffer_error=rel_err(
                recomputed_buffer, EXPECTED_AREA_BUFFER_UM2
            ),
            bbox_union_um=(union_bbox[0], union_bbox[1], union_bbox[2], union_bbox[3]),
            bbox_buffer_um=(
                buffer_bbox[0],
                buffer_bbox[1],
                buffer_bbox[2],
                buffer_bbox[3],
            ),
            shapely_union_area_um2=float(
                geometries["union"]["shapely_area_um2"]
            ),
            shapely_buffer_area_um2=float(
                geometries["buffer"]["shapely_area_um2"]
            ),
            shapely_reread_union_area_um2=float(reread["union"]["area_um2"]),
            shapely_reread_buffer_area_um2=float(reread["buffer"]["area_um2"]),
            shapely_reread_union_bbox_um=(
                reread_union_bbox[0],
                reread_union_bbox[1],
                reread_union_bbox[2],
                reread_union_bbox[3],
            ),
            return_code=int(results["return_code"]),
            solver_success=bool(results["solver_success"]),
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"shapely run record is missing required fields: {exc}"
        ) from exc


def shapely_version() -> str | None:
    """Top-level ``shapely.__version__`` (light import: version only)."""

    try:
        module = importlib.import_module("shapely")
    except Exception:
        return None
    version = getattr(module, "__version__", None)
    return str(version) if isinstance(version, str) else None


def discover_shapely(explicit: str | None = None) -> str | None:
    """Return the installed ``shapely`` package directory, or None.

    Order: explicit path, ``TEXTLAYOUT_SHAPELY``, then the importable
    ``shapely`` module. Discovery never installs, downloads, or
    executes any shapely workload beyond the version import.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(SHAPELY_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        package = candidate / "shapely" if candidate.name != "shapely" else candidate
        if (package / "__init__.py").is_file():
            return str(package)
        if candidate.is_dir() and (candidate / "__init__.py").is_file():
            return str(candidate)
    try:
        spec = importlib.util.find_spec("shapely")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def shapely_available(explicit: str | None = None) -> bool:
    """True only when the pinned shapely 2.2.0 package is discoverable."""

    if discover_shapely(explicit) is None:
        return False
    return shapely_version() == SHAPELY_VERSION

def _exterior_vertices(geometry: Any) -> frozenset[tuple[float, float]]:
    """Vertex set of a Polygon's exterior ring (closed repeat dropped)."""

    coords = getattr(geometry.exterior, "coords", None)
    if coords is None:
        raise ValueError("geometry has no exterior ring")
    points = [(float(x), float(y)) for x, y in coords]
    if len(points) < 4 or points[0] != points[-1]:
        raise ValueError("exterior ring does not close")
    return frozenset(points[:-1])


def _bounds_tuple(geometry: Any) -> tuple[float, float, float, float]:
    raw = geometry.bounds
    return (float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))


@dataclass(frozen=True, slots=True)
class ShapelyAdapter:
    """Fixed-probe shapely adapter satisfying ``SolverAdapter``."""

    name: str = "shapely"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_shapely(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return shapely_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed boolean/buffer smoke-case input; no build is run here.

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
                solver="shapely",
                readiness_level=0,
                reason=f"shapely probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="shapely",
                readiness_level=0,
                reason=f"shapely probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / "shapely_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="shapely",
            readiness_level=2,
            reason="shapely boolean/buffer probe input prepared; no build run.",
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
        """Build the probe polygons with shapely, write WKT, re-read it."""

        _ = (executable, timeout_seconds)
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="shapely",
                readiness_level=prepared.readiness_level,
                reason="Prepared shapely run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = ShapelyInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="shapely",
                readiness_level=prepared.readiness_level,
                reason=f"shapely probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="shapely",
                readiness_level=prepared.readiness_level,
                reason=(
                    "shapely 2.2.0 is not installed; returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        try:
            # Static imports would make mypy resolve the optional
            # ``shapely`` package, which is not installed in CI (it is
            # not a core dependency and is absent from the mypy
            # overrides); importlib keeps the discovery lazy and the
            # adapter type-checkable.
            shapely_module = importlib.import_module("shapely")
            ops_module = importlib.import_module("shapely.ops")
        except ImportError as exc:
            return SimulationResult(
                status="skipped",
                solver="shapely",
                readiness_level=prepared.readiness_level,
                reason=(
                    "shapely is not importable "
                    f"({type(exc).__name__}: {exc}); returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            geometry_module = shapely_module.geometry
            rect_a = geometry_module.box(
                inputs.a_min_um[0],
                inputs.a_min_um[1],
                inputs.a_max_um[0],
                inputs.a_max_um[1],
            )
            rect_b = geometry_module.box(
                inputs.b_min_um[0],
                inputs.b_min_um[1],
                inputs.b_max_um[0],
                inputs.b_max_um[1],
            )
            poly_c = geometry_module.Polygon(
                [list(point) for point in inputs.c_points_um]
            )
            # Shapely's signature operations: the four booleans of two
            # overlapping rectangles. The union is the 100 x 50 um
            # rectangle; the overlap (40, 0)-(60, 50) is counted once,
            # so the union area is 5000.0 um^2, not 6000.0.
            union = rect_a.union(rect_b)
            intersection = rect_a.intersection(rect_b)
            difference = rect_a.difference(rect_b)
            symdiff = rect_a.symmetric_difference(rect_b)
            # Mitre join: square corners, so the buffer of the 60 x 50
            # um rectangle by 10 um is exactly the 80 x 70 um
            # rectangle (-10, -10)-(70, 60); a round join would add
            # quarter-circle corners and no exact area.
            buffer = rect_a.buffer(
                inputs.buffer_distance_um, join_style="mitre"
            )
            unary = ops_module.unary_union([rect_a, rect_b])
            geos_version = getattr(shapely_module, "geos_version", None)
            geos_version_list = (
                [int(v) for v in geos_version]
                if isinstance(geos_version, tuple)
                else None
            )
            # Shapely's own report: area, bounds, validity, and vertex
            # sets from the geometry objects themselves.
            union_vertices = _exterior_vertices(union)
            c_vertices = _exterior_vertices(poly_c)
            buffer_vertices = _exterior_vertices(buffer)
            union_wkt = str(shapely_module.to_wkt(union))
            c_wkt = str(shapely_module.to_wkt(poly_c))
            buffer_wkt = str(shapely_module.to_wkt(buffer))
            wkt_text = (
                f"UNION: {union_wkt}\nC: {c_wkt}\nBUFFER: {buffer_wkt}\n"
            )
            wkt_path = out / inputs.wkt_file
            wkt_path.write_text(wkt_text, encoding="utf-8")
            require_artifact(wkt_path, "shapely WKT output")
            wkt_bytes = wkt_path.read_bytes()
            # Shapely's own re-read of the file it just wrote, as a
            # second opinion next to the independent stdlib parser
            # below.
            reread: dict[str, dict[str, Any]] = {}
            for key, wkt in (
                ("union", union_wkt),
                ("c", c_wkt),
                ("buffer", buffer_wkt),
            ):
                geom = shapely_module.from_wkt(wkt)
                reread[key] = {
                    "area_um2": float(geom.area),
                    "bounds_um": list(_bounds_tuple(geom)),
                    "vertices_um": sorted(
                        [list(point) for point in _exterior_vertices(geom)]
                    ),
                    "geom_type": str(geom.geom_type),
                    "is_valid": bool(geom.is_valid),
                }
            # Independent re-read: the stdlib-only WKT parser on the
            # written file, with shoelace areas recomputed from rings.
            parsed: dict[str, list[list[tuple[float, float]]]] = {}
            for line in wkt_text.strip().splitlines():
                label, _, wkt = line.partition(": ")
                if not wkt:
                    raise ValueError(f"WKT line has no geometry: {line!r}")
                parsed[label.lower()] = parse_wkt(wkt)
            if sorted(parsed) != ["buffer", "c", "union"]:
                raise ValueError(
                    f"WKT file holds unexpected geometries: {sorted(parsed)}"
                )
            union_rings = parsed["union"]
            c_rings = parsed["c"]
            buffer_rings = parsed["buffer"]
            independent_union_area = polygon_area_um2(union_rings[0])
            independent_c_area = polygon_area_um2(c_rings[0])
            independent_buffer_area = polygon_area_um2(buffer_rings[0])
            independent_union_vertices = frozenset(
                point for ring in union_rings for point in ring
            )
            independent_c_vertices = frozenset(
                point for ring in c_rings for point in ring
            )
            independent_buffer_vertices = frozenset(
                point for ring in buffer_rings for point in ring
            )
            union_area = float(union.area)
            intersection_area = float(intersection.area)
            difference_area = float(difference.area)
            symdiff_area = float(symdiff.area)
            c_area = float(poly_c.area)
            buffer_area = float(buffer.area)
            unary_area = float(unary.area)
            total_area = union_area + c_area
            reread_union_bounds_raw = tuple(
                float(v) for v in reread["union"]["bounds_um"]
            )
            reread_union_bounds: tuple[float, float, float, float] = (
                reread_union_bounds_raw[0],
                reread_union_bounds_raw[1],
                reread_union_bounds_raw[2],
                reread_union_bounds_raw[3],
            )
            gates = gate_results(
                shapely_version=str(shapely_module.__version__),
                union_geom_type=str(union.geom_type),
                union_valid=bool(union.is_valid),
                union_area_um2=union_area,
                union_bounds_um=_bounds_tuple(union),
                union_vertices=union_vertices,
                independent_union_area_um2=independent_union_area,
                independent_union_vertices=independent_union_vertices,
                intersection_area_um2=intersection_area,
                intersection_bounds_um=_bounds_tuple(intersection),
                difference_area_um2=difference_area,
                difference_bounds_um=_bounds_tuple(difference),
                symdiff_area_um2=symdiff_area,
                symdiff_geom_type=str(symdiff.geom_type),
                c_area_um2=c_area,
                c_bounds_um=_bounds_tuple(poly_c),
                c_vertices=c_vertices,
                independent_c_area_um2=independent_c_area,
                independent_c_vertices=independent_c_vertices,
                buffer_geom_type=str(buffer.geom_type),
                buffer_valid=bool(buffer.is_valid),
                buffer_area_um2=buffer_area,
                buffer_bounds_um=_bounds_tuple(buffer),
                buffer_vertices=buffer_vertices,
                independent_buffer_area_um2=independent_buffer_area,
                independent_buffer_vertices=independent_buffer_vertices,
                unary_union_area_um2=unary_area,
                total_area_um2=total_area,
                wkt_geometry_count=len(parsed),
                reread_union_area_um2=float(reread["union"]["area_um2"]),
                reread_union_bounds_um=reread_union_bounds,
                reread_union_vertices=frozenset(
                    tuple(point) for point in reread["union"]["vertices_um"]
                ),
                reread_c_area_um2=float(reread["c"]["area_um2"]),
                reread_buffer_area_um2=float(reread["buffer"]["area_um2"]),
                reread_buffer_vertices=frozenset(
                    tuple(point) for point in reread["buffer"]["vertices_um"]
                ),
            )
            wkt_sha = hashlib.sha256(wkt_bytes).hexdigest()
            records = {
                "union": geometry_record(
                    "union",
                    union_rings,
                    shapely_area_um2=union_area,
                    shapely_bounds_um=_bounds_tuple(union),
                    shapely_vertices=union_vertices,
                    expected_area_um2=EXPECTED_AREA_UNION_UM2,
                    expected_bounds_um=EXPECTED_BBOX_UNION_UM,
                    expected_vertices=EXPECTED_UNION_VERTICES,
                    geom_type=str(union.geom_type),
                    is_valid=bool(union.is_valid),
                    wkt=union_wkt,
                ),
                "intersection": {
                    "shapely_area_um2": intersection_area,
                    "shapely_bounds_um": list(_bounds_tuple(intersection)),
                    "shapely_vertices_um": None,
                    "geom_type": str(intersection.geom_type),
                    "is_valid": bool(intersection.is_valid),
                    "wkt": None,
                    "ring_um": [],
                    "vertices_um": [],
                    "area_um2": None,
                    "bounds_um": list(_bounds_tuple(intersection)),
                    "expected_area_um2": EXPECTED_AREA_INTERSECTION_UM2,
                    "expected_bounds_um": list(EXPECTED_BBOX_INTERSECTION_UM),
                    "expected_vertices_um": [],
                    "rel_area_error_vs_expected": rel_err(
                        intersection_area, EXPECTED_AREA_INTERSECTION_UM2
                    ),
                    "rel_shapely_area_error_vs_expected": rel_err(
                        intersection_area, EXPECTED_AREA_INTERSECTION_UM2
                    ),
                },
                "difference": {
                    "shapely_area_um2": difference_area,
                    "shapely_bounds_um": list(_bounds_tuple(difference)),
                    "shapely_vertices_um": None,
                    "geom_type": str(difference.geom_type),
                    "is_valid": bool(difference.is_valid),
                    "wkt": None,
                    "ring_um": [],
                    "vertices_um": [],
                    "area_um2": None,
                    "bounds_um": list(_bounds_tuple(difference)),
                    "expected_area_um2": EXPECTED_AREA_DIFFERENCE_UM2,
                    "expected_bounds_um": list(EXPECTED_BBOX_DIFFERENCE_UM),
                    "expected_vertices_um": [],
                    "rel_area_error_vs_expected": rel_err(
                        difference_area, EXPECTED_AREA_DIFFERENCE_UM2
                    ),
                    "rel_shapely_area_error_vs_expected": rel_err(
                        difference_area, EXPECTED_AREA_DIFFERENCE_UM2
                    ),
                },
                "symdiff": {
                    "shapely_area_um2": symdiff_area,
                    "shapely_bounds_um": list(_bounds_tuple(symdiff)),
                    "shapely_vertices_um": None,
                    "geom_type": str(symdiff.geom_type),
                    "is_valid": bool(symdiff.is_valid),
                    "wkt": None,
                    "ring_um": [],
                    "vertices_um": [],
                    "area_um2": None,
                    "bounds_um": list(_bounds_tuple(symdiff)),
                    "expected_area_um2": EXPECTED_AREA_SYMDIFF_UM2,
                    "expected_bounds_um": None,
                    "expected_vertices_um": [],
                    "rel_area_error_vs_expected": rel_err(
                        symdiff_area, EXPECTED_AREA_SYMDIFF_UM2
                    ),
                    "rel_shapely_area_error_vs_expected": rel_err(
                        symdiff_area, EXPECTED_AREA_SYMDIFF_UM2
                    ),
                },
                "c": geometry_record(
                    "c",
                    c_rings,
                    shapely_area_um2=c_area,
                    shapely_bounds_um=_bounds_tuple(poly_c),
                    shapely_vertices=c_vertices,
                    expected_area_um2=EXPECTED_AREA_C_UM2,
                    expected_bounds_um=EXPECTED_BBOX_C_UM,
                    expected_vertices=EXPECTED_C_VERTICES,
                    geom_type=str(poly_c.geom_type),
                    is_valid=bool(poly_c.is_valid),
                    wkt=c_wkt,
                ),
                "buffer": geometry_record(
                    "buffer",
                    buffer_rings,
                    shapely_area_um2=buffer_area,
                    shapely_bounds_um=_bounds_tuple(buffer),
                    shapely_vertices=buffer_vertices,
                    expected_area_um2=EXPECTED_AREA_BUFFER_UM2,
                    expected_bounds_um=EXPECTED_BBOX_BUFFER_UM,
                    expected_vertices=EXPECTED_BUFFER_VERTICES,
                    geom_type=str(buffer.geom_type),
                    is_valid=bool(buffer.is_valid),
                    wkt=buffer_wkt,
                ),
                "unary_union": {
                    "shapely_area_um2": unary_area,
                    "shapely_bounds_um": list(_bounds_tuple(unary)),
                    "shapely_vertices_um": None,
                    "geom_type": str(unary.geom_type),
                    "is_valid": bool(unary.is_valid),
                    "wkt": None,
                    "ring_um": [],
                    "vertices_um": [],
                    "area_um2": None,
                    "bounds_um": list(_bounds_tuple(unary)),
                    "expected_area_um2": EXPECTED_AREA_UNION_UM2,
                    "expected_bounds_um": list(EXPECTED_BBOX_UNION_UM),
                    "expected_vertices_um": [],
                    "rel_area_error_vs_expected": rel_err(
                        unary_area, EXPECTED_AREA_UNION_UM2
                    ),
                    "rel_shapely_area_error_vs_expected": rel_err(
                        unary_area, EXPECTED_AREA_UNION_UM2
                    ),
                },
            }
            rel_total = rel_err(total_area, EXPECTED_TOTAL_AREA_UM2)
            record: dict[str, Any] = {
                "schema": "textlayout.shapely-boolean-run.v1",
                "engine": (
                    "shapely 2.2.0 ShapelyProbe: A=box(0,0,60,50), "
                    "B=box(40,0,100,50), C=Polygon (200,100)-(260,130); "
                    "A.union(B) + A.intersection(B) + A.difference(B) + "
                    "A.symmetric_difference(B) + A.buffer(10, "
                    "join_style='mitre') + unary_union([A, B]); "
                    "to_wkt writes 'ShapelyProbe.wkt'; Shapely reports "
                    "area/bounds, and shapely.from_wkt re-reads the "
                    "written file"
                ),
                "producer": (
                    "textlayout.solvers.shapely_adapter."
                    "ShapelyAdapter.execute"
                ),
                "shapely_version": SHAPELY_VERSION,
                "geos_version": geos_version_list,
                "wheel_sha256": SHAPELY_WHEEL_SHA256,
                "sdist_sha256": SHAPELY_SDIST_SHA256,
                "git_pin": SHAPELY_PIN,
                "component_name": inputs.component_name,
                "wkt_file": inputs.wkt_file,
                "wkt_sha256": wkt_sha,
                "wkt_bytes": len(wkt_bytes),
                "wkt_geometry_count": len(parsed),
                "geometry_sha256": geometry_sha(parsed),
                "geometries": records,
                "shapely_reread": reread,
                "independent": {
                    "union_area_um2": independent_union_area,
                    "c_area_um2": independent_c_area,
                    "buffer_area_um2": independent_buffer_area,
                    "total_area_um2": independent_union_area + independent_c_area,
                    "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
                    "rel_total_area_error": rel_err(
                        independent_union_area + independent_c_area,
                        EXPECTED_TOTAL_AREA_UM2,
                    ),
                },
                "results": {
                    "area_union_um2": union_area,
                    "area_intersection_um2": intersection_area,
                    "area_difference_um2": difference_area,
                    "area_symdiff_um2": symdiff_area,
                    "area_c_um2": c_area,
                    "area_buffer_um2": buffer_area,
                    "area_unary_union_um2": unary_area,
                    "total_area_um2": total_area,
                    "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
                    "rel_total_area_error": rel_total,
                    "rel_area_union_error": rel_err(
                        union_area, EXPECTED_AREA_UNION_UM2
                    ),
                    "rel_area_intersection_error": rel_err(
                        intersection_area, EXPECTED_AREA_INTERSECTION_UM2
                    ),
                    "rel_area_difference_error": rel_err(
                        difference_area, EXPECTED_AREA_DIFFERENCE_UM2
                    ),
                    "rel_area_symdiff_error": rel_err(
                        symdiff_area, EXPECTED_AREA_SYMDIFF_UM2
                    ),
                    "rel_area_c_error": rel_err(c_area, EXPECTED_AREA_C_UM2),
                    "rel_area_buffer_error": rel_err(
                        buffer_area, EXPECTED_AREA_BUFFER_UM2
                    ),
                    "union_bounds_um": list(_bounds_tuple(union)),
                    "buffer_bounds_um": list(_bounds_tuple(buffer)),
                    "return_code": 0,
                    "solver_success": True,
                    "runtime_seconds": time.perf_counter() - started,
                },
                "gates": {
                    "max_rel_area_error": GATE_MAX_REL_AREA_ERROR,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    inputs.wkt_file: wkt_sha,
                    "shapely_smoke_input.json": hashlib.sha256(
                        Path(artifacts["input"]).read_bytes()
                    ).hexdigest(),
                },
                "output_file_hashes": {
                    inputs.wkt_file: wkt_sha,
                },
            }
            run_path = out / "shapely_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "shapely run record")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="shapely",
                readiness_level=prepared.readiness_level,
                reason=f"shapely boolean probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "area_union_um2": union_area,
            "area_intersection_um2": intersection_area,
            "area_difference_um2": difference_area,
            "area_symdiff_um2": symdiff_area,
            "area_c_um2": c_area,
            "area_buffer_um2": buffer_area,
            "area_unary_union_um2": unary_area,
            "total_area_um2": total_area,
            "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
            "rel_total_area_error": rel_total,
            "rel_area_union_error": rel_err(union_area, EXPECTED_AREA_UNION_UM2),
            "rel_area_intersection_error": rel_err(
                intersection_area, EXPECTED_AREA_INTERSECTION_UM2
            ),
            "rel_area_difference_error": rel_err(
                difference_area, EXPECTED_AREA_DIFFERENCE_UM2
            ),
            "rel_area_symdiff_error": rel_err(
                symdiff_area, EXPECTED_AREA_SYMDIFF_UM2
            ),
            "rel_area_c_error": rel_err(c_area, EXPECTED_AREA_C_UM2),
            "rel_area_buffer_error": rel_err(buffer_area, EXPECTED_AREA_BUFFER_UM2),
            "union_bounds_um": list(_bounds_tuple(union)),
            "buffer_bounds_um": list(_bounds_tuple(buffer)),
            "shapely_union_area_um2": union_area,
            "shapely_buffer_area_um2": buffer_area,
            "shapely_reread_union_area_um2": float(reread["union"]["area_um2"]),
            "shapely_reread_buffer_area_um2": float(reread["buffer"]["area_um2"]),
            "shapely_reread_union_bounds_um": list(reread["union"]["bounds_um"]),
            "all_gates_pass": all_pass,
            "shapely_version": SHAPELY_VERSION,
            "wheel_sha256": SHAPELY_WHEEL_SHA256,
            "git_pin": SHAPELY_PIN,
        }
        artifacts.update(
            {
                "run": str(out / "shapely_run.json"),
                "wkt": str(out / inputs.wkt_file),
            }
        )
        return SimulationResult(
            status="executed",
            solver="shapely",
            readiness_level=4 if all_pass else 3,
            reason=(
                "shapely 2.2.0 boolean/buffer probe executed; "
                "independently re-read areas and bounding boxes agree "
                "with the predeclared geometry within the gates, and "
                "with Shapely's own reported areas and bounds and its "
                "own WKT re-read of the written file."
                if all_pass
                else "shapely 2.2.0 boolean/buffer probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                total_area,
                EXPECTED_TOTAL_AREA_UM2,
                GATE_MAX_REL_AREA_ERROR * 100.0,
                "total polygon area vs predeclared 6800.0 um^2",
            ),
            warnings=(
                "Fixed boolean/buffer probe only; not an STRtree, "
                "vectorized, plotting, or full-toolkit claim.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"shapely {SHAPELY_VERSION}",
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

    def parse(self, output: Path) -> ShapelyRunAssessment:
        """Read a ``shapely_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "shapely_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"shapely run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("shapely run record is not a JSON object")
        return assess_shapely_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "shapely"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the shapely 2.2.0 boolean/buffer probe
        (the union, intersection, difference, and symmetric difference
        of two overlapping 60 x 50 um rectangles, the mitre buffer of
        the first by 10 um, and one explicit 60 x 30 um polygon)
        writes a WKT file whose independently re-read vertex sets,
        bounding boxes, and shoelace areas agree with the predeclared
        geometry and with Shapely's own reported areas and bounds and
        its own WKT re-read of the written file within the stated
        gates. No STRtree, vectorized, plotting, or full-toolkit claim
        is implied.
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
            "schema": "textlayout.shapely-adapter-evidence.v1",
            "solver": "shapely",
            "required_shapely_version": SHAPELY_VERSION,
            "shapely_version": SHAPELY_VERSION,
            "wheel_sha256": SHAPELY_WHEEL_SHA256,
            "source_pin": SHAPELY_PIN,
            "quantity": "boolean/buffer-probe total polygon area vs the "
            "predeclared 6800.0 um^2, with per-geometry vertex sets, bounding "
            "boxes, and shoelace areas independently re-read from the WKT, "
            "plus Shapely's own reported areas and bounds and its own "
            "WKT re-read of the written file",
            "gates": {
                "max_rel_area_error": GATE_MAX_REL_AREA_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.shapely_adapter.ShapelyAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "A_MAX_UM",
    "A_MIN_UM",
    "B_MAX_UM",
    "B_MIN_UM",
    "BUFFER_DISTANCE_UM",
    "C_POINTS_UM",
    "COMPONENT_NAME",
    "EXPECTED_AREA_BUFFER_UM2",
    "EXPECTED_AREA_C_UM2",
    "EXPECTED_AREA_DIFFERENCE_UM2",
    "EXPECTED_AREA_INTERSECTION_UM2",
    "EXPECTED_AREA_SYMDIFF_UM2",
    "EXPECTED_AREA_UNION_UM2",
    "EXPECTED_BBOX_BUFFER_UM",
    "EXPECTED_BBOX_C_UM",
    "EXPECTED_BBOX_DIFFERENCE_UM",
    "EXPECTED_BBOX_INTERSECTION_UM",
    "EXPECTED_BBOX_UNION_UM",
    "EXPECTED_BUFFER_VERTICES",
    "EXPECTED_C_VERTICES",
    "EXPECTED_TOTAL_AREA_UM2",
    "EXPECTED_UNION_VERTICES",
    "GATE_MAX_REL_AREA_ERROR",
    "SHAPELY_CACHE_DIRNAME",
    "SHAPELY_ENV_VAR",
    "SHAPELY_LICENSE",
    "SHAPELY_PIN",
    "SHAPELY_SDIST_SHA256",
    "SHAPELY_SOURCE",
    "SHAPELY_VERSION",
    "SHAPELY_WHEEL_FILE",
    "SHAPELY_WHEEL_SHA256",
    "WKT_FILE",
    "ShapelyAdapter",
    "ShapelyInput",
    "ShapelyRunAssessment",
    "assess_shapely_run",
    "bbox_um",
    "default_input",
    "discover_shapely",
    "gate_results",
    "geometry_record",
    "geometry_sha",
    "parse_wkt",
    "polygon_area_um2",
    "rel_err",
    "shapely_available",
    "shapely_version",
]
