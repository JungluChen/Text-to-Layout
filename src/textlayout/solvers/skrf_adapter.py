"""Typed scikit-rf adapter: matched line and shorted stub S-parameter probe.

scikit-rf (``scikit-rf/scikit-rf``) is the open-source, BSD-3-Clause
Python package for RF/microwave engineering. The bounded scope is
the one hardware-free numeric surface it exposes that can be
executed on this machine and checked against a source-backed
reference: S-parameters of transmission-line networks built with
``skrf.media.DefinedGammaZ0`` on a lossless 50-ohm TEM medium
(gamma(f) = 1j*2*pi*f/c), following the calls demonstrated in the
upstream ``doc/source/tutorials/Media.ipynb`` tutorial at ``v2.3.0``.
The fixed smoke case is a matched quarter-wave line and a shorted
eighth-wave line at 5 GHz on a 1-10 GHz, 901-point grid. The adapter
runs the pinned scikit-rf 2.3.0 Python on the probe script, reads
the ``skrf_solution.json`` the script writes, cross-checks it
against the ``skrf:`` line the script prints and against an
independent stdlib re-read of the Touchstone files the script
writes (``line.s2p``, ``dshort.s1p``), and compares the computed
S-parameters against the exact transmission-line values (matched
lambda/4 line: S11 = 0, S21 = -j; shorted lambda/8 line:
S11 = +j), recomputed here from first principles. Calibration,
de-embedding, vector fitting, Touchstone I/O beyond this re-read,
and the rest of the toolkit are out of scope.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.simulation.runners import find_executable
from textlayout.solvers.base import require_artifact, run_subprocess

SKRF_SOURCE = "https://github.com/scikit-rf/scikit-rf"
SKRF_VERSION = "2.3.0"
SKRF_TAG = "v2.3.0"
#: Lightweight tag ``v2.3.0`` (released 2026-12-01) points directly
#: at this commit; there is no annotated tag object to record.
SKRF_COMMIT = "2f5be6c417c571c25c98d7fb3490e36059af9cbe"
#: PyPI wheel ``scikit_rf-2.3.0-py3-none-any.whl`` (uploaded
#: 2026-12-01T22:11:38Z), verified on download before install.
SKRF_WHEEL_SHA256 = (
    "c94537ff37ed2e1070e632ef7520a7387645f2348b630845f6ff0647452ed4d7"
)
#: PyPI sdist ``scikit_rf-2.3.0.tar.gz`` (uploaded 2026-12-01T22:11:40Z).
SKRF_SDIST_SHA256 = (
    "3bae224a2eecfcae0bbc115dff1c99b569926d7ac6593aef96b6dd2ffcdbdcf5"
)
SKRF_ENV_VAR = "TEXTLAYOUT_SCIKIT_RF"
SKRF_CACHE_DIRNAME = "textlayout-scikit-rf"

#: Upstream ``doc/source/tutorials/Media.ipynb`` at ``v2.3.0`` (blob
#: sha), whose ``Media.line`` / ``delay_short`` calls the probe
#: script follows.
MEDIA_TUTORIAL_BLOB_SHA = "60cc36dcc58cd2ad1bac3105995f2cd658bc891d"

#: Fixed smoke case: lossless 50-ohm TEM medium, gamma(f) =
#: 1j*2*pi*f/c, 1-10 GHz, 901 points; the check frequency is 5 GHz.
C_M_PER_S = 299792458.0
F0_HZ = 5e9
Z0_OHM = 50.0
F_START_GHZ = 1.0
F_STOP_GHZ = 10.0
NPOINTS = 901
F0_INDEX = 400
LENGTH_QW_M = C_M_PER_S / (4 * F0_HZ)
LENGTH_EIGHTH_M = C_M_PER_S / (8 * F0_HZ)

#: First-principles exact values. At f0 the quarter-wave line has
#: beta*l = (2*pi*f0/c)*(c/(4*f0)) = pi/2, so a matched line has
#: S11 = 0 and S21 = exp(-j*pi/2) = -j (magnitude 1, phase -90
#: deg). The shorted eighth-wave line has beta*l = pi/4, so
#: S11 = -exp(-2j*beta*l) = -exp(-j*pi/2) = +j (magnitude 1,
#: phase +90 deg).
EXACT_S11 = 0j
EXACT_S21 = -1j
EXACT_S21_PHASE_DEG = -90.0
EXACT_SHORT_S11 = 1j
EXACT_SHORT_S11_PHASE_DEG = 90.0

#: Acceptance gates, set after the isolated 2.3.0 run on this
#: machine (see ``docs/integrations/scikit-rf.md``); each gate sits
#: well above the observed floating-point error (order 1e-16) while
#: still rejecting a wrong length, medium, or install.
GATE_MAX_S11_MAG = 1e-9
GATE_MAX_S21_MAG_ERROR = 1e-9
GATE_MAX_S21_PHASE_ERROR_DEG = 1e-6
GATE_MAX_SHORT_S11_MAG_ERROR = 1e-9
GATE_MAX_SHORT_S11_PHASE_ERROR_DEG = 1e-6
#: Touchstone re-read agreement (magnitude and phase). The probe
#: writes magnitude/angle Touchstone with full float precision, so
#: the re-read agrees with the JSON record to the last digits.
TOUCHSTONE_TOL_MAG = 1e-9
TOUCHSTONE_TOL_PHASE_DEG = 1e-9

_VERSION_RE = re.compile(r"(\d+\.\d+\.\d+)")
_SKRF_NAMES = ("skrf", "skrf.exe")
_STDOUT_RE = re.compile(
    r"skrf:,\s*([0-9eE+\-.]+),\s*([0-9eE+\-.]+),\s*"
    r"([0-9eE+\-.]+),\s*([0-9eE+\-.]+),\s*"
    r"([0-9eE+\-.]+),\s*([0-9eE+\-.]+),\s*([0-9eE+\-.]+)"
)


def exact_beta_length_qw() -> float:
    """Electrical length beta*l of the quarter-wave line at 5 GHz."""

    return 2 * math.pi * F0_HZ / C_M_PER_S * LENGTH_QW_M


def exact_beta_length_eighth() -> float:
    """Electrical length beta*l of the eighth-wave line at 5 GHz."""

    return 2 * math.pi * F0_HZ / C_M_PER_S * LENGTH_EIGHTH_M


def exact_s21() -> complex:
    """Exact S21 of the matched lambda/4 line: exp(-j*pi/2) = -j."""

    return complex(math.cos(-math.pi / 2), math.sin(-math.pi / 2))


def exact_short_s11() -> complex:
    """Exact S11 of the shorted lambda/8 line: -exp(-j*pi/2) = +j."""

    return -complex(math.cos(-math.pi / 2), math.sin(-math.pi / 2))


def skrf_script_text() -> str:
    """Return the ``skrf_probe.py`` contents for the fixed smoke case.

    The structure follows the upstream scikit-rf tutorial
    ``doc/source/tutorials/Media.ipynb`` at ``v2.3.0`` (blob
    ``60cc36dcc58cd2ad1bac3105995f2cd658bc891d``): a ``Frequency``
    axis, a transmission-line medium, ``Media.line`` and
    ``Media.delay_short`` networks. The medium here is the
    directly defined ``DefinedGammaZ0`` (gamma(f) = 1j*2*pi*f/c,
    Z0 = 50 ohm) instead of a tutorial coaxial/microstrip medium,
    so the expectations are exact transmission-line values. The
    script writes ``skrf_solution.json`` in the working directory,
    the Touchstone files ``line.s2p`` and ``dshort.s1p``, and prints
    one ``skrf:`` line with the same numbers, so the adapter can
    parse solver output without trusting printed text alone.
    """

    return (
        '"""Text-to-Layout scikit-rf probe.\n'
        '\n'
        'Matched quarter-wave line and shorted eighth-wave line on a lossless\n'
        '50-ohm TEM medium at 5 GHz, built with scikit-rf 2.3.0\n'
        '(`skrf.media.DefinedGammaZ0` plus `Media.line` / `Media.delay_short`,\n'
        'the calls demonstrated in the upstream\n'
        '`doc/source/tutorials/Media.ipynb` tutorial at v2.3.0, blob\n'
        '`60cc36dcc58cd2ad1bac3105995f2cd658bc891d`). The medium is\n'
        'defined directly by its propagation constant gamma(f) = 1j*2*pi*f/c\n'
        'and characteristic impedance Z0 = 50 ohm, so the first-principles\n'
        'expectations are exact: a matched lambda/4 line has S11 = 0 and\n'
        'S21 = exp(-j*beta*l) = -j (magnitude 1, phase -90 deg), and a\n'
        'shorted lambda/8 line has S11 = -exp(-2j*beta*l) = +j (magnitude 1,\n'
        'phase +90 deg). Writes skrf_solution.json in the working directory,\n'
        'the Touchstone files line.s2p and dshort.s1p, and prints one `skrf:`\n'
        'line with the same numbers.\n'
        '"""\n'
        '\n'
        'import json\n'
        'import math\n'
        'import time\n'
        '\n'
        'import numpy as np\n'
        '\n'
        'import skrf as rf\n'
        'from skrf.media import DefinedGammaZ0\n'
        '\n'
        'C = 299792458.0\n'
        'F0_HZ = 5e9\n'
        'Z0_OHM = 50.0\n'
        'F_START_GHZ = 1.0\n'
        'F_STOP_GHZ = 10.0\n'
        'NPOINTS = 901\n'
        'LENGTH_QW_M = C / (4 * F0_HZ)\n'
        'LENGTH_EIGHTH_M = C / (8 * F0_HZ)\n'
        '\n'
        '\n'
        'def main():\n'
        '    started = time.perf_counter()\n'
        '    freq = rf.Frequency(F_START_GHZ, F_STOP_GHZ, NPOINTS, "GHz")\n'
        '    gamma = 1j * 2 * np.pi * freq.f / C\n'
        '    media = DefinedGammaZ0(frequency=freq, z0=Z0_OHM, gamma=gamma)\n'
        '    line = media.line(d=LENGTH_QW_M, unit="m")\n'
        '    dshort = media.delay_short(d=LENGTH_EIGHTH_M, unit="m")\n'
        '    idx = int(np.argmin(np.abs(freq.f - F0_HZ)))\n'
        '    assert freq.f[idx] == F0_HZ\n'
        '    s11 = complex(line.s[idx, 0, 0])\n'
        '    s21 = complex(line.s[idx, 1, 0])\n'
        '    s11_short = complex(dshort.s[idx, 0, 0])\n'
        '    max_s11_mag = float(np.max(np.abs(line.s[:, 0, 0])))\n'
        '    max_s21_mag_error = float(np.max(np.abs(np.abs(line.s[:, 1, 0]) - 1.0)))\n'
        '    max_short_mag_error = float(\n'
        '        np.max(np.abs(np.abs(dshort.s[:, 0, 0]) - 1.0))\n'
        '    )\n'
        '    runtime = time.perf_counter() - started\n'
        '    record = {\n'
        '        "schema": "textlayout.skrf-solution.v1",\n'
        '        "solver": "skrf",\n'
        '        "skrf_version": "2.3.0",\n'
        '        "case": "matched lambda/4 line and shorted lambda/8 line on a "\n'
        '        "lossless 50-ohm TEM medium (gamma = 1j*2*pi*f/c) at 5 GHz",\n'
        '        "frequency": {\n'
        '            "start_ghz": F_START_GHZ,\n'
        '            "stop_ghz": F_STOP_GHZ,\n'
        '            "npoints": NPOINTS,\n'
        '            "f0_ghz": F0_HZ / 1e9,\n'
        '            "f0_index": idx,\n'
        '        },\n'
        '        "line": {\n'
        '            "length_m": LENGTH_QW_M,\n'
        '            "s11": {"real": s11.real, "imag": s11.imag},\n'
        '            "s21": {"real": s21.real, "imag": s21.imag},\n'
        '            "s11_mag": abs(s11),\n'
        '            "s21_mag": abs(s21),\n'
        '            "s21_phase_deg": math.degrees(math.atan2(s21.imag, s21.real)),\n'
        '            "exact_s11": {"real": 0.0, "imag": 0.0},\n'
        '            "exact_s21": {"real": 0.0, "imag": -1.0},\n'
        '            "exact_s21_phase_deg": -90.0,\n'
        '            "max_s11_mag": max_s11_mag,\n'
        '            "max_s21_mag_error": max_s21_mag_error,\n'
        '        },\n'
        '        "delay_short": {\n'
        '            "length_m": LENGTH_EIGHTH_M,\n'
        '            "s11": {"real": s11_short.real, "imag": s11_short.imag},\n'
        '            "s11_mag": abs(s11_short),\n'
        '            "s11_phase_deg": math.degrees(\n'
        '                math.atan2(s11_short.imag, s11_short.real)\n'
        '            ),\n'
        '            "exact_s11": {"real": 0.0, "imag": 1.0},\n'
        '            "exact_s11_phase_deg": 90.0,\n'
        '            "max_s11_mag_error": max_short_mag_error,\n'
        '        },\n'
        '        "return_code": 0,\n'
        '        "solver_success": True,\n'
        '        "runtime_seconds": runtime,\n'
        '    }\n'
        '    with open("skrf_solution.json", "w", encoding="utf-8") as fh:\n'
        '        json.dump(record, fh, indent=2)\n'
        '        fh.write("\\n")\n'
        '    line.write_touchstone("line", form="ma")\n'
        '    dshort.write_touchstone("dshort", form="ma")\n'
        '    print(\n'
        '        "skrf:, {}, {}, {}, {}, {}, {}, {}".format(\n'
        '            repr(s11.real),\n'
        '            repr(s11.imag),\n'
        '            repr(s21.real),\n'
        '            repr(s21.imag),\n'
        '            repr(s11_short.real),\n'
        '            repr(s11_short.imag),\n'
        '            repr(runtime),\n'
        '        )\n'
        '    )\n'
        '\n'
        '\n'
        'if __name__ == "__main__":\n'
        '    main()\n'
    )


class SkrfInput(BaseModel):
    """Explicit inputs for the fixed line/short smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    skrf_version: str = Field(default=SKRF_VERSION, pattern=r"^2\.3\.0$")
    skrf_commit: str = Field(default=SKRF_COMMIT, min_length=40, max_length=40)
    wheel_sha256: str = Field(default=SKRF_WHEEL_SHA256, min_length=64, max_length=64)
    input_file: str = Field(default="skrf_probe.py")
    f0_hz: float = Field(default=F0_HZ, gt=0)
    z0_ohm: float = Field(default=Z0_OHM, gt=0)
    length_qw_m: float = Field(default=LENGTH_QW_M, gt=0)
    length_eighth_m: float = Field(default=LENGTH_EIGHTH_M, gt=0)
    npoints: int = Field(default=NPOINTS, gt=0)
    f0_index: int = Field(default=F0_INDEX, ge=0)
    exact_s21_phase_deg: float = Field(default=EXACT_S21_PHASE_DEG)
    exact_short_s11_phase_deg: float = Field(default=EXACT_SHORT_S11_PHASE_DEG)


@dataclass(frozen=True, slots=True)
class SkrfSolution:
    """Strict reading of a ``skrf_solution.json`` the probe writes."""

    s11: complex
    s21: complex
    s11_mag: float
    s21_mag: float
    s21_phase_deg: float
    s11_short: complex
    s11_short_mag: float
    s11_short_phase_deg: float
    max_s11_mag: float
    max_s21_mag_error: float
    max_short_s11_mag_error: float
    runtime_seconds: float


@dataclass(frozen=True, slots=True)
class SkrfStdout:
    """Values from the probe's printed ``skrf:`` line."""

    s11_real: float
    s11_imag: float
    s21_real: float
    s21_imag: float
    s11_short_real: float
    s11_short_imag: float
    runtime_seconds: float


@dataclass(frozen=True, slots=True)
class SkrfTouchstone:
    """Magnitude/phase values re-read from a Touchstone file at 5 GHz."""

    s11_mag: float
    s11_phase_deg: float
    s21_mag: float | None
    s21_phase_deg: float | None


class SkrfRunAssessment(BaseModel):
    """Strict reading of a ``skrf_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.skrf-line-run\.v1$",
    )
    s11_mag: float = Field(ge=0)
    s21_mag: float = Field(ge=0)
    s21_phase_deg: float
    s11_short_mag: float = Field(ge=0)
    s11_short_phase_deg: float
    max_s11_mag: float = Field(ge=0)
    max_s21_mag_error: float = Field(ge=0)
    max_short_s11_mag_error: float = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> SkrfInput:
    """The one predeclared smoke case, from the module-level truth."""

    return SkrfInput()


def _complex_from_pair(record: dict[str, Any], key: str) -> complex:
    try:
        pair = record[key]
        return complex(float(pair["real"]), float(pair["imag"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"scikit-rf solution record is missing {key}: {exc}") from exc


def parse_solution_record(record: dict[str, Any]) -> SkrfSolution:
    """Parse and strictly validate a ``skrf_solution.json`` record.

    The schema, solver, version, frequency grid, lengths, and exact
    values are re-derived here, never trusted from the record alone;
    a missing field, a wrong value, or a non-finite number is a hard
    parser failure, never a number.
    """

    if not isinstance(record, dict):
        raise ValueError("scikit-rf solution record is not a JSON object")
    if record.get("schema") != "textlayout.skrf-solution.v1":
        raise ValueError(
            f"unexpected scikit-rf solution schema: {record.get('schema')!r}"
        )
    if record.get("solver") != "skrf":
        raise ValueError(f"unexpected scikit-rf solution solver: {record.get('solver')!r}")
    if record.get("skrf_version") != SKRF_VERSION:
        raise ValueError(
            "unexpected scikit-rf solution version: "
            f"{record.get('skrf_version')!r}"
        )
    try:
        frequency = record["frequency"]
        start_ghz = float(frequency["start_ghz"])
        stop_ghz = float(frequency["stop_ghz"])
        npoints = int(frequency["npoints"])
        f0_ghz = float(frequency["f0_ghz"])
        f0_index = int(frequency["f0_index"])
        line = record["line"]
        length_qw = float(line["length_m"])
        s11 = _complex_from_pair(line, "s11")
        s21 = _complex_from_pair(line, "s21")
        exact_s21_record = _complex_from_pair(line, "exact_s21")
        s11_mag = float(line["s11_mag"])
        s21_mag = float(line["s21_mag"])
        s21_phase = float(line["s21_phase_deg"])
        exact_s21_phase = float(line["exact_s21_phase_deg"])
        max_s11_mag = float(line["max_s11_mag"])
        max_s21_mag_error = float(line["max_s21_mag_error"])
        short = record["delay_short"]
        length_eighth = float(short["length_m"])
        s11_short = _complex_from_pair(short, "s11")
        exact_short_record = _complex_from_pair(short, "exact_s11")
        s11_short_mag = float(short["s11_mag"])
        s11_short_phase = float(short["s11_phase_deg"])
        exact_short_phase = float(short["exact_s11_phase_deg"])
        max_short_mag_error = float(short["max_s11_mag_error"])
        runtime = float(record["runtime_seconds"])
        return_code = int(record["return_code"])
        solver_success = bool(record["solver_success"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"scikit-rf solution record is missing required fields: {exc}") from exc
    if (
        start_ghz != F_START_GHZ
        or stop_ghz != F_STOP_GHZ
        or npoints != NPOINTS
        or f0_ghz != F0_HZ / 1e9
        or f0_index != F0_INDEX
    ):
        raise ValueError("scikit-rf solution frequency grid is not the smoke case")
    if abs(length_qw - LENGTH_QW_M) > 1e-15:
        raise ValueError("scikit-rf solution line length is not the quarter-wave length")
    if abs(length_eighth - LENGTH_EIGHTH_M) > 1e-15:
        raise ValueError(
            "scikit-rf solution delay-short length is not the eighth-wave length"
        )
    if exact_s21_record != EXACT_S21 or exact_s21_phase != EXACT_S21_PHASE_DEG:
        raise ValueError("scikit-rf solution exact S21 does not match the lambda/4 case")
    if exact_short_record != EXACT_SHORT_S11 or exact_short_phase != EXACT_SHORT_S11_PHASE_DEG:
        raise ValueError(
            "scikit-rf solution exact short S11 does not match the lambda/8 case"
        )
    for name, value in (
        ("s11_mag", s11_mag),
        ("s21_mag", s21_mag),
        ("s11_short_mag", s11_short_mag),
        ("max_s11_mag", max_s11_mag),
        ("max_s21_mag_error", max_s21_mag_error),
        ("max_short_s11_mag_error", max_short_mag_error),
        ("runtime_seconds", runtime),
    ):
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"scikit-rf solution {name} is not a non-negative finite number")
    if abs(s11) != s11_mag or abs(s21) != s21_mag or abs(s11_short) != s11_short_mag:
        raise ValueError("scikit-rf solution magnitudes do not match their complex values")
    recomputed_s21_phase = math.degrees(math.atan2(s21.imag, s21.real))
    if abs(recomputed_s21_phase - s21_phase) > 1e-9:
        raise ValueError("scikit-rf solution S21 phase does not match its complex value")
    recomputed_short_phase = math.degrees(math.atan2(s11_short.imag, s11_short.real))
    if abs(recomputed_short_phase - s11_short_phase) > 1e-9:
        raise ValueError("scikit-rf solution short S11 phase does not match its complex value")
    if return_code != 0 or not solver_success:
        raise ValueError("scikit-rf solution record reports a failed solve")
    return SkrfSolution(
        s11=s11,
        s21=s21,
        s11_mag=s11_mag,
        s21_mag=s21_mag,
        s21_phase_deg=s21_phase,
        s11_short=s11_short,
        s11_short_mag=s11_short_mag,
        s11_short_phase_deg=s11_short_phase,
        max_s11_mag=max_s11_mag,
        max_s21_mag_error=max_s21_mag_error,
        max_short_s11_mag_error=max_short_mag_error,
        runtime_seconds=runtime,
    )


def parse_skrf_stdout(text: str) -> SkrfStdout:
    """Parse the probe's printed ``skrf:`` line.

    The line carries the same seven numbers as
    ``skrf_solution.json``; the adapter cross-checks the two against
    each other. A missing line is a hard parser failure, never a
    number.
    """

    match = _STDOUT_RE.search(text)
    if match is None:
        raise ValueError("scikit-rf stdout has no 'skrf:' line")
    return SkrfStdout(
        s11_real=float(match.group(1)),
        s11_imag=float(match.group(2)),
        s21_real=float(match.group(3)),
        s21_imag=float(match.group(4)),
        s11_short_real=float(match.group(5)),
        s11_short_imag=float(match.group(6)),
        runtime_seconds=float(match.group(7)),
    )


def parse_touchstone_ma(path: Path, frequency_ghz: float) -> SkrfTouchstone:
    """Re-read a magnitude/angle Touchstone file at one frequency.

    Stdlib-only parsing of the retained ``line.s2p`` /
    ``dshort.s1p``: comment lines (``!``), the option line (``#``),
    and data rows (frequency in GHz followed by magnitude/angle
    pairs). The row for ``frequency_ghz`` must exist exactly once.
    """

    rows: dict[float, list[float]] = {}
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ValueError(f"scikit-rf Touchstone file is missing: {path}") from exc
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith(("!", "#")):
            continue
        try:
            values = [float(item) for item in line.split()]
        except ValueError as exc:
            raise ValueError(f"scikit-rf Touchstone row is not numeric: {raw!r}") from exc
        if len(values) not in (3, 9):
            raise ValueError(f"scikit-rf Touchstone row has {len(values)} values: {raw!r}")
        rows[values[0]] = values[1:]
    if frequency_ghz not in rows:
        raise ValueError(
            f"scikit-rf Touchstone file has no {frequency_ghz} GHz row: {path}"
        )
    values = rows[frequency_ghz]
    if len(values) == 2:
        return SkrfTouchstone(
            s11_mag=values[0],
            s11_phase_deg=values[1],
            s21_mag=None,
            s21_phase_deg=None,
        )
    return SkrfTouchstone(
        s11_mag=values[0],
        s11_phase_deg=values[1],
        s21_mag=values[2],
        s21_phase_deg=values[3],
    )


def assess_skrf_run(run: dict[str, Any]) -> SkrfRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded numbers, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag.
    """

    try:
        results = run["results"]
        s11_mag = float(results["s11_mag"])
        s21_mag = float(results["s21_mag"])
        s21_phase = float(results["s21_phase_deg"])
        s11_short_mag = float(results["s11_short_mag"])
        s11_short_phase = float(results["s11_short_phase_deg"])
        max_s11_mag = float(results["max_s11_mag"])
        max_s21_mag_error = float(results["max_s21_mag_error"])
        max_short_mag_error = float(results["max_short_s11_mag_error"])
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and s11_mag <= GATE_MAX_S11_MAG
            and abs(s21_mag - 1.0) <= GATE_MAX_S21_MAG_ERROR
            and abs(s21_phase - EXACT_S21_PHASE_DEG) <= GATE_MAX_S21_PHASE_ERROR_DEG
            and abs(s11_short_mag - 1.0) <= GATE_MAX_SHORT_S11_MAG_ERROR
            and abs(s11_short_phase - EXACT_SHORT_S11_PHASE_DEG)
            <= GATE_MAX_SHORT_S11_PHASE_ERROR_DEG
            and max_s11_mag <= GATE_MAX_S11_MAG
            and max_s21_mag_error <= GATE_MAX_S21_MAG_ERROR
            and max_short_mag_error <= GATE_MAX_SHORT_S11_MAG_ERROR
        )
        return SkrfRunAssessment(
            record_schema=run["schema"],
            s11_mag=s11_mag,
            s21_mag=s21_mag,
            s21_phase_deg=s21_phase,
            s11_short_mag=s11_short_mag,
            s11_short_phase_deg=s11_short_phase,
            max_s11_mag=max_s11_mag,
            max_s21_mag_error=max_s21_mag_error,
            max_short_s11_mag_error=max_short_mag_error,
            return_code=int(results["return_code"]),
            solver_success=bool(results["solver_success"]),
            all_gates_pass=all_pass,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"scikit-rf run record is missing required fields: {exc}") from exc


def _python_from_candidate(candidate: Path) -> str | None:
    """Resolve a discovery candidate to a scikit-rf-capable Python, or None.

    A file named ``python``/``python3`` is used as-is; a file named
    ``skrf`` resolves to the sibling ``bin/python`` (POSIX) or
    ``Scripts/python.exe`` (Windows) of the same prefix; a directory
    resolves to its ``bin/python`` / ``Scripts/python.exe``.
    """

    if candidate.is_dir():
        for python in (
            candidate / "bin" / "python",
            candidate / "bin" / "python3",
            candidate / "Scripts" / "python.exe",
        ):
            if python.is_file() and os.access(python, os.X_OK):
                return str(python)
        return None
    if not candidate.is_file():
        return None
    if candidate.name in ("python", "python3", "python.exe"):
        return str(candidate)
    if candidate.name in _SKRF_NAMES:
        return _python_from_candidate(candidate.parent.parent)
    return None


def discover_skrf(explicit: str | None = None) -> str | None:
    """Return the discovered scikit-rf-capable Python interpreter, or None.

    Order: explicit path, ``TEXTLAYOUT_SCIKIT_RF``, the ``skrf``
    launcher on PATH and in the repository ``.tools`` tree (via
    ``textlayout.simulation.runners``; the interpreter is the sibling
    ``bin/python`` of the same prefix), then the isolated install at
    ``$HOME/.cache/textlayout-scikit-rf/venv/bin/python``.
    Discovery never installs, downloads, or executes any scikit-rf
    workload beyond the ``import skrf`` version probe.
    """

    for raw in (explicit, os.environ.get(SKRF_ENV_VAR)):
        if raw:
            found = _python_from_candidate(Path(raw).expanduser())
            if found is not None:
                return found
    cli = find_executable(_SKRF_NAMES)
    if cli is not None:
        found = _python_from_candidate(Path(cli))
        if found is not None:
            return found
    for cache_python in (
        Path.home() / ".cache" / SKRF_CACHE_DIRNAME / "venv" / "bin" / "python",
        Path.home()
        / ".cache"
        / SKRF_CACHE_DIRNAME
        / "venv"
        / "Scripts"
        / "python.exe",
    ):
        if cache_python.is_file() and os.access(cache_python, os.X_OK):
            return str(cache_python)
    return None


def skrf_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered scikit-rf Python, or None."""

    python = discover_skrf(explicit)
    if python is None:
        return None
    try:
        completed = subprocess.run(
            [python, "-c", "import skrf; print(skrf.__version__)"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _VERSION_RE.search(completed.stdout + "\n" + completed.stderr)
    return match.group(1) if match else None


def skrf_available(explicit: str | None = None) -> bool:
    """True only when the pinned scikit-rf 2.3.0 Python is discoverable."""

    if discover_skrf(explicit) is None:
        return False
    return skrf_version(explicit) == SKRF_VERSION


@dataclass(frozen=True, slots=True)
class SkrfAdapter:
    """Fixed-probe scikit-rf adapter satisfying ``SolverAdapter``."""

    name: str = "skrf"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_skrf(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return skrf_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed line/short smoke-case input; no solve is run here.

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
                solver="skrf",
                readiness_level=0,
                reason=f"scikit-rf probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="skrf",
                readiness_level=0,
                reason=f"scikit-rf probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        (out / inputs.input_file).write_text(
            skrf_script_text(), encoding="utf-8"
        )
        payload = out / "skrf_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="skrf",
            readiness_level=2,
            reason="scikit-rf line/short probe input prepared; no solve run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "input_file": str(out / inputs.input_file),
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
        """Run the pinned scikit-rf Python on the probe and compare to theory."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="skrf",
                readiness_level=prepared.readiness_level,
                reason="Prepared scikit-rf run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = SkrfInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="skrf",
                readiness_level=prepared.readiness_level,
                reason=f"scikit-rf probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="skrf",
                readiness_level=prepared.readiness_level,
                reason=(
                    "scikit-rf 2.3.0 is not installed; returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            python_path = self.discover(executable)
            if python_path is None:
                raise ValueError(
                    "scikit-rf 2.3.0 Python disappeared after availability check"
                )
            command = [python_path, inputs.input_file]
            execution = run_subprocess(
                command,
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="skrf",
            )
            if execution.returncode != 0:
                raise ValueError(
                    f"scikit-rf probe run failed with return code "
                    f"{execution.returncode}"
                )
            solution_path = out / "skrf_solution.json"
            require_artifact(solution_path, "scikit-rf solution record")
            solution = parse_solution_record(
                json.loads(solution_path.read_text(encoding="utf-8"))
            )
            stdout_values = parse_skrf_stdout(execution.stdout)
            for name, from_json, from_stdout in (
                ("s11_real", solution.s11.real, stdout_values.s11_real),
                ("s11_imag", solution.s11.imag, stdout_values.s11_imag),
                ("s21_real", solution.s21.real, stdout_values.s21_real),
                ("s21_imag", solution.s21.imag, stdout_values.s21_imag),
                (
                    "s11_short_real",
                    solution.s11_short.real,
                    stdout_values.s11_short_real,
                ),
                (
                    "s11_short_imag",
                    solution.s11_short.imag,
                    stdout_values.s11_short_imag,
                ),
            ):
                if abs(from_json - from_stdout) > 1e-12:
                    raise ValueError(
                        f"scikit-rf stdout {name} ({from_stdout}) disagrees with "
                        f"skrf_solution.json ({from_json})"
                    )
            line_touchstone = out / "line.s2p"
            require_artifact(line_touchstone, "scikit-rf line Touchstone file")
            short_touchstone = out / "dshort.s1p"
            require_artifact(short_touchstone, "scikit-rf delay-short Touchstone file")
            line_recheck = parse_touchstone_ma(line_touchstone, F0_HZ / 1e9)
            short_recheck = parse_touchstone_ma(short_touchstone, F0_HZ / 1e9)
            for name, from_json, from_file, tol in (
                ("s11_mag", solution.s11_mag, line_recheck.s11_mag, TOUCHSTONE_TOL_MAG),
                ("s21_mag", solution.s21_mag, line_recheck.s21_mag, TOUCHSTONE_TOL_MAG),
                (
                    "s21_phase_deg",
                    solution.s21_phase_deg,
                    line_recheck.s21_phase_deg,
                    TOUCHSTONE_TOL_PHASE_DEG,
                ),
                (
                    "s11_short_mag",
                    solution.s11_short_mag,
                    short_recheck.s11_mag,
                    TOUCHSTONE_TOL_MAG,
                ),
                (
                    "s11_short_phase_deg",
                    solution.s11_short_phase_deg,
                    short_recheck.s11_phase_deg,
                    TOUCHSTONE_TOL_PHASE_DEG,
                ),
            ):
                if from_file is None or abs(from_json - from_file) > tol:
                    raise ValueError(
                        f"scikit-rf Touchstone {name} ({from_file}) disagrees with "
                        f"skrf_solution.json ({from_json})"
                    )
            gates = {
                "s11_mag": solution.s11_mag <= GATE_MAX_S11_MAG,
                "s21_mag_error": (
                    abs(solution.s21_mag - 1.0) <= GATE_MAX_S21_MAG_ERROR
                ),
                "s21_phase_error_deg": (
                    abs(solution.s21_phase_deg - EXACT_S21_PHASE_DEG)
                    <= GATE_MAX_S21_PHASE_ERROR_DEG
                ),
                "s11_short_mag_error": (
                    abs(solution.s11_short_mag - 1.0) <= GATE_MAX_SHORT_S11_MAG_ERROR
                ),
                "s11_short_phase_error_deg": (
                    abs(solution.s11_short_phase_deg - EXACT_SHORT_S11_PHASE_DEG)
                    <= GATE_MAX_SHORT_S11_PHASE_ERROR_DEG
                ),
                "max_s11_mag": solution.max_s11_mag <= GATE_MAX_S11_MAG,
                "max_s21_mag_error": (
                    solution.max_s21_mag_error <= GATE_MAX_S21_MAG_ERROR
                ),
                "max_short_s11_mag_error": (
                    solution.max_short_s11_mag_error <= GATE_MAX_SHORT_S11_MAG_ERROR
                ),
                "solver_success": execution.returncode == 0,
            }
            record = {
                "schema": "textlayout.skrf-line-run.v1",
                "engine": (
                    "skrf skrf_probe.py (matched lambda/4 line and shorted "
                    "lambda/8 line on a lossless 50-ohm TEM medium, "
                    "gamma = 1j*2*pi*f/c, 1-10 GHz, 901 points, 5 GHz check)"
                ),
                "skrf_version": skrf_version(executable),
                "skrf_tag": SKRF_TAG,
                "skrf_commit": SKRF_COMMIT,
                "skrf_wheel_sha256": SKRF_WHEEL_SHA256,
                "skrf_python": python_path,
                "skrf_python_sha256": _file_sha256(Path(python_path)),
                "truth": {
                    "f0_ghz": F0_HZ / 1e9,
                    "f0_index": F0_INDEX,
                    "length_qw_m": LENGTH_QW_M,
                    "length_eighth_m": LENGTH_EIGHTH_M,
                    "exact_s11": {"real": EXACT_S11.real, "imag": EXACT_S11.imag},
                    "exact_s21": {"real": EXACT_S21.real, "imag": EXACT_S21.imag},
                    "exact_s21_phase_deg": EXACT_S21_PHASE_DEG,
                    "exact_short_s11": {
                        "real": EXACT_SHORT_S11.real,
                        "imag": EXACT_SHORT_S11.imag,
                    },
                    "exact_short_s11_phase_deg": EXACT_SHORT_S11_PHASE_DEG,
                    "frequency": {
                        "start_ghz": F_START_GHZ,
                        "stop_ghz": F_STOP_GHZ,
                        "npoints": NPOINTS,
                    },
                },
                "solver_options": {
                    "command": "python skrf_probe.py",
                    "tutorial": (
                        "upstream doc/source/tutorials/Media.ipynb at v2.3.0 "
                        f"(blob {MEDIA_TUTORIAL_BLOB_SHA})"
                    ),
                    "timeout_seconds": timeout_seconds,
                },
                "results": {
                    "s11_mag": solution.s11_mag,
                    "s21_mag": solution.s21_mag,
                    "s21_phase_deg": solution.s21_phase_deg,
                    "s11_short_mag": solution.s11_short_mag,
                    "s11_short_phase_deg": solution.s11_short_phase_deg,
                    "max_s11_mag": solution.max_s11_mag,
                    "max_s21_mag_error": solution.max_s21_mag_error,
                    "max_short_s11_mag_error": solution.max_short_s11_mag_error,
                    "return_code": execution.returncode,
                    "solver_success": execution.returncode == 0,
                    "runtime_seconds": execution.runtime_seconds,
                },
                "gates": {
                    "max_s11_mag": GATE_MAX_S11_MAG,
                    "max_s21_mag_error": GATE_MAX_S21_MAG_ERROR,
                    "max_s21_phase_error_deg": GATE_MAX_S21_PHASE_ERROR_DEG,
                    "max_short_s11_mag_error": GATE_MAX_SHORT_S11_MAG_ERROR,
                    "max_short_s11_phase_error_deg": GATE_MAX_SHORT_S11_PHASE_ERROR_DEG,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    inputs.input_file: _file_sha256(out / inputs.input_file),
                },
                "output_file_hashes": {
                    "skrf_solution.json": _file_sha256(solution_path),
                    "line.s2p": _file_sha256(line_touchstone),
                    "dshort.s1p": _file_sha256(short_touchstone),
                },
            }
            run_path = out / "skrf_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "scikit-rf run record")
            require_artifact(execution.stdout_path, "scikit-rf stdout")
            require_artifact(execution.stderr_path, "scikit-rf stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="skrf",
                readiness_level=prepared.readiness_level,
                reason=f"scikit-rf probe run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "s11_mag": solution.s11_mag,
            "s21_mag": solution.s21_mag,
            "s21_phase_deg": solution.s21_phase_deg,
            "s11_short_mag": solution.s11_short_mag,
            "s11_short_phase_deg": solution.s11_short_phase_deg,
            "max_s11_mag": solution.max_s11_mag,
            "max_s21_mag_error": solution.max_s21_mag_error,
            "max_short_s11_mag_error": solution.max_short_s11_mag_error,
            "all_gates_pass": all_pass,
            "skrf_version": record["skrf_version"],
            "skrf_commit": SKRF_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / "skrf_run.json"),
                "solution": str(out / "skrf_solution.json"),
                "line_touchstone": str(out / "line.s2p"),
                "delay_short_touchstone": str(out / "dshort.s1p"),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="skrf",
            readiness_level=4 if all_pass else 3,
            reason=(
                "scikit-rf 2.3.0 line/short probe executed; the S-parameters "
                "agree with the exact transmission-line values within the gates."
                if all_pass
                else "scikit-rf 2.3.0 line/short probe executed; a gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                solution.s21_mag,
                1.0,
                GATE_MAX_S21_MAG_ERROR * 100.0,
                "Matched lambda/4 line |S21| vs exact 1.0 at 5 GHz",
            ),
            warnings=(
                "Fixed line/short probe only; not a calibration, de-embedding, "
                "vector-fitting, or full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"scikit-rf {record['skrf_version']}",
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

    def parse(self, output: Path) -> SkrfRunAssessment:
        """Read a ``skrf_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "skrf_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"scikit-rf run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("scikit-rf run record is not a JSON object")
        return assess_skrf_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "skrf"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the scikit-rf 2.3.0 matched lambda/4
        line and shorted lambda/8 line probe (lossless 50-ohm TEM
        medium, 5 GHz) produce S-parameters that agree with the exact
        transmission-line values (S11 = 0, S21 = -j; shorted stub
        S11 = +j) within the stated gates. No calibration,
        de-embedding, vector-fitting, or full-toolkit claim is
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
        return {
            "schema": "textlayout.skrf-adapter-evidence.v1",
            "solver": "skrf",
            "required_skrf_version": SKRF_VERSION,
            "source_pin": SKRF_COMMIT,
            "wheel_sha256": SKRF_WHEEL_SHA256,
            "quantity": "matched lambda/4 line and shorted lambda/8 line "
            "S-parameters vs the exact transmission-line values at 5 GHz",
            "gates": {
                "max_s11_mag": GATE_MAX_S11_MAG,
                "max_s21_mag_error": GATE_MAX_S21_MAG_ERROR,
                "max_s21_phase_error_deg": GATE_MAX_S21_PHASE_ERROR_DEG,
                "max_short_s11_mag_error": GATE_MAX_SHORT_S11_MAG_ERROR,
                "max_short_s11_phase_error_deg": GATE_MAX_SHORT_S11_PHASE_ERROR_DEG,
            },
            "status": status.value,
            "parser": "textlayout.solvers.skrf_adapter.SkrfAdapter.parse",
            "result": result.to_dict(),
        }


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


__all__ = [
    "C_M_PER_S",
    "EXACT_S11",
    "EXACT_S21",
    "EXACT_S21_PHASE_DEG",
    "EXACT_SHORT_S11",
    "EXACT_SHORT_S11_PHASE_DEG",
    "F0_HZ",
    "F0_INDEX",
    "F_START_GHZ",
    "F_STOP_GHZ",
    "GATE_MAX_S11_MAG",
    "GATE_MAX_S21_MAG_ERROR",
    "GATE_MAX_S21_PHASE_ERROR_DEG",
    "GATE_MAX_SHORT_S11_MAG_ERROR",
    "GATE_MAX_SHORT_S11_PHASE_ERROR_DEG",
    "LENGTH_EIGHTH_M",
    "LENGTH_QW_M",
    "MEDIA_TUTORIAL_BLOB_SHA",
    "NPOINTS",
    "SKRF_CACHE_DIRNAME",
    "SKRF_COMMIT",
    "SKRF_ENV_VAR",
    "SKRF_SDIST_SHA256",
    "SKRF_SOURCE",
    "SKRF_TAG",
    "SKRF_VERSION",
    "SKRF_WHEEL_SHA256",
    "TOUCHSTONE_TOL_MAG",
    "TOUCHSTONE_TOL_PHASE_DEG",
    "Z0_OHM",
    "SkrfAdapter",
    "SkrfInput",
    "SkrfRunAssessment",
    "SkrfSolution",
    "SkrfStdout",
    "SkrfTouchstone",
    "assess_skrf_run",
    "default_input",
    "discover_skrf",
    "exact_beta_length_eighth",
    "exact_beta_length_qw",
    "exact_s21",
    "exact_short_s11",
    "parse_skrf_stdout",
    "parse_solution_record",
    "parse_touchstone_ma",
    "skrf_available",
    "skrf_script_text",
    "skrf_version",
]
