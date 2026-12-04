"""Typed PyVista adapter: 3D mesh build / measure / re-read probe.

PyVista (``github.com/pyvista/pyvista``) is the MIT-licensed Python
library for 3D visualization and mesh analysis on top of VTK. In
Text-to-Layout it is the 3D counterpart of the 2D geometry cores
(#036 Shapely, #037 Clipper2): a layout block is a 3D solid, and this
adapter drives PyVista itself -- ``pyvista.Box`` / ``pyvista.Sphere``
build the meshes, ``mesh.volume`` / ``mesh.area`` / ``mesh.bounds``
measure them, ``mesh.save`` writes a VTK legacy ASCII file, and
``pyvista.read`` re-reads it.

The bounded scope is the one deterministic mesh surface that can be
executed on this machine and checked against predeclared truth with
an independent re-read: build one triangulated 60 x 50 x 10 um box and
one radius-10 um sphere (theta/phi resolution 60), measure volume,
surface area, bounds, point count, and cell count, save the box as
ASCII ``PyVistaProbe.vtk``, re-read that file with a stdlib-only VTK
legacy parser (token / section parsing of POINTS and POLYGONS, never
blind number scanning) and recompute volume by the divergence theorem
and area by triangle cross products, re-read it again with PyVista
itself, and take one 640 x 480 off-screen screenshot of the box to
``PyVistaProbe.png``. Every number is compared against the analytic
first-principles value (box 30000.0 um^3 / 8200.0 um^2; sphere
4/3*pi*10^3 um^3 / 4*pi*10^2 um^2) with the gates stated below.

Boolean mesh operations are explicitly NOT covered: VTK 9.7.2's
``vtkBooleanOperationPolyDataFilter`` (which PyVista's
``boolean_union`` / ``boolean_intersection`` / ``boolean_difference``
wrap) returns wrong volumes for overlapping boxes on this machine --
the adapter runs both a coplanar-overlap pair and a fully-offset pair
as a recorded negative control and the observed numbers are kept in
the run record as evidence of the exclusion. No boolean, no
interactive plotting, no Jupyter / Trame surface, no volume rendering,
no mesh I/O beyond the single ASCII ``.vtk`` file, and no full-toolkit
claim is covered.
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

PYVISTA_SOURCE = "https://github.com/pyvista/pyvista"
VTK_SOURCE = "https://gitlab.kitware.com/vtk/vtk"
#: Pinned PyVista: 0.49.3, the latest release at review time (GitHub
#: release v0.49.3, published 2026-11-24; the tag points directly at
#: this commit). PyVista is not a core dependency of this repository
#: (it is an optional ``viz`` extra, ``pyvista>=0.43`` in
#: ``pyproject.toml``, absent from the locked core install), so the
#: adapter's exact-version gate means the live test skips in CI (never
#: fails) and executes wherever the pinned isolated install is present.
PYVISTA_VERSION = "0.49.3"
#: GitHub tag ``v0.49.3`` (tagged 2026-11-24, "Bump version to
#: 0.49.3") peeled to its commit.
PYVISTA_PIN = "587a5b7873777fdf6b028bf34639038cf5abc261"
#: PyPI wheel ``pyvista-0.49.3-py3-none-any.whl`` (2,734,876 bytes),
#: the pinned install artifact. PyVista publishes a universal wheel,
#: so the wheel -- not the sdist -- is the pinned artifact.
PYVISTA_WHEEL = "pyvista-0.49.3-py3-none-any.whl"
PYVISTA_WHEEL_SHA256 = (
    "284f09c4b6d8cb2e2042f149a1deefef67adc09cab511535acdd11c1c74f1e63"
)
#: PyPI sdist ``pyvista-0.49.3.tar.gz`` (2,707,287 bytes), recorded
#: for completeness.
PYVISTA_SDIST_SHA256 = (
    "459490c04201ac9126cb73e5e6788fd10d9839f6e1d7f177b6ba7ffa448070d3"
)
#: Codeload tarball of the pinned tag (166,785,719 bytes), recorded
#: for completeness; the install uses the PyPI wheel, not this tarball.
PYVISTA_TARBALL_SHA256 = (
    "6f9ffcbb71dae10dd9d6ed5bef8f24d20f1fa86546c49163605ec3ff766c2188"
)
PYVISTA_LICENSE = "MIT"
#: VTK resolved by pip for ``pyvista==0.49.3`` (``vtk>=9.3.1,<9.8.0``):
#: 9.7.2, the latest satisfying release at install time.
VTK_VERSION = "9.7.2"
VTK_WHEEL = (
    "vtk-9.7.2-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.whl"
)
VTK_WHEEL_SHA256 = (
    "2a68d4c3fe9bc710cb27f59f32a1ed3aba6e1993a1f35fa9b8e0096f3e7c48b5"
)
VTK_LICENSE = "BSD"
PYVISTA_ENV_VAR = "TEXTLAYOUT_PYVISTA"
PYVISTA_CACHE_DIRNAME = "textlayout-pyvista"

#: Fixed smoke case: the box is the 60 x 50 x 10 um rectangular prism
#: (0, 0, 0)-(60, 50, 10); the sphere has radius 10 um at the origin
#: with theta/phi resolution 60. The box is triangulated (12 triangles,
#: 8 points) so its volume and area are exact to float precision; the
#: sphere is an inscribed triangulation, so its volume/area gates are
#: 1% (measured errors 0.25% / 0.13%).
COMPONENT_NAME = "PyVistaProbe"
VTK_FILE = "PyVistaProbe.vtk"
PNG_FILE = "PyVistaProbe.png"
BOX_BOUNDS_UM = (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
BOX_VOLUME_UM3 = 60.0 * 50.0 * 10.0
BOX_AREA_UM2 = 2.0 * (60.0 * 50.0 + 60.0 * 10.0 + 50.0 * 10.0)
BOX_BOUNDS_XYZ_UM = (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
BOX_N_POINTS = 8
BOX_N_CELLS = 12
SPHERE_RADIUS_UM = 10.0
SPHERE_CENTER_UM = (0.0, 0.0, 0.0)
SPHERE_RESOLUTION = 60
SPHERE_VOLUME_UM3 = 4.0 / 3.0 * math.pi * SPHERE_RADIUS_UM**3
SPHERE_AREA_UM2 = 4.0 * math.pi * SPHERE_RADIUS_UM**2
SCREENSHOT_WIDTH = 640
SCREENSHOT_HEIGHT = 480
#: Boolean negative control, pair 1 (coplanar overlap): B is the
#: 60 x 50 x 10 um box (40, 0, 0)-(100, 50, 10). The true union is the
#: 100 x 50 x 10 um box (50000.0 um^3), the intersection is
#: (40, 0, 0)-(60, 50, 10) (10000.0 um^3), and A minus B is
#: (0, 0, 0)-(40, 50, 10) (20000.0 um^3).
BOOL_A_BOUNDS_UM = (0.0, 60.0, 0.0, 50.0, 0.0, 10.0)
BOOL_B1_BOUNDS_UM = (40.0, 100.0, 0.0, 50.0, 0.0, 10.0)
BOOL_B1_UNION_VOLUME_UM3 = 50000.0
BOOL_B1_INTERSECTION_VOLUME_UM3 = 10000.0
BOOL_B1_DIFFERENCE_VOLUME_UM3 = 20000.0
#: Boolean negative control, pair 2 (fully offset, no shared face
#: plane): B is the 60 x 50 x 10 um box (40, 10, 5)-(100, 60, 15).
#: The true union is 56000.0 um^3, the intersection is the
#: 20 x 40 x 5 um overlap box (4000.0 um^3), and A minus B is
#: 26000.0 um^3.
BOOL_B2_BOUNDS_UM = (40.0, 100.0, 10.0, 60.0, 5.0, 15.0)
BOOL_B2_UNION_VOLUME_UM3 = 56000.0
BOOL_B2_INTERSECTION_VOLUME_UM3 = 4000.0
BOOL_B2_DIFFERENCE_VOLUME_UM3 = 26000.0

#: Acceptance gates, set after the isolated 0.49.3 run on this machine
#: (see ``docs/integrations/pyvista.md``). The box numbers are exact
#: to float precision (observed volume error 2.4e-16, area error 0.0);
#: the 1e-9 gates sit far above that while still rejecting a wrong
#: geometry, case, or install. The ASCII re-read is exact too -- every
#: box coordinate is an integer, so the writer emits it exactly -- and
#: its 1e-9 gates match. The sphere is an inscribed triangulation, so
#: its gates are 1% (observed 0.25% / 0.13%).
GATE_MAX_REL_BOX_ERROR = 1e-9
GATE_MAX_REL_REREAD_ERROR = 1e-9
GATE_MAX_REL_SPHERE_ERROR = 1e-2
GATE_MAX_SPHERE_BOUNDS_DEVIATION_UM = 0.1
#: The boolean negative control is only recorded, never gated to pass:
#: the gate below asserts the control RAN and the discrepancy is real
#: (union relative error above 5%), so a silently-fixed filter cannot
#: hide behind this record -- the exclusion would need re-verification.
GATE_MIN_BOOL_CONTROL_REL_ERROR = 0.05


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


class PyVistaInput(BaseModel):
    """Explicit inputs for the fixed mesh-measure smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    pyvista_version: str = Field(default=PYVISTA_VERSION, pattern=r"^0\.49\.3$")
    vtk_version: str = Field(default=VTK_VERSION, pattern=r"^9\.7\.2$")
    wheel_sha256: str = Field(
        default=PYVISTA_WHEEL_SHA256, min_length=64, max_length=64
    )
    vtk_wheel_sha256: str = Field(
        default=VTK_WHEEL_SHA256, min_length=64, max_length=64
    )
    git_pin: str = Field(default=PYVISTA_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    vtk_file: str = Field(default=VTK_FILE)
    png_file: str = Field(default=PNG_FILE)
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
    sphere_radius_um: float = Field(default=SPHERE_RADIUS_UM, gt=0)
    sphere_center_um: tuple[float, float, float] = Field(
        default=SPHERE_CENTER_UM
    )
    sphere_resolution: int = Field(default=SPHERE_RESOLUTION, gt=0)
    sphere_volume_um3: float = Field(default=SPHERE_VOLUME_UM3, gt=0)
    sphere_area_um2: float = Field(default=SPHERE_AREA_UM2, gt=0)
    screenshot_width: int = Field(default=SCREENSHOT_WIDTH, gt=0)
    screenshot_height: int = Field(default=SCREENSHOT_HEIGHT, gt=0)
    command: str = Field(
        default=(
            "PyVistaProbe: Box (0,0,0)-(60,50,10) triangulated + Sphere "
            "r=10 um (theta/phi 60); volume/area/bounds/n_points/n_cells; "
            "ASCII 'PyVistaProbe.vtk' write; stdlib VTK re-read + PyVista "
            "re-read; 640x480 off-screen screenshot 'PyVistaProbe.png'; "
            "boolean negative control on two overlapping-box pairs"
        )
    )


class PyVistaRunAssessment(BaseModel):
    """Strict reading of a ``pyvista_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.pyvista-mesh-run\.v1$",
    )
    box_volume_um3: float = Field(gt=0)
    box_area_um2: float = Field(gt=0)
    box_bounds_um: tuple[float, float, float, float, float, float]
    box_n_points: int = Field(gt=0)
    box_n_cells: int = Field(gt=0)
    sphere_volume_um3: float = Field(gt=0)
    sphere_area_um2: float = Field(gt=0)
    sphere_bounds_um: tuple[float, float, float, float, float, float]
    reread_volume_um3: float = Field(gt=0)
    reread_area_um2: float = Field(gt=0)
    reread_bounds_um: tuple[float, float, float, float, float, float]
    reread_n_points: int = Field(gt=0)
    reread_n_cells: int = Field(gt=0)
    pyvista_reread_volume_um3: float = Field(gt=0)
    pyvista_reread_area_um2: float = Field(gt=0)
    pyvista_reread_bounds_um: tuple[float, float, float, float, float, float]
    screenshot_width: int = Field(gt=0)
    screenshot_height: int = Field(gt=0)
    screenshot_bytes: int = Field(gt=0)
    rel_box_volume_error: float = Field(ge=0)
    rel_box_area_error: float = Field(ge=0)
    rel_sphere_volume_error: float = Field(ge=0)
    rel_sphere_area_error: float = Field(ge=0)
    rel_reread_volume_error: float = Field(ge=0)
    rel_reread_area_error: float = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> PyVistaInput:
    """The one predeclared smoke case, from the module-level truth."""

    return PyVistaInput()


# --- VTK legacy ASCII reading (stdlib only) ---------------------------------


def parse_vtk_legacy_ascii(text: str) -> dict[str, Any]:
    """Parse a VTK legacy ASCII ``POLYDATA`` file into points + triangles.

    Section-driven token parsing, never blind number scanning: the
    header must be ``# vtk DataFile Version`` / title / ``ASCII`` /
    ``DATASET POLYDATA``; the ``POINTS n <type>`` section yields 3n
    floats; the ``POLYGONS a b`` section yields either the VTK 5.1
    ``OFFSETS`` / ``CONNECTIVITY`` form (``a`` offsets, ``b``
    connectivity indices) or the classic ``k i0 i1 ...`` per-polygon
    form. Everything after the POLYGONS section (POINT_DATA, FIELD,
    ...) is ignored. A binary file, a non-POLYDATA dataset, a truncated
    section, a non-triangle cell, or an out-of-range index is a hard
    failure, so a changed writer cannot silently pass.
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
    take("POLYGONS")
    poly_a = take_int()
    poly_b = take_int()
    triangles: list[tuple[int, int, int]] = []
    if pos < len(tokens) and tokens[pos] == "OFFSETS":
        # VTK 5.1 form: OFFSETS (a values, first 0, last b) then
        # CONNECTIVITY (b indices). a == n_cells + 1 here.
        pos += 1
        offsets_type = tokens[pos] if pos < len(tokens) else "<eof>"
        if offsets_type not in ("vtktypeint64", "int", "int64"):
            raise ValueError(f"unexpected OFFSETS type: {offsets_type!r}")
        pos += 1
        if poly_a < 2:
            raise ValueError(f"OFFSETS count too small: {poly_a}")
        offsets = [take_int() for _ in range(poly_a)]
        if offsets[0] != 0 or offsets[-1] != poly_b:
            raise ValueError(
                f"OFFSETS do not span the connectivity: {offsets[0]}..{offsets[-1]}"
                f" vs {poly_b}"
            )
        if any(b <= a for a, b in zip(offsets, offsets[1:])):
            raise ValueError("OFFSETS are not strictly increasing")
        take("CONNECTIVITY")
        conn_type = tokens[pos] if pos < len(tokens) else "<eof>"
        if conn_type not in ("vtktypeint64", "int", "int64"):
            raise ValueError(f"unexpected CONNECTIVITY type: {conn_type!r}")
        pos += 1
        connectivity = [take_int() for _ in range(poly_b)]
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
        # Classic form: poly_a polygons, each "k i0 i1 ...".
        if poly_a <= 0:
            raise ValueError(f"POLYGONS count is not positive: {poly_a}")
        used = 0
        for _ in range(poly_a):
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
        if used != poly_b:
            raise ValueError(
                f"POLYGONS size mismatch: read {used} values, header says {poly_b}"
            )
    return {"points": points, "triangles": triangles}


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


def png_dimensions(data: bytes) -> tuple[int, int]:
    """PNG width/height from the IHDR chunk (stdlib struct parsing)."""

    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("screenshot is not a PNG file")
    length, chunk = struct.unpack(">I4s", data[8:16])
    if chunk != b"IHDR" or length != 13:
        raise ValueError("screenshot has no IHDR chunk first")
    width, height = struct.unpack(">II", data[16:24])
    if width <= 0 or height <= 0:
        raise ValueError(f"screenshot has non-positive size: {width}x{height}")
    return (width, height)


def gate_results(
    *,
    pyvista_version: str,
    vtk_version: str,
    box_volume_um3: float,
    box_area_um2: float,
    box_bounds_um: tuple[float, float, float, float, float, float],
    box_n_points: int,
    box_n_cells: int,
    sphere_volume_um3: float,
    sphere_area_um2: float,
    sphere_bounds_um: tuple[float, float, float, float, float, float],
    reread_volume_um3: float,
    reread_area_um2: float,
    reread_bounds_um: tuple[float, float, float, float, float, float],
    reread_n_points: int,
    reread_n_cells: int,
    pyvista_reread_volume_um3: float,
    pyvista_reread_area_um2: float,
    pyvista_reread_bounds_um: tuple[float, float, float, float, float, float],
    screenshot_width: int,
    screenshot_height: int,
    screenshot_bytes: int,
    bool_control_union_rel_error: float,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    sphere_bounds_ok = all(
        10.0 - GATE_MAX_SPHERE_BOUNDS_DEVIATION_UM <= abs(bound) <= 10.0
        for bound in sphere_bounds_um
    )
    return {
        "pyvista_version_is_0.49.3": pyvista_version == PYVISTA_VERSION,
        "vtk_version_is_9.7.2": vtk_version == VTK_VERSION,
        "box_volume_within_1e-9": (
            rel_err(box_volume_um3, BOX_VOLUME_UM3) <= GATE_MAX_REL_BOX_ERROR
        ),
        "box_area_within_1e-9": (
            rel_err(box_area_um2, BOX_AREA_UM2) <= GATE_MAX_REL_BOX_ERROR
        ),
        "box_bounds_exact": box_bounds_um == BOX_BOUNDS_XYZ_UM,
        "box_n_points_is_8": box_n_points == BOX_N_POINTS,
        "box_n_cells_is_12": box_n_cells == BOX_N_CELLS,
        "sphere_volume_within_1e-2": (
            rel_err(sphere_volume_um3, SPHERE_VOLUME_UM3)
            <= GATE_MAX_REL_SPHERE_ERROR
        ),
        "sphere_area_within_1e-2": (
            rel_err(sphere_area_um2, SPHERE_AREA_UM2)
            <= GATE_MAX_REL_SPHERE_ERROR
        ),
        "sphere_bounds_within_0.1_um": sphere_bounds_ok,
        "reread_volume_within_1e-9": (
            rel_err(reread_volume_um3, BOX_VOLUME_UM3)
            <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_area_within_1e-9": (
            rel_err(reread_area_um2, BOX_AREA_UM2)
            <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_bounds_exact": reread_bounds_um == BOX_BOUNDS_XYZ_UM,
        "reread_n_points_is_8": reread_n_points == BOX_N_POINTS,
        "reread_n_cells_is_12": reread_n_cells == BOX_N_CELLS,
        "reread_matches_pyvista_volume_within_1e-9": (
            rel_err(reread_volume_um3, box_volume_um3)
            <= GATE_MAX_REL_REREAD_ERROR
        ),
        "reread_matches_pyvista_area_within_1e-9": (
            rel_err(reread_area_um2, box_area_um2)
            <= GATE_MAX_REL_REREAD_ERROR
        ),
        "pyvista_reread_volume_within_1e-9": (
            rel_err(pyvista_reread_volume_um3, BOX_VOLUME_UM3)
            <= GATE_MAX_REL_REREAD_ERROR
        ),
        "pyvista_reread_area_within_1e-9": (
            rel_err(pyvista_reread_area_um2, BOX_AREA_UM2)
            <= GATE_MAX_REL_REREAD_ERROR
        ),
        "pyvista_reread_bounds_exact": (
            pyvista_reread_bounds_um == BOX_BOUNDS_XYZ_UM
        ),
        "pyvista_reread_matches_stdlib_volume_within_1e-9": (
            rel_err(pyvista_reread_volume_um3, reread_volume_um3)
            <= GATE_MAX_REL_REREAD_ERROR
        ),
        "pyvista_reread_matches_stdlib_area_within_1e-9": (
            rel_err(pyvista_reread_area_um2, reread_area_um2)
            <= GATE_MAX_REL_REREAD_ERROR
        ),
        "screenshot_is_640x480": (
            screenshot_width == SCREENSHOT_WIDTH
            and screenshot_height == SCREENSHOT_HEIGHT
        ),
        "screenshot_nonempty": screenshot_bytes > 0,
        "boolean_negative_control_recorded": (
            bool_control_union_rel_error > GATE_MIN_BOOL_CONTROL_REL_ERROR
        ),
    }


def assess_pyvista_run(run: dict[str, Any]) -> PyVistaRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded mesh, never trusted
    from the record's own ``all_gates_pass`` flag, so a tampered record
    cannot pass by editing the flag. Volumes and areas are recomputed
    from the recorded triangles with the same stdlib functions the
    adapter used.
    """

    try:
        mesh = run["mesh"]
        geometries = run["geometries"]
        reread = run["pyvista_reread"]
        results = run["results"]
        control = run["boolean_negative_control"]
        points = [
            (float(p[0]), float(p[1]), float(p[2])) for p in mesh["points"]
        ]
        triangles = [
            (int(t[0]), int(t[1]), int(t[2])) for t in mesh["triangles"]
        ]
        recomputed_volume = mesh_volume_um3(points, triangles)
        recomputed_area = mesh_area_um2(points, triangles)
        recomputed_bounds = mesh_bounds_um(points)
        recomputed_sha = mesh_sha(points, triangles)
        consistency = {
            "recorded_reread_volume_matches_recomputed": (
                rel_err(float(results["reread_volume_um3"]), recomputed_volume)
                <= GATE_MAX_REL_REREAD_ERROR
            ),
            "recorded_reread_area_matches_recomputed": (
                rel_err(float(results["reread_area_um2"]), recomputed_area)
                <= GATE_MAX_REL_REREAD_ERROR
            ),
            "recorded_reread_bounds_match_recomputed": (
                tuple(float(v) for v in results["reread_bounds_um"])
                == recomputed_bounds
            ),
            "recorded_mesh_sha_matches_recomputed": (
                str(run["mesh_sha256"]) == recomputed_sha
            ),
            "recorded_mesh_counts_match_parsed": (
                int(mesh["n_points"]) == len(points)
                and int(mesh["n_cells"]) == len(triangles)
            ),
        }
        gates = gate_results(
            pyvista_version=str(run["pyvista_version"]),
            vtk_version=str(run["vtk_version"]),
            box_volume_um3=float(geometries["box"]["pyvista_volume_um3"]),
            box_area_um2=float(geometries["box"]["pyvista_area_um2"]),
            box_bounds_um=_bounds_tuple(
                geometries["box"]["pyvista_bounds_um"]
            ),
            box_n_points=int(geometries["box"]["pyvista_n_points"]),
            box_n_cells=int(geometries["box"]["pyvista_n_cells"]),
            sphere_volume_um3=float(geometries["sphere"]["pyvista_volume_um3"]),
            sphere_area_um2=float(geometries["sphere"]["pyvista_area_um2"]),
            sphere_bounds_um=_bounds_tuple(
                geometries["sphere"]["pyvista_bounds_um"]
            ),
            reread_volume_um3=recomputed_volume,
            reread_area_um2=recomputed_area,
            reread_bounds_um=recomputed_bounds,
            reread_n_points=len(points),
            reread_n_cells=len(triangles),
            pyvista_reread_volume_um3=float(reread["volume_um3"]),
            pyvista_reread_area_um2=float(reread["area_um2"]),
            pyvista_reread_bounds_um=_bounds_tuple(reread["bounds_um"]),
            screenshot_width=int(run["screenshot_width"]),
            screenshot_height=int(run["screenshot_height"]),
            screenshot_bytes=int(run["screenshot_bytes"]),
            bool_control_union_rel_error=float(
                control["pair1"]["union_rel_volume_error"]
            ),
        )
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and all(gates.values())
            and all(consistency.values())
        )
        return PyVistaRunAssessment(
            record_schema=run["schema"],
            box_volume_um3=recomputed_volume,
            box_area_um2=recomputed_area,
            box_bounds_um=recomputed_bounds,
            box_n_points=len(points),
            box_n_cells=len(triangles),
            sphere_volume_um3=float(geometries["sphere"]["pyvista_volume_um3"]),
            sphere_area_um2=float(geometries["sphere"]["pyvista_area_um2"]),
            sphere_bounds_um=_bounds_tuple(
                geometries["sphere"]["pyvista_bounds_um"]
            ),
            reread_volume_um3=recomputed_volume,
            reread_area_um2=recomputed_area,
            reread_bounds_um=recomputed_bounds,
            reread_n_points=len(points),
            reread_n_cells=len(triangles),
            pyvista_reread_volume_um3=float(reread["volume_um3"]),
            pyvista_reread_area_um2=float(reread["area_um2"]),
            pyvista_reread_bounds_um=_bounds_tuple(reread["bounds_um"]),
            screenshot_width=int(run["screenshot_width"]),
            screenshot_height=int(run["screenshot_height"]),
            screenshot_bytes=int(run["screenshot_bytes"]),
            rel_box_volume_error=rel_err(
                float(geometries["box"]["pyvista_volume_um3"]), BOX_VOLUME_UM3
            ),
            rel_box_area_error=rel_err(
                float(geometries["box"]["pyvista_area_um2"]), BOX_AREA_UM2
            ),
            rel_sphere_volume_error=rel_err(
                float(geometries["sphere"]["pyvista_volume_um3"]),
                SPHERE_VOLUME_UM3,
            ),
            rel_sphere_area_error=rel_err(
                float(geometries["sphere"]["pyvista_area_um2"]), SPHERE_AREA_UM2
            ),
            rel_reread_volume_error=rel_err(recomputed_volume, BOX_VOLUME_UM3),
            rel_reread_area_error=rel_err(recomputed_area, BOX_AREA_UM2),
            return_code=int(results["return_code"]),
            solver_success=bool(results["solver_success"]),
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"pyvista run record is missing required fields: {exc}"
        ) from exc


def _discovered_parent(explicit: str | None = None) -> Path | None:
    """Parent directory of the discovered ``pyvista`` package, or None.

    The parent is the ``sys.path`` entry the package was found under
    (a site-packages directory, or the directory an explicit /
    ``TEXTLAYOUT_PYVISTA`` path points into).
    """

    location = discover_pyvista(explicit)
    if location is None:
        return None
    return Path(location).parent


def _import_selected(module_name: str, explicit: str | None = None) -> Any | None:
    """Import ``module_name`` from the installation discovery selected.

    The discovered location (explicit path, ``TEXTLAYOUT_PYVISTA``,
    or the ambient package) is put at the front of ``sys.path``
    first, so version checks and execution use the same installation
    discovery selected: an isolated install pointed at by the
    environment is actually used, not silently replaced by whatever
    the ambient interpreter happens to import. When a *different*
    copy of the module is already loaded (its origin is not under
    the selected location -- e.g. a stale copy imported from an
    earlier location), it is evicted and re-imported from the
    selected one; selection means selection. When the module is
    already loaded from the selected location, the loaded module
    wins. When discovery is neutralised (``sys.modules`` holds
    ``None``), the import raises and None is returned.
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
            del sys.modules[module_name]
    try:
        return importlib.import_module(module_name)
    except ImportError:
        return None


def _import_pyvista(explicit: str | None = None) -> Any | None:
    """Import ``pyvista`` from the installation discovery selected."""

    return _import_selected("pyvista", explicit)


def _import_vtk(explicit: str | None = None) -> Any | None:
    """Import ``vtk`` from the same installation as the discovered PyVista.

    VTK ships next to PyVista in the same site-packages directory, so
    the discovered PyVista parent is the ``sys.path`` entry for both.
    """

    return _import_selected("vtk", explicit)


def pyvista_version(explicit: str | None = None) -> str | None:
    """Installed ``pyvista`` version from the discovered installation, or None.

    PyVista exposes ``__version__`` (``0.49.3``), which is
    authoritative for the importable module; the distribution metadata
    is the fallback. The module must be discoverable first:
    distribution metadata alone (visible on ``sys.path``) must not
    report a version for a module that discovery has neutralised.
    The optional ``explicit`` path (or ``TEXTLAYOUT_PYVISTA``) selects
    the installation, exactly as :func:`discover_pyvista` does.
    """

    module = _import_pyvista(explicit)
    if module is None:
        return None
    version = getattr(module, "__version__", None)
    if isinstance(version, str):
        return version
    try:
        return importlib.metadata.version("pyvista")
    except importlib.metadata.PackageNotFoundError:
        return None


def vtk_version(explicit: str | None = None) -> str | None:
    """Installed ``vtk`` version (``vtk.VTK_VERSION``) from the discovered installation.

    The optional ``explicit`` path (or ``TEXTLAYOUT_PYVISTA``) selects
    the installation, exactly as :func:`discover_pyvista` does.
    """

    module = _import_vtk(explicit)
    if module is None:
        return None
    version = getattr(module, "VTK_VERSION", None)
    if isinstance(version, str):
        return version
    try:
        return importlib.metadata.version("vtk")
    except importlib.metadata.PackageNotFoundError:
        return None


def discover_pyvista(explicit: str | None = None) -> str | None:
    """Return the installed ``pyvista`` package location, or None.

    Order: explicit path, ``TEXTLAYOUT_PYVISTA``, then the importable
    ``pyvista`` package. Discovery never installs, downloads, or
    executes any PyVista workload beyond the version import.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(PYVISTA_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "__init__.py":
            return str(candidate.parent)
        if candidate.is_dir():
            if (candidate / "pyvista" / "__init__.py").is_file():
                return str(candidate / "pyvista")
            if (candidate / "__init__.py").is_file():
                return str(candidate)
    try:
        spec = importlib.util.find_spec("pyvista")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def pyvista_available(explicit: str | None = None) -> bool:
    """True only when the pinned PyVista 0.49.3 / VTK 9.7.2 is present.

    The version checks resolve through the same discovery as the
    location check, so an explicit / ``TEXTLAYOUT_PYVISTA``
    installation is judged by its own versions, not the ambient
    interpreter's.
    """

    if discover_pyvista(explicit) is None:
        return False
    return (
        pyvista_version(explicit) == PYVISTA_VERSION
        and vtk_version(explicit) == VTK_VERSION
    )


def _bounds_tuple(bounds: Any) -> tuple[float, float, float, float, float, float]:
    """One PyVista ``mesh.bounds`` (xmin, xmax, ymin, ymax, zmin, zmax)."""

    values = tuple(float(v) for v in bounds)
    if len(values) != 6:
        raise ValueError(f"expected 6 bounds, got {len(values)}")
    return (values[0], values[1], values[2], values[3], values[4], values[5])


def _boolean_control(
    pyvista_module: Any, *, a_bounds: tuple[float, ...], b_bounds: tuple[float, ...]
) -> dict[str, Any]:
    """One overlapping-box boolean pair, recorded, never gated to pass.

    Returns the PyVista-reported union / intersection / difference
    volumes, areas, and bounds next to the analytic truth. VTK 9.7.2's
    boolean filter returns wrong numbers for both pairs on this
    machine; the caller records them as the exclusion evidence.
    """

    box_a = pyvista_module.Box(bounds=a_bounds).triangulate()
    box_b = pyvista_module.Box(bounds=b_bounds).triangulate()
    out: dict[str, Any] = {}
    for op in ("union", "intersection", "difference"):
        try:
            if op == "union":
                mesh = box_a.boolean_union(box_b)
            elif op == "intersection":
                mesh = box_a.boolean_intersection(box_b)
            else:
                mesh = box_a.boolean_difference(box_b)
            out[op] = {
                "volume_um3": float(mesh.volume),
                "area_um2": float(mesh.area),
                "bounds_um": list(_bounds_tuple(mesh.bounds)),
            }
        except Exception as exc:  # noqa: BLE001 - the filter itself is the probe
            out[op] = {"error": f"{type(exc).__name__}: {exc}"}
    return out


def _validated_quantity_evidence(result: SimulationResult) -> QuantityEvidence | None:
    """Validate an executed result from its own data; never trust the cached flag.

    Returns the shared-contract :class:`QuantityEvidence` for the
    headline triangulated-box volume when -- and only when -- the
    result's own numbers, recomputed against the analytic constants,
    pass the gates and the retained solver outputs exist and are
    non-empty on disk. A result whose artifacts were deleted, whose
    quantities were tampered with, or whose ``all_gates_pass`` flag
    was forged returns None: the flag alone can never mint
    ``PHYSICS_VERIFIED``. The contract model's own validator is the
    last word: it re-enforces file existence, finite values, and
    error within tolerance structurally.
    """

    if result.solver != "pyvista" or result.status != "executed":
        return None
    quantities = result.extracted_quantities
    if quantities.get("all_gates_pass") is not True:
        return None
    required = (
        "box_volume_um3",
        "box_area_um2",
        "reread_volume_um3",
        "reread_area_um2",
        "pyvista_reread_volume_um3",
        "pyvista_reread_area_um2",
        "sphere_volume_um3",
        "sphere_area_um2",
        "screenshot_width",
        "screenshot_height",
        "screenshot_bytes",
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
    if rel_err(values["box_volume_um3"], BOX_VOLUME_UM3) > GATE_MAX_REL_BOX_ERROR:
        return None
    if rel_err(values["box_area_um2"], BOX_AREA_UM2) > GATE_MAX_REL_BOX_ERROR:
        return None
    if rel_err(values["reread_volume_um3"], BOX_VOLUME_UM3) > GATE_MAX_REL_REREAD_ERROR:
        return None
    if rel_err(values["reread_area_um2"], BOX_AREA_UM2) > GATE_MAX_REL_REREAD_ERROR:
        return None
    if (
        rel_err(values["pyvista_reread_volume_um3"], BOX_VOLUME_UM3)
        > GATE_MAX_REL_REREAD_ERROR
    ):
        return None
    if rel_err(values["pyvista_reread_area_um2"], BOX_AREA_UM2) > GATE_MAX_REL_REREAD_ERROR:
        return None
    if rel_err(values["sphere_volume_um3"], SPHERE_VOLUME_UM3) > GATE_MAX_REL_SPHERE_ERROR:
        return None
    if rel_err(values["sphere_area_um2"], SPHERE_AREA_UM2) > GATE_MAX_REL_SPHERE_ERROR:
        return None
    if (
        values["screenshot_width"] != float(SCREENSHOT_WIDTH)
        or values["screenshot_height"] != float(SCREENSHOT_HEIGHT)
        or values["screenshot_bytes"] <= 0
    ):
        return None
    artifacts = result.artifacts
    output_files: list[str] = []
    for key in ("run", "vtk", "png"):
        path = artifacts.get(key)
        if not isinstance(path, str) or not path:
            return None
        output_files.append(path)
    try:
        return QuantityEvidence(
            quantity="mesh-measure-probe triangulated-box volume vs "
            "predeclared 30000.0 um^3",
            target_value=BOX_VOLUME_UM3,
            target_unit="um^3",
            extracted_value=values["box_volume_um3"],
            extracted_unit="um^3",
            error_percent=rel_err(values["box_volume_um3"], BOX_VOLUME_UM3) * 100.0,
            tolerance_percent=GATE_MAX_REL_BOX_ERROR * 100.0,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"pyvista {PYVISTA_VERSION} (vtk {VTK_VERSION})",
            parser="textlayout.solvers.pyvista_adapter.PyVistaAdapter.parse",
            output_files=output_files,
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class PyVistaAdapter:
    """Fixed-probe PyVista adapter satisfying ``SolverAdapter``."""

    name: str = "pyvista"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_pyvista(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return pyvista_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed mesh-measure smoke-case input; no build is run here.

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
                solver="pyvista",
                readiness_level=0,
                reason=f"pyvista probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="pyvista",
                readiness_level=0,
                reason=f"pyvista probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / "pyvista_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="pyvista",
            readiness_level=2,
            reason="pyvista mesh-measure probe input prepared; no build run.",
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
        """Build the probe meshes with PyVista, measure, write, re-read.

        ``executable`` is accepted for protocol conformance only: this
        adapter executes in-process (there is no separate solver
        binary; the clipper2 module adapter follows the same
        convention). The installation executed is the one
        :func:`discover_pyvista` selects (explicit path,
        ``TEXTLAYOUT_PYVISTA``, or the ambient package), resolved
        through :func:`_import_pyvista`, so an isolated install
        pointed at by the environment is actually the one that runs.
        """

        _ = timeout_seconds
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="pyvista",
                readiness_level=prepared.readiness_level,
                reason="Prepared pyvista run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = PyVistaInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="pyvista",
                readiness_level=prepared.readiness_level,
                reason=f"pyvista probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="pyvista",
                readiness_level=prepared.readiness_level,
                reason=(
                    "PyVista 0.49.3 (VTK 9.7.2) is not installed; "
                    "returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # Static imports would make mypy resolve the optional
        # ``pyvista`` package, which is not installed in CI (it is
        # an optional extra, absent from the locked core install);
        # importlib keeps the discovery lazy and the adapter
        # type-checkable. The import resolves through discovery,
        # so the selected isolated installation is the one that
        # runs (see _import_pyvista); it returns None instead of
        # raising when no installation is importable.
        pyvista_module = _import_pyvista()
        if pyvista_module is None:
            return SimulationResult(
                status="skipped",
                solver="pyvista",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pyvista is not importable (discovery selected no "
                    "installation); returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            box = pyvista_module.Box(bounds=inputs.box_bounds_um).triangulate()
            box_volume = float(box.volume)
            box_area = float(box.area)
            box_bounds = _bounds_tuple(box.bounds)
            box_n_points = int(box.n_points)
            box_n_cells = int(box.n_cells)
            sphere = pyvista_module.Sphere(
                radius=inputs.sphere_radius_um,
                center=inputs.sphere_center_um,
                theta_resolution=inputs.sphere_resolution,
                phi_resolution=inputs.sphere_resolution,
            )
            sphere_volume = float(sphere.volume)
            sphere_area = float(sphere.area)
            sphere_bounds = _bounds_tuple(sphere.bounds)
            # Boolean negative control: both overlapping-box pairs are
            # recorded with their wrong VTK-filter numbers as the
            # evidence for the boolean exclusion. They are never gated
            # to pass.
            control_pair1 = _boolean_control(
                pyvista_module,
                a_bounds=BOOL_A_BOUNDS_UM,
                b_bounds=BOOL_B1_BOUNDS_UM,
            )
            control_pair2 = _boolean_control(
                pyvista_module,
                a_bounds=BOOL_A_BOUNDS_UM,
                b_bounds=BOOL_B2_BOUNDS_UM,
            )

            def _control_record(
                control: dict[str, Any],
                *,
                expected_union: float,
                expected_intersection: float,
                expected_difference: float,
            ) -> dict[str, Any]:
                record: dict[str, Any] = {"operations": control}
                for op, expected in (
                    ("union", expected_union),
                    ("intersection", expected_intersection),
                    ("difference", expected_difference),
                ):
                    entry = control.get(op, {})
                    volume = entry.get("volume_um3")
                    record[f"{op}_rel_volume_error"] = (
                        rel_err(float(volume), expected)
                        if isinstance(volume, (int, float))
                        else None
                    )
                    record[f"{op}_expected_volume_um3"] = expected
                return record

            control: dict[str, Any] = {
                "pair1": _control_record(
                    control_pair1,
                    expected_union=BOOL_B1_UNION_VOLUME_UM3,
                    expected_intersection=BOOL_B1_INTERSECTION_VOLUME_UM3,
                    expected_difference=BOOL_B1_DIFFERENCE_VOLUME_UM3,
                ),
                "pair2": _control_record(
                    control_pair2,
                    expected_union=BOOL_B2_UNION_VOLUME_UM3,
                    expected_intersection=BOOL_B2_INTERSECTION_VOLUME_UM3,
                    expected_difference=BOOL_B2_DIFFERENCE_VOLUME_UM3,
                ),
                "excluded": True,
                "note": (
                    "VTK 9.7.2 vtkBooleanOperationPolyDataFilter returns "
                    "wrong volumes for overlapping boxes; booleans are "
                    "excluded from this adapter's scope."
                ),
            }
            # The box mesh is the written artifact: ASCII VTK legacy, so
            # the stdlib parser below can re-read it exactly.
            vtk_path = out / inputs.vtk_file
            box.save(str(vtk_path), binary=False)
            require_artifact(vtk_path, "pyvista probe mesh")
            vtk_bytes = vtk_path.read_bytes()
            vtk_text = vtk_bytes.decode("utf-8")
            vtk_sha = hashlib.sha256(vtk_bytes).hexdigest()
            # Independent stdlib re-read of the file just written.
            parsed = parse_vtk_legacy_ascii(vtk_text)
            points = parsed["points"]
            triangles = parsed["triangles"]
            reread_volume = mesh_volume_um3(points, triangles)
            reread_area = mesh_area_um2(points, triangles)
            reread_bounds = mesh_bounds_um(points)
            reread_sha = mesh_sha(points, triangles)
            # PyVista's own re-read of the file it just wrote, as a
            # second opinion next to the independent stdlib parser.
            reread_mesh = pyvista_module.read(str(vtk_path))
            pv_reread_volume = float(reread_mesh.volume)
            pv_reread_area = float(reread_mesh.area)
            pv_reread_bounds = _bounds_tuple(reread_mesh.bounds)
            # Off-screen render: no X server is needed (the pinned vtk
            # wheel renders off-screen); the PNG is checked by its
            # IHDR dimensions, not by trusting the writer.
            png_path = out / inputs.png_file
            plotter = pyvista_module.Plotter(
                off_screen=True,
                window_size=(inputs.screenshot_width, inputs.screenshot_height),
            )
            try:
                plotter.add_mesh(box, color="lightblue", show_edges=True)
                plotter.screenshot(str(png_path))
            finally:
                plotter.close()
            require_artifact(png_path, "pyvista probe screenshot")
            png_bytes = png_path.read_bytes()
            png_sha = hashlib.sha256(png_bytes).hexdigest()
            png_width, png_height = png_dimensions(png_bytes)
            pair1_union_rel_error = control["pair1"]["union_rel_volume_error"]
            gates = gate_results(
                pyvista_version=pyvista_version() or "",
                vtk_version=vtk_version() or "",
                box_volume_um3=box_volume,
                box_area_um2=box_area,
                box_bounds_um=box_bounds,
                box_n_points=box_n_points,
                box_n_cells=box_n_cells,
                sphere_volume_um3=sphere_volume,
                sphere_area_um2=sphere_area,
                sphere_bounds_um=sphere_bounds,
                reread_volume_um3=reread_volume,
                reread_area_um2=reread_area,
                reread_bounds_um=reread_bounds,
                reread_n_points=len(points),
                reread_n_cells=len(triangles),
                pyvista_reread_volume_um3=pv_reread_volume,
                pyvista_reread_area_um2=pv_reread_area,
                pyvista_reread_bounds_um=pv_reread_bounds,
                screenshot_width=png_width,
                screenshot_height=png_height,
                screenshot_bytes=len(png_bytes),
                bool_control_union_rel_error=(
                    float(pair1_union_rel_error)
                    if isinstance(pair1_union_rel_error, (int, float))
                    else 0.0
                ),
            )
            record: dict[str, Any] = {
                "schema": "textlayout.pyvista-mesh-run.v1",
                "engine": (
                    "PyVista 0.49.3 (VTK 9.7.2) PyVistaProbe: Box "
                    "(0,0,0)-(60,50,10) triangulated + Sphere r=10 um "
                    "(theta/phi 60); volume/area/bounds/n_points/n_cells; "
                    "ASCII 'PyVistaProbe.vtk' write; stdlib VTK re-read + "
                    "PyVista re-read; 640x480 off-screen screenshot "
                    "'PyVistaProbe.png'; boolean negative control on two "
                    "overlapping-box pairs"
                ),
                "producer": (
                    "textlayout.solvers.pyvista_adapter.PyVistaAdapter.execute"
                ),
                "pyvista_version": PYVISTA_VERSION,
                "vtk_version": VTK_VERSION,
                "wheel_sha256": PYVISTA_WHEEL_SHA256,
                "vtk_wheel_sha256": VTK_WHEEL_SHA256,
                "git_pin": PYVISTA_PIN,
                "component_name": inputs.component_name,
                "vtk_file": inputs.vtk_file,
                "vtk_sha256": vtk_sha,
                "vtk_bytes": len(vtk_bytes),
                "png_file": inputs.png_file,
                "screenshot_sha256": png_sha,
                "screenshot_bytes": len(png_bytes),
                "screenshot_width": png_width,
                "screenshot_height": png_height,
                "mesh": {
                    "n_points": len(points),
                    "n_cells": len(triangles),
                    "points": [list(p) for p in points],
                    "triangles": [list(t) for t in triangles],
                },
                "mesh_sha256": reread_sha,
                "geometries": {
                    "box": {
                        "pyvista_volume_um3": box_volume,
                        "pyvista_area_um2": box_area,
                        "pyvista_bounds_um": list(box_bounds),
                        "pyvista_n_points": box_n_points,
                        "pyvista_n_cells": box_n_cells,
                        "expected_volume_um3": BOX_VOLUME_UM3,
                        "expected_area_um2": BOX_AREA_UM2,
                        "expected_bounds_um": list(BOX_BOUNDS_XYZ_UM),
                    },
                    "sphere": {
                        "pyvista_volume_um3": sphere_volume,
                        "pyvista_area_um2": sphere_area,
                        "pyvista_bounds_um": list(sphere_bounds),
                        "expected_volume_um3": SPHERE_VOLUME_UM3,
                        "expected_area_um2": SPHERE_AREA_UM2,
                    },
                },
                "pyvista_reread": {
                    "volume_um3": pv_reread_volume,
                    "area_um2": pv_reread_area,
                    "bounds_um": list(pv_reread_bounds),
                },
                "boolean_negative_control": control,
                "results": {
                    "box_volume_um3": box_volume,
                    "box_area_um2": box_area,
                    "box_bounds_um": list(box_bounds),
                    "box_n_points": box_n_points,
                    "box_n_cells": box_n_cells,
                    "sphere_volume_um3": sphere_volume,
                    "sphere_area_um2": sphere_area,
                    "sphere_bounds_um": list(sphere_bounds),
                    "reread_volume_um3": reread_volume,
                    "reread_area_um2": reread_area,
                    "reread_bounds_um": list(reread_bounds),
                    "reread_n_points": len(points),
                    "reread_n_cells": len(triangles),
                    "pyvista_reread_volume_um3": pv_reread_volume,
                    "pyvista_reread_area_um2": pv_reread_area,
                    "pyvista_reread_bounds_um": list(pv_reread_bounds),
                    "rel_box_volume_error": rel_err(box_volume, BOX_VOLUME_UM3),
                    "rel_box_area_error": rel_err(box_area, BOX_AREA_UM2),
                    "rel_sphere_volume_error": rel_err(
                        sphere_volume, SPHERE_VOLUME_UM3
                    ),
                    "rel_sphere_area_error": rel_err(
                        sphere_area, SPHERE_AREA_UM2
                    ),
                    "rel_reread_volume_error": rel_err(
                        reread_volume, BOX_VOLUME_UM3
                    ),
                    "rel_reread_area_error": rel_err(reread_area, BOX_AREA_UM2),
                    "return_code": 0,
                    "solver_success": True,
                    "runtime_seconds": time.perf_counter() - started,
                },
                "gates": {
                    "max_rel_box_error": GATE_MAX_REL_BOX_ERROR,
                    "max_rel_reread_error": GATE_MAX_REL_REREAD_ERROR,
                    "max_rel_sphere_error": GATE_MAX_REL_SPHERE_ERROR,
                    "max_sphere_bounds_deviation_um": (
                        GATE_MAX_SPHERE_BOUNDS_DEVIATION_UM
                    ),
                    "min_bool_control_rel_error": (
                        GATE_MIN_BOOL_CONTROL_REL_ERROR
                    ),
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    "pyvista_smoke_input.json": hashlib.sha256(
                        Path(artifacts["input"]).read_bytes()
                    ).hexdigest(),
                },
                "output_file_hashes": {
                    inputs.vtk_file: vtk_sha,
                    inputs.png_file: png_sha,
                },
            }
            run_path = out / "pyvista_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "pyvista run record")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="pyvista",
                readiness_level=prepared.readiness_level,
                reason=f"pyvista mesh probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "box_volume_um3": box_volume,
            "box_area_um2": box_area,
            "box_bounds_um": list(box_bounds),
            "box_n_points": box_n_points,
            "box_n_cells": box_n_cells,
            "sphere_volume_um3": sphere_volume,
            "sphere_area_um2": sphere_area,
            "sphere_bounds_um": list(sphere_bounds),
            "reread_volume_um3": reread_volume,
            "reread_area_um2": reread_area,
            "reread_bounds_um": list(reread_bounds),
            "reread_n_points": len(points),
            "reread_n_cells": len(triangles),
            "pyvista_reread_volume_um3": pv_reread_volume,
            "pyvista_reread_area_um2": pv_reread_area,
            "pyvista_reread_bounds_um": list(pv_reread_bounds),
            "screenshot_width": png_width,
            "screenshot_height": png_height,
            "screenshot_bytes": len(png_bytes),
            "rel_box_volume_error": rel_err(box_volume, BOX_VOLUME_UM3),
            "rel_box_area_error": rel_err(box_area, BOX_AREA_UM2),
            "rel_sphere_volume_error": rel_err(sphere_volume, SPHERE_VOLUME_UM3),
            "rel_sphere_area_error": rel_err(sphere_area, SPHERE_AREA_UM2),
            "rel_reread_volume_error": rel_err(reread_volume, BOX_VOLUME_UM3),
            "rel_reread_area_error": rel_err(reread_area, BOX_AREA_UM2),
            "all_gates_pass": all_pass,
            "pyvista_version": PYVISTA_VERSION,
            "vtk_version": VTK_VERSION,
            "wheel_sha256": PYVISTA_WHEEL_SHA256,
            "git_pin": PYVISTA_PIN,
        }
        artifacts.update(
            {
                "run": str(out / "pyvista_run.json"),
                "vtk": str(out / inputs.vtk_file),
                "png": str(out / inputs.png_file),
            }
        )
        return SimulationResult(
            status="executed",
            solver="pyvista",
            readiness_level=4 if all_pass else 3,
            reason=(
                "PyVista 0.49.3 (VTK 9.7.2) mesh-measure probe executed; "
                "independently re-read volume, area, and bounds agree with "
                "the predeclared geometry within the gates, and with "
                "PyVista's own reported numbers and its own re-read of the "
                "written file; off-screen screenshot is a 640x480 PNG."
                if all_pass
                else "PyVista 0.49.3 (VTK 9.7.2) mesh-measure probe "
                "executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                box_volume,
                BOX_VOLUME_UM3,
                GATE_MAX_REL_BOX_ERROR * 100.0,
                "triangulated-box volume vs predeclared 30000.0 um^3",
            ),
            warnings=(
                "Fixed mesh-measure probe only; booleans, interactive "
                "plotting, Jupyter/Trame, volume rendering, and other "
                "mesh I/O are out of scope -- see docs/integrations/pyvista.md.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"pyvista {PYVISTA_VERSION} (vtk {VTK_VERSION})",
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

    def parse(self, output: Path) -> PyVistaRunAssessment:
        """Read a ``pyvista_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "pyvista_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(
                f"pyvista run record is missing or invalid: {exc}"
            ) from exc
        if not isinstance(record, dict):
            raise ValueError("pyvista run record is not a JSON object")
        return assess_pyvista_run(record)

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result re-validates from its own data.

        The cached ``all_gates_pass`` flag is necessary but never
        sufficient: the numbers are recomputed against the analytic
        constants, and the retained run record, VTK file, and
        screenshot must exist and be non-empty (see
        :func:`_validated_quantity_evidence`).
        """

        return _validated_quantity_evidence(result) is not None

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the PyVista 0.49.3 (VTK 9.7.2)
        mesh-measure probe (one triangulated 60 x 50 x 10 um box and
        one radius-10 um sphere at theta/phi resolution 60) writes an
        ASCII VTK file whose independently re-read volume, area, and
        bounds agree with the predeclared geometry and with PyVista's
        own reported numbers and its own re-read of the written file
        within the stated gates, and takes a 640 x 480 off-screen
        screenshot. No boolean, interactive-plotting, Jupyter/Trame,
        volume-rendering, or full-toolkit claim is implied.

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
            "schema": "textlayout.pyvista-adapter-evidence.v1",
            "solver": "pyvista",
            "required_pyvista_version": PYVISTA_VERSION,
            "required_vtk_version": VTK_VERSION,
            "pyvista_version": PYVISTA_VERSION,
            "vtk_version": VTK_VERSION,
            "wheel_sha256": PYVISTA_WHEEL_SHA256,
            "source_pin": PYVISTA_PIN,
            "quantity": "mesh-measure-probe triangulated-box volume vs the "
            "predeclared 30000.0 um^3, with per-mesh volume, area, bounds, "
            "point/cell counts independently re-read from the ASCII VTK "
            "file, plus PyVista's own reported numbers and its own re-read "
            "of the written file and a 640x480 off-screen screenshot",
            "gates": {
                "max_rel_box_error": GATE_MAX_REL_BOX_ERROR,
                "max_rel_reread_error": GATE_MAX_REL_REREAD_ERROR,
                "max_rel_sphere_error": GATE_MAX_REL_SPHERE_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.pyvista_adapter.PyVistaAdapter.parse",
            "quantity_evidence": quantity_evidence,
            "result": result.to_dict(),
        }


__all__ = [
    "BOOL_A_BOUNDS_UM",
    "BOOL_B1_BOUNDS_UM",
    "BOOL_B1_DIFFERENCE_VOLUME_UM3",
    "BOOL_B1_INTERSECTION_VOLUME_UM3",
    "BOOL_B1_UNION_VOLUME_UM3",
    "BOOL_B2_BOUNDS_UM",
    "BOOL_B2_DIFFERENCE_VOLUME_UM3",
    "BOOL_B2_INTERSECTION_VOLUME_UM3",
    "BOOL_B2_UNION_VOLUME_UM3",
    "BOX_AREA_UM2",
    "BOX_BOUNDS_UM",
    "BOX_BOUNDS_XYZ_UM",
    "BOX_N_CELLS",
    "BOX_N_POINTS",
    "BOX_VOLUME_UM3",
    "COMPONENT_NAME",
    "GATE_MAX_REL_BOX_ERROR",
    "GATE_MAX_REL_REREAD_ERROR",
    "GATE_MAX_REL_SPHERE_ERROR",
    "GATE_MAX_SPHERE_BOUNDS_DEVIATION_UM",
    "GATE_MIN_BOOL_CONTROL_REL_ERROR",
    "PNG_FILE",
    "PYVISTA_CACHE_DIRNAME",
    "PYVISTA_ENV_VAR",
    "PYVISTA_LICENSE",
    "PYVISTA_PIN",
    "PYVISTA_SDIST_SHA256",
    "PYVISTA_SOURCE",
    "PYVISTA_TARBALL_SHA256",
    "PYVISTA_VERSION",
    "PYVISTA_WHEEL",
    "PYVISTA_WHEEL_SHA256",
    "SCREENSHOT_HEIGHT",
    "SCREENSHOT_WIDTH",
    "SPHERE_AREA_UM2",
    "SPHERE_CENTER_UM",
    "SPHERE_RADIUS_UM",
    "SPHERE_RESOLUTION",
    "SPHERE_VOLUME_UM3",
    "VTK_FILE",
    "VTK_LICENSE",
    "VTK_SOURCE",
    "VTK_VERSION",
    "VTK_WHEEL",
    "VTK_WHEEL_SHA256",
    "PyVistaAdapter",
    "PyVistaInput",
    "PyVistaRunAssessment",
    "assess_pyvista_run",
    "default_input",
    "discover_pyvista",
    "gate_results",
    "mesh_area_um2",
    "mesh_bounds_um",
    "mesh_sha",
    "mesh_volume_um3",
    "parse_vtk_legacy_ascii",
    "png_dimensions",
    "pyvista_available",
    "pyvista_version",
    "rel_err",
    "vtk_version",
]
