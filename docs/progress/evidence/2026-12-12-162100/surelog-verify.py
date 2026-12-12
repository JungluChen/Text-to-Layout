"""Re-verify the retained Surelog evidence pack without Surelog."""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / "src"))

from textlayout.solvers.surelog_adapter import assess_surelog_run  # noqa: E402


def main() -> int:
    record = json.loads((HERE / "surelog_run.json").read_text(encoding="utf-8"))
    reference = json.loads(
        (HERE / "surelog-reference-comparison.json").read_text(encoding="utf-8")
    )
    stdout = (HERE / "surelog.stdout.txt").read_text(encoding="utf-8")
    assessment = assess_surelog_run(record, stdout, HERE / "surelog.uhdm")
    print(assessment.model_dump_json(indent=2))
    ok = (
        assessment.all_gates_pass
        and assessment.instances == reference["instances"] == 3
        and assessment.leaf_instances == reference["leaf_instances"] == 2
        and reference["control_detected"] is True
        and reference["control_uhdm_written"] is False
    )
    print("OK" if ok else "MISMATCH")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
