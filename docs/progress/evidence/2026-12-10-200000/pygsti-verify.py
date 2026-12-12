"""Independent stdlib-only re-read of the retained pyGSTi evidence.

Reads the retained probability series (forward simulator) and the
superoperator cross-check series, recomputes the exact analytic
probabilities from the documented 2x2 unitaries Rx(pi/2) / Ry(pi/2)
applied to |0> (no pyGSTi, no numpy, no repository code), and reports
the worst errors, the cross-check difference, the pi-flip quantity,
and the no-gates control detection. Writes
pygsti-reference-comparison.json next to the evidence.
"""

import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
LADDER = ((), ("Gxpi2",), ("Gxpi2", "Gxpi2"), ("Gxpi2", "Gxpi2", "Gxpi2"), ("Gypi2",), ("Gxpi2", "Gypi2"))


def _rx_half_pi():
    c = math.cos(math.pi / 4)
    s = math.sin(math.pi / 4)
    return ((complex(c), complex(0.0, -s)), (complex(0.0, -s), complex(c)))


def _ry_half_pi():
    c = math.cos(math.pi / 4)
    s = math.sin(math.pi / 4)
    return ((complex(c), complex(-s)), (complex(s), complex(c)))


UNITARIES = {"Gxpi2": _rx_half_pi(), "Gypi2": _ry_half_pi()}


def analytic(gates):
    psi = (complex(1.0), complex(0.0))
    for name in gates:
        u = UNITARIES[name]
        psi = (
            u[0][0] * psi[0] + u[0][1] * psi[1],
            u[1][0] * psi[0] + u[1][1] * psi[1],
        )
    return (abs(psi[0]) ** 2, abs(psi[1]) ** 2)


def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def main():
    primary = load("pygsti_probabilities.json")
    cross = load("pygsti_crosscheck.json")
    control = load("pygsti_control_probabilities.json")
    run = load("pygsti_run.json")
    assert [tuple(c) for c in primary["circuits"]] == list(LADDER)
    assert [tuple(c) for c in cross["circuits"]] == list(LADDER)
    assert [tuple(c) for c in control["circuits"]] == [() for _ in LADDER]
    worst_primary = 0.0
    worst_cross = 0.0
    worst_cross_diff = 0.0
    for gates, p, x in zip(LADDER, primary["probabilities"], cross["probabilities"]):
        want = analytic(gates)
        worst_primary = max(worst_primary, abs(p["0"] - want[0]), abs(p["1"] - want[1]))
        worst_cross = max(worst_cross, abs(x["0"] - want[0]), abs(x["1"] - want[1]))
        worst_cross_diff = max(worst_cross_diff, abs(p["0"] - x["0"]), abs(p["1"] - x["1"]))
    control_worst = max(
        max(abs(entry["0"] - 1.0), abs(entry["1"] - 0.0))
        for entry in control["probabilities"]
    )
    control_diff = max(
        max(abs(c["0"] - p["0"]), abs(c["1"] - p["1"]))
        for c, p in zip(control["probabilities"], primary["probabilities"])
    )
    result = {
        "schema": "textlayout.pygsti-reference-comparison.v1",
        "pygsti_version": run["pygsti_version"],
        "primary_max_abs_error": worst_primary,
        "crosscheck_max_abs_error": worst_cross,
        "primary_vs_crosscheck_max_abs_difference": worst_cross_diff,
        "p1_after_two_gx": primary["probabilities"][2]["1"],
        "gate_max_abs_probability_error": 1e-9,
        "all_gates_pass": (
            worst_primary <= 1e-9 and worst_cross <= 1e-9 and worst_cross_diff <= 1e-9
        ),
        "control_max_abs_error_vs_no_gates_truth": control_worst,
        "control_max_abs_difference_from_probe": control_diff,
        "control_detected": control_worst <= 1e-9 and control_diff >= 1e-6,
    }
    (HERE / "pygsti-reference-comparison.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
