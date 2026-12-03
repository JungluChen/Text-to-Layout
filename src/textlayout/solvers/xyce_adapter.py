"""Typed Xyce adapter: series-RC low-pass AC sweep + step-response probe.

Xyce (``github.com/Xyce/Xyce``, Sandia National Laboratories) is the
open-source parallel SPICE-compatible circuit simulator, written from
scratch in C++ (not a Berkeley SPICE derivative), released under the
GNU General Public License version 3 or later (GPL-3.0-or-later; see
``docs/integrations/xyce.md`` for the source/license review). It reads
SPICE decks (``.cir``), performs DC / AC / transient / noise /
harmonic-balance analyses, and writes ``.prn`` output files. This
adapter drives the pinned source-built ``Xyce`` 7.10.0 serial binary;
it never links Xyce code and never vendors it -- the adapter only
writes a netlist, invokes the user-installed external binary as a
subprocess, and parses the ``.prn`` files it writes back with stdlib
only.

The bounded scope is the one deterministic probe that can be executed
on this machine and checked against predeclared truth with an
independent re-read: a series RC low-pass (``R = 1 kOhm``,
``C = 10 nF``, ``RC = 10 us``, ``fc = 1/(2*pi*R*C) =
15915.494309189533 Hz``) driven by a 1 V AC source, swept
``.ac dec 10 100 1e6`` (41 points), plus the same circuit's unit-step
response (``.tran 0.1u 50u 0 0.1u``, 1 ps pulse edges) sampled on the
solver grid. The probe is two netlists of that one circuit, run in
sequence: Xyce 7.10.0 cannot run the AC sweep and the transient in a
single netlist -- ``CircuitBlock::handleAnalysis``
(``src/IOInterfacePKG/N_IO_CircuitBlock.C``) takes the FIRST analysis
in the file as the single primary analysis and rejects every
``.PRINT`` whose type does not match it, so one netlist with ``.ac``
+ ``.print ac`` and ``.tran`` + ``.print tran`` aborts with
"Analysis type AC and print type TRAN are inconsistent" (verified
against the pinned 7.10.0 build). A plain ``.print tran`` writes
``<netlist>.prn``; ``.TD.prn`` is only the default extension for
``AC_IC`` prints (``src/IOInterfacePKG/N_IO_OutputMgr.C``), while
``.print ac`` writes ``<netlist>.FD.prn``. The predeclared truth is
first-principles circuit theory, not a fitted number:

* AC: ``H(f) = 1 / (1 + j*f/fc)``, so ``|H(f)| = 1/sqrt(1+(f/fc)^2)``
  and ``phase(f) = -atan(f/fc)``. At the grid point nearest ``fc``
  the exact magnitude is ``0.708586968356158`` (true grid frequency
  ``15848.93192461115 Hz``); the ``.prn`` file prints 8 digits, so
  the adapter reads ``15848.9319 Hz`` and compares against the exact
  value at the printed frequency (``0.7085869689040202``), which the
  measured ``0.7085869686255901`` matches to 3.9e-10 relative.
* Transient: the unit-step response is exactly
  ``Vout(t) = 1 - exp(-t/(R*C))``; the 1 ps pulse edges make the input
  a step to ~0.5 ps, whose residual lag (~2e-8 V) is negligible next
  to the 1e-3 gate. Values at the target times are read by linear
  interpolation between the two bracketing solver samples; the
  interpolation error is bounded by ``(h^2/8)*|V''| <= 5e-6 V`` for
  the 0.1 us grid.

Xyce has no native Josephson-junction device model (a JJ in Xyce
needs a Verilog-A/ADMS model or a behavioural B-source circuit), so
no JJ transient probe is attempted here: the JJ RSJ transient is
already covered by JoSIM (#041), PSCAN2 (#042) and WRspice (#043),
and this item covers the general-purpose SPICE engine itself. No DC
sweep, noise, distortion, sensitivity, Monte Carlo, Verilog-A/ADMS
device, harmonic-balance analysis, MPI-parallel run, XDM netlist
translation, shared-library embedding, GUI, or full-toolkit claim is
covered.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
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
from textlayout.solvers.base import (
    SolverExecution,
    require_artifact,
    run_subprocess,
)

XYCE_SOURCE = "https://github.com/Xyce/Xyce"
XYCE_HOMEPAGE = "https://xyce.sandia.gov"
#: Pinned release: Xyce 7.10.0 (2025-07-21), GitHub release tag
#: ``Release-7.10.0``, commit ``f18ab3816fcab005f510d429898f1067d0420d36``.
#: The codeload tarball of that tag (26,494,374 bytes, sha256 below) is
#: the pin: the Sandia download endpoint truncates the release-tarball
#: transfer from this VM, so the Sandia tarball could not be verified
#: (see ``docs/integrations/xyce.md``).
XYCE_VERSION = "7.10.0"
XYCE_TAG = "Release-7.10.0"
XYCE_TAG_COMMIT = "f18ab3816fcab005f510d429898f1067d0420d36"
XYCE_TARBALL_SHA256 = "b5a883196f0a2b3972fd13c541fecf04735bfabc7d124d7c7e17de707204f4e2"
XYCE_TARBALL_BYTES = 26494374
#: Trilinos 14.4 (the minimum Xyce 7.10 accepts; the 14.4 branch is
#: frozen at this commit, 2023-08-01), branch zip 231,528,416 bytes.
TRILINOS_VERSION = "14.4"
TRILINOS_COMMIT = "975307431d60d0859ebaa27c9169cbb1d4287513"
TRILINOS_ZIP_SHA256 = "ab3d0d1cc73be4bc3c92c6a991b66ada89fcd6a59663c47c079592b497c3d1f3"
TRILINOS_ZIP_BYTES = 231528416
#: SuiteSparse 7.10.1 (Ubuntu 24.04 ships 7.6.1, below Xyce's 7.8.3
#: minimum), tag ``v7.10.1``, commit
#: ``31572b33461e17eb3836c8cda9b1e5920ab1dfa0``; only AMD is built.
SUITESPARSE_VERSION = "7.10.1"
SUITESPARSE_TAG_COMMIT = "31572b33461e17eb3836c8cda9b1e5920ab1dfa0"
SUITESPARSE_TARBALL_SHA256 = (
    "9e2974e22dba26a3cffe269731339ae8e01365cfe921b06be6359902bd05862c"
)
SUITESPARSE_TARBALL_BYTES = 87776029
XYCE_LICENSE = "GPL-3.0-or-later"
XYCE_ENV_VAR = "TEXTLAYOUT_XYCE"
XYCE_CACHE_DIRNAME = "textlayout-xyce"

#: Fixed smoke case: the series-RC low-pass probe (``XyceProbe``).
#: Two netlists of the one circuit (see the module docstring: Xyce
#: 7.10.0 rejects a mixed AC + transient netlist, and a plain
#: ``.print tran`` writes ``<netlist>.prn``, not ``.TD.prn``).
COMPONENT_NAME = "XyceProbe"
NETLIST_AC_FILE = "XyceProbe-ac.cir"
NETLIST_TRAN_FILE = "XyceProbe-tran.cir"
OUTPUT_AC_PRN_FILE = "XyceProbe-ac.cir.FD.prn"
OUTPUT_TRAN_PRN_FILE = "XyceProbe-tran.cir.prn"
RUN_RECORD_FILE = "xyce_run.json"
INPUT_FILE = "xyce_smoke_input.json"
#: Trivial DC netlist used only to read the version banner (Xyce has
#: no ``--version`` flag); it is not simulation evidence.
VERSION_PROBE_FILE = "xyce-version-probe.cir"
VERSION_PROBE_TEXT = """* Xyce version probe (not simulation evidence)
R1 1 0 1k
V1 1 0 DC 1
.OP
.PRINT DC V(1)
.END
"""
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
#: phase; 1e-3 relative on the transient step response. The gates sit
#: far above the observed errors while still rejecting a wrong circuit,
#: case, or install (observed errors are recorded in the evidence pack
#: once the pinned build has run).
GATE_AC_MAX_REL_ERROR = 1e-6
GATE_AC_MAX_PHASE_ERROR_RAD = 1e-6
GATE_TRAN_MAX_REL_ERROR = 1e-3
GATE_AC_TOLERANCE_PCT = GATE_AC_MAX_REL_ERROR * 100.0
GATE_TRAN_TOLERANCE_PCT = GATE_TRAN_MAX_REL_ERROR * 100.0

NETLIST_AC_TEXT = """* XyceProbe-ac: series RC low-pass, R = 1 kOhm, C = 10 nF
* fc = 1/(2*pi*R*C) = 15915.494309189533 Hz
* AC truth: |H(f)| = 1/sqrt(1+(f/fc)^2), phase(f) = -atan(f/fc)
vin in 0 dc 0 ac 1
r1 in out 1k
c1 out 0 10n
.ac dec 10 100 1e6
.print ac v(out)
.end
"""

NETLIST_TRAN_TEXT = """* XyceProbe-tran: series RC low-pass, R = 1 kOhm, C = 10 nF
* Tran truth: unit-step response Vout(t) = 1 - exp(-t/(R*C)); the 1 ps
* pulse edges make the input a step to ~0.5 ps (residual lag ~2e-8 V).
vin in 0 dc 0 pulse(0 1 0 1p 1p 1 2)
r1 in out 1k
c1 out 0 10n
.tran 0.1u 50u 0 0.1u
.print tran v(out)
.end
"""


def rel_err(value: float, exact: float) -> float:
    """Relative error of ``value`` against a nonzero ``exact`` value."""

    return abs(value - exact) / abs(exact)


def _fmt(value: float) -> str:
    """Shortest stable rendering used in failure messages."""

    return f"{value:.6g}"


def ac_magnitude_exact(freq_hz: float) -> float:
    """Exact ``|H(f)|`` of the series RC low-pass at ``freq_hz``."""

    return 1.0 / math.sqrt(1.0 + (freq_hz / CUTOFF_HZ) ** 2)


def ac_phase_exact_rad(freq_hz: float) -> float:
    """Exact phase of the series RC low-pass at ``freq_hz`` (radians)."""

    return -math.atan(freq_hz / CUTOFF_HZ)


def tran_step_exact(time_s: float) -> float:
    """Exact unit-step response ``1 - exp(-t/RC)`` at ``time_s``."""

    return 1.0 - math.exp(-time_s / RC_SECONDS)


class XyceInput(BaseModel):
    """Explicit inputs for the fixed series-RC low-pass smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    xyce_version: str = Field(default=XYCE_VERSION, pattern=r"^7\.10\.0$")
    tarball_sha256: str = Field(
        default=XYCE_TARBALL_SHA256, min_length=64, max_length=64
    )
    component_name: str = Field(default=COMPONENT_NAME)
    netlist_ac: str = Field(default=NETLIST_AC_TEXT, min_length=1)
    netlist_tran: str = Field(default=NETLIST_TRAN_TEXT, min_length=1)
    resistance_ohm: float = Field(default=RESISTANCE_OHM, gt=0)
    capacitance_f: float = Field(default=CAPACITANCE_F, gt=0)
    cutoff_hz: float = Field(default=CUTOFF_HZ, gt=0)
    ac_points_per_decade: int = Field(default=AC_POINTS_PER_DECADE, gt=0)
    ac_start_hz: float = Field(default=AC_START_HZ, gt=0)
    ac_stop_hz: float = Field(default=AC_STOP_HZ, gt=0)
    expected_ac_point_count: int = Field(default=EXPECTED_AC_POINT_COUNT, gt=0)
    tran_step_us: float = Field(default=TRAN_STEP_US, gt=0)
    tran_stop_us: float = Field(default=TRAN_STOP_US, gt=0)
    tran_target_times_us: tuple[float, ...] = Field(default=TRAN_TARGET_TIMES_US)


class XyceRunAssessment(BaseModel):
    """Strict reading of an ``xyce_run.json`` produced by this adapter."""

    # ``populate_by_name`` lets the constructor take the field name even
    # though input JSON uses the ``schema`` alias (see ``record_schema``).
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    # ``schema`` is taken on BaseModel itself, so the run-record schema string
    # lives under ``record_schema`` and is read from the JSON ``schema`` key.
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.xyce-probe-run\.v1$"
    )
    xyce_version: str = Field(pattern=r"^7\.10\.0$")
    ac_point_count: int = Field(ge=0)
    ac_worst_rel_mag_error: float = Field(ge=0)
    ac_worst_phase_error_rad: float = Field(ge=0)
    ac_nearest_fc_freq_hz: float = Field(gt=0)
    ac_nearest_fc_mag: float = Field(gt=0)
    ac_nearest_fc_exact: float = Field(gt=0)
    ac_nearest_fc_rel_error: float = Field(ge=0)
    tran_point_count: int = Field(ge=0)
    tran_worst_rel_error: float = Field(ge=0)
    ac_prn_sha256: str = Field(min_length=64, max_length=64)
    ac_prn_bytes: int = Field(ge=0)
    tran_prn_sha256: str = Field(min_length=64, max_length=64)
    tran_prn_bytes: int = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> XyceInput:
    """The one predeclared smoke case, from the module-level truth."""

    return XyceInput()


@dataclass(frozen=True, slots=True)
class XyceAcTrace:
    """A parsed Xyce ``.FD.prn`` AC sweep (frequency, complex v(out))."""

    freqs_hz: tuple[float, ...]
    re_v: tuple[float, ...]
    im_v: tuple[float, ...]

    @property
    def sample_count(self) -> int:
        return len(self.freqs_hz)

    def magnitudes(self) -> tuple[float, ...]:
        return tuple(math.hypot(re, im) for re, im in zip(self.re_v, self.im_v))

    def phases_rad(self) -> tuple[float, ...]:
        return tuple(math.atan2(im, re) for re, im in zip(self.re_v, self.im_v))


@dataclass(frozen=True, slots=True)
class XyceTranTrace:
    """A parsed Xyce ``.prn`` transient trace (time, v(out))."""

    times_s: tuple[float, ...]
    voltages_v: tuple[float, ...]

    @property
    def sample_count(self) -> int:
        return len(self.times_s)

    def interpolated(self, time_s: float) -> float:
        """Linear interpolation to ``time_s`` between bracketing samples.

        The solver grid is non-uniform (adaptive stepping capped at the
        0.1 us ``tmax``), so the comparison times are read by
        interpolation, not by index. The interpolation error is bounded
        by ``(h^2/8)*|V''| <= 5e-6 V`` for the 0.1 us grid
        (``|V''| = exp(-t/RC)/RC^2 <= 1e10 V/s^2``).
        """

        if time_s < self.times_s[0] or time_s > self.times_s[-1]:
            raise ValueError(
                f"xyce tran interpolation time {time_s} s is outside "
                f"the trace range [{self.times_s[0]}, {self.times_s[-1]}]"
            )
        for i in range(len(self.times_s) - 1):
            t0, t1 = self.times_s[i], self.times_s[i + 1]
            if t0 <= time_s <= t1:
                if t1 == t0:
                    return self.voltages_v[i]
                frac = (time_s - t0) / (t1 - t0)
                return self.voltages_v[i] * (1.0 - frac) + self.voltages_v[i + 1] * frac
        return self.voltages_v[-1]


def _prn_rows(data: bytes, *, what: str) -> tuple[list[str], list[list[str]]]:
    """Split a Xyce ``.prn`` file into (header tokens, data rows).

    The ``.prn`` (standard) format prints one header line naming the
    columns, one whitespace-separated data row per point (the first
    column is the integer point index), and a footer line
    ``End of Xyce(TM) Simulation``. Blank lines are ignored. Raises
    ``ValueError`` on a non-UTF-8 file, a missing header, or a row
    that is not numeric.
    """

    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"xyce {what} prn file is not UTF-8 text: {exc}") from exc
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    lines = [line for line in lines if not line.startswith("End of Xyce")]
    if not lines:
        raise ValueError(f"xyce {what} prn file is empty")
    header = lines[0].split()
    rows: list[list[str]] = []
    for line in lines[1:]:
        tokens = line.split()
        try:
            [float(token) for token in tokens]
        except ValueError as exc:
            raise ValueError(
                f"xyce {what} prn file has a non-numeric value line: {line!r}"
            ) from exc
        rows.append(tokens)
    if not rows:
        raise ValueError(f"xyce {what} prn file has no data points")
    return header, rows


def parse_xyce_prn_ac(data: bytes) -> XyceAcTrace:
    """Parse an Xyce ``.FD.prn`` AC file (``Index, FREQ, Re(V(out)), Im(V(out))``).

    The AC complex value is expanded into two columns (real and
    imaginary parts of ``V(out)``), so each row is
    ``index frequency re_v im_v``. Raises ``ValueError`` on a missing
    header, a wrong column layout, a non-finite value, or a
    non-increasing frequency. The trace is returned unmodified;
    gating happens in :func:`analyse_ac` / :func:`gate_results`.
    """

    header, rows = _prn_rows(data, what="AC")
    names = [token.upper() for token in header]
    if len(names) != 4 or names[0] != "INDEX" or names[1] != "FREQ":
        raise ValueError(f"xyce AC prn file has unexpected header: {header!r}")
    if names[2] not in ("V(OUT)", "RE(V(OUT))") or names[3] not in (
        "V(OUT)",
        "IM(V(OUT))",
    ):
        raise ValueError(f"xyce AC prn file has unexpected header: {header!r}")
    freqs: list[float] = []
    res: list[float] = []
    ims: list[float] = []
    for point, tokens in enumerate(rows):
        if len(tokens) != 4:
            raise ValueError(
                f"xyce AC prn file has {len(tokens)} columns at point {point}, "
                "expected 4"
            )
        try:
            index = int(tokens[0])
            freq = float(tokens[1])
            re_f = float(tokens[2])
            im_f = float(tokens[3])
        except ValueError as exc:
            raise ValueError(
                f"xyce AC prn file has a non-numeric value at point {point}: {exc}"
            ) from exc
        if index != point:
            raise ValueError(
                f"xyce AC prn file point index {index} != expected {point}"
            )
        if not (math.isfinite(freq) and math.isfinite(re_f) and math.isfinite(im_f)):
            raise ValueError(
                f"xyce AC prn file has a non-finite value at point {point}"
            )
        if freqs and freq <= freqs[-1]:
            raise ValueError(
                f"xyce AC prn file frequency is not strictly increasing at {freq!r}"
            )
        freqs.append(freq)
        res.append(re_f)
        ims.append(im_f)
    if not freqs:
        raise ValueError("xyce AC prn file has no data points")
    return XyceAcTrace(freqs_hz=tuple(freqs), re_v=tuple(res), im_v=tuple(ims))


def parse_xyce_prn_tran(data: bytes) -> XyceTranTrace:
    """Parse an Xyce ``.prn`` transient file (``Index, TIME, V(out)``).

    Each row is ``index time v(out)``. Raises ``ValueError`` on a
    missing header, a wrong column layout, a non-finite value, or a
    non-increasing time. The trace is returned unmodified; gating
    happens in :func:`analyse_tran` / :func:`gate_results`.
    """

    header, rows = _prn_rows(data, what="tran")
    names = [token.upper() for token in header]
    if len(names) != 3 or names[0] != "INDEX" or names[1] != "TIME":
        raise ValueError(f"xyce tran prn file has unexpected header: {header!r}")
    if names[2] != "V(OUT)":
        raise ValueError(f"xyce tran prn file has unexpected header: {header!r}")
    times: list[float] = []
    volts: list[float] = []
    for point, tokens in enumerate(rows):
        if len(tokens) != 3:
            raise ValueError(
                f"xyce tran prn file has {len(tokens)} columns at point {point}, "
                "expected 3"
            )
        try:
            index = int(tokens[0])
            t = float(tokens[1])
            v = float(tokens[2])
        except ValueError as exc:
            raise ValueError(
                f"xyce tran prn file has a non-numeric value at point {point}: {exc}"
            ) from exc
        if index != point:
            raise ValueError(
                f"xyce tran prn file point index {index} != expected {point}"
            )
        if not (math.isfinite(t) and math.isfinite(v)):
            raise ValueError(
                f"xyce tran prn file has a non-finite value at point {point}"
            )
        if times and t <= times[-1]:
            raise ValueError(
                f"xyce tran prn file time is not strictly increasing at {t!r}"
            )
        times.append(t)
        volts.append(v)
    if not times:
        raise ValueError("xyce tran prn file has no data points")
    return XyceTranTrace(times_s=tuple(times), voltages_v=tuple(volts))


@dataclass(frozen=True, slots=True)
class XyceAcAnalysis:
    """AC sweep quantities compared against the exact RC transfer function."""

    sample_count: int
    worst_rel_mag_error: float
    worst_rel_mag_error_freq_hz: float
    worst_phase_error_rad: float
    worst_phase_error_freq_hz: float
    nearest_fc_freq_hz: float
    nearest_fc_mag: float
    nearest_fc_exact: float
    nearest_fc_rel_error: float
    mag_monotonic_decreasing: bool


@dataclass(frozen=True, slots=True)
class XyceTranAnalysis:
    """Step-response quantities compared against ``1 - exp(-t/RC)``."""

    sample_count: int
    t_start_s: float
    t_end_s: float
    target_times_us: tuple[float, ...]
    target_values_v: tuple[float, ...]
    target_exact_v: tuple[float, ...]
    target_rel_errors: tuple[float, ...]
    worst_rel_error: float


@dataclass(frozen=True, slots=True)
class XyceAnalysis:
    """The combined AC + transient analysis of one XyceProbe run."""

    ac: XyceAcAnalysis
    tran: XyceTranAnalysis


def analyse_ac(trace: XyceAcTrace) -> XyceAcAnalysis:
    """Compare an AC sweep against the exact RC transfer function."""

    mags = trace.magnitudes()
    phases = trace.phases_rad()
    worst_mag = 0.0
    worst_mag_freq = trace.freqs_hz[0]
    worst_ph = 0.0
    worst_ph_freq = trace.freqs_hz[0]
    for freq, mag, phase in zip(trace.freqs_hz, mags, phases):
        err_mag = rel_err(mag, ac_magnitude_exact(freq))
        if err_mag > worst_mag:
            worst_mag, worst_mag_freq = err_mag, freq
        err_ph = abs(phase - ac_phase_exact_rad(freq))
        if err_ph > worst_ph:
            worst_ph, worst_ph_freq = err_ph, freq
    nearest_idx = min(
        range(trace.sample_count),
        key=lambda i: abs(trace.freqs_hz[i] - CUTOFF_HZ),
    )
    nearest_freq = trace.freqs_hz[nearest_idx]
    nearest_mag = mags[nearest_idx]
    nearest_exact = ac_magnitude_exact(nearest_freq)
    return XyceAcAnalysis(
        sample_count=trace.sample_count,
        worst_rel_mag_error=worst_mag,
        worst_rel_mag_error_freq_hz=worst_mag_freq,
        worst_phase_error_rad=worst_ph,
        worst_phase_error_freq_hz=worst_ph_freq,
        nearest_fc_freq_hz=nearest_freq,
        nearest_fc_mag=nearest_mag,
        nearest_fc_exact=nearest_exact,
        nearest_fc_rel_error=rel_err(nearest_mag, nearest_exact),
        mag_monotonic_decreasing=all(
            mags[i + 1] <= mags[i] for i in range(len(mags) - 1)
        ),
    )


def analyse_tran(trace: XyceTranTrace) -> XyceTranAnalysis:
    """Compare the step response against ``1 - exp(-t/RC)`` at the target times."""

    values: list[float] = []
    exacts: list[float] = []
    errors: list[float] = []
    for target_us in TRAN_TARGET_TIMES_US:
        time_s = target_us * 1e-6
        got = trace.interpolated(time_s)
        exact = tran_step_exact(time_s)
        values.append(got)
        exacts.append(exact)
        errors.append(rel_err(got, exact))
    return XyceTranAnalysis(
        sample_count=trace.sample_count,
        t_start_s=trace.times_s[0],
        t_end_s=trace.times_s[-1],
        target_times_us=TRAN_TARGET_TIMES_US,
        target_values_v=tuple(values),
        target_exact_v=tuple(exacts),
        target_rel_errors=tuple(errors),
        worst_rel_error=max(errors),
    )


def analyse_traces(ac: XyceAcTrace, tran: XyceTranTrace) -> XyceAnalysis:
    """Analyse one AC trace and one transient trace together."""

    return XyceAnalysis(ac=analyse_ac(ac), tran=analyse_tran(tran))


def gate_results(analysis: XyceAnalysis) -> dict[str, bool]:
    """Judge the AC + transient analysis against the predeclared gates."""

    ac = analysis.ac
    tran = analysis.tran
    return {
        "ac_point_count_is_41": ac.sample_count == EXPECTED_AC_POINT_COUNT,
        "ac_mag_within_1e-6": ac.worst_rel_mag_error <= GATE_AC_MAX_REL_ERROR,
        "ac_phase_within_1e-6_rad": (
            ac.worst_phase_error_rad <= GATE_AC_MAX_PHASE_ERROR_RAD
        ),
        "ac_mag_monotonic_decreasing": ac.mag_monotonic_decreasing,
        "ac_nearest_fc_within_1e-6": (ac.nearest_fc_rel_error <= GATE_AC_MAX_REL_ERROR),
        "tran_covers_0_to_50us": (
            tran.t_start_s == 0.0 and abs(tran.t_end_s - TRAN_STOP_US * 1e-6) <= 1e-12
        ),
        "tran_step_within_1e-3": tran.worst_rel_error <= GATE_TRAN_MAX_REL_ERROR,
    }


def assess_xyce_run(run: dict[str, Any]) -> XyceRunAssessment:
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
        raw = XyceRunAssessment.model_validate(
            {
                "schema": run["schema"],
                "xyce_version": run["xyce_version"],
                "ac_point_count": run["ac_point_count"],
                "ac_worst_rel_mag_error": results["ac_worst_rel_mag_error"],
                "ac_worst_phase_error_rad": results["ac_worst_phase_error_rad"],
                "ac_nearest_fc_freq_hz": results["ac_nearest_fc_freq_hz"],
                "ac_nearest_fc_mag": results["ac_nearest_fc_mag"],
                "ac_nearest_fc_exact": results["ac_nearest_fc_exact"],
                "ac_nearest_fc_rel_error": results["ac_nearest_fc_rel_error"],
                "tran_point_count": run["tran_point_count"],
                "tran_worst_rel_error": results["tran_worst_rel_error"],
                "ac_prn_sha256": run["ac_prn_sha256"],
                "ac_prn_bytes": run["ac_prn_bytes"],
                "tran_prn_sha256": run["tran_prn_sha256"],
                "tran_prn_bytes": run["tran_prn_bytes"],
                "return_code": results["return_code"],
                "solver_success": results["solver_success"],
                "all_gates_pass": run["all_gates_pass"],
            }
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"xyce run record is missing or invalid: {exc}") from exc
    recomputed_rel = {
        "ac_nearest_fc_rel_error": rel_err(
            raw.ac_nearest_fc_mag, raw.ac_nearest_fc_exact
        ),
    }
    # The worst-error figures cannot be recomputed from the record
    # alone (the record stores only the maxima, not the sweep), so
    # they are carried as recorded -- but the gates that depend on
    # them are only trusted together with the recomputable
    # nearest-fc check, the recorded gate entries, and the
    # monotonic/coverage flags.
    recomputed_gates = {
        "ac_point_count_is_41": raw.ac_point_count == EXPECTED_AC_POINT_COUNT,
        "ac_mag_within_1e-6": raw.ac_worst_rel_mag_error <= GATE_AC_MAX_REL_ERROR,
        "ac_phase_within_1e-6_rad": (
            raw.ac_worst_phase_error_rad <= GATE_AC_MAX_PHASE_ERROR_RAD
        ),
        "ac_nearest_fc_within_1e-6": (
            recomputed_rel["ac_nearest_fc_rel_error"] <= GATE_AC_MAX_REL_ERROR
        ),
        "tran_step_within_1e-3": raw.tran_worst_rel_error <= GATE_TRAN_MAX_REL_ERROR,
    }
    entries_agree = all(
        gate_results_record.get(key) == value for key, value in recomputed_gates.items()
    )
    truth_ok = (
        raw.xyce_version == XYCE_VERSION
        and raw.ac_nearest_fc_exact == ac_magnitude_exact(raw.ac_nearest_fc_freq_hz)
        and raw.return_code == 0
        and raw.solver_success is True
    )
    # The monotonic and coverage flags cannot be recomputed from the
    # record alone (the record stores no sweep series), so the
    # recorded flags are required to be true as well: a record that
    # claims a non-monotonic sweep or an uncovered window must never
    # assess as passed.
    passes = bool(
        raw.all_gates_pass
        and truth_ok
        and entries_agree
        and gate_results_record.get("ac_mag_monotonic_decreasing") is True
        and gate_results_record.get("tran_covers_0_to_50us") is True
        and all(recomputed_gates.values())
    )
    return XyceRunAssessment.model_validate(
        {
            "schema": run["schema"],
            "xyce_version": raw.xyce_version,
            "ac_point_count": raw.ac_point_count,
            "ac_worst_rel_mag_error": raw.ac_worst_rel_mag_error,
            "ac_worst_phase_error_rad": raw.ac_worst_phase_error_rad,
            "ac_nearest_fc_freq_hz": raw.ac_nearest_fc_freq_hz,
            "ac_nearest_fc_mag": raw.ac_nearest_fc_mag,
            "ac_nearest_fc_exact": raw.ac_nearest_fc_exact,
            "ac_nearest_fc_rel_error": recomputed_rel["ac_nearest_fc_rel_error"],
            "tran_point_count": raw.tran_point_count,
            "tran_worst_rel_error": raw.tran_worst_rel_error,
            "ac_prn_sha256": raw.ac_prn_sha256,
            "ac_prn_bytes": raw.ac_prn_bytes,
            "tran_prn_sha256": raw.tran_prn_sha256,
            "tran_prn_bytes": raw.tran_prn_bytes,
            "return_code": raw.return_code,
            "solver_success": raw.solver_success,
            "all_gates_pass": passes,
        }
    )


_VERSION_RE = re.compile(rb"Xyce Release (\d+\.\d+\.\d+)")


def _locate_xyce(explicit: str | None = None) -> str | None:
    """Locate the ``Xyce`` executable without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_XYCE`` (a path or a ``PATH`` name),
    ``Xyce`` on ``PATH``, then the repository ``.tools`` tree and
    every ``$HOME/.cache/textlayout-*`` directory. Returns the path
    string, or ``None`` when nothing is located.
    """

    for value in (explicit, os.environ.get(XYCE_ENV_VAR) if explicit is None else None):
        if not value:
            continue
        candidate = Path(value).expanduser()
        if candidate.is_file():
            return str(candidate)
        if candidate.is_dir():
            # An install-prefix directory: the isolated install lays
            # out as $PREFIX/bin/Xyce.
            for sub in (
                "bin/Xyce",
                "bin/Xyce.exe",
                "Xyce",
                "Xyce.exe",
            ):
                sub_candidate = candidate / sub
                if sub_candidate.is_file() and os.access(sub_candidate, os.X_OK):
                    return str(sub_candidate)
            return None
        resolved = shutil.which(value)
        if resolved:
            return resolved
        return None
    resolved = shutil.which("Xyce")
    if resolved:
        return resolved
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for pattern in (
            "Xyce",
            "*/Xyce",
            "*/bin/Xyce",
            "*/*/Xyce",
        ):
            for candidate in sorted(root.glob(pattern)):
                try:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return str(candidate)
                except OSError:
                    continue
    return None


def discover_xyce(explicit: str | None = None) -> str | None:
    """Return the discovered ``Xyce`` path, or ``None``.

    Discovery never installs, downloads, or executes an Xyce workload.
    """

    try:
        return _locate_xyce(explicit)
    except (OSError, ValueError):
        return None


def xyce_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered binary, or None.

    Xyce has no ``--version`` flag, so the probe runs the binary on a
    trivial DC netlist in a temporary directory and reads the banner
    every run prints (``***** This is version Xyce Release
    7.10.0-opensource``); the version is the ``7.10.0`` part. The
    probe netlist solves a 1-resistor DC circuit only; it is not
    simulation evidence.
    """

    executable = discover_xyce(explicit)
    if executable is None:
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="textlayout-xyce-version-") as tmp:
            probe = Path(tmp) / VERSION_PROBE_FILE
            probe.write_text(VERSION_PROBE_TEXT, encoding="utf-8")
            completed = subprocess.run(
                [executable, probe.name],
                cwd=tmp,
                capture_output=True,
                timeout=120,
                check=False,
            )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _VERSION_RE.search((completed.stdout or b"") + (completed.stderr or b""))
    if match is None:
        return None
    return match.group(1).decode("ascii")


def xyce_available(explicit: str | None = None) -> bool:
    """True only when the pinned Xyce 7.10.0 binary is discoverable."""

    if discover_xyce(explicit) is None:
        return False
    return xyce_version(explicit) == XYCE_VERSION


class XyceAdapter:
    """Typed adapter for the pinned ``Xyce`` 7.10.0 serial binary."""

    name = "xyce"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_xyce(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return xyce_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed series-RC low-pass smoke-case input; no Xyce run here.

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
                solver="xyce",
                readiness_level=0,
                reason=f"xyce probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="xyce",
                readiness_level=0,
                reason=f"xyce probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / INPUT_FILE
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        netlist_ac_path = out / NETLIST_AC_FILE
        netlist_ac_path.write_text(inputs.netlist_ac, encoding="utf-8")
        netlist_tran_path = out / NETLIST_TRAN_FILE
        netlist_tran_path.write_text(inputs.netlist_tran, encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="xyce",
            readiness_level=2,
            reason="xyce series-RC low-pass probe input prepared; no xyce run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "netlist_ac": str(netlist_ac_path),
                "netlist_tran": str(netlist_tran_path),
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
        """Run the pinned ``Xyce`` on the prepared netlist and parse the prn files."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="xyce",
                readiness_level=prepared.readiness_level,
                reason="Prepared xyce run has no output directory.",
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
            inputs = XyceInput.model_validate_json(input_path.read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="xyce",
                readiness_level=prepared.readiness_level,
                reason=f"xyce probe input is missing or invalid: {exc}",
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
        # ``TEXTLAYOUT_XYCE``) names one, and the version probe
        # would succeed from the caller's directory while the launch
        # -- which runs with cwd set to the output directory -- would
        # raise FileNotFoundError on it.
        exe = discover_xyce(executable)
        if exe is not None:
            exe = str(Path(exe).resolve())
        if exe is None or not xyce_available(exe):
            return SimulationResult(
                status="skipped",
                solver="xyce",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned xyce 7.10.0 is not installed; "
                    "returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # Resolve both netlists (the probe is two netlists of one
        # circuit; see the module docstring). A prepared directory
        # made by an older adapter has only the single ``netlist``
        # artifact, so fall back to writing the current netlists.
        netlist_paths: dict[str, Path] = {}
        for kind, filename, text in (
            ("ac", NETLIST_AC_FILE, inputs.netlist_ac),
            ("tran", NETLIST_TRAN_FILE, inputs.netlist_tran),
        ):
            netlist_path = Path(artifacts.get(f"netlist_{kind}", out / filename))
            if not netlist_path.is_file():
                netlist_path = out / filename
                netlist_path.write_text(text, encoding="utf-8")
            netlist_path = netlist_path.resolve()
            artifacts[f"netlist_{kind}"] = str(netlist_path)
            netlist_paths[kind] = netlist_path
        ac_prn_path = out / OUTPUT_AC_PRN_FILE
        tran_prn_path = out / OUTPUT_TRAN_PRN_FILE
        record_path = out / RUN_RECORD_FILE
        # A re-run must never inherit the previous run's output: remove
        # any stale prn files and run record before launching, so a
        # zero-exit launch that writes nothing is reported as failed
        # instead of re-promoting the old traces.
        for stale in (ac_prn_path, tran_prn_path, record_path):
            try:
                stale.unlink()
            except FileNotFoundError:
                pass

        def _run_one(
            netlist_name: str, log_prefix: str
        ) -> tuple[SolverExecution, float] | SimulationResult:
            """Run Xyce once on one probe netlist, or return the failure."""

            started_one = time.perf_counter()
            try:
                execution_one = run_subprocess(
                    [exe, netlist_name],
                    cwd=out,
                    timeout_seconds=timeout_seconds,
                    log_prefix=log_prefix,
                )
            except subprocess.TimeoutExpired:
                return SimulationResult(
                    status="failed",
                    solver="xyce",
                    readiness_level=prepared.readiness_level,
                    reason=(
                        f"xyce {log_prefix} run timed out; partial output "
                        "retained in xyce logs."
                    ),
                    output_dir=out,
                    artifacts=artifacts,
                    warnings=prepared.warnings,
                    command=(exe, netlist_name),
                )
            return execution_one, time.perf_counter() - started_one

        ac_run = _run_one(NETLIST_AC_FILE, "xyce-ac")
        if isinstance(ac_run, SimulationResult):
            return ac_run
        ac_execution, ac_runtime = ac_run
        artifacts["stdout_ac"] = str(ac_execution.stdout_path)
        artifacts["stderr_ac"] = str(ac_execution.stderr_path)
        tran_run = _run_one(NETLIST_TRAN_FILE, "xyce-tran")
        if isinstance(tran_run, SimulationResult):
            return tran_run
        tran_execution, tran_runtime = tran_run
        artifacts["stdout_tran"] = str(tran_execution.stdout_path)
        artifacts["stderr_tran"] = str(tran_execution.stderr_path)
        runtime = ac_runtime + tran_runtime
        command = ac_execution.command + tran_execution.command
        # Combined return code: 0 only when both runs succeeded.
        return_code = (
            ac_execution.returncode
            if ac_execution.returncode != 0
            else tran_execution.returncode
        )
        if return_code != 0:
            return SimulationResult(
                status="failed",
                solver="xyce",
                readiness_level=prepared.readiness_level,
                reason=(
                    "xyce exited with return codes "
                    f"AC {ac_execution.returncode}, "
                    f"TRAN {tran_execution.returncode}; see "
                    "xyce-ac.stdout.txt / xyce-ac.stderr.txt and "
                    "xyce-tran.stdout.txt / xyce-tran.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=command,
                return_code=return_code,
                runtime_seconds=runtime,
                solver_version=XYCE_VERSION,
            )
        try:
            require_artifact(ac_prn_path, "xyce AC prn output")
            require_artifact(tran_prn_path, "xyce tran prn output")
            ac_prn_bytes = ac_prn_path.read_bytes()
            tran_prn_bytes = tran_prn_path.read_bytes()
            ac_trace = parse_xyce_prn_ac(ac_prn_bytes)
            tran_trace = parse_xyce_prn_tran(tran_prn_bytes)
            analysis = analyse_traces(ac_trace, tran_trace)
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="xyce",
                readiness_level=prepared.readiness_level,
                reason=f"xyce output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=command,
                return_code=return_code,
                runtime_seconds=runtime,
                solver_version=XYCE_VERSION,
            )
        gates = gate_results(analysis)
        all_pass = all(gates.values())
        ac = analysis.ac
        tran = analysis.tran
        binary_sha256 = hashlib.sha256(Path(exe).read_bytes()).hexdigest()
        record = {
            "schema": "textlayout.xyce-probe-run.v1",
            "engine": (
                f"xyce {XYCE_VERSION} XyceProbe: series RC low-pass "
                "(R 1 kOhm, C 10 nF, RC 10 us, fc 15915.494309189533 Hz), "
                "two netlists of the one circuit (Xyce 7.10.0 rejects a "
                "mixed AC + transient netlist): AC-only, 1 V AC source, "
                ".ac dec 10 100 1e6 (41 points), plus transient-only, "
                "unit-step response .tran 0.1u 50u 0 0.1u (1 ps pulse "
                "edges); |H(f)| and phase compared against the exact "
                "H(f) = 1/(1 + j*f/fc), the step response (interpolated "
                "at 10/20/30/40/50 us) against Vout(t) = 1 - exp(-t/RC)"
            ),
            "producer": "textlayout.solvers.xyce_adapter.XyceAdapter.execute",
            "xyce_version": XYCE_VERSION,
            "xyce_tarball_sha256": XYCE_TARBALL_SHA256,
            "xyce_tag_commit": XYCE_TAG_COMMIT,
            "xyce_binary_sha256": binary_sha256,
            "xyce_binary": exe,
            "component_name": COMPONENT_NAME,
            "netlist_ac_file": NETLIST_AC_FILE,
            "netlist_tran_file": NETLIST_TRAN_FILE,
            "output_ac_prn_file": OUTPUT_AC_PRN_FILE,
            "output_tran_prn_file": OUTPUT_TRAN_PRN_FILE,
            "ac_netlist_sha256": hashlib.sha256(
                netlist_paths["ac"].read_bytes()
            ).hexdigest(),
            "tran_netlist_sha256": hashlib.sha256(
                netlist_paths["tran"].read_bytes()
            ).hexdigest(),
            "commands": [
                list(ac_execution.command),
                list(tran_execution.command),
            ],
            "ac_prn_sha256": hashlib.sha256(ac_prn_bytes).hexdigest(),
            "ac_prn_bytes": len(ac_prn_bytes),
            "tran_prn_sha256": hashlib.sha256(tran_prn_bytes).hexdigest(),
            "tran_prn_bytes": len(tran_prn_bytes),
            "ac_point_count": ac.sample_count,
            "tran_point_count": tran.sample_count,
            "results": {
                "ac_worst_rel_mag_error": ac.worst_rel_mag_error,
                "ac_worst_rel_mag_error_freq_hz": ac.worst_rel_mag_error_freq_hz,
                "ac_worst_phase_error_rad": ac.worst_phase_error_rad,
                "ac_worst_phase_error_freq_hz": ac.worst_phase_error_freq_hz,
                "ac_nearest_fc_freq_hz": ac.nearest_fc_freq_hz,
                "ac_nearest_fc_mag": ac.nearest_fc_mag,
                "ac_nearest_fc_exact": ac.nearest_fc_exact,
                "ac_nearest_fc_rel_error": ac.nearest_fc_rel_error,
                "ac_mag_monotonic_decreasing": ac.mag_monotonic_decreasing,
                "tran_target_times_us": list(tran.target_times_us),
                "tran_target_values_v": list(tran.target_values_v),
                "tran_target_exact_v": list(tran.target_exact_v),
                "tran_target_rel_errors": list(tran.target_rel_errors),
                "tran_worst_rel_error": tran.worst_rel_error,
                "tran_t_start_s": tran.t_start_s,
                "tran_t_end_s": tran.t_end_s,
                "ac_return_code": ac_execution.returncode,
                "tran_return_code": tran_execution.returncode,
                "return_code": return_code,
                "solver_success": return_code == 0,
                "ac_runtime_seconds": ac_runtime,
                "tran_runtime_seconds": tran_runtime,
                "runtime_seconds": runtime,
            },
            "gates": {
                "ac_max_rel_error": GATE_AC_MAX_REL_ERROR,
                "ac_max_phase_error_rad": GATE_AC_MAX_PHASE_ERROR_RAD,
                "tran_max_rel_error": GATE_TRAN_MAX_REL_ERROR,
                "note": (
                    "the gates sit far above the observed errors on the "
                    "pinned 7.10.0 serial build on Linux while still "
                    "rejecting a wrong circuit, case, or install; the "
                    "observed errors are recorded in the evidence pack."
                ),
            },
            "gate_results": gates,
            "all_gates_pass": all_pass,
            "input_file_hashes": {
                INPUT_FILE: hashlib.sha256(
                    Path(artifacts["input"]).read_bytes()
                ).hexdigest(),
                NETLIST_AC_FILE: hashlib.sha256(
                    netlist_paths["ac"].read_bytes()
                ).hexdigest(),
                NETLIST_TRAN_FILE: hashlib.sha256(
                    netlist_paths["tran"].read_bytes()
                ).hexdigest(),
            },
            "output_file_hashes": {
                OUTPUT_AC_PRN_FILE: hashlib.sha256(ac_prn_bytes).hexdigest(),
                OUTPUT_TRAN_PRN_FILE: hashlib.sha256(tran_prn_bytes).hexdigest(),
            },
        }
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        artifacts["run_record"] = str(record_path)
        artifacts["output_ac_prn"] = str(ac_prn_path)
        artifacts["output_tran_prn"] = str(tran_prn_path)
        quantities: dict[str, Any] = {
            "ac_point_count": ac.sample_count,
            "ac_worst_rel_mag_error": ac.worst_rel_mag_error,
            "ac_worst_phase_error_rad": ac.worst_phase_error_rad,
            "ac_nearest_fc_freq_hz": ac.nearest_fc_freq_hz,
            "ac_nearest_fc_mag": ac.nearest_fc_mag,
            "ac_nearest_fc_exact": ac.nearest_fc_exact,
            "ac_nearest_fc_rel_error": ac.nearest_fc_rel_error,
            "tran_point_count": tran.sample_count,
            "tran_worst_rel_error": tran.worst_rel_error,
            "tran_target_times_us": list(tran.target_times_us),
            "tran_target_values_v": list(tran.target_values_v),
            "tran_target_exact_v": list(tran.target_exact_v),
            "tran_target_rel_errors": list(tran.target_rel_errors),
            "ac_prn_sha256": hashlib.sha256(ac_prn_bytes).hexdigest(),
            "ac_prn_bytes": len(ac_prn_bytes),
            "tran_prn_sha256": hashlib.sha256(tran_prn_bytes).hexdigest(),
            "tran_prn_bytes": len(tran_prn_bytes),
            "ac_return_code": ac_execution.returncode,
            "tran_return_code": tran_execution.returncode,
            "return_code": return_code,
            "all_gates_pass": all_pass,
        }
        return SimulationResult(
            status="executed",
            solver="xyce",
            readiness_level=4 if all_pass else 3,
            reason=(
                "xyce 7.10.0 series-RC low-pass probe executed; the AC "
                "transfer function and the transient step response agree "
                "with the predeclared exact RC values within the gates."
                if all_pass
                else "xyce 7.10.0 series-RC low-pass probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                ac.nearest_fc_mag,
                ac.nearest_fc_exact,
                GATE_AC_TOLERANCE_PCT,
                "|H(f)| at the AC grid point nearest fc vs exact 1/sqrt(1+(f/fc)^2)",
            ),
            warnings=(
                (
                    "Fixed series-RC low-pass probe only; not a JJ transient, "
                    "DC sweep, noise, distortion, Monte Carlo, Verilog-A/ADMS "
                    "device, harmonic-balance analysis, MPI-parallel run, XDM "
                    "netlist translation, shared-library embedding, GUI, or "
                    "full-toolkit claim."
                ),
            ),
            command=command,
            return_code=return_code,
            runtime_seconds=runtime,
            solver_version=f"xyce {XYCE_VERSION}",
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

    def parse(self, output: Path) -> XyceRunAssessment:
        """Read an ``xyce_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"xyce run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise TypeError("xyce run record is not a JSON object")
        return assess_xyce_run(record)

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
        mag = quantities.get("ac_nearest_fc_mag")
        exact = quantities.get("ac_nearest_fc_exact")
        # Recompute the error from the extracted value itself: the
        # target comparison is a stale record of the run, so trusting
        # its error_pct would let a tampered magnitude stay verified.
        if (
            isinstance(mag, (int, float))
            and isinstance(exact, (int, float))
            and math.isfinite(mag)
            and math.isfinite(exact)
            and exact != 0
        ):
            error_pct: float | None = rel_err(float(mag), float(exact)) * 100.0
        else:
            error_pct = None
        return QuantityEvidence(
            quantity=(
                "|H(f)| of the series RC low-pass at the AC grid point "
                "nearest fc vs the exact 1/sqrt(1+(f/fc)^2)"
            ),
            target_value=(float(exact) if isinstance(exact, (int, float)) else None),
            target_unit="1",
            extracted_value=(mag if isinstance(mag, (int, float)) else None),
            extracted_unit="1",
            error_percent=error_pct,
            tolerance_percent=GATE_AC_TOLERANCE_PCT,
            status=status,
            solver=f"xyce {XYCE_VERSION}",
            command=" ".join(result.command) if result.command else None,
            input_files=[
                result.artifacts[key]
                for key in ("netlist_ac", "netlist_tran")
                if key in result.artifacts
            ],
            output_files=(
                [result.artifacts["output_ac_prn"]]
                if "output_ac_prn" in result.artifacts
                else []
            ),
            parser="textlayout.solvers.xyce_adapter.XyceAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        The mutable ``all_gates_pass`` summary flag is never trusted on
        its own: verification also requires an in-tolerance target
        comparison and a ``QuantityEvidence`` that the shared evidence
        contract accepts — which in turn requires a finite extracted
        magnitude and existing non-empty solver output on disk. Deleting
        the AC prn output after execution therefore un-verifies the run.
        """

        if result.solver != "xyce" or result.status != "executed":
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

        The claim is explicit: the pinned ``Xyce`` 7.10.0 series-RC
        low-pass probe (1 kOhm, 10 nF, two netlists of the one circuit:
        AC-only ``.ac dec 10 100 1e6`` plus transient-only unit-step
        ``.tran 0.1u 50u``) produces an AC transfer function
        and a step response that agree with the predeclared exact RC
        values within the stated gates. No JJ transient, DC sweep,
        noise, distortion, Monte Carlo, Verilog-A/ADMS device,
        harmonic-balance analysis, MPI-parallel run, XDM netlist
        translation, shared-library embedding, GUI, or full-toolkit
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
            "schema": "textlayout.xyce-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "xyce",
            "required_xyce_version": XYCE_VERSION,
            "xyce_version": XYCE_VERSION,
            "xyce_tarball_sha256": XYCE_TARBALL_SHA256,
            "source_pin": XYCE_TARBALL_SHA256,
            "quantity": (
                "|H(f)| of the series RC low-pass at the AC grid point "
                "nearest fc vs the exact 1/sqrt(1+(f/fc)^2), with the "
                "transient step response vs 1 - exp(-t/RC)"
            ),
            "gates": {
                "ac_max_rel_error": GATE_AC_MAX_REL_ERROR,
                "ac_max_phase_error_rad": GATE_AC_MAX_PHASE_ERROR_RAD,
                "tran_max_rel_error": GATE_TRAN_MAX_REL_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.xyce_adapter.XyceAdapter.parse",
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
    "GATE_AC_MAX_PHASE_ERROR_RAD",
    "GATE_AC_MAX_REL_ERROR",
    "GATE_AC_TOLERANCE_PCT",
    "GATE_TRAN_MAX_REL_ERROR",
    "GATE_TRAN_TOLERANCE_PCT",
    "INPUT_FILE",
    "NETLIST_AC_FILE",
    "NETLIST_AC_TEXT",
    "NETLIST_TRAN_FILE",
    "NETLIST_TRAN_TEXT",
    "OUTPUT_AC_PRN_FILE",
    "OUTPUT_TRAN_PRN_FILE",
    "RESISTANCE_OHM",
    "RUN_RECORD_FILE",
    "RC_SECONDS",
    "SUITESPARSE_TAG_COMMIT",
    "SUITESPARSE_TARBALL_BYTES",
    "SUITESPARSE_TARBALL_SHA256",
    "SUITESPARSE_VERSION",
    "TRAN_STEP_US",
    "TRAN_STOP_US",
    "TRAN_TARGET_TIMES_US",
    "TRILINOS_COMMIT",
    "TRILINOS_VERSION",
    "TRILINOS_ZIP_BYTES",
    "TRILINOS_ZIP_SHA256",
    "VERSION_PROBE_FILE",
    "VERSION_PROBE_TEXT",
    "XYCE_CACHE_DIRNAME",
    "XYCE_ENV_VAR",
    "XYCE_HOMEPAGE",
    "XYCE_LICENSE",
    "XYCE_SOURCE",
    "XYCE_TAG",
    "XYCE_TAG_COMMIT",
    "XYCE_TARBALL_BYTES",
    "XYCE_TARBALL_SHA256",
    "XYCE_VERSION",
    "XyceAcAnalysis",
    "XyceAcTrace",
    "XyceAdapter",
    "XyceAnalysis",
    "XyceInput",
    "XyceRunAssessment",
    "XyceTranAnalysis",
    "XyceTranTrace",
    "ac_magnitude_exact",
    "ac_phase_exact_rad",
    "analyse_ac",
    "analyse_traces",
    "analyse_tran",
    "assess_xyce_run",
    "default_input",
    "discover_xyce",
    "gate_results",
    "parse_xyce_prn_ac",
    "parse_xyce_prn_tran",
    "rel_err",
    "tran_step_exact",
    "xyce_available",
    "xyce_version",
]
