"""Typed KLayout adapter: rectangle-geometry probe with GDS readback
and a DRC width check through KLayout's own Region engine.

KLayout (``github.com/KLayout/klayout``) is the open-source,
GPL-3.0-or-later-licensed IC layout viewer/editor and DRC engine;
its Python package ``klayout`` exposes the ``klayout.db`` geometry
core (``Layout``, cells, shapes, instances, GDS/OASIS I/O, ``Region``
boolean and DRC checks) directly, without any wrapper library. This
is what distinguishes this item from checklist entries 031
(gdsfactory) and 032 (kfactory): those probe Python layout libraries
built on top of KLayout, while this adapter drives KLayout itself --
``klayout.db.Layout`` builds the layout, ``Layout.write`` writes the
GDS, and ``klayout.db.Region.width_check`` runs the width rule. The
bounded scope is the one deterministic geometry surface that can be
executed on this machine and checked against predeclared truth with
an independent re-read: build a top cell ``KlayoutProbe`` holding one
explicit 100 x 50 um box on layer (1, 0) plus one ``KlayoutRect``
cell holding a 60 x 30 um box on layer (2, 0), instantiated at
offset (200, 100) um, write it with ``Layout.write``, and run two
width rules on the result -- a 10 um rule both layers pass (0
violations) and deliberately failing rules (60 um on layer (1, 0),
40 um on layer (2, 0)) that must each report exactly 1 violation,
so the checker is proven to detect, not just to pass. The adapter
parses the written GDS back with a stdlib-only GDSII reader (GDS
real decoding, BOUNDARY / SREF resolution with translation and
90-degree rotations), and compares the per-layer vertex sets,
bounding boxes, and shoelace areas against the predeclared truth
and against KLayout's own reported bbox/areas. Routing, cross
sections, netlists, ports, LVS, the GUI, and the rest of the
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

KLAYOUT_SOURCE = "https://github.com/KLayout/klayout"
#: Pinned version: 0.30.9, the version the repository's ``uv.lock``
#: already installs (core dependency ``klayout>=0.29``), so the
#: adapter's exact-version gate passes in CI and the live test
#: executes there on every matrix job. The latest release at review
#: time is 0.30.14 (2026-11-22); it is deliberately not pinned,
#: because pinning it would make the gate fail in CI (0.30.9 is what
#: ``uv sync --frozen`` installs) and the live test would skip
#: instead of executing. Upgrading the lock is out of scope for this
#: single item. The probe was verified to behave identically on
#: 0.30.14 in a scratch check (same 326-byte GDS shape, same width
#: counts), so the pin is a lock-alignment choice, not an API one.
KLAYOUT_VERSION = "0.30.9"
#: GitHub tag ``v0.30.9`` (released 2026-05-29) peeled to its commit;
#: the tag is lightweight, pointing directly at this commit.
KLAYOUT_PIN = "6270877110ef808dd442fd2244164cec06a7b10e"
#: PyPI wheel ``klayout-0.30.9-cp312-cp312-manylinux_2_27_x86_64.
#: manylinux_2_28_x86_64.whl`` (27,277,862 bytes), verified before
#: install against the PyPI JSON API record.
KLAYOUT_WHEEL_SHA256 = (
    "b6209c7068f1521349de0f0974902e41807d5cfe4e9417ec68c74925e3f30c21"
)
#: PyPI sdist ``klayout-0.30.9.tar.gz`` (4,481,894 bytes); the hash
#: matches the ``uv.lock`` record for klayout 0.30.9 exactly.
KLAYOUT_SDIST_SHA256 = (
    "6dd556bc19e19627b5138e9c6c742244e3b56768d6cbdfa0c5988c86f8787c0e"
)
KLAYOUT_LICENSE = "GPL-3.0-or-later"
KLAYOUT_ENV_VAR = "TEXTLAYOUT_KLAYOUT"
KLAYOUT_CACHE_DIRNAME = "textlayout-klayout"

#: Fixed smoke case: explicit 100 x 50 um box on (1, 0) plus the
#: ``KlayoutRect`` cell's 60 x 30 um box on (2, 0), instantiated at
#: offset (200, 100) um.
COMPONENT_NAME = "KlayoutProbe"
RECT_CELL_NAME = "KlayoutRect"
GDS_FILE = "KlayoutProbe.gds"
RECT_WIDTH_UM = 100.0
RECT_HEIGHT_UM = 50.0
RECT_LAYER = (1, 0)
LIB_WIDTH_UM = 60.0
LIB_HEIGHT_UM = 30.0
LIB_LAYER = (2, 0)
LIB_OFFSET_UM = (200.0, 100.0)
DB_NM_PER_UM = 1000
EXPECTED_AREA_L1_UM2 = RECT_WIDTH_UM * RECT_HEIGHT_UM
EXPECTED_AREA_L2_UM2 = LIB_WIDTH_UM * LIB_HEIGHT_UM
EXPECTED_TOTAL_AREA_UM2 = EXPECTED_AREA_L1_UM2 + EXPECTED_AREA_L2_UM2
EXPECTED_TOP_BBOX_UM = (0.0, 0.0, 260.0, 130.0)
EXPECTED_DB_UNIT_M = 1e-9
GDS_HEADER_VERSION = 600

#: Expected geometry in integer database units (1 nm), as vertex sets.
#: The GDS ring order is the writer's, so comparison is by vertex set,
#: bounding box, and shoelace area -- never by ring order.
EXPECTED_L1_NM = frozenset({(0, 0), (0, 50000), (100000, 50000), (100000, 0)})
EXPECTED_L2_NM = frozenset(
    {(200000, 100000), (200000, 130000), (260000, 130000), (260000, 100000)}
)
EXPECTED_BBOX_L1_NM = (0, 0, 100000, 50000)
EXPECTED_BBOX_L2_NM = (200000, 100000, 260000, 130000)
EXPECTED_TOP_BBOX_NM = (0, 0, 260000, 130000)
EXPECTED_AREA_L1_NM2 = 5_000_000_000
EXPECTED_AREA_L2_NM2 = 1_800_000_000

#: Acceptance gates, set after the isolated 0.30.9 run on this machine
#: (see ``docs/integrations/klayout.md``). Every observed error is
#: exactly 0.0 (integer grid, exact areas); the 1e-12 gates sit far
#: above that while still rejecting a wrong geometry, case, or install.
GATE_MAX_REL_AREA_ERROR = 1e-12
GATE_MAX_REL_DB_UNIT_ERROR = 1e-12

#: DRC width rules for the fixed smoke case (um). The 10 um rule is
#: the passing rule: both probe boxes are at least 30 um wide, so
#: ``Region.width_check`` must report exactly 0 violations on each
#: layer. The 60 um (layer (1, 0), box width 50 um) and 40 um
#: (layer (2, 0), box width 30 um) rules are deliberately failing:
#: each must report exactly 1 violation edge pair, proving the
#: checker detects a real violation rather than vacuously passing.
DRC_PASS_MIN_WIDTH_UM = 10.0
DRC_FAIL_MIN_WIDTH_L1_UM = 60.0
DRC_FAIL_MIN_WIDTH_L2_UM = 40.0
EXPECTED_DRC_PASS_VIOLATIONS = 0
EXPECTED_DRC_FAIL_VIOLATIONS = 1


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


class KlayoutInput(BaseModel):
    """Explicit inputs for the fixed rectangle smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    klayout_version: str = Field(default=KLAYOUT_VERSION, pattern=r"^0\.30\.9$")
    wheel_sha256: str = Field(
        default=KLAYOUT_WHEEL_SHA256, min_length=64, max_length=64
    )
    git_pin: str = Field(default=KLAYOUT_PIN, pattern=r"^[0-9a-f]{40}$")
    component_name: str = Field(default=COMPONENT_NAME)
    rect_cell_name: str = Field(default=RECT_CELL_NAME)
    gds_file: str = Field(default=GDS_FILE)
    rect_width_um: float = Field(default=RECT_WIDTH_UM, gt=0)
    rect_height_um: float = Field(default=RECT_HEIGHT_UM, gt=0)
    rect_layer: tuple[int, int] = Field(default=RECT_LAYER)
    lib_width_um: float = Field(default=LIB_WIDTH_UM, gt=0)
    lib_height_um: float = Field(default=LIB_HEIGHT_UM, gt=0)
    lib_layer: tuple[int, int] = Field(default=LIB_LAYER)
    lib_offset_um: tuple[float, float] = Field(default=LIB_OFFSET_UM)
    expected_area_l1_um2: float = Field(default=EXPECTED_AREA_L1_UM2, gt=0)
    expected_area_l2_um2: float = Field(default=EXPECTED_AREA_L2_UM2, gt=0)
    expected_top_bbox_um: tuple[float, float, float, float] = Field(
        default=EXPECTED_TOP_BBOX_UM
    )
    db_unit_m: float = Field(default=EXPECTED_DB_UNIT_M, gt=0)
    drc_pass_min_width_um: float = Field(default=DRC_PASS_MIN_WIDTH_UM, gt=0)
    drc_fail_min_width_l1_um: float = Field(
        default=DRC_FAIL_MIN_WIDTH_L1_UM, gt=0
    )
    drc_fail_min_width_l2_um: float = Field(
        default=DRC_FAIL_MIN_WIDTH_L2_UM, gt=0
    )
    command: str = Field(
        default=(
            "KlayoutProbe: explicit 100x50 um box on (1,0) + "
            "KlayoutRect cell 60x30 um box on (2,0) instantiated at "
            "(200,100) um; Layout.write('KlayoutProbe.gds'); "
            "Region.width_check: 10 um rule passes on both layers, "
            "60 um rule on (1,0) and 40 um rule on (2,0) each "
            "report exactly 1 violation"
        )
    )


class KlayoutRunAssessment(BaseModel):
    """Strict reading of a ``klayout_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.klayout-rectangle-run\.v1$",
    )
    area_l1_um2: float = Field(gt=0)
    area_l2_um2: float = Field(gt=0)
    total_area_um2: float = Field(gt=0)
    expected_total_area_um2: float = Field(gt=0)
    rel_total_area_error: float = Field(ge=0)
    rel_area_l1_error: float = Field(ge=0)
    rel_area_l2_error: float = Field(ge=0)
    rel_db_unit_error: float = Field(ge=0)
    top_bbox_nm: tuple[int, int, int, int]
    klayout_bbox_um: tuple[float, float, float, float]
    drc_pass_violations_l1: int = Field(ge=0)
    drc_pass_violations_l2: int = Field(ge=0)
    drc_fail_violations_l1: int = Field(ge=0)
    drc_fail_violations_l2: int = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> KlayoutInput:
    """The one predeclared smoke case, from the module-level truth."""

    return KlayoutInput()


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
    strans = 25
    mag = 26
    angle = 27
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
    kl_area_l1_um2: float,
    kl_area_l2_um2: float,
) -> dict[str, Any]:
    """Per-layer record: vertices, bbox, areas, errors vs truth and kf."""

    def one(
        key: tuple[int, int],
        polys: list[list[tuple[int, int]]],
        expected_area_um2: float,
        kl_area_um2: float,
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
            "klayout_area_um2": kl_area_um2,
            "rel_area_error_vs_expected": rel_err(area_um2, expected_area_um2),
            "rel_area_error_vs_klayout": rel_err(area_um2, kl_area_um2),
        }

    return {
        "1/0": one(RECT_LAYER, layers.get(RECT_LAYER, []), EXPECTED_AREA_L1_UM2, kl_area_l1_um2),
        "2/0": one(LIB_LAYER, layers.get(LIB_LAYER, []), EXPECTED_AREA_L2_UM2, kl_area_l2_um2),
    }


def gate_results(
    *,
    header_version: int,
    db_unit_m: float,
    cell_names: list[str],
    top_sref_cells: list[str],
    referenced_cells_have_no_srefs: bool,
    element_counts: dict[str, int],
    skipped_record_types: list[int],
    layers: dict[tuple[int, int], list[list[tuple[int, int]]]],
    kl_bbox_um: tuple[float, float, float, float],
    kl_area_l1_um2: float,
    kl_area_l2_um2: float,
    drc_pass_violations_l1: int,
    drc_pass_violations_l2: int,
    drc_fail_violations_l1: int,
    drc_fail_violations_l2: int,
) -> dict[str, bool]:
    """Judge one run against every acceptance gate."""

    l1 = layers.get(RECT_LAYER, [])
    l2 = layers.get(LIB_LAYER, [])
    l1_area_um2 = sum(polygon_area_nm2(poly) for poly in l1) / 1e6
    l2_area_um2 = sum(polygon_area_nm2(poly) for poly in l2) / 1e6
    all_polys = [poly for polys in layers.values() for poly in polys]
    return {
        "header_is_600": header_version == GDS_HEADER_VERSION,
        "db_unit_within_1e-12_of_1nm": (
            rel_err(db_unit_m, EXPECTED_DB_UNIT_M) <= GATE_MAX_REL_DB_UNIT_ERROR
        ),
        "exactly_two_cells": len(cell_names) == 2,
        "top_cell_name_is_KlayoutProbe": COMPONENT_NAME in cell_names,
        "referenced_cell_name_is_KlayoutRect": (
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
        "layer_1_area_agrees_with_klayout_within_1e-12": (
            rel_err(l1_area_um2, kl_area_l1_um2) <= GATE_MAX_REL_AREA_ERROR
        ),
        "layer_2_polygon_count_is_1": len(l2) == 1,
        "layer_2_vertices_exact": len(l2) == 1 and set(l2[0]) == EXPECTED_L2_NM,
        "layer_2_bbox_exact": len(l2) == 1 and bbox_nm(l2) == EXPECTED_BBOX_L2_NM,
        "layer_2_area_within_1e-12": (
            rel_err(l2_area_um2, EXPECTED_AREA_L2_UM2) <= GATE_MAX_REL_AREA_ERROR
        ),
        "layer_2_area_agrees_with_klayout_within_1e-12": (
            rel_err(l2_area_um2, kl_area_l2_um2) <= GATE_MAX_REL_AREA_ERROR
        ),
        "top_bbox_exact": bool(all_polys) and bbox_nm(all_polys) == EXPECTED_TOP_BBOX_NM,
        "klayout_bbox_within_1e-12_of_expected": all(
            abs(a - b) <= 1e-12 * max(1.0, abs(b))
            for a, b in zip(kl_bbox_um, EXPECTED_TOP_BBOX_UM)
        ),
        "klayout_areas_within_1e-12_of_expected": (
            rel_err(kl_area_l1_um2, EXPECTED_AREA_L1_UM2) <= GATE_MAX_REL_AREA_ERROR
            and rel_err(kl_area_l2_um2, EXPECTED_AREA_L2_UM2) <= GATE_MAX_REL_AREA_ERROR
        ),
        "drc_10um_rule_zero_violations_layer_1": (
            drc_pass_violations_l1 == EXPECTED_DRC_PASS_VIOLATIONS
        ),
        "drc_10um_rule_zero_violations_layer_2": (
            drc_pass_violations_l2 == EXPECTED_DRC_PASS_VIOLATIONS
        ),
        "drc_60um_rule_detects_layer_1": (
            drc_fail_violations_l1 == EXPECTED_DRC_FAIL_VIOLATIONS
        ),
        "drc_40um_rule_detects_layer_2": (
            drc_fail_violations_l2 == EXPECTED_DRC_FAIL_VIOLATIONS
        ),
    }


def assess_klayout_run(run: dict[str, Any]) -> KlayoutRunAssessment:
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
        for key in ("1/0", "2/0"):
            entry = layers_record[key]
            # Areas are recomputed from the recorded ring order, never
            # trusted from the record's own area fields: the sorted
            # vertex set cannot reproduce the shoelace area.
            ring = [tuple(point) for point in entry["ring_nm"]]
            layers[tuple(entry["layer"])] = [ring] if ring else []
        recomputed_l1 = sum(
            polygon_area_nm2(poly) for poly in layers.get(RECT_LAYER, [])
        ) / 1e6
        recomputed_l2 = sum(
            polygon_area_nm2(poly) for poly in layers.get(LIB_LAYER, [])
        ) / 1e6
        recomputed_total = recomputed_l1 + recomputed_l2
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
        kl_bbox = tuple(float(v) for v in run["klayout_report"]["bbox_um"])
        drc = run["drc"]
        gates = gate_results(
            header_version=int(run["header_version"]),
            db_unit_m=float(units["db_unit_m"]),
            cell_names=list(cells),
            top_sref_cells=top_sref_cells,
            referenced_cells_have_no_srefs=referenced_ok,
            element_counts=dict(run["element_counts"]),
            skipped_record_types=list(run["skipped_record_types"]),
            layers=layers,
            kl_bbox_um=(kl_bbox[0], kl_bbox[1], kl_bbox[2], kl_bbox[3]),
            kl_area_l1_um2=float(run["klayout_report"]["area_l1_um2"]),
            kl_area_l2_um2=float(run["klayout_report"]["area_l2_um2"]),
            drc_pass_violations_l1=int(drc["pass_violations_l1"]),
            drc_pass_violations_l2=int(drc["pass_violations_l2"]),
            drc_fail_violations_l1=int(drc["fail_violations_l1"]),
            drc_fail_violations_l2=int(drc["fail_violations_l2"]),
        )
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and all(gates.values())
            and all(consistency.values())
        )
        top_bbox_raw = [int(v) for v in run["top_bbox_nm"]]
        top_bbox_nm = (top_bbox_raw[0], top_bbox_raw[1], top_bbox_raw[2], top_bbox_raw[3])
        return KlayoutRunAssessment(
            record_schema=run["schema"],
            area_l1_um2=recomputed_l1,
            area_l2_um2=recomputed_l2,
            total_area_um2=recomputed_total,
            expected_total_area_um2=expected_total,
            rel_total_area_error=rel_err(recomputed_total, expected_total),
            rel_area_l1_error=rel_err(recomputed_l1, EXPECTED_AREA_L1_UM2),
            rel_area_l2_error=rel_err(recomputed_l2, EXPECTED_AREA_L2_UM2),
            rel_db_unit_error=rel_err(float(units["db_unit_m"]), EXPECTED_DB_UNIT_M),
            top_bbox_nm=top_bbox_nm,
            klayout_bbox_um=(kl_bbox[0], kl_bbox[1], kl_bbox[2], kl_bbox[3]),
            drc_pass_violations_l1=int(drc["pass_violations_l1"]),
            drc_pass_violations_l2=int(drc["pass_violations_l2"]),
            drc_fail_violations_l1=int(drc["fail_violations_l1"]),
            drc_fail_violations_l2=int(drc["fail_violations_l2"]),
            return_code=int(results["return_code"]),
            solver_success=bool(results["solver_success"]),
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"klayout run record is missing required fields: {exc}") from exc


def klayout_version() -> str | None:
    """Top-level ``klayout.__version__`` (light import: version only)."""

    try:
        module = importlib.import_module("klayout")
    except Exception:
        return None
    version = getattr(module, "__version__", None)
    return str(version) if isinstance(version, str) else None


def discover_klayout(explicit: str | None = None) -> str | None:
    """Return the installed ``klayout`` package directory, or None.

    Order: explicit path, ``TEXTLAYOUT_KLAYOUT``, then the importable
    ``klayout`` module. Discovery never installs, downloads, or
    executes any klayout workload beyond the version import.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(KLAYOUT_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        package = candidate / "klayout" if candidate.name != "klayout" else candidate
        if (package / "__init__.py").is_file():
            return str(package)
        if candidate.is_dir() and (candidate / "__init__.py").is_file():
            return str(candidate)
    try:
        spec = importlib.util.find_spec("klayout")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def klayout_available(explicit: str | None = None) -> bool:
    """True only when the pinned klayout 0.30.9 package is discoverable."""

    if discover_klayout(explicit) is None:
        return False
    return klayout_version() == KLAYOUT_VERSION


@dataclass(frozen=True, slots=True)
class KlayoutAdapter:
    """Fixed-probe klayout adapter satisfying ``SolverAdapter``."""

    name: str = "klayout"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_klayout(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return klayout_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed rectangle smoke-case input; no build is run here.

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
                solver="klayout",
                readiness_level=0,
                reason=f"klayout probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="klayout",
                readiness_level=0,
                reason=f"klayout probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / "klayout_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="klayout",
            readiness_level=2,
            reason="klayout rectangle probe input prepared; no build run.",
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
        """Build the probe component with klayout, write GDS, re-read it."""

        _ = (executable, timeout_seconds)
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="klayout",
                readiness_level=prepared.readiness_level,
                reason="Prepared klayout run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = KlayoutInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="klayout",
                readiness_level=prepared.readiness_level,
                reason=f"klayout probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="klayout",
                readiness_level=prepared.readiness_level,
                reason=(
                    "klayout 0.30.9 is not installed; returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        try:
            import klayout.db as kdb
        except ImportError as exc:
            return SimulationResult(
                status="skipped",
                solver="klayout",
                readiness_level=prepared.readiness_level,
                reason=(
                    "klayout is not importable "
                    f"({type(exc).__name__}: {exc}); returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            # A fresh Layout per run: cell names live inside one
            # layout, so building in a shared layout would make a
            # second execute in the same process fail on duplicate
            # cell names. Each run therefore gets its own layout,
            # which also keeps the probe cells out of any ambient
            # layout. ``layout.dbu`` is 0.001 um (1 nm) per database
            # unit, so every coordinate below is an integer nm count.
            layout = kdb.Layout()
            layout.dbu = 0.001
            top = layout.create_cell(inputs.component_name)
            top.shapes(layout.layer(*inputs.rect_layer)).insert(
                kdb.Box(
                    0,
                    0,
                    int(inputs.rect_width_um * DB_NM_PER_UM),
                    int(inputs.rect_height_um * DB_NM_PER_UM),
                )
            )
            rect = layout.create_cell(inputs.rect_cell_name)
            rect.shapes(layout.layer(*inputs.lib_layer)).insert(
                kdb.Box(
                    0,
                    0,
                    int(inputs.lib_width_um * DB_NM_PER_UM),
                    int(inputs.lib_height_um * DB_NM_PER_UM),
                )
            )
            # Trans(rot, mirrx, x, y) takes the offset in database
            # units (nm), unlike kfactory's DCplxTrans, which takes
            # it in um. This overload form is also the one the
            # klayout stubs type: there is no Trans(Point) overload,
            # and CellInstArray takes the Cell itself, not its index.
            top.insert(
                kdb.CellInstArray(
                    rect,
                    kdb.Trans(
                        0,
                        False,
                        int(inputs.lib_offset_um[0] * DB_NM_PER_UM),
                        int(inputs.lib_offset_um[1] * DB_NM_PER_UM),
                    ),
                )
            )
            # KLayout's own report: integer-dbu bboxes, converted to
            # um by the 0.001 um/dbu factor. KLayout reports no
            # per-layer area; both probe shapes are boxes, so the
            # KLayout-reported area is the bbox area (width x height)
            # of the KLayout-reported per-layer bbox, which resolves
            # instances.
            box = top.bbox()
            kl_bbox_um = (
                box.left * layout.dbu,
                box.bottom * layout.dbu,
                box.right * layout.dbu,
                box.top * layout.dbu,
            )
            db1 = top.bbox(layout.layer(*inputs.rect_layer))
            kl_area_l1 = float(
                (db1.right - db1.left) * (db1.top - db1.bottom)
            ) * layout.dbu * layout.dbu
            db2 = top.bbox(layout.layer(*inputs.lib_layer))
            kl_area_l2 = float(
                (db2.right - db2.left) * (db2.top - db2.bottom)
            ) * layout.dbu * layout.dbu
            layout_dbu_um = float(layout.dbu)
            gds_path = out / inputs.gds_file
            layout.write(str(gds_path))
            require_artifact(gds_path, "klayout GDS output")
            # DRC width rules through KLayout's own Region engine:
            # the passing rule must find nothing, and each
            # deliberately failing rule must find exactly one
            # violation edge pair, so the checker is proven to
            # detect, not just to pass.
            region_l1 = kdb.Region(top.begin_shapes_rec(layout.layer(*inputs.rect_layer)))
            region_l2 = kdb.Region(top.begin_shapes_rec(layout.layer(*inputs.lib_layer)))
            drc_pass_l1 = region_l1.width_check(
                int(inputs.drc_pass_min_width_um * DB_NM_PER_UM)
            ).count()
            drc_pass_l2 = region_l2.width_check(
                int(inputs.drc_pass_min_width_um * DB_NM_PER_UM)
            ).count()
            drc_fail_l1 = region_l1.width_check(
                int(inputs.drc_fail_min_width_l1_um * DB_NM_PER_UM)
            ).count()
            drc_fail_l2 = region_l2.width_check(
                int(inputs.drc_fail_min_width_l2_um * DB_NM_PER_UM)
            ).count()
            gds_bytes = gds_path.read_bytes()
            library = parse_gds(gds_bytes)
            layers = flatten_cell(library, inputs.component_name)
            records = layer_records(layers, kl_area_l1, kl_area_l2)
            top_cell = library.cell(inputs.component_name)
            top_sref_cells = [ref.cell for ref in top_cell.srefs]
            referenced_ok = all(
                len(library.cell(name).srefs) == 0 for name in top_sref_cells
            )
            gates = gate_results(
                header_version=library.header_version,
                db_unit_m=library.db_unit_m,
                cell_names=list(library.cell_order),
                top_sref_cells=top_sref_cells,
                referenced_cells_have_no_srefs=referenced_ok,
                element_counts=dict(library.element_counts),
                skipped_record_types=list(library.skipped_record_types),
                layers=layers,
                kl_bbox_um=kl_bbox_um,
                kl_area_l1_um2=kl_area_l1,
                kl_area_l2_um2=kl_area_l2,
                drc_pass_violations_l1=drc_pass_l1,
                drc_pass_violations_l2=drc_pass_l2,
                drc_fail_violations_l1=drc_fail_l1,
                drc_fail_violations_l2=drc_fail_l2,
            )
            all_polys = [poly for polys in layers.values() for poly in polys]
            top_bbox = bbox_nm(all_polys)
            l1_area_um2 = float(records["1/0"]["area_um2"])
            l2_area_um2 = float(records["2/0"]["area_um2"])
            total_area_um2 = l1_area_um2 + l2_area_um2
            rel_total = rel_err(total_area_um2, EXPECTED_TOTAL_AREA_UM2)
            gds_sha = hashlib.sha256(gds_bytes).hexdigest()
            record: dict[str, Any] = {
                "schema": "textlayout.klayout-rectangle-run.v1",
                "engine": (
                    "klayout 0.30.9 KlayoutProbe: explicit 100x50 um "
                    "box on (1,0) + KlayoutRect cell 60x30 um box on "
                    "(2,0) instantiated at (200,100) um; "
                    "Layout.write('KlayoutProbe.gds'); "
                    "Region.width_check: 10 um rule on both layers, "
                    "60 um rule on (1,0), 40 um rule on (2,0)"
                ),
                "producer": (
                    "textlayout.solvers.klayout_adapter."
                    "KlayoutAdapter.execute"
                ),
                "klayout_version": KLAYOUT_VERSION,
                "wheel_sha256": KLAYOUT_WHEEL_SHA256,
                "git_pin": KLAYOUT_PIN,
                "component_name": inputs.component_name,
                "gds_file": inputs.gds_file,
                "gds_sha256": gds_sha,
                "gds_bytes": len(gds_bytes),
                "geometry_sha256": geometry_sha(layers),
                "units": {
                    "user_unit_m": library.user_unit_m,
                    "db_unit_m": library.db_unit_m,
                    "expected_db_unit_m": EXPECTED_DB_UNIT_M,
                    "rel_db_unit_error": rel_err(library.db_unit_m, EXPECTED_DB_UNIT_M),
                },
                "header_version": library.header_version,
                "libname": library.libname,
                "cells": {
                    name: {
                        "boundaries": len(library.cell(name).boundaries),
                        "srefs": [
                            {
                                "cell": ref.cell,
                                "xy_nm": list(ref.xy),
                                "angle_deg": ref.angle_deg,
                                "mirror": ref.mirror,
                                "mag": ref.mag,
                            }
                            for ref in library.cell(name).srefs
                        ],
                    }
                    for name in library.cell_order
                },
                "cell_order": list(library.cell_order),
                "element_counts": dict(library.element_counts),
                "skipped_record_types": list(library.skipped_record_types),
                "layers": records,
                "top_bbox_nm": list(top_bbox),
                "expected_top_bbox_nm": list(EXPECTED_TOP_BBOX_NM),
                "klayout_report": {
                    "bbox_um": list(kl_bbox_um),
                    "expected_top_bbox_um": list(EXPECTED_TOP_BBOX_UM),
                    "area_l1_um2": kl_area_l1,
                    "area_l2_um2": kl_area_l2,
                    "total_area_um2": kl_area_l1 + kl_area_l2,
                    "dbu_um": layout_dbu_um,
                    "expected_dbu_um": 0.001,
                },
                "drc": {
                    "engine": "klayout.db.Region.width_check",
                    "pass_min_width_um": inputs.drc_pass_min_width_um,
                    "fail_min_width_l1_um": inputs.drc_fail_min_width_l1_um,
                    "fail_min_width_l2_um": inputs.drc_fail_min_width_l2_um,
                    "pass_violations_l1": drc_pass_l1,
                    "pass_violations_l2": drc_pass_l2,
                    "fail_violations_l1": drc_fail_l1,
                    "fail_violations_l2": drc_fail_l2,
                    "expected_pass_violations": EXPECTED_DRC_PASS_VIOLATIONS,
                    "expected_fail_violations": EXPECTED_DRC_FAIL_VIOLATIONS,
                },
                "independent": {
                    "total_area_um2": total_area_um2,
                    "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
                    "rel_total_area_error": rel_total,
                },
                "results": {
                    "area_l1_um2": l1_area_um2,
                    "area_l2_um2": l2_area_um2,
                    "total_area_um2": total_area_um2,
                    "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
                    "rel_total_area_error": rel_total,
                    "rel_area_l1_error": float(records["1/0"]["rel_area_error_vs_expected"]),
                    "rel_area_l2_error": float(records["2/0"]["rel_area_error_vs_expected"]),
                    "klayout_bbox_um": list(kl_bbox_um),
                    "return_code": 0,
                    "solver_success": True,
                    "runtime_seconds": time.perf_counter() - started,
                },
                "gates": {
                    "max_rel_area_error": GATE_MAX_REL_AREA_ERROR,
                    "max_rel_db_unit_error": GATE_MAX_REL_DB_UNIT_ERROR,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    inputs.gds_file: gds_sha,
                    "klayout_smoke_input.json": hashlib.sha256(
                        Path(artifacts["input"]).read_bytes()
                    ).hexdigest(),
                },
                "output_file_hashes": {
                    inputs.gds_file: gds_sha,
                },
            }
            run_path = out / "klayout_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "klayout run record")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="klayout",
                readiness_level=prepared.readiness_level,
                reason=f"klayout rectangle probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "area_l1_um2": l1_area_um2,
            "area_l2_um2": l2_area_um2,
            "total_area_um2": total_area_um2,
            "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
            "rel_total_area_error": rel_total,
            "rel_area_l1_error": float(records["1/0"]["rel_area_error_vs_expected"]),
            "rel_area_l2_error": float(records["2/0"]["rel_area_error_vs_expected"]),
            "rel_db_unit_error": rel_err(library.db_unit_m, EXPECTED_DB_UNIT_M),
            "top_bbox_nm": list(top_bbox),
            "klayout_bbox_um": list(kl_bbox_um),
            "drc_pass_violations_l1": drc_pass_l1,
            "drc_pass_violations_l2": drc_pass_l2,
            "drc_fail_violations_l1": drc_fail_l1,
            "drc_fail_violations_l2": drc_fail_l2,
            "all_gates_pass": all_pass,
            "klayout_version": KLAYOUT_VERSION,
            "wheel_sha256": KLAYOUT_WHEEL_SHA256,
            "git_pin": KLAYOUT_PIN,
        }
        artifacts.update(
            {
                "run": str(out / "klayout_run.json"),
                "gds": str(out / inputs.gds_file),
            }
        )
        return SimulationResult(
            status="executed",
            solver="klayout",
            readiness_level=4 if all_pass else 3,
            reason=(
                "klayout 0.30.9 rectangle probe executed; independently "
                "re-read areas and bounding boxes agree with the "
                "predeclared geometry within the gates, and the DRC "
                "width checks pass at 10 um and detect at 60/40 um."
                if all_pass
                else "klayout 0.30.9 rectangle probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                total_area_um2,
                EXPECTED_TOTAL_AREA_UM2,
                GATE_MAX_REL_AREA_ERROR * 100.0,
                "total polygon area vs predeclared 6800.0 um^2",
            ),
            warnings=(
                "Fixed rectangle probe only; not a routing, netlist, port, "
                "cross-section, LVS, GUI, or full-toolkit claim.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"klayout {KLAYOUT_VERSION}",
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

    def parse(self, output: Path) -> KlayoutRunAssessment:
        """Read a ``klayout_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "klayout_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"klayout run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("klayout run record is not a JSON object")
        return assess_klayout_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "klayout"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the klayout 0.30.9 rectangle probe
        (explicit 100 x 50 um box on (1, 0) plus the KlayoutRect
        cell 60 x 30 um box on (2, 0) instantiated at (200, 100) um)
        writes a GDS whose independently re-read vertex sets, bounding
        boxes, and shoelace areas agree with the predeclared geometry
        and with klayout's own reported bbox/areas within the stated
        gates, and whose DRC width checks report 0 violations at the
        10 um rule and exactly 1 violation each at the deliberately
        failing 60 um (layer (1, 0)) and 40 um (layer (2, 0)) rules.
        No routing, netlist, port, cross-section, LVS, GUI, or
        full-toolkit claim is implied.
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
            "schema": "textlayout.klayout-adapter-evidence.v1",
            "solver": "klayout",
            "required_klayout_version": KLAYOUT_VERSION,
            "klayout_version": KLAYOUT_VERSION,
            "wheel_sha256": KLAYOUT_WHEEL_SHA256,
            "source_pin": KLAYOUT_PIN,
            "quantity": "rectangle-probe total polygon area vs the "
            "predeclared 6800.0 um^2, with per-layer vertex sets, bounding "
            "boxes, and shoelace areas independently re-read from the GDS, "
            "plus DRC width-check violation counts (0 at the 10 um rule, "
            "1 each at the failing 60 um / 40 um rules)",
            "gates": {
                "max_rel_area_error": GATE_MAX_REL_AREA_ERROR,
                "max_rel_db_unit_error": GATE_MAX_REL_DB_UNIT_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.klayout_adapter.KlayoutAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "COMPONENT_NAME",
    "DB_NM_PER_UM",
    "EXPECTED_AREA_L1_NM2",
    "EXPECTED_AREA_L1_UM2",
    "EXPECTED_AREA_L2_NM2",
    "EXPECTED_AREA_L2_UM2",
    "EXPECTED_BBOX_L1_NM",
    "EXPECTED_BBOX_L2_NM",
    "EXPECTED_DB_UNIT_M",
    "EXPECTED_L1_NM",
    "EXPECTED_L2_NM",
    "EXPECTED_TOP_BBOX_NM",
    "EXPECTED_TOP_BBOX_UM",
    "EXPECTED_TOTAL_AREA_UM2",
    "DRC_FAIL_MIN_WIDTH_L1_UM",
    "DRC_FAIL_MIN_WIDTH_L2_UM",
    "DRC_PASS_MIN_WIDTH_UM",
    "EXPECTED_DRC_FAIL_VIOLATIONS",
    "EXPECTED_DRC_PASS_VIOLATIONS",
    "GATE_MAX_REL_AREA_ERROR",
    "GATE_MAX_REL_DB_UNIT_ERROR",
    "KLAYOUT_CACHE_DIRNAME",
    "KLAYOUT_ENV_VAR",
    "KLAYOUT_LICENSE",
    "KLAYOUT_PIN",
    "KLAYOUT_SDIST_SHA256",
    "KLAYOUT_SOURCE",
    "KLAYOUT_VERSION",
    "KLAYOUT_WHEEL_SHA256",
    "RECT_CELL_NAME",
    "GDS_FILE",
    "GDS_HEADER_VERSION",
    "LIB_LAYER",
    "LIB_OFFSET_UM",
    "RECT_LAYER",
    "GdsBoundary",
    "GdsCell",
    "GdsLibrary",
    "GdsSRef",
    "KlayoutAdapter",
    "KlayoutInput",
    "KlayoutRunAssessment",
    "assess_klayout_run",
    "bbox_nm",
    "default_input",
    "discover_klayout",
    "flatten_cell",
    "gate_results",
    "gds_real",
    "klayout_available",
    "klayout_version",
    "geometry_sha",
    "layer_records",
    "parse_gds",
    "polygon_area_nm2",
    "rel_err",
]
