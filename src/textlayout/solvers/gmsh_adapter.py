"""Typed Gmsh adapter: unit-cube tetrahedral-mesh volume/area/MSH probe.

Gmsh (``gitlab.onelab.info/gmsh/gmsh``) is the open-source,
GPL-2.0-or-later three-dimensional finite-element mesh generator with
a built-in CAD engine (OpenCASCADE) and post-processor: it builds
geometry, generates 2D/3D meshes (triangles, quadrangles,
tetrahedra, hexahedra, prisms, pyramids), and writes them to disk
in its MSH format (among others). Unlike #036 Shapely -- a 2D
floating-point geometry engine on GEOS -- #037 Clipper2 -- an
integer-grid 2D clipping core -- and #038 Trimesh -- a pure-Python
triangle-mesh library that only analyses meshes it is handed --
Gmsh is the 3D mesh generator itself: the adapter drives Gmsh's own
OCC kernel (``model.occ.addBox`` builds the solid) and its own
Delaunay 3D mesher (``model.mesh.generate(3)`` fills it with
tetrahedra), then writes the mesh as MSH 4.1.

The bounded scope is the one deterministic mesh generation that can
be executed on this machine and checked against predeclared truth
with an independent re-read: build a 1 x 1 x 1 um unit cube at the
origin corner (bounds (0, 0, 0)-(1, 1, 1)) with the OCC kernel,
mesh it in 3D at characteristic length 0.5 um, report the node
count, the tetrahedron / surface-triangle / edge-line / point
element counts, the volume summed over Gmsh's own tetrahedra and
the surface area summed over its own surface triangles, and the
bounds; export the mesh as ASCII MSH 4.1 (``GmshProbe.msh``); and
compare the independently re-read MSH file (a stdlib-only MSH 4.1
parser recomputing volume from the tetrahedra and area from the
surface triangles) against the predeclared analytic truth, against
Gmsh's own in-memory node/element data, and against the file's own
byte identity. All smoke-case coordinates lie on the cube faces
(exact 0/1 at the corners, dyadic 1/6 steps on the edges), the
tetrahedra exactly tile the cube and the surface triangles exactly
tile its faces, so every volume and area is exact up to float
rounding and every comparison is exact, not approximate; the 1e-9
gates sit far above the observed errors (0.0 on the file re-read,
~1e-15 on the in-memory sums) while still rejecting a wrong
geometry, case, or install. No CAD booleans beyond the single box,
no mesh-size refinement study, no second-order elements, no
physical groups, no solver coupling, and no full-toolkit claim is
covered.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import math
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

GMSH_SOURCE = "https://gitlab.onelab.info/gmsh/gmsh"
#: Pinned release: gmsh 4.15.2, the version the repository's
#: ``uv.lock`` resolves (``gmsh>=4.11`` in the ``fem`` and ``mesh``
#: extras of ``pyproject.toml``). The pin is the lockfile version on
#: purpose, and it is also the upstream latest at review time (PyPI
#: latest 4.15.2, released 2026-03-24; GitLab tag ``gmsh_4_15_2``),
#: so there is no pin-vs-latest gap to record as remaining scope.
#: The live test executes only where the pinned package is
#: importable: the main CI test job runs ``uv sync --dev`` (no
#: extras), so it skips there; the CI all-extras job installs
#: gmsh 4.15.2 from the lockfile and ``scripts/check_python_packages.py``
#: already imports it there. A local dev venv without gmsh makes the
#: live test skip there, never fail.
GMSH_VERSION = "4.15.2"
#: GitHub-style release tag on GitLab: ``gmsh_4_15_2``.
GMSH_TAG = "gmsh_4_15_2"
GMSH_PIN = "657c8e915f60405e6cad0c8ec7faf812bfff1a60"
#: PyPI wheel ``gmsh-4.15.2-py2.py3-none-manylinux_2_24_x86_64.whl``
#: (40,006,930 bytes), the pinned install artifact; hash verified
#: before install against the downloaded file and against
#: ``uv.lock`` (identical value). Gmsh publishes wheels only, no
#: sdist, so there is no sdist hash to record. The wheel bundles
#: the compiled libgmsh and has no Python dependencies.
GMSH_WHEEL_SHA256 = (
    "4076a948ce22625330d1413d4982e22b5c69fc2f0f7951f5df64c778cf54108c"
)
#: Upstream latest at review time is the pinned version itself.
GMSH_UPSTREAM_VERSION = "4.15.2"
GMSH_UPSTREAM_TAG = "gmsh_4_15_2"
GMSH_UPSTREAM_PIN = "657c8e915f60405e6cad0c8ec7faf812bfff1a60"
GMSH_LICENSE = "GPL-2.0-or-later"
GMSH_ENV_VAR = "TEXTLAYOUT_GMSH"
GMSH_CACHE_DIRNAME = "textlayout-gmsh"

#: Fixed smoke case: the unit cube at the origin corner, built with
#: the OCC kernel (``addBox(0, 0, 0, 1, 1, 1)``) and meshed in 3D
#: at characteristic length 0.5 um. Analytic truth: volume
#: 1*1*1 = 1.0 um^3, surface area 6*1*1 = 6.0 um^2, bounds
#: (0, 0, 0)-(1, 1, 1). Observed on the pinned 4.15.2 on Linux
#: (five byte-identical runs): 341 nodes, 1140 tetrahedra (MSH
#: element type 4), 540 surface triangles (type 2), 72 edge lines
#: (type 1), 8 point elements (type 15); the ASCII MSH 4.1 file is
#: 50,449 bytes, format line ``4.1 0 8``.
COMPONENT_NAME = "GmshProbe"
MSH_FILE = "GmshProbe.msh"
BOX_ORIGIN_UM = (0.0, 0.0, 0.0)
BOX_EXTENTS_UM = (1.0, 1.0, 1.0)
CHARACTERISTIC_LENGTH_MAX_UM = 0.5
MSH_FILE_VERSION = "4.1"
EXPECTED_VOLUME_UM3 = 1.0
EXPECTED_AREA_UM2 = 6.0
EXPECTED_BOUNDS_UM = (0.0, 0.0, 0.0, 1.0, 1.0, 1.0)
EXPECTED_NODE_COUNT = 341
EXPECTED_TET_COUNT = 1140
EXPECTED_TRI_COUNT = 540
EXPECTED_LINE_COUNT = 72
EXPECTED_POINT_COUNT = 8
EXPECTED_MSH_BYTES = 50449
EXPECTED_MSH_FORMAT = "4.1 0 8"

#: Acceptance gates, set after the isolated 4.15.2 run on this
#: machine (see ``docs/integrations/gmsh.md``). Both the
#: independent file re-read and the in-memory API sums are exact
#: (observed errors 0.0) with compensated ``sum``; a manual ``+=``
#: loop over the same elements instead accumulates to volume
#: 0.9999999999999996 and area 6.0000000000000115, a 4.4e-16 /
#: 1.9e-15 rounding artefact that is inside the gates either way.
#: The 1e-9 gates sit far above the observed errors while still
#: rejecting a wrong geometry, case, or install.
GATE_MAX_REL_ERROR = 1e-9

#: MSH element type -> node count, for the types this probe reads.
#: 15 = 1-node point, 1 = 2-node line, 2 = 3-node triangle,
#: 4 = 4-node tetrahedron. Any other type is out of scope and a
#: hard failure, never a silent skip.
MSH_ELEMENT_NODE_COUNTS = {15: 1, 1: 2, 2: 3, 4: 4}


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(value)


class GmshInput(BaseModel):
    """Explicit inputs for the fixed unit-cube mesh smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    gmsh_version: str = Field(default=GMSH_VERSION, pattern=r"^4\.15\.2$")
    wheel_sha256: str = Field(
        default=GMSH_WHEEL_SHA256, min_length=64, max_length=64
    )
    git_tag: str = Field(default=GMSH_TAG, pattern=r"^gmsh_4_15_2$")
    git_pin: str = Field(default=GMSH_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    msh_file: str = Field(default=MSH_FILE)
    msh_file_version: str = Field(default=MSH_FILE_VERSION, pattern=r"^4\.1$")
    box_origin_um: tuple[float, float, float] = Field(default=BOX_ORIGIN_UM)
    box_extents_um: tuple[float, float, float] = Field(default=BOX_EXTENTS_UM)
    characteristic_length_max_um: float = Field(
        default=CHARACTERISTIC_LENGTH_MAX_UM, gt=0
    )
    expected_volume_um3: float = Field(default=EXPECTED_VOLUME_UM3, gt=0)
    expected_area_um2: float = Field(default=EXPECTED_AREA_UM2, gt=0)
    expected_bounds_um: tuple[float, float, float, float, float, float] = (
        Field(default=EXPECTED_BOUNDS_UM)
    )
    command: str = Field(
        default=(
            "GmshProbe: occ.addBox(0, 0, 0, 1, 1, 1) um, "
            "Mesh.CharacteristicLengthMax 0.5 um, mesh.generate(3); "
            "node/tetrahedron/triangle/line/point counts, volume "
            "from Gmsh tetrahedra, area from Gmsh surface triangles, "
            "bounds; mesh written as ASCII MSH 4.1 'GmshProbe.msh' "
            "and re-read with a stdlib MSH 4.1 parser"
        )
    )


class GmshRunAssessment(BaseModel):
    """Strict reading of a ``gmsh_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.gmsh-cube-run\.v1$",
    )
    volume_um3: float = Field(gt=0)
    area_um2: float = Field(gt=0)
    expected_volume_um3: float = Field(gt=0)
    expected_area_um2: float = Field(gt=0)
    rel_volume_error: float = Field(ge=0)
    rel_area_error: float = Field(ge=0)
    node_count: int = Field(gt=0)
    tet_count: int = Field(gt=0)
    tri_count: int = Field(gt=0)
    line_count: int = Field(ge=0)
    point_count: int = Field(ge=0)
    bounds_um: tuple[float, float, float, float, float, float]
    gmsh_volume_um3: float = Field(gt=0)
    gmsh_area_um2: float = Field(gt=0)
    independent_msh_volume_um3: float = Field(gt=0)
    independent_msh_area_um2: float = Field(gt=0)
    independent_msh_bounds_um: tuple[float, float, float, float, float, float]
    msh_bytes: int = Field(gt=0)
    msh_format: str
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> GmshInput:
    """The one predeclared smoke case, from the module-level truth."""

    return GmshInput()


# --- ASCII MSH 4.1 reading (stdlib only) ------------------------------------


#: One mesh node: (x, y, z) in um, keyed by node tag.
Node = tuple[float, float, float]
#: One mesh element: (element type, node tags).
Element = tuple[int, tuple[int, ...]]


@dataclass(frozen=True, slots=True)
class MshMesh:
    """Parsed ASCII MSH 4.1 mesh: nodes plus typed elements."""

    format_line: str
    nodes: dict[int, Node]
    elements: tuple[Element, ...]


def parse_msh41(data: bytes) -> MshMesh:
    """Parse an ASCII MSH 4.1 file into its nodes and elements.

    Layout (MSH 4.1, ASCII): ``$MeshFormat`` with ``4.1 0 8``
    (version 4.1, ASCII, 8-byte size_t); ``$Entities`` (skipped,
    end marker validated); ``$Nodes`` with one block per entity --
    block header ``entityDim entityTag parametric numNodes``,
    then all node tags (one per line), then all coordinates (one
    ``x y z`` line per node); ``$Elements`` with one block per
    entity -- block header ``entityDim entityTag elementType
    numElements``, then one ``elementTag nodeTag...`` line per
    element. Parametric nodes (``parametric`` != 0), binary files,
    other MSH versions, unknown sections, and unknown element
    types are hard failures, never silent partial reads. The
    declared block/total counts and the tag range must match
    exactly, and every element must reference a known node.
    """

    try:
        text = data.decode("ascii")
    except UnicodeDecodeError as exc:
        raise ValueError("MSH file is not ASCII text") from exc
    lines = text.splitlines()
    index = 0

    def _next() -> str:
        nonlocal index
        if index >= len(lines):
            raise ValueError("MSH file ends unexpectedly")
        line = lines[index].strip()
        index += 1
        return line

    def _skip_section(name: str) -> None:
        nonlocal index
        end = f"$End{name}"
        while index < len(lines) and lines[index].strip() != end:
            index += 1
        if index >= len(lines):
            raise ValueError(f"MSH file is missing {end}")
        index += 1

    def _ints(line: str, count: int, what: str) -> tuple[int, ...]:
        parts = line.split()
        if len(parts) != count:
            raise ValueError(
                f"MSH {what} must have {count} integers, got {len(parts)}: "
                f"{line!r}"
            )
        try:
            return tuple(int(part) for part in parts)
        except ValueError as exc:
            raise ValueError(f"MSH {what} is not integers: {line!r}") from exc

    def _floats(line: str, count: int, what: str) -> tuple[float, ...]:
        parts = line.split()
        if len(parts) != count:
            raise ValueError(
                f"MSH {what} must have {count} numbers, got {len(parts)}: "
                f"{line!r}"
            )
        try:
            return tuple(float(part) for part in parts)
        except ValueError as exc:
            raise ValueError(f"MSH {what} is not numbers: {line!r}") from exc

    if _next() != "$MeshFormat":
        raise ValueError("MSH file does not start with $MeshFormat")
    format_line = _next()
    format_parts = format_line.split()
    if len(format_parts) != 3 or format_parts[0] != "4.1":
        raise ValueError(
            f"MSH version must be 4.1, got format line: {format_line!r}"
        )
    if format_parts[1] != "0":
        raise ValueError(
            "MSH file is binary (file-type 1); this parser reads ASCII only: "
            f"{format_line!r}"
        )
    if _next() != "$EndMeshFormat":
        raise ValueError("MSH file is missing $EndMeshFormat")
    nodes: dict[int, Node] = {}
    elements: list[Element] = []
    node_total: int | None = None
    element_total: int | None = None
    seen_sections: set[str] = set()
    while index < len(lines):
        line = _next()
        if not line:
            continue
        if line == "$Entities":
            seen_sections.add("Entities")
            _skip_section("Entities")
        elif line == "$PhysicalNames":
            seen_sections.add("PhysicalNames")
            _skip_section("PhysicalNames")
        elif line == "$Nodes":
            seen_sections.add("Nodes")
            header = _ints(_next(), 4, "Nodes header")
            nblocks, ntotal, nmin, nmax = header
            node_total = ntotal
            for _ in range(nblocks):
                dim, _tag, parametric, count = _ints(
                    _next(), 4, "Nodes block header"
                )
                _ = dim
                if parametric != 0:
                    raise ValueError(
                        "MSH parametric nodes are out of scope for this probe"
                    )
                node_tags = [int(_next()) for _ in range(count)]
                for tag in node_tags:
                    if tag in nodes:
                        raise ValueError(f"MSH node tag {tag} is duplicated")
                    x, y, z = _floats(_next(), 3, "node coordinates")
                    nodes[tag] = (x, y, z)
            if _next() != "$EndNodes":
                raise ValueError("MSH file is missing $EndNodes")
            if len(nodes) != ntotal:
                raise ValueError(
                    f"MSH node count {len(nodes)} != declared {ntotal}"
                )
            if nodes and (min(nodes) != nmin or max(nodes) != nmax):
                raise ValueError(
                    f"MSH node tag range {min(nodes)}..{max(nodes)} != "
                    f"declared {nmin}..{nmax}"
                )
        elif line == "$Elements":
            seen_sections.add("Elements")
            header = _ints(_next(), 4, "Elements header")
            nblocks, ntotal, _nmin, _nmax = header
            element_total = ntotal
            for _ in range(nblocks):
                _dim, _tag, etype, count = _ints(
                    _next(), 4, "Elements block header"
                )
                if etype not in MSH_ELEMENT_NODE_COUNTS:
                    raise ValueError(
                        f"MSH element type {etype} is out of scope for "
                        "this probe"
                    )
                want = MSH_ELEMENT_NODE_COUNTS[etype]
                for _ in range(count):
                    values = _ints(_next(), 1 + want, "element line")
                    elements.append((etype, values[1:]))
            if _next() != "$EndElements":
                raise ValueError("MSH file is missing $EndElements")
            if len(elements) != ntotal:
                raise ValueError(
                    f"MSH element count {len(elements)} != declared {ntotal}"
                )
        elif line.startswith("$End"):
            raise ValueError(f"MSH unexpected end marker: {line!r}")
        elif line.startswith("$"):
            raise ValueError(f"MSH unknown section: {line!r}")
        else:
            raise ValueError(f"MSH unexpected content outside a section: {line!r}")
    if "Nodes" not in seen_sections or "Elements" not in seen_sections:
        raise ValueError("MSH file is missing $Nodes or $Elements")
    for etype, tags in elements:
        for tag in tags:
            if tag not in nodes:
                raise ValueError(
                    f"MSH element type {etype} references unknown node {tag}"
                )
    _ = (node_total, element_total)
    return MshMesh(
        format_line=format_line, nodes=nodes, elements=tuple(elements)
    )


def _cross(
    a: Node, b: Node
) -> Node:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a: Node, b: Node) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a: Node, b: Node) -> Node:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def tet_volume_um3(a: Node, b: Node, c: Node, d: Node) -> float:
    """One tetrahedron's volume: |det(b-a, c-a, d-a)| / 6."""

    return abs(_dot(_sub(b, a), _cross(_sub(c, a), _sub(d, a)))) / 6.0


def tri_area_um2(a: Node, b: Node, c: Node) -> float:
    """One triangle's area: 0.5 * |cross(b - a, c - a)|."""

    cross = _cross(_sub(b, a), _sub(c, a))
    return 0.5 * math.sqrt(_dot(cross, cross))


def mesh_volume_um3(mesh: MshMesh) -> float:
    """Total volume summed over the type-4 tetrahedra.

    Built-in ``sum`` (Neumaier-compensated since Python 3.12) is
    ``math.fsum`` (exactly rounded, on every supported Python)
    is used on purpose, matching the API-side sums: a manual
    ``+=`` loop over the same 1140 tetrahedra accumulates to
    0.9999999999999996 instead of 1.0, a 4.4e-16 rounding artefact
    that is inside the gates either way but is not the most
    accurate sum available. (The plain built-in ``sum`` is
    Neumaier-compensated only since Python 3.12, so on 3.11 it
    gives the same 0.9999999999999996 as the manual loop.)
    """

    return math.fsum(
        tet_volume_um3(
            mesh.nodes[tags[0]],
            mesh.nodes[tags[1]],
            mesh.nodes[tags[2]],
            mesh.nodes[tags[3]],
        )
        for etype, tags in mesh.elements
        if etype == 4
    )


def mesh_area_um2(mesh: MshMesh) -> float:
    """Total surface area summed over the type-2 triangles.

    ``math.fsum`` for the same reason as :func:`mesh_volume_um3`:
    a manual ``+=`` loop over the same 540 triangles accumulates
    to 6.0000000000000115 instead of 6.0.
    """

    return math.fsum(
        tri_area_um2(
            mesh.nodes[tags[0]],
            mesh.nodes[tags[1]],
            mesh.nodes[tags[2]],
        )
        for etype, tags in mesh.elements
        if etype == 2
    )


def mesh_bounds_um(mesh: MshMesh) -> tuple[float, float, float, float, float, float]:
    """Bounding box (xmin, ymin, zmin, xmax, ymax, zmax) over all nodes."""

    xs = [v[0] for v in mesh.nodes.values()]
    ys = [v[1] for v in mesh.nodes.values()]
    zs = [v[2] for v in mesh.nodes.values()]
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def mesh_element_count(mesh: MshMesh, etype: int) -> int:
    """How many elements of one MSH type the mesh holds."""

    return sum(1 for t, _tags in mesh.elements if t == etype)


def mesh_geometry_sha(mesh: MshMesh) -> str:
    """Canonical hash of the tetrahedra and surface triangles.

    Tetrahedra and triangles are hashed by their sorted vertex
    coordinates (element order and in-element node order excluded),
    so the hash is a usable identity for the mesh geometry.
    """

    def _key(vertex: Node) -> str:
        return f"{vertex[0]!r},{vertex[1]!r},{vertex[2]!r}"

    tets = sorted(
        ";".join(sorted(_key(mesh.nodes[tag]) for tag in tags))
        for etype, tags in mesh.elements
        if etype == 4
    )
    tris = sorted(
        ";".join(sorted(_key(mesh.nodes[tag]) for tag in tags))
        for etype, tags in mesh.elements
        if etype == 2
    )
    return hashlib.sha256(
        ("\n".join(tets) + "\n---\n" + "\n".join(tris)).encode()
    ).hexdigest()


def gate_results(
    *,
    gmsh_version: str,
    node_count: int,
    tet_count: int,
    tri_count: int,
    line_count: int,
    point_count: int,
    msh_bytes: int,
    msh_format: str,
    api_volume_um3: float,
    api_area_um2: float,
    api_bounds_um: tuple[float, float, float, float, float, float],
    independent_volume_um3: float,
    independent_area_um2: float,
    independent_bounds_um: tuple[float, float, float, float, float, float],
    total_volume_um3: float,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    return {
        "gmsh_version_is_4.15.2": gmsh_version == GMSH_VERSION,
        "api_volume_within_1e-9": (
            rel_err(api_volume_um3, EXPECTED_VOLUME_UM3) <= GATE_MAX_REL_ERROR
        ),
        "api_area_within_1e-9": (
            rel_err(api_area_um2, EXPECTED_AREA_UM2) <= GATE_MAX_REL_ERROR
        ),
        "api_bounds_exact": api_bounds_um == EXPECTED_BOUNDS_UM,
        "independent_volume_within_1e-9": (
            rel_err(independent_volume_um3, EXPECTED_VOLUME_UM3)
            <= GATE_MAX_REL_ERROR
        ),
        "independent_area_within_1e-9": (
            rel_err(independent_area_um2, EXPECTED_AREA_UM2)
            <= GATE_MAX_REL_ERROR
        ),
        "independent_bounds_exact": (
            independent_bounds_um == EXPECTED_BOUNDS_UM
        ),
        "api_volume_agrees_with_independent_within_1e-9": (
            rel_err(api_volume_um3, independent_volume_um3)
            <= GATE_MAX_REL_ERROR
        ),
        "api_area_agrees_with_independent_within_1e-9": (
            rel_err(api_area_um2, independent_area_um2) <= GATE_MAX_REL_ERROR
        ),
        "node_count_is_341": node_count == EXPECTED_NODE_COUNT,
        "tet_count_is_1140": tet_count == EXPECTED_TET_COUNT,
        "tri_count_is_540": tri_count == EXPECTED_TRI_COUNT,
        "line_count_is_72": line_count == EXPECTED_LINE_COUNT,
        "point_count_is_8": point_count == EXPECTED_POINT_COUNT,
        "msh_bytes_are_50449": msh_bytes == EXPECTED_MSH_BYTES,
        "msh_format_is_4.1_ascii": msh_format == EXPECTED_MSH_FORMAT,
        "total_volume_within_1e-9": (
            rel_err(total_volume_um3, EXPECTED_VOLUME_UM3)
            <= GATE_MAX_REL_ERROR
        ),
    }


def assess_gmsh_run(run: dict[str, Any]) -> GmshRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded numbers, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag. The
    independent MSH volume, area, and bounds are recomputed from
    the recorded MSH nodes and elements, and the Gmsh in-memory
    volume and area are recomputed from the recorded API nodes,
    tetrahedra, and triangles, never trusted from the record's own
    independent or API sections.
    """

    try:
        api = run["api"]
        independent = run["independent"]
        api_nodes: dict[int, Node] = {
            int(tag): (
                float(coords[0]),
                float(coords[1]),
                float(coords[2]),
            )
            for tag, coords in api["nodes_um"].items()
        }
        api_tets: list[tuple[int, int, int, int]] = [
            (int(t[0]), int(t[1]), int(t[2]), int(t[3]))
            for t in api["tetrahedra"]
        ]
        api_tris: list[tuple[int, int, int]] = [
            (int(t[0]), int(t[1]), int(t[2])) for t in api["triangles"]
        ]
        recomputed_api_volume = math.fsum(
            tet_volume_um3(
                api_nodes[a], api_nodes[b], api_nodes[c], api_nodes[d]
            )
            for a, b, c, d in api_tets
        )
        recomputed_api_area = math.fsum(
            tri_area_um2(api_nodes[a], api_nodes[b], api_nodes[c])
            for a, b, c in api_tris
        )
        recomputed_api_bounds = (
            min(v[0] for v in api_nodes.values()),
            min(v[1] for v in api_nodes.values()),
            min(v[2] for v in api_nodes.values()),
            max(v[0] for v in api_nodes.values()),
            max(v[1] for v in api_nodes.values()),
            max(v[2] for v in api_nodes.values()),
        )
        msh_nodes: dict[int, Node] = {
            int(tag): (
                float(coords[0]),
                float(coords[1]),
                float(coords[2]),
            )
            for tag, coords in independent["nodes_um"].items()
        }
        msh_elements: list[Element] = [
            (int(item[0]), tuple(int(t) for t in item[1]))
            for item in independent["elements"]
        ]
        msh = MshMesh(
            format_line=str(run["msh_format"]),
            nodes=msh_nodes,
            elements=tuple(msh_elements),
        )
        recomputed_msh_volume = mesh_volume_um3(msh)
        recomputed_msh_area = mesh_area_um2(msh)
        recomputed_msh_bounds = mesh_bounds_um(msh)
        results = run["results"]
        recomputed_total = float(results["volume_um3"])
        expected_volume = float(results["expected_volume_um3"])
        expected_area = float(results["expected_area_um2"])
        consistency = {
            "recorded_api_volume_matches_recomputed": (
                rel_err(float(api["volume_um3"]), recomputed_api_volume)
                <= GATE_MAX_REL_ERROR
            ),
            "recorded_api_area_matches_recomputed": (
                rel_err(float(api["area_um2"]), recomputed_api_area)
                <= GATE_MAX_REL_ERROR
            ),
            "recorded_api_bounds_match_recomputed": (
                tuple(float(v) for v in api["bounds_um"])
                == recomputed_api_bounds
            ),
            "recorded_api_counts_match_recorded_mesh": (
                int(api["node_count"]) == len(api_nodes)
                and int(api["tet_count"]) == len(api_tets)
                and int(api["tri_count"]) == len(api_tris)
            ),
            "recorded_independent_volume_matches_recomputed": (
                rel_err(
                    float(independent["msh_volume_um3"]),
                    recomputed_msh_volume,
                )
                <= GATE_MAX_REL_ERROR
            ),
            "recorded_independent_area_matches_recomputed": (
                rel_err(
                    float(independent["msh_area_um2"]), recomputed_msh_area
                )
                <= GATE_MAX_REL_ERROR
            ),
            "recorded_independent_bounds_match_recomputed": (
                tuple(float(v) for v in independent["msh_bounds_um"])
                == recomputed_msh_bounds
            ),
            "recorded_independent_counts_match_recorded_mesh": (
                int(independent["node_count"]) == len(msh_nodes)
                and int(independent["tet_count"])
                == mesh_element_count(msh, 4)
                and int(independent["tri_count"])
                == mesh_element_count(msh, 2)
                and int(independent["line_count"])
                == mesh_element_count(msh, 1)
                and int(independent["point_count"])
                == mesh_element_count(msh, 15)
            ),
            "recorded_total_volume_matches_api": (
                rel_err(recomputed_total, recomputed_api_volume)
                <= GATE_MAX_REL_ERROR
            ),
        }
        gates = gate_results(
            gmsh_version=str(run["gmsh_version"]),
            node_count=int(api["node_count"]),
            tet_count=int(api["tet_count"]),
            tri_count=int(api["tri_count"]),
            line_count=int(independent["line_count"]),
            point_count=int(independent["point_count"]),
            msh_bytes=int(run["msh_bytes"]),
            msh_format=str(run["msh_format"]),
            api_volume_um3=recomputed_api_volume,
            api_area_um2=recomputed_api_area,
            api_bounds_um=recomputed_api_bounds,
            independent_volume_um3=recomputed_msh_volume,
            independent_area_um2=recomputed_msh_area,
            independent_bounds_um=recomputed_msh_bounds,
            total_volume_um3=recomputed_total,
        )
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and all(gates.values())
            and all(consistency.values())
        )
        return GmshRunAssessment(
            record_schema=run["schema"],
            volume_um3=recomputed_api_volume,
            area_um2=recomputed_api_area,
            expected_volume_um3=expected_volume,
            expected_area_um2=expected_area,
            rel_volume_error=rel_err(recomputed_api_volume, expected_volume),
            rel_area_error=rel_err(recomputed_api_area, expected_area),
            node_count=int(api["node_count"]),
            tet_count=int(api["tet_count"]),
            tri_count=int(api["tri_count"]),
            line_count=int(independent["line_count"]),
            point_count=int(independent["point_count"]),
            bounds_um=recomputed_api_bounds,
            gmsh_volume_um3=recomputed_api_volume,
            gmsh_area_um2=recomputed_api_area,
            independent_msh_volume_um3=recomputed_msh_volume,
            independent_msh_area_um2=recomputed_msh_area,
            independent_msh_bounds_um=recomputed_msh_bounds,
            msh_bytes=int(run["msh_bytes"]),
            msh_format=str(run["msh_format"]),
            return_code=int(results["return_code"]),
            solver_success=bool(results["solver_success"]),
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"gmsh run record is missing required fields: {exc}"
        ) from exc


# --- Discovery (lazy; never imports gmsh at module top level) ---------


def gmsh_version() -> str | None:
    """Installed ``gmsh`` distribution version, or None.

    Gmsh exposes ``__version__`` (``"4.15.2"``), so that is read
    first; the distribution metadata is the fallback. The module must
    be discoverable first: distribution metadata alone (visible on
    ``sys.path``) must not report a version for a module that
    discovery has neutralised.
    """

    try:
        spec = importlib.util.find_spec("gmsh")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None:
        return None
    try:
        module = importlib.import_module("gmsh")
    except Exception:
        return None
    version = getattr(module, "__version__", None)
    if isinstance(version, str):
        return version
    try:
        return importlib.metadata.version("gmsh")
    except importlib.metadata.PackageNotFoundError:
        return None


def discover_gmsh(explicit: str | None = None) -> str | None:
    """Return the installed ``gmsh`` module location, or None.

    Order: explicit path, ``TEXTLAYOUT_GMSH``, then the importable
    ``gmsh`` module. Discovery never installs, downloads, or
    executes any Gmsh workload beyond the version import. The
    PyPI ``gmsh`` distribution is a single-file ``gmsh.py`` module
    (a ctypes wrapper around the bundled libgmsh), so a directory
    holding ``gmsh.py`` -- or the file itself -- counts as a
    location; a package directory with ``__init__.py`` is accepted
    too. Discovery never executes a Gmsh workload.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(GMSH_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "gmsh.py":
            return str(candidate.parent)
        if candidate.is_dir():
            if (candidate / "gmsh.py").is_file():
                return str(candidate)
            if (candidate / "gmsh" / "__init__.py").is_file():
                return str(candidate)
            if candidate.name == "gmsh" and (
                candidate / "__init__.py"
            ).is_file():
                return str(candidate.parent)
    try:
        spec = importlib.util.find_spec("gmsh")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def gmsh_available(explicit: str | None = None) -> bool:
    """True only when the pinned gmsh 4.15.2 is present."""

    if discover_gmsh(explicit) is None:
        return False
    return gmsh_version() == GMSH_VERSION


@dataclass(frozen=True, slots=True)
class GmshAdapter:
    """Fixed-probe Gmsh adapter satisfying ``SolverAdapter``."""

    name: str = "gmsh"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_gmsh(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return gmsh_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed unit-cube mesh smoke-case input; no mesh is run here.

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
                solver="gmsh",
                readiness_level=0,
                reason=f"gmsh probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="gmsh",
                readiness_level=0,
                reason=f"gmsh probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / "gmsh_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="gmsh",
            readiness_level=2,
            reason="gmsh unit-cube mesh probe input prepared; no mesh run.",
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
        """Build the unit cube with Gmsh, mesh it, write MSH, re-read it."""

        _ = (executable, timeout_seconds)
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="gmsh",
                readiness_level=prepared.readiness_level,
                reason="Prepared gmsh run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = GmshInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="gmsh",
                readiness_level=prepared.readiness_level,
                reason=f"gmsh probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="gmsh",
                readiness_level=prepared.readiness_level,
                reason=(
                    "gmsh 4.15.2 is not installed; "
                    "returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        try:
            # Static imports would make mypy resolve the optional
            # ``gmsh`` package, which is an extra (``gmsh>=4.11`` in
            # the ``fem``/``mesh`` extras) at a version the lockfile
            # pins (4.15.2) that a dev venv may not have; importlib
            # keeps the discovery lazy and the adapter
            # type-checkable. (``gmsh`` is already in the repo's
            # mypy ``ignore_missing_imports`` override list.)
            gmsh_module = importlib.import_module("gmsh")
        except ImportError as exc:
            return SimulationResult(
                status="skipped",
                solver="gmsh",
                readiness_level=prepared.readiness_level,
                reason=(
                    "gmsh is not importable "
                    f"({type(exc).__name__}: {exc}); returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        initialized = False
        try:
            version = gmsh_version() or ""
            gmsh_module.initialize()
            initialized = True
            gmsh_module.option.setNumber("General.Terminal", 0)
            gmsh_module.option.setNumber("Mesh.MshFileVersion", 4.1)
            gmsh_module.option.setNumber(
                "Mesh.CharacteristicLengthMax",
                inputs.characteristic_length_max_um,
            )
            gmsh_module.model.add(inputs.component_name)
            ox, oy, oz = inputs.box_origin_um
            ex, ey, ez = inputs.box_extents_um
            gmsh_module.model.occ.addBox(ox, oy, oz, ex, ey, ez)
            gmsh_module.model.occ.synchronize()
            gmsh_module.model.mesh.generate(3)
            node_tags, coord, _parametric = (
                gmsh_module.model.mesh.getNodes()
            )
            tags = [int(tag) for tag in node_tags]
            coords = [float(value) for value in coord]
            if len(coords) != 3 * len(tags):
                raise ValueError(
                    f"gmsh returned {len(tags)} nodes but "
                    f"{len(coords)} coordinates"
                )
            api_nodes: dict[int, Node] = {
                tag: (coords[3 * i], coords[3 * i + 1], coords[3 * i + 2])
                for i, tag in enumerate(tags)
            }
            etypes3, _etags3, enodes3 = gmsh_module.model.mesh.getElements(3)
            if [int(t) for t in etypes3] != [4]:
                raise ValueError(
                    f"gmsh 3D elements are not tetrahedra: {list(etypes3)!r}"
                )
            flat_tets = [int(tag) for tag in enodes3[0]]
            if len(flat_tets) % 4 != 0:
                raise ValueError(
                    f"gmsh tetrahedron node list length {len(flat_tets)} "
                    "is not a multiple of 4"
                )
            api_tets = [
                (
                    flat_tets[k],
                    flat_tets[k + 1],
                    flat_tets[k + 2],
                    flat_tets[k + 3],
                )
                for k in range(0, len(flat_tets), 4)
            ]
            etypes2, _etags2, enodes2 = gmsh_module.model.mesh.getElements(2)
            if [int(t) for t in etypes2] != [2]:
                raise ValueError(
                    f"gmsh 2D elements are not triangles: {list(etypes2)!r}"
                )
            flat_tris = [int(tag) for tag in enodes2[0]]
            if len(flat_tris) % 3 != 0:
                raise ValueError(
                    f"gmsh triangle node list length {len(flat_tris)} "
                    "is not a multiple of 3"
                )
            api_tris = [
                (flat_tris[k], flat_tris[k + 1], flat_tris[k + 2])
                for k in range(0, len(flat_tris), 3)
            ]
            api_volume = math.fsum(
                tet_volume_um3(
                    api_nodes[a], api_nodes[b], api_nodes[c], api_nodes[d]
                )
                for a, b, c, d in api_tets
            )
            api_area = math.fsum(
                tri_area_um2(api_nodes[a], api_nodes[b], api_nodes[c])
                for a, b, c in api_tris
            )
            api_bounds = (
                min(v[0] for v in api_nodes.values()),
                min(v[1] for v in api_nodes.values()),
                min(v[2] for v in api_nodes.values()),
                max(v[0] for v in api_nodes.values()),
                max(v[1] for v in api_nodes.values()),
                max(v[2] for v in api_nodes.values()),
            )
            msh_path = out / inputs.msh_file
            gmsh_module.write(str(msh_path))
            require_artifact(msh_path, "gmsh probe output")
            msh_bytes = msh_path.read_bytes()
            msh = parse_msh41(msh_bytes)
            independent_volume = mesh_volume_um3(msh)
            independent_area = mesh_area_um2(msh)
            independent_bounds = mesh_bounds_um(msh)
            node_count = len(api_nodes)
            tet_count = len(api_tets)
            tri_count = len(api_tris)
            line_count = mesh_element_count(msh, 1)
            point_count = mesh_element_count(msh, 15)
            if len(msh.nodes) != node_count:
                raise ValueError(
                    f"MSH node count {len(msh.nodes)} != Gmsh API node "
                    f"count {node_count}"
                )
            if mesh_element_count(msh, 4) != tet_count:
                raise ValueError(
                    "MSH tetrahedron count "
                    f"{mesh_element_count(msh, 4)} != Gmsh API count "
                    f"{tet_count}"
                )
            if mesh_element_count(msh, 2) != tri_count:
                raise ValueError(
                    "MSH triangle count "
                    f"{mesh_element_count(msh, 2)} != Gmsh API count "
                    f"{tri_count}"
                )
            gates = gate_results(
                gmsh_version=version,
                node_count=node_count,
                tet_count=tet_count,
                tri_count=tri_count,
                line_count=line_count,
                point_count=point_count,
                msh_bytes=len(msh_bytes),
                msh_format=msh.format_line,
                api_volume_um3=api_volume,
                api_area_um2=api_area,
                api_bounds_um=api_bounds,
                independent_volume_um3=independent_volume,
                independent_area_um2=independent_area,
                independent_bounds_um=independent_bounds,
                total_volume_um3=api_volume,
            )
            msh_sha = hashlib.sha256(msh_bytes).hexdigest()
            rel_volume = rel_err(api_volume, EXPECTED_VOLUME_UM3)
            rel_area = rel_err(api_area, EXPECTED_AREA_UM2)
            record: dict[str, Any] = {
                "schema": "textlayout.gmsh-cube-run.v1",
                "engine": (
                    "gmsh 4.15.2 GmshProbe: occ.addBox(0, 0, 0, 1, 1, 1) "
                    "um, Mesh.CharacteristicLengthMax 0.5 um, "
                    "mesh.generate(3); node/tetrahedron/triangle/line/"
                    "point counts, volume from Gmsh tetrahedra, area "
                    "from Gmsh surface triangles, bounds; mesh written "
                    "as ASCII MSH 4.1 'GmshProbe.msh' and re-read with "
                    "a stdlib MSH 4.1 parser"
                ),
                "producer": (
                    "textlayout.solvers.gmsh_adapter.GmshAdapter.execute"
                ),
                "gmsh_version": GMSH_VERSION,
                "gmsh_upstream_version": GMSH_UPSTREAM_VERSION,
                "gmsh_upstream_tag": GMSH_UPSTREAM_TAG,
                "wheel_sha256": GMSH_WHEEL_SHA256,
                "git_tag": GMSH_TAG,
                "git_pin": GMSH_PIN,
                "gmsh_upstream_pin": GMSH_UPSTREAM_PIN,
                "component_name": inputs.component_name,
                "msh_file": inputs.msh_file,
                "msh_sha256": msh_sha,
                "msh_bytes": len(msh_bytes),
                "msh_format": msh.format_line,
                "geometry_sha256": mesh_geometry_sha(msh),
                "api": {
                    "node_count": node_count,
                    "tet_count": tet_count,
                    "tri_count": tri_count,
                    "volume_um3": api_volume,
                    "area_um2": api_area,
                    "bounds_um": list(api_bounds),
                    "nodes_um": {
                        str(tag): list(api_nodes[tag]) for tag in tags
                    },
                    "tetrahedra": [list(tet) for tet in api_tets],
                    "triangles": [list(tri) for tri in api_tris],
                },
                "independent": {
                    "node_count": len(msh.nodes),
                    "tet_count": mesh_element_count(msh, 4),
                    "tri_count": mesh_element_count(msh, 2),
                    "line_count": line_count,
                    "point_count": point_count,
                    "msh_volume_um3": independent_volume,
                    "msh_area_um2": independent_area,
                    "msh_bounds_um": list(independent_bounds),
                    "nodes_um": {
                        str(tag): list(msh.nodes[tag])
                        for tag in sorted(msh.nodes)
                    },
                    "elements": [
                        [etype, list(tags)] for etype, tags in msh.elements
                    ],
                },
                "results": {
                    "volume_um3": api_volume,
                    "area_um2": api_area,
                    "expected_volume_um3": EXPECTED_VOLUME_UM3,
                    "expected_area_um2": EXPECTED_AREA_UM2,
                    "rel_volume_error": rel_volume,
                    "rel_area_error": rel_area,
                    "bounds_um": list(api_bounds),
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
                    inputs.msh_file: msh_sha,
                    "gmsh_smoke_input.json": hashlib.sha256(
                        Path(artifacts["input"]).read_bytes()
                    ).hexdigest(),
                },
                "output_file_hashes": {
                    inputs.msh_file: msh_sha,
                },
            }
            run_path = out / "gmsh_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "gmsh run record")
        except Exception as exc:
            return SimulationResult(
                status="failed",
                solver="gmsh",
                readiness_level=prepared.readiness_level,
                reason=f"gmsh unit-cube probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        finally:
            if initialized:
                try:
                    gmsh_module.finalize()
                except Exception:
                    pass
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "volume_um3": api_volume,
            "area_um2": api_area,
            "expected_volume_um3": EXPECTED_VOLUME_UM3,
            "expected_area_um2": EXPECTED_AREA_UM2,
            "rel_volume_error": rel_volume,
            "rel_area_error": rel_area,
            "node_count": node_count,
            "tet_count": tet_count,
            "tri_count": tri_count,
            "line_count": line_count,
            "point_count": point_count,
            "bounds_um": list(api_bounds),
            "gmsh_volume_um3": api_volume,
            "gmsh_area_um2": api_area,
            "independent_msh_volume_um3": independent_volume,
            "independent_msh_area_um2": independent_area,
            "independent_msh_bounds_um": list(independent_bounds),
            "msh_bytes": len(msh_bytes),
            "msh_format": msh.format_line,
            "all_gates_pass": all_pass,
            "gmsh_version": GMSH_VERSION,
            "wheel_sha256": GMSH_WHEEL_SHA256,
            "git_pin": GMSH_PIN,
        }
        artifacts.update(
            {
                "run": str(out / "gmsh_run.json"),
                "msh": str(out / inputs.msh_file),
            }
        )
        return SimulationResult(
            status="executed",
            solver="gmsh",
            readiness_level=4 if all_pass else 3,
            reason=(
                "gmsh 4.15.2 unit-cube mesh probe executed; "
                "independently re-read MSH volume and area agree with "
                "the predeclared analytic values within the gates, "
                "and with Gmsh's own in-memory node/element data."
                if all_pass
                else "gmsh 4.15.2 unit-cube mesh probe executed; "
                "a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                api_volume,
                EXPECTED_VOLUME_UM3,
                GATE_MAX_REL_ERROR * 100.0,
                "unit-cube mesh volume vs predeclared 1.0 um^3",
            ),
            warnings=(
                "Fixed unit-cube mesh probe only; not a CAD-boolean, "
                "refinement-study, second-order-element, physical-"
                "group, solver-coupling, or full-toolkit claim.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"gmsh {GMSH_VERSION}",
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

    def parse(self, output: Path) -> GmshRunAssessment:
        """Read a ``gmsh_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "gmsh_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(
                f"gmsh run record is missing or invalid: {exc}"
            ) from exc
        if not isinstance(record, dict):
            raise ValueError("gmsh run record is not a JSON object")
        return assess_gmsh_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "gmsh"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the gmsh 4.15.2 unit-cube mesh probe
        (a 1 x 1 x 1 um OCC box at the origin corner, meshed in 3D
        at characteristic length 0.5 um, with node/tetrahedron/
        triangle/line/point counts, volume from Gmsh's tetrahedra,
        area from its surface triangles, and bounds, written as
        ASCII MSH 4.1) writes an MSH file whose independently
        re-read elements, recomputed volume/area, and bounds agree
        with the predeclared analytic values and with Gmsh's own
        in-memory node/element data within the stated gates. No
        CAD-boolean, refinement-study, second-order-element,
        physical-group, solver-coupling, or full-toolkit claim is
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
            "schema": "textlayout.gmsh-adapter-evidence.v1",
            "solver": "gmsh",
            "required_gmsh_version": GMSH_VERSION,
            "gmsh_version": GMSH_VERSION,
            "gmsh_upstream_version": GMSH_UPSTREAM_VERSION,
            "wheel_sha256": GMSH_WHEEL_SHA256,
            "source_pin": GMSH_PIN,
            "gmsh_upstream_pin": GMSH_UPSTREAM_PIN,
            "quantity": "unit-cube mesh volume vs the predeclared "
            "1.0 um^3, with surface area, node/tetrahedron/triangle/"
            "line/point counts, and bounds, plus the ASCII MSH 4.1 "
            "file independently re-read (stdlib parser) against "
            "Gmsh's own in-memory node/element data",
            "gates": {
                "max_rel_error": GATE_MAX_REL_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.gmsh_adapter.GmshAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "BOX_EXTENTS_UM",
    "BOX_ORIGIN_UM",
    "CHARACTERISTIC_LENGTH_MAX_UM",
    "COMPONENT_NAME",
    "EXPECTED_AREA_UM2",
    "EXPECTED_BOUNDS_UM",
    "EXPECTED_LINE_COUNT",
    "EXPECTED_MSH_BYTES",
    "EXPECTED_MSH_FORMAT",
    "EXPECTED_NODE_COUNT",
    "EXPECTED_POINT_COUNT",
    "EXPECTED_TET_COUNT",
    "EXPECTED_TRI_COUNT",
    "EXPECTED_VOLUME_UM3",
    "GATE_MAX_REL_ERROR",
    "GMSH_CACHE_DIRNAME",
    "GMSH_ENV_VAR",
    "GMSH_LICENSE",
    "GMSH_PIN",
    "GMSH_SOURCE",
    "GMSH_TAG",
    "GMSH_UPSTREAM_PIN",
    "GMSH_UPSTREAM_TAG",
    "GMSH_UPSTREAM_VERSION",
    "GMSH_VERSION",
    "GMSH_WHEEL_SHA256",
    "MSH_ELEMENT_NODE_COUNTS",
    "MSH_FILE",
    "MSH_FILE_VERSION",
    "Element",
    "GmshAdapter",
    "GmshInput",
    "GmshRunAssessment",
    "MshMesh",
    "Node",
    "assess_gmsh_run",
    "default_input",
    "discover_gmsh",
    "gate_results",
    "gmsh_available",
    "gmsh_version",
    "mesh_area_um2",
    "mesh_bounds_um",
    "mesh_element_count",
    "mesh_geometry_sha",
    "mesh_volume_um3",
    "parse_msh41",
    "rel_err",
    "tet_volume_um3",
    "tri_area_um2",
]
