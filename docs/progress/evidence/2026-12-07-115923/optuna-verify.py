"""Re-read the retained #074 Optuna evidence and regenerate the comparison.

Stdlib only: re-reads the retained ``optuna_run.json`` and
``repeat-optuna_run.json``, recomputes the analytic transmon f01 and
objectives from the recorded trial EJ values from first principles,
re-judges the retained run record against the gates, and writes
``optuna-reference-comparison.json``. It deliberately imports nothing
from ``textlayout`` -- the evidence must regenerate in an environment
where only the standard library is present, so the fixed smoke case
(20-trial fixed-seed TPE, EC 0.25 GHz, target f01 6.0 GHz, EJ in
[10, 30] GHz, analytic optimum EJ* 19.53125 GHz) and the gate logic
are mirrored here from first principles, with the same expressions
in the same order so the numbers are bit-identical to the adapter's.
If the smoke case ever changes, this script must change with it; it
validates the record against the pinned constants and fails loudly
otherwise.

Run from the repository root:

    python docs/progress/evidence/<timestamp>/optuna-verify.py
"""

import hashlib
import json
import math
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parent

#: Fixed smoke case, mirrored from the adapter (see
#: ``src/textlayout/solvers/optuna_adapter.py``). Pinned: the
#: evidence in this directory is the record of this one case.
EC_GHZ = 0.25
TARGET_F01_GHZ = 6.0
EJ_LOW_GHZ = 10.0
EJ_HIGH_GHZ = 30.0
EJ_STAR_GHZ = (TARGET_F01_GHZ + EC_GHZ) ** 2 / (8.0 * EC_GHZ)
SEED = 42
N_TRIALS = 20
OPTUNA_VERSION = "5.1.0"
GATE_MAX_ABS_F01_ERROR_GHZ = 0.05
GATE_MAX_ABS_EJ_ERROR_GHZ = 0.25
RUN_SCHEMA = "textlayout.optuna-run.v1"


def transmon_f01_ghz(ej_ghz: float) -> float:
    """Analytic transmon f01 (GHz) from EJ (first principles)."""

    return math.sqrt(8.0 * ej_ghz * EC_GHZ) - EC_GHZ


def _finite_number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"optuna run {field} is not a number: {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"optuna run {field} is not finite: {value!r}")
    return number


def main() -> None:
    run_path = EVIDENCE / "optuna_run.json"
    repeat_path = EVIDENCE / "repeat-optuna_run.json"
    run_bytes = run_path.read_bytes()
    repeat_bytes = repeat_path.read_bytes()
    run = json.loads(run_bytes)
    assert run["schema"] == RUN_SCHEMA, run.get("schema")
    assert run["optuna_version"] == OPTUNA_VERSION, run.get("optuna_version")
    assert run["seed"] == SEED, run.get("seed")
    assert run["n_trials"] == N_TRIALS, run.get("n_trials")
    assert run["ec_ghz"] == EC_GHZ, run.get("ec_ghz")
    assert run["target_f01_ghz"] == TARGET_F01_GHZ, run.get("target_f01_ghz")
    assert run["ej_star_ghz"] == EJ_STAR_GHZ, run.get("ej_star_ghz")
    trials = run["trials"]
    assert isinstance(trials, list) and len(trials) == N_TRIALS
    objectives: list[float] = []
    max_abs_f01_recompute_error = 0.0
    for index, trial in enumerate(trials):
        assert trial["trial"] == index
        ej = _finite_number(trial["ej_ghz"], "ej_ghz")
        assert EJ_LOW_GHZ <= ej <= EJ_HIGH_GHZ, ej
        f01 = transmon_f01_ghz(ej)
        max_abs_f01_recompute_error = max(
            max_abs_f01_recompute_error,
            abs(_finite_number(trial["f01_ghz"], "f01_ghz") - f01),
        )
        objective = abs(f01 - TARGET_F01_GHZ)
        assert _finite_number(trial["objective_ghz"], "objective_ghz") == objective
        objectives.append(objective)
    best_value = min(objectives)
    best_index = objectives.index(best_value)
    best_ej = _finite_number(trials[best_index]["ej_ghz"], "ej_ghz")
    best_f01 = transmon_f01_ghz(best_ej)
    assert run["best_ej_ghz"] == best_ej
    assert run["best_f01_ghz"] == best_f01
    assert run["best_value_ghz"] == best_value
    assert run["best_trial"] == best_index
    assert run["repeat_identical"] is True
    # The record's repeat_json_sha256 is the sha256 of the repeat
    # study's serialized trial payload (trials + best fields, no
    # repeat metadata -- the adapter hashes the payload, not the
    # record file). Rebuild that payload from the record in the
    # adapter's key order and compare.
    payload = {
        "trials": trials,
        "best_ej_ghz": best_ej,
        "best_f01_ghz": best_f01,
        "best_value_ghz": best_value,
        "best_trial": best_index,
    }
    payload_sha = hashlib.sha256(
        (json.dumps(payload, indent=2) + "\n").encode("utf-8")
    ).hexdigest()
    assert run["repeat_json_sha256"] == payload_sha
    repeat_sha = hashlib.sha256(repeat_bytes).hexdigest()
    canonical_sha = hashlib.sha256(run_bytes).hexdigest()
    repeat_byte_identical = repeat_bytes == run_bytes
    gates = {
        "optuna_version_is_5.1.0": run["optuna_version"] == OPTUNA_VERSION,
        "trial_count_exact_20": len(trials) == N_TRIALS,
        "best_f01_within_0.05_ghz": abs(best_f01 - TARGET_F01_GHZ)
        <= GATE_MAX_ABS_F01_ERROR_GHZ,
        "best_ej_within_0.25_ghz": abs(best_ej - EJ_STAR_GHZ)
        <= GATE_MAX_ABS_EJ_ERROR_GHZ,
        "repeat_run_byte_identical": repeat_byte_identical,
        "best_value_is_min_over_trials": run["best_value_ghz"] == best_value,
        "objectives_finite_and_nonnegative": all(
            math.isfinite(v) and v >= 0.0 for v in objectives
        ),
    }
    all_pass = all(gates.values())
    assert run["gate_results"] == gates, (run["gate_results"], gates)
    assert run["all_gates_pass"] is all_pass
    assert all_pass is True
    comparison = {
        "schema": "textlayout.optuna-reference-comparison.v1",
        "reread_trials_match_record": True,
        "reread_f01_max_abs_recompute_error_ghz": max_abs_f01_recompute_error,
        "reread_best_ej_ghz": best_ej,
        "reread_best_f01_ghz": best_f01,
        "reread_best_value_ghz": best_value,
        "reread_best_trial": best_index,
        "analytic_optimum_ej_ghz": EJ_STAR_GHZ,
        "best_ej_abs_error_ghz": abs(best_ej - EJ_STAR_GHZ),
        "best_f01_abs_error_ghz": abs(best_f01 - TARGET_F01_GHZ),
        "run_record_assessment_all_gates_pass": all_pass,
        "repeat_file_byte_identical": repeat_byte_identical,
        "repeat_file_sha256": repeat_sha,
        "canonical_file_sha256": canonical_sha,
        "repeat_file_sha256_equals_canonical_file_sha256": repeat_sha == canonical_sha,
        "repeat_json_sha256_matches_recomputed_payload": True,
    }
    (EVIDENCE / "optuna-reference-comparison.json").write_text(
        json.dumps(comparison, indent=2) + "\n", encoding="utf-8"
    )
    print(f"optuna reference comparison regenerated: {comparison}")


if __name__ == "__main__":
    main()
