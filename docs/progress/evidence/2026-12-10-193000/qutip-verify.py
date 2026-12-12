"""Independent re-read of the retained QuTiP evidence (stdlib only).

No adapter import: from-scratch JSON reading, analytic Rabi
expectations from first principles, and the control check. Writes
``qutip-reference-comparison.json`` next to this script.
"""

import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
OMEGA = 2.0 * math.pi
GATE = 1e-7


def analytic(t, omega):
    return (0.0, -math.sin(omega * t), math.cos(omega * t))


def load_series(filename):
    data = json.loads((HERE / filename).read_text(encoding="utf-8"))
    return data


def max_error(data):
    worst = 0.0
    for t, sx, sy, sz in zip(
        data["times"],
        data["expectations"]["sigmax"],
        data["expectations"]["sigmay"],
        data["expectations"]["sigmaz"],
    ):
        for got, want in zip((sx, sy, sz), analytic(t, data["omega"])):
            worst = max(worst, abs(got - want))
    return worst


def max_difference(first, second):
    worst = 0.0
    for name in ("sigmax", "sigmay", "sigmaz"):
        for a, b in zip(first["expectations"][name], second["expectations"][name]):
            worst = max(worst, abs(a - b))
    return worst


mesolve = load_series("qutip_expectations.json")
sesolve = load_series("qutip_expectations_sesolve.json")
control = load_series("qutip_control_expectations.json")
run = json.loads((HERE / "qutip_run.json").read_text(encoding="utf-8"))
control_run = json.loads((HERE / "qutip_control_run.json").read_text(encoding="utf-8"))

mesolve_error = max_error(mesolve)
sesolve_error = max_error(sesolve)
cross_error = max_difference(mesolve, sesolve)
control_error = max_error(control)
control_diff = max_difference(control, mesolve)
sz_mid = mesolve["expectations"]["sigmaz"][50]
grid_ok = (
    len(mesolve["times"]) == 101
    and mesolve["times"][0] == 0.0
    and mesolve["times"][-1] == 1.0
    and all(
        abs((b - a) - 0.01) <= 1e-12
        for a, b in zip(mesolve["times"], mesolve["times"][1:])
    )
    and mesolve["times"] == sesolve["times"] == control["times"]
)
all_gates_pass = (
    run["qutip_version"] == "5.3.1"
    and run["results"]["return_code"] == 0
    and run["results"]["solver_success"] is True
    and grid_ok
    and mesolve_error <= GATE
    and sesolve_error <= GATE
    and cross_error <= GATE
)
control_detected = control_error <= GATE and control_diff >= 1e-6

comparison = {
    "schema": "textlayout.qutip-reference-comparison.v1",
    "independent_reread": {
        "mesolve_max_abs_error": mesolve_error,
        "sesolve_max_abs_error": sesolve_error,
        "cross_max_abs_error": cross_error,
        "sz_at_half_period": sz_mid,
        "time_grid_ok": grid_ok,
        "qutip_version": run["qutip_version"],
        "all_gates_pass": all_gates_pass,
    },
    "control": {
        "max_abs_error_vs_no_drive_truth": control_error,
        "max_abs_difference_from_rabi": control_diff,
        "control_detected": control_detected,
    },
}
(HERE / "qutip-reference-comparison.json").write_text(
    json.dumps(comparison, indent=2) + "\n", encoding="utf-8"
)
print(f"mesolve_max_abs_error = {mesolve_error:.6e}")
print(f"sesolve_max_abs_error = {sesolve_error:.6e}")
print(f"cross_max_abs_error = {cross_error:.6e}")
print(f"sz_at_half_period = {sz_mid}")
print(f"control max_abs_error = {control_error:.6e}")
print(f"control max_abs_difference = {control_diff}")
print(f"all_gates_pass = {all_gates_pass}")
print(f"control_detected = {control_detected}")
