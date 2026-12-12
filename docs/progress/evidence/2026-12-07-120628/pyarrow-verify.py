"""Re-read the retained #081 pyarrow evidence and regenerate the comparison.

Stdlib plus pyarrow only: re-opens the retained
``pyarrow_probe.parquet`` with a fresh ``read_table`` call,
recomputes the analytic Lorentzian notch from first
principles, re-judges the retained ``pyarrow_run.json``
against the gates, and writes
``pyarrow-reference-comparison.json``. It deliberately
imports nothing from ``textlayout`` -- the evidence must
regenerate in an environment where only pyarrow is
installed, so the fixed smoke case (21-point notch, f0
6.0 GHz, Q 10000, depth -20 dB) and the gate logic are
mirrored here from first principles, with the same
expressions in the same order so the numbers are
bit-identical to the adapter's. If the smoke case ever
changes, this script must change with it; it validates the
record against the pinned constants and fails loudly
otherwise.

Run from the repository root with the pinned pyarrow 26.0.1 importable:

    python docs/progress/evidence/2026-12-07-120628/pyarrow-verify.py
"""

import hashlib
import json
import math
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parent

#: Fixed smoke case, mirrored from the adapter (see
#: ``src/textlayout/solvers/pyarrow_adapter.py``). Pinned: the
#: evidence in this directory is the record of this one case.
F0_GHZ = 6.0
Q_VALUE = 10000.0
DEPTH_DB = -20.0
GAMMA_GHZ = F0_GHZ / (2.0 * Q_VALUE)
NOTCH_AMPLITUDE = 1.0 - 10.0 ** (DEPTH_DB / 20.0)
N_POINTS = 21
FREQUENCIES_GHZ = tuple(5.9 + 0.01 * i for i in range(N_POINTS))
F0_INDEX = 10
GATE_MAX_REL_S21_ERROR = 1e-12
GATE_MAX_ABS_MIN_DB_ERROR = 1e-9
RUN_SCHEMA = "textlayout.pyarrow-run.v1"
SCHEMA_METADATA = {
    "schema": "textlayout.pyarrow-probe.v1",
    "component_name": "PyarrowProbe",
    "pyarrow_version": "26.0.1",
    "f0_ghz": "6.0",
    "q": "10000.0",
    "depth_db": "-20.0",
    "n_points": "21",
}


def notch_linear_mag(freq_ghz: float) -> float:
    """Lorentzian notch magnitude at ``freq_ghz`` (first principles)."""

    detuning = freq_ghz - F0_GHZ
    return 1.0 - NOTCH_AMPLITUDE * (GAMMA_GHZ**2) / (detuning**2 + GAMMA_GHZ**2)


def analytic_s21_db() -> tuple[float, ...]:
    """The predeclared S21 (dB) at every smoke-case frequency."""

    return tuple(20.0 * math.log10(notch_linear_mag(f)) for f in FREQUENCIES_GHZ)


def _finite_number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"pyarrow run {field} is not a number: {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"pyarrow run {field} is not finite: {value!r}")
    return number


def assess_run_record(run: dict[str, object]) -> tuple[bool, float]:
    """Re-judge a run record against the gates, from the record's numbers.

    Mirrors the adapter's strict assessment: the gates are
    recomputed from the recorded frequencies and S21 values, never
    trusted from the record's own ``all_gates_pass`` flag, so a
    tampered record cannot pass by editing the flag. Returns
    ``(all_gates_pass, max_rel_s21_error)``; raises ValueError
    on any structural failure.
    """

    try:
        schema = run["schema"]
        if schema != RUN_SCHEMA:
            raise ValueError(f"pyarrow run schema is not {RUN_SCHEMA}: {schema!r}")
        pyarrow_version = run["pyarrow_version"]
        if pyarrow_version != "26.0.1":
            raise ValueError(f"pyarrow run pyarrow_version is not 26.0.1: {pyarrow_version!r}")
        arrow_cpp_version = run["arrow_cpp_version"]
        if not isinstance(arrow_cpp_version, str) or not arrow_cpp_version:
            raise ValueError(
                f"pyarrow run arrow_cpp_version is not a non-empty string: {arrow_cpp_version!r}"
            )
        parquet_format_version = run["parquet_format_version"]
        if not isinstance(parquet_format_version, str) or not parquet_format_version:
            raise ValueError(
                "pyarrow run parquet_format_version is not a non-empty string: "
                f"{parquet_format_version!r}"
            )
        frequencies_raw = run["frequencies_ghz"]
        s21_raw = run["s21_db"]
        if not isinstance(frequencies_raw, list) or len(frequencies_raw) != N_POINTS:
            raise ValueError(
                f"pyarrow run frequencies_ghz is not a {N_POINTS}-list: {frequencies_raw!r}"
            )
        if not isinstance(s21_raw, list) or len(s21_raw) != N_POINTS:
            raise ValueError(f"pyarrow run s21_db is not a {N_POINTS}-list: {s21_raw!r}")
        frequencies = tuple(_finite_number(v, "frequencies_ghz") for v in frequencies_raw)
        s21_db = tuple(_finite_number(v, "s21_db") for v in s21_raw)
        if frequencies != FREQUENCIES_GHZ:
            raise ValueError("pyarrow run frequencies_ghz are not the predeclared grid")
        expected = analytic_s21_db()
        max_rel = 0.0
        for stored, freq in zip(s21_db, frequencies):
            linear = 10.0 ** (stored / 20.0)
            exact = notch_linear_mag(freq)
            max_rel = max(max_rel, abs(linear - exact) / abs(exact))
        min_value = min(s21_db)
        min_index = s21_db.index(min_value)
        if abs(min_value - expected[F0_INDEX]) > GATE_MAX_ABS_MIN_DB_ERROR:
            raise ValueError(
                f"pyarrow run minimum {min_value} is not the analytic {expected[F0_INDEX]}"
            )
        for flag in ("structure_exact", "frequencies_match_exact", "reread_matches_written"):
            if run[flag] is not True:
                raise ValueError(f"pyarrow run {flag} is not true: {run[flag]!r}")
        file_bytes = run["file_bytes"]
        if isinstance(file_bytes, bool) or not isinstance(file_bytes, int):
            raise ValueError(f"pyarrow run file_bytes is not an integer: {file_bytes!r}")
        for label in ("file_sha256", "data_sha256"):
            digest = run[label]
            if (
                not isinstance(digest, str)
                or len(digest) != 64
                or any(c not in "0123456789abcdef" for c in digest)
            ):
                raise ValueError(f"pyarrow run {label} is not 64 hex: {digest!r}")
        results = run["results"]
        if not isinstance(results, dict):
            raise ValueError("pyarrow run results is not an object")
        if results.get("solver_success") is not True:
            raise ValueError("pyarrow run results solver_success is not true")
        return_code = results.get("return_code")
        if isinstance(return_code, bool) or not isinstance(return_code, int):
            raise ValueError(f"pyarrow run results return_code is not an integer: {return_code!r}")
        if return_code != 0:
            raise ValueError("pyarrow run results return_code is not 0")
        gates = {
            "pyarrow_version_is_26.0.1": pyarrow_version == "26.0.1",
            "file_structure_exact": True,
            "frequencies_exact": True,
            "s21_db_within_1e-12": max_rel <= GATE_MAX_REL_S21_ERROR,
            "s21_min_at_f0_minus_20_db": (
                min_index == F0_INDEX and abs(min_value - DEPTH_DB) <= GATE_MAX_ABS_MIN_DB_ERROR
            ),
            "reread_matches_written": True,
            "file_bytes_positive": file_bytes > 0,
        }
        return all(gates.values()), max_rel
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"pyarrow run record is missing required fields: {exc}") from exc


def main() -> None:
    import pyarrow.parquet as pq

    probe_path = EVIDENCE / "pyarrow_probe.parquet"
    run_path = EVIDENCE / "pyarrow_run.json"
    table = pq.read_table(str(probe_path))
    freqs = [float(v) for v in table.column("frequencies_ghz").to_pylist()]
    s21 = [float(v) for v in table.column("s21_db").to_pylist()]
    metadata = {
        (k.decode("utf-8") if isinstance(k, bytes) else str(k)): (
            v.decode("utf-8") if isinstance(v, bytes) else str(v)
        )
        for k, v in dict(table.schema.metadata or {}).items()
    }
    structure_exact = (
        list(table.schema.names) == ["frequencies_ghz", "s21_db"]
        and str(table.schema.field("frequencies_ghz").type) == "double"
        and str(table.schema.field("s21_db").type) == "double"
        and table.num_rows == N_POINTS
        and metadata == SCHEMA_METADATA
    )
    expected = list(analytic_s21_db())
    max_abs_db_diff = max(abs(a - b) for a, b in zip(s21, expected))
    run_record = json.loads(run_path.read_bytes())
    all_gates_pass, max_rel = assess_run_record(run_record)
    comparison = {
        "schema": "textlayout.pyarrow-reference-comparison.v1",
        "reread_frequencies_match_predeclared": freqs == [5.9 + 0.01 * i for i in range(21)],
        "reread_s21_max_abs_db_diff_vs_analytic": max_abs_db_diff,
        "reread_min_s21_db": min(s21),
        "reread_min_index": s21.index(min(s21)),
        "reread_schema_metadata": metadata,
        "reread_structure_exact": structure_exact,
        "run_record_assessment_all_gates_pass": all_gates_pass,
        "run_record_max_rel_s21_error": max_rel,
        "file_sha256_matches_run_record": hashlib.sha256(probe_path.read_bytes()).hexdigest()
        == run_record["file_sha256"],
    }
    (EVIDENCE / "pyarrow-reference-comparison.json").write_bytes(
        (json.dumps(comparison, indent=2) + "\n").encode("utf-8")
    )
    print(json.dumps(comparison, indent=2))


if __name__ == "__main__":
    main()
