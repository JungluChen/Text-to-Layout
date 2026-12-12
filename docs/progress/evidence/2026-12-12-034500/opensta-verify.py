"""Re-verify the retained OpenSTA evidence pack without OpenSTA."""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / "src"))

from textlayout.solvers.opensta_adapter import assess_opensta_run  # noqa: E402


def main() -> int:
    record = json.loads((HERE / "opensta_run.json").read_text(encoding="utf-8"))
    reference = json.loads((HERE / "opensta-reference-comparison.json").read_text(encoding="utf-8"))
    stdout = (HERE / "opensta.stdout.txt").read_text(encoding="utf-8")
    assessment = assess_opensta_run(record, HERE / "timing_report.txt", stdout)
    print(assessment.model_dump_json(indent=2))
    ok = (
        assessment.all_gates_pass
        and assessment.arrival_ns == reference["arrival_ns"] == 0.24
        and assessment.slack_ns == reference["slack_ns"] == 0.76
        and reference["control_slack_ns"] == -0.04
        and reference["control_detected"] is True
    )
    print("OK" if ok else "MISMATCH")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
