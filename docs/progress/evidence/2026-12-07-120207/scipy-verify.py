"""Re-read the retained #028 SciPy evidence and regenerate the comparison.

Stdlib only: recomputes the tridiagonal sparse residual and the
Lorentzian notch fit residual from first principles, re-judges
the retained ``scipy_run.json`` against the gates, and checks
the repeat run reproduces every number (excluding
``runtime_seconds``). It deliberately imports nothing from
``textlayout`` -- the evidence must regenerate in an environment
where only the stdlib is present, so the fixed smoke case
(8x8 tridiagonal solve, exact solution x_i = i + 1; 21-point
notch, f0 6.0 GHz, Q 10000, depth -20 dB) and the gate logic
are mirrored here from first principles, with the same
expressions in the same order so the numbers are bit-identical
to the adapter's. If the smoke case ever changes, this script
must change with it; it validates the record against the pinned
constants and fails loudly otherwise.

Run from the repository root with the pinned SciPy 1.18.1 importable:

    python docs/progress/evidence/<timestamp>/scipy-verify.py
"""

import json
import math
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parent

#: Fixed smoke case, mirrored from the adapter (see
#: ``src/textlayout/solvers/scipy_adapter.py``). Pinned: the
#: evidence in this directory is the record of this one case.
F0_GHZ = 6.0
Q_VALUE = 10000.0
DEPTH_DB = -20.0
GAMMA_GHZ = F0_GHZ / (2.0 * Q_VALUE)
NOTCH_AMPLITUDE = 1.0 - 10.0 ** (DEPTH_DB / 20.0)
N_SPARSE = 8
X_TRUE = tuple(float(i + 1) for i in range(N_SPARSE))
N_POINTS = 21
FREQUENCIES_GHZ = tuple(5.9 + 0.01 * i for i in range(N_POINTS))
GATE_MAX_ABS_SOLVE_ERROR = 1e-12
GATE_MAX_ABS_SPARSE_RESIDUAL = 1e-12
GATE_MAX_ABS_FIT_F0_ERROR_GHZ = 1e-9
GATE_MAX_REL_FIT_Q_ERROR = 1e-9
GATE_MAX_ABS_FIT_DEPTH_ERROR_DB = 1e-9
GATE_MAX_ABS_FIT_RESIDUAL_DB = 1e-9
RUN_SCHEMA = "textlayout.scipy-run.v1"


def rel_err(value: float, exact: float) -> float:
    return abs(value - exact) / abs(exact)


def sparse_rhs() -> tuple[float, ...]:
    b: list[float] = []
    for i, x in enumerate(X_TRUE):
        if i == 0:
            b.append(2.0 * x - X_TRUE[1])
        elif i == N_SPARSE - 1:
            b.append(-X_TRUE[i - 1] + 2.0 * x)
        else:
            b.append(-X_TRUE[i - 1] + 2.0 * x - X_TRUE[i + 1])
    return tuple(b)


def sparse_residual_inf(x: tuple[float, ...]) -> float:
    b = sparse_rhs()
    worst = 0.0
    for i, xi in enumerate(x):
        if i == 0:
            ax = 2.0 * xi - x[1]
        elif i == N_SPARSE - 1:
            ax = -x[i - 1] + 2.0 * xi
        else:
            ax = -x[i - 1] + 2.0 * xi - x[i + 1]
        worst = max(worst, abs(ax - b[i]))
    return worst


def notch_linear_mag(freq_ghz: float) -> float:
    detuning = freq_ghz - F0_GHZ
    return 1.0 - NOTCH_AMPLITUDE * (GAMMA_GHZ**2) / (detuning**2 + GAMMA_GHZ**2)


def analytic_s21_db() -> tuple[float, ...]:
    return tuple(20.0 * math.log10(notch_linear_mag(f)) for f in FREQUENCIES_GHZ)


def notch_model_db(
    freq_ghz: float, f0_ghz: float, q_value: float, depth_db: float
) -> float:
    gamma = f0_ghz / (2.0 * q_value)
    amplitude = 1.0 - 10.0 ** (depth_db / 20.0)
    detuning = freq_ghz - f0_ghz
    linear = 1.0 - amplitude * (gamma**2) / (detuning**2 + gamma**2)
    return 20.0 * math.log10(linear)


def _finite_number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"scipy run {field} is not a number: {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"scipy run {field} is not finite: {value!r}")
    return number


def assess_run_record(run: dict[str, object]) -> tuple[bool, float, float]:
    """Re-judge a run record against the gates, from the record's numbers.

    Mirrors the adapter's strict assessment: the gates are
    recomputed from the recorded solved vector, fitted
    parameters, and fitted S21 values, never trusted from the
    record's own ``all_gates_pass`` flag, so a tampered record
    cannot pass by editing the flag. Returns
    ``(all_gates_pass, sparse_residual_inf,
    fit_max_abs_residual_db)``; raises ValueError on any
    structural failure.
    """

    try:
        schema = run["schema"]
        if schema != RUN_SCHEMA:
            raise ValueError(f"scipy run schema is not {RUN_SCHEMA}: {schema!r}")
        scipy_version = run["scipy_version"]
        if scipy_version != "1.18.1":
            raise ValueError(
                f"scipy run scipy_version is not 1.18.1: {scipy_version!r}"
            )
        x_raw = run["x_solved"]
        if not isinstance(x_raw, list) or len(x_raw) != N_SPARSE:
            raise ValueError(f"scipy run x_solved is not a {N_SPARSE}-list: {x_raw!r}")
        x_solved = tuple(_finite_number(v, "x_solved") for v in x_raw)
        b_raw = run["b_rhs"]
        if not isinstance(b_raw, list) or len(b_raw) != N_SPARSE:
            raise ValueError(f"scipy run b_rhs is not a {N_SPARSE}-list: {b_raw!r}")
        b_rhs = tuple(_finite_number(v, "b_rhs") for v in b_raw)
        if b_rhs != sparse_rhs():
            raise ValueError("scipy run b_rhs is not the analytic right-hand side")
        max_abs_error = max(abs(v - t) for v, t in zip(x_solved, X_TRUE))
        residual_inf = sparse_residual_inf(x_solved)
        frequencies_raw = run["frequencies_ghz"]
        s21_raw = run["s21_db"]
        fitted_raw = run["fitted_s21_db"]
        if not isinstance(frequencies_raw, list) or len(frequencies_raw) != N_POINTS:
            raise ValueError(
                f"scipy run frequencies_ghz is not a {N_POINTS}-list: {frequencies_raw!r}"
            )
        if not isinstance(s21_raw, list) or len(s21_raw) != N_POINTS:
            raise ValueError(f"scipy run s21_db is not a {N_POINTS}-list: {s21_raw!r}")
        if not isinstance(fitted_raw, list) or len(fitted_raw) != N_POINTS:
            raise ValueError(
                f"scipy run fitted_s21_db is not a {N_POINTS}-list: {fitted_raw!r}"
            )
        frequencies = tuple(
            _finite_number(v, "frequencies_ghz") for v in frequencies_raw
        )
        s21_db = tuple(_finite_number(v, "s21_db") for v in s21_raw)
        fitted_s21 = tuple(_finite_number(v, "fitted_s21_db") for v in fitted_raw)
        if frequencies != FREQUENCIES_GHZ:
            raise ValueError("scipy run frequencies_ghz are not the predeclared grid")
        # Tolerance, not exact equality: math.log10 can differ by 1 ulp
        # between C libraries (glibc vs MSVC vs Apple libm), so a run
        # recorded on Linux can differ from a Windows/macOS
        # recomputation by ~1e-15 dB. 1e-12 is far above that and far
        # below every gate (1e-9 dB).
        expected_s21 = analytic_s21_db()
        if max(abs(a - b) for a, b in zip(s21_db, expected_s21)) > 1e-12:
            raise ValueError("scipy run s21_db is not the analytic notch data")
        fit_f0 = _finite_number(run["fit_f0_ghz"], "fit_f0_ghz")
        fit_q = _finite_number(run["fit_q"], "fit_q")
        fit_depth = _finite_number(run["fit_depth_db"], "fit_depth_db")
        if fit_f0 <= 0 or fit_q <= 0 or fit_depth >= 0:
            raise ValueError("scipy run fitted parameters are out of range")
        recomputed = tuple(
            notch_model_db(f, fit_f0, fit_q, fit_depth) for f in frequencies
        )
        for recorded, exact in zip(fitted_s21, recomputed):
            if abs(recorded - exact) > 1e-12:
                raise ValueError(
                    "scipy run fitted_s21_db does not match the fitted parameters"
                )
        fit_max_residual = max(
            abs(f - d) for f, d in zip(fitted_s21, analytic_s21_db())
        )
        if (
            abs(
                fit_max_residual
                - _finite_number(
                    run["fit_max_abs_residual_db"], "fit_max_abs_residual_db"
                )
            )
            > 1e-12
        ):
            raise ValueError(
                "scipy run fit_max_abs_residual_db does not match its data"
            )
        results = run["results"]
        if not isinstance(results, dict):
            raise ValueError("scipy run results is not an object")
        if results.get("solver_success") is not True:
            raise ValueError("scipy run results solver_success is not true")
        if results.get("return_code") != 0:
            raise ValueError("scipy run results return_code is not 0")
        gates = {
            "scipy_version_is_1.18.1": scipy_version == "1.18.1",
            "sparse_solve_within_1e-12": max_abs_error <= GATE_MAX_ABS_SOLVE_ERROR,
            "sparse_residual_within_1e-12": residual_inf
            <= GATE_MAX_ABS_SPARSE_RESIDUAL,
            "fit_f0_within_1e-9_ghz": (
                abs(fit_f0 - F0_GHZ) <= GATE_MAX_ABS_FIT_F0_ERROR_GHZ
            ),
            "fit_q_within_1e-9_rel": rel_err(fit_q, Q_VALUE)
            <= GATE_MAX_REL_FIT_Q_ERROR,
            "fit_depth_within_1e-9_db": (
                abs(fit_depth - DEPTH_DB) <= GATE_MAX_ABS_FIT_DEPTH_ERROR_DB
            ),
            "fit_residual_within_1e-9_db": (
                fit_max_residual <= GATE_MAX_ABS_FIT_RESIDUAL_DB
            ),
        }
        return all(gates.values()), residual_inf, fit_max_residual
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"scipy run record is missing required fields: {exc}") from exc


def _numbers_identical(canonical: dict, repeat: dict) -> bool:
    """True when every recorded number matches, except runtime_seconds."""

    for key, value in canonical.items():
        if key == "results":
            for subkey, subvalue in value.items():
                if subkey == "runtime_seconds":
                    continue
                if repeat["results"].get(subkey) != subvalue:
                    return False
            continue
        if repeat.get(key) != value:
            return False
    return True


def main() -> int:
    run = json.loads((EVIDENCE / "scipy_run.json").read_bytes())
    repeat = json.loads((EVIDENCE / "repeat-scipy_run.json").read_bytes())
    all_pass, residual_inf, fit_max_residual = assess_run_record(run)
    repeat_pass, _, _ = assess_run_record(repeat)
    comparison = {
        "schema": "textlayout.scipy-reference-comparison.v1",
        "sparse_residual_recomputed_stdlib": residual_inf,
        "sparse_max_abs_error": run["sparse_max_abs_error"],
        "fit_max_abs_residual_recomputed_stdlib": fit_max_residual,
        "fit_f0_ghz": run["fit_f0_ghz"],
        "fit_q": run["fit_q"],
        "fit_depth_db": run["fit_depth_db"],
        "run_record_assessment_all_gates_pass": all_pass,
        "repeat_run_assessment_all_gates_pass": repeat_pass,
        "repeat_run_numbers_identical": _numbers_identical(run, repeat),
    }
    (EVIDENCE / "scipy-reference-comparison.json").write_bytes(
        (json.dumps(comparison, indent=2) + "\n").encode("utf-8")
    )
    print(json.dumps(comparison, indent=2))
    return (
        0
        if all_pass and repeat_pass and comparison["repeat_run_numbers_identical"]
        else 1
    )


if __name__ == "__main__":
    raise SystemExit(main())
