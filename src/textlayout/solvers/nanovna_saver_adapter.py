"""Typed NanoVNA-Saver adapter: Touchstone-dialect validation + VNA sweep f0/Q.

NanoVNA-Saver (``github.com/NanoVNA-Saver/nanovna-saver``, GPL-3.0-or-later)
is the multiplatform GUI that saves Touchstone files from a NanoVNA, sweeps
spans in segments, and analyses the data. The bounded scope is the one
hardware-free numeric surface it exposes that can be executed on this machine
and checked against an exact first-principles reference: its Touchstone
writer plus a measured-sweep resonator extraction. A synthetic series-RLC
shunt resonator with known f0/Q is written by the real upstream
``NanoVNASaver.Touchstone.save()`` in the isolated venv, then read back by
the repository's own ``interchange.read_touchstone`` and the adapter recovers
f0/Q. This proves interop with the real upstream writer and its exact
dialect, not with our own writer.

The one-port and two-port reflection models are kept separate (Codex
review, PR #140, P2): the ``.s1p`` carries the standalone one-port
reflection ``S11 = (Z - Z0)/(Z + Z0)`` of the series RLC to ground
(a dip at resonance, reaching zero when matched), while the ``.s2p``
carries the inline-shunt two-port parameters ``S11 = -Y*Z0/(2 + Y*Z0)``
(a *peak* of 1/3 at resonance — port 2 terminates in Z0, so the DUT
sees Z0 in parallel) and ``S21 = 2/(2 + Y*Z0)`` (a notch of 2/3 at
resonance), with S12/S22 identically zero as Saver writes them
(unmeasured — a NanoVNA has no port-2 source). Pairing the one-port
S11 with the two-port S21 would describe no real circuit; the adapter
therefore extracts f0/Q only from the ``.s1p`` dip and cross-checks the
``.s2p`` by its S21 notch minimum *and* its S11 peak, both at f0.

Two upstream facts a reader must not re-discover:

1. **Importing any ``NanoVNASaver.*`` submodule pulls the Qt GUI.**
   ``src/NanoVNASaver/__init__.py`` is ``from .NanoVNASaver import
   NanoVNASaver``, and that module imports ``PySide6.QtWidgets`` at top
   level. Worse, on this headless verification machine PySide6 cannot even
   be imported (``ImportError: libEGL.so.1`` — no system EGL libraries),
   so a plain ``from NanoVNASaver.Touchstone import Touchstone`` fails
   here even though ``Touchstone.py`` itself needs only stdlib + scipy +
   ``.RFTools``. The generated driver therefore loads the upstream
   ``Touchstone`` submodule through the package path *without* executing
   ``__init__.py`` (a synthetic package module whose ``__path__`` points
   at the installed package directory, located via ``find_spec``). The
   same upstream module file runs; only the GUI package init is skipped.
   Repository code never imports ``NanoVNASaver`` at all.
2. **Upstream ``Touchstone._loads`` silently re-sorts non-ascending
   frequencies** (only a warning is logged). The adapter must NOT inherit
   that leniency: the repository reader already rejects non-monotonic
   frequencies, and the adapter path asserts the same rejection.

The genuine new capability over PR #107 (which already added Touchstone
1.x read/write) is, first, **NanoVNA-Saver dialect validation** — the exact
export dialect ``# HZ S RI R 50``; ``.s1p`` carries S11 only; ``.s2p``
carries S11, S21, S12, S22 with S12/S22 identically zero (a NanoVNA has
no port-2 source, so Saver writes zeros; a file claiming Saver origin
with non-zero S12/S22 is rejected as inconsistent with its claimed
provenance) — and second, **measured-sweep resonator extraction** from
the S11 dip (1-port) or the S21 notch (2-port), which plugs measured VNA
data into the repository's measurement flow (which otherwise loads
JSON/CSV records only — no VNA sweep ingestion exists).

Extraction method (exact for a series RLC, not an approximation): f0 is
the frequency of minimum |S11|; the DUT impedance is recovered as
``Z = Z0 (1 + S11) / (1 - S11)``; ``R = Re(Z(f0))``; the two frequencies
where ``Im(Z) = +R`` and ``Im(Z) = -R`` are found by linear interpolation
— these are the half-power (``-3 dB`` power) frequencies of the series
branch, for which ``X = +/-R`` and hence ``Delta f = R / (2*pi*L)``
exactly, so ``Q = f0 / Delta f`` recovers the model Q. The S21 notch minimum and the
two-port S11 peak are reported as cross-checks (both sit at the same f0:
|S21| is minimised and the two-port |S11| maximised where |Y| is
maximised, i.e. at resonance).

NanoVNA-Saver ships the ``NanoVNASaver`` console script but no headless
probe, so -- like the BEMPP item -- the doctor probe looks for the
``nanovna-saver-smoke`` launcher the isolated install drops into
``$PREFIX/bin``.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from textlayout.evidence.contract import EvidenceError, EvidenceStatus, QuantityEvidence
from textlayout.integrations.inventory import tool_cache_roots
from textlayout.interchange.touchstone import TouchstoneNetwork, read_touchstone
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact, run_subprocess

NANOVNA_SAVER_SOURCE = "https://github.com/NanoVNA-Saver/nanovna-saver"
NANOVNA_SAVER_VERSION = "0.7.3"
#: ``main`` HEAD at review time (2026-04-18, "Fix empty str check."),
#: verified via the GitHub API.
NANOVNA_SAVER_MAIN_COMMIT = "3445a0ab86161f9c886c9d6f215eb57cab9b6f45"
#: Release ``v0.7.3`` (published 2025-02-24); the tag commit, verified
#: via the GitHub API (``GET /repos/NanoVNA-Saver/nanovna-saver/commits/v0.7.3``).
NANOVNA_SAVER_TAG_COMMIT = "e2785672755e6b42e0a65ad61bd9994f8a3aa764"
#: Wheel built by pip from the pinned git tag (``--no-build-isolation``;
#: the in-tree setuptools wrapper runs ``src/tools/ui_compile``, which
#: needs ``pyside6-uic``/``pyside6-rcc`` and a ``python`` on PATH — see
#: ``docs/integrations/nanovna-saver.md``).
NANOVNA_SAVER_WHEEL = "nanovnasaver-0.7.3-py3-none-any.whl"
NANOVNA_SAVER_WHEEL_SHA256 = "1e2b6838b6b932ac34ab76255c10e74bf89806f5c79756bb9a7d2571a0f238e6"
NANOVNA_SAVER_LICENSE = "GPL-3.0-or-later"
#: Resolved by pip for the pinned install at install time.
PYSIDE6_VERSION = "6.12.1"
NUMPY_VERSION = "2.5.5"
SCIPY_VERSION = "1.18.1"
PYSERIAL_VERSION = "3.5"
NANOVNA_SAVER_ENV_VAR = "TEXTLAYOUT_NANOVNA_SAVER"
NANOVNA_SAVER_CACHE_DIRNAME = "textlayout-nanovna-saver"
NANOVNA_SAVER_SMOKE_LAUNCHER = "nanovna-saver-smoke"

#: Fixed smoke case (predeclared): series-RLC shunt resonator, matched at
#: resonance (R = Z0 = 50 ohm, so the S11 dip reaches zero), f0 = 5.0 GHz,
#: Q = 100, 401 points over 4.5-5.5 GHz (2.5 MHz steps; f0 is on-grid).
F0_HZ = 5.0e9
Q_TRUE = 100.0
R_OHM = 50.0
Z0_OHM = 50.0
FREQ_START_HZ = 4_500_000_000
FREQ_STOP_HZ = 5_500_000_000
POINT_COUNT = 401

#: Acceptance gates (predeclared): f0 within 0.5%, Q within 5%. The
#: observed extraction errors are ~0 (f0, on-grid) and ~6e-9 relative
#: (Q, linear-interpolation error only), so both gates sit orders of
#: magnitude above the observed error while still rejecting a wrong
#: model, writer, or extraction.
GATE_MAX_REL_F0_ERROR = 0.005
GATE_MAX_REL_Q_ERROR = 0.05

#: The exact option line the upstream writer emits (``saves()`` hardcodes
#: it); the dialect validator requires exactly these tokens, in order.
SAVER_OPTION_TOKENS = ("hz", "s", "ri", "r", "50")

_VERSION_RE = re.compile(r"(\d+\.\d+\.\d+)")

#: The driver script the adapter writes into the prepared output
#: directory. It runs under the isolated venv python (which has
#: ``NanoVNASaver``; the repo interpreter does not), reads the typed input
#: record next to it, and writes ``resonator.s1p`` / ``resonator.s2p`` with
#: the real upstream writer plus ``nanovna_saver_run.json``. It imports no
#: repository code.
DRIVER_SCRIPT = "run_nanovna_saver_sweep.py"
INPUT_RECORD = "nanovna_saver_smoke_input.json"
RUN_RECORD = "nanovna_saver_run.json"
S1P_FILE = "resonator.s1p"
S2P_FILE = "resonator.s2p"


def series_rlc_l_c(f0_hz: float, q: float, r_ohm: float) -> tuple[float, float]:
    """Inductance and capacitance of a series RLC with the given f0/Q/R."""

    omega0 = 2.0 * math.pi * f0_hz
    inductance_h = q * r_ohm / omega0
    capacitance_f = 1.0 / (omega0 * omega0 * inductance_h)
    return inductance_h, capacitance_f


def _driver_source() -> str:
    """Self-contained NanoVNA-Saver sweep driver (runs in the isolated venv)."""

    return '''"""NanoVNA-Saver resonator sweep driver (generated by textlayout).

Runs under the isolated nanovna-saver venv python: builds the synthetic
series-RLC shunt resonator from the typed input record, writes it as
.s1p (one-port S11 only) and .s2p (two-port S11, S21, S12 = 0, S22 = 0
-- the NanoVNA has no port-2 source, so Saver writes zeros) with the
real upstream NanoVNASaver.Touchstone.save(), and writes
nanovna_saver_run.json next to them. No repository code is imported.

The one-port and two-port reflections differ and are kept separate
(Codex review, PR #140, P2): the .s1p S11 is the standalone reflection
of the series RLC to ground, (Z - Z0)/(Z + Z0) -- a dip reaching zero
at resonance when matched -- while the .s2p S11 is the inline-shunt
two-port reflection, -Y*Z0/(2 + Y*Z0) -- a peak of 1/3 at resonance,
because port 2 terminates in Z0 and the DUT sees Z0 in parallel. The
.s2p S21 is 2/(2 + Y*Z0), a notch of 2/3 at resonance.

The upstream Touchstone module is loaded WITHOUT executing the
NanoVNASaver package __init__ (which imports the PySide6 Qt GUI; on
this headless machine PySide6 cannot even be imported -- libEGL.so.1
is missing). A synthetic package module whose __path__ points at the
installed package directory is registered in sys.modules first, so the
relative imports inside Touchstone.py/RFTools.py still resolve; the
same upstream module files run, only the GUI package init is skipped.
"""

import importlib.metadata
import importlib.util
import json
import math
import sys
import time
import types


def _load_upstream_touchstone():
    spec = importlib.util.find_spec("NanoVNASaver")
    if spec is None or not spec.submodule_search_locations:
        raise RuntimeError("NanoVNASaver package not found in this interpreter")
    pkg = types.ModuleType("NanoVNASaver")
    pkg.__path__ = list(spec.submodule_search_locations)
    pkg.__spec__ = spec
    sys.modules["NanoVNASaver"] = pkg
    from NanoVNASaver.RFTools import Datapoint
    from NanoVNASaver.Touchstone import Touchstone

    return Touchstone, Datapoint


def main() -> int:
    started = time.perf_counter()
    input_path = sys.argv[1]
    with open(input_path, encoding="utf-8") as handle:
        inputs = json.load(handle)
    f0_hz = float(inputs["f0_hz"])
    q_true = float(inputs["q_true"])
    r_ohm = float(inputs["r_ohm"])
    z0_ohm = float(inputs["z0_ohm"])
    freq_start_hz = int(inputs["freq_start_hz"])
    freq_stop_hz = int(inputs["freq_stop_hz"])
    point_count = int(inputs["point_count"])
    if point_count < 3 or freq_start_hz >= f0_hz or f0_hz >= freq_stop_hz:
        raise ValueError("smoke-case frequencies do not bracket f0")
    step_hz = (freq_stop_hz - freq_start_hz) // (point_count - 1)
    if freq_start_hz + step_hz * (point_count - 1) != freq_stop_hz:
        raise ValueError("smoke-case frequency grid is not integer Hz")
    omega0 = 2.0 * math.pi * f0_hz
    inductance_h = q_true * r_ohm / omega0
    capacitance_f = 1.0 / (omega0 * omega0 * inductance_h)
    Touchstone, Datapoint = _load_upstream_touchstone()
    s11_1port = []
    s11_2port = []
    s21 = []
    zeros = []
    for index in range(point_count):
        freq_hz = freq_start_hz + index * step_hz
        omega = 2.0 * math.pi * freq_hz
        admittance = 1.0 / complex(
            r_ohm, omega * inductance_h - 1.0 / (omega * capacitance_f)
        )
        gamma11_1port = (1.0 - admittance * z0_ohm) / (1.0 + admittance * z0_ohm)
        gamma11_2port = -admittance * z0_ohm / (2.0 + admittance * z0_ohm)
        gamma21 = 2.0 / (2.0 + admittance * z0_ohm)
        s11_1port.append(Datapoint(freq_hz, gamma11_1port.real, gamma11_1port.imag))
        s11_2port.append(Datapoint(freq_hz, gamma11_2port.real, gamma11_2port.imag))
        s21.append(Datapoint(freq_hz, gamma21.real, gamma21.imag))
        zeros.append(Datapoint(freq_hz, 0.0, 0.0))
    s1p = Touchstone("resonator.s1p")
    s1p.s11 = s11_1port
    s1p.save(1)
    s2p = Touchstone("resonator.s2p")
    s2p.s11 = s11_2port
    s2p.s21 = s21
    s2p.s12 = zeros
    s2p.s22 = zeros
    s2p.save(4)
    with open("resonator.s1p", encoding="utf-8") as handle:
        header_s1p = handle.readline().strip()
    with open("resonator.s2p", encoding="utf-8") as handle:
        header_s2p = handle.readline().strip()
    record = {
        "schema": "textlayout.nanovna-saver-run.v1",
        "engine": (
            "NanoVNASaver.Touchstone.save() (upstream writer) on a "
            "synthetic series-RLC shunt resonator"
        ),
        "nanovna_saver_version": str(
            importlib.metadata.version("NanoVNASaver")
        ),
        "truth": {
            "f0_hz": f0_hz,
            "q_true": q_true,
            "r_ohm": r_ohm,
            "z0_ohm": z0_ohm,
            "inductance_h": inductance_h,
            "capacitance_f": capacitance_f,
            "freq_start_hz": freq_start_hz,
            "freq_stop_hz": freq_stop_hz,
            "point_count": point_count,
        },
        "results": {
            "s1p_file": "resonator.s1p",
            "s2p_file": "resonator.s2p",
            "s1p_header": header_s1p,
            "s2p_header": header_s2p,
            "point_count": point_count,
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": time.perf_counter() - started,
        },
        "gates": {
            "max_rel_f0_error": float(inputs["gate_max_rel_f0_error"]),
            "max_rel_q_error": float(inputs["gate_max_rel_q_error"]),
        },
    }
    with open("nanovna_saver_run.json", "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\\n")
    print(
        f"nanovna-saver sweep: f0 = {f0_hz:.6e} Hz, Q = {q_true}, "
        f"L = {inductance_h:.6e} H, C = {capacitance_f:.6e} F, "
        f"{point_count} points, headers {header_s1p!r}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


@dataclass(frozen=True, slots=True)
class ResonatorExtraction:
    """f0/Q extracted from a Touchstone sweep of a series-RLC resonator."""

    f0_hz: float
    q: float
    r_ohm: float
    f_lower_hz: float
    f_upper_hz: float
    bandwidth_hz: float
    s21_notch_f0_hz: float | None


@dataclass(frozen=True, slots=True)
class SaverDialect:
    """Result of validating a file against the NanoVNA-Saver export dialect."""

    option_line_ok: bool
    s12_zero: bool
    s22_zero: bool

    @property
    def valid(self) -> bool:
        return self.option_line_ok and self.s12_zero and self.s22_zero


def validate_saver_dialect(text: str, network: TouchstoneNetwork) -> SaverDialect:
    """Check ``text``/``network`` against the exact Saver export dialect.

    The option line must be exactly ``# HZ S RI R 50`` (the tokens the
    upstream writer hardcodes); a 2-port file must have S12 and S22
    identically zero. Anything else is rejected as inconsistent with
    claimed Saver provenance — including MA/DB files, which the reader
    accepts but the dialect validator does not.
    """

    option_line_ok = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("!"):
            continue
        if line.startswith("#"):
            tokens = tuple(line[1:].split())
            option_line_ok = tuple(token.casefold() for token in tokens) == (
                SAVER_OPTION_TOKENS
            )
        break
    if network.port_count == 1:
        s12_zero = True
        s22_zero = True
    else:
        s12_zero = all(matrix[0][1] == 0 for matrix in network.s_parameters)
        s22_zero = all(matrix[1][1] == 0 for matrix in network.s_parameters)
    return SaverDialect(
        option_line_ok=option_line_ok, s12_zero=s12_zero, s22_zero=s22_zero
    )


def _interpolate_crossing(
    frequencies: tuple[float, ...],
    values: tuple[float, ...],
    target: float,
    start: int,
    step: int,
) -> float | None:
    """First frequency, walking from ``start`` by ``step``, where the linear
    interpolation of ``values`` crosses ``target``; None when it never does."""

    index = start
    while 0 <= index + step < len(frequencies):
        first = values[index]
        second = values[index + step]
        if (first - target) * (second - target) <= 0 and second != first:
            fraction = (target - first) / (second - first)
            return frequencies[index] + fraction * (
                frequencies[index + step] - frequencies[index]
            )
        index += step
    return None


def extract_resonator(network: TouchstoneNetwork) -> ResonatorExtraction:
    """Extract f0/Q from the S11 dip of a series-RLC resonator sweep.

    f0 is the frequency of minimum |S11|; ``R = Re(Z(f0))`` with
    ``Z = Z0 (1 + S11) / (1 - S11)``; the half-power frequencies are
    where ``Im(Z) = +/-R`` (linearly interpolated), and
    ``Q = f0 / (f_upper - f_lower)``. For a 2-port network the S21 notch
    minimum is reported as a cross-check when the S11 dip exists. Note
    the inline-shunt two-port S11 *peaks* at resonance instead of
    dipping, so this function does not apply to the ``.s2p`` sweep — use
    :func:`extract_two_port_cross_check` for that. Raises ``ValueError``
    on a degenerate sweep (too few points, dip at the sweep edge,
    ``S11 == 1``, non-positive resistance, or missing half-power
    crossings).
    """

    frequencies = network.frequencies_hz
    if len(frequencies) < 3:
        raise ValueError("resonator extraction needs at least 3 frequency samples")
    s11 = tuple(matrix[0][0] for matrix in network.s_parameters)
    dip_index = min(range(len(s11)), key=lambda i: abs(s11[i]))
    if dip_index in (0, len(s11) - 1):
        raise ValueError("S11 dip sits at the sweep edge; the resonator is not captured")
    f0_hz = frequencies[dip_index]
    impedances: list[complex] = []
    for value in s11:
        if value == 1:
            raise ValueError("S11 == 1 makes the DUT impedance undefined")
        impedances.append(network.reference_ohm * (1 + value) / (1 - value))
    r_ohm = impedances[dip_index].real
    if not math.isfinite(r_ohm) or r_ohm <= 0:
        raise ValueError(f"extracted resonator resistance is not positive finite: {r_ohm}")
    imag_z = tuple(value.imag for value in impedances)
    f_lower = _interpolate_crossing(frequencies, imag_z, -r_ohm, dip_index, -1)
    f_upper = _interpolate_crossing(frequencies, imag_z, r_ohm, dip_index, 1)
    if f_lower is None or f_upper is None:
        raise ValueError("resonator half-power crossings not found in the sweep")
    bandwidth_hz = f_upper - f_lower
    if not math.isfinite(bandwidth_hz) or bandwidth_hz <= 0:
        raise ValueError("resonator bandwidth is not positive finite")
    q_value = f0_hz / bandwidth_hz
    s21_notch_f0: float | None = None
    if network.port_count == 2:
        s21 = tuple(matrix[1][0] for matrix in network.s_parameters)
        s21_notch_f0 = frequencies[min(range(len(s21)), key=lambda i: abs(s21[i]))]
    return ResonatorExtraction(
        f0_hz=f0_hz,
        q=q_value,
        r_ohm=r_ohm,
        f_lower_hz=f_lower,
        f_upper_hz=f_upper,
        bandwidth_hz=bandwidth_hz,
        s21_notch_f0_hz=s21_notch_f0,
    )


@dataclass(frozen=True, slots=True)
class TwoPortCrossCheck:
    """f0 cross-checks from a two-port sweep of the shunt resonator."""

    s21_notch_f0_hz: float
    s11_peak_f0_hz: float


def extract_two_port_cross_check(network: TouchstoneNetwork) -> TwoPortCrossCheck:
    """Cross-check f0 from a two-port sweep: the S21 notch minimum and
    the S11 peak (the inline-shunt two-port S11 peaks at resonance, it
    does not dip — see the module docstring). Raises ``ValueError`` on a
    one-port network or when the notch/peak sits at the sweep edge.
    """

    if network.port_count != 2:
        raise ValueError("two-port cross-check needs a 2-port network")
    frequencies = network.frequencies_hz
    if len(frequencies) < 3:
        raise ValueError("two-port cross-check needs at least 3 frequency samples")
    s11 = tuple(matrix[0][0] for matrix in network.s_parameters)
    s21 = tuple(matrix[1][0] for matrix in network.s_parameters)
    notch_index = min(range(len(s21)), key=lambda i: abs(s21[i]))
    peak_index = max(range(len(s11)), key=lambda i: abs(s11[i]))
    if notch_index in (0, len(s21) - 1):
        raise ValueError("S21 notch sits at the sweep edge; the resonator is not captured")
    if peak_index in (0, len(s11) - 1):
        raise ValueError("S11 peak sits at the sweep edge; the resonator is not captured")
    return TwoPortCrossCheck(
        s21_notch_f0_hz=frequencies[notch_index],
        s11_peak_f0_hz=frequencies[peak_index],
    )


class NanovnaSaverInput(BaseModel):
    """Explicit inputs for the fixed series-RLC smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    nanovna_saver_version: str = Field(default=NANOVNA_SAVER_VERSION, pattern=r"^0\.7\.3$")
    nanovna_saver_main_commit: str = Field(
        default=NANOVNA_SAVER_MAIN_COMMIT, min_length=40, max_length=40
    )
    nanovna_saver_tag_commit: str = Field(
        default=NANOVNA_SAVER_TAG_COMMIT, min_length=40, max_length=40
    )
    wheel_sha256: str = Field(default=NANOVNA_SAVER_WHEEL_SHA256, min_length=64, max_length=64)
    input_record: str = Field(default=INPUT_RECORD)
    driver_script: str = Field(default=DRIVER_SCRIPT)
    run_record: str = Field(default=RUN_RECORD)
    s1p_file: str = Field(default=S1P_FILE)
    s2p_file: str = Field(default=S2P_FILE)
    f0_hz: float = Field(default=F0_HZ, gt=0)
    q_true: float = Field(default=Q_TRUE, gt=0)
    r_ohm: float = Field(default=R_OHM, gt=0)
    z0_ohm: float = Field(default=Z0_OHM, gt=0)
    freq_start_hz: int = Field(default=FREQ_START_HZ, ge=0)
    freq_stop_hz: int = Field(default=FREQ_STOP_HZ, gt=0)
    point_count: int = Field(default=POINT_COUNT, ge=3)
    gate_max_rel_f0_error: float = Field(default=GATE_MAX_REL_F0_ERROR, gt=0)
    gate_max_rel_q_error: float = Field(default=GATE_MAX_REL_Q_ERROR, gt=0)
    inductance_h: float = Field(default=series_rlc_l_c(F0_HZ, Q_TRUE, R_OHM)[0], gt=0)
    capacitance_f: float = Field(default=series_rlc_l_c(F0_HZ, Q_TRUE, R_OHM)[1], gt=0)

    @model_validator(mode="after")
    def _model_consistent(self) -> "NanovnaSaverInput":
        if self.freq_start_hz >= self.f0_hz or self.f0_hz >= self.freq_stop_hz:
            raise ValueError("smoke-case frequencies must bracket f0")
        if (self.freq_stop_hz - self.freq_start_hz) % (self.point_count - 1) != 0:
            raise ValueError("smoke-case frequency grid must be integer Hz")
        expected_l, expected_c = series_rlc_l_c(self.f0_hz, self.q_true, self.r_ohm)
        if abs(self.inductance_h - expected_l) > 1e-12 * expected_l:
            raise ValueError("inductance_h is inconsistent with f0/Q/R")
        if abs(self.capacitance_f - expected_c) > 1e-12 * expected_c:
            raise ValueError("capacitance_f is inconsistent with f0/Q/R")
        return self


class NanovnaSaverRunAssessment(BaseModel):
    """Strict reading of a ``nanovna_saver_run.json`` plus its .s1p/.s2p."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.nanovna-saver-run\.v1$"
    )
    f0_hz: float = Field(gt=0)
    q: float = Field(gt=0)
    f0_rel_error: float = Field(ge=0)
    q_rel_error: float = Field(ge=0)
    s21_notch_f0_hz: float | None = Field(default=None, gt=0)
    s11_peak_f0_hz: float | None = Field(default=None, gt=0)
    dialect_valid: bool
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> NanovnaSaverInput:
    """The one predeclared smoke case, from the module-level truth."""

    return NanovnaSaverInput()


def _prefix_from_nanovna_saver_smoke(launcher: Path) -> Path | None:
    """Map a ``nanovna-saver-smoke`` path to the install prefix, or None.

    Layout is ``$PREFIX/bin/nanovna-saver-smoke`` (the install script's
    launcher); anything else is not our install.
    """

    absolute = launcher.absolute()
    if len(absolute.parts) >= 2 and absolute.parts[-2] == "bin":
        return Path(*absolute.parts[:-2])
    return None


def _locate_prefix_from_value(value: str | None) -> Path | None:
    """Resolve one explicit/env-var value to an install prefix."""

    if not value:
        return None
    candidate = Path(value).expanduser()
    if candidate.is_dir():
        if (candidate / "venv" / "bin" / "python").is_file() and (
            candidate / "bin" / NANOVNA_SAVER_SMOKE_LAUNCHER
        ).is_file():
            return candidate.absolute()
        return None
    if candidate.is_file():
        if candidate.name == NANOVNA_SAVER_SMOKE_LAUNCHER:
            return _prefix_from_nanovna_saver_smoke(candidate)
        if candidate.name == "python":
            venv_bin = candidate.parent
            if venv_bin.name == "bin" and venv_bin.parent.name == "venv":
                return venv_bin.parent.parent.absolute()
        return None
    resolved = shutil.which(value)
    if resolved:
        return _prefix_from_nanovna_saver_smoke(Path(resolved))
    return None


def _locate_nanovna_saver(explicit: str | None = None) -> Path | None:
    """Locate the isolated NanoVNA-Saver prefix without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_NANOVNA_SAVER`` (a prefix directory, the
    ``nanovna-saver-smoke`` launcher or the venv ``python``, or a ``PATH``
    name), ``nanovna-saver-smoke`` on ``PATH``, then the repository ``.tools``
    tree and every ``$HOME/.cache/textlayout-*`` directory. The path is made
    absolute WITHOUT resolving symlinks.
    """

    for value in (
        explicit,
        os.environ.get(NANOVNA_SAVER_ENV_VAR) if explicit is None else None,
    ):
        prefix = _locate_prefix_from_value(value)
        if prefix is not None:
            return prefix
        if value:
            return None
    resolved = shutil.which(NANOVNA_SAVER_SMOKE_LAUNCHER)
    if resolved:
        prefix = _prefix_from_nanovna_saver_smoke(Path(resolved))
        if prefix is not None:
            return prefix
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for candidate in sorted(root.glob(f"bin/{NANOVNA_SAVER_SMOKE_LAUNCHER}")):
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    prefix = _prefix_from_nanovna_saver_smoke(candidate)
                    if prefix is not None:
                        return prefix
            except OSError:
                continue
    return None


def discover_nanovna_saver(explicit: str | None = None) -> str | None:
    """Return the discovered isolated NanoVNA-Saver install prefix, or None.

    Discovery never installs, downloads, or executes a solver workload.
    """

    try:
        prefix = _locate_nanovna_saver(explicit)
    except (OSError, ValueError):
        return None
    return str(prefix) if prefix is not None else None


def _venv_python(prefix: Path) -> Path | None:
    """The isolated venv interpreter for one prefix, or None."""

    candidate = prefix / "venv" / "bin" / "python"
    return candidate if candidate.is_file() else None


def _venv_package_version(python: Path, package: str) -> str | None:
    """Version of ``package`` in the venv, via importlib.metadata, or None."""

    try:
        completed = subprocess.run(
            [
                str(python),
                "-c",
                f"import importlib.metadata; print(importlib.metadata.version({package!r}))",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    version = (completed.stdout or "").strip()
    return version or None


def _current_interpreter_has_nanovna_saver() -> bool:
    """True when ``NanoVNASaver`` is importable in the running interpreter.

    A module-level helper (rather than an inline ``find_spec`` call) so
    tests can neutralize the in-process fallback without patching
    ``importlib`` globally. ``find_spec`` never executes the package
    ``__init__`` (which would pull the Qt GUI), so this is safe.
    """

    return importlib.util.find_spec("NanoVNASaver") is not None


def nanovna_saver_python(explicit: str | None = None) -> str | None:
    """Path of the venv python that can run the upstream writer, or None.

    Prefers the isolated install; falls back to the current interpreter
    when ``NanoVNASaver`` is importable there (a developer install).
    """

    prefix = _locate_nanovna_saver(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return str(python)
    if _current_interpreter_has_nanovna_saver():
        return sys.executable
    return None


def nanovna_saver_version(explicit: str | None = None) -> str | None:
    """Version string of the discovered NanoVNA-Saver install, or None."""

    prefix = _locate_nanovna_saver(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return _venv_package_version(python, "NanoVNASaver")
    if _current_interpreter_has_nanovna_saver():
        try:
            import importlib.metadata

            return importlib.metadata.version("NanoVNASaver")
        except Exception:
            return None
    return None


def nanovna_saver_available(explicit: str | None = None) -> bool:
    """True only when the pinned NanoVNA-Saver 0.7.3 install is discoverable."""

    if nanovna_saver_python(explicit) is None:
        return False
    return nanovna_saver_version(explicit) == NANOVNA_SAVER_VERSION


def assess_nanovna_saver_run(
    run: dict[str, Any], s1p_path: str | Path, s2p_path: str | Path
) -> NanovnaSaverRunAssessment:
    """Validate a run record and its .s1p/.s2p, judging against the gates.

    f0/Q are recomputed here from the files themselves (read through the
    repository Touchstone reader, dialect-validated, extracted from the
    S11 dip), never trusted from the record's own flags: a record whose
    truth was altered, or a file whose S11 was tampered with, must fail.
    Raises ``ValueError`` on a malformed record or an unparseable file.
    """

    try:
        results = run["results"]
        truth = run["truth"]
        recorded_version = str(run["nanovna_saver_version"])
        solver_success = bool(results["solver_success"])
        return_code = int(results["return_code"])
        truth_f0 = float(truth["f0_hz"])
        truth_q = float(truth["q_true"])
        truth_r = float(truth["r_ohm"])
        truth_start = int(truth["freq_start_hz"])
        truth_stop = int(truth["freq_stop_hz"])
        truth_points = int(truth["point_count"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"NanoVNA-Saver run record is missing required fields: {exc}") from exc
    if not math.isfinite(truth_f0) or truth_f0 <= 0:
        raise ValueError("NanoVNA-Saver run record f0 is not positive finite")
    if not math.isfinite(truth_q) or truth_q <= 0:
        raise ValueError("NanoVNA-Saver run record Q is not positive finite")
    if not math.isfinite(truth_r) or truth_r <= 0:
        raise ValueError("NanoVNA-Saver run record R is not positive finite")
    canonical = default_input()
    truth_matches = (
        recorded_version == NANOVNA_SAVER_VERSION
        and truth_f0 == canonical.f0_hz
        and truth_q == canonical.q_true
        and truth_r == canonical.r_ohm
        and truth_start == canonical.freq_start_hz
        and truth_stop == canonical.freq_stop_hz
        and truth_points == canonical.point_count
    )
    try:
        s1p_text = Path(s1p_path).read_text(encoding="utf-8")
        s2p_text = Path(s2p_path).read_text(encoding="utf-8")
        s1p_network = read_touchstone(s1p_path)
        s2p_network = read_touchstone(s2p_path)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f"NanoVNA-Saver sweep files are missing or invalid: {exc}") from exc
    dialect_s1p = validate_saver_dialect(s1p_text, s1p_network)
    dialect_s2p = validate_saver_dialect(s2p_text, s2p_network)
    dialect_valid = dialect_s1p.valid and dialect_s2p.valid
    extraction = extract_resonator(s1p_network)
    f0_rel_error = abs(extraction.f0_hz - truth_f0) / truth_f0
    q_rel_error = abs(extraction.q - truth_q) / truth_q
    # The two-port cross-check comes from the .s2p: its S21 notch minimum
    # and its S11 peak (the inline-shunt two-port S11 peaks at resonance;
    # the dip extraction does not apply there).
    cross_check = extract_two_port_cross_check(s2p_network)
    s21_ok = (
        abs(cross_check.s21_notch_f0_hz - truth_f0) / truth_f0 <= GATE_MAX_REL_F0_ERROR
    )
    s11_peak_ok = (
        abs(cross_check.s11_peak_f0_hz - truth_f0) / truth_f0 <= GATE_MAX_REL_F0_ERROR
    )
    all_pass = (
        solver_success
        and return_code == 0
        and truth_matches
        and dialect_valid
        and f0_rel_error <= GATE_MAX_REL_F0_ERROR
        and q_rel_error <= GATE_MAX_REL_Q_ERROR
        and s21_ok
        and s11_peak_ok
    )
    return NanovnaSaverRunAssessment(
        record_schema=run["schema"],
        f0_hz=extraction.f0_hz,
        q=extraction.q,
        f0_rel_error=f0_rel_error,
        q_rel_error=q_rel_error,
        s21_notch_f0_hz=cross_check.s21_notch_f0_hz,
        s11_peak_f0_hz=cross_check.s11_peak_f0_hz,
        dialect_valid=dialect_valid,
        return_code=return_code,
        solver_success=solver_success,
        all_gates_pass=all_pass,
    )


@dataclass(frozen=True, slots=True)
class NanovnaSaverAdapter:
    """Fixed-probe NanoVNA-Saver adapter satisfying ``SolverAdapter``."""

    name: str = "nanovna-saver"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_nanovna_saver(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return nanovna_saver_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed resonator smoke-case inputs; no solve is run here.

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
                solver="nanovna-saver",
                readiness_level=0,
                reason=f"NanoVNA-Saver probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="nanovna-saver",
                readiness_level=0,
                reason=f"NanoVNA-Saver probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / inputs.input_record
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        driver = out / inputs.driver_script
        driver.write_text(_driver_source(), encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="nanovna-saver",
            readiness_level=2,
            reason="NanoVNA-Saver resonator probe inputs prepared; no solve run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "driver": str(driver),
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
        """Run the pinned upstream writer and extract f0/Q from its files."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="nanovna-saver",
                readiness_level=prepared.readiness_level,
                reason="Prepared NanoVNA-Saver run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = NanovnaSaverInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="nanovna-saver",
                readiness_level=prepared.readiness_level,
                reason=f"NanoVNA-Saver probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="nanovna-saver",
                readiness_level=prepared.readiness_level,
                reason=(
                    "NanoVNA-Saver 0.7.3 is not installed; returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            python = nanovna_saver_python(executable)
            if python is None:
                raise ValueError("NanoVNA-Saver 0.7.3 python disappeared after availability check")
            command = [python, inputs.driver_script, inputs.input_record]
            execution = run_subprocess(
                command,
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="nanovna-saver",
            )
            if execution.returncode != 0:
                raise ValueError(
                    f"NanoVNA-Saver sweep run failed with return code {execution.returncode}"
                )
            run_path = out / inputs.run_record
            s1p_path = out / inputs.s1p_file
            s2p_path = out / inputs.s2p_file
            record = json.loads(run_path.read_bytes())
            assessment = assess_nanovna_saver_run(record, s1p_path, s2p_path)
            all_pass = assessment.all_gates_pass
            require_artifact(run_path, "NanoVNA-Saver run record")
            require_artifact(s1p_path, "NanoVNA-Saver .s1p sweep")
            require_artifact(s2p_path, "NanoVNA-Saver .s2p sweep")
            require_artifact(execution.stdout_path, "NanoVNA-Saver stdout")
            require_artifact(execution.stderr_path, "NanoVNA-Saver stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="nanovna-saver",
                readiness_level=prepared.readiness_level,
                reason=f"NanoVNA-Saver sweep run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        quantities: dict[str, Any] = {
            "f0_hz": assessment.f0_hz,
            "q": assessment.q,
            "f0_rel_error": assessment.f0_rel_error,
            "q_rel_error": assessment.q_rel_error,
            "s21_notch_f0_hz": assessment.s21_notch_f0_hz,
            "s11_peak_f0_hz": assessment.s11_peak_f0_hz,
            "dialect_valid": assessment.dialect_valid,
            "f0_comparison": target_comparison(
                assessment.f0_hz,
                F0_HZ,
                GATE_MAX_REL_F0_ERROR * 100.0,
                "series-RLC resonator frequency f0",
            ),
            "all_gates_pass": all_pass,
            "nanovna_saver_version": record["nanovna_saver_version"],
            "nanovna_saver_tag_commit": NANOVNA_SAVER_TAG_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / inputs.run_record),
                "s1p": str(s1p_path),
                "s2p": str(s2p_path),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="nanovna-saver",
            readiness_level=4 if all_pass else 3,
            reason=(
                "NanoVNA-Saver 0.7.3 upstream writer produced Saver-dialect "
                ".s1p/.s2p sweeps whose extracted f0/Q agree with the "
                "series-RLC model within the gates."
                if all_pass
                else "NanoVNA-Saver 0.7.3 sweep executed; the f0/Q gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                assessment.q,
                Q_TRUE,
                GATE_MAX_REL_Q_ERROR * 100.0,
                "series-RLC resonator quality factor",
            ),
            warnings=(
                "Fixed series-RLC resonator probe only; not a hardware "
                "measurement, calibration, filter-analysis, or full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"NanoVNA-Saver {record['nanovna_saver_version']}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> NanovnaSaverRunAssessment:
        """Read a ``nanovna_saver_run.json`` and its .s1p/.s2p, judging the gates."""

        path = Path(output)
        directory = path if path.is_dir() else path.parent
        run_path = directory / RUN_RECORD
        try:
            record = json.loads(run_path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"NanoVNA-Saver run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("NanoVNA-Saver run record is not a JSON object")
        return assess_nanovna_saver_run(record, directory / S1P_FILE, directory / S2P_FILE)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        """Build the shared-contract record for the extracted Q.

        The error is recomputed from the extracted and model Q values,
        never copied from a caller-supplied pass flag, and the contract
        itself rejects a PHYSICS_VERIFIED claim that lacks a solver, a
        parser, an extracted value, or existing non-empty solver outputs.
        """

        quantities = result.extracted_quantities
        extracted = quantities.get("q")
        target = Q_TRUE
        if isinstance(extracted, (int, float)) and math.isfinite(extracted) and target != 0:
            error_pct: float | None = abs(float(extracted) - float(target)) / float(target) * 100.0
        else:
            error_pct = None
        return QuantityEvidence(
            quantity=("series-RLC resonator quality factor Q vs model Q = 100"),
            target_value=float(target),
            target_unit="1",
            extracted_value=(float(extracted) if isinstance(extracted, (int, float)) else None),
            extracted_unit="1",
            analytical_value=float(target),
            analytical_model="series RLC shunt resonator, Q = omega0 * L / R (R = 50 ohm)",
            error_percent=error_pct,
            tolerance_percent=GATE_MAX_REL_Q_ERROR * 100.0,
            status=status,
            solver=result.solver_version or "NanoVNA-Saver 0.7.3",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [result.artifacts[key] for key in ("input", "driver") if key in result.artifacts]
            ),
            output_files=(
                [
                    result.artifacts[key]
                    for key in ("run", "s1p", "s2p", "stdout", "stderr")
                    if key in result.artifacts
                ]
            ),
            parser="textlayout.solvers.nanovna_saver_adapter.NanovnaSaverAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        A hand-built ``SimulationResult`` with ``all_gates_pass=True``
        but no extracted Q/f0, no in-tolerance target comparisons, or no
        retained solver outputs must not verify: the shared evidence
        contract is the only place the PHYSICS_VERIFIED claim can be
        minted. Both the Q comparison (the headline ``target_comparison``)
        and the f0 gate must be in tolerance. The f0 gate is recomputed
        here from the extracted ``f0_hz`` against ``F0_HZ`` (Codex
        review, PR #140, P2) — a supplied ``f0_comparison`` flag saying
        ``within_tolerance`` is never trusted on its own.
        """

        if result.solver != "nanovna-saver" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        f0_value = result.extracted_quantities.get("f0_hz")
        if (
            not isinstance(f0_value, (int, float))
            or not math.isfinite(f0_value)
            or abs(float(f0_value) - F0_HZ) / F0_HZ > GATE_MAX_REL_F0_ERROR
        ):
            return False
        f0_comparison = result.extracted_quantities.get("f0_comparison")
        if not isinstance(f0_comparison, dict) or f0_comparison.get("within_tolerance") is not True:
            return False
        try:
            self._quantity_evidence(result, EvidenceStatus.PHYSICS_VERIFIED)
        except (EvidenceError, ValidationError):
            return False
        return True

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the f0/Q extracted from the upstream
        NanoVNA-Saver 0.7.3 writer's Saver-dialect .s1p/.s2p sweeps of a
        series-RLC shunt resonator agree with the known model values
        (f0 = 5.0 GHz, Q = 100) within the stated gates. No hardware
        measurement, calibration, filter-analysis, or full-toolkit claim
        is implied.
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
            "schema": "textlayout.nanovna-saver-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "nanovna-saver",
            "required_nanovna_saver_version": NANOVNA_SAVER_VERSION,
            "source_pin": NANOVNA_SAVER_TAG_COMMIT,
            "source_main_commit": NANOVNA_SAVER_MAIN_COMMIT,
            "wheel_sha256": NANOVNA_SAVER_WHEEL_SHA256,
            "quantity": "series-RLC resonator quality factor Q vs model Q = 100",
            "gates": {
                "max_rel_f0_error": GATE_MAX_REL_F0_ERROR,
                "max_rel_q_error": GATE_MAX_REL_Q_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.nanovna_saver_adapter.NanovnaSaverAdapter.parse",
            "result": result.to_dict(),
        }


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


__all__ = [
    "F0_HZ",
    "FREQ_START_HZ",
    "FREQ_STOP_HZ",
    "GATE_MAX_REL_F0_ERROR",
    "GATE_MAX_REL_Q_ERROR",
    "NANOVNA_SAVER_CACHE_DIRNAME",
    "NANOVNA_SAVER_ENV_VAR",
    "NANOVNA_SAVER_LICENSE",
    "NANOVNA_SAVER_MAIN_COMMIT",
    "NANOVNA_SAVER_SMOKE_LAUNCHER",
    "NANOVNA_SAVER_SOURCE",
    "NANOVNA_SAVER_TAG_COMMIT",
    "NANOVNA_SAVER_VERSION",
    "NANOVNA_SAVER_WHEEL",
    "NANOVNA_SAVER_WHEEL_SHA256",
    "NUMPY_VERSION",
    "POINT_COUNT",
    "PYSERIAL_VERSION",
    "PYSIDE6_VERSION",
    "Q_TRUE",
    "R_OHM",
    "SCIPY_VERSION",
    "SAVER_OPTION_TOKENS",
    "Z0_OHM",
    "NanovnaSaverAdapter",
    "NanovnaSaverInput",
    "NanovnaSaverRunAssessment",
    "ResonatorExtraction",
    "SaverDialect",
    "TwoPortCrossCheck",
    "default_input",
    "discover_nanovna_saver",
    "extract_resonator",
    "extract_two_port_cross_check",
    "assess_nanovna_saver_run",
    "nanovna_saver_available",
    "nanovna_saver_python",
    "nanovna_saver_version",
    "series_rlc_l_c",
    "validate_saver_dialect",
]
