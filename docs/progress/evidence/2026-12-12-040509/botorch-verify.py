"""Independent stdlib-only re-read of the retained BoTorch evidence.

Recomputes closed-form GP posterior mean/variance and EI with math
only (no BoTorch/torch/repository code) and checks retained values.
"""

import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
TRAIN_X = (0.0, 0.2, 0.4, 0.6, 0.8)
TEST_X = (0.1, 0.3, 0.5, 0.7, 0.9)
MEAN, LS, OS_, NOISE = 0.1, 0.35, 1.3, 1e-4


def kernel(a, b):
    return OS_ * math.exp(-0.5 * ((a - b) / LS) ** 2)


def solve(matrix, rhs):
    n = len(rhs)
    rows = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(rows[r][col]))
        rows[col], rows[pivot] = rows[pivot], rows[col]
        for r in range(n):
            if r != col:
                factor = rows[r][col] / rows[col][col]
                for c in range(col, n + 1):
                    rows[r][c] -= factor * rows[col][c]
    return [rows[i][n] / rows[i][i] for i in range(n)]


def analytic(offset):
    targets = [math.sin(2.0 * math.pi * x) + offset for x in TRAIN_X]
    gram = [[kernel(a, b) + (NOISE if a == b else 0.0) for b in TRAIN_X] for a in TRAIN_X]
    alpha = solve(gram, [y - MEAN for y in targets])
    best = max(targets)
    values = {"best_f": best}
    for i, x in enumerate(TEST_X):
        k = [kernel(x, t) for t in TRAIN_X]
        mu = MEAN + sum(ki * ai for ki, ai in zip(k, alpha))
        var = OS_ - sum(ki * si for ki, si in zip(k, solve(gram, k)))
        sigma = math.sqrt(max(var, 0.0))
        u = (mu - best) / sigma if sigma else 0.0
        ei = (mu - best) * 0.5 * (1 + math.erf(u / math.sqrt(2))) + sigma * math.exp(
            -0.5 * u * u) / math.sqrt(2 * math.pi) if sigma else max(mu - best, 0.0)
        values[f"mean{i}"], values[f"var{i}"], values[f"ei{i}"] = mu, var, ei
    return values


def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def main():
    probe, control, run = load("botorch_values.json"), load("botorch_control_values.json"), load("botorch_run.json")
    assert probe["mode"] == "probe" and control["mode"] == "control-offset-targets"
    truth, control_truth = analytic(0.0), analytic(0.5)
    max_error = max(abs(probe["values"][k] - truth[k]) for k in truth)
    control_error = max(abs(control["values"][k] - control_truth[k]) for k in truth)
    difference = max(abs(control["values"][k] - probe["values"][k]) for k in truth)
    result = {
        "schema": "textlayout.botorch-reference-comparison.v1",
        "botorch_version": run["botorch_version"],
        "max_abs_error": max_error,
        "primary_value": probe["values"]["mean1"],
        "primary_analytic": truth["mean1"],
        "gate_max_abs_error": 1e-9,
        "all_gates_pass": max_error <= 1e-9,
        "control_max_abs_error_vs_analytic": control_error,
        "control_max_abs_difference_from_probe": difference,
        "control_detected": control_error <= 1e-9 and difference >= 1e-3,
        "repeat_values_identical": load("repeat-botorch_values.json") == probe,
    }
    (HERE / "botorch-reference-comparison.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
