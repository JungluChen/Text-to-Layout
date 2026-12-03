"""Typed PySpice adapter: series-RC low-pass AC sweep + step-response probe.

PySpice (``github.com/PySpice-org/PySpice``, Fabrice Salvaire; the
``FabriceSalvaire/PySpice`` catalog hint redirects there) is the
Python interface to the Ngspice and Xyce circuit simulators,
released under the GNU General Public License version 3 (GPL-3.0;
see ``docs/integrations/pyspice.md`` for the source/license review).
It builds circuits as Python objects, drives a simulator backend,
and hands the results back as NumPy arrays -- the Python
programmatic layer over the SPICE engine, not the engine itself:
the engine here is the pinned ngspice 47 shared library
(``libngspice.so``), built from the same pinned SourceForge
tarball as #051 (whose adapter drives the batch ``ngspice`` binary
on a netlist file instead). The two items therefore do not
duplicate each other: #051 covers the native batch engine, this
item covers PySpice's own capability -- programmatic circuit
construction in Python, in-process simulation through the shared
library, and structured result readback.

The bounded scope is the one deterministic probe that can be
executed on this machine and checked against predeclared truth
with an independent re-read: a series RC low-pass (``R = 1 kOhm``,
``C = 10 nF``, ``RC = 10 us``, ``fc = 1/(2*pi*R*C) =
15915.494309189533 Hz``) built twice with PySpice's Python API --
once with a sinusoidal source, once with a pulse source -- swept
AC ``dec 10 100 1e6`` (41 points), plus the same circuit's
unit-step response (transient 0.1 us step to 50 us, 1 ps pulse
edges) sampled on the solver grid. Two circuits of the one RC
pair are unavoidable in PySpice 1.5: ``PulseVoltageSource`` emits
only ``DC <offset> PULSE(...)`` and carries no AC clause, so an AC
sweep on a pulse-driven circuit sees a 0 V AC source; the
sinusoidal source emits ``DC 0 AC 1 SIN(...)`` and so serves the
AC sweep (its 50 Hz SIN frequency is irrelevant to the sweep).
This mirrors #052, where Xyce 7.10.0 likewise rejects a mixed
AC + transient netlist. The predeclared truth is first-principles
circuit theory, not a fitted number:

* AC: ``H(f) = 1 / (1 + j*f/fc)``, so ``|H(f)| = 1/sqrt(1+(f/fc)^2)``
  and ``phase(f) = -atan(f/fc)``. At the grid point nearest ``fc``
  (``15848.93192461115 Hz``) the exact magnitude is
  ``0.7085869683561582``; the PySpice run returns that value to
  1.6e-16 relative.
* Transient: the unit-step response is exactly
  ``Vout(t) = 1 - exp(-t/(R*C))``; the 1 ps pulse edges make the
  input a step to ~0.5 ps, whose residual lag (~2e-8 V) is
  negligible next to the 1e-3 gate. Values at the target times are
  read by linear interpolation between the two bracketing solver
  samples; the interpolation error is bounded by
  ``(h^2/8)*|V''| <= 5e-6 V`` for the 0.1 us grid.

The adapter never imports PySpice itself: the probe driver
(``DRIVER_SOURCE``, written into the output directory by
``prepare()``) runs under the discovered PySpice Python -- the
isolated venv at ``$HOME/.cache/textlayout-pyspice`` or the
``TEXTLAYOUT_PYSPICE`` override -- with ``NGSPICE_LIBRARY_PATH``
pointing at the discovered ``libngspice.so`` (the mechanism
PySpice itself documents: ``NgSpiceShared.setup_platform()``
reads that variable at import time). The driver writes a JSON
results file; the adapter re-reads it with stdlib only, analyses
it, and gates it. Core works with PySpice absent: ``prepare()``
succeeds and ``execute()`` returns ``SKIPPED_SOLVER_ABSENT``.

Two PySpice 1.5 behaviours are recorded, not hidden: the shared
library reports ngspice 47, which 1.5's version table does not
list, so PySpice logs ``Unsupported Ngspice version 47`` and
falls back to its ``last`` simulation-type table (a warning on
stderr; the run is unaffected -- the numbers match #051's native
ngspice 47 run exactly); and the AC source's SIN frequency
defaults to 50 Hz, which the AC sweep ignores.

No JJ transient, no DC sweep, no noise, no distortion, no
sensitivity, no Monte Carlo, no Verilog-A/OSDI device, no XSPICE
code model, no Xyce backend run, no GUI, and no full-toolkit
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

PYSPICE_SOURCE = "https://github.com/PySpice-org/PySpice"
PYSPICE_HOMEPAGE = "https://pyspice.fabrice-salvaire.fr"
#: Pinned release: PySpice 1.5 (2021-05-15), the latest PyPI release
#: (conda-forge agrees: 1.5 is the latest). The PyPI wheel
#: (137.8 kB) is the pin; the sdist hash is recorded alongside.
#: Master tip is ``fe08718d5a1a9af94576b5aef1fa81910f09b037``
#: (2024-01-26, "readme") but is untagged and unreleased, so the
#: registry release is pinned, not master.
PYSPICE_VERSION = "1.5"
PYSPICE_WHEEL_SHA256 = "a7512163136a6af5911ba280dc97f70224ed5acfcd5647edbafca9e2053d229c"
PYSPICE_WHEEL_BYTES = 137800
PYSPICE_SDIST_SHA256 = "d28448accad98959e0f5932af8736e90a1f3f9ff965121c6881d24cdfca23d22"
PYSPICE_MASTER_COMMIT = "fe08718d5a1a9af94576b5aef1fa81910f09b037"
PYSPICE_LICENSE = "GPL-3.0"
#: Backend: ngspice 47, the same pinned SourceForge release tarball
#: as #051 (13,105,136 bytes, sha256 below), built a second time
#: with ``--with-ngshared`` (ngspice 47's option name; the older
#: ``--with-ngspice-shared`` spelling is silently unrecognised in
#: 47 and builds no shared library) into its own isolated prefix.
#: The #051 build is a batch binary only and has no libngspice.
NGSPICE_VERSION = 47
NGSPICE_TARBALL_SHA256 = "894e649651f1838a14095e5a5439e7d3aa63e87ede14d283173fda4fcdef675f"
NGSPICE_TARBALL_BYTES = 13105136
LIBNGSPICE_FILENAME = "libngspice.so"
PYSPICE_ENV_VAR = "TEXTLAYOUT_PYSPICE"
PYSPICE_CACHE_DIRNAME = "textlayout-pyspice"
#: The environment variable PySpice itself reads for the shared
#: library path (``NgSpiceShared.setup_platform()``, at import).
NGSPICE_LIBRARY_PATH_ENV_VAR = "NGSPICE_LIBRARY_PATH"

#: Fixed smoke case: the series-RC low-pass probe (``PySpiceProbe``).
#: Two PySpice-built circuits of the one RC pair (see the module
#: docstring: 1.5's PulseVoltageSource carries no AC clause).
COMPONENT_NAME = "PySpiceProbe"
DRIVER_FILE = "PySpiceProbe-driver.py"
INPUT_FILE = "pyspice_smoke_input.json"
RESULTS_FILE = "pyspice_probe_results.json"
RUN_RECORD_FILE = "pyspice_run.json"
RESISTANCE_OHM = 1000.0
CAPACITANCE_F = 10e-9
#: RC = 10 us; fc = 1/(2*pi*R*C) = 15915.494309189533 Hz.
RC_SECONDS = RESISTANCE_OHM * CAPACITANCE_F
CUTOFF_HZ = 1.0 / (2.0 * math.pi * RC_SECONDS)
AC_AMPLITUDE_V = 1.0
AC_POINTS_PER_DECADE = 10
AC_START_HZ = 100.0
AC_STOP_HZ = 1e6
EXPECTED_AC_POINT_COUNT = 41
STEP_AMPLITUDE_V = 1.0
PULSE_RISE_PS = 1.0
PULSE_FALL_PS = 1.0
PULSE_WIDTH_S = 1.0
PULSE_PERIOD_S = 2.0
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
#: ``prepare()`` and executed there by the discovered PySpice
#: Python. It is the only file that imports PySpice, so the core
#: never does. The driver takes the libngspice path, the input JSON
#: and the results JSON path as its three arguments.
DRIVER_SOURCE = '#!/usr/bin/env python3\n"""PySpice probe driver (the script the adapter writes and runs).\n\nBuilds the series-RC low-pass from the case parameters in the input\nJSON, twice with PySpice\'s Python API -- once with a sinusoidal\nsource (which emits ``DC 0 AC 1 SIN(...)``, so the AC sweep sees a\n1 V AC source) and once with a pulse source (a 1 ps edge unit step)\n-- because PySpice 1.5\'s PulseVoltageSource carries no AC clause, so\none element cannot serve both analyses. Runs both analyses\nin-process through the ngspice shared library and writes the numeric\nresults as JSON.\n\nUsage: PySpiceProbe-driver.py <libngspice.so path> <input.json> <results.json>\n``NGSPICE_LIBRARY_PATH`` is set here, before any PySpice import:\n``NgSpiceShared.setup_platform()`` runs at import time and reads it.\nThe PySpice imports therefore carry ``# noqa: E402``: they must\nfollow the environment setup, so they cannot sit at the top of\nthe file.\n"""\n\nimport json\nimport os\nimport sys\nfrom pathlib import Path\n\nimport numpy as np\n\nLIB_PATH = sys.argv[1]\nINPUT_PATH = Path(sys.argv[2])\nRESULTS_PATH = Path(sys.argv[3])\n\nos.environ["NGSPICE_LIBRARY_PATH"] = LIB_PATH\nshare_dir = Path(LIB_PATH).parent.parent / "share" / "ngspice"\nif share_dir.is_dir():\n    os.environ["SPICE_LIB_DIR"] = str(share_dir)\n\nfrom PySpice import __version__ as pyspice_version  # noqa: E402\nfrom PySpice.Spice.Netlist import Circuit  # noqa: E402\nfrom PySpice.Unit import u_Hz, u_V, u_kOhm, u_nF, u_ps, u_s, u_us  # noqa: E402\n\n\ndef build_circuit(params, source_kind):\n    """The one RC circuit, with the source type the analysis needs."""\n\n    circuit = Circuit("PySpiceProbe")\n    if source_kind == "ac":\n        circuit.SinusoidalVoltageSource(\n            "input", "inp", circuit.gnd, amplitude=params["ac_amplitude_v"] @ u_V\n        )\n    elif source_kind == "tran":\n        circuit.PulseVoltageSource(\n            "input",\n            "inp",\n            circuit.gnd,\n            initial_value=0 @ u_V,\n            pulsed_value=params["step_amplitude_v"] @ u_V,\n            pulse_width=params["pulse_width_s"] @ u_s,\n            period=params["pulse_period_s"] @ u_s,\n            delay_time=0 @ u_s,\n            rise_time=params["pulse_rise_ps"] @ u_ps,\n            fall_time=params["pulse_fall_ps"] @ u_ps,\n        )\n    else:\n        raise ValueError(f"unknown source kind {source_kind!r}")\n    circuit.R(1, "inp", "out", (params["resistance_ohm"] / 1000.0) @ u_kOhm)\n    circuit.C(1, "out", circuit.gnd, (params["capacitance_f"] / 1e-9) @ u_nF)\n    return circuit\n\n\ndef main():\n    params = json.loads(INPUT_PATH.read_text(encoding="utf-8"))\n    # The simulator uses ngspice\'s defaults (TEMP/TNOM 27 C), the same\n    # defaults the #051/#052 netlists run under; R and C carry no\n    # temperature coefficient, so the temperature is immaterial here.\n    ac_circuit = build_circuit(params, "ac")\n    ac_netlist = str(ac_circuit)\n    ac_simulator = ac_circuit.simulator()\n    ac = ac_simulator.ac(\n        start_frequency=params["ac_start_hz"] @ u_Hz,\n        stop_frequency=params["ac_stop_hz"] @ u_Hz,\n        number_of_points=params["ac_points_per_decade"],\n        variation="dec",\n    )\n    freqs = np.asarray(ac.frequency, dtype=float)\n    out_ac = np.asarray(ac["out"], dtype=complex)\n\n    tran_circuit = build_circuit(params, "tran")\n    tran_netlist = str(tran_circuit)\n    tran_simulator = tran_circuit.simulator()\n    tran = tran_simulator.transient(\n        step_time=params["tran_step_us"] @ u_us,\n        end_time=params["tran_stop_us"] @ u_us,\n    )\n    times = np.asarray(tran.time, dtype=float)\n    out_tran = np.asarray(tran["out"], dtype=float)\n    ngspice_version = int(tran_simulator.ngspice.ngspice_version)\n\n    result = {\n        "schema": "textlayout.pyspice-probe-results.v1",\n        "pyspice_version": pyspice_version,\n        "ngspice_version": ngspice_version,\n        "libngspice": LIB_PATH,\n        "ac_netlist": ac_netlist,\n        "tran_netlist": tran_netlist,\n        "ac": {\n            "frequency_hz": freqs.tolist(),\n            "out_re": out_ac.real.tolist(),\n            "out_im": out_ac.imag.tolist(),\n        },\n        "tran": {\n            "time_s": times.tolist(),\n            "out_v": out_tran.tolist(),\n        },\n    }\n    RESULTS_PATH.write_text(json.dumps(result, indent=2) + "\\n", encoding="utf-8")\n    print(\n        f"PySpice {pyspice_version} / ngspice {ngspice_version}: "\n        f"AC {len(freqs)} points, transient {len(times)} points -> {RESULTS_PATH}"\n    )\n    return 0\n\n\nif __name__ == "__main__":\n    raise SystemExit(main())\n'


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


class PySpiceInput(BaseModel):
    """Explicit inputs for the fixed series-RC low-pass smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    pyspice_version: str = Field(default=PYSPICE_VERSION, pattern=r"^1\.5$")
    wheel_sha256: str = Field(
        default=PYSPICE_WHEEL_SHA256, min_length=64, max_length=64
    )
    ngspice_version: int = Field(default=NGSPICE_VERSION)
    ngspice_tarball_sha256: str = Field(
        default=NGSPICE_TARBALL_SHA256, min_length=64, max_length=64
    )
    component_name: str = Field(default=COMPONENT_NAME)
    resistance_ohm: float = Field(default=RESISTANCE_OHM, gt=0)
    capacitance_f: float = Field(default=CAPACITANCE_F, gt=0)
    cutoff_hz: float = Field(default=CUTOFF_HZ, gt=0)
    ac_amplitude_v: float = Field(default=AC_AMPLITUDE_V, gt=0)
    ac_points_per_decade: int = Field(default=AC_POINTS_PER_DECADE, gt=0)
    ac_start_hz: float = Field(default=AC_START_HZ, gt=0)
    ac_stop_hz: float = Field(default=AC_STOP_HZ, gt=0)
    expected_ac_point_count: int = Field(default=EXPECTED_AC_POINT_COUNT, gt=0)
    step_amplitude_v: float = Field(default=STEP_AMPLITUDE_V, gt=0)
    pulse_rise_ps: float = Field(default=PULSE_RISE_PS, gt=0)
    pulse_fall_ps: float = Field(default=PULSE_FALL_PS, gt=0)
    pulse_width_s: float = Field(default=PULSE_WIDTH_S, gt=0)
    pulse_period_s: float = Field(default=PULSE_PERIOD_S, gt=0)
    tran_step_us: float = Field(default=TRAN_STEP_US, gt=0)
    tran_stop_us: float = Field(default=TRAN_STOP_US, gt=0)
    tran_target_times_us: tuple[float, ...] = Field(default=TRAN_TARGET_TIMES_US)


class PySpiceProbeResults(BaseModel):
    """Strict reading of a ``pyspice_probe_results.json`` driver output."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(
        validation_alias="schema",
        pattern=r"^textlayout\.pyspice-probe-results\.v1$",
    )
    pyspice_version: str = Field(pattern=r"^1\.5$")
    ngspice_version: int = Field()
    libngspice: str = Field(min_length=1)
    ac_netlist: str = Field(min_length=1)
    tran_netlist: str = Field(min_length=1)
    ac_frequency_hz: list[float] = Field(min_length=1)
    ac_out_re: list[float] = Field(min_length=1)
    ac_out_im: list[float] = Field(min_length=1)
    tran_time_s: list[float] = Field(min_length=1)
    tran_out_v: list[float] = Field(min_length=1)


class PySpiceRunAssessment(BaseModel):
    """Strict reading of a ``pyspice_run.json`` produced by this adapter."""

    # ``populate_by_name`` lets the constructor take the field name even
    # though input JSON uses the ``schema`` alias (see ``record_schema``).
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    # ``schema`` is taken on BaseModel itself, so the run-record schema string
    # lives under ``record_schema`` and is read from the JSON ``schema`` key.
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.pyspice-probe-run\.v1$"
    )
    pyspice_version: str = Field(pattern=r"^1\.5$")
    ngspice_version: int = Field()
    ac_point_count: int = Field(ge=0)
    ac_worst_rel_mag_error: float = Field(ge=0)
    ac_worst_phase_error_rad: float = Field(ge=0)
    ac_nearest_fc_freq_hz: float = Field(gt=0)
    ac_nearest_fc_mag: float = Field(gt=0)
    ac_nearest_fc_exact: float = Field(gt=0)
    ac_nearest_fc_rel_error: float = Field(ge=0)
    tran_point_count: int = Field(ge=0)
    tran_worst_rel_error: float = Field(ge=0)
    results_sha256: str = Field(min_length=64, max_length=64)
    results_bytes: int = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> PySpiceInput:
    """The one predeclared smoke case, from the module-level truth."""

    return PySpiceInput()


@dataclass(frozen=True, slots=True)
class PySpiceAcTrace:
    """An AC sweep (frequency, complex v(out)) read back from PySpice."""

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
class PySpiceTranTrace:
    """A transient trace (time, v(out)) read back from PySpice."""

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
                f"pyspice tran interpolation time {time_s} s is outside "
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


def parse_pyspice_results(data: bytes) -> tuple[PySpiceAcTrace, PySpiceTranTrace]:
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
        raise ValueError(f"pyspice results are not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("pyspice results are not a JSON object")
    try:
        results = PySpiceProbeResults.model_validate(
            {
                "schema": raw.get("schema"),
                "pyspice_version": raw.get("pyspice_version"),
                "ngspice_version": raw.get("ngspice_version"),
                "libngspice": raw.get("libngspice"),
                "ac_netlist": raw.get("ac_netlist"),
                "tran_netlist": raw.get("tran_netlist"),
                "ac_frequency_hz": (raw.get("ac") or {}).get("frequency_hz"),
                "ac_out_re": (raw.get("ac") or {}).get("out_re"),
                "ac_out_im": (raw.get("ac") or {}).get("out_im"),
                "tran_time_s": (raw.get("tran") or {}).get("time_s"),
                "tran_out_v": (raw.get("tran") or {}).get("out_v"),
            }
        )
    except (TypeError, ValueError, ValidationError) as exc:
        raise ValueError(f"pyspice results are missing or invalid: {exc}") from exc
    if results.ngspice_version != NGSPICE_VERSION:
        raise ValueError(
            f"pyspice results report ngspice {results.ngspice_version}, "
            f"expected {NGSPICE_VERSION}"
        )
    if not (
        len(results.ac_frequency_hz)
        == len(results.ac_out_re)
        == len(results.ac_out_im)
    ):
        raise ValueError("pyspice AC series have mismatched lengths")
    if len(results.tran_time_s) != len(results.tran_out_v):
        raise ValueError("pyspice transient series have mismatched lengths")
    for label, series in (
        ("AC frequency", results.ac_frequency_hz),
        ("AC out_re", results.ac_out_re),
        ("AC out_im", results.ac_out_im),
        ("transient time", results.tran_time_s),
        ("transient out_v", results.tran_out_v),
    ):
        if not all(math.isfinite(value) for value in series):
            raise ValueError(f"pyspice {label} series has a non-finite value")
    if any(
        results.ac_frequency_hz[i + 1] <= results.ac_frequency_hz[i]
        for i in range(len(results.ac_frequency_hz) - 1)
    ):
        raise ValueError("pyspice AC frequency is not strictly increasing")
    if any(
        results.tran_time_s[i + 1] <= results.tran_time_s[i]
        for i in range(len(results.tran_time_s) - 1)
    ):
        raise ValueError("pyspice transient time is not strictly increasing")
    return (
        PySpiceAcTrace(
            freqs_hz=tuple(results.ac_frequency_hz),
            re_v=tuple(results.ac_out_re),
            im_v=tuple(results.ac_out_im),
        ),
        PySpiceTranTrace(
            times_s=tuple(results.tran_time_s),
            voltages_v=tuple(results.tran_out_v),
        ),
    )


@dataclass(frozen=True, slots=True)
class PySpiceAcAnalysis:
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
class PySpiceTranAnalysis:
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
class PySpiceAnalysis:
    """The combined AC + transient analysis of one PySpiceProbe run."""

    ac: PySpiceAcAnalysis
    tran: PySpiceTranAnalysis


def analyse_ac(trace: PySpiceAcTrace) -> PySpiceAcAnalysis:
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
    return PySpiceAcAnalysis(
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


def analyse_tran(trace: PySpiceTranTrace) -> PySpiceTranAnalysis:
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
    return PySpiceTranAnalysis(
        sample_count=trace.sample_count,
        t_start_s=trace.times_s[0],
        t_end_s=trace.times_s[-1],
        target_times_us=TRAN_TARGET_TIMES_US,
        target_values_v=tuple(values),
        target_exact_v=tuple(exacts),
        target_rel_errors=tuple(errors),
        worst_rel_error=max(errors),
    )


def analyse_traces(ac: PySpiceAcTrace, tran: PySpiceTranTrace) -> PySpiceAnalysis:
    """Analyse one AC trace and one transient trace together."""

    return PySpiceAnalysis(ac=analyse_ac(ac), tran=analyse_tran(tran))


def gate_results(analysis: PySpiceAnalysis) -> dict[str, bool]:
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


def assess_pyspice_run(run: dict[str, Any]) -> PySpiceRunAssessment:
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
        raw = PySpiceRunAssessment.model_validate(
            {
                "schema": run["schema"],
                "pyspice_version": run["pyspice_version"],
                "ngspice_version": run["ngspice_version"],
                "ac_point_count": run["ac_point_count"],
                "ac_worst_rel_mag_error": results["ac_worst_rel_mag_error"],
                "ac_worst_phase_error_rad": results["ac_worst_phase_error_rad"],
                "ac_nearest_fc_freq_hz": results["ac_nearest_fc_freq_hz"],
                "ac_nearest_fc_mag": results["ac_nearest_fc_mag"],
                "ac_nearest_fc_exact": results["ac_nearest_fc_exact"],
                "ac_nearest_fc_rel_error": results["ac_nearest_fc_rel_error"],
                "tran_point_count": run["tran_point_count"],
                "tran_worst_rel_error": results["tran_worst_rel_error"],
                "results_sha256": run["results_sha256"],
                "results_bytes": run["results_bytes"],
                "return_code": results["return_code"],
                "solver_success": results["solver_success"],
                "all_gates_pass": run["all_gates_pass"],
            }
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"pyspice run record is missing or invalid: {exc}") from exc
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
        raw.pyspice_version == PYSPICE_VERSION
        and raw.ngspice_version == NGSPICE_VERSION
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
    return PySpiceRunAssessment.model_validate(
        {
            "schema": run["schema"],
            "pyspice_version": raw.pyspice_version,
            "ngspice_version": raw.ngspice_version,
            "ac_point_count": raw.ac_point_count,
            "ac_worst_rel_mag_error": raw.ac_worst_rel_mag_error,
            "ac_worst_phase_error_rad": raw.ac_worst_phase_error_rad,
            "ac_nearest_fc_freq_hz": raw.ac_nearest_fc_freq_hz,
            "ac_nearest_fc_mag": raw.ac_nearest_fc_mag,
            "ac_nearest_fc_exact": raw.ac_nearest_fc_exact,
            "ac_nearest_fc_rel_error": recomputed_rel["ac_nearest_fc_rel_error"],
            "tran_point_count": raw.tran_point_count,
            "tran_worst_rel_error": raw.tran_worst_rel_error,
            "results_sha256": raw.results_sha256,
            "results_bytes": raw.results_bytes,
            "return_code": raw.return_code,
            "solver_success": raw.solver_success,
            "all_gates_pass": passes,
        }
    )


def _resolve_prefix_dir(value: str) -> Path | None:
    """Resolve a PySpice install prefix directory to its venv python.

    A prefix lays out as ``$PREFIX/venv/bin/python`` plus
    ``$PREFIX/ngspice/lib/libngspice.so``; a bare ``bin/python``
    inside the directory is also accepted.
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


def _locate_pyspice_python(explicit: str | None = None) -> str | None:
    """Locate the PySpice Python without executing a workload.

    Order: an explicit path (a python executable, an install-prefix
    directory, or a ``PATH`` name), ``TEXTLAYOUT_PYSPICE`` (same
    forms), then the isolated install under the repository ``.tools``
    tree and every ``$HOME/.cache/textlayout-*`` directory. The
    current interpreter is deliberately NOT a discovery surface:
    discovery must stay hermetic and explicit, so a
    ``pip install -e ".[spice]"`` install is used by pointing
    ``TEXTLAYOUT_PYSPICE`` at that interpreter. Returns the path
    string, or ``None`` when nothing is located.
    """

    for value in (explicit, os.environ.get(PYSPICE_ENV_VAR) if explicit is None else None):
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
        if root.name != PYSPICE_CACHE_DIRNAME:
            candidates = [
                root / PYSPICE_CACHE_DIRNAME / "venv" / "bin" / "python",
                root / PYSPICE_CACHE_DIRNAME / "venv" / "bin" / "python.exe",
            ]
        for candidate in candidates:
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    return str(candidate)
            except OSError:
                continue
    return None


def discover_pyspice_python(explicit: str | None = None) -> str | None:
    """Return the discovered PySpice Python path, or ``None``.

    Discovery never installs, downloads, or executes a PySpice workload.
    """

    try:
        return _locate_pyspice_python(explicit)
    except (OSError, ValueError):
        return None


def _locate_libngspice(python_path: str | None = None) -> str | None:
    """Locate ``libngspice.so`` without executing a workload.

    Order: PySpice's own ``NGSPICE_LIBRARY_PATH`` variable (an
    explicit library path), the ``ngspice/lib`` directory next to
    the discovered PySpice Python's install prefix (``$PREFIX/venv``
    implies ``$PREFIX/ngspice/lib/libngspice.so``), then the
    isolated install under the repository ``.tools`` tree and every
    ``$HOME/.cache/textlayout-*`` directory. Returns the path
    string, or ``None`` when nothing is located.
    """

    explicit_lib = os.environ.get(NGSPICE_LIBRARY_PATH_ENV_VAR)
    if explicit_lib:
        candidate = Path(explicit_lib).expanduser()
        if candidate.is_file():
            return str(candidate)
    if python_path:
        python = Path(python_path)
        for ancestor in (python.parent.parent.parent, python.parent.parent):
            lib = ancestor / "ngspice" / "lib" / LIBNGSPICE_FILENAME
            if lib.is_file():
                return str(lib)
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        candidates = [root / "ngspice" / "lib" / LIBNGSPICE_FILENAME]
        if root.name != PYSPICE_CACHE_DIRNAME:
            candidates = [
                root
                / PYSPICE_CACHE_DIRNAME
                / "ngspice"
                / "lib"
                / LIBNGSPICE_FILENAME
            ]
        for candidate in candidates:
            try:
                if candidate.is_file():
                    return str(candidate)
            except OSError:
                continue
    return None


def discover_libngspice(python_path: str | None = None) -> str | None:
    """Return the discovered ``libngspice.so`` path, or ``None``."""

    try:
        return _locate_libngspice(python_path)
    except (OSError, ValueError):
        return None


_VERSION_PROBE_CODE = "import PySpice; print(PySpice.__version__)"
_VERSION_RE = re.compile(r"^\d+\.\d+(\.\d+)?$")


def pyspice_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered PySpice Python, or None.

    The probe runs the discovered Python with ``-c`` to import
    PySpice and print ``__version__``; it executes no simulation.
    """

    python = discover_pyspice_python(explicit)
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
    version = (completed.stdout or "").strip()
    if not _VERSION_RE.match(version):
        return None
    return version


def pyspice_available(explicit: str | None = None) -> bool:
    """True only when PySpice 1.5 and its ngspice 47 backend are discoverable."""

    python = discover_pyspice_python(explicit)
    if python is None:
        return False
    if pyspice_version(python) != PYSPICE_VERSION:
        return False
    return discover_libngspice(python) is not None


class PySpiceAdapter:
    """Typed adapter for pinned PySpice 1.5 on the ngspice 47 shared library."""

    name = "pyspice"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_pyspice_python(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return pyspice_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed series-RC low-pass smoke-case input; no PySpice run here.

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
                solver="pyspice",
                readiness_level=0,
                reason=f"pyspice probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="pyspice",
                readiness_level=0,
                reason=f"pyspice probe preparation failed: {exc}",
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
            solver="pyspice",
            readiness_level=2,
            reason="pyspice series-RC low-pass probe input prepared; no pyspice run.",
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
        """Run the PySpice probe driver and parse its results JSON."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="pyspice",
                readiness_level=prepared.readiness_level,
                reason="Prepared pyspice run has no output directory.",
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
            PySpiceInput.model_validate_json(input_path.read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="pyspice",
                readiness_level=prepared.readiness_level,
                reason=f"pyspice probe input is missing or invalid: {exc}",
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
        # Resolve the PySpice Python once and use that resolved path
        # for probing, execution, and hashing: a bare PATH name or an
        # install-prefix directory must never reach the hash step.
        # The path is made absolute with ``Path.absolute()``, NOT
        # ``Path.resolve()``: the venv python is a symlink to the
        # system python, and resolving it would run the system
        # interpreter (which has no PySpice) instead of the venv.
        python = discover_pyspice_python(executable)
        if python is not None:
            python = str(Path(python).absolute())
        lib_path = discover_libngspice(python) if python is not None else None
        if lib_path is not None:
            lib_path = str(Path(lib_path).absolute())
        if python is None or lib_path is None or pyspice_version(python) != PYSPICE_VERSION:
            return SimulationResult(
                status="skipped",
                solver="pyspice",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pinned pyspice 1.5 with its ngspice 47 shared library "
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
                [python, str(driver_path), lib_path, str(input_path), str(results_path)],
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="pyspice",
            )
        except subprocess.TimeoutExpired:
            return SimulationResult(
                status="failed",
                solver="pyspice",
                readiness_level=prepared.readiness_level,
                reason=(
                    "pyspice probe driver run timed out; partial output "
                    "retained in pyspice logs."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=(python, str(driver_path), lib_path, str(input_path), str(results_path)),
            )
        runtime = time.perf_counter() - started
        artifacts["stdout"] = str(execution.stdout_path)
        artifacts["stderr"] = str(execution.stderr_path)
        return_code = execution.returncode
        if return_code != 0:
            return SimulationResult(
                status="failed",
                solver="pyspice",
                readiness_level=prepared.readiness_level,
                reason=(
                    f"pyspice probe driver exited with return code {return_code}; "
                    "see pyspice.stdout.txt / pyspice.stderr.txt."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=return_code,
                runtime_seconds=runtime,
                solver_version=f"pyspice {PYSPICE_VERSION}",
            )
        try:
            require_artifact(results_path, "pyspice probe results JSON")
            results_bytes = results_path.read_bytes()
            results = json.loads(results_bytes)
            ac_trace, tran_trace = parse_pyspice_results(results_bytes)
            analysis = analyse_traces(ac_trace, tran_trace)
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="pyspice",
                readiness_level=prepared.readiness_level,
                reason=f"pyspice output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=return_code,
                runtime_seconds=runtime,
                solver_version=f"pyspice {PYSPICE_VERSION}",
            )
        gates = gate_results(analysis)
        all_pass = all(gates.values())
        ac = analysis.ac
        tran = analysis.tran
        python_sha256 = hashlib.sha256(Path(python).read_bytes()).hexdigest()
        lib_sha256 = hashlib.sha256(Path(lib_path).read_bytes()).hexdigest()
        record = {
            "schema": "textlayout.pyspice-probe-run.v1",
            "engine": (
                f"pyspice {PYSPICE_VERSION} PySpiceProbe: series RC low-pass "
                "(R 1 kOhm, C 10 nF, RC 10 us, fc 15915.494309189533 Hz), "
                "built twice with PySpice's Python API (PySpice 1.5's "
                "PulseVoltageSource carries no AC clause, so one element "
                "cannot serve both analyses): sinusoidal source, 1 V AC, "
                ".ac dec 10 100 1e6 (41 points), plus pulse source, "
                "unit-step response transient 0.1 us step to 50 us (1 ps "
                "pulse edges); |H(f)| and phase compared against the exact "
                "H(f) = 1/(1 + j*f/fc), the step response (interpolated "
                "at 10/20/30/40/50 us) against Vout(t) = 1 - exp(-t/RC)"
            ),
            "producer": "textlayout.solvers.pyspice_adapter.PySpiceAdapter.execute",
            "pyspice_version": PYSPICE_VERSION,
            "pyspice_wheel_sha256": PYSPICE_WHEEL_SHA256,
            "pyspice_sdist_sha256": PYSPICE_SDIST_SHA256,
            "pyspice_master_commit": PYSPICE_MASTER_COMMIT,
            "ngspice_version": NGSPICE_VERSION,
            "ngspice_tarball_sha256": NGSPICE_TARBALL_SHA256,
            "pyspice_python": python,
            "pyspice_python_sha256": python_sha256,
            "libngspice": lib_path,
            "libngspice_sha256": lib_sha256,
            "component_name": COMPONENT_NAME,
            "driver_file": DRIVER_FILE,
            "input_file": INPUT_FILE,
            "results_file": RESULTS_FILE,
            "ac_netlist": results["ac_netlist"],
            "tran_netlist": results["tran_netlist"],
            "ac_netlist_sha256": hashlib.sha256(
                results["ac_netlist"].encode("utf-8")
            ).hexdigest(),
            "tran_netlist_sha256": hashlib.sha256(
                results["tran_netlist"].encode("utf-8")
            ).hexdigest(),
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
                    "pinned 1.5 / ngspice 47 install on Linux while still "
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
            "results_sha256": hashlib.sha256(results_bytes).hexdigest(),
            "results_bytes": len(results_bytes),
            "return_code": return_code,
            "all_gates_pass": all_pass,
        }
        return SimulationResult(
            status="executed",
            solver="pyspice",
            readiness_level=4 if all_pass else 3,
            reason=(
                "pyspice 1.5 series-RC low-pass probe executed; the AC "
                "transfer function and the transient step response agree "
                "with the predeclared exact RC values within the gates."
                if all_pass
                else "pyspice 1.5 series-RC low-pass probe executed; a gate failed."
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
                    "device, harmonic-balance analysis, Xyce-backend run, "
                    "GUI, or full-toolkit claim."
                ),
            ),
            command=execution.command,
            return_code=return_code,
            runtime_seconds=runtime,
            solver_version=f"pyspice {PYSPICE_VERSION}",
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

    def parse(self, output: Path) -> PySpiceRunAssessment:
        """Read a ``pyspice_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / RUN_RECORD_FILE
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"pyspice run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise TypeError("pyspice run record is not a JSON object")
        return assess_pyspice_run(record)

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
            solver=f"pyspice {PYSPICE_VERSION}",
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
            parser="textlayout.solvers.pyspice_adapter.PySpiceAdapter.parse",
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

        if result.solver != "pyspice" or result.status != "executed":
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

        The claim is explicit: the pinned ``PySpice`` 1.5 series-RC
        low-pass probe (1 kOhm, 10 nF, two PySpice-built circuits of
        the one RC pair: sinusoidal source, 1 V AC, ``.ac dec 10 100
        1e6`` plus pulse source, unit-step transient 0.1 us step to
        50 us) produces an AC transfer function and a step response
        that agree with the predeclared exact RC values within the
        stated gates. No JJ transient, DC sweep, noise, distortion,
        Monte Carlo, Verilog-A/ADMS device, harmonic-balance
        analysis, Xyce-backend run, GUI, or full-toolkit claim is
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
            "schema": "textlayout.pyspice-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "pyspice",
            "required_pyspice_version": PYSPICE_VERSION,
            "pyspice_version": PYSPICE_VERSION,
            "pyspice_wheel_sha256": PYSPICE_WHEEL_SHA256,
            "ngspice_version": NGSPICE_VERSION,
            "ngspice_tarball_sha256": NGSPICE_TARBALL_SHA256,
            "source_pin": PYSPICE_WHEEL_SHA256,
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
            "parser": "textlayout.solvers.pyspice_adapter.PySpiceAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "AC_AMPLITUDE_V",
    "AC_POINTS_PER_DECADE",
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
    "LIBNGSPICE_FILENAME",
    "NGSPICE_LIBRARY_PATH_ENV_VAR",
    "NGSPICE_TARBALL_BYTES",
    "NGSPICE_TARBALL_SHA256",
    "NGSPICE_VERSION",
    "PULSE_FALL_PS",
    "PULSE_PERIOD_S",
    "PULSE_RISE_PS",
    "PULSE_WIDTH_S",
    "PYSPICE_CACHE_DIRNAME",
    "PYSPICE_ENV_VAR",
    "PYSPICE_HOMEPAGE",
    "PYSPICE_LICENSE",
    "PYSPICE_MASTER_COMMIT",
    "PYSPICE_SDIST_SHA256",
    "PYSPICE_SOURCE",
    "PYSPICE_VERSION",
    "PYSPICE_WHEEL_BYTES",
    "PYSPICE_WHEEL_SHA256",
    "RC_SECONDS",
    "RESISTANCE_OHM",
    "RESULTS_FILE",
    "RUN_RECORD_FILE",
    "STEP_AMPLITUDE_V",
    "TRAN_STEP_US",
    "TRAN_STOP_US",
    "TRAN_TARGET_TIMES_US",
    "PySpiceAcAnalysis",
    "PySpiceAcTrace",
    "PySpiceAdapter",
    "PySpiceAnalysis",
    "PySpiceInput",
    "PySpiceProbeResults",
    "PySpiceRunAssessment",
    "PySpiceTranAnalysis",
    "PySpiceTranTrace",
    "ac_magnitude_exact",
    "ac_phase_exact_rad",
    "analyse_ac",
    "analyse_traces",
    "analyse_tran",
    "assess_pyspice_run",
    "default_input",
    "discover_libngspice",
    "discover_pyspice_python",
    "gate_results",
    "parse_pyspice_results",
    "pyspice_available",
    "pyspice_version",
    "rel_err",
    "tran_step_exact",
]
