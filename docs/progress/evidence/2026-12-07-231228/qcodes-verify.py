#!/usr/bin/env python3
"""Re-verify the retained QCoDeS sweep-probe run record.

Usage: python3 docs/progress/evidence/2026-12-07-231228/qcodes-verify.py

Re-parses qcodes_run.json through the adapter's strict parser and
asserts every acceptance gate against the predeclared values. Exits 0
only when the record passes.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))

from textlayout.solvers.qcodes_adapter import (  # noqa: E402
    EXPECTED_FREQS_HZ,
    EXPECTED_S21,
    QcodesAdapter,
)

HERE = Path(__file__).resolve().parent


def main() -> int:
    assessment = QcodesAdapter().parse(HERE / "qcodes_run.json")
    assert assessment.run_id == 1, assessment
    assert len(assessment.guid) > 0, assessment
    assert assessment.is_completed is True, assessment
    assert assessment.dond_importable is True, assessment
    assert tuple(assessment.freqs_hz) == EXPECTED_FREQS_HZ, assessment
    assert tuple(assessment.s21) == EXPECTED_S21, assessment
    assert assessment.max_rel_error <= 1e-9, assessment
    assert assessment.n_rows == len(EXPECTED_FREQS_HZ), assessment
    assert assessment.sqlite_matches_api is True, assessment
    assert assessment.experiment_match is True, assessment
    assert assessment.all_gates_pass is True, assessment
    print("qcodes run record VERIFIED: all gates pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
