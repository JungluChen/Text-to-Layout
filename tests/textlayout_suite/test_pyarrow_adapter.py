"""pyarrow typed adapter: absent-tool honesty, Parquet round-trip, reference.

The deterministic tests run without pyarrow installed: they exercise
the missing-module path, the analytic Lorentzian notch, the
strict run-record assessment on canned and tampered records, and
the adapter's run path behind a fake ``pyarrow`` module whose
``parquet`` submodule is backed by JSON on disk and whose package
directory is real on disk under ``tmp_path`` (a placeholder path
does not survive Windows path normalisation). The live test runs
the adapter against the real pinned pyarrow 26.0.1; it runs
whenever the pinned package is importable and skips (never fails)
when it is absent -- pyarrow is an optional dependency installed
on demand from the pinned wheel (see
``docs/integrations/plugins/081-pyarrow.json``), and the CI test
job runs ``uv sync --dev`` with no extras, so the live test skips
in CI and runs locally where the pinned package is installed.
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
from textlayout.solvers.pyarrow_adapter import (
    ARROW_CPP_VERSION,
    DEPTH_DB,
    F0_GHZ,
    F0_INDEX,
    FREQUENCIES_GHZ,
    GATE_MAX_ABS_MIN_DB_ERROR,
    GATE_MAX_REL_S21_ERROR,
    N_POINTS,
    PARQUET_FORMAT_VERSION,
    PYARROW_PIN,
    PYARROW_VERSION,
    PYARROW_WHEEL_SHA256,
    Q_VALUE,
    SCHEMA_METADATA,
    PyarrowAdapter,
    PyarrowInput,
    analytic_s21_db,
    arrow_cpp_version,
    assess_pyarrow_run,
    default_input,
    discover_pyarrow,
    gate_results,
    notch_db,
    notch_linear_mag,
    pyarrow_available,
    pyarrow_version,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "docs/progress/evidence/2026-12-07-120628"
RETAINED_RUN = EVIDENCE_DIR / "pyarrow_run.json"
RETAINED_INPUT = EVIDENCE_DIR / "pyarrow_smoke_input.json"
RETAINED_PROBE = EVIDENCE_DIR / "pyarrow_probe.parquet"
RETAINED_REPEAT_RUN = EVIDENCE_DIR / "repeat-pyarrow_run.json"

REAL_FILE_SHA256 = "280fccc9af38b26e6aa921d44cdd3a7c9db35f28483206b71216a0ad35d6b9bd"
REAL_DATA_SHA256 = "134e0100e748eb82b5610833a9cfa73f9b5544a7dd373ba1f2745446f78b8cc7"
REAL_FILE_BYTES = 1694
REAL_MAX_REL_S21_ERROR = 2.775557561562892e-16


def _spec_kwargs() -> dict[str, Any]:
    return {
        "spec": LayoutSpec(component="PyarrowProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


def _canned_run_record() -> dict[str, Any]:
    """A well-formed run record carrying the analytic truth."""

    return {
        "schema": "textlayout.pyarrow-run.v1",
        "pyarrow_version": PYARROW_VERSION,
        "arrow_cpp_version": ARROW_CPP_VERSION,
        "parquet_format_version": PARQUET_FORMAT_VERSION,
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


# --- Analytic model (deterministic, no pyarrow) ------------------------------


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
    assert inputs.pyarrow_version == PYARROW_VERSION
    assert inputs.wheel_sha256 == PYARROW_WHEEL_SHA256
    assert inputs.git_pin == PYARROW_PIN
    assert inputs.f0_ghz == F0_GHZ
    assert inputs.q_value == Q_VALUE
    assert inputs.depth_db == DEPTH_DB
    assert inputs.frequencies_ghz == FREQUENCIES_GHZ


def test_input_rejects_wrong_version() -> None:
    with pytest.raises(ValidationError):
        PyarrowInput(pyarrow_version="25.0.0")


def test_input_rejects_wrong_pin() -> None:
    with pytest.raises(ValidationError):
        PyarrowInput(git_pin="g" * 40)


def test_input_rejects_nondefault_f0() -> None:
    with pytest.raises(ValidationError):
        PyarrowInput(f0_ghz=5.0)


def test_input_rejects_nondefault_q() -> None:
    with pytest.raises(ValidationError):
        PyarrowInput(q_value=5000.0)


def test_input_rejects_nondefault_depth() -> None:
    with pytest.raises(ValidationError):
        PyarrowInput(depth_db=-10.0)


def test_input_rejects_nondefault_frequencies() -> None:
    with pytest.raises(ValidationError):
        PyarrowInput(frequencies_ghz=tuple(5.8 + 0.01 * i for i in range(N_POINTS)))


# --- Run-record assessment (deterministic, no pyarrow) ------------------------


def test_assess_canned_run_passes() -> None:
    assessment = assess_pyarrow_run(_canned_run_record())
    assert assessment.all_gates_pass is True
    assert assessment.min_s21_db == DEPTH_DB
    assert assessment.min_index == F0_INDEX
    assert assessment.max_rel_s21_error == REAL_MAX_REL_S21_ERROR
    assert assessment.file_sha256 == REAL_FILE_SHA256


def test_assess_rejects_wrong_schema() -> None:
    record = _canned_run_record()
    record["schema"] = "textlayout.pyarrow-run.v2"
    with pytest.raises(ValueError):
        assess_pyarrow_run(record)


def test_assess_rejects_wrong_minimum() -> None:
    record = _canned_run_record()
    record["s21_db"] = [v + 1.0 for v in record["s21_db"]]
    with pytest.raises(ValueError):
        assess_pyarrow_run(record)


def test_assess_rejects_wrong_frequencies() -> None:
    record = _canned_run_record()
    record["frequencies_ghz"] = [5.8 + 0.01 * i for i in range(N_POINTS)]
    with pytest.raises(ValueError):
        assess_pyarrow_run(record)


def test_assess_rejects_short_file_sha() -> None:
    record = _canned_run_record()
    record["file_sha256"] = "abcd"
    with pytest.raises(ValueError):
        assess_pyarrow_run(record)


def test_assess_rejects_missing_field() -> None:
    record = _canned_run_record()
    del record["file_sha256"]
    with pytest.raises(ValueError):
        assess_pyarrow_run(record)


def test_gate_results_cover_all_seven_gates() -> None:
    gates = gate_results(
        pyarrow_version=PYARROW_VERSION,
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
        pyarrow_version="25.0.0",
        structure_exact=True,
        frequencies_match_exact=True,
        max_rel_s21_error=REAL_MAX_REL_S21_ERROR,
        min_s21_db=DEPTH_DB,
        min_index=F0_INDEX,
        reread_matches_written=True,
        file_bytes=REAL_FILE_BYTES,
    )
    assert gates["pyarrow_version_is_26.0.1"] is False


# --- Retained evidence files (deterministic JSON; the probe file is live) ----


def test_retained_input_validates() -> None:
    inputs = PyarrowInput.model_validate_json(RETAINED_INPUT.read_bytes())
    assert inputs == default_input()


def test_retained_run_record_assesses_clean() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    assessment = assess_pyarrow_run(record)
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
    comparison = json.loads((EVIDENCE_DIR / "pyarrow-reference-comparison.json").read_bytes())
    assert comparison["reread_frequencies_match_predeclared"] is True
    assert comparison["reread_s21_max_abs_db_diff_vs_analytic"] == 0.0
    assert comparison["reread_min_s21_db"] == DEPTH_DB
    assert comparison["reread_min_index"] == F0_INDEX
    assert comparison["reread_schema_metadata"] == SCHEMA_METADATA
    assert comparison["reread_structure_exact"] is True
    assert comparison["run_record_assessment_all_gates_pass"] is True
    assert comparison["file_sha256_matches_run_record"] is True


def test_retained_negative_controls_all_rejected() -> None:
    controls = json.loads((EVIDENCE_DIR / "pyarrow-negative-controls.json").read_bytes())[
        "controls"
    ]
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


def test_probe_spec_registered_for_81() -> None:
    spec = load_probe_specs()[81]
    assert spec.modules == ("pyarrow",)
    assert spec.executables == ()
    assert spec.env_var is None


def test_probe_target_missing_when_pyarrow_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "pyarrow":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "pyarrow", None)
    target = next(t for t in load_targets() if t.id == 81)
    probe = probe_target(target, load_probe_specs()[81])
    assert probe.status == MISSING


# --- Absent-tool path (deterministic, no pyarrow) -----------------------------


def test_adapter_skips_when_pyarrow_absent(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "pyarrow":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "pyarrow", None)
    monkeypatch.delenv("TEXTLAYOUT_PYARROW", raising=False)
    assert discover_pyarrow() is None
    assert pyarrow_available() is False
    adapter = PyarrowAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "absent")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert "SKIPPED_SOLVER_ABSENT" in result.reason
    assert adapter.to_evidence(result)["status"].name == "SKIPPED_SOLVER_ABSENT"


# --- Fake-pyarrow execute path (deterministic, no real pyarrow) --------------


class _FakeType:
    """Minimal pyarrow type stand-in whose string form is the Arrow name."""

    def __init__(self, name: str) -> None:
        self._name = name

    def __str__(self) -> str:
        return self._name


class _FakeField:
    """Minimal pyarrow field stand-in."""

    def __init__(self, name: str, type_: _FakeType) -> None:
        self.name = name
        self.type = type_


class _FakeSchema:
    """Minimal pyarrow schema stand-in with metadata."""

    def __init__(self, fields: list[_FakeField], metadata: dict[str, str]) -> None:
        self._fields = fields
        self._metadata = metadata

    @property
    def names(self) -> list[str]:
        return [field.name for field in self._fields]

    def field(self, name: str) -> _FakeField:
        return next(field for field in self._fields if field.name == name)

    @property
    def metadata(self) -> dict[str, str]:
        return self._metadata


class _FakeColumn:
    """Minimal pyarrow chunked-array stand-in backed by a plain list."""

    def __init__(self, data: list[float]) -> None:
        self._data = [float(v) for v in data]

    def to_pylist(self) -> list[float]:
        return list(self._data)


class _FakeTable:
    """Minimal pyarrow table stand-in backed by plain dicts."""

    def __init__(self, columns: dict[str, list[float]], schema: _FakeSchema) -> None:
        self._columns = {name: [float(v) for v in data] for name, data in columns.items()}
        self._schema = schema

    @property
    def schema(self) -> _FakeSchema:
        return self._schema

    def column(self, name: str) -> _FakeColumn:
        return _FakeColumn(self._columns[name])

    @property
    def num_rows(self) -> int:
        return len(next(iter(self._columns.values())))


class _FakeParquet:
    """Minimal pyarrow.parquet stand-in persisted as JSON on disk."""

    @staticmethod
    def write_table(table: _FakeTable, path: str) -> None:
        payload = {
            "columns": {name: table.column(name).to_pylist() for name in table.schema.names},
            "metadata": dict(table.schema.metadata),
        }
        Path(path).write_text(json.dumps(payload), encoding="utf-8")

    @staticmethod
    def read_table(path: str) -> _FakeTable:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        fields = [_FakeField(name, _FakeType("double")) for name in payload["columns"]]
        schema = _FakeSchema(fields, dict(payload["metadata"]))
        return _FakeTable(dict(payload["columns"]), schema)

    @staticmethod
    def read_metadata(path: str) -> types.SimpleNamespace:
        del path
        return types.SimpleNamespace(
            created_by="parquet-cpp-arrow version 26.0.1", format_version="2.6"
        )


def _install_fake_pyarrow(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Install a fake ``pyarrow`` backed by a real on-disk package directory.

    The fake package directory is written under ``tmp_path`` so the
    module origin is a real, platform-native path. The adapter's
    discovery/import path compares a module origin against the
    discovered parent with ``os.sep``; a placeholder POSIX path
    such as ``"/fake/pyarrow/__init__.py"`` does not survive Windows
    path normalisation -- on Windows the adapter evicted the fake
    and the re-import of the nonexistent path failed, so
    ``pyarrow_available()`` was False (CI: Windows 3.11/3.12, PR #99;
    the CI test job installs no optional extras, so no real pyarrow
    could stand in). The ``sys.path`` snapshot keeps the adapter's
    path mutation test-local, as in the LangGraph fake. The fake
    ``pyarrow.parquet`` submodule is registered in ``sys.modules``
    alongside the parent, so the adapter's explicit
    ``importlib.import_module("pyarrow.parquet")`` resolves to it.
    """

    pkg_dir = tmp_path / "fake-pyarrow" / "pyarrow"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    init_file = pkg_dir / "__init__.py"
    init_file.write_text(
        f'"""Fake pyarrow package (test-only)."""\n\n__version__ = "{PYARROW_VERSION}"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "path", list(sys.path))
    fake = types.ModuleType("pyarrow")
    fake.__file__ = str(init_file)
    fake.__spec__ = importlib.machinery.ModuleSpec("pyarrow", loader=None, origin=str(init_file))
    fake.__path__ = [str(pkg_dir)]
    fake.__version__ = PYARROW_VERSION
    fake.cpp_version = ARROW_CPP_VERSION
    fake.field = _FakeField  # type: ignore[attr-defined]
    fake.float64 = lambda: _FakeType("double")  # type: ignore[attr-defined]
    fake.schema = _FakeSchema  # type: ignore[attr-defined]
    fake.table = _FakeTable  # type: ignore[attr-defined]
    fake_parquet = types.ModuleType("pyarrow.parquet")
    fake_parquet.__file__ = str(pkg_dir / "parquet.py")
    fake_parquet.__spec__ = importlib.machinery.ModuleSpec(
        "pyarrow.parquet", loader=None, origin=str(pkg_dir / "parquet.py")
    )
    fake_parquet.write_table = _FakeParquet.write_table  # type: ignore[attr-defined]
    fake_parquet.read_table = _FakeParquet.read_table  # type: ignore[attr-defined]
    fake_parquet.read_metadata = _FakeParquet.read_metadata  # type: ignore[attr-defined]
    fake.parquet = fake_parquet  # type: ignore[attr-defined]
    real_find_spec = importlib.util.find_spec

    def _fake_find_spec(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "pyarrow":
            return importlib.machinery.ModuleSpec("pyarrow", loader=None, origin=str(init_file))
        if name == "pyarrow.parquet":
            return importlib.machinery.ModuleSpec(
                "pyarrow.parquet", loader=None, origin=str(pkg_dir / "parquet.py")
            )
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setitem(sys.modules, "pyarrow", fake)
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", fake_parquet)
    monkeypatch.delenv("TEXTLAYOUT_PYARROW", raising=False)


def test_fake_pyarrow_execute_passes_gates(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _install_fake_pyarrow(monkeypatch, tmp_path)
    assert pyarrow_available() is True
    assert pyarrow_version() == PYARROW_VERSION
    assert arrow_cpp_version() == ARROW_CPP_VERSION
    adapter = PyarrowAdapter()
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


def test_fake_pyarrow_parse_rejects_tampered_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_fake_pyarrow(monkeypatch, tmp_path)
    adapter = PyarrowAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake2")
    result = adapter.execute(prepared)
    record = json.loads(Path(result.artifacts["run"]).read_bytes())
    record["s21_db"] = [v + 1.0 for v in record["s21_db"]]
    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    with pytest.raises(ValueError):
        adapter.parse(tampered)


def test_fake_pyarrow_execute_fails_on_tampered_input(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A nondefault probe input fails instead of silently passing.

    The fixed probe executes the predeclared notch from the
    module constants, so an input file edited to another f0
    must not produce a passing run whose hashed input
    describes a different notch (Codex review, PR #128).
    """

    _install_fake_pyarrow(monkeypatch, tmp_path)
    adapter = PyarrowAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "fake3")
    assert prepared.status == "prepared"
    input_path = Path(prepared.artifacts["input"])
    record = json.loads(input_path.read_bytes())
    record["f0_ghz"] = 5.0
    input_path.write_bytes((json.dumps(record, indent=2) + "\n").encode("utf-8"))
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "missing or invalid" in result.reason


# --- Live tests (real pinned pyarrow 26.0.1; skip when absent) ---------------


@pytest.mark.skipif(not pyarrow_available(), reason="pinned pyarrow 26.0.1 not installed")
def test_live_execute_passes_gates(tmp_path: Path) -> None:
    assert pyarrow_version() == PYARROW_VERSION
    assert arrow_cpp_version() == ARROW_CPP_VERSION
    adapter = PyarrowAdapter()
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


@pytest.mark.skipif(not pyarrow_available(), reason="pinned pyarrow 26.0.1 not installed")
def test_live_probe_target_found_with_version() -> None:
    target = next(t for t in load_targets() if t.id == 81)
    probe = probe_target(target, load_probe_specs()[81], import_modules=True)
    assert probe.status == FOUND
    assert probe.version == PYARROW_VERSION


@pytest.mark.skipif(not pyarrow_available(), reason="pinned pyarrow 26.0.1 not installed")
def test_live_verify_retained_result() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    result = SimulationResult(
        status="executed",
        solver="pyarrow",
        readiness_level=4,
        reason="retained #081 run",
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
    adapter = PyarrowAdapter()
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"].name == "PHYSICS_VERIFIED"
