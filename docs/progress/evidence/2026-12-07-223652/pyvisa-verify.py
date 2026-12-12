#!/usr/bin/env python3
"""Re-verify the retained PyVISA frontend-probe run record.

Usage: python3 docs/progress/evidence/2026-12-07-223652/pyvisa-verify.py

Re-parses pyvisa_run.json through the adapter's strict parser and
asserts every acceptance gate against the predeclared values. Exits 0
only when the record passes.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))

from textlayout.solvers.pyvisa_adapter import (  # noqa: E402
    EXPECTED_DC_LIST,
    EXPECTED_ERROR_CODE,
    EXPECTED_IDN,
    EXPECTED_TIMEOUT_MS,
    EXPECTED_VOLT_V,
    PyvisaAdapter,
)

HERE = Path(__file__).resolve().parent


def main() -> int:
    assessment = PyvisaAdapter().parse(HERE / "pyvisa_run.json")
    assert assessment.default_backend_module == "pyvisa_py.highlevel", assessment
    assert assessment.default_backend_class == "PyVisaLibrary", assessment
    assert assessment.resource_info_pass is True, assessment
    assert assessment.idn == EXPECTED_IDN, assessment
    assert abs(assessment.volt_v - EXPECTED_VOLT_V) <= 1e-12, assessment
    assert tuple(assessment.dc_list) == EXPECTED_DC_LIST, assessment
    assert assessment.write_read_matches_query is True, assessment
    assert assessment.timeout_ms == EXPECTED_TIMEOUT_MS, assessment
    assert assessment.error_code == EXPECTED_ERROR_CODE, assessment
    assert assessment.all_gates_pass is True, assessment
    print("pyvisa run record VERIFIED: all gates pass")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
