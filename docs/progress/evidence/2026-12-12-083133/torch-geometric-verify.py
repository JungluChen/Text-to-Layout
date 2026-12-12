"""Independent stdlib-only re-read of the retained PyTorch Geometric evidence.

Recomputes the Kipf-Welling GCN aggregation with math only (no
PyTorch Geometric/torch/repository code) and checks retained values.
"""

import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
FEATURES = [[1.0, 0.25], [0.5, 2.0], [-1.0, 1.0], [0.25, -0.75]]
EDGES = [[0, 1], [1, 0], [1, 2], [2, 1], [2, 3], [3, 2], [0, 2], [2, 0]]
WEIGHT = [[0.5, -0.25], [1.5, 0.75]]
BIAS = [0.125, -0.375]


def analytic(self_loops):
    n = 4
    adjacency = [[0.0] * n for _ in range(n)]
    for source, target in EDGES:
        adjacency[target][source] += 1.0
    if self_loops:
        for i in range(n):
            adjacency[i][i] += 1.0
    degree = [sum(row) for row in adjacency]
    projected = [
        [sum(FEATURES[i][k] * WEIGHT[j][k] for k in range(2)) for j in range(2)]
        for i in range(n)
    ]
    return {
        f"out{i}{c}": BIAS[c]
        + sum(
            adjacency[i][j] / math.sqrt(degree[i] * degree[j]) * projected[j][c]
            for j in range(n)
        )
        for i in range(n)
        for c in range(2)
    }


def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def main():
    probe = load("torch_geometric_values.json")
    control = load("torch_geometric_control_values.json")
    run = load("torch_geometric_run.json")
    assert probe["mode"] == "probe" and control["mode"] == "control-no-self-loops"
    assert run["torch_geometric_version"] == "2.8.1"
    assert run["torch_version"] == "2.15.0+cpu"
    truth, control_truth = analytic(True), analytic(False)
    err = max(abs(probe["values"][k] - truth[k]) for k in truth)
    cerr = max(abs(control["values"][k] - control_truth[k]) for k in truth)
    diff = max(abs(control["values"][k] - probe["values"][k]) for k in truth)
    assert err <= 1e-9, err
    assert cerr <= 1e-9, cerr
    assert diff >= 1e-3, diff
    print(f"probe max_abs_error={err:.6g} control_max_abs_error={cerr:.6g} "
          f"control_difference={diff:.6g} primary={probe['values']['out00']!r}")


if __name__ == "__main__":
    main()
