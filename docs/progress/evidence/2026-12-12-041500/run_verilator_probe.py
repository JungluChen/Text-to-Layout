"""Retained Verilator #065 evidence probe.

Runs the typed adapter against the pinned isolated install
($HOME/.cache/textlayout-verilator, conda-forge verilator 5.054)
and writes the evidence pack next to this script.  Expected
sequence is exact: reset to 0, then 17 increments mod 16, giving
0,1,...,15,0,1 over 18 clock edges.
"""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))

from textlayout.models import Geometry, Technology  # noqa: E402
from textlayout.schemas.dsl import LayoutSpec  # noqa: E402
from textlayout.solvers import verilator_adapter as va  # noqa: E402

HERE = Path(__file__).resolve().parent


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    adapter = va.VerilatorAdapter()
    if not adapter.available():
        print("Verilator 5.054 not installed; SKIPPED_SOLVER_ABSENT")
        return 2
    work = HERE / "_work"
    shutil.rmtree(work, ignore_errors=True)
    prepared = adapter.prepare(
        spec=LayoutSpec(component="VerilatorProbe", parameters={}),
        geometry=Geometry(name="probe", polygons=()),
        technology=Technology(name="generic_2metal", layers={}),
        output_dir=work,
    )
    result = adapter.execute(prepared)
    print(result.status, result.reason)
    print(json.dumps(result.extracted_quantities, indent=2, sort_keys=True))
    if not adapter.verify(result):
        print("VERIFY FAILED")
        return 1
    for name in (
        va.RTL_FILE,
        va.HARNESS_FILE,
        va.SIM_OUTPUT_FILE,
        va.RUN_RECORD_FILE,
        va.INPUT_FILE,
        va.STDOUT_FILE,
        va.STDERR_FILE,
    ):
        shutil.copyfile(work / name, HERE / name)
    shutil.rmtree(work)

    q = result.extracted_quantities
    reference = {
        "schema": "textlayout.verilator-reference-comparison.v1",
        "verilator_version": va.VERILATOR_VERSION,
        "clock_edges": q["clock_edges"],
        "expected_sequence": q["expected_sequence"],
        "sequence": q["sequence"],
        "matching_samples": q["matching_samples"],
        "mismatches": q["mismatches"],
        "error_pct": 0.0,
        "gate_max_mismatches": va.GATE_MAX_MISMATCHES,
        "control_sequence": list(va.CONTROL_SEQUENCE),
        "control_mismatches": q["control_mismatches"],
        "control_detected": q["control_mismatches"] > 0,
        "sim_output_sha256": sha256(HERE / va.SIM_OUTPUT_FILE),
        "all_gates_pass": q["all_gates_pass"],
    }
    (HERE / "verilator-reference-comparison.json").write_text(
        json.dumps(reference, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    platform_run = {
        "schema": "textlayout.verilator-platform-run.v1",
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "verilator_version": va.VERILATOR_VERSION,
        "return_code": result.return_code,
        "runtime_seconds": result.runtime_seconds,
        "macos_run": False,
        "windows_run": False,
        "notes": "Linux x86_64 run only; macOS/Windows not run.",
    }
    (HERE / "verilator-platform-run.json").write_text(
        json.dumps(platform_run, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print("evidence written to", HERE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
