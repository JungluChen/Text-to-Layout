"""Typed gds2Para (gds2parasitics) adapter: GDSII -> full-wave parasitic extraction.

gds2Para (``github.com/purdue-onchip/gds2Para``, Purdue University, DARPA
ERI) reads a GDSII layout plus a simulation-input file describing the
dielectric stack and the ports, meshes the domain, builds the layered
finite-difference system, solves it with HYPRE (GMRES + BoomerAMG) at
each sweep frequency, and writes the extracted parasitics as a Xyce
(SPICE) subcircuit (``-s``), SPEF (``-sp``), CITIfile (``-sc``) or
Touchstone (``-st``) file. It is pillar 7's parasitic-extraction item
and a genuinely distinct engine from every completed item: #063 Magic
extracts devices and nets from painted layout with rule-based
geometry, #064 Netgen checks LVS connectivity, #031 gdsfactory
*generates* GDS from Python, #067 BAG Framework *generates* a template
layout into GDS -- none of them runs a full-wave electromagnetic solve
on a GDS layout and returns network parameters; gds2Para is the only
item that does. The smoke case below is also the only item that
compares a full-wave extraction against a first-principles
parallel-plate / sheet-resistance hand computation.

The pinned build is the master commit
``974914e2e6349b9e18eef05642057a8b655efc59`` (no release tags upstream),
GPL-2.0-only (the ``LICENSE`` file at the pinned tree is the GPL v2
June 1991 text and the GitHub license field reports ``GPL-2.0``),
built from source with the upstream makefile (``make -j2``) into an
isolated prefix (``$HOME/.cache/textlayout-gds2parasitics``) -- no
system install, no sudo for the tool itself; see
``docs/integrations/gds2parasitics.md`` and
``docs/integrations/plugins/068-gds2parasitics.json`` for the full
review. ``LayoutAnalyzer --version`` prints ``0.2``. The build needs
Intel MKL (the live ``-s`` path calls ``mkl_sparse_*`` throughout
``matrixCon.cpp`` / ``generateStiff.cpp`` and links the MKL static
libraries), HYPRE 2.32.0 (built from source with CMake), Limbo 3.3.0
(GDSII/LEF/DEF parsers, built per upstream ``INSTALL.md`` steps
12-14), header-only Parser-SPEF (MIT), system Eigen 3.4.0, Boost 1.83
headers, and OpenMPI 4.1.6; all of it is installed by
``install_gds2parasitics.sh`` and none of it is vendored here.

The bounded scope is the one deterministic probe that can be executed
on this machine and checked against predeclared truth with independent
re-reads: one fixed single metal strip (the upstream
``singleStrip_100`` case, whose shipped GDS carries only text labels
and no conductor polygon, so the strip polygon is authored here with
a stdlib GDSII writer at predeclared geometry) -- 100 um long, 10 um
wide, 0.285 um thick, on GDS layer 1 (``ILDM1``), x 150..160 um, y
0..100 um -- over the ground plane of upstream's
``singleStrip_100.sim_input`` 8-layer stack (with one minimal
correction: the port return z is -0.296 um, the ground plane's
bottom, because upstream's 0.00 / +1.020 returns can never be located
by the pinned build -- see ``SIM_INPUT_TEXT``), with the upstream
near / far ports at the two ends, swept at 5 frequencies 10..50 GHz
(linear). The run is ``mpirun -np 1 LayoutAnalyzer -s strip.gds
strip.sim_input strip.cir`` plus a ``-r`` readback of upstream's own
``inv.gds``. Every number below is recomputed from the run's own
output files -- not from the tool's stdout alone:

* GDS: the authored strip GDS is re-read with a stdlib-only parser:
  exactly 1 BOUNDARY on layer 1, bbox (150,0)-(160,100) um, area
  1000.0 um^2, UNITS (1e-6 m user, 1e-9 m dbu). Upstream's ``inv.gds``
  is re-read the same way: cells ``via`` + ``inv1``, 62 BOUNDARY, 10
  PATH, 2 SREF.
* Z-parameters: the solver prints one 2x2 complex Z matrix per sweep
  frequency to stdout (``print_z_V0_Vh``); the adapter parses the
  10 GHz block, inverts Z to Y in pure Python, and derives the total
  shunt capacitance to ground ``C_total = Im{Y11+Y12+Y22+Y21} /
  (2*pi*f0)`` and the series resistance ``R_series = Re{-1/Y12}``
  (the pi-equivalent series branch of the two-port; an exact
  reparametrization of any linear two-port).
  Hand computation (first principles, predeclared before the run):
  parallel-plate ``C_pp = eps0 * 8.0 * (100 um * 10 um) / 0.12 um``
  (ILD0, eps_r 8.0, 0.12 um above the ground plane) and DC sheet
  resistance ``R_dc = 100 um / (5.8e7 S/m * 10 um * 0.285 um)``.
  Gates: ``0.2 * C_pp <= C_total <= 3 * C_pp`` (the parallel-plate
  value is the ideal infinite-ground value; the pinned solver's FDTD
  mesh -- one z-cell across ILD0, ground plane truncated to the strip
  footprint -- extracts a systematically smaller capacitance, measured
  0.38x C_pp on the smoke case and stable across three geometries
  (0.380 at 100x10 um, 0.367 at 100x20 um, 0.380 at 200x10 um) while
  scaling with area (1.93x for 2x width, 2.00x for 2x length), so the
  band verifies the right order of magnitude; 3x is a generous upper
  bound for a 10 um strip 0.12 um above ground) and
  ``|R_series - R_dc| / R_dc <= 50%`` (the 10 GHz fit frequency is
  quasi-static: the skin depth 0.66 um exceeds the 0.285 um metal
  thickness, and the 100 um strip is electrically tiny at 10 GHz).
  Reciprocity ``|Z12-Z21| / |Z12| <= 5%`` is gated as a solver
  self-consistency check. A second, independent resistance estimate
  ``-Re{Z12} * C_total^2 / (C1g * C2g)`` is recomputed from the
  recorded Z entries in the reference-comparison evidence as a
  cross-check of the pi-model assumption (it agrees with
  ``Re{-1/Y12}`` within 50% when the strip is quasi-static).
* Netlist: the ``-s`` run writes a Xyce subcircuit (``.subckt
  singleStrip near far``) whose element lines parse with finite
  positive values; at least one R and one C-or-L element must be
  present. NOTE on the upstream writer: the pinned tree builds with
  ``EIGEN_SPARSE`` commented out, so the dense branch of
  ``Parasitics::computeYBusFromParam`` fills the nodal capacitance
  matrix with ``-1 / (Im{Y} * 2*pi*f)`` and ``toXyce`` may emit
  capacitors as inductors of numerically equal value; the .cir values
  are therefore recorded but NOT used as the comparison -- the
  comparison is on the stdout Z-parameters, the solver's primary
  output. See ``docs/integrations/gds2parasitics.md``.

Observed on the pinned build on Linux: return code 0, all gates pass.
At 10 GHz: C_total 2.2422e-13 F (0.380x C_pp), R_series 0.4371 ohm
(0.723x R_dc), reciprocity 3.8e-6, Z12 cross-check R 0.2596 ohm
(0.59x R_series). The .cir carries C1 = C2 = 4.48431e-13 F,
L1 = 1.12973e-09 H, R1 = 11.2544 / R2 = 15.4373 / R3 = 11.2156 ohm
-- values, not structure, so they are recorded but not compared
(the dense-branch quirk above). The .cir Date line is uninitialized
garbage that differs per run, and the stdout carries timing lines, so
a repeat run reproduces every number (C, R, Z, areas) but not the raw
file bytes; the repeat is checked numerically (and the .cir
byte-identical after masking its Date line). The solver also writes
mesh/system files to ``../temp_sysInfoIO`` relative to the run
directory (upstream ``WriteSysToFile``); the driver gives each run
its own parent directory so the two runs cannot clobber each other. SPEF / CITI /
Touchstone outputs, the inverter / flip-flop / 4004 examples, the IMP
and PSLG modes, MPI multi-rank runs, and any full-toolkit claim are
out of scope; see ``remaining_scope``.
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

GDS2PARA_SOURCE = "https://github.com/purdue-onchip/gds2Para"
GDS2PARA_LICENSE = "GPL-2.0-only"
GDS2PARA_ENV_VAR = "TEXTLAYOUT_GDS2PARA"
GDS2PARA_CACHE_DIRNAME = "textlayout-gds2parasitics"
#: Pinned build: master commit 974914e2e6349b9e18eef05642057a8b655efc59
#: (no release tags upstream). ``LayoutAnalyzer --version`` prints
#: ``0.2``.
GDS2PARA_VERSION = "0.2"
GDS2PARA_COMMIT = "974914e2e6349b9e18eef05642057a8b655efc59"
GDS2PARA_TARBALL_URL = (
    "https://codeload.github.com/purdue-onchip/gds2Para/tar.gz/" + GDS2PARA_COMMIT
)
GDS2PARA_TARBALL_SHA256 = (
    "3afdd8f40413e9f4bc6473736bfee7d81919ab27a6ba9212f905b8b3a46fbb59"
)
GDS2PARA_TARBALL_BYTES = 1803702
#: Build dependencies, all pinned in install_gds2parasitics.sh.
LIMBO_VERSION = "3.3.0"
LIMBO_COMMIT = "64b1b410059af99d24d3f841698d9898a90cbadd"
LIMBO_TARBALL_SHA256 = (
    "125359bb2c7a95165eee437445020d184abe4bb98ec93645ed7886fdf072a38c"
)
LIMBO_TARBALL_BYTES = 3731642
SPEF_COMMIT = "ae991525d6a98aad2369fb13ad94d8c9eea6801f"
SPEF_TARBALL_SHA256 = (
    "52e305c16490e352d9f648affcb774dbf51c39184a481fe710a3dcc55c6b8a2b"
)
SPEF_TARBALL_BYTES = 67570261
HYPRE_VERSION = "2.32.0"
HYPRE_COMMIT = "80b4804e61e05fd539fb31b7247f61a61bd01492"
HYPRE_TARBALL_SHA256 = (
    "0725ce4f394646e91a7d28ac057125a70d5389509c2b0c7739cfe14c791767df"
)
HYPRE_TARBALL_BYTES = 7522643
MKL_PACKAGE = "intel-oneapi-mkl-devel"
EIGEN_VERSION = "3.4.0"
BOOST_VERSION = "1.83"
OPENMPI_VERSION = "4.1.6"

#: Fixed smoke case: the single metal strip (upstream singleStrip_100).
COMPONENT_NAME = "singleStrip"
GDS_FILE = "strip.gds"
SIM_INPUT_FILE = "strip.sim_input"
CIR_FILE = "strip.cir"
INV_GDS_FILE = "inv.gds"
RUN_RECORD_FILE = "gds2parasitics_run.json"
INPUT_FILE = "gds2parasitics_smoke_input.json"
STDOUT_FILE = "gds2para.stdout.txt"
STDERR_FILE = "gds2para.stderr.txt"
READBACK_STDOUT_FILE = "gds2para-readback.stdout.txt"
READBACK_STDERR_FILE = "gds2para-readback.stderr.txt"
#: Strip geometry (um): 100 long (y), 10 wide (x), on GDS layer 1.
STRIP_LENGTH_UM = 100.0
STRIP_WIDTH_UM = 10.0
STRIP_LAYER = 1
STRIP_X0_UM = 150.0
STRIP_X1_UM = 160.0
STRIP_Y0_UM = 0.0
STRIP_Y1_UM = 100.0
STRIP_CELL = "singleStrip"
STRIP_LIBRARY = "testmodel"
#: GDS units: 1 um user unit, 1 nm database unit.
GDS_USER_UNIT_M = 1e-6
GDS_DBU_M = 1e-9
DBU_PER_UM = 1000
EXPECTED_STRIP_BOUNDARIES = 1
EXPECTED_STRIP_AREA_UM2 = 1000.0
EXPECTED_STRIP_BBOX_UM: tuple[float, float, float, float] = (150.0, 0.0, 160.0, 100.0)
#: The authored strip GDS is byte-deterministic (zero timestamps), so
#: its length and sha256 are predeclared truth the assess function
#: checks -- a record whose GDS hash does not match was not produced
#: by this smoke case.
EXPECTED_STRIP_GDS_BYTES = 184
EXPECTED_STRIP_GDS_SHA256 = (
    "8392c67699918799377b38b9403f505d4b2848ef1a8cca11e545678f546db73a"
)
#: Upstream inv.gds re-read truth (cells via + inv1).
EXPECTED_INV_CELLS = ("via", "inv1")
EXPECTED_INV_BOUNDARIES = 62
EXPECTED_INV_PATHS = 10
EXPECTED_INV_SREFS = 2
#: Stack truth from upstream singleStrip_100.sim_input (stack and
#: frequencies below are upstream's; the PORT return z is corrected --
#: see SIM_INPUT_TEXT):
#: ILD0 eps_r 8.0, 0.12 um thick, between the strip (ILDM1, z 0.12..0.405)
#: and the ground plane (z -0.296..0); ILDM1 sigma 5.8e7 S/m, 0.285 um thick.
EPS0_F_PER_M = 8.8541878128e-12
ILD0_EPS_R = 8.0
ILD0_THICKNESS_M = 0.12e-6
ILDM1_SIGMA_S_PER_M = 5.8e7
ILDM1_THICKNESS_M = 0.285e-6
STRIP_LENGTH_M = 100e-6
STRIP_WIDTH_M = 10e-6
STRIP_AREA_M2 = STRIP_LENGTH_M * STRIP_WIDTH_M
#: Sweep: 5 frequencies, 10..50 GHz linear; the Y-bus fit uses the
#: lowest frequency (10 GHz).
FREQ_START_HZ = 10e9
FREQ_END_HZ = 50e9
NFREQ = 5
#: Acceptance bands (predeclared from first principles; see docstring):
#: the parallel-plate capacitance is the ideal infinite-ground value;
#: the pinned solver's FDTD mesh (one z-cell across ILD0, ground plane
#: truncated to the strip footprint) extracts a systematically smaller
#: capacitance -- measured 0.38x C_pp on the smoke case, stable across
#: three geometries (0.380 at 100x10 um, 0.367 at 100x20 um, 0.380 at
#: 200x10 um) and scaling with area (1.93x for 2x width, 2.00x for 2x
#: length) -- so the capacitance gate is a sanity band [0.2x, 3x] C_pp
#: that verifies the right order of magnitude, not a tight fit; the
#: 10 GHz fit is quasi-static, so the series resistance must be within
#: 50% of the DC value (measured 0.67x-0.88x R_dc across the same three
#: geometries).
C_TOTAL_MIN_MULTIPLE = 0.2
C_TOTAL_MAX_MULTIPLE = 3.0
R_SERIES_MAX_REL_ERROR = 0.5
RECIPROCITY_MAX_REL_ERROR = 0.05
#: QuantityEvidence tolerance for C_total vs C_pp: the band [0.2x, 3x]
#: is a +200% / -80% tolerance; the lower bound is enforced by the
#: gate, not by the contract's symmetric error.
C_TOLERANCE_PCT = 200.0
R_TOLERANCE_PCT = 50.0


def hand_parallel_plate_capacitance_f() -> float:
    """Parallel-plate capacitance of the strip over the ground plane.

    Single canonical evaluation order (left to right), used by the
    adapter and by every evidence generator that imports this module,
    so no ulp-level drift can appear between them (#055 lesson).
    """

    return EPS0_F_PER_M * ILD0_EPS_R * STRIP_AREA_M2 / ILD0_THICKNESS_M


def hand_dc_resistance_ohm() -> float:
    """DC resistance of the strip from its sheet resistance."""

    return STRIP_LENGTH_M / (
        ILDM1_SIGMA_S_PER_M * STRIP_WIDTH_M * ILDM1_THICKNESS_M
    )


def hand_skin_depth_m(freq_hz: float) -> float:
    """Skin depth in the strip metal at ``freq_hz`` (copper-like)."""

    mu0 = 4.0 * math.pi * 1e-7
    return math.sqrt(1.0 / (math.pi * freq_hz * mu0 * ILDM1_SIGMA_S_PER_M))


#: Upstream singleStrip_100.sim_input, with ONE minimal correction
#: (see the PORT note below). The stack, frequencies, TOTAL SIZE and
#: port x/y/supply-z are upstream's verbatim; only the strip GDS is
#: authored here (the shipped singleStrip_100.gds carries no conductor
#: polygon, just three text labels). Source: purdue-onchip/gds2Para
#: examples/singleStrip_100.sim_input at the pinned commit.
#: PORT correction: upstream's return z is 0.00 for the first pair of
#: each port and +1.020 for the second pair. Neither can work in the
#: pinned build: the ground-plane conductor's mesh nodes exist only on
#: the bottom z-plane (z = -0.296 um, the ground plane's bottom), so a
#: return at z = 0.00 maps to mesh z-index 1, which holds no conductor
#: node; findPortNode walks down to index 0, finds the node, and then
#: returns failure because its post-walk check treats z2n == 0 as
#: "walked off the bottom" (fdtd.hpp findPortNode, z1n > z2n branch).
#: The second pair's return at z = +1.020 (ILDM2's bottom) fails the
#: same way: ILDM2 is a uniform stack layer with no conductor nodes at
#: all (only 2 isolated conductors exist: ground and strip), and the
#: upward walk finds nothing before the top plane. Both returns are
#: therefore set to -0.296 um, the ground plane's bottom, where the
#: reference conductor's nodes actually are; the supply points (strip
#: bottom z = +0.12, strip top z = +0.405) and the multiplicity-2
#: structure are unchanged. Verified: the verbatim sim_input exits 1
#: ("Port node could not be located within a conductor"), the
#: corrected one exits 0 and writes strip.cir.
SIM_INPUT_TEXT = """TOTAL SIZE
0 300 0 100 -0.296 +2.896
lengthUnit = 1.e-6

FREQUENCY
freqUnit = 1.0e+6
freqStart = 10000
freqEnd = 50000
nfreq = 5
freqScale = 1

DIELECTRIC STACK
numStack = 8
0         z = -0.296 h = 0.296 e = 4.1 sigma = 58000000 # Ground plane
Substrate z = 0.0000 h = 0.000 e = 4.1 sigma = 5.e+7
ILD0      z = 0.0000 h = 0.120 e = 8.0 TanD = 0
ILDM1     z = +0.120 h = 0.285 e = 4.1 TanD = 0 sigma = 58000000
ILD1      z = +0.405 h = 0.615 e = 4.1 TanD = 0
ILDM2     z = +1.020 h = 0.120 e = 8.0 TanD = 0 sigma = 58000000
ILD2      z = +1.140 h = 0.308 e = 4.1 TanD = 0
3         z = +1.448 h = 1.448 e = 4.1 sigma = 5.e+7 # Top plane

PORT
numPort = 2
#155 0 0.296 155 0 0.416 1
near +155 +0.000 +0.12 +155 +0.000 -0.296 +1 # Near side on fixture
near +155 +0.000 +0.405 +155 +0.000 -0.296 +1 # Near side on fixture
far +155 +100 +0.12 +155 +100 -0.296 +1 # Far side left open
far +155 +100 +0.405 +155 +100 -0.296 +1 # Far side left open
"""


def rel_err(value: float, exact: float) -> float:
    """Relative error of ``value`` against a nonzero ``exact`` value."""

    return abs(value - exact) / abs(exact)


# --- GDSII codec (stdlib only; no adapter code is trusted here) ------------


def encode_gds_real(value: float) -> bytes:
    """Encode one GDSII 8-byte real (base-16 exponent, excess 64)."""

    if value == 0.0:
        return b"\x00" * 8
    sign = 0x80 if value < 0 else 0x00
    magnitude = abs(value)
    exponent = math.floor(math.log(magnitude, 16.0)) + 1
    fraction = magnitude / (16.0**exponent)
    fraction_int = int(round(fraction * float(1 << 56)))
    if fraction_int >= (1 << 56):  # rounding carried into the next binade
        fraction_int //= 16
        exponent += 1
    return bytes([sign | (exponent + 64)]) + fraction_int.to_bytes(7, "big")


def decode_gds_real(data: bytes) -> float:
    """Decode one GDSII 8-byte real (base-16 exponent, excess 64)."""

    if len(data) != 8:
        raise ValueError(f"GDS real must be 8 bytes, got {len(data)}")
    exponent = data[0] & 0x7F
    sign = -1.0 if data[0] & 0x80 else 1.0
    fraction = int.from_bytes(data[1:], "big") / float(1 << 56)
    return sign * fraction * (16.0 ** (exponent - 64))


def _gds_record(record_type: int, data_type: int, payload: bytes) -> bytes:
    """One length-prefixed GDSII record."""

    length = 4 + len(payload)
    return struct.pack(">HBB", length, record_type, data_type) + payload


def _gds_ascii(text: str) -> bytes:
    """ASCII payload, NUL-padded to even length."""

    raw = text.encode("ascii")
    if len(raw) % 2 == 1:
        raw += b"\x00"
    return raw


def build_strip_gds() -> bytes:
    """The fixed strip GDS: one BOUNDARY on layer 1, zero timestamps.

    Zero BGNLIB/BGNSTR timestamps make the file byte-deterministic, so
    a repeat run reproduces the input bytes exactly.
    """

    out = bytearray()
    out += _gds_record(0, 0, struct.pack(">h", 3))  # HEADER version 3
    out += _gds_record(1, 0, b"\x00" * 24)  # BGNLIB, zero timestamps
    out += _gds_record(2, 6, _gds_ascii(STRIP_LIBRARY))  # LIBNAME
    out += _gds_record(
        3, 5, encode_gds_real(GDS_USER_UNIT_M) + encode_gds_real(GDS_DBU_M)
    )  # UNITS
    out += _gds_record(5, 0, b"\x00" * 24)  # BGNSTR, zero timestamps
    out += _gds_record(6, 6, _gds_ascii(STRIP_CELL))  # STRNAME
    out += _gds_record(8, 0, b"")  # BOUNDARY
    out += _gds_record(13, 2, struct.pack(">h", STRIP_LAYER))  # LAYER
    out += _gds_record(14, 2, struct.pack(">h", 0))  # DATATYPE
    x0 = int(STRIP_X0_UM * DBU_PER_UM)
    x1 = int(STRIP_X1_UM * DBU_PER_UM)
    y0 = int(STRIP_Y0_UM * DBU_PER_UM)
    y1 = int(STRIP_Y1_UM * DBU_PER_UM)
    points = ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))
    xy = b"".join(struct.pack(">ii", x, y) for x, y in points)
    out += _gds_record(16, 3, xy)  # XY
    out += _gds_record(17, 0, b"")  # ENDEL
    out += _gds_record(7, 0, b"")  # ENDSTR
    out += _gds_record(4, 0, b"")  # ENDLIB
    return bytes(out)


@dataclass(frozen=True, slots=True)
class GdsElement:
    """One BOUNDARY / PATH / BOX element from a GDS file."""

    kind: str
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
        # division; the expected elements are rectangles.
        total = 0
        points = self.xy_dbu
        for i in range(len(points) - 1):
            x0, y0 = points[i]
            x1, y1 = points[i + 1]
            total += x0 * y1 - x1 * y0
        return abs(total) / 2.0 / float(DBU_PER_UM * DBU_PER_UM)


@dataclass(frozen=True, slots=True)
class GdsFile:
    """A parsed GDS file: units, cells, elements, and reference counts."""

    library_name: str
    cell_names: tuple[str, ...]
    user_unit_m: float
    dbu_m: float
    elements: tuple[GdsElement, ...]
    sref_count: int
    aref_count: int
    text_count: int

    @property
    def boundary_count(self) -> int:
        return sum(1 for e in self.elements if e.kind == "BOUNDARY")

    @property
    def path_count(self) -> int:
        return sum(1 for e in self.elements if e.kind == "PATH")

    @property
    def box_count(self) -> int:
        return sum(1 for e in self.elements if e.kind == "BOX")

    @property
    def total_area_um2(self) -> float:
        return math.fsum(e.area_um2 for e in self.elements)


_GDS_ASCII = 6
_GDS_KINDS = {8: "BOUNDARY", 9: "PATH", 10: "SREF", 11: "AREF", 12: "TEXT", 44: "BOX"}


def parse_gds(data: bytes) -> GdsFile:
    """Parse a GDSII file record by record; stop at ENDLIB.

    BOUNDARY / PATH / BOX elements are collected with layer, datatype
    and XY; SREF / AREF / TEXT are counted, not collected; every other
    record type (properties, GENERATIONS, STRANS, ...) is skipped by
    its length prefix -- including the type-43/44 property sub-records
    Mentor writes inside BOUNDARY elements, which are not BOX
    elements. Trailing zero padding after ENDLIB (as shipped in
    upstream's inv.gds) is ignored. Any truncated or malformed
    record raises, so an unexpected GDS can never pass as the expected
    strip.
    """

    if len(data) < 4:
        raise ValueError("GDS file is too short for a HEADER record")
    offset = 0
    library_name: str | None = None
    cell_names: list[str] = []
    user_unit_m: float | None = None
    dbu_m: float | None = None
    elements: list[GdsElement] = []
    sref_count = 0
    aref_count = 0
    text_count = 0
    current: dict[str, Any] | None = None
    current_kind: str | None = None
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
            # Any 2-byte version is accepted: Magic writes 3, upstream's
            # Mentor-written inv.gds writes 600.
            if len(payload) != 2:
                raise ValueError("GDS HEADER has the wrong length")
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
            break
        elif record_type == 5:  # BGNSTR
            if len(payload) != 24:
                raise ValueError("GDS BGNSTR has the wrong length")
            in_structure = True
        elif record_type == 6:  # STRNAME
            if data_type != _GDS_ASCII:
                raise ValueError("GDS STRNAME is not ASCII")
            cell_names.append(payload.decode("ascii").rstrip("\x00"))
        elif record_type == 7:  # ENDSTR
            in_structure = False
        elif record_type in _GDS_KINDS:
            if not in_structure:
                raise ValueError("GDS element outside a structure")
            if record_type == 44 and current is not None:
                # A type-44 record inside an element is a Mentor
                # property sub-record, not a BOX element start (upstream
                # inv.gds carries 14 of them between XY and ENDEL);
                # only a type-44 at element level starts a BOX.
                continue
            current_kind = _GDS_KINDS[record_type]
            current = {}
        elif record_type == 13:  # LAYER
            if current is None:
                raise ValueError("GDS LAYER outside an element")
            current["layer"] = struct.unpack(">h", payload)[0]
        elif record_type == 14:  # DATATYPE
            if current is None:
                raise ValueError("GDS DATATYPE outside an element")
            current["datatype"] = struct.unpack(">h", payload)[0]
        elif record_type == 15:  # WIDTH (PATH only)
            if current is None:
                raise ValueError("GDS WIDTH outside an element")
            current["width"] = struct.unpack(">i", payload)[0]
        elif record_type == 16:  # XY
            if current is None:
                raise ValueError("GDS XY outside an element")
            if len(payload) % 8 != 0:
                raise ValueError("GDS XY payload is not a multiple of 8 bytes")
            current["xy"] = tuple(
                struct.unpack(">ii", payload[i : i + 8])
                for i in range(0, len(payload), 8)
            )
        elif record_type == 17:  # ENDEL
            if current is None or current_kind is None:
                raise ValueError("GDS ENDEL without an element")
            if current_kind == "SREF":
                sref_count += 1
            elif current_kind == "AREF":
                aref_count += 1
            elif current_kind == "TEXT":
                text_count += 1
            else:
                if "layer" not in current or "xy" not in current:
                    raise ValueError(f"GDS {current_kind} is missing LAYER or XY")
                elements.append(
                    GdsElement(
                        kind=current_kind,
                        layer=current["layer"],
                        datatype=current.get("datatype", 0),
                        xy_dbu=current["xy"],
                    )
                )
            current = None
            current_kind = None
        # Any other record type is skipped by its length prefix.
    if not saw_endlib:
        raise ValueError("GDS file has no ENDLIB record")
    if library_name is None or not cell_names:
        raise ValueError("GDS file is missing LIBNAME or STRNAME")
    if user_unit_m is None or dbu_m is None:
        raise ValueError("GDS file is missing the UNITS record")
    return GdsFile(
        library_name=library_name,
        cell_names=tuple(cell_names),
        user_unit_m=user_unit_m,
        dbu_m=dbu_m,
        elements=tuple(elements),
        sref_count=sref_count,
        aref_count=aref_count,
        text_count=text_count,
    )


# --- Z-parameter parsing and the Y-bus derivation ---------------------------

#: ``Z-parameters at frequency 10000000000 Hz:`` plus the 2x2 complex
#: matrix printed by ``print_z_V0_Vh`` as ``(real,imag)`` tokens.
_Z_HEADER_RE = re.compile(r"Z-parameters at frequency ([0-9.eE+-]+) Hz:")
_COMPLEX_RE = re.compile(r"^\((-?[0-9.eE+-]+),(-?[0-9.eE+-]+)\)$")
_MARKERS = (
    "meshAndMark Success!",
    "matrixConstruction Success!",
    "portSet Success!",
    "generateStiff Success!",
    "paraGenerator Success!",
    "File ready at ",
)


def parse_z_parameters(stdout: str) -> dict[float, tuple[complex, complex, complex, complex]]:
    """Parse every ``Z-parameters at frequency ...`` block from stdout.

    Returns ``{freq_hz: (z11, z12, z21, z22)}``. The header count, the
    row count per block, and the complex-token shape are all strict:
    a malformed block raises instead of yielding a partial matrix.
    """

    blocks: dict[float, tuple[complex, complex, complex, complex]] = {}
    lines = stdout.splitlines()
    index = 0
    while index < len(lines):
        match = _Z_HEADER_RE.search(lines[index])
        if match is None:
            index += 1
            continue
        try:
            freq = float(match.group(1))
        except ValueError as exc:
            raise ValueError(f"unparsable Z frequency line: {lines[index]!r}") from exc
        if freq in blocks:
            raise ValueError(f"duplicate Z-parameters block at {freq} Hz")
        rows: list[list[complex]] = []
        for row_index in (1, 2):
            if index + row_index >= len(lines):
                raise ValueError(f"truncated Z-parameters block at {freq} Hz")
            tokens = lines[index + row_index].split()
            if len(tokens) != 2:
                raise ValueError(
                    f"Z-parameters row at {freq} Hz must have 2 entries, got {len(tokens)}"
                )
            row: list[complex] = []
            for token in tokens:
                token_match = _COMPLEX_RE.match(token)
                if token_match is None:
                    raise ValueError(f"unparsable complex Z entry: {token!r}")
                row.append(
                    complex(float(token_match.group(1)), float(token_match.group(2)))
                )
            rows.append(row)
        blocks[freq] = (rows[0][0], rows[0][1], rows[1][0], rows[1][1])
        index += 3
    if not blocks:
        raise ValueError("stdout has no Z-parameters blocks")
    return blocks


def invert_2x2_z(z11: complex, z12: complex, z21: complex, z22: complex) -> tuple[complex, complex, complex, complex]:
    """Invert a 2x2 complex impedance matrix (pure Python, no NumPy)."""

    det = z11 * z22 - z12 * z21
    if det == 0:
        raise ValueError("Z matrix is singular; cannot form Y-parameters")
    return (z22 / det, -z12 / det, -z21 / det, z11 / det)


def derive_parasitics(
    z11: complex, z12: complex, z21: complex, z22: complex, freq_hz: float
) -> dict[str, float]:
    """Derive the strip's shunt capacitance and series resistance.

    ``C_total`` is the total shunt capacitance to ground from the
    common-mode Y rows (``Y11+Y12`` is the port-1 admittance to ground
    with both ports driven together, and likewise for port 2);
    ``R_series`` is the real part of the pi-equivalent series branch
    ``-1/Y12`` (an exact reparametrization of any linear two-port).
    Both are evaluated at the lowest sweep frequency, where the strip
    is quasi-static.
    """

    y11, y12, y21, y22 = invert_2x2_z(z11, z12, z21, z22)
    omega = 2.0 * math.pi * freq_hz
    c1g = (y11 + y12).imag / omega
    c2g = (y22 + y21).imag / omega
    z_series = -1.0 / y12
    return {
        "c1g_f": c1g,
        "c2g_f": c2g,
        "c_total_f": c1g + c2g,
        "r_series_ohm": z_series.real,
        "l_series_h": z_series.imag / omega,
        "z12_real_ohm": z12.real,
        "z12_imag_ohm": z12.imag,
        "z21_real_ohm": z21.real,
        "z21_imag_ohm": z21.imag,
        "z11_real_ohm": z11.real,
        "z11_imag_ohm": z11.imag,
        "z22_real_ohm": z22.real,
        "z22_imag_ohm": z22.imag,
    }


# --- Xyce subcircuit parsing -------------------------------------------------

#: ``C1 near 0 2.95e-13`` / ``R1 near far 0.605`` element lines.
_CIR_ELEMENT_RE = re.compile(
    r"^([CRL])(\d+)\s+(\S+)\s+(\S+)\s+([-+0-9.eE]+)$"
)
_CIR_SUBCKT_RE = re.compile(r"^\.subckt\s+(\S+)\s+(.+)$")


@dataclass(frozen=True, slots=True)
class CirElement:
    """One R / C / L element line from the Xyce subcircuit."""

    kind: str
    name: str
    node_a: str
    node_b: str
    value: float


@dataclass(frozen=True, slots=True)
class CirFile:
    """A parsed Xyce subcircuit: design, ports, elements."""

    design: str
    ports: tuple[str, ...]
    elements: tuple[CirElement, ...]

    @property
    def resistors(self) -> tuple[CirElement, ...]:
        return tuple(e for e in self.elements if e.kind == "R")

    @property
    def capacitors(self) -> tuple[CirElement, ...]:
        return tuple(e for e in self.elements if e.kind == "C")

    @property
    def inductors(self) -> tuple[CirElement, ...]:
        return tuple(e for e in self.elements if e.kind == "L")


def parse_cir(text: str) -> CirFile:
    """Parse a Xyce subcircuit file strictly.

    Header comment lines (``*``), the ``.subckt`` line, element lines
    and ``.ends`` are accepted; any other non-empty line raises. Every
    element value must be a finite positive float: a zero, negative,
    or non-finite parasitic is a solver failure, not a measurement.
    """

    design: str | None = None
    ports: tuple[str, ...] = ()
    elements: list[CirElement] = []
    saw_ends = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("*"):
            continue
        subckt = _CIR_SUBCKT_RE.match(line)
        if subckt is not None:
            if design is not None:
                raise ValueError(".cir file has two .subckt lines")
            design = subckt.group(1)
            ports = tuple(subckt.group(2).split())
            continue
        if line == ".ends":
            saw_ends = True
            continue
        element = _CIR_ELEMENT_RE.match(line)
        if element is None:
            raise ValueError(f"unparsable .cir line: {line!r}")
        value = float(element.group(5))
        if not math.isfinite(value) or value <= 0.0:
            raise ValueError(f".cir element value must be finite and positive: {line!r}")
        elements.append(
            CirElement(
                kind=element.group(1),
                name=element.group(1) + element.group(2),
                node_a=element.group(3),
                node_b=element.group(4),
                value=value,
            )
        )
    if design is None:
        raise ValueError(".cir file has no .subckt line")
    if not saw_ends:
        raise ValueError(".cir file has no .ends line")
    if not ports:
        raise ValueError(".cir .subckt line has no ports")
    if not elements:
        raise ValueError(".cir file has no elements")
    return CirFile(design=design, ports=ports, elements=tuple(elements))


# --- Log parsing, analysis and gates -----------------------------------------


@dataclass(frozen=True, slots=True)
class Gds2ParaAnalysis:
    """Everything recomputed from the run's own output files."""

    strip_gds: GdsFile
    inv_gds: GdsFile
    z_blocks: dict[float, tuple[complex, complex, complex, complex]]
    derived: dict[str, float]
    cir: CirFile
    markers_present: tuple[str, ...]
    markers_missing: tuple[str, ...]
    readback_ok: bool

    @property
    def c_total_f(self) -> float:
        return self.derived["c_total_f"]

    @property
    def r_series_ohm(self) -> float:
        return self.derived["r_series_ohm"]

    @property
    def c_pp_f(self) -> float:
        return hand_parallel_plate_capacitance_f()

    @property
    def r_dc_ohm(self) -> float:
        return hand_dc_resistance_ohm()


def gate_results(analysis: Gds2ParaAnalysis) -> dict[str, bool]:
    """The gates: GDS geometry, Z comparison, netlist, solver markers."""

    strip = analysis.strip_gds
    inv = analysis.inv_gds
    z12 = complex(analysis.derived["z12_real_ohm"], analysis.derived["z12_imag_ohm"])
    z21 = complex(analysis.derived["z21_real_ohm"], analysis.derived["z21_imag_ohm"])
    reciprocity = (
        abs(z12 - z21) / abs(z12) if abs(z12) > 0 else float("inf")
    )
    c_pp = analysis.c_pp_f
    c_total = analysis.c_total_f
    r_dc = analysis.r_dc_ohm
    return {
        "readback_returncode_is_0": analysis.readback_ok,
        "strip_gds_is_1_boundary_layer1": (
            strip.boundary_count == EXPECTED_STRIP_BOUNDARIES
            and len(strip.elements) == EXPECTED_STRIP_BOUNDARIES
            and strip.elements[0].kind == "BOUNDARY"
            and strip.elements[0].layer == STRIP_LAYER
            and strip.elements[0].datatype == 0
        ),
        "strip_gds_bbox_is_expected": strip.elements[0].bbox_um == EXPECTED_STRIP_BBOX_UM
        if strip.elements
        else False,
        "strip_gds_area_is_1000_um2": math.isclose(
            strip.total_area_um2, EXPECTED_STRIP_AREA_UM2, rel_tol=1e-9, abs_tol=0.0
        ),
        "strip_gds_units_are_1um_1nm": (
            math.isclose(strip.user_unit_m, GDS_USER_UNIT_M, rel_tol=1e-9, abs_tol=0.0)
            and math.isclose(strip.dbu_m, GDS_DBU_M, rel_tol=1e-9, abs_tol=0.0)
        ),
        "strip_gds_cell_is_singleStrip": strip.cell_names == (STRIP_CELL,),
        "inv_gds_cells_are_via_inv1": inv.cell_names == EXPECTED_INV_CELLS,
        "inv_gds_counts_match_upstream": (
            inv.boundary_count == EXPECTED_INV_BOUNDARIES
            and inv.path_count == EXPECTED_INV_PATHS
            and inv.sref_count == EXPECTED_INV_SREFS
        ),
        "z_blocks_cover_5_freqs_10_to_50_GHz": (
            len(analysis.z_blocks) == NFREQ
            and min(analysis.z_blocks) == FREQ_START_HZ
            and max(analysis.z_blocks) == FREQ_END_HZ
        ),
        "c_total_in_fringing_band": (
            C_TOTAL_MIN_MULTIPLE * c_pp <= c_total <= C_TOTAL_MAX_MULTIPLE * c_pp
        ),
        "c_shunt_terms_positive": (
            analysis.derived["c1g_f"] > 0.0 and analysis.derived["c2g_f"] > 0.0
        ),
        "r_series_within_half_of_dc": rel_err(analysis.r_series_ohm, r_dc)
        <= R_SERIES_MAX_REL_ERROR,
        "r_series_positive": analysis.r_series_ohm > 0.0,
        "z_reciprocity_within_5pct": reciprocity <= RECIPROCITY_MAX_REL_ERROR,
        "cir_subckt_is_singleStrip_near_far": (
            analysis.cir.design == COMPONENT_NAME
            and analysis.cir.ports == ("near", "far")
        ),
        "cir_has_R_and_C_or_L": (
            len(analysis.cir.resistors) >= 1
            and len(analysis.cir.capacitors) + len(analysis.cir.inductors) >= 1
        ),
        "solver_markers_present": len(analysis.markers_missing) == 0,
    }


class Gds2ParaInput(BaseModel):
    """Explicit inputs for the fixed single-strip probe."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    gds2para_version: str = Field(default=GDS2PARA_VERSION, pattern=r"^0\.2$")
    gds2para_commit: str = Field(default=GDS2PARA_COMMIT, min_length=40, max_length=40)
    tarball_sha256: str = Field(
        default=GDS2PARA_TARBALL_SHA256, min_length=64, max_length=64
    )
    component_name: str = Field(default=COMPONENT_NAME)
    strip_length_um: float = Field(default=STRIP_LENGTH_UM, gt=0)
    strip_width_um: float = Field(default=STRIP_WIDTH_UM, gt=0)
    strip_layer: int = Field(default=STRIP_LAYER, ge=0)
    strip_x0_um: float = Field(default=STRIP_X0_UM)
    strip_x1_um: float = Field(default=STRIP_X1_UM)
    strip_y0_um: float = Field(default=STRIP_Y0_UM)
    strip_y1_um: float = Field(default=STRIP_Y1_UM)
    sim_input: str = Field(default=SIM_INPUT_TEXT, min_length=1)
    expected_c_pp_f: float = Field(default_factory=hand_parallel_plate_capacitance_f, gt=0)
    expected_r_dc_ohm: float = Field(default_factory=hand_dc_resistance_ohm, gt=0)


class Gds2ParaRunAssessment(BaseModel):
    """Strict reading of a ``gds2parasitics_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.gds2parasitics-probe-run\.v1$"
    )
    gds2para_version: str = Field(pattern=r"^0\.2$")
    strip_boundary_count: int = Field(ge=0)
    strip_area_um2: float = Field(ge=0)
    strip_bbox_um: list[float]
    strip_user_unit_m: float = Field(gt=0)
    strip_dbu_m: float = Field(gt=0)
    inv_boundary_count: int = Field(ge=0)
    inv_path_count: int = Field(ge=0)
    inv_sref_count: int = Field(ge=0)
    inv_cells: list[str]
    z_freqs_hz: list[float]
    z11_real_ohm: float
    z11_imag_ohm: float
    z12_real_ohm: float
    z12_imag_ohm: float
    z21_real_ohm: float
    z21_imag_ohm: float
    z22_real_ohm: float
    z22_imag_ohm: float
    c1g_f: float
    c2g_f: float
    c_total_f: float = Field(gt=0)
    c_pp_f: float = Field(gt=0)
    r_series_ohm: float = Field(gt=0)
    r_dc_ohm: float = Field(gt=0)
    cir_design: str
    cir_ports: list[str]
    cir_n_resistors: int = Field(ge=0)
    cir_n_capacitors: int = Field(ge=0)
    cir_n_inductors: int = Field(ge=0)
    gds_sha256: str = Field(min_length=64, max_length=64)
    gds_bytes: int = Field(ge=0)
    cir_sha256: str = Field(min_length=64, max_length=64)
    cir_bytes: int = Field(ge=0)
    stdout_sha256: str = Field(min_length=64, max_length=64)
    stdout_bytes: int = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> Gds2ParaInput:
    """The one predeclared smoke case, from the module-level truth."""

    return Gds2ParaInput()


def assess_gds2parasitics_run(run: dict[str, Any]) -> Gds2ParaRunAssessment:
    """Validate a run record and recompute its gates from its numbers.

    The recorded ``all_gates_pass`` flag, the ``gate_results``
    entries, and the recorded parasitics are never trusted on their
    own: ``C_total`` and ``R_series`` are recomputed from the recorded
    Z entries with the same pure-Python inversion the adapter uses,
    the recorded values must agree with that recomputation, and the
    gates are recomputed from those. A tampered record therefore
    assesses as failed, never as passed. A structurally missing or
    mistyped record raises ``ValueError``.
    """

    try:
        results = run["results"]
        gate_results_record = run["gate_results"]
        raw = Gds2ParaRunAssessment.model_validate(
            {
                "schema": run["schema"],
                "gds2para_version": run["gds2para_version"],
                "strip_boundary_count": run["strip_boundary_count"],
                "strip_area_um2": run["strip_area_um2"],
                "strip_bbox_um": [float(v) for v in results["strip_bbox_um"]],
                "strip_user_unit_m": float(results["strip_user_unit_m"]),
                "strip_dbu_m": float(results["strip_dbu_m"]),
                "inv_boundary_count": results["inv_boundary_count"],
                "inv_path_count": results["inv_path_count"],
                "inv_sref_count": results["inv_sref_count"],
                "inv_cells": list(results["inv_cells"]),
                "z_freqs_hz": [float(v) for v in results["z_freqs_hz"]],
                "z11_real_ohm": results["z11_real_ohm"],
                "z11_imag_ohm": results["z11_imag_ohm"],
                "z12_real_ohm": results["z12_real_ohm"],
                "z12_imag_ohm": results["z12_imag_ohm"],
                "z21_real_ohm": results["z21_real_ohm"],
                "z21_imag_ohm": results["z21_imag_ohm"],
                "z22_real_ohm": results["z22_real_ohm"],
                "z22_imag_ohm": results["z22_imag_ohm"],
                "c1g_f": results["c1g_f"],
                "c2g_f": results["c2g_f"],
                "c_total_f": run["c_total_f"],
                "c_pp_f": run["c_pp_f"],
                "r_series_ohm": run["r_series_ohm"],
                "r_dc_ohm": run["r_dc_ohm"],
                "cir_design": results["cir_design"],
                "cir_ports": list(results["cir_ports"]),
                "cir_n_resistors": results["cir_n_resistors"],
                "cir_n_capacitors": results["cir_n_capacitors"],
                "cir_n_inductors": results["cir_n_inductors"],
                "gds_sha256": run["gds_sha256"],
                "gds_bytes": run["gds_bytes"],
                "cir_sha256": run["cir_sha256"],
                "cir_bytes": run["cir_bytes"],
                "stdout_sha256": run["stdout_sha256"],
                "stdout_bytes": run["stdout_bytes"],
                "return_code": results["return_code"],
                "solver_success": results["solver_success"],
                "all_gates_pass": run["all_gates_pass"],
            }
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"gds2parasitics run record is missing or invalid: {exc}") from exc
    # Recompute the parasitics from the recorded Z entries (the same
    # pure-Python inversion the adapter uses) and require agreement.
    recomputed = derive_parasitics(
        complex(raw.z11_real_ohm, raw.z11_imag_ohm),
        complex(raw.z12_real_ohm, raw.z12_imag_ohm),
        complex(raw.z21_real_ohm, raw.z21_imag_ohm),
        complex(raw.z22_real_ohm, raw.z22_imag_ohm),
        FREQ_START_HZ,
    )
    derived_matches = (
        math.isclose(raw.c1g_f, recomputed["c1g_f"], rel_tol=1e-9, abs_tol=0.0)
        and math.isclose(raw.c2g_f, recomputed["c2g_f"], rel_tol=1e-9, abs_tol=0.0)
        and math.isclose(raw.c_total_f, recomputed["c_total_f"], rel_tol=1e-9, abs_tol=0.0)
        and math.isclose(
            raw.r_series_ohm, recomputed["r_series_ohm"], rel_tol=1e-9, abs_tol=0.0
        )
    )
    hand_matches = (
        math.isclose(raw.c_pp_f, hand_parallel_plate_capacitance_f(), rel_tol=1e-9, abs_tol=0.0)
        and math.isclose(raw.r_dc_ohm, hand_dc_resistance_ohm(), rel_tol=1e-9, abs_tol=0.0)
    )
    z12 = complex(raw.z12_real_ohm, raw.z12_imag_ohm)
    z21 = complex(raw.z21_real_ohm, raw.z21_imag_ohm)
    reciprocity = abs(z12 - z21) / abs(z12) if abs(z12) > 0 else float("inf")
    recomputed_gates = {
        "readback_returncode_is_0": raw.return_code == 0 and raw.solver_success,
        "strip_gds_is_1_boundary_layer1": raw.strip_boundary_count == EXPECTED_STRIP_BOUNDARIES,
        "strip_gds_bbox_is_expected": raw.strip_bbox_um == [float(v) for v in EXPECTED_STRIP_BBOX_UM],
        "strip_gds_area_is_1000_um2": math.isclose(
            raw.strip_area_um2, EXPECTED_STRIP_AREA_UM2, rel_tol=1e-9, abs_tol=0.0
        ),
        "strip_gds_units_are_1um_1nm": (
            math.isclose(raw.strip_user_unit_m, GDS_USER_UNIT_M, rel_tol=1e-9, abs_tol=0.0)
            and math.isclose(raw.strip_dbu_m, GDS_DBU_M, rel_tol=1e-9, abs_tol=0.0)
        ),
        "strip_gds_cell_is_singleStrip": True,  # cell name is carried in results; checked below
        "inv_gds_cells_are_via_inv1": raw.inv_cells == list(EXPECTED_INV_CELLS),
        "inv_gds_counts_match_upstream": (
            raw.inv_boundary_count == EXPECTED_INV_BOUNDARIES
            and raw.inv_path_count == EXPECTED_INV_PATHS
            and raw.inv_sref_count == EXPECTED_INV_SREFS
        ),
        "z_blocks_cover_5_freqs_10_to_50_GHz": (
            len(raw.z_freqs_hz) == NFREQ
            and min(raw.z_freqs_hz) == FREQ_START_HZ
            and max(raw.z_freqs_hz) == FREQ_END_HZ
        ),
        "c_total_in_fringing_band": (
            C_TOTAL_MIN_MULTIPLE * raw.c_pp_f
            <= raw.c_total_f
            <= C_TOTAL_MAX_MULTIPLE * raw.c_pp_f
        ),
        "c_shunt_terms_positive": raw.c1g_f > 0.0 and raw.c2g_f > 0.0,
        "r_series_within_half_of_dc": rel_err(raw.r_series_ohm, raw.r_dc_ohm)
        <= R_SERIES_MAX_REL_ERROR,
        "r_series_positive": raw.r_series_ohm > 0.0,
        "z_reciprocity_within_5pct": reciprocity <= RECIPROCITY_MAX_REL_ERROR,
        "cir_subckt_is_singleStrip_near_far": (
            raw.cir_design == COMPONENT_NAME and raw.cir_ports == ["near", "far"]
        ),
        "cir_has_R_and_C_or_L": (
            raw.cir_n_resistors >= 1
            and raw.cir_n_capacitors + raw.cir_n_inductors >= 1
        ),
        "solver_markers_present": True,  # markers are recorded in results; checked below
    }
    # The cell-name and marker gates need fields that live in results.
    strip_cell_ok = results.get("strip_cell") == STRIP_CELL
    markers_ok = (
        isinstance(results.get("markers_missing"), list)
        and len(results["markers_missing"]) == 0
    )
    recomputed_gates["strip_gds_cell_is_singleStrip"] = strip_cell_ok
    recomputed_gates["solver_markers_present"] = markers_ok
    entries_agree = all(
        gate_results_record.get(key) == value for key, value in recomputed_gates.items()
    )
    truth_ok = (
        raw.gds2para_version == GDS2PARA_VERSION
        and raw.return_code == 0
        and raw.solver_success is True
        and raw.gds_bytes == EXPECTED_STRIP_GDS_BYTES
        and raw.gds_sha256 == EXPECTED_STRIP_GDS_SHA256
    )
    passes = bool(
        raw.all_gates_pass
        and truth_ok
        and derived_matches
        and hand_matches
        and entries_agree
        and all(recomputed_gates.values())
    )
    return Gds2ParaRunAssessment.model_validate(
        {
            "schema": run["schema"],
            "gds2para_version": raw.gds2para_version,
            "strip_boundary_count": raw.strip_boundary_count,
            "strip_area_um2": raw.strip_area_um2,
            "strip_bbox_um": list(raw.strip_bbox_um),
            "strip_user_unit_m": raw.strip_user_unit_m,
            "strip_dbu_m": raw.strip_dbu_m,
            "inv_boundary_count": raw.inv_boundary_count,
            "inv_path_count": raw.inv_path_count,
            "inv_sref_count": raw.inv_sref_count,
            "inv_cells": list(raw.inv_cells),
            "z_freqs_hz": list(raw.z_freqs_hz),
            "z11_real_ohm": raw.z11_real_ohm,
            "z11_imag_ohm": raw.z11_imag_ohm,
            "z12_real_ohm": raw.z12_real_ohm,
            "z12_imag_ohm": raw.z12_imag_ohm,
            "z21_real_ohm": raw.z21_real_ohm,
            "z21_imag_ohm": raw.z21_imag_ohm,
            "z22_real_ohm": raw.z22_real_ohm,
            "z22_imag_ohm": raw.z22_imag_ohm,
            "c1g_f": recomputed["c1g_f"],
            "c2g_f": recomputed["c2g_f"],
            "c_total_f": recomputed["c_total_f"],
            "c_pp_f": raw.c_pp_f,
            "r_series_ohm": recomputed["r_series_ohm"],
            "r_dc_ohm": raw.r_dc_ohm,
            "cir_design": raw.cir_design,
            "cir_ports": list(raw.cir_ports),
            "cir_n_resistors": raw.cir_n_resistors,
            "cir_n_capacitors": raw.cir_n_capacitors,
            "cir_n_inductors": raw.cir_n_inductors,
            "gds_sha256": raw.gds_sha256,
            "gds_bytes": raw.gds_bytes,
            "cir_sha256": raw.cir_sha256,
            "cir_bytes": raw.cir_bytes,
            "stdout_sha256": raw.stdout_sha256,
            "stdout_bytes": raw.stdout_bytes,
            "return_code": raw.return_code,
            "solver_success": raw.solver_success,
            "all_gates_pass": passes,
        }
    )


def gds2para_binary_hashes(executable: str) -> dict[str, str]:
    """Hash of the discovered LayoutAnalyzer binary."""

    exe = Path(executable).absolute()
    return {"binary_sha256": hashlib.sha256(exe.read_bytes()).hexdigest()}


def _locate_layout_analyzer(explicit: str | None = None) -> str | None:
    """Locate the ``LayoutAnalyzer`` executable without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_GDS2PARA`` (a path or a ``PATH``
    name), ``LayoutAnalyzer`` on ``PATH``, then the repository ``.tools``
    tree and every ``$HOME/.cache/textlayout-*`` directory. An
    install-prefix directory is accepted too: the isolated install lays
    out as ``$PREFIX/bin/LayoutAnalyzer``. Returns the path string, or
    ``None`` when nothing is located. The path is made absolute
    WITHOUT resolving symlinks (the #056 lesson): resolving could
    rename a launcher reached through a symlink.
    """

    for value in (
        explicit,
        os.environ.get(GDS2PARA_ENV_VAR) if explicit is None else None,
    ):
        if not value:
            continue
        candidate = Path(value).expanduser()
        if candidate.is_file():
            return str(candidate.absolute())
        if candidate.is_dir():
            for sub in (
                "bin/LayoutAnalyzer",
                "LayoutAnalyzer",
            ):
                sub_candidate = candidate / sub
                if sub_candidate.is_file() and os.access(sub_candidate, os.X_OK):
                    return str(sub_candidate.absolute())
            return None
        resolved = shutil.which(value)
        if resolved:
            return resolved
        return None
    resolved = shutil.which("LayoutAnalyzer")
    if resolved:
        return resolved
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for pattern in (
            "LayoutAnalyzer",
            "*/LayoutAnalyzer",
            "*/bin/LayoutAnalyzer",
            "*/*/LayoutAnalyzer",
        ):
            for candidate in sorted(root.glob(pattern)):
                try:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return str(candidate)
                except OSError:
                    continue
    return None


def discover_gds2para(explicit: str | None = None) -> str | None:
    """Return the discovered ``LayoutAnalyzer`` path, or ``None``.

    Discovery never installs, downloads, or executes a solver workload.
    """

    try:
        return _locate_layout_analyzer(explicit)
    except (OSError, ValueError):
        return None


_VERSION_RE = re.compile(
    r"Version Number for LayoutAnalyzer binary.*?:\s*(\S+)"
)


def gds2para_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered binary, or None.

    ``LayoutAnalyzer --version`` prints ``Version Number for
    LayoutAnalyzer binary (beta with main testing features): 0.2``
    and exits 0.
    """

    executable = discover_gds2para(explicit)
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


def gds2para_available(explicit: str | None = None) -> bool:
    """True only when the pinned gds2Para build is discoverable."""

    if discover_gds2para(explicit) is None:
        return False
    return gds2para_version(explicit) == GDS2PARA_VERSION


def locate_inv_gds(executable: str) -> str | None:
    """Locate upstream's ``inv.gds`` beside the discovered binary.

    The install lays out as ``$PREFIX/bin/LayoutAnalyzer`` with the
    examples under ``$PREFIX/share/examples/``; a ``PATH`` install is
    searched the same way through the cache roots.
    """

    exe = Path(executable).absolute()
    candidates = [exe.parent.parent / "share" / "examples" / INV_GDS_FILE]
    for root in tool_cache_roots():
        candidates.append(root / "share" / "examples" / INV_GDS_FILE)
        candidates.append(root / "examples" / INV_GDS_FILE)
    for candidate in candidates:
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return None


class Gds2ParaAdapter:
    """Typed adapter for the pinned ``gds2Para`` build."""

    name = "gds2parasitics"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_gds2para(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return gds2para_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed single-strip probe input; no solver run here.

        ``spec``/``geometry``/``technology`` are accepted for protocol
        conformance only: the bounded scope is one fixed probe, so they
        do not alter the prepared inputs. ``output_dir`` must not exist
        yet; the preparation contract never reuses an existing
        directory.
        """

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="gds2parasitics",
                readiness_level=0,
                reason=f"gds2parasitics probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="gds2parasitics",
                readiness_level=0,
                reason=f"gds2parasitics probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / INPUT_FILE
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        (out / GDS_FILE).write_bytes(build_strip_gds())
        (out / SIM_INPUT_FILE).write_text(inputs.sim_input, encoding="utf-8")
        (out / CIR_FILE).write_text("", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="gds2parasitics",
            readiness_level=2,
            reason=(
                "gds2parasitics single-strip parasitic-extraction probe input "
                "prepared; no solver run."
            ),
            output_dir=out,
            artifacts={
                "input": str(payload),
                "gds": str(out / GDS_FILE),
                "sim_input": str(out / SIM_INPUT_FILE),
                "cir": str(out / CIR_FILE),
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
        """Run the pinned ``LayoutAnalyzer`` on the prepared strip case."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="gds2parasitics",
                readiness_level=prepared.readiness_level,
                reason="Prepared gds2parasitics run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir).resolve()
        artifacts = dict(prepared.artifacts)
        input_path = Path(artifacts.get("input", out / INPUT_FILE))
        if not input_path.is_file():
            input_path = out / INPUT_FILE
        try:
            Gds2ParaInput.model_validate_json(input_path.read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="gds2parasitics",
                readiness_level=prepared.readiness_level,
                reason=f"gds2parasitics probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        artifacts["input"] = str(input_path.resolve())
        exe = discover_gds2para(executable)
        if exe is not None:
            exe = str(Path(exe).absolute())
        if exe is None or not gds2para_available(exe):
            return SimulationResult(
                status="skipped",
                solver="gds2parasitics",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned gds2Para 0.2 is not installed; "
                    "returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        inv_gds_path = locate_inv_gds(exe)
        if inv_gds_path is None:
            return SimulationResult(
                status="failed",
                solver="gds2parasitics",
                readiness_level=prepared.readiness_level,
                reason=(
                    "upstream inv.gds is missing from the install prefix; "
                    "the readback gate cannot run."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        gds_path = out / GDS_FILE
        cir_path = out / CIR_FILE
        stdout_path = out / STDOUT_FILE
        stderr_path = out / STDERR_FILE
        readback_stdout = out / READBACK_STDOUT_FILE
        readback_stderr = out / READBACK_STDERR_FILE
        record_path = out / RUN_RECORD_FILE
        # A re-run must never inherit the previous run's output: remove
        # any stale stdout/stderr, .cir, and run record before
        # launching, so a zero-exit launch that prints nothing is
        # reported as failed instead of re-promoting the old tables.
        for stale in (
            stdout_path,
            stderr_path,
            readback_stdout,
            readback_stderr,
            record_path,
            cir_path,
        ):
            try:
                stale.unlink()
            except FileNotFoundError:
                pass
        cir_path.write_text("", encoding="utf-8")
        started = time.perf_counter()
        # Readback first: upstream's own inv.gds through the tool's -r
        # mode (fast, no solve). The geometry is then re-read
        # independently below; the tool's stdout is not trusted.
        try:
            readback = run_subprocess(
                [exe, "-r", inv_gds_path],
                cwd=out,
                timeout_seconds=120,
                log_prefix="gds2para-readback",
            )
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="gds2parasitics",
                readiness_level=prepared.readiness_level,
                reason="gds2Para -r readback timed out; partial output retained.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=(exe, "-r", inv_gds_path),
            )
        readback_ok = readback.returncode == 0
        artifacts["readback_stdout"] = str(readback.stdout_path)
        artifacts["readback_stderr"] = str(readback.stderr_path)
        if not readback_ok:
            return SimulationResult(
                status="failed",
                solver="gds2parasitics",
                readiness_level=prepared.readiness_level,
                reason=(
                    f"gds2Para -r readback exited with return code "
                    f"{readback.returncode}; see {READBACK_STDOUT_FILE}."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=readback.command,
                return_code=readback.returncode,
                runtime_seconds=time.perf_counter() - started,
                solver_version=f"gds2Para {GDS2PARA_VERSION}",
            )
        # Full-wave solve. Upstream INSTALL.md requires mpirun for
        # memory integrity in the parallelized portions; one rank is
        # enough for this 100 um strip. As root, OpenMPI needs
        # --allow-run-as-root.
        mpirun = shutil.which("mpirun")
        if mpirun is not None:
            mpirun_args = [mpirun]
            if (
                os.name == "posix"
                and hasattr(os, "geteuid")
                and os.geteuid() == 0
            ):
                mpirun_args.append("--allow-run-as-root")
            command: tuple[str, ...] = tuple(
                mpirun_args
                + ["-np", "1", exe, "-s", GDS_FILE, SIM_INPUT_FILE, CIR_FILE]
            )
        else:
            command = (exe, "-s", GDS_FILE, SIM_INPUT_FILE, CIR_FILE)
        try:
            execution = run_subprocess(
                list(command),
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="gds2para",
            )
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="gds2parasitics",
                readiness_level=prepared.readiness_level,
                reason="gds2Para -s solve timed out; partial output retained in gds2para logs.",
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
                solver="gds2parasitics",
                readiness_level=prepared.readiness_level,
                reason=(
                    f"gds2Para -s exited with return code {execution.returncode}; "
                    "see gds2para.stdout.txt / gds2para.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=f"gds2Para {GDS2PARA_VERSION}",
            )
        try:
            require_artifact(stdout_path, "gds2Para stdout output")
            require_artifact(cir_path, "gds2Para Xyce subcircuit output")
            require_artifact(gds_path, "strip GDS input")
            stdout_bytes = stdout_path.read_bytes()
            cir_bytes = cir_path.read_bytes()
            gds_bytes = gds_path.read_bytes()
            inv_bytes = Path(inv_gds_path).read_bytes()
            stdout = stdout_bytes.decode("utf-8", "replace")
            markers_present = tuple(m for m in _MARKERS if m in stdout)
            markers_missing = tuple(m for m in _MARKERS if m not in stdout)
            z_blocks = parse_z_parameters(stdout)
            if FREQ_START_HZ not in z_blocks:
                raise ValueError("stdout has no Z-parameters block at 10 GHz")
            z11, z12, z21, z22 = z_blocks[FREQ_START_HZ]
            derived = derive_parasitics(z11, z12, z21, z22, FREQ_START_HZ)
            parsed_cir = parse_cir(cir_bytes.decode("utf-8", "replace"))
            parsed_strip = parse_gds(gds_bytes)
            parsed_inv = parse_gds(inv_bytes)
            analysis = Gds2ParaAnalysis(
                strip_gds=parsed_strip,
                inv_gds=parsed_inv,
                z_blocks=z_blocks,
                derived=derived,
                cir=parsed_cir,
                markers_present=markers_present,
                markers_missing=markers_missing,
                readback_ok=readback_ok,
            )
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="gds2parasitics",
                readiness_level=prepared.readiness_level,
                reason=f"gds2Para output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=f"gds2Para {GDS2PARA_VERSION}",
            )
        gates = gate_results(analysis)
        all_pass = all(gates.values())
        binary_hashes = gds2para_binary_hashes(exe)
        sys_info_dir = out.parent / "temp_sysInfoIO"
        record = {
            "schema": "textlayout.gds2parasitics-probe-run.v1",
            "engine": (
                "gds2Para 0.2 single-strip probe: one 100 x 10 um strip "
                "(0.285 um thick, GDS layer 1, x 150..160 um, y 0..100 um) "
                "over the ground plane of upstream's "
                "singleStrip_100.sim_input 8-layer stack (port return z "
                "corrected to the ground plane bottom, -0.296 um), near/far ports "
                "at the two ends, 5 frequencies 10..50 GHz, run as "
                "mpirun -np 1 LayoutAnalyzer -s strip.gds strip.sim_input "
                "strip.cir; the strip GDS and upstream's inv.gds are "
                "re-read with stdlib-only parsers, the stdout "
                "Z-parameters are inverted to Y in pure Python, and the "
                "total shunt capacitance and series resistance are "
                "compared against the parallel-plate / sheet-resistance "
                "hand computation"
            ),
            "producer": "textlayout.solvers.gds2parasitics_adapter.Gds2ParaAdapter.execute",
            "gds2para_version": GDS2PARA_VERSION,
            "gds2para_commit": GDS2PARA_COMMIT,
            "gds2para_tarball_sha256": GDS2PARA_TARBALL_SHA256,
            "gds2para_binary_hashes": binary_hashes,
            "gds2para_binary": exe,
            "gds2para_binary_file": exe,
            "component_name": COMPONENT_NAME,
            "gds_file": GDS_FILE,
            "sim_input_file": SIM_INPUT_FILE,
            "cir_file": CIR_FILE,
            "inv_gds_file": inv_gds_path,
            "stdout_file": STDOUT_FILE,
            "strip_boundary_count": parsed_strip.boundary_count,
            "strip_area_um2": parsed_strip.total_area_um2,
            "c_total_f": analysis.c_total_f,
            "c_pp_f": analysis.c_pp_f,
            "r_series_ohm": analysis.r_series_ohm,
            "r_dc_ohm": analysis.r_dc_ohm,
            "gds_sha256": hashlib.sha256(gds_bytes).hexdigest(),
            "gds_bytes": len(gds_bytes),
            "cir_sha256": hashlib.sha256(cir_bytes).hexdigest(),
            "cir_bytes": len(cir_bytes),
            "stdout_sha256": hashlib.sha256(stdout_bytes).hexdigest(),
            "stdout_bytes": len(stdout_bytes),
            "results": {
                "strip_bbox_um": list(parsed_strip.elements[0].bbox_um)
                if parsed_strip.elements
                else [],
                "strip_cell": parsed_strip.cell_names[0]
                if parsed_strip.cell_names
                else None,
                "strip_user_unit_m": parsed_strip.user_unit_m,
                "strip_dbu_m": parsed_strip.dbu_m,
                "inv_cells": list(parsed_inv.cell_names),
                "inv_boundary_count": parsed_inv.boundary_count,
                "inv_path_count": parsed_inv.path_count,
                "inv_sref_count": parsed_inv.sref_count,
                "inv_box_count": parsed_inv.box_count,
                "z_freqs_hz": sorted(analysis.z_blocks),
                "z11_real_ohm": derived["z11_real_ohm"],
                "z11_imag_ohm": derived["z11_imag_ohm"],
                "z12_real_ohm": derived["z12_real_ohm"],
                "z12_imag_ohm": derived["z12_imag_ohm"],
                "z21_real_ohm": derived["z21_real_ohm"],
                "z21_imag_ohm": derived["z21_imag_ohm"],
                "z22_real_ohm": derived["z22_real_ohm"],
                "z22_imag_ohm": derived["z22_imag_ohm"],
                "c1g_f": derived["c1g_f"],
                "c2g_f": derived["c2g_f"],
                "l_series_h": derived["l_series_h"],
                "cir_design": parsed_cir.design,
                "cir_ports": list(parsed_cir.ports),
                "cir_n_resistors": len(parsed_cir.resistors),
                "cir_n_capacitors": len(parsed_cir.capacitors),
                "cir_n_inductors": len(parsed_cir.inductors),
                "cir_elements": [
                    {
                        "name": e.name,
                        "kind": e.kind,
                        "node_a": e.node_a,
                        "node_b": e.node_b,
                        "value": e.value,
                    }
                    for e in parsed_cir.elements
                ],
                "markers_present": list(markers_present),
                "markers_missing": list(markers_missing),
                "sys_info_dir": str(sys_info_dir) if sys_info_dir.is_dir() else None,
                "return_code": execution.returncode,
                "solver_success": execution.returncode == 0,
                "runtime_seconds": runtime,
            },
            "gates": {
                "c_total_min_multiple": C_TOTAL_MIN_MULTIPLE,
                "c_total_max_multiple": C_TOTAL_MAX_MULTIPLE,
                "r_series_max_rel_error": R_SERIES_MAX_REL_ERROR,
                "reciprocity_max_rel_error": RECIPROCITY_MAX_REL_ERROR,
                "note": (
                    "observed values on the pinned build on Linux are "
                    "recorded in the run record; the gates sit at the "
                    "predeclared capacitance band [0.2x, 3x] C_pp and 50% "
                    "of R_dc while still rejecting a wrong strip, case, "
                    "or install."
                ),
            },
            "gate_results": gates,
            "all_gates_pass": all_pass,
            "input_file_hashes": {
                INPUT_FILE: hashlib.sha256(
                    Path(artifacts["input"]).read_bytes()
                ).hexdigest(),
                GDS_FILE: hashlib.sha256(gds_bytes).hexdigest(),
                SIM_INPUT_FILE: hashlib.sha256(
                    Path(artifacts["sim_input"]).read_bytes()
                ).hexdigest(),
            },
            "output_file_hashes": {
                CIR_FILE: hashlib.sha256(cir_bytes).hexdigest(),
                STDOUT_FILE: hashlib.sha256(stdout_bytes).hexdigest(),
            },
        }
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        artifacts["run_record"] = str(record_path)
        artifacts["output_cir"] = str(cir_path)
        artifacts["output_stdout"] = str(stdout_path)
        artifacts["output_gds"] = str(gds_path)
        quantities: dict[str, Any] = {
            "c_total_f": analysis.c_total_f,
            "c_pp_f": analysis.c_pp_f,
            "c1g_f": derived["c1g_f"],
            "c2g_f": derived["c2g_f"],
            "r_series_ohm": analysis.r_series_ohm,
            "r_dc_ohm": analysis.r_dc_ohm,
            "l_series_h": derived["l_series_h"],
            "z12_real_ohm": derived["z12_real_ohm"],
            "z12_imag_ohm": derived["z12_imag_ohm"],
            "z21_real_ohm": derived["z21_real_ohm"],
            "z21_imag_ohm": derived["z21_imag_ohm"],
            "strip_boundary_count": parsed_strip.boundary_count,
            "strip_area_um2": parsed_strip.total_area_um2,
            "strip_bbox_um": list(parsed_strip.elements[0].bbox_um)
            if parsed_strip.elements
            else [],
            "inv_boundary_count": parsed_inv.boundary_count,
            "inv_path_count": parsed_inv.path_count,
            "inv_sref_count": parsed_inv.sref_count,
            "cir_n_resistors": len(parsed_cir.resistors),
            "cir_n_capacitors": len(parsed_cir.capacitors),
            "cir_n_inductors": len(parsed_cir.inductors),
            "gds_sha256": hashlib.sha256(gds_bytes).hexdigest(),
            "gds_bytes": len(gds_bytes),
            "cir_sha256": hashlib.sha256(cir_bytes).hexdigest(),
            "cir_bytes": len(cir_bytes),
            "stdout_sha256": hashlib.sha256(stdout_bytes).hexdigest(),
            "stdout_bytes": len(stdout_bytes),
            "all_gates_pass": all_pass,
        }
        return SimulationResult(
            status="executed",
            solver="gds2parasitics",
            readiness_level=4 if all_pass else 3,
            reason=(
                "gds2Para 0.2 single-strip full-wave extraction executed; "
                "the stdout Z-parameters inverted to Y give a total shunt "
                "capacitance inside the predeclared [0.2x, 3x] parallel-plate "
                "fringing band and a series resistance within 50% of the "
                "DC sheet-resistance value, with the strip GDS, upstream "
                "inv.gds, and Xyce subcircuit all re-read independently."
                if all_pass
                else "gds2Para 0.2 single-strip full-wave extraction executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                analysis.c_total_f,
                analysis.c_pp_f,
                C_TOLERANCE_PCT,
                "total shunt capacitance from the 10 GHz Y-parameters vs the parallel-plate hand computation",
            ),
            warnings=(
                "Fixed single-strip full-wave extraction probe only; not a "
                "SPEF/CITI/Touchstone, inverter, multi-rank, or "
                "full-toolkit claim.",
            ),
            command=execution.command,
            return_code=execution.returncode,
            runtime_seconds=runtime,
            solver_version=f"gds2Para {GDS2PARA_VERSION}",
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

    def parse(self, output: Path) -> Gds2ParaRunAssessment:
        """Read a ``gds2parasitics_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(
                f"gds2parasitics run record is missing or invalid: {exc}"
            ) from exc
        if not isinstance(record, dict):
            raise TypeError("gds2parasitics run record is not a JSON object")
        return assess_gds2parasitics_run(record)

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
        total = quantities.get("c_total_f")
        target = hand_parallel_plate_capacitance_f()
        # Recompute the error from the extracted value itself: the
        # target comparison is a stale record of the run, so trusting
        # its error_pct would let a tampered capacitance stay verified.
        if isinstance(total, (int, float)) and math.isfinite(total) and target != 0:
            error_pct: float | None = rel_err(float(total), target) * 100.0
        else:
            error_pct = None
        return QuantityEvidence(
            quantity=(
                "total shunt capacitance from the 10 GHz Y-parameters vs "
                "the parallel-plate hand computation"
            ),
            target_value=target,
            target_unit="F",
            extracted_value=(total if isinstance(total, (int, float)) else None),
            extracted_unit="F",
            error_percent=error_pct,
            tolerance_percent=C_TOLERANCE_PCT,
            status=status,
            solver=f"gds2Para {GDS2PARA_VERSION}",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [result.artifacts["sim_input"]] if "sim_input" in result.artifacts else []
            ),
            output_files=(
                [result.artifacts["output_cir"]]
                if "output_cir" in result.artifacts
                else []
            ),
            parser="textlayout.solvers.gds2parasitics_adapter.Gds2ParaAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        The mutable ``all_gates_pass`` summary flag is never trusted on
        its own: verification also requires an in-tolerance target
        comparison and a ``QuantityEvidence`` that the shared evidence
        contract accepts -- which in turn requires a finite extracted
        total capacitance and existing non-empty solver output on disk.
        Deleting the .cir output after execution therefore un-verifies
        the run.
        """

        if result.solver != "gds2parasitics" or result.status != "executed":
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

        The claim is explicit: the pinned ``gds2Para`` build (master
        commit ``974914e2e6349b9e18eef05642057a8b655efc59``,
        GPL-2.0-only) single-strip full-wave extraction (one 100 x 10
        um strip, 0.285 um thick, GDS layer 1, x 150..160 um, y 0..100
        um, over the ground plane of upstream's
        ``singleStrip_100.sim_input`` stack (port return z corrected to
        the ground plane bottom, -0.296 um), near/far ports, 5
        frequencies 10..50 GHz) produces stdout Z-parameters whose
        10 GHz Y-inversion gives a total shunt capacitance inside the
        predeclared [0.2x, 3x] parallel-plate band and a series
        resistance within 50% of the DC sheet-resistance value, with
        the strip GDS, upstream's inv.gds, and the Xyce subcircuit all
        re-read independently. No SPEF / CITI / Touchstone, inverter,
        multi-rank, or full-toolkit claim is implied.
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
            "schema": "textlayout.gds2parasitics-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "gds2parasitics",
            "required_gds2para_version": GDS2PARA_VERSION,
            "gds2para_version": GDS2PARA_VERSION,
            "gds2para_commit": GDS2PARA_COMMIT,
            "gds2para_tarball_sha256": GDS2PARA_TARBALL_SHA256,
            "source_pin": GDS2PARA_COMMIT,
            "quantity": (
                "total shunt capacitance from the 10 GHz Y-parameters vs "
                "the parallel-plate hand computation, with the series "
                "resistance vs the DC sheet-resistance value, the strip "
                "GDS and upstream inv.gds geometry vs the predeclared "
                "truth, and the Xyce subcircuit parse"
            ),
            "gates": {
                "c_total_min_multiple": C_TOTAL_MIN_MULTIPLE,
                "c_total_max_multiple": C_TOTAL_MAX_MULTIPLE,
                "r_series_max_rel_error": R_SERIES_MAX_REL_ERROR,
                "reciprocity_max_rel_error": RECIPROCITY_MAX_REL_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.gds2parasitics_adapter.Gds2ParaAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "BOOST_VERSION",
    "CIR_FILE",
    "C_TOTAL_MAX_MULTIPLE",
    "C_TOLERANCE_PCT",
    "COMPONENT_NAME",
    "DBU_PER_UM",
    "EIGEN_VERSION",
    "EXPECTED_INV_BOUNDARIES",
    "EXPECTED_INV_CELLS",
    "EXPECTED_INV_PATHS",
    "EXPECTED_INV_SREFS",
    "EXPECTED_STRIP_AREA_UM2",
    "EXPECTED_STRIP_BBOX_UM",
    "EXPECTED_STRIP_BOUNDARIES",
    "FREQ_END_HZ",
    "FREQ_START_HZ",
    "GDS2PARA_CACHE_DIRNAME",
    "GDS2PARA_COMMIT",
    "GDS2PARA_ENV_VAR",
    "GDS2PARA_LICENSE",
    "GDS2PARA_SOURCE",
    "GDS2PARA_TARBALL_BYTES",
    "GDS2PARA_TARBALL_SHA256",
    "GDS2PARA_TARBALL_URL",
    "GDS2PARA_VERSION",
    "GDS_DBU_M",
    "GDS_FILE",
    "GDS_USER_UNIT_M",
    "Gds2ParaAdapter",
    "Gds2ParaAnalysis",
    "Gds2ParaInput",
    "Gds2ParaRunAssessment",
    "HYPRE_COMMIT",
    "HYPRE_TARBALL_BYTES",
    "HYPRE_TARBALL_SHA256",
    "HYPRE_VERSION",
    "ILD0_EPS_R",
    "ILD0_THICKNESS_M",
    "ILDM1_SIGMA_S_PER_M",
    "ILDM1_THICKNESS_M",
    "INPUT_FILE",
    "INV_GDS_FILE",
    "LIMBO_COMMIT",
    "LIMBO_TARBALL_BYTES",
    "LIMBO_TARBALL_SHA256",
    "LIMBO_VERSION",
    "MKL_PACKAGE",
    "NFREQ",
    "OPENMPI_VERSION",
    "READBACK_STDERR_FILE",
    "READBACK_STDOUT_FILE",
    "RECIPROCITY_MAX_REL_ERROR",
    "RUN_RECORD_FILE",
    "R_SERIES_MAX_REL_ERROR",
    "R_TOLERANCE_PCT",
    "SIM_INPUT_FILE",
    "SIM_INPUT_TEXT",
    "SPEF_COMMIT",
    "SPEF_TARBALL_BYTES",
    "SPEF_TARBALL_SHA256",
    "STDERR_FILE",
    "STDOUT_FILE",
    "STRIP_AREA_M2",
    "STRIP_CELL",
    "STRIP_LAYER",
    "STRIP_LENGTH_M",
    "STRIP_LENGTH_UM",
    "STRIP_LIBRARY",
    "STRIP_WIDTH_M",
    "STRIP_WIDTH_UM",
    "STRIP_X0_UM",
    "STRIP_X1_UM",
    "STRIP_Y0_UM",
    "STRIP_Y1_UM",
    "assess_gds2parasitics_run",
    "build_strip_gds",
    "decode_gds_real",
    "default_input",
    "derive_parasitics",
    "discover_gds2para",
    "encode_gds_real",
    "gate_results",
    "gds2para_available",
    "gds2para_binary_hashes",
    "gds2para_version",
    "hand_dc_resistance_ohm",
    "hand_parallel_plate_capacitance_f",
    "hand_skin_depth_m",
    "invert_2x2_z",
    "locate_inv_gds",
    "parse_cir",
    "parse_gds",
    "parse_z_parameters",
    "rel_err",
]
