"""Typed PyMeasure adapter: Procedure + Results + Worker sweep probe.

PyMeasure is the experiment-automation framework for instrument
measurement: a ``Procedure`` declares typed ``FloatParameter`` sweep
settings and emits result rows, ``Results`` records them to a CSV file
with a ``#Procedure`` / ``#Parameters`` / ``#Data:`` header, and a
``Worker`` thread runs the procedure to completion. The bounded scope
is the one hardware-free numeric surface the framework exposes that
can be executed and checked against a source-anchored reference: a
fixed five-point voltage sweep (0.0 to 2.0 V in 0.5 V steps) against a
deterministic simulated instrument whose ``MEAS:VOLT?`` reply is
exactly twice the set voltage, driven through PyMeasure's own
``Instrument.control`` / ``Instrument.measurement`` properties. The
sweep CSV is re-read independently (``#`` comment lines skipped) and
every measured value is compared against the gain-2 truth; the
parser recomputes the error from the recorded values, never trusting
a stored residual. No GUI, live plot, or physical instrument is
covered; the simulated adapter is a state machine, not a VISA
session, so no PyVISA backend is involved.
"""

from __future__ import annotations

import csv
import importlib
import importlib.util
import io
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact

PYMEASURE_SOURCE = "https://github.com/pymeasure/pymeasure"
PYMEASURE_VERSION = "0.16.0"
PYMEASURE_LICENSE = "MIT"
PYMEASURE_ENV_VAR = "TEXTLAYOUT_PYMEASURE"
PYMEASURE_CACHE_DIRNAME = "textlayout-pymeasure"

#: Fixed smoke case (simulated instrument behaviour, predeclared).
EXPECTED_IDN = "ACME,SIM-METER,SN002,1.0"
SIM_GAIN = 2.0
SWEEP_START_V = 0.0
SWEEP_STOP_V = 2.0
SWEEP_STEP_V = 0.5
EXPECTED_VOLTAGES = (0.0, 0.5, 1.0, 1.5, 2.0)
EXPECTED_MEASURED = tuple(SIM_GAIN * v for v in EXPECTED_VOLTAGES)
SET_READBACK_V = 1.5
DATA_COLUMNS = ("Voltage (V)", "Measured (V)")

#: Acceptance gates.
GATE_MEAS_ABS = 1e-9
GATE_SET_READBACK_ABS = 1e-12


class PymeasureInput(BaseModel):
    """Explicit inputs for the fixed PyMeasure sweep smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    expected_idn: str = EXPECTED_IDN
    sim_gain: float = Field(default=SIM_GAIN, gt=0)
    sweep_start_v: float = SWEEP_START_V
    sweep_stop_v: float = Field(default=SWEEP_STOP_V, gt=SWEEP_START_V)
    sweep_step_v: float = Field(default=SWEEP_STEP_V, gt=0)
    expected_voltages: tuple[float, ...] = EXPECTED_VOLTAGES
    expected_measured: tuple[float, ...] = EXPECTED_MEASURED
    set_readback_v: float = SET_READBACK_V


class PymeasureRunAssessment(BaseModel):
    """Strict reading of a ``pymeasure_run.json`` produced by this adapter."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(validation_alias="schema", pattern=r"^textlayout\.pymeasure-run\.v1$")
    idn: str
    pymeasure_version: str | None
    set_readback_v: float
    set_meas_v: float
    set_readback_abs_error: float
    voltages: tuple[float, ...]
    measured: tuple[float, ...]
    max_abs_error: float
    n_rows: int
    worker_finished: bool
    parameters_match: bool
    all_gates_pass: bool


def default_input() -> PymeasureInput:
    """The one predeclared smoke case."""

    return PymeasureInput()


def _discovered_import_root(explicit: str | None = None) -> str | None:
    """Import root of the discovered PyMeasure installation, or None."""

    package = discover_pymeasure(explicit)
    if package is None:
        return None
    # Resolve: a relative override (e.g. TEXTLAYOUT_PYMEASURE=vendor)
    # must compare equal to imported modules' absolute __file__
    # origins, or the purge below would evict even the selected
    # installation on every check (Codex P2, PR #134).
    return str(Path(package).parent.resolve())


def _use_discovered(explicit: str | None = None) -> None:
    """Select the discovered installation for import.

    Discovery (explicit path or ``TEXTLAYOUT_PYMEASURE``) selects the
    installation; without this, the version check and the execution
    below would import ``pymeasure`` from whatever the ambient
    interpreter already sees, ignoring the advertised override and
    possibly checking a different installation than the one found.
    The root is put first on ``sys.path`` and cached ``pymeasure``
    modules from any other installation are purged, because
    ``sys.path`` ordering cannot override ``sys.modules``: an
    already-imported ambient copy would otherwise shadow the
    selected installation in both the version check and execution.
    """

    root = _discovered_import_root(explicit)
    if root is None:
        return
    while root in sys.path:
        sys.path.remove(root)
    sys.path.insert(0, root)
    prefix = root + os.sep
    for name in list(sys.modules):
        if name != "pymeasure" and not name.startswith("pymeasure."):
            continue
        module = sys.modules.get(name)
        origin = getattr(module, "__file__", None)
        if origin is None:
            spec = getattr(module, "__spec__", None)
            origin = getattr(spec, "origin", None) if spec is not None else None
        if origin is None or not str(Path(origin).resolve()).startswith(prefix):
            del sys.modules[name]


def pymeasure_version(explicit: str | None = None) -> str | None:
    """Top-level ``pymeasure.__version__`` (light import: version only).

    The discovered installation (explicit path or
    ``TEXTLAYOUT_PYMEASURE``) is put first on ``sys.path`` before
    importing, so the version checked is the version of the
    installation discovery selected.
    """

    _use_discovered(explicit)
    try:
        module = importlib.import_module("pymeasure")
    except Exception:
        return None
    version = getattr(module, "__version__", None)
    return str(version) if isinstance(version, str) else None


def discover_pymeasure(explicit: str | None = None) -> str | None:
    """Return the installed ``pymeasure`` package directory, or None.

    Order: explicit path, ``TEXTLAYOUT_PYMEASURE``, then the importable
    ``pymeasure`` module. Discovery never installs, downloads, or
    executes any PyMeasure workload.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(PYMEASURE_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        package = candidate / "pymeasure" if candidate.name != "pymeasure" else candidate
        if (package / "__init__.py").is_file():
            return str(package)
        if candidate.is_dir() and (candidate / "__init__.py").is_file():
            return str(candidate)
    try:
        spec = importlib.util.find_spec("pymeasure")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def pymeasure_available(explicit: str | None = None) -> bool:
    """True only when the pinned PyMeasure 0.16.0 package is discoverable."""

    if discover_pymeasure(explicit) is None:
        return False
    return pymeasure_version(explicit) == PYMEASURE_VERSION


def read_sweep_csv(path: Path) -> tuple[list[float], list[float], dict[str, float]]:
    """Independently re-read a PyMeasure sweep CSV.

    ``#`` comment lines (``#Procedure:``, ``#Parameters:`` with
    ``#\\tName: value`` rows, ``#Data:``) are skipped; the first
    remaining line is the ``DATA_COLUMNS`` header and the rest are data
    rows. Returns (voltages, measured, parameters).
    """

    text = path.read_text(encoding="utf-8")
    parameters: dict[str, float] = {}
    data_lines: list[str] = []
    in_parameters = False
    for line in text.splitlines():
        if line.startswith("#Parameters:"):
            in_parameters = True
            continue
        if line.startswith("#"):
            if in_parameters and line.startswith("#\t"):
                body = line[2:]
                if ":" in body:
                    name, value = body.split(":", 1)
                    parameters[name.strip()] = float(value.strip())
            if line.startswith("#Data:"):
                in_parameters = False
            continue
        in_parameters = False
        data_lines.append(line)
    reader = csv.DictReader(io.StringIO("\n".join(data_lines)))
    if reader.fieldnames != list(DATA_COLUMNS):
        raise ValueError(
            f"PyMeasure sweep CSV header is not {list(DATA_COLUMNS)}: {reader.fieldnames}"
        )
    voltages: list[float] = []
    measured: list[float] = []
    for row in reader:
        voltages.append(float(row["Voltage (V)"]))
        measured.append(float(row["Measured (V)"]))
    return voltages, measured, parameters


def assess_pymeasure_run(run: dict[str, Any]) -> PymeasureRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded values, never
    trusted from the record's own ``all_gates_pass`` flag or stored
    residuals, so a tampered record cannot pass by editing a flag or
    a residual.
    """

    try:
        measured = run["measured"]
        voltages = tuple(float(v) for v in measured["voltages"])
        values = tuple(float(v) for v in measured["measured"])
        # Recompute the errors from the recorded values and the
        # predeclared truth; never trust the record's stored residuals.
        max_abs_error = max(
            abs(m - SIM_GAIN * v) for v, m in zip(voltages, values, strict=True)
        )
        set_readback_abs_error = abs(
            float(measured["set_readback_v"]) - SET_READBACK_V
        )
        # Recompute every acceptance gate from the recorded values,
        # including the direct set-point measurement (set_meas_gain)
        # and the recorded procedure parameters; never trust the
        # record's stored parameters_match / gate verdicts.
        set_meas_v = float(measured["set_meas_v"])
        parameters = measured["parameters"]
        parameters_match = (
            isinstance(parameters, dict)
            and abs(float(parameters["Start voltage"]) - SWEEP_START_V) <= 1e-12
            and abs(float(parameters["Stop voltage"]) - SWEEP_STOP_V) <= 1e-12
            and abs(float(parameters["Step voltage"]) - SWEEP_STEP_V) <= 1e-12
        )
        recorded_version = run.get("pymeasure_version")
        all_pass = (
            str(measured["idn"]) == EXPECTED_IDN
            and recorded_version == PYMEASURE_VERSION
            and set_readback_abs_error <= GATE_SET_READBACK_ABS
            and abs(set_meas_v - SIM_GAIN * SET_READBACK_V) <= GATE_MEAS_ABS
            and voltages == EXPECTED_VOLTAGES
            and values == EXPECTED_MEASURED
            and max_abs_error <= GATE_MEAS_ABS
            and int(measured["n_rows"]) == len(voltages) == len(EXPECTED_VOLTAGES)
            and measured["worker_finished"] is True
            and parameters_match
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"PyMeasure run record is missing required fields: {exc}") from exc
    return PymeasureRunAssessment(
        record_schema=run["schema"],
        idn=str(measured["idn"]),
        pymeasure_version=(
            recorded_version if isinstance(recorded_version, str) else None
        ),
        set_readback_v=float(measured["set_readback_v"]),
        set_meas_v=set_meas_v,
        set_readback_abs_error=set_readback_abs_error,
        voltages=voltages,
        measured=values,
        max_abs_error=max_abs_error,
        n_rows=int(measured["n_rows"]),
        worker_finished=measured["worker_finished"] is True,
        parameters_match=parameters_match,
        all_gates_pass=all_pass,
    )


@dataclass(frozen=True, slots=True)
class PymeasureAdapter:
    """Fixed-probe PyMeasure adapter satisfying ``SolverAdapter``."""

    name: str = "pymeasure"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_pymeasure(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return pymeasure_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed PyMeasure sweep-case inputs; no run is started here.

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
                solver="pymeasure",
                readiness_level=0,
                reason=f"PyMeasure probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="pymeasure",
                readiness_level=0,
                reason=f"PyMeasure probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        payload = out / "pymeasure_input.json"
        payload.write_text(
            default_input().model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        return SimulationResult(
            status="prepared",
            solver="pymeasure",
            readiness_level=2,
            reason="PyMeasure sweep probe inputs prepared; no run started.",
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
        """Run the sweep: direct instrument checks, then Procedure + Results + Worker."""

        _ = (executable, timeout_seconds)
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="pymeasure",
                readiness_level=prepared.readiness_level,
                reason="Prepared PyMeasure run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = PymeasureInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="pymeasure",
                readiness_level=prepared.readiness_level,
                reason=f"PyMeasure probe input is missing or invalid: {exc}",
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
                solver="pymeasure",
                readiness_level=prepared.readiness_level,
                reason=(
                    "PyMeasure probe input is not the fixed smoke case; "
                    "only the fixed case is supported."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="pymeasure",
                readiness_level=prepared.readiness_level,
                reason=(
                    "PyMeasure 0.16.0 is not installed; returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # Select the discovered installation (explicit path or
        # TEXTLAYOUT_PYMEASURE) for the framework import, so the sweep
        # runs through the installation discovery found.
        _use_discovered()
        try:
            from pymeasure.adapters import Adapter
            from pymeasure.experiment import FloatParameter, Procedure, Results
            from pymeasure.experiment.workers import Worker
            from pymeasure.instruments import Instrument
        except ImportError as exc:
            return SimulationResult(
                status="skipped",
                solver="pymeasure",
                readiness_level=prepared.readiness_level,
                reason=(
                    "PyMeasure framework is not importable "
                    f"({type(exc).__name__}: {exc}); returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()

        class SimulatedAdapter(Adapter):  # type: ignore[misc]  # pymeasure is untyped (mypy override)
            """State-machine SCPI adapter: VOLT <v> stores; MEAS:VOLT? returns 2*v.

            ``FakeAdapter`` is an echo adapter (it returns the sent
            command), so it cannot express a gain model; this adapter is
            the simulated instrument.
            """

            def __init__(self) -> None:
                super().__init__()
                self._v = 0.0
                self._last = ""

            def _write(self, command: str, **kwargs: Any) -> None:
                _ = kwargs
                self._last = command.strip()
                if self._last.startswith("VOLT "):
                    self._v = float(self._last.split()[1])

            def _read(self, **kwargs: Any) -> str:
                _ = kwargs
                if self._last == "*IDN?":
                    return EXPECTED_IDN
                if self._last == "VOLT?":
                    return f"{self._v:.6f}"
                if self._last == "MEAS:VOLT?":
                    return f"{SIM_GAIN * self._v:.6f}"
                return "0"

            def _read_bytes(self, count: int, break_on_termchar: bool, **kwargs: Any) -> bytes:
                _ = (break_on_termchar, kwargs)
                return self._read().encode()[:count]

            def _write_bytes(self, content: bytes, **kwargs: Any) -> None:
                _ = kwargs
                self._write(content.decode())

        class SimMeter(Instrument):  # type: ignore[misc]  # pymeasure is untyped (mypy override)
            """Simulated meter: set/read voltage, measure 2x, identify."""

            def __init__(self, adapter: Adapter) -> None:
                # includeSCPI must be explicit: leaving it unset triggers
                # a deprecation warning in PyMeasure 0.16.0.
                super().__init__(adapter, "SimMeter", includeSCPI=False)

            voltage_set = Instrument.control(
                "VOLT?", "VOLT %g", "Source voltage (V)"
            )
            voltage_meas = Instrument.measurement(
                "MEAS:VOLT?", "Measured voltage (V)"
            )
            # The IDN reply contains commas, so the default separator
            # would split it into a list of strings; ";" keeps it one
            # scalar string.
            idn = Instrument.measurement(
                "*IDN?", "Identification", cast=str, separator=";"
            )

        class SweepProcedure(Procedure):  # type: ignore[misc]  # pymeasure is untyped (mypy override)
            """Five-point sweep: set V, measure 2V, emit one row per point."""

            voltage_start = FloatParameter("Start voltage", default=SWEEP_START_V)
            voltage_stop = FloatParameter("Stop voltage", default=SWEEP_STOP_V)
            voltage_step = FloatParameter("Step voltage", default=SWEEP_STEP_V)
            DATA_COLUMNS = list(DATA_COLUMNS)

            def startup(self) -> None:
                self.meter = SimMeter(SimulatedAdapter())

            def execute(self) -> None:
                v = self.voltage_start
                while v <= self.voltage_stop + 1e-12:
                    self.meter.voltage_set = v
                    self.emit(
                        "results",
                        {
                            "Voltage (V)": v,
                            "Measured (V)": self.meter.voltage_meas,
                        },
                    )
                    v += self.voltage_step

            def shutdown(self) -> None:
                pass

        try:
            # 1. Direct instrument checks through the control/measurement
            # properties (no Procedure involved yet).
            meter = SimMeter(SimulatedAdapter())
            meter.voltage_set = inputs.set_readback_v
            set_readback_v = float(meter.voltage_set)
            set_meas_v = float(meter.voltage_meas)
            idn = str(meter.idn)
            # 2. Full Procedure + Results + Worker sweep to CSV.
            csv_path = out / "pymeasure_sweep.csv"
            proc = SweepProcedure()
            proc.voltage_start = inputs.sweep_start_v
            proc.voltage_stop = inputs.sweep_stop_v
            proc.voltage_step = inputs.sweep_step_v
            results = Results(proc, str(csv_path))
            worker = Worker(results)
            worker.start()
            worker.join(timeout=60)
            worker_finished = not worker.is_alive()
            # 3. Independent re-read of the produced CSV (comment lines
            # skipped; the parser, not the framework, reads the rows).
            voltages, measured, parameters = read_sweep_csv(csv_path)
            parameters_match = (
                abs(parameters.get("Start voltage", float("nan")) - inputs.sweep_start_v) <= 1e-12
                and abs(parameters.get("Stop voltage", float("nan")) - inputs.sweep_stop_v) <= 1e-12
                and abs(parameters.get("Step voltage", float("nan")) - inputs.sweep_step_v) <= 1e-12
            )
            max_abs_error = max(
                abs(m - inputs.sim_gain * v)
                for v, m in zip(voltages, measured, strict=True)
            )
            set_readback_abs_error = abs(set_readback_v - inputs.set_readback_v)
            gates = {
                "idn": idn == inputs.expected_idn,
                "set_readback": set_readback_abs_error <= GATE_SET_READBACK_ABS,
                "set_meas_gain": abs(set_meas_v - inputs.sim_gain * inputs.set_readback_v) <= GATE_MEAS_ABS,
                "worker_finished": worker_finished,
                "n_rows": len(voltages) == len(inputs.expected_voltages),
                "voltages": tuple(voltages) == tuple(inputs.expected_voltages),
                "measured": tuple(measured) == tuple(inputs.expected_measured),
                "max_abs_error": max_abs_error <= GATE_MEAS_ABS,
                "parameters_match": parameters_match,
            }
            record = {
                "schema": "textlayout.pymeasure-run.v1",
                "engine": (
                    "pymeasure Procedure + Results + Worker sweep against "
                    "a deterministic simulated instrument (gain 2.0)"
                ),
                "pymeasure_version": pymeasure_version(),
                "notes": (
                    "No GUI, live plot, or physical instrument was present. "
                    "The simulated adapter is a state machine, not a VISA "
                    "session; FakeAdapter is an echo adapter and cannot "
                    "express the gain model, so a custom adapter is used."
                ),
                "measured": {
                    "idn": idn,
                    "set_readback_v": set_readback_v,
                    "set_readback_abs_error": set_readback_abs_error,
                    "set_meas_v": set_meas_v,
                    "voltages": voltages,
                    "measured": measured,
                    "max_abs_error": max_abs_error,
                    "n_rows": len(voltages),
                    "worker_finished": worker_finished,
                    "parameters_match": parameters_match,
                    "parameters": parameters,
                },
                "expected": {
                    "idn": inputs.expected_idn,
                    "set_readback_v": inputs.set_readback_v,
                    "voltages": list(inputs.expected_voltages),
                    "measured": list(inputs.expected_measured),
                    "gain": inputs.sim_gain,
                },
                "gates": {
                    "meas_abs": GATE_MEAS_ABS,
                    "set_readback_abs": GATE_SET_READBACK_ABS,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "csv_file": str(csv_path),
            }
            run_path = out / "pymeasure_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "PyMeasure run record")
            require_artifact(csv_path, "PyMeasure sweep CSV")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="pymeasure",
                readiness_level=prepared.readiness_level,
                reason=f"PyMeasure sweep probe failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "idn": idn,
            "set_readback_v": set_readback_v,
            "set_readback_abs_error": set_readback_abs_error,
            "set_meas_v": set_meas_v,
            "voltages": tuple(voltages),
            "measured": tuple(measured),
            "max_abs_error": max_abs_error,
            "n_rows": len(voltages),
            "worker_finished": worker_finished,
            "parameters_match": parameters_match,
            "all_gates_pass": all_pass,
            "expected_idn": inputs.expected_idn,
            "expected_measured": tuple(inputs.expected_measured),
            "pymeasure_version": record["pymeasure_version"],
        }
        artifacts.update(
            {"run": str(out / "pymeasure_run.json"), "csv": str(csv_path)}
        )
        return SimulationResult(
            status="executed",
            solver="pymeasure",
            readiness_level=4 if all_pass else 3,
            reason=(
                "PyMeasure 0.16.0 sweep probe executed; Procedure + Results "
                "+ Worker completed and every measured value matches the "
                "gain-2 truth within gates."
                if all_pass
                else "PyMeasure 0.16.0 sweep probe executed; one or more gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            # The shared comparison helper returns None for a zero target,
            # so compare the final sweep point (4.0 V measured at 2.0 V
            # set) against its truth; the absolute gate expressed as a
            # percentage of that point is the tolerance.
            target_comparison=(
                target_comparison(
                measured[-1],
                inputs.expected_measured[-1],
                GATE_MEAS_ABS / inputs.expected_measured[-1] * 100.0,
                "MEAS:VOLT? at 2.0 V set",
                )
                if all_pass
                else None
            ),
            warnings=(
                "Deterministic simulated instrument, not a physical "
                "instrument; no GUI or live plot.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"pymeasure {record['pymeasure_version']}",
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

    def parse(self, output: Path) -> PymeasureRunAssessment:
        """Read a ``pymeasure_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "pymeasure_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"PyMeasure run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("PyMeasure run record is not a JSON object")
        return assess_pymeasure_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "pymeasure"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: PyMeasure's ``Procedure`` + ``Results``
        + ``Worker`` ran a fixed five-point sweep against a
        deterministic simulated instrument (gain 2.0) and the
        independently re-read CSV matches the truth within gates, with
        the instrument properties and the recorded procedure
        parameters cross-checked. No physical instrument, GUI, live
        plot, or full-toolkit claim is implied.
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
            "schema": "textlayout.pymeasure-adapter-evidence.v1",
            "solver": "pymeasure",
            "required_pymeasure_version": PYMEASURE_VERSION,
            "source": PYMEASURE_SOURCE,
            "license": PYMEASURE_LICENSE,
            "quantity": "pymeasure Procedure + Results + Worker sweep: 5-point gain-2 voltage sweep, instrument properties, recorded parameters",
            "gates": {
                "meas_abs": GATE_MEAS_ABS,
                "set_readback_abs": GATE_SET_READBACK_ABS,
            },
            "status": status.value,
            "parser": "textlayout.solvers.pymeasure_adapter.PymeasureAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "DATA_COLUMNS",
    "EXPECTED_IDN",
    "EXPECTED_MEASURED",
    "EXPECTED_VOLTAGES",
    "GATE_MEAS_ABS",
    "GATE_SET_READBACK_ABS",
    "PYMEASURE_CACHE_DIRNAME",
    "PYMEASURE_ENV_VAR",
    "PYMEASURE_LICENSE",
    "PYMEASURE_SOURCE",
    "PYMEASURE_VERSION",
    "SET_READBACK_V",
    "SIM_GAIN",
    "SWEEP_START_V",
    "SWEEP_STEP_V",
    "SWEEP_STOP_V",
    "PymeasureAdapter",
    "PymeasureInput",
    "PymeasureRunAssessment",
    "assess_pymeasure_run",
    "default_input",
    "discover_pymeasure",
    "pymeasure_available",
    "pymeasure_version",
    "read_sweep_csv",
]
