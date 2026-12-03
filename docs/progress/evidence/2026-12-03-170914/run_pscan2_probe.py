"""PSCAN2 single-JJ RSJ probe driver.

Runs inside the isolated PSCAN2 environment (Python 3.8 + PSCAN2
1.0.33 + SuiteSparse 4.5.3). Reads ``probe.cir`` / ``probe.hdl``
from the current working directory, drives the transient with
PSCAN2's own ``TimeStep()`` loop, and writes ``probe_trace.json``.

Why not ``pscan2.simulate()``: ``simulate()`` is the SFQ-logic
verification entry point -- after every step it runs
``Circuit.CheckJunctions()``, which reports any Josephson junction
2*pi slip as an "invalid INC" unless an SFQHDL rule is waiting for
it. A rule-free running junction therefore aborts the simulation
at the first slip (observed: ``simulate()`` returns False after 13
samples at t = 12.09 PUT). Driving ``TimeStep()`` directly is the
pattern upstream's own documented ``ivcurve()`` uses (it sets
``DTMax = 1.0`` and loops ``TimeStep()`` with no rule check), so
this driver follows that precedent with a tighter ``DTMax = 0.1``
PUT cap for trace resolution.
"""

import json
import sys
from pathlib import Path

import pscan2
from pscan2 import SimulationParameters as SP
from pscan2 import psglobals

COMPONENT = "probe"
TMAX_PUT = 1000.0
DT_MAX_PUT = 0.1

TRACE_FILE = "probe_trace.json"


def main() -> int:
    pscan2.initialize(["run_pscan2_probe", COMPONENT])
    node = pscan2.find(".1", "n")
    # Same cap style as upstream ivcurve() (DTMax = 1.0), tightened to
    # 0.1 PUT (~0.049 ps): the Josephson period here is ~4.87 PUT, so
    # this gives ~49 steps per period and a clean trapezoid integral.
    SP.DTMax = DT_MAX_PUT
    pscan2.InitSimulation()
    trace = []
    while psglobals.CurrentTime < TMAX_PUT:
        trace.append([psglobals.CurrentTime, node.V(), node.P()])
        pscan2.TimeStep()
    trace.append([psglobals.CurrentTime, node.V(), node.P()])
    payload = {
        "schema": "textlayout.pscan2-probe-trace.v1",
        "pscan2_version": pscan2.PscanVersion(),
        "component": COMPONENT,
        "tmax_put": TMAX_PUT,
        "dt_max_put": DT_MAX_PUT,
        "sample_count": len(trace),
        # [time_put, node_voltage_vu, node_phase_rad]; PSCAN2's
        # dimensionless units (psglobals.DimUnits defaults):
        # 1 Vu = 0.67 mV, 1 Iu = 0.1 mA, 1 Ru = 6.7 ohm,
        # 1 tu = 0.49 ps, flux unit Phi0/2*pi = 0.329e-15 Wb.
        "trace": trace,
    }
    Path(TRACE_FILE).write_text(
        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
    )
    print(
        "pscan2 probe: {} samples, t={:.6f} PUT".format(
            len(trace), trace[-1][0]
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
