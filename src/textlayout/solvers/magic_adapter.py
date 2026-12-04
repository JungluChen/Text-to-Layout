"""Typed Magic VLSI adapter: minimal layout + DRC + extraction + GDS probe.

Magic VLSI (``github.com/RTimothyEdwards/magic``, Open Circuit Design's
Magic VLSI layout editor) is an interactive layout editor driven by Tcl:
it paints Manhattan geometry on technology layers, runs design-rule
checks, extracts devices and nets, and reads and writes GDSII (and CIF).
It is pillar 7's third item and a genuinely distinct engine from every
completed item: no earlier item paints layout in an editor, runs a
DRC deck, or extracts a transistor from painted diffusion and poly
(#031 gdsfactory *generates* GDS from Python, #033 KLayout *views and
edits* GDS, #061 OpenROAD *places* a digital netlist -- none of them
runs Magic's own ``magic`` binary, its scmos DRC rules, or its
extractor; #062 OpenLane will *drive* Magic as one of its stages, this
item covers Magic's own binary and its own Tcl commands, not a wrapper
around it).

The pinned build is Magic ``8.3.709`` (release ``2026-11-27``, source
commit ``6ca126a72484ac58d1a7116fe5a32ce162b9a15c``, 2026-11-26), UC
Berkeley permissive licence, built from source with the stock autoconf
build (``./configure --prefix=$PREFIX --disable-magic-builddate; make;
make install``) into an isolated prefix (``$HOME/.cache/textlayout-magic``)
-- no system install, no sudo; see ``docs/integrations/magic.md`` and
``docs/integrations/plugins/063-magic.json`` for the full review.
``magic --version`` prints ``8.3.709``. The build keeps the full
X11/Tk/Cairo/OpenGL display stack (all host libraries were already
installed on this VM); the probe runs headless with
``magic -dnull -noconsole -T scmos flow.tcl`` and needs no X server
(``-dnull`` selects the NULL graphics device; the wrapper then runs the
``magicdnull`` stand-in instead of ``wish``).

The bounded scope is the one deterministic probe that can be executed
on this machine and checked against predeclared truth with independent
re-reads: one fixed cell (``magicprobe``) in the shipped ``scmos`` tech
(style ``lambda=1.0(gen)``, so 1 lambda == 1 um here), painted in batch
Tcl mode as three rectangles -- ndiff (0,0)-(20,10), poly (8,-5)-(12,15)
crossing it, metal1 (30,0)-(50,10) -- then ``save``, ``drc check`` +
``drc catchup`` + ``drc count total``, ``extract``, and ``gds write``. The produced GDS, .mag
and .ext are re-read with stdlib-only parsers, and every number below
is recomputed from those files -- not from Magic's stdout:

* DRC: ``Total DRC errors found: 0`` in the run log, printed by
  ``drc count total`` after ``drc check`` + ``drc catchup`` forces the
  asynchronous checker to finish (``drc check`` alone returns before
  the check completes, and ``drc count`` returns an empty string --
  the count is only observable as that printed line). The DRC gate is
  proved non-vacuous by a control run (two metal1 rects 1 um apart,
  which the scmos deck flags with exactly 1 error; see the
  reference-comparison evidence).
* GDS: exactly 5 BOUNDARY elements at 1000 dbu/um -- metal1 (layer 49)
  200 um^2, poly (layer 46) 80 um^2, ndiff (layer 43) 200 um^2, plus the
  two layers the tech file's calma section derives from the ndiff rect:
  pwell (layer 41, ndiff bloated by 5 um) 600 um^2 and nselect
  (layer 45, ndiff bloated by 2 um) 336 um^2 -- total 1416 um^2,
  top-cell bbox (-5,-5)-(50,15) um, UNITS (1e-3 m user, 1e-9 m dbu).
* Extraction: exactly 1 device, an nfet with L=4 lambda and W=10
  lambda (the poly width and the ndiff height), 4 nodes, gate node
  ``a_8_n5#``, source/drain ``a_0_0#``/``a_12_0#``.
* .mag: Magic stores the painted geometry split at the transistor
  channel (the tile plane fragments overlapping paint), so the .mag
  re-read checks per-layer union areas instead of the painted rects:
  metal1 200, polysilicon 40, ndiffusion 160, ntransistor 40 um^2,
  with the ``checkpaint`` halo rects ignored.

Observed on the pinned build on Linux: return code 0, all 7 gates
pass. The .mag/.ext/.gds files carry timestamps, so a repeat run
reproduces every number but not the file bytes; the repeat run is
checked numerically, not byte-for-byte. Routing, LVS, CIF, the GUI,
and any full-toolkit claim are out of scope; see ``remaining_scope``.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shlex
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

MAGIC_SOURCE = "https://github.com/RTimothyEdwards/magic"
MAGIC_HOMEPAGE = "https://opencircuitdesign.com/magic/"
MAGIC_LICENSE = "UC-Berkeley-permissive"
MAGIC_ENV_VAR = "TEXTLAYOUT_MAGIC"
MAGIC_CACHE_DIRNAME = "textlayout-magic"
#: Pinned build: Magic 8.3.709 (release 2026-11-27, source commit
#: 6ca126a72484ac58d1a7116fe5a32ce162b9a15c, 2026-11-26). ``magic
#: --version`` prints ``8.3.709``.
MAGIC_VERSION = "8.3.709"
MAGIC_COMMIT = "6ca126a72484ac58d1a7116fe5a32ce162b9a15c"
MAGIC_COMMIT_DATE = "2026-11-26"
MAGIC_RELEASE_TAG = "8.3.709"
MAGIC_TARBALL_URL = "https://api.github.com/repos/RTimothyEdwards/magic/tarball/8.3.709"
MAGIC_TARBALL_SHA256 = (
    "f24fade6fbf3d1b479129f9a66a51a5716d2a9f9458e55475716efad6b050bdf"
)
MAGIC_TARBALL_BYTES = 3969551
#: Canonical-prefix install (``$HOME/.cache/textlayout-magic``): the
#: launcher wrapper, the ``magicdnull`` headless stand-in, and the
#: ``tclmagic.so`` engine. A rebuild into the *same* prefix reproduces
#: these hashes byte-for-byte (--disable-magic-builddate); a build into
#: a *different* prefix differs (the prefix path is baked into the
#: binaries), so the repeat-prefix hashes are recorded separately in
#: the manifest and the evidence pack.
MAGIC_WRAPPER_SHA256 = (
    "7c2f24a9247da8f1c956f6fa24bafc0b973ae2562434ee8221f27e77c035ac34"
)
MAGIC_WRAPPER_BYTES = 2152
MAGIC_DNULL_SHA256 = "6c298813b11a0bc013c6d7f25f3682f8a16b83e4b868cdcfe8544428e4e70534"
MAGIC_DNULL_BYTES = 19008
MAGIC_ENGINE_SHA256 = "b47b40b7dbb38b8bdf06b64a2fe080cb281dcc8394d0f8e7b105c4393f239131"
MAGIC_ENGINE_BYTES = 8006024

#: Fixed smoke case: the one-transistor probe cell (``MagicProbe``).
COMPONENT_NAME = "magicprobe"
TECHNOLOGY_NAME = "scmos"
FLOW_FILE = "flow.tcl"
MAG_FILE = "magicprobe.mag"
EXT_FILE = "magicprobe.ext"
GDS_FILE = "magicprobe.gds"
RUN_RECORD_FILE = "magic_run.json"
INPUT_FILE = "magic_smoke_input.json"
STDOUT_FILE = "magic.stdout.txt"
STDERR_FILE = "magic.stderr.txt"
#: Painted rects (lambda == um in the scmos lambda=1.0(gen) style):
#: ndiff 20 x 10, poly 4 x 20 crossing it, metal1 20 x 10.
NDIFF_RECT_UM: tuple[int, int, int, int] = (0, 0, 20, 10)
POLY_RECT_UM: tuple[int, int, int, int] = (8, -5, 12, 15)
METAL1_RECT_UM: tuple[int, int, int, int] = (30, 0, 50, 10)
DBU_PER_UM = 1000
#: GDS truth (dbu at 1000 dbu/um), from the painted rects plus the
#: scmos tech file's calma section, style lambda=1.0(gen): metal1 is
#: written as-is (layer 49), poly as-is (layer 46), ndiff as-is (layer
#: 43), and the ndiff rect additionally derives pwell (layer 41,
#: ndiff bloated by 5 um) and nselect (layer 45, ndiff bloated by 2 um).
EXPECTED_GDS_BOUNDARIES: tuple[tuple[int, tuple[int, int, int, int]], ...] = (
    (49, (30000, 0, 50000, 10000)),
    (46, (8000, -5000, 12000, 15000)),
    (43, (0, 0, 20000, 10000)),
    (41, (-5000, -5000, 25000, 15000)),
    (45, (-2000, -2000, 22000, 12000)),
)
EXPECTED_LAYER_AREA_UM2: dict[int, float] = {
    49: 200.0,
    46: 80.0,
    43: 200.0,
    41: 600.0,
    45: 336.0,
}
EXPECTED_TOTAL_GDS_AREA_UM2 = 1416.0
EXPECTED_GDS_BBOX_UM: tuple[float, float, float, float] = (-5.0, -5.0, 50.0, 15.0)
EXPECTED_GDS_USER_UNIT_M = 1e-3
EXPECTED_GDS_DBU_M = 1e-9
#: Extraction truth: one nfet, gate length = poly width (4 lambda),
#: width = ndiff height (10 lambda), 4 nodes.
EXPECTED_FET_COUNT = 1
EXPECTED_FET_LENGTH_LAMBDA = 4
EXPECTED_FET_WIDTH_LAMBDA = 10
EXPECTED_NODE_COUNT = 4
EXPECTED_GATE_NODE = "a_8_n5#"
EXPECTED_SOURCE_DRAIN_NODES = frozenset({"a_0_0#", "a_12_0#"})
EXPECTED_SUBSTRATE_NODE = "Gnd!"
#: .mag truth: Magic fragments painted rects at the transistor channel,
#: so the .mag is checked by per-layer union area (lambda^2 == um^2).
EXPECTED_MAG_LAYER_AREA_UM2: dict[str, float] = {
    "metal1": 200.0,
    "polysilicon": 40.0,
    "ndiffusion": 160.0,
    "ntransistor": 40.0,
}
EXPECTED_MAG_BBOX_UM: tuple[int, int, int, int] = (0, -5, 50, 15)
#: Gates: the GDS-recomputed total area must equal the predeclared
#: 1416 um^2 (1e-9 relative), the DRC count must be 0, and the
#: extracted fet must be the predeclared 4 x 10 nfet.
GATE_AREA_MAX_REL_ERROR = 1e-9
GATE_AREA_TOLERANCE_PCT = GATE_AREA_MAX_REL_ERROR * 100.0
GATE_UNITS_MAX_REL_ERROR = 1e-9

FLOW_TEXT = """puts "MAGIC-PROBE-START"
box 0 0 20 10
paint ndiff
box 8 -5 12 15
paint poly
box 30 0 50 10
paint metal1
save magicprobe
puts "MAGIC-PROBE-SAVED"
drc check
drc catchup
drc count total
puts "MAGIC-PROBE-DRC-DONE"
extract
puts "MAGIC-PROBE-EXTRACT-DONE"
gds write magicprobe.gds
puts "MAGIC-PROBE-GDS-DONE"
quit -noprompt
"""


def rel_err(value: float, exact: float) -> float:
    """Relative error of ``value`` against a nonzero ``exact`` value."""

    return abs(value - exact) / abs(exact)


def _fmt(value: float) -> str:
    """Shortest stable rendering used in failure messages."""

    return f"{value:.6g}"


def _rect_area_um2(rect: tuple[int, int, int, int], scale: int) -> float:
    """Area in um^2 of an integer rect in ``scale`` units per um."""

    x0, y0, x1, y1 = rect
    return (x1 - x0) * (y1 - y0) / float(scale * scale)


def union_area_um2(rects: list[tuple[int, int, int, int]], scale: int) -> float:
    """Exact union area of axis-aligned integer rects, by compression.

    The rect edges partition the plane into cells; a cell counts when
    any rect covers it. Exact integer arithmetic throughout; the only
    float operation is the final division by ``scale`` squared.
    """

    if not rects:
        return 0.0
    xs = sorted({x for rect in rects for x in (rect[0], rect[2])})
    ys = sorted({y for rect in rects for y in (rect[1], rect[3])})
    total_dbu2 = 0
    for i in range(len(xs) - 1):
        for j in range(len(ys) - 1):
            cx0, cx1 = xs[i], xs[i + 1]
            cy0, cy1 = ys[j], ys[j + 1]
            if cx1 <= cx0 or cy1 <= cy0:
                continue
            covered = any(
                x0 <= cx0 and cx1 <= x1 and y0 <= cy0 and cy1 <= y1
                for x0, y0, x1, y1 in rects
            )
            if covered:
                total_dbu2 += (cx1 - cx0) * (cy1 - cy0)
    return total_dbu2 / float(scale * scale)


# --- GDSII parsing (stdlib only; no adapter code is trusted here) ---------


def decode_gds_real(data: bytes) -> float:
    """Decode one GDSII 8-byte real (base-16 exponent, excess 64).

    GDSII reals are not IEEE doubles: byte 0 holds a sign bit and a
    7-bit base-16 exponent (excess 64), bytes 1..7 hold a 56-bit
    fraction. ``struct.unpack('>d')`` on these bytes returns nonsense.
    """

    if len(data) != 8:
        raise ValueError(f"GDS real must be 8 bytes, got {len(data)}")
    exponent = data[0] & 0x7F
    sign = -1.0 if data[0] & 0x80 else 1.0
    fraction = int.from_bytes(data[1:], "big") / float(1 << 56)
    return sign * fraction * (16.0 ** (exponent - 64))


_GDS_ASCII = 6


@dataclass(frozen=True, slots=True)
class MagicGdsElement:
    """One BOUNDARY element from the GDS file."""

    layer: int
    datatype: int
    xy_dbu: tuple[tuple[int, int], ...]

    @property
    def bbox_dbu(self) -> tuple[int, int, int, int]:
        xs = [p[0] for p in self.xy_dbu]
        ys = [p[1] for p in self.xy_dbu]
        return (min(xs), min(ys), max(xs), max(ys))

    @property
    def bbox_um(self) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = self.bbox_dbu
        return (
            x0 / DBU_PER_UM,
            y0 / DBU_PER_UM,
            x1 / DBU_PER_UM,
            y1 / DBU_PER_UM,
        )

    @property
    def area_um2(self) -> float:
        # Shoelace on integer dbu coordinates: exact until the final
        # division, and the expected elements are rectangles.
        total = 0
        points = self.xy_dbu
        for i in range(len(points) - 1):
            x0, y0 = points[i]
            x1, y1 = points[i + 1]
            total += x0 * y1 - x1 * y0
        return abs(total) / 2.0 / float(DBU_PER_UM * DBU_PER_UM)


@dataclass(frozen=True, slots=True)
class MagicGds:
    """A parsed GDS file: units plus its BOUNDARY elements."""

    library_name: str
    cell_name: str
    user_unit_m: float
    dbu_m: float
    elements: tuple[MagicGdsElement, ...]

    @property
    def boundary_count(self) -> int:
        return len(self.elements)

    @property
    def total_area_um2(self) -> float:
        return math.fsum(e.area_um2 for e in self.elements)

    @property
    def layer_area_um2(self) -> dict[int, float]:
        areas: dict[int, float] = {}
        for element in self.elements:
            areas[element.layer] = areas.get(element.layer, 0.0) + element.area_um2
        return areas

    @property
    def bbox_um(self) -> tuple[float, float, float, float]:
        x0 = min(e.bbox_dbu[0] for e in self.elements)
        y0 = min(e.bbox_dbu[1] for e in self.elements)
        x1 = max(e.bbox_dbu[2] for e in self.elements)
        y1 = max(e.bbox_dbu[3] for e in self.elements)
        return (
            x0 / DBU_PER_UM,
            y0 / DBU_PER_UM,
            x1 / DBU_PER_UM,
            y1 / DBU_PER_UM,
        )


def parse_magic_gds(data: bytes) -> MagicGds:
    """Parse a GDSII file record by record.

    Only the record types the probe's GDS contains are accepted
    (HEADER, BGNLIB, LIBNAME, UNITS, BGNSTR, STRNAME, ENDSTR, BOUNDARY,
    LAYER, DATATYPE, XY, ENDEL, ENDLIB); any other element type (PATH,
    SREF, AREF, TEXT) raises, so an unexpected GDS can never pass as
    the expected five rectangles.
    """

    if len(data) < 4:
        raise ValueError("GDS file is too short for a HEADER record")
    offset = 0
    library_name: str | None = None
    cell_name: str | None = None
    user_unit_m: float | None = None
    dbu_m: float | None = None
    elements: list[MagicGdsElement] = []
    current: dict[str, Any] | None = None
    in_structure = False
    saw_endlib = False
    while offset < len(data):
        if offset + 4 > len(data):
            raise ValueError(f"truncated GDS record at offset {offset}")
        length = struct.unpack(">H", data[offset : offset + 2])[0]
        record_type = data[offset + 2]
        data_type = data[offset + 3]
        if length < 4 or offset + length > len(data):
            raise ValueError(f"invalid GDS record length {length} at offset {offset}")
        payload = data[offset + 4 : offset + length]
        offset += length
        if record_type == 0:  # HEADER
            if len(payload) != 2 or struct.unpack(">h", payload)[0] != 3:
                raise ValueError("GDS HEADER is not version 3")
        elif record_type == 1:  # BGNLIB
            if len(payload) != 24:
                raise ValueError("GDS BGNLIB has the wrong length")
        elif record_type == 2:  # LIBNAME
            if data_type != _GDS_ASCII:
                raise ValueError("GDS LIBNAME is not ASCII")
            library_name = payload.decode("ascii").rstrip("\x00")
        elif record_type == 3:  # UNITS
            if len(payload) != 16:
                raise ValueError("GDS UNITS record is not 16 bytes")
            user_unit_m = decode_gds_real(payload[0:8])
            dbu_m = decode_gds_real(payload[8:16])
        elif record_type == 4:  # ENDLIB
            saw_endlib = True
        elif record_type == 5:  # BGNSTR
            if len(payload) != 24:
                raise ValueError("GDS BGNSTR has the wrong length")
            in_structure = True
        elif record_type == 6:  # STRNAME
            if data_type != _GDS_ASCII:
                raise ValueError("GDS STRNAME is not ASCII")
            cell_name = payload.decode("ascii").rstrip("\x00")
        elif record_type == 7:  # ENDSTR
            in_structure = False
        elif record_type == 8:  # BOUNDARY
            if not in_structure:
                raise ValueError("GDS BOUNDARY outside a structure")
            current = {}
        elif record_type == 13:  # LAYER
            if current is None:
                raise ValueError("GDS LAYER outside an element")
            current["layer"] = struct.unpack(">h", payload)[0]
        elif record_type == 14:  # DATATYPE
            if current is None:
                raise ValueError("GDS DATATYPE outside an element")
            current["datatype"] = struct.unpack(">h", payload)[0]
        elif record_type == 16:  # XY
            if current is None:
                raise ValueError("GDS XY outside an element")
            if len(payload) % 8 != 0:
                raise ValueError("GDS XY payload is not a multiple of 8 bytes")
            points = tuple(
                struct.unpack(">ii", payload[i : i + 8])
                for i in range(0, len(payload), 8)
            )
            current["xy"] = points
        elif record_type == 17:  # ENDEL
            if current is None:
                raise ValueError("GDS ENDEL without an element")
            if "layer" not in current or "xy" not in current:
                raise ValueError("GDS BOUNDARY is missing LAYER or XY")
            elements.append(
                MagicGdsElement(
                    layer=current["layer"],
                    datatype=current.get("datatype", 0),
                    xy_dbu=current["xy"],
                )
            )
            current = None
        else:
            raise ValueError(f"unexpected GDS record type {record_type}")
    if not saw_endlib:
        raise ValueError("GDS file has no ENDLIB record")
    if library_name is None or cell_name is None:
        raise ValueError("GDS file is missing LIBNAME or STRNAME")
    if user_unit_m is None or dbu_m is None:
        raise ValueError("GDS file is missing the UNITS record")
    return MagicGds(
        library_name=library_name,
        cell_name=cell_name,
        user_unit_m=user_unit_m,
        dbu_m=dbu_m,
        elements=tuple(elements),
    )


# --- .mag parsing ------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MagicMag:
    """A parsed .mag file: tech plus per-layer painted rects."""

    tech: str
    layer_rects: dict[str, tuple[tuple[int, int, int, int], ...]]

    @property
    def layer_area_um2(self) -> dict[str, float]:
        return {
            layer: union_area_um2(list(rects), 1)
            for layer, rects in self.layer_rects.items()
        }

    @property
    def bbox_um(self) -> tuple[int, int, int, int]:
        x0 = min(r[0] for rects in self.layer_rects.values() for r in rects)
        y0 = min(r[1] for rects in self.layer_rects.values() for r in rects)
        x1 = max(r[2] for rects in self.layer_rects.values() for r in rects)
        y1 = max(r[3] for rects in self.layer_rects.values() for r in rects)
        return (x0, y0, x1, y1)


def parse_magic_mag(text: str) -> MagicMag:
    """Parse a .mag file's painted rects.

    The ``<< checkpaint >>`` halo rects are Magic's own DRC halo, not
    painted geometry, and are skipped explicitly. The remaining
    sections are the tile-plane fragments of the painted rects: the
    poly rect is split at the transistor channel and the ndiff rect
    around it, so callers must compare per-layer union areas, never
    the raw rect list, against the painted truth.
    """

    tech: str | None = None
    layer_rects: dict[str, list[tuple[int, int, int, int]]] = {}
    current: str | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("tech "):
            tech = line.split(None, 1)[1].strip()
            continue
        if line.startswith("<<") and line.endswith(">>"):
            current = line[2:-2].strip()
            continue
        if line == "<< end >>":
            current = None
            continue
        if line.startswith("rect ") and current is not None:
            if current == "checkpaint":
                continue
            parts = line.split()
            if len(parts) != 5:
                raise ValueError(f"unparsable .mag rect line: {line!r}")
            rect = (
                int(parts[1]),
                int(parts[2]),
                int(parts[3]),
                int(parts[4]),
            )
            layer_rects.setdefault(current, []).append(rect)
    if tech is None:
        raise ValueError(".mag file has no tech line")
    if not layer_rects:
        raise ValueError(".mag file has no painted rects")
    return MagicMag(
        tech=tech,
        layer_rects={layer: tuple(rects) for layer, rects in layer_rects.items()},
    )


# --- .ext parsing ------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MagicExtDevice:
    """One extracted device from the .ext file."""

    kind: str
    subtype: str
    length_lambda: int
    width_lambda: int
    substrate_node: str
    gate_node: str
    source_node: str
    drain_node: str


@dataclass(frozen=True, slots=True)
class MagicExt:
    """A parsed .ext file: nodes plus extracted devices."""

    tech: str
    style: str
    scale: tuple[int, int, int]
    nodes: tuple[str, ...]
    devices: tuple[MagicExtDevice, ...]


def parse_magic_ext(text: str) -> MagicExt:
    """Parse a Magic .ext file.

    Device lines are ``device mosfet <subtype> <x> <y> <area> <perim>
    <L> <W> <substrate> <gate> <gate-x> <gate-y> <source> <source-area>
    <source-perim> <drain> <drain-area> <drain-perim>``; only the
    subtype, L/W and the four node names are asserted downstream, the
    other fields are carried for the record.
    """

    tech: str | None = None
    style: str | None = None
    scale: tuple[int, int, int] | None = None
    nodes: list[str] = []
    devices: list[MagicExtDevice] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        tokens = shlex.split(line)
        if not tokens:
            continue
        if tokens[0] == "tech" and len(tokens) == 2:
            tech = tokens[1]
        elif tokens[0] == "style" and len(tokens) == 2:
            style = tokens[1]
        elif tokens[0] == "scale" and len(tokens) == 4:
            scale = (int(tokens[1]), int(tokens[2]), int(tokens[3]))
        elif tokens[0] == "node" and len(tokens) >= 2:
            nodes.append(tokens[1])
        elif tokens[0] == "device" and len(tokens) >= 19:
            if tokens[1] != "mosfet":
                raise ValueError(f"unexpected .ext device kind: {tokens[1]!r}")
            devices.append(
                MagicExtDevice(
                    kind=tokens[1],
                    subtype=tokens[2],
                    length_lambda=int(tokens[7]),
                    width_lambda=int(tokens[8]),
                    substrate_node=tokens[9],
                    gate_node=tokens[10],
                    source_node=tokens[13],
                    drain_node=tokens[16],
                )
            )
    if tech is None or style is None or scale is None:
        raise ValueError(".ext file is missing its tech/style/scale header")
    return MagicExt(
        tech=tech,
        style=style,
        scale=scale,
        nodes=tuple(nodes),
        devices=tuple(devices),
    )


# --- Log parsing, analysis and gates -----------------------------------------

#: ``Total DRC errors found: 0`` from the DRC summary that
#: ``drc count total`` prints after ``drc catchup`` forces the
#: asynchronous checker to finish. (``drc check`` alone returns before
#: the check completes, and ``drc count`` returns an empty string --
#: the count is only observable as that printed line.)
_DRC_RE = re.compile(r"Total DRC errors found:\s+(\d+)")
_EXTRACT_MARKER = "Extracting magicprobe into magicprobe.ext:"
_GDS_MARKER = "Generating output for cell magicprobe"


def parse_magic_log_numbers(stdout: str) -> int:
    """DRC error count from the run log (exactly one summary line)."""

    matches = _DRC_RE.findall(stdout)
    if len(matches) != 1:
        raise ValueError(
            f"magic log must contain exactly one DRC summary line, found {len(matches)}"
        )
    return int(matches[0])


@dataclass(frozen=True, slots=True)
class MagicAnalysis:
    """Everything recomputed from the run's own output files."""

    drc_errors: int
    gds: MagicGds
    ext: MagicExt
    mag: MagicMag
    extract_marker_present: bool
    gds_marker_present: bool

    @property
    def total_gds_area_um2(self) -> float:
        return self.gds.total_area_um2

    @property
    def layer_area_um2(self) -> dict[int, float]:
        return self.gds.layer_area_um2

    @property
    def fet_count(self) -> int:
        return len(self.ext.devices)

    @property
    def node_count(self) -> int:
        return len(self.ext.nodes)


def analyse_magic_run(
    gds: MagicGds,
    ext: MagicExt,
    mag: MagicMag,
    *,
    drc_errors: int,
    stdout: str,
) -> MagicAnalysis:
    """Assemble the independent re-reads into one analysis."""

    return MagicAnalysis(
        drc_errors=drc_errors,
        gds=gds,
        ext=ext,
        mag=mag,
        extract_marker_present=_EXTRACT_MARKER in stdout,
        gds_marker_present=_GDS_MARKER in stdout,
    )


def gate_results(analysis: MagicAnalysis) -> dict[str, bool]:
    """The 7 gates: DRC, GDS geometry, units, extraction, .mag."""

    gds_pairs = sorted((e.layer, e.bbox_dbu) for e in analysis.gds.elements)
    expected_pairs = sorted((layer, rect) for layer, rect in EXPECTED_GDS_BOUNDARIES)
    layer_areas = analysis.layer_area_um2
    mag_areas = analysis.mag.layer_area_um2
    fet_ok = (
        analysis.fet_count == EXPECTED_FET_COUNT
        and len(analysis.ext.devices) == EXPECTED_FET_COUNT
        and analysis.ext.devices[0].subtype == "nfet"
        and analysis.ext.devices[0].length_lambda == EXPECTED_FET_LENGTH_LAMBDA
        and analysis.ext.devices[0].width_lambda == EXPECTED_FET_WIDTH_LAMBDA
        and analysis.node_count == EXPECTED_NODE_COUNT
        and analysis.ext.devices[0].gate_node == EXPECTED_GATE_NODE
        and analysis.ext.devices[0].substrate_node == EXPECTED_SUBSTRATE_NODE
        and frozenset(
            {
                analysis.ext.devices[0].source_node,
                analysis.ext.devices[0].drain_node,
            }
        )
        == EXPECTED_SOURCE_DRAIN_NODES
    )
    return {
        "drc_errors_is_0": analysis.drc_errors == 0,
        "gds_has_expected_5_boundaries": gds_pairs == expected_pairs,
        "gds_areas_match_predeclared": (
            analysis.gds.boundary_count == len(EXPECTED_GDS_BOUNDARIES)
            and all(
                math.isclose(
                    layer_areas.get(layer, -1.0),
                    expected,
                    rel_tol=GATE_AREA_MAX_REL_ERROR,
                    abs_tol=0.0,
                )
                for layer, expected in EXPECTED_LAYER_AREA_UM2.items()
            )
            and math.isclose(
                analysis.total_gds_area_um2,
                EXPECTED_TOTAL_GDS_AREA_UM2,
                rel_tol=GATE_AREA_MAX_REL_ERROR,
                abs_tol=0.0,
            )
        ),
        "gds_bbox_is_expected": analysis.gds.bbox_um == EXPECTED_GDS_BBOX_UM,
        "gds_units_are_1nm": (
            math.isclose(
                analysis.gds.user_unit_m,
                EXPECTED_GDS_USER_UNIT_M,
                rel_tol=GATE_UNITS_MAX_REL_ERROR,
                abs_tol=0.0,
            )
            and math.isclose(
                analysis.gds.dbu_m,
                EXPECTED_GDS_DBU_M,
                rel_tol=GATE_UNITS_MAX_REL_ERROR,
                abs_tol=0.0,
            )
        ),
        "extraction_is_1_nfet_4x10": fet_ok,
        "mag_repaint_matches": (
            analysis.mag.tech == TECHNOLOGY_NAME
            and set(mag_areas) == set(EXPECTED_MAG_LAYER_AREA_UM2)
            and all(
                mag_areas[layer] == expected
                for layer, expected in EXPECTED_MAG_LAYER_AREA_UM2.items()
            )
            and analysis.mag.bbox_um == EXPECTED_MAG_BBOX_UM
        ),
    }


class MagicInput(BaseModel):
    """Explicit inputs for the fixed one-transistor layout probe."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    magic_version: str = Field(default=MAGIC_VERSION, pattern=r"^8\.3\.709$")
    magic_commit: str = Field(default=MAGIC_COMMIT, min_length=40, max_length=40)
    tarball_sha256: str = Field(
        default=MAGIC_TARBALL_SHA256, min_length=64, max_length=64
    )
    component_name: str = Field(default=COMPONENT_NAME)
    technology: str = Field(default=TECHNOLOGY_NAME)
    flow_tcl: str = Field(default=FLOW_TEXT, min_length=1)
    ndiff_rect_um: tuple[int, int, int, int] = Field(default=NDIFF_RECT_UM)
    poly_rect_um: tuple[int, int, int, int] = Field(default=POLY_RECT_UM)
    metal1_rect_um: tuple[int, int, int, int] = Field(default=METAL1_RECT_UM)
    expected_drc_errors: int = Field(default=0, ge=0)
    expected_fet_length_lambda: int = Field(default=EXPECTED_FET_LENGTH_LAMBDA, gt=0)
    expected_fet_width_lambda: int = Field(default=EXPECTED_FET_WIDTH_LAMBDA, gt=0)
    expected_total_gds_area_um2: float = Field(
        default=EXPECTED_TOTAL_GDS_AREA_UM2, gt=0
    )


class MagicRunAssessment(BaseModel):
    """Strict reading of a ``magic_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.magic-probe-run\.v1$"
    )
    magic_version: str = Field(pattern=r"^8\.3\.709$")
    drc_errors: int = Field(ge=0)
    boundary_count: int = Field(ge=0)
    gds_boundaries: list[list[int]]
    gds_bbox_um: list[float]
    gds_user_unit_m: float = Field(gt=0)
    gds_dbu_m: float = Field(gt=0)
    total_gds_area_um2: float = Field(ge=0)
    layer_area_um2: dict[int, float]
    mag_layer_area_um2: dict[str, float]
    mag_bbox_um: list[int]
    fet_count: int = Field(ge=0)
    fet_length_lambda: int = Field(ge=0)
    fet_width_lambda: int = Field(ge=0)
    fet_gate_node: str
    fet_substrate_node: str
    fet_source_node: str
    fet_drain_node: str
    node_count: int = Field(ge=0)
    gds_sha256: str = Field(min_length=64, max_length=64)
    gds_bytes: int = Field(ge=0)
    mag_sha256: str = Field(min_length=64, max_length=64)
    mag_bytes: int = Field(ge=0)
    ext_sha256: str = Field(min_length=64, max_length=64)
    ext_bytes: int = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> MagicInput:
    """The one predeclared smoke case, from the module-level truth."""

    return MagicInput()


def assess_magic_run(run: dict[str, Any]) -> MagicRunAssessment:
    """Validate a run record and recompute its gates from its numbers.

    The recorded ``all_gates_pass`` flag, the ``gate_results``
    entries, and the recorded areas are never trusted on their own:
    the total GDS area is recomputed from the recorded per-layer
    areas with ``math.fsum`` (the same summation the adapter uses),
    the recorded total must agree with that recomputation, and the
    gates are recomputed from those. A tampered record therefore
    assesses as failed, never as passed. A structurally missing or
    mistyped record raises ``ValueError``.
    """

    try:
        results = run["results"]
        gate_results_record = run["gate_results"]
        raw = MagicRunAssessment.model_validate(
            {
                "schema": run["schema"],
                "magic_version": run["magic_version"],
                "drc_errors": run["drc_errors"],
                "boundary_count": run["boundary_count"],
                "gds_boundaries": [
                    [int(v) for v in item] for item in results["gds_boundaries"]
                ],
                "gds_bbox_um": [float(v) for v in results["gds_bbox_um"]],
                "gds_user_unit_m": float(results["gds_user_unit_m"]),
                "gds_dbu_m": float(results["gds_dbu_m"]),
                "total_gds_area_um2": run["total_gds_area_um2"],
                "layer_area_um2": {
                    int(k): float(v) for k, v in results["layer_area_um2"].items()
                },
                "mag_layer_area_um2": {
                    str(k): float(v) for k, v in results["mag_layer_area_um2"].items()
                },
                "mag_bbox_um": [int(v) for v in results["mag_bbox_um"]],
                "fet_count": results["fet_count"],
                "fet_length_lambda": results["fet_length_lambda"],
                "fet_width_lambda": results["fet_width_lambda"],
                "fet_gate_node": results["fet_gate_node"],
                "fet_substrate_node": results["fet_substrate_node"],
                "fet_source_node": results["fet_source_node"],
                "fet_drain_node": results["fet_drain_node"],
                "node_count": results["node_count"],
                "gds_sha256": run["gds_sha256"],
                "gds_bytes": run["gds_bytes"],
                "mag_sha256": run["mag_sha256"],
                "mag_bytes": run["mag_bytes"],
                "ext_sha256": run["ext_sha256"],
                "ext_bytes": run["ext_bytes"],
                "return_code": results["return_code"],
                "solver_success": results["solver_success"],
                "all_gates_pass": run["all_gates_pass"],
            }
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"magic run record is missing or invalid: {exc}") from exc
    recomputed_total = math.fsum(raw.layer_area_um2.values())
    total_matches = math.isclose(
        raw.total_gds_area_um2, recomputed_total, rel_tol=1e-9, abs_tol=1e-12
    )
    layer_areas_ok = set(raw.layer_area_um2) == set(EXPECTED_LAYER_AREA_UM2) and all(
        math.isclose(
            raw.layer_area_um2[layer],
            expected,
            rel_tol=GATE_AREA_MAX_REL_ERROR,
            abs_tol=0.0,
        )
        for layer, expected in EXPECTED_LAYER_AREA_UM2.items()
    )
    recomputed_gates = {
        "drc_errors_is_0": raw.drc_errors == 0,
        "gds_has_expected_5_boundaries": (
            raw.boundary_count == len(EXPECTED_GDS_BOUNDARIES)
            and sorted((item[0], tuple(item[1:5])) for item in raw.gds_boundaries)
            == sorted((layer, rect) for layer, rect in EXPECTED_GDS_BOUNDARIES)
        ),
        "gds_areas_match_predeclared": (
            layer_areas_ok
            and total_matches
            and math.isclose(
                raw.total_gds_area_um2,
                EXPECTED_TOTAL_GDS_AREA_UM2,
                rel_tol=GATE_AREA_MAX_REL_ERROR,
                abs_tol=0.0,
            )
        ),
        "gds_bbox_is_expected": raw.gds_bbox_um
        == [float(v) for v in EXPECTED_GDS_BBOX_UM],
        "gds_units_are_1nm": (
            math.isclose(
                raw.gds_user_unit_m,
                EXPECTED_GDS_USER_UNIT_M,
                rel_tol=GATE_UNITS_MAX_REL_ERROR,
                abs_tol=0.0,
            )
            and math.isclose(
                raw.gds_dbu_m,
                EXPECTED_GDS_DBU_M,
                rel_tol=GATE_UNITS_MAX_REL_ERROR,
                abs_tol=0.0,
            )
        ),
        "extraction_is_1_nfet_4x10": (
            raw.fet_count == EXPECTED_FET_COUNT
            and raw.fet_length_lambda == EXPECTED_FET_LENGTH_LAMBDA
            and raw.fet_width_lambda == EXPECTED_FET_WIDTH_LAMBDA
            and raw.node_count == EXPECTED_NODE_COUNT
            and raw.fet_gate_node == EXPECTED_GATE_NODE
            and raw.fet_substrate_node == EXPECTED_SUBSTRATE_NODE
            and frozenset({raw.fet_source_node, raw.fet_drain_node})
            == EXPECTED_SOURCE_DRAIN_NODES
        ),
        "mag_repaint_matches": (
            set(raw.mag_layer_area_um2) == set(EXPECTED_MAG_LAYER_AREA_UM2)
            and all(
                raw.mag_layer_area_um2[layer] == expected
                for layer, expected in EXPECTED_MAG_LAYER_AREA_UM2.items()
            )
            and raw.mag_bbox_um == list(EXPECTED_MAG_BBOX_UM)
        ),
    }
    # Every gate is recomputed above from the record's own numbers; a
    # record that claims a wrong bbox, wrong units, a wrong .mag, or a
    # wrong fet node must never assess as passed. ``entries_agree``
    # below enforces that the recorded gates equal the recomputed ones
    # for every gate.
    entries_agree = all(
        gate_results_record.get(key) == value for key, value in recomputed_gates.items()
    )
    truth_ok = (
        raw.magic_version == MAGIC_VERSION
        and raw.return_code == 0
        and raw.solver_success is True
    )
    passes = bool(
        raw.all_gates_pass
        and truth_ok
        and total_matches
        and entries_agree
        and all(recomputed_gates.values())
    )
    return MagicRunAssessment.model_validate(
        {
            "schema": run["schema"],
            "magic_version": raw.magic_version,
            "drc_errors": raw.drc_errors,
            "boundary_count": raw.boundary_count,
            "gds_boundaries": [list(item) for item in raw.gds_boundaries],
            "gds_bbox_um": list(raw.gds_bbox_um),
            "gds_user_unit_m": raw.gds_user_unit_m,
            "gds_dbu_m": raw.gds_dbu_m,
            "total_gds_area_um2": recomputed_total,
            "layer_area_um2": dict(raw.layer_area_um2),
            "mag_layer_area_um2": dict(raw.mag_layer_area_um2),
            "mag_bbox_um": list(raw.mag_bbox_um),
            "fet_count": raw.fet_count,
            "fet_length_lambda": raw.fet_length_lambda,
            "fet_width_lambda": raw.fet_width_lambda,
            "fet_gate_node": raw.fet_gate_node,
            "fet_substrate_node": raw.fet_substrate_node,
            "fet_source_node": raw.fet_source_node,
            "fet_drain_node": raw.fet_drain_node,
            "node_count": raw.node_count,
            "gds_sha256": raw.gds_sha256,
            "gds_bytes": raw.gds_bytes,
            "mag_sha256": raw.mag_sha256,
            "mag_bytes": raw.mag_bytes,
            "ext_sha256": raw.ext_sha256,
            "ext_bytes": raw.ext_bytes,
            "return_code": raw.return_code,
            "solver_success": raw.solver_success,
            "all_gates_pass": passes,
        }
    )


def magic_binary_hashes(executable: str) -> dict[str, str]:
    """Hashes of the launcher plus the engine files under its prefix.

    The discovered executable is the ``bin/magic`` wrapper; the real
    engine is ``lib/magic/tcl/tclmagic.so`` with the ``magicdnull``
    headless stand-in beside it. All three are hashed when the prefix
    layout is present; otherwise only the wrapper itself is hashed.
    """

    exe = Path(executable).absolute()
    hashes = {"wrapper_sha256": hashlib.sha256(exe.read_bytes()).hexdigest()}
    tcl_dir = exe.parent.parent / "lib" / "magic" / "tcl"
    for key, name in (
        ("dnull_sha256", "magicdnull"),
        ("engine_sha256", "tclmagic.so"),
    ):
        candidate = tcl_dir / name
        if candidate.is_file():
            hashes[key] = hashlib.sha256(candidate.read_bytes()).hexdigest()
    return hashes


def _locate_magic(explicit: str | None = None) -> str | None:
    """Locate the ``magic`` executable without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_MAGIC`` (a path or a ``PATH``
    name), ``magic`` on ``PATH``, then the repository ``.tools``
    tree and every ``$HOME/.cache/textlayout-*`` directory. An
    install-prefix directory is accepted too: the isolated install
    lays out as ``$PREFIX/bin/magic``. Returns the path string, or
    ``None`` when nothing is located. The path is made absolute
    WITHOUT resolving symlinks (the #056 lesson): resolving could
    rename a launcher reached through a symlink.
    """

    for value in (
        explicit,
        os.environ.get(MAGIC_ENV_VAR) if explicit is None else None,
    ):
        if not value:
            continue
        candidate = Path(value).expanduser()
        if candidate.is_file():
            return str(candidate.absolute())
        if candidate.is_dir():
            for sub in (
                "bin/magic",
                "magic",
            ):
                sub_candidate = candidate / sub
                if sub_candidate.is_file() and os.access(sub_candidate, os.X_OK):
                    return str(sub_candidate.absolute())
            return None
        resolved = shutil.which(value)
        if resolved:
            return resolved
        return None
    resolved = shutil.which("magic")
    if resolved:
        return resolved
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for pattern in (
            "magic",
            "*/magic",
            "*/bin/magic",
            "*/*/magic",
        ):
            for candidate in sorted(root.glob(pattern)):
                try:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return str(candidate)
                except OSError:
                    continue
    return None


def discover_magic(explicit: str | None = None) -> str | None:
    """Return the discovered ``magic`` path, or ``None``.

    Discovery never installs, downloads, or executes a Magic workload.
    """

    try:
        return _locate_magic(explicit)
    except (OSError, ValueError):
        return None


_VERSION_RE = re.compile(r"(?m)^(\d+\.\d+\.\d+)\s*$")


def magic_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered binary, or None.

    ``magic --version`` prints ``8.3.709`` and exits 0 (the wrapper
    runs the headless stand-in for this query, so no X server and no
    console are involved).
    """

    executable = discover_magic(explicit)
    if executable is None:
        return None
    try:
        completed = subprocess.run(
            [executable, "--version"],
            input="",
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _VERSION_RE.search((completed.stdout or "") + (completed.stderr or ""))
    if match is None:
        return None
    return match.group(1).strip()


def magic_available(explicit: str | None = None) -> bool:
    """True only when the pinned Magic build is discoverable."""

    if discover_magic(explicit) is None:
        return False
    return magic_version(explicit) == MAGIC_VERSION


class MagicAdapter:
    """Typed adapter for the pinned ``magic`` build."""

    name = "magic"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_magic(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return magic_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed one-transistor probe input; no Magic run here.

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
                solver="magic",
                readiness_level=0,
                reason=f"magic probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="magic",
                readiness_level=0,
                reason=f"magic probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / INPUT_FILE
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        (out / FLOW_FILE).write_text(inputs.flow_tcl, encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="magic",
            readiness_level=2,
            reason="magic one-transistor layout+DRC+extraction+GDS probe input prepared; no magic run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "flow": str(out / FLOW_FILE),
            },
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
        """Run the pinned ``magic`` on the prepared Tcl flow and parse its outputs."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="magic",
                readiness_level=prepared.readiness_level,
                reason="Prepared magic run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        # Resolve the output directory: prepare() may have been given a
        # relative path, and every path the child process sees must be
        # anchored at it (a relative flow path would otherwise be
        # resolved against the child's working directory, which IS the
        # output directory).
        out = Path(prepared.output_dir).resolve()
        artifacts = dict(prepared.artifacts)
        input_path = Path(artifacts.get("input", out / INPUT_FILE))
        if not input_path.is_file():
            input_path = out / INPUT_FILE
        try:
            inputs = MagicInput.model_validate_json(input_path.read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="magic",
                readiness_level=prepared.readiness_level,
                reason=f"magic probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        artifacts["input"] = str(input_path.resolve())
        # Resolve the executable once and use that resolved path for
        # probing, execution, and hashing: a bare PATH name or an
        # install-prefix directory must never reach the hash step.
        # The path is made absolute WITHOUT resolving symlinks (the
        # #056 lesson): resolving could rename a launcher reached
        # through a symlink and break its ``$0``-relative lookup.
        exe = discover_magic(executable)
        if exe is not None:
            exe = str(Path(exe).absolute())
        if exe is None or not magic_available(exe):
            return SimulationResult(
                status="skipped",
                solver="magic",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned Magic 8.3.709 is not installed; "
                    "returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        flow_path = out / FLOW_FILE
        if not flow_path.is_file():
            flow_path.write_text(inputs.flow_tcl, encoding="utf-8")
        artifacts["flow"] = str(flow_path.resolve())
        stdout_path = out / STDOUT_FILE
        stderr_path = out / STDERR_FILE
        record_path = out / RUN_RECORD_FILE
        mag_path = out / MAG_FILE
        ext_path = out / EXT_FILE
        gds_path = out / GDS_FILE
        # A re-run must never inherit the previous run's output: remove
        # any stale stdout/stderr, .mag/.ext/.gds, and run record before
        # launching, so a zero-exit launch that prints nothing is
        # reported as failed instead of re-promoting the old tables.
        for stale in (
            stdout_path,
            stderr_path,
            record_path,
            mag_path,
            ext_path,
            gds_path,
        ):
            try:
                stale.unlink()
            except FileNotFoundError:
                pass
        started = time.perf_counter()
        command = (exe, "-dnull", "-noconsole", "-T", TECHNOLOGY_NAME, FLOW_FILE)
        try:
            execution = run_subprocess(
                [exe, "-dnull", "-noconsole", "-T", TECHNOLOGY_NAME, FLOW_FILE],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="magic",
            )
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="magic",
                readiness_level=prepared.readiness_level,
                reason="magic timed out; partial output retained in magic logs.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=command,
            )
        runtime = time.perf_counter() - started
        artifacts["stdout"] = str(execution.stdout_path)
        artifacts["stderr"] = str(execution.stderr_path)
        if execution.returncode != 0:
            return SimulationResult(
                status="failed",
                solver="magic",
                readiness_level=prepared.readiness_level,
                reason=(
                    f"magic exited with return code {execution.returncode}; "
                    "see magic.stdout.txt / magic.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=MAGIC_VERSION,
            )
        try:
            require_artifact(stdout_path, "magic stdout output")
            require_artifact(mag_path, "magic .mag output")
            require_artifact(ext_path, "magic .ext output")
            require_artifact(gds_path, "magic GDS output")
            stdout_bytes = stdout_path.read_bytes()
            mag_bytes = mag_path.read_bytes()
            ext_bytes = ext_path.read_bytes()
            gds_bytes = gds_path.read_bytes()
            stdout = stdout_bytes.decode("utf-8", "replace")
            drc_errors = parse_magic_log_numbers(stdout)
            parsed_gds = parse_magic_gds(gds_bytes)
            parsed_ext = parse_magic_ext(ext_bytes.decode("utf-8", "replace"))
            parsed_mag = parse_magic_mag(mag_bytes.decode("utf-8", "replace"))
            analysis = analyse_magic_run(
                parsed_gds,
                parsed_ext,
                parsed_mag,
                drc_errors=drc_errors,
                stdout=stdout,
            )
            if not analysis.extract_marker_present:
                raise ValueError("magic log has no extraction marker")
            if not analysis.gds_marker_present:
                raise ValueError("magic log has no GDS write marker")
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="magic",
                readiness_level=prepared.readiness_level,
                reason=f"magic output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=MAGIC_VERSION,
            )
        gates = gate_results(analysis)
        all_pass = all(gates.values())
        binary_hashes = magic_binary_hashes(exe)
        device = analysis.ext.devices[0] if analysis.ext.devices else None
        record = {
            "schema": "textlayout.magic-probe-run.v1",
            "engine": (
                "Magic 8.3.709 MagicProbe: one-transistor cell "
                "(ndiff (0,0)-(20,10), poly (8,-5)-(12,15) crossing it, "
                "metal1 (30,0)-(50,10)) in the scmos lambda=1.0(gen) "
                "technology, painted in batch Tcl mode (magic -dnull "
                "-noconsole -T scmos flow.tcl), then save / drc check + "
                "drc catchup / extract / gds write; the GDS, .mag and "
                ".ext are re-read with stdlib-only parsers and the DRC "
                "count, GDS geometry, extracted fet and .mag union areas "
                "are recomputed from them"
            ),
            "producer": "textlayout.solvers.magic_adapter.MagicAdapter.execute",
            "magic_version": MAGIC_VERSION,
            "magic_commit": MAGIC_COMMIT,
            "magic_tarball_sha256": MAGIC_TARBALL_SHA256,
            "magic_binary_hashes": binary_hashes,
            "magic_binary": exe,
            "magic_binary_file": exe,
            "component_name": COMPONENT_NAME,
            "technology": TECHNOLOGY_NAME,
            "flow_file": FLOW_FILE,
            "mag_file": MAG_FILE,
            "ext_file": EXT_FILE,
            "gds_file": GDS_FILE,
            "stdout_file": STDOUT_FILE,
            "drc_errors": analysis.drc_errors,
            "boundary_count": analysis.gds.boundary_count,
            "total_gds_area_um2": analysis.total_gds_area_um2,
            "gds_sha256": hashlib.sha256(gds_bytes).hexdigest(),
            "gds_bytes": len(gds_bytes),
            "mag_sha256": hashlib.sha256(mag_bytes).hexdigest(),
            "mag_bytes": len(mag_bytes),
            "ext_sha256": hashlib.sha256(ext_bytes).hexdigest(),
            "ext_bytes": len(ext_bytes),
            "stdout_sha256": hashlib.sha256(stdout_bytes).hexdigest(),
            "stdout_bytes": len(stdout_bytes),
            "results": {
                "layer_area_um2": {
                    str(layer): area
                    for layer, area in sorted(analysis.layer_area_um2.items())
                },
                "gds_boundaries": [
                    [e.layer, *e.bbox_dbu]
                    for e in sorted(analysis.gds.elements, key=lambda e: e.layer)
                ],
                "gds_bbox_um": list(analysis.gds.bbox_um),
                "gds_user_unit_m": analysis.gds.user_unit_m,
                "gds_dbu_m": analysis.gds.dbu_m,
                "fet_count": analysis.fet_count,
                "fet_length_lambda": device.length_lambda if device else 0,
                "fet_width_lambda": device.width_lambda if device else 0,
                "fet_subtype": device.subtype if device else None,
                "fet_gate_node": device.gate_node if device else None,
                "fet_substrate_node": device.substrate_node if device else None,
                "fet_source_node": device.source_node if device else None,
                "fet_drain_node": device.drain_node if device else None,
                "node_count": analysis.node_count,
                "node_names": list(analysis.ext.nodes),
                "ext_style": analysis.ext.style,
                "ext_scale": list(analysis.ext.scale),
                "mag_layer_area_um2": dict(analysis.mag.layer_area_um2),
                "mag_bbox_um": list(analysis.mag.bbox_um),
                "extract_marker_present": analysis.extract_marker_present,
                "gds_marker_present": analysis.gds_marker_present,
                "return_code": execution.returncode,
                "solver_success": execution.returncode == 0,
                "runtime_seconds": runtime,
            },
            "gates": {
                "area_max_rel_error": GATE_AREA_MAX_REL_ERROR,
                "units_max_rel_error": GATE_UNITS_MAX_REL_ERROR,
                "note": (
                    "observed values on the pinned build on Linux are "
                    "DRC 0 errors, 5 GDS boundaries, total GDS area "
                    "1416.0 um2, bbox (-5,-5)-(50,15) um, UNITS (1e-3 m, "
                    "1e-9 m), 1 nfet 4 x 10 lambda with 4 nodes; the "
                    "gates sit at exact recomputation while still "
                    "rejecting a wrong flow, case, or install."
                ),
            },
            "gate_results": gates,
            "all_gates_pass": all_pass,
            "input_file_hashes": {
                INPUT_FILE: hashlib.sha256(
                    Path(artifacts["input"]).read_bytes()
                ).hexdigest(),
                FLOW_FILE: hashlib.sha256(
                    Path(artifacts["flow"]).read_bytes()
                ).hexdigest(),
            },
            "output_file_hashes": {
                MAG_FILE: hashlib.sha256(mag_bytes).hexdigest(),
                EXT_FILE: hashlib.sha256(ext_bytes).hexdigest(),
                GDS_FILE: hashlib.sha256(gds_bytes).hexdigest(),
                STDOUT_FILE: hashlib.sha256(stdout_bytes).hexdigest(),
            },
        }
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        artifacts["run_record"] = str(record_path)
        artifacts["output_mag"] = str(mag_path)
        artifacts["output_ext"] = str(ext_path)
        artifacts["output_gds"] = str(gds_path)
        artifacts["output_stdout"] = str(stdout_path)
        quantities: dict[str, Any] = {
            "drc_errors": analysis.drc_errors,
            "boundary_count": analysis.gds.boundary_count,
            "total_gds_area_um2": analysis.total_gds_area_um2,
            "layer_area_um2": {
                str(layer): area
                for layer, area in sorted(analysis.layer_area_um2.items())
            },
            "gds_bbox_um": list(analysis.gds.bbox_um),
            "fet_count": analysis.fet_count,
            "fet_length_lambda": device.length_lambda if device else 0,
            "fet_width_lambda": device.width_lambda if device else 0,
            "node_count": analysis.node_count,
            "mag_layer_area_um2": dict(analysis.mag.layer_area_um2),
            "gds_sha256": hashlib.sha256(gds_bytes).hexdigest(),
            "gds_bytes": len(gds_bytes),
            "mag_sha256": hashlib.sha256(mag_bytes).hexdigest(),
            "mag_bytes": len(mag_bytes),
            "ext_sha256": hashlib.sha256(ext_bytes).hexdigest(),
            "ext_bytes": len(ext_bytes),
            "stdout_sha256": hashlib.sha256(stdout_bytes).hexdigest(),
            "stdout_bytes": len(stdout_bytes),
            "all_gates_pass": all_pass,
        }
        return SimulationResult(
            status="executed",
            solver="magic",
            readiness_level=4 if all_pass else 3,
            reason=(
                "Magic 8.3.709 one-transistor layout+DRC+extraction+GDS probe executed; "
                "the GDS-recomputed geometry, the extracted 4 x 10 nfet and the .mag "
                "union areas agree with the predeclared painted truth and the scmos "
                "tech file's derived-layer rules within the gates, with 0 DRC errors."
                if all_pass
                else "Magic 8.3.709 one-transistor layout+DRC+extraction+GDS probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                analysis.total_gds_area_um2,
                EXPECTED_TOTAL_GDS_AREA_UM2,
                GATE_AREA_TOLERANCE_PCT,
                "total GDS area recomputed from the GDS vs the predeclared painted geometry plus the tech file's derived-layer rules",
            ),
            warnings=(
                (
                    "Fixed one-transistor layout+DRC+extraction+GDS probe only; not a routed, "
                    "LVS, CIF, GUI, or full-toolkit claim."
                ),
            ),
            command=execution.command,
            return_code=execution.returncode,
            runtime_seconds=runtime,
            solver_version=f"Magic {MAGIC_VERSION}",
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

    def parse(self, output: Path) -> MagicRunAssessment:
        """Read a ``magic_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"magic run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise TypeError("magic run record is not a JSON object")
        return assess_magic_run(record)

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
        total = quantities.get("total_gds_area_um2")
        # Recompute the error from the extracted value itself: the
        # target comparison is a stale record of the run, so trusting
        # its error_pct would let a tampered area stay verified.
        if (
            isinstance(total, (int, float))
            and math.isfinite(total)
            and EXPECTED_TOTAL_GDS_AREA_UM2 != 0
        ):
            error_pct: float | None = (
                rel_err(float(total), EXPECTED_TOTAL_GDS_AREA_UM2) * 100.0
            )
        else:
            error_pct = None
        return QuantityEvidence(
            quantity=(
                "total GDS area recomputed from the GDS vs the predeclared "
                "painted geometry plus the tech file's derived-layer rules"
            ),
            target_value=EXPECTED_TOTAL_GDS_AREA_UM2,
            target_unit="um2",
            extracted_value=(total if isinstance(total, (int, float)) else None),
            extracted_unit="um2",
            error_percent=error_pct,
            tolerance_percent=GATE_AREA_TOLERANCE_PCT,
            status=status,
            solver=f"Magic {MAGIC_VERSION}",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [result.artifacts["flow"]] if "flow" in result.artifacts else []
            ),
            output_files=(
                [result.artifacts["output_gds"]]
                if "output_gds" in result.artifacts
                else []
            ),
            parser="textlayout.solvers.magic_adapter.MagicAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        The mutable ``all_gates_pass`` summary flag is never trusted on
        its own: verification also requires an in-tolerance target
        comparison and a ``QuantityEvidence`` that the shared evidence
        contract accepts -- which in turn requires a finite extracted
        total GDS area and existing non-empty solver output on disk.
        Deleting the GDS output after execution therefore un-verifies
        the run.
        """

        if result.solver != "magic" or result.status != "executed":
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

        The claim is explicit: the pinned ``Magic`` build (``8.3.709``,
        commit ``6ca126a72484ac58d1a7116fe5a32ce162b9a15c``)
        one-transistor layout+DRC+extraction+GDS probe (ndiff
        (0,0)-(20,10), poly (8,-5)-(12,15), metal1 (30,0)-(50,10) in
        the scmos lambda=1.0(gen) technology) produces a GDS whose
        recomputed total area (1416.0 um^2), boundary set (5), bbox
        ((-5,-5)-(50,15) um) and units (1e-3 m user, 1e-9 m dbu) agree
        with the predeclared painted geometry plus the tech file's
        derived-layer rules, an extracted 4 x 10 lambda nfet with 4
        nodes, .mag union areas (metal1 200, polysilicon 40,
        ndiffusion 160, ntransistor 40 um^2), and 0 DRC errors, all
        within the stated gates. No routing, LVS, CIF, GUI, or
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
        quantity_evidence = None
        if status is EvidenceStatus.PHYSICS_VERIFIED:
            quantity_evidence = self._quantity_evidence(result, status).model_dump(
                mode="json"
            )
        return {
            "schema": "textlayout.magic-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "magic",
            "required_magic_version": MAGIC_VERSION,
            "magic_version": MAGIC_VERSION,
            "magic_commit": MAGIC_COMMIT,
            "magic_tarball_sha256": MAGIC_TARBALL_SHA256,
            "source_pin": MAGIC_COMMIT,
            "quantity": (
                "total GDS area recomputed from the GDS vs the predeclared "
                "painted geometry plus the tech file's derived-layer rules, "
                "with the DRC count, the extracted fet and the .mag union "
                "areas vs the predeclared probe truth"
            ),
            "gates": {
                "area_max_rel_error": GATE_AREA_MAX_REL_ERROR,
                "units_max_rel_error": GATE_UNITS_MAX_REL_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.magic_adapter.MagicAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "COMPONENT_NAME",
    "DBU_PER_UM",
    "EXT_FILE",
    "EXPECTED_FET_LENGTH_LAMBDA",
    "EXPECTED_FET_WIDTH_LAMBDA",
    "EXPECTED_GDS_BBOX_UM",
    "EXPECTED_GDS_BOUNDARIES",
    "EXPECTED_LAYER_AREA_UM2",
    "EXPECTED_MAG_BBOX_UM",
    "EXPECTED_MAG_LAYER_AREA_UM2",
    "EXPECTED_NODE_COUNT",
    "EXPECTED_TOTAL_GDS_AREA_UM2",
    "FLOW_FILE",
    "FLOW_TEXT",
    "GATE_AREA_MAX_REL_ERROR",
    "GATE_AREA_TOLERANCE_PCT",
    "GATE_UNITS_MAX_REL_ERROR",
    "GDS_FILE",
    "INPUT_FILE",
    "MAGIC_CACHE_DIRNAME",
    "MAGIC_COMMIT",
    "MAGIC_COMMIT_DATE",
    "MAGIC_DNULL_BYTES",
    "MAGIC_DNULL_SHA256",
    "MAGIC_ENGINE_BYTES",
    "MAGIC_ENGINE_SHA256",
    "MAGIC_ENV_VAR",
    "MAGIC_LICENSE",
    "MAGIC_RELEASE_TAG",
    "MAGIC_TARBALL_BYTES",
    "MAGIC_TARBALL_SHA256",
    "MAGIC_VERSION",
    "MAGIC_WRAPPER_BYTES",
    "MAGIC_WRAPPER_SHA256",
    "MAG_FILE",
    "METAL1_RECT_UM",
    "NDIFF_RECT_UM",
    "POLY_RECT_UM",
    "RUN_RECORD_FILE",
    "STDERR_FILE",
    "STDOUT_FILE",
    "TECHNOLOGY_NAME",
    "MagicAdapter",
    "MagicAnalysis",
    "MagicExt",
    "MagicExtDevice",
    "MagicGds",
    "MagicGdsElement",
    "MagicInput",
    "MagicMag",
    "MagicRunAssessment",
    "analyse_magic_run",
    "assess_magic_run",
    "decode_gds_real",
    "default_input",
    "discover_magic",
    "gate_results",
    "magic_available",
    "magic_binary_hashes",
    "magic_version",
    "parse_magic_ext",
    "parse_magic_gds",
    "parse_magic_log_numbers",
    "parse_magic_mag",
    "rel_err",
    "union_area_um2",
]
