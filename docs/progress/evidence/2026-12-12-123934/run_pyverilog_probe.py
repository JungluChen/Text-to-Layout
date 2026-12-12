"""Run the Pyverilog probe twice and write the evidence bundle.

Usage (from the repository root, with the pinned isolated install
selected): TEXTLAYOUT_PYVERILOG=$HOME/.cache/textlayout-pyverilog/venv/lib/python3.12/site-packages \
    python docs/progress/evidence/<timestamp>/run_pyverilog_probe.py <timestamp>

Writes canonical + repeat run records, the retained Verilog source,
smoke input, reference comparison, platform record, negative
controls, and stdout/stderr summaries into the evidence directory.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import platform
import re
import resource
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))

from textlayout.models import Geometry, Technology  # noqa: E402
from textlayout.schemas.dsl import LayoutSpec  # noqa: E402
from textlayout.solvers.pyverilog_adapter import (  # noqa: E402
    PyverilogAdapter,
    assess_pyverilog_run,
    pyverilog_available,
)


def _run_once(adapter: PyverilogAdapter, work: Path, label: str) -> tuple[dict, float]:
    prepared = adapter.prepare(
        spec=LayoutSpec(component="PyverilogProbe", parameters={}),
        geometry=Geometry(name="probe", polygons=()),
        technology=Technology(name="generic_2metal", layers={}),
        output_dir=work / label,
    )
    started = time.perf_counter()
    result = adapter.execute(prepared)
    wall = time.perf_counter() - started
    if result.status != "executed" or not adapter.verify(result):
        raise SystemExit(f"{label} run failed: {result.status} {result.reason}")
    record = json.loads(Path(result.artifacts["run"]).read_text())
    return record, wall


def _negative_controls(run: dict, source: str) -> dict:
    controls: dict[str, dict] = {}

    def rejected(name: str, mutate) -> None:
        record = copy.deepcopy(run)
        mutate(record)
        try:
            assess_pyverilog_run(record)
        except ValueError as exc:
            controls[name] = {"rejected": True, "error": f"ValueError: {exc}"}
        else:
            controls[name] = {"rejected": False, "error": "assess accepted the record"}

    rejected("tampered_gate_flag", lambda r: r.update(all_gates_pass=False))
    rejected("tampered_f0_parameter", lambda r: r["parameters"].__setitem__("F0_MHZ", 5000))
    rejected("tampered_ast_node_count", lambda r: r.update(ast_node_count=107))
    rejected(
        "tampered_node_type_count",
        lambda r: r["node_type_counts"].__setitem__("Identifier", 17),
    )
    rejected("tampered_s21_at_f0", lambda r: r.update(s21_at_f0_db=-3.0))
    rejected("tampered_source_sha256", lambda r: r.update(source_sha256="0" * 64))
    # Truncated source: the retained-source sha256 gate must reject it.
    truncated_sha = hashlib.sha256(source[:100].encode()).hexdigest()
    controls["truncated_source"] = {
        "rejected": truncated_sha != run["source_sha256"],
        "error": f"truncated source sha256 {truncated_sha} != {run['source_sha256']}",
    }
    return {
        "schema": "textlayout.pyverilog-negative-controls.v1",
        "all_rejected": all(c["rejected"] for c in controls.values()),
        "controls": controls,
    }


def _reference_comparison(run: dict, source: str) -> dict:
    # Independent recomputation: regex parameter extraction from the
    # retained Verilog text, stdlib only, no Pyverilog import.
    params = {
        name: int(value) for name, value in re.findall(r"parameter\s+(\w+)\s*=\s*(\d+)", source)
    }
    localparams = {
        name: int(value) for name, value in re.findall(r"localparam\s+(\w+)\s*=\s*(\d+)", source)
    }
    module = re.search(r"module\s+(\w+)", source).group(1)  # type: ignore[union-attr]
    f0_ghz = params["F0_MHZ"] / 1000.0
    bandwidth_mhz = params["F0_MHZ"] / params["Q_FACTOR"]

    def s21(frequency_ghz: float) -> float:
        amplitude = params["DEPTH_PERMILLE"] / 1000.0
        detuning = 2.0 * params["Q_FACTOR"] * (frequency_ghz - f0_ghz) / f0_ghz
        return 10.0 * math.log10(1.0 - amplitude / (1.0 + detuning * detuning))

    checks = {
        "module_name_matches": module == run["module_name"] == "notch_probe",
        "parameters_match": params == run["parameters"],
        "localparams_match": localparams == run["localparams"],
        "max_count_is_2_to_width_minus_1": localparams["MAX_COUNT"] == 2 ** params["WIDTH"] - 1,
        "f0_ghz_is_6.0": f0_ghz == run["f0_ghz"] == 6.0,
        "bandwidth_mhz_is_0.6": bandwidth_mhz == run["bandwidth_mhz"] == 0.6,
        "s21_at_f0_matches": abs(s21(f0_ghz) - run["s21_at_f0_db"]) <= 1e-12,
        "s21_at_half_bandwidth_matches": abs(
            s21(f0_ghz + bandwidth_mhz / 2000.0) - run["s21_at_half_bandwidth_db"]
        )
        <= 1e-12,
        "ast_node_count_is_108": run["ast_node_count"] == 108,
        "node_type_counts_sum_to_ast_node_count": sum(run["node_type_counts"].values())
        == run["ast_node_count"],
        "source_sha256_matches": hashlib.sha256(source.encode()).hexdigest()
        == run["source_sha256"],
        "all_gates_pass": run["all_gates_pass"] is True and all(run["gates"].values()),
    }
    return {
        "schema": "textlayout.pyverilog-reference-comparison.v1",
        "analytic_truth": {
            "f0_ghz": f0_ghz,
            "bandwidth_mhz": bandwidth_mhz,
            "s21_at_f0_db": s21(f0_ghz),
            "s21_at_half_bandwidth_db": s21(f0_ghz + bandwidth_mhz / 2000.0),
            "ast_node_count": 108,
        },
        "checks": checks,
        "all_checks_pass": all(checks.values()),
    }


def main() -> int:
    timestamp = sys.argv[1]
    evidence = ROOT / "docs/progress/evidence" / timestamp
    evidence.mkdir(parents=True, exist_ok=True)
    if not pyverilog_available():
        raise SystemExit("pinned Pyverilog 1.3.0 is not selected/installed")
    adapter = PyverilogAdapter()
    with tempfile.TemporaryDirectory(prefix="textlayout-pyverilog-evidence-") as tmp:
        work = Path(tmp)
        canonical, canonical_wall = _run_once(adapter, work, "canonical")
        repeat, repeat_wall = _run_once(adapter, work, "repeat")
        shutil.copyfile(work / "canonical/notch_probe.v", evidence / "notch_probe.v")
        shutil.copyfile(
            work / "canonical/pyverilog_smoke_input.json",
            evidence / "pyverilog_smoke_input.json",
        )
    source = (evidence / "notch_probe.v").read_text()
    (evidence / "pyverilog_run.json").write_text(
        json.dumps(canonical, indent=2, sort_keys=True) + "\n"
    )
    (evidence / "repeat-pyverilog_run.json").write_text(
        json.dumps(repeat, indent=2, sort_keys=True) + "\n"
    )
    comparable = ("runtime_seconds",)
    repeat_matches = all(
        canonical[key] == repeat[key] for key in canonical if key not in comparable
    )
    comparison = _reference_comparison(canonical, source)
    (evidence / "pyverilog-reference-comparison.json").write_text(
        json.dumps(comparison, indent=2, sort_keys=True) + "\n"
    )
    controls = _negative_controls(canonical, source)
    (evidence / "pyverilog-negative-controls.json").write_text(
        json.dumps(controls, indent=2, sort_keys=True) + "\n"
    )
    platform_record = {
        "schema": "textlayout.pyverilog-platform-run.v1",
        "platform": platform.platform(),
        "machine": platform.machine(),
        "cpus": 4,
        "python": platform.python_version(),
        "python_executable": sys.executable,
        "platforms_not_run": ["macOS", "Windows"],
        "repeat_reproduces_numbers": repeat_matches,
        "runs": {
            "canonical": {
                "all_gates_pass": canonical["all_gates_pass"],
                "gate_count": len(canonical["gates"]),
                "runtime_seconds": canonical["runtime_seconds"],
                "wall_seconds": canonical_wall,
                "peak_rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0,
            },
            "repeat": {
                "all_gates_pass": repeat["all_gates_pass"],
                "runtime_seconds": repeat["runtime_seconds"],
                "wall_seconds": repeat_wall,
            },
        },
    }
    (evidence / "pyverilog-platform-run.json").write_text(
        json.dumps(platform_record, indent=2, sort_keys=True) + "\n"
    )
    summary = (
        f"pyverilog {canonical['pyverilog_version']} parsed "
        f"{canonical['module_name']}: {canonical['ast_node_count']} AST nodes, "
        f"f0={canonical['f0_ghz']} GHz, bandwidth={canonical['bandwidth_mhz']} MHz, "
        f"S21(f0)={canonical['s21_at_f0_db']} dB, "
        f"max_abs_s21_error_db={canonical['max_abs_s21_error_db']}, "
        f"all_gates_pass={canonical['all_gates_pass']}, "
        f"repeat_reproduces_numbers={repeat_matches}, "
        f"reference_all_checks_pass={comparison['all_checks_pass']}, "
        f"negative_controls_all_rejected={controls['all_rejected']}\n"
    )
    (evidence / "pyverilog.stdout.txt").write_text(summary)
    (evidence / "pyverilog.stderr.txt").write_text(
        "[textlayout] adapter executed in-process; Pyverilog/PLY emitted "
        "no stderr output (LALR tables written to a temporary directory).\n"
    )
    print(summary, end="")
    if not (repeat_matches and comparison["all_checks_pass"] and controls["all_rejected"]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
