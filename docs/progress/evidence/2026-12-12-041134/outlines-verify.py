"""Stdlib-only independent re-read of the retained Outlines evidence.

Recomputes, without importing outlines or repository code: the
candidate accept/reject table (hand-predeclared below), the retained
regex verdicts via stdlib ``re``, schema validity via a hand-written
JSON check, the exact mean accepted frequency (5.1875 GHz), and the
FSM anchors (valid string finished; antenna control blocked at index
15 with allowed {q, r}). Writes outlines-reference-comparison.json.
"""

import json
import math
import re
import sys
from pathlib import Path

EXPECTED = [
    ("valid-resonator", True, True),
    ("valid-qubit-compact", True, True),
    ("valid-spaced", True, True),
    ("valid-exponent", True, True),
    ("invalid-enum", False, False),
    ("invalid-missing-field", False, False),
    ("invalid-extra-field", False, False),
    ("invalid-string-frequency", False, False),
    ("invalid-trailing-comma", False, False),
    ("reordered-keys", False, True),  # schema-valid, regex order-enforced
]
MEAN_GHZ = 5.1875


def manual_schema_valid(text):
    try:
        parsed = json.loads(text)
    except ValueError:
        return False
    if not isinstance(parsed, dict) or set(parsed) != {"component", "frequency_ghz"}:
        return False
    if parsed["component"] not in ("resonator", "qubit"):
        return False
    freq = parsed["frequency_ghz"]
    return isinstance(freq, (int, float)) and not isinstance(freq, bool) and math.isfinite(freq)


def main() -> int:
    here = Path(__file__).resolve().parent
    values = json.loads((here / "outlines_constraint.json").read_text(encoding="utf-8"))
    control = json.loads(
        (here / "outlines_control_constraint.json").read_text(encoding="utf-8")
    )
    run = json.loads((here / "outlines_run.json").read_text(encoding="utf-8"))
    compiled = re.compile(values["regex"])
    rows = []
    outlines_mismatches = regex_mismatches = manual_mismatches = 0
    frequencies = []
    for entry, (name, expected_accept, expected_valid) in zip(
        values["candidates"], EXPECTED, strict=True
    ):
        assert entry["name"] == name
        regex_accept = bool(compiled.fullmatch(entry["text"]))
        manual_valid = manual_schema_valid(entry["text"])
        outlines_mismatches += entry["outlines_matches"] is not expected_accept
        regex_mismatches += regex_accept is not expected_accept
        manual_mismatches += manual_valid is not expected_valid
        if expected_accept:
            frequencies.append(float(json.loads(entry["text"])["frequency_ghz"]))
        rows.append(
            {
                "name": name,
                "expected_accept": expected_accept,
                "outlines_matches": entry["outlines_matches"],
                "stdlib_regex_accept": regex_accept,
                "manual_schema_valid": manual_valid,
                "expected_schema_valid": expected_valid,
            }
        )
    mean = sum(frequencies) / len(frequencies)
    fsm = values["fsm"]
    blocked = fsm["control_blocked"]
    comparison = {
        "schema": "textlayout.outlines-reference-comparison.v1",
        "outlines_version": run["outlines_version"],
        "candidates": rows,
        "outlines_mismatches": outlines_mismatches,
        "stdlib_regex_mismatches": regex_mismatches,
        "manual_schema_mismatches": manual_mismatches,
        "accepted_frequencies_ghz": frequencies,
        "mean_frequency_ghz": mean,
        "mean_abs_error_ghz": abs(mean - MEAN_GHZ),
        "fsm_valid_finished": fsm["valid_finished"],
        "fsm_control_blocked": blocked,
        "control_mode": control["mode"],
        "control_blocked": control["fsm"]["control_blocked"],
        "all_gates_pass": (
            outlines_mismatches == 0
            and regex_mismatches == 0
            and manual_mismatches == 0
            and frequencies == [5.5, 4.25, 6.0, 5.0]
            and mean == MEAN_GHZ
            and fsm["valid_finished"] is True
            and blocked == {"index": 15, "char": "a", "allowed_chars": ["q", "r"]}
            and control["fsm"]["control_blocked"] == blocked
        ),
    }
    out = here / "outlines-reference-comparison.json"
    out.write_text(json.dumps(comparison, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: comparison[k] for k in (
        "outlines_mismatches", "stdlib_regex_mismatches", "manual_schema_mismatches",
        "mean_frequency_ghz", "mean_abs_error_ghz", "all_gates_pass")}, indent=2))
    return 0 if comparison["all_gates_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
