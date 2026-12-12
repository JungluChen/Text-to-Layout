"""PyMeasure typed adapter: absent-tool honesty, sweep probe, reference.

The deterministic tests run without PyMeasure installed: they exercise
the missing-package path, the strict run-record parser on the retained
real sweep output, the independent CSV re-reader, and the adapter's
execute path behind stub ``pymeasure`` packages that implement only
the framework surface the probe uses (``Adapter`` /
``Instrument.control`` / ``Instrument.measurement`` /
``FloatParameter`` / ``Procedure`` / ``Results`` / ``Worker``). The
live test installs the real pinned PyMeasure 0.16.0 in an isolated
target directory and runs the adapter against it; it runs only with
TEXTLAYOUT_LAB_MEASUREMENT_LIVE=1 and skips (never fails) when the
network, pip, or a probe dependency is unavailable.
"""

from __future__ import annotations

import json
import os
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
from textlayout.solvers.pymeasure_adapter import (
    EXPECTED_IDN,
    EXPECTED_MEASURED,
    EXPECTED_VOLTAGES,
    PYMEASURE_ENV_VAR,
    PYMEASURE_VERSION,
    SET_READBACK_V,
    PymeasureAdapter,
    assess_pymeasure_run,
    discover_pymeasure,
    pymeasure_available,
    pymeasure_version,
    read_sweep_csv,
)

ROOT = Path(__file__).resolve().parents[2]
RETAINED_RUN = ROOT / "docs/progress/evidence/2026-12-07-224539/pymeasure_run.json"
RETAINED_CSV = ROOT / "docs/progress/evidence/2026-12-07-224539/pymeasure_sweep.csv"


def _purge_pymeasure_modules(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every imported ``pymeasure`` module so discovery re-probes."""

    for name in [
        n
        for n in sys.modules
        if n == "pymeasure" or n.startswith("pymeasure.")
    ]:
        monkeypatch.delitem(sys.modules, name, raising=False)


def _neutralize_discovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every ambient PyMeasure discovery surface for hermetic absent tests.

    Never call ``monkeypatch.syspath_prepend`` on the same ``monkeypatch``
    after this: ``setattr`` restores ``sys.path`` in ``undo()`` *before* the
    ``_savesyspath`` snapshot (taken after this replacement) is written back,
    so the combination leaves ``sys.path == [tmp_path]`` for the rest of the
    session and breaks every later lazy import. ``sys.path`` is already
    exactly ``[tmp_path]`` here, so no prepend is needed.
    """

    monkeypatch.delenv(PYMEASURE_ENV_VAR, raising=False)
    monkeypatch.setattr(sys, "path", [str(tmp_path)])
    _purge_pymeasure_modules(monkeypatch)


class _SpecKwargs(TypedDict):
    """Keyword arguments for ``PymeasureAdapter.prepare`` (TypedDict so ``**`` unpacking type-checks under strict mypy)."""

    spec: LayoutSpec
    geometry: Geometry
    technology: Technology


def _spec_kwargs() -> _SpecKwargs:
    return {
        "spec": LayoutSpec(component="PymeasureProbe", parameters={}),
        "geometry": Geometry(name="probe", polygons=()),
        "technology": Technology(name="generic_2metal", layers={}),
    }


# --- Probe registration (PLUGIN_CONTRACT C2) ---------------------------------


def test_probe_spec_for_pymeasure_is_a_module_probe() -> None:
    spec = load_probe_specs()[27]
    assert spec.modules == ("pymeasure",)
    assert spec.env_var == PYMEASURE_ENV_VAR
    assert spec.kind == "python"
    assert not spec.executables


def test_probe_reports_missing_without_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    target = next(t for t in load_targets() if t.id == 27)
    probe = probe_target(target, load_probe_specs()[27])
    assert probe.status == MISSING
    assert probe.kind == "python"
    assert "not importable" in probe.detail


def test_probe_reports_found_with_stub_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    package = tmp_path / "pymeasure"
    package.mkdir()
    package.joinpath("__init__.py").write_text(
        f'__version__ = "{PYMEASURE_VERSION}"\n', encoding="utf-8"
    )
    # No syspath_prepend here: _neutralize_discovery already set sys.path to
    # exactly [tmp_path]; prepending the same entry would poison monkeypatch
    # teardown (see its docstring) and break later tests' lazy imports.
    target = next(t for t in load_targets() if t.id == 27)
    probe = probe_target(target, load_probe_specs()[27], import_modules=True)
    assert probe.status == FOUND
    assert probe.version == PYMEASURE_VERSION
    assert probe.path == str(package / "__init__.py")


# --- Adapter shape and absent-package honesty (C1) ---------------------------


def test_adapter_satisfies_solver_adapter_shape() -> None:
    adapter = PymeasureAdapter()
    assert adapter.name == "pymeasure"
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
    assert discover_pymeasure() is None
    assert pymeasure_available() is False
    adapter = PymeasureAdapter()
    assert adapter.available() is False
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    assert prepared.solver == "pymeasure"
    assert prepared.readiness_level == 2
    assert prepared.output_dir == tmp_path / "probe-run"
    assert (tmp_path / "probe-run" / "pymeasure_input.json").is_file()
    result = adapter.execute(prepared)
    assert result.status == "skipped"
    assert result.extracted_quantities == {}
    assert result.target_comparison is None
    assert adapter.verify(result) is False
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "SKIPPED_SOLVER_ABSENT"
    assert evidence["required_pymeasure_version"] == PYMEASURE_VERSION


def test_prepare_refuses_existing_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    existing = tmp_path / "existing"
    existing.mkdir()
    marker = existing / "mine"
    marker.write_bytes(b"preserve")
    result = PymeasureAdapter().prepare(**_spec_kwargs(), output_dir=existing)
    assert result.status == "failed"
    assert marker.read_bytes() == b"preserve"


def test_execute_without_output_directory_is_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _neutralize_discovery(tmp_path, monkeypatch)
    orphan = SimulationResult(
        status="prepared", solver="pymeasure", readiness_level=2, reason="no dir"
    )
    result = PymeasureAdapter().execute(orphan)
    assert result.status == "failed"
    assert "no output directory" in result.reason


# --- Strict parsing of the retained real sweep output (C4/C5) ----------------


def test_parse_retained_run_matches_truth() -> None:
    assessment = PymeasureAdapter().parse(RETAINED_RUN)
    assert assessment.all_gates_pass is True
    assert assessment.idn == EXPECTED_IDN
    assert assessment.set_readback_v == pytest.approx(SET_READBACK_V, abs=1e-12)
    assert assessment.set_readback_abs_error == pytest.approx(0.0, abs=1e-12)
    assert tuple(assessment.voltages) == EXPECTED_VOLTAGES
    assert tuple(assessment.measured) == EXPECTED_MEASURED
    assert assessment.max_abs_error == pytest.approx(0.0, abs=1e-9)
    assert assessment.n_rows == len(EXPECTED_VOLTAGES)
    assert assessment.worker_finished is True
    assert assessment.parameters_match is True


def test_read_retained_csv_matches_truth() -> None:
    voltages, measured, parameters = read_sweep_csv(RETAINED_CSV)
    assert tuple(voltages) == EXPECTED_VOLTAGES
    assert tuple(measured) == EXPECTED_MEASURED
    assert parameters["Start voltage"] == pytest.approx(0.0)
    assert parameters["Stop voltage"] == pytest.approx(2.0)
    assert parameters["Step voltage"] == pytest.approx(0.5)


def test_read_csv_with_wrong_header_raises(tmp_path: Path) -> None:
    bad = tmp_path / "sweep.csv"
    bad.write_text(
        "#Procedure: x\n#Data:\nWrong (V),Other (V)\n0.0,0.0\n", encoding="utf-8"
    )
    with pytest.raises(ValueError):
        read_sweep_csv(bad)


def test_parse_tampered_run_is_a_mismatch_not_a_pass(tmp_path: Path) -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    record["measured"]["idn"] = "ACME,OTHER,SN999,9.9"
    tampered = tmp_path / "pymeasure_run.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    assessment = assess_pymeasure_run(json.loads(tampered.read_bytes()))
    assert assessment.all_gates_pass is False
    assert assessment.idn == "ACME,OTHER,SN999,9.9"


def test_parse_tampered_measured_with_stale_zero_error_is_rejected(
    tmp_path: Path,
) -> None:
    """A tampered measured value must fail even when its stored error still says 0.0.

    The parser recomputes the max absolute error from the recorded
    voltages and measured values and the predeclared gain-2 truth;
    trusting the stored residual would let a record with a measured
    9.9 V at 1.0 V set and max_abs_error 0.0 pass.
    """

    record = json.loads(RETAINED_RUN.read_bytes())
    record["measured"]["measured"][2] = 9.9
    record["measured"]["max_abs_error"] = 0.0
    tampered = tmp_path / "pymeasure_run.json"
    tampered.write_text(json.dumps(record), encoding="utf-8")
    assessment = assess_pymeasure_run(json.loads(tampered.read_bytes()))
    assert assessment.all_gates_pass is False
    assert assessment.measured[2] == pytest.approx(9.9)
    assert assessment.max_abs_error == pytest.approx(9.9 - 2.0)


def test_parse_tampered_set_meas_is_rejected() -> None:
    """Codex P2 (#133): set_meas_gain gate recomputed in the parser."""

    record = json.loads(RETAINED_RUN.read_bytes())
    record["measured"]["set_meas_v"] = 999.0
    record["gate_results"]["set_meas_gain"] = False
    record["all_gates_pass"] = False
    assessment = assess_pymeasure_run(record)
    assert assessment.set_meas_v == 999.0
    assert assessment.all_gates_pass is False


def test_parse_tampered_parameters_is_rejected() -> None:
    """Codex P2 (#133): parameters_match recomputed from recorded values."""

    record = json.loads(RETAINED_RUN.read_bytes())
    record["measured"]["parameters"]["Stop voltage"] = 9.0
    assert record["measured"]["parameters_match"] is True
    assessment = assess_pymeasure_run(record)
    assert assessment.parameters_match is False
    assert assessment.all_gates_pass is False


def test_cached_wrong_version_module_does_not_override_selection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Codex P2 (#133): a cached pymeasure must not shadow the selected install."""

    import types

    _neutralize_discovery(tmp_path, monkeypatch)
    isolated = tmp_path / "isolated"
    package = isolated / "pymeasure"
    package.mkdir(parents=True)
    package.joinpath("__init__.py").write_text(
        f'__version__ = "{PYMEASURE_VERSION}"\n', encoding="utf-8"
    )
    monkeypatch.setenv(PYMEASURE_ENV_VAR, str(isolated))
    stale = types.ModuleType("pymeasure")
    stale.__version__ = "0.15.0"  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pymeasure", stale)
    assert pymeasure_version() == PYMEASURE_VERSION
    assert pymeasure_available() is True


def test_parse_string_boolean_worker_finished_is_rejected() -> None:
    record = json.loads(RETAINED_RUN.read_bytes())
    record["measured"]["worker_finished"] = "false"
    assessment = assess_pymeasure_run(record)
    assert assessment.worker_finished is False
    assert assessment.all_gates_pass is False


def test_execute_rejects_nondefault_input(tmp_path: Path) -> None:
    """Codex P2 (#133): only the fixed five-point case may certify."""

    adapter = PymeasureAdapter()
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    payload = json.loads(Path(prepared.artifacts["input"]).read_bytes())
    payload["sweep_step_v"] = 1.0
    payload["expected_voltages"] = [0.0, 1.0, 2.0]
    payload["expected_measured"] = [0.0, 2.0, 4.0]
    Path(prepared.artifacts["input"]).write_text(json.dumps(payload), encoding="utf-8")
    result = adapter.execute(prepared)
    assert result.status == "failed"
    assert "fixed smoke case" in result.reason
    assert result.physics_verified is False


def test_parse_truncated_output_raises(tmp_path: Path) -> None:
    truncated = tmp_path / "pymeasure_run.json"
    truncated.write_bytes(RETAINED_RUN.read_bytes()[:100])
    with pytest.raises(ValueError):
        PymeasureAdapter().parse(truncated)


# --- Execute path behind stub pymeasure packages (C4 mechanics) --------------


_STUB_ADAPTER = '''"""Test stub: pymeasure.adapters.Adapter (write/read dispatch only)."""


class Adapter:
    """Stand-in for pymeasure.adapters.Adapter."""

    def __init__(self):
        pass

    def write(self, command, **kwargs):
        self._write(command, **kwargs)

    def read(self, **kwargs):
        return self._read(**kwargs)
'''


_STUB_INSTRUMENT = '''"""Test stub: pymeasure.instruments.Instrument (control/measurement only)."""


class Instrument:
    """Stand-in for pymeasure.instruments.Instrument."""

    def __init__(self, adapter, name, includeSCPI=None, **kwargs):
        self.adapter = adapter
        self.name = name

    @staticmethod
    def control(get_command, set_command, docs, **kwargs):
        cast = kwargs.get("cast", float)

        def _get(self):
            self.adapter.write(get_command)
            return cast(self.adapter.read())

        def _set(self, value):
            self.adapter.write(set_command % value)

        return property(_get, _set, doc=docs)

    @staticmethod
    def measurement(get_command, docs, cast=float, separator=",", maxsplit=-1, **kwargs):
        def _get(self):
            self.adapter.write(get_command)
            reply = self.adapter.read()
            parts = reply.split(separator, maxsplit) if separator else [reply]
            values = [cast(p) for p in parts]
            return values[0] if len(values) == 1 else values

        return property(_get, doc=docs)
'''


_STUB_EXPERIMENT = '''"""Test stub: pymeasure.experiment (FloatParameter/Procedure/Results)."""

import csv


class FloatParameter:
    """Stand-in for pymeasure.experiment.FloatParameter."""

    def __init__(self, name, units=None, minimum=-1e9, maximum=1e9,
                 decimals=15, step=None, default=None, **kwargs):
        self.name = name
        self.default = default

    def __set_name__(self, owner, attr):
        self.attr = attr

    def __get__(self, obj, objtype=None):
        if obj is None:
            return self
        return obj.__dict__.get(self.attr, self.default)

    def __set__(self, obj, value):
        obj.__dict__[self.attr] = float(value)


class Procedure:
    """Stand-in for pymeasure.experiment.Procedure."""

    DATA_COLUMNS = []

    def emit(self, topic, record):
        results = getattr(self, "_results", None)
        if results is not None:
            results._emit_row(record)

    def startup(self):
        pass

    def execute(self):
        pass

    def shutdown(self):
        pass


class Results:
    """Stand-in for pymeasure.experiment.Results: writes the real CSV shape."""

    def __init__(self, procedure, data_filename):
        self.procedure = procedure
        self.data_filename = data_filename
        self._file = open(data_filename, "w", encoding="utf-8", newline="")
        params = sorted(
            (attr.name, getattr(procedure, attr.attr))
            for attr in vars(type(procedure)).values()
            if isinstance(attr, FloatParameter)
        )
        self._file.write(f"#Procedure: <{type(procedure).__module__}.{type(procedure).__name__}>\\n")
        self._file.write("#Parameters:\\n")
        for name, value in params:
            self._file.write(f"#\\t{name}: {value:g}\\n")
        self._file.write("#Data:\\n")
        self._file.write(",".join(procedure.DATA_COLUMNS) + "\\n")
        self._file.flush()

    def _emit_row(self, record):
        self._file.write(
            ",".join(str(record[c]) for c in self.procedure.DATA_COLUMNS) + "\\n"
        )
        self._file.flush()

    def close(self):
        self._file.close()
'''


_STUB_WORKER = '''"""Test stub: pymeasure.experiment.workers.Worker."""

import threading


class Worker(threading.Thread):
    """Stand-in for pymeasure.experiment.workers.Worker."""

    def __init__(self, results, log_queue=None, log_level=20, port=None):
        super().__init__(daemon=True)
        self.results = results

    def run(self):
        procedure = self.results.procedure
        procedure._results = self.results
        try:
            procedure.startup()
            procedure.execute()
        finally:
            procedure.shutdown()
            self.results.close()

    def join(self, timeout=None):
        super().join(timeout)
'''


def _stub_pymeasure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Install stub ``pymeasure`` packages exposing only the probe surface."""

    _neutralize_discovery(tmp_path, monkeypatch)
    package = tmp_path / "pymeasure"
    package.mkdir()
    package.joinpath("__init__.py").write_text(
        f'__version__ = "{PYMEASURE_VERSION}"\n', encoding="utf-8"
    )
    package.joinpath("adapters.py").write_text(_STUB_ADAPTER, encoding="utf-8")
    package.joinpath("instruments.py").write_text(
        _STUB_INSTRUMENT, encoding="utf-8"
    )
    experiment = package / "experiment"
    experiment.mkdir()
    # The experiment package is split into _core.py (real definitions) and
    # __init__.py (re-export), mirroring the real package layout closely
    # enough for ``from pymeasure.experiment import ...``.
    experiment.joinpath("_core.py").write_text(_STUB_EXPERIMENT, encoding="utf-8")
    experiment.joinpath("__init__.py").write_text(
        "from pymeasure.experiment._core import FloatParameter, Procedure, Results\n",
        encoding="utf-8",
    )
    experiment.joinpath("workers.py").write_text(_STUB_WORKER, encoding="utf-8")
    # No syspath_prepend here: _neutralize_discovery already set sys.path to
    # exactly [tmp_path]; prepending the same entry would poison monkeypatch
    # teardown (see its docstring) and break later tests' lazy imports.


def test_execute_with_stub_pymeasure_runs_sweep_against_truth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_pymeasure(tmp_path, monkeypatch)
    adapter = PymeasureAdapter()
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["idn"] == EXPECTED_IDN
    assert result.extracted_quantities["set_readback_v"] == pytest.approx(
        SET_READBACK_V, abs=1e-12
    )
    assert result.extracted_quantities["set_readback_abs_error"] == pytest.approx(
        0.0, abs=1e-12
    )
    assert result.extracted_quantities["set_meas_v"] == pytest.approx(
        2.0 * SET_READBACK_V, abs=1e-9
    )
    assert tuple(result.extracted_quantities["voltages"]) == EXPECTED_VOLTAGES
    assert tuple(result.extracted_quantities["measured"]) == EXPECTED_MEASURED
    assert result.extracted_quantities["max_abs_error"] == pytest.approx(
        0.0, abs=1e-9
    )
    assert result.extracted_quantities["n_rows"] == len(EXPECTED_VOLTAGES)
    assert result.extracted_quantities["worker_finished"] is True
    assert result.extracted_quantities["parameters_match"] is True
    assert result.return_code == 0
    assert result.target_comparison is not None
    assert result.readiness_level == 4
    assert result.evidence_stage == "compared"
    csv_path = tmp_path / "probe-run" / "pymeasure_sweep.csv"
    assert csv_path.is_file()
    voltages, measured, parameters = read_sweep_csv(csv_path)
    assert tuple(voltages) == EXPECTED_VOLTAGES
    assert tuple(measured) == EXPECTED_MEASURED
    assert (tmp_path / "probe-run" / "pymeasure_run.json").is_file()
    assert adapter.verify(result) is True
    evidence = adapter.to_evidence(result)
    assert evidence["status"] == "PHYSICS_VERIFIED"
    assert evidence["quantity"].startswith("pymeasure Procedure")
    reparsed = adapter.parse(tmp_path / "probe-run" / "pymeasure_run.json")
    assert reparsed.all_gates_pass is True


def test_execute_uses_env_var_isolated_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The TEXTLAYOUT_PYMEASURE path override selects the framework used.

    The stub packages live in an isolated directory that is NOT on
    sys.path; only the env var points at it. The adapter must find the
    install through the env var, import the stub framework from that
    directory, and execute the probe against it.
    """

    _neutralize_discovery(tmp_path, monkeypatch)
    isolated = tmp_path / "isolated"
    package = isolated / "pymeasure"
    package.mkdir(parents=True)
    package.joinpath("__init__.py").write_text(
        f'__version__ = "{PYMEASURE_VERSION}"\n', encoding="utf-8"
    )
    package.joinpath("adapters.py").write_text(_STUB_ADAPTER, encoding="utf-8")
    package.joinpath("instruments.py").write_text(
        _STUB_INSTRUMENT, encoding="utf-8"
    )
    experiment = package / "experiment"
    experiment.mkdir()
    experiment.joinpath("_core.py").write_text(_STUB_EXPERIMENT, encoding="utf-8")
    experiment.joinpath("__init__.py").write_text(
        "from pymeasure.experiment._core import FloatParameter, Procedure, Results\n",
        encoding="utf-8",
    )
    experiment.joinpath("workers.py").write_text(_STUB_WORKER, encoding="utf-8")
    monkeypatch.setenv(PYMEASURE_ENV_VAR, str(isolated))
    adapter = PymeasureAdapter()
    assert adapter.discover() == str(package)
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert result.extracted_quantities["idn"] == EXPECTED_IDN
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"


# --- Live execution against the real pinned PyMeasure (C3/C4/C5) ------------


@pytest.mark.skipif(
    os.environ.get("TEXTLAYOUT_LAB_MEASUREMENT_LIVE", "") != "1",
    reason=(
        "live lab-measurement install test runs only with "
        "TEXTLAYOUT_LAB_MEASUREMENT_LIVE=1; the full recipe is recorded in "
        "docs/integrations/plugins/027-pymeasure.json; the real execution "
        "evidence is the local run in "
        "docs/progress/evidence/2026-12-07-224539/"
    ),
)
def test_live_adapter_execution_with_real_pymeasure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """Install the pinned PyMeasure 0.16.0 isolated, then run the adapter.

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
         "pymeasure==0.16.0"],
    ]
    for command in installs:
        installed = subprocess.run(
            command, capture_output=True, text=True, timeout=900, check=False, env=env
        )
        if installed.returncode != 0:
            pytest.skip(f"pip install failed; network unavailable? {installed.stderr[-500:]}")
    # The deterministic tests above import stub pymeasure modules that stay
    # cached in sys.modules after their monkeypatch teardown, so purge the
    # package tree before importing: prepending the real install directory
    # would not replace the cached stubs, and the live probe would pass
    # against the stubs without exercising the framework.
    _purge_pymeasure_modules_after_live()
    request.addfinalizer(_purge_pymeasure_modules_after_live)
    monkeypatch.syspath_prepend(str(target))
    try:
        import pymeasure  # noqa: F401 - framework required
    except ImportError as exc:
        pytest.skip(f"probe dependency unavailable after install: {exc}")
    assert str(pymeasure.__file__).startswith(str(target))
    adapter = PymeasureAdapter()
    assert adapter.available() is True
    prepared = adapter.prepare(**_spec_kwargs(), output_dir=tmp_path / "probe-run")
    assert prepared.status == "prepared"
    result = adapter.execute(prepared)
    assert result.status == "executed", result.reason
    assert result.extracted_quantities["all_gates_pass"] is True
    assert adapter.verify(result) is True
    assert adapter.to_evidence(result)["status"] == "PHYSICS_VERIFIED"


def _purge_pymeasure_modules_after_live() -> None:
    for name in [
        n
        for n in sys.modules
        if n == "pymeasure" or n.startswith("pymeasure.")
    ]:
        sys.modules.pop(name, None)
