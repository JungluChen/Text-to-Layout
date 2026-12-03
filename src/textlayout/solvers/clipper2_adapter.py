"""Typed Clipper2 adapter: integer-grid polygon boolean/offset probe.

Clipper2 (``github.com/AngusJohnson/Clipper2``) is the open-source,
Boost-licensed (BSL-1.0) C++ library for polygon clipping, offsetting,
and triangulation. It works on integer coordinates (int64 paths), which
is what makes its booleans exact: there is no floating-point
robustness question at all. Unlike #036 Shapely -- a general-purpose
floating-point geometry engine on GEOS -- Clipper2 is a dedicated
integer-grid clipping core, and its offsetting (``InflatePaths`` /
``ClipperOffset``) is its signature strength. This adapter drives
Clipper2 itself through its Python binding ``pyclipper2``
(``github.com/olly-writes-code/pyclipper2``, MIT-licensed), which
vendors Clipper2 1.5.4 as a submodule and exposes it via nanobind:
``pyclipper2.union`` / ``intersection`` / ``difference`` / ``xor_``
do the booleans, ``pyclipper2.inflate_paths`` with a mitre join does
the offset, and ``pyclipper2.area`` / ``point_in_polygon`` report on
the results.

The bounded scope is the one deterministic geometry surface that can
be executed on this machine and checked against predeclared truth
with an independent re-read: build two overlapping 60 x 50 um
rectangles A and B and one explicit 60 x 30 um polygon C on a 1000
units-per-um integer grid, compute the union, intersection,
difference, and symmetric difference (xor) of A and B, the mitre
offset of A by 10 um, and point-in-polygon probes inside and outside
A; write the union, C, and offset as plain-text paths
(``Clipper2Probe.txt``); and compare the independently re-read
vertex sets, bounding boxes, and shoelace areas against the
predeclared truth, against pyclipper2's own reported areas and
bounds, and against pyclipper2's own ``area`` re-read of the written
file. Clipper2's union output keeps collinear vertices on straight
edges (the 100 x 50 um union ring has six vertices, not four), so
vertex-set comparison is done after dropping exactly-collinear
middle points -- the normalisation is documented, deterministic,
and applied identically to both sides. No RectClip, Minkowski sum,
triangulation, variable offset, C#/Delphi surface, or full-toolkit
claim is covered.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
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

CLIPPER2_SOURCE = "https://github.com/AngusJohnson/Clipper2"
PYCLIPPER2_SOURCE = "https://github.com/olly-writes-code/pyclipper2"
#: Pinned binding: pyclipper2 0.0.8, the latest release at review
#: time (PyPI sdist 2025-11-24; GitHub tag ``v0.0.8``). pyclipper2
#: is not a core dependency of this repository (it is absent from
#: ``pyproject.toml`` / ``uv.lock``), so the adapter's exact-version
#: gate means the live test skips in CI (never fails) and executes
#: wherever the pinned isolated install is present.
PYCLIPPER2_VERSION = "0.0.8"
#: GitHub tag ``v0.0.8`` (tagged 2025-11-24) peeled to its commit.
PYCLIPPER2_PIN = "1bdedbec9051301ec97484d37965946421775530"
#: PyPI sdist ``pyclipper2-0.0.8.tar.gz`` (640,375 bytes), the pinned
#: install artifact. pyclipper2 publishes no Linux wheel for this
#: version (its README warns wheels exist only for Python 3.13 on
#: ARM Macs), so the sdist is built from source in the isolated venv
#: (meson-python backend; the locally built wheel is recorded in the
#: install evidence, not pinned -- a rebuild is deterministic input,
#: the sdist hash is the pin).
PYCLIPPER2_SDIST_SHA256 = (
    "bd0100e5179bc3c6d3c538c073d456468f611f75ba5228f3fd8bfb1d0aa98553"
)
#: Clipper2 engine vendored inside the pyclipper2 0.0.8 sdist
#: (``external/clipper2``, ``CLIPPER2_VERSION`` in
#: ``clipper.version.h``; upstream tag ``Clipper2_1.5.4``).
CLIPPER2_VERSION = "1.5.4"
#: GitHub tag ``Clipper2_1.5.4`` (tagged 2025-06-06) peeled to its commit.
CLIPPER2_PIN = "ef88ee97c0e759792e43a2b2d8072def6c9244e8"
#: Upstream Clipper2 latest at review time (release 2025-12-19).
#: The binding vendors 1.5.4, not 2.0.1; the gap is recorded here
#: and in ``docs/integrations/clipper2.md`` rather than silently
#: upgraded, and a binding release vendoring 2.0.1 is remaining scope.
CLIPPER2_UPSTREAM_TAG = "Clipper2_2.0.1"
CLIPPER2_UPSTREAM_PIN = "21ebba05db8894f0c7217ad35ea518080f324946"
CLIPPER2_LICENSE = "BSL-1.0"
PYCLIPPER2_LICENSE = "MIT"
CLIPPER2_ENV_VAR = "TEXTLAYOUT_CLIPPER2"
CLIPPER2_CACHE_DIRNAME = "textlayout-clipper2"

#: Integer grid: 1 um = 1000 Clipper2 int64 units. Every smoke-case
#: coordinate is an exact integer on this grid, so every area is
#: exact and every comparison is exact, not approximate.
SCALE_UNITS_PER_UM = 1000

#: Fixed smoke case: A is the 60 x 50 um rectangle (0, 0)-(60, 50);
#: B is the 60 x 50 um rectangle (40, 0)-(100, 50); C is the explicit
#: 60 x 30 um polygon (200, 100)-(260, 130). The union of A and B is
#: the 100 x 50 um rectangle (the 20 x 50 um overlap counted once);
#: the intersection is (40, 0)-(60, 50); A minus B is (0, 0)-(40, 50);
#: the symmetric difference is the two 40 x 50 um side pieces; the
#: mitre offset of A by 10 um is the 80 x 70 um rectangle
#: (-10, -10)-(70, 60).
COMPONENT_NAME = "Clipper2Probe"
TXT_FILE = "Clipper2Probe.txt"
A_MIN_UM = (0.0, 0.0)
A_MAX_UM = (60.0, 50.0)
B_MIN_UM = (40.0, 0.0)
B_MAX_UM = (100.0, 50.0)
C_POINTS_UM = ((200.0, 100.0), (260.0, 100.0), (260.0, 130.0), (200.0, 130.0))
BUFFER_DISTANCE_UM = 10.0
EXPECTED_AREA_UNION_UM2 = 5000.0
EXPECTED_AREA_INTERSECTION_UM2 = 1000.0
EXPECTED_AREA_DIFFERENCE_UM2 = 2000.0
EXPECTED_AREA_XOR_UM2 = 4000.0
EXPECTED_AREA_XOR_PIECE_UM2 = 2000.0
EXPECTED_AREA_C_UM2 = 1800.0
EXPECTED_AREA_BUFFER_UM2 = 5600.0
EXPECTED_TOTAL_AREA_UM2 = EXPECTED_AREA_UNION_UM2 + EXPECTED_AREA_C_UM2
EXPECTED_BBOX_UNION_UM = (0.0, 0.0, 100.0, 50.0)
EXPECTED_BBOX_INTERSECTION_UM = (40.0, 0.0, 60.0, 50.0)
EXPECTED_BBOX_DIFFERENCE_UM = (0.0, 0.0, 40.0, 50.0)
EXPECTED_BBOX_C_UM = (200.0, 100.0, 260.0, 130.0)
EXPECTED_BBOX_BUFFER_UM = (-10.0, -10.0, 70.0, 60.0)

#: Expected geometry as vertex sets, after collinear-point
#: normalisation (the raw Clipper2 union ring carries the extra
#: collinear vertices (40, 50) and (60, 0) on its straight edges).
EXPECTED_UNION_VERTICES = frozenset(
    {(0.0, 0.0), (100.0, 0.0), (100.0, 50.0), (0.0, 50.0)}
)
EXPECTED_C_VERTICES = frozenset(
    {(200.0, 100.0), (260.0, 100.0), (260.0, 130.0), (200.0, 130.0)}
)
EXPECTED_BUFFER_VERTICES = frozenset(
    {(-10.0, -10.0), (70.0, -10.0), (70.0, 60.0), (-10.0, 60.0)}
)
#: The raw union ring as Clipper2 returns it, collinear vertices
#: included, in the order observed on this machine. The adapter
#: never asserts this order -- it is recorded only so the run record
#: shows exactly what the engine emitted.
EXPECTED_UNION_RAW_RING_UM = (
    (60.0, 0.0),
    (100.0, 0.0),
    (100.0, 50.0),
    (40.0, 50.0),
    (0.0, 50.0),
    (0.0, 0.0),
)

#: Acceptance gates, set after the isolated 0.0.8 run on this machine
#: (see ``docs/integrations/clipper2.md``). Every observed error is
#: exactly 0.0 (integer grid, exact areas); the 1e-12 gates sit far
#: above that while still rejecting a wrong geometry, case, or install.
GATE_MAX_REL_AREA_ERROR = 1e-12


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(value)


class Clipper2Input(BaseModel):
    """Explicit inputs for the fixed boolean/offset smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    pyclipper2_version: str = Field(
        default=PYCLIPPER2_VERSION, pattern=r"^0\.0\.8$"
    )
    sdist_sha256: str = Field(
        default=PYCLIPPER2_SDIST_SHA256, min_length=64, max_length=64
    )
    git_pin: str = Field(default=PYCLIPPER2_PIN, pattern=r"^[0-9a-f]{40}$")
    clipper2_version: str = Field(default=CLIPPER2_VERSION, pattern=r"^1\.5\.4$")
    clipper2_pin: str = Field(default=CLIPPER2_PIN, pattern=r"^[0-9a-f]{40}$")
    clipper2_upstream_tag: str = Field(default=CLIPPER2_UPSTREAM_TAG)
    clipper2_upstream_pin: str = Field(
        default=CLIPPER2_UPSTREAM_PIN, pattern=r"^[0-9a-f]{40}$"
    )
    scale_units_per_um: int = Field(default=SCALE_UNITS_PER_UM, gt=0)
    component_name: str = Field(default=COMPONENT_NAME)
    txt_file: str = Field(default=TXT_FILE)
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
    expected_area_xor_um2: float = Field(default=EXPECTED_AREA_XOR_UM2, gt=0)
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
            "Clipper2Probe: A=(0,0)-(60,50), B=(40,0)-(100,50), "
            "C=Polygon (200,100)-(260,130) on a 1000 units/um grid; "
            "union([A, B]) + intersection([A], [B]) + "
            "difference([A], [B]) + xor_([A], [B]) + "
            "inflate_paths([A], 10 um, MITER, POLYGON) + "
            "point_in_polygon probes; plain-text paths write "
            "'Clipper2Probe.txt'; pyclipper2 reports area/bounds, and "
            "pyclipper2.area re-reads the written file"
        )
    )


class Clipper2RunAssessment(BaseModel):
    """Strict reading of a ``clipper2_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.clipper2-boolean-run\.v1$",
    )
    area_union_um2: float = Field(gt=0)
    area_intersection_um2: float = Field(gt=0)
    area_difference_um2: float = Field(gt=0)
    area_xor_um2: float = Field(gt=0)
    area_c_um2: float = Field(gt=0)
    area_buffer_um2: float = Field(gt=0)
    total_area_um2: float = Field(gt=0)
    expected_total_area_um2: float = Field(gt=0)
    rel_total_area_error: float = Field(ge=0)
    rel_area_union_error: float = Field(ge=0)
    rel_area_intersection_error: float = Field(ge=0)
    rel_area_difference_error: float = Field(ge=0)
    rel_area_xor_error: float = Field(ge=0)
    rel_area_c_error: float = Field(ge=0)
    rel_area_buffer_error: float = Field(ge=0)
    bbox_union_um: tuple[float, float, float, float]
    bbox_buffer_um: tuple[float, float, float, float]
    clipper2_union_area_um2: float = Field(gt=0)
    clipper2_buffer_area_um2: float = Field(gt=0)
    clipper2_reread_union_area_um2: float = Field(gt=0)
    clipper2_reread_buffer_area_um2: float = Field(gt=0)
    clipper2_reread_union_bbox_um: tuple[float, float, float, float]
    xor_path_count: int = Field(gt=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> Clipper2Input:
    """The one predeclared smoke case, from the module-level truth."""

    return Clipper2Input()


# --- Plain-text path reading (stdlib only) ---------------------------------


def parse_probe_txt(text: str) -> dict[str, list[tuple[float, float]]]:
    """Parse a ``Clipper2Probe.txt`` into one ring per labelled line.

    Each line is ``LABEL: x,y x,y ...`` in um. Clipper2 paths are not
    closed (the first point is not repeated), so no closure repeat is
    expected or required; a line with fewer than three points, a
    malformed coordinate, or an unknown label is a hard failure, so a
    changed writer cannot silently pass.
    """

    parsed: dict[str, list[tuple[float, float]]] = {}
    for line in text.strip().splitlines():
        label, sep, rest = line.partition(": ")
        if not sep or label not in ("UNION", "C", "BUFFER"):
            raise ValueError(f"unexpected probe line: {line!r}")
        if label in parsed:
            raise ValueError(f"duplicate probe line: {label}")
        points: list[tuple[float, float]] = []
        for pair in rest.split():
            fields = pair.split(",")
            if len(fields) != 2:
                raise ValueError(f"malformed probe coordinate: {pair!r}")
            points.append((float(fields[0]), float(fields[1])))
        if len(points) < 3:
            raise ValueError(f"probe ring has too few points: {label}")
        parsed[label] = points
    if sorted(parsed) != ["BUFFER", "C", "UNION"]:
        raise ValueError(f"probe file holds unexpected geometries: {sorted(parsed)}")
    return parsed


def normalize_ring(ring: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Drop exactly-collinear middle points from a ring.

    Clipper2 keeps collinear vertices on straight edges (its union of
    two rectangles carries the seam vertices on the top and bottom
    edges). They change no area and no bounding box, but they would
    defeat a vertex-set comparison, so they are removed here -- by an
    exact integer-arithmetic test (cross product == 0 and the middle
    point between its neighbours), applied identically to the
    engine-reported ring and to the independently re-read ring.
    """

    if len(ring) <= 3:
        return list(ring)
    kept: list[tuple[float, float]] = []
    n = len(ring)
    for i, point in enumerate(ring):
        prev_point = ring[(i - 1) % n]
        next_point = ring[(i + 1) % n]
        cross = (
            (point[0] - prev_point[0]) * (next_point[1] - prev_point[1])
            - (point[1] - prev_point[1]) * (next_point[0] - prev_point[0])
        )
        between = (
            min(prev_point[0], next_point[0]) <= point[0]
            <= max(prev_point[0], next_point[0])
            and min(prev_point[1], next_point[1]) <= point[1]
            <= max(prev_point[1], next_point[1])
        )
        if cross == 0.0 and between:
            continue
        kept.append(point)
    return kept if len(kept) >= 3 else list(ring)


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
    clipper2_area_um2: float,
    clipper2_bounds_um: tuple[float, float, float, float],
    clipper2_vertices: frozenset[tuple[float, float]] | None,
    expected_area_um2: float,
    expected_bounds_um: tuple[float, float, float, float],
    expected_vertices: frozenset[tuple[float, float]],
    txt: str | None,
) -> dict[str, Any]:
    """One geometry's record: Clipper2's numbers next to the re-read ones.

    The authoritative comparison here is the independent stdlib
    re-read against the predeclared truth; the Clipper2 totals are
    compared against the re-read totals in the gates. Areas are
    recomputed from the recorded ring in the assessment, never trusted
    from the record's own area fields.
    """

    ring = rings[0] if rings else []
    area_um2 = polygon_area_um2(ring) if ring else 0.0
    return {
        "clipper2_area_um2": clipper2_area_um2,
        "clipper2_bounds_um": list(clipper2_bounds_um),
        "clipper2_vertices_um": (
            sorted([list(point) for point in clipper2_vertices])
            if clipper2_vertices is not None
            else None
        ),
        "txt": txt,
        # Ring order as read from the file (the sorted vertex set
        # cannot reproduce the shoelace area); the assessment
        # recomputes areas from this ring, never from recorded areas.
        "ring_um": [list(point) for point in ring],
        "vertices_um": sorted(
            [list(point) for point in set(normalize_ring(ring))]
        ),
        "area_um2": area_um2,
        "bounds_um": list(bbox_um(rings)) if rings else None,
        "expected_area_um2": expected_area_um2,
        "expected_bounds_um": list(expected_bounds_um),
        "expected_vertices_um": sorted([list(point) for point in expected_vertices]),
        "rel_area_error_vs_expected": rel_err(area_um2, expected_area_um2),
        "rel_clipper2_area_error_vs_expected": rel_err(
            clipper2_area_um2, expected_area_um2
        ),
    }


def gate_results(
    *,
    pyclipper2_version: str,
    clipper2_version: str,
    union_area_um2: float,
    union_bounds_um: tuple[float, float, float, float],
    union_vertices: frozenset[tuple[float, float]],
    independent_union_area_um2: float,
    independent_union_vertices: frozenset[tuple[float, float]],
    intersection_area_um2: float,
    intersection_bounds_um: tuple[float, float, float, float],
    difference_area_um2: float,
    difference_bounds_um: tuple[float, float, float, float],
    xor_area_um2: float,
    xor_path_count: int,
    xor_piece_areas_um2: list[float],
    c_area_um2: float,
    c_bounds_um: tuple[float, float, float, float],
    c_vertices: frozenset[tuple[float, float]],
    independent_c_area_um2: float,
    independent_c_vertices: frozenset[tuple[float, float]],
    buffer_area_um2: float,
    buffer_bounds_um: tuple[float, float, float, float],
    buffer_vertices: frozenset[tuple[float, float]],
    independent_buffer_area_um2: float,
    independent_buffer_vertices: frozenset[tuple[float, float]],
    pip_inside: str,
    pip_outside: str,
    total_area_um2: float,
    txt_geometry_count: int,
    reread_union_area_um2: float,
    reread_union_bounds_um: tuple[float, float, float, float],
    reread_union_vertices: frozenset[tuple[float, float]],
    reread_c_area_um2: float,
    reread_buffer_area_um2: float,
    reread_buffer_vertices: frozenset[tuple[float, float]],
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    return {
        "pyclipper2_version_is_0.0.8": pyclipper2_version == PYCLIPPER2_VERSION,
        "clipper2_engine_version_is_1.5.4": clipper2_version == CLIPPER2_VERSION,
        "union_area_within_1e-12": (
            rel_err(union_area_um2, EXPECTED_AREA_UNION_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "union_bounds_exact": union_bounds_um == EXPECTED_BBOX_UNION_UM,
        "clipper2_union_vertices_exact": union_vertices == EXPECTED_UNION_VERTICES,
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
        "xor_area_within_1e-12": (
            rel_err(xor_area_um2, EXPECTED_AREA_XOR_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "xor_is_two_paths": xor_path_count == 2,
        "xor_pieces_are_2000_each": (
            sorted(xor_piece_areas_um2) == [EXPECTED_AREA_XOR_PIECE_UM2] * 2
        ),
        "c_area_within_1e-12": (
            rel_err(c_area_um2, EXPECTED_AREA_C_UM2) <= GATE_MAX_REL_AREA_ERROR
        ),
        "c_bounds_exact": c_bounds_um == EXPECTED_BBOX_C_UM,
        "clipper2_c_vertices_exact": c_vertices == EXPECTED_C_VERTICES,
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
        "clipper2_buffer_vertices_exact": (
            buffer_vertices == EXPECTED_BUFFER_VERTICES
        ),
        "independent_buffer_vertices_exact": (
            independent_buffer_vertices == EXPECTED_BUFFER_VERTICES
        ),
        "independent_buffer_area_within_1e-12": (
            rel_err(independent_buffer_area_um2, EXPECTED_AREA_BUFFER_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "point_in_polygon_inside": pip_inside == "IS_INSIDE",
        "point_in_polygon_outside": pip_outside == "IS_OUTSIDE",
        "total_area_within_1e-12": (
            rel_err(total_area_um2, EXPECTED_TOTAL_AREA_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "txt_has_three_geometries": txt_geometry_count == 3,
        "clipper2_reread_union_area_within_1e-12": (
            rel_err(reread_union_area_um2, EXPECTED_AREA_UNION_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "clipper2_reread_union_bounds_exact": (
            reread_union_bounds_um == EXPECTED_BBOX_UNION_UM
        ),
        "clipper2_reread_union_vertices_exact": (
            reread_union_vertices == EXPECTED_UNION_VERTICES
        ),
        "clipper2_reread_c_area_within_1e-12": (
            rel_err(reread_c_area_um2, EXPECTED_AREA_C_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "clipper2_reread_buffer_area_within_1e-12": (
            rel_err(reread_buffer_area_um2, EXPECTED_AREA_BUFFER_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "clipper2_reread_buffer_vertices_exact": (
            reread_buffer_vertices == EXPECTED_BUFFER_VERTICES
        ),
    }


def assess_clipper2_run(run: dict[str, Any]) -> Clipper2RunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded numbers, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag.
    """

    try:
        geometries = run["geometries"]
        results = run["results"]
        reread = run["clipper2_reread"]

        def rings_of(key: str) -> list[list[tuple[float, float]]]:
            ring = [tuple(point) for point in geometries[key]["ring_um"]]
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
            pyclipper2_version=str(run["pyclipper2_version"]),
            clipper2_version=str(run["clipper2_version"]),
            union_area_um2=float(geometries["union"]["clipper2_area_um2"]),
            union_bounds_um=tuple(
                float(v) for v in geometries["union"]["clipper2_bounds_um"]
            ),  # type: ignore[arg-type]
            union_vertices=frozenset(
                tuple(point)
                for point in geometries["union"]["clipper2_vertices_um"]
            ),
            independent_union_area_um2=recomputed_union,
            independent_union_vertices=frozenset(
                tuple(point) for point in geometries["union"]["vertices_um"]
            ),
            intersection_area_um2=float(
                geometries["intersection"]["clipper2_area_um2"]
            ),
            intersection_bounds_um=tuple(
                float(v) for v in geometries["intersection"]["clipper2_bounds_um"]
            ),  # type: ignore[arg-type]
            difference_area_um2=float(
                geometries["difference"]["clipper2_area_um2"]
            ),
            difference_bounds_um=tuple(
                float(v) for v in geometries["difference"]["clipper2_bounds_um"]
            ),  # type: ignore[arg-type]
            xor_area_um2=float(geometries["xor"]["clipper2_area_um2"]),
            xor_path_count=int(geometries["xor"]["path_count"]),
            xor_piece_areas_um2=[
                float(v) for v in geometries["xor"]["piece_areas_um2"]
            ],
            c_area_um2=float(geometries["c"]["clipper2_area_um2"]),
            c_bounds_um=tuple(
                float(v) for v in geometries["c"]["clipper2_bounds_um"]
            ),  # type: ignore[arg-type]
            c_vertices=frozenset(
                tuple(point) for point in geometries["c"]["clipper2_vertices_um"]
            ),
            independent_c_area_um2=recomputed_c,
            independent_c_vertices=frozenset(
                tuple(point) for point in geometries["c"]["vertices_um"]
            ),
            buffer_area_um2=float(geometries["buffer"]["clipper2_area_um2"]),
            buffer_bounds_um=tuple(
                float(v) for v in geometries["buffer"]["clipper2_bounds_um"]
            ),  # type: ignore[arg-type]
            buffer_vertices=frozenset(
                tuple(point)
                for point in geometries["buffer"]["clipper2_vertices_um"]
            ),
            independent_buffer_area_um2=recomputed_buffer,
            independent_buffer_vertices=frozenset(
                tuple(point) for point in geometries["buffer"]["vertices_um"]
            ),
            pip_inside=str(results["point_in_polygon_inside"]),
            pip_outside=str(results["point_in_polygon_outside"]),
            total_area_um2=recomputed_total,
            txt_geometry_count=int(run["txt_geometry_count"]),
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
            float(v) for v in geometries["union"]["clipper2_bounds_um"]
        )
        buffer_bbox = tuple(
            float(v) for v in geometries["buffer"]["clipper2_bounds_um"]
        )
        reread_union_bbox = tuple(float(v) for v in reread["union"]["bounds_um"])
        return Clipper2RunAssessment(
            record_schema=run["schema"],
            area_union_um2=recomputed_union,
            area_intersection_um2=float(
                geometries["intersection"]["clipper2_area_um2"]
            ),
            area_difference_um2=float(
                geometries["difference"]["clipper2_area_um2"]
            ),
            area_xor_um2=float(geometries["xor"]["clipper2_area_um2"]),
            area_c_um2=recomputed_c,
            area_buffer_um2=recomputed_buffer,
            total_area_um2=recomputed_total,
            expected_total_area_um2=expected_total,
            rel_total_area_error=rel_err(recomputed_total, expected_total),
            rel_area_union_error=rel_err(
                recomputed_union, EXPECTED_AREA_UNION_UM2
            ),
            rel_area_intersection_error=rel_err(
                float(geometries["intersection"]["clipper2_area_um2"]),
                EXPECTED_AREA_INTERSECTION_UM2,
            ),
            rel_area_difference_error=rel_err(
                float(geometries["difference"]["clipper2_area_um2"]),
                EXPECTED_AREA_DIFFERENCE_UM2,
            ),
            rel_area_xor_error=rel_err(
                float(geometries["xor"]["clipper2_area_um2"]),
                EXPECTED_AREA_XOR_UM2,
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
            clipper2_union_area_um2=float(
                geometries["union"]["clipper2_area_um2"]
            ),
            clipper2_buffer_area_um2=float(
                geometries["buffer"]["clipper2_area_um2"]
            ),
            clipper2_reread_union_area_um2=float(reread["union"]["area_um2"]),
            clipper2_reread_buffer_area_um2=float(reread["buffer"]["area_um2"]),
            clipper2_reread_union_bbox_um=(
                reread_union_bbox[0],
                reread_union_bbox[1],
                reread_union_bbox[2],
                reread_union_bbox[3],
            ),
            xor_path_count=int(geometries["xor"]["path_count"]),
            return_code=int(results["return_code"]),
            solver_success=bool(results["solver_success"]),
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"clipper2 run record is missing required fields: {exc}"
        ) from exc


def clipper2_version() -> str | None:
    """Installed ``pyclipper2`` distribution version, or None.

    pyclipper2 exposes no ``__version__`` attribute (its ``VERSION``
    constant is the vendored Clipper2 engine version), so the binding
    version comes from the installed distribution metadata, with a
    ``__version__`` fallback for test doubles. The module must be
    discoverable first: distribution metadata alone (visible on
    ``sys.path``) must not report a version for a module that
    discovery has neutralised.
    """

    try:
        spec = importlib.util.find_spec("pyclipper2")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None:
        return None
    try:
        return importlib.metadata.version("pyclipper2")
    except importlib.metadata.PackageNotFoundError:
        pass
    try:
        module = importlib.import_module("pyclipper2")
    except Exception:
        return None
    version = getattr(module, "__version__", None)
    return str(version) if isinstance(version, str) else None


def clipper2_engine_version() -> str | None:
    """Vendored Clipper2 engine version (``pyclipper2.VERSION``), or None."""

    try:
        module = importlib.import_module("pyclipper2")
    except Exception:
        return None
    version = getattr(module, "VERSION", None)
    return str(version) if isinstance(version, str) else None


def discover_clipper2(explicit: str | None = None) -> str | None:
    """Return the installed ``pyclipper2`` module location, or None.

    Order: explicit path, ``TEXTLAYOUT_CLIPPER2``, then the importable
    ``pyclipper2`` module. Discovery never installs, downloads, or
    executes any Clipper2 workload beyond the version import.
    pyclipper2 is a single extension module (``pyclipper2.*.so``), so
    the returned location is the directory holding it.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(CLIPPER2_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name.startswith("pyclipper2"):
            return str(candidate.parent)
        if candidate.is_dir():
            matches = sorted(candidate.glob("pyclipper2*.so"))
            if matches:
                return str(candidate)
            if (candidate / "pyclipper2").is_dir():
                return str(candidate / "pyclipper2")
    try:
        spec = importlib.util.find_spec("pyclipper2")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def clipper2_available(explicit: str | None = None) -> bool:
    """True only when the pinned pyclipper2 0.0.8 / Clipper2 1.5.4 is present."""

    if discover_clipper2(explicit) is None:
        return False
    return (
        clipper2_version() == PYCLIPPER2_VERSION
        and clipper2_engine_version() == CLIPPER2_VERSION
    )


def _to_um(point: Any) -> tuple[float, float]:
    """One Clipper2 int64 point, scaled back to um."""

    return (float(point.x) / SCALE_UNITS_PER_UM, float(point.y) / SCALE_UNITS_PER_UM)


def _path_bounds_um(paths: list[Any]) -> tuple[float, float, float, float]:
    points = [_to_um(point) for path in paths for point in path]
    return bbox_um([points])


def _path_area_um2(module: Any, path: Any) -> float:
    return abs(float(module.area(path))) / (SCALE_UNITS_PER_UM**2)


@dataclass(frozen=True, slots=True)
class Clipper2Adapter:
    """Fixed-probe Clipper2 adapter satisfying ``SolverAdapter``."""

    name: str = "clipper2"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_clipper2(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return clipper2_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed boolean/offset smoke-case input; no build is run here.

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
                solver="clipper2",
                readiness_level=0,
                reason=f"clipper2 probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="clipper2",
                readiness_level=0,
                reason=f"clipper2 probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / "clipper2_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="clipper2",
            readiness_level=2,
            reason="clipper2 boolean/offset probe input prepared; no build run.",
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
        """Build the probe polygons with Clipper2, write paths, re-read them."""

        _ = (executable, timeout_seconds)
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="clipper2",
                readiness_level=prepared.readiness_level,
                reason="Prepared clipper2 run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = Clipper2Input.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="clipper2",
                readiness_level=prepared.readiness_level,
                reason=f"clipper2 probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="clipper2",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pyclipper2 0.0.8 (Clipper2 1.5.4) is not installed; "
                    "returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        try:
            # Static imports would make mypy resolve the optional
            # ``pyclipper2`` package, which is not installed in CI (it
            # is not a core dependency and is absent from the mypy
            # overrides); importlib keeps the discovery lazy and the
            # adapter type-checkable.
            clipper2_module = importlib.import_module("pyclipper2")
        except ImportError as exc:
            return SimulationResult(
                status="skipped",
                solver="clipper2",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pyclipper2 is not importable "
                    f"({type(exc).__name__}: {exc}); returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            scale = inputs.scale_units_per_um

            def rect(
                x0: float, y0: float, x1: float, y1: float
            ) -> list[Any]:
                return list(
                    clipper2_module.make_path(
                        [
                            [int(x0 * scale), int(y0 * scale)],
                            [int(x1 * scale), int(y0 * scale)],
                            [int(x1 * scale), int(y1 * scale)],
                            [int(x0 * scale), int(y1 * scale)],
                        ]
                    )
                )

            rect_a = rect(
                inputs.a_min_um[0],
                inputs.a_min_um[1],
                inputs.a_max_um[0],
                inputs.a_max_um[1],
            )
            rect_b = rect(
                inputs.b_min_um[0],
                inputs.b_min_um[1],
                inputs.b_max_um[0],
                inputs.b_max_um[1],
            )
            poly_c = clipper2_module.make_path(
                [
                    [int(x * scale), int(y * scale)]
                    for (x, y) in inputs.c_points_um
                ]
            )
            fill_rule = clipper2_module.FillRule.NON_ZERO
            # Clipper2's integer booleans: the four operations on two
            # overlapping rectangles. The union is the 100 x 50 um
            # rectangle; the overlap (40, 0)-(60, 50) is counted once,
            # so the union area is 5000.0 um^2, not 6000.0.
            union_paths = clipper2_module.union([rect_a, rect_b], fill_rule)
            intersection_paths = clipper2_module.intersection(
                [rect_a], [rect_b], fill_rule
            )
            difference_paths = clipper2_module.difference(
                [rect_a], [rect_b], fill_rule
            )
            xor_paths = clipper2_module.xor_([rect_a], [rect_b], fill_rule)
            # Mitre join: square corners, so the offset of the 60 x 50
            # um rectangle by 10 um is exactly the 80 x 70 um
            # rectangle (-10, -10)-(70, 60); a round join would add
            # quarter-circle corners and no exact area. The int64
            # overload takes the delta in grid units.
            buffer_paths = clipper2_module.inflate_paths(
                [rect_a],
                inputs.buffer_distance_um * scale,
                clipper2_module.JoinType.MITER,
                clipper2_module.EndType.POLYGON,
            )
            pip_inside = clipper2_module.point_in_polygon(
                clipper2_module.Point64(int(50 * scale), int(25 * scale)),
                rect_a,
            )
            pip_outside = clipper2_module.point_in_polygon(
                clipper2_module.Point64(int(150 * scale), int(150 * scale)),
                rect_a,
            )
            engine_version = str(clipper2_module.VERSION)
            binding_version = clipper2_version() or ""
            if len(union_paths) != 1 or len(buffer_paths) != 1:
                raise ValueError(
                    "clipper2 probe expected one union path and one "
                    f"buffer path, got {len(union_paths)} and "
                    f"{len(buffer_paths)}"
                )
            union_ring = [_to_um(point) for point in union_paths[0]]
            c_ring = [_to_um(point) for point in poly_c]
            buffer_ring = [_to_um(point) for point in buffer_paths[0]]
            union_vertices = frozenset(normalize_ring(union_ring))
            c_vertices = frozenset(normalize_ring(c_ring))
            buffer_vertices = frozenset(normalize_ring(buffer_ring))
            union_area = _path_area_um2(clipper2_module, union_paths[0])
            intersection_area = sum(
                _path_area_um2(clipper2_module, path)
                for path in intersection_paths
            )
            difference_area = sum(
                _path_area_um2(clipper2_module, path)
                for path in difference_paths
            )
            xor_piece_areas = [
                _path_area_um2(clipper2_module, path) for path in xor_paths
            ]
            xor_area = sum(xor_piece_areas)
            c_area = _path_area_um2(clipper2_module, poly_c)
            buffer_area = _path_area_um2(clipper2_module, buffer_paths[0])
            total_area = union_area + c_area
            # Clipper2's own report: area and bounds from the int64
            # paths themselves.
            union_bounds = _path_bounds_um(union_paths)
            intersection_bounds = _path_bounds_um(intersection_paths)
            difference_bounds = _path_bounds_um(difference_paths)
            xor_bounds = _path_bounds_um(xor_paths)
            c_bounds = _path_bounds_um([poly_c])
            buffer_bounds = _path_bounds_um(buffer_paths)
            txt_lines = [
                "UNION: "
                + " ".join(f"{_fmt(x)},{_fmt(y)}" for (x, y) in union_ring),
                "C: " + " ".join(f"{_fmt(x)},{_fmt(y)}" for (x, y) in c_ring),
                "BUFFER: "
                + " ".join(f"{_fmt(x)},{_fmt(y)}" for (x, y) in buffer_ring),
            ]
            txt_text = "\n".join(txt_lines) + "\n"
            txt_path = out / inputs.txt_file
            txt_path.write_text(txt_text, encoding="utf-8")
            require_artifact(txt_path, "clipper2 probe output")
            txt_bytes = txt_path.read_bytes()
            # Clipper2's own re-read of the file it just wrote, as a
            # second opinion next to the independent stdlib parser
            # below: rebuild int64 paths from the parsed text and call
            # ``pyclipper2.area`` on them.
            parsed = parse_probe_txt(txt_text)
            if sorted(parsed) != ["BUFFER", "C", "UNION"]:
                raise ValueError(
                    f"probe file holds unexpected geometries: {sorted(parsed)}"
                )
            union_rings = [parsed["UNION"]]
            c_rings = [parsed["C"]]
            buffer_rings = [parsed["BUFFER"]]
            independent_union_area = polygon_area_um2(union_rings[0])
            independent_c_area = polygon_area_um2(c_rings[0])
            independent_buffer_area = polygon_area_um2(buffer_rings[0])
            independent_union_vertices = frozenset(
                normalize_ring(union_rings[0])
            )
            independent_c_vertices = frozenset(normalize_ring(c_rings[0]))
            independent_buffer_vertices = frozenset(
                normalize_ring(buffer_rings[0])
            )
            reread: dict[str, dict[str, Any]] = {}
            for key, ring in (
                ("union", union_rings[0]),
                ("c", c_rings[0]),
                ("buffer", buffer_rings[0]),
            ):
                int_path = clipper2_module.make_path(
                    [
                        [int(x * scale), int(y * scale)]
                        for (x, y) in ring
                    ]
                )
                reread[key] = {
                    "area_um2": _path_area_um2(clipper2_module, int_path),
                    "bounds_um": list(bbox_um([ring])),
                    "vertices_um": sorted(
                        [list(point) for point in set(normalize_ring(ring))]
                    ),
                }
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
                pyclipper2_version=binding_version,
                clipper2_version=engine_version,
                union_area_um2=union_area,
                union_bounds_um=union_bounds,
                union_vertices=union_vertices,
                independent_union_area_um2=independent_union_area,
                independent_union_vertices=independent_union_vertices,
                intersection_area_um2=intersection_area,
                intersection_bounds_um=intersection_bounds,
                difference_area_um2=difference_area,
                difference_bounds_um=difference_bounds,
                xor_area_um2=xor_area,
                xor_path_count=len(xor_paths),
                xor_piece_areas_um2=xor_piece_areas,
                c_area_um2=c_area,
                c_bounds_um=c_bounds,
                c_vertices=c_vertices,
                independent_c_area_um2=independent_c_area,
                independent_c_vertices=independent_c_vertices,
                buffer_area_um2=buffer_area,
                buffer_bounds_um=buffer_bounds,
                buffer_vertices=buffer_vertices,
                independent_buffer_area_um2=independent_buffer_area,
                independent_buffer_vertices=independent_buffer_vertices,
                pip_inside=str(pip_inside).rsplit(".", 1)[-1],
                pip_outside=str(pip_outside).rsplit(".", 1)[-1],
                total_area_um2=total_area,
                txt_geometry_count=len(parsed),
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
            txt_sha = hashlib.sha256(txt_bytes).hexdigest()
            records = {
                "union": geometry_record(
                    "union",
                    union_rings,
                    clipper2_area_um2=union_area,
                    clipper2_bounds_um=union_bounds,
                    clipper2_vertices=union_vertices,
                    expected_area_um2=EXPECTED_AREA_UNION_UM2,
                    expected_bounds_um=EXPECTED_BBOX_UNION_UM,
                    expected_vertices=EXPECTED_UNION_VERTICES,
                    txt=txt_lines[0],
                ),
                "intersection": {
                    "clipper2_area_um2": intersection_area,
                    "clipper2_bounds_um": list(intersection_bounds),
                    "clipper2_vertices_um": None,
                    "txt": None,
                    "ring_um": [],
                    "vertices_um": [],
                    "area_um2": None,
                    "bounds_um": list(intersection_bounds),
                    "expected_area_um2": EXPECTED_AREA_INTERSECTION_UM2,
                    "expected_bounds_um": list(EXPECTED_BBOX_INTERSECTION_UM),
                    "expected_vertices_um": [],
                    "rel_area_error_vs_expected": rel_err(
                        intersection_area, EXPECTED_AREA_INTERSECTION_UM2
                    ),
                    "rel_clipper2_area_error_vs_expected": rel_err(
                        intersection_area, EXPECTED_AREA_INTERSECTION_UM2
                    ),
                },
                "difference": {
                    "clipper2_area_um2": difference_area,
                    "clipper2_bounds_um": list(difference_bounds),
                    "clipper2_vertices_um": None,
                    "txt": None,
                    "ring_um": [],
                    "vertices_um": [],
                    "area_um2": None,
                    "bounds_um": list(difference_bounds),
                    "expected_area_um2": EXPECTED_AREA_DIFFERENCE_UM2,
                    "expected_bounds_um": list(EXPECTED_BBOX_DIFFERENCE_UM),
                    "expected_vertices_um": [],
                    "rel_area_error_vs_expected": rel_err(
                        difference_area, EXPECTED_AREA_DIFFERENCE_UM2
                    ),
                    "rel_clipper2_area_error_vs_expected": rel_err(
                        difference_area, EXPECTED_AREA_DIFFERENCE_UM2
                    ),
                },
                "xor": {
                    "clipper2_area_um2": xor_area,
                    "clipper2_bounds_um": list(xor_bounds),
                    "clipper2_vertices_um": None,
                    "txt": None,
                    "ring_um": [],
                    "vertices_um": [],
                    "area_um2": None,
                    "bounds_um": list(xor_bounds),
                    "path_count": len(xor_paths),
                    "piece_areas_um2": xor_piece_areas,
                    "expected_area_um2": EXPECTED_AREA_XOR_UM2,
                    "expected_bounds_um": None,
                    "expected_vertices_um": [],
                    "rel_area_error_vs_expected": rel_err(
                        xor_area, EXPECTED_AREA_XOR_UM2
                    ),
                    "rel_clipper2_area_error_vs_expected": rel_err(
                        xor_area, EXPECTED_AREA_XOR_UM2
                    ),
                },
                "c": geometry_record(
                    "c",
                    c_rings,
                    clipper2_area_um2=c_area,
                    clipper2_bounds_um=c_bounds,
                    clipper2_vertices=c_vertices,
                    expected_area_um2=EXPECTED_AREA_C_UM2,
                    expected_bounds_um=EXPECTED_BBOX_C_UM,
                    expected_vertices=EXPECTED_C_VERTICES,
                    txt=txt_lines[1],
                ),
                "buffer": geometry_record(
                    "buffer",
                    buffer_rings,
                    clipper2_area_um2=buffer_area,
                    clipper2_bounds_um=buffer_bounds,
                    clipper2_vertices=buffer_vertices,
                    expected_area_um2=EXPECTED_AREA_BUFFER_UM2,
                    expected_bounds_um=EXPECTED_BBOX_BUFFER_UM,
                    expected_vertices=EXPECTED_BUFFER_VERTICES,
                    txt=txt_lines[2],
                ),
            }
            rel_total = rel_err(total_area, EXPECTED_TOTAL_AREA_UM2)
            record: dict[str, Any] = {
                "schema": "textlayout.clipper2-boolean-run.v1",
                "engine": (
                    "pyclipper2 0.0.8 (Clipper2 1.5.4) Clipper2Probe: "
                    "A=(0,0)-(60,50), B=(40,0)-(100,50), "
                    "C=Polygon (200,100)-(260,130) on a 1000 units/um grid; "
                    "union([A, B]) + intersection([A], [B]) + "
                    "difference([A], [B]) + xor_([A], [B]) + "
                    "inflate_paths([A], 10 um, MITER, POLYGON) + "
                    "point_in_polygon probes; plain-text paths write "
                    "'Clipper2Probe.txt'; pyclipper2 reports area/bounds, "
                    "and pyclipper2.area re-reads the written file"
                ),
                "producer": (
                    "textlayout.solvers.clipper2_adapter."
                    "Clipper2Adapter.execute"
                ),
                "pyclipper2_version": PYCLIPPER2_VERSION,
                "clipper2_version": CLIPPER2_VERSION,
                "clipper2_upstream_tag": CLIPPER2_UPSTREAM_TAG,
                "sdist_sha256": PYCLIPPER2_SDIST_SHA256,
                "git_pin": PYCLIPPER2_PIN,
                "clipper2_pin": CLIPPER2_PIN,
                "scale_units_per_um": scale,
                "component_name": inputs.component_name,
                "txt_file": inputs.txt_file,
                "txt_sha256": txt_sha,
                "txt_bytes": len(txt_bytes),
                "txt_geometry_count": len(parsed),
                "geometry_sha256": geometry_sha(
                    {
                        "union": union_rings,
                        "c": c_rings,
                        "buffer": buffer_rings,
                    }
                ),
                "geometries": records,
                "clipper2_reread": reread,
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
                    "area_xor_um2": xor_area,
                    "xor_path_count": len(xor_paths),
                    "xor_piece_areas_um2": xor_piece_areas,
                    "area_c_um2": c_area,
                    "area_buffer_um2": buffer_area,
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
                    "rel_area_xor_error": rel_err(
                        xor_area, EXPECTED_AREA_XOR_UM2
                    ),
                    "rel_area_c_error": rel_err(c_area, EXPECTED_AREA_C_UM2),
                    "rel_area_buffer_error": rel_err(
                        buffer_area, EXPECTED_AREA_BUFFER_UM2
                    ),
                    "union_bounds_um": list(union_bounds),
                    "buffer_bounds_um": list(buffer_bounds),
                    "point_in_polygon_inside": str(pip_inside).rsplit(".", 1)[-1],
                    "point_in_polygon_outside": str(pip_outside).rsplit(".", 1)[-1],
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
                    inputs.txt_file: txt_sha,
                    "clipper2_smoke_input.json": hashlib.sha256(
                        Path(artifacts["input"]).read_bytes()
                    ).hexdigest(),
                },
                "output_file_hashes": {
                    inputs.txt_file: txt_sha,
                },
            }
            run_path = out / "clipper2_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "clipper2 run record")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="clipper2",
                readiness_level=prepared.readiness_level,
                reason=f"clipper2 boolean probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "area_union_um2": union_area,
            "area_intersection_um2": intersection_area,
            "area_difference_um2": difference_area,
            "area_xor_um2": xor_area,
            "xor_path_count": len(xor_paths),
            "area_c_um2": c_area,
            "area_buffer_um2": buffer_area,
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
            "rel_area_xor_error": rel_err(xor_area, EXPECTED_AREA_XOR_UM2),
            "rel_area_c_error": rel_err(c_area, EXPECTED_AREA_C_UM2),
            "rel_area_buffer_error": rel_err(
                buffer_area, EXPECTED_AREA_BUFFER_UM2
            ),
            "union_bounds_um": list(union_bounds),
            "buffer_bounds_um": list(buffer_bounds),
            "clipper2_union_area_um2": union_area,
            "clipper2_buffer_area_um2": buffer_area,
            "clipper2_reread_union_area_um2": float(reread["union"]["area_um2"]),
            "clipper2_reread_buffer_area_um2": float(reread["buffer"]["area_um2"]),
            "clipper2_reread_union_bounds_um": list(reread["union"]["bounds_um"]),
            "all_gates_pass": all_pass,
            "pyclipper2_version": PYCLIPPER2_VERSION,
            "clipper2_version": CLIPPER2_VERSION,
            "sdist_sha256": PYCLIPPER2_SDIST_SHA256,
            "git_pin": PYCLIPPER2_PIN,
        }
        artifacts.update(
            {
                "run": str(out / "clipper2_run.json"),
                "txt": str(out / inputs.txt_file),
            }
        )
        return SimulationResult(
            status="executed",
            solver="clipper2",
            readiness_level=4 if all_pass else 3,
            reason=(
                "pyclipper2 0.0.8 (Clipper2 1.5.4) boolean/offset probe "
                "executed; independently re-read areas and bounding "
                "boxes agree with the predeclared geometry within the "
                "gates, and with Clipper2's own reported areas and "
                "bounds and its own area re-read of the written file."
                if all_pass
                else "pyclipper2 0.0.8 (Clipper2 1.5.4) boolean/offset "
                "probe executed; a gate failed."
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
                "Fixed boolean/offset probe only; not a RectClip, "
                "Minkowski, triangulation, variable-offset, or "
                "full-toolkit claim.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"pyclipper2 {PYCLIPPER2_VERSION} (Clipper2 {CLIPPER2_VERSION})",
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

    def parse(self, output: Path) -> Clipper2RunAssessment:
        """Read a ``clipper2_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "clipper2_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(
                f"clipper2 run record is missing or invalid: {exc}"
            ) from exc
        if not isinstance(record, dict):
            raise ValueError("clipper2 run record is not a JSON object")
        return assess_clipper2_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "clipper2"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the pyclipper2 0.0.8 (Clipper2 1.5.4)
        boolean/offset probe (the union, intersection, difference,
        and symmetric difference of two overlapping 60 x 50 um
        rectangles, the mitre offset of the first by 10 um, and one
        explicit 60 x 30 um polygon, all on a 1000 units/um integer
        grid) writes a plain-text path file whose independently
        re-read vertex sets, bounding boxes, and shoelace areas agree
        with the predeclared geometry and with Clipper2's own
        reported areas and bounds and its own area re-read of the
        written file within the stated gates. No RectClip, Minkowski,
        triangulation, variable-offset, or full-toolkit claim is
        implied.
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
            "schema": "textlayout.clipper2-adapter-evidence.v1",
            "solver": "clipper2",
            "required_pyclipper2_version": PYCLIPPER2_VERSION,
            "required_clipper2_version": CLIPPER2_VERSION,
            "pyclipper2_version": PYCLIPPER2_VERSION,
            "clipper2_version": CLIPPER2_VERSION,
            "sdist_sha256": PYCLIPPER2_SDIST_SHA256,
            "source_pin": PYCLIPPER2_PIN,
            "clipper2_pin": CLIPPER2_PIN,
            "quantity": "boolean/offset-probe total polygon area vs the "
            "predeclared 6800.0 um^2, with per-geometry vertex sets, bounding "
            "boxes, and shoelace areas independently re-read from the "
            "plain-text path file, plus Clipper2's own reported areas and "
            "bounds and its own area re-read of the written file",
            "gates": {
                "max_rel_area_error": GATE_MAX_REL_AREA_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.clipper2_adapter.Clipper2Adapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "A_MAX_UM",
    "A_MIN_UM",
    "B_MAX_UM",
    "B_MIN_UM",
    "BUFFER_DISTANCE_UM",
    "CLIPPER2_CACHE_DIRNAME",
    "CLIPPER2_ENV_VAR",
    "CLIPPER2_LICENSE",
    "CLIPPER2_PIN",
    "CLIPPER2_SOURCE",
    "CLIPPER2_UPSTREAM_PIN",
    "CLIPPER2_UPSTREAM_TAG",
    "CLIPPER2_VERSION",
    "C_POINTS_UM",
    "COMPONENT_NAME",
    "EXPECTED_AREA_BUFFER_UM2",
    "EXPECTED_AREA_C_UM2",
    "EXPECTED_AREA_DIFFERENCE_UM2",
    "EXPECTED_AREA_INTERSECTION_UM2",
    "EXPECTED_AREA_XOR_PIECE_UM2",
    "EXPECTED_AREA_XOR_UM2",
    "EXPECTED_AREA_UNION_UM2",
    "EXPECTED_BBOX_BUFFER_UM",
    "EXPECTED_BBOX_C_UM",
    "EXPECTED_BBOX_DIFFERENCE_UM",
    "EXPECTED_BBOX_INTERSECTION_UM",
    "EXPECTED_BBOX_UNION_UM",
    "EXPECTED_BUFFER_VERTICES",
    "EXPECTED_C_VERTICES",
    "EXPECTED_TOTAL_AREA_UM2",
    "EXPECTED_UNION_RAW_RING_UM",
    "EXPECTED_UNION_VERTICES",
    "GATE_MAX_REL_AREA_ERROR",
    "PYCLIPPER2_LICENSE",
    "PYCLIPPER2_PIN",
    "PYCLIPPER2_SDIST_SHA256",
    "PYCLIPPER2_SOURCE",
    "PYCLIPPER2_VERSION",
    "SCALE_UNITS_PER_UM",
    "TXT_FILE",
    "Clipper2Adapter",
    "Clipper2Input",
    "Clipper2RunAssessment",
    "assess_clipper2_run",
    "bbox_um",
    "clipper2_available",
    "clipper2_engine_version",
    "clipper2_version",
    "default_input",
    "discover_clipper2",
    "gate_results",
    "geometry_record",
    "geometry_sha",
    "normalize_ring",
    "parse_probe_txt",
    "polygon_area_um2",
    "rel_err",
]
