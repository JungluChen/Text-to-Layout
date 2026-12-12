"""Independent stdlib-only re-read of the retained Mitiq evidence.

Reads the retained ZNE values (forward ZNE + cross-check + noisy
mitigation) and the identity-gate control values, checks them against
the exact analytic truth (X flips |0> to |1>, so <Z> = -1; I leaves
|0>, so <Z> = +1; no Mitiq, no numpy, no repository code), and reports
the worst errors, the cross-check difference, the mitigation
improvement, and the control detection. Writes
mitiq-reference-comparison.json next to the evidence.
"""

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
IDEAL_Z = -1.0
CONTROL_Z = 1.0


def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def main():
    probe = load("mitiq_zne.json")
    control = load("mitiq_control_zne.json")
    run = load("mitiq_run.json")
    assert probe["mode"] == "probe" and probe["circuit"] == ["X"]
    assert control["mode"] == "control-identity" and control["circuit"] == ["I"]
    assert probe["noise_p"] == 0.05 and probe["scale_factors"] == [1.0, 2.0, 3.0]
    values = probe["values"]
    richardson_error = abs(values["richardson_noiseless"] - IDEAL_Z)
    linear_error = abs(values["linear_noiseless"] - IDEAL_Z)
    cross_error = abs(values["richardson_noiseless"] - values["linear_noiseless"])
    unmitigated_error = abs(values["unmitigated_noisy"] - IDEAL_Z)
    mitigated_error = abs(values["linear_noisy"] - IDEAL_Z)
    control_error = max(
        abs(value - CONTROL_Z) for value in control["values"].values()
    )
    control_diff = max(
        abs(control["values"][name] - values[name])
        for name in (
            "unmitigated_noiseless",
            "richardson_noiseless",
            "linear_noiseless",
        )
    )
    result = {
        "schema": "textlayout.mitiq-reference-comparison.v1",
        "mitiq_version": run["mitiq_version"],
        "richardson_max_abs_error": richardson_error,
        "linear_max_abs_error": linear_error,
        "cross_max_abs_error": cross_error,
        "unmitigated_noisy_error": unmitigated_error,
        "mitigated_noisy_error": mitigated_error,
        "mitigation_improves": mitigated_error < unmitigated_error,
        "gate_max_abs_z_error": 1e-9,
        "gate_max_mitigated_error": 0.02,
        "all_gates_pass": (
            richardson_error <= 1e-9
            and linear_error <= 1e-9
            and cross_error <= 1e-9
            and mitigated_error < unmitigated_error
            and mitigated_error <= 0.02
        ),
        "control_max_abs_error_vs_identity_truth": control_error,
        "control_max_abs_difference_from_probe": control_diff,
        "control_detected": control_error <= 1e-9 and control_diff >= 1e-6,
    }
    (HERE / "mitiq-reference-comparison.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
