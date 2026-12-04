"""Typed PyCircuit adapter: series-RC low-pass AC sweep + step-response probe.

PyCircuit (``github.com/henjo/pycircuit``, Henrik Johansson and
contributors) is a circuit analysis environment written in Python,
released under the BSD 3-Clause license (see
``docs/integrations/pycircuit.md`` for the source/license review). It
builds circuits as Python objects (``pycircuit.circuit.SubCircuit``),
runs its own DC / AC / transient / noise / small-signal analyses
in-process, and hands the results back as polars waveforms (read back
here as NumPy arrays) -- the Python programmatic layer over its own
circuit-analysis implementation, not a binding to another engine. That
is what distinguishes this item from the pillar-6 neighbours: #051
covers the native ngspice batch engine, #052 the Xyce batch engine,
#053 the PySpice programmatic layer over the ngspice shared library,
#054 the OpenVAF Verilog-A compiler, #055 the Xschem schematic
editor, #056 the SPICE OPUS console engine, and #057 Ahkab's own
pure-Python SPICE engine. This item covers PyCircuit's own capability
-- building a circuit with PyCircuit's Python API and running
PyCircuit's own AC and transient solvers on it. The numbers below are
PyCircuit's own run, compared here against the same exact RC truth as
#051-#057 (and cross-checked against ngspice #051's verified numbers,
which are a cross-check, not a source).

The bounded scope is the one deterministic probe that can be executed
on this machine and checked against predeclared truth with an
independent re-read: a series RC low-pass (``R = 1 kOhm``,
``C = 10 nF``, ``RC = 10 us``, ``fc = 1/(2*pi*R*C) =
15915.494309189533 Hz``) built twice with PyCircuit's Python API --
once with a 1 V AC source, once with a 1 V DC source stepped from a
zero initial state -- swept AC log 100 Hz-1 MHz (41 points), plus the
same circuit's unit-step response (transient 0.1 us step to 50 us,
trapezoidal integration) sampled on the solver's adaptive grid. Two
circuits of the one RC pair are unavoidable: PyCircuit's AC analysis
reads the source's ``vac`` amplitude, while the transient reads its
DC value from a zero initial state; one source element cannot serve
both analyses with the right excitation. The predeclared truth is
first-principles circuit theory, not a fitted number:

* AC: ``H(f) = 1 / (1 + j*f/fc)``, so ``|H(f)| = 1/sqrt(1+(f/fc)^2)``
  and ``phase(f) = -atan(f/fc)``. At the grid point nearest ``fc``
  (``15848.93192461114 Hz``) the exact magnitude is
  ``0.7085869683561585``; the PyCircuit run returns
  ``0.7085869683561583`` (relative error 3.133625297119839e-16).
* Transient: the unit-step response is exactly
  ``Vout(t) = 1 - exp(-t/(R*C))``; values at the target times are
  read by linear interpolation between the two bracketing solver
  samples on the adaptive grid (the grid starts at 0.1 us, not 0,
  and ends exactly at 50 us; the coverage gate allows one 0.1 us
  step of slack at each end).

The adapter never imports PyCircuit itself: the probe driver
(``DRIVER_SOURCE``, written into the output directory by
``prepare()``) runs under the discovered PyCircuit Python -- the
isolated venv at ``$HOME/.cache/textlayout-pycircuit-058`` or the
``TEXTLAYOUT_PYCIRCUIT`` override -- and writes a JSON results file;
the adapter re-reads it with stdlib only, analyses it, and gates it.
Core works with PyCircuit absent: ``prepare()`` succeeds and
``execute()`` returns ``SKIPPED_SOLVER_ABSENT``.

Version identity, recorded not hidden: PyCircuit has no releases,
no tags, and no ``__version__`` attribute; its distribution version
is the placeholder ``"0.0"``. The pin is therefore the upstream
master commit ``478ff7035ccd659ec60f9f97add9a68208c51c50``
(2026-10-04), fetched as the codeload tarball (339,036 bytes,
sha256 ``383d9bf0bfdae5f3283e32665e2021075398afcabadab3bf1ceafee8000fb5aa``).
The version probe verifies the pin at runtime: it reads the
installed distribution's ``direct_url.json`` (pip records the
archive hash for a local-file install, or the git commit id for a
git install) and requires the tarball hash or the commit id to match
the pin -- so a bare ``"0.0"`` from any other source is refused.
PyCircuit requires Python >= 3.11; the pinned install was verified
on Python 3.12.3 (system python3.12) and the adapter accepts 3.11
or 3.12. No PyCircuit source is patched.

One PyCircuit behaviour is recorded, not hidden: its transient
solver's default backward-Euler integration (``method="euler"``)
carries a first-order discretisation error on this probe (worst
relative error 2.515e-03 at 10 us on the 0.1 us grid), so the driver
selects PyCircuit's documented trapezoidal integration
(``method="trap"``, a parameter of its ``Transient`` analysis, not a
patch); the trapezoidal run's worst relative error is 2.467e-05.
The transient grid is adaptive (504 points for the trapezoidal run,
not the 501 a fixed 0.1 us grid would give).

No JJ transient, no DC sweep, no noise, no distortion, no
sensitivity, no Monte Carlo, no Verilog-A/OSDI device, no
pole-zero or symbolic analysis, no netlist-file import, no GUI,
and no full-toolkit claim is covered.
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
from textlayout.solvers.base import (
    require_artifact,
    run_subprocess,
)

PYCIRCUIT_SOURCE = "https://github.com/henjo/pycircuit"
PYCIRCUIT_HOMEPAGE = "https://henjo.github.io/pycircuit/"
#: Pinned source: master commit 478ff7035ccd659ec60f9f97add9a68208c51c50
#: (2026-10-04, "Merge pull request #19"). Upstream has no tags and
#: no releases; there is no PyPI release of this project (PyPI
#: `pycircuit` 0.0.1 is David Craven's unrelated 2017 circuit
#: description library), so the commit -- fetched as the codeload
#: tarball, hash- and size-verified -- is the pin.
PYCIRCUIT_COMMIT = "478ff7035ccd659ec60f9f97add9a68208c51c50"
PYCIRCUIT_COMMIT_DATE = "2026-10-04"
PYCIRCUIT_TARBALL_SHA256 = (
    "383d9bf0bfdae5f3283e32665e2021075398afcabadab3bf1ceafee8000fb5aa"
)
PYCIRCUIT_TARBALL_BYTES = 339036
#: Distribution version is the placeholder "0.0" (pyproject
#: `version = "0.0"`); there is no `pycircuit.__version__`.
PYCIRCUIT_DIST_VERSION = "0.0"
PYCIRCUIT_LICENSE = "BSD-3-Clause"
#: PyCircuit requires Python >= 3.11; the pinned install was
#: verified on Python 3.12.3 and the adapter accepts 3.11 or 3.12.
PYTHON_MAJOR = 3
PYTHON_MINORS = (11, 12)
PYTHON_MINOR = 12
#: Dependency versions resolved for the pinned commit on 2026-12-04
#: (the install pins the direct dependencies; the transitive set is
#: recorded in the evidence pack's pip freeze).
NUMPY_VERSION = "2.5.5"
SCIPY_VERSION = "1.18.1"
SYMPY_VERSION = "1.14.0"
JAX_VERSION = "0.12.1"
JAXLIB_VERSION = "0.12.1"
PYDOT_VERSION = "4.0.1"
POLARS_WAVEFORM_VERSION = "0.1.0"
PYTEST_XDIST_VERSION = "3.8.0"
PANDAS_VERSION = "3.1.2"
POLARS_VERSION = "2.2.0"
MPMATH_VERSION = "1.3.0"
PYCIRCUIT_ENV_VAR = "TEXTLAYOUT_PYCIRCUIT"
PYCIRCUIT_CACHE_DIRNAME = "textlayout-pycircuit-058"

#: Fixed smoke case: the series-RC low-pass probe (``PycircuitProbe``).
#: Two PyCircuit-built circuits of the one RC pair (see the module
#: docstring: one source element cannot serve both analyses).
COMPONENT_NAME = "PycircuitProbe"
DRIVER_FILE = "PycircuitProbe-driver.py"
INPUT_FILE = "pycircuit_smoke_input.json"
RESULTS_FILE = "pycircuit_probe_results.json"
RUN_RECORD_FILE = "pycircuit_run.json"
RESISTANCE_OHM = 1000.0
CAPACITANCE_F = 10e-9
#: RC = 10 us; fc = 1/(2*pi*R*C) = 15915.494309189533 Hz.
RC_SECONDS = RESISTANCE_OHM * CAPACITANCE_F
CUTOFF_HZ = 1.0 / (2.0 * math.pi * RC_SECONDS)
AC_AMPLITUDE_V = 1.0
AC_START_HZ = 100.0
AC_STOP_HZ = 1e6
#: PyCircuit's AC `solve(freqs=...)` takes the full frequency array:
#: 41 points over 100 Hz-1 MHz.
AC_POINT_COUNT = 41
EXPECTED_AC_POINT_COUNT = 41
STEP_AMPLITUDE_V = 1.0
#: PyCircuit's documented trapezoidal integration for the transient
#: (see the module docstring: the default backward-Euler error on
#: this probe is 2.515e-03, the trapezoidal error 2.467e-05).
TRAN_METHOD = "trap"
TRAN_STEP_US = 0.1
TRAN_STOP_US = 50.0
#: Target times (us) for the step-response comparison, read by linear
#: interpolation between the bracketing solver samples.
TRAN_TARGET_TIMES_US = (10.0, 20.0, 30.0, 40.0, 50.0)
#: Gates: 1e-6 relative on AC magnitude and 1e-6 rad absolute on AC
#: phase; 1e-3 relative on the transient step response. The gates sit
#: far above the observed errors while still rejecting a wrong circuit,
#: case, or install (observed errors are recorded in the evidence pack
#: once the pinned install has run).
GATE_AC_MAX_REL_ERROR = 1e-6
GATE_AC_MAX_PHASE_ERROR_RAD = 1e-6
GATE_TRAN_MAX_REL_ERROR = 1e-3
GATE_AC_TOLERANCE_PCT = GATE_AC_MAX_REL_ERROR * 100.0
GATE_TRAN_TOLERANCE_PCT = GATE_TRAN_MAX_REL_ERROR * 100.0

#: The probe driver, written verbatim into the output directory by
#: ``prepare()`` and executed there by the discovered PyCircuit Python.
#: It is the only file that imports PyCircuit, so the core never does.
#: The driver takes the input JSON and the results JSON path as its
#: two arguments.
DRIVER_SOURCE = '#!/usr/bin/env python3\n"""PyCircuit probe driver (the script the adapter writes and runs).\n\nBuilds the series-RC low-pass from the case parameters in the input\nJSON, twice with PyCircuit\'s Python API -- once with a 1 V AC source\n(which PyCircuit\'s AC analysis reads via ``vac``) and once with a\n1 V DC source stepped from a zero initial state (which the transient\nreads) -- because one source element cannot serve both analyses.\nRuns both analyses in-process and writes the numeric results as JSON.\n\nUsage: PycircuitProbe-driver.py <input.json> <results.json>\n"""\n\nimport json\nimport sys\nfrom pathlib import Path\n\nimport numpy as np\n\nINPUT_PATH = Path(sys.argv[1])\nRESULTS_PATH = Path(sys.argv[2])\n\nimport pycircuit.circuit.circuit as _circuit  # noqa: E402\nfrom pycircuit.circuit import AC, C, R, VS, SubCircuit, gnd  # noqa: E402\nfrom pycircuit.circuit.transient import Transient  # noqa: E402\n\n_circuit.default_toolkit = _circuit.numeric\n\n\ndef build_circuit(params, source_kind):\n    """The one RC circuit, with the source type the analysis needs."""\n\n    circuit = SubCircuit()\n    net1 = circuit.add_node("net1")\n    net2 = circuit.add_node("net2")\n    if source_kind == "ac":\n        circuit["VS"] = VS(net1, gnd, vac=params["ac_amplitude_v"])\n    elif source_kind == "tran":\n        circuit["VS"] = VS(net1, gnd, v=params["step_amplitude_v"])\n    else:\n        raise ValueError(f"unknown source kind {source_kind!r}")\n    circuit["R1"] = R(net1, net2, r=params["resistance_ohm"])\n    circuit["C1"] = C(net2, gnd, c=params["capacitance_f"])\n    return circuit, net2\n\n\ndef main():\n    params = json.loads(INPUT_PATH.read_text(encoding="utf-8"))\n    # The AC analysis reads the source\'s vac amplitude; the transient\n    # reads its DC value from a zero initial state (x0=zeros), which is\n    # the unit step. The transient uses PyCircuit\'s documented\n    # trapezoidal integration (method="trap"): the default\n    # backward-Euler error on this probe is 2.515e-03, the trapezoidal\n    # error 2.467e-05.\n    ac_circuit, ac_out = build_circuit(params, "ac")\n    freqs = np.logspace(\n        np.log10(params["ac_start_hz"]),\n        np.log10(params["ac_stop_hz"]),\n        params["ac_point_count"],\n    )\n    ac_result = AC(ac_circuit).solve(freqs=freqs)\n    out_ac = np.asarray(ac_result.v("net2").to_numpy(), dtype=complex)\n    freqs = [float(f) for f in freqs]\n\n    tran_circuit, tran_out = build_circuit(params, "tran")\n    tran = Transient(tran_circuit, method=params["tran_method"])\n    tran_result = tran.solve(\n        tend=params["tran_stop_us"] * 1e-6,\n        timestep=params["tran_step_us"] * 1e-6,\n        x0=np.zeros(tran_circuit.n),\n    )\n    times = np.asarray(tran_result.sweep_values, dtype=float)\n    out_tran = np.asarray(tran_result.v(tran_out, gnd).to_numpy(), dtype=float)\n\n    result = {\n        "schema": "textlayout.pycircuit-probe-results.v1",\n        "pycircuit_commit": params["pycircuit_commit"],\n        "pycircuit_version": "0.0",\n        "python_version": ".".join(str(v) for v in sys.version_info[:3]),\n        "ac": {\n            "frequency_hz": freqs,\n            "out_re": [v.real for v in out_ac],\n            "out_im": [v.imag for v in out_ac],\n        },\n        "tran": {\n            "time_s": [float(t) for t in times],\n            "out_v": [float(v) for v in out_tran],\n        },\n    }\n    RESULTS_PATH.write_text(json.dumps(result, indent=2) + "\\n", encoding="utf-8")\n    print(\n        f"PyCircuit {result[\'pycircuit_commit\'][:12]} on Python {result[\'python_version\']}: "\n        f"AC {len(freqs)} points, transient {len(times)} points -> {RESULTS_PATH}"\n    )\n    return 0\n\n\nif __name__ == "__main__":\n    raise SystemExit(main())\n'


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


class PycircuitInput(BaseModel):
    """Explicit inputs for the fixed series-RC low-pass smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    pycircuit_commit: str = Field(
        default=PYCIRCUIT_COMMIT, min_length=40, max_length=40
    )
    pycircuit_tarball_sha256: str = Field(
        default=PYCIRCUIT_TARBALL_SHA256, min_length=64, max_length=64
    )
    python_major: int = Field(default=PYTHON_MAJOR)
    python_minor: int = Field(default=PYTHON_MINOR)
    numpy_version: str = Field(default=NUMPY_VERSION, pattern=r"^2\.5\.5$")
    scipy_version: str = Field(default=SCIPY_VERSION, pattern=r"^1\.18\.1$")
    sympy_version: str = Field(default=SYMPY_VERSION, pattern=r"^1\.14\.0$")
    jax_version: str = Field(default=JAX_VERSION, pattern=r"^0\.12\.1$")
    pydot_version: str = Field(default=PYDOT_VERSION, pattern=r"^4\.0\.1$")
    polars_waveform_version: str = Field(
        default=POLARS_WAVEFORM_VERSION, pattern=r"^0\.1\.0$"
    )
    component_name: str = Field(default=COMPONENT_NAME)
    resistance_ohm: float = Field(default=RESISTANCE_OHM, gt=0)
    capacitance_f: float = Field(default=CAPACITANCE_F, gt=0)
    cutoff_hz: float = Field(default=CUTOFF_HZ, gt=0)
    ac_amplitude_v: float = Field(default=AC_AMPLITUDE_V, gt=0)
    ac_start_hz: float = Field(default=AC_START_HZ, gt=0)
    ac_stop_hz: float = Field(default=AC_STOP_HZ, gt=0)
    ac_point_count: int = Field(default=AC_POINT_COUNT, gt=0)
    expected_ac_point_count: int = Field(default=EXPECTED_AC_POINT_COUNT, gt=0)
    step_amplitude_v: float = Field(default=STEP_AMPLITUDE_V, gt=0)
    tran_method: str = Field(default=TRAN_METHOD, pattern=r"^trap$")
    tran_step_us: float = Field(default=TRAN_STEP_US, gt=0)
    tran_stop_us: float = Field(default=TRAN_STOP_US, gt=0)
    tran_target_times_us: tuple[float, ...] = Field(default=TRAN_TARGET_TIMES_US)


class PycircuitProbeResults(BaseModel):
    """Strict reading of a ``pycircuit_probe_results.json`` driver output."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.pycircuit-probe-results\.v1$",
    )
    pycircuit_commit: str = Field(pattern=r"^478ff7035ccd659ec60f9f97add9a68208c51c50$")
    pycircuit_version: str = Field(pattern=r"^0\.0$")
    python_version: str = Field(pattern=r"^3\.(11|12)\.")
    ac_frequency_hz: list[float] = Field(min_length=1)
    ac_out_re: list[float] = Field(min_length=1)
    ac_out_im: list[float] = Field(min_length=1)
    tran_time_s: list[float] = Field(min_length=1)
    tran_out_v: list[float] = Field(min_length=1)


class PycircuitRunAssessment(BaseModel):
    """Strict reading of a ``pycircuit_run.json`` produced by this adapter."""

    # ``populate_by_name`` lets the constructor take the field name even
    # though input JSON uses the ``schema`` alias (see ``record_schema``).
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    # ``schema`` is taken on BaseModel itself, so the run-record schema string
    # lives under ``record_schema`` and is read from the JSON ``schema`` key.
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.pycircuit-probe-run\.v1$"
    )
    pycircuit_commit: str = Field(
        pattern=r"^478ff7035ccd659ec60f9f97add9a68208c51c50$"
    )
    pycircuit_version: str = Field(pattern=r"^0\.0$")
    python_version: str = Field(pattern=r"^3\.(11|12)\.")
    ac_point_count: int = Field(ge=0)
    ac_worst_rel_mag_error: float = Field(ge=0)
    ac_worst_phase_error_rad: float = Field(ge=0)
    ac_nearest_fc_freq_hz: float = Field(gt=0)
    ac_nearest_fc_mag: float = Field(gt=0)
    ac_nearest_fc_exact: float = Field(gt=0)
    ac_nearest_fc_rel_error: float = Field(ge=0)
    tran_point_count: int = Field(ge=0)
    tran_worst_rel_error: float = Field(ge=0)
    tran_t_start_s: float = Field(ge=0)
    tran_t_end_s: float = Field(ge=0)
    results_sha256: str = Field(min_length=64, max_length=64)
    results_bytes: int = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> PycircuitInput:
    """The one predeclared smoke case, from the module-level truth."""

    return PycircuitInput()


@dataclass(frozen=True, slots=True)
class PycircuitAcTrace:
    """An AC sweep (frequency, complex v(out)) read back from PyCircuit."""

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
class PycircuitTranTrace:
    """A transient trace (time, v(out)) read back from PyCircuit."""

    times_s: tuple[float, ...]
    voltages_v: tuple[float, ...]

    @property
    def sample_count(self) -> int:
        return len(self.times_s)

    def interpolated(self, time_s: float) -> float:
        """Linear interpolation to ``time_s`` between bracketing samples.

        The solver grid is non-uniform (adaptive stepping capped at
        the 0.1 us ``tmax``), so the comparison times are read by
        interpolation, not by index. The interpolation error is bounded
        by ``(h^2/8)*|V''| <= 1.25e-5 V`` for the 0.1 us grid
        (``|V''| = exp(-t/RC)/RC^2 <= 1e10 V/s^2``).
        """

        if time_s < self.times_s[0] or time_s > self.times_s[-1]:
            raise ValueError(
                f"pycircuit tran interpolation time {time_s} s is outside "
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


def parse_pycircuit_results(data: bytes) -> tuple[PycircuitAcTrace, PycircuitTranTrace]:
    """Parse and strictly validate a driver results JSON document.

    Raises ``ValueError`` on a non-JSON document, a wrong schema or
    version, mismatched series lengths, a non-finite value, or a
    non-increasing sweep coordinate. The traces are returned
    unmodified; gating happens in :func:`analyse_ac` /
    :func:`analyse_tran` / :func:`gate_results`.
    """

    try:
        raw = json.loads(data)
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"pycircuit results are not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("pycircuit results are not a JSON object")
    try:
        results = PycircuitProbeResults.model_validate(
            {
                "schema": raw.get("schema"),
                "pycircuit_commit": raw.get("pycircuit_commit"),
                "pycircuit_version": raw.get("pycircuit_version"),
                "python_version": raw.get("python_version"),
                "ac_frequency_hz": (raw.get("ac") or {}).get("frequency_hz"),
                "ac_out_re": (raw.get("ac") or {}).get("out_re"),
                "ac_out_im": (raw.get("ac") or {}).get("out_im"),
                "tran_time_s": (raw.get("tran") or {}).get("time_s"),
                "tran_out_v": (raw.get("tran") or {}).get("out_v"),
            }
        )
    except (TypeError, ValueError, ValidationError) as exc:
        raise ValueError(f"pycircuit results are missing or invalid: {exc}") from exc
    if results.python_version.split(".")[0] != str(PYTHON_MAJOR) or (
        int(results.python_version.split(".")[1]) not in PYTHON_MINORS
    ):
        raise ValueError(
            f"pycircuit results report Python {results.python_version}, "
            f"expected {PYTHON_MAJOR}.11 or {PYTHON_MAJOR}.12"
        )
    if not (
        len(results.ac_frequency_hz)
        == len(results.ac_out_re)
        == len(results.ac_out_im)
    ):
        raise ValueError("pycircuit AC series have mismatched lengths")
    if len(results.tran_time_s) != len(results.tran_out_v):
        raise ValueError("pycircuit transient series have mismatched lengths")
    for label, series in (
        ("AC frequency", results.ac_frequency_hz),
        ("AC out_re", results.ac_out_re),
        ("AC out_im", results.ac_out_im),
        ("transient time", results.tran_time_s),
        ("transient out_v", results.tran_out_v),
    ):
        if not all(math.isfinite(value) for value in series):
            raise ValueError(f"pycircuit {label} series has a non-finite value")
    if any(
        results.ac_frequency_hz[i + 1] <= results.ac_frequency_hz[i]
        for i in range(len(results.ac_frequency_hz) - 1)
    ):
        raise ValueError("pycircuit AC frequency is not strictly increasing")
    if any(
        results.tran_time_s[i + 1] <= results.tran_time_s[i]
        for i in range(len(results.tran_time_s) - 1)
    ):
        raise ValueError("pycircuit transient time is not strictly increasing")
    return (
        PycircuitAcTrace(
            freqs_hz=tuple(results.ac_frequency_hz),
            re_v=tuple(results.ac_out_re),
            im_v=tuple(results.ac_out_im),
        ),
        PycircuitTranTrace(
            times_s=tuple(results.tran_time_s),
            voltages_v=tuple(results.tran_out_v),
        ),
    )


@dataclass(frozen=True, slots=True)
class PycircuitAcAnalysis:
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
class PycircuitTranAnalysis:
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
class PycircuitAnalysis:
    """The combined AC + transient analysis of one PycircuitProbe run."""

    ac: PycircuitAcAnalysis
    tran: PycircuitTranAnalysis


def analyse_ac(trace: PycircuitAcTrace) -> PycircuitAcAnalysis:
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
    return PycircuitAcAnalysis(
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


def analyse_tran(trace: PycircuitTranTrace) -> PycircuitTranAnalysis:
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
    return PycircuitTranAnalysis(
        sample_count=trace.sample_count,
        t_start_s=trace.times_s[0],
        t_end_s=trace.times_s[-1],
        target_times_us=TRAN_TARGET_TIMES_US,
        target_values_v=tuple(values),
        target_exact_v=tuple(exacts),
        target_rel_errors=tuple(errors),
        worst_rel_error=max(errors),
    )


def analyse_traces(ac: PycircuitAcTrace, tran: PycircuitTranTrace) -> PycircuitAnalysis:
    """Analyse one AC trace and one transient trace together."""

    return PycircuitAnalysis(ac=analyse_ac(ac), tran=analyse_tran(tran))


def gate_results(analysis: PycircuitAnalysis) -> dict[str, bool]:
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
            tran.t_start_s <= TRAN_STEP_US * 1e-6
            and abs(tran.t_end_s - TRAN_STOP_US * 1e-6) <= TRAN_STEP_US * 1e-6
        ),
        "tran_step_within_1e-3": tran.worst_rel_error <= GATE_TRAN_MAX_REL_ERROR,
    }


def assess_pycircuit_run(run: dict[str, Any]) -> PycircuitRunAssessment:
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
        raw = PycircuitRunAssessment.model_validate(
            {
                "schema": run["schema"],
                "pycircuit_commit": run["pycircuit_commit"],
                "pycircuit_version": run["pycircuit_version"],
                "python_version": run["python_version"],
                "ac_point_count": run["ac_point_count"],
                "ac_worst_rel_mag_error": results["ac_worst_rel_mag_error"],
                "ac_worst_phase_error_rad": results["ac_worst_phase_error_rad"],
                "ac_nearest_fc_freq_hz": results["ac_nearest_fc_freq_hz"],
                "ac_nearest_fc_mag": results["ac_nearest_fc_mag"],
                "ac_nearest_fc_exact": results["ac_nearest_fc_exact"],
                "ac_nearest_fc_rel_error": results["ac_nearest_fc_rel_error"],
                "tran_point_count": run["tran_point_count"],
                "tran_worst_rel_error": results["tran_worst_rel_error"],
                "tran_t_start_s": results["tran_t_start_s"],
                "tran_t_end_s": results["tran_t_end_s"],
                "results_sha256": run["results_sha256"],
                "results_bytes": run["results_bytes"],
                "return_code": results["return_code"],
                "solver_success": results["solver_success"],
                "all_gates_pass": run["all_gates_pass"],
            }
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"pycircuit run record is missing or invalid: {exc}") from exc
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
        raw.pycircuit_commit == PYCIRCUIT_COMMIT
        and raw.pycircuit_version == PYCIRCUIT_DIST_VERSION
        and raw.python_version.split(".")[0] == str(PYTHON_MAJOR)
        and int(raw.python_version.split(".")[1]) in PYTHON_MINORS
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
    return PycircuitRunAssessment.model_validate(
        {
            "schema": run["schema"],
            "pycircuit_commit": raw.pycircuit_commit,
            "pycircuit_version": raw.pycircuit_version,
            "python_version": raw.python_version,
            "ac_point_count": raw.ac_point_count,
            "ac_worst_rel_mag_error": raw.ac_worst_rel_mag_error,
            "ac_worst_phase_error_rad": raw.ac_worst_phase_error_rad,
            "ac_nearest_fc_freq_hz": raw.ac_nearest_fc_freq_hz,
            "ac_nearest_fc_mag": raw.ac_nearest_fc_mag,
            "ac_nearest_fc_exact": raw.ac_nearest_fc_exact,
            "ac_nearest_fc_rel_error": recomputed_rel["ac_nearest_fc_rel_error"],
            "tran_point_count": raw.tran_point_count,
            "tran_worst_rel_error": raw.tran_worst_rel_error,
            "tran_t_start_s": raw.tran_t_start_s,
            "tran_t_end_s": raw.tran_t_end_s,
            "results_sha256": raw.results_sha256,
            "results_bytes": raw.results_bytes,
            "return_code": raw.return_code,
            "solver_success": raw.solver_success,
            "all_gates_pass": passes,
        }
    )


def _resolve_prefix_dir(value: str) -> Path | None:
    """Resolve a PyCircuit install prefix directory to its venv python.

    A prefix lays out as ``$PREFIX/venv/bin/python``; a bare
    ``bin/python`` inside the directory is also accepted.
    """

    candidate = Path(value).expanduser()
    if not candidate.is_dir():
        return None
    for sub in (
        "venv/bin/python",
        "venv/bin/python.exe",
        "bin/python",
        "bin/python.exe",
        "python",
        "python.exe",
    ):
        sub_candidate = candidate / sub
        if sub_candidate.is_file() and os.access(sub_candidate, os.X_OK):
            return sub_candidate
    return None


def _locate_pycircuit_python(explicit: str | None = None) -> str | None:
    """Locate the PyCircuit Python without executing a workload.

    Order: an explicit path (a python executable, an install-prefix
    directory, or a ``PATH`` name), ``TEXTLAYOUT_PYCIRCUIT`` (same
    forms), then the isolated install under the repository ``.tools``
    tree and every ``$HOME/.cache/textlayout-*`` directory. The
    current interpreter is deliberately NOT a discovery surface:
    discovery must stay hermetic and explicit, so a PyCircuit install
    in another interpreter is used by pointing ``TEXTLAYOUT_PYCIRCUIT``
    at that interpreter. Returns the path string, or ``None`` when
    nothing is located.
    """

    for value in (explicit, os.environ.get(PYCIRCUIT_ENV_VAR) if explicit is None else None):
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
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        candidates = [root / "venv" / "bin" / "python", root / "venv" / "bin" / "python.exe"]
        if root.name != PYCIRCUIT_CACHE_DIRNAME:
            candidates = [
                root / PYCIRCUIT_CACHE_DIRNAME / "venv" / "bin" / "python",
                root / PYCIRCUIT_CACHE_DIRNAME / "venv" / "bin" / "python.exe",
            ]
        for candidate in candidates:
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    return str(candidate)
            except OSError:
                continue
    return None


def discover_pycircuit_python(explicit: str | None = None) -> str | None:
    """Return the discovered PyCircuit Python path, or ``None``.

    Discovery never installs, downloads, or executes a PyCircuit workload.
    """

    try:
        return _locate_pycircuit_python(explicit)
    except (OSError, ValueError):
        return None


_VERSION_PROBE_CODE = (
    "import sys, json, importlib.metadata as m; "
    "print(sys.version_info[0]); print(sys.version_info[1]); "
    "print(m.version('pycircuit')); "
    "print(m.distribution('pycircuit').read_text('direct_url.json') or ''); "
    "import pycircuit"
)
_VERSION_RE = re.compile(r"^0\.0$")
_TARBALL_HASH = f"sha256={PYCIRCUIT_TARBALL_SHA256}"


def _direct_url_matches_pin(direct_url_text: str) -> bool:
    """True only when the installed source is the pinned commit.

    pip records the archive hash for a local-file install and the git
    commit id for a git install; either must match the pin. A bare
    ``"0.0"`` distribution version proves nothing on its own.
    """

    try:
        direct_url = json.loads(direct_url_text)
    except (TypeError, ValueError):
        return False
    if not isinstance(direct_url, dict):
        return False
    archive_info = direct_url.get("archive_info") or {}
    if archive_info.get("hash") == _TARBALL_HASH:
        return True
    vcs_info = direct_url.get("vcs_info") or {}
    return vcs_info.get("commit_id") == PYCIRCUIT_COMMIT


def pycircuit_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered PyCircuit Python, or None.

    The probe runs the discovered Python with ``-c`` to print its
    major/minor version, the ``pycircuit`` distribution version, and
    the install's ``direct_url.json``; it executes no simulation. It
    returns the distribution version (``"0.0"``) only when the Python
    is 3.11 or 3.12 and the ``direct_url.json`` proves the installed
    source is the pinned commit (tarball hash or git commit id).
    """

    python = discover_pycircuit_python(explicit)
    if python is None:
        return None
    try:
        completed = subprocess.run(
            [python, "-c", _VERSION_PROBE_CODE],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    lines = (completed.stdout or "").strip().splitlines()
    if len(lines) != 4:
        return None
    try:
        major, minor = int(lines[0]), int(lines[1])
    except ValueError:
        return None
    if major != PYTHON_MAJOR or minor not in PYTHON_MINORS:
        return None
    version = lines[2].strip()
    if not _VERSION_RE.match(version):
        return None
    if not _direct_url_matches_pin(lines[3]):
        return None
    return version


def pycircuit_available(explicit: str | None = None) -> bool:
    """True only when the pinned PyCircuit commit is discoverable."""

    return pycircuit_version(explicit) == PYCIRCUIT_DIST_VERSION


class PycircuitAdapter:
    """Typed adapter for pinned PyCircuit commit 478ff70 on Python 3.11/3.12."""

    name = "pycircuit"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_pycircuit_python(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return pycircuit_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed series-RC low-pass smoke-case input; no PyCircuit run here.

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
                solver="pycircuit",
                readiness_level=0,
                reason=f"pycircuit probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="pycircuit",
                readiness_level=0,
                reason=f"pycircuit probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / INPUT_FILE
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        driver_path = out / DRIVER_FILE
        driver_path.write_text(DRIVER_SOURCE, encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="pycircuit",
            readiness_level=2,
            reason="pycircuit series-RC low-pass probe input prepared; no pycircuit run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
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
        """Run the PyCircuit probe driver and parse its results JSON."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="pycircuit",
                readiness_level=prepared.readiness_level,
                reason="Prepared pycircuit run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        # Resolve the output directory: prepare() may have been given a
        # relative path, and every path the child process sees must be
        # anchored at it (a relative driver path would otherwise be
        # resolved against the child's working directory, which IS the
        # output directory).
        out = Path(prepared.output_dir).resolve()
        artifacts = dict(prepared.artifacts)
        input_path = Path(artifacts.get("input", out / INPUT_FILE))
        if not input_path.is_file():
            input_path = out / INPUT_FILE
        try:
            # Validate only: the run is driven by the retained input
            # file, not by a re-parsed model.
            PycircuitInput.model_validate_json(input_path.read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="pycircuit",
                readiness_level=prepared.readiness_level,
                reason=f"pycircuit probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        artifacts["input"] = str(input_path.resolve())
        input_path = input_path.resolve()
        driver_path = Path(artifacts.get("driver", out / DRIVER_FILE))
        if not driver_path.is_file():
            driver_path = out / DRIVER_FILE
            driver_path.write_text(DRIVER_SOURCE, encoding="utf-8")
        driver_path = driver_path.resolve()
        artifacts["driver"] = str(driver_path)
        # Resolve the PyCircuit Python once and use that resolved path
        # for probing, execution, and hashing: a bare PATH name or an
        # install-prefix directory must never reach the hash step.
        # The path is made absolute with ``Path.absolute()``, NOT
        # ``Path.resolve()``: the venv python is a symlink to the
        # interpreter, and resolving it would run a different
        # interpreter (which has no PyCircuit) instead of the venv.
        python = discover_pycircuit_python(executable)
        if python is not None:
            python = str(Path(python).absolute())
        if python is None or pycircuit_version(python) != PYCIRCUIT_DIST_VERSION:
            return SimulationResult(
                status="skipped",
                solver="pycircuit",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned pycircuit commit 478ff70 on Python 3.11/3.12 "
                    "is not installed; returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        results_path = out / RESULTS_FILE
        record_path = out / RUN_RECORD_FILE
        # A re-run must never inherit the previous run's output: remove
        # any stale results JSON and run record before launching, so a
        # zero-exit launch that writes nothing is reported as failed
        # instead of re-promoting the old traces.
        for stale in (results_path, record_path):
            try:
                stale.unlink()
            except FileNotFoundError:
                pass
        started = time.perf_counter()
        try:
            execution = run_subprocess(
                [python, str(driver_path), str(input_path), str(results_path)],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="pycircuit",
            )
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="pycircuit",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pycircuit probe driver run timed out; partial output "
                    "retained in pycircuit logs."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=(python, str(driver_path), str(input_path), str(results_path)),
            )
        runtime = time.perf_counter() - started
        artifacts["stdout"] = str(execution.stdout_path)
        artifacts["stderr"] = str(execution.stderr_path)
        return_code = execution.returncode
        if return_code != 0:
            return SimulationResult(
                status="failed",
                solver="pycircuit",
                readiness_level=prepared.readiness_level,
                reason=(
                    f"pycircuit probe driver exited with return code {return_code}; "
                    "see pycircuit.stdout.txt / pycircuit.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=return_code,
                runtime_seconds=runtime,
                solver_version=f"pycircuit {PYCIRCUIT_DIST_VERSION}",
            )
        try:
            require_artifact(results_path, "pycircuit probe results JSON")
            results_bytes = results_path.read_bytes()
            results = json.loads(results_bytes)
            ac_trace, tran_trace = parse_pycircuit_results(results_bytes)
            analysis = analyse_traces(ac_trace, tran_trace)
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="pycircuit",
                readiness_level=prepared.readiness_level,
                reason=f"pycircuit output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=return_code,
                runtime_seconds=runtime,
                solver_version=f"pycircuit {PYCIRCUIT_DIST_VERSION}",
            )
        gates = gate_results(analysis)
        all_pass = all(gates.values())
        ac = analysis.ac
        tran = analysis.tran
        python_sha256 = hashlib.sha256(Path(python).read_bytes()).hexdigest()
        record = {
            "schema": "textlayout.pycircuit-probe-run.v1",
            "engine": (
                "pycircuit 0.0 PycircuitProbe: series RC low-pass "
                "(R 1 kOhm, C 10 nF, RC 10 us, fc 15915.494309189533 Hz), "
                "built twice with PyCircuit's Python API (one source element "
                "cannot serve both analyses): 1 V AC source, AC log sweep "
                "100 Hz-1 MHz (41 points), plus 1 V DC source stepped from "
                "a zero initial state, transient 0.1 us step to 50 us "
                "(trapezoidal integration); |H(f)| and phase compared "
                "against the exact H(f) = 1/(1 + j*f/fc), the step response "
                "(interpolated at 10/20/30/40/50 us) against "
                "Vout(t) = 1 - exp(-t/RC)"
            ),
            "producer": "textlayout.solvers.pycircuit_adapter.PycircuitAdapter.execute",
            "pycircuit_commit": PYCIRCUIT_COMMIT,
            "pycircuit_commit_date": PYCIRCUIT_COMMIT_DATE,
            "pycircuit_tarball_sha256": PYCIRCUIT_TARBALL_SHA256,
            "pycircuit_tarball_bytes": PYCIRCUIT_TARBALL_BYTES,
            "pycircuit_version": PYCIRCUIT_DIST_VERSION,
            "python_version": results["python_version"],
            "python_major": PYTHON_MAJOR,
            "python_minor": PYTHON_MINOR,
            "numpy_version": NUMPY_VERSION,
            "scipy_version": SCIPY_VERSION,
            "sympy_version": SYMPY_VERSION,
            "jax_version": JAX_VERSION,
            "jaxlib_version": JAXLIB_VERSION,
            "pydot_version": PYDOT_VERSION,
            "polars_waveform_version": POLARS_WAVEFORM_VERSION,
            "pytest_xdist_version": PYTEST_XDIST_VERSION,
            "pandas_version": PANDAS_VERSION,
            "polars_version": POLARS_VERSION,
            "mpmath_version": MPMATH_VERSION,
            "pycircuit_python": python,
            "pycircuit_python_sha256": python_sha256,
            "component_name": COMPONENT_NAME,
            "driver_file": DRIVER_FILE,
            "input_file": INPUT_FILE,
            "results_file": RESULTS_FILE,
            "command": list(execution.command),
            "results_sha256": hashlib.sha256(results_bytes).hexdigest(),
            "results_bytes": len(results_bytes),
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
                    "pinned commit / Python 3.12 install on Linux while still "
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
                DRIVER_FILE: hashlib.sha256(
                    Path(artifacts["driver"]).read_bytes()
                ).hexdigest(),
            },
            "output_file_hashes": {
                RESULTS_FILE: hashlib.sha256(results_bytes).hexdigest(),
            },
        }
        record_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        artifacts["run_record"] = str(record_path)
        artifacts["output_results"] = str(results_path)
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
            "tran_t_start_s": tran.t_start_s,
            "tran_t_end_s": tran.t_end_s,
            "results_sha256": hashlib.sha256(results_bytes).hexdigest(),
            "results_bytes": len(results_bytes),
            "return_code": return_code,
            "all_gates_pass": all_pass,
        }
        return SimulationResult(
            status="executed",
            solver="pycircuit",
            readiness_level=4 if all_pass else 3,
            reason=(
                "pycircuit 0.0 series-RC low-pass probe executed; the AC "
                "transfer function and the transient step response agree "
                "with the predeclared exact RC values within the gates."
                if all_pass
                else "pycircuit 0.0 series-RC low-pass probe executed; a gate failed."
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
                    "device, pole-zero or symbolic analysis, netlist-file "
                    "import, GUI, or full-toolkit claim."
                ),
            ),
            command=execution.command,
            return_code=return_code,
            runtime_seconds=runtime,
            solver_version=f"pycircuit {PYCIRCUIT_DIST_VERSION}",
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

    def parse(self, output: Path) -> PycircuitRunAssessment:
        """Read a ``pycircuit_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"pycircuit run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise TypeError("pycircuit run record is not a JSON object")
        return assess_pycircuit_run(record)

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
            solver=f"pycircuit {PYCIRCUIT_DIST_VERSION}",
            command=" ".join(result.command) if result.command else None,
            input_files=[
                result.artifacts[key]
                for key in ("input", "driver")
                if key in result.artifacts
            ],
            output_files=(
                [result.artifacts["output_results"]]
                if "output_results" in result.artifacts
                else []
            ),
            parser="textlayout.solvers.pycircuit_adapter.PycircuitAdapter.parse",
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

        if result.solver != "pycircuit" or result.status != "executed":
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

        The claim is explicit: the pinned PyCircuit commit
        series-RC low-pass probe (1 kOhm, 10 nF, two PyCircuit-built
        circuits of the one RC pair: 1 V AC source, AC log sweep
        100 Hz-1 MHz, 41 points, plus 1 V DC source stepped from a
        zero initial state, transient 0.1 us step to 50 us with
        trapezoidal integration) produces an AC transfer function
        and a step response that agree with the predeclared exact RC
        values within the stated gates. No JJ transient, DC sweep,
        noise, distortion, Monte Carlo, Verilog-A/OSDI device,
        pole-zero or symbolic analysis, netlist-file import, GUI, or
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
            quantity_evidence = self._quantity_evidence(result, status).model_dump(
                mode="json"
            )
        return {
            "schema": "textlayout.pycircuit-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "pycircuit",
            "required_pycircuit_commit": PYCIRCUIT_COMMIT,
            "pycircuit_commit": PYCIRCUIT_COMMIT,
            "pycircuit_tarball_sha256": PYCIRCUIT_TARBALL_SHA256,
            "pycircuit_version": PYCIRCUIT_DIST_VERSION,
            "python_major": PYTHON_MAJOR,
            "python_minor": PYTHON_MINOR,
            "numpy_version": NUMPY_VERSION,
            "scipy_version": SCIPY_VERSION,
            "sympy_version": SYMPY_VERSION,
            "jax_version": JAX_VERSION,
            "pydot_version": PYDOT_VERSION,
            "polars_waveform_version": POLARS_WAVEFORM_VERSION,
            "source_pin": PYCIRCUIT_COMMIT,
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
            "parser": "textlayout.solvers.pycircuit_adapter.PycircuitAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "AC_AMPLITUDE_V",
    "AC_POINT_COUNT",
    "AC_START_HZ",
    "AC_STOP_HZ",
    "CAPACITANCE_F",
    "COMPONENT_NAME",
    "CUTOFF_HZ",
    "DRIVER_FILE",
    "DRIVER_SOURCE",
    "EXPECTED_AC_POINT_COUNT",
    "GATE_AC_MAX_PHASE_ERROR_RAD",
    "GATE_AC_MAX_REL_ERROR",
    "GATE_AC_TOLERANCE_PCT",
    "GATE_TRAN_MAX_REL_ERROR",
    "GATE_TRAN_TOLERANCE_PCT",
    "INPUT_FILE",
    "JAXLIB_VERSION",
    "JAX_VERSION",
    "MPMATH_VERSION",
    "NUMPY_VERSION",
    "PANDAS_VERSION",
    "POLARS_VERSION",
    "POLARS_WAVEFORM_VERSION",
    "PYCIRCUIT_CACHE_DIRNAME",
    "PYCIRCUIT_COMMIT",
    "PYCIRCUIT_COMMIT_DATE",
    "PYCIRCUIT_DIST_VERSION",
    "PYCIRCUIT_ENV_VAR",
    "PYCIRCUIT_HOMEPAGE",
    "PYCIRCUIT_LICENSE",
    "PYCIRCUIT_SOURCE",
    "PYCIRCUIT_TARBALL_BYTES",
    "PYCIRCUIT_TARBALL_SHA256",
    "PYDOT_VERSION",
    "PYTEST_XDIST_VERSION",
    "PYTHON_MAJOR",
    "PYTHON_MINOR",
    "PYTHON_MINORS",
    "RC_SECONDS",
    "RESISTANCE_OHM",
    "RESULTS_FILE",
    "RUN_RECORD_FILE",
    "SCIPY_VERSION",
    "STEP_AMPLITUDE_V",
    "SYMPY_VERSION",
    "TRAN_METHOD",
    "TRAN_STEP_US",
    "TRAN_STOP_US",
    "TRAN_TARGET_TIMES_US",
    "PycircuitAcAnalysis",
    "PycircuitAcTrace",
    "PycircuitAdapter",
    "PycircuitAnalysis",
    "PycircuitInput",
    "PycircuitProbeResults",
    "PycircuitRunAssessment",
    "PycircuitTranAnalysis",
    "PycircuitTranTrace",
    "ac_magnitude_exact",
    "ac_phase_exact_rad",
    "analyse_ac",
    "analyse_traces",
    "analyse_tran",
    "assess_pycircuit_run",
    "default_input",
    "discover_pycircuit_python",
    "gate_results",
    "parse_pycircuit_results",
    "pycircuit_available",
    "pycircuit_version",
    "rel_err",
    "tran_step_exact",
]
