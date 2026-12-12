"""zarr typed adapter: absent-tool honesty, Zarr round-trip, reference.

The deterministic tests run without zarr installed: they exercise
the missing-module path, the analytic Lorentzian notch and
standing-wave field, the strict run-record assessment on canned
and tampered records, and the adapter's run path behind a fake
``zarr`` module whose stores are real Zarr-v3-layout directories
on disk under ``tmp_path`` (chunk files are zlib-compressed
struct-packed payloads, so the compression gate holds for the
fake too; the fake's chunk bytes differ from the real pinned
run's, so the fake test asserts the gates, not the real
constants). The live test runs the adapter against the real
pinned zarr 3.4.2; it runs whenever the pinned package is
importable and skips (never fails) when it is absent -- zarr
is installed on demand from the manifest
(``docs/integrations/plugins/099-zarr.json``) and is
deliberately not in any ``pyproject.toml`` extra, because
zarr 3.4.2 requires ``numpy>=2`` and would pull numpy 2.5.5
into the locked environment on Python >=3.12, where
``mypy --strict`` fails on pre-existing palace files that
pass under the pinned numpy 1.26.4. The CI test job runs
``uv sync --dev`` with no extras, so the live test skips in
CI and runs locally where the pinned package is installed.
"""

from __future__ import annotations

import copy
import importlib.machinery
import importlib.util
import json
import math
import struct
import sys
import types
import zlib
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from textlayout.integrations import load_targets
from textlayout.integrations.inventory import (
    FOUND,
    MISSING,
    load_probe_specs,
    probe_target,
)
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult
from textlayout.solvers import zarr_adapter
from textlayout.solvers.zarr_adapter import (
    DEPTH_DB,
    F0_GHZ,
    F0_INDEX,
    FIELD_KX,
    FIELD_KY,
    FIELD_N,
    FIELD_RAW_BYTES,
    FREQUENCIES_GHZ,
    GATE_MAX_ABS_FIELD_DIFF,
    GATE_MAX_ABS_MIN_DB_ERROR,
    GATE_MAX_REL_S21_ERROR,
    N_POINTS,
    NUMCODECS_VERSION,
    Q_VALUE,
    ZARR_PIN,
    ZARR_VERSION,
    ZARR_WHEEL_SHA256,
    ZSTD_LEVEL,
    ZarrAdapter,
    ZarrInput,
    analytic_field,
    analytic_s21_db,
    assess_zarr_run,
    default_input,
    discover_zarr,
    field_value,
    gate_results,
    numcodecs_version,
    store_manifest,
    zarr_available,
    zarr_version,
    _data_sha256,
    _field_sha256,
    notch_db,
    notch_linear_mag,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-07-130246"
RETAINED_RUN = EVIDENCE_DIR / "zarr_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "zarr_smoke_input.json"
RETAINED_MANIFEST = EVIDENCE_DIR / "zarr_store_manifest.json"
RETAINED_PROBE = EVIDENCE_DIR / "zarr_probe.zarr"
RETAINED_REPEAT_RUN = EVIDENCE_DIR / "repeat-zarr_run.json"

REAL_STORE_SHA256 = "bfaf0a66fb6e14c1174546af6e9c9a35dc8c1475b923adf38c3ddb4ebfa7aa0a"
REAL_STORE_BYTES = 24795
REAL_DATA_SHA256 = "134e0100e748eb82b5610833a9cfa73f9b5544a7dd373ba1f2745446f78b8cc7"
REAL_FIELD_SHA256 = "20bfabfebaf7edc08ccc2d12d73558b868a16a2536b5f7f7262303e6340ed313"
REAL_MAX_REL_S21_ERROR = 2.775557561562892e-16
REAL_FIELD_COMPRESSION_RATIO = 0.67376708984375
REAL_FIELD_CHUNK_BYTES = 22078


def _spec_kwargs() -> dict[str, Any]:
    return {
        "spec": LayoutSpec(component="ZarrProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _canned_run_record() -> dict[str, Any]:
    """A well-formed run record carrying the analytic truth.

    The shas are computed from the arrays this record actually
    carries, not stamped from the Linux canonical constants:
    ``math.sin``/``math.cos`` are platform-libm dependent at
    the 1-ULP level, so on Windows the analytic arrays differ
    from the Linux-recorded ones by ~1e-16 and a stamped Linux
    sha would not match the carried arrays.
    """

    s21_db = list(analytic_s21_db())
    field = [[float(v) for v in row] for row in analytic_field()]
    return {
        "schema": "textlayout.zarr-run.v1",
        "zarr_version": ZARR_VERSION,
        "numcodecs_version": NUMCODECS_VERSION,
        "frequencies_ghz": list(FREQUENCIES_GHZ),
        "s21_db": s21_db,
        "field_snapshot": field,
        "structure_exact": True,
        "frequencies_match_exact": True,
        "reread_matches_written": True,
        "field_exact": True,
        "field_chunk_count": 16,
        "field_chunk_shape_ok": True,
        "field_codec_ok": True,
        "field_chunk_bytes": REAL_FIELD_CHUNK_BYTES,
        "field_raw_bytes": FIELD_RAW_BYTES,
        "field_compression_ratio": REAL_FIELD_COMPRESSION_RATIO,
        "min_s21_db": DEPTH_DB,
        "min_index": F0_INDEX,
        "max_rel_s21_error": REAL_MAX_REL_S21_ERROR,
        "max_abs_field_diff": 0.0,
        "store_bytes": REAL_STORE_BYTES,
        "store_sha256": REAL_STORE_SHA256,
        "data_sha256": _data_sha256(list(FREQUENCIES_GHZ), s21_db),
        "field_sha256": _field_sha256(field),
        "results": {"solver_success": True, "return_code": 0},
    }


# --- Analytic model (deterministic, no zarr) --------------------------------


def test_notch_minimum_is_minus_20_db_at_f0() -> None:
    assert abs(notch_db(F0_GHZ) - DEPTH_DB) <= GATE_MAX_ABS_MIN_DB_ERROR
    assert abs(notch_linear_mag(F0_GHZ) - 0.1) <= 1e-15


def test_notch_is_near_zero_db_far_from_f0() -> None:
    assert abs(notch_db(5.9)) < 1e-4
    assert abs(notch_db(6.1)) < 1e-4


def test_frequency_grid_is_predeclared() -> None:
    assert len(FREQUENCIES_GHZ) == N_POINTS == 21
    assert FREQUENCIES_GHZ[0] == 5.9
    assert FREQUENCIES_GHZ[F0_INDEX] == F0_GHZ
    # 5.9 + 0.01 * 20 is 6.1000000000000005 in float64, not 6.1:
    # the grid is defined by the computation, so the last point
    # is judged against the same computation (next line), not
    # against the decimal literal.
    assert abs(FREQUENCIES_GHZ[-1] - 6.1) < 1e-9
    assert FREQUENCIES_GHZ == tuple(5.9 + 0.01 * i for i in range(N_POINTS))


def test_analytic_s21_minimum_sits_at_f0_index() -> None:
    values = analytic_s21_db()
    assert len(values) == N_POINTS
    assert values.index(min(values)) == F0_INDEX
    assert abs(min(values) - DEPTH_DB) <= GATE_MAX_ABS_MIN_DB_ERROR


def test_field_snapshot_is_predeclared() -> None:
    import math

    field = analytic_field()
    assert len(field) == FIELD_N == 64
    assert all(len(row) == FIELD_N for row in field)
    assert field[0][0] == field_value(0, 0)
    assert field[0][0] == math.sin(2.0 * math.pi * FIELD_KX * 0.5 / FIELD_N) * math.cos(
        2.0 * math.pi * FIELD_KY * 0.5 / FIELD_N
    )
    assert field[32][32] == field_value(32, 32)
    assert max(abs(v) for row in field for v in row) <= 1.0
    # The standing wave is odd in x about the centre: rows 31/32
    # straddle the node at x = 0.5 (sin(2*pi*3*x) vanishes there).
    assert abs(field[31][0] + field[32][0]) < 1e-12


def test_default_input_validates() -> None:
    inputs = default_input()
    assert inputs.zarr_version == ZARR_VERSION
    assert inputs.wheel_sha256 == ZARR_WHEEL_SHA256
    assert inputs.git_pin == ZARR_PIN
    assert inputs.f0_ghz == F0_GHZ
    assert inputs.q_value == Q_VALUE
    assert inputs.depth_db == DEPTH_DB
    assert inputs.frequencies_ghz == FREQUENCIES_GHZ
    assert inputs.field_n == FIELD_N
    assert inputs.zstd_level == ZSTD_LEVEL


def test_input_rejects_wrong_version() -> None:
    with pytest.raises(ValidationError):
        ZarrInput(zarr_version="3.4.1")


def test_input_rejects_wrong_pin() -> None:
    with pytest.raises(ValidationError):
        ZarrInput(git_pin="g" * 40)


def test_input_rejects_escaping_store_dir() -> None:
    # Codex P2 (PR #138): the writer opens the store with mode="w",
    # which erases the destination, so the store path must be one
    # relative component under the prepared output directory.
    for bad in ("/tmp/escape.zarr", "../escape.zarr", "sub/dir.zarr", "..", ""):
        with pytest.raises(ValidationError):
            ZarrInput(store_dir=bad)
    assert ZarrInput(store_dir="zarr_probe.zarr").store_dir == "zarr_probe.zarr"


# --- Run-record assessment (deterministic, no zarr) --------------------------


def test_assess_canned_run_passes() -> None:
    assessment = assess_zarr_run(_canned_run_record())
    assert assessment.all_gates_pass is True
    assert assessment.min_s21_db == DEPTH_DB
    assert assessment.min_index == F0_INDEX
    assert assessment.max_rel_s21_error == REAL_MAX_REL_S21_ERROR
    assert assessment.max_abs_field_diff == 0.0
    assert assessment.field_compression_ratio == REAL_FIELD_COMPRESSION_RATIO
    assert assessment.store_sha256 == REAL_STORE_SHA256


def test_assess_tolerates_one_ulp_field_difference() -> None:
    """A 1-ULP platform-libm difference is not a tamper.

    Windows CI measured a 1.11e-16 difference between the
    Linux-recorded field snapshot and the analytic field
    recomputed on the assessing machine (``math.sin``/``math.cos``
    are platform-libm dependent at the 1-ULP level). A record
    whose stored field is one ULP off the analytic truth -- with
    its sha restamped to the stored field, as a real run would
    record it -- must still pass the 1e-12 gate; a field moved
    by 1e-6 must still be rejected by that gate.
    """

    record = _canned_run_record()
    field = record["field_snapshot"]
    field[0][0] = math.nextafter(field[0][0], math.inf)
    record["field_sha256"] = _field_sha256(field)
    assessment = assess_zarr_run(record)
    assert assessment.all_gates_pass is True
    assert assessment.max_abs_field_diff <= GATE_MAX_ABS_FIELD_DIFF

    tampered = _canned_run_record()
    tampered_field = tampered["field_snapshot"]
    tampered_field[0][0] += 1e-6
    tampered["field_sha256"] = _field_sha256(tampered_field)
    with pytest.raises(ValueError):
        assess_zarr_run(tampered)


def test_assess_rejects_wrong_schema() -> None:
    record = _canned_run_record()
    record["schema"] = "textlayout.zarr-run.v2"
    with pytest.raises(ValueError):
        assess_zarr_run(record)


def test_assess_rejects_wrong_minimum() -> None:
    record = _canned_run_record()
    record["s21_db"] = [v + 1.0 for v in record["s21_db"]]
    with pytest.raises(ValueError):
        assess_zarr_run(record)


def test_assess_rejects_wrong_frequencies() -> None:
    record = _canned_run_record()
    record["frequencies_ghz"] = [5.8 + 0.01 * i for i in range(N_POINTS)]
    with pytest.raises(ValueError):
        assess_zarr_run(record)


def test_assess_rejects_wrong_field() -> None:
    record = _canned_run_record()
    field = copy.deepcopy(record["field_snapshot"])
    field[0][0] += 1.0
    record["field_snapshot"] = field
    with pytest.raises(ValueError):
        assess_zarr_run(record)


def test_assess_rejects_short_store_sha() -> None:
    record = _canned_run_record()
    record["store_sha256"] = "abcd"
    with pytest.raises(ValueError):
        assess_zarr_run(record)


def test_assess_rejects_missing_field() -> None:
    record = _canned_run_record()
    del record["store_sha256"]
    with pytest.raises(ValueError):
        assess_zarr_run(record)


def test_gate_results_cover_all_ten_gates() -> None:
    gates = gate_results(
        zarr_version=ZARR_VERSION,
        structure_exact=True,
        frequencies_match_exact=True,
        max_rel_s21_error=REAL_MAX_REL_S21_ERROR,
        min_s21_db=DEPTH_DB,
        min_index=F0_INDEX,
        reread_matches_written=True,
        field_exact=True,
        field_chunk_count=16,
        field_chunk_shape_ok=True,
        field_codec_ok=True,
        field_compression_ratio=REAL_FIELD_COMPRESSION_RATIO,
        store_bytes=REAL_STORE_BYTES,
    )
    assert len(gates) == 10
    assert all(gates.values())


def test_gate_results_fail_on_wrong_version() -> None:
    gates = gate_results(
        zarr_version="3.4.1",
        structure_exact=True,
        frequencies_match_exact=True,
        max_rel_s21_error=REAL_MAX_REL_S21_ERROR,
        min_s21_db=DEPTH_DB,
        min_index=F0_INDEX,
        reread_matches_written=True,
        field_exact=True,
        field_chunk_count=16,
        field_chunk_shape_ok=True,
        field_codec_ok=True,
        field_compression_ratio=REAL_FIELD_COMPRESSION_RATIO,
        store_bytes=REAL_STORE_BYTES,
    )
    assert gates["zarr_version_is_3.4.2"] is False


# --- Retained evidence files (deterministic JSON; the probe store is live) ---


def test_retained_input_validates() -> None:
    inputs = ZarrInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert inputs == default_input()


def test_retained_run_record_assesses_clean() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    assessment = assess_zarr_run(record)
    assert assessment.all_gates_pass is True
    assert assessment.min_s21_db == DEPTH_DB
    assert assessment.min_index == F0_INDEX
    assert assessment.max_rel_s21_error == REAL_MAX_REL_S21_ERROR
    # 0.0 on the Linux canonical run; up to 1.11e-16 on Windows CI
    # (platform-libm 1-ULP difference, see the gate comment in
    # zarr_adapter.py) -- the assertion is the gate, not 0.0.
    assert assessment.max_abs_field_diff <= GATE_MAX_ABS_FIELD_DIFF
    assert assessment.store_sha256 == REAL_STORE_SHA256
    assert assessment.data_sha256 == REAL_DATA_SHA256
    assert assessment.field_sha256 == REAL_FIELD_SHA256
    assert assessment.store_bytes == REAL_STORE_BYTES


def test_retained_repeat_run_matches_canonical() -> None:
    canonical = json.loads(RETAINED_RUN.read_bytes())
    repeat = json.loads(RETAINED_REPEAT_RUN.read_bytes())
    assert repeat["store_sha256"] == canonical["store_sha256"]
    assert repeat["data_sha256"] == canonical["data_sha256"]
    assert repeat["field_sha256"] == canonical["field_sha256"]
    assert repeat["min_s21_db"] == canonical["min_s21_db"]
    assert repeat["max_rel_s21_error"] == canonical["max_rel_s21_error"]


def test_retained_store_manifest_matches_files() -> None:
    manifest = json.loads(RETAINED_MANIFEST.read_bytes())
    assert manifest["schema"] == "textlayout.zarr-store-manifest.v1"
    assert manifest["store_sha256"] == REAL_STORE_SHA256
    assert manifest["total_bytes"] == REAL_STORE_BYTES
    fresh = store_manifest(RETAINED_PROBE)
    assert fresh == manifest


def test_retained_reference_comparison() -> None:
    comparison = json.loads((EVIDENCE_DIR / "zarr-reference-comparison.json").read_bytes())
    assert comparison["reread_frequencies_match_predeclared"] is True
    assert comparison["reread_s21_max_abs_db_diff_vs_analytic"] == 0.0
    assert comparison["reread_field_max_abs_diff_vs_analytic"] == 0.0
    assert comparison["reread_min_s21_db"] == DEPTH_DB
    assert comparison["reread_min_index"] == F0_INDEX
    assert comparison["run_record_assessment_all_gates_pass"] is True
    assert comparison["store_sha256_matches_run_record"] is True


def test_retained_negative_controls_all_rejected() -> None:
    controls = json.loads((EVIDENCE_DIR / "zarr-negative-controls.json").read_bytes())["controls"]
    assert set(controls) == {
        "wrong_schema",
        "wrong_min",
        "wrong_frequencies",
        "wrong_field",
        "short_store_sha",
        "missing_field",
        "truncated_json",
    }
    assert all(entry["rejected"] is True for entry in controls.values())


# --- Probe registration ------------------------------------------------------


def test_probe_spec_registered_for_99() -> None:
    spec = load_probe_specs()[99]
    assert spec.modules == ("zarr",)
    assert spec.executables == ()
    assert spec.env_var is None


def test_probe_target_missing_when_zarr_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "zarr":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "zarr", None)
    target = next(t for t in load_targets() if t.id == 99)
    probe = probe_target(target, load_probe_specs()[99])
    assert probe.status == MISSING


# --- Absent-tool path (deterministic, no zarr) -------------------------------


def test_adapter_skips_when_zarr_absent(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "zarr":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "zarr", None)
    monkeypatch.delenv("TEXTLAYOUT_ZARR", raising=False)
    assert discover_zarr() is None
    assert zarr_available() is False
    adapter = ZarrAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "absent")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    assert adapter.to_evidence(result)["status"].name == "SKIPPED_SOLVER_ABSENT"


# --- Fake-zarr execute path (deterministic, no real zarr) --------------------


class _FakeZstdCodec:
    """Minimal ``zarr.codecs.ZstdCodec`` stand-in."""

    def __init__(self, level: int = 3, checksum: bool = False) -> None:
        self.level = level
        self.checksum = checksum

    @property
    def _metadata(self) -> dict[str, Any]:
        return {
            "name": "zstd",
            "configuration": {"level": self.level, "checksum": self.checksum},
        }


def _chunk_index_ranges(shape: tuple[int, ...], chunks: tuple[int, ...]) -> list[tuple[int, ...]]:
    """Chunk start indices per dimension (shapes here divide evenly)."""

    ranges: list[tuple[int, ...]] = [()]
    for dim, size in enumerate(shape):
        step = chunks[dim]
        assert size % step == 0, "fake zarr supports evenly divided shapes only"
        ranges = [prefix + (start,) for prefix in ranges for start in range(0, size, step)]
    return ranges


def _chunk_key(index: tuple[int, ...]) -> str:
    return "/".join(str(i) for i in index)


def _split_values(values: Any, shape: tuple[int, ...], chunks: tuple[int, ...]) -> dict[str, list[float]]:
    """Split nested lists into flat per-chunk row-major payloads."""

    out: dict[str, list[float]] = {}
    for start in _chunk_index_ranges(shape, chunks):
        if len(shape) == 1:
            block = values[start[0] : start[0] + chunks[0]]
            flat = [float(v) for v in block]
        else:
            rows = values[start[0] : start[0] + chunks[0]]
            flat = [float(v) for row in rows for v in row[start[1] : start[1] + chunks[1]]]
        index = tuple(s // c for s, c in zip(start, chunks))
        out[_chunk_key(index)] = flat
    return out


def _assemble_values(
    payloads: dict[str, list[float]], shape: tuple[int, ...], chunks: tuple[int, ...]
) -> Any:
    """Reassemble nested lists from flat per-chunk row-major payloads."""

    if len(shape) == 1:
        out = [0.0] * shape[0]
        for key, flat in payloads.items():
            start = int(key) * chunks[0]
            out[start : start + len(flat)] = flat
        return out
    out = [[0.0] * shape[1] for _ in range(shape[0])]
    for key, flat in payloads.items():
        row_idx, col_idx = (int(part) for part in key.split("/"))
        r0, c0 = row_idx * chunks[0], col_idx * chunks[1]
        width = min(chunks[1], shape[1] - c0)
        for i, value in enumerate(flat):
            out[r0 + i // width][c0 + i % width] = value
    return out


class _FakeAttrs(dict):  # type: ignore[type-arg]
    """Group/array attributes that persist to the node's ``zarr.json`` on write."""

    def __init__(self, node: "_FakeNode", initial: dict[str, Any] | None = None) -> None:
        super().__init__(initial or {})
        self._node = node

    def __setitem__(self, key: str, value: Any) -> None:
        super().__setitem__(key, value)
        self._node._write_metadata()


class _FakeNode:
    """One node (group or array) of a fake Zarr v3 store on disk."""

    def __init__(self, node_dir: Path, is_array: bool = False) -> None:
        self._dir = node_dir
        self._is_array = is_array
        self.attrs: _FakeAttrs = _FakeAttrs(self)

    def _metadata_path(self) -> Path:
        return self._dir / "zarr.json"

    def _write_metadata(self) -> None:
        if self._is_array:
            raise AssertionError("arrays write their own metadata")
        self._dir.mkdir(parents=True, exist_ok=True)
        self._metadata_path().write_text(
            json.dumps(
                {"attributes": dict(self.attrs), "zarr_format": 3, "node_type": "group"},
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    def _child_dirs(self) -> list[str]:
        if not self._dir.is_dir():
            return []
        return sorted(
            p.name for p in self._dir.iterdir() if p.is_dir() and (p / "zarr.json").is_file()
        )


class _FakeArray(_FakeNode):
    """Minimal zarr array stand-in backed by chunk files on disk."""

    def __init__(
        self,
        node_dir: Path,
        *,
        shape: tuple[int, ...],
        chunks: tuple[int, ...],
        dtype: str,
        compressors: list[Any],
    ) -> None:
        super().__init__(node_dir, is_array=True)
        self._shape = tuple(shape)
        self._chunks = tuple(chunks)
        self._dtype = dtype
        self._compressors = list(compressors)
        self._values: Any = None
        self._dir.mkdir(parents=True, exist_ok=True)
        self._write_array_metadata()

    @classmethod
    def _load(cls, node_dir: Path) -> "_FakeArray":
        record = json.loads((node_dir / "zarr.json").read_text(encoding="utf-8"))
        array = cls.__new__(cls)
        _FakeNode.__init__(array, node_dir, is_array=True)
        array._shape = tuple(int(v) for v in record["shape"])
        array._chunks = tuple(
            int(v)
            for v in record["chunk_grid"]["configuration"]["chunk_shape"]
        )
        array._dtype = str(record["data_type"])
        array._compressors = [
            _FakeZstdCodec(
                level=int(codec["configuration"]["level"]),
                checksum=bool(codec["configuration"].get("checksum", False)),
            )
            for codec in record["codecs"]
            if codec.get("name") == "zstd"
        ]
        array.attrs = _FakeAttrs(array, dict(record.get("attributes", {})))
        array._values = None
        return array

    def _write_array_metadata(self) -> None:
        codecs: list[dict[str, Any]] = [
            {"name": "bytes", "configuration": {"endian": "little"}}
        ]
        for codec in self._compressors:
            codecs.append(codec._metadata)
        self._metadata_path().write_text(
            json.dumps(
                {
                    "shape": list(self._shape),
                    "data_type": self._dtype,
                    "chunk_grid": {
                        "name": "regular",
                        "configuration": {"chunk_shape": list(self._chunks)},
                    },
                    "chunk_key_encoding": {
                        "name": "default",
                        "configuration": {"separator": "/"},
                    },
                    "fill_value": 0.0,
                    "codecs": codecs,
                    "attributes": dict(self.attrs),
                    "zarr_format": 3,
                    "node_type": "array",
                    "storage_transformers": [],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    def _write_metadata(self) -> None:
        self._write_array_metadata()

    @property
    def shape(self) -> tuple[int, ...]:
        return self._shape

    @property
    def chunks(self) -> tuple[int, ...]:
        return self._chunks

    @property
    def dtype(self) -> str:
        return self._dtype

    def __setitem__(self, key: Any, values: Any) -> None:
        if key != slice(None):
            raise KeyError("fake zarr arrays support whole-array assignment only")
        self._values = copy.deepcopy(values)
        chunk_dir = self._dir / "c"
        chunk_dir.mkdir(parents=True, exist_ok=True)
        for chunk_key, flat in _split_values(values, self._shape, self._chunks).items():
            payload = zlib.compress(struct.pack(f"<{len(flat)}d", *flat))
            target = chunk_dir / chunk_key
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)

    def __getitem__(self, key: Any) -> Any:
        if key != slice(None):
            raise KeyError("fake zarr arrays support whole-array reads only")
        if self._values is None:
            payloads: dict[str, list[float]] = {}
            chunk_dir = self._dir / "c"
            for path in sorted(p for p in chunk_dir.rglob("*") if p.is_file()):
                raw = zlib.decompress(path.read_bytes())
                flat = list(struct.unpack(f"<{len(raw) // 8}d", raw))
                payloads[path.relative_to(chunk_dir).as_posix()] = flat
            self._values = _assemble_values(payloads, self._shape, self._chunks)
        return copy.deepcopy(self._values)


class _FakeGroup(_FakeNode):
    """Minimal zarr group stand-in backed by a Zarr v3 directory on disk."""

    def __init__(self, node_dir: Path) -> None:
        super().__init__(node_dir, is_array=False)
        if self._metadata_path().is_file():
            record = json.loads(self._metadata_path().read_text(encoding="utf-8"))
            self.attrs = _FakeAttrs(self, dict(record.get("attributes", {})))
        else:
            self._write_metadata()

    def create_group(self, name: str) -> "_FakeGroup":
        child = _FakeGroup(self._dir / name)
        return child

    def create_array(
        self,
        name: str,
        *,
        shape: tuple[int, ...],
        chunks: tuple[int, ...],
        dtype: str,
        compressors: list[Any],
    ) -> _FakeArray:
        return _FakeArray(
            self._dir / name,
            shape=shape,
            chunks=chunks,
            dtype=dtype,
            compressors=compressors,
        )

    def __contains__(self, name: str) -> bool:
        return name in self._child_dirs()

    def __getitem__(self, name: str) -> _FakeGroup | _FakeArray:
        child_dir = self._dir / name
        record = json.loads((child_dir / "zarr.json").read_text(encoding="utf-8"))
        if record.get("node_type") == "array":
            return _FakeArray._load(child_dir)
        return _FakeGroup(child_dir)

    def keys(self) -> list[str]:
        return self._child_dirs()


def _fake_open_group(*, store: str, mode: str) -> _FakeGroup:
    """Minimal ``zarr.open_group`` stand-in over a directory store."""

    store_dir = Path(store)
    if mode == "w":
        if store_dir.exists():
            for child in store_dir.iterdir():
                if child.is_dir():
                    import shutil

                    shutil.rmtree(child)
                else:
                    child.unlink()
        store_dir.mkdir(parents=True, exist_ok=True)
        return _FakeGroup(store_dir)
    if mode == "r":
        if not (store_dir / "zarr.json").is_file():
            raise FileNotFoundError(f"fake zarr store not found: {store_dir}")
        return _FakeGroup(store_dir)
    raise ValueError(f"fake zarr open_group mode is not w/r: {mode!r}")


def _install_fake_zarr(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Install a fake ``zarr`` backed by a real on-disk package directory.

    The fake package directory is written under ``tmp_path`` so the
    module origin is a real, platform-native path. The adapter's
    discovery/import path compares a module origin against the
    discovered parent with ``os.sep``; a placeholder POSIX path
    such as ``"/fake/zarr/__init__.py"`` does not survive Windows
    path normalisation -- on Windows the adapter evicted the fake
    and the re-import of the nonexistent path failed, so
    ``zarr_available()`` was False (the same failure mode as the
    #098 fake-h5py fixture on Windows, PR #99). The ``sys.path``
    snapshot keeps the adapter's path mutation test-local, as in
    the LangGraph fake. A fake ``numcodecs`` module is installed
    alongside so the adapter's informational codec-version
    fallback resolves, mirroring the fake h5py's bundled-version
    attribute.
    """

    pkg_dir = tmp_path / "fake-zarr" / "zarr"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    init_file = pkg_dir / "__init__.py"
    init_file.write_text(
        f'"""Fake zarr package (test-only)."""\n\n__version__ = "{ZARR_VERSION}"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "path", list(sys.path))
    fake = types.ModuleType("zarr")
    fake.__file__ = str(init_file)
    fake.__spec__ = importlib.machinery.ModuleSpec("zarr", loader=None, origin=str(init_file))
    fake.__path__ = [str(pkg_dir)]
    fake.__version__ = ZARR_VERSION
    fake.codecs = types.SimpleNamespace(ZstdCodec=_FakeZstdCodec)  # type: ignore[attr-defined]
    fake.open_group = _fake_open_group  # type: ignore[attr-defined]
    fake_numcodecs = types.ModuleType("numcodecs")
    fake_numcodecs.__version__ = NUMCODECS_VERSION
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "zarr":
            return importlib.machinery.ModuleSpec("zarr", loader=None, origin=str(init_file))
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "zarr", fake)
    monkeypatch.setitem(sys.modules, "numcodecs", fake_numcodecs)
    monkeypatch.delenv("TEXTLAYOUT_ZARR", raising=False)


def test_fake_zarr_execute_passes_gates(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _install_fake_zarr(monkeypatch, tmp_path)
    assert zarr_available() is True
    assert zarr_version() == ZARR_VERSION
    assert numcodecs_version() == NUMCODECS_VERSION
    adapter = ZarrAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["min_s21_db"] == DEPTH_DB
    assert result.extracted_quantities["min_index"] == F0_INDEX
    assert result.extracted_quantities["max_abs_field_diff"] == 0.0
    assert result.extracted_quantities["field_chunk_count"] == 16
    assert result.extracted_quantities["field_compression_ratio"] < 1.0
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
    assessment = adapter.parse(result.artifacts["run"])
    assert assessment.all_gates_pass is True


def test_fake_verify_tolerates_one_ulp_analytic_difference(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Codex P2 (PR #138): verify() must apply the same field
    tolerance as assess_zarr_run.

    The stored values are the exact float64 bytes written on
    the recording platform, but verify() recomputes the analytic
    values on the verifying platform, whose math.sin/math.cos/
    math.log10 can differ by 1 ULP. Shifting the recomputed
    analytic values by one ULP after execution simulates that
    cross-platform case: verify() must still pass, and a 1e-6
    shift must still fail.
    """

    _install_fake_zarr(monkeypatch, tmp_path)
    adapter = ZarrAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake-ulp")
    result = adapter.execute(prepared)
    assert adapter.verify(result) is True

    orig_field = zarr_adapter.analytic_field
    orig_s21 = zarr_adapter.analytic_s21_db

    def _ulp_field() -> tuple[tuple[float, ...], ...]:
        rows = [list(row) for row in orig_field()]
        rows[0][0] = math.nextafter(rows[0][0], math.inf)
        return tuple(tuple(row) for row in rows)

    def _ulp_s21() -> tuple[float, ...]:
        values = list(orig_s21())
        values[0] = math.nextafter(values[0], math.inf)
        return tuple(values)

    monkeypatch.setattr(zarr_adapter, "analytic_field", _ulp_field)
    monkeypatch.setattr(zarr_adapter, "analytic_s21_db", _ulp_s21)
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"

    def _bad_field() -> tuple[tuple[float, ...], ...]:
        rows = [list(row) for row in orig_field()]
        rows[0][0] += 1e-6
        return tuple(tuple(row) for row in rows)

    monkeypatch.setattr(zarr_adapter, "analytic_field", _bad_field)
    monkeypatch.setattr(zarr_adapter, "analytic_s21_db", orig_s21)
    assert adapter.verify(result) is False


def test_fake_zarr_parse_rejects_tampered_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_fake_zarr(monkeypatch, tmp_path)
    adapter = ZarrAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake2")
    result = adapter.execute(prepared)
    record = json.loads(Path(result.artifacts["run"]).read_bytes())
    record["s21_db"] = [v + 1.0 for v in record["s21_db"]]
    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError):
        adapter.parse(tampered)


def test_fake_execute_rejects_absolute_store_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Codex P2 (PR #138): a tampered input JSON pointing store_dir
    # outside the prepared output directory must fail before the
    # mode="w" writer runs, and must not erase the destination.
    _install_fake_zarr(monkeypatch, tmp_path)
    sentinel = tmp_path / "outside.zarr"
    sentinel.mkdir()
    marker = sentinel / "keep-me.txt"
    marker.write_text("do not erase", encoding="utf-8")
    adapter = ZarrAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake3")
    input_path = Path(prepared.artifacts["input"])
    payload = json.loads(input_path.read_bytes())
    payload["store_dir"] = str(sentinel)
    input_path.write_bytes((json.dumps(payload, indent=2) + "\n").encode("utf-8"))
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert marker.read_text(encoding="utf-8") == "do not erase"


def test_fake_execute_rejects_existing_store_destination(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Codex P2 (PR #138): the mode="w" writer must never erase an
    # existing destination, even inside the output directory.
    _install_fake_zarr(monkeypatch, tmp_path)
    out = tmp_path / "fake4"
    adapter = ZarrAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=out)
    existing = out / "zarr_probe.zarr"
    existing.mkdir()
    marker = existing / "keep-me.txt"
    marker.write_text("do not erase", encoding="utf-8")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert marker.read_text(encoding="utf-8") == "do not erase"


# --- Live tests (real pinned zarr 3.4.2; skip when absent) -------------------


@pytest.mark.skipif(not zarr_available(), reason="pinned zarr 3.4.2 not installed")
def test_live_execute_passes_gates(tmp_path: Path) -> None:
    assert zarr_version() == ZARR_VERSION
    assert numcodecs_version() == NUMCODECS_VERSION
    adapter = ZarrAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "live")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.readiness_level == 4
    quantities = result.extracted_quantities
    assert quantities["all_gates_pass"] is True
    assert quantities["min_s21_db"] == DEPTH_DB
    assert quantities["min_index"] == F0_INDEX
    assert quantities["max_rel_s21_error"] <= GATE_MAX_REL_S21_ERROR
    assert quantities["max_abs_field_diff"] == 0.0
    assert quantities["frequencies_match_exact"] is True
    assert quantities["reread_matches_written"] is True
    assert quantities["field_chunk_count"] == 16
    assert quantities["field_compression_ratio"] == REAL_FIELD_COMPRESSION_RATIO
    assert quantities["store_bytes"] == REAL_STORE_BYTES
    assert quantities["store_sha256"] == REAL_STORE_SHA256
    assert quantities["data_sha256"] == REAL_DATA_SHA256
    assert quantities["field_sha256"] == REAL_FIELD_SHA256
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
    assert adapter.parse(result.artifacts["run"]).all_gates_pass is True
    assert adapter.parse(Path(result.artifacts["run"])).min_s21_db == DEPTH_DB


@pytest.mark.skipif(not zarr_available(), reason="pinned zarr 3.4.2 not installed")
def test_live_probe_target_found_with_version() -> None:
    target = next(t for t in load_targets() if t.id == 99)
    probe = probe_target(target, load_probe_specs()[99], import_modules=True)
    assert probe.status == FOUND
    assert probe.version == ZARR_VERSION


@pytest.mark.skipif(not zarr_available(), reason="pinned zarr 3.4.2 not installed")
def test_live_verify_retained_result() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    result = SimulationResult(
        status="executed",
        solver="zarr",
        readiness_level=4,
        reason="retained #099 run",
        artifacts={
            "run": str(RETAINED_RUN),
            "manifest": str(RETAINED_MANIFEST),
            "probe": str(RETAINED_PROBE),
        },
        extracted_quantities={
            "min_s21_db": record["min_s21_db"],
            "max_rel_s21_error": record["max_rel_s21_error"],
            "max_abs_field_diff": record["max_abs_field_diff"],
            "all_gates_pass": True,
            "store_sha256": record["store_sha256"],
            "store_bytes": record["store_bytes"],
            "data_sha256": record["data_sha256"],
            "field_sha256": record["field_sha256"],
        },
    )
    adapter = ZarrAdapter()
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
