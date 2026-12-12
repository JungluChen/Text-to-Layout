"""Independent stdlib-only re-read of the retained SB3 evidence.

Recomputes optimal / reversed-optimal returns by exact simulation of
the declared dynamics (no SB3/torch/repository code).
"""

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
STARTS = (-3, -2, -1, 0, 1)


def simulate(start, action):
    position, total = start, 0.0
    for step in range(1, 21):
        position = max(-3, min(3, position + action - 1))
        total += -0.1 + (1.0 if position == 2 else 0.0)
        if position == 2:
            return total, step
    return total, 20


def analytic(action):
    values = {"deterministic_agreement": 1.0, "save_load_agreement": 1.0}
    for i, start in enumerate(STARTS):
        total, steps = simulate(start, action)
        values[f"return{i}"], values[f"steps{i}"] = total, float(steps)
    return values


def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def main():
    probe = load("stable_baselines3_values.json")
    control = load("stable_baselines3_control_values.json")
    run = load("stable_baselines3_run.json")
    assert probe["mode"] == "probe" and control["mode"] == "control-reversed-actions"
    truth, control_truth = analytic(2), analytic(0)
    max_error = max(abs(probe["values"][k] - truth[k]) for k in truth)
    control_error = max(abs(control["values"][k] - control_truth[k]) for k in truth)
    difference = max(abs(control["values"][k] - probe["values"][k]) for k in truth)
    result = {
        "schema": "textlayout.stable-baselines3-reference-comparison.v1",
        "stable_baselines3_version": run["stable_baselines3_version"],
        "max_abs_error": max_error,
        "primary_value": probe["values"]["return0"],
        "primary_analytic": truth["return0"],
        "gate_max_abs_error": 1e-6,
        "all_gates_pass": max_error <= 1e-6,
        "control_max_abs_error_vs_analytic": control_error,
        "control_max_abs_difference_from_probe": difference,
        "control_detected": control_error <= 1e-6 and difference >= 1e-3,
        "repeat_values_identical": load("repeat-stable_baselines3_values.json") == probe,
    }
    (HERE / "stable-baselines3-reference-comparison.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
