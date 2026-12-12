"""QCoDeS typed adapter: absent-tool honesty, sweep probe, reference.

The deterministic tests run without QCoDeS installed: they exercise
the missing-package path, the strict run-record parser on the retained
real sweep output, the independent SQLite re-reader against the
retained real dataset file, and the adapter's execute path behind stub
``qcodes`` packages that implement only the framework surface the
probe uses (``config`` / ``Instrument`` / ``Parameter`` /
``Measurement`` / ``initialise_database`` /
``load_or_create_experiment`` / ``dond``) while writing a real SQLite
dataset file in the observed QCoDeS schema. The live test installs
the real pinned QCoDeS 0.63.0 in an isolated target directory and runs
the adapter against it; it runs only with
TEXTLAYOUT_LAB_MEASUREMENT_LIVE=1 and Python >= 3.12 (QCoDeS 0.63.0
requires Python >= 3.12, so the CI 3.11 runners skip it) and skips
(never fails) when the network, pip, or a probe dependency is
unavailable.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import TypedDict

import pytest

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
from textlayout.solvers.qcodes_adapter import (
    EXPECTED_FREQS_HZ,
    EXPECTED_S21,
    QCODES_ENV_VAR,
    QCODES_VERSION,
    QcodesAdapter,
    assess_qcodes_run,
    discover_qcodes,
    qcodes_available,
    qcodes_version,
    read_dataset_sqlite,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_RUN = ROOT / "docs/progress/evidence/2026-12-07-231228/qcodes_run.json"
RETAINED_DB = ROOT / "docs/progress/evidence/2026-12-07-231228/qcodes_run.db"


def _purge_qcodes_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every imported ``qcodes`` module so discovery re-probes."""

    for name in [
        n
        for n in sys.modules
        if n == "qcodes" or n.startswith("qcodes.")
    ]:
        monkeypatch.delitem(sys.modules, name, raising=False)


def _neutralize_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient QCoDeS discovery surface for hermetic absent tests.

    Never call ``monkeypatch.syspath_prepend`` on the same ``monkeypatch``
    after this: ``setattr`` restores ``sys.path`` in ``undo()`` *before* the
    ``_savesyspath`` snapshot (taken after this replacement) is written back,
    so the combination leaves ``sys.path == [tmp_path]`` for the rest of the
    session and breaks every later lazy import. ``sys.path`` is already
    exactly ``[tmp_path]`` here, so no prepend is needed.
    """

    monkeypatch.delenv(QCODES_ENV_VAR, raising=False)
    monkeypatch.setattr(sys, "path", [str(tmp_path)])
    _purge_qcodes_modules(monkeypatch)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``QcodesAdapter.prepare`` (TypedDict so ``**`` unpacking type-checks under strict mypy)."""

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="QcodesProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_qcodes_is_a_module_probe() -> None:
    spec = load_probe_specs()[23]
    assert spec.modules == ("qcodes",)
    assert spec.env_var == QCODES_ENV_VAR
    assert spec.kind == "python"
    assert not spec.executables


def test_probe_reports_missing_without_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 23)
    probe = probe_target(target, load_probe_specs()[23])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_stub_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    package = tmp_path / "qcodes"
    package.mkdir()
    package.joinpath("__init__.py").write_text(
        f'__version__ = "{QCODES_VERSION}"\n', encoding="utf-8"
    )
    # No syspath_prepend here: _neutralize_discovery already set sys.path to
    # exactly [tmp_path]; prepending the same entry would poison monkeypatch
    # teardown (see its docstring) and break later tests' lazy imports.
    target = next(t for t in load_targets() if t.id == 23)
    probe = probe_target(target, load_probe_specs()[23], import_modules=True)
    assert probe.status == FOUND
    assert probe.version == QCODES_VERSION
    assert probe.path == str(package / "__init__.py")


# --- Adapter shape and absent-package honesty (C1) ---------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = QcodesAdapter()
    assert adapter.name == "qcodes"
    for method in (
        "discover",
        "available",
        "prepare",
        "execute",
        "run",
        "parse",
        "verify",
        "to_evidence",
    ):
        assert callable(getattr(adapter, method))


def test_absent_package_prepare_then_execute_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    assert discover_qcodes() is None
    assert qcodes_available() is False
    adapter = QcodesAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "qcodes"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "qcodes_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_qcodes_version"] == QCODES_VERSION


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = QcodesAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="qcodes", readiness_level=2, reason="no dir"
    )
    result = QcodesAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Strict parsing of the retained real sweep output (C4/C5) ----------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = QcodesAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.run_id == 1
    assert len(assessment.guid) > 0
    assert assessment.is_completed is True
    assert assessment.dond_importable is True
    assert tuple(assessment.freqs_hz) == EXPECTED_FREQS_HZ
    assert tuple(assessment.s21) == EXPECTED_S21
    assert assessment.max_rel_error == pytest.approx(0.0, abs=1e-9)
    assert assessment.n_rows == len(EXPECTED_FREQS_HZ)
    assert assessment.sqlite_matches_api is True
    assert assessment.experiment_match is True


def test_read_retained_dataset_sqlite_matches_truth() -> None:
    sql = read_dataset_sqlite(RETAINED_DB, 1)
    record = json.loads(RETAINED_RUN.read_bytes())
    assert sql["guid"] == record["measured"]["guid"]
    assert sql["result_table"] == "results-1-1"
    assert sql["is_completed"] is True
    assert sql["experiment_name"] == "probe-exp"
    assert sql["experiment_sample"] == "sim-sample"
    assert tuple(sql["freqs_hz"]) == EXPECTED_FREQS_HZ
    assert tuple(sql["s21"]) == EXPECTED_S21


def test_read_dataset_sqlite_uses_runs_own_experiment(tmp_path: Path) -> None:
    """Codex P2 (#134): experiment read via runs.exp_id, not newest row."""

    import shutil

    db = tmp_path / "copy.db"
    shutil.copy(RETAINED_DB, db)
    con = sqlite3.connect(str(db))
    con.execute(
        "INSERT INTO experiments (name, sample_name, run_counter) VALUES (?, ?, 0)",
        ("unrelated-exp", "other-sample"),
    )
    con.commit()
    con.close()
    sql = read_dataset_sqlite(db, 1)
    assert sql["experiment_name"] == "probe-exp"
    assert sql["experiment_sample"] == "sim-sample"


def test_read_dataset_sqlite_with_unknown_run_raises(tmp_path: Path) -> None:
    empty = tmp_path / "empty.db"
    con = sqlite3.connect(str(empty))
    con.execute(
        "CREATE TABLE runs (run_id INTEGER, guid TEXT, result_table_name TEXT, is_completed INTEGER, exp_id INTEGER)"
    )
    con.commit()
    con.close()
    with pytest.raises(ValueError):
        read_dataset_sqlite(empty, 99)


def test_parse_tampered_run_is_a_mismatch_not_a_pass(tmp_path: Path) -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    record["measured"]["s21"][2] = 0.5
    tampered = tmp_path / "qcodes_run.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    assessment = assess_qcodes_run(json.loads(tampered.read_bytes()))
    assert assessment.all_gates_pass is False
    assert assessment.s21[2] == pytest.approx(0.5)


def test_parse_tampered_s21_with_stale_zero_error_is_rejected(
    tmp_path: Path,
) -> None:
    """A tampered |S21| must fail even when its stored error still says 0.0.

    The parser recomputes the max relative error from the recorded
    frequencies and |S21| values and the predeclared analytic
    Lorentzian; trusting the stored residual would let a record with
    |S21| 0.5 at f0 and max_rel_error 0.0 pass.
    """

    record = json.loads(RETAINED_RUN.read_bytes())
    record["measured"]["s21"][2] = 0.5
    record["measured"]["max_rel_error"] = 0.0
    tampered = tmp_path / "qcodes_run.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    assessment = assess_qcodes_run(json.loads(tampered.read_bytes()))
    assert assessment.all_gates_pass is False
    assert assessment.s21[2] == pytest.approx(0.5)
    assert assessment.max_rel_error == pytest.approx(0.5)


def test_verify_rejects_forged_flag_only_result() -> None:
    """Codex P1 (#134): all_gates_pass alone must never mint PHYSICS_VERIFIED."""

    forged = SimulationResult(
        status="executed",
        solver="qcodes",
        readiness_level=4,
        reason="forged",
        extracted_quantities={"all_gates_pass": True},
    )
    adapter = QcodesAdapter()
    assert adapter.verify(forged) is False
    assert adapter.to_evidence(forged)["status"] == "SIMULATION_INVALID"


def test_verify_accepts_retained_artifacts_and_rejects_deleted_db(
    tmp_path: Path,
) -> None:
    """Verify re-reads the retained record + dataset DB by content."""

    from textlayout.simulation.models import target_comparison

    record = json.loads(RETAINED_RUN.read_bytes())
    measured = record["measured"]
    quantities = {
        "run_id": measured["run_id"],
        "guid": measured["guid"],
        "is_completed": measured["is_completed"],
        "dond_importable": measured["dond_importable"],
        "freqs_hz": tuple(measured["freqs_hz"]),
        "s21": tuple(measured["s21"]),
        "max_rel_error": measured["max_rel_error"],
        "n_rows": measured["n_rows"],
        "sqlite_matches_api": measured["sqlite_matches_api"],
        "experiment_match": measured["experiment_match"],
        "all_gates_pass": True,
        "expected_s21": EXPECTED_S21,
        "qcodes_version": record["qcodes_version"],
    }
    result = SimulationResult(
        status="executed",
        solver="qcodes",
        readiness_level=4,
        reason="retained",
        artifacts={"run": str(RETAINED_RUN), "db": str(RETAINED_DB)},
        extracted_quantities=quantities,
        target_comparison=target_comparison(
            measured["s21"][2], EXPECTED_S21[2], 1e-7, "|S21| at f0"
        ),
    )
    adapter = QcodesAdapter()
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"
    missing = SimulationResult(
        status="executed",
        solver="qcodes",
        readiness_level=4,
        reason="retained but db deleted",
        artifacts={"run": str(RETAINED_RUN), "db": str(tmp_path / "gone.db")},
        extracted_quantities=quantities,
        target_comparison=result.target_comparison,
    )
    assert adapter.verify(missing) is False
    assert adapter.to_evidence(missing)["status"] == "SIMULATION_INVALID"


def test_cached_wrong_version_module_does_not_override_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex P2 (#134): a cached qcodes must not shadow the selected install."""

    import types

    _neutralize_discovery(tmp_path, monkeypatch)
    isolated = tmp_path / "isolated"
    package = isolated / "qcodes"
    package.mkdir(parents=True)
    package.joinpath("__init__.py").write_text(
        f'__version__ = "{QCODES_VERSION}"\n', encoding="utf-8"
    )
    monkeypatch.setenv(QCODES_ENV_VAR, str(isolated))
    stale = types.ModuleType("qcodes")
    stale.__version__ = "0.50.0"  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "qcodes", stale)
    assert qcodes_version() == QCODES_VERSION
    assert qcodes_available() is True


def test_relative_override_does_not_purge_selected_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex P2 (#134 r2): relative TEXTLAYOUT_QCODES must not evict itself."""

    _neutralize_discovery(tmp_path, monkeypatch)
    package = tmp_path / "vendor" / "qcodes"
    package.mkdir(parents=True)
    package.joinpath("__init__.py").write_text(
        f'__version__ = "{QCODES_VERSION}"\nconfig = {{"core": {{"db_location": "x"}}}}\n',
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(QCODES_ENV_VAR, "vendor")
    assert qcodes_version() == QCODES_VERSION
    first = sys.modules["qcodes"]
    first.config["core"]["db_location"] = "caller-set"  # type: ignore[attr-defined]
    assert qcodes_version() == QCODES_VERSION
    assert sys.modules["qcodes"] is first
    assert first.config["core"]["db_location"] == "caller-set"  # type: ignore[attr-defined]


def test_parse_string_boolean_is_completed_is_rejected() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    record["measured"]["is_completed"] = "false"
    assessment = assess_qcodes_run(record)
    assert assessment.is_completed is False
    assert assessment.all_gates_pass is False


def test_execute_rejects_nondefault_input(tmp_path: Path) -> None:
    adapter = QcodesAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    payload = json.loads(Path(prepared.artifacts["input"]).read_bytes())
    payload["resonator_q"] = 5000.0
    Path(prepared.artifacts["input"]).write_text(json.dumps(payload), encoding="utf-8")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "fixed smoke case" in result.reason
    assert result.physics_verified is False


def test_parse_truncated_output_raises(tmp_path: Path) -> None:
    truncated = tmp_path / "qcodes_run.json"
    truncated.write_bytes(RETAINED_RUN.read_bytes()[:100])
    with pytest.raises(ValueError):
        QcodesAdapter().parse(truncated)


# --- Execute path behind stub qcodes packages (C4 mechanics) -----------------


_STUB_QCODES_INIT = '''"""Test stub: qcodes package (version + config only)."""

__version__ = "0.63.0"

config = {"core": {"db_location": "~/experiments.db"}}
'''


_STUB_PARAMETERS = '''"""Test stub: qcodes.parameters.Parameter."""


class Parameter:
    """Stand-in for qcodes.parameters.Parameter."""

    def __init__(self, name, instrument, set_cmd=None, get_cmd=None, unit=""):
        self.name = name
        self._instrument = instrument
        self._set_cmd = set_cmd
        self._get_cmd = get_cmd
        self.unit = unit

    @property
    def full_name(self):
        return f"{self._instrument.name}_{self.name}"

    def __call__(self, value=None):
        if value is None:
            if self._get_cmd is None:
                raise RuntimeError(f"Parameter {self.name} has no get_cmd")
            return self._get_cmd()
        if self._set_cmd is None:
            raise RuntimeError(f"Parameter {self.name} has no set_cmd")
        return self._set_cmd(value)
'''


_STUB_INSTRUMENT = '''"""Test stub: qcodes.instrument.Instrument (registry + parameters)."""

from qcodes.parameters import Parameter


class Instrument:
    """Stand-in for qcodes.instrument.Instrument."""

    _registry = {}

    def __init__(self, name):
        if name in self._registry:
            raise ValueError(f"Instrument {name} already exists")
        self.name = name
        self._registry[name] = self

    def add_parameter(self, name, unit="", set_cmd=None, get_cmd=None, **kwargs):
        param = Parameter(name, self, set_cmd=set_cmd, get_cmd=get_cmd, unit=unit)
        setattr(self, name, param)
        return param

    def close(self):
        self._registry.pop(self.name, None)
'''


_STUB_DATASET = '''"""Test stub: qcodes.dataset (Measurement + SQLite dataset file).

Writes a real SQLite file in the observed QCoDeS 0.63 schema subset
(runs / experiments / layouts / results-1-1) so the adapter's
independent sqlite3 re-read is exercised against a real database.
"""

import sqlite3
import uuid


def dond(*args, **kwargs):
    """Stand-in for qcodes.dataset.dond (the N-d sweep entry point)."""

    raise NotImplementedError("stub dond is importable only, never executed")


def initialise_database(journal_mode="WAL", db_path=None):
    from qcodes import config

    path = db_path if db_path is not None else config["core"]["db_location"]
    con = sqlite3.connect(str(path))
    try:
        con.execute(
            "CREATE TABLE IF NOT EXISTS runs (run_id INTEGER, exp_id INTEGER, "
            "name TEXT, result_table_name TEXT, result_counter INTEGER, "
            "run_timestamp TEXT, completed_timestamp TEXT, is_completed INTEGER, "
            "parameters TEXT, guid TEXT, run_description TEXT, snapshot TEXT, "
            "captured_run_id INTEGER, captured_counter INTEGER, parent_datasets TEXT)"
        )
        con.execute(
            "CREATE TABLE IF NOT EXISTS experiments (exp_id INTEGER PRIMARY KEY, name TEXT, "
            "sample_name TEXT, start_time TEXT, end_time TEXT, run_counter INTEGER, "
            "format_string TEXT)"
        )
        con.execute(
            "CREATE TABLE IF NOT EXISTS layouts (layout_id INTEGER, run_id INTEGER, "
            "parameter TEXT, label TEXT, unit TEXT, inferred_from TEXT)"
        )
        con.commit()
    finally:
        con.close()


class _Experiment:
    def __init__(self, exp_id, name, sample_name):
        self.exp_id = exp_id
        self.name = name
        self.sample_name = sample_name


def load_or_create_experiment(name, sample_name):
    from qcodes import config

    path = config["core"]["db_location"]
    con = sqlite3.connect(str(path))
    try:
        row = con.execute(
            "SELECT exp_id FROM experiments WHERE name = ? AND sample_name = ?",
            (name, sample_name),
        ).fetchone()
        if row is None:
            con.execute(
                "INSERT INTO experiments (name, sample_name, run_counter) VALUES (?, ?, 0)",
                (name, sample_name),
            )
            con.commit()
            exp_id = con.execute("SELECT last_insert_rowid()").fetchone()[0]
        else:
            exp_id = row[0]
    finally:
        con.close()
    return _Experiment(exp_id, name, sample_name)


class _DataSet:
    def __init__(self, run_id, guid, db_path):
        self.run_id = run_id
        self.guid = guid
        self._db_path = db_path

    def get_parameter_data(self):
        con = sqlite3.connect(str(self._db_path))
        try:
            rows = con.execute(
                'SELECT "sim_res_frequency", "sim_res_s21_mag" '
                'FROM "results-1-1" ORDER BY id'
            ).fetchall()
        finally:
            con.close()
        return {
            "sim_res_s21_mag": {
                "sim_res_frequency": [r[0] for r in rows],
                "sim_res_s21_mag": [r[1] for r in rows],
            }
        }


class _DataSaver:
    def __init__(self, dataset, db_path):
        self.dataset = dataset
        self._db_path = db_path
        self._rows = []

    def add_result(self, *pairs):
        values = {param.full_name: value for param, value in pairs}
        self._rows.append(values)
        con = sqlite3.connect(str(self._db_path))
        try:
            con.execute(
                'INSERT INTO "results-1-1" ("sim_res_frequency", "sim_res_s21_mag") '
                "VALUES (?, ?)",
                (values["sim_res_frequency"], values["sim_res_s21_mag"]),
            )
            con.commit()
        finally:
            con.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        con = sqlite3.connect(str(self._db_path))
        try:
            con.execute(
                "UPDATE runs SET is_completed = 1 WHERE run_id = ?",
                (self.dataset.run_id,),
            )
            con.commit()
        finally:
            con.close()
        return False


class Measurement:
    """Stand-in for qcodes.dataset.Measurement."""

    def __init__(self, exp=None):
        self.exp = exp
        self._params = []

    def register_parameter(self, param, setpoints=()):
        self._params.append(param)
        return param

    def run(self):
        from qcodes import config

        db_path = config["core"]["db_location"]
        guid = str(uuid.uuid4())
        con = sqlite3.connect(str(db_path))
        try:
            con.execute(
                'CREATE TABLE IF NOT EXISTS "results-1-1" '
                "(id INTEGER PRIMARY KEY, sim_res_frequency REAL, sim_res_s21_mag REAL)"
            )
            con.execute(
                "INSERT INTO runs (run_id, exp_id, result_table_name, is_completed, "
                "parameters, guid) VALUES (1, ?, 'results-1-1', 0, "
                "'sim_res_frequency,sim_res_s21_mag', ?)",
                (self.exp.exp_id if self.exp is not None else 1, guid),
            )
            con.execute(
                "INSERT INTO layouts (run_id, parameter, label, unit, inferred_from) "
                "VALUES (1, 'sim_res_frequency', 'frequency', 'Hz', '')"
            )
            con.execute(
                "INSERT INTO layouts (run_id, parameter, label, unit, inferred_from) "
                "VALUES (1, 'sim_res_s21_mag', 's21_mag', '', '')"
            )
            con.commit()
        finally:
            con.close()
        dataset = _DataSet(1, guid, db_path)
        return _DataSaver(dataset, db_path)
'''


def _stub_qcodes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Install stub ``qcodes`` packages exposing only the probe surface."""

    _neutralize_discovery(tmp_path, monkeypatch)
    package = tmp_path / "qcodes"
    package.mkdir()
    package.joinpath("__init__.py").write_text(_STUB_QCODES_INIT, encoding="utf-8")
    package.joinpath("parameters.py").write_text(
        _STUB_PARAMETERS, encoding="utf-8"
    )
    package.joinpath("instrument.py").write_text(
        _STUB_INSTRUMENT, encoding="utf-8"
    )
    dataset = package / "dataset"
    dataset.mkdir()
    dataset.joinpath("__init__.py").write_text(
        "from qcodes.dataset._core import (Measurement, dond, "
        "initialise_database, load_or_create_experiment)\n",
        encoding="utf-8",
    )
    dataset.joinpath("_core.py").write_text(_STUB_DATASET, encoding="utf-8")
    # No syspath_prepend here: _neutralize_discovery already set sys.path to
    # exactly [tmp_path]; prepending the same entry would poison monkeypatch
    # teardown (see its docstring) and break later tests' lazy imports.


def test_execute_with_stub_qcodes_runs_sweep_against_truth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_qcodes(tmp_path, monkeypatch)
    adapter = QcodesAdapter()
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["run_id"] == 1
    assert len(result.extracted_quantities["guid"]) > 0
    assert result.extracted_quantities["is_completed"] is True
    assert result.extracted_quantities["dond_importable"] is True
    assert tuple(result.extracted_quantities["freqs_hz"]) == EXPECTED_FREQS_HZ
    assert tuple(result.extracted_quantities["s21"]) == EXPECTED_S21
    assert result.extracted_quantities["max_rel_error"] == pytest.approx(
        0.0, abs=1e-9
    )
    assert result.extracted_quantities["n_rows"] == len(EXPECTED_FREQS_HZ)
    assert result.extracted_quantities["sqlite_matches_api"] is True
    assert result.extracted_quantities["experiment_match"] is True
    assert result.return_code == 0
    assert result.target_comparison is not None
    assert result.target_comparison["within_tolerance"] is True
    assert result.readiness_level == 4
    assert result.evidence_stage == "compared"
    db_path = tmp_path / "probe-run" / "qcodes_run.db"
    assert db_path.is_file()
    sql = read_dataset_sqlite(db_path, 1)
    assert tuple(sql["freqs_hz"]) == EXPECTED_FREQS_HZ
    assert tuple(sql["s21"]) == EXPECTED_S21
    assert (tmp_path / "probe-run" / "qcodes_run.json").is_file()
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity"].startswith("qcodes Measurement")
    reparsed = adapter.parse(tmp_path / "probe-run" / "qcodes_run.json")
    assert reparsed.all_gates_pass is True


def test_execute_uses_env_var_isolated_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The TEXTLAYOUT_QCODES path override selects the framework used.

    The stub packages live in an isolated directory that is NOT on
    sys.path; only the env var points at it. The adapter must find the
    install through the env var, import the stub framework from that
    directory, and execute the probe against it.
    """

    _neutralize_discovery(tmp_path, monkeypatch)
    isolated = tmp_path / "isolated"
    package = isolated / "qcodes"
    package.mkdir(parents=True)
    package.joinpath("__init__.py").write_text(_STUB_QCODES_INIT, encoding="utf-8")
    package.joinpath("parameters.py").write_text(
        _STUB_PARAMETERS, encoding="utf-8"
    )
    package.joinpath("instrument.py").write_text(
        _STUB_INSTRUMENT, encoding="utf-8"
    )
    dataset = package / "dataset"
    dataset.mkdir()
    dataset.joinpath("__init__.py").write_text(
        "from qcodes.dataset._core import (Measurement, dond, "
        "initialise_database, load_or_create_experiment)\n",
        encoding="utf-8",
    )
    dataset.joinpath("_core.py").write_text(_STUB_DATASET, encoding="utf-8")
    monkeypatch.setenv(QCODES_ENV_VAR, str(isolated))
    adapter = QcodesAdapter()
    assert adapter.discover() == str(package)
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["dond_importable"] is True
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"


# --- Live execution against the real pinned QCoDeS (C3/C4/C5) ----------------


@pytest.mark.skipif(
    sys.version_info < (3, 12),
    reason="QCoDeS 0.63.0 requires Python >= 3.12; the CI 3.11 runners skip this live test",
)
@pytest.mark.skipif(
    os.environ.get("TEXTLAYOUT_LAB_MEASUREMENT_LIVE", "") != "1",
    reason=(
        "live lab-measurement install test runs only with "
        "TEXTLAYOUT_LAB_MEASUREMENT_LIVE=1; the full recipe is recorded in "
        "docs/integrations/plugins/023-qcodes.json; the real execution "
        "evidence is the local run in "
        "docs/progress/evidence/2026-12-07-231228/"
    ),
)
def test_live_adapter_execution_with_real_qcodes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """Install the pinned QCoDeS 0.63.0 isolated, then run the adapter.

    Skips (never fails) when the network, pip, or a probe dependency is
    unavailable, so an offline runner cannot turn an optional-tool test red.
    """

    target = tmp_path / "site-packages"
    target.mkdir()
    pip_tmp = tmp_path / "pip-tmp"
    pip_tmp.mkdir()
    env = {**os.environ, "TMPDIR": str(pip_tmp)}
    installs = [
        [sys.executable, "-m", "pip", "install", "--target", str(target),
         "qcodes==0.63.0"],
    ]
    for command in installs:
        installed = subprocess.run(
            command, capture_output=True, text=True, timeout=900, check=False, env=env
        )
        if installed.returncode != 0:
            pytest.skip(f"pip install failed; network unavailable? {installed.stderr[-500:]}")
    # The deterministic tests above import stub qcodes modules that stay
    # cached in sys.modules after their monkeypatch teardown, so purge the
    # package tree before importing: prepending the real install directory
    # would not replace the cached stubs, and the live probe would pass
    # against the stubs without exercising the framework.
    _purge_qcodes_modules_after_live()
    request.addfinalizer(_purge_qcodes_modules_after_live)
    monkeypatch.syspath_prepend(str(target))
    try:
        import qcodes  # noqa: F401 - framework required
    except ImportError as exc:
        pytest.skip(f"probe dependency unavailable after install: {exc}")
    assert str(qcodes.__file__).startswith(str(target))
    adapter = QcodesAdapter()
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"


def _purge_qcodes_modules_after_live() -> None:
    for name in [
        n
        for n in sys.modules
        if n == "qcodes" or n.startswith("qcodes.")
    ]:
        sys.modules.pop(name, None)
