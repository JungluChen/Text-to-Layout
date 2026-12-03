"""Typed JoSIM adapter: single-JJ RSJ transient probe.

JoSIM (``github.com/JoeyDelp/JoSIM``) is the open-source transient
circuit simulator for superconducting electronics, including
Josephson junctions. It reads a SPICE-style netlist (``.cir``),
solves the resulting sparse system, and writes voltage / phase /
current traces as CSV, DAT, or raw SPICE output. This adapter drives
the pinned prebuilt ``josim-cli`` 3.1.0 binary; it never links JoSIM
code and never vendors it -- the adapter only writes a netlist,
invokes the user-installed external binary as a subprocess, and
parses the CSV it writes back.

The bounded scope is the one deterministic transient run that can be
executed on this machine and checked against predeclared truth with
an independent re-read: a single overdamped Josephson junction
(RCSJ, ``RTYPE=0``), DC-biased above its critical current, simulated
for 500 ps. The predeclared truth is first-principles RSJ theory,
not a fitted number:

* The junction (``Ic = 100 uA``) is biased with a DC current source
  of ``I = 200 uA`` through a shunt that is ohmic at every voltage
  (``R0 = RN = 5 ohm``) with no capacitance (``CAP = 0``, so the
  Stewart-McCumber parameter is exactly zero and the junction is
  overdamped). The RSJ equation is then ``I = Ic*sin(phi) +
  V/R`` with ``V = (Phi0/2*pi)*dphi/dt``, whose time-averaged
  voltage over whole periods is exactly ``<V> = R*sqrt(I^2 -
  Ic^2) = 866.0254037844386 uV``.
* The junction voltage therefore swings exactly between
  ``R*(I - Ic) = 500 uV`` and ``R*(I + Ic) = 1500 uV``.
* Every ``2*pi`` phase slip carries exactly one flux quantum:
  integrating the voltage trace over any window gives
  ``(Phi0/2*pi)*Delta_phi`` with JoSIM's own ``PHI_ZERO =
  2.067833831170082e-15 Wb`` (CODATA-2018 exact ``2.067833848e-15``
  differs by 8e-9 relative, far below every gate here).

Observed on the pinned 3.1.0 on Linux (two byte-identical runs):
10,000 samples on the uniform 0.05 ps grid; over the settled
100-500 ps window (8,000 samples) the mean voltage is
866.0521 uV (3.1e-5 relative to the RSJ value), the pulse-area
identity holds to 3.9e-6 relative, and the sampled voltage extrema
are exactly 500 uV / 1500 uV. The 1% gates sit ~300x above the
observed errors while still rejecting a wrong circuit, case, or
install. No SFQ logic cell, no JTL, no SQUID, no noise, no
sweep, no phase analysis beyond the printed junction phase, and no
full-toolkit claim is covered.
"""

from __future__ import annotations

import csv
import hashlib
import io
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

JOSIM_SOURCE = "https://github.com/JoeyDelp/JoSIM"
#: Pinned release: JoSIM 3.1.0, the upstream latest at review time
#: (GitHub release v3.1.0, tag ``v3.1.0``). The release ships
#: prebuilt archives per OS/CPU; the pinned install is the Linux
#: x86-64 archive ``JoSIM-v3.1.0-linux-x64-rhel6.tar.gz`` (glibc
#: 2.12 minimum), whose ``bin/`` holds the single executable
#: ``josim-cli``. There is no executable named ``josim`` in any
#: shipped archive (checked in the v2.7 and v3.1.0 Linux tarballs),
#: which is why the inventory probe spec for this target is
#: corrected by this item from ``("josim-cli", "josim")`` to
#: ``("josim-cli",)`` -- see ``docs/integrations/josim.md``.
JOSIM_VERSION = "3.1.0"
JOSIM_TAG = "v3.1.0"
JOSIM_PIN = "098537c1e59f4e6ac68a207ba716155ce6cf8c34"
JOSIM_TARBALL = "JoSIM-v3.1.0-linux-x64-rhel6.tar.gz"
JOSIM_TARBALL_SHA256 = (
    "ddb1eec2d577defd20c552dbdac2bd194b4d427fc340e69c8e071b5ebbb3a17a"
)
JOSIM_LICENSE = "MIT"
JOSIM_ENV_VAR = "TEXTLAYOUT_JOSIM"
JOSIM_CACHE_DIRNAME = "textlayout-josim"
#: JoSIM's own flux-quantum constant (``PHI_ZERO`` in
#: ``include/JoSIM/Constants.hpp`` at the pinned tag). The
#: CODATA-2018 exact value ``2.067833848e-15`` differs by 8e-9
#: relative, far below every gate in this module.
JOSIM_PHI0_WB = 2.067833831170082e-15
#: CODATA-2018 exact flux quantum, recorded for reference only.
CODATA_PHI0_WB = 2.067833848e-15

#: Fixed smoke case: the single-JJ RSJ probe (``JoSIMProbe``).
COMPONENT_NAME = "JoSIMProbe"
NETLIST_FILE = "JoSIMProbe.cir"
OUTPUT_CSV_FILE = "JoSIMProbe.csv"
RUN_RECORD_FILE = "josim_run.json"
INPUT_FILE = "josim_smoke_input.json"
BIAS_CURRENT_UA = 200.0
CRITICAL_CURRENT_UA = 100.0
SHUNT_RESISTANCE_OHM = 5.0
JUNCTION_CAPACITANCE_PF = 0.0
JUNCTION_RTYPE = 0
GAP_VOLTAGE_MV = 2.8
TRAN_STEP_PS = 0.05
TRAN_STOP_PS = 500.0
WINDOW_START_PS = 100.0
EXPECTED_SAMPLE_COUNT = 10000
EXPECTED_WINDOW_SAMPLE_COUNT = 8000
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
#: ~3e-5 (mean voltage vs RSJ) and ~4e-6 (pulse-area identity),
#: so the gates sit ~300x above observation while still rejecting
#: a wrong circuit, case, or install.
GATE_MAX_REL_ERROR = 1e-2
GATE_TOLERANCE_PCT = GATE_MAX_REL_ERROR * 100.0

NETLIST_TEXT = """* JoSIMProbe: single overdamped Josephson junction, DC-biased above Ic
* Ic = 100 uA, I = 200 uA, R0 = RN = 5 ohm, C = 0, RTYPE = 0, VG = 2.8 mV
* Predeclared RSJ truth: <V> = R*sqrt(I^2 - Ic^2) = 866.0254037844386 uV
* V in [R*(I - Ic), R*(I + Ic)] = [500 uV, 1500 uV]; each 2*pi phase slip
* carries exactly one flux quantum Phi0 = 2.067833831170082e-15 Wb (JoSIM PHI_ZERO).
IBIAS 0 1 DC 200u
B1 1 0 jjmod
.model jjmod jj(rtype=0, icrit=100u, rn=5, r0=5, cap=0, vg=2.8m)
.tran 0.05p 500p 0 0.05p DST
.print V(1) P(B1)
.end
"""


def rel_err(value: float, exact: float) -> float:
    """Relative error of ``value`` against a nonzero ``exact`` value."""

    return abs(value - exact) / abs(exact)


def _fmt(value: float) -> str:
    """Shortest stable rendering used in failure messages."""

    return f"{value:.6g}"


class JoSIMInput(BaseModel):
    """Explicit inputs for the fixed single-JJ RSJ smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    josim_version: str = Field(default=JOSIM_VERSION, pattern=r"^3\.1\.0$")
    josim_pin: str = Field(default=JOSIM_PIN, min_length=40, max_length=40)
    tarball_sha256: str = Field(
        default=JOSIM_TARBALL_SHA256, min_length=64, max_length=64
    )
    component_name: str = Field(default=COMPONENT_NAME)
    netlist: str = Field(default=NETLIST_TEXT, min_length=1)
    bias_current_ua: float = Field(default=BIAS_CURRENT_UA, gt=0)
    critical_current_ua: float = Field(default=CRITICAL_CURRENT_UA, gt=0)
    shunt_resistance_ohm: float = Field(default=SHUNT_RESISTANCE_OHM, gt=0)
    junction_capacitance_pf: float = Field(default=JUNCTION_CAPACITANCE_PF, ge=0)
    junction_rtype: int = Field(default=JUNCTION_RTYPE)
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


class JoSIMRunAssessment(BaseModel):
    """Strict reading of a ``josim_run.json`` produced by this adapter."""

    # ``populate_by_name`` lets the constructor take the field name even
    # though input JSON uses the ``schema`` alias (see ``record_schema``).
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    # ``schema`` is taken on BaseModel itself, so the run-record schema string
    # lives under ``record_schema`` and is read from the JSON ``schema`` key.
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.josim-probe-run\.v1$"
    )
    josim_version: str = Field(pattern=r"^3\.1\.0$")
    josim_pin: str = Field(min_length=40, max_length=40)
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
    csv_sha256: str = Field(min_length=64, max_length=64)
    csv_bytes: int = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> JoSIMInput:
    """The one predeclared smoke case, from the module-level truth."""

    return JoSIMInput()


@dataclass(frozen=True, slots=True)
class JoSIMTrace:
    """A parsed ``josim-cli`` CSV trace (time, node voltage, JJ phase)."""

    times_s: tuple[float, ...]
    voltages_v: tuple[float, ...]
    phases_rad: tuple[float, ...]

    @property
    def sample_count(self) -> int:
        return len(self.times_s)


def parse_josim_csv(data: bytes) -> JoSIMTrace:
    """Parse a ``josim-cli`` CSV (``time, V(1), P(B1)``) with stdlib only.

    Raises ``ValueError`` on a missing column, a non-finite value, or
    non-increasing time. The trace is returned unmodified; gating
    happens in :func:`analyse_trace` / :func:`gate_results`.
    """

    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"josim CSV is not UTF-8 text: {exc}") from exc
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise ValueError("josim CSV has no header row")
    missing = {"time", "V(1)", "P(B1)"} - set(reader.fieldnames)
    if missing:
        raise ValueError(f"josim CSV is missing columns: {sorted(missing)}")
    times: list[float] = []
    voltages: list[float] = []
    phases: list[float] = []
    for row in reader:
        try:
            t = float(row["time"])
            v = float(row["V(1)"])
            p = float(row["P(B1)"])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"josim CSV has a non-numeric value: {row!r}") from exc
        if not (math.isfinite(t) and math.isfinite(v) and math.isfinite(p)):
            raise ValueError(f"josim CSV has a non-finite value: {row!r}")
        if times and t <= times[-1]:
            raise ValueError(f"josim CSV time is not strictly increasing at {t!r}")
        times.append(t)
        voltages.append(v)
        phases.append(p)
    if not times:
        raise ValueError("josim CSV has no data rows")
    return JoSIMTrace(
        times_s=tuple(times), voltages_v=tuple(voltages), phases_rad=tuple(phases)
    )


@dataclass(frozen=True, slots=True)
class JoSIMAnalysis:
    """Window statistics for the settled part of a JoSIM trace."""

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


def analyse_trace(trace: JoSIMTrace, *, window_start_ps: float = WINDOW_START_PS) -> JoSIMAnalysis:
    """Reduce a trace to the settled-window quantities and RSJ checks.

    The window starts at ``window_start_ps`` (the first 100 ps are
    discarded as the switch-on transient) and runs to the end of the
    trace. The voltage integral uses the trapezoid rule summed with
    :func:`math.fsum`; the pulse-area identity compares that integral
    against ``(Phi0/2*pi)*Delta_phi`` from JoSIM's own printed phase.
    """

    window_start_s = window_start_ps * 1e-12
    idx = [i for i, t in enumerate(trace.times_s) if t >= window_start_s]
    if len(idx) < 2:
        raise ValueError("josim trace has fewer than 2 samples in the settled window")
    w_times = [trace.times_s[i] for i in idx]
    w_volts = [trace.voltages_v[i] for i in idx]
    w_phases = [trace.phases_rad[i] for i in idx]
    integral = math.fsum(
        (w_volts[i] + w_volts[i + 1]) / 2.0 * (w_times[i + 1] - w_times[i])
        for i in range(len(w_times) - 1)
    )
    duration = w_times[-1] - w_times[0]
    if duration <= 0:
        raise ValueError("josim settled window has non-positive duration")
    delta_phase = w_phases[-1] - w_phases[0]
    return JoSIMAnalysis(
        sample_count=trace.sample_count,
        window_start_ps=window_start_ps,
        window_sample_count=len(idx),
        window_duration_s=duration,
        voltage_integral_vs=integral,
        mean_voltage_v=integral / duration,
        delta_phase_rad=delta_phase,
        pulse_area_expected_vs=JOSIM_PHI0_WB / (2.0 * math.pi) * delta_phase,
        v_min_v=min(w_volts),
        v_max_v=max(w_volts),
        phase_monotonic=all(
            w_phases[i + 1] >= w_phases[i] for i in range(len(w_phases) - 1)
        ),
    )


def gate_results(analysis: JoSIMAnalysis) -> dict[str, bool]:
    """Judge the settled-window analysis against the 1% gates."""

    return {
        "sample_count_is_10000": analysis.sample_count == EXPECTED_SAMPLE_COUNT,
        "window_sample_count_is_8000": (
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


def assess_josim_run(run: dict[str, Any]) -> JoSIMRunAssessment:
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
        raw = JoSIMRunAssessment.model_validate(
            {
                "schema": run["schema"],
                "josim_version": run["josim_version"],
                "josim_pin": run["josim_pin"],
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
                "csv_sha256": run["csv_sha256"],
                "csv_bytes": run["csv_bytes"],
                "return_code": results["return_code"],
                "solver_success": results["solver_success"],
                "all_gates_pass": run["all_gates_pass"],
            }
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"josim run record is missing or invalid: {exc}") from exc
    delta_phase = run.get("delta_phase_rad")
    pulse_area_expected = (
        JOSIM_PHI0_WB / (2.0 * math.pi) * float(delta_phase)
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
        "sample_count_is_10000": raw.sample_count == EXPECTED_SAMPLE_COUNT,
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
        raw.josim_version == JOSIM_VERSION
        and raw.josim_pin == JOSIM_PIN
        and raw.expected_mean_voltage_v == EXPECTED_MEAN_VOLTAGE_V
        and raw.expected_v_min_v == EXPECTED_V_MIN_V
        and raw.expected_v_max_v == EXPECTED_V_MAX_V
        and raw.pulse_area_expected_vs == pulse_area_expected
        and raw.return_code == 0
        and raw.solver_success is True
    )
    passes = bool(
        raw.all_gates_pass
        and truth_ok
        and entries_agree
        and all(recomputed_gates.values())
    )
    return JoSIMRunAssessment.model_validate(
        {
            "schema": run["schema"],
            "josim_version": raw.josim_version,
            "josim_pin": raw.josim_pin,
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
            "csv_sha256": raw.csv_sha256,
            "csv_bytes": raw.csv_bytes,
            "return_code": raw.return_code,
            "solver_success": raw.solver_success,
            "all_gates_pass": passes,
        }
    )



_VERSION_RE = re.compile(rb"v(\d+\.\d+\.\d+)\.([0-9a-f]+)")


def _locate_josim_cli(explicit: str | None = None) -> str | None:
    """Locate the ``josim-cli`` executable without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_JOSIM`` (a path or a ``PATH`` name),
    ``josim-cli`` on ``PATH``, then the repository ``.tools`` tree and
    every ``$HOME/.cache/textlayout-*`` directory. Returns the path
    string, or ``None`` when nothing is located.
    """

    if explicit:
        candidate = Path(explicit).expanduser()
        if candidate.is_file():
            return str(candidate)
        resolved = shutil.which(explicit)
        if resolved:
            return resolved
        return None
    env_value = os.environ.get(JOSIM_ENV_VAR)
    if env_value:
        candidate = Path(env_value).expanduser()
        if candidate.is_file():
            return str(candidate)
        resolved = shutil.which(env_value)
        if resolved:
            return resolved
        return None
    resolved = shutil.which("josim-cli")
    if resolved:
        return resolved
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for pattern in ("josim-cli", "*/josim-cli", "*/bin/josim-cli", "*/*/josim-cli"):
            for candidate in sorted(root.glob(pattern)):
                try:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return str(candidate)
                except OSError:
                    continue
    return None


def discover_josim(explicit: str | None = None) -> str | None:
    """Return the discovered ``josim-cli`` path, or ``None``.

    Discovery never installs, downloads, or executes a JoSIM workload.
    """

    try:
        return _locate_josim_cli(explicit)
    except Exception:
        return None


def josim_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered binary (``-v``), or None.

    The banner reads ``v3.1.0.098537c compiled on ...``; the version is
    the ``3.1.0`` part and the short commit must be the pinned tag
    commit's prefix, checked by :func:`josim_available`.
    """

    executable = discover_josim(explicit)
    if executable is None:
        return None
    try:
        completed = subprocess.run(
            [executable, "-v"],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _VERSION_RE.search(completed.stdout or b"")
    if match is None:
        return None
    return match.group(1).decode("ascii")


def josim_commit(explicit: str | None = None) -> str | None:
    """Short commit reported by the discovered binary (``-v``), or None."""

    executable = discover_josim(explicit)
    if executable is None:
        return None
    try:
        completed = subprocess.run(
            [executable, "-v"],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _VERSION_RE.search(completed.stdout or b"")
    if match is None:
        return None
    return match.group(2).decode("ascii")


def josim_available(explicit: str | None = None) -> bool:
    """True only when the pinned JoSIM 3.1.0 binary is discoverable."""

    if discover_josim(explicit) is None:
        return False
    return (
        josim_version(explicit) == JOSIM_VERSION
        and josim_commit(explicit) == JOSIM_PIN[:7]
    )


class JoSIMAdapter:
    """Typed adapter for the pinned ``josim-cli`` 3.1.0 binary."""

    name = "josim"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_josim(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return josim_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed single-JJ RSJ smoke-case input; no JoSIM run here.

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
                solver="josim",
                readiness_level=0,
                reason=f"josim probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="josim",
                readiness_level=0,
                reason=f"josim probe preparation failed: {exc}",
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
            solver="josim",
            readiness_level=2,
            reason="josim single-JJ RSJ probe input prepared; no JoSIM run.",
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
        """Run the pinned ``josim-cli`` on the prepared netlist and parse the CSV."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="josim",
                readiness_level=prepared.readiness_level,
                reason="Prepared josim run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = JoSIMInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="josim",
                readiness_level=prepared.readiness_level,
                reason=f"josim probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        exe = executable or self.discover()
        if exe is None or not josim_available(exe):
            return SimulationResult(
                status="skipped",
                solver="josim",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned josim-cli 3.1.0 is not installed; "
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
        csv_path = out / OUTPUT_CSV_FILE
        started = time.perf_counter()
        try:
            execution = run_subprocess(
                [exe, "-m", "1", "-a", "1", "-o", str(csv_path), str(netlist_path)],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="josim",
            )
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="josim",
                readiness_level=prepared.readiness_level,
                reason="josim-cli timed out; partial output retained in josim logs.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=(
                    exe,
                    "-m",
                    "1",
                    "-a",
                    "1",
                    "-o",
                    str(csv_path),
                    str(netlist_path),
                ),
            )
        runtime = time.perf_counter() - started
        artifacts["stdout"] = str(execution.stdout_path)
        artifacts["stderr"] = str(execution.stderr_path)
        if execution.returncode != 0:
            return SimulationResult(
                status="failed",
                solver="josim",
                readiness_level=prepared.readiness_level,
                reason=(
                    f"josim-cli exited with return code {execution.returncode}; "
                    "see josim.stdout.txt / josim.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=JOSIM_VERSION,
            )
        try:
            require_artifact(csv_path, "josim CSV output")
            csv_bytes = csv_path.read_bytes()
            trace = parse_josim_csv(csv_bytes)
            analysis = analyse_trace(trace, window_start_ps=inputs.window_start_ps)
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="josim",
                readiness_level=prepared.readiness_level,
                reason=f"josim output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=JOSIM_VERSION,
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
            "schema": "textlayout.josim-probe-run.v1",
            "engine": (
                f"josim-cli {JOSIM_VERSION} (tag {JOSIM_TAG}) JoSIMProbe: "
                "single overdamped Josephson junction (RTYPE=0, Ic 100 uA, "
                "R0 = RN = 5 ohm, C = 0), DC-biased at 200 uA, .tran 0.05p "
                "500p DST; V(1) and P(B1) printed; settled 100-500 ps window "
                "compared against the RSJ truth <V> = R*sqrt(I^2 - Ic^2) and "
                "the flux-quantum pulse-area identity"
            ),
            "producer": "textlayout.solvers.josim_adapter.JoSIMAdapter.execute",
            "josim_version": JOSIM_VERSION,
            "josim_tag": JOSIM_TAG,
            "josim_pin": JOSIM_PIN,
            "josim_tarball": JOSIM_TARBALL,
            "josim_tarball_sha256": JOSIM_TARBALL_SHA256,
            "josim_binary_sha256": binary_sha256,
            "josim_binary": exe,
            "component_name": COMPONENT_NAME,
            "netlist_file": NETLIST_FILE,
            "output_csv_file": OUTPUT_CSV_FILE,
            "netlist_sha256": hashlib.sha256(
                netlist_path.read_bytes()
            ).hexdigest(),
            "csv_sha256": hashlib.sha256(csv_bytes).hexdigest(),
            "csv_bytes": len(csv_bytes),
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
                    "observed errors on the pinned 3.1.0 on Linux are "
                    "~3e-5 (mean voltage vs RSJ) and ~4e-6 (pulse-area "
                    "identity); the 1% gates sit ~300x above observation "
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
                OUTPUT_CSV_FILE: hashlib.sha256(csv_bytes).hexdigest(),
            },
        }
        record_path = out / RUN_RECORD_FILE
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        artifacts["run_record"] = str(record_path)
        artifacts["output_csv"] = str(csv_path)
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
            "csv_sha256": hashlib.sha256(csv_bytes).hexdigest(),
            "csv_bytes": len(csv_bytes),
            "all_gates_pass": all_pass,
        }
        return SimulationResult(
            status="executed",
            solver="josim",
            readiness_level=4 if all_pass else 3,
            reason=(
                "josim-cli 3.1.0 single-JJ RSJ probe executed; the settled-window "
                "mean voltage and the flux-quantum pulse-area identity agree "
                "with the predeclared RSJ truth within the gates."
                if all_pass
                else "josim-cli 3.1.0 single-JJ RSJ probe executed; a gate failed."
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
                "Fixed single-JJ RSJ probe only; not an SFQ logic cell, JTL, "
                "SQUID, noise, sweep, or full-toolkit claim.",
            ),
            command=execution.command,
            return_code=execution.returncode,
            runtime_seconds=runtime,
            solver_version=f"josim-cli {JOSIM_VERSION}",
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

    def parse(self, output: Path) -> JoSIMRunAssessment:
        """Read a ``josim_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"josim run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("josim run record is not a JSON object")
        return assess_josim_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "josim"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the pinned ``josim-cli`` 3.1.0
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
        return {
            "schema": "textlayout.josim-adapter-evidence.v1",
            "solver": "josim",
            "required_josim_version": JOSIM_VERSION,
            "josim_version": JOSIM_VERSION,
            "josim_pin": JOSIM_PIN,
            "josim_tarball_sha256": JOSIM_TARBALL_SHA256,
            "source_pin": JOSIM_PIN,
            "quantity": (
                "settled-window mean junction voltage vs the predeclared RSJ "
                "<V> = R*sqrt(I^2 - Ic^2), with the flux-quantum pulse-area "
                "identity and the sampled voltage extrema"
            ),
            "gates": {
                "max_rel_error": GATE_MAX_REL_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.josim_adapter.JoSIMAdapter.parse",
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
    "JOSIM_CACHE_DIRNAME",
    "JOSIM_ENV_VAR",
    "JOSIM_LICENSE",
    "JOSIM_PHI0_WB",
    "JOSIM_PIN",
    "JOSIM_SOURCE",
    "JOSIM_TAG",
    "JOSIM_TARBALL",
    "JOSIM_TARBALL_SHA256",
    "JOSIM_VERSION",
    "NETLIST_FILE",
    "NETLIST_TEXT",
    "OUTPUT_CSV_FILE",
    "RUN_RECORD_FILE",
    "JoSIMAdapter",
    "JoSIMAnalysis",
    "JoSIMInput",
    "JoSIMRunAssessment",
    "JoSIMTrace",
    "analyse_trace",
    "assess_josim_run",
    "default_input",
    "discover_josim",
    "gate_results",
    "josim_available",
    "josim_commit",
    "josim_version",
    "parse_josim_csv",
    "rel_err",
]
