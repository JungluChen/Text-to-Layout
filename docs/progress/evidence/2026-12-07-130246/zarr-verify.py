"""Re-read the retained #099 zarr evidence and regenerate the comparison.

Stdlib plus zarr only: re-opens the retained ``zarr_probe.zarr``
with a fresh handle, recomputes the analytic Lorentzian notch
and the deterministic standing-wave field snapshot from first
principles, re-judges the retained ``zarr_run.json`` against
the gates, and writes ``zarr-reference-comparison.json``. It
deliberately imports nothing from ``textlayout`` -- the evidence
must regenerate in an environment where only zarr is installed,
so the fixed smoke case (21-point notch, f0 6.0 GHz, Q 10000,
depth -20 dB; 64x64 standing wave, kx 3, ky 2; zstd level 3)
and the gate logic are mirrored here from first principles,
with the same expressions in the same order so the numbers are
bit-identical to the adapter's. If the smoke case ever changes,
this script must change with it; it validates the record
against the pinned constants and fails loudly otherwise.

Run from the repository root with the pinned zarr 3.4.2 importable:

    python docs/progress/evidence/2026-12-07-130246/zarr-verify.py
"""

import hashlib
import json
import math
import struct
from pathlib import Path

EVIDENCE = Path(__file__).resolve().parent

#: Fixed smoke case, mirrored from the adapter (see
#: ``src/textlayout/solvers/zarr_adapter.py``). Pinned: the
#: evidence in this directory is the record of this one case.
F0_GHZ = 6.0
Q_VALUE = 10000.0
DEPTH_DB = -20.0
GAMMA_GHZ = F0_GHZ / (2.0 * Q_VALUE)
NOTCH_AMPLITUDE = 1.0 - 10.0 ** (DEPTH_DB / 20.0)
N_POINTS = 21
FREQUENCIES_GHZ = tuple(5.9 + 0.01 * i for i in range(N_POINTS))
F0_INDEX = 10
FIELD_N = 64
FIELD_KX = 3
FIELD_KY = 2
FIELD_RAW_BYTES = FIELD_N * FIELD_N * 8
ZSTD_LEVEL = 3
GATE_MAX_REL_S21_ERROR = 1e-12
GATE_MAX_ABS_MIN_DB_ERROR = 1e-9
GATE_MAX_ABS_FIELD_DIFF = 0.0
RUN_SCHEMA = "textlayout.zarr-run.v1"
#: Pinned run constants, from the canonical isolated 3.4.2 run.
STORE_SHA256 = "bfaf0a66fb6e14c1174546af6e9c9a35dc8c1475b923adf38c3ddb4ebfa7aa0a"
STORE_BYTES = 24795
DATA_SHA256 = "134e0100e748eb82b5610833a9cfa73f9b5544a7dd373ba1f2745446f78b8cc7"
FIELD_SHA256 = "20bfabfebaf7edc08ccc2d12d73558b868a16a2536b5f7f7262303e6340ed313"
FIELD_CHUNK_BYTES = 22078
FIELD_COMPRESSION_RATIO = 22078 / 32768


def notch_linear_mag(freq_ghz: float) -> float:
    """Lorentzian notch magnitude at ``freq_ghz`` (first principles)."""

    detuning = freq_ghz - F0_GHZ
    return 1.0 - NOTCH_AMPLITUDE * (GAMMA_GHZ**2) / (detuning**2 + GAMMA_GHZ**2)


def analytic_s21_db() -> tuple[float, ...]:
    """The predeclared S21 (dB) at every smoke-case frequency."""

    return tuple(20.0 * math.log10(notch_linear_mag(f)) for f in FREQUENCIES_GHZ)


def field_value(row: int, col: int) -> float:
    """Analytic standing-wave field at cell ``(row, col)`` (first principles)."""

    x = (row + 0.5) / FIELD_N
    y = (col + 0.5) / FIELD_N
    return math.sin(2.0 * math.pi * FIELD_KX * x) * math.cos(2.0 * math.pi * FIELD_KY * y)


def analytic_field() -> tuple[tuple[float, ...], ...]:
    """The predeclared 64x64 field snapshot, row-major."""

    return tuple(tuple(field_value(r, c) for c in range(FIELD_N)) for r in range(FIELD_N))


def _data_sha256(frequencies: list[float], s21_db: list[float]) -> str:
    payload = b"".join(struct.pack("<d", v) for v in frequencies + s21_db)
    return hashlib.sha256(payload).hexdigest()


def _field_sha256(field: list[list[float]]) -> str:
    payload = b"".join(struct.pack("<d", v) for row in field for v in row)
    return hashlib.sha256(payload).hexdigest()


def _finite_number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"zarr run {field} is not a number: {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"zarr run {field} is not finite: {value!r}")
    return number


def _count(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"zarr run {field} is not an integer: {value!r}")
    return int(value)


def assess_run_record(run: dict[str, object]) -> tuple[bool, float]:
    """Re-judge a run record against the gates, from the record's numbers.

    Mirrors the adapter's strict assessment: the gates are
    recomputed from the recorded frequencies, S21 values, and
    field values, never trusted from the record's own
    ``all_gates_pass`` flag, so a tampered record cannot pass by
    editing the flag. Returns ``(all_gates_pass,
    max_rel_s21_error)``; raises ValueError on any structural
    failure.
    """

    try:
        schema = run["schema"]
        if schema != RUN_SCHEMA:
            raise ValueError(f"zarr run schema is not {RUN_SCHEMA}: {schema!r}")
        zarr_version = run["zarr_version"]
        if zarr_version != "3.4.2":
            raise ValueError(f"zarr run zarr_version is not 3.4.2: {zarr_version!r}")
        numcodecs_version = run["numcodecs_version"]
        if not isinstance(numcodecs_version, str) or not numcodecs_version:
            raise ValueError(
                "zarr run numcodecs_version is not a non-empty string: "
                f"{numcodecs_version!r}"
            )
        frequencies_raw = run["frequencies_ghz"]
        s21_raw = run["s21_db"]
        if not isinstance(frequencies_raw, list) or len(frequencies_raw) != N_POINTS:
            raise ValueError(
                f"zarr run frequencies_ghz is not a {N_POINTS}-list: {frequencies_raw!r}"
            )
        if not isinstance(s21_raw, list) or len(s21_raw) != N_POINTS:
            raise ValueError(f"zarr run s21_db is not a {N_POINTS}-list: {s21_raw!r}")
        frequencies = tuple(_finite_number(v, "frequencies_ghz") for v in frequencies_raw)
        s21_db = tuple(_finite_number(v, "s21_db") for v in s21_raw)
        if frequencies != FREQUENCIES_GHZ:
            raise ValueError("zarr run frequencies_ghz are not the predeclared grid")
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
                f"zarr run minimum {min_value} is not the analytic {expected[F0_INDEX]}"
            )
        field_raw = run["field_snapshot"]
        if not isinstance(field_raw, list) or len(field_raw) != FIELD_N:
            raise ValueError(f"zarr run field_snapshot is not a {FIELD_N}-row list")
        field: list[list[float]] = []
        for row in field_raw:
            if not isinstance(row, list) or len(row) != FIELD_N:
                raise ValueError(f"zarr run field_snapshot row is not a {FIELD_N}-list")
            field.append([_finite_number(v, "field_snapshot") for v in row])
        expected_field = analytic_field()
        max_abs_field_diff = 0.0
        for row, expected_row in zip(field, expected_field):
            for stored, exact in zip(row, expected_row):
                max_abs_field_diff = max(max_abs_field_diff, abs(stored - exact))
        if max_abs_field_diff > GATE_MAX_ABS_FIELD_DIFF:
            raise ValueError(
                f"zarr run field_snapshot differs from the analytic field by "
                f"{max_abs_field_diff}"
            )
        for flag in (
            "structure_exact",
            "frequencies_match_exact",
            "reread_matches_written",
            "field_exact",
            "field_chunk_shape_ok",
            "field_codec_ok",
        ):
            if run[flag] is not True:
                raise ValueError(f"zarr run {flag} is not true: {run[flag]!r}")
        field_chunk_count = _count(run["field_chunk_count"], "field_chunk_count")
        if field_chunk_count != 16:
            raise ValueError(f"zarr run field_chunk_count is not 16: {field_chunk_count}")
        field_chunk_bytes = _count(run["field_chunk_bytes"], "field_chunk_bytes")
        if field_chunk_bytes != FIELD_CHUNK_BYTES:
            raise ValueError(
                f"zarr run field_chunk_bytes is not {FIELD_CHUNK_BYTES}: {field_chunk_bytes}"
            )
        field_raw_bytes = _count(run["field_raw_bytes"], "field_raw_bytes")
        if field_raw_bytes != FIELD_RAW_BYTES:
            raise ValueError(
                f"zarr run field_raw_bytes is not {FIELD_RAW_BYTES}: {field_raw_bytes}"
            )
        ratio = _finite_number(run["field_compression_ratio"], "field_compression_ratio")
        if abs(ratio - FIELD_COMPRESSION_RATIO) > 1e-12:
            raise ValueError(
                f"zarr run field_compression_ratio is not {FIELD_COMPRESSION_RATIO}: {ratio}"
            )
        if _data_sha256(list(frequencies), list(s21_db)) != run["data_sha256"]:
            raise ValueError("zarr run data_sha256 does not match the recorded arrays")
        if _field_sha256(field) != run["field_sha256"]:
            raise ValueError("zarr run field_sha256 does not match the recorded field")
        if run["store_sha256"] != STORE_SHA256:
            raise ValueError(f"zarr run store_sha256 is not {STORE_SHA256}: {run['store_sha256']!r}")
        if _count(run["store_bytes"], "store_bytes") != STORE_BYTES:
            raise ValueError(f"zarr run store_bytes is not {STORE_BYTES}: {run['store_bytes']!r}")
        if run["data_sha256"] != DATA_SHA256:
            raise ValueError(f"zarr run data_sha256 is not {DATA_SHA256}: {run['data_sha256']!r}")
        if run["field_sha256"] != FIELD_SHA256:
            raise ValueError(
                f"zarr run field_sha256 is not {FIELD_SHA256}: {run['field_sha256']!r}"
            )
        results = run["results"]
        if not isinstance(results, dict):
            raise ValueError("zarr run results is not an object")
        if results.get("solver_success") is not True:
            raise ValueError("zarr run results solver_success is not true")
        if _count(results.get("return_code"), "return_code") != 0:
            raise ValueError("zarr run results return_code is not 0")
        gates = {
            "zarr_version_is_3.4.2": zarr_version == "3.4.2",
            "store_structure_exact": True,
            "frequencies_exact": True,
            "s21_db_within_1e-12": max_rel <= GATE_MAX_REL_S21_ERROR,
            "s21_min_at_f0_minus_20_db": (
                min_index == F0_INDEX and abs(min_value - DEPTH_DB) <= GATE_MAX_ABS_MIN_DB_ERROR
            ),
            "reread_matches_written": True,
            "field_snapshot_exact": max_abs_field_diff <= GATE_MAX_ABS_FIELD_DIFF,
            "field_chunks_16_zstd_level_3": True,
            "field_compressed_smaller": ratio < 1.0,
            "store_bytes_positive": _count(run["store_bytes"], "store_bytes") > 0,
        }
        return all(gates.values()), max_rel
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"zarr run record is missing required fields: {exc}") from exc


def main() -> None:
    import zarr

    probe_path = EVIDENCE / "zarr_probe.zarr"
    run_path = EVIDENCE / "zarr_run.json"
    root = zarr.open_group(store=str(probe_path), mode="r")
    freqs = [float(v) for v in root["resonator"]["frequencies_ghz"][:]]
    s21 = [float(v) for v in root["resonator"]["s21_db"][:]]
    field = [[float(v) for v in row] for row in root["field"]["snapshot"][:]]
    root_schema = str(root.attrs["schema"])
    group_f0 = float(root["resonator"].attrs["f0_ghz"])
    expected = list(analytic_s21_db())
    max_abs_db_diff = max(abs(a - b) for a, b in zip(s21, expected))
    expected_field = analytic_field()
    max_abs_field_diff = max(
        abs(stored - exact)
        for row, expected_row in zip(field, expected_field)
        for stored, exact in zip(row, expected_row)
    )
    run_record = json.loads(run_path.read_bytes())
    all_gates_pass, max_rel = assess_run_record(run_record)
    manifest = json.loads((EVIDENCE / "zarr_store_manifest.json").read_bytes())
    comparison = {
        "schema": "textlayout.zarr-reference-comparison.v1",
        "reread_frequencies_match_predeclared": freqs == [5.9 + 0.01 * i for i in range(21)],
        "reread_s21_max_abs_db_diff_vs_analytic": max_abs_db_diff,
        "reread_field_max_abs_diff_vs_analytic": max_abs_field_diff,
        "reread_min_s21_db": min(s21),
        "reread_min_index": s21.index(min(s21)),
        "reread_root_schema": root_schema,
        "reread_group_f0_ghz": group_f0,
        "run_record_assessment_all_gates_pass": all_gates_pass,
        "run_record_max_rel_s21_error": max_rel,
        "store_sha256_matches_run_record": manifest["store_sha256"] == run_record["store_sha256"],
    }
    (EVIDENCE / "zarr-reference-comparison.json").write_bytes(
        (json.dumps(comparison, indent=2) + "\n").encode("utf-8")
    )
    print(json.dumps(comparison, indent=2))


if __name__ == "__main__":
    main()
