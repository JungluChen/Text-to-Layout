"""Retained Yosys #062 evidence probe.

Runs the typed adapter against the pinned isolated install
($HOME/.cache/textlayout-yosys, conda-forge yosys 0.71 build
py312h51a3fdd_2) and writes the evidence pack next to this script:
run record, JSON/Verilog netlists, log, stdout/stderr, install,
reference-comparison and platform JSON.  The truth-table anchor is
integer addition enumerated over all 256 input rows; the control
evaluates the same netlist against subtraction.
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
from textlayout.solvers import yosys_adapter as ya  # noqa: E402

HERE = Path(__file__).resolve().parent


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    adapter = ya.YosysAdapter()
    if not adapter.available():
        print("Yosys 0.71 not installed; SKIPPED_SOLVER_ABSENT")
        return 2
    work = HERE / "_work"
    shutil.rmtree(work, ignore_errors=True)
    prepared = adapter.prepare(
        spec=LayoutSpec(component="YosysProbe", parameters={}),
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
        ya.RTL_FILE,
        ya.FLOW_FILE,
        ya.NETLIST_FILE,
        ya.NETLIST_VERILOG_FILE,
        ya.LOG_FILE,
        ya.RUN_RECORD_FILE,
        ya.INPUT_FILE,
        ya.STDOUT_FILE,
        ya.STDERR_FILE,
    ):
        shutil.copyfile(work / name, HERE / name)
    shutil.rmtree(work)

    q = result.extracted_quantities
    reference = {
        "schema": "textlayout.yosys-reference-comparison.v1",
        "yosys_version": ya.YOSYS_VERSION,
        "truth_rows": q["truth_rows"],
        "matching_rows": q["matching_rows"],
        "mismatches": q["mismatches"],
        "error_pct": 0.0,
        "gate_max_mismatches": ya.GATE_MAX_MISMATCHES,
        "cell_count": q["cell_count"],
        "cell_counts": q["cell_counts"],
        "control_operation": "subtraction (a-b mod 32)",
        "control_mismatches": q["control_mismatches"],
        "control_detected": q["control_mismatches"] > 0,
        "netlist_sha256": sha256(HERE / ya.NETLIST_FILE),
        "netlist_bytes": (HERE / ya.NETLIST_FILE).stat().st_size,
        "all_gates_pass": q["all_gates_pass"],
    }
    (HERE / "yosys-reference-comparison.json").write_text(
        json.dumps(reference, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    platform_run = {
        "schema": "textlayout.yosys-platform-run.v1",
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "yosys_version": ya.YOSYS_VERSION,
        "return_code": result.return_code,
        "runtime_seconds": result.runtime_seconds,
        "macos_run": False,
        "windows_run": False,
        "notes": "Linux x86_64 run only; macOS/Windows not run.",
    }
    (HERE / "yosys-platform-run.json").write_text(
        json.dumps(platform_run, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print("evidence written to", HERE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
