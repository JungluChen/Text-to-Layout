#!/usr/bin/env python3
"""PySpice probe driver (the script the adapter writes and runs).

Builds the series-RC low-pass from the case parameters in the input
JSON, twice with PySpice's Python API -- once with a sinusoidal
source (which emits ``DC 0 AC 1 SIN(...)``, so the AC sweep sees a
1 V AC source) and once with a pulse source (a 1 ps edge unit step)
-- because PySpice 1.5's PulseVoltageSource carries no AC clause, so
one element cannot serve both analyses. Runs both analyses
in-process through the ngspice shared library and writes the numeric
results as JSON.

Usage: PySpiceProbe-driver.py <libngspice.so path> <input.json> <results.json>
``NGSPICE_LIBRARY_PATH`` is set here, before any PySpice import:
``NgSpiceShared.setup_platform()`` runs at import time and reads it.
The PySpice imports therefore carry ``# noqa: E402``: they must
follow the environment setup, so they cannot sit at the top of
the file.
"""

import json
import os
import sys
from pathlib import Path

import numpy as np

LIB_PATH = sys.argv[1]
INPUT_PATH = Path(sys.argv[2])
RESULTS_PATH = Path(sys.argv[3])

os.environ["NGSPICE_LIBRARY_PATH"] = LIB_PATH
share_dir = Path(LIB_PATH).parent.parent / "share" / "ngspice"
if share_dir.is_dir():
    os.environ["SPICE_LIB_DIR"] = str(share_dir)

from PySpice import __version__ as pyspice_version  # noqa: E402
from PySpice.Spice.Netlist import Circuit  # noqa: E402
from PySpice.Unit import u_Hz, u_V, u_kOhm, u_nF, u_ps, u_s, u_us  # noqa: E402


def build_circuit(params, source_kind):
    """The one RC circuit, with the source type the analysis needs."""

    circuit = Circuit("PySpiceProbe")
    if source_kind == "ac":
        circuit.SinusoidalVoltageSource(
            "input", "inp", circuit.gnd, amplitude=params["ac_amplitude_v"] @ u_V
        )
    elif source_kind == "tran":
        circuit.PulseVoltageSource(
            "input",
            "inp",
            circuit.gnd,
            initial_value=0 @ u_V,
            pulsed_value=params["step_amplitude_v"] @ u_V,
            pulse_width=params["pulse_width_s"] @ u_s,
            period=params["pulse_period_s"] @ u_s,
            delay_time=0 @ u_s,
            rise_time=params["pulse_rise_ps"] @ u_ps,
            fall_time=params["pulse_fall_ps"] @ u_ps,
        )
    else:
        raise ValueError(f"unknown source kind {source_kind!r}")
    circuit.R(1, "inp", "out", (params["resistance_ohm"] / 1000.0) @ u_kOhm)
    circuit.C(1, "out", circuit.gnd, (params["capacitance_f"] / 1e-9) @ u_nF)
    return circuit


def main():
    params = json.loads(INPUT_PATH.read_text(encoding="utf-8"))
    # The simulator uses ngspice's defaults (TEMP/TNOM 27 C), the same
    # defaults the #051/#052 netlists run under; R and C carry no
    # temperature coefficient, so the temperature is immaterial here.
    ac_circuit = build_circuit(params, "ac")
    ac_netlist = str(ac_circuit)
    ac_simulator = ac_circuit.simulator()
    ac = ac_simulator.ac(
        start_frequency=params["ac_start_hz"] @ u_Hz,
        stop_frequency=params["ac_stop_hz"] @ u_Hz,
        number_of_points=params["ac_points_per_decade"],
        variation="dec",
    )
    freqs = np.asarray(ac.frequency, dtype=float)
    out_ac = np.asarray(ac["out"], dtype=complex)

    tran_circuit = build_circuit(params, "tran")
    tran_netlist = str(tran_circuit)
    tran_simulator = tran_circuit.simulator()
    tran = tran_simulator.transient(
        step_time=params["tran_step_us"] @ u_us,
        end_time=params["tran_stop_us"] @ u_us,
    )
    times = np.asarray(tran.time, dtype=float)
    out_tran = np.asarray(tran["out"], dtype=float)
    ngspice_version = int(tran_simulator.ngspice.ngspice_version)

    result = {
        "schema": "textlayout.pyspice-probe-results.v1",
        "pyspice_version": pyspice_version,
        "ngspice_version": ngspice_version,
        "libngspice": LIB_PATH,
        "ac_netlist": ac_netlist,
        "tran_netlist": tran_netlist,
        "ac": {
            "frequency_hz": freqs.tolist(),
            "out_re": out_ac.real.tolist(),
            "out_im": out_ac.imag.tolist(),
        },
        "tran": {
            "time_s": times.tolist(),
            "out_v": out_tran.tolist(),
        },
    }
    RESULTS_PATH.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(
        f"PySpice {pyspice_version} / ngspice {ngspice_version}: "
        f"AC {len(freqs)} points, transient {len(times)} points -> {RESULTS_PATH}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
