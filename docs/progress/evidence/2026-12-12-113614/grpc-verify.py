"""Independent stdlib re-read of the retained gRPC evidence.

Re-parses the retained payload binary with struct (no grpcio, no
textlayout imports), recomputes the analytic Lorentzian notch and
the echo sum/sha256 from first principles, and checks them against
the retained run record. Exit code 0 only when every check passes.
"""

import hashlib
import json
import math
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FREQS = [5.9 + 0.01 * i for i in range(21)]


def analytic(f):
    a = 1.0 - 10.0 ** (-20.0 / 10.0)
    d = 2.0 * 10000.0 * (f - 6.0) / 6.0
    return 10.0 * math.log10(1.0 - a / (1.0 + d * d))


def main():
    run = json.loads((HERE / "grpc_run.json").read_text())
    payload = (HERE / "grpc_probe_payload.bin").read_bytes()
    freqs = list(struct.unpack_from("<21d", payload, 0))
    s21 = list(struct.unpack_from("<21d", payload, 8 * 21))
    echo = list(struct.unpack_from("<100q", payload, 8 * 42))
    expected_s21 = [analytic(f) for f in FREQS]
    checks = {
        "payload_bytes_is_1136": len(payload) == 1136,
        "payload_sha256_matches_run_record": hashlib.sha256(payload).hexdigest()
        == run["payload_sha256"],
        "frequencies_exact": freqs == FREQS,
        "s21_matches_analytic_exactly": s21 == expected_s21,
        "s21_max_abs_error_is_0": max(abs(a - b) for a, b in zip(s21, expected_s21)) == 0.0,
        "s21_min_within_1e-12_of_depth": abs(min(s21) - (-20.0)) <= 1e-12,
        "s21_min_index_is_10": s21.index(min(s21)) == 10,
        "echo_values_exact": echo == [i * i for i in range(100)],
        "echo_sum_is_328350": sum(echo) == 328350,
        "echo_sha256_matches": hashlib.sha256(
            b"".join(struct.pack("<q", v) for v in echo)
        ).hexdigest()
        == run["echo_sha256"],
        "run_record_all_gates_pass": run["all_gates_pass"] is True,
        "run_record_gate_count_is_12": len(run["gates"]) == 12 and all(run["gates"].values()),
        "unknown_method_unimplemented": "UNIMPLEMENTED" in run["unknown_method_status"],
        "metadata_ok": run["metadata_ok"] is True,
    }
    out = {
        "schema": "textlayout.grpc-reference-comparison.v1",
        "payload_file": "grpc_probe_payload.bin",
        "payload_bytes": len(payload),
        "payload_sha256": hashlib.sha256(payload).hexdigest(),
        "analytic_truth": {
            "f0_ghz": 6.0,
            "q_factor": 10000.0,
            "depth_db": -20.0,
            "echo_sum": 328350,
            "echo_count": 100,
        },
        "independent_reread": {
            "s21_min_db": min(s21),
            "s21_min_index": s21.index(min(s21)),
            "max_abs_s21_error_db": max(abs(a - b) for a, b in zip(s21, expected_s21)),
            "echo_sum": sum(echo),
        },
        "checks": checks,
        "all_checks_pass": all(checks.values()),
    }
    print(json.dumps(out, indent=2, sort_keys=True))
    return 0 if out["all_checks_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
