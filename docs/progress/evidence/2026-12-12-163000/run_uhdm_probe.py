"""Retained UHDM #085 evidence probe.

Runs the typed adapter against the pinned isolated install
($HOME/.cache/textlayout-uhdm, UHDM 1.96 conda-forge build
hacd6ef6_0, Apache-2.0 external processes only) and writes the
evidence pack next to this script, including a truncated-file
control whose restore must fail.  Hand count: design work@top,
top with leaf children u_add1/u_add2, ports a/b in + y out each:
3 hierarchy instances, 6 ports (4 input, 2 output).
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
from textlayout.solvers import uhdm_adapter as ua  # noqa: E402

HERE = Path(__file__).resolve().parent


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    adapter = ua.UhdmAdapter()
    if not adapter.available():
        print("UHDM 1.96 not installed; SKIPPED_SOLVER_ABSENT")
        return 2
    work = HERE / "_work"
    shutil.rmtree(work, ignore_errors=True)
    prepared = adapter.prepare(
        spec=LayoutSpec(component="UhdmProbe", parameters={}),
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

    # Control: a truncated UHDM file must fail to restore.
    control_dir = HERE / "_control"
    shutil.rmtree(control_dir, ignore_errors=True)
    control_dir.mkdir()
    (control_dir / "control.uhdm").write_bytes((work / ua.UHDM_FILE).read_bytes()[:200])
    control = subprocess.run(
        [str(work / ua.PROBE_BINARY), "read", "control.uhdm"],
        cwd=control_dir,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    (control_dir / "control.stdout.txt").write_text(control.stdout, encoding="utf-8")
    (control_dir / "control.stderr.txt").write_text(control.stderr, encoding="utf-8")
    print("control", control.returncode, control.stdout[:200])
    if not (control.returncode == 3 and "RESTORE_FAILED" in control.stdout):
        print("CONTROL GATE FAILED")
        return 1

    for name in (
        ua.SOURCE_FILE,
        ua.UHDM_FILE,
        ua.RUN_RECORD_FILE,
        ua.INPUT_FILE,
        ua.BUILD_STDOUT_FILE,
        ua.READ_STDOUT_FILE,
        ua.HIER_STDOUT_FILE,
        ua.STDERR_FILE,
        "uhdm-build.stderr.txt",
        "uhdm-read.stderr.txt",
        "uhdm-hier.stderr.txt",
        "uhdm-compile.stdout.txt",
        "uhdm-compile.stderr.txt",
    ):
        shutil.copyfile(work / name, HERE / name)
    for name in ("control.uhdm", "control.stdout.txt", "control.stderr.txt"):
        shutil.copyfile(control_dir / name, HERE / name)
    shutil.rmtree(work)
    shutil.rmtree(control_dir)

    q = result.extracted_quantities
    reference = {
        "schema": "textlayout.uhdm-reference-comparison.v1",
        "uhdm_version": ua.UHDM_VERSION,
        "hand_count": "design work@top, top with leaf children u_add1/u_add2, "
        "ports a/b in + y out each: 3 hierarchy instances, 6 ports "
        "(4 input, 2 output)",
        "designs": q["designs"],
        "children": q["children"],
        "ports": q["ports"],
        "input_ports": q["input_ports"],
        "output_ports": q["output_ports"],
        "hierarchy": q["hierarchy"],
        "instances": q["instances"],
        "uhdm_bytes": q["uhdm_bytes"],
        "uhdm_sha256": q["uhdm_sha256"],
        "uhdm_sha256_recomputed": sha256(HERE / ua.UHDM_FILE),
        "control": "first 200 bytes of probe.uhdm",
        "control_return_code": control.returncode,
        "control_restore_failed": True,
        "control_detected": True,
        "all_gates_pass": q["all_gates_pass"],
    }
    (HERE / "uhdm-reference-comparison.json").write_text(
        json.dumps(reference, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    platform_run = {
        "schema": "textlayout.uhdm-platform-run.v1",
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "uhdm_version": ua.UHDM_VERSION,
        "return_code": result.return_code,
        "runtime_seconds": result.runtime_seconds,
        "macos_run": False,
        "windows_run": False,
        "notes": "Linux x86_64 run only; macOS/Windows not run.",
    }
    (HERE / "uhdm-platform-run.json").write_text(
        json.dumps(platform_run, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print("evidence written to", HERE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
