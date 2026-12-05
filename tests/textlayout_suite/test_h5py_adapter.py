"""h5py typed adapter: absent-tool honesty, HDF5 round-trip, reference.

The deterministic tests run without h5py installed: they exercise
the missing-module path, the analytic Lorentzian notch, the
strict run-record assessment on canned and tampered records, and
the adapter's run path behind a fake ``h5py`` module whose
``File`` is backed by JSON on disk and whose package directory
is real on disk under ``tmp_path`` (a placeholder path does not
survive Windows path normalisation). The live test runs the
adapter against the real pinned h5py 3.16.0; it runs whenever
the pinned package is importable and skips (never fails) when
it is absent -- h5py is an optional dependency pinned 3.16.0
in ``uv.lock`` and installed by the ``viz`` extra, and the CI
test job runs ``uv sync --dev`` with no extras, so the live
test skips in CI and runs locally where the pinned package is
installed.
"""

from __future__ import annotations

import hashlib
import importlib.machinery
import importlib.util
import json
import sys
import types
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
from textlayout.solvers.h5py_adapter import (
    DEPTH_DB,
    F0_GHZ,
    F0_INDEX,
    FREQUENCIES_GHZ,
    GATE_MAX_ABS_MIN_DB_ERROR,
    GATE_MAX_REL_S21_ERROR,
    H5PY_PIN,
    H5PY_VERSION,
    H5PY_WHEEL_SHA256,
    N_POINTS,
    Q_VALUE,
    H5pyAdapter,
    H5pyInput,
    analytic_s21_db,
    assess_h5py_run,
    default_input,
    discover_h5py,
    gate_results,
    h5py_available,
    h5py_version,
    hdf5_version,
    notch_db,
    notch_linear_mag,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-05-103917"
RETAINED_RUN = EVIDENCE_DIR / "h5py_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "h5py_smoke_input.json"
RETAINED_PROBE = EVIDENCE_DIR / "h5py_probe.h5"
RETAINED_REPEAT_RUN = EVIDENCE_DIR / "repeat-h5py_run.json"

REAL_FILE_SHA256 = "4792cea10b13499cd18f3e52e03333f05c7819a14e555263ae07f7478d4918b1"
REAL_DATA_SHA256 = "134e0100e748eb82b5610833a9cfa73f9b5544a7dd373ba1f2745446f78b8cc7"
REAL_FILE_BYTES = 8528
REAL_MAX_REL_S21_ERROR = 2.775557561562892e-16


def _spec_kwargs() -> dict[str, Any]:
    return {
        "spec": LayoutSpec(component="H5pyProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _canned_run_record() -> dict[str, Any]:
    """A well-formed run record carrying the analytic truth."""

    return {
        "schema": "textlayout.h5py-run.v1",
        "h5py_version": H5PY_VERSION,
        "hdf5_version": "2.0.0",
        "frequencies_ghz": list(FREQUENCIES_GHZ),
        "s21_db": list(analytic_s21_db()),
        "structure_exact": True,
        "frequencies_match_exact": True,
        "reread_matches_written": True,
        "min_s21_db": DEPTH_DB,
        "min_index": F0_INDEX,
        "max_rel_s21_error": REAL_MAX_REL_S21_ERROR,
        "file_bytes": REAL_FILE_BYTES,
        "file_sha256": REAL_FILE_SHA256,
        "data_sha256": REAL_DATA_SHA256,
        "results": {"solver_success": True, "return_code": 0},
    }


# --- Analytic model (deterministic, no h5py) --------------------------------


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


def test_default_input_validates() -> None:
    inputs = default_input()
    assert inputs.h5py_version == H5PY_VERSION
    assert inputs.wheel_sha256 == H5PY_WHEEL_SHA256
    assert inputs.git_pin == H5PY_PIN
    assert inputs.f0_ghz == F0_GHZ
    assert inputs.q_value == Q_VALUE
    assert inputs.depth_db == DEPTH_DB
    assert inputs.frequencies_ghz == FREQUENCIES_GHZ


def test_input_rejects_wrong_version() -> None:
    with pytest.raises(ValidationError):
        H5pyInput(h5py_version="3.15.0")


def test_input_rejects_wrong_pin() -> None:
    with pytest.raises(ValidationError):
        H5pyInput(git_pin="g" * 40)


# --- Run-record assessment (deterministic, no h5py) --------------------------


def test_assess_canned_run_passes() -> None:
    assessment = assess_h5py_run(_canned_run_record())
    assert assessment.all_gates_pass is True
    assert assessment.min_s21_db == DEPTH_DB
    assert assessment.min_index == F0_INDEX
    assert assessment.max_rel_s21_error == REAL_MAX_REL_S21_ERROR
    assert assessment.file_sha256 == REAL_FILE_SHA256


def test_assess_rejects_wrong_schema() -> None:
    record = _canned_run_record()
    record["schema"] = "textlayout.h5py-run.v2"
    with pytest.raises(ValueError):
        assess_h5py_run(record)


def test_assess_rejects_wrong_minimum() -> None:
    record = _canned_run_record()
    record["s21_db"] = [v + 1.0 for v in record["s21_db"]]
    with pytest.raises(ValueError):
        assess_h5py_run(record)


def test_assess_rejects_wrong_frequencies() -> None:
    record = _canned_run_record()
    record["frequencies_ghz"] = [5.8 + 0.01 * i for i in range(N_POINTS)]
    with pytest.raises(ValueError):
        assess_h5py_run(record)


def test_assess_rejects_short_file_sha() -> None:
    record = _canned_run_record()
    record["file_sha256"] = "abcd"
    with pytest.raises(ValueError):
        assess_h5py_run(record)


def test_assess_rejects_missing_field() -> None:
    record = _canned_run_record()
    del record["file_sha256"]
    with pytest.raises(ValueError):
        assess_h5py_run(record)


def test_gate_results_cover_all_seven_gates() -> None:
    gates = gate_results(
        h5py_version=H5PY_VERSION,
        structure_exact=True,
        frequencies_match_exact=True,
        max_rel_s21_error=REAL_MAX_REL_S21_ERROR,
        min_s21_db=DEPTH_DB,
        min_index=F0_INDEX,
        reread_matches_written=True,
        file_bytes=REAL_FILE_BYTES,
    )
    assert len(gates) == 7
    assert all(gates.values())


def test_gate_results_fail_on_wrong_version() -> None:
    gates = gate_results(
        h5py_version="3.15.0",
        structure_exact=True,
        frequencies_match_exact=True,
        max_rel_s21_error=REAL_MAX_REL_S21_ERROR,
        min_s21_db=DEPTH_DB,
        min_index=F0_INDEX,
        reread_matches_written=True,
        file_bytes=REAL_FILE_BYTES,
    )
    assert gates["h5py_version_is_3.16.0"] is False


# --- Retained evidence files (deterministic JSON; the probe file is live) ----


def test_retained_input_validates() -> None:
    inputs = H5pyInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert inputs == default_input()


def test_retained_run_record_assesses_clean() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    assessment = assess_h5py_run(record)
    assert assessment.all_gates_pass is True
    assert assessment.min_s21_db == DEPTH_DB
    assert assessment.min_index == F0_INDEX
    assert assessment.max_rel_s21_error == REAL_MAX_REL_S21_ERROR
    assert assessment.file_sha256 == REAL_FILE_SHA256
    assert assessment.data_sha256 == REAL_DATA_SHA256
    assert assessment.file_bytes == REAL_FILE_BYTES


def test_retained_repeat_run_matches_canonical() -> None:
    canonical = json.loads(RETAINED_RUN.read_bytes())
    repeat = json.loads(RETAINED_REPEAT_RUN.read_bytes())
    assert repeat["file_sha256"] == canonical["file_sha256"]
    assert repeat["data_sha256"] == canonical["data_sha256"]
    assert repeat["min_s21_db"] == canonical["min_s21_db"]
    assert repeat["max_rel_s21_error"] == canonical["max_rel_s21_error"]


def test_retained_probe_file_hash_and_size() -> None:
    data = RETAINED_PROBE.read_bytes()
    assert len(data) == REAL_FILE_BYTES
    assert hashlib.sha256(data).hexdigest() == REAL_FILE_SHA256


def test_retained_reference_comparison() -> None:
    comparison = json.loads((EVIDENCE_DIR / "h5py-reference-comparison.json").read_bytes())
    assert comparison["reread_frequencies_match_predeclared"] is True
    assert comparison["reread_s21_max_abs_db_diff_vs_analytic"] == 0.0
    assert comparison["reread_min_s21_db"] == DEPTH_DB
    assert comparison["reread_min_index"] == F0_INDEX
    assert comparison["run_record_assessment_all_gates_pass"] is True
    assert comparison["file_sha256_matches_run_record"] is True


def test_retained_negative_controls_all_rejected() -> None:
    controls = json.loads((EVIDENCE_DIR / "h5py-negative-controls.json").read_bytes())["controls"]
    assert set(controls) == {
        "wrong_schema",
        "wrong_min",
        "wrong_frequencies",
        "short_file_sha",
        "missing_field",
        "truncated_json",
    }
    assert all(entry["rejected"] is True for entry in controls.values())


# --- Probe registration ------------------------------------------------------


def test_probe_spec_registered_for_98() -> None:
    spec = load_probe_specs()[98]
    assert spec.modules == ("h5py",)
    assert spec.executables == ()
    assert spec.env_var is None


def test_probe_target_missing_when_h5py_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "h5py":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "h5py", None)
    target = next(t for t in load_targets() if t.id == 98)
    probe = probe_target(target, load_probe_specs()[98])
    assert probe.status == MISSING


# --- Absent-tool path (deterministic, no h5py) -------------------------------


def test_adapter_skips_when_h5py_absent(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "h5py":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "h5py", None)
    monkeypatch.delenv("TEXTLAYOUT_H5PY", raising=False)
    assert discover_h5py() is None
    assert h5py_available() is False
    adapter = H5pyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "absent")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    assert adapter.to_evidence(result)["status"].name == "SKIPPED_SOLVER_ABSENT"


# --- Fake-h5py execute path (deterministic, no real h5py) --------------------


class _FakeDataset:
    """Minimal h5py dataset stand-in backed by a plain list."""

    def __init__(self, data: list[float]) -> None:
        self._data = [float(v) for v in data]

    def __getitem__(self, key: Any) -> list[float]:
        if key == ():
            return list(self._data)
        raise KeyError(key)

    @property
    def dtype(self) -> str:
        return "float64"

    @property
    def shape(self) -> tuple[int, ...]:
        return (len(self._data),)


class _FakeGroup:
    """Minimal h5py group stand-in backed by dicts."""

    def __init__(self, store: dict[str, Any]) -> None:
        self._store = store

    @property
    def attrs(self) -> dict[str, Any]:
        return self._store["attrs"]

    def create_dataset(
        self, name: str, data: list[float], dtype: str = "f8", track_times: bool = False
    ) -> _FakeDataset:
        del dtype, track_times
        self._store["datasets"][name] = {"data": [float(v) for v in data]}
        return _FakeDataset(self._store["datasets"][name]["data"])

    def __contains__(self, name: str) -> bool:
        return name in self._store["datasets"]

    def __getitem__(self, name: str) -> _FakeDataset:
        return _FakeDataset(self._store["datasets"][name]["data"])

    def keys(self) -> list[str]:
        return list(self._store["datasets"])


class _FakeFile:
    """Minimal h5py.File stand-in persisted as JSON on disk."""

    def __init__(self, path: str, mode: str) -> None:
        self._path = Path(path)
        self._mode = mode
        if mode == "r":
            self._root = json.loads(self._path.read_text(encoding="utf-8"))
        else:
            self._root: dict[str, Any] = {"attrs": {}, "groups": {}}

    @property
    def attrs(self) -> dict[str, Any]:
        return self._root["attrs"]

    def create_group(self, name: str, track_times: bool = False) -> _FakeGroup:
        del track_times
        self._root["groups"][name] = {"attrs": {}, "datasets": {}}
        return _FakeGroup(self._root["groups"][name])

    def __contains__(self, name: str) -> bool:
        return name in self._root["groups"]

    def __getitem__(self, name: str) -> _FakeGroup:
        return _FakeGroup(self._root["groups"][name])

    def keys(self) -> list[str]:
        return list(self._root["groups"])

    def __enter__(self) -> _FakeFile:
        return self

    def __exit__(self, *exc: Any) -> bool:
        if self._mode == "w":
            self._path.write_text(json.dumps(self._root), encoding="utf-8")
        return False


def _install_fake_h5py(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Install a fake ``h5py`` backed by a real on-disk package directory.

    The fake package directory is written under ``tmp_path`` so the
    module origin is a real, platform-native path. The adapter's
    discovery/import path compares a module origin against the
    discovered parent with ``os.sep``; a placeholder POSIX path
    such as ``"/fake/h5py/__init__.py"`` does not survive Windows
    path normalisation -- on Windows the adapter evicted the fake
    and the re-import of the nonexistent path failed, so
    ``h5py_available()`` was False (CI: Windows 3.11/3.12, PR #99;
    the CI test job installs no optional extras, so no real h5py
    could stand in). The ``sys.path`` snapshot keeps the adapter's
    path mutation test-local, as in the LangGraph fake.
    """

    pkg_dir = tmp_path / "fake-h5py" / "h5py"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    init_file = pkg_dir / "__init__.py"
    init_file.write_text(
        f'"""Fake h5py package (test-only)."""\n\n__version__ = "{H5PY_VERSION}"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "path", list(sys.path))
    fake = types.ModuleType("h5py")
    fake.__file__ = str(init_file)
    fake.__spec__ = importlib.machinery.ModuleSpec("h5py", loader=None, origin=str(init_file))
    fake.__path__ = [str(pkg_dir)]
    fake.__version__ = H5PY_VERSION
    fake.version = types.SimpleNamespace(hdf5_version="2.0.0")
    fake.File = _FakeFile  # type: ignore[attr-defined]
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "h5py":
            return importlib.machinery.ModuleSpec("h5py", loader=None, origin=str(init_file))
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "h5py", fake)
    monkeypatch.delenv("TEXTLAYOUT_H5PY", raising=False)


def test_fake_h5py_execute_passes_gates(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _install_fake_h5py(monkeypatch, tmp_path)
    assert h5py_available() is True
    assert h5py_version() == H5PY_VERSION
    assert hdf5_version() == "2.0.0"
    adapter = H5pyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake")
    result = adapter.execute(prepared)
    assert result.status == "executed"
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["min_s21_db"] == DEPTH_DB
    assert result.extracted_quantities["min_index"] == F0_INDEX
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
    assessment = adapter.parse(result.artifacts["run"])
    assert assessment.all_gates_pass is True


def test_fake_h5py_parse_rejects_tampered_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_fake_h5py(monkeypatch, tmp_path)
    adapter = H5pyAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake2")
    result = adapter.execute(prepared)
    record = json.loads(Path(result.artifacts["run"]).read_bytes())
    record["s21_db"] = [v + 1.0 for v in record["s21_db"]]
    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError):
        adapter.parse(tampered)


# --- Live tests (real pinned h5py 3.16.0; skip when absent) -------------------


@pytest.mark.skipif(not h5py_available(), reason="pinned h5py 3.16.0 not installed")
def test_live_execute_passes_gates(tmp_path: Path) -> None:
    assert h5py_version() == H5PY_VERSION
    assert hdf5_version() == "2.0.0"
    adapter = H5pyAdapter()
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
    assert quantities["frequencies_match_exact"] is True
    assert quantities["reread_matches_written"] is True
    assert quantities["file_bytes"] == REAL_FILE_BYTES
    assert quantities["file_sha256"] == REAL_FILE_SHA256
    assert quantities["data_sha256"] == REAL_DATA_SHA256
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
    assert adapter.parse(result.artifacts["run"]).all_gates_pass is True
    assert adapter.parse(Path(result.artifacts["run"])).min_s21_db == DEPTH_DB


@pytest.mark.skipif(not h5py_available(), reason="pinned h5py 3.16.0 not installed")
def test_live_probe_target_found_with_version() -> None:
    target = next(t for t in load_targets() if t.id == 98)
    probe = probe_target(target, load_probe_specs()[98], import_modules=True)
    assert probe.status == FOUND
    assert probe.version == H5PY_VERSION


@pytest.mark.skipif(not h5py_available(), reason="pinned h5py 3.16.0 not installed")
def test_live_verify_retained_result() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    result = SimulationResult(
        status="executed",
        solver="h5py",
        readiness_level=4,
        reason="retained #098 run",
        artifacts={"run": str(RETAINED_RUN), "probe": str(RETAINED_PROBE)},
        extracted_quantities={
            "min_s21_db": record["min_s21_db"],
            "max_rel_s21_error": record["max_rel_s21_error"],
            "all_gates_pass": True,
            "file_sha256": record["file_sha256"],
            "file_bytes": record["file_bytes"],
            "data_sha256": record["data_sha256"],
        },
    )
    adapter = H5pyAdapter()
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
