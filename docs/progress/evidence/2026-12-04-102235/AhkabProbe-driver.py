#!/usr/bin/env python3
"""Ahkab probe driver (the script the adapter writes and runs).

Builds the series-RC low-pass from the case parameters in the input
JSON, twice with Ahkab's Python API -- once with a 1 V AC source
(which Ahkab's AC analysis reads via ``ac_value``) and once with a
unit-step source (a time function, which the transient reads) --
because one source element cannot serve both analyses. Runs both
analyses in-process and writes the numeric results as JSON.

Usage: AhkabProbe-driver.py <input.json> <results.json>
"""

import json
import sys
from pathlib import Path

INPUT_PATH = Path(sys.argv[1])
RESULTS_PATH = Path(sys.argv[2])

import ahkab  # noqa: E402


def build_circuit(params, source_kind):
    """The one RC circuit, with the source type the analysis needs."""

    circuit = ahkab.Circuit("AhkabProbe")
    if source_kind == "ac":
        circuit.add_vsource(
            "V1", "in", "0", dc_value=params["ac_amplitude_v"], ac_value=params["ac_amplitude_v"]
        )
    elif source_kind == "tran":
        step = params["step_amplitude_v"]
        circuit.add_vsource(
            "V1", "in", "0", dc_value=0.0, function=lambda t: step if t >= 0 else 0.0
        )
    else:
        raise ValueError(f"unknown source kind {source_kind!r}")
    circuit.add_resistor("R1", "in", "out", params["resistance_ohm"])
    circuit.add_capacitor("C1", "out", "0", params["capacitance_f"])
    return circuit


def main():
    params = json.loads(INPUT_PATH.read_text(encoding="utf-8"))
    # Both analyses warn about x0='op' being unavailable and fall back
    # to None, so x0=None is passed explicitly (verified bit-identical
    # to the default on the transient); the AC analysis reads the
    # source's ac_value and the transient its time function.
    ac_circuit = build_circuit(params, "ac")
    ac = ahkab.new_ac(
        params["ac_start_hz"],
        params["ac_stop_hz"],
        params["ac_point_count"],
        sweep_type="LOG",
        x0=None,
    )
    ac_result = ahkab.run(ac_circuit, ac)["ac"]
    freqs = [float(f) for f in ac_result["f"]]
    out_ac = [complex(v) for v in ac_result["Vout"]]

    tran_circuit = build_circuit(params, "tran")
    tran = ahkab.new_tran(
        0, params["tran_stop_us"] * 1e-6, params["tran_step_us"] * 1e-6, x0=None
    )
    tran_result = ahkab.run(tran_circuit, tran)["tran"]
    times = [float(t) for t in tran_result["T"]]
    out_tran = [float(v) for v in tran_result["Vout"]]

    result = {
        "schema": "textlayout.ahkab-probe-results.v1",
        "ahkab_version": ahkab.__version__,
        "python_version": ".".join(str(v) for v in sys.version_info[:3]),
        "ac": {
            "frequency_hz": freqs,
            "out_re": [v.real for v in out_ac],
            "out_im": [v.imag for v in out_ac],
        },
        "tran": {
            "time_s": times,
            "out_v": out_tran,
        },
    }
    RESULTS_PATH.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(
        f"Ahkab {ahkab.__version__} on Python {result['python_version']}: "
        f"AC {len(freqs)} points, transient {len(times)} points -> {RESULTS_PATH}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
