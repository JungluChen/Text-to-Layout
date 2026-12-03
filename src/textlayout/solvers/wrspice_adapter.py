"""Typed WRspice adapter: single-JJ RSJ transient probe.

WRspice (``github.com/wrcad/xictools``, Whiteley Research Inc.) is the
SPICE circuit simulator of the XicTools suite, descended from Berkeley
SPICE3, released open-source under the Apache-2.0 license. It reads
SPICE decks (``.cir``), performs transient / AC / DC analyses with a
built-in Josephson-junction device model (``.model ... jj(level=1)``,
the internal RSJ model), and writes SPICE3 raw output. This adapter
drives the pinned source-built ``wrspice`` 4.3.24 binary; it never
links WRspice code and never vendors it -- the adapter only writes a
netlist, invokes the user-installed external binary as a subprocess,
and parses the ASCII raw file it writes back with stdlib only.

The bounded scope is the one deterministic transient run that can be
executed on this machine and checked against predeclared truth with
an independent re-read: a single overdamped Josephson junction
(RSJ, level=1, ``rtype=0``), DC-biased above its critical current,
simulated for 500 ps on a uniform 0.05 ps grid. The predeclared truth
is first-principles RSJ theory, not a fitted number:

* The junction (``Ic = 100 uA``) is biased with a DC current source
  of ``I = 200 uA`` through a shunt that is ohmic at every voltage
  (``R = 5 ohm``) with no capacitance (``C = 0``, so the
  Stewart-McCumber parameter is exactly zero and the junction is
  overdamped). The RSJ equation is then ``I = Ic*sin(phi) +
  V/R`` with ``V = (Phi0/2*pi)*dphi/dt``, whose time-averaged
  voltage over whole periods is exactly ``<V> = R*sqrt(I^2 -
  Ic^2) = 866.0254037844386 uV``.
* The junction voltage therefore swings exactly between
  ``R*(I - Ic) = 500 uV`` and ``R*(I + Ic) = 1500 uV``.
* Every ``2*pi`` phase slip carries exactly one flux quantum:
  integrating the voltage trace over any window gives
  ``(Phi0/2*pi)*Delta_phi`` with the CODATA-2018 exact
  ``Phi0 = 2.067833848e-15 Wb``.

How the WRspice JJ model is set to exactly this RSJ circuit
(verified against the pinned source, ``wrspice/devlib/jj/``;
see ``docs/integrations/wrspice.md``):

* ``rtype=0`` selects the no-quasiparticle branch of ``jj_iv``
  (``jjload.cc``: every ``rtype`` other than 1-4 falls through to
  ``js_gqt = 0``), so the device itself contributes no shunt
  conductance; the only ohmic path is the external shunt.
* The external shunt is set with the instance parameter
  ``vshunt``. Upstream computes its conductance as
  ``gshunt = Ic/vshunt - g0`` (``jjset.cc``), where ``g0 = 1/r0``
  is the subgap conductance (area 1, so the area factor is
  exactly 1). With the model ``r0=500`` ohm, ``g0 = 2 mS``, so
  ``vshunt = Ic/(1/R + g0) = 100 uA / (0.2 S + 0.002 S) =
  495.04950495049505 uV`` makes the total transient ohmic
  conductance exactly ``0.2 S``, i.e. ``R = 5 ohm``. (Setting
  ``vshunt = Ic*R = 500 uV`` instead would leave the 2 mS
  subgap conductance uncompensated, a 1% resistance error.)
* ``cap=0`` with ``cpic=0`` gives exactly zero junction
  capacitance (the ``cap`` range check admits 0 because
  ``CPICmin = 0``; ``JJcap`` scales with area, which is 1).
* ``ics=100u`` with model ``icrit=100u`` gives area 1, and the
  temperature factor is exactly 1 at the default operating
  temperature (``deftemp = tnom = 4.2 K``), so the critical
  current is exactly ``100 uA``.
* The phase node (third node of the ``b`` element, node 101)
  carries the junction phase in radians, read back as
  ``v(101)``; the transient runs ``uic`` (no DC operating
  point -- upstream warns a JJ biased above Ic at t=0 can fail
  the first step after a DCOP, ``jjload.cc``).

Observed on the pinned 4.3.24 on Linux (two runs, bit-identical
except the raw file's ``Date:`` header line): 10,001 samples on
the uniform 0.05 ps grid; over the settled 100-500 ps window
(8,001 samples) the mean voltage is 865.7692 uV (3.0e-4 relative
to the RSJ value), the pulse-area identity holds to 1.2e-7
relative, and the sampled voltage extrema are 500.14 uV /
1498.75 uV. The 1% gates sit ~30x above the observed errors
while still rejecting a wrong circuit, case, or install. No SFQ
logic cell, no JTL, no SQUID, no noise, no sweep, no Verilog-A
JJ model (level=2), no microscopic model (level=3), no GUI, and
no full-toolkit claim is covered.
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

WRSPICE_SOURCE = "https://github.com/wrcad/xictools"
#: Pinned release: XicTools tag ``xt-4.3.24`` (WRspice 4.3.24),
#: commit ``8591744a22359b14d7b7bcb015aa625f4fef43bc`` (2026-11-09),
#: built from the codeload tarball for that commit. The master tip
#: at review time (``c1244c23a99118843db48cee9860218befe98753``,
#: 2026-11-22) is newer but untagged, so the release tag is pinned.
WRSPICE_VERSION = "4.3.24"
WRSPICE_TAG = "xt-4.3.24"
WRSPICE_PIN = "8591744a22359b14d7b7bcb015aa625f4fef43bc"
WRSPICE_TARBALL_SHA256 = (
    "b71cf8d9dbf1b2f206cbf1a8114519cf66f3365e093331ea7410909a028c669c"
)
WRSPICE_TARBALL_BYTES = 112205607
WRSPICE_LICENSE = "Apache-2.0"
WRSPICE_ENV_VAR = "TEXTLAYOUT_WRSPICE"
WRSPICE_CACHE_DIRNAME = "textlayout-wrspice"
#: CODATA-2018 exact flux quantum, used for the pulse-area identity.
CODATA_PHI0_WB = 2.067833848e-15
#: (Phi0 / 2*pi), the volts-seconds per radian of phase slip.
PHI0_2PI_WB = CODATA_PHI0_WB / (2.0 * math.pi)

#: Fixed smoke case: the single-JJ RSJ probe (``WRspiceProbe``).
COMPONENT_NAME = "WRspiceProbe"
NETLIST_FILE = "WRspiceProbe.cir"
OUTPUT_RAW_FILE = "WRspiceProbe.raw"
RUN_RECORD_FILE = "wrspice_run.json"
INPUT_FILE = "wrspice_smoke_input.json"
BIAS_CURRENT_UA = 200.0
CRITICAL_CURRENT_UA = 100.0
SHUNT_RESISTANCE_OHM = 5.0
JUNCTION_CAPACITANCE_F = 0.0
#: Model subgap resistance (ohm); g0 = 1/r0 = 2 mS, compensated by vshunt.
MODEL_R0_OHM = 500.0
#: vshunt = Ic / (1/R + 1/r0), so the total ohmic conductance is exactly 0.2 S.
VSHUNT_UV = 495.04950495049505
MODEL_RN_OHM = 5.0
GAP_VOLTAGE_MV = 2.8
TRAN_STEP_PS = 0.05
TRAN_STOP_PS = 500.0
WINDOW_START_PS = 100.0
EXPECTED_SAMPLE_COUNT = 10001
EXPECTED_WINDOW_SAMPLE_COUNT = 8001
#: RSJ truth: <V> = R*sqrt(I^2 - Ic^2), V in [R*(I-Ic), R*(I+Ic)].
EXPECTED_MEAN_VOLTAGE_V = SHUNT_RESISTANCE_OHM * math.sqrt(
    (BIAS_CURRENT_UA * 1e-6) ** 2 - (CRITICAL_CURRENT_UA * 1e-6) ** 2
)
EXPECTED_V_MIN_V = SHUNT_RESISTANCE_OHM * (
    BIAS_CURRENT_UA - CRITICAL_CURRENT_UA
) * 1e-6
EXPECTED_V_MAX_V = SHUNT_RESISTANCE_OHM * (
    BIAS_CURRENT_UA + CRITICAL_CURRENT_UA
) * 1e-6
#: Gates: 1% relative on every comparison. Observed errors are
#: ~3e-4 (mean voltage vs RSJ) and ~1e-7 (pulse-area identity),
#: so the gates sit ~30x above observation while still rejecting
#: a wrong circuit, case, or install.
GATE_MAX_REL_ERROR = 1e-2
GATE_TOLERANCE_PCT = GATE_MAX_REL_ERROR * 100.0

NETLIST_TEXT = """* WRspiceProbe: single overdamped Josephson junction, DC-biased above Ic
* Ic = 100 uA, I = 200 uA, R = 5 ohm (ohmic shunt via vshunt), C = 0
* RSJ truth: <V> = R*sqrt(I^2 - Ic^2) = 866.0254037844386 uV
* V in [500 uV, 1500 uV]; each 2*pi phase slip carries one flux quantum.
.model jjmod jj(level=1 rtype=0 icrit=100u rn=5 r0=500 cap=0 cpic=0 vg=2.8m)
b1 1 0 101 jjmod ics=100u vshunt=495.04950495049505u
i1 0 1 dc 200u
.tran 0.05p 500p 0 0.05p uic
.control
set filetype=ascii
run
write WRspiceProbe.raw v(1) v(101)
.endc
.end
"""


def rel_err(value: float, exact: float) -> float:
    """Relative error of ``value`` against a nonzero ``exact`` value."""

    return abs(value - exact) / abs(exact)


def _fmt(value: float) -> str:
    """Shortest stable rendering used in failure messages."""

    return f"{value:.6g}"


class WRspiceInput(BaseModel):
    """Explicit inputs for the fixed single-JJ RSJ smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    wrspice_version: str = Field(default=WRSPICE_VERSION, pattern=r"^4\.3\.24$")
    wrspice_pin: str = Field(default=WRSPICE_PIN, min_length=40, max_length=40)
    tarball_sha256: str = Field(
        default=WRSPICE_TARBALL_SHA256, min_length=64, max_length=64
    )
    component_name: str = Field(default=COMPONENT_NAME)
    netlist: str = Field(default=NETLIST_TEXT, min_length=1)
    bias_current_ua: float = Field(default=BIAS_CURRENT_UA, gt=0)
    critical_current_ua: float = Field(default=CRITICAL_CURRENT_UA, gt=0)
    shunt_resistance_ohm: float = Field(default=SHUNT_RESISTANCE_OHM, gt=0)
    junction_capacitance_f: float = Field(default=JUNCTION_CAPACITANCE_F, ge=0)
    model_r0_ohm: float = Field(default=MODEL_R0_OHM, gt=0)
    vshunt_uv: float = Field(default=VSHUNT_UV, gt=0)
    gap_voltage_mv: float = Field(default=GAP_VOLTAGE_MV, gt=0)
    tran_step_ps: float = Field(default=TRAN_STEP_PS, gt=0)
    tran_stop_ps: float = Field(default=TRAN_STOP_PS, gt=0)
    window_start_ps: float = Field(default=WINDOW_START_PS, ge=0)
    expected_sample_count: int = Field(default=EXPECTED_SAMPLE_COUNT, gt=0)
    expected_mean_voltage_v: float = Field(
        default=EXPECTED_MEAN_VOLTAGE_V, gt=0
    )
    expected_v_min_v: float = Field(default=EXPECTED_V_MIN_V, gt=0)
    expected_v_max_v: float = Field(default=EXPECTED_V_MAX_V, gt=0)


class WRspiceRunAssessment(BaseModel):
    """Strict reading of a ``wrspice_run.json`` produced by this adapter."""

    # ``populate_by_name`` lets the constructor take the field name even
    # though input JSON uses the ``schema`` alias (see ``record_schema``).
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    # ``schema`` is taken on BaseModel itself, so the run-record schema string
    # lives under ``record_schema`` and is read from the JSON ``schema`` key.
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.wrspice-probe-run\.v1$"
    )
    wrspice_version: str = Field(pattern=r"^4\.3\.24$")
    wrspice_pin: str = Field(min_length=40, max_length=40)
    sample_count: int = Field(ge=0)
    window_start_ps: float = Field(ge=0)
    window_sample_count: int = Field(ge=0)
    mean_voltage_v: float = Field(gt=0)
    expected_mean_voltage_v: float = Field(gt=0)
    rel_mean_voltage_error: float = Field(ge=0)
    pulse_area_integral_vs: float = Field(gt=0)
    pulse_area_expected_vs: float = Field(gt=0)
    rel_pulse_area_error: float = Field(ge=0)
    v_min_v: float = Field(gt=0)
    v_max_v: float = Field(gt=0)
    expected_v_min_v: float = Field(gt=0)
    expected_v_max_v: float = Field(gt=0)
    rel_v_min_error: float = Field(ge=0)
    rel_v_max_error: float = Field(ge=0)
    raw_sha256: str = Field(min_length=64, max_length=64)
    raw_bytes: int = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> WRspiceInput:
    """The one predeclared smoke case, from the module-level truth."""

    return WRspiceInput()


@dataclass(frozen=True, slots=True)
class WRspiceTrace:
    """A parsed WRspice ASCII raw transient trace (time, voltage, phase)."""

    times_s: tuple[float, ...]
    voltages_v: tuple[float, ...]
    phases_rad: tuple[float, ...]

    @property
    def sample_count(self) -> int:
        return len(self.times_s)


def parse_wrspice_raw(data: bytes) -> WRspiceTrace:
    """Parse a WRspice ASCII raw file (``time, v(1), v(101)``) with stdlib only.

    The SPICE3 raw layout is strict: a header (``No. Variables:``,
    ``No. Points:``, a ``Variables:`` block), then ``Values:`` where
    each point starts with a line ``<index>\\t<first value>`` and the
    remaining values follow one per line. Raises ``ValueError`` on a
    missing header, a wrong variable list, a non-finite value, or
    non-increasing time. The trace is returned unmodified; gating
    happens in :func:`analyse_trace` / :func:`gate_results`.
    """

    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"wrspice raw file is not UTF-8 text: {exc}") from exc
    lines = text.splitlines()
    try:
        values_idx = lines.index("Values:")
    except ValueError as exc:
        raise ValueError("wrspice raw file has no 'Values:' section") from exc
    header = lines[:values_idx]
    nvar = None
    npts = None
    flags = None
    for line in header:
        if line.startswith("No. Variables:"):
            nvar = int(line.split(":", 1)[1].strip())
        elif line.startswith("No. Points:"):
            npts = int(line.split(":", 1)[1].strip())
        elif line.startswith("Flags:"):
            flags = line.split(":", 1)[1].strip()
    if nvar is None or npts is None:
        raise ValueError("wrspice raw file header is missing No. Variables/Points")
    if flags != "real":
        raise ValueError(f"wrspice raw file is not real-valued (Flags: {flags!r})")
    try:
        var_idx = header.index("Variables:")
    except ValueError as exc:
        raise ValueError("wrspice raw file header has no 'Variables:' block") from exc
    names: list[str] = []
    for k in range(nvar):
        try:
            names.append(header[var_idx + 1 + k].split()[1])
        except (IndexError, ValueError) as exc:
            raise ValueError("wrspice raw file Variables block is truncated") from exc
    if names != ["time", "v(1)", "v(101)"]:
        raise ValueError(f"wrspice raw file has unexpected variables: {names!r}")
    times: list[float] = []
    voltages: list[float] = []
    phases: list[float] = []
    j = values_idx + 1
    expected_index = 0
    while j < len(lines):
        parts = lines[j].split("\t")
        if len(parts) != 2:
            raise ValueError(f"wrspice raw file has a malformed value line: {lines[j]!r}")
        try:
            index = int(parts[0].strip())
            first = float(parts[1].strip())
        except ValueError as exc:
            raise ValueError(f"wrspice raw file has a non-numeric value: {lines[j]!r}") from exc
        if index != expected_index:
            raise ValueError(
                f"wrspice raw file point index {index} != expected {expected_index}"
            )
        j += 1
        rest: list[float] = []
        for _ in range(nvar - 1):
            if j >= len(lines):
                raise ValueError("wrspice raw file ends mid-point")
            try:
                rest.append(float(lines[j].strip()))
            except ValueError as exc:
                raise ValueError(
                    f"wrspice raw file has a non-numeric value: {lines[j]!r}"
                ) from exc
            j += 1
        t, v, p = first, rest[0], rest[1]
        if not (math.isfinite(t) and math.isfinite(v) and math.isfinite(p)):
            raise ValueError(f"wrspice raw file has a non-finite value at point {index}")
        if times and t <= times[-1]:
            raise ValueError(f"wrspice raw file time is not strictly increasing at {t!r}")
        times.append(t)
        voltages.append(v)
        phases.append(p)
        expected_index += 1
    if not times:
        raise ValueError("wrspice raw file has no data points")
    if len(times) != npts:
        raise ValueError(
            f"wrspice raw file has {len(times)} points, header says {npts}"
        )
    return WRspiceTrace(
        times_s=tuple(times), voltages_v=tuple(voltages), phases_rad=tuple(phases)
    )


@dataclass(frozen=True, slots=True)
class WRspiceAnalysis:
    """Window statistics for the settled part of a WRspice trace."""

    sample_count: int
    window_start_ps: float
    window_sample_count: int
    window_duration_s: float
    voltage_integral_vs: float
    mean_voltage_v: float
    delta_phase_rad: float
    pulse_area_expected_vs: float
    v_min_v: float
    v_max_v: float
    phase_monotonic: bool


def analyse_trace(trace: WRspiceTrace, *, window_start_ps: float = WINDOW_START_PS) -> WRspiceAnalysis:
    """Reduce a trace to the settled-window quantities and RSJ checks.

    The window starts at ``window_start_ps`` (the first 100 ps are
    discarded as the switch-on transient) and runs to the end of the
    trace. The voltage integral uses the trapezoid rule summed with
    :func:`math.fsum`; the pulse-area identity compares that integral
    against ``(Phi0/2*pi)*Delta_phi`` from WRspice's own printed phase.
    """

    window_start_s = window_start_ps * 1e-12
    idx = [i for i, t in enumerate(trace.times_s) if t >= window_start_s]
    if len(idx) < 2:
        raise ValueError("wrspice trace has fewer than 2 samples in the settled window")
    w_times = [trace.times_s[i] for i in idx]
    w_volts = [trace.voltages_v[i] for i in idx]
    w_phases = [trace.phases_rad[i] for i in idx]
    integral = math.fsum(
        (w_volts[i] + w_volts[i + 1]) / 2.0 * (w_times[i + 1] - w_times[i])
        for i in range(len(w_times) - 1)
    )
    duration = w_times[-1] - w_times[0]
    if duration <= 0:
        raise ValueError("wrspice settled window has non-positive duration")
    delta_phase = w_phases[-1] - w_phases[0]
    return WRspiceAnalysis(
        sample_count=trace.sample_count,
        window_start_ps=window_start_ps,
        window_sample_count=len(idx),
        window_duration_s=duration,
        voltage_integral_vs=integral,
        mean_voltage_v=integral / duration,
        delta_phase_rad=delta_phase,
        pulse_area_expected_vs=PHI0_2PI_WB * delta_phase,
        v_min_v=min(w_volts),
        v_max_v=max(w_volts),
        phase_monotonic=all(
            w_phases[i + 1] >= w_phases[i] for i in range(len(w_phases) - 1)
        ),
    )


def gate_results(analysis: WRspiceAnalysis) -> dict[str, bool]:
    """Judge the settled-window analysis against the 1% gates."""

    return {
        "sample_count_is_10001": analysis.sample_count == EXPECTED_SAMPLE_COUNT,
        "window_sample_count_is_8001": (
            analysis.window_sample_count == EXPECTED_WINDOW_SAMPLE_COUNT
        ),
        "mean_voltage_within_1pct": rel_err(
            analysis.mean_voltage_v, EXPECTED_MEAN_VOLTAGE_V
        )
        <= GATE_MAX_REL_ERROR,
        "pulse_area_identity_within_1pct": rel_err(
            analysis.voltage_integral_vs, analysis.pulse_area_expected_vs
        )
        <= GATE_MAX_REL_ERROR,
        "v_min_within_1pct": rel_err(analysis.v_min_v, EXPECTED_V_MIN_V)
        <= GATE_MAX_REL_ERROR,
        "v_max_within_1pct": rel_err(analysis.v_max_v, EXPECTED_V_MAX_V)
        <= GATE_MAX_REL_ERROR,
        "phase_monotonic": analysis.phase_monotonic,
    }


def assess_wrspice_run(run: dict[str, Any]) -> WRspiceRunAssessment:
    """Validate a run record and recompute its gates from its numbers.

    The recorded ``all_gates_pass`` flag, the ``gate_results``
    entries, and the recorded relative errors are never trusted on
    their own: the relative errors are recomputed from the recorded
    quantities against the predeclared RSJ truth, the gates are
    recomputed from those, and the assessment's ``all_gates_pass``
    is true only when the recomputation passes, the recorded flag
    is true, and the recorded gate entries agree. A tampered record
    therefore assesses as failed, never as passed. A structurally
    missing or mistyped record raises ``ValueError``.
    """

    try:
        results = run["results"]
        gate_results_record = run["gate_results"]
        raw = WRspiceRunAssessment.model_validate(
            {
                "schema": run["schema"],
                "wrspice_version": run["wrspice_version"],
                "wrspice_pin": run["wrspice_pin"],
                "sample_count": run["sample_count"],
                "window_start_ps": run["window_start_ps"],
                "window_sample_count": run["window_sample_count"],
                "mean_voltage_v": results["mean_voltage_v"],
                "expected_mean_voltage_v": results["expected_mean_voltage_v"],
                "rel_mean_voltage_error": results["rel_mean_voltage_error"],
                "pulse_area_integral_vs": results["voltage_integral_vs"],
                "pulse_area_expected_vs": results["pulse_area_expected_vs"],
                "rel_pulse_area_error": results["rel_pulse_area_error"],
                "v_min_v": results["v_min_v"],
                "v_max_v": results["v_max_v"],
                "expected_v_min_v": results["expected_v_min_v"],
                "expected_v_max_v": results["expected_v_max_v"],
                "rel_v_min_error": results["rel_v_min_error"],
                "rel_v_max_error": results["rel_v_max_error"],
                "raw_sha256": run["raw_sha256"],
                "raw_bytes": run["raw_bytes"],
                "return_code": results["return_code"],
                "solver_success": results["solver_success"],
                "all_gates_pass": run["all_gates_pass"],
            }
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"wrspice run record is missing or invalid: {exc}") from exc
    delta_phase = run.get("delta_phase_rad")
    pulse_area_expected = (
        PHI0_2PI_WB * float(delta_phase)
        if isinstance(delta_phase, (int, float))
        else float("nan")
    )
    recomputed_rel = {
        "rel_mean_voltage_error": rel_err(
            raw.mean_voltage_v, EXPECTED_MEAN_VOLTAGE_V
        ),
        "rel_pulse_area_error": rel_err(
            raw.pulse_area_integral_vs, pulse_area_expected
        ),
        "rel_v_min_error": rel_err(raw.v_min_v, EXPECTED_V_MIN_V),
        "rel_v_max_error": rel_err(raw.v_max_v, EXPECTED_V_MAX_V),
    }
    recomputed_gates = {
        "sample_count_is_10001": raw.sample_count == EXPECTED_SAMPLE_COUNT,
        "window_sample_count_is_8001": (
            raw.window_sample_count == EXPECTED_WINDOW_SAMPLE_COUNT
        ),
        "mean_voltage_within_1pct": recomputed_rel["rel_mean_voltage_error"]
        <= GATE_MAX_REL_ERROR,
        "pulse_area_identity_within_1pct": recomputed_rel["rel_pulse_area_error"]
        <= GATE_MAX_REL_ERROR,
        "v_min_within_1pct": recomputed_rel["rel_v_min_error"]
        <= GATE_MAX_REL_ERROR,
        "v_max_within_1pct": recomputed_rel["rel_v_max_error"]
        <= GATE_MAX_REL_ERROR,
    }
    entries_agree = all(
        gate_results_record.get(key) == value
        for key, value in recomputed_gates.items()
    )
    truth_ok = (
        raw.wrspice_version == WRSPICE_VERSION
        and raw.wrspice_pin == WRSPICE_PIN
        and raw.expected_mean_voltage_v == EXPECTED_MEAN_VOLTAGE_V
        and raw.expected_v_min_v == EXPECTED_V_MIN_V
        and raw.expected_v_max_v == EXPECTED_V_MAX_V
        and raw.pulse_area_expected_vs == pulse_area_expected
        and raw.return_code == 0
        and raw.solver_success is True
    )
    # Phase monotonicity cannot be recomputed from the record alone
    # (the record stores only Delta_phi, not the phase series), so the
    # recorded flag is required to be true as well: a record that claims
    # a non-monotonic phase must never assess as passed.
    passes = bool(
        raw.all_gates_pass
        and truth_ok
        and entries_agree
        and gate_results_record.get("phase_monotonic") is True
        and all(recomputed_gates.values())
    )
    return WRspiceRunAssessment.model_validate(
        {
            "schema": run["schema"],
            "wrspice_version": raw.wrspice_version,
            "wrspice_pin": raw.wrspice_pin,
            "sample_count": raw.sample_count,
            "window_start_ps": raw.window_start_ps,
            "window_sample_count": raw.window_sample_count,
            "mean_voltage_v": raw.mean_voltage_v,
            "expected_mean_voltage_v": raw.expected_mean_voltage_v,
            "rel_mean_voltage_error": recomputed_rel["rel_mean_voltage_error"],
            "pulse_area_integral_vs": raw.pulse_area_integral_vs,
            "pulse_area_expected_vs": pulse_area_expected,
            "rel_pulse_area_error": recomputed_rel["rel_pulse_area_error"],
            "v_min_v": raw.v_min_v,
            "v_max_v": raw.v_max_v,
            "expected_v_min_v": raw.expected_v_min_v,
            "expected_v_max_v": raw.expected_v_max_v,
            "rel_v_min_error": recomputed_rel["rel_v_min_error"],
            "rel_v_max_error": recomputed_rel["rel_v_max_error"],
            "raw_sha256": raw.raw_sha256,
            "raw_bytes": raw.raw_bytes,
            "return_code": raw.return_code,
            "solver_success": raw.solver_success,
            "all_gates_pass": passes,
        }
    )


_VERSION_RE = re.compile(rb"release (\d+\.\d+\.\d+)")


def _locate_wrspice(explicit: str | None = None) -> str | None:
    """Locate the ``wrspice`` executable without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_WRSPICE`` (a path or a ``PATH`` name),
    ``wrspice`` on ``PATH``, then the repository ``.tools`` tree and
    every ``$HOME/.cache/textlayout-*`` directory. Returns the path
    string, or ``None`` when nothing is located.
    """

    for value in (explicit, os.environ.get(WRSPICE_ENV_VAR) if explicit is None else None):
        if not value:
            continue
        candidate = Path(value).expanduser()
        if candidate.is_file():
            return str(candidate)
        if candidate.is_dir():
            # An install-prefix directory: the isolated install lays
            # out as $PREFIX/xictools/bin/wrspice.
            for sub in (
                "xictools/bin/wrspice",
                "xictools/bin/wrspice.exe",
                "bin/wrspice",
                "bin/wrspice.exe",
                "wrspice",
                "wrspice.exe",
            ):
                sub_candidate = candidate / sub
                if sub_candidate.is_file() and os.access(sub_candidate, os.X_OK):
                    return str(sub_candidate)
            return None
        resolved = shutil.which(value)
        if resolved:
            return resolved
        return None
    resolved = shutil.which("wrspice")
    if resolved:
        return resolved
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for pattern in (
            "wrspice",
            "*/wrspice",
            "*/bin/wrspice",
            "*/*/wrspice",
            "*/xictools/bin/wrspice",
        ):
            for candidate in sorted(root.glob(pattern)):
                try:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return str(candidate)
                except OSError:
                    continue
    return None


def discover_wrspice(explicit: str | None = None) -> str | None:
    """Return the discovered ``wrspice`` path, or ``None``.

    Discovery never installs, downloads, or executes a WRspice workload.
    """

    try:
        return _locate_wrspice(explicit)
    except (OSError, ValueError):
        return None


def wrspice_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered binary (``--version``), or None.

    The banner reads ``WRspice circuit simulation system, release 4.3.24,
    build ...`` (``--version`` itself is an unrecognized option, warned
    about on stderr, but the banner is still printed and the exit code
    is 0); the version is the ``4.3.24`` part.
    """

    executable = discover_wrspice(explicit)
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
    match = _VERSION_RE.search((completed.stdout or b"") + (completed.stderr or b""))
    if match is None:
        return None
    return match.group(1).decode("ascii")


def wrspice_available(explicit: str | None = None) -> bool:
    """True only when the pinned WRspice 4.3.24 binary is discoverable."""

    if discover_wrspice(explicit) is None:
        return False
    return wrspice_version(explicit) == WRSPICE_VERSION


class WRspiceAdapter:
    """Typed adapter for the pinned ``wrspice`` 4.3.24 binary."""

    name = "wrspice"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_wrspice(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return wrspice_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed single-JJ RSJ smoke-case input; no WRspice run here.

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
                solver="wrspice",
                readiness_level=0,
                reason=f"wrspice probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="wrspice",
                readiness_level=0,
                reason=f"wrspice probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / INPUT_FILE
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        netlist_path = out / NETLIST_FILE
        netlist_path.write_text(inputs.netlist, encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="wrspice",
            readiness_level=2,
            reason="wrspice single-JJ RSJ probe input prepared; no WRspice run.",
            output_dir=out,
            artifacts={"input": str(payload), "netlist": str(netlist_path)},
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
        """Run the pinned ``wrspice`` on the prepared netlist and parse the raw file."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="wrspice",
                readiness_level=prepared.readiness_level,
                reason="Prepared wrspice run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        # Resolve the output directory: prepare() may have been given a
        # relative path, and every path the child process sees must be
        # anchored at it (a relative netlist path would otherwise be
        # resolved against the child's working directory, which IS the
        # output directory).
        out = Path(prepared.output_dir).resolve()
        artifacts = dict(prepared.artifacts)
        input_path = Path(artifacts.get("input", out / INPUT_FILE))
        if not input_path.is_file():
            input_path = out / INPUT_FILE
        try:
            inputs = WRspiceInput.model_validate_json(input_path.read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="wrspice",
                readiness_level=prepared.readiness_level,
                reason=f"wrspice probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        artifacts["input"] = str(input_path.resolve())
        # Resolve the executable once and use that resolved path for
        # probing, execution, and hashing: a bare PATH name or an
        # install-prefix directory must never reach the hash step.
        # The resolved path is also made absolute: discovery returns a
        # relative path unchanged when ``executable`` (or
        # ``TEXTLAYOUT_WRSPICE``) names one, and the version probe
        # would succeed from the caller's directory while the launch
        # -- which runs with cwd set to the output directory -- would
        # raise FileNotFoundError on it.
        exe = discover_wrspice(executable)
        if exe is not None:
            exe = str(Path(exe).resolve())
        if exe is None or not wrspice_available(exe):
            return SimulationResult(
                status="skipped",
                solver="wrspice",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned wrspice 4.3.24 is not installed; "
                    "returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        netlist_path = Path(artifacts.get("netlist", out / NETLIST_FILE))
        if not netlist_path.is_file():
            netlist_path = out / NETLIST_FILE
            netlist_path.write_text(inputs.netlist, encoding="utf-8")
        netlist_path = netlist_path.resolve()
        artifacts["netlist"] = str(netlist_path)
        raw_path = out / OUTPUT_RAW_FILE
        record_path = out / RUN_RECORD_FILE
        # A re-run must never inherit the previous run's output: remove
        # any stale raw file and run record before launching, so a
        # zero-exit launch that writes nothing is reported as failed
        # instead of re-promoting the old trace.
        for stale in (raw_path, record_path):
            try:
                stale.unlink()
            except FileNotFoundError:
                pass
        started = time.perf_counter()
        try:
            execution = run_subprocess(
                [exe, "-b", str(netlist_path)],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="wrspice",
            )
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="wrspice",
                readiness_level=prepared.readiness_level,
                reason="wrspice timed out; partial output retained in wrspice logs.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=(exe, "-b", str(netlist_path)),
            )
        runtime = time.perf_counter() - started
        artifacts["stdout"] = str(execution.stdout_path)
        artifacts["stderr"] = str(execution.stderr_path)
        if execution.returncode != 0:
            return SimulationResult(
                status="failed",
                solver="wrspice",
                readiness_level=prepared.readiness_level,
                reason=(
                    f"wrspice exited with return code {execution.returncode}; "
                    "see wrspice.stdout.txt / wrspice.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=WRSPICE_VERSION,
            )
        try:
            require_artifact(raw_path, "wrspice raw output")
            raw_bytes = raw_path.read_bytes()
            trace = parse_wrspice_raw(raw_bytes)
            analysis = analyse_trace(trace, window_start_ps=inputs.window_start_ps)
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="wrspice",
                readiness_level=prepared.readiness_level,
                reason=f"wrspice output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=WRSPICE_VERSION,
            )
        gates = gate_results(analysis)
        all_pass = all(gates.values())
        rel_mean = rel_err(analysis.mean_voltage_v, EXPECTED_MEAN_VOLTAGE_V)
        rel_pulse = rel_err(
            analysis.voltage_integral_vs, analysis.pulse_area_expected_vs
        )
        rel_v_min = rel_err(analysis.v_min_v, EXPECTED_V_MIN_V)
        rel_v_max = rel_err(analysis.v_max_v, EXPECTED_V_MAX_V)
        binary_sha256 = hashlib.sha256(Path(exe).read_bytes()).hexdigest()
        record = {
            "schema": "textlayout.wrspice-probe-run.v1",
            "engine": (
                f"wrspice {WRSPICE_VERSION} (tag {WRSPICE_TAG}) WRspiceProbe: "
                "single overdamped Josephson junction (level=1 RSJ, rtype=0, "
                "Ic 100 uA, R 5 ohm via vshunt 495.04950495049505 uV, C = 0), "
                "DC-biased at 200 uA, .tran 0.05p 500p uic; V(1) and phase "
                "V(101) written to ASCII raw; settled 100-500 ps window "
                "compared against the RSJ truth <V> = R*sqrt(I^2 - Ic^2) and "
                "the flux-quantum pulse-area identity"
            ),
            "producer": "textlayout.solvers.wrspice_adapter.WRspiceAdapter.execute",
            "wrspice_version": WRSPICE_VERSION,
            "wrspice_tag": WRSPICE_TAG,
            "wrspice_pin": WRSPICE_PIN,
            "wrspice_tarball_sha256": WRSPICE_TARBALL_SHA256,
            "wrspice_binary_sha256": binary_sha256,
            "wrspice_binary": exe,
            "component_name": COMPONENT_NAME,
            "netlist_file": NETLIST_FILE,
            "output_raw_file": OUTPUT_RAW_FILE,
            "netlist_sha256": hashlib.sha256(
                netlist_path.read_bytes()
            ).hexdigest(),
            "raw_sha256": hashlib.sha256(raw_bytes).hexdigest(),
            "raw_bytes": len(raw_bytes),
            "sample_count": analysis.sample_count,
            "window_start_ps": analysis.window_start_ps,
            "window_sample_count": analysis.window_sample_count,
            "window_duration_s": analysis.window_duration_s,
            "delta_phase_rad": analysis.delta_phase_rad,
            "results": {
                "mean_voltage_v": analysis.mean_voltage_v,
                "expected_mean_voltage_v": EXPECTED_MEAN_VOLTAGE_V,
                "rel_mean_voltage_error": rel_mean,
                "voltage_integral_vs": analysis.voltage_integral_vs,
                "pulse_area_expected_vs": analysis.pulse_area_expected_vs,
                "rel_pulse_area_error": rel_pulse,
                "v_min_v": analysis.v_min_v,
                "expected_v_min_v": EXPECTED_V_MIN_V,
                "rel_v_min_error": rel_v_min,
                "v_max_v": analysis.v_max_v,
                "expected_v_max_v": EXPECTED_V_MAX_V,
                "rel_v_max_error": rel_v_max,
                "return_code": execution.returncode,
                "solver_success": execution.returncode == 0,
                "runtime_seconds": runtime,
            },
            "gates": {
                "max_rel_error": GATE_MAX_REL_ERROR,
                "note": (
                    "observed errors on the pinned 4.3.24 on Linux are "
                    "~3e-4 (mean voltage vs RSJ) and ~1e-7 (pulse-area "
                    "identity); the 1% gates sit ~30x above observation "
                    "while still rejecting a wrong circuit, case, or install."
                ),
            },
            "gate_results": gates,
            "all_gates_pass": all_pass,
            "input_file_hashes": {
                INPUT_FILE: hashlib.sha256(
                    Path(artifacts["input"]).read_bytes()
                ).hexdigest(),
                NETLIST_FILE: hashlib.sha256(
                    netlist_path.read_bytes()
                ).hexdigest(),
            },
            "output_file_hashes": {
                OUTPUT_RAW_FILE: hashlib.sha256(raw_bytes).hexdigest(),
            },
        }
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        artifacts["run_record"] = str(record_path)
        artifacts["output_raw"] = str(raw_path)
        quantities: dict[str, Any] = {
            "sample_count": analysis.sample_count,
            "window_sample_count": analysis.window_sample_count,
            "mean_voltage_v": analysis.mean_voltage_v,
            "expected_mean_voltage_v": EXPECTED_MEAN_VOLTAGE_V,
            "rel_mean_voltage_error": rel_mean,
            "voltage_integral_vs": analysis.voltage_integral_vs,
            "pulse_area_expected_vs": analysis.pulse_area_expected_vs,
            "rel_pulse_area_error": rel_pulse,
            "v_min_v": analysis.v_min_v,
            "v_max_v": analysis.v_max_v,
            "expected_v_min_v": EXPECTED_V_MIN_V,
            "expected_v_max_v": EXPECTED_V_MAX_V,
            "rel_v_min_error": rel_v_min,
            "rel_v_max_error": rel_v_max,
            "delta_phase_rad": analysis.delta_phase_rad,
            "raw_sha256": hashlib.sha256(raw_bytes).hexdigest(),
            "raw_bytes": len(raw_bytes),
            "all_gates_pass": all_pass,
        }
        return SimulationResult(
            status="executed",
            solver="wrspice",
            readiness_level=4 if all_pass else 3,
            reason=(
                "wrspice 4.3.24 single-JJ RSJ probe executed; the settled-window "
                "mean voltage and the flux-quantum pulse-area identity agree "
                "with the predeclared RSJ truth within the gates."
                if all_pass
                else "wrspice 4.3.24 single-JJ RSJ probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                analysis.mean_voltage_v,
                EXPECTED_MEAN_VOLTAGE_V,
                GATE_TOLERANCE_PCT,
                "mean junction voltage (100-500 ps window) vs RSJ <V> = R*sqrt(I^2 - Ic^2)",
            ),
            warnings=(
                (
                    "Fixed single-JJ RSJ probe only; not an SFQ logic cell, JTL, "
                    "SQUID, noise, sweep, or full-toolkit claim."
                ),
            ),
            command=execution.command,
            return_code=execution.returncode,
            runtime_seconds=runtime,
            solver_version=f"wrspice {WRSPICE_VERSION}",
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

    def parse(self, output: Path) -> WRspiceRunAssessment:
        """Read a ``wrspice_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"wrspice run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise TypeError("wrspice run record is not a JSON object")
        return assess_wrspice_run(record)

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
        mean_v = quantities.get("mean_voltage_v")
        # Recompute the error from the extracted value itself: the
        # target comparison is a stale record of the run, so trusting
        # its error_pct would let a tampered mean stay verified.
        if isinstance(mean_v, (int, float)) and math.isfinite(mean_v):
            error_pct: float | None = (
                rel_err(float(mean_v), EXPECTED_MEAN_VOLTAGE_V) * 100.0
            )
        else:
            error_pct = None
        return QuantityEvidence(
            quantity=(
                "settled-window mean junction voltage (100-500 ps window) "
                "vs the predeclared RSJ <V> = R*sqrt(I^2 - Ic^2)"
            ),
            target_value=EXPECTED_MEAN_VOLTAGE_V,
            target_unit="V",
            extracted_value=(
                mean_v if isinstance(mean_v, (int, float)) else None
            ),
            extracted_unit="V",
            error_percent=error_pct,
            tolerance_percent=GATE_TOLERANCE_PCT,
            status=status,
            solver=f"wrspice {WRSPICE_VERSION}",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [result.artifacts["netlist"]]
                if "netlist" in result.artifacts
                else []
            ),
            output_files=(
                [result.artifacts["output_raw"]]
                if "output_raw" in result.artifacts
                else []
            ),
            parser="textlayout.solvers.wrspice_adapter.WRspiceAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        The mutable ``all_gates_pass`` summary flag is never trusted on
        its own: verification also requires an in-tolerance target
        comparison and a ``QuantityEvidence`` that the shared evidence
        contract accepts — which in turn requires a finite extracted
        voltage and existing non-empty solver output on disk. Deleting
        the raw output after execution therefore un-verifies the run.
        """

        if result.solver != "wrspice" or result.status != "executed":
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

        The claim is explicit: the pinned ``wrspice`` 4.3.24
        single-JJ RSJ transient probe (one overdamped Josephson
        junction, DC-biased above Ic, 500 ps) produces a voltage
        trace whose settled-window mean and flux-quantum pulse-area
        identity agree with the predeclared first-principles RSJ
        truth within the stated 1% gates. No SFQ logic cell, JTL,
        SQUID, noise, sweep, or full-toolkit claim is implied.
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
            "schema": "textlayout.wrspice-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "wrspice",
            "required_wrspice_version": WRSPICE_VERSION,
            "wrspice_version": WRSPICE_VERSION,
            "wrspice_pin": WRSPICE_PIN,
            "wrspice_tarball_sha256": WRSPICE_TARBALL_SHA256,
            "source_pin": WRSPICE_PIN,
            "quantity": (
                "settled-window mean junction voltage vs the predeclared RSJ "
                "<V> = R*sqrt(I^2 - Ic^2), with the flux-quantum pulse-area "
                "identity and the sampled voltage extrema"
            ),
            "gates": {
                "max_rel_error": GATE_MAX_REL_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.wrspice_adapter.WRspiceAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "BIAS_CURRENT_UA",
    "CODATA_PHI0_WB",
    "COMPONENT_NAME",
    "CRITICAL_CURRENT_UA",
    "EXPECTED_MEAN_VOLTAGE_V",
    "EXPECTED_SAMPLE_COUNT",
    "EXPECTED_V_MAX_V",
    "EXPECTED_V_MIN_V",
    "EXPECTED_WINDOW_SAMPLE_COUNT",
    "GATE_MAX_REL_ERROR",
    "GATE_TOLERANCE_PCT",
    "INPUT_FILE",
    "MODEL_R0_OHM",
    "NETLIST_FILE",
    "OUTPUT_RAW_FILE",
    "PHI0_2PI_WB",
    "RUN_RECORD_FILE",
    "VSHUNT_UV",
    "WRSPICE_CACHE_DIRNAME",
    "WRSPICE_ENV_VAR",
    "WRSPICE_LICENSE",
    "WRSPICE_PIN",
    "WRSPICE_SOURCE",
    "WRSPICE_TAG",
    "WRSPICE_TARBALL_BYTES",
    "WRSPICE_TARBALL_SHA256",
    "WRSPICE_VERSION",
    "WRspiceAdapter",
    "WRspiceAnalysis",
    "WRspiceInput",
    "WRspiceRunAssessment",
    "WRspiceTrace",
    "analyse_trace",
    "assess_wrspice_run",
    "default_input",
    "discover_wrspice",
    "gate_results",
    "parse_wrspice_raw",
    "rel_err",
    "wrspice_available",
    "wrspice_version",
]
