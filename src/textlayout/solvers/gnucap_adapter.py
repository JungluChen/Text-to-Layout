"""Typed GnuCAP adapter: series-RC low-pass AC sweep + step-response probe.

GnuCAP (``www.gnu.org/software/gnucap/``, the GNU Circuit Analysis
Package) is a general-purpose analog and mixed-signal circuit simulator
and a GNU project, started by Albert Davis in 1993. It is NOT based on
SPICE -- its simulation core, netlist language, and interactive command
language are its own (some device models derive from the Berkeley
models) -- so this adapter drives a distinct engine from ngspice (#051,
a SPICE3f5 descendant), Xyce (#052), WRspice (#043), SPICE OPUS (#056,
a SPICE3f4 descendant), Ahkab (#057) and PyCircuit (#058): it runs
GnuCAP's own binary in SPICE-compatible batch mode
(``gnucap --acs -b``) and parses the columnar ``print`` tables it
writes to stdout with stdlib only. It never links GnuCAP code and
never vendors it -- the adapter only writes a netlist, invokes the
user-installed external binary as a subprocess, and parses the stdout
tables it prints back.

Upstream's canonical source is the Savannah git repository
(``git.savannah.gnu.org/cgit/gnucap.git``); the read-only GitHub mirror
is ``github.com/gnucap/gnucap`` (default branch ``develop``). The
pinned build is the ``develop`` head commit
``dc8103a79e73a8f9507a100f24bd807b4cb5d77e`` (2026-12-03, PATCHLEVEL
``pulse_evt 2026.12.03``), built from source into an isolated prefix
(``$HOME/.cache/textlayout-gnucap``) with the upstream-documented
no-readline build (``make HAVE_LIBREADLINE= LIBREADLINE=``) and a
``$ORIGIN``-relative rpath so the installed binary finds its own
``libgnucap.so`` without any environment variable. The license is
GPL-3.0-or-later: the pinned tree's ``COPYING`` is the GPLv3 text and
the source headers grant "either version 3, or (at your option) any
later version" (the GitHub license field reports ``GPL-3.0``; the
Wikipedia infobox still says GPL-2.0-or-later, which dates from the
0.35 era and does not describe the pinned tree). The adapter only
downloads the official mirror tarball and runs the binary; it modifies
nothing. See ``docs/integrations/gnucap.md`` for the full review.

The bounded scope is the one deterministic probe that can be executed
on this machine and checked against predeclared truth with an
independent re-read: a series RC low-pass (``R = 1 kOhm``,
``C = 10 nF``, ``RC = 10 us``, ``fc = 1/(2*pi*R*C) =
15915.494309189533 Hz``) driven by a 1 V AC source, swept
``.ac dec 10 100 1e6`` (41 points), plus the same circuit's unit-step
response (``.tran 0 50u 0.1u``, 1 ps pulse edges) sampled on the
solver's uniform 0.1 us strobe grid (501 points). GnuCAP prints its
tables with 5 significant digits by default, which would cap the AC
agreement at ~4e-5, so the probe sets ``.options numdgt=15`` (the
documented ``OPT::numdgt`` option, range 3-20) and reads magnitude and
phase in degrees directly from ``.print ac vm(out) vp(out)``. The
predeclared truth is first-principles circuit theory, not a fitted
number:

* AC: ``H(f) = 1 / (1 + j*f/fc)``, so ``|H(f)| = 1/sqrt(1+(f/fc)^2)``
  and ``phase(f) = -atan(f/fc)``. At the grid point nearest ``fc``
  (``f = 15848.931924611099 Hz``) the exact magnitude is
  ``0.7085869683561594``.
* Transient: the unit-step response is exactly
  ``Vout(t) = 1 - exp(-t/(R*C))``; the 1 ps pulse edges make the input
  a step to ~0.5 ps, whose residual lag (~2e-8 V) is negligible next
  to the 1e-3 gate. Values at the target times are read by linear
  interpolation between the two bracketing solver samples; the
  interpolation error is bounded by ``(h^2/8)*|V''| <= 5e-6 V`` for
  the 0.1 us grid.

Observed on the pinned build on Linux: 41 AC points with worst
``|H|`` relative error 1.0e-08 and worst phase absolute error
5.0e-09 rad (the residual is GnuCAP's own AC solve accuracy at
``numdgt=15``, not print rounding -- the same circuit through ngspice
#051 reported 5.2e-16, recorded here as a cross-check, not a source
basis); the transient step response, interpolated at
10/20/30/40/50 us, agrees with ``1 - exp(-t/RC)`` to 4.8e-06 worst
relative (501 solver samples on the uniform strobe grid). The 1e-6 AC
gates and the 1e-3 transient gate sit far above the observed errors
while still rejecting a wrong circuit, case, or install.

GnuCAP has no native Josephson-junction device model (its device set
is the Berkeley-style R/C/L/diode/BJT/MOS set plus its own behavioural
models; a JJ in GnuCAP would need a behavioural model or a subcircuit,
both out of scope here), so no JJ transient probe is attempted here:
the JJ RSJ transient is already covered by JoSIM (#041), PSCAN2
(#042) and WRspice (#043), and this item covers the general-purpose
GnuCAP engine itself. No DC sweep, noise, distortion, sensitivity,
Monte Carlo, Verilog-A device load, plugin (``.so``) model, GUI, or
full-toolkit claim is covered.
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

GNUCAP_SOURCE = "https://www.gnu.org/software/gnucap/"
GNUCAP_HOMEPAGE = "https://www.gnu.org/software/gnucap/gnucap.html"
GNUCAP_SAVANNAH = "https://git.savannah.gnu.org/cgit/gnucap.git"
GNUCAP_MIRROR = "https://github.com/gnucap/gnucap"
GNUCAP_LICENSE = "GPL-3.0-or-later"
GNUCAP_ENV_VAR = "TEXTLAYOUT_GNUCAP"
GNUCAP_CACHE_DIRNAME = "textlayout-gnucap"
#: Pinned build: the ``develop`` head of the read-only GitHub mirror
#: (``gnucap/gnucap``) as of 2026-12-03, PATCHLEVEL
#: ``pulse_evt 2026.12.03``. The mirror is a read-only mirror of the
#: canonical Savannah git repository, so the pin is the commit SHA;
#: the codeload tarball sha256 and byte count are the download
#: integrity check for that commit.
GNUCAP_VERSION = "pulse_evt 2026.12.03"
GNUCAP_COMMIT = "dc8103a79e73a8f9507a100f24bd807b4cb5d77e"
GNUCAP_COMMIT_DATE = "2026-12-03"
GNUCAP_TARBALL_URL = "https://codeload.github.com/gnucap/gnucap/tar.gz/" + GNUCAP_COMMIT
GNUCAP_TARBALL_SHA256 = (
    "f87de21317e7ba632a151908c9110a444bb8c9942370a719a5dc9eba0eb7b7ab"
)
GNUCAP_TARBALL_BYTES = 1432827
GNUCAP_BINARY_SHA256 = (
    "cd1763d4a19c01088aa906b9ec6b745053ad530ec41f265361f1529e712e5a25"
)
GNUCAP_BINARY_BYTES = 95648
GNUCAP_LIB_SHA256 = "d6b6f736615f76d43115f42385ea87705687889a7476cbded9bc00f3901f9b9a"
GNUCAP_LIB_BYTES = 1552824

#: Fixed smoke case: the series-RC low-pass probe (``GnucapProbe``).
COMPONENT_NAME = "GnucapProbe"
NETLIST_FILE = "GnucapProbe.ckt"
RUN_RECORD_FILE = "gnucap_run.json"
INPUT_FILE = "gnucap_smoke_input.json"
STDOUT_FILE = "gnucap.stdout.txt"
STDERR_FILE = "gnucap.stderr.txt"
RESISTANCE_OHM = 1000.0
CAPACITANCE_F = 10e-9
#: RC = 10 us; fc = 1/(2*pi*R*C) = 15915.494309189533 Hz.
RC_SECONDS = RESISTANCE_OHM * CAPACITANCE_F
CUTOFF_HZ = 1.0 / (2.0 * math.pi * RC_SECONDS)
AC_POINTS_PER_DECADE = 10
AC_START_HZ = 100.0
AC_STOP_HZ = 1e6
EXPECTED_AC_POINT_COUNT = 41
EXPECTED_TRAN_POINT_COUNT = 501
TRAN_START_US = 0.0
TRAN_STEP_US = 0.1
TRAN_STOP_US = 50.0
#: Target times (us) for the step-response comparison, read by linear
#: interpolation between the bracketing solver samples.
TRAN_TARGET_TIMES_US = (10.0, 20.0, 30.0, 40.0, 50.0)
#: Gates: 1e-6 relative on AC magnitude and 1e-6 rad absolute on AC
#: phase (observed ~1.0e-08 / ~5.0e-09); 1e-3 relative on the
#: transient step response (observed ~4.8e-06).
GATE_AC_MAX_REL_ERROR = 1e-6
GATE_AC_MAX_PHASE_ERROR_RAD = 1e-6
GATE_TRAN_MAX_REL_ERROR = 1e-3
GATE_AC_TOLERANCE_PCT = GATE_AC_MAX_REL_ERROR * 100.0
GATE_TRAN_TOLERANCE_PCT = GATE_TRAN_MAX_REL_ERROR * 100.0

NETLIST_TEXT = """GnucapProbe: series RC low-pass, R = 1 kOhm, C = 10 nF
* fc = 1/(2*pi*R*C) = 15915.494309189533 Hz
* AC truth: |H(f)| = 1/sqrt(1+(f/fc)^2), phase(f) = -atan(f/fc)
* Tran truth: unit-step response Vout(t) = 1 - exp(-t/(R*C)); the 1 ps
* pulse edges make the input a step to ~0.5 ps (residual lag ~2e-8 V).
* .options numdgt=15: GnuCAP prints 5 significant digits by default,
* which would cap the AC agreement at ~4e-5; 15 digits exposes the
* solver's own accuracy (~1e-8) instead of the print rounding.
.options numdgt=15
V1 in 0 dc 0 ac 1 pulse(0 1 0 1p 1p 1 2)
R1 in out 1k
C1 out 0 10n
.print ac vm(out) vp(out)
.ac dec 10 100 1e6
.print tran v(out)
.tran 0 50u 0.1u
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


class GnucapInput(BaseModel):
    """Explicit inputs for the fixed series-RC low-pass smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    gnucap_version: str = Field(
        default=GNUCAP_VERSION, pattern=r"^pulse_evt 2026\.12\.03$"
    )
    gnucap_commit: str = Field(default=GNUCAP_COMMIT, min_length=40, max_length=40)
    tarball_sha256: str = Field(
        default=GNUCAP_TARBALL_SHA256, min_length=64, max_length=64
    )
    component_name: str = Field(default=COMPONENT_NAME)
    netlist: str = Field(default=NETLIST_TEXT, min_length=1)
    resistance_ohm: float = Field(default=RESISTANCE_OHM, gt=0)
    capacitance_f: float = Field(default=CAPACITANCE_F, gt=0)
    cutoff_hz: float = Field(default=CUTOFF_HZ, gt=0)
    ac_points_per_decade: int = Field(default=AC_POINTS_PER_DECADE, gt=0)
    ac_start_hz: float = Field(default=AC_START_HZ, gt=0)
    ac_stop_hz: float = Field(default=AC_STOP_HZ, gt=0)
    expected_ac_point_count: int = Field(default=EXPECTED_AC_POINT_COUNT, gt=0)
    expected_tran_point_count: int = Field(default=EXPECTED_TRAN_POINT_COUNT, gt=0)
    tran_start_us: float = Field(default=TRAN_START_US, ge=0)
    tran_step_us: float = Field(default=TRAN_STEP_US, gt=0)
    tran_stop_us: float = Field(default=TRAN_STOP_US, gt=0)
    tran_target_times_us: tuple[float, ...] = Field(default=TRAN_TARGET_TIMES_US)


class GnucapRunAssessment(BaseModel):
    """Strict reading of a ``gnucap_run.json`` produced by this adapter."""

    # ``populate_by_name`` lets the constructor take the field name even
    # though input JSON uses the ``schema`` alias (see ``record_schema``).
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    # ``schema`` is taken on BaseModel itself, so the run-record schema string
    # lives under ``record_schema`` and is read from the JSON ``schema`` key.
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.gnucap-probe-run\.v1$"
    )
    gnucap_version: str = Field(pattern=r"^pulse_evt 2026\.12\.03$")
    ac_point_count: int = Field(ge=0)
    ac_worst_rel_mag_error: float = Field(ge=0)
    ac_worst_phase_error_rad: float = Field(ge=0)
    ac_nearest_fc_freq_hz: float = Field(gt=0)
    ac_nearest_fc_mag: float = Field(gt=0)
    ac_nearest_fc_exact: float = Field(gt=0)
    ac_nearest_fc_rel_error: float = Field(ge=0)
    tran_point_count: int = Field(ge=0)
    tran_worst_rel_error: float = Field(ge=0)
    stdout_sha256: str = Field(min_length=64, max_length=64)
    stdout_bytes: int = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> GnucapInput:
    """The one predeclared smoke case, from the module-level truth."""

    return GnucapInput()


@dataclass(frozen=True, slots=True)
class GnucapAcTrace:
    """A parsed GnuCAP ``print ac`` table (frequency, magnitude, phase-degrees)."""

    freqs_hz: tuple[float, ...]
    mags: tuple[float, ...]
    phases_deg: tuple[float, ...]

    @property
    def sample_count(self) -> int:
        return len(self.freqs_hz)

    def phases_rad(self) -> tuple[float, ...]:
        return tuple(math.radians(p) for p in self.phases_deg)


@dataclass(frozen=True, slots=True)
class GnucapTranTrace:
    """A parsed GnuCAP ``print tran`` table (time, v(out))."""

    times_s: tuple[float, ...]
    voltages_v: tuple[float, ...]

    @property
    def sample_count(self) -> int:
        return len(self.times_s)

    def interpolated(self, time_s: float) -> float:
        """Linear interpolation to ``time_s`` between bracketing samples.

        The solver grid is the uniform 0.1 us strobe grid, so the
        comparison times fall exactly on samples; interpolation is
        kept so the comparison survives any extra solver points near
        the 1 ps input edge. The interpolation error is bounded by
        ``(h^2/8)*|V''| <= 5e-6 V`` for the 0.1 us grid
        (``|V''| = exp(-t/RC)/RC^2 <= 1e10 V/s^2``).
        """

        if time_s < self.times_s[0] or time_s > self.times_s[-1]:
            raise ValueError(
                f"gnucap tran interpolation time {time_s} s is outside "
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


#: Engineering suffixes GnuCAP prints (``OPT::numdgt`` formatting):
#: ``1.p`` is 1e-12, ``100.n`` is 1e-7, ``1.u`` is 1e-6, ``1.K`` is
#: 1e3, ``1.Meg`` is 1e6. ``Meg`` must be tried before ``m`` (milli).
_ENGINEERING_SUFFIXES: tuple[tuple[str, float], ...] = (
    ("Meg", 1e6),
    ("f", 1e-15),
    ("p", 1e-12),
    ("n", 1e-9),
    ("u", 1e-6),
    ("m", 1e-3),
    ("K", 1e3),
    ("G", 1e9),
    ("T", 1e12),
)

_ENG_NUMBER_RE = re.compile(
    r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?(Meg|f|p|n|u|m|K|G|T)?$"
)


def parse_engineering_number(text: str) -> float:
    """Parse one GnuCAP printed number (plain, e-notation, or suffixed).

    Raises ``ValueError`` on anything that is not a finite GnuCAP
    number. ``Meg`` (mega, 1e6) is distinct from ``m`` (milli, 1e-3).
    """

    token = text.strip()
    match = _ENG_NUMBER_RE.match(token)
    if match is None:
        raise ValueError(f"not a GnuCAP number: {token!r}")
    suffix = match.group(3)
    mantissa = token if suffix is None else token[: -len(suffix)]
    try:
        value = float(mantissa)
    except ValueError as exc:
        raise ValueError(f"not a GnuCAP number: {token!r}") from exc
    if suffix is not None:
        value *= dict(_ENGINEERING_SUFFIXES)[suffix]
    if not math.isfinite(value):
        raise ValueError(f"GnuCAP number is not finite: {token!r}")
    return value


def _find_table_header(lines: list[str], expected: tuple[str, ...]) -> int:
    """Index of the ``#`` header line whose fields equal ``expected``.

    GnuCAP prints one header line per ``print`` table, e.g.
    ``#Freq  vm(out)  vp(out)`` and ``#Time  v(out)``. Raises
    ``ValueError`` when no such header exists.
    """

    for idx, line in enumerate(lines):
        fields = line.split()
        if fields and fields[0].startswith("#") and tuple(fields) == expected:
            return idx
    raise ValueError(f"gnucap stdout has no table header {list(expected)!r}")


def _read_table_rows(
    lines: list[str], header_idx: int, *, field_count: int, what: str
) -> list[list[str]]:
    """Data rows after a table header, until a non-data line.

    Blank lines are skipped. A row must have exactly ``field_count``
    whitespace-separated fields, each a GnuCAP number (checked by the
    callers through :func:`parse_engineering_number`). The first line
    that is not such a row ends the table (the next header, the
    netlist echo, or end of file). Raises ``ValueError`` when the
    table has no rows at all.
    """

    rows: list[list[str]] = []
    for line in lines[header_idx + 1 :]:
        stripped = line.strip()
        if not stripped:
            continue
        fields = stripped.split()
        if len(fields) != field_count:
            break
        try:
            for field in fields:
                parse_engineering_number(field)
        except ValueError:
            break
        rows.append(fields)
    if not rows:
        raise ValueError(f"gnucap {what} table has no data rows")
    return rows


def parse_gnucap_stdout_ac(data: bytes) -> GnucapAcTrace:
    """Parse the ``print ac vm(out) vp(out)`` table from GnuCAP stdout.

    The table header is ``#Freq  vm(out)  vp(out)``; each row is
    ``<freq> <magnitude> <phase-degrees>`` with engineering suffixes.
    Raises ``ValueError`` on a missing header, an empty table, a
    non-finite value, a negative magnitude, a phase outside
    [-180, 180] degrees, or a non-increasing frequency. The trace is
    returned unmodified; gating happens in :func:`analyse_ac` /
    :func:`gate_results`.
    """

    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"gnucap stdout is not UTF-8 text: {exc}") from exc
    lines = text.splitlines()
    header_idx = _find_table_header(lines, ("#Freq", "vm(out)", "vp(out)"))
    rows = _read_table_rows(lines, header_idx, field_count=3, what="AC")
    freqs: list[float] = []
    mags: list[float] = []
    phases: list[float] = []
    for row in rows:
        freq = parse_engineering_number(row[0])
        mag = parse_engineering_number(row[1])
        phase = parse_engineering_number(row[2])
        if mag < 0.0:
            raise ValueError(f"gnucap AC magnitude is negative at {freq!r}")
        if not -180.0 <= phase <= 180.0:
            raise ValueError(f"gnucap AC phase is outside [-180, 180] at {freq!r}")
        if freqs and freq <= freqs[-1]:
            raise ValueError(
                f"gnucap AC frequency is not strictly increasing at {freq!r}"
            )
        freqs.append(freq)
        mags.append(mag)
        phases.append(phase)
    if not freqs:
        raise ValueError("gnucap AC table has no data points")
    return GnucapAcTrace(
        freqs_hz=tuple(freqs), mags=tuple(mags), phases_deg=tuple(phases)
    )


def parse_gnucap_stdout_tran(data: bytes) -> GnucapTranTrace:
    """Parse the ``print tran v(out)`` table from GnuCAP stdout.

    The table header is ``#Time  v(out)``; each row is
    ``<time> <v(out)>`` with engineering suffixes. Raises
    ``ValueError`` on a missing header, an empty table, a non-finite
    value, or a non-increasing time. The trace is returned unmodified;
    gating happens in :func:`analyse_tran` / :func:`gate_results`.
    """

    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"gnucap stdout is not UTF-8 text: {exc}") from exc
    lines = text.splitlines()
    header_idx = _find_table_header(lines, ("#Time", "v(out)"))
    rows = _read_table_rows(lines, header_idx, field_count=2, what="tran")
    times: list[float] = []
    volts: list[float] = []
    for row in rows:
        t = parse_engineering_number(row[0])
        v = parse_engineering_number(row[1])
        if times and t <= times[-1]:
            raise ValueError(f"gnucap tran time is not strictly increasing at {t!r}")
        times.append(t)
        volts.append(v)
    if not times:
        raise ValueError("gnucap tran table has no data points")
    return GnucapTranTrace(times_s=tuple(times), voltages_v=tuple(volts))


@dataclass(frozen=True, slots=True)
class GnucapAcAnalysis:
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
class GnucapTranAnalysis:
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
class GnucapAnalysis:
    """The combined AC + transient analysis of one GnucapProbe run."""

    ac: GnucapAcAnalysis
    tran: GnucapTranAnalysis


def analyse_ac(trace: GnucapAcTrace) -> GnucapAcAnalysis:
    """Compare an AC sweep against the exact RC transfer function."""

    phases_rad = trace.phases_rad()
    worst_mag = 0.0
    worst_mag_freq = trace.freqs_hz[0]
    worst_ph = 0.0
    worst_ph_freq = trace.freqs_hz[0]
    for freq, mag, phase in zip(trace.freqs_hz, trace.mags, phases_rad):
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
    nearest_mag = trace.mags[nearest_idx]
    nearest_exact = ac_magnitude_exact(nearest_freq)
    return GnucapAcAnalysis(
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
            trace.mags[i + 1] <= trace.mags[i] for i in range(len(trace.mags) - 1)
        ),
    )


def analyse_tran(trace: GnucapTranTrace) -> GnucapTranAnalysis:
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
    return GnucapTranAnalysis(
        sample_count=trace.sample_count,
        t_start_s=trace.times_s[0],
        t_end_s=trace.times_s[-1],
        target_times_us=TRAN_TARGET_TIMES_US,
        target_values_v=tuple(values),
        target_exact_v=tuple(exacts),
        target_rel_errors=tuple(errors),
        worst_rel_error=max(errors),
    )


def analyse_traces(ac: GnucapAcTrace, tran: GnucapTranTrace) -> GnucapAnalysis:
    """Analyse one AC trace and one transient trace together."""

    return GnucapAnalysis(ac=analyse_ac(ac), tran=analyse_tran(tran))


def gate_results(analysis: GnucapAnalysis) -> dict[str, bool]:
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
        "tran_point_count_is_501": tran.sample_count == EXPECTED_TRAN_POINT_COUNT,
        "tran_covers_0_to_50us": (
            tran.t_start_s == 0.0 and abs(tran.t_end_s - TRAN_STOP_US * 1e-6) <= 1e-12
        ),
        "tran_step_within_1e-3": tran.worst_rel_error <= GATE_TRAN_MAX_REL_ERROR,
    }


def assess_gnucap_run(run: dict[str, Any]) -> GnucapRunAssessment:
    """Validate a run record and recompute its gates from its numbers.

    The recorded ``all_gates_pass`` flag, the ``gate_results``
    entries, and the recorded relative errors are never trusted on
    their own: the relative errors are recomputed from the recorded
    quantities against the predeclared RC truth, the recorded
    nearest-fc relative error must agree with that recomputation,
    the gates are recomputed from those, and the assessment's
    ``all_gates_pass`` is true only when the recomputation passes,
    the recorded flag is true, and the recorded gate entries agree.
    A tampered record therefore assesses as failed, never as passed.
    A structurally missing or mistyped record raises ``ValueError``.
    """

    try:
        results = run["results"]
        gate_results_record = run["gate_results"]
        raw = GnucapRunAssessment.model_validate(
            {
                "schema": run["schema"],
                "gnucap_version": run["gnucap_version"],
                "ac_point_count": run["ac_point_count"],
                "ac_worst_rel_mag_error": results["ac_worst_rel_mag_error"],
                "ac_worst_phase_error_rad": results["ac_worst_phase_error_rad"],
                "ac_nearest_fc_freq_hz": results["ac_nearest_fc_freq_hz"],
                "ac_nearest_fc_mag": results["ac_nearest_fc_mag"],
                "ac_nearest_fc_exact": results["ac_nearest_fc_exact"],
                "ac_nearest_fc_rel_error": results["ac_nearest_fc_rel_error"],
                "tran_point_count": run["tran_point_count"],
                "tran_worst_rel_error": results["tran_worst_rel_error"],
                "stdout_sha256": run["stdout_sha256"],
                "stdout_bytes": run["stdout_bytes"],
                "return_code": results["return_code"],
                "solver_success": results["solver_success"],
                "all_gates_pass": run["all_gates_pass"],
            }
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"gnucap run record is missing or invalid: {exc}") from exc
    recomputed_rel = {
        "ac_nearest_fc_rel_error": rel_err(
            raw.ac_nearest_fc_mag, raw.ac_nearest_fc_exact
        ),
    }
    # The recorded nearest-fc relative error is recomputable from the
    # recorded magnitude and exact value, so it must agree with the
    # recomputation: a record whose stored error disagrees with its
    # own quantities is tampered, even if the recomputed error itself
    # would pass the gate.
    rel_error_matches = math.isclose(
        raw.ac_nearest_fc_rel_error,
        recomputed_rel["ac_nearest_fc_rel_error"],
        rel_tol=1e-9,
        abs_tol=1e-18,
    )
    # The worst-error figures cannot be recomputed from the record
    # alone (the record stores only the maxima, not the sweep), so
    # they are carried as recorded -- but the gates that depend on
    # them are only trusted together with the recomputable
    # nearest-fc check, the recorded gate entries, and the
    # monotonic/coverage/count flags.
    recomputed_gates = {
        "ac_point_count_is_41": raw.ac_point_count == EXPECTED_AC_POINT_COUNT,
        "ac_mag_within_1e-6": raw.ac_worst_rel_mag_error <= GATE_AC_MAX_REL_ERROR,
        "ac_phase_within_1e-6_rad": (
            raw.ac_worst_phase_error_rad <= GATE_AC_MAX_PHASE_ERROR_RAD
        ),
        "ac_nearest_fc_within_1e-6": (
            recomputed_rel["ac_nearest_fc_rel_error"] <= GATE_AC_MAX_REL_ERROR
        ),
        "tran_point_count_is_501": raw.tran_point_count == EXPECTED_TRAN_POINT_COUNT,
        "tran_step_within_1e-3": raw.tran_worst_rel_error <= GATE_TRAN_MAX_REL_ERROR,
    }
    entries_agree = all(
        gate_results_record.get(key) == value for key, value in recomputed_gates.items()
    )
    truth_ok = (
        raw.gnucap_version == GNUCAP_VERSION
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
        and rel_error_matches
        and entries_agree
        and gate_results_record.get("ac_mag_monotonic_decreasing") is True
        and gate_results_record.get("tran_covers_0_to_50us") is True
        and all(recomputed_gates.values())
    )
    return GnucapRunAssessment.model_validate(
        {
            "schema": run["schema"],
            "gnucap_version": raw.gnucap_version,
            "ac_point_count": raw.ac_point_count,
            "ac_worst_rel_mag_error": raw.ac_worst_rel_mag_error,
            "ac_worst_phase_error_rad": raw.ac_worst_phase_error_rad,
            "ac_nearest_fc_freq_hz": raw.ac_nearest_fc_freq_hz,
            "ac_nearest_fc_mag": raw.ac_nearest_fc_mag,
            "ac_nearest_fc_exact": raw.ac_nearest_fc_exact,
            "ac_nearest_fc_rel_error": recomputed_rel["ac_nearest_fc_rel_error"],
            "tran_point_count": raw.tran_point_count,
            "tran_worst_rel_error": raw.tran_worst_rel_error,
            "stdout_sha256": raw.stdout_sha256,
            "stdout_bytes": raw.stdout_bytes,
            "return_code": raw.return_code,
            "solver_success": raw.solver_success,
            "all_gates_pass": passes,
        }
    )


_VERSION_RE = re.compile(rb"main version:\s*(.+)")

# The version probe runs ``gnucap --version``: there is no ``--version``
# flag (``--<command>`` executes an interactive command, and ``version``
# is not one, so the binary prints the sign-on banner and then
# ``version`` / ``^ ? what's this?`` to stdout and exits 0 on EOF).
# The version is the ``main version:`` banner line, which is the
# ``PATCHLEVEL`` of the pinned tree.
_VERSION_LINE = f"main version: {GNUCAP_VERSION}"


def _locate_gnucap(explicit: str | None = None) -> str | None:
    """Locate the ``gnucap`` executable without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_GNUCAP`` (a path or a ``PATH`` name),
    ``gnucap`` on ``PATH``, then the repository ``.tools`` tree and
    every ``$HOME/.cache/textlayout-*`` directory. Returns the path
    string, or ``None`` when nothing is located. The installed binary
    is a real ELF (not a launcher script) and carries a
    ``$ORIGIN/../lib`` rpath to its own ``libgnucap.so``, so no
    environment variable is needed to run it.
    """

    for value in (
        explicit,
        os.environ.get(GNUCAP_ENV_VAR) if explicit is None else None,
    ):
        if not value:
            continue
        candidate = Path(value).expanduser()
        if candidate.is_file():
            return str(candidate)
        if candidate.is_dir():
            # An install-prefix directory: the isolated install lays
            # out as $PREFIX/bin/gnucap.
            for sub in (
                "bin/gnucap",
                "bin/gnucap.exe",
                "gnucap",
                "gnucap.exe",
            ):
                sub_candidate = candidate / sub
                if sub_candidate.is_file() and os.access(sub_candidate, os.X_OK):
                    return str(sub_candidate)
            return None
        resolved = shutil.which(value)
        if resolved:
            return resolved
        return None
    resolved = shutil.which("gnucap")
    if resolved:
        return resolved
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for pattern in (
            "gnucap",
            "*/gnucap",
            "*/bin/gnucap",
            "*/*/gnucap",
        ):
            for candidate in sorted(root.glob(pattern)):
                try:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return str(candidate)
                except OSError:
                    continue
    return None


def discover_gnucap(explicit: str | None = None) -> str | None:
    """Return the discovered ``gnucap`` path, or ``None``.

    Discovery never installs, downloads, or executes a GnuCAP workload.
    """

    try:
        return _locate_gnucap(explicit)
    except (OSError, ValueError):
        return None


def gnucap_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered binary, or None.

    GnuCAP has no ``--version`` flag: ``gnucap --version`` prints the
    sign-on banner (``main version: pulse_evt 2026.12.03``) and then
    reports the unknown ``version`` command before exiting 0 on EOF.
    The version is the ``main version:`` banner line.
    """

    executable = discover_gnucap(explicit)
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
    match = _VERSION_RE.search(
        (completed.stdout or "").encode("utf-8", "ignore")
        + (completed.stderr or "").encode("utf-8", "ignore")
    )
    if match is None:
        return None
    return match.group(1).decode("utf-8", "ignore").strip()


def gnucap_available(explicit: str | None = None) -> bool:
    """True only when the pinned GnuCAP build is discoverable."""

    if discover_gnucap(explicit) is None:
        return False
    return gnucap_version(explicit) == GNUCAP_VERSION


class GnucapAdapter:
    """Typed adapter for the pinned ``gnucap`` build."""

    name = "gnucap"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_gnucap(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return gnucap_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed series-RC low-pass smoke-case input; no GnuCAP run here.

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
                solver="gnucap",
                readiness_level=0,
                reason=f"gnucap probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="gnucap",
                readiness_level=0,
                reason=f"gnucap probe preparation failed: {exc}",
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
            solver="gnucap",
            readiness_level=2,
            reason="gnucap series-RC low-pass probe input prepared; no gnucap run.",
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
        """Run the pinned ``gnucap`` on the prepared netlist and parse its stdout tables."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="gnucap",
                readiness_level=prepared.readiness_level,
                reason="Prepared gnucap run has no output directory.",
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
            inputs = GnucapInput.model_validate_json(input_path.read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="gnucap",
                readiness_level=prepared.readiness_level,
                reason=f"gnucap probe input is missing or invalid: {exc}",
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
        exe = discover_gnucap(executable)
        if exe is not None:
            exe = str(Path(exe).absolute())
        if exe is None or not gnucap_available(exe):
            return SimulationResult(
                status="skipped",
                solver="gnucap",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned GnuCAP pulse_evt 2026.12.03 is not installed; "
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
        stdout_path = out / STDOUT_FILE
        stderr_path = out / STDERR_FILE
        record_path = out / RUN_RECORD_FILE
        # A re-run must never inherit the previous run's output: remove
        # any stale stdout/stderr and run record before launching, so a
        # zero-exit launch that prints nothing is reported as failed
        # instead of re-promoting the old tables.
        for stale in (stdout_path, stderr_path, record_path):
            try:
                stale.unlink()
            except FileNotFoundError:
                pass
        started = time.perf_counter()
        try:
            execution = run_subprocess(
                [exe, "--acs", "-b", str(netlist_path)],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="gnucap",
            )
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="gnucap",
                readiness_level=prepared.readiness_level,
                reason="gnucap timed out; partial output retained in gnucap logs.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=(exe, "--acs", "-b", str(netlist_path)),
            )
        runtime = time.perf_counter() - started
        artifacts["stdout"] = str(execution.stdout_path)
        artifacts["stderr"] = str(execution.stderr_path)
        if execution.returncode != 0:
            return SimulationResult(
                status="failed",
                solver="gnucap",
                readiness_level=prepared.readiness_level,
                reason=(
                    f"gnucap exited with return code {execution.returncode}; "
                    "see gnucap.stdout.txt / gnucap.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=GNUCAP_VERSION,
            )
        try:
            require_artifact(stdout_path, "gnucap stdout output")
            stdout_bytes = stdout_path.read_bytes()
            ac_trace = parse_gnucap_stdout_ac(stdout_bytes)
            tran_trace = parse_gnucap_stdout_tran(stdout_bytes)
            analysis = analyse_traces(ac_trace, tran_trace)
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="gnucap",
                readiness_level=prepared.readiness_level,
                reason=f"gnucap output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=GNUCAP_VERSION,
            )
        gates = gate_results(analysis)
        all_pass = all(gates.values())
        ac = analysis.ac
        tran = analysis.tran
        binary_sha256 = hashlib.sha256(Path(exe).read_bytes()).hexdigest()
        record = {
            "schema": "textlayout.gnucap-probe-run.v1",
            "engine": (
                f"GnuCAP {GNUCAP_VERSION} GnucapProbe: series RC low-pass "
                "(R 1 kOhm, C 10 nF, RC 10 us, fc 15915.494309189533 Hz), "
                "1 V AC source, .ac dec 10 100 1e6 (41 points) plus the "
                "unit-step response .tran 0 50u 0.1u (1 ps pulse "
                "edges, 501 points on the uniform strobe grid); |H(f)| "
                "and phase (degrees, from .print ac vm(out) vp(out)) "
                "compared against the exact H(f) = 1/(1 + j*f/fc), the "
                "step response (interpolated at 10/20/30/40/50 us) "
                "against Vout(t) = 1 - exp(-t/RC)"
            ),
            "producer": "textlayout.solvers.gnucap_adapter.GnucapAdapter.execute",
            "gnucap_version": GNUCAP_VERSION,
            "gnucap_commit": GNUCAP_COMMIT,
            "gnucap_tarball_sha256": GNUCAP_TARBALL_SHA256,
            "gnucap_binary_sha256": binary_sha256,
            "gnucap_binary": exe,
            "gnucap_binary_file": exe,
            "component_name": COMPONENT_NAME,
            "netlist_file": NETLIST_FILE,
            "stdout_file": STDOUT_FILE,
            "netlist_sha256": hashlib.sha256(netlist_path.read_bytes()).hexdigest(),
            "stdout_sha256": hashlib.sha256(stdout_bytes).hexdigest(),
            "stdout_bytes": len(stdout_bytes),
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
                "return_code": execution.returncode,
                "solver_success": execution.returncode == 0,
                "runtime_seconds": runtime,
            },
            "gates": {
                "ac_max_rel_error": GATE_AC_MAX_REL_ERROR,
                "ac_max_phase_error_rad": GATE_AC_MAX_PHASE_ERROR_RAD,
                "tran_max_rel_error": GATE_TRAN_MAX_REL_ERROR,
                "note": (
                    "observed errors on the pinned build on Linux are "
                    "~1.0e-08 (AC magnitude) and ~5.0e-09 rad (AC phase) "
                    "and ~4.8e-06 (transient step response); the gates "
                    "sit far above observation while still rejecting a "
                    "wrong circuit, case, or install. The AC residual "
                    "is GnuCAP's own solve accuracy at numdgt=15, not "
                    "print rounding (the default numdgt=5 would cap "
                    "the AC agreement at ~4e-5)."
                ),
            },
            "gate_results": gates,
            "all_gates_pass": all_pass,
            "input_file_hashes": {
                INPUT_FILE: hashlib.sha256(
                    Path(artifacts["input"]).read_bytes()
                ).hexdigest(),
                NETLIST_FILE: hashlib.sha256(netlist_path.read_bytes()).hexdigest(),
            },
            "output_file_hashes": {
                STDOUT_FILE: hashlib.sha256(stdout_bytes).hexdigest(),
            },
        }
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        artifacts["run_record"] = str(record_path)
        artifacts["output_stdout"] = str(stdout_path)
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
            "stdout_sha256": hashlib.sha256(stdout_bytes).hexdigest(),
            "stdout_bytes": len(stdout_bytes),
            "all_gates_pass": all_pass,
        }
        return SimulationResult(
            status="executed",
            solver="gnucap",
            readiness_level=4 if all_pass else 3,
            reason=(
                "GnuCAP pulse_evt 2026.12.03 series-RC low-pass probe executed; the AC "
                "transfer function and the transient step response agree "
                "with the predeclared exact RC values within the gates."
                if all_pass
                else "GnuCAP pulse_evt 2026.12.03 series-RC low-pass probe executed; a gate failed."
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
                    "DC sweep, noise, distortion, Monte Carlo, Verilog-A "
                    "device load, plugin (.so) model, GUI, or full-toolkit "
                    "claim."
                ),
            ),
            command=execution.command,
            return_code=execution.returncode,
            runtime_seconds=runtime,
            solver_version=f"GnuCAP {GNUCAP_VERSION}",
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

    def parse(self, output: Path) -> GnucapRunAssessment:
        """Read a ``gnucap_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"gnucap run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise TypeError("gnucap run record is not a JSON object")
        return assess_gnucap_run(record)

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
            solver=f"GnuCAP {GNUCAP_VERSION}",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [result.artifacts["netlist"]] if "netlist" in result.artifacts else []
            ),
            output_files=(
                [result.artifacts["output_stdout"]]
                if "output_stdout" in result.artifacts
                else []
            ),
            parser="textlayout.solvers.gnucap_adapter.GnucapAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        The mutable ``all_gates_pass`` summary flag is never trusted on
        its own: verification also requires an in-tolerance target
        comparison and a ``QuantityEvidence`` that the shared evidence
        contract accepts -- which in turn requires a finite extracted
        magnitude and existing non-empty solver output on disk. Deleting
        the stdout output after execution therefore un-verifies the run.
        """

        if result.solver != "gnucap" or result.status != "executed":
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

        The claim is explicit: the pinned ``GnuCAP`` build
        (``pulse_evt 2026.12.03``, commit
        ``dc8103a79e73a8f9507a100f24bd807b4cb5d77e``) series-RC
        low-pass probe (1 kOhm, 10 nF, ``.ac dec 10 100 1e6`` plus
        the unit-step ``.tran 0 50u 0.1u``) produces an AC transfer
        function and a step response that agree with the predeclared
        exact RC values within the stated gates. No JJ transient, DC
        sweep, noise, distortion, Monte Carlo, Verilog-A device load,
        plugin (``.so``) model, GUI, or full-toolkit claim is implied.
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
            "schema": "textlayout.gnucap-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "gnucap",
            "required_gnucap_version": GNUCAP_VERSION,
            "gnucap_version": GNUCAP_VERSION,
            "gnucap_commit": GNUCAP_COMMIT,
            "gnucap_tarball_sha256": GNUCAP_TARBALL_SHA256,
            "source_pin": GNUCAP_COMMIT,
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
            "parser": "textlayout.solvers.gnucap_adapter.GnucapAdapter.parse",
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
    "EXPECTED_TRAN_POINT_COUNT",
    "GATE_AC_MAX_PHASE_ERROR_RAD",
    "GATE_AC_MAX_REL_ERROR",
    "GATE_AC_TOLERANCE_PCT",
    "GATE_TRAN_MAX_REL_ERROR",
    "GATE_TRAN_TOLERANCE_PCT",
    "GNUCAP_BINARY_BYTES",
    "GNUCAP_BINARY_SHA256",
    "GNUCAP_CACHE_DIRNAME",
    "GNUCAP_COMMIT",
    "GNUCAP_COMMIT_DATE",
    "GNUCAP_ENV_VAR",
    "GNUCAP_HOMEPAGE",
    "GNUCAP_LIB_BYTES",
    "GNUCAP_LIB_SHA256",
    "GNUCAP_LICENSE",
    "GNUCAP_MIRROR",
    "GNUCAP_SAVANNAH",
    "GNUCAP_SOURCE",
    "GNUCAP_TARBALL_BYTES",
    "GNUCAP_TARBALL_SHA256",
    "GNUCAP_TARBALL_URL",
    "GNUCAP_VERSION",
    "INPUT_FILE",
    "NETLIST_FILE",
    "RUN_RECORD_FILE",
    "RC_SECONDS",
    "RESISTANCE_OHM",
    "STDERR_FILE",
    "STDOUT_FILE",
    "TRAN_START_US",
    "TRAN_STEP_US",
    "TRAN_STOP_US",
    "TRAN_TARGET_TIMES_US",
    "GnucapAcAnalysis",
    "GnucapAcTrace",
    "GnucapAdapter",
    "GnucapAnalysis",
    "GnucapInput",
    "GnucapRunAssessment",
    "GnucapTranAnalysis",
    "GnucapTranTrace",
    "ac_magnitude_exact",
    "ac_phase_exact_rad",
    "analyse_ac",
    "analyse_traces",
    "analyse_tran",
    "assess_gnucap_run",
    "default_input",
    "discover_gnucap",
    "gate_results",
    "gnucap_available",
    "gnucap_version",
    "parse_engineering_number",
    "parse_gnucap_stdout_ac",
    "parse_gnucap_stdout_tran",
    "rel_err",
    "tran_step_exact",
]
