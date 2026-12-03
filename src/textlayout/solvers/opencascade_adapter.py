"""Typed OpenCASCADE adapter: B-Rep box + boolean-fuse volume/area probe.

OpenCASCADE Technology (OCCT, ``github.com/Open-Cascade-SAS/OCCT``)
is the open-source, LGPL-2.1-only (with the Open CASCADE exception)
C++ boundary-representation (B-Rep) 3D CAD geometry kernel: it builds
solids, runs boolean operations on them (fuse, cut, common), measures
inertial properties (volume, surface area, centre of mass), bounds
them, tessellates them, and writes them to disk in its BRep format
(among others, STEP/IGES/STL). The Python binding pinned here is
pythonocc-core (``github.com/tpaviot/pythonocc-core``), the
maintainer-supported binding: it exposes almost all OCCT C++ classes
under the same names through the ``OCC.Core`` namespace, is
distributed on conda-forge only (there is no ``pythonocc-core``
distribution on PyPI at all), and is itself LGPL-3.0-or-later. Unlike
#036 Shapely -- a 2D floating-point geometry engine on GEOS --
#037 Clipper2 -- an integer-grid 2D clipping core -- #038 Trimesh --
a pure-Python triangle-mesh library that only analyses meshes it is
handed -- and #039 Gmsh -- which drives its own OCC kernel only to
mesh a box -- this adapter drives the OCCT kernel itself:
``BRepPrimAPI_MakeBox`` builds the solids, ``BRepAlgoAPI_Fuse``
fuses two of them, ``BRepGProp`` measures the result,
``BRepMesh_IncrementalMesh`` tessellates it, and ``BRepTools`` writes
the BRep file. Gmsh's OCC core is the same kernel, but this item is
the independent upstream project: its own adapter, manifest,
evidence pack, and completed.json entry.

The bounded scope is the one deterministic B-Rep construction that
can be executed on this machine and checked against predeclared
truth with two independent re-reads: build a 2 x 3 x 4 um box at the
origin corner, measure its volume (24.0 um^3), surface area
(52.0 um^2), centre of mass (1.0, 1.5, 2.0) um, and bounds
(0, 0, 0)-(2, 3, 4) um; fuse two 2 x 2 x 2 um boxes (one at the
origin corner, one shifted +1 um in x) into the 3 x 2 x 2 um union
and measure its volume (12.0 um^3), surface area (32.0 um^2),
centre of mass (1.5, 1.0, 1.0) um, bounds (0, 0, 0)-(3, 2, 2) um,
and face count (14, the four side faces split at the two seam
planes); tessellate the fused solid and recompute its volume and
area from the triangulation alone with stdlib math; write the fused
solid as a BRep file (``OpenCascadeProbe.brep``) and re-import it
into a fresh shape and re-measure it. All smoke-case faces are
planar, so every volume and area is exact up to float rounding and
every comparison is exact, not approximate; the 1e-9 gates sit far
above the observed errors (at most ~2e-16 on the GProp sums, 0.0 on
the triangulation sums) while still rejecting a wrong geometry,
case, or install. The OCCT bounding box carries the kernel's
tolerance enlargement (about 1e-7 um on this build), so bounds are
gated at 1e-6 um absolute, not exact. No CAD operation beyond the
single box and the single fuse, no STEP/IGES round-trip through the
adapter, no meshing-refinement study, no solver coupling, and no
full-toolkit claim is covered.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import math
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact

#: Canonical upstreams. The binding (pythonocc-core) is the catalog
#: ``source_hint`` (``tpaviot/pythonocc-core``), confirmed; the kernel
#: (OCCT) is the project this item integrates. The two are pinned
#: together: pythonocc-core 8.0.1.2 is built on OCCT 8.0.1.
PYTHONOCC_SOURCE = "https://github.com/tpaviot/pythonocc-core"
OCCT_SOURCE = "https://github.com/Open-Cascade-SAS/OCCT"
#: Pinned binding release: pythonocc-core 8.0.1.2 (GitHub release
#: 2026-10-14, tag ``8.0.1.2``, built on OpenCascade 8.0.1 and
#: SWIG 4.5.1). It is also the upstream latest pythonocc-core
#: release at review time, so there is no pin-vs-latest gap on the
#: binding. There is no PyPI distribution for ``pythonocc-core``
#: (``pip index`` finds nothing); the maintainer-supported channel
#: is conda-forge, and the pinned install is the conda-forge
#: ``novtk`` build for Python 3.12.
PYTHONOCC_VERSION = "8.0.1.2"
PYTHONOCC_TAG = "8.0.1.2"
PYTHONOCC_PIN = "6c0a2d8abd516b3142d19cb54bc278f6c264b4b0"
PYTHONOCC_CONDA_BUILD = "pythonocc-core-8.0.1.2-novtk_h7a2a5ce_1"
PYTHONOCC_CONDA_SHA256 = (
    "5c004a2d76e5d308439eb310f380413c8314a74ba11074a36f2f635099c55fb5"
)
#: Pinned kernel: OCCT 8.0.1 (GitHub tag ``V8_0_1``). The upstream
#: latest kernel at review time is 8.0.2 (tag ``V8_0_2``, released
#: 2026-11-22) -- one patch behind the pin, because the latest
#: pythonocc-core release is built on 8.0.1 and there is no
#: pythonocc-core release built on 8.0.2 yet. The gap is recorded
#: here and in the manifest, not hidden: the pin follows the
#: binding, and the binding follows the kernel.
OCCT_VERSION = "8.0.1"
OCCT_TAG = "V8_0_1"
OCCT_PIN = "b8f597c677811d1f9f4d8a97f5ae2825c0353a42"
OCCT_CONDA_BUILD = "occt-8.0.1-novtk_h6e372de_101"
OCCT_CONDA_SHA256 = (
    "a614d7625a2e2278ff877eea340f1a3d980c691e0d3f8522a6da3fd28c38b2d4"
)
OCCT_UPSTREAM_VERSION = "8.0.2"
OCCT_UPSTREAM_TAG = "V8_0_2"
OCCT_UPSTREAM_PIN = "83f9abe9477af36e4ca218e1468068aed052779f"
#: Licenses, verified from the pinned tags, not assumed: OCCT ships
#: ``LICENSE_LGPL_21.txt`` (LGPL 2.1) plus ``OCCT_LGPL_EXCEPTION.txt``
#: (the Open CASCADE exception v1.0); conda-forge reports
#: ``LGPL-2.1-only`` for the occt package. pythonocc-core ships a
#: ``LICENSE`` carrying the LGPL-3.0 "or any later version" text;
#: conda-forge reports ``LGPL-3.0-or-later``. See
#: ``docs/integrations/opencascade.md`` for the compatibility
#: analysis for this integration pattern.
OCCT_LICENSE = "LGPL-2.1-only"
PYTHONOCC_LICENSE = "LGPL-3.0-or-later"
OCC_ENV_VAR = "TEXTLAYOUT_OPENCASCADE"
OCC_CACHE_DIRNAME = "textlayout-opencascade"

#: Fixed smoke case: the probe box and the fused pair, all in um.
#: Box A: 2 x 3 x 4 um at the origin corner. Analytic truth: volume
#: 2*3*4 = 24.0 um^3, surface area 2*(2*3 + 2*4 + 3*4) = 52.0 um^2,
#: centre of mass (1.0, 1.5, 2.0) um, bounds (0, 0, 0)-(2, 3, 4) um.
#: Fuse: box B 2 x 2 x 2 um at the origin corner plus box C 2 x 2 x 2
#: um at (1, 0, 0) um. The union is the 3 x 2 x 2 um box: volume
#: 3*2*2 = 12.0 um^3 (8 + 8 - 4 overlap), surface area
#: 2*(3*2 + 3*2 + 2*2) = 32.0 um^2, centre of mass (1.5, 1.0, 1.0)
#: um, bounds (0, 0, 0)-(3, 2, 2) um. The fuse keeps the seam
#: faces split: the four side faces (y=0, y=2, z=0, z=2) are each
#: split into three pieces at the x=1 and x=2 seam planes, plus the
#: two end faces (x=0, x=3), for 14 faces. Observed on the pinned
#: 8.0.1.2 on Linux: 14 faces, 28 triangulation triangles, BRep file
#: 8,433 bytes.
COMPONENT_NAME = "OpenCascadeProbe"
BREP_FILE = "OpenCascadeProbe.brep"
BOX_A_ORIGIN_UM = (0.0, 0.0, 0.0)
BOX_A_EXTENTS_UM = (2.0, 3.0, 4.0)
BOX_B_ORIGIN_UM = (0.0, 0.0, 0.0)
BOX_B_EXTENTS_UM = (2.0, 2.0, 2.0)
BOX_C_ORIGIN_UM = (1.0, 0.0, 0.0)
BOX_C_EXTENTS_UM = (2.0, 2.0, 2.0)
MESH_LINEAR_DEFLECTION_UM = 0.1
MESH_ANGULAR_DEFLECTION = 0.2
EXPECTED_BOX_VOLUME_UM3 = 24.0
EXPECTED_BOX_AREA_UM2 = 52.0
EXPECTED_BOX_CENTRE_UM = (1.0, 1.5, 2.0)
EXPECTED_BOX_BOUNDS_UM = (0.0, 0.0, 0.0, 2.0, 3.0, 4.0)
EXPECTED_FUSED_VOLUME_UM3 = 12.0
EXPECTED_FUSED_AREA_UM2 = 32.0
EXPECTED_FUSED_CENTRE_UM = (1.5, 1.0, 1.0)
EXPECTED_FUSED_BOUNDS_UM = (0.0, 0.0, 0.0, 3.0, 2.0, 2.0)
EXPECTED_FACE_COUNT = 14
EXPECTED_TRIANGLE_COUNT = 28
EXPECTED_BREP_BYTES = 8433

#: Acceptance gates, set after the isolated 8.0.1.2 run on this
#: machine (see ``docs/integrations/opencascade.md``). The GProp
#: volume sums are exact up to ~2e-16 relative (box 24.0 observed
#: as 23.999999999999996, fused 12.0 as 11.999999999999995) and the
#: triangulation sums are exact (12.0, 32.0); the 1e-9 gates sit far
#: above the observed errors while still rejecting a wrong
#: geometry, case, or install. Bounds carry the OCCT tolerance
#: enlargement (about 1e-7 um), so they are gated at 1e-6 um
#: absolute. Centres of mass are gated at 1e-9 um absolute.
GATE_MAX_REL_ERROR = 1e-9
GATE_MAX_CENTRE_ABS_ERROR_UM = 1e-9
GATE_MAX_BOUNDS_ABS_ERROR_UM = 1e-6


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def _abs_err(value: float, exact: float) -> float:
    return abs(value - exact)


def _max_abs_err(
    values: tuple[float, ...], exact: tuple[float, ...]
) -> float:
    return max(abs(v - e) for v, e in zip(values, exact))


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(value)


class OpenCascadeInput(BaseModel):
    """Explicit inputs for the fixed box + boolean-fuse smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    pythonocc_version: str = Field(
        default=PYTHONOCC_VERSION, pattern=r"^8\.0\.1\.2$"
    )
    occt_version: str = Field(default=OCCT_VERSION, pattern=r"^8\.0\.1$")
    pythonocc_conda_build: str = Field(default=PYTHONOCC_CONDA_BUILD)
    occt_conda_build: str = Field(default=OCCT_CONDA_BUILD)
    pythonocc_tag: str = Field(default=PYTHONOCC_TAG, pattern=r"^8\.0\.1\.2$")
    pythonocc_pin: str = Field(
        default=PYTHONOCC_PIN, pattern=r"^[0-9a-f]{40}$"
    )
    occt_tag: str = Field(default=OCCT_TAG, pattern=r"^V8_0_1$")
    occt_pin: str = Field(default=OCCT_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    brep_file: str = Field(default=BREP_FILE)
    box_a_origin_um: tuple[float, float, float] = Field(
        default=BOX_A_ORIGIN_UM
    )
    box_a_extents_um: tuple[float, float, float] = Field(
        default=BOX_A_EXTENTS_UM
    )
    box_b_origin_um: tuple[float, float, float] = Field(
        default=BOX_B_ORIGIN_UM
    )
    box_b_extents_um: tuple[float, float, float] = Field(
        default=BOX_B_EXTENTS_UM
    )
    box_c_origin_um: tuple[float, float, float] = Field(
        default=BOX_C_ORIGIN_UM
    )
    box_c_extents_um: tuple[float, float, float] = Field(
        default=BOX_C_EXTENTS_UM
    )
    mesh_linear_deflection_um: float = Field(
        default=MESH_LINEAR_DEFLECTION_UM, gt=0
    )
    mesh_angular_deflection: float = Field(
        default=MESH_ANGULAR_DEFLECTION, gt=0
    )
    expected_box_volume_um3: float = Field(
        default=EXPECTED_BOX_VOLUME_UM3, gt=0
    )
    expected_box_area_um2: float = Field(default=EXPECTED_BOX_AREA_UM2, gt=0)
    expected_fused_volume_um3: float = Field(
        default=EXPECTED_FUSED_VOLUME_UM3, gt=0
    )
    expected_fused_area_um2: float = Field(
        default=EXPECTED_FUSED_AREA_UM2, gt=0
    )
    command: str = Field(
        default=(
            "OpenCascadeProbe: BRepPrimAPI_MakeBox(0, 0, 0, 2, 3, 4) "
            "um; BRepAlgoAPI_Fuse of a 2x2x2 um box at the origin "
            "with a 2x2x2 um box at (1, 0, 0) um; BRepGProp volume/"
            "area/centre-of-mass and BRepBndLib bounds; "
            "BRepMesh_IncrementalMesh(0.1, 0.2) tessellation "
            "re-read with stdlib math; BRep file "
            "'OpenCascadeProbe.brep' written and re-imported"
        )
    )


class OpenCascadeRunAssessment(BaseModel):
    """Strict reading of an ``opencascade_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.opencascade-probe-run\.v1$",
    )
    box_volume_um3: float = Field(gt=0)
    box_area_um2: float = Field(gt=0)
    expected_box_volume_um3: float = Field(gt=0)
    expected_box_area_um2: float = Field(gt=0)
    rel_box_volume_error: float = Field(ge=0)
    rel_box_area_error: float = Field(ge=0)
    fused_volume_um3: float = Field(gt=0)
    fused_area_um2: float = Field(gt=0)
    expected_fused_volume_um3: float = Field(gt=0)
    expected_fused_area_um2: float = Field(gt=0)
    rel_fused_volume_error: float = Field(ge=0)
    rel_fused_area_error: float = Field(ge=0)
    face_count: int = Field(gt=0)
    triangle_count: int = Field(gt=0)
    triangulation_volume_um3: float = Field(gt=0)
    triangulation_area_um2: float = Field(gt=0)
    round_trip_volume_um3: float = Field(gt=0)
    round_trip_area_um2: float = Field(gt=0)
    round_trip_bounds_um: tuple[float, float, float, float, float, float]
    fused_bounds_um: tuple[float, float, float, float, float, float]
    brep_bytes: int = Field(gt=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> OpenCascadeInput:
    """The one predeclared smoke case, from the module-level truth."""

    return OpenCascadeInput()


# --- Triangulation sums (stdlib only) ---------------------------------------
#
# The independent re-read: the fused solid is tessellated by OCCT,
# and the volume/area are recomputed here from the triangles alone.
# Volume uses the divergence theorem (signed tetrahedra against the
# origin, summed with ``math.fsum``); area uses triangle cross
# products. All faces are planar, so the triangulation is exact.


#: One mesh vertex: (x, y, z) in um.
Vertex = tuple[float, float, float]
#: One triangle: three vertices, outward oriented.
Triangle = tuple[Vertex, Vertex, Vertex]


def _cross(a: Vertex, b: Vertex) -> Vertex:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a: Vertex, b: Vertex) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a: Vertex, b: Vertex) -> Vertex:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def signed_tet_volume_um3(a: Vertex, b: Vertex, c: Vertex) -> float:
    """Signed volume of the tetrahedron (origin, a, b, c): det/6."""

    return _dot(a, _cross(b, c)) / 6.0


def tri_area_um2(a: Vertex, b: Vertex, c: Vertex) -> float:
    """One triangle's area: 0.5 * |cross(b - a, c - a)|."""

    cross = _cross(_sub(b, a), _sub(c, a))
    return 0.5 * math.sqrt(_dot(cross, cross))


def triangulation_volume_um3(triangles: list[Triangle]) -> float:
    """Total volume from the triangulation (divergence theorem).

    ``math.fsum`` (exactly rounded, on every supported Python) is
    used on purpose: the plain built-in ``sum`` is
    Neumaier-compensated only since Python 3.12, so on 3.11 it
    accumulates rounding artefacts a manual loop would also show.
    """

    return math.fsum(
        signed_tet_volume_um3(a, b, c) for a, b, c in triangles
    )


def triangulation_area_um2(triangles: list[Triangle]) -> float:
    """Total surface area summed over the triangulation triangles."""

    return math.fsum(tri_area_um2(a, b, c) for a, b, c in triangles)


def triangulation_bounds_um(
    triangles: list[Triangle],
) -> tuple[float, float, float, float, float, float]:
    """Bounding box (xmin, ymin, zmin, xmax, ymax, zmax) over all vertices."""

    xs = [v[0] for tri in triangles for v in tri]
    ys = [v[1] for tri in triangles for v in tri]
    zs = [v[2] for tri in triangles for v in tri]
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def triangulation_vertex_count(triangles: list[Triangle]) -> int:
    """Distinct vertices across all triangles (exact float tuples)."""

    return len({v for tri in triangles for v in tri})


def gate_results(
    *,
    pythonocc_version: str,
    box_volume_um3: float,
    box_area_um2: float,
    box_centre_um: tuple[float, float, float],
    box_bounds_um: tuple[float, float, float, float, float, float],
    fused_volume_um3: float,
    fused_area_um2: float,
    fused_centre_um: tuple[float, float, float],
    fused_bounds_um: tuple[float, float, float, float, float, float],
    fuse_is_done: bool,
    face_count: int,
    triangle_count: int,
    triangulation_volume: float,
    triangulation_area: float,
    round_trip_volume_um3: float,
    round_trip_area_um2: float,
    round_trip_bounds_um: tuple[float, float, float, float, float, float],
    brep_bytes: int,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    return {
        "pythonocc_version_is_8.0.1.2": (
            pythonocc_version == PYTHONOCC_VERSION
        ),
        "box_volume_within_1e-9": (
            rel_err(box_volume_um3, EXPECTED_BOX_VOLUME_UM3)
            <= GATE_MAX_REL_ERROR
        ),
        "box_area_within_1e-9": (
            rel_err(box_area_um2, EXPECTED_BOX_AREA_UM2)
            <= GATE_MAX_REL_ERROR
        ),
        "box_centre_of_mass_within_1e-9": (
            _max_abs_err(box_centre_um, EXPECTED_BOX_CENTRE_UM)
            <= GATE_MAX_CENTRE_ABS_ERROR_UM
        ),
        "box_bounds_within_1e-6": (
            _max_abs_err(box_bounds_um, EXPECTED_BOX_BOUNDS_UM)
            <= GATE_MAX_BOUNDS_ABS_ERROR_UM
        ),
        "fused_volume_within_1e-9": (
            rel_err(fused_volume_um3, EXPECTED_FUSED_VOLUME_UM3)
            <= GATE_MAX_REL_ERROR
        ),
        "fused_area_within_1e-9": (
            rel_err(fused_area_um2, EXPECTED_FUSED_AREA_UM2)
            <= GATE_MAX_REL_ERROR
        ),
        "fused_centre_of_mass_within_1e-9": (
            _max_abs_err(fused_centre_um, EXPECTED_FUSED_CENTRE_UM)
            <= GATE_MAX_CENTRE_ABS_ERROR_UM
        ),
        "fused_bounds_within_1e-6": (
            _max_abs_err(fused_bounds_um, EXPECTED_FUSED_BOUNDS_UM)
            <= GATE_MAX_BOUNDS_ABS_ERROR_UM
        ),
        "fuse_is_done": fuse_is_done,
        "face_count_is_14": face_count == EXPECTED_FACE_COUNT,
        "triangle_count_is_28": triangle_count == EXPECTED_TRIANGLE_COUNT,
        "triangulation_volume_within_1e-9": (
            rel_err(triangulation_volume, EXPECTED_FUSED_VOLUME_UM3)
            <= GATE_MAX_REL_ERROR
        ),
        "triangulation_area_within_1e-9": (
            rel_err(triangulation_area, EXPECTED_FUSED_AREA_UM2)
            <= GATE_MAX_REL_ERROR
        ),
        "round_trip_volume_within_1e-9": (
            rel_err(round_trip_volume_um3, EXPECTED_FUSED_VOLUME_UM3)
            <= GATE_MAX_REL_ERROR
        ),
        "round_trip_area_within_1e-9": (
            rel_err(round_trip_area_um2, EXPECTED_FUSED_AREA_UM2)
            <= GATE_MAX_REL_ERROR
        ),
        "round_trip_bounds_within_1e-6": (
            _max_abs_err(round_trip_bounds_um, EXPECTED_FUSED_BOUNDS_UM)
            <= GATE_MAX_BOUNDS_ABS_ERROR_UM
        ),
        "brep_file_nonempty": brep_bytes > 0,
    }


def _bounds_tuple(
    values: Any,
) -> tuple[float, float, float, float, float, float]:
    """Coerce a recorded 6-number bounds list into a fixed tuple."""

    numbers = [float(v) for v in values]
    if len(numbers) != 6:
        raise ValueError(
            f"bounds must have 6 numbers, got {len(numbers)}"
        )
    return (
        numbers[0],
        numbers[1],
        numbers[2],
        numbers[3],
        numbers[4],
        numbers[5],
    )


def _triangles_from_record(
    faces: list[Any],
) -> list[Triangle]:
    """Rebuild the recorded triangulation (per-face triangle lists)."""

    triangles: list[Triangle] = []
    for face in faces:
        for tri in face["triangles"]:
            vertices = [
                (float(v[0]), float(v[1]), float(v[2])) for v in tri
            ]
            if len(vertices) != 3:
                raise ValueError(
                    "recorded triangulation triangle must have 3 vertices"
                )
            triangles.append(
                (vertices[0], vertices[1], vertices[2])
            )
    return triangles


def assess_opencascade_run(run: dict[str, Any]) -> OpenCascadeRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded numbers, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag. The
    triangulation volume and area are recomputed from the recorded
    triangles, never trusted from the record's own triangulation
    section.
    """

    try:
        box = run["box"]
        fused = run["fused"]
        triangulation = run["triangulation"]
        round_trip = run["round_trip"]
        results = run["results"]
        triangles = _triangles_from_record(triangulation["faces"])
        recomputed_tri_volume = triangulation_volume_um3(triangles)
        recomputed_tri_area = triangulation_area_um2(triangles)
        recomputed_tri_bounds = triangulation_bounds_um(triangles)
        consistency = {
            "recorded_box_volume_matches_results": (
                rel_err(
                    float(box["volume_um3"]),
                    float(results["box_volume_um3"]),
                )
                <= GATE_MAX_REL_ERROR
            ),
            "recorded_box_area_matches_results": (
                rel_err(
                    float(box["area_um2"]),
                    float(results["box_area_um2"]),
                )
                <= GATE_MAX_REL_ERROR
            ),
            "recorded_fused_volume_matches_results": (
                rel_err(
                    float(fused["volume_um3"]),
                    float(results["fused_volume_um3"]),
                )
                <= GATE_MAX_REL_ERROR
            ),
            "recorded_fused_area_matches_results": (
                rel_err(
                    float(fused["area_um2"]),
                    float(results["fused_area_um2"]),
                )
                <= GATE_MAX_REL_ERROR
            ),
            "recorded_triangulation_volume_matches_recomputed": (
                rel_err(
                    float(triangulation["volume_um3"]),
                    recomputed_tri_volume,
                )
                <= GATE_MAX_REL_ERROR
            ),
            "recorded_triangulation_area_matches_recomputed": (
                rel_err(
                    float(triangulation["area_um2"]),
                    recomputed_tri_area,
                )
                <= GATE_MAX_REL_ERROR
            ),
            "recorded_triangulation_bounds_match_recomputed": (
                tuple(
                    float(v) for v in triangulation["bounds_um"]
                )
                == recomputed_tri_bounds
            ),
            "recorded_triangulation_counts_match_recorded_faces": (
                int(triangulation["triangle_count"]) == len(triangles)
                and int(triangulation["face_count"])
                == len(triangulation["faces"])
                and int(triangulation["vertex_count"])
                == triangulation_vertex_count(triangles)
            ),
            "recorded_round_trip_volume_matches_results": (
                rel_err(
                    float(round_trip["volume_um3"]),
                    float(results["round_trip_volume_um3"]),
                )
                <= GATE_MAX_REL_ERROR
            ),
            "recorded_round_trip_area_matches_results": (
                rel_err(
                    float(round_trip["area_um2"]),
                    float(results["round_trip_area_um2"]),
                )
                <= GATE_MAX_REL_ERROR
            ),
            "recorded_brep_bytes_match_record": (
                int(run["brep_bytes"]) == int(results["brep_bytes"])
            ),
        }
        gates = gate_results(
            pythonocc_version=str(run["pythonocc_version"]),
            box_volume_um3=float(box["volume_um3"]),
            box_area_um2=float(box["area_um2"]),
            box_centre_um=tuple(float(v) for v in box["centre_of_mass_um"]),  # type: ignore[arg-type]
            box_bounds_um=tuple(float(v) for v in box["bounds_um"]),  # type: ignore[arg-type]
            fused_volume_um3=float(fused["volume_um3"]),
            fused_area_um2=float(fused["area_um2"]),
            fused_centre_um=tuple(float(v) for v in fused["centre_of_mass_um"]),  # type: ignore[arg-type]
            fused_bounds_um=tuple(float(v) for v in fused["bounds_um"]),  # type: ignore[arg-type]
            fuse_is_done=bool(fused["fuse_is_done"]),
            face_count=int(fused["face_count"]),
            triangle_count=int(triangulation["triangle_count"]),
            triangulation_volume=recomputed_tri_volume,
            triangulation_area=recomputed_tri_area,
            round_trip_volume_um3=float(round_trip["volume_um3"]),
            round_trip_area_um2=float(round_trip["area_um2"]),
            round_trip_bounds_um=tuple(float(v) for v in round_trip["bounds_um"]),  # type: ignore[arg-type]
            brep_bytes=int(run["brep_bytes"]),
        )
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and all(gates.values())
            and all(consistency.values())
        )
        return OpenCascadeRunAssessment(
            record_schema=run["schema"],
            box_volume_um3=float(box["volume_um3"]),
            box_area_um2=float(box["area_um2"]),
            expected_box_volume_um3=float(
                results["expected_box_volume_um3"]
            ),
            expected_box_area_um2=float(
                results["expected_box_area_um2"]
            ),
            rel_box_volume_error=rel_err(
                float(box["volume_um3"]),
                float(results["expected_box_volume_um3"]),
            ),
            rel_box_area_error=rel_err(
                float(box["area_um2"]),
                float(results["expected_box_area_um2"]),
            ),
            fused_volume_um3=float(fused["volume_um3"]),
            fused_area_um2=float(fused["area_um2"]),
            expected_fused_volume_um3=float(
                results["expected_fused_volume_um3"]
            ),
            expected_fused_area_um2=float(
                results["expected_fused_area_um2"]
            ),
            rel_fused_volume_error=rel_err(
                float(fused["volume_um3"]),
                float(results["expected_fused_volume_um3"]),
            ),
            rel_fused_area_error=rel_err(
                float(fused["area_um2"]),
                float(results["expected_fused_area_um2"]),
            ),
            face_count=int(fused["face_count"]),
            triangle_count=int(triangulation["triangle_count"]),
            triangulation_volume_um3=recomputed_tri_volume,
            triangulation_area_um2=recomputed_tri_area,
            round_trip_volume_um3=float(round_trip["volume_um3"]),
            round_trip_area_um2=float(round_trip["area_um2"]),
            round_trip_bounds_um=_bounds_tuple(round_trip["bounds_um"]),
            fused_bounds_um=_bounds_tuple(fused["bounds_um"]),
            brep_bytes=int(run["brep_bytes"]),
            return_code=int(results["return_code"]),
            solver_success=bool(results["solver_success"]),
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"opencascade run record is missing required fields: {exc}"
        ) from exc


# --- Discovery (lazy; never imports OCC at module top level) ---------------


def _occ_site_packages(candidate: Path) -> str | None:
    """Return the site-packages dir holding ``OCC`` under ``candidate``.

    ``candidate`` may be a directory holding the ``OCC`` package
    itself, a conda environment prefix (``lib/python3.*/``
    ``site-packages/OCC``), or a Python binary inside such an
    environment. Returns None when no ``OCC`` package is found.
    """

    if candidate.is_file() and candidate.name.startswith("python"):
        candidate = candidate.parent.parent
    if (candidate / "OCC" / "__init__.py").is_file():
        return str(candidate)
    lib = candidate / "lib"
    if lib.is_dir():
        for site in sorted(lib.glob("python3.*/site-packages")):
            if (site / "OCC" / "__init__.py").is_file():
                return str(site)
    return None


def discover_opencascade(explicit: str | None = None) -> str | None:
    """Return the site-packages directory holding ``OCC``, or None.

    Order: explicit path, ``TEXTLAYOUT_OPENCASCADE``, then the
    importable ``OCC`` module. Discovery never installs, downloads,
    or executes any OpenCASCADE workload beyond the version import.
    The returned directory is the one to put on ``sys.path`` (the
    site-packages directory, not the ``OCC`` package directory
    itself).
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(OCC_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        found = _occ_site_packages(candidate)
        if found is not None:
            return found
    try:
        spec = importlib.util.find_spec("OCC")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent.parent)


def _ensure_occ_importable() -> None:
    """Put the discovered ``OCC`` location on ``sys.path`` if needed."""

    try:
        if importlib.util.find_spec("OCC") is not None:
            return
    except (ImportError, ValueError, AttributeError):
        pass
    location = discover_opencascade()
    if location is not None and location not in sys.path:
        sys.path.insert(0, location)


def opencascade_version() -> str | None:
    """Installed ``pythonocc-core`` version (``OCC.Core.VERSION``), or None.

    pythonocc-core exposes its own version as ``OCC.Core.VERSION``
    (``"8.0.1.2"``); there is no ``__version__`` on the top-level
    ``OCC`` package and no runtime accessor for the underlying OCCT
    kernel version (the kernel version is pinned by the conda build
    -- ``occt-8.0.1`` -- and recorded in the install evidence).
    Distribution metadata alone must not report a version for a
    module that discovery has neutralised.
    """

    _ensure_occ_importable()
    try:
        spec = importlib.util.find_spec("OCC")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None:
        return None
    try:
        core = importlib.import_module("OCC.Core")
    except Exception:
        return None
    version = getattr(core, "VERSION", None)
    return str(version) if isinstance(version, str) else None


def opencascade_available(explicit: str | None = None) -> bool:
    """True only when the pinned pythonocc-core 8.0.1.2 is present."""

    if discover_opencascade(explicit) is None:
        return False
    return opencascade_version() == PYTHONOCC_VERSION


def _import_occ_modules() -> dict[str, ModuleType]:
    """Import the OCC submodules this adapter drives, lazily.

    Static imports would make mypy resolve the optional ``OCC``
    package, which is a conda-only install no dev venv has;
    importlib keeps the discovery lazy and the adapter
    type-checkable. Raises ImportError when any submodule is
    missing, which the caller degrades to SKIPPED_SOLVER_ABSENT.
    """

    _ensure_occ_importable()
    names = (
        "OCC.Core.gp",
        "OCC.Core.BRepPrimAPI",
        "OCC.Core.BRepAlgoAPI",
        "OCC.Core.BRepGProp",
        "OCC.Core.GProp",
        "OCC.Core.Bnd",
        "OCC.Core.BRepBndLib",
        "OCC.Core.BRepTools",
        "OCC.Core.BRepMesh",
        "OCC.Core.TopExp",
        "OCC.Core.TopAbs",
        "OCC.Core.BRep",
        "OCC.Core.TopoDS",
        "OCC.Core.TopLoc",
    )
    return {name: importlib.import_module(name) for name in names}


@dataclass(frozen=True, slots=True)
class OpenCascadeAdapter:
    """Fixed-probe OpenCASCADE adapter satisfying ``SolverAdapter``."""

    name: str = "opencascade"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_opencascade(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return opencascade_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed box + fuse smoke-case input; no CAD is run here.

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
                solver="opencascade",
                readiness_level=0,
                reason=f"opencascade probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="opencascade",
                readiness_level=0,
                reason=f"opencascade probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / "opencascade_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="opencascade",
            readiness_level=2,
            reason="opencascade box + fuse probe input prepared; no CAD run.",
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
        """Build the box, fuse the pair, measure, tessellate, write BRep."""

        _ = (executable, timeout_seconds)
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="opencascade",
                readiness_level=prepared.readiness_level,
                reason="Prepared opencascade run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = OpenCascadeInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="opencascade",
                readiness_level=prepared.readiness_level,
                reason=f"opencascade probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="opencascade",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pythonocc-core 8.0.1.2 is not installed; "
                    "returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        try:
            occ = _import_occ_modules()
        except ImportError as exc:
            return SimulationResult(
                status="skipped",
                solver="opencascade",
                readiness_level=prepared.readiness_level,
                reason=(
                    "OCC is not importable "
                    f"({type(exc).__name__}: {exc}); returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            version = opencascade_version() or ""
            gp = occ["OCC.Core.gp"]
            prim = occ["OCC.Core.BRepPrimAPI"]
            algo = occ["OCC.Core.BRepAlgoAPI"]
            gprop_mod = occ["OCC.Core.BRepGProp"]
            gprop = occ["OCC.Core.GProp"]
            bnd = occ["OCC.Core.Bnd"]
            bndlib = occ["OCC.Core.BRepBndLib"]
            breptools = occ["OCC.Core.BRepTools"]
            brepmesh = occ["OCC.Core.BRepMesh"]
            topexp = occ["OCC.Core.TopExp"]
            topabs = occ["OCC.Core.TopAbs"]
            brep = occ["OCC.Core.BRep"]
            topods = occ["OCC.Core.TopoDS"]
            toploc = occ["OCC.Core.TopLoc"]

            def _box(
                origin: tuple[float, float, float],
                extents: tuple[float, float, float],
            ) -> Any:
                p0 = gp.gp_Pnt(origin[0], origin[1], origin[2])
                p1 = gp.gp_Pnt(
                    origin[0] + extents[0],
                    origin[1] + extents[1],
                    origin[2] + extents[2],
                )
                return prim.BRepPrimAPI_MakeBox(p0, p1).Shape()

            def _measure(shape: Any) -> tuple[float, float, tuple[float, float, float]]:
                vprops = gprop.GProp_GProps()
                gprop_mod.brepgprop.VolumeProperties(shape, vprops)
                aprops = gprop.GProp_GProps()
                gprop_mod.brepgprop.SurfaceProperties(shape, aprops)
                centre = vprops.CentreOfMass()
                return (
                    float(vprops.Mass()),
                    float(aprops.Mass()),
                    (float(centre.X()), float(centre.Y()), float(centre.Z())),
                )

            def _bounds(
                shape: Any,
            ) -> tuple[float, float, float, float, float, float]:
                box = bnd.Bnd_Box()
                bndlib.brepbndlib.Add(shape, box)
                values = box.Get()
                return tuple(float(v) for v in values)  # type: ignore[return-value]

            box_a = _box(inputs.box_a_origin_um, inputs.box_a_extents_um)
            box_volume, box_area, box_centre = _measure(box_a)
            box_bounds = _bounds(box_a)
            box_b = _box(inputs.box_b_origin_um, inputs.box_b_extents_um)
            box_c = _box(inputs.box_c_origin_um, inputs.box_c_extents_um)
            fuse = algo.BRepAlgoAPI_Fuse(box_b, box_c)
            fuse.Build()
            fuse_is_done = bool(fuse.IsDone())
            if not fuse_is_done:
                raise ValueError("BRepAlgoAPI_Fuse did not complete (IsDone is False)")
            fused = fuse.Shape()
            fused_volume, fused_area, fused_centre = _measure(fused)
            fused_bounds = _bounds(fused)
            brepmesh.BRepMesh_IncrementalMesh(
                fused,
                inputs.mesh_linear_deflection_um,
                False,
                inputs.mesh_angular_deflection,
                True,
            )
            brep_path = out / inputs.brep_file
            if not bool(breptools.breptools.Write(fused, str(brep_path))):
                raise ValueError(f"BRepTools failed to write {brep_path}")
            require_artifact(brep_path, "opencascade probe output")
            brep_bytes = brep_path.read_bytes()
            brep_sha = hashlib.sha256(brep_bytes).hexdigest()
            faces: list[list[Triangle]] = []
            explorer = topexp.TopExp_Explorer(fused, topabs.TopAbs_FACE)
            while explorer.More():
                face = explorer.Current()
                location = toploc.TopLoc_Location()
                triangulation = brep.BRep_Tool.Triangulation(face, location)
                if triangulation is None:
                    raise ValueError("a fused face has no triangulation")
                transform = location.Transformation()
                face_triangles: list[Triangle] = []
                for index in range(1, triangulation.NbTriangles() + 1):
                    n1, n2, n3 = triangulation.Triangle(index).Get()

                    def _point(node: int) -> Vertex:
                        point = triangulation.Node(node).Transformed(transform)
                        return (
                            float(point.X()),
                            float(point.Y()),
                            float(point.Z()),
                        )

                    face_triangles.append(
                        (_point(n1), _point(n2), _point(n3))
                    )
                faces.append(face_triangles)
                explorer.Next()
            triangles = [tri for face in faces for tri in face]
            tri_volume = triangulation_volume_um3(triangles)
            tri_area = triangulation_area_um2(triangles)
            tri_bounds = triangulation_bounds_um(triangles)
            vertex_count = triangulation_vertex_count(triangles)
            round_trip_shape = topods.TopoDS_Shape()
            read_ok = bool(
                breptools.breptools.Read(
                    round_trip_shape, str(brep_path), brep.BRep_Builder()
                )
            )
            if not read_ok:
                raise ValueError(f"BRepTools failed to re-read {brep_path}")
            rt_volume, rt_area, rt_centre = _measure(round_trip_shape)
            rt_bounds = _bounds(round_trip_shape)
            gates = gate_results(
                pythonocc_version=version,
                box_volume_um3=box_volume,
                box_area_um2=box_area,
                box_centre_um=box_centre,
                box_bounds_um=box_bounds,
                fused_volume_um3=fused_volume,
                fused_area_um2=fused_area,
                fused_centre_um=fused_centre,
                fused_bounds_um=fused_bounds,
                fuse_is_done=fuse_is_done,
                face_count=len(faces),
                triangle_count=len(triangles),
                triangulation_volume=tri_volume,
                triangulation_area=tri_area,
                round_trip_volume_um3=rt_volume,
                round_trip_area_um2=rt_area,
                round_trip_bounds_um=rt_bounds,
                brep_bytes=len(brep_bytes),
            )
            rel_box_volume = rel_err(box_volume, EXPECTED_BOX_VOLUME_UM3)
            rel_box_area = rel_err(box_area, EXPECTED_BOX_AREA_UM2)
            rel_fused_volume = rel_err(
                fused_volume, EXPECTED_FUSED_VOLUME_UM3
            )
            rel_fused_area = rel_err(fused_area, EXPECTED_FUSED_AREA_UM2)
            record: dict[str, Any] = {
                "schema": "textlayout.opencascade-probe-run.v1",
                "engine": (
                    "pythonocc-core 8.0.1.2 (OCCT 8.0.1) "
                    "OpenCascadeProbe: BRepPrimAPI_MakeBox(0, 0, 0, "
                    "2, 3, 4) um; BRepAlgoAPI_Fuse of a 2x2x2 um box "
                    "at the origin with a 2x2x2 um box at (1, 0, 0) "
                    "um; BRepGProp volume/area/centre-of-mass and "
                    "BRepBndLib bounds; BRepMesh_IncrementalMesh "
                    "(0.1, 0.2) tessellation re-read with stdlib "
                    "math; BRep file 'OpenCascadeProbe.brep' written "
                    "and re-imported"
                ),
                "producer": (
                    "textlayout.solvers.opencascade_adapter."
                    "OpenCascadeAdapter.execute"
                ),
                "pythonocc_version": PYTHONOCC_VERSION,
                "occt_version": OCCT_VERSION,
                "pythonocc_conda_build": PYTHONOCC_CONDA_BUILD,
                "occt_conda_build": OCCT_CONDA_BUILD,
                "pythonocc_tag": PYTHONOCC_TAG,
                "pythonocc_pin": PYTHONOCC_PIN,
                "occt_tag": OCCT_TAG,
                "occt_pin": OCCT_PIN,
                "occt_upstream_version": OCCT_UPSTREAM_VERSION,
                "occt_upstream_tag": OCCT_UPSTREAM_TAG,
                "occt_upstream_pin": OCCT_UPSTREAM_PIN,
                "component_name": inputs.component_name,
                "brep_file": inputs.brep_file,
                "brep_sha256": brep_sha,
                "brep_bytes": len(brep_bytes),
                "box": {
                    "volume_um3": box_volume,
                    "area_um2": box_area,
                    "centre_of_mass_um": list(box_centre),
                    "bounds_um": list(box_bounds),
                },
                "fused": {
                    "volume_um3": fused_volume,
                    "area_um2": fused_area,
                    "centre_of_mass_um": list(fused_centre),
                    "bounds_um": list(fused_bounds),
                    "fuse_is_done": fuse_is_done,
                    "face_count": len(faces),
                },
                "triangulation": {
                    "face_count": len(faces),
                    "triangle_count": len(triangles),
                    "vertex_count": vertex_count,
                    "volume_um3": tri_volume,
                    "area_um2": tri_area,
                    "bounds_um": list(tri_bounds),
                    "faces": [
                        {"triangles": [[list(v) for v in tri] for tri in face]}
                        for face in faces
                    ],
                },
                "round_trip": {
                    "read_ok": read_ok,
                    "volume_um3": rt_volume,
                    "area_um2": rt_area,
                    "centre_of_mass_um": list(rt_centre),
                    "bounds_um": list(rt_bounds),
                },
                "results": {
                    "box_volume_um3": box_volume,
                    "box_area_um2": box_area,
                    "expected_box_volume_um3": EXPECTED_BOX_VOLUME_UM3,
                    "expected_box_area_um2": EXPECTED_BOX_AREA_UM2,
                    "rel_box_volume_error": rel_box_volume,
                    "rel_box_area_error": rel_box_area,
                    "fused_volume_um3": fused_volume,
                    "fused_area_um2": fused_area,
                    "expected_fused_volume_um3": EXPECTED_FUSED_VOLUME_UM3,
                    "expected_fused_area_um2": EXPECTED_FUSED_AREA_UM2,
                    "rel_fused_volume_error": rel_fused_volume,
                    "rel_fused_area_error": rel_fused_area,
                    "round_trip_volume_um3": rt_volume,
                    "round_trip_area_um2": rt_area,
                    "brep_bytes": len(brep_bytes),
                    "return_code": 0,
                    "solver_success": True,
                    "runtime_seconds": time.perf_counter() - started,
                },
                "gates": {
                    "max_rel_error": GATE_MAX_REL_ERROR,
                    "max_centre_abs_error_um": GATE_MAX_CENTRE_ABS_ERROR_UM,
                    "max_bounds_abs_error_um": GATE_MAX_BOUNDS_ABS_ERROR_UM,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    inputs.brep_file: brep_sha,
                    "opencascade_smoke_input.json": hashlib.sha256(
                        Path(artifacts["input"]).read_bytes()
                    ).hexdigest(),
                },
                "output_file_hashes": {
                    inputs.brep_file: brep_sha,
                },
            }
            run_path = out / "opencascade_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "opencascade run record")
        except Exception as exc:
            return SimulationResult(
                status="failed",
                solver="opencascade",
                readiness_level=prepared.readiness_level,
                reason=f"opencascade box + fuse probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "box_volume_um3": box_volume,
            "box_area_um2": box_area,
            "expected_box_volume_um3": EXPECTED_BOX_VOLUME_UM3,
            "expected_box_area_um2": EXPECTED_BOX_AREA_UM2,
            "rel_box_volume_error": rel_box_volume,
            "rel_box_area_error": rel_box_area,
            "fused_volume_um3": fused_volume,
            "fused_area_um2": fused_area,
            "expected_fused_volume_um3": EXPECTED_FUSED_VOLUME_UM3,
            "expected_fused_area_um2": EXPECTED_FUSED_AREA_UM2,
            "rel_fused_volume_error": rel_fused_volume,
            "rel_fused_area_error": rel_fused_area,
            "face_count": len(faces),
            "triangle_count": len(triangles),
            "vertex_count": vertex_count,
            "triangulation_volume_um3": tri_volume,
            "triangulation_area_um2": tri_area,
            "round_trip_volume_um3": rt_volume,
            "round_trip_area_um2": rt_area,
            "brep_bytes": len(brep_bytes),
            "brep_sha256": brep_sha,
            "all_gates_pass": all_pass,
            "pythonocc_version": PYTHONOCC_VERSION,
            "occt_version": OCCT_VERSION,
            "pythonocc_conda_build": PYTHONOCC_CONDA_BUILD,
            "occt_conda_build": OCCT_CONDA_BUILD,
            "pythonocc_pin": PYTHONOCC_PIN,
            "occt_pin": OCCT_PIN,
        }
        artifacts.update(
            {
                "run": str(out / "opencascade_run.json"),
                "brep": str(out / inputs.brep_file),
            }
        )
        return SimulationResult(
            status="executed",
            solver="opencascade",
            readiness_level=4 if all_pass else 3,
            reason=(
                "pythonocc-core 8.0.1.2 (OCCT 8.0.1) box + fuse probe "
                "executed; the tessellation re-read and the BRep "
                "round-trip agree with the predeclared analytic "
                "values within the gates, and with OCCT's own "
                "in-memory measurements."
                if all_pass
                else "pythonocc-core 8.0.1.2 (OCCT 8.0.1) box + fuse "
                "probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                fused_volume,
                EXPECTED_FUSED_VOLUME_UM3,
                GATE_MAX_REL_ERROR * 100.0,
                "fused-solid volume vs predeclared 12.0 um^3",
            ),
            warnings=(
                "Fixed box + fuse probe only; not a STEP/IGES, "
                "refinement-study, solver-coupling, or full-toolkit "
                "claim.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"pythonocc-core {PYTHONOCC_VERSION} (OCCT {OCCT_VERSION})",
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

    def parse(self, output: Path) -> OpenCascadeRunAssessment:
        """Read an ``opencascade_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "opencascade_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(
                f"opencascade run record is missing or invalid: {exc}"
            ) from exc
        if not isinstance(record, dict):
            raise ValueError("opencascade run record is not a JSON object")
        return assess_opencascade_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "opencascade"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the pythonocc-core 8.0.1.2 (OCCT
        8.0.1) box + fuse probe (a 2 x 3 x 4 um box at the origin
        corner, and the fuse of two 2 x 2 x 2 um boxes into the
        3 x 2 x 2 um union, with volume, surface area, centre of
        mass, and bounds, tessellated and written as a BRep file)
        writes a BRep file whose tessellation re-read and whose
        re-imported shape agree with the predeclared analytic
        values and with OCCT's own in-memory measurements within
        the stated gates. No STEP/IGES, refinement-study,
        solver-coupling, or full-toolkit claim is implied.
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
            "schema": "textlayout.opencascade-adapter-evidence.v1",
            "solver": "opencascade",
            "required_pythonocc_version": PYTHONOCC_VERSION,
            "pythonocc_version": PYTHONOCC_VERSION,
            "occt_version": OCCT_VERSION,
            "occt_upstream_version": OCCT_UPSTREAM_VERSION,
            "pythonocc_conda_build": PYTHONOCC_CONDA_BUILD,
            "occt_conda_build": OCCT_CONDA_BUILD,
            "source_pin": PYTHONOCC_PIN,
            "occt_pin": OCCT_PIN,
            "pythonocc_upstream_pin": PYTHONOCC_PIN,
            "occt_upstream_pin": OCCT_UPSTREAM_PIN,
            "quantity": "fused-solid volume vs the predeclared "
            "12.0 um^3, with the probe-box volume/area, surface "
            "areas, centres of mass, bounds, face/triangle counts, "
            "and the BRep file tessellation re-read (stdlib math) "
            "and re-imported against OCCT's own in-memory "
            "measurements",
            "gates": {
                "max_rel_error": GATE_MAX_REL_ERROR,
                "max_centre_abs_error_um": GATE_MAX_CENTRE_ABS_ERROR_UM,
                "max_bounds_abs_error_um": GATE_MAX_BOUNDS_ABS_ERROR_UM,
            },
            "status": status.value,
            "parser": "textlayout.solvers.opencascade_adapter.OpenCascadeAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "BOX_A_EXTENTS_UM",
    "BOX_A_ORIGIN_UM",
    "BOX_B_EXTENTS_UM",
    "BOX_B_ORIGIN_UM",
    "BOX_C_EXTENTS_UM",
    "BOX_C_ORIGIN_UM",
    "BREP_FILE",
    "COMPONENT_NAME",
    "EXPECTED_BOX_AREA_UM2",
    "EXPECTED_BOX_BOUNDS_UM",
    "EXPECTED_BOX_CENTRE_UM",
    "EXPECTED_BOX_VOLUME_UM3",
    "EXPECTED_BREP_BYTES",
    "EXPECTED_FACE_COUNT",
    "EXPECTED_FUSED_AREA_UM2",
    "EXPECTED_FUSED_BOUNDS_UM",
    "EXPECTED_FUSED_CENTRE_UM",
    "EXPECTED_FUSED_VOLUME_UM3",
    "EXPECTED_TRIANGLE_COUNT",
    "GATE_MAX_BOUNDS_ABS_ERROR_UM",
    "GATE_MAX_CENTRE_ABS_ERROR_UM",
    "GATE_MAX_REL_ERROR",
    "MESH_ANGULAR_DEFLECTION",
    "MESH_LINEAR_DEFLECTION_UM",
    "OCC_CACHE_DIRNAME",
    "OCC_ENV_VAR",
    "OCCT_CONDA_BUILD",
    "OCCT_CONDA_SHA256",
    "OCCT_LICENSE",
    "OCCT_PIN",
    "OCCT_SOURCE",
    "OCCT_TAG",
    "OCCT_UPSTREAM_PIN",
    "OCCT_UPSTREAM_TAG",
    "OCCT_UPSTREAM_VERSION",
    "OCCT_VERSION",
    "PYTHONOCC_CONDA_BUILD",
    "PYTHONOCC_CONDA_SHA256",
    "PYTHONOCC_LICENSE",
    "PYTHONOCC_PIN",
    "PYTHONOCC_SOURCE",
    "PYTHONOCC_TAG",
    "PYTHONOCC_VERSION",
    "OpenCascadeAdapter",
    "OpenCascadeInput",
    "OpenCascadeRunAssessment",
    "Triangle",
    "Vertex",
    "assess_opencascade_run",
    "default_input",
    "discover_opencascade",
    "gate_results",
    "opencascade_available",
    "opencascade_version",
    "rel_err",
    "signed_tet_volume_um3",
    "tri_area_um2",
    "triangulation_area_um2",
    "triangulation_bounds_um",
    "triangulation_vertex_count",
    "triangulation_volume_um3",
]
