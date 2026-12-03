"""Typed XicTools (Xic) adapter: batch-mode layout-geometry probe.

Xic (``github.com/wrcad/xictools``, Whiteley Research Inc.) is the
graphical layout editor of the XicTools suite -- a hierarchical mask
layout editor with batch-mode design-rule checking, arbitrary-angle
polygon support, and GDSII/CIF/OASIS/CGX import and export. This
adapter drives the pinned source-built ``xic`` 4.3.15 binary in batch
mode (``xic -B<script>``: run a native script without graphics and
exit); it never links Xic code and never vendors it -- the adapter
only writes a native Xic script, invokes the user-installed external
binary as a subprocess, and parses the GDSII file it writes back
with stdlib only.

Scope boundary with checklist #043 (WRspice): #043 covered WRspice,
the SPICE simulator of the same upstream repository, built from the
same pinned tag with WRspice-only ``SUBDIRS`` (``xt_base adms KLU vl
wrspice`` -- Xic and mozy were not built at all) and a single-JJ RSJ
transient probe. This item covers the other headline program of the
suite, the Xic layout editor itself, built with ``SUBDIRS`` set to
``xt_base mrouter xic`` and no graphics toolkit (server/batch-mode
only; the GUI toolkits are excluded and mozy is not built). WRspice
is not executed anywhere in this adapter, and no #043 result is
re-reported as a #044 result.

The bounded scope is the one deterministic batch run that can be
executed on this machine and checked against predeclared truth with
an independent re-read: a native script creates one cell
(``XicProbe``), draws two rectangles and one triangle on the current
layer with known micron coordinates, and saves the cell as GDSII.
The predeclared truth is first-principles plane geometry, not a
fitted number:

* Box A: ``(0, 0)-(10, 5)`` um, area exactly ``50 um^2``.
* Box B: ``(20, 0)-(23, 7)`` um, area exactly ``21 um^2``.
* Triangle: ``(40, 0), (46, 0), (43, 4)`` um (closed), area
  exactly ``0.5 * 6 * 4 = 12 um^2``.
* Total probe area exactly ``83 um^2``; exactly 3 boundary
  elements, all on one GDS layer/datatype (the current layer),
  in one structure named ``XicProbe``.

The GDSII file is re-read with a strict stdlib parser (big-endian
records, GDS 8-byte reals for UNITS, 4-byte integers for XY). The
vertex comparison is done on the raw database-unit integers
(``round(expected_um / units_per_db_unit)``), so it rejects any
deviation of one database unit (1 nm at the default 0.001 um unit);
areas are shoelace sums with :func:`math.fsum` and are gated at
1e-9 relative, ~1e6 above float noise and far below any real
geometry error. No DRC, extraction, schematic, PCell, server-mode,
GUI, or full-toolkit claim is covered.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from textlayout.evidence.contract import (
    EvidenceError,
    EvidenceStatus,
    QuantityEvidence,
)
from textlayout.integrations.inventory import tool_cache_roots
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact, run_subprocess

XICTOOLS_SOURCE = "https://github.com/wrcad/xictools"
#: Pinned release: XicTools tag ``xt-4.3.24`` (Xic 4.3.15),
#: commit ``8591744a22359b14d7b7bcb015aa625f4fef43bc`` (2026-11-09),
#: built from the codeload tarball for that commit. The master tip
#: at review time (``c1244c23a99118843db48cee9860218befe98753``,
#: 2026-11-22) is newer but untagged, so the release tag is pinned.
#: The tag object itself is ``73a8f594e7895aff6772c957c7bc84ba3dca327b``
#: and names both ``@RELEASE wrspice-4.3.24@`` and
#: ``@RELEASE xic-4.3.15@``.
XIC_VERSION = "4.3.15"
XIC_TAG = "xt-4.3.24"
XIC_PIN = "8591744a22359b14d7b7bcb015aa625f4fef43bc"
XIC_TARBALL_SHA256 = (
    "b71cf8d9dbf1b2f206cbf1a8114519cf66f3365e093331ea7410909a028c669c"
)
XIC_TARBALL_BYTES = 112205607
XIC_LICENSE = "Apache-2.0"
XIC_ENV_VAR = "TEXTLAYOUT_XIC"
XIC_CACHE_DIRNAME = "textlayout-xictools"

#: Fixed smoke case: the XicProbe batch geometry probe.
COMPONENT_NAME = "XicProbe"
SCRIPT_FILE = "XicProbe.scr"
OUTPUT_GDS_FILE = "XicProbe.gds"
RUN_RECORD_FILE = "xictools_run.json"
INPUT_FILE = "xictools_smoke_input.json"
#: Box A (0, 0)-(10, 5) um; Box B (20, 0)-(23, 7) um; triangle
#: (40, 0), (46, 0), (43, 4) um. All coordinates are microns in
#: Xic physical mode.
BOX_A_UM = (0.0, 0.0, 10.0, 5.0)
BOX_B_UM = (20.0, 0.0, 23.0, 7.0)
TRIANGLE_UM = ((40.0, 0.0), (46.0, 0.0), (43.0, 4.0))
EXPECTED_BOX_A_AREA_UM2 = 50.0
EXPECTED_BOX_B_AREA_UM2 = 21.0
EXPECTED_TRIANGLE_AREA_UM2 = 12.0
EXPECTED_TOTAL_AREA_UM2 = 83.0
EXPECTED_BOUNDARY_COUNT = 3
#: Gates: 1e-9 relative on every area comparison. Observed errors
#: are at float noise (~1e-15); the gates sit ~1e6 above observation
#: while still rejecting a one-database-unit (1 nm) vertex error.
GATE_MAX_REL_ERROR = 1e-9
GATE_TOLERANCE_PCT = GATE_MAX_REL_ERROR * 100.0

SCRIPT_TEXT = """// XicProbe: batch-mode layout-geometry probe for Text-to-Layout #044.
// Draws two rectangles and one triangle on the current layer with
// known micron coordinates, renames the batch-mode default cell
// ("noname") to "XicProbe", and saves the cell as GDSII.
// Predeclared truth: Box A (0,0)-(10,5) area 50 um^2; Box B
// (20,0)-(23,7) area 21 um^2; triangle (40,0),(46,0),(43,4) area
// 12 um^2; total 83 um^2; 3 boundaries, one cell "XicProbe".
// NOTE: CreateCell(name) is NOT used: it creates a cell from the
// selection queue and does not make it current, so geometry drawn
// after it would still land in "noname" and Save() would export
// "noname". RenameCell("noname", "XicProbe") renames the cell the
// geometry was drawn into (verified: CurCellName() goes from
// "noname" to "XicProbe", RenameCell returns 1). The Save() cellname
// argument is ignored by the script Save() ("Unexpected argument
// ignored"), so it is not used either.
Box(0, 0, 10, 5)
Box(20, 0, 23, 7)
tri[8] = 0
tri[0] = 40
tri[1] = 0
tri[2] = 46
tri[3] = 0
tri[4] = 43
tri[5] = 4
tri[6] = 40
tri[7] = 0
Polygon(4, tri)
Commit()
Print("XicProbe cell before: ", CurCellName())
Print("XicProbe rename: ", RenameCell("noname", "XicProbe"))
Print("XicProbe cell after: ", CurCellName())
Print("XicProbe version: ", VersionString())
Print("XicProbe layer: ", GetCurLayer())
Save("gds XicProbe.gds")
"""


def rel_err(value: float, exact: float) -> float:
    """Relative error of ``value`` against a nonzero ``exact`` value."""

    return abs(value - exact) / abs(exact)


def _fmt(value: float) -> str:
    """Shortest stable rendering used in failure messages."""

    return f"{value:.6g}"


class XictoolsInput(BaseModel):
    """Explicit inputs for the fixed XicProbe batch smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    xic_version: str = Field(default=XIC_VERSION, pattern=r"^4\.3\.15$")
    xic_pin: str = Field(default=XIC_PIN, min_length=40, max_length=40)
    tarball_sha256: str = Field(
        default=XIC_TARBALL_SHA256, min_length=64, max_length=64
    )
    component_name: str = Field(default=COMPONENT_NAME)
    script: str = Field(default=SCRIPT_TEXT, min_length=1)
    box_a_um: tuple[float, float, float, float] = Field(default=BOX_A_UM)
    box_b_um: tuple[float, float, float, float] = Field(default=BOX_B_UM)
    triangle_um: tuple[
        tuple[float, float], tuple[float, float], tuple[float, float]
    ] = Field(default=TRIANGLE_UM)
    expected_box_a_area_um2: float = Field(default=EXPECTED_BOX_A_AREA_UM2, gt=0)
    expected_box_b_area_um2: float = Field(default=EXPECTED_BOX_B_AREA_UM2, gt=0)
    expected_triangle_area_um2: float = Field(
        default=EXPECTED_TRIANGLE_AREA_UM2, gt=0
    )
    expected_total_area_um2: float = Field(default=EXPECTED_TOTAL_AREA_UM2, gt=0)
    expected_boundary_count: int = Field(default=EXPECTED_BOUNDARY_COUNT, gt=0)


class XictoolsRunAssessment(BaseModel):
    """Strict reading of a ``xictools_run.json`` produced by this adapter."""

    # ``populate_by_name`` lets the constructor take the field name even
    # though input JSON uses the ``schema`` alias (see ``record_schema``).
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    # ``schema`` is taken on BaseModel itself, so the run-record schema string
    # lives under ``record_schema`` and is read from the JSON ``schema`` key.
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.xictools-probe-run\.v1$"
    )
    xic_version: str = Field(pattern=r"^4\.3\.15$")
    xic_pin: str = Field(min_length=40, max_length=40)
    cell_name: str = Field(min_length=1)
    boundary_count: int = Field(ge=0)
    gds_layer: int = Field(ge=0)
    gds_datatype: int = Field(ge=0)
    box_a_area_um2: float = Field(ge=0)
    box_b_area_um2: float = Field(ge=0)
    triangle_area_um2: float = Field(ge=0)
    total_area_um2: float = Field(ge=0)
    expected_box_a_area_um2: float = Field(gt=0)
    expected_box_b_area_um2: float = Field(gt=0)
    expected_triangle_area_um2: float = Field(gt=0)
    expected_total_area_um2: float = Field(gt=0)
    rel_box_a_area_error: float = Field(ge=0)
    rel_box_b_area_error: float = Field(ge=0)
    rel_triangle_area_error: float = Field(ge=0)
    rel_total_area_error: float = Field(ge=0)
    gds_sha256: str = Field(min_length=64, max_length=64)
    gds_bytes: int = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> XictoolsInput:
    """The one predeclared smoke case, from the module-level truth."""

    return XictoolsInput()


# --- GDSII parsing (stdlib only) -------------------------------------------

#: GDSII record types this parser recognises (0-59 per the spec).
_GDS_RECORD_TYPES = frozenset(range(60))
_GDS_HEADER = 0
_GDS_BGNLIB = 1
_GDS_LIBNAME = 2
_GDS_UNITS = 3
_GDS_ENDLIB = 4
_GDS_BGNSTR = 5
_GDS_STRNAME = 6
_GDS_ENDSTR = 7
_GDS_BOUNDARY = 8
_GDS_PATH = 9
_GDS_SREF = 10
_GDS_AREF = 11
_GDS_TEXT = 12
_GDS_LAYER = 13
_GDS_DATATYPE = 14
_GDS_XY = 16
_GDS_ENDEL = 17
_GDS_ELEMENT_TYPES = frozenset(
    {_GDS_BOUNDARY, _GDS_PATH, _GDS_SREF, _GDS_AREF, _GDS_TEXT, 21, 45}
)


def _gds_real8(raw: bytes) -> float:
    """Decode one GDSII 8-byte real (base-16 exponent, excess 64).

    Layout: bit 63 is the sign, bits 62-56 are the 7-bit exponent
    (base 16, excess 64), bits 55-0 are the fraction. The value is
    ``(-1)**sign * (fraction / 2**56) * 16**(exponent - 64)``.
    """

    if len(raw) != 8:
        raise ValueError(f"GDS real8 must be 8 bytes, got {len(raw)}")
    first = raw[0]
    sign = -1.0 if first & 0x80 else 1.0
    exponent = (first & 0x7F) - 64
    fraction = int.from_bytes(b"\x00" + raw[1:], "big")
    if fraction == 0:
        return 0.0
    return sign * (fraction / float(1 << 56)) * (16.0**exponent)


@dataclass(frozen=True, slots=True)
class XicGdsBoundary:
    """One GDSII BOUNDARY element, in raw database-unit integers."""

    layer: int
    datatype: int
    xy_ints: tuple[tuple[int, int], ...]

    @property
    def vertex_set(self) -> frozenset[tuple[int, int]]:
        """Distinct vertices, dropping a closing duplicate point."""

        points = list(self.xy_ints)
        if len(points) > 1 and points[0] == points[-1]:
            points = points[:-1]
        return frozenset(points)


@dataclass(frozen=True, slots=True)
class XicGdsStructure:
    """One GDSII structure (cell) with its elements."""

    name: str
    boundaries: tuple[XicGdsBoundary, ...]
    other_element_count: int


@dataclass(frozen=True, slots=True)
class XicGds:
    """A parsed GDSII file: units plus every structure's boundaries."""

    units_per_db_unit_um: float
    db_units_per_meter: float
    gds_version: int
    structures: tuple[XicGdsStructure, ...]

    @property
    def boundary_count(self) -> int:
        return sum(len(s.boundaries) for s in self.structures)

    @property
    def other_element_count(self) -> int:
        return sum(s.other_element_count for s in self.structures)


def parse_gds(data: bytes) -> XicGds:
    """Parse a GDSII file with stdlib only.

    Strict: the record stream must start with HEADER, every record
    length must be sane (even, >= 4, inside the file), every record
    type must be known, UNITS must appear exactly once before the
    first structure, every BOUNDARY must carry exactly one LAYER,
    one DATATYPE and one XY (an even number of 4-byte integers, at
    least 8 values / 4 points), and the stream must end at ENDLIB
    (trailing zero padding after ENDLIB is allowed: Xic pads the file
    to a 2048-byte block with zero bytes, observed with real records
    ending at offset 306 of a 2048-byte file). Raises ``ValueError``
    on any violation. Non-boundary elements are counted, not parsed
    in detail.
    """

    if len(data) < 4:
        raise ValueError("GDS file is too short for a record header")
    records: list[tuple[int, int, bytes]] = []
    pos = 0
    while pos < len(data):
        if pos + 4 > len(data):
            raise ValueError(f"GDS file ends mid-record-header at offset {pos}")
        (length,) = struct.unpack_from(">H", data, pos)
        rectype = data[pos + 2]
        datatype = data[pos + 3]
        if length < 4 or length % 2 != 0:
            raise ValueError(
                f"GDS record at offset {pos} has invalid length {length}"
            )
        if pos + length > len(data):
            raise ValueError(
                f"GDS record at offset {pos} overruns the file "
                f"(length {length}, {len(data) - pos} bytes left)"
            )
        if rectype not in _GDS_RECORD_TYPES:
            raise ValueError(f"GDS record at offset {pos} has unknown type {rectype}")
        records.append((rectype, datatype, data[pos + 4 : pos + length]))
        pos += length
        if rectype == _GDS_ENDLIB:
            if data[pos:].strip(b"\x00"):
                raise ValueError(
                    "GDS file has non-zero bytes after the ENDLIB record"
                )
            break
    if not records or records[0][0] != _GDS_HEADER:
        raise ValueError("GDS file does not start with a HEADER record")
    if records[-1][0] != _GDS_ENDLIB:
        raise ValueError("GDS file does not end with an ENDLIB record")

    gds_version: int | None = None
    units: tuple[float, float] | None = None
    structures: list[XicGdsStructure] = []
    current_name: str | None = None
    current_boundaries: list[XicGdsBoundary] = []
    current_other = 0
    in_structure = False
    in_element = False
    element_kind: int | None = None
    element_layer: int | None = None
    element_datatype: int | None = None
    element_xy: tuple[tuple[int, int], ...] | None = None

    def _finish_element() -> None:
        nonlocal current_other, element_kind, element_layer
        nonlocal element_datatype, element_xy
        if element_kind is None:
            return
        if element_kind == _GDS_BOUNDARY:
            if element_layer is None or element_datatype is None or element_xy is None:
                raise ValueError("GDS BOUNDARY is missing LAYER, DATATYPE, or XY")
            current_boundaries.append(
                XicGdsBoundary(element_layer, element_datatype, element_xy)
            )
        else:
            current_other += 1
        element_kind = None
        element_layer = None
        element_datatype = None
        element_xy = None

    def _finish_structure() -> None:
        nonlocal current_name, current_boundaries, current_other, in_structure
        if current_name is None:
            raise ValueError("GDS structure has no STRNAME")
        structures.append(
            XicGdsStructure(
                current_name, tuple(current_boundaries), current_other
            )
        )
        current_name = None
        current_boundaries = []
        current_other = 0
        in_structure = False

    for rectype, datatype, payload in records:
        if rectype == _GDS_HEADER:
            if datatype != 2 or len(payload) != 2:
                raise ValueError("GDS HEADER must carry one 2-byte integer")
            (gds_version,) = struct.unpack(">h", payload)
        elif rectype == _GDS_UNITS:
            if units is not None:
                raise ValueError("GDS file has more than one UNITS record")
            if in_structure:
                raise ValueError("GDS UNITS record appears inside a structure")
            if datatype != 5 or len(payload) != 16:
                raise ValueError("GDS UNITS must carry two 8-byte reals")
            units = (_gds_real8(payload[:8]), _gds_real8(payload[8:]))
            if not (math.isfinite(units[0]) and math.isfinite(units[1])):
                raise ValueError("GDS UNITS values are not finite")
            if units[0] <= 0 or units[1] <= 0:
                raise ValueError(f"GDS UNITS values are not positive: {units!r}")
        elif rectype == _GDS_BGNSTR:
            if in_structure:
                raise ValueError("GDS BGNSTR appears inside a structure")
            if units is None:
                raise ValueError("GDS structure appears before UNITS")
            in_structure = True
        elif rectype == _GDS_STRNAME:
            if not in_structure or current_name is not None:
                raise ValueError("GDS STRNAME appears outside a structure or twice")
            if datatype != 6:
                raise ValueError("GDS STRNAME must be ASCII")
            current_name = payload.split(b"\x00", 1)[0].decode("ascii")
            if not current_name:
                raise ValueError("GDS STRNAME is empty")
        elif rectype == _GDS_ENDSTR:
            if not in_structure:
                raise ValueError("GDS ENDSTR appears outside a structure")
            if in_element:
                raise ValueError("GDS ENDSTR appears inside an element")
            _finish_structure()
        elif rectype in _GDS_ELEMENT_TYPES:
            if not in_structure:
                raise ValueError(f"GDS element type {rectype} appears outside a structure")
            if in_element:
                raise ValueError("GDS element starts inside another element")
            in_element = True
            element_kind = rectype
        elif rectype == _GDS_LAYER:
            if not in_element or datatype != 2 or len(payload) != 2:
                raise ValueError("GDS LAYER must be one 2-byte integer inside an element")
            if element_layer is not None:
                raise ValueError("GDS element has more than one LAYER")
            (element_layer,) = struct.unpack(">h", payload)
        elif rectype == _GDS_DATATYPE:
            if not in_element or datatype != 2 or len(payload) != 2:
                raise ValueError("GDS DATATYPE must be one 2-byte integer inside an element")
            if element_datatype is not None:
                raise ValueError("GDS element has more than one DATATYPE")
            (element_datatype,) = struct.unpack(">h", payload)
        elif rectype == _GDS_XY:
            if not in_element or datatype != 3 or len(payload) < 16 or len(payload) % 8 != 0:
                raise ValueError(
                    "GDS XY must be 4-byte integer pairs inside an element "
                    "(at least 4 points)"
                )
            if element_xy is not None:
                raise ValueError("GDS element has more than one XY")
            values = struct.unpack(f">{len(payload) // 4}i", payload)
            element_xy = tuple(
                (values[i], values[i + 1]) for i in range(0, len(values), 2)
            )
        elif rectype == _GDS_ENDEL:
            if not in_element:
                raise ValueError("GDS ENDEL appears outside an element")
            _finish_element()
            in_element = False
        elif rectype == _GDS_ENDLIB:
            if in_structure or in_element:
                raise ValueError("GDS ENDLIB appears inside a structure or element")
    if in_structure or in_element:
        raise ValueError("GDS file ends inside a structure or element")
    if gds_version is None:
        raise ValueError("GDS file has no HEADER version")
    if units is None:
        raise ValueError("GDS file has no UNITS record")
    if not structures:
        raise ValueError("GDS file has no structures")
    return XicGds(
        units_per_db_unit_um=units[0],
        # Xic writes the UNITS second value as metres per DATABASE
        # unit (1e-9 m, i.e. 1 nm per db unit), not the standard
        # metres per user unit: fio_gds_write.cc writes
        # (uunit=1.0/CDphysResolution, munit=1e-6/CDphysResolution)
        # with CDphysResolution=1000 db/um, and fio_gds_read.cc
        # expects in_munit == 1e-9. So db units per metre is the
        # reciprocal, 1e9, not the raw 1e-9.
        db_units_per_meter=1.0 / units[1],
        gds_version=gds_version,
        structures=tuple(structures),
    )


def _polygon_area_um2(
    xy_ints: tuple[tuple[int, int], ...], units_per_db_unit_um: float
) -> float:
    """Shoelace area in um^2 for one closed boundary (``math.fsum``)."""

    points = list(xy_ints)
    if len(points) > 1 and points[0] == points[-1]:
        points = points[:-1]
    if len(points) < 3:
        raise ValueError("GDS boundary has fewer than 3 distinct vertices")
    coords = [
        (x * units_per_db_unit_um, y * units_per_db_unit_um) for x, y in points
    ]
    terms = [
        coords[i][0] * coords[(i + 1) % len(coords)][1]
        - coords[(i + 1) % len(coords)][0] * coords[i][1]
        for i in range(len(coords))
    ]
    return abs(math.fsum(terms)) / 2.0


def _expected_int_vertices(
    vertices_um: tuple[tuple[float, float], ...], units_per_db_unit_um: float
) -> frozenset[tuple[int, int]]:
    """Predeclared micron vertices as raw database-unit integers."""

    return frozenset(
        (round(x / units_per_db_unit_um), round(y / units_per_db_unit_um))
        for x, y in vertices_um
    )


@dataclass(frozen=True, slots=True)
class XicGdsAnalysis:
    """Geometry quantities read back from the Xic-written GDSII file."""

    cell_name: str
    structure_count: int
    boundary_count: int
    other_element_count: int
    gds_layer: int | None
    gds_datatype: int | None
    single_layer: bool
    box_a_vertices_match: bool
    box_b_vertices_match: bool
    triangle_vertices_match: bool
    box_a_area_um2: float
    box_b_area_um2: float
    triangle_area_um2: float
    total_area_um2: float
    units_per_db_unit_um: float
    db_units_per_meter: float
    gds_version: int


def analyse_gds(gds: XicGds) -> XicGdsAnalysis:
    """Reduce a parsed GDSII file to the probe's geometry quantities.

    The three boundaries are matched to the predeclared shapes by
    their vertex sets (order-independent, raw database-unit
    integers): the two rectangles have 4 distinct vertices each and
    the triangle has 3, so the sets are unambiguous. Areas are
    shoelace sums over the micron coordinates.
    """

    if len(gds.structures) != 1:
        raise ValueError(
            f"Xic GDS has {len(gds.structures)} structures, expected exactly 1"
        )
    structure = gds.structures[0]
    boundaries = structure.boundaries
    if len(boundaries) != EXPECTED_BOUNDARY_COUNT:
        raise ValueError(
            f"Xic GDS has {len(boundaries)} boundaries, "
            f"expected {EXPECTED_BOUNDARY_COUNT}"
        )
    layers = {(b.layer, b.datatype) for b in boundaries}
    single_layer = len(layers) == 1
    layer, datatype = (next(iter(layers)) if single_layer else (None, None))
    units = gds.units_per_db_unit_um
    box_a_expected = _expected_int_vertices(
        (
            (BOX_A_UM[0], BOX_A_UM[1]),
            (BOX_A_UM[2], BOX_A_UM[1]),
            (BOX_A_UM[2], BOX_A_UM[3]),
            (BOX_A_UM[0], BOX_A_UM[3]),
        ),
        units,
    )
    box_b_expected = _expected_int_vertices(
        (
            (BOX_B_UM[0], BOX_B_UM[1]),
            (BOX_B_UM[2], BOX_B_UM[1]),
            (BOX_B_UM[2], BOX_B_UM[3]),
            (BOX_B_UM[0], BOX_B_UM[3]),
        ),
        units,
    )
    triangle_expected = _expected_int_vertices(TRIANGLE_UM, units)
    vertex_sets = [b.vertex_set for b in boundaries]
    areas = [
        _polygon_area_um2(b.xy_ints, units) for b in boundaries
    ]
    box_a_idx = box_b_idx = triangle_idx = None
    for i, vertex_set in enumerate(vertex_sets):
        if vertex_set == box_a_expected:
            box_a_idx = i
        elif vertex_set == box_b_expected:
            box_b_idx = i
        elif vertex_set == triangle_expected:
            triangle_idx = i
    if box_a_idx is None or box_b_idx is None or triangle_idx is None:
        raise ValueError(
            "Xic GDS boundaries do not match the predeclared probe "
            f"vertices (found {sorted(map(sorted, vertex_sets))})"
        )
    box_a_area = areas[box_a_idx]
    box_b_area = areas[box_b_idx]
    triangle_area = areas[triangle_idx]
    return XicGdsAnalysis(
        cell_name=structure.name,
        structure_count=len(gds.structures),
        boundary_count=len(boundaries),
        other_element_count=gds.other_element_count,
        gds_layer=layer,
        gds_datatype=datatype,
        single_layer=single_layer,
        box_a_vertices_match=True,
        box_b_vertices_match=True,
        triangle_vertices_match=True,
        box_a_area_um2=box_a_area,
        box_b_area_um2=box_b_area,
        triangle_area_um2=triangle_area,
        total_area_um2=math.fsum((box_a_area, box_b_area, triangle_area)),
        units_per_db_unit_um=units,
        db_units_per_meter=gds.db_units_per_meter,
        gds_version=gds.gds_version,
    )


def gate_results(analysis: XicGdsAnalysis) -> dict[str, bool]:
    """Judge the GDS analysis against the predeclared probe truth."""

    return {
        "structure_count_is_1": analysis.structure_count == 1,
        "cell_name_is_XicProbe": analysis.cell_name == COMPONENT_NAME,
        "boundary_count_is_3": analysis.boundary_count == EXPECTED_BOUNDARY_COUNT,
        "no_other_elements": analysis.other_element_count == 0,
        "single_layer": analysis.single_layer,
        "box_a_vertices_exact": analysis.box_a_vertices_match,
        "box_b_vertices_exact": analysis.box_b_vertices_match,
        "triangle_vertices_exact": analysis.triangle_vertices_match,
        "box_a_area_within_1e-9": rel_err(
            analysis.box_a_area_um2, EXPECTED_BOX_A_AREA_UM2
        )
        <= GATE_MAX_REL_ERROR,
        "box_b_area_within_1e-9": rel_err(
            analysis.box_b_area_um2, EXPECTED_BOX_B_AREA_UM2
        )
        <= GATE_MAX_REL_ERROR,
        "triangle_area_within_1e-9": rel_err(
            analysis.triangle_area_um2, EXPECTED_TRIANGLE_AREA_UM2
        )
        <= GATE_MAX_REL_ERROR,
        "total_area_within_1e-9": rel_err(
            analysis.total_area_um2, EXPECTED_TOTAL_AREA_UM2
        )
        <= GATE_MAX_REL_ERROR,
    }


def assess_xictools_run(run: dict[str, Any]) -> XictoolsRunAssessment:
    """Validate a run record and recompute its gates from its numbers.

    The recorded ``all_gates_pass`` flag, the ``gate_results``
    entries, and the recorded relative errors are never trusted on
    their own: the boundary vertex sets recorded in the run record
    are re-analysed with the same :func:`analyse_gds` /
    :func:`gate_results` used on the live GDS file, the relative
    errors are recomputed from the recorded areas against the
    predeclared probe truth, and the assessment's ``all_gates_pass``
    is true only when the recomputation passes, the recorded flag
    is true, and the recorded gate entries agree. A tampered record
    therefore assesses as failed, never as passed. A structurally
    missing or mistyped record raises ``ValueError``.
    """

    try:
        results = run["results"]
        gate_results_record = run["gate_results"]
        raw = XictoolsRunAssessment.model_validate(
            {
                "schema": run["schema"],
                "xic_version": run["xic_version"],
                "xic_pin": run["xic_pin"],
                "cell_name": run["cell_name"],
                "boundary_count": run["boundary_count"],
                "gds_layer": run["gds_layer"],
                "gds_datatype": run["gds_datatype"],
                "box_a_area_um2": results["box_a_area_um2"],
                "box_b_area_um2": results["box_b_area_um2"],
                "triangle_area_um2": results["triangle_area_um2"],
                "total_area_um2": results["total_area_um2"],
                "expected_box_a_area_um2": results["expected_box_a_area_um2"],
                "expected_box_b_area_um2": results["expected_box_b_area_um2"],
                "expected_triangle_area_um2": results["expected_triangle_area_um2"],
                "expected_total_area_um2": results["expected_total_area_um2"],
                "rel_box_a_area_error": results["rel_box_a_area_error"],
                "rel_box_b_area_error": results["rel_box_b_area_error"],
                "rel_triangle_area_error": results["rel_triangle_area_error"],
                "rel_total_area_error": results["rel_total_area_error"],
                "gds_sha256": run["gds_sha256"],
                "gds_bytes": run["gds_bytes"],
                "return_code": results["return_code"],
                "solver_success": results["solver_success"],
                "all_gates_pass": run["all_gates_pass"],
            }
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"xictools run record is missing or invalid: {exc}") from exc
    try:
        boundaries = tuple(
            XicGdsBoundary(
                int(entry["layer"]),
                int(entry["datatype"]),
                tuple(
                    (int(point[0]), int(point[1]))
                    for point in entry["xy"]
                ),
            )
            for entry in run["boundaries"]
        )
        units = float(run["units_per_db_unit_um"])
        recomputed = analyse_gds(
            XicGds(
                units_per_db_unit_um=units,
                db_units_per_meter=float(run["db_units_per_meter"]),
                gds_version=int(run["gds_version"]),
                structures=(
                    XicGdsStructure(
                        str(run["cell_name"]),
                        boundaries,
                        int(run.get("other_element_count", 0)),
                    ),
                ),
            )
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"xictools run record has invalid recorded boundaries: {exc}"
        ) from exc
    recomputed_gates = gate_results(recomputed)
    recomputed_rel = {
        "rel_box_a_area_error": rel_err(
            raw.box_a_area_um2, EXPECTED_BOX_A_AREA_UM2
        ),
        "rel_box_b_area_error": rel_err(
            raw.box_b_area_um2, EXPECTED_BOX_B_AREA_UM2
        ),
        "rel_triangle_area_error": rel_err(
            raw.triangle_area_um2, EXPECTED_TRIANGLE_AREA_UM2
        ),
        "rel_total_area_error": rel_err(
            raw.total_area_um2, EXPECTED_TOTAL_AREA_UM2
        ),
    }
    entries_agree = all(
        gate_results_record.get(key) == value
        for key, value in recomputed_gates.items()
    )
    truth_ok = (
        raw.xic_version == XIC_VERSION
        and raw.xic_pin == XIC_PIN
        and raw.cell_name == COMPONENT_NAME
        and raw.boundary_count == EXPECTED_BOUNDARY_COUNT
        and raw.gds_layer == recomputed.gds_layer
        and raw.gds_datatype == recomputed.gds_datatype
        and raw.box_a_area_um2 == recomputed.box_a_area_um2
        and raw.box_b_area_um2 == recomputed.box_b_area_um2
        and raw.triangle_area_um2 == recomputed.triangle_area_um2
        and raw.total_area_um2 == recomputed.total_area_um2
        and raw.expected_box_a_area_um2 == EXPECTED_BOX_A_AREA_UM2
        and raw.expected_box_b_area_um2 == EXPECTED_BOX_B_AREA_UM2
        and raw.expected_triangle_area_um2 == EXPECTED_TRIANGLE_AREA_UM2
        and raw.expected_total_area_um2 == EXPECTED_TOTAL_AREA_UM2
        and raw.return_code == 0
        and raw.solver_success is True
    )
    passes = bool(
        raw.all_gates_pass and truth_ok and entries_agree and all(recomputed_gates.values())
    )
    return XictoolsRunAssessment.model_validate(
        {
            "schema": run["schema"],
            "xic_version": raw.xic_version,
            "xic_pin": raw.xic_pin,
            "cell_name": raw.cell_name,
            "boundary_count": raw.boundary_count,
            "gds_layer": raw.gds_layer,
            "gds_datatype": raw.gds_datatype,
            "box_a_area_um2": raw.box_a_area_um2,
            "box_b_area_um2": raw.box_b_area_um2,
            "triangle_area_um2": raw.triangle_area_um2,
            "total_area_um2": raw.total_area_um2,
            "expected_box_a_area_um2": raw.expected_box_a_area_um2,
            "expected_box_b_area_um2": raw.expected_box_b_area_um2,
            "expected_triangle_area_um2": raw.expected_triangle_area_um2,
            "expected_total_area_um2": raw.expected_total_area_um2,
            "rel_box_a_area_error": recomputed_rel["rel_box_a_area_error"],
            "rel_box_b_area_error": recomputed_rel["rel_box_b_area_error"],
            "rel_triangle_area_error": recomputed_rel["rel_triangle_area_error"],
            "rel_total_area_error": recomputed_rel["rel_total_area_error"],
            "gds_sha256": raw.gds_sha256,
            "gds_bytes": raw.gds_bytes,
            "return_code": raw.return_code,
            "solver_success": raw.solver_success,
            "all_gates_pass": passes,
        }
    )


_VERSION_RE = re.compile(rb"(\d+\.\d+\.\d+)")


def _locate_xic(explicit: str | None = None) -> str | None:
    """Locate the ``xic`` executable without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_XIC`` (a path or a ``PATH`` name),
    ``xic`` on ``PATH``, then the repository ``.tools`` tree and
    every ``$HOME/.cache/textlayout-*`` directory. Returns the path
    string, or ``None`` when nothing is located.
    """

    for value in (explicit, os.environ.get(XIC_ENV_VAR) if explicit is None else None):
        if not value:
            continue
        candidate = Path(value).expanduser()
        if candidate.is_file():
            return str(candidate)
        if candidate.is_dir():
            # An install-prefix directory: the isolated install lays
            # out as $PREFIX/xictools/bin/xic.
            for sub in (
                "xictools/bin/xic",
                "xictools/bin/xic.exe",
                "bin/xic",
                "bin/xic.exe",
                "xic",
                "xic.exe",
            ):
                sub_candidate = candidate / sub
                if sub_candidate.is_file() and os.access(sub_candidate, os.X_OK):
                    return str(sub_candidate)
            return None
        resolved = shutil.which(value)
        if resolved:
            return resolved
        return None
    resolved = shutil.which("xic")
    if resolved:
        return resolved
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for pattern in (
            "xic",
            "*/xic",
            "*/bin/xic",
            "*/*/xic",
            "*/xictools/bin/xic",
        ):
            for candidate in sorted(root.glob(pattern)):
                try:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return str(candidate)
                except OSError:
                    continue
    return None


def discover_xic(explicit: str | None = None) -> str | None:
    """Return the discovered ``xic`` path, or ``None``.

    Discovery never installs, downloads, or executes a Xic workload.
    """

    try:
        return _locate_xic(explicit)
    except (OSError, ValueError):
        return None


def xic_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered binary (``--v``), or None.

    Upstream has no ``--version`` flag (``xic/bin/xic.cc``,
    ``sCmdLine::process_args``): the version probe is ``xic --v``,
    which prints ``<VersionString> <OSname> <Arch>`` (observed
    ``4.3.15 LinuxUbuntu24 x86_64``) and exits 0. ``--vv`` prints the
    tag string (``xic-4-3-15``) and ``--vb`` the build date; plain
    ``--version`` is unrecognized, prints the startup banner, and
    exits 1, so it must not be used as the probe.
    """

    executable = discover_xic(explicit)
    if executable is None:
        return None
    try:
        completed = subprocess.run(
            [executable, "--v"],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    match = _VERSION_RE.search((completed.stdout or b"") + (completed.stderr or b""))
    if match is None:
        return None
    return match.group(1).decode("ascii")


def xic_available(explicit: str | None = None) -> bool:
    """True only when the pinned Xic 4.3.15 binary is discoverable."""

    if discover_xic(explicit) is None:
        return False
    return xic_version(explicit) == XIC_VERSION


class XictoolsAdapter:
    """Typed adapter for the pinned ``xic`` 4.3.15 binary."""

    name = "xictools"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_xic(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return xic_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed XicProbe batch-case input; no Xic run here.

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
                solver="xictools",
                readiness_level=0,
                reason=f"xictools probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="xictools",
                readiness_level=0,
                reason=f"xictools probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / INPUT_FILE
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        script_path = out / SCRIPT_FILE
        script_path.write_text(inputs.script, encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="xictools",
            readiness_level=2,
            reason="xictools XicProbe batch input prepared; no Xic run.",
            output_dir=out,
            artifacts={"input": str(payload), "script": str(script_path)},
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
        """Run the pinned ``xic`` on the prepared script and parse the GDSII."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="xictools",
                readiness_level=prepared.readiness_level,
                reason="Prepared xictools run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        # Resolve the output directory: prepare() may have been given a
        # relative path, and every path the child process sees must be
        # anchored at it (a relative script path would otherwise be
        # resolved against the child's working directory, which IS the
        # output directory).
        out = Path(prepared.output_dir).resolve()
        artifacts = dict(prepared.artifacts)
        input_path = Path(artifacts.get("input", out / INPUT_FILE))
        if not input_path.is_file():
            input_path = out / INPUT_FILE
        try:
            inputs = XictoolsInput.model_validate_json(input_path.read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="xictools",
                readiness_level=prepared.readiness_level,
                reason=f"xictools probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        artifacts["input"] = str(input_path.resolve())
        # Resolve the executable once and use that resolved path for
        # probing, execution, and hashing: a bare PATH name or an
        # install-prefix directory must never reach the hash step.
        exe = discover_xic(executable)
        if exe is None or not xic_available(exe):
            return SimulationResult(
                status="skipped",
                solver="xictools",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned xic 4.3.15 is not installed; "
                    "returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        script_path = Path(artifacts.get("script", out / SCRIPT_FILE))
        if not script_path.is_file():
            script_path = out / SCRIPT_FILE
            script_path.write_text(inputs.script, encoding="utf-8")
        script_path = script_path.resolve()
        artifacts["script"] = str(script_path)
        gds_path = out / OUTPUT_GDS_FILE
        record_path = out / RUN_RECORD_FILE
        # A re-run must never inherit the previous run's output: remove
        # any stale GDS file and run record before launching, so a
        # zero-exit launch that writes nothing is reported as failed
        # instead of re-promoting the old geometry.
        for stale in (gds_path, record_path):
            try:
                stale.unlink()
            except FileNotFoundError:
                pass
        started = time.perf_counter()
        # Headless batch run: the Qt5 build needs a QApplication
        # (patch 001 creates one in QTpkg::Initialize), so without a
        # display Qt would abort at startup. When no display is
        # present, run against the offscreen platform plugin instead
        # of requiring an X server (verified: with
        # QT_QPA_PLATFORM=offscreen the batch run exits 0 and writes
        # the GDS; xvfb-run works too, but offscreen needs no display
        # server process at all). Only on POSIX and only when the
        # caller did not already choose a platform or a display.
        command: list[str] = [exe, f"-B{script_path}"]
        if (
            os.name == "posix"
            and not os.environ.get("DISPLAY")
            and not os.environ.get("QT_QPA_PLATFORM")
        ):
            # Resolve `env` without trusting PATH: the hermetic
            # tests run with a neutralized PATH on which a bare
            # "env" is not found (the #041 class of failure), so
            # fall back to the standard /usr/bin/env (POSIX).
            env_cmd = shutil.which("env") or "/usr/bin/env"
            command = [env_cmd, "QT_QPA_PLATFORM=offscreen", *command]
        try:
            execution = run_subprocess(
                command,
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="xictools",
            )
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="xictools",
                readiness_level=prepared.readiness_level,
                reason="xic timed out; partial output retained in xictools logs.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=tuple(command),
            )
        runtime = time.perf_counter() - started
        artifacts["stdout"] = str(execution.stdout_path)
        artifacts["stderr"] = str(execution.stderr_path)
        if execution.returncode != 0:
            return SimulationResult(
                status="failed",
                solver="xictools",
                readiness_level=prepared.readiness_level,
                reason=(
                    f"xic exited with return code {execution.returncode}; "
                    "see xictools.stdout.txt / xictools.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=XIC_VERSION,
            )
        try:
            require_artifact(gds_path, "xic GDSII output")
            gds_bytes = gds_path.read_bytes()
            gds = parse_gds(gds_bytes)
            analysis = analyse_gds(gds)
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="xictools",
                readiness_level=prepared.readiness_level,
                reason=f"xic output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=XIC_VERSION,
            )
        gates = gate_results(analysis)
        all_pass = all(gates.values())
        rel_box_a = rel_err(analysis.box_a_area_um2, EXPECTED_BOX_A_AREA_UM2)
        rel_box_b = rel_err(analysis.box_b_area_um2, EXPECTED_BOX_B_AREA_UM2)
        rel_triangle = rel_err(
            analysis.triangle_area_um2, EXPECTED_TRIANGLE_AREA_UM2
        )
        rel_total = rel_err(analysis.total_area_um2, EXPECTED_TOTAL_AREA_UM2)
        binary_sha256 = hashlib.sha256(Path(exe).read_bytes()).hexdigest()
        record = {
            "schema": "textlayout.xictools-probe-run.v1",
            "engine": (
                f"xic {XIC_VERSION} (tag {XIC_TAG}) XicProbe: batch-mode "
                "native script draws Box A (0,0)-(10,5), Box B "
                "(20,0)-(23,7), and a triangle (40,0),(46,0),(43,4) on "
                "the current layer, renames the batch-mode default cell "
                "to XicProbe, and saves the cell as GDSII; the GDSII "
                "file is re-read with a stdlib parser and the boundary "
                "vertices and shoelace areas are compared against the "
                "predeclared probe truth"
            ),
            "producer": "textlayout.solvers.xictools_adapter.XictoolsAdapter.execute",
            "xic_version": XIC_VERSION,
            "xic_tag": XIC_TAG,
            "xic_pin": XIC_PIN,
            "xic_tarball_sha256": XIC_TARBALL_SHA256,
            "xic_binary_sha256": binary_sha256,
            "xic_binary": exe,
            "component_name": COMPONENT_NAME,
            "script_file": SCRIPT_FILE,
            "output_gds_file": OUTPUT_GDS_FILE,
            "script_sha256": hashlib.sha256(
                script_path.read_bytes()
            ).hexdigest(),
            "gds_sha256": hashlib.sha256(gds_bytes).hexdigest(),
            "gds_bytes": len(gds_bytes),
            "cell_name": analysis.cell_name,
            "structure_count": analysis.structure_count,
            "boundary_count": analysis.boundary_count,
            "other_element_count": analysis.other_element_count,
            "gds_layer": analysis.gds_layer,
            "gds_datatype": analysis.gds_datatype,
            "single_layer": analysis.single_layer,
            "units_per_db_unit_um": analysis.units_per_db_unit_um,
            "db_units_per_meter": analysis.db_units_per_meter,
            "gds_version": analysis.gds_version,
            "boundaries": [
                {
                    "layer": boundary.layer,
                    "datatype": boundary.datatype,
                    "xy": [list(point) for point in boundary.xy_ints],
                }
                for structure in gds.structures
                for boundary in structure.boundaries
            ],
            "results": {
                "box_a_area_um2": analysis.box_a_area_um2,
                "expected_box_a_area_um2": EXPECTED_BOX_A_AREA_UM2,
                "rel_box_a_area_error": rel_box_a,
                "box_b_area_um2": analysis.box_b_area_um2,
                "expected_box_b_area_um2": EXPECTED_BOX_B_AREA_UM2,
                "rel_box_b_area_error": rel_box_b,
                "triangle_area_um2": analysis.triangle_area_um2,
                "expected_triangle_area_um2": EXPECTED_TRIANGLE_AREA_UM2,
                "rel_triangle_area_error": rel_triangle,
                "total_area_um2": analysis.total_area_um2,
                "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
                "rel_total_area_error": rel_total,
                "return_code": execution.returncode,
                "solver_success": execution.returncode == 0,
                "runtime_seconds": runtime,
            },
            "gates": {
                "max_rel_error": GATE_MAX_REL_ERROR,
                "note": (
                    "observed area errors on the pinned 4.3.15 on Linux "
                    "are at float noise (~1e-15); the 1e-9 gates sit ~1e6 "
                    "above observation while still rejecting a "
                    "one-database-unit (1 nm) vertex error."
                ),
            },
            "gate_results": gates,
            "all_gates_pass": all_pass,
            "input_file_hashes": {
                INPUT_FILE: hashlib.sha256(
                    Path(artifacts["input"]).read_bytes()
                ).hexdigest(),
                SCRIPT_FILE: hashlib.sha256(
                    script_path.read_bytes()
                ).hexdigest(),
            },
            "output_file_hashes": {
                OUTPUT_GDS_FILE: hashlib.sha256(gds_bytes).hexdigest(),
            },
        }
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        artifacts["run_record"] = str(record_path)
        artifacts["output_gds"] = str(gds_path)
        quantities: dict[str, Any] = {
            "cell_name": analysis.cell_name,
            "boundary_count": analysis.boundary_count,
            "gds_layer": analysis.gds_layer,
            "gds_datatype": analysis.gds_datatype,
            "box_a_area_um2": analysis.box_a_area_um2,
            "expected_box_a_area_um2": EXPECTED_BOX_A_AREA_UM2,
            "rel_box_a_area_error": rel_box_a,
            "box_b_area_um2": analysis.box_b_area_um2,
            "expected_box_b_area_um2": EXPECTED_BOX_B_AREA_UM2,
            "rel_box_b_area_error": rel_box_b,
            "triangle_area_um2": analysis.triangle_area_um2,
            "expected_triangle_area_um2": EXPECTED_TRIANGLE_AREA_UM2,
            "rel_triangle_area_error": rel_triangle,
            "total_area_um2": analysis.total_area_um2,
            "expected_total_area_um2": EXPECTED_TOTAL_AREA_UM2,
            "rel_total_area_error": rel_total,
            "gds_sha256": hashlib.sha256(gds_bytes).hexdigest(),
            "gds_bytes": len(gds_bytes),
            "all_gates_pass": all_pass,
        }
        return SimulationResult(
            status="executed",
            solver="xictools",
            readiness_level=4 if all_pass else 3,
            reason=(
                "xic 4.3.15 XicProbe batch run executed; the GDSII "
                "boundaries and areas agree with the predeclared probe "
                "geometry within the gates."
                if all_pass
                else "xic 4.3.15 XicProbe batch run executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                analysis.total_area_um2,
                EXPECTED_TOTAL_AREA_UM2,
                GATE_TOLERANCE_PCT,
                "total probe geometry area (2 rectangles + 1 triangle) vs predeclared 83 um^2",
            ),
            warnings=(
                (
                    "Fixed XicProbe batch geometry only; not a DRC, "
                    "extraction, schematic, PCell, server-mode, GUI, or "
                    "full-toolkit claim."
                ),
            ),
            command=execution.command,
            return_code=execution.returncode,
            runtime_seconds=runtime,
            solver_version=f"xic {XIC_VERSION}",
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

    def parse(self, output: Path) -> XictoolsRunAssessment:
        """Read a ``xictools_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"xictools run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise TypeError("xictools run record is not a JSON object")
        return assess_xictools_run(record)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        """Build the shared-contract record for one extracted quantity.

        The contract's validator enforces what a bare
        ``all_gates_pass`` flag cannot: a verified claim needs a named
        solver and parser, a finite extracted value, a computed
        in-tolerance error, and existing non-empty solver output files
        on disk.
        """

        quantities = result.extracted_quantities
        total_area = quantities.get("total_area_um2")
        # Recompute the error from the extracted value itself: the
        # target comparison is a stale record of the run, so trusting
        # its error_pct would let a tampered total stay verified.
        if isinstance(total_area, (int, float)) and math.isfinite(total_area):
            error_pct: float | None = (
                rel_err(float(total_area), EXPECTED_TOTAL_AREA_UM2) * 100.0
            )
        else:
            error_pct = None
        return QuantityEvidence(
            quantity=(
                "total probe geometry area (2 rectangles + 1 triangle) "
                "vs the predeclared 83 um^2"
            ),
            target_value=EXPECTED_TOTAL_AREA_UM2,
            target_unit="um^2",
            extracted_value=(
                total_area if isinstance(total_area, (int, float)) else None
            ),
            extracted_unit="um^2",
            error_percent=error_pct,
            tolerance_percent=GATE_TOLERANCE_PCT,
            status=status,
            solver=f"xic {XIC_VERSION}",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [result.artifacts["script"]]
                if "script" in result.artifacts
                else []
            ),
            output_files=(
                [result.artifacts["output_gds"]]
                if "output_gds" in result.artifacts
                else []
            ),
            parser="textlayout.solvers.xictools_adapter.XictoolsAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        The mutable ``all_gates_pass`` summary flag is never trusted on
        its own: verification also requires an in-tolerance target
        comparison and a ``QuantityEvidence`` that the shared evidence
        contract accepts -- which in turn requires a finite extracted
        total area and existing non-empty solver output on disk. Deleting
        the GDSII output after execution therefore un-verifies the run.
        """

        if result.solver != "xictools" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        try:
            self._quantity_evidence(result, EvidenceStatus.PHYSICS_VERIFIED)
        except (EvidenceError, ValidationError):
            # Pydantic wraps the validator's EvidenceError in a
            # ValidationError; either one means the contract refuses
            # the claim, so the result is not verified.
            return False
        return True

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the pinned ``xic`` 4.3.15 batch run
        (one cell, two rectangles and one triangle on the current
        layer, saved as GDSII) produces a GDSII file whose boundary
        vertices and shoelace areas agree with the predeclared probe
        geometry within the stated 1e-9 gates. No DRC, extraction,
        schematic, PCell, server-mode, GUI, or full-toolkit claim is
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
        quantity_evidence = None
        if status is EvidenceStatus.PHYSICS_VERIFIED:
            quantity_evidence = self._quantity_evidence(
                result, status
            ).model_dump(mode="json")
        return {
            "schema": "textlayout.xictools-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "xictools",
            "required_xic_version": XIC_VERSION,
            "xic_version": XIC_VERSION,
            "xic_pin": XIC_PIN,
            "xic_tarball_sha256": XIC_TARBALL_SHA256,
            "source_pin": XIC_PIN,
            "quantity": (
                "total probe geometry area (2 rectangles + 1 triangle) "
                "vs the predeclared 83 um^2, with the per-shape areas "
                "and boundary vertices"
            ),
            "gates": {
                "max_rel_error": GATE_MAX_REL_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.xictools_adapter.XictoolsAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "BOX_A_UM",
    "BOX_B_UM",
    "COMPONENT_NAME",
    "EXPECTED_BOUNDARY_COUNT",
    "EXPECTED_BOX_A_AREA_UM2",
    "EXPECTED_BOX_B_AREA_UM2",
    "EXPECTED_TOTAL_AREA_UM2",
    "EXPECTED_TRIANGLE_AREA_UM2",
    "GATE_MAX_REL_ERROR",
    "GATE_TOLERANCE_PCT",
    "INPUT_FILE",
    "OUTPUT_GDS_FILE",
    "RUN_RECORD_FILE",
    "SCRIPT_FILE",
    "SCRIPT_TEXT",
    "TRIANGLE_UM",
    "XIC_CACHE_DIRNAME",
    "XIC_ENV_VAR",
    "XIC_LICENSE",
    "XIC_PIN",
    "XICTOOLS_SOURCE",
    "XIC_TAG",
    "XIC_TARBALL_BYTES",
    "XIC_TARBALL_SHA256",
    "XIC_VERSION",
    "XicGds",
    "XicGdsAnalysis",
    "XicGdsBoundary",
    "XicGdsStructure",
    "XictoolsAdapter",
    "XictoolsInput",
    "XictoolsRunAssessment",
    "analyse_gds",
    "assess_xictools_run",
    "default_input",
    "discover_xic",
    "gate_results",
    "parse_gds",
    "rel_err",
    "xic_available",
    "xic_version",
]
