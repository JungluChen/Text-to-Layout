"""Typed xschem adapter: schematic-to-SPICE-netlist probe on a series RC low-pass.

Xschem (``github.com/StefanSchippers/xschem``, Stefan Schippers) is the
open-source schematic-capture editor for VLSI/ASIC/analog custom
designs, released under the GNU General Public License version 2 or
any later version (GPL-2.0-or-later; see ``docs/integrations/xschem.md``
for the license audit: the repository ``LICENSE`` file carries the GPLv2
text under a header granting "version 2 ... or (at your option) any
later version", while the GitHub license field reports NOASSERTION).
It draws hierarchical schematics and generates SPICE, Verilog, and
VHDL netlists. This adapter drives the pinned source-built ``xschem``
3.4.7 binary; it never links xschem code and never vendors it -- the
adapter only writes a schematic, invokes the user-installed external
binary as a subprocess in headless no-X mode, and parses the SPICE
netlist it writes back with stdlib only.

The bounded scope is the one deterministic probe that can be executed
on this machine and checked against predeclared truth with an
independent re-read: a series RC low-pass (``R = 1 kOhm``,
``C = 10 nF``, ``RC = 10 us``, ``fc = 1/(2*pi*R*C) =
15915.494309189533 Hz``) entered as an xschem schematic
(``rc_lowpass.sch``) and netlisted by xschem itself in headless mode
(``xschem -x -n -s -q``: no X server, SPICE netlist, quit afterwards;
no Xvfb is needed and no GUI automation is claimed). The generated
netlist is checked line by line for schematic-to-netlist fidelity --
the ``v1``/``r1``/``c1`` device lines must carry exactly the drawn
nodes and values, with no unresolved ``@@`` placeholders and no
unnamed ``#net`` nets -- and is then loaded by the pinned ngspice 47
binary (#051) for the AC sweep (``.ac dec 10 100 1e6``, 41 points)
and the unit-step response (``.tran 0.1u 50u 0 0.1u``), which are
compared against the exact first-principles transfer function and
step response by the shared ngspice analysis helpers. The predeclared
truth is first-principles circuit theory, not a fitted number:

* AC: ``H(f) = 1 / (1 + j*f/fc)``, so ``|H(f)| = 1/sqrt(1+(f/fc)^2)``
  and ``phase(f) = -atan(f/fc)``.
* Transient: the unit-step response is exactly
  ``Vout(t) = 1 - exp(-t/(R*C))``; the 1 ps pulse edges make the input
  a step to ~0.5 ps, whose residual lag (~2e-8 V) is negligible next
  to the 1e-3 gate. Values at the target times are read by linear
  interpolation between the two bracketing solver samples; the
  interpolation error is bounded by ``(h^2/8)*|V''| <= 5e-6 V`` for
  the 0.1 us grid.

Xschem is a schematic editor, not a simulator: the simulation itself
is ngspice's job (#051), the Python programmatic layer over a
simulator is PySpice (#053), and the alternative simulator engines
are Xyce (#052) and OpenVAF's compiled models (#054). This item
covers xschem's own capability -- schematic capture and SPICE
netlisting -- and uses ngspice only to **load** the generated
netlist and read back the AC/transient sweeps. No GUI interaction,
hierarchical schematic, symbol creation, Verilog/VHDL netlist,
tEDAx export, PDF/PNG/SVG schematic export, interactive simulation,
waveform viewing, or full-toolkit claim is covered.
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
from textlayout.solvers.ngspice_adapter import (
    GATE_AC_MAX_PHASE_ERROR_RAD,
    GATE_AC_MAX_REL_ERROR,
    GATE_TRAN_MAX_REL_ERROR,
    NgspiceAnalysis,
    ac_magnitude_exact,
    analyse_traces,
    gate_results as ngspice_gate_results,
    parse_ngspice_raw_ac,
    parse_ngspice_raw_tran,
)

XSCHEM_SOURCE = "https://github.com/StefanSchippers/xschem"
XSCHEM_HOMEPAGE = "https://xschem.sourceforge.io/stefan/xschem_man/"
#: Pinned release: xschem 3.4.7 (tag 3.4.7, 2025-05-14, tag commit
#: ``92dd8fe5f4d5c1057489710d8a22f18fdc9d7ed0``). There is no release
#: tarball asset: upstream distributes tags only, so the pin is the
#: tag commit plus the codeload tarball sha256 observed on first
#: download and recorded here. Upstream publishes no SHA256SUMS file.
XSCHEM_VERSION = "3.4.7"
XSCHEM_TAG_COMMIT = "92dd8fe5f4d5c1057489710d8a22f18fdc9d7ed0"
XSCHEM_TARBALL_SHA256 = (
    "8f6c7165c38f528b6cbae8f9fae72cde3b765652df90597011a5f7b5e7fdb273"
)
XSCHEM_TARBALL_BYTES = 14790892
#: sha256 of the installed ``xschem`` binary (measured after the
#: isolated build; ``xschem -x -v`` prints the version, so the sha256
#: is a second identity check, not the only one).
XSCHEM_BINARY_SHA256 = "dc98f74163cbce4ca516cd3aef62ceb130e40386e1e7dac8b6f8b01e4bbc6d81"
XSCHEM_LICENSE = "GPL-2.0-or-later"
XSCHEM_ENV_VAR = "TEXTLAYOUT_XSCHEM"
XSCHEM_CACHE_DIRNAME = "textlayout-xschem"
XSCHEM_BINARY_NAME = "xschem"
#: The untagged ``master`` tip at audit time (2026-12-03) is newer
#: but unreleased; the pin is the 3.4.7 tag.
XSCHEM_MASTER_TIP_COMMIT = "d319e03f1ad56d98e1d4d61c42a822f25c6224be"

#: ngspice 47 (#051) loads the xschem-generated netlist; its version
#: and binary pins are recorded here so the run record is self-contained.
NGSPICE_VERSION = "47"
NGSPICE_BINARY_SHA256 = (
    "df0aa47f493a4118ab36de21ac42d0d526e6b5ac93be524f0101598ed28f158a"
)
NGSPICE_ENV_VAR = "TEXTLAYOUT_NGSPICE"
NGSPICE_CACHE_DIRNAME = "textlayout-ngspice"

#: Fixed smoke case: the series-RC low-pass probe (``XschemProbe``).
COMPONENT_NAME = "XschemProbe"
SCHEMATIC_FILE = "rc_lowpass.sch"
NETLIST_FILE = "XschemProbe.spice"
INPUT_FILE = "xschem_smoke_input.json"
RESULTS_FILE = "xschem_probe_results.json"
RUN_RECORD_FILE = "xschem_run.json"
OUTPUT_AC_RAW_FILE = "XschemProbe-ac.raw"
OUTPUT_TRAN_RAW_FILE = "XschemProbe-tran.raw"
RESISTANCE_OHM = 1000.0
CAPACITANCE_F = 10e-9
#: RC = 10 us; fc = 1/(2*pi*R*C) = 15915.494309189533 Hz.
RC_SECONDS = RESISTANCE_OHM * CAPACITANCE_F
CUTOFF_HZ = 1.0 / (2.0 * math.pi * RC_SECONDS)
AC_POINTS_PER_DECADE = 10
AC_START_HZ = 100.0
AC_STOP_HZ = 1e6
EXPECTED_AC_POINT_COUNT = 41
TRAN_STEP_US = 0.1
TRAN_STOP_US = 50.0
#: Target times (us) for the step-response comparison, read by linear
#: interpolation between the bracketing solver samples.
TRAN_TARGET_TIMES_US = (10.0, 20.0, 30.0, 40.0, 50.0)
#: Gates: 1e-6 relative on AC magnitude and 1e-6 rad absolute on AC
#: phase (ngspice observes ~1e-15 on this direct linear solve);
#: 1e-3 relative on the transient step response (observed ~1.8e-6).
GATE_AC_TOLERANCE_PCT = GATE_AC_MAX_REL_ERROR * 100.0
GATE_TRAN_TOLERANCE_PCT = GATE_TRAN_MAX_REL_ERROR * 100.0

#: The smoke-case schematic, authored for xschem 3.4.7 (``file_version=1.2``).
#: ``v1`` is the 1 V AC / unit-step source, ``r1`` the 1 kOhm series
#: resistor, ``c1`` the 10 nF shunt capacitor; ``in``/``out`` are wire
#: labels, ``0`` is ground. The analysis deck is embedded with a
#: ``code.sym`` instance, so the netlist xschem generates is a complete
#: ngspice deck: the ``.ac``/``.tran`` lines and the ``.control`` block
#: that writes the two ASCII raw files. No ``K {}`` block: a schematic
#: without pins netlists as a flat top-level deck (no ``.subckt``
#: wrapper), as in upstream's own top-level examples.
SCHEMATIC_TEXT = """v {xschem version=3.4.7 file_version=1.2
*
* XschemProbe: series RC low-pass schematic (Text-to-Layout smoke case).
* R = 1 kOhm, C = 10 nF, fc = 1/(2*pi*R*C) = 15915.494309189533 Hz.
* The SPICE netlist is generated by xschem itself in headless no-X mode
* (xschem -x -n -s -q); the analysis deck below is embedded with code.sym.
}
G {}
V {}
S {}
E {}
N 100 170 100 130 {lab=in}
N 100 70 100 30 {lab=out}
N 100 -30 100 -60 {lab=0}
N 100 230 100 260 {lab=0}
C {vsource.sym} 100 200 0 0 {name=v1 value="dc 0 ac 1 pulse(0 1 0 1p 1p 1 2)" savecurrent=false}
C {res.sym} 100 100 2 0 {name=r1 value=1k footprint=1206 device=resistor m=1}
C {capa.sym} 100 0 2 0 {name=c1 value=10n footprint=1206 device="ceramic capacitor" m=1}
C {gnd.sym} 100 -60 0 0 {name=l1 lab=0}
C {gnd.sym} 100 260 0 0 {name=l2 lab=0}
C {lab_pin.sym} 100 150 0 0 {name=l3 lab=in}
C {lab_pin.sym} 100 50 0 0 {name=l4 lab=out}
C {code.sym} 300 -200 0 0 {name=code
value="
.ac dec 10 100 1e6
.tran 0.1u 50u 0 0.1u
.control
set filetype=ascii
run
setplot ac1
write XschemProbe-ac.raw v(out)
setplot tran1
write XschemProbe-tran.raw v(out)
.endc
"}
"""

#: The device lines the generated netlist must contain (checked
#: case-insensitively by :func:`parse_xschem_netlist`).
EXPECTED_V1_RE = re.compile(
    r"^v1\s+in\s+0\s+dc\s+0\s+ac\s+1\s+pulse\(0\s+1\s+0\s+1p\s+1p\s+1\s+2\)",
    re.IGNORECASE,
)
EXPECTED_R1_RE = re.compile(r"^r1\s+in\s+out\s+1k(\s+m=1)?\s*$", re.IGNORECASE)
EXPECTED_C1_RE = re.compile(r"^c1\s+out\s+0\s+10n(\s+m=1)?\s*$", re.IGNORECASE)
EXPECTED_AC_RE = re.compile(r"^\.ac\s+dec\s+10\s+100\s+1e6\s*$", re.IGNORECASE)
EXPECTED_TRAN_RE = re.compile(
    r"^\.tran\s+0\.1u\s+50u\s+0\s+0\.1u\s*$", re.IGNORECASE
)
_XSCHEM_VERSION_RE = re.compile(rb"(\d+\.\d+\.\d+)")
_NGSPICE_VERSION_RE = re.compile(rb"ngspice-(\d+)")


def rel_err(value: float, exact: float) -> float:
    """Relative error of ``value`` against a nonzero ``exact`` value."""

    return abs(value - exact) / abs(exact)


class XschemInput(BaseModel):
    """Explicit inputs for the fixed series-RC low-pass smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    xschem_version: str = Field(default=XSCHEM_VERSION, pattern=r"^3\.4\.7$")
    tarball_sha256: str = Field(
        default=XSCHEM_TARBALL_SHA256, min_length=64, max_length=64
    )
    ngspice_version: str = Field(default=NGSPICE_VERSION, pattern=r"^47$")
    component_name: str = Field(default=COMPONENT_NAME)
    schematic: str = Field(default=SCHEMATIC_TEXT, min_length=1)
    resistance_ohm: float = Field(default=RESISTANCE_OHM, gt=0)
    capacitance_f: float = Field(default=CAPACITANCE_F, gt=0)
    cutoff_hz: float = Field(default=CUTOFF_HZ, gt=0)
    ac_points_per_decade: int = Field(default=AC_POINTS_PER_DECADE, gt=0)
    ac_start_hz: float = Field(default=AC_START_HZ, gt=0)
    ac_stop_hz: float = Field(default=AC_STOP_HZ, gt=0)
    expected_ac_point_count: int = Field(default=EXPECTED_AC_POINT_COUNT, gt=0)
    tran_step_us: float = Field(default=TRAN_STEP_US, gt=0)
    tran_stop_us: float = Field(default=TRAN_STOP_US, gt=0)
    tran_target_times_us: tuple[float, ...] = Field(
        default=TRAN_TARGET_TIMES_US
    )


class XschemRunAssessment(BaseModel):
    """Strict reading of an ``xschem_run.json`` produced by this adapter."""

    # ``populate_by_name`` lets the constructor take the field name even
    # though input JSON uses the ``schema`` alias (see ``record_schema``).
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    # ``schema`` is taken on BaseModel itself, so the run-record schema string
    # lives under ``record_schema`` and is read from the JSON ``schema`` key.
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.xschem-probe-run\.v1$"
    )
    xschem_version: str = Field(pattern=r"^3\.4\.7$")
    ngspice_version: str = Field(pattern=r"^47$")
    netlist_v1_ok: bool
    netlist_r1_ok: bool
    netlist_c1_ok: bool
    netlist_ac_ok: bool
    netlist_tran_ok: bool
    netlist_no_unresolved: bool
    ac_point_count: int = Field(ge=0)
    ac_worst_rel_mag_error: float = Field(ge=0)
    ac_worst_phase_error_rad: float = Field(ge=0)
    ac_nearest_fc_freq_hz: float = Field(gt=0)
    ac_nearest_fc_mag: float = Field(gt=0)
    ac_nearest_fc_exact: float = Field(gt=0)
    ac_nearest_fc_rel_error: float = Field(ge=0)
    ac_mag_monotonic_decreasing: bool
    tran_point_count: int = Field(ge=0)
    tran_t_start_s: float = Field(ge=0)
    tran_t_end_s: float = Field(ge=0)
    tran_worst_rel_error: float = Field(ge=0)
    netlist_sha256: str = Field(min_length=64, max_length=64)
    ac_raw_sha256: str = Field(min_length=64, max_length=64)
    ac_raw_bytes: int = Field(ge=0)
    tran_raw_sha256: str = Field(min_length=64, max_length=64)
    tran_raw_bytes: int = Field(ge=0)
    results_sha256: str = Field(min_length=64, max_length=64)
    results_bytes: int = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> XschemInput:
    """The one predeclared smoke case, from the module-level truth."""

    return XschemInput()


@dataclass(frozen=True, slots=True)
class XschemNetlistCheck:
    """Line-by-line fidelity check of an xschem-generated SPICE netlist."""

    v1_ok: bool
    r1_ok: bool
    c1_ok: bool
    ac_ok: bool
    tran_ok: bool
    no_unresolved: bool
    device_lines: tuple[str, ...]

    @property
    def all_ok(self) -> bool:
        return (
            self.v1_ok
            and self.r1_ok
            and self.c1_ok
            and self.ac_ok
            and self.tran_ok
            and self.no_unresolved
        )


def parse_xschem_netlist(text: str) -> XschemNetlistCheck:
    """Check the generated netlist for the drawn devices and deck.

    The check is deliberately textual and independent of the ngspice
    run: it proves xschem itself turned the schematic into the right
    netlist (right devices, right nodes, right values), not merely
    that some netlist simulates. Raises ``ValueError`` on an empty
    netlist or a missing ``.end``.
    """

    if not text.strip():
        raise ValueError("xschem netlist is empty")
    lines = [line.strip() for line in text.splitlines()]
    if not any(line.lower() == ".end" for line in lines):
        raise ValueError("xschem netlist has no .end line")
    device_lines = tuple(
        line
        for line in lines
        if line and not line.startswith("*") and not line.startswith(".")
    )
    return XschemNetlistCheck(
        v1_ok=any(EXPECTED_V1_RE.match(line) for line in lines),
        r1_ok=any(EXPECTED_R1_RE.match(line) for line in lines),
        c1_ok=any(EXPECTED_C1_RE.match(line) for line in lines),
        ac_ok=any(EXPECTED_AC_RE.match(line) for line in lines),
        tran_ok=any(EXPECTED_TRAN_RE.match(line) for line in lines),
        no_unresolved=all(
            "@@" not in line and "#net" not in line.lower() for line in lines
        ),
        device_lines=device_lines,
    )


@dataclass(frozen=True, slots=True)
class XschemAnalysis:
    """The netlist-fidelity check plus the ngspice AC + transient analysis.

    The full ngspice analysis object is retained (not just its maxima)
    so the gates are always computed from the real traces -- nothing
    about monotonicity or the transient time range is re-stated here.
    The flat properties below are read conveniences for the run record.
    """

    netlist: XschemNetlistCheck
    ngspice: NgspiceAnalysis

    @property
    def ac_point_count(self) -> int:
        return self.ngspice.ac.sample_count

    @property
    def ac_worst_rel_mag_error(self) -> float:
        return self.ngspice.ac.worst_rel_mag_error

    @property
    def ac_worst_phase_error_rad(self) -> float:
        return self.ngspice.ac.worst_phase_error_rad

    @property
    def ac_nearest_fc_freq_hz(self) -> float:
        return self.ngspice.ac.nearest_fc_freq_hz

    @property
    def ac_nearest_fc_mag(self) -> float:
        return self.ngspice.ac.nearest_fc_mag

    @property
    def ac_nearest_fc_exact(self) -> float:
        return self.ngspice.ac.nearest_fc_exact

    @property
    def ac_nearest_fc_rel_error(self) -> float:
        return self.ngspice.ac.nearest_fc_rel_error

    @property
    def ac_mag_monotonic_decreasing(self) -> bool:
        return self.ngspice.ac.mag_monotonic_decreasing

    @property
    def tran_point_count(self) -> int:
        return self.ngspice.tran.sample_count

    @property
    def tran_worst_rel_error(self) -> float:
        return self.ngspice.tran.worst_rel_error

    @property
    def tran_t_start_s(self) -> float:
        return self.ngspice.tran.t_start_s

    @property
    def tran_t_end_s(self) -> float:
        return self.ngspice.tran.t_end_s


def analyse_xschem_run(
    netlist_text: str, ac_data: bytes, tran_data: bytes
) -> XschemAnalysis:
    """Analyse one xschem netlist and its ngspice AC + transient raws."""

    return XschemAnalysis(
        netlist=parse_xschem_netlist(netlist_text),
        ngspice=analyse_traces(
            parse_ngspice_raw_ac(ac_data), parse_ngspice_raw_tran(tran_data)
        ),
    )


def gate_results(analysis: XschemAnalysis) -> dict[str, bool]:
    """Judge the netlist check and the AC + transient analysis."""

    netlist = analysis.netlist
    gates = {
        "netlist_v1_line_ok": netlist.v1_ok,
        "netlist_r1_line_ok": netlist.r1_ok,
        "netlist_c1_line_ok": netlist.c1_ok,
        "netlist_ac_line_ok": netlist.ac_ok,
        "netlist_tran_line_ok": netlist.tran_ok,
        "netlist_no_unresolved": netlist.no_unresolved,
    }
    gates.update(ngspice_gate_results(analysis.ngspice))
    return gates


def assess_xschem_run(run: dict[str, Any]) -> XschemRunAssessment:
    """Validate a run record and recompute its gates from its numbers.

    The recorded ``all_gates_pass`` flag, the ``gate_results``
    entries, and the recorded relative errors are never trusted on
    their own: the relative errors are recomputed from the recorded
    quantities against the predeclared RC truth, the gates are
    recomputed from those, and the assessment's ``all_gates_pass``
    is true only when the recomputation passes, the recorded flag
    is true, and the recorded gate entries agree. A tampered record
    therefore assesses as failed, never as passed. A structurally
    missing or mistyped record raises ``ValueError``.
    """

    try:
        results = run["results"]
        gate_results_record = run["gate_results"]
        raw = XschemRunAssessment.model_validate(
            {
                "schema": run["schema"],
                "xschem_version": run["xschem_version"],
                "ngspice_version": run["ngspice_version"],
                "netlist_v1_ok": run["netlist_v1_ok"],
                "netlist_r1_ok": run["netlist_r1_ok"],
                "netlist_c1_ok": run["netlist_c1_ok"],
                "netlist_ac_ok": run["netlist_ac_ok"],
                "netlist_tran_ok": run["netlist_tran_ok"],
                "netlist_no_unresolved": run["netlist_no_unresolved"],
                "ac_point_count": run["ac_point_count"],
                "ac_worst_rel_mag_error": results["ac_worst_rel_mag_error"],
                "ac_worst_phase_error_rad": results["ac_worst_phase_error_rad"],
                "ac_nearest_fc_freq_hz": results["ac_nearest_fc_freq_hz"],
                "ac_nearest_fc_mag": results["ac_nearest_fc_mag"],
                "ac_nearest_fc_exact": results["ac_nearest_fc_exact"],
                "ac_nearest_fc_rel_error": results["ac_nearest_fc_rel_error"],
                "ac_mag_monotonic_decreasing": results[
                    "ac_mag_monotonic_decreasing"
                ],
                "tran_point_count": run["tran_point_count"],
                "tran_t_start_s": results["tran_t_start_s"],
                "tran_t_end_s": results["tran_t_end_s"],
                "tran_worst_rel_error": results["tran_worst_rel_error"],
                "netlist_sha256": run["netlist_sha256"],
                "ac_raw_sha256": run["ac_raw_sha256"],
                "ac_raw_bytes": run["ac_raw_bytes"],
                "tran_raw_sha256": run["tran_raw_sha256"],
                "tran_raw_bytes": run["tran_raw_bytes"],
                "results_sha256": run["results_sha256"],
                "results_bytes": run["results_bytes"],
                "return_code": results["return_code"],
                "solver_success": results["solver_success"],
                "all_gates_pass": run["all_gates_pass"],
            }
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"xschem run record is missing or invalid: {exc}") from exc
    recomputed_rel = rel_err(raw.ac_nearest_fc_mag, raw.ac_nearest_fc_exact)
    recomputed_gates = {
        "netlist_v1_line_ok": raw.netlist_v1_ok is True,
        "netlist_r1_line_ok": raw.netlist_r1_ok is True,
        "netlist_c1_line_ok": raw.netlist_c1_ok is True,
        "netlist_ac_line_ok": raw.netlist_ac_ok is True,
        "netlist_tran_line_ok": raw.netlist_tran_ok is True,
        "netlist_no_unresolved": raw.netlist_no_unresolved is True,
        "ac_point_count_is_41": raw.ac_point_count == EXPECTED_AC_POINT_COUNT,
        "ac_mag_within_1e-6": raw.ac_worst_rel_mag_error <= GATE_AC_MAX_REL_ERROR,
        "ac_phase_within_1e-6_rad": (
            raw.ac_worst_phase_error_rad <= GATE_AC_MAX_PHASE_ERROR_RAD
        ),
        "ac_mag_monotonic_decreasing": raw.ac_mag_monotonic_decreasing is True,
        "ac_nearest_fc_within_1e-6": (
            recomputed_rel <= GATE_AC_MAX_REL_ERROR
        ),
        "tran_covers_0_to_50us": (
            raw.tran_t_start_s == 0.0
            and abs(raw.tran_t_end_s - TRAN_STOP_US * 1e-6) <= 1e-12
        ),
        "tran_step_within_1e-3": (
            raw.tran_worst_rel_error <= GATE_TRAN_MAX_REL_ERROR
        ),
    }
    entries_agree = all(
        gate_results_record.get(key) == value
        for key, value in recomputed_gates.items()
    )
    # The nearest-fc exact is recomputed from the recorded frequency:
    # it agrees with the recorded exact to a few ulps, so compare with
    # a 1e-12 relative tolerance, not bit equality.
    def _close(got: float, want: float) -> bool:
        return abs(got - want) <= 1e-12 * max(abs(want), 1e-300)

    truth_ok = (
        raw.xschem_version == XSCHEM_VERSION
        and raw.ngspice_version == NGSPICE_VERSION
        and _close(
            raw.ac_nearest_fc_exact,
            ac_magnitude_exact(raw.ac_nearest_fc_freq_hz),
        )
        and raw.return_code == 0
        and raw.solver_success is True
    )
    passes = bool(
        raw.all_gates_pass and truth_ok and entries_agree and all(recomputed_gates.values())
    )
    return XschemRunAssessment.model_validate(
        {
            "schema": run["schema"],
            "xschem_version": raw.xschem_version,
            "ngspice_version": raw.ngspice_version,
            "netlist_v1_ok": raw.netlist_v1_ok,
            "netlist_r1_ok": raw.netlist_r1_ok,
            "netlist_c1_ok": raw.netlist_c1_ok,
            "netlist_ac_ok": raw.netlist_ac_ok,
            "netlist_tran_ok": raw.netlist_tran_ok,
            "netlist_no_unresolved": raw.netlist_no_unresolved,
            "ac_point_count": raw.ac_point_count,
            "ac_worst_rel_mag_error": raw.ac_worst_rel_mag_error,
            "ac_worst_phase_error_rad": raw.ac_worst_phase_error_rad,
            "ac_nearest_fc_freq_hz": raw.ac_nearest_fc_freq_hz,
            "ac_nearest_fc_mag": raw.ac_nearest_fc_mag,
            "ac_nearest_fc_exact": raw.ac_nearest_fc_exact,
            "ac_nearest_fc_rel_error": recomputed_rel,
            "ac_mag_monotonic_decreasing": raw.ac_mag_monotonic_decreasing,
            "tran_point_count": raw.tran_point_count,
            "tran_t_start_s": raw.tran_t_start_s,
            "tran_t_end_s": raw.tran_t_end_s,
            "tran_worst_rel_error": raw.tran_worst_rel_error,
            "netlist_sha256": raw.netlist_sha256,
            "ac_raw_sha256": raw.ac_raw_sha256,
            "ac_raw_bytes": raw.ac_raw_bytes,
            "tran_raw_sha256": raw.tran_raw_sha256,
            "tran_raw_bytes": raw.tran_raw_bytes,
            "results_sha256": raw.results_sha256,
            "results_bytes": raw.results_bytes,
            "return_code": raw.return_code,
            "solver_success": raw.solver_success,
            "all_gates_pass": passes,
        }
    )


def _resolve_prefix_dir(value: str) -> Path | None:
    """Resolve an xschem install prefix directory to its binary.

    A prefix lays out as ``$PREFIX/bin/xschem``; a bare ``bin/xschem``
    inside the directory is also accepted.
    """

    candidate = Path(value).expanduser()
    if not candidate.is_dir():
        return None
    for sub in ("bin/xschem", "xschem"):
        sub_candidate = candidate / sub
        if sub_candidate.is_file() and os.access(sub_candidate, os.X_OK):
            return sub_candidate
    return None


def _locate_xschem(explicit: str | None = None) -> str | None:
    """Locate the ``xschem`` executable without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path (a binary, an install-prefix directory, or a
    ``PATH`` name), ``TEXTLAYOUT_XSCHEM`` (same forms), ``xschem``
    on ``PATH``, then the repository ``.tools`` tree and every
    ``$HOME/.cache/textlayout-*`` directory. The current interpreter
    is not a discovery surface. Returns the path string, or ``None``
    when nothing is located.
    """

    for value in (explicit, os.environ.get(XSCHEM_ENV_VAR) if explicit is None else None):
        if not value:
            continue
        candidate = Path(value).expanduser()
        if candidate.is_file():
            return str(candidate)
        resolved_prefix = _resolve_prefix_dir(value)
        if resolved_prefix is not None:
            return str(resolved_prefix)
        resolved = shutil.which(value)
        if resolved:
            return resolved
        return None
    resolved = shutil.which(XSCHEM_BINARY_NAME)
    if resolved:
        return resolved
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for pattern in (
            XSCHEM_BINARY_NAME,
            f"*/{XSCHEM_BINARY_NAME}",
            f"*/bin/{XSCHEM_BINARY_NAME}",
            f"*/*/{XSCHEM_BINARY_NAME}",
        ):
            for candidate in sorted(root.glob(pattern)):
                try:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return str(candidate)
                except OSError:
                    continue
    return None


def discover_xschem(explicit: str | None = None) -> str | None:
    """Return the discovered ``xschem`` path, or ``None``.

    Discovery never installs, downloads, or executes an xschem workload.
    """

    try:
        return _locate_xschem(explicit)
    except (OSError, ValueError):
        return None


def xschem_binary_matches_pin(path: str) -> bool:
    """True only when the binary at ``path`` has the pinned sha256."""

    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest() == XSCHEM_BINARY_SHA256
    except OSError:
        return False


def xschem_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered binary (``-x -v``), or None.

    ``xschem -x -v`` prints the version banner and exits 0 without
    opening an X display (``-x`` is the no-X command mode).
    """

    executable = discover_xschem(explicit)
    if executable is None:
        return None
    try:
        completed = subprocess.run(
            [executable, "-x", "-v"],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _XSCHEM_VERSION_RE.search((completed.stdout or b"") + (completed.stderr or b""))
    if match is None:
        return None
    return match.group(1).decode("ascii")


def xschem_runs(explicit: str | None = None) -> bool:
    """True when the discovered binary runs ``-x -v`` with exit 0."""

    binary = discover_xschem(explicit)
    if binary is None:
        return False
    try:
        completed = subprocess.run(
            [binary, "-x", "-v"],
            capture_output=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def xschem_available(explicit: str | None = None) -> bool:
    """True only when the pinned xschem 3.4.7 and ngspice 47 are discoverable."""

    binary = discover_xschem(explicit)
    if binary is None or not xschem_binary_matches_pin(binary):
        return False
    if xschem_version(explicit) != XSCHEM_VERSION:
        return False
    return ngspice_available()


def xschem_library_path(binary: str) -> str | None:
    """Library path for the install prefix holding ``binary``.

    xschem resolves its symbol library from the installed ``xschemrc``
    relative to the prefix, but the adapter pins the path explicitly
    so a stray user ``~/.xschem/xschemrc`` cannot redirect the probe
    to another library: ``$PREFIX/share/xschem/xschem_library``.
    """

    prefix = Path(binary).resolve().parent.parent
    library = prefix / "share" / "xschem" / "xschem_library"
    if (library / "devices").is_dir():
        return os.pathsep.join((str(library / "devices"), str(library)))
    return None


def _locate_ngspice(explicit: str | None = None) -> str | None:
    """Locate the ``ngspice`` executable (the #051 install) without a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path (a binary, an install-prefix directory, or a
    ``PATH`` name), ``TEXTLAYOUT_NGSPICE`` (same forms), ``ngspice``
    on ``PATH``, then the repository ``.tools`` tree and every
    ``$HOME/.cache/textlayout-*`` directory.
    """

    for value in (explicit, os.environ.get(NGSPICE_ENV_VAR) if explicit is None else None):
        if not value:
            continue
        candidate = Path(value).expanduser()
        if candidate.is_file():
            return str(candidate)
        if candidate.is_dir():
            for sub in ("bin/ngspice", "bin/ngspice.exe", "ngspice", "ngspice.exe"):
                sub_candidate = candidate / sub
                if sub_candidate.is_file() and os.access(sub_candidate, os.X_OK):
                    return str(sub_candidate)
            return None
        resolved = shutil.which(value)
        if resolved:
            return resolved
        return None
    resolved = shutil.which("ngspice")
    if resolved:
        return resolved
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for pattern in ("ngspice", "*/ngspice", "*/bin/ngspice", "*/*/ngspice"):
            for candidate in sorted(root.glob(pattern)):
                try:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return str(candidate)
                except OSError:
                    continue
    return None


def discover_ngspice(explicit: str | None = None) -> str | None:
    """Return the discovered ``ngspice`` path, or ``None``."""

    try:
        return _locate_ngspice(explicit)
    except (OSError, ValueError):
        return None


def ngspice_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered binary (``--version``), or None.

    The banner reads ``ngspice-47 : Circuit level simulation program``
    (``--version`` prints the banner and exits 0); the version is the
    ``47`` part.
    """

    executable = discover_ngspice(explicit)
    if executable is None:
        return None
    try:
        completed = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _NGSPICE_VERSION_RE.search((completed.stdout or b"") + (completed.stderr or b""))
    if match is None:
        return None
    return match.group(1).decode("ascii")


def ngspice_available(explicit: str | None = None) -> bool:
    """True only when the pinned ngspice 47 binary is discoverable."""

    if discover_ngspice(explicit) is None:
        return False
    return ngspice_version(explicit) == NGSPICE_VERSION


class XschemAdapter:
    """Typed adapter for pinned xschem 3.4.7 + ngspice 47."""

    name = "xschem"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_xschem(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return xschem_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed series-RC schematic; no xschem run here.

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
                solver="xschem",
                readiness_level=0,
                reason=f"xschem probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="xschem",
                readiness_level=0,
                reason=f"xschem probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / INPUT_FILE
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        schematic_path = out / SCHEMATIC_FILE
        schematic_path.write_text(SCHEMATIC_TEXT, encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="xschem",
            readiness_level=2,
            reason="xschem series-RC schematic prepared; no xschem run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "schematic": str(schematic_path),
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
        """Netlist the schematic with xschem and load it in ngspice 47."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="xschem",
                readiness_level=prepared.readiness_level,
                reason="Prepared xschem run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        # Resolve the output directory: prepare() may have been given a
        # relative path, and every path the child processes see must be
        # anchored at it.
        out = Path(prepared.output_dir).resolve()
        artifacts = dict(prepared.artifacts)
        input_path = Path(artifacts.get("input", out / INPUT_FILE))
        if not input_path.is_file():
            input_path = out / INPUT_FILE
        try:
            # Validate only: the run is driven by the retained input
            # file, not by a re-parsed model.
            XschemInput.model_validate_json(input_path.read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="xschem",
                readiness_level=prepared.readiness_level,
                reason=f"xschem probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        artifacts["input"] = str(input_path.resolve())
        input_path = input_path.resolve()
        schematic_path = Path(artifacts.get("schematic", out / SCHEMATIC_FILE))
        if not schematic_path.is_file():
            schematic_path = out / SCHEMATIC_FILE
            schematic_path.write_text(SCHEMATIC_TEXT, encoding="utf-8")
        artifacts["schematic"] = str(schematic_path.resolve())
        schematic_path = schematic_path.resolve()
        # Resolve the xschem binary once and use that resolved path
        # for probing, execution, and hashing: a bare PATH name or an
        # install-prefix directory must never reach the hash step.
        xschem = discover_xschem(executable)
        if xschem is not None:
            xschem = str(Path(xschem).absolute())
        ngspice = discover_ngspice()
        if ngspice is not None:
            ngspice = str(Path(ngspice).absolute())
        if (
            xschem is None
            or not xschem_binary_matches_pin(xschem)
            or xschem_version(xschem) != XSCHEM_VERSION
            or ngspice is None
            or ngspice_version(ngspice) != NGSPICE_VERSION
        ):
            return SimulationResult(
                status="skipped",
                solver="xschem",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned xschem 3.4.7 with its ngspice 47 loader is "
                    "not installed; returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        netlist_path = out / NETLIST_FILE
        ac_raw_path = out / OUTPUT_AC_RAW_FILE
        tran_raw_path = out / OUTPUT_TRAN_RAW_FILE
        results_path = out / RESULTS_FILE
        record_path = out / RUN_RECORD_FILE
        # A re-run must never inherit the previous run's output: remove
        # any stale netlist, raw files, results JSON and run record
        # before launching, so a zero-exit launch that writes nothing
        # is reported as failed instead of re-promoting the old traces.
        for stale in (
            netlist_path,
            ac_raw_path,
            tran_raw_path,
            results_path,
            record_path,
        ):
            try:
                stale.unlink()
            except FileNotFoundError:
                pass
        started = time.perf_counter()
        commands: list[tuple[str, ...]] = []
        # Pin the symbol library to the discovered install prefix so a
        # stray user xschemrc cannot redirect the probe to another
        # library. run_subprocess takes no env, so the variable is set
        # on the process environment around the call and restored after.
        library_path = xschem_library_path(xschem)
        old_library_path = os.environ.get("XSCHEM_LIBRARY_PATH")
        if library_path is not None:
            os.environ["XSCHEM_LIBRARY_PATH"] = library_path
        try:
            netlist_run = run_subprocess(
                [
                    xschem,
                    "-x",
                    "-n",
                    "-s",
                    "-q",
                    "-o",
                    str(out),
                    "-N",
                    NETLIST_FILE,
                    str(schematic_path),
                ],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="xschem",
            )
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="xschem",
                readiness_level=prepared.readiness_level,
                reason=(
                    "xschem netlist step timed out; partial output "
                    "retained in xschem logs."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        finally:
            if library_path is not None:
                if old_library_path is None:
                    os.environ.pop("XSCHEM_LIBRARY_PATH", None)
                else:
                    os.environ["XSCHEM_LIBRARY_PATH"] = old_library_path
        commands.append(netlist_run.command)
        if netlist_run.returncode != 0:
            return SimulationResult(
                status="failed",
                solver="xschem",
                readiness_level=prepared.readiness_level,
                reason=(
                    "xschem netlist step exited with return code "
                    f"{netlist_run.returncode}; see xschem.stdout.txt / "
                    "xschem.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=netlist_run.command,
                return_code=netlist_run.returncode,
                runtime_seconds=time.perf_counter() - started,
                solver_version=f"xschem {XSCHEM_VERSION}",
            )
        artifacts["xschem_stdout"] = str(netlist_run.stdout_path)
        artifacts["xschem_stderr"] = str(netlist_run.stderr_path)
        try:
            require_artifact(netlist_path, "xschem-generated SPICE netlist")
            netlist_bytes = netlist_path.read_bytes()
            netlist_text = netlist_bytes.decode("utf-8")
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            return SimulationResult(
                status="failed",
                solver="xschem",
                readiness_level=prepared.readiness_level,
                reason=f"xschem-generated netlist is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=netlist_run.command,
                return_code=0,
                runtime_seconds=time.perf_counter() - started,
                solver_version=f"xschem {XSCHEM_VERSION}",
            )
        artifacts["netlist"] = str(netlist_path)
        try:
            ngspice_run = run_subprocess(
                [ngspice, "-b", str(netlist_path)],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="ngspice",
            )
            commands.append(ngspice_run.command)
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="xschem",
                readiness_level=prepared.readiness_level,
                reason=(
                    "ngspice load step timed out; partial output "
                    "retained in ngspice logs."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=netlist_run.command,
                return_code=0,
                runtime_seconds=time.perf_counter() - started,
                solver_version=f"xschem {XSCHEM_VERSION}",
            )
        return_code = ngspice_run.returncode
        if return_code != 0:
            return SimulationResult(
                status="failed",
                solver="xschem",
                readiness_level=prepared.readiness_level,
                reason=(
                    "ngspice load of the xschem netlist exited with "
                    f"return code {return_code}; see "
                    "ngspice.stdout.txt / ngspice.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=ngspice_run.command,
                return_code=return_code,
                runtime_seconds=time.perf_counter() - started,
                solver_version=f"xschem {XSCHEM_VERSION}",
            )
        artifacts["ngspice_stdout"] = str(ngspice_run.stdout_path)
        artifacts["ngspice_stderr"] = str(ngspice_run.stderr_path)
        try:
            require_artifact(ac_raw_path, "ngspice AC raw file")
            require_artifact(tran_raw_path, "ngspice transient raw file")
            ac_raw_bytes = ac_raw_path.read_bytes()
            tran_raw_bytes = tran_raw_path.read_bytes()
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="xschem",
                readiness_level=prepared.readiness_level,
                reason=f"ngspice raw output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=ngspice_run.command,
                return_code=0,
                runtime_seconds=time.perf_counter() - started,
                solver_version=f"xschem {XSCHEM_VERSION}",
            )
        try:
            analysis = analyse_xschem_run(
                netlist_text, ac_raw_bytes, tran_raw_bytes
            )
        except ValueError as exc:
            return SimulationResult(
                status="failed",
                solver="xschem",
                readiness_level=prepared.readiness_level,
                reason=f"xschem probe output failed to parse: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=ngspice_run.command,
                return_code=0,
                runtime_seconds=time.perf_counter() - started,
                solver_version=f"xschem {XSCHEM_VERSION}",
            )
        gates = gate_results(analysis)
        all_pass = all(gates.values())
        runtime = time.perf_counter() - started
        results = {
            "schema": "textlayout.xschem-probe-results.v1",
            "xschem_version": XSCHEM_VERSION,
            "ngspice_version": NGSPICE_VERSION,
            "netlist_v1_ok": analysis.netlist.v1_ok,
            "netlist_r1_ok": analysis.netlist.r1_ok,
            "netlist_c1_ok": analysis.netlist.c1_ok,
            "netlist_ac_ok": analysis.netlist.ac_ok,
            "netlist_tran_ok": analysis.netlist.tran_ok,
            "netlist_no_unresolved": analysis.netlist.no_unresolved,
            "netlist_device_lines": list(analysis.netlist.device_lines),
            "ac_point_count": analysis.ac_point_count,
            "ac_worst_rel_mag_error": analysis.ac_worst_rel_mag_error,
            "ac_worst_phase_error_rad": analysis.ac_worst_phase_error_rad,
            "ac_nearest_fc_freq_hz": analysis.ac_nearest_fc_freq_hz,
            "ac_nearest_fc_mag": analysis.ac_nearest_fc_mag,
            "ac_nearest_fc_exact": analysis.ac_nearest_fc_exact,
            "ac_nearest_fc_rel_error": analysis.ac_nearest_fc_rel_error,
            "ac_mag_monotonic_decreasing": analysis.ac_mag_monotonic_decreasing,
            "tran_point_count": analysis.tran_point_count,
            "tran_t_start_s": analysis.tran_t_start_s,
            "tran_t_end_s": analysis.tran_t_end_s,
            "tran_worst_rel_error": analysis.tran_worst_rel_error,
        }
        results_bytes = (json.dumps(results, indent=2) + "\n").encode("utf-8")
        results_path.write_bytes(results_bytes)
        record = {
            "schema": "textlayout.xschem-probe-run.v1",
            "xschem_version": XSCHEM_VERSION,
            "xschem_tarball_sha256": XSCHEM_TARBALL_SHA256,
            "xschem_binary_sha256": hashlib.sha256(
                Path(xschem).read_bytes()
            ).hexdigest(),
            "ngspice_version": NGSPICE_VERSION,
            "ngspice_binary_sha256": hashlib.sha256(
                Path(ngspice).read_bytes()
            ).hexdigest(),
            "component_name": COMPONENT_NAME,
            "schematic_file": SCHEMATIC_FILE,
            "netlist_file": NETLIST_FILE,
            "netlist_sha256": hashlib.sha256(netlist_bytes).hexdigest(),
            "netlist_bytes": len(netlist_bytes),
            "netlist_v1_ok": analysis.netlist.v1_ok,
            "netlist_r1_ok": analysis.netlist.r1_ok,
            "netlist_c1_ok": analysis.netlist.c1_ok,
            "netlist_ac_ok": analysis.netlist.ac_ok,
            "netlist_tran_ok": analysis.netlist.tran_ok,
            "netlist_no_unresolved": analysis.netlist.no_unresolved,
            "netlist_device_lines": list(analysis.netlist.device_lines),
            "ac_raw_sha256": hashlib.sha256(ac_raw_bytes).hexdigest(),
            "ac_raw_bytes": len(ac_raw_bytes),
            "tran_raw_sha256": hashlib.sha256(tran_raw_bytes).hexdigest(),
            "tran_raw_bytes": len(tran_raw_bytes),
            "command": [list(command) for command in commands],
            "results_sha256": hashlib.sha256(results_bytes).hexdigest(),
            "results_bytes": len(results_bytes),
            "ac_point_count": analysis.ac_point_count,
            "tran_point_count": analysis.tran_point_count,
            "results": {
                "ac_worst_rel_mag_error": analysis.ac_worst_rel_mag_error,
                "ac_worst_phase_error_rad": analysis.ac_worst_phase_error_rad,
                "ac_nearest_fc_freq_hz": analysis.ac_nearest_fc_freq_hz,
                "ac_nearest_fc_mag": analysis.ac_nearest_fc_mag,
                "ac_nearest_fc_exact": analysis.ac_nearest_fc_exact,
                "ac_nearest_fc_rel_error": analysis.ac_nearest_fc_rel_error,
                "tran_worst_rel_error": analysis.tran_worst_rel_error,
                "ac_mag_monotonic_decreasing": analysis.ac_mag_monotonic_decreasing,
                "tran_t_start_s": analysis.tran_t_start_s,
                "tran_t_end_s": analysis.tran_t_end_s,
                "return_code": return_code,
                "solver_success": return_code == 0,
                "runtime_seconds": runtime,
            },
            "gates": {
                "ac_max_rel_error": GATE_AC_MAX_REL_ERROR,
                "ac_max_phase_error_rad": GATE_AC_MAX_PHASE_ERROR_RAD,
                "tran_max_rel_error": GATE_TRAN_MAX_REL_ERROR,
                "note": (
                    "the gates sit far above the observed errors on the "
                    "pinned xschem 3.4.7 / ngspice 47 install on Linux "
                    "while still rejecting a wrong schematic, case, or "
                    "install; the observed errors are recorded in the "
                    "evidence pack."
                ),
            },
            "gate_results": gates,
            "all_gates_pass": all_pass,
            "input_file_hashes": {
                INPUT_FILE: hashlib.sha256(
                    Path(artifacts["input"]).read_bytes()
                ).hexdigest(),
                SCHEMATIC_FILE: hashlib.sha256(
                    SCHEMATIC_TEXT.encode("utf-8")
                ).hexdigest(),
            },
            "output_file_hashes": {
                RESULTS_FILE: hashlib.sha256(results_bytes).hexdigest(),
                NETLIST_FILE: hashlib.sha256(netlist_bytes).hexdigest(),
                OUTPUT_AC_RAW_FILE: hashlib.sha256(ac_raw_bytes).hexdigest(),
                OUTPUT_TRAN_RAW_FILE: hashlib.sha256(tran_raw_bytes).hexdigest(),
            },
        }
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        artifacts["run_record"] = str(record_path)
        artifacts["output_results"] = str(results_path)
        artifacts["ac_raw"] = str(ac_raw_path)
        artifacts["tran_raw"] = str(tran_raw_path)
        quantities: dict[str, Any] = {
            "netlist_v1_ok": analysis.netlist.v1_ok,
            "netlist_r1_ok": analysis.netlist.r1_ok,
            "netlist_c1_ok": analysis.netlist.c1_ok,
            "netlist_ac_ok": analysis.netlist.ac_ok,
            "netlist_tran_ok": analysis.netlist.tran_ok,
            "netlist_no_unresolved": analysis.netlist.no_unresolved,
            "ac_point_count": analysis.ac_point_count,
            "ac_worst_rel_mag_error": analysis.ac_worst_rel_mag_error,
            "ac_worst_phase_error_rad": analysis.ac_worst_phase_error_rad,
            "ac_nearest_fc_freq_hz": analysis.ac_nearest_fc_freq_hz,
            "ac_nearest_fc_mag": analysis.ac_nearest_fc_mag,
            "ac_nearest_fc_exact": analysis.ac_nearest_fc_exact,
            "ac_nearest_fc_rel_error": analysis.ac_nearest_fc_rel_error,
            "tran_point_count": analysis.tran_point_count,
            "tran_t_start_s": analysis.tran_t_start_s,
            "tran_t_end_s": analysis.tran_t_end_s,
            "tran_worst_rel_error": analysis.tran_worst_rel_error,
            "ac_mag_monotonic_decreasing": analysis.ac_mag_monotonic_decreasing,
            "netlist_sha256": hashlib.sha256(netlist_bytes).hexdigest(),
            "ac_raw_sha256": hashlib.sha256(ac_raw_bytes).hexdigest(),
            "tran_raw_sha256": hashlib.sha256(tran_raw_bytes).hexdigest(),
            "results_sha256": hashlib.sha256(results_bytes).hexdigest(),
            "results_bytes": len(results_bytes),
            "return_code": return_code,
            "all_gates_pass": all_pass,
        }
        return SimulationResult(
            status="executed",
            solver="xschem",
            readiness_level=4 if all_pass else 3,
            reason=(
                "xschem 3.4.7 netlisted the series-RC schematic and the "
                "generated netlist loads in ngspice 47; the AC sweep and "
                "step response agree with the predeclared exact values "
                "within the gates."
                if all_pass
                else "xschem 3.4.7 netlist + ngspice 47 probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                analysis.ac_nearest_fc_mag,
                analysis.ac_nearest_fc_exact,
                GATE_AC_TOLERANCE_PCT,
                "|H| of the xschem-netlisted series-RC low-pass at the "
                "grid point nearest fc vs the exact 1/sqrt(1+(f/fc)^2)",
            ),
            warnings=(
                (
                    "Fixed series-RC schematic-to-netlist probe only; "
                    "not a hierarchical schematic, symbol creation, "
                    "Verilog/VHDL netlist, tEDAx export, schematic "
                    "export, interactive simulation, waveform viewing, "
                    "GUI, or full-toolkit claim."
                ),
            ),
            command=tuple(commands[-1]) if commands else (),
            return_code=return_code,
            runtime_seconds=runtime,
            solver_version=f"xschem {XSCHEM_VERSION}",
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

    def parse(self, output: Path) -> XschemRunAssessment:
        """Read an ``xschem_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"xschem run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise TypeError("xschem run record is not a JSON object")
        return assess_xschem_run(record)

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
        current = quantities.get("ac_nearest_fc_mag")
        exact = quantities.get("ac_nearest_fc_exact")
        # Recompute the error from the extracted value itself: the
        # target comparison is a stale record of the run, so trusting
        # its error_pct would let a tampered magnitude stay verified.
        if (
            isinstance(current, (int, float))
            and isinstance(exact, (int, float))
            and math.isfinite(current)
            and math.isfinite(exact)
            and exact != 0
        ):
            error_pct: float | None = rel_err(float(current), float(exact)) * 100.0
        else:
            error_pct = None
        return QuantityEvidence(
            quantity=(
                "|H| of the xschem-netlisted series-RC low-pass at the "
                "grid point nearest fc vs the exact 1/sqrt(1+(f/fc)^2)"
            ),
            target_value=(float(exact) if isinstance(exact, (int, float)) else None),
            target_unit="1",
            extracted_value=(current if isinstance(current, (int, float)) else None),
            extracted_unit="1",
            error_percent=error_pct,
            tolerance_percent=GATE_AC_TOLERANCE_PCT,
            status=status,
            solver=f"xschem {XSCHEM_VERSION}",
            command=" ".join(result.command) if result.command else None,
            input_files=[
                result.artifacts[key]
                for key in ("input", "schematic")
                if key in result.artifacts
            ],
            output_files=(
                [result.artifacts["output_results"]]
                if "output_results" in result.artifacts
                else []
            ),
            parser="textlayout.solvers.xschem_adapter.XschemAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        The mutable ``all_gates_pass`` summary flag is never trusted on
        its own: verification also requires an in-tolerance target
        comparison and a ``QuantityEvidence`` that the shared evidence
        contract accepts -- which in turn requires a finite extracted
        magnitude and existing non-empty solver output on disk. Deleting
        the results JSON after execution therefore un-verifies the run.
        """

        if result.solver != "xschem" or result.status != "executed":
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

        The claim is explicit: the pinned xschem 3.4.7 netlists a
        series-RC low-pass schematic (R = 1 kOhm, C = 10 nF) to a
        SPICE deck in headless no-X mode, and the generated netlist,
        loaded by ngspice 47, reproduces the exact AC transfer
        function and step response within the stated gates. No
        hierarchical schematic, symbol creation, Verilog/VHDL
        netlist, tEDAx export, schematic export, interactive
        simulation, waveform viewing, GUI, or full-toolkit claim is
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
            quantity_evidence = self._quantity_evidence(result, status).model_dump(
                mode="json"
            )
        return {
            "schema": "textlayout.xschem-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "xschem",
            "required_xschem_version": XSCHEM_VERSION,
            "xschem_version": XSCHEM_VERSION,
            "xschem_tarball_sha256": XSCHEM_TARBALL_SHA256,
            "xschem_binary_sha256": XSCHEM_BINARY_SHA256,
            "ngspice_version": NGSPICE_VERSION,
            "ngspice_binary_sha256": NGSPICE_BINARY_SHA256,
            "source_pin": XSCHEM_TARBALL_SHA256,
            "quantity": (
                "|H| of the xschem-netlisted series-RC low-pass at the "
                "grid point nearest fc vs the exact 1/sqrt(1+(f/fc)^2), "
                "with the step response vs 1 - exp(-t/RC)"
            ),
            "gates": {
                "ac_max_rel_error": GATE_AC_MAX_REL_ERROR,
                "ac_max_phase_error_rad": GATE_AC_MAX_PHASE_ERROR_RAD,
                "tran_max_rel_error": GATE_TRAN_MAX_REL_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.xschem_adapter.XschemAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "AC_POINTS_PER_DECADE",
    "AC_START_HZ",
    "AC_STOP_HZ",
    "CAPACITANCE_F",
    "COMPONENT_NAME",
    "CUTOFF_HZ",
    "EXPECTED_AC_POINT_COUNT",
    "GATE_AC_TOLERANCE_PCT",
    "GATE_TRAN_TOLERANCE_PCT",
    "INPUT_FILE",
    "NETLIST_FILE",
    "NGSPICE_BINARY_SHA256",
    "NGSPICE_CACHE_DIRNAME",
    "NGSPICE_ENV_VAR",
    "NGSPICE_VERSION",
    "OUTPUT_AC_RAW_FILE",
    "OUTPUT_TRAN_RAW_FILE",
    "RC_SECONDS",
    "RESISTANCE_OHM",
    "RESULTS_FILE",
    "RUN_RECORD_FILE",
    "SCHEMATIC_FILE",
    "SCHEMATIC_TEXT",
    "TRAN_STEP_US",
    "TRAN_STOP_US",
    "TRAN_TARGET_TIMES_US",
    "XSCHEM_BINARY_NAME",
    "XSCHEM_BINARY_SHA256",
    "XSCHEM_CACHE_DIRNAME",
    "XSCHEM_ENV_VAR",
    "XSCHEM_LICENSE",
    "XSCHEM_MASTER_TIP_COMMIT",
    "XSCHEM_SOURCE",
    "XSCHEM_TAG_COMMIT",
    "XSCHEM_TARBALL_BYTES",
    "XSCHEM_TARBALL_SHA256",
    "XSCHEM_VERSION",
    "XschemAdapter",
    "XschemAnalysis",
    "XschemInput",
    "XschemNetlistCheck",
    "XschemRunAssessment",
    "analyse_xschem_run",
    "assess_xschem_run",
    "default_input",
    "discover_ngspice",
    "discover_xschem",
    "gate_results",
    "ngspice_available",
    "ngspice_version",
    "parse_xschem_netlist",
    "rel_err",
    "xschem_available",
    "xschem_binary_matches_pin",
    "xschem_library_path",
    "xschem_runs",
    "xschem_version",
]
