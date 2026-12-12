"""Stdlib-only re-verification of the retained DSPy probe evidence.

Re-reads dspy_predictions.json, dspy_control_predictions.json and
dspy_run.json next to this script, re-judges every prediction
against the hand-predeclared case table, recomputes the Evaluate
score and the mean parsed frequency, and rewrites
dspy-reference-comparison.json. No DSPy, no repository code, no
language model.
"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Hand-predeclared: (name, component, frequency_ghz).
CASES = [
    ("resonator-5.25", "resonator", 5.25),
    ("qubit-4.75", "qubit", 4.75),
    ("resonator-6.5", "resonator", 6.5),
    ("qubit-5.0", "qubit", 5.0),
]
MEAN_FREQUENCY_GHZ = 5.375  # exact: (5.25 + 4.75 + 6.5 + 5.0) / 4


def judge(predictions):
    rows = []
    mismatches = 0
    frequencies = []
    for entry, (name, component, frequency) in zip(predictions, CASES, strict=True):
        assert entry["name"] == name, entry
        exact = entry["component"] == component and float(entry["frequency_ghz"]) == frequency
        if not exact:
            mismatches += 1
        frequencies.append(float(entry["frequency_ghz"]))
        rows.append(
            {
                "name": name,
                "expected_component": component,
                "parsed_component": entry["component"],
                "expected_frequency_ghz": frequency,
                "parsed_frequency_ghz": float(entry["frequency_ghz"]),
                "frequency_type": entry["frequency_type"],
                "exact_match": exact,
                "retained_score": float(entry["score"]),
            }
        )
    score = 100.0 * (len(CASES) - mismatches) / len(CASES)
    mean = sum(frequencies) / len(frequencies)
    return rows, mismatches, score, mean


def main() -> int:
    values = json.loads((HERE / "dspy_predictions.json").read_text(encoding="utf-8"))
    control = json.loads(
        (HERE / "dspy_control_predictions.json").read_text(encoding="utf-8")
    )
    run = json.loads((HERE / "dspy_run.json").read_text(encoding="utf-8"))
    assert values["schema"] == "textlayout.dspy-predictions.v1"
    assert values["mode"] == "probe" and control["mode"] == "control-antenna"
    assert values["input_fields"] == ["description"]
    assert values["output_fields"] == ["component", "frequency_ghz"]
    rows, mismatches, score, mean = judge(values["predictions"])
    _crows, control_mismatches, control_score, control_mean = judge(control["predictions"])
    comparison = {
        "schema": "textlayout.dspy-reference-comparison.v1",
        "dspy_version": run["dspy_version"],
        "cases": rows,
        "mismatches": mismatches,
        "evaluate_score": float(values["evaluate_score"]),
        "recomputed_score": score,
        "mean_frequency_ghz": mean,
        "mean_abs_error_ghz": abs(mean - MEAN_FREQUENCY_GHZ),
        "control": {
            "mismatches": control_mismatches,
            "evaluate_score": float(control["evaluate_score"]),
            "recomputed_score": control_score,
            "mean_frequency_ghz": control_mean,
        },
        "all_gates_pass": (
            mismatches == 0
            and float(values["evaluate_score"]) == 100.0
            and score == 100.0
            and abs(mean - MEAN_FREQUENCY_GHZ) <= 1e-12
            and all(row["frequency_type"] == "float" for row in rows)
            and control_mismatches == len(CASES)
            and float(control["evaluate_score"]) == 0.0
            and control_score == 0.0
        ),
    }
    (HERE / "dspy-reference-comparison.json").write_text(
        json.dumps(comparison, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"dspy verify: mismatches={mismatches}, score={score}, "
        f"mean={mean} GHz, control_score={control_score}, "
        f"all_gates_pass={comparison['all_gates_pass']}"
    )
    return 0 if comparison["all_gates_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
