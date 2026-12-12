#!/usr/bin/env python3
"""Re-verify the retained PyVISA-py backend-probe run record.

Usage: python3 docs/progress/evidence/2026-12-07-200001/pyvisa-py-verify.py

Re-parses pyvisa_py_run.json through the adapter's strict parser and
asserts every acceptance gate against the predeclared values. Exits 0
only when the record passes.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))

from textlayout.solvers.pyvisa_py_adapter import (  # noqa: E402
    EXPECTED_CURRENT_A,
    EXPECTED_ERROR,
    EXPECTED_IDN,
    PyvisaPyAdapter,
)

HERE = Path(__file__).resolve().parent


def main() -> int:
    assessment = PyvisaPyAdapter().parse(HERE / "pyvisa_py_run.json")
    assert assessment.backend_module == "pyvisa_py.highlevel", assessment
    assert assessment.backend_class == "PyVisaLibrary", assessment
    assert assessment.idn == EXPECTED_IDN, assessment
    assert abs(assessment.current_a - EXPECTED_CURRENT_A) <= 1e-12, assessment
    assert assessment.error_queue == EXPECTED_ERROR, assessment
    assert assessment.negative_control_raised is True, assessment
    assert assessment.all_gates_pass is True, assessment
    print("pyvisa-py run record VERIFIED: all gates pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
