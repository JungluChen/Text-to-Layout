"""Typed Meshio adapter: mesh file I/O probe (ASCII VTK + ASCII Gmsh).

Meshio (``github.com/nschloe/meshio``) is the MIT-licensed Python
library for reading and writing many mesh file formats. In
Text-to-Layout it is the mesh I/O counterpart of the mesh-measure
probe (#091 PyVista) and the 2D geometry cores (#036 Shapely,
#037 Clipper2): a layout block is a 3D solid, and this adapter drives
Meshio itself -- ``meshio.Mesh`` builds the mesh, ``meshio.write``
writes it as ASCII VTK 5.1 (``UNSTRUCTURED_GRID``) and as ASCII
Gmsh 4.1 (``.msh``), and ``meshio.read`` reads both files back.

The bounded scope is the one deterministic mesh surface that can be
executed on this machine and checked against predeclared truth with
independent re-reads: one triangulated 60 x 50 x 10 um box (8 points,
12 triangles), written as ASCII ``MeshioProbe.vtk`` and ASCII
``MeshioProbe.msh``, re-read by Meshio itself and by two stdlib-only
parsers (a VTK legacy ``UNSTRUCTURED_GRID`` parser and a Gmsh 4.1
``$Nodes`` / ``$Elements`` parser -- both section-driven token
parsing, never blind number scanning), with volume, surface area,
bounds, point count, and cell count recomputed by the divergence
theorem and triangle cross products. Every number is compared
against the analytic first-principles value (box 30000.0 um^3 /
8200.0 um^2) with the gates stated below.

Two Meshio behaviours are recorded, not hidden. First, Meshio's
VTK reader accepts only ``UNSTRUCTURED_GRID`` / ``STRUCTURED_POINTS``
/ ``STRUCTURED_GRID`` / ``RECTILINEAR_GRID`` -- it refuses the
``POLYDATA`` file #091's PyVista probe wrote (``ReadError``, then
``sys.exit(1)``): the retained ``PyVistaProbe.vtk`` is a documented
negative control (verified by a subprocess in the smoke harness),
so Meshio-to-PyVista VTK interop is out of scope. Second, a failed
``meshio.read`` does not raise -- it prints the error and calls
``sys.exit(1)`` -- so every Meshio call in this adapter is wrapped
to catch ``SystemExit`` as well as ``Exception``; a failed read is a
failed result, never a dead test process. No other format (STL, PLY,
OBJ, XDMF, ...), no binary file, no time series, no CLI, and no
full-toolkit claim is covered.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.metadata
import importlib.util
import json
import math
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus, QuantityEvidence
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact

MESHIO_SOURCE = "https://github.com/nschloe/meshio"
#: Pinned Meshio: 5.3.5, the latest release at review time (GitHub
#: release v5.3.5, published 2024-01-31; the tag points directly at
#: this commit). Meshio is an optional ``dev`` / ``fem`` / ``mesh``
#: / ``all`` extra (``meshio>=5.3`` in ``pyproject.toml``, locked at
#: 5.3.5 in ``uv.lock``), so the adapter's exact-version gate means
#: the live test runs in CI (which installs from the lockfile) and
#: wherever the pinned isolated install is present.
MESHIO_VERSION = "5.3.5"
#: GitHub tag ``v5.3.5`` (tagged 2024-01-31) peeled to its commit.
MESHIO_PIN = "b2ee99842e119901349fdeee06b5bf61e01f450a"
#: PyPI wheel ``meshio-5.3.5-py3-none-any.whl`` (166,162 bytes),
#: the pinned install artifact. Meshio publishes a universal wheel,
#: so the wheel -- not the sdist -- is the pinned artifact.
MESHIO_WHEEL = "meshio-5.3.5-py3-none-any.whl"
MESHIO_WHEEL_SHA256 = (
    "0736c6e34ecc768f62f2cde5d8233a3529512a9399b25c68ea2ca0d5900cdc10"
)
#: PyPI sdist ``meshio-5.3.5.tar.gz`` (490,922 bytes), recorded
#: for completeness.
MESHIO_SDIST_SHA256 = (
    "f21f01abd9f29ba06ea119304b3d39e610421cfe93b9dd23362834919f87586d"
)
#: Codeload tarball of the pinned tag (161,693 bytes), recorded
#: for completeness; the install uses the PyPI wheel, not this tarball.
MESHIO_TARBALL_SHA256 = (
    "a80b429cdea29626972d4febd8391b11621a33497d07cde0f8a3259af1f89a61"
)
MESHIO_LICENSE = "MIT"
#: NumPy resolved by pip for ``meshio==5.3.5`` (``numpy>=1.20``):
#: 2.5.5, the latest release at install time. Recorded, not gated.
NUMPY_VERSION = "2.5.5"
#: Rich resolved by pip for ``meshio==5.3.5``: 15.0.0, the latest
#: release at install time. Recorded, not gated.
RICH_VERSION = "15.0.0"
MESHIO_ENV_VAR = "TEXTLAYOUT_MESHIO"
MESHIO_CACHE_DIRNAME = "textlayout-meshio"

#: Fixed smoke case: the box is the 60 x 50 x 10 um rectangular prism
#: (0, 0, 0)-(60, 50, 10), triangulated (12 triangles, 8 points).
COMPONENT_NAME = "MeshioProbe"
VTK_FILE = "MeshioProbe.vtk"
MSH_FILE = "MeshioProbe.msh"
BOX_POINTS: tuple[tuple[float, float, float], ...] = (
    (0.0, 0.0, 0.0),
    (60.0, 0.0, 0.0),
    (0.0, 50.0, 0.0),
    (60.0, 50.0, 0.0),
    (0.0, 0.0, 10.0),
    (60.0, 0.0, 10.0),
    (0.0, 50.0, 10.0),
    (60.0, 50.0, 10.0),
)
#: Outward-oriented triangles (signed volume is +30000.0 um^3).
BOX_TRIANGLES: tuple[tuple[int, int, int], ...] = (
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
BOX_BOUNDS_UM = (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
BOX_VOLUME_UM3 = 60.0 * 50.0 * 10.0
BOX_AREA_UM2 = 2.0 * (60.0 * 50.0 + 60.0 * 10.0 + 50.0 * 10.0)
BOX_BOUNDS_XYZ_UM = (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
BOX_N_POINTS = 8
BOX_N_CELLS = 12
#: Gmsh element type 2 is the 3-node triangle.
GMSH_TRIANGLE_TYPE = 2
#: VTK cell type 5 is VTK_TRIANGLE.
VTK_TRIANGLE_TYPE = 5

#: Acceptance gates, set after the isolated 5.3.5 run on this machine
#: (see ``docs/integrations/meshio.md``). Every box coordinate is an
#: integer, so the ASCII VTK writer emits it exactly and the
#: independent re-read volume and area are exact (observed errors
#: 0.0); the Gmsh writer emits ``%.16e`` coordinates, so its re-read
#: errors are at float-printing precision (observed 0.0 for volume,
#: ~1e-16 for area). The 1e-9 gates sit far above that while still
#: rejecting a wrong geometry, case, or install.
GATE_MAX_REL_BOX_ERROR = 1e-9
GATE_MAX_REL_REREAD_ERROR = 1e-9


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


class MeshioInput(BaseModel):
    """Explicit inputs for the fixed mesh-I/O smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    meshio_version: str = Field(default=MESHIO_VERSION, pattern=r"^5\.3\.5$")
    wheel_sha256: str = Field(
        default=MESHIO_WHEEL_SHA256, min_length=64, max_length=64
    )
    git_pin: str = Field(default=MESHIO_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    vtk_file: str = Field(default=VTK_FILE)
    msh_file: str = Field(default=MSH_FILE)
    box_points: tuple[tuple[float, float, float], ...] = Field(
        default=BOX_POINTS
    )
    box_triangles: tuple[tuple[int, int, int], ...] = Field(
        default=BOX_TRIANGLES
    )
    box_bounds_um: tuple[float, float, float, float, float, float] = Field(
        default=BOX_BOUNDS_UM
    )
    box_volume_um3: float = Field(default=BOX_VOLUME_UM3, gt=0)
    box_area_um2: float = Field(default=BOX_AREA_UM2, gt=0)
    box_bounds_xyz_um: tuple[float, float, float, float, float, float] = Field(
        default=BOX_BOUNDS_XYZ_UM
    )
    box_n_points: int = Field(default=BOX_N_POINTS, gt=0)
    box_n_cells: int = Field(default=BOX_N_CELLS, gt=0)
    command: str = Field(
        default=(
            "MeshioProbe: triangulated Box (0,0,0)-(60,50,10); "
            "volume/area/bounds/n_points/n_cells; ASCII 'MeshioProbe.vtk' "
            "(VTK 5.1 UNSTRUCTURED_GRID) + ASCII 'MeshioProbe.msh' (Gmsh "
            "4.1) write; meshio re-read + stdlib VTK re-read + stdlib Gmsh "
            "re-read"
        )
    )


class MeshioRunAssessment(BaseModel):
    """Strict reading of a ``meshio_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.meshio-mesh-run\.v1$",
    )
    vtk_volume_um3: float = Field(gt=0)
    vtk_area_um2: float = Field(gt=0)
    vtk_bounds_um: tuple[float, float, float, float, float, float]
    vtk_n_points: int = Field(gt=0)
    vtk_n_cells: int = Field(gt=0)
    msh_volume_um3: float = Field(gt=0)
    msh_area_um2: float = Field(gt=0)
    msh_bounds_um: tuple[float, float, float, float, float, float]
    msh_n_points: int = Field(gt=0)
    msh_n_cells: int = Field(gt=0)
    reread_vtk_volume_um3: float = Field(gt=0)
    reread_vtk_area_um2: float = Field(gt=0)
    reread_vtk_bounds_um: tuple[float, float, float, float, float, float]
    reread_vtk_n_points: int = Field(gt=0)
    reread_vtk_n_cells: int = Field(gt=0)
    reread_msh_volume_um3: float = Field(gt=0)
    reread_msh_area_um2: float = Field(gt=0)
    reread_msh_bounds_um: tuple[float, float, float, float, float, float]
    reread_msh_n_points: int = Field(gt=0)
    reread_msh_n_cells: int = Field(gt=0)
    rel_vtk_volume_error: float = Field(ge=0)
    rel_vtk_area_error: float = Field(ge=0)
    rel_msh_volume_error: float = Field(ge=0)
    rel_msh_area_error: float = Field(ge=0)
    rel_reread_vtk_volume_error: float = Field(ge=0)
    rel_reread_vtk_area_error: float = Field(ge=0)
    rel_reread_msh_volume_error: float = Field(ge=0)
    rel_reread_msh_area_error: float = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> MeshioInput:
    """The one predeclared smoke case, from the module-level truth."""

    return MeshioInput()


# --- Shared mesh math (stdlib only) ------------------------------------------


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


def mesh_volume_um3(
    points: list[tuple[float, float, float]],
    triangles: list[tuple[int, int, int]],
) -> float:
    """Closed-mesh volume by the divergence theorem (math.fsum)."""

    terms = [
        _dot(points[i], _cross(points[j], points[k]))
        for (i, j, k) in triangles
    ]
    return abs(math.fsum(terms)) / 6.0


def mesh_area_um2(
    points: list[tuple[float, float, float]],
    triangles: list[tuple[int, int, int]],
) -> float:
    """Surface area as the sum of triangle cross-product areas."""

    terms = []
    for (i, j, k) in triangles:
        cross = _cross(_sub(points[j], points[i]), _sub(points[k], points[i]))
        terms.append(0.5 * math.sqrt(_dot(cross, cross)))
    return math.fsum(terms)


def mesh_bounds_um(
    points: list[tuple[float, float, float]],
) -> tuple[float, float, float, float, float, float]:
    """Bounding box (xmin, xmax, ymin, ymax, zmin, zmax) over points."""

    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    zs = [p[2] for p in points]
    return (min(xs), max(xs), min(ys), max(ys), min(zs), max(zs))


def mesh_sha(
    points: list[tuple[float, float, float]],
    triangles: list[tuple[int, int, int]],
) -> str:
    """Canonical hash of the parsed mesh (writer order excluded)."""

    parts = [f"{x:g},{y:g},{z:g}" for (x, y, z) in sorted(points)]
    parts.extend(
        ",".join(str(v) for v in sorted(tri)) for tri in sorted(triangles)
    )
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


# --- VTK legacy ASCII reading (stdlib only) ---------------------------------


def parse_vtk_unstructured_ascii(text: str) -> dict[str, Any]:
    """Parse a VTK legacy ASCII ``UNSTRUCTURED_GRID`` file.

    Section-driven token parsing, never blind number scanning: the
    header must be ``# vtk DataFile Version`` / title / ``ASCII`` /
    ``DATASET UNSTRUCTURED_GRID``; the ``POINTS n <type>`` section
    yields 3n floats; the ``CELLS a b`` section yields either the
    VTK 5.1 ``OFFSETS`` / ``CONNECTIVITY`` form (``a`` offsets, ``b``
    connectivity indices) or the classic ``k i0 i1 ...`` per-cell
    form; the ``CELL_TYPES n`` section must list one VTK_TRIANGLE
    (5) per cell. Everything after the CELL_TYPES section (POINT_DATA,
    FIELD, ...) is ignored. A binary file, a non-UNSTRUCTURED_GRID
    dataset, a truncated section, a non-triangle cell, or an
    out-of-range index is a hard failure, so a changed writer cannot
    silently pass.
    """

    lines = text.splitlines()
    if len(lines) < 4:
        raise ValueError("VTK file has too few header lines")
    if not lines[0].startswith("# vtk DataFile Version"):
        raise ValueError(f"unexpected VTK header line: {lines[0]!r}")
    if lines[2].strip() != "ASCII":
        raise ValueError(f"VTK file is not ASCII: {lines[2]!r}")
    if lines[3].strip() != "DATASET UNSTRUCTURED_GRID":
        raise ValueError(
            f"VTK dataset is not UNSTRUCTURED_GRID: {lines[3]!r}"
        )
    # Tokens after the 4-line header, section by section. A token that
    # is not consumed by the section it belongs to is an error, never
    # silently skipped.
    rest = "\n".join(lines[4:])
    tokens = rest.split()
    pos = 0

    def take(expected: str) -> None:
        nonlocal pos
        if pos >= len(tokens) or tokens[pos] != expected:
            found = tokens[pos] if pos < len(tokens) else "<eof>"
            raise ValueError(f"expected VTK section {expected!r}, found {found!r}")
        pos += 1

    def take_int() -> int:
        nonlocal pos
        if pos >= len(tokens):
            raise ValueError("unexpected end of VTK file")
        try:
            value = int(tokens[pos])
        except ValueError as exc:
            raise ValueError(f"malformed VTK integer: {tokens[pos]!r}") from exc
        pos += 1
        return value

    def take_float() -> float:
        nonlocal pos
        if pos >= len(tokens):
            raise ValueError("unexpected end of VTK file")
        try:
            value = float(tokens[pos])
        except ValueError as exc:
            raise ValueError(f"malformed VTK number: {tokens[pos]!r}") from exc
        pos += 1
        return value

    take("POINTS")
    n_points = take_int()
    points_type = tokens[pos] if pos < len(tokens) else "<eof>"
    if points_type not in ("float", "double"):
        raise ValueError(f"unexpected POINTS type: {points_type!r}")
    pos += 1
    if n_points <= 0:
        raise ValueError(f"POINTS count is not positive: {n_points}")
    points: list[tuple[float, float, float]] = []
    for _ in range(n_points):
        points.append((take_float(), take_float(), take_float()))
    take("CELLS")
    cells_a = take_int()
    cells_b = take_int()
    triangles: list[tuple[int, int, int]] = []
    if pos < len(tokens) and tokens[pos] == "OFFSETS":
        # VTK 5.1 form: OFFSETS (a values, first 0, last b) then
        # CONNECTIVITY (b indices). a == n_cells + 1 here.
        pos += 1
        offsets_type = tokens[pos] if pos < len(tokens) else "<eof>"
        if offsets_type not in ("vtktypeint64", "int", "int64"):
            raise ValueError(f"unexpected OFFSETS type: {offsets_type!r}")
        pos += 1
        if cells_a < 2:
            raise ValueError(f"OFFSETS count too small: {cells_a}")
        offsets = [take_int() for _ in range(cells_a)]
        if offsets[0] != 0 or offsets[-1] != cells_b:
            raise ValueError(
                f"OFFSETS do not span the connectivity: {offsets[0]}..{offsets[-1]}"
                f" vs {cells_b}"
            )
        if any(b <= a for a, b in zip(offsets, offsets[1:])):
            raise ValueError("OFFSETS are not strictly increasing")
        take("CONNECTIVITY")
        conn_type = tokens[pos] if pos < len(tokens) else "<eof>"
        if conn_type not in ("vtktypeint64", "int", "int64"):
            raise ValueError(f"unexpected CONNECTIVITY type: {conn_type!r}")
        pos += 1
        connectivity = [take_int() for _ in range(cells_b)]
        for start, end in zip(offsets, offsets[1:]):
            cell = connectivity[start:end]
            if len(cell) != 3:
                raise ValueError(
                    f"probe mesh must be triangulated, found a {len(cell)}-gon"
                )
            for index in cell:
                if index < 0 or index >= n_points:
                    raise ValueError(f"polygon index out of range: {index}")
            triangles.append((cell[0], cell[1], cell[2]))
    else:
        # Classic form: cells_a cells, each "k i0 i1 ...".
        if cells_a <= 0:
            raise ValueError(f"CELLS count is not positive: {cells_a}")
        used = 0
        for _ in range(cells_a):
            count = take_int()
            if count != 3:
                raise ValueError(
                    f"probe mesh must be triangulated, found a {count}-gon"
                )
            tri: tuple[int, int, int] = (
                take_int(),
                take_int(),
                take_int(),
            )
            for index in tri:
                if index < 0 or index >= n_points:
                    raise ValueError(f"polygon index out of range: {index}")
            triangles.append(tri)
            used += 1 + count
        if used != cells_b:
            raise ValueError(
                f"CELLS size mismatch: read {used} values, header says {cells_b}"
            )
    take("CELL_TYPES")
    n_types = take_int()
    if n_types != len(triangles):
        raise ValueError(
            f"CELL_TYPES count {n_types} != cell count {len(triangles)}"
        )
    for _ in range(n_types):
        cell_type = take_int()
        if cell_type != VTK_TRIANGLE_TYPE:
            raise ValueError(
                f"probe mesh must be triangulated, found VTK cell type {cell_type}"
            )
    return {"points": points, "triangles": triangles}


# --- Gmsh 4.1 ASCII reading (stdlib only) ------------------------------------


def parse_gmsh41_ascii(text: str) -> dict[str, Any]:
    """Parse a Gmsh 4.1 ASCII ``.msh`` file into points + triangles.

    Line-driven section parsing, never blind number scanning: the
    ``$MeshFormat`` section must read ``4.1 0 8`` (ASCII, 8-byte
    size); the ``$Nodes`` section is a list of entity blocks, each
    ``<dim> <tag> <parametric> <numNodes>`` followed by that many
    1-based node tags and then that many ``x y z`` coordinate lines;
    the ``$Elements`` section is a list of entity blocks, each
    ``<dim> <tag> <elemType> <numElements>`` followed by that many
    ``<elemTag> <n1> <n2> <n3>`` lines with 1-based node tags. Only
    element type 2 (3-node triangle) is accepted. Any other
    ``$Section`` is skipped to its ``$EndSection``. A binary file, a
    wrong format version, a truncated section, a non-triangle element,
    or an out-of-range tag is a hard failure.
    """

    raw_lines = text.splitlines()
    lines = [line.strip() for line in raw_lines]
    if len(lines) < 4:
        raise ValueError("Gmsh file has too few lines")
    if lines[0] != "$MeshFormat":
        raise ValueError(f"expected $MeshFormat, found {lines[0]!r}")
    fmt_parts = lines[1].split()
    if len(fmt_parts) != 3:
        raise ValueError(f"malformed $MeshFormat line: {lines[1]!r}")
    if fmt_parts[0] != "4.1":
        raise ValueError(f"Gmsh version is not 4.1: {fmt_parts[0]!r}")
    if fmt_parts[1] != "0":
        raise ValueError(
            f"Gmsh file is not ASCII (file type {fmt_parts[1]!r})"
        )
    if fmt_parts[2] != "8":
        raise ValueError(f"Gmsh data size is not 8: {fmt_parts[2]!r}")
    if lines[2] != "$EndMeshFormat":
        raise ValueError(f"expected $EndMeshFormat, found {lines[2]!r}")
    pos = 3

    def take_int_field(fields: list[str], index: int, what: str) -> int:
        try:
            return int(fields[index])
        except (IndexError, ValueError) as exc:
            raise ValueError(f"malformed Gmsh {what}: {' '.join(fields)!r}") from exc

    def take_float_field(fields: list[str], index: int, what: str) -> float:
        try:
            return float(fields[index])
        except (IndexError, ValueError) as exc:
            raise ValueError(f"malformed Gmsh {what}: {' '.join(fields)!r}") from exc

    points_by_tag: dict[int, tuple[float, float, float]] = {}
    triangles: list[tuple[int, int, int]] = []
    seen_nodes = False
    seen_elements = False
    while pos < len(lines):
        line = lines[pos]
        pos += 1
        if line == "":
            continue
        if not line.startswith("$"):
            raise ValueError(f"expected a $Section line, found {line!r}")
        if line == "$Nodes":
            if seen_nodes:
                raise ValueError("duplicate $Nodes section")
            seen_nodes = True
            header = lines[pos].split()
            pos += 1
            if len(header) != 4:
                raise ValueError(f"malformed $Nodes header: {' '.join(header)!r}")
            num_blocks = take_int_field(header, 0, "$Nodes header")
            total_nodes = take_int_field(header, 1, "$Nodes header")
            if num_blocks <= 0 or total_nodes <= 0:
                raise ValueError(
                    f"$Nodes header counts are not positive: {num_blocks} {total_nodes}"
                )
            read_nodes = 0
            for _ in range(num_blocks):
                block = lines[pos].split()
                pos += 1
                if len(block) != 4:
                    raise ValueError(
                        f"malformed $Nodes block header: {' '.join(block)!r}"
                    )
                num_in_block = take_int_field(block, 3, "$Nodes block header")
                if num_in_block <= 0:
                    raise ValueError(
                        f"$Nodes block count is not positive: {num_in_block}"
                    )
                tags: list[int] = []
                for _ in range(num_in_block):
                    tags.append(take_int_field(lines[pos].split(), 0, "node tag"))
                    pos += 1
                for tag in tags:
                    fields = lines[pos].split()
                    pos += 1
                    if len(fields) != 3:
                        raise ValueError(
                            f"malformed node coordinates: {' '.join(fields)!r}"
                        )
                    coord = (
                        take_float_field(fields, 0, "node x"),
                        take_float_field(fields, 1, "node y"),
                        take_float_field(fields, 2, "node z"),
                    )
                    if tag in points_by_tag:
                        raise ValueError(f"duplicate node tag: {tag}")
                    points_by_tag[tag] = coord
                    read_nodes += 1
            if read_nodes != total_nodes:
                raise ValueError(
                    f"$Nodes count mismatch: read {read_nodes}, header says {total_nodes}"
                )
            if lines[pos] != "$EndNodes":
                raise ValueError(f"expected $EndNodes, found {lines[pos]!r}")
            pos += 1
        elif line == "$Elements":
            if seen_elements:
                raise ValueError("duplicate $Elements section")
            seen_elements = True
            header = lines[pos].split()
            pos += 1
            if len(header) != 4:
                raise ValueError(
                    f"malformed $Elements header: {' '.join(header)!r}"
                )
            num_blocks = take_int_field(header, 0, "$Elements header")
            total_elements = take_int_field(header, 1, "$Elements header")
            if num_blocks <= 0 or total_elements <= 0:
                raise ValueError(
                    f"$Elements header counts are not positive: {num_blocks} {total_elements}"
                )
            read_elements = 0
            for _ in range(num_blocks):
                block = lines[pos].split()
                pos += 1
                if len(block) != 4:
                    raise ValueError(
                        f"malformed $Elements block header: {' '.join(block)!r}"
                    )
                elem_type = take_int_field(block, 2, "$Elements block header")
                if elem_type != GMSH_TRIANGLE_TYPE:
                    raise ValueError(
                        f"probe mesh must be triangulated, found Gmsh element "
                        f"type {elem_type}"
                    )
                num_in_block = take_int_field(block, 3, "$Elements block header")
                if num_in_block <= 0:
                    raise ValueError(
                        f"$Elements block count is not positive: {num_in_block}"
                    )
                for _ in range(num_in_block):
                    fields = lines[pos].split()
                    pos += 1
                    if len(fields) != 4:
                        raise ValueError(
                            f"malformed element line: {' '.join(fields)!r}"
                        )
                    nodes = (
                        take_int_field(fields, 1, "element node"),
                        take_int_field(fields, 2, "element node"),
                        take_int_field(fields, 3, "element node"),
                    )
                    for tag in nodes:
                        if tag not in points_by_tag:
                            raise ValueError(f"element node tag out of range: {tag}")
                    triangles.append(nodes)
                    read_elements += 1
            if read_elements != total_elements:
                raise ValueError(
                    f"$Elements count mismatch: read {read_elements}, "
                    f"header says {total_elements}"
                )
            if lines[pos] != "$EndElements":
                raise ValueError(f"expected $EndElements, found {lines[pos]!r}")
            pos += 1
        else:
            # Any other section is skipped to its $End marker.
            end_marker = "$End" + line[1:]
            while pos < len(lines) and lines[pos] != end_marker:
                pos += 1
            if pos >= len(lines):
                raise ValueError(f"unterminated Gmsh section {line!r}")
            pos += 1
    if not seen_nodes:
        raise ValueError("$Nodes section not found")
    if not seen_elements:
        raise ValueError("$Elements section not found")
    if sorted(points_by_tag) != list(range(1, len(points_by_tag) + 1)):
        raise ValueError(
            f"node tags are not 1..{len(points_by_tag)}: {sorted(points_by_tag)}"
        )
    points = [points_by_tag[tag] for tag in sorted(points_by_tag)]
    # Gmsh node tags are 1-based; the triangle indices are 0-based.
    triangles0 = [(a - 1, b - 1, c - 1) for (a, b, c) in triangles]
    return {"points": points, "triangles": triangles0}


# --- Gates and assessment ----------------------------------------------------


def gate_results(
    *,
    meshio_version: str,
    vtk_volume_um3: float,
    vtk_area_um2: float,
    vtk_bounds_um: tuple[float, float, float, float, float, float],
    vtk_n_points: int,
    vtk_n_cells: int,
    msh_volume_um3: float,
    msh_area_um2: float,
    msh_bounds_um: tuple[float, float, float, float, float, float],
    msh_n_points: int,
    msh_n_cells: int,
    reread_vtk_volume_um3: float,
    reread_vtk_area_um2: float,
    reread_vtk_bounds_um: tuple[float, float, float, float, float, float],
    reread_vtk_n_points: int,
    reread_vtk_n_cells: int,
    reread_msh_volume_um3: float,
    reread_msh_area_um2: float,
    reread_msh_bounds_um: tuple[float, float, float, float, float, float],
    reread_msh_n_points: int,
    reread_msh_n_cells: int,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    return {
        "meshio_version_is_5.3.5": meshio_version == MESHIO_VERSION,
        "vtk_volume_within_1e-9": (
            rel_err(vtk_volume_um3, BOX_VOLUME_UM3) <= GATE_MAX_REL_BOX_ERROR
        ),
        "vtk_area_within_1e-9": (
            rel_err(vtk_area_um2, BOX_AREA_UM2) <= GATE_MAX_REL_BOX_ERROR
        ),
        "vtk_bounds_exact": vtk_bounds_um == BOX_BOUNDS_XYZ_UM,
        "vtk_n_points_is_8": vtk_n_points == BOX_N_POINTS,
        "vtk_n_cells_is_12": vtk_n_cells == BOX_N_CELLS,
        "msh_volume_within_1e-9": (
            rel_err(msh_volume_um3, BOX_VOLUME_UM3) <= GATE_MAX_REL_BOX_ERROR
        ),
        "msh_area_within_1e-9": (
            rel_err(msh_area_um2, BOX_AREA_UM2) <= GATE_MAX_REL_BOX_ERROR
        ),
        "msh_bounds_exact": msh_bounds_um == BOX_BOUNDS_XYZ_UM,
        "msh_n_points_is_8": msh_n_points == BOX_N_POINTS,
        "msh_n_cells_is_12": msh_n_cells == BOX_N_CELLS,
        "reread_vtk_volume_within_1e-9": (
            rel_err(reread_vtk_volume_um3, BOX_VOLUME_UM3)
            <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_vtk_area_within_1e-9": (
            rel_err(reread_vtk_area_um2, BOX_AREA_UM2)
            <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_vtk_bounds_exact": reread_vtk_bounds_um == BOX_BOUNDS_XYZ_UM,
        "reread_vtk_n_points_is_8": reread_vtk_n_points == BOX_N_POINTS,
        "reread_vtk_n_cells_is_12": reread_vtk_n_cells == BOX_N_CELLS,
        "reread_vtk_matches_meshio_volume_within_1e-9": (
            rel_err(reread_vtk_volume_um3, vtk_volume_um3)
            <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_vtk_matches_meshio_area_within_1e-9": (
            rel_err(reread_vtk_area_um2, vtk_area_um2)
            <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_msh_volume_within_1e-9": (
            rel_err(reread_msh_volume_um3, BOX_VOLUME_UM3)
            <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_msh_area_within_1e-9": (
            rel_err(reread_msh_area_um2, BOX_AREA_UM2)
            <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_msh_bounds_exact": reread_msh_bounds_um == BOX_BOUNDS_XYZ_UM,
        "reread_msh_n_points_is_8": reread_msh_n_points == BOX_N_POINTS,
        "reread_msh_n_cells_is_12": reread_msh_n_cells == BOX_N_CELLS,
        "reread_msh_matches_meshio_volume_within_1e-9": (
            rel_err(reread_msh_volume_um3, msh_volume_um3)
            <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_msh_matches_meshio_area_within_1e-9": (
            rel_err(reread_msh_area_um2, msh_area_um2)
            <= GATE_MAX_REL_REREAD_ERROR
        ),
    }


def assess_meshio_run(run: dict[str, Any]) -> MeshioRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded meshes, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag. Volumes and
    areas are recomputed from the recorded triangles with the same
    stdlib functions the adapter used.
    """

    try:
        vtk_mesh = run["mesh"]
        msh_mesh = run["msh_mesh"]
        meshio_numbers = run["meshio"]
        results = run["results"]
        vtk_points = [
            (float(p[0]), float(p[1]), float(p[2])) for p in vtk_mesh["points"]
        ]
        vtk_triangles = [
            (int(t[0]), int(t[1]), int(t[2])) for t in vtk_mesh["triangles"]
        ]
        msh_points = [
            (float(p[0]), float(p[1]), float(p[2])) for p in msh_mesh["points"]
        ]
        msh_triangles = [
            (int(t[0]), int(t[1]), int(t[2])) for t in msh_mesh["triangles"]
        ]
        reread_vtk_volume = mesh_volume_um3(vtk_points, vtk_triangles)
        reread_vtk_area = mesh_area_um2(vtk_points, vtk_triangles)
        reread_vtk_bounds = mesh_bounds_um(vtk_points)
        reread_vtk_sha = mesh_sha(vtk_points, vtk_triangles)
        reread_msh_volume = mesh_volume_um3(msh_points, msh_triangles)
        reread_msh_area = mesh_area_um2(msh_points, msh_triangles)
        reread_msh_bounds = mesh_bounds_um(msh_points)
        reread_msh_sha = mesh_sha(msh_points, msh_triangles)
        consistency = {
            "recorded_reread_vtk_volume_matches_recomputed": (
                rel_err(float(results["reread_vtk_volume_um3"]), reread_vtk_volume)
                <= GATE_MAX_REL_REREAD_ERROR
            ),
            "recorded_reread_vtk_area_matches_recomputed": (
                rel_err(float(results["reread_vtk_area_um2"]), reread_vtk_area)
                <= GATE_MAX_REL_REREAD_ERROR
            ),
            "recorded_reread_vtk_bounds_match_recomputed": (
                tuple(float(v) for v in results["reread_vtk_bounds_um"])
                == reread_vtk_bounds
            ),
            "recorded_vtk_mesh_sha_matches_recomputed": (
                str(run["mesh_sha256"]) == reread_vtk_sha
            ),
            "recorded_vtk_mesh_counts_match_parsed": (
                int(vtk_mesh["n_points"]) == len(vtk_points)
                and int(vtk_mesh["n_cells"]) == len(vtk_triangles)
            ),
            "recorded_reread_msh_volume_matches_recomputed": (
                rel_err(float(results["reread_msh_volume_um3"]), reread_msh_volume)
                <= GATE_MAX_REL_REREAD_ERROR
            ),
            "recorded_reread_msh_area_matches_recomputed": (
                rel_err(float(results["reread_msh_area_um2"]), reread_msh_area)
                <= GATE_MAX_REL_REREAD_ERROR
            ),
            "recorded_reread_msh_bounds_match_recomputed": (
                tuple(float(v) for v in results["reread_msh_bounds_um"])
                == reread_msh_bounds
            ),
            "recorded_msh_mesh_sha_matches_recomputed": (
                str(run["msh_mesh_sha256"]) == reread_msh_sha
            ),
            "recorded_msh_mesh_counts_match_parsed": (
                int(msh_mesh["n_points"]) == len(msh_points)
                and int(msh_mesh["n_cells"]) == len(msh_triangles)
            ),
            "recorded_vtk_and_msh_meshes_agree": (
                reread_vtk_sha == reread_msh_sha
            ),
        }
        gates = gate_results(
            meshio_version=str(run["meshio_version"]),
            vtk_volume_um3=float(meshio_numbers["vtk_volume_um3"]),
            vtk_area_um2=float(meshio_numbers["vtk_area_um2"]),
            vtk_bounds_um=_bounds_tuple(meshio_numbers["vtk_bounds_um"]),
            vtk_n_points=int(meshio_numbers["vtk_n_points"]),
            vtk_n_cells=int(meshio_numbers["vtk_n_cells"]),
            msh_volume_um3=float(meshio_numbers["msh_volume_um3"]),
            msh_area_um2=float(meshio_numbers["msh_area_um2"]),
            msh_bounds_um=_bounds_tuple(meshio_numbers["msh_bounds_um"]),
            msh_n_points=int(meshio_numbers["msh_n_points"]),
            msh_n_cells=int(meshio_numbers["msh_n_cells"]),
            reread_vtk_volume_um3=reread_vtk_volume,
            reread_vtk_area_um2=reread_vtk_area,
            reread_vtk_bounds_um=reread_vtk_bounds,
            reread_vtk_n_points=len(vtk_points),
            reread_vtk_n_cells=len(vtk_triangles),
            reread_msh_volume_um3=reread_msh_volume,
            reread_msh_area_um2=reread_msh_area,
            reread_msh_bounds_um=reread_msh_bounds,
            reread_msh_n_points=len(msh_points),
            reread_msh_n_cells=len(msh_triangles),
        )
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and all(gates.values())
            and all(consistency.values())
        )
        return MeshioRunAssessment(
            record_schema=run["schema"],
            vtk_volume_um3=float(meshio_numbers["vtk_volume_um3"]),
            vtk_area_um2=float(meshio_numbers["vtk_area_um2"]),
            vtk_bounds_um=_bounds_tuple(meshio_numbers["vtk_bounds_um"]),
            vtk_n_points=int(meshio_numbers["vtk_n_points"]),
            vtk_n_cells=int(meshio_numbers["vtk_n_cells"]),
            msh_volume_um3=float(meshio_numbers["msh_volume_um3"]),
            msh_area_um2=float(meshio_numbers["msh_area_um2"]),
            msh_bounds_um=_bounds_tuple(meshio_numbers["msh_bounds_um"]),
            msh_n_points=int(meshio_numbers["msh_n_points"]),
            msh_n_cells=int(meshio_numbers["msh_n_cells"]),
            reread_vtk_volume_um3=reread_vtk_volume,
            reread_vtk_area_um2=reread_vtk_area,
            reread_vtk_bounds_um=reread_vtk_bounds,
            reread_vtk_n_points=len(vtk_points),
            reread_vtk_n_cells=len(vtk_triangles),
            reread_msh_volume_um3=reread_msh_volume,
            reread_msh_area_um2=reread_msh_area,
            reread_msh_bounds_um=reread_msh_bounds,
            reread_msh_n_points=len(msh_points),
            reread_msh_n_cells=len(msh_triangles),
            rel_vtk_volume_error=rel_err(
                float(meshio_numbers["vtk_volume_um3"]), BOX_VOLUME_UM3
            ),
            rel_vtk_area_error=rel_err(
                float(meshio_numbers["vtk_area_um2"]), BOX_AREA_UM2
            ),
            rel_msh_volume_error=rel_err(
                float(meshio_numbers["msh_volume_um3"]), BOX_VOLUME_UM3
            ),
            rel_msh_area_error=rel_err(
                float(meshio_numbers["msh_area_um2"]), BOX_AREA_UM2
            ),
            rel_reread_vtk_volume_error=rel_err(reread_vtk_volume, BOX_VOLUME_UM3),
            rel_reread_vtk_area_error=rel_err(reread_vtk_area, BOX_AREA_UM2),
            rel_reread_msh_volume_error=rel_err(reread_msh_volume, BOX_VOLUME_UM3),
            rel_reread_msh_area_error=rel_err(reread_msh_area, BOX_AREA_UM2),
            return_code=int(results["return_code"]),
            solver_success=bool(results["solver_success"]),
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"meshio run record is missing required fields: {exc}"
        ) from exc


def _bounds_tuple(bounds: Any) -> tuple[float, float, float, float, float, float]:
    """One ``mesh.bounds``-style (xmin, xmax, ymin, ymax, zmin, zmax)."""

    values = tuple(float(v) for v in bounds)
    if len(values) != 6:
        raise ValueError(f"expected 6 bounds, got {len(values)}")
    return (values[0], values[1], values[2], values[3], values[4], values[5])


# --- Discovery (lazy import, same selection as the PyVista adapter) ---------


def _discovered_parent(explicit: str | None = None) -> Path | None:
    """Parent directory of the discovered ``meshio`` package, or None."""

    location = discover_meshio(explicit)
    if location is None:
        return None
    return Path(location).parent


def _import_selected(module_name: str, explicit: str | None = None) -> Any | None:
    """Import ``module_name`` from the installation discovery selected.

    The discovered location (explicit path, ``TEXTLAYOUT_MESHIO``,
    or the ambient package) is put at the front of ``sys.path``
    first, so version checks and execution use the same installation
    discovery selected. When a *different* copy of the module is
    already loaded (its origin is not under the selected location),
    it -- and every cached submodule under it -- is evicted and
    re-imported from the selected one; selection means selection.
    When discovery is neutralised (``sys.modules`` holds ``None``),
    the import raises and None is returned.
    """

    parent = _discovered_parent(explicit)
    parent_str = str(parent) if parent is not None else None
    if parent_str is not None and parent_str not in sys.path:
        sys.path.insert(0, parent_str)
    existing = sys.modules.get(module_name)
    if existing is not None and parent_str is not None:
        origin = getattr(existing, "__file__", None)
        if origin is None:
            spec = getattr(existing, "__spec__", None)
            origin = getattr(spec, "origin", None) if spec is not None else None
        if origin is not None and not str(origin).startswith(parent_str + os.sep):
            # Evict the cached module *and* its submodules: deleting
            # only ``meshio`` leaves ``meshio.*`` cached, so the
            # selected package's initializer would reuse the previous
            # installation's readers, writers, and helpers while
            # reporting the selected package's version.
            for key in [
                name
                for name in sys.modules
                if name == module_name or name.startswith(module_name + ".")
            ]:
                del sys.modules[key]
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


def _import_meshio(explicit: str | None = None) -> Any | None:
    """Import ``meshio`` from the installation discovery selected."""

    return _import_selected("meshio", explicit)


def meshio_version(explicit: str | None = None) -> str | None:
    """Installed ``meshio`` version from the discovered installation, or None.

    Meshio exposes ``__version__`` (``5.3.5``, read from distribution
    metadata), which is authoritative for the importable module; the
    distribution metadata is the fallback. The module must be
    discoverable first: distribution metadata alone must not report
    a version for a module that discovery has neutralised.
    """

    module = _import_meshio(explicit)
    if module is None:
        return None
    version = getattr(module, "__version__", None)
    if isinstance(version, str):
        return version
    try:
        return importlib.metadata.version("meshio")
    except importlib.metadata.PackageNotFoundError:
        return None


def discover_meshio(explicit: str | None = None) -> str | None:
    """Return the installed ``meshio`` package location, or None.

    Order: explicit path, ``TEXTLAYOUT_MESHIO``, then the importable
    ``meshio`` package. Discovery never installs, downloads, or
    executes any Meshio workload beyond the version import.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(MESHIO_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "__init__.py":
            return str(candidate.parent)
        if candidate.is_dir():
            if (candidate / "meshio" / "__init__.py").is_file():
                return str(candidate / "meshio")
            if (candidate / "__init__.py").is_file():
                return str(candidate)
    try:
        spec = importlib.util.find_spec("meshio")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def meshio_available(explicit: str | None = None) -> bool:
    """True only when the pinned Meshio 5.3.5 is present."""

    if discover_meshio(explicit) is None:
        return False
    return meshio_version(explicit) == MESHIO_VERSION


def _distribution_version(name: str) -> str | None:
    """Installed distribution version, or None (informational only)."""

    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _meshio_mesh_numbers(mesh: Any) -> dict[str, Any]:
    """Volume/area/bounds/counts from a Meshio-read mesh (stdlib math).

    ``mesh`` is a ``meshio.Mesh`` (or a fake with the same shape):
    ``points`` is an array-like of ``[x, y, z]`` rows and
    ``cells_dict`` maps ``"triangle"`` to an array-like of index
    triples. The probe mesh must contain exactly the triangle block.
    """

    try:
        cells_dict = mesh.cells_dict
        points_raw = mesh.points
    except AttributeError as exc:
        raise ValueError(f"meshio mesh has no points/cells: {exc}") from exc
    if set(cells_dict.keys()) != {"triangle"}:
        raise ValueError(
            f"probe mesh must contain only triangles, found {sorted(cells_dict)}"
        )
    points = [
        (float(row[0]), float(row[1]), float(row[2])) for row in points_raw
    ]
    triangles = [
        (int(row[0]), int(row[1]), int(row[2])) for row in cells_dict["triangle"]
    ]
    for tri in triangles:
        for index in tri:
            if index < 0 or index >= len(points):
                raise ValueError(f"mesh cell index out of range: {index}")
    return {
        "volume_um3": mesh_volume_um3(points, triangles),
        "area_um2": mesh_area_um2(points, triangles),
        "bounds_um": list(mesh_bounds_um(points)),
        "n_points": len(points),
        "n_cells": len(triangles),
    }


def _read_meshio_mesh(meshio_module: Any, path: Path) -> dict[str, Any]:
    """Read one file with Meshio and measure it, or raise ValueError.

    A failed ``meshio.read`` does not raise -- it prints the error
    and calls ``sys.exit(1)`` -- so ``SystemExit`` is caught here
    alongside ``Exception`` and converted to ``ValueError``; a failed
    read is a failed result, never a dead process.
    """

    try:
        mesh = meshio_module.read(str(path))
    except (Exception, SystemExit) as exc:  # noqa: BLE001 - meshio exits on failure
        raise ValueError(f"meshio could not read {path}: {type(exc).__name__}") from exc
    return _meshio_mesh_numbers(mesh)


def _validated_quantity_evidence(result: SimulationResult) -> QuantityEvidence | None:
    """Validate an executed result from its own data; never trust the cached flag.

    Returns the shared-contract :class:`QuantityEvidence` for the
    headline Meshio-read VTK volume when -- and only when -- the
    result's own numbers, recomputed against the analytic constants,
    pass *every* acceptance gate (volumes, areas, bounds, and point /
    cell counts for both formats) and the retained solver outputs
    exist, are non-empty, and re-validate by content: the retained
    run record is re-judged by :func:`assess_meshio_run` (which
    recomputes from the recorded meshes and never trusts the flag),
    and the retained VTK and Gmsh files are re-parsed with the
    stdlib parsers and their recomputed numbers must match the
    claimed numbers. A result whose artifacts were deleted, replaced
    with unrelated content, or whose quantities were tampered with,
    or whose ``all_gates_pass`` flag was forged returns None: the
    flag alone can never mint ``PHYSICS_VERIFIED``. The contract
    model's own validator is the last word: it re-enforces file
    existence, finite values, and error within tolerance
    structurally.
    """

    if result.solver != "meshio" or result.status != "executed":
        return None
    quantities = result.extracted_quantities
    if quantities.get("all_gates_pass") is not True:
        return None
    required = (
        "vtk_volume_um3",
        "vtk_area_um2",
        "msh_volume_um3",
        "msh_area_um2",
        "reread_vtk_volume_um3",
        "reread_vtk_area_um2",
        "reread_msh_volume_um3",
        "reread_msh_area_um2",
    )
    values: dict[str, float] = {}
    for key in required:
        value = quantities.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        number = float(value)
        if not math.isfinite(number):
            return None
        values[key] = number
    # Recompute every gated error from the extracted numbers; the
    # stored ``rel_*`` fields are never trusted on their own.
    if rel_err(values["vtk_volume_um3"], BOX_VOLUME_UM3) > GATE_MAX_REL_BOX_ERROR:
        return None
    if rel_err(values["vtk_area_um2"], BOX_AREA_UM2) > GATE_MAX_REL_BOX_ERROR:
        return None
    if rel_err(values["msh_volume_um3"], BOX_VOLUME_UM3) > GATE_MAX_REL_BOX_ERROR:
        return None
    if rel_err(values["msh_area_um2"], BOX_AREA_UM2) > GATE_MAX_REL_BOX_ERROR:
        return None
    if (
        rel_err(values["reread_vtk_volume_um3"], BOX_VOLUME_UM3)
        > GATE_MAX_REL_REREAD_ERROR
    ):
        return None
    if (
        rel_err(values["reread_vtk_area_um2"], BOX_AREA_UM2)
        > GATE_MAX_REL_REREAD_ERROR
    ):
        return None
    if (
        rel_err(values["reread_msh_volume_um3"], BOX_VOLUME_UM3)
        > GATE_MAX_REL_REREAD_ERROR
    ):
        return None
    if (
        rel_err(values["reread_msh_area_um2"], BOX_AREA_UM2)
        > GATE_MAX_REL_REREAD_ERROR
    ):
        return None
    # Bounds and counts are acceptance gates too: a result whose
    # bounds moved or whose mesh lost a point must not verify even
    # when its volumes and areas still read correctly.
    try:
        for key in (
            "vtk_bounds_um",
            "msh_bounds_um",
            "reread_vtk_bounds_um",
            "reread_msh_bounds_um",
        ):
            if _bounds_tuple(quantities.get(key)) != BOX_BOUNDS_XYZ_UM:
                return None
        for key in (
            "vtk_n_points",
            "vtk_n_cells",
            "msh_n_points",
            "msh_n_cells",
            "reread_vtk_n_points",
            "reread_vtk_n_cells",
            "reread_msh_n_points",
            "reread_msh_n_cells",
        ):
            count = quantities.get(key)
            if isinstance(count, bool) or not isinstance(count, int):
                return None
            expected = BOX_N_POINTS if "n_points" in key else BOX_N_CELLS
            if count != expected:
                return None
    except (TypeError, ValueError):
        return None
    artifacts = result.artifacts
    output_files: list[str] = []
    for key in ("run", "vtk", "msh"):
        path = artifacts.get(key)
        if not isinstance(path, str) or not path:
            return None
        output_files.append(path)
    try:
        # The retained run record must re-judge clean from its own
        # recorded meshes, and the retained files must re-parse to
        # the claimed numbers: replacing a mesh file with unrelated
        # (even valid, non-empty) content must fail verification.
        run_record = json.loads(Path(output_files[0]).read_bytes())
        if not isinstance(run_record, dict):
            return None
        if not assess_meshio_run(run_record).all_gates_pass:
            return None
        vtk_parsed = parse_vtk_unstructured_ascii(
            Path(output_files[1]).read_text(encoding="utf-8")
        )
        msh_parsed = parse_gmsh41_ascii(
            Path(output_files[2]).read_text(encoding="utf-8")
        )
        for parsed, volume_key, area_key in (
            (vtk_parsed, "vtk_volume_um3", "vtk_area_um2"),
            (msh_parsed, "msh_volume_um3", "msh_area_um2"),
        ):
            points = parsed["points"]
            triangles = parsed["triangles"]
            if len(points) != BOX_N_POINTS or len(triangles) != BOX_N_CELLS:
                return None
            if mesh_bounds_um(points) != BOX_BOUNDS_XYZ_UM:
                return None
            if (
                rel_err(mesh_volume_um3(points, triangles), values[volume_key])
                > GATE_MAX_REL_REREAD_ERROR
            ):
                return None
            if (
                rel_err(mesh_area_um2(points, triangles), values[area_key])
                > GATE_MAX_REL_REREAD_ERROR
            ):
                return None
        if mesh_sha(vtk_parsed["points"], vtk_parsed["triangles"]) != mesh_sha(
            msh_parsed["points"], msh_parsed["triangles"]
        ):
            return None
        return QuantityEvidence(
            quantity="mesh-io-probe triangulated-box volume vs "
            "predeclared 30000.0 um^3",
            target_value=BOX_VOLUME_UM3,
            target_unit="um^3",
            extracted_value=values["vtk_volume_um3"],
            extracted_unit="um^3",
            error_percent=rel_err(values["vtk_volume_um3"], BOX_VOLUME_UM3) * 100.0,
            tolerance_percent=GATE_MAX_REL_BOX_ERROR * 100.0,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"meshio {MESHIO_VERSION}",
            parser="textlayout.solvers.meshio_adapter.MeshioAdapter.parse",
            output_files=output_files,
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class MeshioAdapter:
    """Fixed-probe Meshio adapter satisfying ``SolverAdapter``."""

    name: str = "meshio"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_meshio(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return meshio_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed mesh-I/O smoke-case input; no build is run here.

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
                solver="meshio",
                readiness_level=0,
                reason=f"meshio probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="meshio",
                readiness_level=0,
                reason=f"meshio probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / "meshio_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="meshio",
            readiness_level=2,
            reason="meshio mesh-I/O probe input prepared; no build run.",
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
        """Build the probe mesh with Meshio, write, re-read, compare.

        ``executable`` is accepted for protocol conformance only: this
        adapter executes in-process (there is no separate solver
        binary; the clipper2 module adapter follows the same
        convention). The installation executed is the one
        :func:`discover_meshio` selects (explicit path,
        ``TEXTLAYOUT_MESHIO``, or the ambient package), resolved
        through :func:`_import_meshio`, so an isolated install
        pointed at by the environment is actually the one that runs.
        """

        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="meshio",
                readiness_level=prepared.readiness_level,
                reason="Prepared meshio run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = MeshioInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="meshio",
                readiness_level=prepared.readiness_level,
                reason=f"meshio probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="meshio",
                readiness_level=prepared.readiness_level,
                reason=(
                    "Meshio 5.3.5 is not installed; "
                    "returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # Static imports would make mypy resolve the optional
        # ``meshio`` package, which is not installed in every CI
        # configuration (it is an optional extra); importlib keeps
        # the discovery lazy and the adapter type-checkable. The
        # import resolves through discovery, so the selected
        # isolated installation is the one that runs (see
        # _import_meshio); it returns None instead of raising when
        # no installation is importable.
        meshio_module = _import_meshio()
        if meshio_module is None:
            return SimulationResult(
                status="skipped",
                solver="meshio",
                readiness_level=prepared.readiness_level,
                reason=(
                    "meshio is not importable (discovery selected no "
                    "installation); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            # The probe writes ASCII on purpose (the stdlib re-readers
            # need readable text). Meshio's VTK writer prints a
            # "VTK ASCII files are only meant for debugging" notice to
            # stderr via rich (``meshio._common.warn``) on the ASCII
            # write; that notice is expected and harmless, not a
            # failure, and it is not a ``warnings`` warning, so it
            # cannot be filtered with ``catch_warnings``.
            mesh = meshio_module.Mesh(
                [list(p) for p in inputs.box_points],
                [("triangle", [list(t) for t in inputs.box_triangles])],
            )
            vtk_path = out / inputs.vtk_file
            meshio_module.write(
                str(vtk_path), mesh, file_format="vtk", binary=False
            )
            msh_path = out / inputs.msh_file
            meshio_module.write(
                str(msh_path), mesh, file_format="gmsh", binary=False
            )
            require_artifact(vtk_path, "meshio probe mesh (VTK)")
            require_artifact(msh_path, "meshio probe mesh (Gmsh)")
            vtk_bytes = vtk_path.read_bytes()
            vtk_text = vtk_bytes.decode("utf-8")
            vtk_sha = hashlib.sha256(vtk_bytes).hexdigest()
            msh_bytes = msh_path.read_bytes()
            msh_text = msh_bytes.decode("utf-8")
            msh_sha = hashlib.sha256(msh_bytes).hexdigest()
            # Meshio's own re-read of both files it just wrote.
            vtk_numbers = _read_meshio_mesh(meshio_module, vtk_path)
            msh_numbers = _read_meshio_mesh(meshio_module, msh_path)
            # Independent stdlib re-reads of both files.
            vtk_parsed = parse_vtk_unstructured_ascii(vtk_text)
            vtk_points = vtk_parsed["points"]
            vtk_triangles = vtk_parsed["triangles"]
            reread_vtk_volume = mesh_volume_um3(vtk_points, vtk_triangles)
            reread_vtk_area = mesh_area_um2(vtk_points, vtk_triangles)
            reread_vtk_bounds = mesh_bounds_um(vtk_points)
            reread_vtk_sha = mesh_sha(vtk_points, vtk_triangles)
            msh_parsed = parse_gmsh41_ascii(msh_text)
            msh_points = msh_parsed["points"]
            msh_triangles = msh_parsed["triangles"]
            reread_msh_volume = mesh_volume_um3(msh_points, msh_triangles)
            reread_msh_area = mesh_area_um2(msh_points, msh_triangles)
            reread_msh_bounds = mesh_bounds_um(msh_points)
            reread_msh_sha = mesh_sha(msh_points, msh_triangles)
            gates = gate_results(
                meshio_version=meshio_version() or "",
                vtk_volume_um3=float(vtk_numbers["volume_um3"]),
                vtk_area_um2=float(vtk_numbers["area_um2"]),
                vtk_bounds_um=_bounds_tuple(vtk_numbers["bounds_um"]),
                vtk_n_points=int(vtk_numbers["n_points"]),
                vtk_n_cells=int(vtk_numbers["n_cells"]),
                msh_volume_um3=float(msh_numbers["volume_um3"]),
                msh_area_um2=float(msh_numbers["area_um2"]),
                msh_bounds_um=_bounds_tuple(msh_numbers["bounds_um"]),
                msh_n_points=int(msh_numbers["n_points"]),
                msh_n_cells=int(msh_numbers["n_cells"]),
                reread_vtk_volume_um3=reread_vtk_volume,
                reread_vtk_area_um2=reread_vtk_area,
                reread_vtk_bounds_um=reread_vtk_bounds,
                reread_vtk_n_points=len(vtk_points),
                reread_vtk_n_cells=len(vtk_triangles),
                reread_msh_volume_um3=reread_msh_volume,
                reread_msh_area_um2=reread_msh_area,
                reread_msh_bounds_um=reread_msh_bounds,
                reread_msh_n_points=len(msh_points),
                reread_msh_n_cells=len(msh_triangles),
            )
            record: dict[str, Any] = {
                "schema": "textlayout.meshio-mesh-run.v1",
                "engine": (
                    "Meshio 5.3.5 MeshioProbe: triangulated Box "
                    "(0,0,0)-(60,50,10); volume/area/bounds/n_points/n_cells; "
                    "ASCII 'MeshioProbe.vtk' (VTK 5.1 UNSTRUCTURED_GRID) + "
                    "ASCII 'MeshioProbe.msh' (Gmsh 4.1) write; meshio re-read "
                    "+ stdlib VTK re-read + stdlib Gmsh re-read"
                ),
                "producer": (
                    "textlayout.solvers.meshio_adapter.MeshioAdapter.execute"
                ),
                "meshio_version": MESHIO_VERSION,
                "numpy_version": _distribution_version("numpy"),
                "rich_version": _distribution_version("rich"),
                "wheel_sha256": MESHIO_WHEEL_SHA256,
                "git_pin": MESHIO_PIN,
                "component_name": inputs.component_name,
                "vtk_file": inputs.vtk_file,
                "vtk_sha256": vtk_sha,
                "vtk_bytes": len(vtk_bytes),
                "msh_file": inputs.msh_file,
                "msh_sha256": msh_sha,
                "msh_bytes": len(msh_bytes),
                "mesh": {
                    "n_points": len(vtk_points),
                    "n_cells": len(vtk_triangles),
                    "points": [list(p) for p in vtk_points],
                    "triangles": [list(t) for t in vtk_triangles],
                },
                "mesh_sha256": reread_vtk_sha,
                "msh_mesh": {
                    "n_points": len(msh_points),
                    "n_cells": len(msh_triangles),
                    "points": [list(p) for p in msh_points],
                    "triangles": [list(t) for t in msh_triangles],
                },
                "msh_mesh_sha256": reread_msh_sha,
                "meshio": {
                    "vtk_volume_um3": float(vtk_numbers["volume_um3"]),
                    "vtk_area_um2": float(vtk_numbers["area_um2"]),
                    "vtk_bounds_um": list(vtk_numbers["bounds_um"]),
                    "vtk_n_points": int(vtk_numbers["n_points"]),
                    "vtk_n_cells": int(vtk_numbers["n_cells"]),
                    "msh_volume_um3": float(msh_numbers["volume_um3"]),
                    "msh_area_um2": float(msh_numbers["area_um2"]),
                    "msh_bounds_um": list(msh_numbers["bounds_um"]),
                    "msh_n_points": int(msh_numbers["n_points"]),
                    "msh_n_cells": int(msh_numbers["n_cells"]),
                },
                "results": {
                    "vtk_volume_um3": float(vtk_numbers["volume_um3"]),
                    "vtk_area_um2": float(vtk_numbers["area_um2"]),
                    "vtk_bounds_um": list(vtk_numbers["bounds_um"]),
                    "vtk_n_points": int(vtk_numbers["n_points"]),
                    "vtk_n_cells": int(vtk_numbers["n_cells"]),
                    "msh_volume_um3": float(msh_numbers["volume_um3"]),
                    "msh_area_um2": float(msh_numbers["area_um2"]),
                    "msh_bounds_um": list(msh_numbers["bounds_um"]),
                    "msh_n_points": int(msh_numbers["n_points"]),
                    "msh_n_cells": int(msh_numbers["n_cells"]),
                    "reread_vtk_volume_um3": reread_vtk_volume,
                    "reread_vtk_area_um2": reread_vtk_area,
                    "reread_vtk_bounds_um": list(reread_vtk_bounds),
                    "reread_vtk_n_points": len(vtk_points),
                    "reread_vtk_n_cells": len(vtk_triangles),
                    "reread_msh_volume_um3": reread_msh_volume,
                    "reread_msh_area_um2": reread_msh_area,
                    "reread_msh_bounds_um": list(reread_msh_bounds),
                    "reread_msh_n_points": len(msh_points),
                    "reread_msh_n_cells": len(msh_triangles),
                    "rel_vtk_volume_error": rel_err(
                        float(vtk_numbers["volume_um3"]), BOX_VOLUME_UM3
                    ),
                    "rel_vtk_area_error": rel_err(
                        float(vtk_numbers["area_um2"]), BOX_AREA_UM2
                    ),
                    "rel_msh_volume_error": rel_err(
                        float(msh_numbers["volume_um3"]), BOX_VOLUME_UM3
                    ),
                    "rel_msh_area_error": rel_err(
                        float(msh_numbers["area_um2"]), BOX_AREA_UM2
                    ),
                    "rel_reread_vtk_volume_error": rel_err(
                        reread_vtk_volume, BOX_VOLUME_UM3
                    ),
                    "rel_reread_vtk_area_error": rel_err(
                        reread_vtk_area, BOX_AREA_UM2
                    ),
                    "rel_reread_msh_volume_error": rel_err(
                        reread_msh_volume, BOX_VOLUME_UM3
                    ),
                    "rel_reread_msh_area_error": rel_err(
                        reread_msh_area, BOX_AREA_UM2
                    ),
                    "return_code": 0,
                    "solver_success": True,
                    "runtime_seconds": time.perf_counter() - started,
                },
                "gates": {
                    "max_rel_box_error": GATE_MAX_REL_BOX_ERROR,
                    "max_rel_reread_error": GATE_MAX_REL_REREAD_ERROR,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    "meshio_smoke_input.json": hashlib.sha256(
                        Path(artifacts["input"]).read_bytes()
                    ).hexdigest(),
                },
                "output_file_hashes": {
                    inputs.vtk_file: vtk_sha,
                    inputs.msh_file: msh_sha,
                },
            }
            run_path = out / "meshio_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "meshio run record")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="meshio",
                readiness_level=prepared.readiness_level,
                reason=f"meshio mesh probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "vtk_volume_um3": float(vtk_numbers["volume_um3"]),
            "vtk_area_um2": float(vtk_numbers["area_um2"]),
            "vtk_bounds_um": list(vtk_numbers["bounds_um"]),
            "vtk_n_points": int(vtk_numbers["n_points"]),
            "vtk_n_cells": int(vtk_numbers["n_cells"]),
            "msh_volume_um3": float(msh_numbers["volume_um3"]),
            "msh_area_um2": float(msh_numbers["area_um2"]),
            "msh_bounds_um": list(msh_numbers["bounds_um"]),
            "msh_n_points": int(msh_numbers["n_points"]),
            "msh_n_cells": int(msh_numbers["n_cells"]),
            "reread_vtk_volume_um3": reread_vtk_volume,
            "reread_vtk_area_um2": reread_vtk_area,
            "reread_vtk_bounds_um": list(reread_vtk_bounds),
            "reread_vtk_n_points": len(vtk_points),
            "reread_vtk_n_cells": len(vtk_triangles),
            "reread_msh_volume_um3": reread_msh_volume,
            "reread_msh_area_um2": reread_msh_area,
            "reread_msh_bounds_um": list(reread_msh_bounds),
            "reread_msh_n_points": len(msh_points),
            "reread_msh_n_cells": len(msh_triangles),
            "rel_vtk_volume_error": rel_err(
                float(vtk_numbers["volume_um3"]), BOX_VOLUME_UM3
            ),
            "rel_vtk_area_error": rel_err(
                float(vtk_numbers["area_um2"]), BOX_AREA_UM2
            ),
            "rel_msh_volume_error": rel_err(
                float(msh_numbers["volume_um3"]), BOX_VOLUME_UM3
            ),
            "rel_msh_area_error": rel_err(
                float(msh_numbers["area_um2"]), BOX_AREA_UM2
            ),
            "rel_reread_vtk_volume_error": rel_err(
                reread_vtk_volume, BOX_VOLUME_UM3
            ),
            "rel_reread_vtk_area_error": rel_err(reread_vtk_area, BOX_AREA_UM2),
            "rel_reread_msh_volume_error": rel_err(
                reread_msh_volume, BOX_VOLUME_UM3
            ),
            "rel_reread_msh_area_error": rel_err(reread_msh_area, BOX_AREA_UM2),
            "all_gates_pass": all_pass,
            "meshio_version": MESHIO_VERSION,
            "wheel_sha256": MESHIO_WHEEL_SHA256,
            "git_pin": MESHIO_PIN,
        }
        artifacts.update(
            {
                "run": str(out / "meshio_run.json"),
                "vtk": str(out / inputs.vtk_file),
                "msh": str(out / inputs.msh_file),
            }
        )
        return SimulationResult(
            status="executed",
            solver="meshio",
            readiness_level=4 if all_pass else 3,
            reason=(
                "Meshio 5.3.5 mesh-I/O probe executed; independently re-read "
                "volumes, areas, and bounds agree with the predeclared "
                "geometry within the gates, and with Meshio's own reported "
                "numbers and its own re-reads of the written files."
                if all_pass
                else "Meshio 5.3.5 mesh-I/O probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                float(vtk_numbers["volume_um3"]),
                BOX_VOLUME_UM3,
                GATE_MAX_REL_BOX_ERROR * 100.0,
                "meshio-read VTK triangulated-box volume vs predeclared 30000.0 um^3",
            ),
            warnings=(
                "Fixed mesh-I/O probe only; other mesh formats, binary "
                "files, POLYDATA VTK input, time series, and the CLI are "
                "out of scope -- see docs/integrations/meshio.md.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"meshio {MESHIO_VERSION}",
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

    def parse(self, output: Path) -> MeshioRunAssessment:
        """Read a ``meshio_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "meshio_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(
                f"meshio run record is missing or invalid: {exc}"
            ) from exc
        if not isinstance(record, dict):
            raise ValueError("meshio run record is not a JSON object")
        return assess_meshio_run(record)

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result re-validates from its own data.

        The cached ``all_gates_pass`` flag is necessary but never
        sufficient: the numbers are recomputed against the analytic
        constants, and the retained run record, VTK file, and Gmsh
        file must exist and be non-empty (see
        :func:`_validated_quantity_evidence`).
        """

        return _validated_quantity_evidence(result) is not None

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the Meshio 5.3.5 mesh-I/O probe (one
        triangulated 60 x 50 x 10 um box) writes an ASCII VTK file and
        an ASCII Gmsh file whose independently re-read volumes, areas,
        and bounds agree with the predeclared geometry and with
        Meshio's own reported numbers and its own re-reads of the
        written files within the stated gates. No other-format, binary,
        POLYDATA-input, time-series, CLI, or full-toolkit claim is
        implied.

        Promotion to ``PHYSICS_VERIFIED`` is routed through the
        shared evidence contract: the headline quantity is built as
        a :class:`QuantityEvidence` (whose validator enforces
        file existence, finite values, and error within tolerance)
        and the validated record is included as
        ``quantity_evidence``. An executed result that fails that
        validation is ``SIMULATION_INVALID``, however its cached
        ``all_gates_pass`` flag reads.
        """

        quantity_evidence: dict[str, Any] | None = None
        if result.status == "skipped":
            status = EvidenceStatus.SKIPPED_SOLVER_ABSENT
        elif result.status == "prepared":
            status = EvidenceStatus.SIMULATION_INPUT_PREPARED
        elif result.status == "failed":
            status = EvidenceStatus.FAILED
        elif result.status == "executed":
            validated = _validated_quantity_evidence(result)
            if validated is not None:
                status = EvidenceStatus.PHYSICS_VERIFIED
                quantity_evidence = validated.model_dump(mode="json")
            else:
                status = EvidenceStatus.SIMULATION_INVALID
        else:
            status = EvidenceStatus.FAILED
        return {
            "schema": "textlayout.meshio-adapter-evidence.v1",
            "solver": "meshio",
            "required_meshio_version": MESHIO_VERSION,
            "meshio_version": MESHIO_VERSION,
            "wheel_sha256": MESHIO_WHEEL_SHA256,
            "source_pin": MESHIO_PIN,
            "quantity": "mesh-io-probe triangulated-box volume vs the "
            "predeclared 30000.0 um^3, with per-format volume, area, bounds, "
            "point/cell counts independently re-read from the ASCII VTK and "
            "ASCII Gmsh files, plus Meshio's own reported numbers and its own "
            "re-reads of the written files",
            "gates": {
                "max_rel_box_error": GATE_MAX_REL_BOX_ERROR,
                "max_rel_reread_error": GATE_MAX_REL_REREAD_ERROR,
            },
            "quantity_evidence": quantity_evidence,
            "status": status,
        }
