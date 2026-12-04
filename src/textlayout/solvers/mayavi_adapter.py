"""Typed Mayavi adapter: 3D visualization pipeline probe (box + screenshot).

Mayavi (``github.com/enthought/mayavi``) is the Enthought BSD-3-Clause
Python library for 3D visualization of scientific data, built on VTK
and the Enthought Tool Suite (Traits / TraitsUI / Pyface / Envisage).
In Text-to-Layout it is the visualization counterpart of the
mesh-measure probe (#091 PyVista) and the mesh-I/O probe (#092
Meshio): a layout block is a 3D solid, and this adapter drives Mayavi
itself -- ``mayavi.mlab.triangular_mesh`` builds the pipeline source
from the triangulated box, the pipeline's TVTK ``PolyData`` dataset
is measured, the dataset is written as ASCII legacy VTK ``POLYDATA``
through VTK (Mayavi's own engine dependency), re-read with TVTK and
with a stdlib-only POLYDATA parser, and rendered off-screen to a PNG
with ``mlab.savefig``.

The bounded scope is the one deterministic surface that can be
executed headless on this machine and checked against predeclared
truth with independent re-reads: one triangulated 60 x 50 x 10 um box
(8 points, 12 triangles), the Mayavi pipeline numbers, the TVTK
re-read numbers, and the stdlib re-read numbers for volume, surface
area, bounds, point count, and cell count, recomputed by the
divergence theorem and triangle cross products, plus a 640x480
off-screen screenshot whose PNG header is re-parsed with stdlib
``struct``. Every number is compared against the analytic
first-principles value (box 30000.0 um^3 / 8200.0 um^2) with the
gates stated below.

Three Mayavi behaviours are recorded, not hidden. First, Mayavi is a
GUI library: headless execution requires ``ETS_TOOLKIT=null`` set
before any Mayavi import and ``mlab.options.offscreen = True``; the
adapter sets both itself, and the run still emits one harmless VTK
warning (``vtkXOpenGLRenderWindow: bad X server connection``) on
stderr when no X server is present. Second, TVTK's
``PolyDataWriter`` takes no ``input`` trait (it is read-only), so the
dataset is written with ``vtk.vtkPolyDataWriter`` driven through
``tvtk.to_vtk`` -- the writer is VTK, Mayavi's own engine dependency,
and the dataset it writes comes from the Mayavi pipeline. Third, the
VTK reader never raises on a bad file: a truncated file re-reads as
8 points / 0 cells and a garbage file as 0 points / 0 cells (both
with VTK errors on stderr), so the TVTK re-read treats any point or
cell count other than 8 / 12 as a hard failure. No other Mayavi
surface (mlab plotting calls beyond ``triangular_mesh``, the mayavi2
application, Envisage plugins, Jupyter support, interactive
rendering, volume rendering, file-format readers, or any GUI) and no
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
import struct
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

MAYAVI_SOURCE = "https://github.com/enthought/mayavi"
#: Pinned Mayavi: 4.9.0, the latest release at review time (GitHub
#: release 4.9.0, published 2026-08-04; the tag points directly at
#: this commit). Mayavi is not an optional extra in ``pyproject.toml``
#: and is not locked in ``uv.lock`` (see docs/integrations/mayavi.md
#: for why), so the adapter's exact-version gate means the live test
#: runs wherever the pinned isolated install is present and skips
#: (never fails) in CI.
MAYAVI_VERSION = "4.9.0"
#: GitHub tag ``4.9.0`` (tagged 2026-08-04) peeled to its commit.
MAYAVI_PIN = "2c6750fcbdf3f49cd948cc4613fccc517c84c56a"
#: PyPI wheel ``mayavi-4.9.0-py3-none-manylinux_2_17_x86_64.whl``
#: (19,599,446 bytes), the pinned install artifact. Mayavi publishes
#: platform wheels, so the manylinux wheel -- not the sdist -- is the
#: pinned artifact.
MAYAVI_WHEEL = "mayavi-4.9.0-py3-none-manylinux_2_17_x86_64.whl"
MAYAVI_WHEEL_SHA256 = "8de928cc7714d452aae4eac03e1246fb75d1ee1ec17fd51aa643fcfd521f016b"
#: PyPI sdist ``mayavi-4.9.0.tar.gz`` (8,578,140 bytes), recorded
#: for completeness.
MAYAVI_SDIST_SHA256 = "d12cfb362a658b0d99f088184abb6dca805d8accc437bd5e8131c221987783de"
#: Codeload tarball of the pinned tag (10,497,719 bytes), recorded
#: for completeness; the install uses the PyPI wheel, not this tarball.
MAYAVI_TARBALL_SHA256 = (
    "65403a4554df960b6751856a1ac39b247032573bc2454af219f97dd485254635"
)
MAYAVI_LICENSE = "BSD-3-Clause"
#: VTK resolved by pip for ``mayavi==4.9.0`` (``vtk>=9.4,<9.8``):
#: 9.7.2, the latest release at install time (same VTK wheel #091
#: pinned). Recorded, not gated beyond the wheel hash.
VTK_VERSION = "9.7.2"
VTK_WHEEL = "vtk-9.7.2-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.whl"
VTK_WHEEL_SHA256 = "2a68d4c3fe9bc710cb27f59f32a1ed3aba6e1993a1f35fa9b8e0096f3e7c48b5"
#: NumPy resolved by pip for ``mayavi==4.9.0``: 2.5.5, the latest
#: release at install time. Recorded, not gated.
NUMPY_VERSION = "2.5.5"
#: Traits stack resolved by pip for ``mayavi==4.9.0``: traits 7.3.0,
#: traitsui 8.0.0, pyface 8.0.0, envisage 8.0.1. Recorded, not gated.
TRAITS_VERSION = "7.3.0"
TRAITSUI_VERSION = "8.0.0"
PYFACE_VERSION = "8.0.0"
ENVISAGE_VERSION = "8.0.1"
MAYAVI_ENV_VAR = "TEXTLAYOUT_MAYAVI"
MAYAVI_CACHE_DIRNAME = "textlayout-mayavi"

#: Fixed smoke case: the box is the 60 x 50 x 10 um rectangular prism
#: (0, 0, 0)-(60, 50, 10), triangulated (12 triangles, 8 points).
COMPONENT_NAME = "MayaviProbe"
VTK_FILE = "MayaviProbe.vtk"
PNG_FILE = "MayaviProbe.png"
PNG_WIDTH = 640
PNG_HEIGHT = 480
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

#: Acceptance gates, set after the isolated 4.9.0 run on this machine
#: (see ``docs/integrations/mayavi.md``). Every box coordinate is an
#: integer, so the ASCII VTK writer emits it exactly and the
#: independent re-read volume and area are exact (observed errors
#: 0.0). The 1e-9 gates sit far above float-printing precision while
#: still rejecting a wrong geometry, case, or install.
GATE_MAX_REL_BOX_ERROR = 1e-9
GATE_MAX_REL_REREAD_ERROR = 1e-9


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


class MayaviInput(BaseModel):
    """Explicit inputs for the fixed visualization smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    mayavi_version: str = Field(default=MAYAVI_VERSION, pattern=r"^4\.9\.0$")
    wheel_sha256: str = Field(default=MAYAVI_WHEEL_SHA256, min_length=64, max_length=64)
    git_pin: str = Field(default=MAYAVI_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    vtk_file: str = Field(default=VTK_FILE)
    png_file: str = Field(default=PNG_FILE)
    png_width: int = Field(default=PNG_WIDTH, gt=0)
    png_height: int = Field(default=PNG_HEIGHT, gt=0)
    box_points: tuple[tuple[float, float, float], ...] = Field(default=BOX_POINTS)
    box_triangles: tuple[tuple[int, int, int], ...] = Field(default=BOX_TRIANGLES)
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
            "MayaviProbe: triangulated Box (0,0,0)-(60,50,10); "
            "volume/area/bounds/n_points/n_cells; mlab triangular_mesh "
            "pipeline + ASCII 'MayaviProbe.vtk' (VTK 5.1 POLYDATA) write "
            "+ 640x480 off-screen 'MayaviProbe.png'; tvtk re-read + "
            "stdlib VTK re-read + stdlib PNG IHDR re-read"
        )
    )


class MayaviRunAssessment(BaseModel):
    """Strict reading of a ``mayavi_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.mayavi-viz-run\.v1$",
    )
    mayavi_volume_um3: float = Field(gt=0)
    mayavi_area_um2: float = Field(gt=0)
    mayavi_bounds_um: tuple[float, float, float, float, float, float]
    mayavi_n_points: int = Field(gt=0)
    mayavi_n_cells: int = Field(gt=0)
    tvtk_volume_um3: float = Field(gt=0)
    tvtk_area_um2: float = Field(gt=0)
    tvtk_bounds_um: tuple[float, float, float, float, float, float]
    tvtk_n_points: int = Field(gt=0)
    tvtk_n_cells: int = Field(gt=0)
    reread_vtk_volume_um3: float = Field(gt=0)
    reread_vtk_area_um2: float = Field(gt=0)
    reread_vtk_bounds_um: tuple[float, float, float, float, float, float]
    reread_vtk_n_points: int = Field(gt=0)
    reread_vtk_n_cells: int = Field(gt=0)
    png_width: int = Field(gt=0)
    png_height: int = Field(gt=0)
    png_bytes: int = Field(gt=0)
    rel_mayavi_volume_error: float = Field(ge=0)
    rel_mayavi_area_error: float = Field(ge=0)
    rel_tvtk_volume_error: float = Field(ge=0)
    rel_tvtk_area_error: float = Field(ge=0)
    rel_reread_vtk_volume_error: float = Field(ge=0)
    rel_reread_vtk_area_error: float = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> MayaviInput:
    """The one predeclared smoke case, from the module-level truth."""

    return MayaviInput()


# --- Shared mesh math (stdlib only) ------------------------------------------


def _cross(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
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

    terms = [_dot(points[i], _cross(points[j], points[k])) for (i, j, k) in triangles]
    return abs(math.fsum(terms)) / 6.0


def mesh_area_um2(
    points: list[tuple[float, float, float]],
    triangles: list[tuple[int, int, int]],
) -> float:
    """Surface area as the sum of triangle cross-product areas."""

    terms = []
    for i, j, k in triangles:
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
    parts.extend(",".join(str(v) for v in sorted(tri)) for tri in sorted(triangles))
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


# --- VTK legacy ASCII reading, POLYDATA (stdlib only) ------------------------


def parse_vtk_polydata_ascii(text: str) -> dict[str, Any]:
    """Parse a VTK legacy ASCII ``POLYDATA`` file.

    Section-driven token parsing, never blind number scanning: the
    header must be ``# vtk DataFile Version`` / title / ``ASCII`` /
    ``DATASET POLYDATA``; the ``POINTS n <type>`` section yields 3n
    floats; the ``POLYGONS a b`` section yields either the VTK 5.1
    ``OFFSETS`` / ``CONNECTIVITY`` form (``a`` offsets, ``b``
    connectivity indices, so ``a - 1`` cells) or the classic ``k i0
    i1 ...`` per-cell form (``a`` cells). Everything after the
    POLYGONS section (``POINT_DATA``, ``CELL_DATA``, ...) is ignored.
    A binary file, a non-POLYDATA dataset, a truncated section, a
    non-triangle cell, or an out-of-range index is a hard failure, so
    a changed writer cannot silently pass.
    """

    lines = text.splitlines()
    if len(lines) < 4:
        raise ValueError("VTK file has too few header lines")
    if not lines[0].startswith("# vtk DataFile Version"):
        raise ValueError(f"unexpected VTK header line: {lines[0]!r}")
    if lines[2].strip() != "ASCII":
        raise ValueError(f"VTK file is not ASCII: {lines[2]!r}")
    if lines[3].strip() != "DATASET POLYDATA":
        raise ValueError(f"VTK dataset is not POLYDATA: {lines[3]!r}")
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
    take("POLYGONS")
    polys_a = take_int()
    polys_b = take_int()
    triangles: list[tuple[int, int, int]] = []
    if pos < len(tokens) and tokens[pos] == "OFFSETS":
        # VTK 5.1 form: OFFSETS (a values, first 0, last b) then
        # CONNECTIVITY (b indices). a == n_cells + 1 here.
        pos += 1
        offsets_type = tokens[pos] if pos < len(tokens) else "<eof>"
        if offsets_type not in ("vtktypeint64", "int", "int64"):
            raise ValueError(f"unexpected OFFSETS type: {offsets_type!r}")
        pos += 1
        if polys_a < 2:
            raise ValueError(f"OFFSETS count too small: {polys_a}")
        offsets = [take_int() for _ in range(polys_a)]
        if offsets[0] != 0 or offsets[-1] != polys_b:
            raise ValueError(
                f"OFFSETS do not span the connectivity: {offsets[0]}..{offsets[-1]}"
                f" vs {polys_b}"
            )
        if any(b <= a for a, b in zip(offsets, offsets[1:])):
            raise ValueError("OFFSETS are not strictly increasing")
        take("CONNECTIVITY")
        conn_type = tokens[pos] if pos < len(tokens) else "<eof>"
        if conn_type not in ("vtktypeint64", "int", "int64"):
            raise ValueError(f"unexpected CONNECTIVITY type: {conn_type!r}")
        pos += 1
        connectivity = [take_int() for _ in range(polys_b)]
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
        # Classic form: polys_a cells, each "k i0 i1 ...".
        if polys_a <= 0:
            raise ValueError(f"POLYGONS count is not positive: {polys_a}")
        used = 0
        for _ in range(polys_a):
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
        if used != polys_b:
            raise ValueError(
                f"POLYGONS size mismatch: read {used} values, header says {polys_b}"
            )
    return {"points": points, "triangles": triangles}


# --- PNG IHDR reading (stdlib only) ------------------------------------------


def parse_png_ihdr(data: bytes) -> dict[str, Any]:
    """Parse a PNG header: magic + IHDR width/height/bit-depth/color-type.

    Only the header is parsed (``struct`` on fixed offsets, never a
    scan for numbers): a non-PNG file, a truncated header, or a
    non-IHDR first chunk is a hard failure.
    """

    if len(data) < 33:
        raise ValueError(f"PNG file too short: {len(data)} bytes")
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("PNG magic is missing")
    chunk_length = struct.unpack(">I", data[8:12])[0]
    chunk_type = data[12:16]
    if chunk_type != b"IHDR":
        raise ValueError(f"first PNG chunk is not IHDR: {chunk_type!r}")
    if chunk_length != 13:
        raise ValueError(f"IHDR chunk length is not 13: {chunk_length}")
    width, height = struct.unpack(">II", data[16:24])
    bit_depth = data[24]
    color_type = data[25]
    if width <= 0 or height <= 0:
        raise ValueError(f"PNG dimensions are not positive: {width}x{height}")
    return {
        "width": width,
        "height": height,
        "bit_depth": bit_depth,
        "color_type": color_type,
    }


def _png_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --- Gates + assessment ------------------------------------------------------


def gate_results(
    *,
    mayavi_version: str,
    mayavi_volume_um3: float,
    mayavi_area_um2: float,
    mayavi_bounds_um: tuple[float, float, float, float, float, float],
    mayavi_n_points: int,
    mayavi_n_cells: int,
    tvtk_volume_um3: float,
    tvtk_area_um2: float,
    tvtk_bounds_um: tuple[float, float, float, float, float, float],
    tvtk_n_points: int,
    tvtk_n_cells: int,
    reread_vtk_volume_um3: float,
    reread_vtk_area_um2: float,
    reread_vtk_bounds_um: tuple[float, float, float, float, float, float],
    reread_vtk_n_points: int,
    reread_vtk_n_cells: int,
    png_width: int,
    png_height: int,
    png_bytes: int,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    return {
        "mayavi_version_is_4.9.0": mayavi_version == MAYAVI_VERSION,
        "mayavi_volume_within_1e-9": (
            rel_err(mayavi_volume_um3, BOX_VOLUME_UM3) <= GATE_MAX_REL_BOX_ERROR
        ),
        "mayavi_area_within_1e-9": (
            rel_err(mayavi_area_um2, BOX_AREA_UM2) <= GATE_MAX_REL_BOX_ERROR
        ),
        "mayavi_bounds_exact": mayavi_bounds_um == BOX_BOUNDS_XYZ_UM,
        "mayavi_n_points_is_8": mayavi_n_points == BOX_N_POINTS,
        "mayavi_n_cells_is_12": mayavi_n_cells == BOX_N_CELLS,
        "tvtk_volume_within_1e-9": (
            rel_err(tvtk_volume_um3, BOX_VOLUME_UM3) <= GATE_MAX_REL_BOX_ERROR
        ),
        "tvtk_area_within_1e-9": (
            rel_err(tvtk_area_um2, BOX_AREA_UM2) <= GATE_MAX_REL_BOX_ERROR
        ),
        "tvtk_bounds_exact": tvtk_bounds_um == BOX_BOUNDS_XYZ_UM,
        "tvtk_n_points_is_8": tvtk_n_points == BOX_N_POINTS,
        "tvtk_n_cells_is_12": tvtk_n_cells == BOX_N_CELLS,
        "reread_vtk_volume_within_1e-9": (
            rel_err(reread_vtk_volume_um3, BOX_VOLUME_UM3) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_vtk_area_within_1e-9": (
            rel_err(reread_vtk_area_um2, BOX_AREA_UM2) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_vtk_bounds_exact": reread_vtk_bounds_um == BOX_BOUNDS_XYZ_UM,
        "reread_vtk_n_points_is_8": reread_vtk_n_points == BOX_N_POINTS,
        "reread_vtk_n_cells_is_12": reread_vtk_n_cells == BOX_N_CELLS,
        "reread_vtk_matches_mayavi_volume_within_1e-9": (
            rel_err(reread_vtk_volume_um3, mayavi_volume_um3)
            <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_vtk_matches_mayavi_area_within_1e-9": (
            rel_err(reread_vtk_area_um2, mayavi_area_um2) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "tvtk_matches_mayavi_volume_within_1e-9": (
            rel_err(tvtk_volume_um3, mayavi_volume_um3) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "tvtk_matches_mayavi_area_within_1e-9": (
            rel_err(tvtk_area_um2, mayavi_area_um2) <= GATE_MAX_REL_REREAD_ERROR
        ),
        "png_is_640x480": (png_width == PNG_WIDTH and png_height == PNG_HEIGHT),
        "png_bytes_positive": png_bytes > 0,
    }


def assess_mayavi_run(run: dict[str, Any]) -> MayaviRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded mesh, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag. Volumes and
    areas are recomputed from the recorded triangles with the same
    stdlib functions the adapter used.
    """

    try:
        mesh = run["mesh"]
        mayavi_numbers = run["mayavi"]
        tvtk_numbers = run["tvtk"]
        results = run["results"]
        png = run["png"]
        points = [(float(p[0]), float(p[1]), float(p[2])) for p in mesh["points"]]
        triangles = [(int(t[0]), int(t[1]), int(t[2])) for t in mesh["triangles"]]
        reread_vtk_volume = mesh_volume_um3(points, triangles)
        reread_vtk_area = mesh_area_um2(points, triangles)
        reread_vtk_bounds = mesh_bounds_um(points)
        reread_vtk_sha = mesh_sha(points, triangles)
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
            "recorded_mesh_sha_matches_recomputed": (
                str(run["mesh_sha256"]) == reread_vtk_sha
            ),
            "recorded_mesh_counts_match_parsed": (
                int(mesh["n_points"]) == len(points)
                and int(mesh["n_cells"]) == len(triangles)
            ),
            "recorded_png_is_640x480": (
                int(png["width"]) == PNG_WIDTH and int(png["height"]) == PNG_HEIGHT
            ),
            "recorded_png_bytes_positive": int(png["bytes"]) > 0,
            "recorded_png_sha_is_64_hex": (
                len(str(png["sha256"])) == 64
                and all(c in "0123456789abcdef" for c in str(png["sha256"]))
            ),
        }
        gates = gate_results(
            mayavi_version=str(run["mayavi_version"]),
            mayavi_volume_um3=float(mayavi_numbers["volume_um3"]),
            mayavi_area_um2=float(mayavi_numbers["area_um2"]),
            mayavi_bounds_um=_bounds_tuple(mayavi_numbers["bounds_um"]),
            mayavi_n_points=int(mayavi_numbers["n_points"]),
            mayavi_n_cells=int(mayavi_numbers["n_cells"]),
            tvtk_volume_um3=float(tvtk_numbers["volume_um3"]),
            tvtk_area_um2=float(tvtk_numbers["area_um2"]),
            tvtk_bounds_um=_bounds_tuple(tvtk_numbers["bounds_um"]),
            tvtk_n_points=int(tvtk_numbers["n_points"]),
            tvtk_n_cells=int(tvtk_numbers["n_cells"]),
            reread_vtk_volume_um3=reread_vtk_volume,
            reread_vtk_area_um2=reread_vtk_area,
            reread_vtk_bounds_um=reread_vtk_bounds,
            reread_vtk_n_points=len(points),
            reread_vtk_n_cells=len(triangles),
            png_width=int(png["width"]),
            png_height=int(png["height"]),
            png_bytes=int(png["bytes"]),
        )
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and all(gates.values())
            and all(consistency.values())
        )
        return MayaviRunAssessment(
            record_schema=run["schema"],
            mayavi_volume_um3=float(mayavi_numbers["volume_um3"]),
            mayavi_area_um2=float(mayavi_numbers["area_um2"]),
            mayavi_bounds_um=_bounds_tuple(mayavi_numbers["bounds_um"]),
            mayavi_n_points=int(mayavi_numbers["n_points"]),
            mayavi_n_cells=int(mayavi_numbers["n_cells"]),
            tvtk_volume_um3=float(tvtk_numbers["volume_um3"]),
            tvtk_area_um2=float(tvtk_numbers["area_um2"]),
            tvtk_bounds_um=_bounds_tuple(tvtk_numbers["bounds_um"]),
            tvtk_n_points=int(tvtk_numbers["n_points"]),
            tvtk_n_cells=int(tvtk_numbers["n_cells"]),
            reread_vtk_volume_um3=reread_vtk_volume,
            reread_vtk_area_um2=reread_vtk_area,
            reread_vtk_bounds_um=reread_vtk_bounds,
            reread_vtk_n_points=len(points),
            reread_vtk_n_cells=len(triangles),
            png_width=int(png["width"]),
            png_height=int(png["height"]),
            png_bytes=int(png["bytes"]),
            rel_mayavi_volume_error=rel_err(
                float(mayavi_numbers["volume_um3"]), BOX_VOLUME_UM3
            ),
            rel_mayavi_area_error=rel_err(
                float(mayavi_numbers["area_um2"]), BOX_AREA_UM2
            ),
            rel_tvtk_volume_error=rel_err(
                float(tvtk_numbers["volume_um3"]), BOX_VOLUME_UM3
            ),
            rel_tvtk_area_error=rel_err(float(tvtk_numbers["area_um2"]), BOX_AREA_UM2),
            rel_reread_vtk_volume_error=rel_err(reread_vtk_volume, BOX_VOLUME_UM3),
            rel_reread_vtk_area_error=rel_err(reread_vtk_area, BOX_AREA_UM2),
            return_code=int(results["return_code"]),
            solver_success=bool(results["solver_success"]),
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"mayavi run record is missing required fields: {exc}"
        ) from exc


def _bounds_tuple(bounds: Any) -> tuple[float, float, float, float, float, float]:
    if isinstance(bounds, (list, tuple)) and len(bounds) == 6:
        return (
            float(bounds[0]),
            float(bounds[1]),
            float(bounds[2]),
            float(bounds[3]),
            float(bounds[4]),
            float(bounds[5]),
        )
    raise ValueError(f"bounds are not a 6-tuple: {bounds!r}")


# --- Discovery + lazy import -------------------------------------------------


def _discovered_parent(explicit: str | None = None) -> Path | None:
    """Parent directory of the discovered ``mayavi`` package, or None."""

    location = discover_mayavi(explicit)
    if location is None:
        return None
    return Path(location).parent


def _import_selected(module_name: str, explicit: str | None = None) -> Any | None:
    """Import ``module_name`` from the installation discovery selected.

    The discovered location (explicit path, ``TEXTLAYOUT_MAYAVI``,
    or the ambient package) is moved to the front of ``sys.path``
    first, so version checks and execution use the same installation
    discovery selected -- merely inserting it when absent is not
    enough: when the selected parent is already on ``sys.path``
    behind another Mayavi installation, the existing precedence
    would win and the wrong installation would be imported. When a
    *different* copy of the module is already loaded (its origin is
    not under the selected location), it -- and every cached
    submodule under it -- is evicted and re-imported from the
    selected one; selection means selection. When discovery is
    neutralised (``sys.modules`` holds ``None``), the import raises
    and None is returned.
    """

    parent = _discovered_parent(explicit)
    parent_str = str(parent) if parent is not None else None
    if parent_str is not None:
        while parent_str in sys.path:
            sys.path.remove(parent_str)
        sys.path.insert(0, parent_str)
    existing = sys.modules.get(module_name)
    if existing is not None and parent_str is not None:
        origin = getattr(existing, "__file__", None)
        if origin is None:
            spec = getattr(existing, "__spec__", None)
            origin = getattr(spec, "origin", None) if spec is not None else None
        if origin is not None and not str(origin).startswith(parent_str + os.sep):
            # Evict the cached module *and* its submodules: deleting
            # only ``mayavi`` leaves ``mayavi.*`` cached, so the
            # selected package's initializer would reuse the previous
            # installation's pipeline while reporting the selected
            # package's version.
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


def _import_mayavi(explicit: str | None = None) -> Any | None:
    """Import ``mayavi`` from the installation discovery selected."""

    return _import_selected("mayavi", explicit)


def mayavi_version(explicit: str | None = None) -> str | None:
    """Installed ``mayavi`` version from the discovered installation, or None.

    Mayavi exposes ``__version__`` (``4.9.0``, read from distribution
    metadata), which is authoritative for the importable module; the
    distribution metadata is the fallback. The module must be
    discoverable first: distribution metadata alone must not report
    a version for a module that discovery has neutralised.
    """

    module = _import_mayavi(explicit)
    if module is None:
        return None
    version = getattr(module, "__version__", None)
    if isinstance(version, str):
        return version
    try:
        return importlib.metadata.version("mayavi")
    except importlib.metadata.PackageNotFoundError:
        return None


def discover_mayavi(explicit: str | None = None) -> str | None:
    """Return the installed ``mayavi`` package location, or None.

    Order: explicit path, ``TEXTLAYOUT_MAYAVI``, then the importable
    ``mayavi`` package. Discovery never installs, downloads, or
    executes any Mayavi workload beyond the version import.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(MAYAVI_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "__init__.py":
            return str(candidate.parent)
        if candidate.is_dir():
            if (candidate / "mayavi" / "__init__.py").is_file():
                return str(candidate / "mayavi")
            if (candidate / "__init__.py").is_file():
                return str(candidate)
    try:
        spec = importlib.util.find_spec("mayavi")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def mayavi_available(explicit: str | None = None) -> bool:
    """True only when the pinned Mayavi 4.9.0 is present."""

    if discover_mayavi(explicit) is None:
        return False
    return mayavi_version(explicit) == MAYAVI_VERSION


def _distribution_version(name: str) -> str | None:
    """Installed distribution version, or None (informational only)."""

    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _mayavi_dataset_numbers(dataset: Any) -> dict[str, Any]:
    """Volume/area/bounds/counts from a Mayavi pipeline dataset (stdlib math).

    ``dataset`` is a TVTK ``PolyData`` (or a fake with the same
    shape): ``points.to_array()`` yields ``[x, y, z]`` rows and
    ``polys.to_array()`` yields the flat ``[3, i, j, k, ...]``
    connectivity. Every cell must be a triangle.
    """

    try:
        points_raw = dataset.points.to_array()
        polys_raw = dataset.polys.to_array()
    except AttributeError as exc:
        raise ValueError(f"mayavi dataset has no points/polys: {exc}") from exc
    points = [(float(row[0]), float(row[1]), float(row[2])) for row in points_raw]
    if not points:
        raise ValueError("mayavi dataset has no points")
    flat = [int(v) for v in polys_raw]
    triangles: list[tuple[int, int, int]] = []
    pos = 0
    while pos < len(flat):
        count = flat[pos]
        if count != 3:
            raise ValueError(f"probe mesh must be triangulated, found a {count}-gon")
        if pos + 3 >= len(flat):
            raise ValueError("truncated polygon connectivity")
        tri = (flat[pos + 1], flat[pos + 2], flat[pos + 3])
        for index in tri:
            if index < 0 or index >= len(points):
                raise ValueError(f"polygon index out of range: {index}")
        triangles.append(tri)
        pos += 4
    if not triangles:
        raise ValueError("mayavi dataset has no cells")
    return {
        "volume_um3": mesh_volume_um3(points, triangles),
        "area_um2": mesh_area_um2(points, triangles),
        "bounds_um": list(mesh_bounds_um(points)),
        "n_points": len(points),
        "n_cells": len(triangles),
        "points": points,
        "triangles": triangles,
    }


def _read_tvtk_mesh(vtk_module: Any, tvtk_api: Any, path: Path) -> dict[str, Any]:
    """Read one file with the VTK reader and measure it, or raise ValueError.

    The VTK reader never raises on a bad file: a truncated file
    re-reads as 8 points / 0 cells and a garbage file as 0 points /
    0 cells (both with VTK errors on stderr), so any point or cell
    count other than the probe's 8 / 12 is a hard failure here; a
    failed read is a failed result, never a silent empty mesh.
    """

    try:
        reader = vtk_module.vtkPolyDataReader()
        reader.SetFileName(str(path))
        reader.Update()
        dataset = tvtk_api.tvtk.to_tvtk(reader.GetOutput())
    except Exception as exc:  # noqa: BLE001 - reader errors are failures
        raise ValueError(f"tvtk could not read {path}: {type(exc).__name__}") from exc
    numbers = _mayavi_dataset_numbers(dataset)
    if numbers["n_points"] != BOX_N_POINTS or numbers["n_cells"] != BOX_N_CELLS:
        raise ValueError(
            f"tvtk re-read of {path} gave "
            f"{numbers['n_points']} points / {numbers['n_cells']} cells, "
            f"expected {BOX_N_POINTS} / {BOX_N_CELLS}"
        )
    return numbers


# --- Evidence validation -----------------------------------------------------


def _validated_quantity_evidence(result: SimulationResult) -> QuantityEvidence | None:
    """Validate an executed result from its own data; never trust the cached flag.

    Returns the shared-contract :class:`QuantityEvidence` for the
    headline Mayavi-pipeline VTK volume when -- and only when -- the
    result's own numbers, recomputed against the analytic constants,
    pass *every* acceptance gate (volumes, areas, bounds, and point /
    cell counts for the Mayavi, TVTK, and stdlib re-reads, plus the
    640x480 screenshot) and the retained solver outputs exist, are
    non-empty, and re-validate by content: the retained run record is
    re-judged by :func:`assess_mayavi_run` (which recomputes from the
    recorded mesh and never trusts the flag), the retained VTK file
    is re-parsed with the stdlib parser and its recomputed numbers
    must match the claimed numbers, and the retained PNG file is
    re-parsed with the stdlib IHDR parser and its size, dimensions,
    and sha256 must match the claimed values. A result whose
    artifacts were deleted, replaced with unrelated content, or
    whose quantities were tampered with, or whose ``all_gates_pass``
    flag was forged returns None: the flag alone can never mint
    ``PHYSICS_VERIFIED``. The contract model's own validator is the
    last word: it re-enforces file existence, finite values, and
    error within tolerance structurally.
    """

    if result.solver != "mayavi" or result.status != "executed":
        return None
    quantities = result.extracted_quantities
    if quantities.get("all_gates_pass") is not True:
        return None
    required = (
        "mayavi_volume_um3",
        "mayavi_area_um2",
        "tvtk_volume_um3",
        "tvtk_area_um2",
        "reread_vtk_volume_um3",
        "reread_vtk_area_um2",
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
    if rel_err(values["mayavi_volume_um3"], BOX_VOLUME_UM3) > GATE_MAX_REL_BOX_ERROR:
        return None
    if rel_err(values["mayavi_area_um2"], BOX_AREA_UM2) > GATE_MAX_REL_BOX_ERROR:
        return None
    if rel_err(values["tvtk_volume_um3"], BOX_VOLUME_UM3) > GATE_MAX_REL_BOX_ERROR:
        return None
    if rel_err(values["tvtk_area_um2"], BOX_AREA_UM2) > GATE_MAX_REL_BOX_ERROR:
        return None
    if (
        rel_err(values["reread_vtk_volume_um3"], BOX_VOLUME_UM3)
        > GATE_MAX_REL_REREAD_ERROR
    ):
        return None
    if rel_err(values["reread_vtk_area_um2"], BOX_AREA_UM2) > GATE_MAX_REL_REREAD_ERROR:
        return None
    # Bounds and counts are acceptance gates too: a result whose
    # bounds moved or whose mesh lost a point must not verify even
    # when its volumes and areas still read correctly.
    try:
        for key in (
            "mayavi_bounds_um",
            "tvtk_bounds_um",
            "reread_vtk_bounds_um",
        ):
            if _bounds_tuple(quantities.get(key)) != BOX_BOUNDS_XYZ_UM:
                return None
        for key in (
            "mayavi_n_points",
            "mayavi_n_cells",
            "tvtk_n_points",
            "tvtk_n_cells",
            "reread_vtk_n_points",
            "reread_vtk_n_cells",
        ):
            count = quantities.get(key)
            if isinstance(count, bool) or not isinstance(count, int):
                return None
            expected = BOX_N_POINTS if "n_points" in key else BOX_N_CELLS
            if count != expected:
                return None
        png_width = quantities.get("png_width")
        png_height = quantities.get("png_height")
        png_bytes = quantities.get("png_bytes")
        png_sha = quantities.get("png_sha256")
        if png_width != PNG_WIDTH or png_height != PNG_HEIGHT:
            return None
        if not isinstance(png_bytes, int) or isinstance(png_bytes, bool):
            return None
        if png_bytes <= 0:
            return None
        if not isinstance(png_sha, str) or len(png_sha) != 64:
            return None
    except (TypeError, ValueError):
        return None
    artifacts = result.artifacts
    output_files: list[str] = []
    for key in ("run", "vtk", "png"):
        path = artifacts.get(key)
        if not isinstance(path, str) or not path:
            return None
        output_files.append(path)
    try:
        # The retained run record must re-judge clean from its own
        # recorded mesh, the retained VTK file must re-parse to the
        # claimed numbers, and the retained PNG must re-parse to the
        # claimed dimensions and hash: replacing a file with
        # unrelated (even valid, non-empty) content must fail
        # verification.
        run_record = json.loads(Path(output_files[0]).read_bytes())
        if not isinstance(run_record, dict):
            return None
        if not assess_mayavi_run(run_record).all_gates_pass:
            return None
        vtk_parsed = parse_vtk_polydata_ascii(
            Path(output_files[1]).read_text(encoding="utf-8")
        )
        points = vtk_parsed["points"]
        triangles = vtk_parsed["triangles"]
        if len(points) != BOX_N_POINTS or len(triangles) != BOX_N_CELLS:
            return None
        if mesh_bounds_um(points) != BOX_BOUNDS_XYZ_UM:
            return None
        if (
            rel_err(mesh_volume_um3(points, triangles), values["mayavi_volume_um3"])
            > GATE_MAX_REL_REREAD_ERROR
        ):
            return None
        if (
            rel_err(mesh_area_um2(points, triangles), values["mayavi_area_um2"])
            > GATE_MAX_REL_REREAD_ERROR
        ):
            return None
        if mesh_sha(points, triangles) != str(run_record.get("mesh_sha256")):
            return None
        png_bytes_data = Path(output_files[2]).read_bytes()
        png_header = parse_png_ihdr(png_bytes_data)
        if png_header["width"] != PNG_WIDTH or png_header["height"] != PNG_HEIGHT:
            return None
        if len(png_bytes_data) != png_bytes:
            return None
        if _png_sha256(png_bytes_data) != png_sha:
            return None
        return QuantityEvidence(
            quantity="mayavi-pipeline triangulated-box volume vs "
            "predeclared 30000.0 um^3",
            target_value=BOX_VOLUME_UM3,
            target_unit="um^3",
            extracted_value=values["mayavi_volume_um3"],
            extracted_unit="um^3",
            error_percent=rel_err(values["mayavi_volume_um3"], BOX_VOLUME_UM3) * 100.0,
            tolerance_percent=GATE_MAX_REL_BOX_ERROR * 100.0,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"mayavi {MAYAVI_VERSION}",
            parser="textlayout.solvers.mayavi_adapter.MayaviAdapter.parse",
            output_files=output_files,
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class MayaviAdapter:
    """Fixed-probe Mayavi adapter satisfying ``SolverAdapter``."""

    name: str = "mayavi"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_mayavi(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return mayavi_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed visualization smoke-case input; no build is run here.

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
                solver="mayavi",
                readiness_level=0,
                reason=f"mayavi probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="mayavi",
                readiness_level=0,
                reason=f"mayavi probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / "mayavi_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="mayavi",
            readiness_level=2,
            reason="mayavi visualization probe input prepared; no build run.",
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
        """Build the probe mesh with the Mayavi pipeline, write, re-read, compare.

        ``executable`` is accepted for protocol conformance only: this
        adapter executes in-process (there is no separate solver
        binary; the clipper2 module adapter follows the same
        convention). The installation executed is the one
        :func:`discover_mayavi` selects (explicit path,
        ``TEXTLAYOUT_MAYAVI``, or the ambient package), resolved
        through :func:`_import_mayavi`, so an isolated install
        pointed at by the environment is actually the one that runs.
        Headless execution needs ``ETS_TOOLKIT=null`` before any
        Mayavi import and ``mlab.options.offscreen = True``; both are
        set here, not left to the caller.
        """

        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="mayavi",
                readiness_level=prepared.readiness_level,
                reason="Prepared mayavi run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = MayaviInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="mayavi",
                readiness_level=prepared.readiness_level,
                reason=f"mayavi probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="mayavi",
                readiness_level=prepared.readiness_level,
                reason=(
                    "Mayavi 4.9.0 is not installed; returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # Static imports would make mypy resolve the optional
        # ``mayavi`` package, which is not installed in every CI
        # configuration (it is no optional extra); importlib keeps
        # the discovery lazy and the adapter type-checkable. The
        # import resolves through discovery, so the selected
        # isolated installation is the one that runs (see
        # _import_mayavi); it returns None instead of raising when
        # no installation is importable. The null toolkit must be
        # selected before the first Mayavi import: a GUI toolkit
        # import first would bind the toolkit for the process.
        os.environ.setdefault("ETS_TOOLKIT", "null")
        mayavi_module = _import_mayavi()
        if mayavi_module is None:
            return SimulationResult(
                status="skipped",
                solver="mayavi",
                readiness_level=prepared.readiness_level,
                reason=(
                    "mayavi is not importable (discovery selected no "
                    "installation); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        try:
            mlab = importlib.import_module("mayavi.mlab")
            tvtk_api = importlib.import_module("tvtk.api")
            vtk_module = importlib.import_module("vtk")
        except ImportError as exc:
            return SimulationResult(
                status="skipped",
                solver="mayavi",
                readiness_level=prepared.readiness_level,
                reason=(
                    "mayavi pipeline modules are not importable "
                    f"({type(exc).__name__}); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            mlab.options.offscreen = True
            xs = [p[0] for p in inputs.box_points]
            ys = [p[1] for p in inputs.box_points]
            zs = [p[2] for p in inputs.box_points]
            triangles = [list(t) for t in inputs.box_triangles]
            try:
                surface = mlab.triangular_mesh(
                    xs, ys, zs, triangles, color=(0.2, 0.5, 0.8)
                )
                dataset = surface.mlab_source.dataset
                mayavi_numbers = _mayavi_dataset_numbers(dataset)
                # TVTK's PolyDataWriter takes no ``input`` trait (it
                # is read-only), so the dataset is written with the
                # VTK writer driven through ``tvtk.to_vtk``; the
                # writer is VTK, Mayavi's own engine dependency, and
                # the dataset it writes comes from the Mayavi
                # pipeline. The probe writes ASCII on purpose (the
                # stdlib re-reader needs readable text).
                vtk_path = out / inputs.vtk_file
                writer = vtk_module.vtkPolyDataWriter()
                writer.SetFileName(str(vtk_path))
                writer.SetInputData(tvtk_api.tvtk.to_vtk(dataset))
                writer.SetFileTypeToASCII()
                writer.Write()
                require_artifact(vtk_path, "mayavi probe mesh (VTK)")
                png_path = out / inputs.png_file
                mlab.savefig(str(png_path), size=(inputs.png_width, inputs.png_height))
                require_artifact(png_path, "mayavi probe screenshot (PNG)")
            finally:
                try:
                    mlab.close(all=True)
                except Exception:  # noqa: BLE001 - scene cleanup is best-effort
                    pass
            vtk_bytes = vtk_path.read_bytes()
            vtk_text = vtk_bytes.decode("utf-8")
            vtk_sha = hashlib.sha256(vtk_bytes).hexdigest()
            png_bytes = png_path.read_bytes()
            png_sha = _png_sha256(png_bytes)
            png_header = parse_png_ihdr(png_bytes)
            # TVTK's own re-read of the file just written. The VTK
            # reader never raises on a bad file (a truncated file
            # re-reads as 8 points / 0 cells, a garbage file as
            # 0 / 0), so _read_tvtk_mesh rejects any count other
            # than 8 / 12.
            tvtk_numbers = _read_tvtk_mesh(vtk_module, tvtk_api, vtk_path)
            # Independent stdlib re-read of the file.
            vtk_parsed = parse_vtk_polydata_ascii(vtk_text)
            vtk_points = vtk_parsed["points"]
            vtk_triangles = vtk_parsed["triangles"]
            reread_vtk_volume = mesh_volume_um3(vtk_points, vtk_triangles)
            reread_vtk_area = mesh_area_um2(vtk_points, vtk_triangles)
            reread_vtk_bounds = mesh_bounds_um(vtk_points)
            reread_vtk_sha = mesh_sha(vtk_points, vtk_triangles)
            gates = gate_results(
                mayavi_version=mayavi_version() or "",
                mayavi_volume_um3=float(mayavi_numbers["volume_um3"]),
                mayavi_area_um2=float(mayavi_numbers["area_um2"]),
                mayavi_bounds_um=_bounds_tuple(mayavi_numbers["bounds_um"]),
                mayavi_n_points=int(mayavi_numbers["n_points"]),
                mayavi_n_cells=int(mayavi_numbers["n_cells"]),
                tvtk_volume_um3=float(tvtk_numbers["volume_um3"]),
                tvtk_area_um2=float(tvtk_numbers["area_um2"]),
                tvtk_bounds_um=_bounds_tuple(tvtk_numbers["bounds_um"]),
                tvtk_n_points=int(tvtk_numbers["n_points"]),
                tvtk_n_cells=int(tvtk_numbers["n_cells"]),
                reread_vtk_volume_um3=reread_vtk_volume,
                reread_vtk_area_um2=reread_vtk_area,
                reread_vtk_bounds_um=reread_vtk_bounds,
                reread_vtk_n_points=len(vtk_points),
                reread_vtk_n_cells=len(vtk_triangles),
                png_width=int(png_header["width"]),
                png_height=int(png_header["height"]),
                png_bytes=len(png_bytes),
            )
            record: dict[str, Any] = {
                "schema": "textlayout.mayavi-viz-run.v1",
                "engine": (
                    "Mayavi 4.9.0 MayaviProbe: triangulated Box "
                    "(0,0,0)-(60,50,10); volume/area/bounds/n_points/n_cells; "
                    "mlab triangular_mesh pipeline + ASCII 'MayaviProbe.vtk' "
                    "(VTK 5.1 POLYDATA) write + 640x480 off-screen "
                    "'MayaviProbe.png'; tvtk re-read + stdlib VTK re-read + "
                    "stdlib PNG IHDR re-read"
                ),
                "producer": ("textlayout.solvers.mayavi_adapter.MayaviAdapter.execute"),
                "mayavi_version": MAYAVI_VERSION,
                "vtk_version": _distribution_version("vtk"),
                "numpy_version": _distribution_version("numpy"),
                "traits_version": _distribution_version("traits"),
                "traitsui_version": _distribution_version("traitsui"),
                "pyface_version": _distribution_version("pyface"),
                "envisage_version": _distribution_version("envisage"),
                "wheel_sha256": MAYAVI_WHEEL_SHA256,
                "vtk_wheel_sha256": VTK_WHEEL_SHA256,
                "git_pin": MAYAVI_PIN,
                "component_name": inputs.component_name,
                "vtk_file": inputs.vtk_file,
                "vtk_sha256": vtk_sha,
                "vtk_bytes": len(vtk_bytes),
                "png_file": inputs.png_file,
                "png_sha256": png_sha,
                "png_bytes": len(png_bytes),
                "png": {
                    "width": int(png_header["width"]),
                    "height": int(png_header["height"]),
                    "bit_depth": int(png_header["bit_depth"]),
                    "color_type": int(png_header["color_type"]),
                    "bytes": len(png_bytes),
                    "sha256": png_sha,
                },
                "mesh": {
                    "n_points": len(vtk_points),
                    "n_cells": len(vtk_triangles),
                    "points": [list(p) for p in vtk_points],
                    "triangles": [list(t) for t in vtk_triangles],
                },
                "mesh_sha256": reread_vtk_sha,
                "mayavi": {
                    "volume_um3": float(mayavi_numbers["volume_um3"]),
                    "area_um2": float(mayavi_numbers["area_um2"]),
                    "bounds_um": list(mayavi_numbers["bounds_um"]),
                    "n_points": int(mayavi_numbers["n_points"]),
                    "n_cells": int(mayavi_numbers["n_cells"]),
                },
                "tvtk": {
                    "volume_um3": float(tvtk_numbers["volume_um3"]),
                    "area_um2": float(tvtk_numbers["area_um2"]),
                    "bounds_um": list(tvtk_numbers["bounds_um"]),
                    "n_points": int(tvtk_numbers["n_points"]),
                    "n_cells": int(tvtk_numbers["n_cells"]),
                },
                "results": {
                    "mayavi_volume_um3": float(mayavi_numbers["volume_um3"]),
                    "mayavi_area_um2": float(mayavi_numbers["area_um2"]),
                    "mayavi_bounds_um": list(mayavi_numbers["bounds_um"]),
                    "mayavi_n_points": int(mayavi_numbers["n_points"]),
                    "mayavi_n_cells": int(mayavi_numbers["n_cells"]),
                    "tvtk_volume_um3": float(tvtk_numbers["volume_um3"]),
                    "tvtk_area_um2": float(tvtk_numbers["area_um2"]),
                    "tvtk_bounds_um": list(tvtk_numbers["bounds_um"]),
                    "tvtk_n_points": int(tvtk_numbers["n_points"]),
                    "tvtk_n_cells": int(tvtk_numbers["n_cells"]),
                    "reread_vtk_volume_um3": reread_vtk_volume,
                    "reread_vtk_area_um2": reread_vtk_area,
                    "reread_vtk_bounds_um": list(reread_vtk_bounds),
                    "reread_vtk_n_points": len(vtk_points),
                    "reread_vtk_n_cells": len(vtk_triangles),
                    "png_width": int(png_header["width"]),
                    "png_height": int(png_header["height"]),
                    "png_bytes": len(png_bytes),
                    "png_sha256": png_sha,
                    "rel_mayavi_volume_error": rel_err(
                        float(mayavi_numbers["volume_um3"]), BOX_VOLUME_UM3
                    ),
                    "rel_mayavi_area_error": rel_err(
                        float(mayavi_numbers["area_um2"]), BOX_AREA_UM2
                    ),
                    "rel_tvtk_volume_error": rel_err(
                        float(tvtk_numbers["volume_um3"]), BOX_VOLUME_UM3
                    ),
                    "rel_tvtk_area_error": rel_err(
                        float(tvtk_numbers["area_um2"]), BOX_AREA_UM2
                    ),
                    "rel_reread_vtk_volume_error": rel_err(
                        reread_vtk_volume, BOX_VOLUME_UM3
                    ),
                    "rel_reread_vtk_area_error": rel_err(reread_vtk_area, BOX_AREA_UM2),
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
                    "mayavi_smoke_input.json": hashlib.sha256(
                        Path(artifacts["input"]).read_bytes()
                    ).hexdigest(),
                },
                "output_file_hashes": {
                    inputs.vtk_file: vtk_sha,
                    inputs.png_file: png_sha,
                },
            }
            run_path = out / "mayavi_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "mayavi run record")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="mayavi",
                readiness_level=prepared.readiness_level,
                reason=f"mayavi visualization probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "mayavi_volume_um3": float(mayavi_numbers["volume_um3"]),
            "mayavi_area_um2": float(mayavi_numbers["area_um2"]),
            "mayavi_bounds_um": list(mayavi_numbers["bounds_um"]),
            "mayavi_n_points": int(mayavi_numbers["n_points"]),
            "mayavi_n_cells": int(mayavi_numbers["n_cells"]),
            "tvtk_volume_um3": float(tvtk_numbers["volume_um3"]),
            "tvtk_area_um2": float(tvtk_numbers["area_um2"]),
            "tvtk_bounds_um": list(tvtk_numbers["bounds_um"]),
            "tvtk_n_points": int(tvtk_numbers["n_points"]),
            "tvtk_n_cells": int(tvtk_numbers["n_cells"]),
            "reread_vtk_volume_um3": reread_vtk_volume,
            "reread_vtk_area_um2": reread_vtk_area,
            "reread_vtk_bounds_um": list(reread_vtk_bounds),
            "reread_vtk_n_points": len(vtk_points),
            "reread_vtk_n_cells": len(vtk_triangles),
            "png_width": int(png_header["width"]),
            "png_height": int(png_header["height"]),
            "png_bytes": len(png_bytes),
            "png_sha256": png_sha,
            "rel_mayavi_volume_error": rel_err(
                float(mayavi_numbers["volume_um3"]), BOX_VOLUME_UM3
            ),
            "rel_mayavi_area_error": rel_err(
                float(mayavi_numbers["area_um2"]), BOX_AREA_UM2
            ),
            "rel_tvtk_volume_error": rel_err(
                float(tvtk_numbers["volume_um3"]), BOX_VOLUME_UM3
            ),
            "rel_tvtk_area_error": rel_err(
                float(tvtk_numbers["area_um2"]), BOX_AREA_UM2
            ),
            "rel_reread_vtk_volume_error": rel_err(reread_vtk_volume, BOX_VOLUME_UM3),
            "rel_reread_vtk_area_error": rel_err(reread_vtk_area, BOX_AREA_UM2),
            "all_gates_pass": all_pass,
            "mayavi_version": MAYAVI_VERSION,
            "wheel_sha256": MAYAVI_WHEEL_SHA256,
            "git_pin": MAYAVI_PIN,
        }
        artifacts.update(
            {
                "run": str(out / "mayavi_run.json"),
                "vtk": str(out / inputs.vtk_file),
                "png": str(out / inputs.png_file),
            }
        )
        return SimulationResult(
            status="executed",
            solver="mayavi",
            readiness_level=4 if all_pass else 3,
            reason=(
                "Mayavi 4.9.0 visualization probe executed; independently "
                "re-read volumes, areas, and bounds agree with the "
                "predeclared geometry within the gates, and with the "
                "Mayavi pipeline's own reported numbers and TVTK's own "
                "re-read of the written file; the 640x480 off-screen "
                "screenshot header re-parses cleanly."
                if all_pass
                else "Mayavi 4.9.0 visualization probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                float(mayavi_numbers["volume_um3"]),
                BOX_VOLUME_UM3,
                GATE_MAX_REL_BOX_ERROR * 100.0,
                "mayavi-pipeline triangulated-box volume vs predeclared 30000.0 um^3",
            ),
            warnings=(
                "Fixed visualization probe only; other mlab calls, the "
                "mayavi2 application, Envisage plugins, Jupyter support, "
                "interactive rendering, volume rendering, and file-format "
                "readers are out of scope -- see docs/integrations/mayavi.md.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"mayavi {MAYAVI_VERSION}",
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

    def parse(self, output: Path) -> MayaviRunAssessment:
        """Read a ``mayavi_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "mayavi_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"mayavi run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("mayavi run record is not a JSON object")
        return assess_mayavi_run(record)

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result re-validates from its own data.

        The cached ``all_gates_pass`` flag is necessary but never
        sufficient: the numbers are recomputed against the analytic
        constants, and the retained run record, VTK file, and PNG
        file must exist and be non-empty (see
        :func:`_validated_quantity_evidence`).
        """

        return _validated_quantity_evidence(result) is not None

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the Mayavi 4.9.0 visualization probe
        (one triangulated 60 x 50 x 10 um box) builds the box through
        the ``mlab.triangular_mesh`` pipeline, writes an ASCII VTK
        file whose independently re-read volumes, areas, and bounds
        agree with the predeclared geometry and with the Mayavi
        pipeline's own reported numbers and TVTK's own re-read of
        the written file within the stated gates, and renders a
        640x480 off-screen screenshot whose PNG header re-parses
        cleanly. No other-mlab-call, application, plugin, Jupyter,
        interactive-rendering, volume-rendering, reader, or
        full-toolkit claim is implied.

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
            "schema": "textlayout.mayavi-adapter-evidence.v1",
            "solver": "mayavi",
            "required_mayavi_version": MAYAVI_VERSION,
            "mayavi_version": MAYAVI_VERSION,
            "wheel_sha256": MAYAVI_WHEEL_SHA256,
            "source_pin": MAYAVI_PIN,
            "quantity": "mayavi-pipeline triangulated-box volume vs the "
            "predeclared 30000.0 um^3, with per-read volume, area, bounds, "
            "point/cell counts independently re-read from the ASCII VTK "
            "POLYDATA file, plus the Mayavi pipeline's own reported "
            "numbers, TVTK's own re-read of the written file, and the "
            "640x480 off-screen screenshot header",
            "gates": {
                "max_rel_box_error": GATE_MAX_REL_BOX_ERROR,
                "max_rel_reread_error": GATE_MAX_REL_REREAD_ERROR,
            },
            "quantity_evidence": quantity_evidence,
            "status": status,
        }
