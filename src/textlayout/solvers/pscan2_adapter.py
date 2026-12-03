"""Typed PSCAN2 adapter: single-JJ RSJ transient probe.

PSCAN2 (``pscan2sim.org``, by Pavel Shevchenko) is the
superconductor circuit simulator for SFQ/RSFQ electronics: it
reads SPICE-style netlists (``.cir``) plus circuit-definition
files (``.hdl``), and performs transient simulation of Josephson
junction circuits with the RCSJ junction model, parameter
expressions, hierarchical subcircuits, SFQHDL rules, margins, and
optimisation, through a Python module (``pscan2``) with a KLU-based
sparse solver. It is therefore an independent upstream project in
its own right -- not JoSIM (checklist #041, a C++ transient SPICE
with its own engine), and not WRspice / JSIM (checklist #043-#046,
separate items): this adapter drives PSCAN2's own transient engine
-- the isolated Python 3.8 interpreter runs a driver that calls
``pscan2.initialize`` / ``TimeStep`` on one fixed netlist, and the
adapter parses the JSON trace it writes back with stdlib only. The
exact numbers are the point: the RSJ mean voltage is 866.0254 uV,
the voltage swings exactly between 500 uV and 1500 uV, and each
``2*pi`` phase slip carries exactly one flux quantum.

The bounded scope is the one deterministic transient run that can
be executed on this machine and checked against predeclared truth
with an independent re-read: a single overdamped Josephson
junction (RSJ, ``rsj(Ic, Rn, C)`` with ``C = 0``), DC-biased above
its critical current, simulated for 1000 PSCAN time units (PUT).
The predeclared truth is first-principles RSJ theory, not a
fitted number:

* The junction (``Ic = 1.0 Iu = 100 uA``) is biased with a DC
  current source of ``I = 2.0 Iu = 200 uA`` through its own shunt,
  which is ohmic at every voltage (``Rn = 0.7462686567164178 Ru =
  5 ohm``) with no capacitance (``C = 0``, so the
  Stewart-McCumber parameter is exactly zero and the junction is
  overdamped). The RSJ equation is then ``I = Ic*sin(phi) +
  V/R`` with ``V = (Phi0/2*pi)*dphi/dt``, whose time-averaged
  voltage over whole periods is exactly ``<V> = R*sqrt(I^2 -
  Ic^2) = 866.0254037844386 uV``.
* The junction voltage therefore swings exactly between
  ``R*(I - Ic) = 500 uV`` and ``R*(I + Ic) = 1500 uV``.
* Every ``2*pi`` phase slip carries exactly one flux quantum:
  integrating the voltage trace over any window gives
  ``(Phi0/2*pi)*Delta_phi``. In PSCAN2's dimensionless units
  ``dphi/dt = V`` exactly (the time unit is defined as
  ``tu = Phi_u / Vu``), so the identity is gated in PSCAN units
  as ``integral V dt (Vu*tu) = Delta_phi (rad)``; the SI form
  carries the manual's rounded unit definitions (``1 Vu =
  0.67 mV``, ``1 tu = 0.49 ps``; ``Phi0/2*pi = 0.329e-15 Wb``
  vs CODATA-2018 exact ``0.329106e-15 Wb``, a ~0.24%
  unit-definition offset), so it is not gated in SI.

PSCAN2's dimensionless units (manual Appendix A,
``psglobals.DimUnits`` defaults): the flux unit is
``Phi0/2*pi = 0.329e-15 Wb`` (so flux in those units equals the
superconductor phase in radians); ``1 Iu = 0.1 mA``, ``1 Vu =
0.67 mV``, ``1 Ru = 6.7 ohm``, ``1 tu = 0.49 ps``. The probe
circuit is therefore ``Ic = 1.0 Iu``, ``I = 2.0 Iu``,
``R = 5/6.7 = 0.7462686567164178 Ru``, ``C = 0``, and the RSJ
truth in PSCAN units is ``<V> = 1.2925752295290127 Vu`` with
``V in [0.7462686567164178, 2.2388059701492535] Vu``.

Observed on the pinned 1.0.33 on Linux (two byte-identical runs):
10,001 samples on the adaptive grid capped at 0.1 PUT; over the
settled 200-1000 PUT window (8,000 samples) the mean voltage is
865.9488 uV (8.8e-5 relative to the RSJ value), the pulse-area
identity holds to 5.0e-6 relative, and the sampled voltage extrema
are 500 uV / 1500 uV to ~1e-6 relative. The 1% gates sit ~100x
above the observed errors while still rejecting a wrong circuit,
case, or install. No SFQ logic cell, no JTL, no SQUID, no noise,
no sweep, no margins/optimisation, no GUI, and no full-toolkit
claim is covered.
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

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus
from textlayout.integrations.inventory import tool_cache_roots
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact, run_subprocess

PSCAN2_SOURCE = "http://www.pscan2sim.org"
#: Pinned install: PSCAN2 1.0.33, the upstream latest *Linux* build
#: (``pscan2-1.0.33-py38_0.tar.bz2``, listed 2021-11-10 on the
#: downloads page; sha256 pinned below). There is no newer Linux
#: build -- the Windows builds reach 1.0.36-py312 (2025-03-22) but
#: no Linux build above 1.0.33 exists, so this pin is the Linux
#: latest, not a stale choice. The conda package contains the
#: Python module ``pscan2`` (plus the compiled ``KLUSolver`` and
#: ``ElementModels_c`` cpython-38 extensions) and no console script
#: at all, which is why the inventory probe spec for this target is
#: corrected by this item from ``("pscan2", "pscan")`` to
#: ``("pscan2",)`` -- see ``docs/integrations/pscan2.md`` -- and
#: why the install creates a ``pscan2`` launcher that execs the
#: isolated Python 3.8 interpreter.
PSCAN2_VERSION = "1.0.33"
PSCAN2_TARBALL = "pscan2-1.0.33-py38_0.tar.bz2"
PSCAN2_TARBALL_SHA256 = (
    "09ebd72267fdc6e8d5dd5c892686523a487372e49f8f50ffc00c5661047c49aa"
)
PSCAN2_TARBALL_BYTES = 1496971
PSCAN2_LICENSE = "LGPL-2.1-or-later"
PSCAN2_ENV_VAR = "TEXTLAYOUT_PSCAN2"
PSCAN2_CACHE_DIRNAME = "textlayout-pscan2"
#: Compiled-core hashes from the pinned conda package (the adapter
#: never links PSCAN2 code; these pin what the launcher runs).
KLU_SOLVER_SHA256 = (
    "cba048372a79c0513754cee58bfd97184974f3595c0ebd12b0928aca29de2228"
)
ELEMENT_MODELS_SHA256 = (
    "edea47883bc750af03bfb57a91915f94f0bbe30dec11618bb17da67a095fbfd3"
)
#: SuiteSparse 4.5.3 (the version the upstream install page names)
#: supplies the KLU shared libraries; see docs/integrations/pscan2.md.
SUITESPARSE_VERSION = "4.5.3"
SUITESPARSE_TARBALL_SHA256 = (
    "6199a3a35fbce82b155fd2349cf81d2b7cddaf0dac218c08cb172f9bc143f37a"
)
#: PSCAN2 dimensionless units (manual Appendix A, psglobals.DimUnits).
VU_TO_V = 0.67e-3
IU_TO_A = 0.1e-3
RU_TO_OHM = 6.7
TU_TO_S = 0.49e-12
#: CODATA-2018 exact flux quantum, recorded for reference only.
CODATA_PHI0_WB = 2.067833848e-15
#: PSCAN2's stated flux unit Phi0/2*pi (manual Appendix A).
PSCAN2_PHI0_OVER_2PI_WB = 0.329e-15

#: Fixed smoke case: the single-JJ RSJ probe (``probe``).
COMPONENT_NAME = "probe"
NETLIST_FILE = "probe.cir"
HDL_FILE = "probe.hdl"
DRIVER_FILE = "run_pscan2_probe.py"
TRACE_FILE = "probe_trace.json"
RUN_RECORD_FILE = "pscan2_run.json"
INPUT_FILE = "pscan2_smoke_input.json"
BIAS_CURRENT_IU = 2.0
CRITICAL_CURRENT_IU = 1.0
SHUNT_RESISTANCE_RU = 0.7462686567164178
JUNCTION_CAPACITANCE_CU = 0.0
TMAX_PUT = 1000.0
DT_MAX_PUT = 0.1
WINDOW_START_PUT = 200.0
EXPECTED_SAMPLE_COUNT = 10001
EXPECTED_WINDOW_SAMPLE_COUNT = 8000
#: RSJ truth in PSCAN units: <V> = R*sqrt(I^2 - Ic^2),
#: V in [R*(I - Ic), R*(I + Ic)]; SI via 1 Vu = 0.67 mV.
EXPECTED_MEAN_VOLTAGE_VU = SHUNT_RESISTANCE_RU * math.sqrt(
    BIAS_CURRENT_IU**2 - CRITICAL_CURRENT_IU**2
)
EXPECTED_V_MIN_VU = SHUNT_RESISTANCE_RU * (
    BIAS_CURRENT_IU - CRITICAL_CURRENT_IU
)
EXPECTED_V_MAX_VU = SHUNT_RESISTANCE_RU * (
    BIAS_CURRENT_IU + CRITICAL_CURRENT_IU
)
EXPECTED_MEAN_VOLTAGE_V = EXPECTED_MEAN_VOLTAGE_VU * VU_TO_V
EXPECTED_V_MIN_V = EXPECTED_V_MIN_VU * VU_TO_V
EXPECTED_V_MAX_V = EXPECTED_V_MAX_VU * VU_TO_V
#: Gates: 1% relative on every comparison. Observed errors are
#: ~8.8e-5 (mean voltage vs RSJ) and ~5.0e-6 (pulse-area identity),
#: so the gates sit ~100x above observation while still rejecting
#: a wrong circuit, case, or install.
GATE_MAX_REL_ERROR = 1e-2
GATE_TOLERANCE_PCT = GATE_MAX_REL_ERROR * 100.0

NETLIST_TEXT = """i1 1 0 i1
j1 1 0 rsj(j1, r1, c1)
.END
"""

HDL_TEXT = """PARAMETER
\txi = 1.0, xj = 1.0, xl = 1.0, xr = 1.0;

CIRCUIT probe()
{
\tPARAMETER j1 = 1.0, i1 = 2.0, r1 = 0.7462686567164178, c1 = 0.0;
}
"""

DRIVER_TEXT = '''"""PSCAN2 single-JJ RSJ probe driver.

Runs inside the isolated PSCAN2 environment (Python 3.8 + PSCAN2
1.0.33 + SuiteSparse 4.5.3). Reads ``probe.cir`` / ``probe.hdl``
from the current working directory, drives the transient with
PSCAN2's own ``TimeStep()`` loop, and writes ``probe_trace.json``.

Why not ``pscan2.simulate()``: ``simulate()`` is the SFQ-logic
verification entry point -- after every step it runs
``Circuit.CheckJunctions()``, which reports any Josephson junction
2*pi slip as an "invalid INC" unless an SFQHDL rule is waiting for
it. A rule-free running junction therefore aborts the simulation
at the first slip (observed: ``simulate()`` returns False after 13
samples at t = 12.09 PUT). Driving ``TimeStep()`` directly is the
pattern upstream's own documented ``ivcurve()`` uses (it sets
``DTMax = 1.0`` and loops ``TimeStep()`` with no rule check), so
this driver follows that precedent with a tighter ``DTMax = 0.1``
PUT cap for trace resolution.
"""

import json
import sys
from pathlib import Path

import pscan2
from pscan2 import SimulationParameters as SP
from pscan2 import psglobals

COMPONENT = "probe"
TMAX_PUT = 1000.0
DT_MAX_PUT = 0.1

TRACE_FILE = "probe_trace.json"


def main() -> int:
    pscan2.initialize(["run_pscan2_probe", COMPONENT])
    node = pscan2.find(".1", "n")
    # Same cap style as upstream ivcurve() (DTMax = 1.0), tightened to
    # 0.1 PUT (~0.049 ps): the Josephson period here is ~4.87 PUT, so
    # this gives ~49 steps per period and a clean trapezoid integral.
    SP.DTMax = DT_MAX_PUT
    pscan2.InitSimulation()
    trace = []
    while psglobals.CurrentTime < TMAX_PUT:
        trace.append([psglobals.CurrentTime, node.V(), node.P()])
        pscan2.TimeStep()
    trace.append([psglobals.CurrentTime, node.V(), node.P()])
    payload = {
        "schema": "textlayout.pscan2-probe-trace.v1",
        "pscan2_version": pscan2.PscanVersion(),
        "component": COMPONENT,
        "tmax_put": TMAX_PUT,
        "dt_max_put": DT_MAX_PUT,
        "sample_count": len(trace),
        # [time_put, node_voltage_vu, node_phase_rad]; PSCAN2's
        # dimensionless units (psglobals.DimUnits defaults):
        # 1 Vu = 0.67 mV, 1 Iu = 0.1 mA, 1 Ru = 6.7 ohm,
        # 1 tu = 0.49 ps, flux unit Phi0/2*pi = 0.329e-15 Wb.
        "trace": trace,
    }
    Path(TRACE_FILE).write_text(
        json.dumps(payload, indent=2) + "\\n", encoding="utf-8"
    )
    print(
        "pscan2 probe: {} samples, t={:.6f} PUT".format(
            len(trace), trace[-1][0]
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def rel_err(value: float, exact: float) -> float:
    """Relative error of ``value`` against a nonzero ``exact`` value."""

    return abs(value - exact) / abs(exact)


def _fmt(value: float) -> str:
    """Shortest stable rendering used in failure messages."""

    return f"{value:.6g}"


class PSCAN2Input(BaseModel):
    """Explicit inputs for the fixed single-JJ RSJ smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    pscan2_version: str = Field(default=PSCAN2_VERSION, pattern=r"^1\.0\.33$")
    tarball_sha256: str = Field(
        default=PSCAN2_TARBALL_SHA256, min_length=64, max_length=64
    )
    component_name: str = Field(default=COMPONENT_NAME)
    netlist: str = Field(default=NETLIST_TEXT, min_length=1)
    hdl: str = Field(default=HDL_TEXT, min_length=1)
    driver: str = Field(default=DRIVER_TEXT, min_length=1)
    bias_current_iu: float = Field(default=BIAS_CURRENT_IU, gt=0)
    critical_current_iu: float = Field(default=CRITICAL_CURRENT_IU, gt=0)
    shunt_resistance_ru: float = Field(default=SHUNT_RESISTANCE_RU, gt=0)
    junction_capacitance_cu: float = Field(default=JUNCTION_CAPACITANCE_CU, ge=0)
    tmax_put: float = Field(default=TMAX_PUT, gt=0)
    dt_max_put: float = Field(default=DT_MAX_PUT, gt=0)
    window_start_put: float = Field(default=WINDOW_START_PUT, ge=0)
    expected_sample_count: int = Field(default=EXPECTED_SAMPLE_COUNT, gt=0)
    expected_mean_voltage_vu: float = Field(
        default=EXPECTED_MEAN_VOLTAGE_VU, gt=0
    )
    expected_v_min_vu: float = Field(default=EXPECTED_V_MIN_VU, gt=0)
    expected_v_max_vu: float = Field(default=EXPECTED_V_MAX_VU, gt=0)
    expected_mean_voltage_v: float = Field(
        default=EXPECTED_MEAN_VOLTAGE_V, gt=0
    )
    expected_v_min_v: float = Field(default=EXPECTED_V_MIN_V, gt=0)
    expected_v_max_v: float = Field(default=EXPECTED_V_MAX_V, gt=0)


class PSCAN2RunAssessment(BaseModel):
    """Strict reading of a ``pscan2_run.json`` produced by this adapter."""

    # ``populate_by_name`` lets the constructor take the field name even
    # though input JSON uses the ``schema`` alias (see ``record_schema``).
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    # ``schema`` is taken on BaseModel itself, so the run-record schema string
    # lives under ``record_schema`` and is read from the JSON ``schema`` key.
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.pscan2-probe-run\.v1$"
    )
    pscan2_version: str = Field(pattern=r"^1\.0\.33$")
    pscan2_tarball_sha256: str = Field(min_length=64, max_length=64)
    sample_count: int = Field(ge=0)
    window_start_put: float = Field(ge=0)
    window_sample_count: int = Field(ge=0)
    mean_voltage_vu: float = Field(gt=0)
    expected_mean_voltage_vu: float = Field(gt=0)
    rel_mean_voltage_error: float = Field(ge=0)
    pulse_area_integral_vu_tu: float = Field(gt=0)
    pulse_area_expected_vu_tu: float = Field(gt=0)
    rel_pulse_area_error: float = Field(ge=0)
    v_min_vu: float = Field(gt=0)
    v_max_vu: float = Field(gt=0)
    expected_v_min_vu: float = Field(gt=0)
    expected_v_max_vu: float = Field(gt=0)
    rel_v_min_error: float = Field(ge=0)
    rel_v_max_error: float = Field(ge=0)
    trace_sha256: str = Field(min_length=64, max_length=64)
    trace_bytes: int = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> PSCAN2Input:
    """The one predeclared smoke case, from the module-level truth."""

    return PSCAN2Input()


@dataclass(frozen=True, slots=True)
class PSCAN2Trace:
    """A parsed ``pscan2`` JSON trace (time, node voltage, node phase)."""

    times_put: tuple[float, ...]
    voltages_vu: tuple[float, ...]
    phases_rad: tuple[float, ...]

    @property
    def sample_count(self) -> int:
        return len(self.times_put)


def parse_pscan2_trace(data: bytes) -> PSCAN2Trace:
    """Parse a driver ``probe_trace.json`` (``[t_put, V_vu, P_rad]``).

    Raises ``ValueError`` on a wrong schema or version, a missing
    key, a non-finite value, or non-increasing time. The trace is
    returned unmodified; gating happens in :func:`analyse_trace` /
    :func:`gate_results`.
    """

    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"pscan2 trace is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("pscan2 trace is not a JSON object")
    if payload.get("schema") != "textlayout.pscan2-probe-trace.v1":
        raise ValueError(
            f"pscan2 trace has unexpected schema: {payload.get('schema')!r}"
        )
    if payload.get("pscan2_version") != PSCAN2_VERSION:
        raise ValueError(
            "pscan2 trace has unexpected version: "
            f"{payload.get('pscan2_version')!r}"
        )
    if payload.get("component") != COMPONENT_NAME:
        raise ValueError(
            f"pscan2 trace has unexpected component: {payload.get('component')!r}"
        )
    rows = payload.get("trace")
    if not isinstance(rows, list) or not rows:
        raise ValueError("pscan2 trace has no data rows")
    if payload.get("sample_count") != len(rows):
        raise ValueError("pscan2 trace sample_count does not match its rows")
    times: list[float] = []
    voltages: list[float] = []
    phases: list[float] = []
    for row in rows:
        try:
            t, v, p = (float(x) for x in row)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"pscan2 trace has a non-numeric value: {row!r}") from exc
        if not (math.isfinite(t) and math.isfinite(v) and math.isfinite(p)):
            raise ValueError(f"pscan2 trace has a non-finite value: {row!r}")
        if times and t <= times[-1]:
            raise ValueError(f"pscan2 trace time is not strictly increasing at {t!r}")
        times.append(t)
        voltages.append(v)
        phases.append(p)
    return PSCAN2Trace(
        times_put=tuple(times), voltages_vu=tuple(voltages), phases_rad=tuple(phases)
    )


@dataclass(frozen=True, slots=True)
class PSCAN2Analysis:
    """Window statistics for the settled part of a PSCAN2 trace."""

    sample_count: int
    window_start_put: float
    window_sample_count: int
    window_duration_put: float
    voltage_integral_vu_tu: float
    mean_voltage_vu: float
    mean_voltage_v: float
    delta_phase_rad: float
    pulse_area_expected_vu_tu: float
    v_min_vu: float
    v_max_vu: float
    phase_monotonic: bool


def analyse_trace(
    trace: PSCAN2Trace, *, window_start_put: float = WINDOW_START_PUT
) -> PSCAN2Analysis:
    """Reduce a trace to the settled-window quantities and RSJ checks.

    The window starts at ``window_start_put`` (the first 200 PUT
    are discarded as the switch-on transient, including the 10 PUT
    source ramp) and runs to the end of the trace. The voltage
    integral uses the trapezoid rule summed with
    :func:`math.fsum`; the pulse-area identity compares that
    integral against ``Delta_phi`` in PSCAN units (``dphi/dt = V``
    exactly there).
    """

    idx = [i for i, t in enumerate(trace.times_put) if t >= window_start_put]
    if len(idx) < 2:
        raise ValueError("pscan2 trace has fewer than 2 samples in the settled window")
    w_times = [trace.times_put[i] for i in idx]
    w_volts = [trace.voltages_vu[i] for i in idx]
    w_phases = [trace.phases_rad[i] for i in idx]
    integral = math.fsum(
        (w_volts[i] + w_volts[i + 1]) / 2.0 * (w_times[i + 1] - w_times[i])
        for i in range(len(w_times) - 1)
    )
    duration = w_times[-1] - w_times[0]
    if duration <= 0:
        raise ValueError("pscan2 settled window has non-positive duration")
    delta_phase = w_phases[-1] - w_phases[0]
    mean_vu = integral / duration
    return PSCAN2Analysis(
        sample_count=trace.sample_count,
        window_start_put=window_start_put,
        window_sample_count=len(idx),
        window_duration_put=duration,
        voltage_integral_vu_tu=integral,
        mean_voltage_vu=mean_vu,
        mean_voltage_v=mean_vu * VU_TO_V,
        delta_phase_rad=delta_phase,
        pulse_area_expected_vu_tu=delta_phase,
        v_min_vu=min(w_volts),
        v_max_vu=max(w_volts),
        phase_monotonic=all(
            w_phases[i + 1] >= w_phases[i] for i in range(len(w_phases) - 1)
        ),
    )


def gate_results(analysis: PSCAN2Analysis) -> dict[str, bool]:
    """Judge the settled-window analysis against the 1% gates."""

    return {
        "sample_count_is_10001": analysis.sample_count == EXPECTED_SAMPLE_COUNT,
        "window_sample_count_is_8000": (
            analysis.window_sample_count == EXPECTED_WINDOW_SAMPLE_COUNT
        ),
        "mean_voltage_within_1pct": rel_err(
            analysis.mean_voltage_vu, EXPECTED_MEAN_VOLTAGE_VU
        )
        <= GATE_MAX_REL_ERROR,
        "pulse_area_identity_within_1pct": rel_err(
            analysis.voltage_integral_vu_tu, analysis.pulse_area_expected_vu_tu
        )
        <= GATE_MAX_REL_ERROR,
        "v_min_within_1pct": rel_err(analysis.v_min_vu, EXPECTED_V_MIN_VU)
        <= GATE_MAX_REL_ERROR,
        "v_max_within_1pct": rel_err(analysis.v_max_vu, EXPECTED_V_MAX_VU)
        <= GATE_MAX_REL_ERROR,
        "phase_monotonic": analysis.phase_monotonic,
    }


def assess_pscan2_run(run: dict[str, Any]) -> PSCAN2RunAssessment:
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
        raw = PSCAN2RunAssessment.model_validate(
            {
                "schema": run["schema"],
                "pscan2_version": run["pscan2_version"],
                "pscan2_tarball_sha256": run["pscan2_tarball_sha256"],
                "sample_count": run["sample_count"],
                "window_start_put": run["window_start_put"],
                "window_sample_count": run["window_sample_count"],
                "mean_voltage_vu": results["mean_voltage_vu"],
                "expected_mean_voltage_vu": results["expected_mean_voltage_vu"],
                "rel_mean_voltage_error": results["rel_mean_voltage_error"],
                "pulse_area_integral_vu_tu": results["voltage_integral_vu_tu"],
                "pulse_area_expected_vu_tu": results["pulse_area_expected_vu_tu"],
                "rel_pulse_area_error": results["rel_pulse_area_error"],
                "v_min_vu": results["v_min_vu"],
                "v_max_vu": results["v_max_vu"],
                "expected_v_min_vu": results["expected_v_min_vu"],
                "expected_v_max_vu": results["expected_v_max_vu"],
                "rel_v_min_error": results["rel_v_min_error"],
                "rel_v_max_error": results["rel_v_max_error"],
                "trace_sha256": run["trace_sha256"],
                "trace_bytes": run["trace_bytes"],
                "return_code": results["return_code"],
                "solver_success": results["solver_success"],
                "all_gates_pass": run["all_gates_pass"],
            }
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"pscan2 run record is missing or invalid: {exc}") from exc
    delta_phase = run.get("delta_phase_rad")
    pulse_area_expected = (
        float(delta_phase)
        if isinstance(delta_phase, (int, float))
        else float("nan")
    )
    recomputed_rel = {
        "rel_mean_voltage_error": rel_err(
            raw.mean_voltage_vu, EXPECTED_MEAN_VOLTAGE_VU
        ),
        "rel_pulse_area_error": rel_err(
            raw.pulse_area_integral_vu_tu, pulse_area_expected
        ),
        "rel_v_min_error": rel_err(raw.v_min_vu, EXPECTED_V_MIN_VU),
        "rel_v_max_error": rel_err(raw.v_max_vu, EXPECTED_V_MAX_VU),
    }
    recomputed_gates = {
        "sample_count_is_10001": raw.sample_count == EXPECTED_SAMPLE_COUNT,
        "window_sample_count_is_8000": (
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
        raw.pscan2_version == PSCAN2_VERSION
        and raw.pscan2_tarball_sha256 == PSCAN2_TARBALL_SHA256
        and raw.expected_mean_voltage_vu == EXPECTED_MEAN_VOLTAGE_VU
        and raw.expected_v_min_vu == EXPECTED_V_MIN_VU
        and raw.expected_v_max_vu == EXPECTED_V_MAX_VU
        and raw.pulse_area_expected_vu_tu == pulse_area_expected
        and raw.return_code == 0
        and raw.solver_success is True
    )
    passes = bool(
        raw.all_gates_pass
        and truth_ok
        and entries_agree
        and all(recomputed_gates.values())
    )
    return PSCAN2RunAssessment.model_validate(
        {
            "schema": run["schema"],
            "pscan2_version": raw.pscan2_version,
            "pscan2_tarball_sha256": raw.pscan2_tarball_sha256,
            "sample_count": raw.sample_count,
            "window_start_put": raw.window_start_put,
            "window_sample_count": raw.window_sample_count,
            "mean_voltage_vu": raw.mean_voltage_vu,
            "expected_mean_voltage_vu": raw.expected_mean_voltage_vu,
            "rel_mean_voltage_error": recomputed_rel["rel_mean_voltage_error"],
            "pulse_area_integral_vu_tu": raw.pulse_area_integral_vu_tu,
            "pulse_area_expected_vu_tu": pulse_area_expected,
            "rel_pulse_area_error": recomputed_rel["rel_pulse_area_error"],
            "v_min_vu": raw.v_min_vu,
            "v_max_vu": raw.v_max_vu,
            "expected_v_min_vu": raw.expected_v_min_vu,
            "expected_v_max_vu": raw.expected_v_max_vu,
            "rel_v_min_error": recomputed_rel["rel_v_min_error"],
            "rel_v_max_error": recomputed_rel["rel_v_max_error"],
            "trace_sha256": raw.trace_sha256,
            "trace_bytes": raw.trace_bytes,
            "return_code": raw.return_code,
            "solver_success": raw.solver_success,
            "all_gates_pass": passes,
        }
    )


_VERSION_RE = re.compile(r"(?m)^(\d+\.\d+\.\d+)\s*$")


def _prefix_for(candidate: Path) -> Path | None:
    """Install prefix for a launcher or isolated interpreter path."""

    parts = candidate.parts
    if len(parts) >= 2 and parts[-2] == "bin" and candidate.name == "pscan2":
        return candidate.parent.parent
    if (
        len(parts) >= 3
        and parts[-3] == "env"
        and parts[-2] == "bin"
        and candidate.name == "python"
    ):
        return candidate.parent.parent.parent
    return None


def _ld_library_path_for(candidate: str) -> str | None:
    """SuiteSparse lib dir for a launcher/interpreter, if it exists.

    The launcher sets ``LD_LIBRARY_PATH`` itself; this covers the
    raw-interpreter fallback (``<prefix>/env/bin/python``), where
    the adapter must supply it because :func:`run_subprocess`
    inherits the parent environment.
    """

    prefix = _prefix_for(Path(candidate))
    if prefix is None:
        return None
    lib = prefix / "SuiteSparse" / "lib"
    if not lib.is_dir():
        return None
    existing = os.environ.get("LD_LIBRARY_PATH")
    return str(lib) + (f":{existing}" if existing else "")


def _candidate_from_value(value: str) -> str | None:
    """Resolve an explicit/env-var value to a launcher or interpreter."""

    candidate = Path(value).expanduser()
    if candidate.is_file():
        return str(candidate)
    if candidate.is_dir():
        for sub in ("bin/pscan2", "env/bin/python"):
            inner = candidate / sub
            if inner.is_file():
                return str(inner)
        return None
    resolved = shutil.which(value)
    if resolved:
        return resolved
    return None


def _locate_pscan2_python(explicit: str | None = None) -> str | None:
    """Locate the PSCAN2 launcher (or isolated interpreter).

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_PSCAN2`` (a launcher/interpreter
    path or an install-prefix directory), ``pscan2`` on ``PATH``,
    then the repository ``.tools`` tree and every
    ``$HOME/.cache/textlayout-*`` directory (``*/bin/pscan2`` first,
    then ``*/env/bin/python``). Returns the path string, or ``None``
    when nothing is located. Discovery never installs, downloads,
    or executes a PSCAN2 workload.
    """

    if explicit:
        return _candidate_from_value(explicit)
    env_value = os.environ.get(PSCAN2_ENV_VAR)
    if env_value:
        found = _candidate_from_value(env_value)
        if found is not None:
            return found
    resolved = shutil.which("pscan2")
    if resolved:
        return resolved
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for pattern in (
            "pscan2",
            "*/pscan2",
            "*/bin/pscan2",
            "*/*/pscan2",
            "env/bin/python",
            "*/env/bin/python",
        ):
            for candidate in sorted(root.glob(pattern)):
                try:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return str(candidate)
                except OSError:
                    continue
    return None


def discover_pscan2(explicit: str | None = None) -> str | None:
    """Return the discovered PSCAN2 launcher/interpreter path, or ``None``.

    Discovery never installs, downloads, or executes a PSCAN2 workload.
    """

    try:
        return _locate_pscan2_python(explicit)
    except Exception:
        return None


def pscan2_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered launcher, or None.

    The probe runs the launcher with ``-c "import pscan2;
    print(pscan2.PscanVersion())"``; the module prints its banner
    on import and the ``-c`` snippet prints the bare version
    (``1.0.33``) on its own line, which is what is parsed here.
    """

    executable = discover_pscan2(explicit)
    if executable is None:
        return None
    env = dict(os.environ)
    ld_path = _ld_library_path_for(executable)
    if ld_path is not None:
        env["LD_LIBRARY_PATH"] = ld_path
    try:
        completed = subprocess.run(
            [executable, "-c", "import pscan2; print(pscan2.PscanVersion())"],
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _VERSION_RE.search(completed.stdout or "")
    if match is None:
        return None
    return match.group(1)


def pscan2_available(explicit: str | None = None) -> bool:
    """True only when the pinned PSCAN2 1.0.33 launcher is discoverable."""

    if discover_pscan2(explicit) is None:
        return False
    return pscan2_version(explicit) == PSCAN2_VERSION


class PSCAN2Adapter:
    """Typed adapter for the pinned PSCAN2 1.0.33 install."""

    name = "pscan2"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_pscan2(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return pscan2_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed single-JJ RSJ smoke-case input; no PSCAN2 run here.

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
                solver="pscan2",
                readiness_level=0,
                reason=f"pscan2 probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="pscan2",
                readiness_level=0,
                reason=f"pscan2 probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / INPUT_FILE
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        netlist_path = out / NETLIST_FILE
        netlist_path.write_text(inputs.netlist, encoding="utf-8")
        hdl_path = out / HDL_FILE
        hdl_path.write_text(inputs.hdl, encoding="utf-8")
        driver_path = out / DRIVER_FILE
        driver_path.write_text(inputs.driver, encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="pscan2",
            readiness_level=2,
            reason="pscan2 single-JJ RSJ probe input prepared; no PSCAN2 run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "netlist": str(netlist_path),
                "hdl": str(hdl_path),
                "driver": str(driver_path),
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
        """Run the pinned PSCAN2 driver on the prepared inputs and parse the trace."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="pscan2",
                readiness_level=prepared.readiness_level,
                reason="Prepared pscan2 run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = PSCAN2Input.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="pscan2",
                readiness_level=prepared.readiness_level,
                reason=f"pscan2 probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        exe = executable or self.discover()
        if exe is None or not pscan2_available(exe):
            return SimulationResult(
                status="skipped",
                solver="pscan2",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned pscan2 1.0.33 is not installed; "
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
            artifacts["netlist"] = str(netlist_path)
        hdl_path = Path(artifacts.get("hdl", out / HDL_FILE))
        if not hdl_path.is_file():
            hdl_path = out / HDL_FILE
            hdl_path.write_text(inputs.hdl, encoding="utf-8")
            artifacts["hdl"] = str(hdl_path)
        driver_path = Path(artifacts.get("driver", out / DRIVER_FILE))
        if not driver_path.is_file():
            driver_path = out / DRIVER_FILE
            driver_path.write_text(inputs.driver, encoding="utf-8")
            artifacts["driver"] = str(driver_path)
        trace_path = out / TRACE_FILE
        started = time.perf_counter()
        # run_subprocess inherits the parent environment, so the
        # SuiteSparse lib dir (needed only for the raw-interpreter
        # fallback; the launcher sets it itself) is applied to
        # os.environ for the duration of the call and restored after.
        old_ld_path = os.environ.get("LD_LIBRARY_PATH")
        ld_path = _ld_library_path_for(exe)
        try:
            if ld_path is not None:
                os.environ["LD_LIBRARY_PATH"] = ld_path
            execution = run_subprocess(
                [exe, str(driver_path)],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="pscan2",
            )
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="pscan2",
                readiness_level=prepared.readiness_level,
                reason="pscan2 timed out; partial output retained in pscan2 logs.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=(exe, str(driver_path)),
            )
        finally:
            if old_ld_path is None:
                os.environ.pop("LD_LIBRARY_PATH", None)
            else:
                os.environ["LD_LIBRARY_PATH"] = old_ld_path
        runtime = time.perf_counter() - started
        artifacts["stdout"] = str(execution.stdout_path)
        artifacts["stderr"] = str(execution.stderr_path)
        if execution.returncode != 0:
            return SimulationResult(
                status="failed",
                solver="pscan2",
                readiness_level=prepared.readiness_level,
                reason=(
                    f"pscan2 exited with return code {execution.returncode}; "
                    "see pscan2.stdout.txt / pscan2.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=PSCAN2_VERSION,
            )
        try:
            require_artifact(trace_path, "pscan2 trace output")
            trace_bytes = trace_path.read_bytes()
            trace = parse_pscan2_trace(trace_bytes)
            analysis = analyse_trace(trace, window_start_put=inputs.window_start_put)
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="pscan2",
                readiness_level=prepared.readiness_level,
                reason=f"pscan2 output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=PSCAN2_VERSION,
            )
        gates = gate_results(analysis)
        all_pass = all(gates.values())
        rel_mean = rel_err(analysis.mean_voltage_vu, EXPECTED_MEAN_VOLTAGE_VU)
        rel_pulse = rel_err(
            analysis.voltage_integral_vu_tu, analysis.pulse_area_expected_vu_tu
        )
        rel_v_min = rel_err(analysis.v_min_vu, EXPECTED_V_MIN_VU)
        rel_v_max = rel_err(analysis.v_max_vu, EXPECTED_V_MAX_VU)
        record = {
            "schema": "textlayout.pscan2-probe-run.v1",
            "engine": (
                "pscan2 1.0.33 (Linux conda package pscan2-1.0.33-py38_0.tar.bz2) "
                "probe: single overdamped Josephson junction (RSJ, Ic 1.0 Iu = "
                "100 uA, Rn = 0.7462686567164178 Ru = 5 ohm, C = 0), DC-biased "
                "at 2.0 Iu = 200 uA, transient to 1000 PUT with DTMax 0.1 PUT; "
                "node voltage V(1) and phase P(1) recorded per step; settled "
                "200-1000 PUT window compared against the RSJ truth <V> = "
                "R*sqrt(I^2 - Ic^2) and the flux-quantum pulse-area identity "
                "in PSCAN units (integral V dt = Delta_phi)"
            ),
            "producer": "textlayout.solvers.pscan2_adapter.PSCAN2Adapter.execute",
            "pscan2_version": PSCAN2_VERSION,
            "pscan2_tarball": PSCAN2_TARBALL,
            "pscan2_tarball_sha256": PSCAN2_TARBALL_SHA256,
            "pscan2_license": PSCAN2_LICENSE,
            "klu_solver_sha256": KLU_SOLVER_SHA256,
            "element_models_sha256": ELEMENT_MODELS_SHA256,
            "pscan2_launcher": exe,
            "component_name": COMPONENT_NAME,
            "netlist_file": NETLIST_FILE,
            "hdl_file": HDL_FILE,
            "driver_file": DRIVER_FILE,
            "trace_file": TRACE_FILE,
            "netlist_sha256": hashlib.sha256(
                netlist_path.read_bytes()
            ).hexdigest(),
            "hdl_sha256": hashlib.sha256(hdl_path.read_bytes()).hexdigest(),
            "driver_sha256": hashlib.sha256(
                driver_path.read_bytes()
            ).hexdigest(),
            "trace_sha256": hashlib.sha256(trace_bytes).hexdigest(),
            "trace_bytes": len(trace_bytes),
            "sample_count": analysis.sample_count,
            "window_start_put": analysis.window_start_put,
            "window_sample_count": analysis.window_sample_count,
            "window_duration_put": analysis.window_duration_put,
            "delta_phase_rad": analysis.delta_phase_rad,
            "results": {
                "mean_voltage_vu": analysis.mean_voltage_vu,
                "expected_mean_voltage_vu": EXPECTED_MEAN_VOLTAGE_VU,
                "rel_mean_voltage_error": rel_mean,
                "mean_voltage_v": analysis.mean_voltage_v,
                "expected_mean_voltage_v": EXPECTED_MEAN_VOLTAGE_V,
                "rel_mean_voltage_error_si": rel_err(
                    analysis.mean_voltage_v, EXPECTED_MEAN_VOLTAGE_V
                ),
                "voltage_integral_vu_tu": analysis.voltage_integral_vu_tu,
                "pulse_area_expected_vu_tu": analysis.pulse_area_expected_vu_tu,
                "rel_pulse_area_error": rel_pulse,
                "v_min_vu": analysis.v_min_vu,
                "expected_v_min_vu": EXPECTED_V_MIN_VU,
                "rel_v_min_error": rel_v_min,
                "v_max_vu": analysis.v_max_vu,
                "expected_v_max_vu": EXPECTED_V_MAX_VU,
                "rel_v_max_error": rel_v_max,
                "v_min_v": analysis.v_min_vu * VU_TO_V,
                "expected_v_min_v": EXPECTED_V_MIN_V,
                "v_max_v": analysis.v_max_vu * VU_TO_V,
                "expected_v_max_v": EXPECTED_V_MAX_V,
                "return_code": execution.returncode,
                "solver_success": execution.returncode == 0,
                "runtime_seconds": runtime,
            },
            "gates": {
                "max_rel_error": GATE_MAX_REL_ERROR,
                "note": (
                    "observed errors on the pinned 1.0.33 on Linux are "
                    "~8.8e-05 (mean voltage vs RSJ) and ~5.0e-06 (pulse-area "
                    "identity); the 1% gates sit ~100x above observation "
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
                HDL_FILE: hashlib.sha256(hdl_path.read_bytes()).hexdigest(),
                DRIVER_FILE: hashlib.sha256(
                    driver_path.read_bytes()
                ).hexdigest(),
            },
            "output_file_hashes": {
                TRACE_FILE: hashlib.sha256(trace_bytes).hexdigest(),
            },
        }
        record_path = out / RUN_RECORD_FILE
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        artifacts["run_record"] = str(record_path)
        artifacts["output_trace"] = str(trace_path)
        quantities: dict[str, Any] = {
            "sample_count": analysis.sample_count,
            "window_sample_count": analysis.window_sample_count,
            "mean_voltage_vu": analysis.mean_voltage_vu,
            "mean_voltage_v": analysis.mean_voltage_v,
            "expected_mean_voltage_vu": EXPECTED_MEAN_VOLTAGE_VU,
            "expected_mean_voltage_v": EXPECTED_MEAN_VOLTAGE_V,
            "rel_mean_voltage_error": rel_mean,
            "voltage_integral_vu_tu": analysis.voltage_integral_vu_tu,
            "pulse_area_expected_vu_tu": analysis.pulse_area_expected_vu_tu,
            "rel_pulse_area_error": rel_pulse,
            "v_min_vu": analysis.v_min_vu,
            "v_max_vu": analysis.v_max_vu,
            "expected_v_min_vu": EXPECTED_V_MIN_VU,
            "expected_v_max_vu": EXPECTED_V_MAX_VU,
            "rel_v_min_error": rel_v_min,
            "rel_v_max_error": rel_v_max,
            "delta_phase_rad": analysis.delta_phase_rad,
            "trace_sha256": hashlib.sha256(trace_bytes).hexdigest(),
            "trace_bytes": len(trace_bytes),
            "all_gates_pass": all_pass,
        }
        return SimulationResult(
            status="executed",
            solver="pscan2",
            readiness_level=4 if all_pass else 3,
            reason=(
                "pscan2 1.0.33 single-JJ RSJ probe executed; the settled-window "
                "mean voltage and the flux-quantum pulse-area identity agree "
                "with the predeclared RSJ truth within the gates."
                if all_pass
                else "pscan2 1.0.33 single-JJ RSJ probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                analysis.mean_voltage_v,
                EXPECTED_MEAN_VOLTAGE_V,
                GATE_TOLERANCE_PCT,
                "mean junction voltage (200-1000 PUT window) vs RSJ <V> = R*sqrt(I^2 - Ic^2)",
            ),
            warnings=(
                "Fixed single-JJ RSJ probe only; not an SFQ logic cell, JTL, "
                "SQUID, noise, sweep, margins, optimisation, GUI, or full-toolkit claim.",
            ),
            command=execution.command,
            return_code=execution.returncode,
            runtime_seconds=runtime,
            solver_version=f"pscan2 {PSCAN2_VERSION}",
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

    def parse(self, output: Path) -> PSCAN2RunAssessment:
        """Read a ``pscan2_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"pscan2 run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("pscan2 run record is not a JSON object")
        return assess_pscan2_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "pscan2"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the pinned ``pscan2`` 1.0.33
        single-JJ RSJ transient probe (one overdamped Josephson
        junction, DC-biased above Ic, 1000 PUT) produces a voltage
        trace whose settled-window mean and flux-quantum pulse-area
        identity agree with the predeclared first-principles RSJ
        truth within the stated 1% gates. No SFQ logic cell, JTL,
        SQUID, noise, sweep, margins, optimisation, GUI, or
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
            "schema": "textlayout.pscan2-adapter-evidence.v1",
            "solver": "pscan2",
            "required_pscan2_version": PSCAN2_VERSION,
            "pscan2_version": PSCAN2_VERSION,
            "pscan2_tarball_sha256": PSCAN2_TARBALL_SHA256,
            "source_pin": PSCAN2_TARBALL_SHA256,
            "quantity": (
                "settled-window mean junction voltage vs the predeclared RSJ "
                "<V> = R*sqrt(I^2 - Ic^2), with the flux-quantum pulse-area "
                "identity and the sampled voltage extrema"
            ),
            "gates": {
                "max_rel_error": GATE_MAX_REL_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.pscan2_adapter.PSCAN2Adapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "BIAS_CURRENT_IU",
    "CODATA_PHI0_WB",
    "COMPONENT_NAME",
    "CRITICAL_CURRENT_IU",
    "DRIVER_FILE",
    "DRIVER_TEXT",
    "DT_MAX_PUT",
    "ELEMENT_MODELS_SHA256",
    "EXPECTED_MEAN_VOLTAGE_V",
    "EXPECTED_MEAN_VOLTAGE_VU",
    "EXPECTED_SAMPLE_COUNT",
    "EXPECTED_V_MAX_V",
    "EXPECTED_V_MAX_VU",
    "EXPECTED_V_MIN_V",
    "EXPECTED_V_MIN_VU",
    "EXPECTED_WINDOW_SAMPLE_COUNT",
    "GATE_MAX_REL_ERROR",
    "GATE_TOLERANCE_PCT",
    "HDL_FILE",
    "HDL_TEXT",
    "INPUT_FILE",
    "KLU_SOLVER_SHA256",
    "NETLIST_FILE",
    "NETLIST_TEXT",
    "PSCAN2_CACHE_DIRNAME",
    "PSCAN2_ENV_VAR",
    "PSCAN2_LICENSE",
    "PSCAN2_SOURCE",
    "PSCAN2_TARBALL",
    "PSCAN2_TARBALL_SHA256",
    "PSCAN2_VERSION",
    "RUN_RECORD_FILE",
    "SHUNT_RESISTANCE_RU",
    "SUITESPARSE_TARBALL_SHA256",
    "SUITESPARSE_VERSION",
    "TMAX_PUT",
    "TRACE_FILE",
    "VU_TO_V",
    "WINDOW_START_PUT",
    "PSCAN2Adapter",
    "PSCAN2Analysis",
    "PSCAN2Input",
    "PSCAN2RunAssessment",
    "PSCAN2Trace",
    "analyse_trace",
    "assess_pscan2_run",
    "default_input",
    "discover_pscan2",
    "gate_results",
    "parse_pscan2_trace",
    "pscan2_available",
    "pscan2_version",
    "rel_err",
]
