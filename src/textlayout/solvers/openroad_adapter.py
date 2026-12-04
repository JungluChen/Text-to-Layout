"""Typed OpenROAD adapter: minimal floorplan + placement probe on the pinned build.

OpenROAD (``github.com/The-OpenROAD-Project/OpenROAD``, the OpenROAD
Project's RTL-to-GDS application) is a digital place-and-route engine:
it reads a technology LEF, a cell LEF and synthesized Verilog, then
floorplans, places pins, globally places and legalizes the instances
and writes the placed DEF back out. It is pillar 7's first item and a
genuinely distinct engine from every completed item: no earlier item
runs a digital PnR flow (OpenLane #062 will *drive* OpenROAD as one of
its stages, Magic #063 is an interactive layout editor, Netgen #064
is an LVS netlist comparer -- this item covers OpenROAD's own
``openroad`` binary and its own Tcl flow, not a wrapper around it).

The pinned build is the Precision Innovations prebuilt ``.deb`` of
OpenROAD ``2.0-17598-ga008522d8`` (release ``2024-12-14``, source
commit ``a008522d88b669ac4c985609533cf5a3d2649222``, 2024-12-11),
BSD-3-Clause, installed into an isolated prefix
(``$HOME/.cache/textlayout-openroad``) by extracting the ``.deb`` plus
nine pinned Ubuntu 22.04 (jammy) runtime ``.deb`` files into the
prefix only -- no system install, no sudo; see
``docs/integrations/openroad.md`` and
``docs/integrations/plugins/061-openroad.json`` for the full review.
The binary needs ``LD_LIBRARY_PATH`` at run time (its Qt5 / Python
3.10 / OR-Tools libraries live in the prefix); the adapter sets it
around the subprocess call and restores it after, following the
xschem precedent (``run_subprocess`` takes no ``env``).

The bounded scope is the one deterministic probe that can be executed
on this machine and checked against predeclared truth with an
independent re-read: a two-buffer chain (``BUF_X1 u1, u2``) in a
200 x 200 um die with a 180 x 180 um core, run through OpenROAD's
own Tcl flow (``read_lef`` / ``read_verilog`` / ``link_design`` /
``initialize_floorplan`` / ``make_tracks`` / ``place_pins`` /
``global_placement`` / ``detailed_placement`` / ``check_placement`` /
``write_def``). The produced DEF is re-read with a stdlib-only DEF
parser, and every number below is recomputed from that DEF -- not
from OpenROAD's log:

* Die area: the DEF ``DIEAREA`` is (0 0) (200000 200000) at
  1000 dbu/um, so exactly 200 x 200 = 40000 um^2.
* Core area: the 18 ``ROW`` lines span (10000 10000) to
  (190000 190000), so exactly 180 x 180 = 32400 um^2.
* Placed cells: 2 instances of ``BUF_X1`` (2.0 x 10.0 um each),
  both ``PLACED`` inside the core, non-overlapping, total cell
  area 40 um^2, utilization 40 / 32400 = 0.12345679...%.
* Pin geometry: each cell pin centre is the LEF ``RECT`` centre
  offset by the instance origin (``A`` at (0.75, 5.0) um, ``Y`` at
  (1.25, 5.0) um relative to the cell origin, both orientations
  ``N``); each top-level pin centre is its DEF ``PORT`` rect centre
  offset by its ``PLACED`` position. The half-perimeter wirelength
  (HPWL) of each net is the bounding box of its pin centres.
* The independent check: the adapter's total HPWL recomputed from
  the DEF is 37.0 um, exactly the legalized HPWL OpenROAD's own
  detailed placer reports in the run log (``legalized HPWL 37.0 u``),
  and the adapter's utilization (0.12345679...%) agrees with the
  log's ``Util: 0.123 %`` to the log's printed precision.

Observed on the pinned build on Linux: return code 0, DEF
byte-identical on a repeat run, all 7 gates pass. ``write_gds`` is
NOT part of this probe: the pinned prebuilt binary has no
``write_gds`` command (``invalid command name "write_gds"``), so GDS
output, routing, CTS, timing, DRC/LVS, GUI, and any full-toolkit
claim are out of scope; see ``remaining_scope``.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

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

OPENROAD_SOURCE = "https://github.com/The-OpenROAD-Project/OpenROAD"
OPENROAD_HOMEPAGE = "https://openroad.readthedocs.io/en/latest/"
OPENROAD_LICENSE = "BSD-3-Clause"
OPENROAD_ENV_VAR = "TEXTLAYOUT_OPENROAD"
OPENROAD_CACHE_DIRNAME = "textlayout-openroad"
#: Pinned build: Precision Innovations prebuilt .deb, release
#: 2024-12-14, of OpenROAD 2.0-17598-ga008522d8 (source commit
#: a008522d88b669ac4c985609533cf5a3d2649222, 2024-12-11). ``openroad
#: -version`` prints ``v2.0-17598-ga008522d8 `` (trailing space).
OPENROAD_VERSION = "2.0-17598-ga008522d8"
OPENROAD_COMMIT = "a008522d88b669ac4c985609533cf5a3d2649222"
OPENROAD_COMMIT_DATE = "2024-12-11"
OPENROAD_RELEASE_TAG = "2024-12-14"
OPENROAD_DEB_NAME = "openroad_2.0-17598-ga008522d8_amd64-ubuntu-22.04.deb"
OPENROAD_DEB_URL = (
    "https://github.com/Precision-Innovations/OpenROAD/releases/download/"
    "2024-12-14/" + OPENROAD_DEB_NAME
)
OPENROAD_DEB_SHA256 = (
    "40ed178396b0276a5d5dfbbe695c9de9aac9088157a6655be02b39a0cef07207"
)
OPENROAD_DEB_BYTES = 56971996
OPENROAD_BINARY_SHA256 = (
    "93fe61454a52b927602fd6c798c4402214c19e80e7d614636345f0f427ea2f46"
)
OPENROAD_BINARY_BYTES = 83704232

#: Fixed smoke case: the two-buffer chain (``OpenroadProbe``).
COMPONENT_NAME = "OpenroadProbe"
TECH_LEF_FILE = "tech.lef"
CELL_LEF_FILE = "cells.lef"
VERILOG_FILE = "top.v"
FLOW_FILE = "flow.tcl"
DEF_FILE = "out.def"
RUN_RECORD_FILE = "openroad_run.json"
INPUT_FILE = "openroad_smoke_input.json"
STDOUT_FILE = "openroad.stdout.txt"
STDERR_FILE = "openroad.stderr.txt"
#: Floorplan truth (um): die 200 x 200, core 10..190 in both axes.
DIE_AREA_UM = (0.0, 0.0, 200.0, 200.0)
CORE_AREA_UM = (10.0, 10.0, 190.0, 190.0)
DIE_AREA_UM2 = 40000.0
CORE_AREA_UM2 = 32400.0
DBU_PER_UM = 1000
CELL_NAME = "BUF_X1"
CELL_WIDTH_UM = 2.0
CELL_HEIGHT_UM = 10.0
EXPECTED_COMPONENT_COUNT = 2
EXPECTED_ROW_COUNT = 18
EXPECTED_NET_COUNT = 3
EXPECTED_PIN_COUNT = 2
#: Cell-pin centres (um) relative to the cell origin, from the LEF
#: RECTs: A is (0.5..1.0, 4.0..6.0), Y is (1.0..1.5, 4.0..6.0).
PIN_CENTRE_UM: dict[str, tuple[float, float]] = {
    "A": (0.75, 5.0),
    "Y": (1.25, 5.0),
}
#: Gates: the DEF-recomputed total HPWL must equal the legalized HPWL
#: OpenROAD's own detailed placer reports in the run log (1e-9
#: relative; observed exactly 37.0 um on both sides), the total HPWL
#: must be positive and inside the core's Manhattan bound
#: 2 * (180 + 180) = 720 um, and the DEF-recomputed utilization must
#: equal the predeclared 40 / 32400 fraction (1e-9 relative) and agree
#: with the log's printed ``Util: 0.123 %`` to 5e-4 percentage points
#: (the log prints three decimals).
GATE_HPWL_MAX_REL_ERROR = 1e-9
GATE_HPWL_TOLERANCE_PCT = GATE_HPWL_MAX_REL_ERROR * 100.0
GATE_HPWL_MAX_UM = 720.0
GATE_UTIL_MAX_REL_ERROR = 1e-9
GATE_UTIL_LOG_MAX_ABS_ERROR_PCT = 5e-4
EXPECTED_CELL_AREA_UM2 = 40.0
EXPECTED_UTIL_FRACTION = EXPECTED_CELL_AREA_UM2 / CORE_AREA_UM2

TECH_LEF_TEXT = """VERSION 5.8 ;
BUSBITCHARS "[]" ;
DIVIDERCHAR "/" ;
UNITS
  DATABASE MICRONS 1000 ;
END UNITS
MANUFACTURINGGRID 0.005 ;
LAYER metal1
  TYPE ROUTING ;
  DIRECTION HORIZONTAL ;
  PITCH 2.0 ;
  WIDTH 1.0 ;
  SPACING 1.0 ;
END metal1
LAYER metal2
  TYPE ROUTING ;
  DIRECTION VERTICAL ;
  PITCH 2.0 ;
  WIDTH 1.0 ;
  SPACING 1.0 ;
END metal2
SITE core
  CLASS CORE ;
  SIZE 1.0 BY 10.0 ;
END core
END LIBRARY
"""

CELL_LEF_TEXT = """VERSION 5.8 ;
BUSBITCHARS "[]" ;
DIVIDERCHAR "/" ;
UNITS
  DATABASE MICRONS 1000 ;
END UNITS
SITE core
  CLASS CORE ;
  SIZE 1.0 BY 10.0 ;
END core
MACRO BUF_X1
  CLASS CORE ;
  FOREIGN BUF_X1 ;
  SITE core ;
  ORIGIN 0 0 ;
  SIZE 2.0 BY 10.0 ;
  SYMMETRY X Y ;
  PIN A
    DIRECTION INPUT ;
    USE SIGNAL ;
    PORT
      LAYER metal1 ;
        RECT 0.5 4.0 1.0 6.0 ;
    END
  END A
  PIN Y
    DIRECTION OUTPUT ;
    USE SIGNAL ;
    PORT
      LAYER metal1 ;
        RECT 1.0 4.0 1.5 6.0 ;
    END
  END Y
END BUF_X1
END LIBRARY
"""

VERILOG_TEXT = """module top(a, y);
  input a;
  output y;
  wire n1;
  BUF_X1 u1 (.A(a), .Y(n1));
  BUF_X1 u2 (.A(n1), .Y(y));
endmodule
"""

FLOW_TEXT = """read_lef tech.lef
read_lef cells.lef
read_verilog top.v
link_design top
initialize_floorplan -die_area "0 0 200 200" -core_area "10 10 190 190" -site core
make_tracks
place_pins -hor_layers metal1 -ver_layers metal2
global_placement -density 0.5
detailed_placement
check_placement -verbose
write_def out.def
"""


def rel_err(value: float, exact: float) -> float:
    """Relative error of ``value`` against a nonzero ``exact`` value."""

    return abs(value - exact) / abs(exact)


def _fmt(value: float) -> str:
    """Shortest stable rendering used in failure messages."""

    return f"{value:.6g}"


@dataclass(frozen=True, slots=True)
class OpenroadDefComponent:
    """One placed instance from the DEF ``COMPONENTS`` section."""

    name: str
    master: str
    x_dbu: int
    y_dbu: int
    orient: str

    @property
    def x_um(self) -> float:
        return self.x_dbu / DBU_PER_UM

    @property
    def y_um(self) -> float:
        return self.y_dbu / DBU_PER_UM


@dataclass(frozen=True, slots=True)
class OpenroadDefPin:
    """One top-level pin from the DEF ``PINS`` section."""

    name: str
    x_dbu: int
    y_dbu: int
    rect_dbu: tuple[int, int, int, int]

    @property
    def centre_um(self) -> tuple[float, float]:
        x0, y0, x1, y1 = self.rect_dbu
        return (
            (self.x_dbu + (x0 + x1) / 2.0) / DBU_PER_UM,
            (self.y_dbu + (y0 + y1) / 2.0) / DBU_PER_UM,
        )


@dataclass(frozen=True, slots=True)
class OpenroadDef:
    """A parsed placed DEF (die, rows, components, pins, nets)."""

    dbu_per_um: int
    die_dbu: tuple[int, int, int, int]
    row_count: int
    core_dbu: tuple[int, int, int, int]
    components: tuple[OpenroadDefComponent, ...]
    pins: tuple[OpenroadDefPin, ...]
    nets: dict[str, tuple[str, ...]]

    @property
    def die_area_um2(self) -> float:
        x0, y0, x1, y1 = self.die_dbu
        return (x1 - x0) * (y1 - y0) / (self.dbu_per_um * self.dbu_per_um)

    @property
    def core_area_um2(self) -> float:
        x0, y0, x1, y1 = self.core_dbu
        return (x1 - x0) * (y1 - y0) / (self.dbu_per_um * self.dbu_per_um)

    @property
    def cell_area_um2(self) -> float:
        return math.fsum(
            CELL_WIDTH_UM * CELL_HEIGHT_UM for _ in self.components
        )

    @property
    def utilization_fraction(self) -> float:
        return self.cell_area_um2 / self.core_area_um2

    def pin_centre_um(self, endpoint: str) -> tuple[float, float]:
        """Centre of a net endpoint (``u1 A``, ``PIN a``) in um.

        Cell pins use the LEF RECT centre offset by the instance
        origin (orientation must be ``N`` -- the fixed probe only
        places ``N``); top-level pins use the DEF PORT rect centre
        offset by the pin's PLACED position.
        """

        fields = endpoint.split()
        if len(fields) == 2 and fields[0] == "PIN":
            for pin in self.pins:
                if pin.name == fields[1]:
                    return pin.centre_um
            raise ValueError(f"DEF net endpoint references unknown pin: {endpoint!r}")
        if len(fields) == 2:
            inst_name, pin_name = fields
            if pin_name not in PIN_CENTRE_UM:
                raise ValueError(f"DEF net endpoint references unknown cell pin: {endpoint!r}")
            for comp in self.components:
                if comp.name == inst_name:
                    if comp.orient != "N":
                        raise ValueError(
                            f"instance {inst_name} has orientation {comp.orient!r}, "
                            "only N is supported by this probe"
                        )
                    cx, cy = PIN_CENTRE_UM[pin_name]
                    return (comp.x_um + cx, comp.y_um + cy)
            raise ValueError(f"DEF net endpoint references unknown instance: {endpoint!r}")
        raise ValueError(f"unparsable DEF net endpoint: {endpoint!r}")

    def net_hpwl_um(self, net: str) -> float:
        """Half-perimeter wirelength of one net from its pin centres."""

        endpoints = self.nets[net]
        if len(endpoints) < 2:
            raise ValueError(f"DEF net {net!r} has fewer than 2 endpoints")
        centres = [self.pin_centre_um(e) for e in endpoints]
        xs = [c[0] for c in centres]
        ys = [c[1] for c in centres]
        return (max(xs) - min(xs)) + (max(ys) - min(ys))

    def total_hpwl_um(self) -> float:
        """Total HPWL over all nets, summed with ``math.fsum``."""

        return math.fsum(self.net_hpwl_um(net) for net in self.nets)


def _section_text(text: str, name: str) -> str:
    """Body of a DEF section (``COMPONENTS`` .. ``END COMPONENTS``)."""

    pattern = re.compile(
        rf"^{name}\b.*?^END {name}\b", re.MULTILINE | re.DOTALL
    )
    match = pattern.search(text)
    if match is None:
        raise ValueError(f"DEF has no {name} section")
    return match.group(0)


def parse_openroad_def(data: bytes) -> OpenroadDef:
    """Parse the placed DEF OpenROAD writes with ``write_def``.

    Strict stdlib-only parse: the units must be 1000 dbu/um, the
    die and the row span must be present, every component must be
    ``PLACED`` with a known master, every top-level pin must carry a
    ``PORT`` rect and a ``PLACED`` position, and every net endpoint
    must resolve to a known instance pin or top-level pin. Raises
    ``ValueError`` on anything else.
    """

    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"openroad DEF is not UTF-8 text: {exc}") from exc
    units = re.search(r"UNITS\s+DISTANCE\s+MICRONS\s+(\d+)\s*;", text)
    if units is None:
        raise ValueError("DEF has no UNITS DISTANCE MICRONS statement")
    dbu_per_um = int(units.group(1))
    if dbu_per_um != DBU_PER_UM:
        raise ValueError(f"DEF uses {dbu_per_um} dbu/um, expected {DBU_PER_UM}")
    die = re.search(
        r"DIEAREA\s*\(\s*(-?\d+)\s+(-?\d+)\s*\)\s*\(\s*(-?\d+)\s+(-?\d+)\s*\)",
        text,
    )
    if die is None:
        raise ValueError("DEF has no DIEAREA statement")
    die_dbu = (
        int(die.group(1)),
        int(die.group(2)),
        int(die.group(3)),
        int(die.group(4)),
    )
    rows = re.findall(
        r"^ROW\s+\S+\s+\S+\s+(-?\d+)\s+(-?\d+)\s+\S+\s+DO\s+(\d+)\s+BY\s+1\s+STEP\s+(\d+)\s+0\s*;",
        text,
        re.MULTILINE,
    )
    if not rows:
        raise ValueError("DEF has no ROW statements")
    row_xs = [int(r[0]) for r in rows]
    row_ys = [int(r[1]) for r in rows]
    row_height = 0
    row_x1 = 0
    for _, _, count, step in rows:
        row_x1 = max(row_x1, int(count) * int(step))
    # Row height is the core's row pitch: the distance between the
    # first two distinct row origins (all rows share one height here).
    distinct_ys = sorted(set(row_ys))
    if len(distinct_ys) > 1:
        row_height = distinct_ys[1] - distinct_ys[0]
    else:
        row_height = 10000
    core_dbu = (
        min(row_xs),
        min(row_ys),
        min(row_xs) + row_x1,
        max(row_ys) + row_height,
    )
    components: list[OpenroadDefComponent] = []
    comp_section = _section_text(text, "COMPONENTS")
    for match in re.finditer(
        r"-\s+(\S+)\s+(\S+)\s+\+\s+PLACED\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)\s+(\S+)\s*;",
        comp_section,
    ):
        name, master, x, y, orient = match.groups()
        if master != CELL_NAME:
            raise ValueError(f"DEF component {name!r} has unexpected master {master!r}")
        if orient != "N":
            raise ValueError(
                f"DEF component {name!r} has unexpected orientation {orient!r}"
            )
        components.append(
            OpenroadDefComponent(name, master, int(x), int(y), orient)
        )
    if not components:
        raise ValueError("DEF COMPONENTS section has no PLACED components")
    pins: list[OpenroadDefPin] = []
    pin_section = _section_text(text, "PINS")
    for match in re.finditer(
        r"-\s+(\S+)\s+\+\s+NET\s+\S+\s+.*?\+\s+PORT\s+"
        r"\+\s+LAYER\s+\S+\s+"
        r"\(\s*(-?\d+)\s+(-?\d+)\s*\)\s*\(\s*(-?\d+)\s+(-?\d+)\s*\)\s+"
        r"\+\s+PLACED\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)\s+\S+\s*;",
        pin_section,
        re.DOTALL,
    ):
        name, x0, y0, x1, y1, x, y = match.groups()
        pins.append(
            OpenroadDefPin(
                name, int(x), int(y), (int(x0), int(y0), int(x1), int(y1))
            )
        )
    if not pins:
        raise ValueError("DEF PINS section has no PLACED pins with PORT rects")
    nets: dict[str, tuple[str, ...]] = {}
    net_section = _section_text(text, "NETS")
    for match in re.finditer(
        r"-\s+(\S+)\s+(.*?)\s*\+\s+USE\s+SIGNAL\s*;", net_section, re.DOTALL
    ):
        net_name, body = match.groups()
        endpoints = tuple(
            inner.strip()
            for inner in re.findall(r"\(\s*([^()]+?)\s*\)", body)
        )
        if not endpoints:
            raise ValueError(f"DEF net {net_name!r} has no endpoints")
        nets[net_name] = endpoints
    if not nets:
        raise ValueError("DEF NETS section has no nets")
    return OpenroadDef(
        dbu_per_um=dbu_per_um,
        die_dbu=die_dbu,
        row_count=len(rows),
        core_dbu=core_dbu,
        components=tuple(components),
        pins=tuple(pins),
        nets=nets,
    )


@dataclass(frozen=True, slots=True)
class OpenroadDefAnalysis:
    """Geometry recomputed from the DEF, plus the log's own numbers."""

    die_area_um2: float
    core_area_um2: float
    component_count: int
    row_count: int
    net_count: int
    pin_count: int
    cell_area_um2: float
    utilization_fraction: float
    net_hpwl_um: dict[str, float]
    total_hpwl_um: float
    log_legalized_hpwl_um: float
    log_util_pct: float
    all_inside_core: bool
    no_overlap: bool


def analyse_def(
    parsed: OpenroadDef, *, log_legalized_hpwl_um: float, log_util_pct: float
) -> OpenroadDefAnalysis:
    """Check the DEF geometry against the floorplan truth.

    Containment is exact integer arithmetic in dbu: every cell rect
    (origin + 2000 x 10000 dbu) must lie inside the core rect, and no
    two cell rects may overlap. Areas are exact by construction; the
    HPWL and utilization comparisons against the log happen in
    :func:`gate_results`.
    """

    x0, y0, x1, y1 = parsed.core_dbu
    rects = []
    inside = True
    for comp in parsed.components:
        cx0, cy0 = comp.x_dbu, comp.y_dbu
        cx1 = cx0 + int(CELL_WIDTH_UM * DBU_PER_UM)
        cy1 = cy0 + int(CELL_HEIGHT_UM * DBU_PER_UM)
        rects.append((cx0, cy0, cx1, cy1))
        if not (cx0 >= x0 and cy0 >= y0 and cx1 <= x1 and cy1 <= y1):
            inside = False
    overlap = False
    for i in range(len(rects)):
        for j in range(i + 1, len(rects)):
            ax0, ay0, ax1, ay1 = rects[i]
            bx0, by0, bx1, by1 = rects[j]
            if ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1:
                overlap = True
    return OpenroadDefAnalysis(
        die_area_um2=parsed.die_area_um2,
        core_area_um2=parsed.core_area_um2,
        component_count=len(parsed.components),
        row_count=parsed.row_count,
        net_count=len(parsed.nets),
        pin_count=len(parsed.pins),
        cell_area_um2=parsed.cell_area_um2,
        utilization_fraction=parsed.utilization_fraction,
        net_hpwl_um={net: parsed.net_hpwl_um(net) for net in parsed.nets},
        total_hpwl_um=parsed.total_hpwl_um(),
        log_legalized_hpwl_um=log_legalized_hpwl_um,
        log_util_pct=log_util_pct,
        all_inside_core=inside,
        no_overlap=not overlap,
    )


#: ``legalized HPWL 37.0 u`` from the detailed-placement report and
#: ``Util: 0.123 %`` from the global-placement report, in the run log.
_LOG_HPWL_RE = re.compile(r"legalized HPWL\s+([0-9.]+)\s*u\b")
_LOG_UTIL_RE = re.compile(r"Util:\s+([0-9.]+)\s*%")


def parse_openroad_log_numbers(stdout: str) -> tuple[float, float]:
    """Legalized HPWL (um) and utilization (%) from the run log."""

    hpwl = _LOG_HPWL_RE.search(stdout)
    util = _LOG_UTIL_RE.search(stdout)
    if hpwl is None:
        raise ValueError("openroad log has no 'legalized HPWL' line")
    if util is None:
        raise ValueError("openroad log has no 'Util:' line")
    return float(hpwl.group(1)), float(util.group(1))


def gate_results(analysis: OpenroadDefAnalysis) -> dict[str, bool]:
    """The 7 gates: exact geometry plus the two log cross-checks."""

    return {
        "die_area_is_40000_um2": analysis.die_area_um2 == DIE_AREA_UM2,
        "core_area_is_32400_um2": analysis.core_area_um2 == CORE_AREA_UM2,
        "components_placed_inside_core_no_overlap": (
            analysis.component_count == EXPECTED_COMPONENT_COUNT
            and analysis.all_inside_core
            and analysis.no_overlap
        ),
        "counts_rows_nets_pins": (
            analysis.row_count == EXPECTED_ROW_COUNT
            and analysis.net_count == EXPECTED_NET_COUNT
            and analysis.pin_count == EXPECTED_PIN_COUNT
        ),
        "cell_area_is_40_um2": analysis.cell_area_um2 == EXPECTED_CELL_AREA_UM2,
        "hpwl_matches_log_legalized": (
            0.0 < analysis.total_hpwl_um <= GATE_HPWL_MAX_UM
            and math.isclose(
                analysis.total_hpwl_um,
                analysis.log_legalized_hpwl_um,
                rel_tol=GATE_HPWL_MAX_REL_ERROR,
                abs_tol=0.0,
            )
        ),
        "utilization_matches": (
            math.isclose(
                analysis.utilization_fraction,
                EXPECTED_UTIL_FRACTION,
                rel_tol=GATE_UTIL_MAX_REL_ERROR,
                abs_tol=0.0,
            )
            and abs(analysis.utilization_fraction * 100.0 - analysis.log_util_pct)
            <= GATE_UTIL_LOG_MAX_ABS_ERROR_PCT
        ),
    }


class OpenroadInput(BaseModel):
    """Explicit inputs for the fixed two-buffer floorplan+placement probe."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    openroad_version: str = Field(default=OPENROAD_VERSION, pattern=r"^2\.0-17598-ga008522d8$")
    openroad_commit: str = Field(default=OPENROAD_COMMIT, min_length=40, max_length=40)
    deb_sha256: str = Field(
        default=OPENROAD_DEB_SHA256, min_length=64, max_length=64
    )
    component_name: str = Field(default=COMPONENT_NAME)
    tech_lef: str = Field(default=TECH_LEF_TEXT, min_length=1)
    cell_lef: str = Field(default=CELL_LEF_TEXT, min_length=1)
    verilog: str = Field(default=VERILOG_TEXT, min_length=1)
    flow_tcl: str = Field(default=FLOW_TEXT, min_length=1)
    die_area_um2: float = Field(default=DIE_AREA_UM2, gt=0)
    core_area_um2: float = Field(default=CORE_AREA_UM2, gt=0)
    cell_width_um: float = Field(default=CELL_WIDTH_UM, gt=0)
    cell_height_um: float = Field(default=CELL_HEIGHT_UM, gt=0)
    expected_component_count: int = Field(default=EXPECTED_COMPONENT_COUNT, gt=0)
    expected_row_count: int = Field(default=EXPECTED_ROW_COUNT, gt=0)
    expected_net_count: int = Field(default=EXPECTED_NET_COUNT, gt=0)
    expected_pin_count: int = Field(default=EXPECTED_PIN_COUNT, gt=0)


class OpenroadRunAssessment(BaseModel):
    """Strict reading of an ``openroad_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.openroad-probe-run\.v1$"
    )
    openroad_version: str = Field(pattern=r"^2\.0-17598-ga008522d8$")
    die_area_um2: float = Field(gt=0)
    core_area_um2: float = Field(gt=0)
    component_count: int = Field(ge=0)
    row_count: int = Field(ge=0)
    net_count: int = Field(ge=0)
    pin_count: int = Field(ge=0)
    cell_area_um2: float = Field(ge=0)
    utilization_fraction: float = Field(ge=0)
    total_hpwl_um: float = Field(ge=0)
    log_legalized_hpwl_um: float = Field(ge=0)
    log_util_pct: float = Field(ge=0)
    def_sha256: str = Field(min_length=64, max_length=64)
    def_bytes: int = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> OpenroadInput:
    """The one predeclared smoke case, from the module-level truth."""

    return OpenroadInput()


def assess_openroad_run(run: dict[str, Any]) -> OpenroadRunAssessment:
    """Validate a run record and recompute its gates from its numbers.

    The recorded ``all_gates_pass`` flag, the ``gate_results``
    entries, and the recorded HPWL / utilization figures are never
    trusted on their own: the total HPWL is recomputed from the
    recorded per-net HPWLs with ``math.fsum`` (the same summation the
    adapter uses), the recorded total must agree with that
    recomputation, the areas and counts are recomputed from the
    recorded quantities, and the gates are recomputed from those. A
    tampered record therefore assesses as failed, never as passed. A
    structurally missing or mistyped record raises ``ValueError``.
    """

    try:
        results = run["results"]
        gate_results_record = run["gate_results"]
        raw = OpenroadRunAssessment.model_validate(
            {
                "schema": run["schema"],
                "openroad_version": run["openroad_version"],
                "die_area_um2": run["die_area_um2"],
                "core_area_um2": run["core_area_um2"],
                "component_count": run["component_count"],
                "row_count": run["row_count"],
                "net_count": run["net_count"],
                "pin_count": run["pin_count"],
                "cell_area_um2": run["cell_area_um2"],
                "utilization_fraction": results["utilization_fraction"],
                "total_hpwl_um": results["total_hpwl_um"],
                "log_legalized_hpwl_um": results["log_legalized_hpwl_um"],
                "log_util_pct": results["log_util_pct"],
                "def_sha256": run["def_sha256"],
                "def_bytes": run["def_bytes"],
                "return_code": results["return_code"],
                "solver_success": results["solver_success"],
                "all_gates_pass": run["all_gates_pass"],
            }
        )
        net_hpwl = {
            str(k): float(v) for k, v in results["net_hpwl_um"].items()
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"openroad run record is missing or invalid: {exc}") from exc
    recomputed_total = math.fsum(net_hpwl.values())
    total_matches = math.isclose(
        raw.total_hpwl_um, recomputed_total, rel_tol=1e-9, abs_tol=1e-12
    )
    recomputed_gates = {
        "die_area_is_40000_um2": raw.die_area_um2 == DIE_AREA_UM2,
        "core_area_is_32400_um2": raw.core_area_um2 == CORE_AREA_UM2,
        # Containment / non-overlap cannot be recomputed from the
        # record alone (it stores no placements); the recomputable
        # part is the count and the cell area, and the recorded
        # containment flag must agree with the recomputation below
        # (see entries_agree) and be true.
        "components_placed_inside_core_no_overlap": (
            raw.component_count == EXPECTED_COMPONENT_COUNT
            and raw.cell_area_um2 == EXPECTED_CELL_AREA_UM2
        ),
        "counts_rows_nets_pins": (
            raw.row_count == EXPECTED_ROW_COUNT
            and raw.net_count == EXPECTED_NET_COUNT
            and raw.pin_count == EXPECTED_PIN_COUNT
        ),
        "cell_area_is_40_um2": raw.cell_area_um2 == EXPECTED_CELL_AREA_UM2,
        "hpwl_matches_log_legalized": (
            0.0 < raw.total_hpwl_um <= GATE_HPWL_MAX_UM
            and total_matches
            and math.isclose(
                raw.total_hpwl_um,
                raw.log_legalized_hpwl_um,
                rel_tol=GATE_HPWL_MAX_REL_ERROR,
                abs_tol=0.0,
            )
        ),
        "utilization_matches": (
            math.isclose(
                raw.utilization_fraction,
                EXPECTED_UTIL_FRACTION,
                rel_tol=GATE_UTIL_MAX_REL_ERROR,
                abs_tol=0.0,
            )
            and abs(raw.utilization_fraction * 100.0 - raw.log_util_pct)
            <= GATE_UTIL_LOG_MAX_ABS_ERROR_PCT
        ),
    }
    # The containment / non-overlap facts cannot be recomputed from
    # the record alone (it stores no placements), so the recorded flag
    # is required to be true as well: a record that claims an
    # out-of-core or overlapping placement must never assess as passed.
    entries_agree = all(
        gate_results_record.get(key) == value
        for key, value in recomputed_gates.items()
    )
    truth_ok = (
        raw.openroad_version == OPENROAD_VERSION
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
    return OpenroadRunAssessment.model_validate(
        {
            "schema": run["schema"],
            "openroad_version": raw.openroad_version,
            "die_area_um2": raw.die_area_um2,
            "core_area_um2": raw.core_area_um2,
            "component_count": raw.component_count,
            "row_count": raw.row_count,
            "net_count": raw.net_count,
            "pin_count": raw.pin_count,
            "cell_area_um2": raw.cell_area_um2,
            "utilization_fraction": raw.utilization_fraction,
            "total_hpwl_um": recomputed_total,
            "log_legalized_hpwl_um": raw.log_legalized_hpwl_um,
            "log_util_pct": raw.log_util_pct,
            "def_sha256": raw.def_sha256,
            "def_bytes": raw.def_bytes,
            "return_code": raw.return_code,
            "solver_success": raw.solver_success,
            "all_gates_pass": passes,
        }
    )


def openroad_runtime_lib_dirs(executable: str) -> list[Path]:
    """Library dirs the pinned binary needs, under its install prefix.

    The binary lives at ``$PREFIX/usr/bin/openroad``; the bundled
    OR-Tools libraries are at ``$PREFIX/opt/or-tools/lib`` and the
    pinned jammy runtime libraries at ``$PREFIX/usr/lib`` and
    ``$PREFIX/usr/lib/x86_64-linux-gnu``. Only existing directories
    are returned, in link order.
    """

    prefix = Path(executable).absolute().parents[2]
    candidates = (
        prefix / "opt" / "or-tools" / "lib",
        prefix / "usr" / "lib",
        prefix / "usr" / "lib" / "x86_64-linux-gnu",
    )
    return [d for d in candidates if d.is_dir()]


@contextmanager
def _openroad_env(executable: str) -> Iterator[None]:
    """Set ``LD_LIBRARY_PATH`` for the pinned binary, then restore it.

    ``run_subprocess`` takes no ``env``, so the variable is set on the
    process environment around the call and restored after (the xschem
    precedent). The pinned binary's own RUNPATH points at the
    absolute ``/opt/or-tools/lib`` of its build machine, so the
    prefix libraries must come through this variable.
    """

    lib_dirs = openroad_runtime_lib_dirs(executable)
    old = os.environ.get("LD_LIBRARY_PATH")
    if lib_dirs:
        prepend = ":".join(str(d) for d in lib_dirs)
        os.environ["LD_LIBRARY_PATH"] = (
            prepend + (":" + old if old else "")
        )
    try:
        yield
    finally:
        if lib_dirs:
            if old is None:
                os.environ.pop("LD_LIBRARY_PATH", None)
            else:
                os.environ["LD_LIBRARY_PATH"] = old


_VERSION_RE = re.compile(rb"^v(\S+)\s*$", re.MULTILINE)


def _locate_openroad(explicit: str | None = None) -> str | None:
    """Locate the ``openroad`` executable without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_OPENROAD`` (a path or a ``PATH``
    name), ``openroad`` on ``PATH``, then the repository ``.tools``
    tree and every ``$HOME/.cache/textlayout-*`` directory. An
    install-prefix directory is accepted too: the isolated install
    lays out as ``$PREFIX/usr/bin/openroad``. Returns the path
    string, or ``None`` when nothing is located. The path is made
    absolute WITHOUT resolving symlinks (the #056 lesson): resolving
    could rename a launcher reached through a symlink.
    """

    for value in (
        explicit,
        os.environ.get(OPENROAD_ENV_VAR) if explicit is None else None,
    ):
        if not value:
            continue
        candidate = Path(value).expanduser()
        if candidate.is_file():
            return str(candidate.absolute())
        if candidate.is_dir():
            for sub in (
                "usr/bin/openroad",
                "bin/openroad",
                "openroad",
            ):
                sub_candidate = candidate / sub
                if sub_candidate.is_file() and os.access(sub_candidate, os.X_OK):
                    return str(sub_candidate.absolute())
            return None
        resolved = shutil.which(value)
        if resolved:
            return resolved
        return None
    resolved = shutil.which("openroad")
    if resolved:
        return resolved
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for pattern in (
            "openroad",
            "*/openroad",
            "*/bin/openroad",
            "*/*/openroad",
        ):
            for candidate in sorted(root.glob(pattern)):
                try:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return str(candidate)
                except OSError:
                    continue
    return None


def discover_openroad(explicit: str | None = None) -> str | None:
    """Return the discovered ``openroad`` path, or ``None``.

    Discovery never installs, downloads, or executes an OpenROAD workload.
    """

    try:
        return _locate_openroad(explicit)
    except (OSError, ValueError):
        return None


def openroad_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered binary, or None.

    ``openroad -version`` prints ``v2.0-17598-ga008522d8 `` (with a
    trailing space) and exits 0. The probe runs it with the prefix
    libraries on ``LD_LIBRARY_PATH`` and strips the output.
    """

    executable = discover_openroad(explicit)
    if executable is None:
        return None
    env = dict(os.environ)
    lib_dirs = openroad_runtime_lib_dirs(executable)
    if lib_dirs:
        prepend = ":".join(str(d) for d in lib_dirs)
        old = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = prepend + (":" + old if old else "")
    try:
        completed = subprocess.run(
            [executable, "-version"],
            input="",
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _VERSION_RE.search(
        (completed.stdout or "").encode("utf-8", "ignore")
        + (completed.stderr or "").encode("utf-8", "ignore")
    )
    if match is None:
        return None
    return match.group(1).decode("utf-8", "ignore").strip()


def openroad_available(explicit: str | None = None) -> bool:
    """True only when the pinned OpenROAD build is discoverable."""

    if discover_openroad(explicit) is None:
        return False
    return openroad_version(explicit) == OPENROAD_VERSION


class OpenroadAdapter:
    """Typed adapter for the pinned ``openroad`` build."""

    name = "openroad"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_openroad(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return openroad_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed two-buffer probe input; no OpenROAD run here.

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
                solver="openroad",
                readiness_level=0,
                reason=f"openroad probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="openroad",
                readiness_level=0,
                reason=f"openroad probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / INPUT_FILE
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        for filename, text in (
            (TECH_LEF_FILE, inputs.tech_lef),
            (CELL_LEF_FILE, inputs.cell_lef),
            (VERILOG_FILE, inputs.verilog),
            (FLOW_FILE, inputs.flow_tcl),
        ):
            (out / filename).write_text(text, encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="openroad",
            readiness_level=2,
            reason="openroad two-buffer floorplan+placement probe input prepared; no openroad run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "tech_lef": str(out / TECH_LEF_FILE),
                "cell_lef": str(out / CELL_LEF_FILE),
                "verilog": str(out / VERILOG_FILE),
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
        """Run the pinned ``openroad`` on the prepared Tcl flow and parse its DEF."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="openroad",
                readiness_level=prepared.readiness_level,
                reason="Prepared openroad run has no output directory.",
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
            inputs = OpenroadInput.model_validate_json(input_path.read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="openroad",
                readiness_level=prepared.readiness_level,
                reason=f"openroad probe input is missing or invalid: {exc}",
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
        exe = discover_openroad(executable)
        if exe is not None:
            exe = str(Path(exe).absolute())
        if exe is None or not openroad_available(exe):
            return SimulationResult(
                status="skipped",
                solver="openroad",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned OpenROAD 2.0-17598-ga008522d8 is not installed; "
                    "returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        for filename, text in (
            (TECH_LEF_FILE, inputs.tech_lef),
            (CELL_LEF_FILE, inputs.cell_lef),
            (VERILOG_FILE, inputs.verilog),
            (FLOW_FILE, inputs.flow_tcl),
        ):
            path = out / filename
            if not path.is_file():
                path.write_text(text, encoding="utf-8")
            artifacts[
                {
                    TECH_LEF_FILE: "tech_lef",
                    CELL_LEF_FILE: "cell_lef",
                    VERILOG_FILE: "verilog",
                    FLOW_FILE: "flow",
                }[filename]
            ] = str(path.resolve())
        stdout_path = out / STDOUT_FILE
        stderr_path = out / STDERR_FILE
        record_path = out / RUN_RECORD_FILE
        def_path = out / DEF_FILE
        # A re-run must never inherit the previous run's output: remove
        # any stale stdout/stderr, DEF, and run record before launching,
        # so a zero-exit launch that prints nothing is reported as failed
        # instead of re-promoting the old tables.
        for stale in (stdout_path, stderr_path, record_path, def_path):
            try:
                stale.unlink()
            except FileNotFoundError:
                pass
        started = time.perf_counter()
        command = (exe, "-exit", "-no_init", "-no_splash", FLOW_FILE)
        try:
            # run_subprocess takes no env, so LD_LIBRARY_PATH is set
            # on the process environment around the call and restored
            # after (the xschem precedent).
            with _openroad_env(exe):
                execution = run_subprocess(
                    [exe, "-exit", "-no_init", "-no_splash", FLOW_FILE],
                    cwd=out,
                    timeout_seconds=timeout_seconds,
                    log_prefix="openroad",
                )
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="openroad",
                readiness_level=prepared.readiness_level,
                reason="openroad timed out; partial output retained in openroad logs.",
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
                solver="openroad",
                readiness_level=prepared.readiness_level,
                reason=(
                    f"openroad exited with return code {execution.returncode}; "
                    "see openroad.stdout.txt / openroad.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=OPENROAD_VERSION,
            )
        try:
            require_artifact(stdout_path, "openroad stdout output")
            require_artifact(def_path, "openroad DEF output")
            stdout_bytes = stdout_path.read_bytes()
            def_bytes = def_path.read_bytes()
            log_hpwl, log_util = parse_openroad_log_numbers(
                stdout_bytes.decode("utf-8", "replace")
            )
            parsed = parse_openroad_def(def_bytes)
            analysis = analyse_def(
                parsed,
                log_legalized_hpwl_um=log_hpwl,
                log_util_pct=log_util,
            )
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="openroad",
                readiness_level=prepared.readiness_level,
                reason=f"openroad output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=OPENROAD_VERSION,
            )
        gates = gate_results(analysis)
        all_pass = all(gates.values())
        binary_sha256 = hashlib.sha256(Path(exe).read_bytes()).hexdigest()
        record = {
            "schema": "textlayout.openroad-probe-run.v1",
            "engine": (
                "OpenROAD 2.0-17598-ga008522d8 OpenroadProbe: two-buffer chain "
                "(BUF_X1 u1, u2) in a 200 x 200 um die with a 180 x 180 um core, "
                "read_lef / read_verilog / link_design / initialize_floorplan / "
                "make_tracks / place_pins / global_placement / detailed_placement / "
                "check_placement / write_def; the DEF is re-read with a stdlib-only "
                "parser and the die area, core area, cell area, utilization and "
                "per-net HPWL are recomputed from it"
            ),
            "producer": "textlayout.solvers.openroad_adapter.OpenroadAdapter.execute",
            "openroad_version": OPENROAD_VERSION,
            "openroad_commit": OPENROAD_COMMIT,
            "openroad_deb_sha256": OPENROAD_DEB_SHA256,
            "openroad_binary_sha256": binary_sha256,
            "openroad_binary": exe,
            "openroad_binary_file": exe,
            "component_name": COMPONENT_NAME,
            "tech_lef_file": TECH_LEF_FILE,
            "cell_lef_file": CELL_LEF_FILE,
            "verilog_file": VERILOG_FILE,
            "flow_file": FLOW_FILE,
            "def_file": DEF_FILE,
            "stdout_file": STDOUT_FILE,
            "def_sha256": hashlib.sha256(def_bytes).hexdigest(),
            "def_bytes": len(def_bytes),
            "stdout_sha256": hashlib.sha256(stdout_bytes).hexdigest(),
            "stdout_bytes": len(stdout_bytes),
            "die_area_um2": analysis.die_area_um2,
            "core_area_um2": analysis.core_area_um2,
            "component_count": analysis.component_count,
            "row_count": analysis.row_count,
            "net_count": analysis.net_count,
            "pin_count": analysis.pin_count,
            "cell_area_um2": analysis.cell_area_um2,
            "results": {
                "utilization_fraction": analysis.utilization_fraction,
                "utilization_pct": analysis.utilization_fraction * 100.0,
                "net_hpwl_um": dict(analysis.net_hpwl_um),
                "total_hpwl_um": analysis.total_hpwl_um,
                "log_legalized_hpwl_um": analysis.log_legalized_hpwl_um,
                "log_util_pct": analysis.log_util_pct,
                "return_code": execution.returncode,
                "solver_success": execution.returncode == 0,
                "runtime_seconds": runtime,
            },
            "gates": {
                "hpwl_max_rel_error": GATE_HPWL_MAX_REL_ERROR,
                "hpwl_max_um": GATE_HPWL_MAX_UM,
                "util_max_rel_error": GATE_UTIL_MAX_REL_ERROR,
                "util_log_max_abs_error_pct": GATE_UTIL_LOG_MAX_ABS_ERROR_PCT,
                "note": (
                    "observed values on the pinned build on Linux are "
                    "total HPWL 37.0 um (exactly the log's legalized HPWL "
                    "37.0 u) and utilization 0.12345679...% (log prints "
                    "0.123 %); the gates sit at exact recomputation while "
                    "still rejecting a wrong flow, case, or install."
                ),
            },
            "gate_results": gates,
            "all_gates_pass": all_pass,
            "input_file_hashes": {
                INPUT_FILE: hashlib.sha256(
                    Path(artifacts["input"]).read_bytes()
                ).hexdigest(),
                TECH_LEF_FILE: hashlib.sha256(
                    Path(artifacts["tech_lef"]).read_bytes()
                ).hexdigest(),
                CELL_LEF_FILE: hashlib.sha256(
                    Path(artifacts["cell_lef"]).read_bytes()
                ).hexdigest(),
                VERILOG_FILE: hashlib.sha256(
                    Path(artifacts["verilog"]).read_bytes()
                ).hexdigest(),
                FLOW_FILE: hashlib.sha256(
                    Path(artifacts["flow"]).read_bytes()
                ).hexdigest(),
            },
            "output_file_hashes": {
                DEF_FILE: hashlib.sha256(def_bytes).hexdigest(),
                STDOUT_FILE: hashlib.sha256(stdout_bytes).hexdigest(),
            },
        }
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        artifacts["run_record"] = str(record_path)
        artifacts["output_def"] = str(def_path)
        artifacts["output_stdout"] = str(stdout_path)
        quantities: dict[str, Any] = {
            "die_area_um2": analysis.die_area_um2,
            "core_area_um2": analysis.core_area_um2,
            "component_count": analysis.component_count,
            "row_count": analysis.row_count,
            "net_count": analysis.net_count,
            "pin_count": analysis.pin_count,
            "cell_area_um2": analysis.cell_area_um2,
            "utilization_fraction": analysis.utilization_fraction,
            "utilization_pct": analysis.utilization_fraction * 100.0,
            "net_hpwl_um": dict(analysis.net_hpwl_um),
            "total_hpwl_um": analysis.total_hpwl_um,
            "log_legalized_hpwl_um": analysis.log_legalized_hpwl_um,
            "log_util_pct": analysis.log_util_pct,
            "def_sha256": hashlib.sha256(def_bytes).hexdigest(),
            "def_bytes": len(def_bytes),
            "stdout_sha256": hashlib.sha256(stdout_bytes).hexdigest(),
            "stdout_bytes": len(stdout_bytes),
            "all_gates_pass": all_pass,
        }
        return SimulationResult(
            status="executed",
            solver="openroad",
            readiness_level=4 if all_pass else 3,
            reason=(
                "OpenROAD 2.0-17598-ga008522d8 two-buffer floorplan+placement probe executed; "
                "the DEF-recomputed die area, core area, utilization and total HPWL agree "
                "with the predeclared floorplan truth and OpenROAD's own log numbers within the gates."
                if all_pass
                else "OpenROAD 2.0-17598-ga008522d8 two-buffer floorplan+placement probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                analysis.total_hpwl_um,
                analysis.log_legalized_hpwl_um,
                GATE_HPWL_TOLERANCE_PCT,
                "total placed HPWL recomputed from the DEF vs OpenROAD's reported legalized HPWL",
            ),
            warnings=(
                (
                    "Fixed two-buffer floorplan+placement probe only; not a routed, "
                    "CTS, timing-driven, DRC/LVS, GDS, GUI, or full-toolkit claim."
                ),
            ),
            command=execution.command,
            return_code=execution.returncode,
            runtime_seconds=runtime,
            solver_version=f"OpenROAD {OPENROAD_VERSION}",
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

    def parse(self, output: Path) -> OpenroadRunAssessment:
        """Read an ``openroad_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"openroad run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise TypeError("openroad run record is not a JSON object")
        return assess_openroad_run(record)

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
        total = quantities.get("total_hpwl_um")
        log_value = quantities.get("log_legalized_hpwl_um")
        # Recompute the error from the extracted value itself: the
        # target comparison is a stale record of the run, so trusting
        # its error_pct would let a tampered HPWL stay verified.
        if (
            isinstance(total, (int, float))
            and isinstance(log_value, (int, float))
            and math.isfinite(total)
            and math.isfinite(log_value)
            and log_value != 0
        ):
            error_pct: float | None = rel_err(float(total), float(log_value)) * 100.0
        else:
            error_pct = None
        return QuantityEvidence(
            quantity=(
                "total placed HPWL recomputed from the DEF vs OpenROAD's "
                "reported legalized HPWL"
            ),
            target_value=(float(log_value) if isinstance(log_value, (int, float)) else None),
            target_unit="um",
            extracted_value=(total if isinstance(total, (int, float)) else None),
            extracted_unit="um",
            error_percent=error_pct,
            tolerance_percent=GATE_HPWL_TOLERANCE_PCT,
            status=status,
            solver=f"OpenROAD {OPENROAD_VERSION}",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [result.artifacts["flow"]] if "flow" in result.artifacts else []
            ),
            output_files=(
                [result.artifacts["output_def"]]
                if "output_def" in result.artifacts
                else []
            ),
            parser="textlayout.solvers.openroad_adapter.OpenroadAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        The mutable ``all_gates_pass`` summary flag is never trusted on
        its own: verification also requires an in-tolerance target
        comparison and a ``QuantityEvidence`` that the shared evidence
        contract accepts -- which in turn requires a finite extracted
        HPWL and existing non-empty solver output on disk. Deleting
        the DEF output after execution therefore un-verifies the run.
        """

        if result.solver != "openroad" or result.status != "executed":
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

        The claim is explicit: the pinned ``OpenROAD`` build
        (``2.0-17598-ga008522d8``, commit
        ``a008522d88b669ac4c985609533cf5a3d2649222``) two-buffer
        floorplan+placement probe (200 x 200 um die, 180 x 180 um
        core, ``BUF_X1 u1, u2``) produces a placed DEF whose
        recomputed die area (40000 um^2), core area (32400 um^2),
        utilization (0.12345679...%) and total HPWL (37.0 um) agree
        with the predeclared floorplan truth and OpenROAD's own log
        numbers within the stated gates. No routing, CTS,
        timing-driven placement, DRC/LVS, GDS, GUI, or full-toolkit
        claim is implied.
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
            "schema": "textlayout.openroad-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "openroad",
            "required_openroad_version": OPENROAD_VERSION,
            "openroad_version": OPENROAD_VERSION,
            "openroad_commit": OPENROAD_COMMIT,
            "openroad_deb_sha256": OPENROAD_DEB_SHA256,
            "source_pin": OPENROAD_COMMIT,
            "quantity": (
                "total placed HPWL recomputed from the DEF vs OpenROAD's "
                "reported legalized HPWL, with the die area, core area and "
                "utilization vs the predeclared floorplan truth"
            ),
            "gates": {
                "hpwl_max_rel_error": GATE_HPWL_MAX_REL_ERROR,
                "hpwl_max_um": GATE_HPWL_MAX_UM,
                "util_max_rel_error": GATE_UTIL_MAX_REL_ERROR,
                "util_log_max_abs_error_pct": GATE_UTIL_LOG_MAX_ABS_ERROR_PCT,
            },
            "status": status.value,
            "parser": "textlayout.solvers.openroad_adapter.OpenroadAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "CELL_HEIGHT_UM",
    "CELL_LEF_FILE",
    "CELL_LEF_TEXT",
    "CELL_NAME",
    "CELL_WIDTH_UM",
    "COMPONENT_NAME",
    "CORE_AREA_UM",
    "CORE_AREA_UM2",
    "DBU_PER_UM",
    "DEF_FILE",
    "DIE_AREA_UM",
    "DIE_AREA_UM2",
    "EXPECTED_CELL_AREA_UM2",
    "EXPECTED_COMPONENT_COUNT",
    "EXPECTED_NET_COUNT",
    "EXPECTED_PIN_COUNT",
    "EXPECTED_ROW_COUNT",
    "EXPECTED_UTIL_FRACTION",
    "FLOW_FILE",
    "FLOW_TEXT",
    "GATE_HPWL_MAX_REL_ERROR",
    "GATE_HPWL_MAX_UM",
    "GATE_HPWL_TOLERANCE_PCT",
    "GATE_UTIL_LOG_MAX_ABS_ERROR_PCT",
    "GATE_UTIL_MAX_REL_ERROR",
    "INPUT_FILE",
    "OPENROAD_BINARY_BYTES",
    "OPENROAD_BINARY_SHA256",
    "OPENROAD_CACHE_DIRNAME",
    "OPENROAD_COMMIT",
    "OPENROAD_COMMIT_DATE",
    "OPENROAD_DEB_BYTES",
    "OPENROAD_DEB_NAME",
    "OPENROAD_DEB_SHA256",
    "OPENROAD_DEB_URL",
    "OPENROAD_ENV_VAR",
    "OPENROAD_HOMEPAGE",
    "OPENROAD_LICENSE",
    "OPENROAD_RELEASE_TAG",
    "OPENROAD_SOURCE",
    "OPENROAD_VERSION",
    "OpenroadAdapter",
    "OpenroadDef",
    "OpenroadDefAnalysis",
    "OpenroadDefComponent",
    "OpenroadDefPin",
    "OpenroadInput",
    "OpenroadRunAssessment",
    "PIN_CENTRE_UM",
    "RUN_RECORD_FILE",
    "STDERR_FILE",
    "STDOUT_FILE",
    "TECH_LEF_FILE",
    "TECH_LEF_TEXT",
    "VERILOG_FILE",
    "VERILOG_TEXT",
    "analyse_def",
    "assess_openroad_run",
    "default_input",
    "discover_openroad",
    "gate_results",
    "openroad_available",
    "openroad_runtime_lib_dirs",
    "openroad_version",
    "parse_openroad_def",
    "parse_openroad_log_numbers",
    "rel_err",
]
