"""Independent stdlib re-read of the Pyverilog evidence bundle.

Extracts the module name, parameters, and localparams from the
retained ``notch_probe.v`` with regular expressions (never importing
Pyverilog), recomputes f0, bandwidth, and the Lorentzian notch S21
anchor, and checks every number in ``pyverilog_run.json`` plus the
source sha256 and AST node census sum. Exit 0 only if all pass.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    source = (HERE / "notch_probe.v").read_text()
    run = json.loads((HERE / "pyverilog_run.json").read_text())
    params = {
        name: int(value) for name, value in re.findall(r"parameter\s+(\w+)\s*=\s*(\d+)", source)
    }
    localparams = {
        name: int(value) for name, value in re.findall(r"localparam\s+(\w+)\s*=\s*(\d+)", source)
    }
    module = re.search(r"module\s+(\w+)", source).group(1)  # type: ignore[union-attr]
    ports = re.findall(r"(input|output)\s+(?:wire|reg)\s+(?:\[[^\]]+\]\s+)?(\w+)", source)
    f0_ghz = params["F0_MHZ"] / 1000.0
    bandwidth_mhz = params["F0_MHZ"] / params["Q_FACTOR"]

    def s21(frequency_ghz: float) -> float:
        amplitude = params["DEPTH_PERMILLE"] / 1000.0
        detuning = 2.0 * params["Q_FACTOR"] * (frequency_ghz - f0_ghz) / f0_ghz
        return 10.0 * math.log10(1.0 - amplitude / (1.0 + detuning * detuning))

    checks = {
        "module_name": module == run["module_name"] == "notch_probe",
        "parameters": params
        == run["parameters"]
        == {"F0_MHZ": 6000, "Q_FACTOR": 10000, "WIDTH": 8, "DEPTH_PERMILLE": 990},
        "localparams": localparams == run["localparams"] == {"MAX_COUNT": 255},
        "max_count": localparams["MAX_COUNT"] == 2 ** params["WIDTH"] - 1,
        "ports": [(name, direction) for direction, name in ports]
        == [(p["name"], p["direction"]) for p in run["ports"]],
        "f0_ghz": f0_ghz == run["f0_ghz"] == 6.0,
        "bandwidth_mhz": bandwidth_mhz == run["bandwidth_mhz"] == 0.6,
        "s21_at_f0": abs(s21(f0_ghz) - run["s21_at_f0_db"]) <= 1e-12,
        "s21_at_half_bandwidth": abs(
            s21(f0_ghz + bandwidth_mhz / 2000.0) - run["s21_at_half_bandwidth_db"]
        )
        <= 1e-12,
        "max_abs_s21_error": run["max_abs_s21_error_db"] == 0.0,
        "ast_node_count": run["ast_node_count"] == 108,
        "node_census_sum": sum(run["node_type_counts"].values()) == 108,
        "source_sha256": hashlib.sha256(source.encode()).hexdigest() == run["source_sha256"],
        "version": run["pyverilog_version"] == "1.3.0",
        "gates": run["all_gates_pass"] is True and all(run["gates"].values()),
    }
    for name, ok in checks.items():
        print(f"{name}: {'PASS' if ok else 'FAIL'}")
    print(f"all_checks_pass: {all(checks.values())}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
