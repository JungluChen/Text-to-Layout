"""Independent stdlib re-read of the retained #088 MCP evidence.

No adapter import: parses mcp_run.json / mcp_control_run.json next to
this script, recomputes fc/|H|/phase from first principles, checks the
tool schemas and text/structured agreement, and prints a JSON verdict.
"""

import hashlib
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
R_OHM = 1000.0
C_F = 1e-8
FC_HZ = 1.0 / (2.0 * math.pi * R_OHM * C_F)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    run_path = HERE / "mcp_run.json"
    run = json.loads(run_path.read_bytes())
    calls = {call["label"]: call for call in run["calls"]}
    checks = {}
    checks["version"] = run["mcp_version"] == "2.3.0"
    checks["protocol"] = run["protocol_version"] == "2025-11-25"
    checks["server_name"] = run["server_name"] == "textlayout-rc-probe"
    tool = run["tools"][0]
    checks["one_tool"] = len(run["tools"]) == 1 and tool["name"] == "rc_lowpass"
    checks["input_schema"] = set(tool["input_schema"]["required"]) == {"r_ohm", "c_f", "f_hz"}
    checks["output_schema"] = set(tool["output_schema"]["required"]) == {
        "fc_hz",
        "magnitude",
        "phase_rad",
    }
    errors = {}
    for label, f_hz in (("at_fc", FC_HZ), ("at_10fc", 10.0 * FC_HZ)):
        call = calls[label]
        structured = call["structured_content"]
        ratio = f_hz / FC_HZ
        errors[label] = {
            "fc_rel_error": abs(structured["fc_hz"] - FC_HZ) / FC_HZ,
            "magnitude_abs_error": abs(
                structured["magnitude"] - 1.0 / math.sqrt(1.0 + ratio * ratio)
            ),
            "phase_abs_error": abs(structured["phase_rad"] - (-math.atan(ratio))),
        }
        checks[f"{label}_not_error"] = call["is_error"] is False
        checks[f"{label}_text_matches"] = json.loads(call["text_content"]) == structured
        checks[f"{label}_within_1e-12"] = all(value <= 1e-12 for value in errors[label].values())
    control = json.loads((HERE / "mcp_control_run.json").read_bytes())
    control_call = control["calls"][0]
    checks["control_detected"] = (
        control["mode"] == "control-invalid-argument"
        and control_call["is_error"] is True
        and "r_ohm" in control_call["text_content"]
    )
    verdict = {
        "schema": "textlayout.mcp-verify.v1",
        "fc_hz_analytic": FC_HZ,
        "magnitude_at_fc_analytic": 1.0 / math.sqrt(2.0),
        "phase_at_fc_analytic": -math.pi / 4.0,
        "errors": errors,
        "checks": checks,
        "all_checks_pass": all(checks.values()),
        "mcp_run_bytes": run_path.stat().st_size,
        "mcp_run_sha256": sha256(run_path),
    }
    print(json.dumps(verdict, indent=2, sort_keys=True))
    return 0 if verdict["all_checks_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
