"""Re-read the retained #098 h5py evidence and regenerate the comparison.

Stdlib plus h5py only: re-opens the retained ``h5py_probe.h5`` with
a fresh handle, recomputes the analytic Lorentzian notch from
first principles, re-judges the retained ``h5py_run.json`` with
the adapter's own assessment, and writes
``h5py-reference-comparison.json``. Run from the repository root
with the pinned h5py 3.16.0 importable:

    python docs/progress/evidence/2026-12-05-103917/h5py-verify.py
"""

import hashlib
import json
import sys
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parent
sys.path.insert(0, str(EVIDENCE.parents[4] / "src"))

import h5py  # noqa: E402

from textlayout.solvers.h5py_adapter import analytic_s21_db, assess_h5py_run  # noqa: E402


def main() -> None:
    probe_path = EVIDENCE / "h5py_probe.h5"
    run_path = EVIDENCE / "h5py_run.json"
    with h5py.File(str(probe_path), "r") as handle:
        freqs = [float(v) for v in handle["resonator"]["frequencies_ghz"][()]]
        s21 = [float(v) for v in handle["resonator"]["s21_db"][()]]
        root_schema = str(handle.attrs["schema"])
        group_f0 = float(handle["resonator"].attrs["f0_ghz"])
    expected = list(analytic_s21_db())
    max_abs_db_diff = max(abs(a - b) for a, b in zip(s21, expected))
    run_record = json.loads(run_path.read_bytes())
    assessment = assess_h5py_run(run_record)
    comparison = {
        "schema": "textlayout.h5py-reference-comparison.v1",
        "reread_frequencies_match_predeclared": freqs
        == [5.9 + 0.01 * i for i in range(21)],
        "reread_s21_max_abs_db_diff_vs_analytic": max_abs_db_diff,
        "reread_min_s21_db": min(s21),
        "reread_min_index": s21.index(min(s21)),
        "reread_root_schema": root_schema,
        "reread_group_f0_ghz": group_f0,
        "run_record_assessment_all_gates_pass": assessment.all_gates_pass,
        "run_record_max_rel_s21_error": assessment.max_rel_s21_error,
        "file_sha256_matches_run_record": hashlib.sha256(
            probe_path.read_bytes()
        ).hexdigest()
        == run_record["file_sha256"],
    }
    (EVIDENCE / "h5py-reference-comparison.json").write_bytes(
        (json.dumps(comparison, indent=2) + "\n").encode("utf-8")
    )
    print(json.dumps(comparison, indent=2))


if __name__ == "__main__":
    main()
