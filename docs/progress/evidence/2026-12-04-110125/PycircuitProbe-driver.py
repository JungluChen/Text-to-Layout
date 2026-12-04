#!/usr/bin/env python3
"""PyCircuit probe driver (the script the adapter writes and runs).

Builds the series-RC low-pass from the case parameters in the input
JSON, twice with PyCircuit's Python API -- once with a 1 V AC source
(which PyCircuit's AC analysis reads via ``vac``) and once with a
1 V DC source stepped from a zero initial state (which the transient
reads) -- because one source element cannot serve both analyses.
Runs both analyses in-process and writes the numeric results as JSON.

Usage: PycircuitProbe-driver.py <input.json> <results.json>
"""

import json
import sys
from pathlib import Path

import numpy as np

INPUT_PATH = Path(sys.argv[1])
RESULTS_PATH = Path(sys.argv[2])

import pycircuit.circuit.circuit as _circuit  # noqa: E402
from pycircuit.circuit import AC, C, R, VS, SubCircuit, gnd  # noqa: E402
from pycircuit.circuit.transient import Transient  # noqa: E402

_circuit.default_toolkit = _circuit.numeric


def build_circuit(params, source_kind):
    """The one RC circuit, with the source type the analysis needs."""

    circuit = SubCircuit()
    net1 = circuit.add_node("net1")
    net2 = circuit.add_node("net2")
    if source_kind == "ac":
        circuit["VS"] = VS(net1, gnd, vac=params["ac_amplitude_v"])
    elif source_kind == "tran":
        circuit["VS"] = VS(net1, gnd, v=params["step_amplitude_v"])
    else:
        raise ValueError(f"unknown source kind {source_kind!r}")
    circuit["R1"] = R(net1, net2, r=params["resistance_ohm"])
    circuit["C1"] = C(net2, gnd, c=params["capacitance_f"])
    return circuit, net2


def main():
    params = json.loads(INPUT_PATH.read_text(encoding="utf-8"))
    # The AC analysis reads the source's vac amplitude; the transient
    # reads its DC value from a zero initial state (x0=zeros), which is
    # the unit step. The transient uses PyCircuit's documented
    # trapezoidal integration (method="trap"): the default
    # backward-Euler error on this probe is 2.515e-03, the trapezoidal
    # error 2.467e-05.
    ac_circuit, ac_out = build_circuit(params, "ac")
    freqs = np.logspace(
        np.log10(params["ac_start_hz"]),
        np.log10(params["ac_stop_hz"]),
        params["ac_point_count"],
    )
    ac_result = AC(ac_circuit).solve(freqs=freqs)
    out_ac = np.asarray(ac_result.v("net2").to_numpy(), dtype=complex)
    freqs = [float(f) for f in freqs]

    tran_circuit, tran_out = build_circuit(params, "tran")
    tran = Transient(tran_circuit, method=params["tran_method"])
    tran_result = tran.solve(
        tend=params["tran_stop_us"] * 1e-6,
        timestep=params["tran_step_us"] * 1e-6,
        x0=np.zeros(tran_circuit.n),
    )
    times = np.asarray(tran_result.sweep_values, dtype=float)
    out_tran = np.asarray(tran_result.v(tran_out, gnd).to_numpy(), dtype=float)

    result = {
        "schema": "textlayout.pycircuit-probe-results.v1",
        "pycircuit_commit": params["pycircuit_commit"],
        "pycircuit_version": "0.0",
        "python_version": ".".join(str(v) for v in sys.version_info[:3]),
        "ac": {
            "frequency_hz": freqs,
            "out_re": [v.real for v in out_ac],
            "out_im": [v.imag for v in out_ac],
        },
        "tran": {
            "time_s": [float(t) for t in times],
            "out_v": [float(v) for v in out_tran],
        },
    }
    RESULTS_PATH.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(
        f"PyCircuit {result['pycircuit_commit'][:12]} on Python {result['python_version']}: "
        f"AC {len(freqs)} points, transient {len(times)} points -> {RESULTS_PATH}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
