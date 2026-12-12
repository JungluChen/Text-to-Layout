#!/usr/bin/env python3
"""Re-verify the retained PyMeasure sweep-probe run record.

Usage: python3 docs/progress/evidence/2026-12-07-224539/pymeasure-verify.py

Re-parses pymeasure_run.json through the adapter's strict parser and
asserts every acceptance gate against the predeclared values. Exits 0
only when the record passes.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))

from textlayout.solvers.pymeasure_adapter import (  # noqa: E402
    EXPECTED_IDN,
    EXPECTED_MEASURED,
    EXPECTED_VOLTAGES,
    SET_READBACK_V,
    PymeasureAdapter,
)

HERE = Path(__file__).resolve().parent


def main() -> int:
    assessment = PymeasureAdapter().parse(HERE / "pymeasure_run.json")
    assert assessment.idn == EXPECTED_IDN, assessment
    assert abs(assessment.set_readback_v - SET_READBACK_V) <= 1e-12, assessment
    assert tuple(assessment.voltages) == EXPECTED_VOLTAGES, assessment
    assert tuple(assessment.measured) == EXPECTED_MEASURED, assessment
    assert assessment.max_abs_error <= 1e-9, assessment
    assert assessment.n_rows == len(EXPECTED_VOLTAGES), assessment
    assert assessment.worker_finished is True, assessment
    assert assessment.parameters_match is True, assessment
    assert assessment.all_gates_pass is True, assessment
    print("pymeasure run record VERIFIED: all gates pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
