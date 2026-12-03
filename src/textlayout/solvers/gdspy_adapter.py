"""Typed Gdspy adapter: boolean-geometry probe with GDS readback.

Gdspy (``github.com/heitzmann/gdspy``) is the open-source, BSL-1.0
licensed Python GDSII layout library (``gdspy`` on PyPI): the
low-level GDSII reader/writer that PHIDL (#034) builds on, and an
independent upstream project in its own right -- not a wrapper
around PHIDL, gdsfactory (#031), kfactory (#032), or KLayout (#033).
This adapter drives Gdspy itself: ``GdsLibrary`` / ``Cell`` build
the cells, ``gdspy.boolean`` does the boolean union,
``gdspy.Rectangle`` / ``gdspy.Polygon`` / ``gdspy.CellReference``
build the geometry, ``GdsLibrary.write_gds`` writes the GDS, and
``Cell.get_polygons`` / ``Cell.get_bounding_box`` plus
``Polygon.area()`` report Gdspy's own geometry numbers for
comparison. The bounded scope is the one deterministic geometry
surface that can be executed on this machine and checked against
predeclared truth with an independent re-read: build a top cell
``GdspyProbe`` holding the boolean OR union of two overlapping
60 x 50 um rectangles on layer (1, 0) (the union is the 100 x 50 um
rectangle), one explicit 60 x 30 um polygon on layer (2, 0) at
offset (200, 100) um, and a ``GdspyRect`` cell holding a 40 x 20 um
rectangle on layer (3, 0), referenced at origin (300, 0) um; write
it with ``GdsLibrary.write_gds`` and compare the independently
re-read vertex sets, bounding boxes, and shoelace areas against the
predeclared truth, against Gdspy's own reported bbox/total area,
and against Gdspy's own re-read of the written file
(``GdsLibrary.read_gds``). Offset, text, paths, flexpaths, other
boolean operations, labels, the viewer, and the rest of the
toolkit are out of scope.
"""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import os
import struct
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact

GDSPY_SOURCE = "https://github.com/heitzmann/gdspy"
#: Pinned version: 1.6.13, the latest release at review time (PyPI
#: 2023-04-26; GitHub tag ``v1.6.13``). Gdspy is not a core dependency
#: of this repository (it is absent from ``pyproject.toml`` /
#: ``uv.lock``), so the adapter's exact-version gate means the live
#: test skips in CI (never fails) and executes wherever the pinned
#: isolated install is present.
GDSPY_VERSION = "1.6.13"
#: GitHub tag ``v1.6.13`` (released 2023-04-26) peeled to its commit.
GDSPY_PIN = "5234778068e8d85dde955056517dd5f95379b6d4"
#: PyPI sdist ``gdspy-1.6.13.zip`` (157,902 bytes); the package
#: publishes no wheel, so the sdist is the pinned artifact, verified
#: before install against the PyPI JSON API record. Its only runtime
#: dependency is numpy.
GDSPY_SDIST_SHA256 = (
    "38c61a7267f90767d90b8fcdda96c7a629df26e06f7153084c773f3d6363f4f0"
)
GDSPY_LICENSE = "BSL-1.0"
GDSPY_ENV_VAR = "TEXTLAYOUT_GDSPY"
GDSPY_CACHE_DIRNAME = "textlayout-gdspy"

#: Fixed smoke case: layer (1, 0) is the boolean OR union of two
#: overlapping 60 x 50 um rectangles, (0, 0)-(60, 50) and
#: (40, 0)-(100, 50), which is the 100 x 50 um rectangle; layer
#: (2, 0) is an explicit 60 x 30 um polygon at (200, 100); layer
#: (3, 0) is the ``GdspyRect`` cell's 40 x 20 um rectangle,
#: referenced at origin (300, 0).
COMPONENT_NAME = "GdspyProbe"
RECT_CELL_NAME = "GdspyRect"
GDS_FILE = "GdspyProbe.gds"
BOOL_A_MIN_UM = (0.0, 0.0)
BOOL_A_MAX_UM = (60.0, 50.0)
BOOL_B_MIN_UM = (40.0, 0.0)
BOOL_B_MAX_UM = (100.0, 50.0)
BOOL_LAYER = (1, 0)
POLY_POINTS_UM = ((200.0, 100.0), (260.0, 100.0), (260.0, 130.0), (200.0, 130.0))
POLY_LAYER = (2, 0)
REF_WIDTH_UM = 40.0
REF_HEIGHT_UM = 20.0
REF_LAYER = (3, 0)
REF_OFFSET_UM = (300.0, 0.0)
DB_NM_PER_UM = 1000
EXPECTED_AREA_L1_UM2 = 5000.0
EXPECTED_AREA_L2_UM2 = 1800.0
EXPECTED_AREA_L3_UM2 = 800.0
EXPECTED_TOTAL_AREA_UM2 = (
    EXPECTED_AREA_L1_UM2 + EXPECTED_AREA_L2_UM2 + EXPECTED_AREA_L3_UM2
)
EXPECTED_TOP_BBOX_UM = (0.0, 0.0, 340.0, 130.0)
EXPECTED_USER_UNIT_M = 1e-3
EXPECTED_DB_UNIT_M = 1e-9
GDS_HEADER_VERSION = 600

#: Expected geometry in integer database units (1 nm), as vertex sets.
#: The GDS ring order is the writer's, so comparison is by vertex set,
#: bounding box, and shoelace area -- never by ring order.
EXPECTED_L1_NM = frozenset({(0, 0), (0, 50000), (100000, 50000), (100000, 0)})
EXPECTED_L2_NM = frozenset(
    {(200000, 100000), (200000, 130000), (260000, 130000), (260000, 100000)}
)
EXPECTED_L3_NM = frozenset(
    {(300000, 0), (300000, 20000), (340000, 20000), (340000, 0)}
)
EXPECTED_BBOX_L1_NM = (0, 0, 100000, 50000)
EXPECTED_BBOX_L2_NM = (200000, 100000, 260000, 130000)
EXPECTED_BBOX_L3_NM = (300000, 0, 340000, 20000)
EXPECTED_TOP_BBOX_NM = (0, 0, 340000, 130000)
EXPECTED_AREA_L1_NM2 = 5_000_000_000
EXPECTED_AREA_L2_NM2 = 1_800_000_000
EXPECTED_AREA_L3_NM2 = 800_000_000

#: Acceptance gates, set after the isolated 1.6.13 run on this machine
#: (see ``docs/integrations/gdspy.md``). Every observed error is
#: exactly 0.0 (integer grid, exact areas); the 1e-12 gates sit far
#: above that while still rejecting a wrong geometry, case, or install.
GATE_MAX_REL_AREA_ERROR = 1e-12
GATE_MAX_REL_DB_UNIT_ERROR = 1e-12
GATE_MAX_REL_USER_UNIT_ERROR = 1e-12


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


class GdspyInput(BaseModel):
    """Explicit inputs for the fixed boolean-geometry smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    gdspy_version: str = Field(default=GDSPY_VERSION, pattern=r"^1\.6\.13$")
    sdist_sha256: str = Field(
        default=GDSPY_SDIST_SHA256, min_length=64, max_length=64
    )
    git_pin: str = Field(default=GDSPY_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    rect_cell_name: str = Field(default=RECT_CELL_NAME)
    gds_file: str = Field(default=GDS_FILE)
    bool_a_min_um: tuple[float, float] = Field(default=BOOL_A_MIN_UM)
    bool_a_max_um: tuple[float, float] = Field(default=BOOL_A_MAX_UM)
    bool_b_min_um: tuple[float, float] = Field(default=BOOL_B_MIN_UM)
    bool_b_max_um: tuple[float, float] = Field(default=BOOL_B_MAX_UM)
    bool_layer: tuple[int, int] = Field(default=BOOL_LAYER)
    poly_points_um: tuple[tuple[float, float], ...] = Field(
        default=POLY_POINTS_UM
    )
    poly_layer: tuple[int, int] = Field(default=POLY_LAYER)
    ref_width_um: float = Field(default=REF_WIDTH_UM, gt=0)
    ref_height_um: float = Field(default=REF_HEIGHT_UM, gt=0)
    ref_layer: tuple[int, int] = Field(default=REF_LAYER)
    ref_offset_um: tuple[float, float] = Field(default=REF_OFFSET_UM)
    expected_area_l1_um2: float = Field(default=EXPECTED_AREA_L1_UM2, gt=0)
    expected_area_l2_um2: float = Field(default=EXPECTED_AREA_L2_UM2, gt=0)
    expected_area_l3_um2: float = Field(default=EXPECTED_AREA_L3_UM2, gt=0)
    expected_top_bbox_um: tuple[float, float, float, float] = Field(
        default=EXPECTED_TOP_BBOX_UM
    )
    user_unit_m: float = Field(default=EXPECTED_USER_UNIT_M, gt=0)
    db_unit_m: float = Field(default=EXPECTED_DB_UNIT_M, gt=0)
    command: str = Field(
        default=(
            "GdspyProbe: gdspy.boolean('or') of Rectangle (0,0)-(60,50) "
            "and Rectangle (40,0)-(100,50) on (1,0) + Polygon "
            "(200,100)-(260,130) on (2,0) + CellReference to GdspyRect "
            "(Rectangle (0,0)-(40,20) on (3,0)) at origin (300,0); "
            "GdsLibrary.write_gds('GdspyProbe.gds'); Gdspy reports "
            "bbox and Polygon.area() for comparison, and "
            "GdsLibrary.read_gds re-reads the written file"
        )
    )

class GdspyRunAssessment(BaseModel):
    """Strict reading of a ``gdspy_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.gdspy-boolean-run\.v1$",
    )
    area_l1_um2: float = Field(gt=0)
    area_l2_um2: float = Field(gt=0)
    area_l3_um2: float = Field(gt=0)
    total_area_um2: float = Field(gt=0)
    expected_total_area_um2: float = Field(gt=0)
    rel_total_area_error: float = Field(ge=0)
    rel_area_l1_error: float = Field(ge=0)
    rel_area_l2_error: float = Field(ge=0)
    rel_area_l3_error: float = Field(ge=0)
    rel_db_unit_error: float = Field(ge=0)
    rel_user_unit_error: float = Field(ge=0)
    top_bbox_nm: tuple[int, int, int, int]
    gdspy_bbox_um: tuple[float, float, float, float]
    gdspy_area_um2: float = Field(gt=0)
    gdspy_reread_area_um2: float = Field(gt=0)
    gdspy_reread_bbox_um: tuple[float, float, float, float]
    return_code: int
    solver_success: bool
    all_gates_pass: bool

def default_input() -> GdspyInput:
    """The one predeclared smoke case, from the module-level truth."""

    return GdspyInput()


# --- GDSII reading (stdlib only) ----------------------------------------------


def gds_real(raw: bytes) -> float:
    """Decode one GDSII real (4- or 8-byte base-16 excess-64 format)."""

    if len(raw) not in (4, 8):
        raise ValueError(f"GDS real must be 4 or 8 bytes, got {len(raw)}")
    sign = -1.0 if raw[0] & 0x80 else 1.0
    exponent = (raw[0] & 0x7F) - 64
    mantissa = int.from_bytes(raw[1:], "big")
    if mantissa == 0:
        return 0.0
    # value = mantissa / 2**(8*(len-1)) * 16**exponent
    return sign * mantissa * (16.0 ** (exponent - 2 * (len(raw) - 1)))


@dataclass(frozen=True, slots=True)
class GdsBoundary:
    """One BOUNDARY element: layer, datatype, open ring of (x, y) nm."""

    layer: int
    datatype: int
    xy: tuple[tuple[int, int], ...]


@dataclass(frozen=True, slots=True)
class GdsSRef:
    """One SREF element: referenced cell, translation, rotation, mirror."""

    cell: str
    xy: tuple[int, int]
    angle_deg: float
    mirror: bool
    mag: float


@dataclass(frozen=True, slots=True)
class GdsCell:
    """One GDS structure with its boundaries and references."""

    name: str
    boundaries: tuple[GdsBoundary, ...]
    srefs: tuple[GdsSRef, ...]


@dataclass(frozen=True, slots=True)
class GdsLibrary:
    """A parsed GDSII stream: header, units, cells, element census."""

    header_version: int
    user_unit_m: float
    db_unit_m: float
    libname: str
    cells: tuple[tuple[str, GdsCell], ...]
    cell_order: tuple[str, ...]
    element_counts: tuple[tuple[str, int], ...]
    skipped_record_types: tuple[int, ...]

    def cell(self, name: str) -> GdsCell:
        for key, value in self.cells:
            if key == name:
                return value
        raise ValueError(f"cell {name!r} is not in the GDS library")

    def count(self, kind: str) -> int:
        for key, value in self.element_counts:
            if key == kind:
                return value
        return 0


def _read_records(data: bytes) -> Iterator[tuple[int, int, int, bytes]]:
    """Yield (offset, record_type, data_type, body) for every GDS record."""

    pos = 0
    while pos < len(data):
        if pos + 4 > len(data):
            raise ValueError(f"truncated GDS record header at offset {pos}")
        size, rtype, dtype = struct.unpack_from(">HBB", data, pos)
        if size < 4 or size % 2 != 0:
            raise ValueError(f"bad GDS record size {size} at offset {pos}")
        if pos + size > len(data):
            raise ValueError(f"truncated GDS record body at offset {pos}")
        yield pos, rtype, dtype, data[pos + 4: pos + size]
        pos += size


def parse_gds(data: bytes) -> GdsLibrary:
    """Parse a GDSII stream into cells with boundaries and references.

    Record types follow the GDSII spec; unknown types are skipped by
    size and reported. BOUNDARY rings must close; SREF must carry
    exactly one XY point, no AREF, magnification 1.0 and an angle that
    is a multiple of 90 degrees (anything else is a hard failure, so a
    changed writer cannot silently pass).
    """

    header = 0
    bgnlib = 1
    libname_rec = 2
    units = 3
    endlib = 4
    bgnstr = 5
    strname = 6
    endstr = 7
    boundary = 8
    path = 9
    sref = 10
    aref = 11
    text = 12
    layer = 13
    datatype = 14
    xy = 16
    endel = 17
    sname = 18
    node = 21
    # Record 25 is STRING (a TEXT field, skipped by size below).
    strans = 26
    mag = 27
    angle = 28
    propattr = 40
    propvalue = 41
    box = 42
    element_names = {
        boundary: "BOUNDARY",
        path: "PATH",
        sref: "SREF",
        text: "TEXT",
        node: "NODE",
        box: "BOX",
    }
    header_version: int | None = None
    user_unit_m: float | None = None
    db_unit_m: float | None = None
    libname: str | None = None
    cells: dict[str, GdsCell] = {}
    order: list[str] = []
    counts: dict[str, int] = {
        "boundary": 0,
        "path": 0,
        "text": 0,
        "node": 0,
        "box": 0,
        "sref": 0,
    }
    skipped: list[int] = []
    seen_endlib = False
    current_cell: dict[str, Any] | None = None
    current_element: dict[str, Any] | None = None

    def finish_element() -> None:
        nonlocal current_element
        if current_element is None:
            return
        el = current_element
        current_element = None
        if current_cell is None:
            raise ValueError("element outside a structure")
        if el["kind"] == "BOUNDARY":
            if el.get("layer") is None or el.get("datatype") is None or el.get("xy") is None:
                raise ValueError("BOUNDARY is missing LAYER, DATATYPE, or XY")
            pts = el["xy"]
            if len(pts) < 4 or pts[0] != pts[-1]:
                raise ValueError("BOUNDARY ring does not close")
            current_cell["boundaries"].append(
                GdsBoundary(
                    layer=el["layer"], datatype=el["datatype"], xy=tuple(pts[:-1])
                )
            )
            counts["boundary"] += 1
        elif el["kind"] == "SREF":
            if el.get("sname") is None or el.get("xy") is None:
                raise ValueError("SREF is missing SNAME or XY")
            if len(el["xy"]) != 1:
                raise ValueError("SREF must carry exactly one XY point")
            current_cell["srefs"].append(
                GdsSRef(
                    cell=el["sname"],
                    xy=el["xy"][0],
                    angle_deg=el.get("angle_deg", 0.0),
                    mirror=el.get("mirror", False),
                    mag=el.get("mag", 1.0),
                )
            )
            counts["sref"] += 1
        elif el["kind"].lower() in counts:
            counts[el["kind"].lower()] += 1

    for _pos, rtype, dtype, body in _read_records(data):
        if rtype == header:
            if header_version is not None:
                raise ValueError("duplicate HEADER record")
            if dtype != 2 or len(body) != 2:
                raise ValueError("HEADER must be one int16")
            header_version = struct.unpack(">h", body)[0]
        elif rtype == bgnlib:
            pass
        elif rtype == libname_rec:
            libname = body.rstrip(b"\x00").decode("ascii")
        elif rtype == units:
            if dtype != 5 or len(body) != 16:
                raise ValueError("UNITS must hold two 8-byte GDS reals")
            user_unit_m = gds_real(body[:8])
            db_unit_m = gds_real(body[8:])
        elif rtype == bgnstr:
            if current_cell is not None:
                raise ValueError("BGNSTR inside a structure")
            current_cell = {"name": None, "boundaries": [], "srefs": []}
        elif rtype == strname:
            if current_cell is None:
                raise ValueError("STRNAME outside a structure")
            current_cell["name"] = body.rstrip(b"\x00").decode("ascii")
        elif rtype == endstr:
            finish_element()
            if current_cell is None or current_cell["name"] is None:
                raise ValueError("ENDSTR without a named structure")
            if current_cell["name"] in cells:
                raise ValueError(f"duplicate cell {current_cell['name']!r}")
            cells[current_cell["name"]] = GdsCell(
                name=current_cell["name"],
                boundaries=tuple(current_cell["boundaries"]),
                srefs=tuple(current_cell["srefs"]),
            )
            order.append(current_cell["name"])
            current_cell = None
        elif rtype == endlib:
            seen_endlib = True
        elif rtype in element_names:
            if current_cell is None:
                raise ValueError("element outside a structure")
            finish_element()
            current_element = {"kind": element_names[rtype]}
        elif rtype == aref:
            raise ValueError("AREF is not supported by this reader")
        elif rtype == endel:
            finish_element()
        elif rtype == layer:
            if current_element is None or dtype != 2 or len(body) != 2:
                raise ValueError("LAYER outside an element or malformed")
            current_element["layer"] = struct.unpack(">h", body)[0]
        elif rtype == datatype:
            if current_element is None or dtype != 2 or len(body) != 2:
                raise ValueError("DATATYPE outside an element or malformed")
            current_element["datatype"] = struct.unpack(">h", body)[0]
        elif rtype == xy:
            if current_element is None or dtype != 3 or len(body) % 8 != 0:
                raise ValueError("XY outside an element or malformed")
            current_element["xy"] = [
                struct.unpack_from(">ii", body, i)
                for i in range(0, len(body), 8)
            ]
        elif rtype == sname:
            if current_element is None or current_element["kind"] != "SREF":
                raise ValueError("SNAME outside an SREF")
            current_element["sname"] = body.rstrip(b"\x00").decode("ascii")
        elif rtype == strans:
            if current_element is None or current_element["kind"] != "SREF":
                raise ValueError("STRANS outside an SREF")
            if dtype != 1 or len(body) != 2:
                raise ValueError("STRANS must be a 2-byte bit array")
            current_element["mirror"] = bool(body[0] & 0x80)
        elif rtype == mag:
            if current_element is None or current_element["kind"] != "SREF":
                raise ValueError("MAG outside an SREF")
            value = gds_real(body)
            if abs(value - 1.0) > 1e-12:
                raise ValueError(f"SREF magnification {value} is not 1.0")
            current_element["mag"] = value
        elif rtype == angle:
            if current_element is None or current_element["kind"] != "SREF":
                raise ValueError("ANGLE outside an SREF")
            value = gds_real(body)
            if abs(value / 90.0 - round(value / 90.0)) > 1e-9:
                raise ValueError(f"SREF angle {value} is not a multiple of 90")
            current_element["angle_deg"] = value % 360.0
        elif rtype in (propattr, propvalue):
            pass  # properties carry no geometry; skipped by size
        else:
            skipped.append(rtype)
    if not seen_endlib:
        raise ValueError("GDS stream has no ENDLIB")
    if current_cell is not None:
        raise ValueError("GDS stream ends inside a structure")
    if header_version is None or user_unit_m is None or db_unit_m is None:
        raise ValueError("GDS stream is missing HEADER or UNITS")
    return GdsLibrary(
        header_version=header_version,
        user_unit_m=user_unit_m,
        db_unit_m=db_unit_m,
        libname=libname if libname is not None else "",
        cells=tuple(cells.items()),
        cell_order=tuple(order),
        element_counts=tuple(counts.items()),
        skipped_record_types=tuple(sorted(set(skipped))),
    )


def _rotate(point: tuple[int, int], angle_deg: float) -> tuple[int, int]:
    x, y = point
    turns = int(round(angle_deg / 90.0)) % 4
    if turns == 0:
        return (x, y)
    if turns == 1:
        return (-y, x)
    if turns == 2:
        return (-x, -y)
    return (y, -x)


def flatten_cell(
    library: GdsLibrary, top: str
) -> dict[tuple[int, int], list[list[tuple[int, int]]]]:
    """Resolve SREFs under ``top`` into per-(layer, datatype) polygons (nm)."""

    if top not in {name for name, _cell in library.cells}:
        raise ValueError(f"top cell {top!r} is not in the GDS library")
    out: dict[tuple[int, int], list[list[tuple[int, int]]]] = {}
    seen: set[str] = set()

    def visit(name: str, dx: int, dy: int, angle: float, mirror: bool) -> None:
        if name in seen:
            raise ValueError(f"circular cell reference at {name!r}")
        cell = library.cell(name)
        seen.add(name)
        for b in cell.boundaries:
            placed: list[tuple[int, int]] = []
            for (x, y) in b.xy:
                if mirror:
                    x, y = x, -y
                x, y = _rotate((x, y), angle)
                placed.append((x + dx, y + dy))
            out.setdefault((b.layer, b.datatype), []).append(placed)
        for ref in cell.srefs:
            rx, ry = ref.xy
            if mirror:
                rx, ry = rx, -ry
            rx, ry = _rotate((rx, ry), angle)
            visit(
                ref.cell,
                dx + rx,
                dy + ry,
                (angle + ref.angle_deg) % 360.0,
                mirror ^ ref.mirror,
            )
        seen.discard(name)

    visit(top, 0, 0, 0.0, False)
    return out


def polygon_area_nm2(xy: list[tuple[int, int]]) -> int:
    """Shoelace area (exact integer arithmetic); the ring need not repeat."""

    total = 0
    for (x1, y1), (x2, y2) in zip(xy, xy[1:] + xy[:1]):
        total += x1 * y2 - x2 * y1
    if total % 2 != 0:
        raise ValueError("polygon area is not an integer number of nm^2")
    return abs(total) // 2


def bbox_nm(polys: list[list[tuple[int, int]]]) -> tuple[int, int, int, int]:
    """Bounding box (xmin, ymin, xmax, ymax) in nm over all polygons."""

    xs = [x for poly in polys for (x, _y) in poly]
    ys = [y for poly in polys for (_x, y) in poly]
    return (min(xs), min(ys), max(xs), max(ys))


def geometry_sha(layers: dict[tuple[int, int], list[list[tuple[int, int]]]]) -> str:
    """Canonical hash of the flattened geometry (timestamps excluded)."""

    parts = []
    for key in sorted(layers):
        for poly in sorted(layers[key]):
            parts.append(f"{key[0]}/{key[1]}:" + ",".join(f"{x},{y}" for x, y in poly))
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def layer_records(
    layers: dict[tuple[int, int], list[list[tuple[int, int]]]],
) -> dict[str, Any]:
    """Per-layer record: vertices, bbox, areas, errors vs truth.

    Gdspy reports per-layer areas through ``Polygon.area()`` on the
    polygons ``Cell.get_polygons`` returns, but the authoritative
    per-layer comparison here is the independent stdlib re-read
    against the predeclared truth; the Gdspy totals are compared
    against the re-read total in the gates.
    """

    def one(
        key: tuple[int, int],
        polys: list[list[tuple[int, int]]],
        expected_area_um2: float,
    ) -> dict[str, Any]:
        area_nm2 = sum(polygon_area_nm2(poly) for poly in polys)
        area_um2 = area_nm2 / 1e6
        return {
            "layer": list(key),
            "polygon_count": len(polys),
            "vertices_nm": sorted([list(p) for p in polys[0]]) if polys else [],
            # Ring order as read from the GDS (the sorted vertex set
            # above cannot reproduce the shoelace area); the assessment
            # recomputes areas from this ring, never from recorded areas.
            "ring_nm": [list(p) for p in polys[0]] if polys else [],
            "bbox_nm": list(bbox_nm(polys)) if polys else None,
            "area_nm2": area_nm2,
            "area_um2": area_um2,
            "expected_area_um2": expected_area_um2,
            "rel_area_error_vs_expected": rel_err(area_um2, expected_area_um2),
        }

    return {
        "1/0": one(BOOL_LAYER, layers.get(BOOL_LAYER, []), EXPECTED_AREA_L1_UM2),
        "2/0": one(POLY_LAYER, layers.get(POLY_LAYER, []), EXPECTED_AREA_L2_UM2),
        "3/0": one(REF_LAYER, layers.get(REF_LAYER, []), EXPECTED_AREA_L3_UM2),
    }


def gate_results(
    *,
    header_version: int,
    user_unit_m: float,
    db_unit_m: float,
    cell_names: list[str],
    top_sref_cells: list[str],
    referenced_cells_have_no_srefs: bool,
    element_counts: dict[str, int],
    skipped_record_types: list[int],
    layers: dict[tuple[int, int], list[list[tuple[int, int]]]],
    gdspy_bbox_um: tuple[float, float, float, float],
    gdspy_area_um2: float,
    gdspy_reread_bbox_um: tuple[float, float, float, float],
    gdspy_reread_area_um2: float,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    l1 = layers.get(BOOL_LAYER, [])
    l2 = layers.get(POLY_LAYER, [])
    l3 = layers.get(REF_LAYER, [])
    l1_area_um2 = sum(polygon_area_nm2(poly) for poly in l1) / 1e6
    l2_area_um2 = sum(polygon_area_nm2(poly) for poly in l2) / 1e6
    l3_area_um2 = sum(polygon_area_nm2(poly) for poly in l3) / 1e6
    total_area_um2 = l1_area_um2 + l2_area_um2 + l3_area_um2
    all_polys = [poly for polys in layers.values() for poly in polys]
    return {
        "header_is_600": header_version == GDS_HEADER_VERSION,
        "user_unit_within_1e-12_of_1mm": (
            rel_err(user_unit_m, EXPECTED_USER_UNIT_M)
            <= GATE_MAX_REL_USER_UNIT_ERROR
        ),
        "db_unit_within_1e-12_of_1nm": (
            rel_err(db_unit_m, EXPECTED_DB_UNIT_M) <= GATE_MAX_REL_DB_UNIT_ERROR
        ),
        "exactly_two_cells": len(cell_names) == 2,
        "top_cell_name_is_GdspyProbe": COMPONENT_NAME in cell_names,
        "referenced_cell_name_is_GdspyRect": (
            len(top_sref_cells) == 1 and top_sref_cells[0] == RECT_CELL_NAME
        ),
        "top_cell_has_exactly_one_sref": len(top_sref_cells) == 1,
        "referenced_cell_has_no_sref": referenced_cells_have_no_srefs,
        "no_path_text_node_box_elements": all(
            element_counts.get(kind, 0) == 0 for kind in ("path", "text", "node", "box")
        ),
        "no_skipped_record_types": skipped_record_types == [],
        "layer_1_polygon_count_is_1": len(l1) == 1,
        "layer_1_vertices_exact": len(l1) == 1 and set(l1[0]) == EXPECTED_L1_NM,
        "layer_1_bbox_exact": len(l1) == 1 and bbox_nm(l1) == EXPECTED_BBOX_L1_NM,
        "layer_1_area_within_1e-12": (
            rel_err(l1_area_um2, EXPECTED_AREA_L1_UM2) <= GATE_MAX_REL_AREA_ERROR
        ),
        "layer_2_polygon_count_is_1": len(l2) == 1,
        "layer_2_vertices_exact": len(l2) == 1 and set(l2[0]) == EXPECTED_L2_NM,
        "layer_2_bbox_exact": len(l2) == 1 and bbox_nm(l2) == EXPECTED_BBOX_L2_NM,
        "layer_2_area_within_1e-12": (
            rel_err(l2_area_um2, EXPECTED_AREA_L2_UM2) <= GATE_MAX_REL_AREA_ERROR
        ),
        "layer_3_polygon_count_is_1": len(l3) == 1,
        "layer_3_vertices_exact": len(l3) == 1 and set(l3[0]) == EXPECTED_L3_NM,
        "layer_3_bbox_exact": len(l3) == 1 and bbox_nm(l3) == EXPECTED_BBOX_L3_NM,
        "layer_3_area_within_1e-12": (
            rel_err(l3_area_um2, EXPECTED_AREA_L3_UM2) <= GATE_MAX_REL_AREA_ERROR
        ),
        "top_bbox_exact": bool(all_polys) and bbox_nm(all_polys) == EXPECTED_TOP_BBOX_NM,
        "gdspy_bbox_within_1e-12_of_expected": all(
            abs(a - b) <= 1e-12 * max(1.0, abs(b))
            for a, b in zip(gdspy_bbox_um, EXPECTED_TOP_BBOX_UM)
        ),
        "gdspy_area_within_1e-12_of_expected": (
            rel_err(gdspy_area_um2, EXPECTED_TOTAL_AREA_UM2) <= GATE_MAX_REL_AREA_ERROR
        ),
        "gdspy_area_agrees_with_reread_total_within_1e-12": (
            rel_err(gdspy_area_um2, total_area_um2) <= GATE_MAX_REL_AREA_ERROR
        ),
        "gdspy_reread_area_within_1e-12_of_expected": (
            rel_err(gdspy_reread_area_um2, EXPECTED_TOTAL_AREA_UM2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
        "gdspy_reread_bbox_exact": (
            tuple(gdspy_reread_bbox_um) == EXPECTED_TOP_BBOX_UM
        ),
        "gdspy_reread_agrees_with_gdspy_report_within_1e-12": (
            rel_err(gdspy_reread_area_um2, gdspy_area_um2)
            <= GATE_MAX_REL_AREA_ERROR
        ),
    }


def assess_gdspy_run(run: dict[str, Any]) -> GdspyRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded numbers, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag.
    """

    try:
        layers_record = run["layers"]
        results = run["results"]
        units = run["units"]
        cells = run["cells"]
        layers: dict[tuple[int, int], list[list[tuple[int, int]]]] = {}
        for key in ("1/0", "2/0", "3/0"):
            entry = layers_record[key]
            # Areas are recomputed from the recorded ring order, never
            # trusted from the record's own area fields: the sorted
            # vertex set cannot reproduce the shoelace area.
            ring = [tuple(point) for point in entry["ring_nm"]]
            layers[tuple(entry["layer"])] = [ring] if ring else []
        recomputed_l1 = sum(
            polygon_area_nm2(poly) for poly in layers.get(BOOL_LAYER, [])
        ) / 1e6
        recomputed_l2 = sum(
            polygon_area_nm2(poly) for poly in layers.get(POLY_LAYER, [])
        ) / 1e6
        recomputed_l3 = sum(
            polygon_area_nm2(poly) for poly in layers.get(REF_LAYER, [])
        ) / 1e6
        recomputed_total = recomputed_l1 + recomputed_l2 + recomputed_l3
        expected_total = float(results["expected_total_area_um2"])
        consistency = {
            "recorded_area_l1_matches_recomputed": (
                rel_err(float(layers_record["1/0"]["area_um2"]), recomputed_l1)
                <= GATE_MAX_REL_AREA_ERROR
            ),
            "recorded_area_l2_matches_recomputed": (
                rel_err(float(layers_record["2/0"]["area_um2"]), recomputed_l2)
                <= GATE_MAX_REL_AREA_ERROR
            ),
            "recorded_area_l3_matches_recomputed": (
                rel_err(float(layers_record["3/0"]["area_um2"]), recomputed_l3)
                <= GATE_MAX_REL_AREA_ERROR
            ),
            "recorded_total_area_matches_recomputed": (
                rel_err(float(results["total_area_um2"]), recomputed_total)
                <= GATE_MAX_REL_AREA_ERROR
            ),
        }
        top_cell = cells[COMPONENT_NAME]
        top_sref_cells = [ref["cell"] for ref in top_cell["srefs"]]
        referenced_ok = all(
            len(cells[name]["srefs"]) == 0 for name in top_sref_cells
        )
        gdspy_bbox = tuple(float(v) for v in run["gdspy_report"]["bbox_um"])
        reread_bbox = tuple(float(v) for v in run["gdspy_reread"]["bbox_um"])
        gates = gate_results(
            header_version=int(run["header_version"]),
            user_unit_m=float(units["user_unit_m"]),
            db_unit_m=float(units["db_unit_m"]),
            cell_names=list(cells),
            top_sref_cells=top_sref_cells,
            referenced_cells_have_no_srefs=referenced_ok,
            element_counts=dict(run["element_counts"]),
            skipped_record_types=list(run["skipped_record_types"]),
            layers=layers,
            gdspy_bbox_um=(gdspy_bbox[0], gdspy_bbox[1], gdspy_bbox[2], gdspy_bbox[3]),
            gdspy_area_um2=float(run["gdspy_report"]["area_um2"]),
            gdspy_reread_bbox_um=(
                reread_bbox[0], reread_bbox[1], reread_bbox[2], reread_bbox[3]
            ),
            gdspy_reread_area_um2=float(run["gdspy_reread"]["area_um2"]),
        )
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and all(gates.values())
            and all(consistency.values())
        )
        top_bbox_raw = [int(v) for v in run["top_bbox_nm"]]
        top_bbox_nm = (top_bbox_raw[0], top_bbox_raw[1], top_bbox_raw[2], top_bbox_raw[3])
        return GdspyRunAssessment(
            record_schema=run["schema"],
            area_l1_um2=recomputed_l1,
            area_l2_um2=recomputed_l2,
            area_l3_um2=recomputed_l3,
            total_area_um2=recomputed_total,
            expected_total_area_um2=expected_total,
            rel_total_area_error=rel_err(recomputed_total, expected_total),
            rel_area_l1_error=rel_err(recomputed_l1, EXPECTED_AREA_L1_UM2),
            rel_area_l2_error=rel_err(recomputed_l2, EXPECTED_AREA_L2_UM2),
            rel_area_l3_error=rel_err(recomputed_l3, EXPECTED_AREA_L3_UM2),
            rel_db_unit_error=rel_err(float(units["db_unit_m"]), EXPECTED_DB_UNIT_M),
            rel_user_unit_error=rel_err(
                float(units["user_unit_m"]), EXPECTED_USER_UNIT_M
            ),
            top_bbox_nm=top_bbox_nm,
            gdspy_bbox_um=(gdspy_bbox[0], gdspy_bbox[1], gdspy_bbox[2], gdspy_bbox[3]),
            gdspy_area_um2=float(run["gdspy_report"]["area_um2"]),
            gdspy_reread_area_um2=float(run["gdspy_reread"]["area_um2"]),
            gdspy_reread_bbox_um=(
                reread_bbox[0], reread_bbox[1], reread_bbox[2], reread_bbox[3]
            ),
            return_code=int(results["return_code"]),
            solver_success=bool(results["solver_success"]),
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"gdspy run record is missing required fields: {exc}") from exc


def gdspy_cell_report(
    gdspy_module: Any, cell: Any
) -> tuple[dict[str, float], tuple[float, float, float, float], float]:
    """Gdspy's own numbers for one cell: per-layer areas, bbox, total.

    ``Cell.get_polygons(by_spec=True)`` returns the flattened
    polygons (references resolved) keyed by ``(layer, datatype)``;
    each polygon's area comes from Gdspy's own ``Polygon.area()``,
    and the bounding box from ``Cell.get_bounding_box()``. The
    keys can be numpy integers after a ``read_gds`` round-trip, so
    they are normalised to plain ``int``; any non ``(layer,
    datatype)`` key is a hard failure, so a changed Gdspy cannot
    silently pass.
    """

    raw_polys = cell.get_polygons(by_spec=True)
    areas: dict[str, float] = {}
    total = 0.0
    for key, polygons in raw_polys.items():
        if not isinstance(key, tuple) or len(key) != 2:
            raise ValueError(f"unexpected get_polygons key {key!r}")
        layer_key = (int(key[0]), int(key[1]))
        layer_total = 0.0
        for points in polygons:
            ring = [[float(x), float(y)] for x, y in points]
            layer_total += float(gdspy_module.Polygon(ring).area())
        areas[f"{layer_key[0]}/{layer_key[1]}"] = layer_total
        total += layer_total
    raw_bbox = cell.get_bounding_box().tolist()
    bbox = (
        float(raw_bbox[0][0]),
        float(raw_bbox[0][1]),
        float(raw_bbox[1][0]),
        float(raw_bbox[1][1]),
    )
    return areas, bbox, total


def gdspy_version() -> str | None:
    """Top-level ``gdspy.__version__`` (light import: version only)."""

    try:
        module = importlib.import_module("gdspy")
    except Exception:
        return None
    version = getattr(module, "__version__", None)
    return str(version) if isinstance(version, str) else None


def discover_gdspy(explicit: str | None = None) -> str | None:
    """Return the installed ``gdspy`` package directory, or None.

    Order: explicit path, ``TEXTLAYOUT_GDSPY``, then the importable
    ``gdspy`` module. Discovery never installs, downloads, or
    executes any gdspy workload beyond the version import.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(GDSPY_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        package = candidate / "gdspy" if candidate.name != "gdspy" else candidate
        if (package / "__init__.py").is_file():
            return str(package)
        if candidate.is_dir() and (candidate / "__init__.py").is_file():
            return str(candidate)
    try:
        spec = importlib.util.find_spec("gdspy")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def gdspy_available(explicit: str | None = None) -> bool:
    """True only when the pinned gdspy 1.6.13 package is discoverable."""

    if discover_gdspy(explicit) is None:
        return False
    return gdspy_version() == GDSPY_VERSION


@dataclass(frozen=True, slots=True)
class GdspyAdapter:
    """Fixed-probe gdspy adapter satisfying ``SolverAdapter``."""

    name: str = "gdspy"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_gdspy(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return gdspy_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed boolean-geometry smoke-case input; no build is run here.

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
                solver="gdspy",
                readiness_level=0,
                reason=f"gdspy probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="gdspy",
                readiness_level=0,
                reason=f"gdspy probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / "gdspy_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="gdspy",
            readiness_level=2,
            reason="gdspy boolean probe input prepared; no build run.",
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
        """Build the probe library with gdspy, write GDS, re-read it."""

        _ = (executable, timeout_seconds)
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="gdspy",
                readiness_level=prepared.readiness_level,
                reason="Prepared gdspy run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = GdspyInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="gdspy",
                readiness_level=prepared.readiness_level,
                reason=f"gdspy probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="gdspy",
                readiness_level=prepared.readiness_level,
                reason=(
                    "gdspy 1.6.13 is not installed; returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        try:
            # Static imports would make mypy resolve the optional
            # ``gdspy`` package, which is not installed in CI (it is
            # not a core dependency and is absent from the mypy
            # overrides); importlib keeps the discovery lazy and the
            # adapter type-checkable.
            gdspy_module = importlib.import_module("gdspy")
        except ImportError as exc:
            return SimulationResult(
                status="skipped",
                solver="gdspy",
                readiness_level=prepared.readiness_level,
                reason=(
                    "gdspy is not importable "
                    f"({type(exc).__name__}: {exc}); returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            # A fresh GdsLibrary per run keeps the probe cells out of
            # any ambient layout; repeat builds in the same process
            # were verified to work (the fresh library must be made
            # gdspy's current library first, see below). The
            # referenced cell is created
            # first, so the written GDS lists GdspyRect before
            # GdspyProbe. Writer fact: the in-memory library defaults
            # are unit 1e-6 m / precision 1e-9 m, but gdspy's GDS
            # writer emits UNITS user 0.001 m (1 mm) with db 1e-9 m
            # -- the same pair PHIDL's gdspy-backed writer emits --
            # so the gate expects user 1e-3 m; geometry lives in db
            # units (1 nm) and is unaffected.
            library = gdspy_module.GdsLibrary()
            # ``new_cell`` registers the cell in the library AND in
            # gdspy's global ``current_library`` (a default empty
            # library at import), and refuses a name already present
            # there -- so a second build in the same process would
            # fail with "Cell named ... already present in library"
            # unless the fresh library is made current first.
            setattr(gdspy_module, "current_library", library)
            rect_cell = library.new_cell(inputs.rect_cell_name)
            rect_cell.add(
                gdspy_module.Rectangle(
                    (0.0, 0.0),
                    (inputs.ref_width_um, inputs.ref_height_um),
                    layer=inputs.ref_layer[0],
                    datatype=inputs.ref_layer[1],
                )
            )
            top = library.new_cell(inputs.component_name)
            # Gdspy's signature operation: the boolean OR union of
            # two overlapping rectangles. The union is the 100 x 50
            # um rectangle; the overlap (40, 0)-(60, 50) is counted
            # once, so the union area is 5000.0 um^2, not 6000.0.
            union = gdspy_module.boolean(
                gdspy_module.Rectangle(
                    inputs.bool_a_min_um,
                    inputs.bool_a_max_um,
                    layer=inputs.bool_layer[0],
                    datatype=inputs.bool_layer[1],
                ),
                gdspy_module.Rectangle(
                    inputs.bool_b_min_um,
                    inputs.bool_b_max_um,
                    layer=inputs.bool_layer[0],
                    datatype=inputs.bool_layer[1],
                ),
                "or",
                layer=inputs.bool_layer[0],
                datatype=inputs.bool_layer[1],
            )
            top.add(union)
            top.add(
                gdspy_module.Polygon(
                    [list(point) for point in inputs.poly_points_um],
                    layer=inputs.poly_layer[0],
                    datatype=inputs.poly_layer[1],
                )
            )
            top.add(
                gdspy_module.CellReference(
                    rect_cell, origin=inputs.ref_offset_um
                )
            )
            # Gdspy's own report: per-layer areas from
            # ``Polygon.area()`` over ``Cell.get_polygons``, and the
            # top bounding box from ``Cell.get_bounding_box()``.
            gdspy_areas, gdspy_bbox_um, gdspy_area_um2 = gdspy_cell_report(
                gdspy_module, top
            )
            gds_path = out / inputs.gds_file
            library.write_gds(str(gds_path))
            require_artifact(gds_path, "gdspy GDS output")
            gds_bytes = gds_path.read_bytes()
            # Gdspy's own re-read of the file it just wrote, as a
            # second opinion next to the independent stdlib parser
            # below: a fresh library, so the read-back cells cannot
            # leak into the next run in the same process.
            reread_library = gdspy_module.GdsLibrary()
            setattr(gdspy_module, "current_library", reread_library)
            reread_library.read_gds(str(gds_path))
            reread_top = reread_library.cells[inputs.component_name]
            reread_areas, reread_bbox_um, reread_area_um2 = gdspy_cell_report(
                gdspy_module, reread_top
            )
            parsed = parse_gds(gds_bytes)
            layers = flatten_cell(parsed, inputs.component_name)
            records = layer_records(layers)
            top_cell = parsed.cell(inputs.component_name)
            top_sref_cells = [ref.cell for ref in top_cell.srefs]
            referenced_ok = all(
                len(parsed.cell(name).srefs) == 0 for name in top_sref_cells
            )
            gates = gate_results(
                header_version=parsed.header_version,
                user_unit_m=parsed.user_unit_m,
                db_unit_m=parsed.db_unit_m,
                cell_names=list(parsed.cell_order),
                top_sref_cells=top_sref_cells,
                referenced_cells_have_no_srefs=referenced_ok,
                element_counts=dict(parsed.element_counts),
                skipped_record_types=list(parsed.skipped_record_types),
                layers=layers,
                gdspy_bbox_um=gdspy_bbox_um,
                gdspy_area_um2=gdspy_area_um2,
                gdspy_reread_bbox_um=reread_bbox_um,
                gdspy_reread_area_um2=reread_area_um2,
            )
            all_polys = [poly for polys in layers.values() for poly in polys]
            top_bbox = bbox_nm(all_polys)
            l1_area_um2 = float(records["1/0"]["area_um2"])
            l2_area_um2 = float(records["2/0"]["area_um2"])
            l3_area_um2 = float(records["3/0"]["area_um2"])
            total_area_um2 = l1_area_um2 + l2_area_um2 + l3_area_um2
            rel_total = rel_err(total_area_um2, EXPECTED_TOTAL_AREA_UM2)
            gds_sha = hashlib.sha256(gds_bytes).hexdigest()
            record: dict[str, Any] = {
                "schema": "textlayout.gdspy-boolean-run.v1",
                "engine": (
                    "gdspy 1.6.13 GdspyProbe: gdspy.boolean('or') of "
                    "Rectangle (0,0)-(60,50) and Rectangle (40,0)-(100,50) "
                    "on (1,0) + Polygon (200,100)-(260,130) on (2,0) + "
                    "CellReference to GdspyRect (Rectangle (0,0)-(40,20) "
                    "on (3,0)) at origin (300,0); "
                    "GdsLibrary.write_gds('GdspyProbe.gds'); Gdspy reports "
                    "bbox and Polygon.area(), and GdsLibrary.read_gds "
                    "re-reads the written file"
                ),
                "producer": (
                    "textlayout.solvers.gdspy_adapter."
                    "GdspyAdapter.execute"
                ),
                "gdspy_version": GDSPY_VERSION,
                "sdist_sha256": GDSPY_SDIST_SHA256,
                "git_pin": GDSPY_PIN,
                "component_name": inputs.component_name,
                "gds_file": inputs.gds_file,
                "gds_sha256": gds_sha,
                "gds_bytes": len(gds_bytes),
                "geometry_sha256": geometry_sha(layers),
                "units": {
                    "user_unit_m": parsed.user_unit_m,
                    "expected_user_unit_m": EXPECTED_USER_UNIT_M,
                    "rel_user_unit_error": rel_err(
                        parsed.user_unit_m, EXPECTED_USER_UNIT_M
                    ),
                    "db_unit_m": parsed.db_unit_m,
                    "expected_db_unit_m": EXPECTED_DB_UNIT_M,
                    "rel_db_unit_error": rel_err(parsed.db_unit_m, EXPECTED_DB_UNIT_M),
                },
                "header_version": parsed.header_version,
                "libname": parsed.libname,
                "cells": {
                    name: {
                        "boundaries": len(parsed.cell(name).boundaries),
                        "srefs": [
                            {
                                "cell": ref.cell,
                                "xy_nm": list(ref.xy),
                                "angle_deg": ref.angle_deg,
                                "mirror": ref.mirror,
                                "mag": ref.mag,
                            }
                            for ref in parsed.cell(name).srefs
                        ],
                    }
                    for name in parsed.cell_order
                },
                "cell_order": list(parsed.cell_order),
                "element_counts": dict(parsed.element_counts),
                "skipped_record_types": list(parsed.skipped_record_types),
                "layers": records,
                "top_bbox_nm": list(top_bbox),
                "expected_top_bbox_nm": list(EXPECTED_TOP_BBOX_NM),
                "gdspy_report": {
                    "bbox_um": list(gdspy_bbox_um),
                    "expected_top_bbox_um": list(EXPECTED_TOP_BBOX_UM),
                    "areas_um2": gdspy_areas,
                    "area_um2": gdspy_area_um2,
                    "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
                },
                "gdspy_reread": {
                    "bbox_um": list(reread_bbox_um),
                    "expected_top_bbox_um": list(EXPECTED_TOP_BBOX_UM),
                    "areas_um2": reread_areas,
                    "area_um2": reread_area_um2,
                    "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
                },
                "independent": {
                    "total_area_um2": total_area_um2,
                    "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
                    "rel_total_area_error": rel_total,
                },
                "results": {
                    "area_l1_um2": l1_area_um2,
                    "area_l2_um2": l2_area_um2,
                    "area_l3_um2": l3_area_um2,
                    "total_area_um2": total_area_um2,
                    "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
                    "rel_total_area_error": rel_total,
                    "rel_area_l1_error": float(records["1/0"]["rel_area_error_vs_expected"]),
                    "rel_area_l2_error": float(records["2/0"]["rel_area_error_vs_expected"]),
                    "rel_area_l3_error": float(records["3/0"]["rel_area_error_vs_expected"]),
                    "gdspy_bbox_um": list(gdspy_bbox_um),
                    "gdspy_reread_bbox_um": list(reread_bbox_um),
                    "return_code": 0,
                    "solver_success": True,
                    "runtime_seconds": time.perf_counter() - started,
                },
                "gates": {
                    "max_rel_area_error": GATE_MAX_REL_AREA_ERROR,
                    "max_rel_db_unit_error": GATE_MAX_REL_DB_UNIT_ERROR,
                    "max_rel_user_unit_error": GATE_MAX_REL_USER_UNIT_ERROR,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    inputs.gds_file: gds_sha,
                    "gdspy_smoke_input.json": hashlib.sha256(
                        Path(artifacts["input"]).read_bytes()
                    ).hexdigest(),
                },
                "output_file_hashes": {
                    inputs.gds_file: gds_sha,
                },
            }
            run_path = out / "gdspy_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "gdspy run record")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="gdspy",
                readiness_level=prepared.readiness_level,
                reason=f"gdspy boolean probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "area_l1_um2": l1_area_um2,
            "area_l2_um2": l2_area_um2,
            "area_l3_um2": l3_area_um2,
            "total_area_um2": total_area_um2,
            "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
            "rel_total_area_error": rel_total,
            "rel_area_l1_error": float(records["1/0"]["rel_area_error_vs_expected"]),
            "rel_area_l2_error": float(records["2/0"]["rel_area_error_vs_expected"]),
            "rel_area_l3_error": float(records["3/0"]["rel_area_error_vs_expected"]),
            "rel_db_unit_error": rel_err(parsed.db_unit_m, EXPECTED_DB_UNIT_M),
            "rel_user_unit_error": rel_err(parsed.user_unit_m, EXPECTED_USER_UNIT_M),
            "top_bbox_nm": list(top_bbox),
            "gdspy_bbox_um": list(gdspy_bbox_um),
            "gdspy_area_um2": gdspy_area_um2,
            "gdspy_reread_area_um2": reread_area_um2,
            "gdspy_reread_bbox_um": list(reread_bbox_um),
            "all_gates_pass": all_pass,
            "gdspy_version": GDSPY_VERSION,
            "sdist_sha256": GDSPY_SDIST_SHA256,
            "git_pin": GDSPY_PIN,
        }
        artifacts.update(
            {
                "run": str(out / "gdspy_run.json"),
                "gds": str(out / inputs.gds_file),
            }
        )
        return SimulationResult(
            status="executed",
            solver="gdspy",
            readiness_level=4 if all_pass else 3,
            reason=(
                "gdspy 1.6.13 boolean probe executed; independently "
                "re-read areas and bounding boxes agree with the "
                "predeclared geometry within the gates, and with "
                "Gdspy's own reported bbox and total area and its "
                "own re-read of the written file."
                if all_pass
                else "gdspy 1.6.13 boolean probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                total_area_um2,
                EXPECTED_TOTAL_AREA_UM2,
                GATE_MAX_REL_AREA_ERROR * 100.0,
                "total polygon area vs predeclared 7600.0 um^2",
            ),
            warnings=(
                "Fixed boolean probe only; not an offset, text, path, "
                "flexpath, other-boolean, label, viewer, or "
                "full-toolkit claim.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"gdspy {GDSPY_VERSION}",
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

    def parse(self, output: Path) -> GdspyRunAssessment:
        """Read a ``gdspy_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "gdspy_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"gdspy run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("gdspy run record is not a JSON object")
        return assess_gdspy_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "gdspy"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the gdspy 1.6.13 boolean probe (the
        OR union of two overlapping 60 x 50 um rectangles on (1, 0)
        as the 100 x 50 um rectangle, plus an explicit 60 x 30 um
        polygon on (2, 0) at (200, 100) um, plus a ``GdspyRect``
        40 x 20 um rectangle on (3, 0) referenced at (300, 0) um)
        writes a GDS whose independently re-read vertex sets,
        bounding boxes, and shoelace areas agree with the
        predeclared geometry and with Gdspy's own reported bbox and
        total area and its own re-read of the written file within
        the stated gates. No offset, text, path, flexpath,
        other-boolean, label, viewer, or full-toolkit claim is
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
            "schema": "textlayout.gdspy-adapter-evidence.v1",
            "solver": "gdspy",
            "required_gdspy_version": GDSPY_VERSION,
            "gdspy_version": GDSPY_VERSION,
            "sdist_sha256": GDSPY_SDIST_SHA256,
            "source_pin": GDSPY_PIN,
            "quantity": "boolean-probe total polygon area vs the "
            "predeclared 7600.0 um^2, with per-layer vertex sets, bounding "
            "boxes, and shoelace areas independently re-read from the GDS, "
            "plus Gdspy's own reported bbox and total area and its own "
            "re-read of the written file",
            "gates": {
                "max_rel_area_error": GATE_MAX_REL_AREA_ERROR,
                "max_rel_db_unit_error": GATE_MAX_REL_DB_UNIT_ERROR,
                "max_rel_user_unit_error": GATE_MAX_REL_USER_UNIT_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.gdspy_adapter.GdspyAdapter.parse",
            "result": result.to_dict(),
        }




__all__ = [
    "BOOL_A_MAX_UM",
    "BOOL_A_MIN_UM",
    "BOOL_B_MAX_UM",
    "BOOL_B_MIN_UM",
    "BOOL_LAYER",
    "COMPONENT_NAME",
    "DB_NM_PER_UM",
    "EXPECTED_AREA_L1_NM2",
    "EXPECTED_AREA_L1_UM2",
    "EXPECTED_AREA_L2_NM2",
    "EXPECTED_AREA_L2_UM2",
    "EXPECTED_AREA_L3_NM2",
    "EXPECTED_AREA_L3_UM2",
    "EXPECTED_BBOX_L1_NM",
    "EXPECTED_BBOX_L2_NM",
    "EXPECTED_BBOX_L3_NM",
    "EXPECTED_DB_UNIT_M",
    "EXPECTED_L1_NM",
    "EXPECTED_L2_NM",
    "EXPECTED_L3_NM",
    "EXPECTED_TOP_BBOX_NM",
    "EXPECTED_TOP_BBOX_UM",
    "EXPECTED_TOTAL_AREA_UM2",
    "EXPECTED_USER_UNIT_M",
    "GATE_MAX_REL_AREA_ERROR",
    "GATE_MAX_REL_DB_UNIT_ERROR",
    "GATE_MAX_REL_USER_UNIT_ERROR",
    "GDSPY_CACHE_DIRNAME",
    "GDSPY_ENV_VAR",
    "GDSPY_LICENSE",
    "GDSPY_PIN",
    "GDSPY_SDIST_SHA256",
    "GDSPY_SOURCE",
    "GDSPY_VERSION",
    "GDS_FILE",
    "GDS_HEADER_VERSION",
    "POLY_LAYER",
    "POLY_POINTS_UM",
    "RECT_CELL_NAME",
    "REF_HEIGHT_UM",
    "REF_LAYER",
    "REF_OFFSET_UM",
    "REF_WIDTH_UM",
    "GdsBoundary",
    "GdsCell",
    "GdsLibrary",
    "GdsSRef",
    "GdspyAdapter",
    "GdspyInput",
    "GdspyRunAssessment",
    "assess_gdspy_run",
    "bbox_nm",
    "default_input",
    "discover_gdspy",
    "flatten_cell",
    "gate_results",
    "gds_real",
    "gdspy_available",
    "gdspy_cell_report",
    "gdspy_version",
    "geometry_sha",
    "layer_records",
    "parse_gds",
    "polygon_area_nm2",
    "rel_err",
]
