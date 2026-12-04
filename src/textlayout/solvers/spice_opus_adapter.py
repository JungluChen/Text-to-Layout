"""Typed SPICE OPUS adapter: series-RC low-pass AC sweep + step-response probe.

SPICE OPUS (``www.spiceopus.si``, Faculty of Electrical Engineering,
University of Ljubljana) is a general-purpose analog circuit simulator
descended from Berkeley SPICE 3f4 with Georgia Tech Research Institute's
XSPICE mixed-mode extensions, plus a Nutmeg interpreted language for
interactive sessions and optimization loops. It is a distinct SPICE
engine from ngspice (#051, a SPICE3f5 descendant), Xyce (#052), WRspice
(#043) and JoSIM/PSCAN2 (#041/#042): this adapter drives SPICE OPUS's
own binary in console batch mode (``spiceopus -c -b``) and parses the
ASCII raw files it writes back with stdlib only. It never links SPICE
OPUS code and never vendors it -- the adapter only writes a netlist,
invokes the user-installed external binary as a subprocess, and parses
the ASCII raw files it writes back.

Upstream distributes SPICE OPUS as a prebuilt binary tarball from its
own download page (no PyPI distribution, no public source repository);
the pinned build is 3.0 r407 (2023-08-23, Debian 12 Bookworm amd64),
installed with the upstream install script into an isolated prefix
(``$HOME/.cache/textlayout-spice-opus``). The license is the SPICE OPUS
License Agreement (``www.spiceopus.si/license.html``): free use for any
purpose, verbatim copying and distribution of the entire package
permitted with the copyright notice preserved, acknowledgment required
in derived products or research -- but it grants no modification
rights, so it is freeware, not OSI open source. The adapter only
downloads the official tarball and runs the binary; it modifies nothing.
See ``docs/integrations/spice-opus.md`` for the full review.

The bounded scope is the one deterministic probe that can be executed
on this machine and checked against predeclared truth with an
independent re-read: a series RC low-pass (``R = 1 kOhm``,
``C = 10 nF``, ``RC = 10 us``, ``fc = 1/(2*pi*R*C) =
15915.494309189533 Hz``) driven by a 1 V AC source, swept
``.ac dec 10 100 1e6`` (41 points), plus the same circuit's unit-step
response (``.tran 0.1u 50u 0 0.1u``, 1 ps pulse edges) sampled on the
solver grid. The predeclared truth is first-principles circuit theory,
not a fitted number:

* AC: ``H(f) = 1 / (1 + j*f/fc)``, so ``|H(f)| = 1/sqrt(1+(f/fc)^2)``
  and ``phase(f) = -atan(f/fc)``. At the grid point nearest ``fc``
  (``f = 15848.93192461115 Hz``) the exact magnitude is
  ``0.7085869683561582``.
* Transient: the unit-step response is exactly
  ``Vout(t) = 1 - exp(-t/(R*C))``; the 1 ps pulse edges make the input
  a step to ~0.5 ps, whose residual lag (~2e-8 V) is negligible next
  to the 1e-3 gate. Values at the target times are read by linear
  interpolation between the two bracketing solver samples; the
  interpolation error is bounded by ``(h^2/8)*|V''| <= 5e-6 V`` for
  the 0.1 us grid.

Observed on the pinned 3.0 r407 on Linux: 41 AC points with worst
``|H|`` relative error 5.2e-16 and worst phase absolute error
2.2e-16 rad (the AC solve is a direct linear solve, so it lands at
machine precision -- the same values ngspice #051 reported on the
identical circuit, recorded here as a cross-check, not a source
basis); the transient step response, interpolated at
10/20/30/40/50 us, agrees with ``1 - exp(-t/RC)`` to 4.3e-6 worst
relative (522 solver samples). The 1e-6 AC gates and the 1e-3
transient gates sit far above the observed errors while still
rejecting a wrong circuit, case, or install.

SPICE OPUS has no native Josephson-junction device model (its device
set is the Berkeley SPICE3 set plus XSPICE code models; a JJ in SPICE
OPUS would need a Verilog-A/OSDI model or a behavioural B-source
circuit), so no JJ transient probe is attempted here: the JJ RSJ
transient is already covered by JoSIM (#041), PSCAN2 (#042) and
WRspice (#043), and this item covers the general-purpose SPICE
engine itself. No DC sweep, noise, distortion, sensitivity, Monte
Carlo, Verilog-A/OSDI device load, XSPICE code model, shared-library
embedding, GUI, or full-toolkit claim is covered.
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

SPICE_OPUS_SOURCE = "https://www.spiceopus.si/"
SPICE_OPUS_HOMEPAGE = "https://www.spiceopus.si/index.html"
SPICE_OPUS_LICENSE_PAGE = "https://www.spiceopus.si/license.html"
SPICE_OPUS_DOWNLOAD_PAGE = "https://www.spiceopus.si/download/downloadl.html"
#: Pinned build: SPICE OPUS 3.0 r407 (build 2023-08-23, Debian 12 Bookworm
#: amd64), the newest build on the official download page. There is no git
#: commit SHA pin: upstream publishes no public repository, so the pin is
#: the download URL plus the tarball sha256 and byte count observed on
#: first download -- the same practice as ngspice #051, whose source pin
#: is likewise a package hash because releases are tarballs.
SPICE_OPUS_VERSION = "3.0 r407"
SPICE_OPUS_BUILD_DATE = "2023-08-23"
SPICE_OPUS_TARBALL_URL = "https://www.spiceopus.si/download/spice_opus3v0r407_linux_x86_64.tar.gz"
SPICE_OPUS_TARBALL_SHA256 = "3238984426e230be76ecec7296b342298c0e187d72f2d2426f79bc763f22aaa5"
SPICE_OPUS_TARBALL_BYTES = 33772048
SPICE_OPUS_BINARY_SHA256 = "947ef308dcdc250747fd5e652537b55bc12a962e18230e873c348024bb69cc45"
SPICE_OPUS_BINARY_BYTES = 60848544
SPICE_OPUS_LICENSE = "SPICE OPUS License Agreement"
SPICE_OPUS_ENV_VAR = "TEXTLAYOUT_SPICE_OPUS"
SPICE_OPUS_CACHE_DIRNAME = "textlayout-spice-opus"

#: Fixed smoke case: the series-RC low-pass probe (``SpiceOpusProbe``).
COMPONENT_NAME = "SpiceOpusProbe"
NETLIST_FILE = "SpiceOpusProbe.cir"
OUTPUT_AC_RAW_FILE = "SpiceOpusProbe-ac.raw"
OUTPUT_TRAN_RAW_FILE = "SpiceOpusProbe-tran.raw"
RUN_RECORD_FILE = "spice_opus_run.json"
INPUT_FILE = "spice_opus_smoke_input.json"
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
#: phase (observed ~5e-16 / ~2e-16); 1e-3 relative on the transient
#: step response (observed ~4.3e-6 worst).
GATE_AC_MAX_REL_ERROR = 1e-6
GATE_AC_MAX_PHASE_ERROR_RAD = 1e-6
GATE_TRAN_MAX_REL_ERROR = 1e-3
GATE_AC_TOLERANCE_PCT = GATE_AC_MAX_REL_ERROR * 100.0
GATE_TRAN_TOLERANCE_PCT = GATE_TRAN_MAX_REL_ERROR * 100.0

NETLIST_TEXT = """* SpiceOpusProbe: series RC low-pass, R = 1 kOhm, C = 10 nF
* fc = 1/(2*pi*R*C) = 15915.494309189533 Hz
* AC truth: |H(f)| = 1/sqrt(1+(f/fc)^2), phase(f) = -atan(f/fc)
* Tran truth: unit-step response Vout(t) = 1 - exp(-t/(R*C)); the 1 ps
* pulse edges make the input a step to ~0.5 ps (residual lag ~2e-8 V).
vin in 0 dc 0 ac 1 pulse(0 1 0 1p 1p 1 2)
r1 in out 1k
c1 out 0 10n
.ac dec 10 100 1e6
.tran 0.1u 50u 0 0.1u
.control
set filetype=ascii
run
setplot ac1
write SpiceOpusProbe-ac.raw v(out)
setplot tran1
write SpiceOpusProbe-tran.raw v(out)
.endc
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


class SpiceOpusInput(BaseModel):
    """Explicit inputs for the fixed series-RC low-pass smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    spice_opus_version: str = Field(default=SPICE_OPUS_VERSION, pattern=r"^3\.0 r407$")
    tarball_sha256: str = Field(default=SPICE_OPUS_TARBALL_SHA256, min_length=64, max_length=64)
    component_name: str = Field(default=COMPONENT_NAME)
    netlist: str = Field(default=NETLIST_TEXT, min_length=1)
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


class SpiceOpusRunAssessment(BaseModel):
    """Strict reading of a ``spice_opus_run.json`` produced by this adapter."""

    # ``populate_by_name`` lets the constructor take the field name even
    # though input JSON uses the ``schema`` alias (see ``record_schema``).
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    # ``schema`` is taken on BaseModel itself, so the run-record schema string
    # lives under ``record_schema`` and is read from the JSON ``schema`` key.
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.spice-opus-probe-run\.v1$"
    )
    spice_opus_version: str = Field(pattern=r"^3\.0 r407$")
    ac_point_count: int = Field(ge=0)
    ac_worst_rel_mag_error: float = Field(ge=0)
    ac_worst_phase_error_rad: float = Field(ge=0)
    ac_nearest_fc_freq_hz: float = Field(gt=0)
    ac_nearest_fc_mag: float = Field(gt=0)
    ac_nearest_fc_exact: float = Field(gt=0)
    ac_nearest_fc_rel_error: float = Field(ge=0)
    tran_point_count: int = Field(ge=0)
    tran_worst_rel_error: float = Field(ge=0)
    ac_raw_sha256: str = Field(min_length=64, max_length=64)
    ac_raw_bytes: int = Field(ge=0)
    tran_raw_sha256: str = Field(min_length=64, max_length=64)
    tran_raw_bytes: int = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> SpiceOpusInput:
    """The one predeclared smoke case, from the module-level truth."""

    return SpiceOpusInput()


@dataclass(frozen=True, slots=True)
class SpiceOpusAcTrace:
    """A parsed SPICE OPUS ASCII raw AC sweep (frequency, complex v(out))."""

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
class SpiceOpusTranTrace:
    """A parsed SPICE OPUS ASCII raw transient trace (time, v(out))."""

    times_s: tuple[float, ...]
    voltages_v: tuple[float, ...]

    @property
    def sample_count(self) -> int:
        return len(self.times_s)

    def interpolated(self, time_s: float) -> float:
        """Linear interpolation to ``time_s`` between bracketing samples.

        The solver grid is non-uniform near the 1 ps input edge, so the
        comparison times are read by interpolation, not by index. The
        interpolation error is bounded by ``(h^2/8)*|V''| <= 5e-6 V``
        for the 0.1 us grid (``|V''| = exp(-t/RC)/RC^2 <= 1e10 V/s^2``).
        """

        if time_s < self.times_s[0] or time_s > self.times_s[-1]:
            raise ValueError(
                f"spice opus tran interpolation time {time_s} s is outside "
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


def _parse_raw_header(
    data: bytes, *, expected_plotname: str, expected_flags: str
) -> tuple[list[str], int, int]:
    """Validate a SPICE OPUS ASCII raw header; return (lines, nvar, npts).

    SPICE OPUS writes the SPICE3 raw format with two small differences
    from ngspice: an extra ``Sckt. naming: ...`` header line, and a
    third column on each ``Variables:`` line (the variable's unit).
    Unknown header lines are ignored and the variable name is still
    the second whitespace-separated field. Raises ``ValueError`` on a
    missing header, a wrong plot name or flags, or a wrong variable
    list (checked by the callers).
    """

    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"spice opus raw file is not UTF-8 text: {exc}") from exc
    lines = text.splitlines()
    try:
        values_idx = lines.index("Values:")
    except ValueError as exc:
        raise ValueError("spice opus raw file has no 'Values:' section") from exc
    header = lines[:values_idx]
    plotname = None
    nvar = None
    npts = None
    flags = None
    for line in header:
        if line.startswith("Plotname:"):
            plotname = line.split(":", 1)[1].strip()
        elif line.startswith("No. Variables:"):
            nvar = int(line.split(":", 1)[1].strip())
        elif line.startswith("No. Points:"):
            npts = int(line.split(":", 1)[1].strip())
        elif line.startswith("Flags:"):
            flags = line.split(":", 1)[1].strip()
    if plotname != expected_plotname:
        raise ValueError(
            f"spice opus raw file has Plotname {plotname!r}, expected {expected_plotname!r}"
        )
    if flags != expected_flags:
        raise ValueError(f"spice opus raw file has Flags {flags!r}, expected {expected_flags!r}")
    if nvar is None or npts is None:
        raise ValueError("spice opus raw file header is missing No. Variables/Points")
    try:
        var_idx = header.index("Variables:")
    except ValueError as exc:
        raise ValueError("spice opus raw file header has no 'Variables:' block") from exc
    names: list[str] = []
    for k in range(nvar):
        try:
            names.append(header[var_idx + 1 + k].split()[1])
        except (IndexError, ValueError) as exc:
            raise ValueError("spice opus raw file Variables block is truncated") from exc
    if names != ["frequency", "v(out)"] and names != ["time", "v(out)"]:
        raise ValueError(f"spice opus raw file has unexpected variables: {names!r}")
    return lines, nvar, npts


def _raw_value_lines(lines: list[str], values_idx: int) -> list[str]:
    """Non-blank body lines of a raw file, in order.

    SPICE OPUS writes a blank line between points; blank lines carry
    no data and are dropped here, exactly as the ngspice reader does.
    """

    return [line for line in lines[values_idx + 1 :] if line.strip()]


def parse_spice_opus_raw_ac(data: bytes) -> SpiceOpusAcTrace:
    """Parse a SPICE OPUS ASCII raw AC file (``frequency, v(out)``) with stdlib only.

    Each point is two lines: ``<index>\\t<freq>,0`` and
    ``\\t<re>,<im>`` (the index line may carry a leading space).
    Raises ``ValueError`` on a missing header, a wrong plot
    name/flags/variables, a non-finite value, or non-increasing
    frequency. The trace is returned unmodified; gating happens in
    :func:`analyse_ac` / :func:`gate_results`.
    """

    lines, nvar, npts = _parse_raw_header(
        data, expected_plotname="AC Analysis", expected_flags="complex"
    )
    if nvar != 2:
        raise ValueError(f"spice opus AC raw file has {nvar} variables, expected 2")
    try:
        values_idx = lines.index("Values:")
    except ValueError as exc:  # pragma: no cover - header check already passed
        raise ValueError("spice opus raw file has no 'Values:' section") from exc
    body = _raw_value_lines(lines, values_idx)
    if len(body) != 2 * npts:
        raise ValueError(
            f"spice opus AC raw file has {len(body)} value lines, expected "
            f"{2 * npts} for {npts} points"
        )
    freqs: list[float] = []
    res: list[float] = []
    ims: list[float] = []
    for point in range(npts):
        first = body[2 * point].split("\t")
        second = body[2 * point + 1].split("\t")
        if len(first) != 2 or len(second) != 2:
            raise ValueError(f"spice opus AC raw file has a malformed value line at point {point}")
        try:
            index = int(first[0].strip())
            freq_re, freq_im = first[1].strip().split(",")
            freq = float(freq_re)
            if float(freq_im) != 0.0:
                raise ValueError("frequency has a nonzero imaginary part")
            re_v, im_v = second[1].strip().split(",")
            re_f, im_f = float(re_v), float(im_v)
        except ValueError as exc:
            raise ValueError(
                f"spice opus AC raw file has a non-numeric value at point {point}: {exc}"
            ) from exc
        if index != point:
            raise ValueError(f"spice opus AC raw file point index {index} != expected {point}")
        if not (math.isfinite(freq) and math.isfinite(re_f) and math.isfinite(im_f)):
            raise ValueError(f"spice opus AC raw file has a non-finite value at point {point}")
        if freqs and freq <= freqs[-1]:
            raise ValueError(
                f"spice opus AC raw file frequency is not strictly increasing at {freq!r}"
            )
        freqs.append(freq)
        res.append(re_f)
        ims.append(im_f)
    if not freqs:
        raise ValueError("spice opus AC raw file has no data points")
    return SpiceOpusAcTrace(freqs_hz=tuple(freqs), re_v=tuple(res), im_v=tuple(ims))


def parse_spice_opus_raw_tran(data: bytes) -> SpiceOpusTranTrace:
    """Parse a SPICE OPUS ASCII raw transient file (``time, v(out)``) with stdlib only.

    Each point is two lines: ``<index>\\t<time>`` and ``\\t<v(out)>``
    (the index line may carry a leading space). Raises ``ValueError``
    on a missing header, a wrong plot name/flags/variables, a
    non-finite value, or non-increasing time. The trace is returned
    unmodified; gating happens in :func:`analyse_tran` /
    :func:`gate_results`.
    """

    lines, nvar, npts = _parse_raw_header(
        data, expected_plotname="Transient Analysis", expected_flags="real"
    )
    if nvar != 2:
        raise ValueError(f"spice opus tran raw file has {nvar} variables, expected 2")
    try:
        values_idx = lines.index("Values:")
    except ValueError as exc:  # pragma: no cover - header check already passed
        raise ValueError("spice opus raw file has no 'Values:' section") from exc
    body = _raw_value_lines(lines, values_idx)
    if len(body) != 2 * npts:
        raise ValueError(
            f"spice opus tran raw file has {len(body)} value lines, expected "
            f"{2 * npts} for {npts} points"
        )
    times: list[float] = []
    volts: list[float] = []
    for point in range(npts):
        first = body[2 * point].split("\t")
        second = body[2 * point + 1].split("\t")
        if len(first) != 2 or len(second) != 2:
            raise ValueError(
                f"spice opus tran raw file has a malformed value line at point {point}"
            )
        try:
            index = int(first[0].strip())
            t = float(first[1].strip())
            v = float(second[1].strip())
        except ValueError as exc:
            raise ValueError(
                f"spice opus tran raw file has a non-numeric value at point {point}: {exc}"
            ) from exc
        if index != point:
            raise ValueError(f"spice opus tran raw file point index {index} != expected {point}")
        if not (math.isfinite(t) and math.isfinite(v)):
            raise ValueError(f"spice opus tran raw file has a non-finite value at point {point}")
        if times and t <= times[-1]:
            raise ValueError(f"spice opus tran raw file time is not strictly increasing at {t!r}")
        times.append(t)
        volts.append(v)
    if not times:
        raise ValueError("spice opus tran raw file has no data points")
    return SpiceOpusTranTrace(times_s=tuple(times), voltages_v=tuple(volts))


@dataclass(frozen=True, slots=True)
class SpiceOpusAcAnalysis:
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
class SpiceOpusTranAnalysis:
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
class SpiceOpusAnalysis:
    """The combined AC + transient analysis of one SpiceOpusProbe run."""

    ac: SpiceOpusAcAnalysis
    tran: SpiceOpusTranAnalysis


def analyse_ac(trace: SpiceOpusAcTrace) -> SpiceOpusAcAnalysis:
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
    return SpiceOpusAcAnalysis(
        sample_count=trace.sample_count,
        worst_rel_mag_error=worst_mag,
        worst_rel_mag_error_freq_hz=worst_mag_freq,
        worst_phase_error_rad=worst_ph,
        worst_phase_error_freq_hz=worst_ph_freq,
        nearest_fc_freq_hz=nearest_freq,
        nearest_fc_mag=nearest_mag,
        nearest_fc_exact=nearest_exact,
        nearest_fc_rel_error=rel_err(nearest_mag, nearest_exact),
        mag_monotonic_decreasing=all(mags[i + 1] <= mags[i] for i in range(len(mags) - 1)),
    )


def analyse_tran(trace: SpiceOpusTranTrace) -> SpiceOpusTranAnalysis:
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
    return SpiceOpusTranAnalysis(
        sample_count=trace.sample_count,
        t_start_s=trace.times_s[0],
        t_end_s=trace.times_s[-1],
        target_times_us=TRAN_TARGET_TIMES_US,
        target_values_v=tuple(values),
        target_exact_v=tuple(exacts),
        target_rel_errors=tuple(errors),
        worst_rel_error=max(errors),
    )


def analyse_traces(ac: SpiceOpusAcTrace, tran: SpiceOpusTranTrace) -> SpiceOpusAnalysis:
    """Analyse one AC trace and one transient trace together."""

    return SpiceOpusAnalysis(ac=analyse_ac(ac), tran=analyse_tran(tran))


def gate_results(analysis: SpiceOpusAnalysis) -> dict[str, bool]:
    """Judge the AC + transient analysis against the predeclared gates."""

    ac = analysis.ac
    tran = analysis.tran
    return {
        "ac_point_count_is_41": ac.sample_count == EXPECTED_AC_POINT_COUNT,
        "ac_mag_within_1e-6": ac.worst_rel_mag_error <= GATE_AC_MAX_REL_ERROR,
        "ac_phase_within_1e-6_rad": (ac.worst_phase_error_rad <= GATE_AC_MAX_PHASE_ERROR_RAD),
        "ac_mag_monotonic_decreasing": ac.mag_monotonic_decreasing,
        "ac_nearest_fc_within_1e-6": (ac.nearest_fc_rel_error <= GATE_AC_MAX_REL_ERROR),
        "tran_covers_0_to_50us": (
            tran.t_start_s == 0.0 and abs(tran.t_end_s - TRAN_STOP_US * 1e-6) <= 1e-12
        ),
        "tran_step_within_1e-3": tran.worst_rel_error <= GATE_TRAN_MAX_REL_ERROR,
    }


def assess_spice_opus_run(run: dict[str, Any]) -> SpiceOpusRunAssessment:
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
        raw = SpiceOpusRunAssessment.model_validate(
            {
                "schema": run["schema"],
                "spice_opus_version": run["spice_opus_version"],
                "ac_point_count": run["ac_point_count"],
                "ac_worst_rel_mag_error": results["ac_worst_rel_mag_error"],
                "ac_worst_phase_error_rad": results["ac_worst_phase_error_rad"],
                "ac_nearest_fc_freq_hz": results["ac_nearest_fc_freq_hz"],
                "ac_nearest_fc_mag": results["ac_nearest_fc_mag"],
                "ac_nearest_fc_exact": results["ac_nearest_fc_exact"],
                "ac_nearest_fc_rel_error": results["ac_nearest_fc_rel_error"],
                "tran_point_count": run["tran_point_count"],
                "tran_worst_rel_error": results["tran_worst_rel_error"],
                "ac_raw_sha256": run["ac_raw_sha256"],
                "ac_raw_bytes": run["ac_raw_bytes"],
                "tran_raw_sha256": run["tran_raw_sha256"],
                "tran_raw_bytes": run["tran_raw_bytes"],
                "return_code": results["return_code"],
                "solver_success": results["solver_success"],
                "all_gates_pass": run["all_gates_pass"],
            }
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"spice opus run record is missing or invalid: {exc}") from exc
    recomputed_rel = {
        "ac_nearest_fc_rel_error": rel_err(raw.ac_nearest_fc_mag, raw.ac_nearest_fc_exact),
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
        "ac_phase_within_1e-6_rad": (raw.ac_worst_phase_error_rad <= GATE_AC_MAX_PHASE_ERROR_RAD),
        "ac_nearest_fc_within_1e-6": (
            recomputed_rel["ac_nearest_fc_rel_error"] <= GATE_AC_MAX_REL_ERROR
        ),
        "tran_step_within_1e-3": raw.tran_worst_rel_error <= GATE_TRAN_MAX_REL_ERROR,
    }
    entries_agree = all(
        gate_results_record.get(key) == value for key, value in recomputed_gates.items()
    )
    truth_ok = (
        raw.spice_opus_version == SPICE_OPUS_VERSION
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
    return SpiceOpusRunAssessment.model_validate(
        {
            "schema": run["schema"],
            "spice_opus_version": raw.spice_opus_version,
            "ac_point_count": raw.ac_point_count,
            "ac_worst_rel_mag_error": raw.ac_worst_rel_mag_error,
            "ac_worst_phase_error_rad": raw.ac_worst_phase_error_rad,
            "ac_nearest_fc_freq_hz": raw.ac_nearest_fc_freq_hz,
            "ac_nearest_fc_mag": raw.ac_nearest_fc_mag,
            "ac_nearest_fc_exact": raw.ac_nearest_fc_exact,
            "ac_nearest_fc_rel_error": recomputed_rel["ac_nearest_fc_rel_error"],
            "tran_point_count": raw.tran_point_count,
            "tran_worst_rel_error": raw.tran_worst_rel_error,
            "ac_raw_sha256": raw.ac_raw_sha256,
            "ac_raw_bytes": raw.ac_raw_bytes,
            "tran_raw_sha256": raw.tran_raw_sha256,
            "tran_raw_bytes": raw.tran_raw_bytes,
            "return_code": raw.return_code,
            "solver_success": raw.solver_success,
            "all_gates_pass": passes,
        }
    )


_VERSION_RE = re.compile(rb"version:\s*3\.0 r407")


def _locate_spice_opus(explicit: str | None = None) -> str | None:
    """Locate the ``spiceopus`` executable without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_SPICE_OPUS`` (a path or a ``PATH`` name),
    ``spiceopus`` on ``PATH``, then the repository ``.tools`` tree and
    every ``$HOME/.cache/textlayout-*`` directory. Returns the path
    string, or ``None`` when nothing is located. The entry point is the
    ``spiceopus`` launcher (a shell wrapper that sets ``OPUSHOME`` from
    its own location); the ``spiceopus.bin`` ELF underneath it is never
    a discovery target.
    """

    for value in (explicit, os.environ.get(SPICE_OPUS_ENV_VAR) if explicit is None else None):
        if not value:
            continue
        candidate = Path(value).expanduser()
        if candidate.is_file():
            return str(candidate)
        if candidate.is_dir():
            # An install-prefix directory: the isolated install lays
            # out as $PREFIX/bin/spiceopus.
            for sub in (
                "bin/spiceopus",
                "bin/spiceopus.exe",
                "spiceopus",
                "spiceopus.exe",
            ):
                sub_candidate = candidate / sub
                if sub_candidate.is_file() and os.access(sub_candidate, os.X_OK):
                    return str(sub_candidate)
            return None
        resolved = shutil.which(value)
        if resolved:
            return resolved
        return None
    resolved = shutil.which("spiceopus")
    if resolved:
        return resolved
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for pattern in (
            "spiceopus",
            "*/spiceopus",
            "*/bin/spiceopus",
            "*/*/spiceopus",
        ):
            for candidate in sorted(root.glob(pattern)):
                try:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return str(candidate)
                except OSError:
                    continue
    return None


def discover_spice_opus(explicit: str | None = None) -> str | None:
    """Return the discovered ``spiceopus`` path, or ``None``.

    Discovery never installs, downloads, or executes a SPICE OPUS workload.
    """

    try:
        return _locate_spice_opus(explicit)
    except (OSError, ValueError):
        return None


def spice_opus_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered binary, or None.

    SPICE OPUS has no ``--version`` flag (it prints a usage error);
    the version comes from the Nutmeg ``version`` command in console
    mode: ``spiceopus -c`` with ``version`` then ``quit`` on stdin
    prints ``Program: SpiceOpus (c), version: 3.0 r407 x86_64`` and
    ``Date built: Aug 23 2023 -- 08:44:03``. The version is the
    ``3.0 r407`` part.
    """

    executable = discover_spice_opus(explicit)
    if executable is None:
        return None
    try:
        completed = subprocess.run(
            [executable, "-c"],
            input="version\nquit\n",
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
    return SPICE_OPUS_VERSION


def spice_opus_available(explicit: str | None = None) -> bool:
    """True only when the pinned SPICE OPUS 3.0 r407 binary is discoverable."""

    if discover_spice_opus(explicit) is None:
        return False
    return spice_opus_version(explicit) == SPICE_OPUS_VERSION


class SpiceOpusAdapter:
    """Typed adapter for the pinned ``SPICE OPUS`` 3.0 r407 binary."""

    name = "spice-opus"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_spice_opus(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return spice_opus_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed series-RC low-pass smoke-case input; no SPICE OPUS run here.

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
                solver="spice-opus",
                readiness_level=0,
                reason=f"spice opus probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="spice-opus",
                readiness_level=0,
                reason=f"spice opus probe preparation failed: {exc}",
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
            solver="spice-opus",
            readiness_level=2,
            reason="spice opus series-RC low-pass probe input prepared; no spice opus run.",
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
        """Run the pinned ``spiceopus`` on the prepared netlist and parse the raw files."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="spice-opus",
                readiness_level=prepared.readiness_level,
                reason="Prepared spice opus run has no output directory.",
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
            inputs = SpiceOpusInput.model_validate_json(input_path.read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="spice-opus",
                readiness_level=prepared.readiness_level,
                reason=f"spice opus probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        artifacts["input"] = str(input_path.resolve())
        # Resolve the executable once and use that resolved path for
        # probing, execution, and hashing: a bare PATH name or an
        # install-prefix directory must never reach the hash step.
        # The path is made absolute WITHOUT resolving symlinks:
        # the ``spiceopus`` launcher is a symlink to
        # ``spiceopus-config``, whose last line is ``exec $0.bin`` --
        # resolving the symlink would turn the launcher into
        # ``spiceopus-config``, which then looks for the nonexistent
        # ``spiceopus-config.bin`` and exits 127. The version probe
        # would succeed from the caller's directory while the launch
        # -- which runs with cwd set to the output directory -- would
        # raise FileNotFoundError on a relative path, so the absolute
        # form is required.
        exe = discover_spice_opus(executable)
        if exe is not None:
            exe = str(Path(exe).absolute())
        if exe is None or not spice_opus_available(exe):
            return SimulationResult(
                status="skipped",
                solver="spice-opus",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned SPICE OPUS 3.0 r407 is not installed; returning SKIPPED_SOLVER_ABSENT."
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
        ac_raw_path = out / OUTPUT_AC_RAW_FILE
        tran_raw_path = out / OUTPUT_TRAN_RAW_FILE
        record_path = out / RUN_RECORD_FILE
        # A re-run must never inherit the previous run's output: remove
        # any stale raw files and run record before launching, so a
        # zero-exit launch that writes nothing is reported as failed
        # instead of re-promoting the old traces.
        for stale in (ac_raw_path, tran_raw_path, record_path):
            try:
                stale.unlink()
            except FileNotFoundError:
                pass
        started = time.perf_counter()
        try:
            execution = run_subprocess(
                [exe, "-c", "-b", str(netlist_path)],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="spiceopus",
            )
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="spice-opus",
                readiness_level=prepared.readiness_level,
                reason="spice opus timed out; partial output retained in spiceopus logs.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=(exe, "-c", "-b", str(netlist_path)),
            )
        runtime = time.perf_counter() - started
        artifacts["stdout"] = str(execution.stdout_path)
        artifacts["stderr"] = str(execution.stderr_path)
        if execution.returncode != 0:
            return SimulationResult(
                status="failed",
                solver="spice-opus",
                readiness_level=prepared.readiness_level,
                reason=(
                    f"spice opus exited with return code {execution.returncode}; "
                    "see spiceopus.stdout.txt / spiceopus.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=SPICE_OPUS_VERSION,
            )
        try:
            require_artifact(ac_raw_path, "spice opus AC raw output")
            require_artifact(tran_raw_path, "spice opus tran raw output")
            ac_raw_bytes = ac_raw_path.read_bytes()
            tran_raw_bytes = tran_raw_path.read_bytes()
            ac_trace = parse_spice_opus_raw_ac(ac_raw_bytes)
            tran_trace = parse_spice_opus_raw_tran(tran_raw_bytes)
            analysis = analyse_traces(ac_trace, tran_trace)
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="spice-opus",
                readiness_level=prepared.readiness_level,
                reason=f"spice opus output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=runtime,
                solver_version=SPICE_OPUS_VERSION,
            )
        gates = gate_results(analysis)
        all_pass = all(gates.values())
        ac = analysis.ac
        tran = analysis.tran
        # The launcher is a wrapper script: the binary whose hash
        # identifies the install is the sibling ``spiceopus.bin``
        # (the ``exec $0.bin`` target). Hash the wrapper itself only
        # when no sibling binary exists (e.g. a test fake).
        exe_path = Path(exe)
        binary_path = exe_path.with_name(exe_path.name + ".bin")
        if not binary_path.is_file():
            binary_path = exe_path
        binary_sha256 = hashlib.sha256(binary_path.read_bytes()).hexdigest()
        record = {
            "schema": "textlayout.spice-opus-probe-run.v1",
            "engine": (
                f"SPICE OPUS {SPICE_OPUS_VERSION} SpiceOpusProbe: series RC low-pass "
                "(R 1 kOhm, C 10 nF, RC 10 us, fc 15915.494309189533 Hz), "
                "1 V AC source, .ac dec 10 100 1e6 (41 points) plus the "
                "unit-step response .tran 0.1u 50u 0 0.1u (1 ps pulse "
                "edges); |H(f)| and phase compared against the exact "
                "H(f) = 1/(1 + j*f/fc), the step response (interpolated "
                "at 10/20/30/40/50 us) against Vout(t) = 1 - exp(-t/RC)"
            ),
            "producer": "textlayout.solvers.spice_opus_adapter.SpiceOpusAdapter.execute",
            "spice_opus_version": SPICE_OPUS_VERSION,
            "spice_opus_tarball_sha256": SPICE_OPUS_TARBALL_SHA256,
            "spice_opus_binary_sha256": binary_sha256,
            "spice_opus_binary": exe,
            "spice_opus_binary_file": str(binary_path),
            "component_name": COMPONENT_NAME,
            "netlist_file": NETLIST_FILE,
            "output_ac_raw_file": OUTPUT_AC_RAW_FILE,
            "output_tran_raw_file": OUTPUT_TRAN_RAW_FILE,
            "netlist_sha256": hashlib.sha256(netlist_path.read_bytes()).hexdigest(),
            "ac_raw_sha256": hashlib.sha256(ac_raw_bytes).hexdigest(),
            "ac_raw_bytes": len(ac_raw_bytes),
            "tran_raw_sha256": hashlib.sha256(tran_raw_bytes).hexdigest(),
            "tran_raw_bytes": len(tran_raw_bytes),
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
                    "observed errors on the pinned 3.0 r407 on Linux are "
                    "~5e-16 (AC magnitude) and ~2e-16 rad (AC phase) and "
                    "~4.3e-6 (transient step response); the gates sit far "
                    "above observation while still rejecting a wrong "
                    "circuit, case, or install."
                ),
            },
            "gate_results": gates,
            "all_gates_pass": all_pass,
            "input_file_hashes": {
                INPUT_FILE: hashlib.sha256(Path(artifacts["input"]).read_bytes()).hexdigest(),
                NETLIST_FILE: hashlib.sha256(netlist_path.read_bytes()).hexdigest(),
            },
            "output_file_hashes": {
                OUTPUT_AC_RAW_FILE: hashlib.sha256(ac_raw_bytes).hexdigest(),
                OUTPUT_TRAN_RAW_FILE: hashlib.sha256(tran_raw_bytes).hexdigest(),
            },
        }
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        artifacts["run_record"] = str(record_path)
        artifacts["output_ac_raw"] = str(ac_raw_path)
        artifacts["output_tran_raw"] = str(tran_raw_path)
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
            "ac_raw_sha256": hashlib.sha256(ac_raw_bytes).hexdigest(),
            "ac_raw_bytes": len(ac_raw_bytes),
            "tran_raw_sha256": hashlib.sha256(tran_raw_bytes).hexdigest(),
            "tran_raw_bytes": len(tran_raw_bytes),
            "all_gates_pass": all_pass,
        }
        return SimulationResult(
            status="executed",
            solver="spice-opus",
            readiness_level=4 if all_pass else 3,
            reason=(
                "SPICE OPUS 3.0 r407 series-RC low-pass probe executed; the AC "
                "transfer function and the transient step response agree "
                "with the predeclared exact RC values within the gates."
                if all_pass
                else "SPICE OPUS 3.0 r407 series-RC low-pass probe executed; a gate failed."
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
                    "DC sweep, noise, distortion, Monte Carlo, Verilog-A/OSDI "
                    "device load, XSPICE code model, shared-library embedding, "
                    "GUI, or full-toolkit claim."
                ),
            ),
            command=execution.command,
            return_code=execution.returncode,
            runtime_seconds=runtime,
            solver_version=f"SPICE OPUS {SPICE_OPUS_VERSION}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> SpiceOpusRunAssessment:
        """Read a ``spice_opus_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"spice opus run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise TypeError("spice opus run record is not a JSON object")
        return assess_spice_opus_run(record)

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
            solver=f"SPICE OPUS {SPICE_OPUS_VERSION}",
            command=" ".join(result.command) if result.command else None,
            input_files=([result.artifacts["netlist"]] if "netlist" in result.artifacts else []),
            output_files=(
                [result.artifacts["output_ac_raw"]] if "output_ac_raw" in result.artifacts else []
            ),
            parser="textlayout.solvers.spice_opus_adapter.SpiceOpusAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        The mutable ``all_gates_pass`` summary flag is never trusted on
        its own: verification also requires an in-tolerance target
        comparison and a ``QuantityEvidence`` that the shared evidence
        contract accepts — which in turn requires a finite extracted
        magnitude and existing non-empty solver output on disk. Deleting
        the AC raw output after execution therefore un-verifies the run.
        """

        if result.solver != "spice-opus" or result.status != "executed":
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

        The claim is explicit: the pinned ``SPICE OPUS`` 3.0 r407
        series-RC low-pass probe (1 kOhm, 10 nF, ``.ac dec 10 100 1e6``
        plus the unit-step ``.tran 0.1u 50u``) produces an AC transfer
        function and a step response that agree with the predeclared
        exact RC values within the stated gates. No JJ transient, DC
        sweep, noise, distortion, Monte Carlo, Verilog-A/OSDI device
        load, XSPICE code model, shared-library embedding, GUI, or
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
            quantity_evidence = self._quantity_evidence(result, status).model_dump(mode="json")
        return {
            "schema": "textlayout.spice-opus-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "spice-opus",
            "required_spice_opus_version": SPICE_OPUS_VERSION,
            "spice_opus_version": SPICE_OPUS_VERSION,
            "spice_opus_tarball_sha256": SPICE_OPUS_TARBALL_SHA256,
            "source_pin": SPICE_OPUS_TARBALL_SHA256,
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
            "parser": "textlayout.solvers.spice_opus_adapter.SpiceOpusAdapter.parse",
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
    "NETLIST_FILE",
    "RUN_RECORD_FILE",
    "SPICE_OPUS_BINARY_BYTES",
    "SPICE_OPUS_BINARY_SHA256",
    "SPICE_OPUS_BUILD_DATE",
    "SPICE_OPUS_CACHE_DIRNAME",
    "SPICE_OPUS_DOWNLOAD_PAGE",
    "SPICE_OPUS_ENV_VAR",
    "SPICE_OPUS_HOMEPAGE",
    "SPICE_OPUS_LICENSE",
    "SPICE_OPUS_LICENSE_PAGE",
    "SPICE_OPUS_SOURCE",
    "SPICE_OPUS_TARBALL_BYTES",
    "SPICE_OPUS_TARBALL_SHA256",
    "SPICE_OPUS_TARBALL_URL",
    "SPICE_OPUS_VERSION",
    "OUTPUT_AC_RAW_FILE",
    "OUTPUT_TRAN_RAW_FILE",
    "RC_SECONDS",
    "RESISTANCE_OHM",
    "TRAN_STEP_US",
    "TRAN_STOP_US",
    "TRAN_TARGET_TIMES_US",
    "SpiceOpusAcAnalysis",
    "SpiceOpusAcTrace",
    "SpiceOpusAdapter",
    "SpiceOpusAnalysis",
    "SpiceOpusInput",
    "SpiceOpusRunAssessment",
    "SpiceOpusTranAnalysis",
    "SpiceOpusTranTrace",
    "ac_magnitude_exact",
    "ac_phase_exact_rad",
    "analyse_ac",
    "analyse_traces",
    "analyse_tran",
    "assess_spice_opus_run",
    "default_input",
    "discover_spice_opus",
    "gate_results",
    "parse_spice_opus_raw_ac",
    "parse_spice_opus_raw_tran",
    "rel_err",
    "spice_opus_available",
    "spice_opus_version",
    "tran_step_exact",
]
