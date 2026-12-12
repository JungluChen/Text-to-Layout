"""Retained Surelog #084 evidence probe.

Runs the typed adapter against the pinned isolated install
($HOME/.cache/textlayout-surelog, Surelog 1.96 conda-forge build
py312he23b093_0, Apache-2.0 external process only) and writes the
evidence pack next to this script, including a syntax-error control
that must exit non-zero with syntax diagnostics and no UHDM output.
Source count: top instantiates leaf twice (u_add1, u_add2), so
1 top + 2 leaf = 3 instances, 2 leaf instances, maximum depth 2.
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
from textlayout.solvers import surelog_adapter as sa  # noqa: E402

HERE = Path(__file__).resolve().parent


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    adapter = sa.SurelogAdapter()
    if not adapter.available():
        print("Surelog 1.96 not installed; SKIPPED_SOLVER_ABSENT")
        return 2
    work = HERE / "_work"
    shutil.rmtree(work, ignore_errors=True)
    prepared = adapter.prepare(
        spec=LayoutSpec(component="SurelogProbe", parameters={}),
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

    # Control: a missing comma is a syntax error; no UHDM may be written.
    control_dir = HERE / "_control"
    shutil.rmtree(control_dir, ignore_errors=True)
    control_dir.mkdir()
    (control_dir / "control.sv").write_text(sa.CONTROL_SOURCE_TEXT, encoding="utf-8")
    exe = adapter.discover()
    assert exe is not None
    control = subprocess.run(
        [exe, "-parse", "-elabuhdm", "-top", "top", "control.sv"],
        cwd=control_dir,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    (control_dir / "control.stdout.txt").write_text(control.stdout, encoding="utf-8")
    (control_dir / "control.stderr.txt").write_text(control.stderr, encoding="utf-8")
    control_parsed = sa.parse_elaboration_log(control.stdout)
    print("control", control.returncode, control_parsed)
    control_ok = (
        control.returncode != 0
        and control_parsed["diagnostics"].get("SYNTAX", 0) > 0
        and not (control_dir / "slpp_all" / "surelog.uhdm").exists()
    )
    if not control_ok:
        print("CONTROL GATE FAILED")
        return 1

    for name in (
        sa.SOURCE_FILE,
        sa.UHDM_FILE,
        sa.LOG_FILE,
        sa.RUN_RECORD_FILE,
        sa.INPUT_FILE,
        sa.STDOUT_FILE,
        sa.STDERR_FILE,
    ):
        shutil.copyfile(work / name, HERE / name)
    for name in ("control.sv", "control.stdout.txt", "control.stderr.txt"):
        shutil.copyfile(control_dir / name, HERE / name)
    shutil.rmtree(work)
    shutil.rmtree(control_dir)

    q = result.extracted_quantities
    reference = {
        "schema": "textlayout.surelog-reference-comparison.v1",
        "surelog_version": sa.SURELOG_VERSION,
        "source_count": "top instantiates leaf twice (u_add1, u_add2): "
        "1 top + 2 leaf = 3 instances, 2 leaf, depth 2",
        "expected": sa.expected_from_source(),
        "compiled_modules": q["compiled_modules"],
        "top_modules": q["top_modules"],
        "instances": q["instances"],
        "leaf_instances": q["leaf_instances"],
        "max_depth": q["max_depth"],
        "errors": q["errors"],
        "uhdm_bytes": q["uhdm_bytes"],
        "uhdm_sha256": q["uhdm_sha256"],
        "uhdm_sha256_recomputed": sha256(HERE / sa.UHDM_FILE),
        "control_return_code": control.returncode,
        "control_syntax_diagnostics": control_parsed["diagnostics"].get("SYNTAX"),
        "control_uhdm_written": False,
        "control_detected": True,
        "all_gates_pass": q["all_gates_pass"],
    }
    (HERE / "surelog-reference-comparison.json").write_text(
        json.dumps(reference, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    platform_run = {
        "schema": "textlayout.surelog-platform-run.v1",
        "platform": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": platform.python_version(),
        },
        "surelog_version": sa.SURELOG_VERSION,
        "return_code": result.return_code,
        "runtime_seconds": result.runtime_seconds,
        "macos_run": False,
        "windows_run": False,
        "notes": "Linux x86_64 run only; macOS/Windows not run.",
    }
    (HERE / "surelog-platform-run.json").write_text(
        json.dumps(platform_run, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print("evidence written to", HERE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
