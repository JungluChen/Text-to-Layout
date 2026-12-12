"""Independently re-verify the retained Yosys evidence pack.

Recomputes the adder truth table from the retained netlist.json with
the adapter's stdlib evaluator and checks the run/reference records.
Exits non-zero on any disagreement.  Does not need Yosys installed.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / "src"))

from textlayout.solvers.yosys_adapter import assess_yosys_run  # noqa: E402


def main() -> int:
    record = json.loads((HERE / "yosys_run.json").read_text(encoding="utf-8"))
    reference = json.loads((HERE / "yosys-reference-comparison.json").read_text(encoding="utf-8"))
    assessment = assess_yosys_run(record, HERE / "netlist.json")
    print(assessment.model_dump_json(indent=2))
    ok = (
        assessment.all_gates_pass
        and assessment.matching_rows == reference["matching_rows"] == 256
        and assessment.mismatches == reference["mismatches"] == 0
        and assessment.control_mismatches == reference["control_mismatches"]
        and assessment.cell_count == reference["cell_count"]
    )
    print("OK" if ok else "MISMATCH")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
