"""Retained OpenSTA #082 evidence probe.

Runs the typed adapter against the pinned isolated install
($HOME/.cache/textlayout-opensta, OpenSTA 3.2.0 source build at
commit e58fa374, GPL-3.0 external process only) and writes the
evidence pack next to this script, including a control run with
set_max_delay 0.20 ns that must report -0.04 ns slack (VIOLATED).
Hand calculation: flat NLDM fall delay 0.12 ns x 2 buffers =
0.24 ns arrival; slack 1.0 - 0.24 = 0.76 ns.
"""

from __future__ import annotations

import hashlib
import json
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))

from textlayout.models import Geometry, Technology  # noqa: E402
from textlayout.schemas.dsl import LayoutSpec  # noqa: E402
from textlayout.solvers import opensta_adapter as oa  # noqa: E402

HERE = Path(__file__).resolve().parent


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    adapter = oa.OpenStaAdapter()
    if not adapter.available():
        print("OpenSTA 3.2.0 not installed; SKIPPED_SOLVER_ABSENT")
        return 2
    work = HERE / "_work"
    shutil.rmtree(work, ignore_errors=True)
    prepared = adapter.prepare(
        spec=LayoutSpec(component="OpenStaProbe", parameters={}),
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

    # Control: tighten max_delay to 0.20 ns; slack must go negative.
    control_tcl = oa.TCL_TEXT.replace("set_max_delay 1.0", "set_max_delay 0.20").replace(
        "timing_report.txt", "control_report.txt"
    )
    (work / "control.tcl").write_text(control_tcl, encoding="utf-8")
    exe = adapter.discover()
    assert exe is not None
    control = subprocess.run(
        [exe, "-no_init", "-exit", "control.tcl"],
        cwd=work,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    (work / "control.stdout.txt").write_text(control.stdout, encoding="utf-8")
    control_parsed = oa.parse_timing_report(
        (work / "control_report.txt").read_text(encoding="utf-8")
    )
    print("control", control_parsed)
    control_ok = (
        control.returncode == 0
        and control_parsed["slack_status"] == "VIOLATED"
        and control_parsed["slack_ns"] is not None
        and abs(control_parsed["slack_ns"] - oa.EXPECTED_CONTROL_SLACK_NS)
        <= oa.GATE_MAX_ABS_ERROR_NS
    )
    if not control_ok:
        print("CONTROL GATE FAILED")
        return 1

    for name in (
        oa.LIBERTY_FILE,
        oa.NETLIST_FILE,
        oa.TCL_FILE,
        oa.REPORT_FILE,
        oa.RUN_RECORD_FILE,
        oa.INPUT_FILE,
        oa.STDOUT_FILE,
        oa.STDERR_FILE,
        "control.tcl",
        "control_report.txt",
        "control.stdout.txt",
    ):
        shutil.copyfile(work / name, HERE / name)
    shutil.rmtree(work)

    q = result.extracted_quantities
    reference = {
        "schema": "textlayout.opensta-reference-comparison.v1",
        "opensta_version": oa.OPENSTA_VERSION,
        "hand_calculation": "2 buffers x 0.12 ns fall delay = 0.24 ns arrival; "
        "slack 1.0 - 0.24 = 0.76 ns",
        "expected_arrival_ns": oa.EXPECTED_ARRIVAL_NS,
        "arrival_ns": q["arrival_ns"],
        "arrival_abs_error_ns": q["arrival_abs_error_ns"],
        "expected_slack_ns": oa.EXPECTED_SLACK_NS,
        "slack_ns": q["slack_ns"],
        "slack_abs_error_ns": q["slack_abs_error_ns"],
        "worst_slack_ns": q["worst_slack_ns"],
        "stage_delays_ns": q["stage_delays_ns"],
        "gate_max_abs_error_ns": oa.GATE_MAX_ABS_ERROR_NS,
        "control_max_delay_ns": oa.CONTROL_MAX_DELAY_NS,
        "control_expected_slack_ns": oa.EXPECTED_CONTROL_SLACK_NS,
        "control_slack_ns": control_parsed["slack_ns"],
        "control_slack_status": control_parsed["slack_status"],
        "control_detected": control_parsed["slack_status"] == "VIOLATED",
        "report_sha256": sha256(HERE / oa.REPORT_FILE),
        "all_gates_pass": q["all_gates_pass"],
    }
    (HERE / "opensta-reference-comparison.json").write_text(
        json.dumps(reference, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    platform_run = {
        "schema": "textlayout.opensta-platform-run.v1",
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "opensta_version": oa.OPENSTA_VERSION,
        "return_code": result.return_code,
        "runtime_seconds": result.runtime_seconds,
        "macos_run": False,
        "windows_run": False,
        "notes": "Linux x86_64 run only; macOS/Windows not run.",
    }
    (HERE / "opensta-platform-run.json").write_text(
        json.dumps(platform_run, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print("evidence written to", HERE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
