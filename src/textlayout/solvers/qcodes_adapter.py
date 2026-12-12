"""Typed QCoDeS adapter: dataset / Measurement sweep probe.

QCoDeS is the measurement framework for quantum-device experiments:
an ``Instrument`` exposes typed ``Parameter`` objects, a
``Measurement`` registers setpoints and measured parameters, and the
run is recorded through a datasaver into a SQLite dataset database
that can be re-read later. The bounded scope is the one hardware-free
numeric surface the framework exposes that can be executed and
checked against a source-anchored reference: a fixed five-point
resonator |S21| sweep (6.0 GHz +/- 600/300/0 kHz) against a
deterministic simulated resonator whose |S21| is the exact Lorentzian
``1 / (1 + x**2)`` with ``x = (f - f0) / (f0 / 2Q)``, f0 = 6.0 GHz,
Q = 10000. The dataset is read back twice — once through QCoDeS's
own ``get_parameter_data()`` and once through a direct ``sqlite3``
read of the dataset file's ``runs`` / results tables — and every value
is compared against the analytic Lorentzian; the parser recomputes
the error from the recorded values, never trusting a stored
residual. No GUI, live plot, ``do_nd`` sweep execution, or physical
instrument is covered; the N-d sweep entry point ``dond`` is only
checked importable (in 0.63 it lives in the ``qcodes.dataset.dond.do_nd``
submodule — the old ``qcodes.dataset.dond.dond`` path is now a package —
and the public import is ``from qcodes.dataset import dond``; importing
``do_nd`` from ``qcodes.dataset.dond`` yields the submodule, not the
callable, so the gate checks the callable ``dond``).
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import math
import os
import re
import sqlite3
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus, QuantityEvidence
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact

QCODES_SOURCE = "https://github.com/microsoft/Qcodes"
QCODES_VERSION = "0.63.0"
QCODES_LICENSE = "MIT"
QCODES_ENV_VAR = "TEXTLAYOUT_QCODES"
QCODES_CACHE_DIRNAME = "textlayout-qcodes"

#: Fixed smoke case (simulated resonator behaviour, predeclared).
RESONATOR_F0_HZ = 6.0e9
RESONATOR_Q = 10000.0
SWEEP_OFFSETS_HZ = (-600e3, -300e3, 0.0, 300e3, 600e3)
EXPECTED_FREQS_HZ = tuple(RESONATOR_F0_HZ + d for d in SWEEP_OFFSETS_HZ)
EXPERIMENT_NAME = "probe-exp"
EXPERIMENT_SAMPLE = "sim-sample"
INSTRUMENT_NAME = "sim_res"

#: Acceptance gates.
GATE_S21_REL = 1e-9
GATE_FREQ_ABS_HZ = 1.0

_RESULT_TABLE_RE = re.compile(r"^results-\d+-\d+$")


def analytic_s21_mag(f_hz: float) -> float:
    """Exact Lorentzian |S21| of the simulated resonator at ``f_hz``."""

    x = (f_hz - RESONATOR_F0_HZ) / (RESONATOR_F0_HZ / (2.0 * RESONATOR_Q))
    return 1.0 / (1.0 + x * x)


EXPECTED_S21 = tuple(analytic_s21_mag(f) for f in EXPECTED_FREQS_HZ)


class QcodesInput(BaseModel):
    """Explicit inputs for the fixed QCoDeS sweep smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    resonator_f0_hz: float = Field(default=RESONATOR_F0_HZ, gt=0)
    resonator_q: float = Field(default=RESONATOR_Q, gt=0)
    sweep_freqs_hz: tuple[float, ...] = EXPECTED_FREQS_HZ
    expected_s21: tuple[float, ...] = EXPECTED_S21
    experiment_name: str = EXPERIMENT_NAME
    experiment_sample: str = EXPERIMENT_SAMPLE
    instrument_name: str = INSTRUMENT_NAME


class QcodesRunAssessment(BaseModel):
    """Strict reading of a ``qcodes_run.json`` produced by this adapter."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(validation_alias="schema", pattern=r"^textlayout\.qcodes-run\.v1$")
    run_id: int
    qcodes_version: str | None
    guid: str
    is_completed: bool
    dond_importable: bool
    freqs_hz: tuple[float, ...]
    s21: tuple[float, ...]
    max_rel_error: float
    n_rows: int
    sqlite_matches_api: bool
    experiment_match: bool
    all_gates_pass: bool


def default_input() -> QcodesInput:
    """The one predeclared smoke case."""

    return QcodesInput()


def _discovered_import_root(explicit: str | None = None) -> str | None:
    """Import root of the discovered QCoDeS installation, or None."""

    package = discover_qcodes(explicit)
    if package is None:
        return None
    # Resolve: a relative override (e.g. TEXTLAYOUT_QCODES=vendor)
    # must compare equal to imported modules' absolute __file__
    # origins, or the purge below would evict even the selected
    # installation on every check (Codex P2, PR #134).
    return str(Path(package).parent.resolve())


def _use_discovered(explicit: str | None = None) -> None:
    """Select the discovered installation for import.

    Discovery (explicit path or ``TEXTLAYOUT_QCODES``) selects the
    installation; without this, the version check and the execution
    below would import ``qcodes`` from whatever the ambient interpreter
    already sees, ignoring the advertised override and possibly
    checking a different installation than the one found. The root is
    put first on ``sys.path`` and cached ``qcodes`` modules from any
    other installation are purged, because ``sys.path`` ordering
    cannot override ``sys.modules``: an already-imported ambient
    copy would otherwise shadow the selected installation in both
    the version check and execution.
    """

    root = _discovered_import_root(explicit)
    if root is None:
        return
    while root in sys.path:
        sys.path.remove(root)
    sys.path.insert(0, root)
    prefix = root + os.sep
    for name in list(sys.modules):
        if name != "qcodes" and not name.startswith("qcodes."):
            continue
        module = sys.modules.get(name)
        origin = getattr(module, "__file__", None)
        if origin is None:
            spec = getattr(module, "__spec__", None)
            origin = getattr(spec, "origin", None) if spec is not None else None
        if origin is None or not str(Path(origin).resolve()).startswith(prefix):
            del sys.modules[name]


def qcodes_version(explicit: str | None = None) -> str | None:
    """Top-level ``qcodes.__version__`` (light import: version only).

    The discovered installation (explicit path or ``TEXTLAYOUT_QCODES``)
    is put first on ``sys.path`` before importing, so the version checked
    is the version of the installation discovery selected.
    """

    _use_discovered(explicit)
    try:
        module = importlib.import_module("qcodes")
    except Exception:
        return None
    version = getattr(module, "__version__", None)
    return str(version) if isinstance(version, str) else None


def discover_qcodes(explicit: str | None = None) -> str | None:
    """Return the installed ``qcodes`` package directory, or None.

    Order: explicit path, ``TEXTLAYOUT_QCODES``, then the importable
    ``qcodes`` module. Discovery never installs, downloads, or
    executes any QCoDeS workload.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(QCODES_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        package = candidate / "qcodes" if candidate.name != "qcodes" else candidate
        if (package / "__init__.py").is_file():
            return str(package)
        if candidate.is_dir() and (candidate / "__init__.py").is_file():
            return str(candidate)
    try:
        spec = importlib.util.find_spec("qcodes")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def qcodes_available(explicit: str | None = None) -> bool:
    """True only when the pinned QCoDeS 0.63.0 package is discoverable."""

    if discover_qcodes(explicit) is None:
        return False
    return qcodes_version(explicit) == QCODES_VERSION


def read_dataset_sqlite(db_path: Path, run_id: int) -> dict[str, Any]:
    """Independently re-read a QCoDeS dataset file with plain ``sqlite3``.

    Reads the ``runs`` row for ``run_id`` (guid, result table name,
    completion flag) and the per-run results table (setpoint and
    measured columns, ordered by row id). No QCoDeS code is involved.
    """

    con = sqlite3.connect(str(db_path))
    try:
        row = con.execute(
            "SELECT guid, result_table_name, is_completed, exp_id FROM runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"No run {run_id} in QCoDeS dataset {db_path}")
        guid, result_table, is_completed, exp_id = row
        if not isinstance(result_table, str) or not _RESULT_TABLE_RE.match(result_table):
            raise ValueError(f"Unexpected QCoDeS result table name: {result_table!r}")
        # The experiment of THIS run (runs.exp_id), not the newest
        # experiment in the file: unrelated later experiments must
        # neither mask a wrong-experiment run nor reject a valid one
        # (Codex P2, PR #134).
        exp = con.execute(
            "SELECT name, sample_name FROM experiments WHERE exp_id = ?",
            (exp_id,),
        ).fetchone()
        cols = [c[1] for c in con.execute(f'PRAGMA table_info("{result_table}")')]
        freq_col = f"{INSTRUMENT_NAME}_frequency"
        s21_col = f"{INSTRUMENT_NAME}_s21_mag"
        if freq_col not in cols or s21_col not in cols:
            raise ValueError(
                f"QCoDeS result table {result_table} lacks {freq_col}/{s21_col}: {cols}"
            )
        rows = con.execute(
            f'SELECT "{freq_col}", "{s21_col}" FROM "{result_table}" ORDER BY id'
        ).fetchall()
    finally:
        con.close()
    return {
        "guid": guid,
        "result_table": result_table,
        "is_completed": bool(is_completed),
        "experiment_name": exp[0] if exp else None,
        "experiment_sample": exp[1] if exp else None,
        "freqs_hz": [float(r[0]) for r in rows],
        "s21": [float(r[1]) for r in rows],
    }


def assess_qcodes_run(run: dict[str, Any]) -> QcodesRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded values, never
    trusted from the record's own ``all_gates_pass`` flag or stored
    residuals, so a tampered record cannot pass by editing a flag or
    a residual.
    """

    try:
        measured = run["measured"]
        freqs = tuple(float(v) for v in measured["freqs_hz"])
        s21 = tuple(float(v) for v in measured["s21"])
        # Recompute the errors from the recorded values and the
        # predeclared analytic truth; never trust the record's stored
        # residual.
        max_rel_error = max(
            abs(m - analytic_s21_mag(f)) / analytic_s21_mag(f)
            for f, m in zip(freqs, s21, strict=True)
        )
        max_freq_abs_error = max(
            abs(f - e) for f, e in zip(freqs, EXPECTED_FREQS_HZ, strict=True)
        )
        recorded_version = run.get("qcodes_version")
        all_pass = (
            recorded_version == QCODES_VERSION
            and int(measured["run_id"]) == 1
            and isinstance(measured["guid"], str)
            and len(measured["guid"]) > 0
            and measured["is_completed"] is True
            and measured["dond_importable"] is True
            and freqs == EXPECTED_FREQS_HZ
            and max_freq_abs_error <= GATE_FREQ_ABS_HZ
            and s21 == EXPECTED_S21
            and max_rel_error <= GATE_S21_REL
            and int(measured["n_rows"]) == len(freqs) == len(EXPECTED_FREQS_HZ)
            and measured["sqlite_matches_api"] is True
            and measured["experiment_match"] is True
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"QCoDeS run record is missing required fields: {exc}") from exc
    return QcodesRunAssessment(
        record_schema=run["schema"],
        run_id=int(measured["run_id"]),
        qcodes_version=(
            recorded_version if isinstance(recorded_version, str) else None
        ),
        guid=str(measured["guid"]),
        is_completed=measured["is_completed"] is True,
        dond_importable=measured["dond_importable"] is True,
        freqs_hz=freqs,
        s21=s21,
        max_rel_error=max_rel_error,
        n_rows=int(measured["n_rows"]),
        sqlite_matches_api=measured["sqlite_matches_api"] is True,
        experiment_match=measured["experiment_match"] is True,
        all_gates_pass=all_pass,
    )



def _validated_quantity_evidence(result: SimulationResult) -> QuantityEvidence | None:
    """Validate an executed result from its own data; never trust the cached flag.

    Returns the shared-contract :class:`QuantityEvidence` for the
    |S21| value at f0 when -- and only when -- the result's own
    numbers pass every acceptance gate and the retained outputs
    exist, are non-empty, and re-validate by content: the retained
    run record is re-judged by :func:`assess_qcodes_run` (which
    recomputes from the recorded frequencies and S21 values), and
    the retained dataset database is re-read with plain ``sqlite3``
    and must reproduce the claimed guid, frequencies, and S21
    values. A result with missing/deleted artifacts, tampered
    quantities, or a forged ``all_gates_pass`` flag returns None:
    the flag alone can never mint ``PHYSICS_VERIFIED``.
    """

    if result.solver != "qcodes" or result.status != "executed":
        return None
    quantities = result.extracted_quantities
    if quantities.get("all_gates_pass") is not True:
        return None
    if quantities.get("qcodes_version") != QCODES_VERSION:
        return None
    for flag in ("is_completed", "dond_importable", "sqlite_matches_api", "experiment_match"):
        if quantities.get(flag) is not True:
            return None
    try:
        freqs = tuple(float(v) for v in quantities["freqs_hz"])
        s21 = tuple(float(v) for v in quantities["s21"])
    except (KeyError, TypeError, ValueError):
        return None
    if freqs != EXPECTED_FREQS_HZ or len(s21) != len(EXPECTED_S21):
        return None
    if not all(math.isfinite(v) for v in (*freqs, *s21)):
        return None
    max_rel_error = max(
        abs(m - analytic_s21_mag(f)) / analytic_s21_mag(f)
        for f, m in zip(freqs, s21, strict=True)
    )
    if max_rel_error > GATE_S21_REL:
        return None
    comparison = result.target_comparison
    if comparison is None or comparison.get("within_tolerance") is not True:
        return None
    output_files: list[str] = []
    for key in ("run", "db"):
        path = result.artifacts.get(key)
        if not isinstance(path, str) or not path:
            return None
        output_files.append(path)
    try:
        run_record = json.loads(Path(output_files[0]).read_bytes())
        if not isinstance(run_record, dict):
            return None
        assessment = assess_qcodes_run(run_record)
        if not assessment.all_gates_pass:
            return None
        if assessment.freqs_hz != freqs or assessment.s21 != s21:
            return None
        if assessment.guid != quantities.get("guid"):
            return None
        sql = read_dataset_sqlite(Path(output_files[1]), assessment.run_id)
        if sql["guid"] != assessment.guid or sql["is_completed"] is not True:
            return None
        if tuple(sql["freqs_hz"]) != freqs or tuple(sql["s21"]) != s21:
            return None
        if sql["experiment_name"] != EXPERIMENT_NAME:
            return None
        if sql["experiment_sample"] != EXPERIMENT_SAMPLE:
            return None
        return QuantityEvidence(
            quantity="qcodes Measurement/datasaver Lorentzian |S21| at f0 vs analytic 1.0",
            target_value=EXPECTED_S21[2],
            target_unit="",
            extracted_value=s21[2],
            extracted_unit="",
            error_percent=max_rel_error * 100.0,
            tolerance_percent=GATE_S21_REL * 100.0,
            status=EvidenceStatus.PHYSICS_VERIFIED,
            solver=f"qcodes {QCODES_VERSION}",
            parser="textlayout.solvers.qcodes_adapter.QcodesAdapter.parse",
            output_files=output_files,
        )
    except Exception:  # noqa: BLE001 - any contract rejection invalidates the claim
        return None


@dataclass(frozen=True, slots=True)
class QcodesAdapter:
    """Fixed-probe QCoDeS adapter satisfying ``SolverAdapter``."""

    name: str = "qcodes"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_qcodes(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return qcodes_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed QCoDeS sweep-case inputs; no run is started here.

        ``spec``/``geometry``/``technology`` are accepted for protocol
        conformance only: the bounded scope is one fixed probe, so they do
        not alter the prepared inputs. ``output_dir`` must not exist yet;
        the preparation contract never reuses an existing directory.
        """

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            return SimulationResult(
                status="failed",
                solver="qcodes",
                readiness_level=0,
                reason=f"QCoDeS probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="qcodes",
                readiness_level=0,
                reason=f"QCoDeS probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        payload = out / "qcodes_input.json"
        payload.write_text(
            default_input().model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        return SimulationResult(
            status="prepared",
            solver="qcodes",
            readiness_level=2,
            reason="QCoDeS sweep probe inputs prepared; no run started.",
            output_dir=out,
            artifacts={"input": str(payload)},
            warnings=(
                "Prepared inputs are not solver evidence.",
                "Runtime identity is NOT_VERIFIED until execution.",
            ),
        )

    def execute(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        """Run the sweep: Measurement/datasaver into a dataset DB, then re-read twice."""

        _ = (executable, timeout_seconds)
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="qcodes",
                readiness_level=prepared.readiness_level,
                reason="Prepared QCoDeS run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = QcodesInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="qcodes",
                readiness_level=prepared.readiness_level,
                reason=f"QCoDeS probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if inputs != default_input():
            # Fixed probe: a prepared input that changes any
            # predeclared value is rejected before execution, so
            # execution can never certify a different case than
            # parse()/evidence claim (Codex P2, PR #133 class).
            return SimulationResult(
                status="failed",
                solver="qcodes",
                readiness_level=prepared.readiness_level,
                reason=(
                    "QCoDeS probe input is not the fixed smoke case; "
                    "only the fixed case is supported."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="qcodes",
                readiness_level=prepared.readiness_level,
                reason=(
                    "QCoDeS 0.63.0 is not installed; returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # Select the discovered installation (explicit path or
        # TEXTLAYOUT_QCODES) for the framework import, so the sweep
        # runs through the installation discovery found.
        _use_discovered()
        try:
            from qcodes import config as qcodes_config
            from qcodes.dataset import (
                Measurement,
                dond,
                initialise_database,
                load_or_create_experiment,
            )
            from qcodes.instrument import Instrument
        except ImportError as exc:
            return SimulationResult(
                status="skipped",
                solver="qcodes",
                readiness_level=prepared.readiness_level,
                reason=(
                    "QCoDeS framework is not importable "
                    f"({type(exc).__name__}: {exc}); returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        db_path = out / "qcodes_run.db"
        # Route the dataset to this run's output directory: QCoDeS
        # connects through the config location, not through the
        # initialise_database argument alone, so the config must point
        # at the run database first. The previous location is restored
        # afterwards so no state leaks into the calling process.
        previous_db_location = qcodes_config["core"]["db_location"]
        instrument = None
        try:
            qcodes_config["core"]["db_location"] = str(db_path)
            initialise_database(db_path=str(db_path))
            exp = load_or_create_experiment(
                inputs.experiment_name, inputs.experiment_sample
            )

            class SimResonator(Instrument):  # type: ignore[misc]  # qcodes is untyped (mypy override)
                """Simulated resonator: settable frequency, Lorentzian |S21| readout."""

                def __init__(self, name: str = INSTRUMENT_NAME) -> None:
                    super().__init__(name)
                    self._f = RESONATOR_F0_HZ
                    self.add_parameter(
                        "frequency",
                        unit="Hz",
                        set_cmd=self._set_f,
                        get_cmd=lambda: self._f,
                    )
                    self.add_parameter("s21_mag", unit="", get_cmd=self._s21)

                def _set_f(self, v: float) -> None:
                    self._f = float(v)

                def _s21(self) -> float:
                    return analytic_s21_mag(self._f)

            instrument = SimResonator()
            meas = Measurement(exp=exp)
            meas.register_parameter(instrument.frequency)
            meas.register_parameter(
                instrument.s21_mag, setpoints=(instrument.frequency,)
            )
            with meas.run() as datasaver:
                for f in inputs.sweep_freqs_hz:
                    instrument.frequency(f)
                    datasaver.add_result(
                        (instrument.frequency, f),
                        (instrument.s21_mag, instrument.s21_mag()),
                    )
                dataset = datasaver.dataset
            run_id = int(dataset.run_id)
            guid = str(dataset.guid)
            # 1. Re-read through QCoDeS's own API.
            data = dataset.get_parameter_data()
            s21_key = f"{inputs.instrument_name}_s21_mag"
            freq_key = f"{inputs.instrument_name}_frequency"
            api_freqs = [float(v) for v in data[s21_key][freq_key]]
            api_s21 = [float(v) for v in data[s21_key][s21_key]]
            # 2. Independent re-read with plain sqlite3 (no QCoDeS code).
            sql = read_dataset_sqlite(db_path, run_id)
            sqlite_matches_api = (
                sql["guid"] == guid
                and sql["freqs_hz"] == api_freqs
                and sql["s21"] == api_s21
            )
            experiment_match = (
                sql["experiment_name"] == inputs.experiment_name
                and sql["experiment_sample"] == inputs.experiment_sample
            )
            max_rel_error = max(
                abs(m - analytic_s21_mag(f)) / analytic_s21_mag(f)
                for f, m in zip(api_freqs, api_s21, strict=True)
            )
            max_freq_abs_error = max(
                abs(f - e)
                for f, e in zip(api_freqs, inputs.sweep_freqs_hz, strict=True)
            )
            gates = {
                "dond_importable": callable(dond),
                "run_id": run_id == 1,
                "guid": len(guid) > 0,
                "is_completed": sql["is_completed"] is True,
                "n_rows": len(api_freqs) == len(inputs.sweep_freqs_hz),
                "freqs": tuple(api_freqs) == tuple(inputs.sweep_freqs_hz)
                and max_freq_abs_error <= GATE_FREQ_ABS_HZ,
                "s21": tuple(api_s21) == tuple(inputs.expected_s21)
                and max_rel_error <= GATE_S21_REL,
                "max_rel_error": max_rel_error <= GATE_S21_REL,
                "sqlite_matches_api": sqlite_matches_api,
                "experiment_match": experiment_match,
            }
            record = {
                "schema": "textlayout.qcodes-run.v1",
                "engine": (
                    "qcodes Measurement + datasaver sweep against a "
                    "deterministic simulated resonator (Lorentzian |S21|, "
                    "f0 6.0 GHz, Q 10000)"
                ),
                "qcodes_version": qcodes_version(),
                "notes": (
                    "No GUI, live plot, do_nd sweep execution, or physical "
                    "instrument was present. The dataset lives in this "
                    "run's output directory (config db_location routed "
                    "there before initialise_database)."
                ),
                "measured": {
                    "run_id": run_id,
                    "guid": guid,
                    "is_completed": sql["is_completed"],
                    "dond_importable": callable(dond),
                    "freqs_hz": api_freqs,
                    "s21": api_s21,
                    "max_rel_error": max_rel_error,
                    "max_freq_abs_error_hz": max_freq_abs_error,
                    "n_rows": len(api_freqs),
                    "sqlite_matches_api": sqlite_matches_api,
                    "experiment_match": experiment_match,
                    "result_table": sql["result_table"],
                },
                "expected": {
                    "run_id": 1,
                    "freqs_hz": list(inputs.sweep_freqs_hz),
                    "s21": list(inputs.expected_s21),
                    "experiment_name": inputs.experiment_name,
                    "experiment_sample": inputs.experiment_sample,
                },
                "gates": {
                    "s21_rel": GATE_S21_REL,
                    "freq_abs_hz": GATE_FREQ_ABS_HZ,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "db_file": str(db_path),
            }
            run_path = out / "qcodes_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "QCoDeS run record")
            require_artifact(db_path, "QCoDeS dataset database")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="qcodes",
                readiness_level=prepared.readiness_level,
                reason=f"QCoDeS sweep probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        finally:
            if instrument is not None:
                try:
                    instrument.close()
                except Exception:
                    pass
            try:
                qcodes_config["core"]["db_location"] = previous_db_location
            except Exception:
                pass
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "run_id": run_id,
            "guid": guid,
            "is_completed": sql["is_completed"],
            "dond_importable": callable(dond),
            "freqs_hz": tuple(api_freqs),
            "s21": tuple(api_s21),
            "max_rel_error": max_rel_error,
            "n_rows": len(api_freqs),
            "sqlite_matches_api": sqlite_matches_api,
            "experiment_match": experiment_match,
            "all_gates_pass": all_pass,
            "expected_s21": tuple(inputs.expected_s21),
            "qcodes_version": record["qcodes_version"],
        }
        artifacts.update(
            {"run": str(out / "qcodes_run.json"), "db": str(db_path)}
        )
        return SimulationResult(
            status="executed",
            solver="qcodes",
            readiness_level=4 if all_pass else 3,
            reason=(
                "QCoDeS 0.63.0 sweep probe executed; Measurement/datasaver "
                "recorded the Lorentzian sweep and both re-reads match the "
                "analytic truth within gates."
                if all_pass
                else "QCoDeS 0.63.0 sweep probe executed; one or more gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=(
                target_comparison(
                api_s21[2], inputs.expected_s21[2], GATE_S21_REL * 100.0, "|S21| at f0"
                )
                if all_pass
                else None
            ),
            warnings=(
                "Deterministic simulated resonator, not a physical "
                "instrument; no GUI, live plot, or do_nd sweep execution.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"qcodes {record['qcodes_version']}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(
            prepared, executable=executable, timeout_seconds=timeout_seconds
        )

    def parse(self, output: Path) -> QcodesRunAssessment:
        """Read a ``qcodes_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "qcodes_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"QCoDeS run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("QCoDeS run record is not a JSON object")
        return assess_qcodes_run(record)

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result re-validates from its own data.

        The cached ``all_gates_pass`` flag is necessary but never
        sufficient: the numbers are recomputed against the analytic
        Lorentzian, the retained run record is re-judged by
        :func:`assess_qcodes_run`, the retained dataset database is
        re-read with plain ``sqlite3`` and must match the claimed
        values, and the claim is minted through the shared
        :class:`QuantityEvidence` contract (see
        :func:`_validated_quantity_evidence`).
        """

        return _validated_quantity_evidence(result) is not None

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: QCoDeS's ``Measurement`` + datasaver ran
        a fixed five-point Lorentzian sweep against a deterministic
        simulated resonator, the dataset was re-read both through
        QCoDeS's own API and through a direct ``sqlite3`` read of the
        dataset file, and both re-reads match the analytic truth
        within gates. No physical instrument, GUI, live plot, ``do_nd``
        sweep execution, or full-toolkit claim is implied.
        """

        if result.status == "skipped":
            status = EvidenceStatus.SKIPPED_SOLVER_ABSENT
        elif result.status == "prepared":
            status = EvidenceStatus.SIMULATION_INPUT_PREPARED
        elif result.status == "failed":
            status = EvidenceStatus.FAILED
        elif self.verify(result):
            status = EvidenceStatus.PHYSICS_VERIFIED
        elif result.status == "executed":
            status = EvidenceStatus.SIMULATION_INVALID
        else:
            status = EvidenceStatus.FAILED
        return {
            "schema": "textlayout.qcodes-adapter-evidence.v1",
            "solver": "qcodes",
            "required_qcodes_version": QCODES_VERSION,
            "source": QCODES_SOURCE,
            "license": QCODES_LICENSE,
            "quantity": "qcodes Measurement + datasaver sweep: 5-point Lorentzian |S21| sweep, API re-read, sqlite3 re-read",
            "gates": {
                "s21_rel": GATE_S21_REL,
                "freq_abs_hz": GATE_FREQ_ABS_HZ,
            },
            "status": status.value,
            "parser": "textlayout.solvers.qcodes_adapter.QcodesAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "EXPECTED_FREQS_HZ",
    "EXPECTED_S21",
    "EXPERIMENT_NAME",
    "EXPERIMENT_SAMPLE",
    "GATE_FREQ_ABS_HZ",
    "GATE_S21_REL",
    "INSTRUMENT_NAME",
    "QCODES_CACHE_DIRNAME",
    "QCODES_ENV_VAR",
    "QCODES_LICENSE",
    "QCODES_SOURCE",
    "QCODES_VERSION",
    "RESONATOR_F0_HZ",
    "RESONATOR_Q",
    "SWEEP_OFFSETS_HZ",
    "QcodesAdapter",
    "QcodesInput",
    "QcodesRunAssessment",
    "analytic_s21_mag",
    "assess_qcodes_run",
    "default_input",
    "discover_qcodes",
    "qcodes_available",
    "qcodes_version",
    "read_dataset_sqlite",
]
