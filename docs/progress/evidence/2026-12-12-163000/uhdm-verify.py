"""Re-verify the retained UHDM evidence pack without UHDM."""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / "src"))

from textlayout.solvers.uhdm_adapter import assess_uhdm_run  # noqa: E402


def main() -> int:
    record = json.loads((HERE / "uhdm_run.json").read_text(encoding="utf-8"))
    reference = json.loads((HERE / "uhdm-reference-comparison.json").read_text(encoding="utf-8"))
    assessment = assess_uhdm_run(
        record,
        (HERE / "uhdm-build.stdout.txt").read_text(encoding="utf-8"),
        (HERE / "uhdm-read.stdout.txt").read_text(encoding="utf-8"),
        (HERE / "uhdm-hier.stdout.txt").read_text(encoding="utf-8"),
        HERE / "probe.uhdm",
    )
    print(assessment.model_dump_json(indent=2))
    ok = (
        assessment.all_gates_pass
        and assessment.instances == reference["instances"] == 3
        and assessment.ports == reference["ports"] == 6
        and reference["control_detected"] is True
    )
    print("OK" if ok else "MISMATCH")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
