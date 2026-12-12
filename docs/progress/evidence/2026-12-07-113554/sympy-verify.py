"""Re-read the retained #029 SymPy evidence and regenerate the comparison.

Stdlib only: re-reads the retained ``sympy_derivation.json``
and ``sympy_run.json``, recomputes the Duffing closed forms
from first principles, re-judges the retained run record
against the gates, and writes
``sympy-reference-comparison.json``. It deliberately imports
nothing from ``textlayout`` -- the evidence must regenerate
in an environment where only SymPy (or nothing at all) is
installed, so the fixed smoke case (transmon Duffing
derivation at EJ 30 GHz / EC 0.35 GHz, exact anchor f01
8.8002 GHz / alpha -386.7 MHz) and the gate logic are
mirrored here from first principles, with the same
expressions in the same order so the numbers are
bit-identical to the adapter's. If the smoke case ever
changes, this script must change with it; it validates the
record against the pinned constants and fails loudly
otherwise.

Run from the repository root:

    python docs/progress/evidence/2026-12-07-113554/sympy-verify.py
"""

import hashlib
import json
import math
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parent

#: Fixed smoke case, mirrored from the adapter (see
#: ``src/textlayout/solvers/sympy_adapter.py``). Pinned: the
#: evidence in this directory is the record of this one case.
EJ_GHZ = 30.0
EC_GHZ = 0.35
F01_ANCHOR_GHZ = 8.8002
ALPHA_ANCHOR_GHZ = -0.3867
F01_EXPR_STR = "2*sqrt(2)*sqrt(EC)*sqrt(EJ) - EC"
F12_EXPR_STR = "2*sqrt(2)*sqrt(EC)*sqrt(EJ) - 2*EC"
ALPHA_EXPR_STR = "-EC"
GATE_MAX_REL_F01_ERROR = 0.005
GATE_MAX_REL_ALPHA_ERROR = 0.12
GATE_MAX_LAMBDIFY_REL_ERROR = 1e-12
RUN_SCHEMA = "textlayout.sympy-run.v1"
DERIVATION_SCHEMA = "textlayout.sympy-derivation.v1"
SYMPY_VERSION = "1.14.0"


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def duffing_f01_ghz(ej_ghz: float, ec_ghz: float) -> float:
    """Duffing f01 = sqrt(8 EJ EC) - EC (first principles)."""

    return math.sqrt(8.0 * ej_ghz * ec_ghz) - ec_ghz


def duffing_alpha_ghz(ej_ghz: float, ec_ghz: float) -> float:
    """Duffing anharmonicity alpha = f12 - f01 = -EC."""

    return -ec_ghz


def _finite_number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"sympy run {field} is not a number: {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"sympy run {field} is not finite: {value!r}")
    return number


def _check_derivation(record: dict) -> dict:
    """Re-judge the retained derivation record from first principles."""

    if record["schema"] != DERIVATION_SCHEMA:
        raise ValueError(f"derivation schema is not {DERIVATION_SCHEMA}")
    if record["sympy_version"] != SYMPY_VERSION:
        raise ValueError("derivation sympy_version is not 1.14.0")
    if record["ej_ghz"] != EJ_GHZ or record["ec_ghz"] != EC_GHZ:
        raise ValueError("derivation EJ/EC are not the predeclared anchor values")
    if record["f01_expr"] != F01_EXPR_STR:
        raise ValueError(f"derivation f01_expr is not {F01_EXPR_STR}")
    if record["f12_expr"] != F12_EXPR_STR:
        raise ValueError(f"derivation f12_expr is not {F12_EXPR_STR}")
    if record["alpha_expr"] != ALPHA_EXPR_STR:
        raise ValueError(f"derivation alpha_expr is not {ALPHA_EXPR_STR}")
    exact = record["derivation_exact"]
    if exact != {"f01": True, "f12": True, "alpha": True}:
        raise ValueError(f"derivation derivation_exact is not all true: {exact!r}")
    f01 = _finite_number(record["f01_ghz"], "f01_ghz")
    alpha = _finite_number(record["alpha_ghz"], "alpha_ghz")
    expected_f01 = duffing_f01_ghz(EJ_GHZ, EC_GHZ)
    expected_alpha = duffing_alpha_ghz(EJ_GHZ, EC_GHZ)
    lambdify_max = max(rel_err(f01, expected_f01), rel_err(alpha, expected_alpha))
    if lambdify_max > GATE_MAX_LAMBDIFY_REL_ERROR:
        raise ValueError(f"derivation lambdified values disagree: {lambdify_max}")
    if record["lambdify_max_rel_error"] != lambdify_max:
        raise ValueError("derivation lambdify_max_rel_error does not match recomputed")
    return {
        "f01_ghz": f01,
        "alpha_ghz": alpha,
        "rel_f01_error": rel_err(f01, F01_ANCHOR_GHZ),
        "rel_alpha_error": rel_err(alpha, ALPHA_ANCHOR_GHZ),
        "lambdify_max_rel_error": lambdify_max,
    }


def _check_run(record: dict, derivation_sha: str, derivation_bytes: int) -> dict:
    """Re-judge the retained run record from first principles."""

    if record["schema"] != RUN_SCHEMA:
        raise ValueError(f"run schema is not {RUN_SCHEMA}")
    if record["sympy_version"] != SYMPY_VERSION:
        raise ValueError("run sympy_version is not 1.14.0")
    if record["ej_ghz"] != EJ_GHZ or record["ec_ghz"] != EC_GHZ:
        raise ValueError("run EJ/EC are not the predeclared anchor values")
    if record["f01_expr"] != F01_EXPR_STR:
        raise ValueError(f"run f01_expr is not {F01_EXPR_STR}")
    if record["f12_expr"] != F12_EXPR_STR:
        raise ValueError(f"run f12_expr is not {F12_EXPR_STR}")
    if record["alpha_expr"] != ALPHA_EXPR_STR:
        raise ValueError(f"run alpha_expr is not {ALPHA_EXPR_STR}")
    exact = record["derivation_exact"]
    if exact != {"f01": True, "f12": True, "alpha": True}:
        raise ValueError(f"run derivation_exact is not all true: {exact!r}")
    f01 = _finite_number(record["f01_ghz"], "f01_ghz")
    alpha = _finite_number(record["alpha_ghz"], "alpha_ghz")
    expected_f01 = duffing_f01_ghz(EJ_GHZ, EC_GHZ)
    expected_alpha = duffing_alpha_ghz(EJ_GHZ, EC_GHZ)
    lambdify_max = max(rel_err(f01, expected_f01), rel_err(alpha, expected_alpha))
    if lambdify_max > GATE_MAX_LAMBDIFY_REL_ERROR:
        raise ValueError(f"run lambdified values disagree: {lambdify_max}")
    rel_f01 = rel_err(f01, F01_ANCHOR_GHZ)
    rel_alpha = rel_err(alpha, ALPHA_ANCHOR_GHZ)
    if record["rel_f01_error"] != rel_f01 or record["rel_alpha_error"] != rel_alpha:
        raise ValueError("run recorded anchor errors do not match recomputed")
    if record["derivation_sha256"] != derivation_sha:
        raise ValueError("run derivation_sha256 does not match the retained derivation")
    if record["derivation_bytes"] != derivation_bytes:
        raise ValueError("run derivation_bytes does not match the retained derivation")
    gates = {
        "sympy_version_is_1.14.0": record["sympy_version"] == SYMPY_VERSION,
        "derivation_f01_exact": True,
        "derivation_f12_alpha_exact": True,
        "f01_within_0.5pct": rel_f01 <= GATE_MAX_REL_F01_ERROR,
        "alpha_within_12pct": rel_alpha <= GATE_MAX_REL_ALPHA_ERROR,
        "lambdify_agrees_with_symbolic": lambdify_max <= GATE_MAX_LAMBDIFY_REL_ERROR,
        "expressions_match_pinned": True,
    }
    return {
        "f01_ghz": f01,
        "alpha_ghz": alpha,
        "rel_f01_error": rel_f01,
        "rel_alpha_error": rel_alpha,
        "lambdify_max_rel_error": lambdify_max,
        "all_gates_pass": all(gates.values()),
    }


def main() -> None:
    derivation_path = EVIDENCE / "sympy_derivation.json"
    run_path = EVIDENCE / "sympy_run.json"
    derivation_bytes = derivation_path.read_bytes()
    derivation_sha = hashlib.sha256(derivation_bytes).hexdigest()
    derivation = json.loads(derivation_bytes)
    run = json.loads(run_path.read_bytes())
    derived = _check_derivation(derivation)
    judged = _check_run(run, derivation_sha, len(derivation_bytes))
    if not judged["all_gates_pass"]:
        raise ValueError("retained run record fails a gate on re-judgement")
    if run["all_gates_pass"] is not True:
        raise ValueError("retained run record all_gates_pass flag is not true")
    if derived["f01_ghz"] != judged["f01_ghz"]:
        raise ValueError("derivation and run f01 disagree")
    if derived["alpha_ghz"] != judged["alpha_ghz"]:
        raise ValueError("derivation and run alpha disagree")
    comparison = {
        "schema": "textlayout.sympy-reference-comparison.v1",
        "reread_f01_ghz": judged["f01_ghz"],
        "reread_alpha_ghz": judged["alpha_ghz"],
        "reread_f01_ghz_vs_closed_form_rel_error": rel_err(
            judged["f01_ghz"], duffing_f01_ghz(EJ_GHZ, EC_GHZ)
        ),
        "reread_alpha_ghz_vs_closed_form_rel_error": rel_err(
            judged["alpha_ghz"], duffing_alpha_ghz(EJ_GHZ, EC_GHZ)
        ),
        "reread_rel_f01_error_vs_anchor": judged["rel_f01_error"],
        "reread_rel_alpha_error_vs_anchor": judged["rel_alpha_error"],
        "reread_lambdify_max_rel_error": judged["lambdify_max_rel_error"],
        "derivation_sha256_matches_run_record": True,
        "run_record_assessment_all_gates_pass": judged["all_gates_pass"],
    }
    out = EVIDENCE / "sympy-reference-comparison.json"
    out.write_bytes((json.dumps(comparison, indent=2) + "\n").encode("utf-8"))
    print(json.dumps(comparison, indent=2))


if __name__ == "__main__":
    main()
