"""Independent stdlib-only re-read of the retained JAX evidence.

Recomputes the closed-form field/gradient/Jacobian with math only
(no JAX, no numpy, no repository code) and checks the retained probe
and shifted-point control values against it.
"""

import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
A = (1.5, 0.75, 2.25)
B = 0.6
C = (0.4, -1.1, 0.9)


def field(point):
    phase = sum(c * x for c, x in zip(C, point))
    return sum(a * x * x for a, x in zip(A, point)) + B * math.sin(phase)


def analytic(point):
    phase = sum(c * x for c, x in zip(C, point))
    values = {"value": field(point), "jit_value": field(point)}
    for i, (a, c, x) in enumerate(zip(A, C, point)):
        values[f"grad{i}"] = 2.0 * a * x + B * math.cos(phase) * c
    jac = ((2.0 * point[0], -1.0, 0.0), (0.0, math.cos(point[1]), 2.0 * point[2]),
           (point[2], 0.0, point[0]))
    for i, row in enumerate(jac):
        for j, entry in enumerate(row):
            values[f"jac{i}{j}"] = entry
    for i, p in enumerate(((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), point)):
        values[f"vmap{i}"] = field(p)
    return values


def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def main():
    probe = load("jax_values.json")
    control = load("jax_control_values.json")
    run = load("jax_run.json")
    assert probe["mode"] == "probe" and control["mode"] == "control-shifted-point"
    truth = analytic((0.7, -1.2, 2.0))
    control_truth = analytic((-0.4, 0.9, 1.1))
    max_error = max(abs(probe["values"][k] - truth[k]) for k in truth)
    control_error = max(abs(control["values"][k] - control_truth[k]) for k in truth)
    difference = max(abs(control["values"][k] - probe["values"][k]) for k in truth)
    result = {
        "schema": "textlayout.jax-reference-comparison.v1",
        "jax_version": run["jax_version"],
        "max_abs_error": max_error,
        "primary_value": probe["values"]["value"],
        "primary_analytic": truth["value"],
        "gate_max_abs_error": 1e-12,
        "all_gates_pass": max_error <= 1e-12,
        "control_max_abs_error_vs_analytic": control_error,
        "control_max_abs_difference_from_probe": difference,
        "control_detected": control_error <= 1e-12 and difference >= 1e-3,
        "repeat_values_identical": load("repeat-jax_values.json") == probe,
    }
    (HERE / "jax-reference-comparison.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
