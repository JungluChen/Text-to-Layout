"""Re-verify the retained Verilator evidence pack without Verilator."""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / "src"))

from textlayout.solvers.verilator_adapter import assess_verilator_run  # noqa: E402


def main() -> int:
    record = json.loads((HERE / "verilator_run.json").read_text(encoding="utf-8"))
    reference = json.loads(
        (HERE / "verilator-reference-comparison.json").read_text(encoding="utf-8")
    )
    assessment = assess_verilator_run(record, HERE / "sim_output.txt")
    print(assessment.model_dump_json(indent=2))
    ok = (
        assessment.all_gates_pass
        and assessment.sequence == reference["sequence"]
        and assessment.mismatches == 0
        and assessment.control_mismatches == reference["control_mismatches"]
    )
    print("OK" if ok else "MISMATCH")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
