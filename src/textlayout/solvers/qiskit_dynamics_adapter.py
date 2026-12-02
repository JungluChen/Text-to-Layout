"""Typed Qiskit Dynamics adapter: two-level Rabi-oscillation probe.

Qiskit Dynamics is an open-source Qiskit package for building,
transforming, and solving time-dependent quantum systems. The bounded
scope is the one hardware-free numeric surface it exposes that can be
executed and checked against a source-anchored reference: the
``qiskit_dynamics.Solver`` evolution of a two-level system under a
fixed detuned drive. The adapter evolves ``|0>`` over one generalized
Rabi period and compares the excited-state population ``P1(t)`` against
the analytic two-level formula, plus a state-norm check. Lindblad /
dissipative evolution, pulse schedules, the JAX backend, and the rest of
the toolkit are out of scope.

Upstream status note: the Qiskit Dynamics repository states "This repo
is no longer being actively maintained", and 0.6.0 (2025-10-07) is its
final release. The adapter pins that final release; no future upstream
maintenance is expected or relied on.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import math
import os
import time
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version as _metadata_version
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact

QISKIT_DYNAMICS_SOURCE = "https://github.com/qiskit-community/qiskit-dynamics"
QISKIT_DYNAMICS_PIN = "e121943a50822f3f8cbd04e6d601a17b61b31a42"
QISKIT_DYNAMICS_VERSION = "0.6.0"
QISKIT_DYNAMICS_ENV_VAR = "TEXTLAYOUT_QISKIT_DYNAMICS"
QISKIT_DYNAMICS_CACHE_DIRNAME = "textlayout-qiskit-dynamics"

#: Predeclared smoke-case truth. Time in microseconds, angular
#: frequencies in rad/us: H = (Delta/2) sigma_z + (Omega/2) sigma_x.
RABI_TRUTH: dict[str, float] = {
    "omega_rad_per_us": 2.0 * math.pi * 1.0,
    "delta_rad_per_us": 2.0 * math.pi * 0.5,
}
RABI_N_POINTS = 201
RABI_RTOL = 1e-10
RABI_ATOL = 1e-12

#: Acceptance gates for the solver P1(t) against the analytic formula.
GATE_MAX_ABS_P1 = 1e-6
GATE_RMS_P1 = 1e-7
GATE_MAX_NORM = 1e-6


def rabi_frequency(omega: float, delta: float) -> float:
    """Generalized Rabi frequency Omega_R = sqrt(Omega^2 + Delta^2)."""

    return math.sqrt(omega * omega + delta * delta)


def rabi_period_us(omega: float, delta: float) -> float:
    """One generalized Rabi period, 2*pi/Omega_R, in microseconds."""

    return 2.0 * math.pi / rabi_frequency(omega, delta)


def p1_max_analytic(omega: float, delta: float) -> float:
    """First-principles peak P1: Omega^2 / Omega_R^2, reached at T_R/2."""

    omega_r = rabi_frequency(omega, delta)
    return (omega * omega) / (omega_r * omega_r)


def analytic_p1(
    t_us: float, omega: float, delta: float
) -> float:
    """First-principles P1(t) for a driven two-level system from |0>.

    Solving the Schrodinger equation for H = (Delta/2) sigma_z +
    (Omega/2) sigma_x gives
    ``P1(t) = (Omega^2/Omega_R^2) * sin^2(Omega_R*t/2)``.
    """

    omega_r = rabi_frequency(omega, delta)
    return (omega * omega / (omega_r * omega_r)) * math.sin(
        omega_r * t_us / 2.0
    ) ** 2


class RabiInput(BaseModel):
    """Explicit inputs for the fixed two-level Rabi smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    omega_rad_per_us: float = Field(gt=0)
    delta_rad_per_us: float = Field(ge=0)
    n_points: int = Field(default=RABI_N_POINTS, ge=11, strict=True)
    rtol: float = Field(default=RABI_RTOL, gt=0)
    atol: float = Field(default=RABI_ATOL, gt=0)


class RabiRunAssessment(BaseModel):
    """Strict reading of a ``qiskit_dynamics_run.json`` produced by this adapter."""

    # ``populate_by_name`` lets the constructor take the field name even
    # though input JSON uses the ``schema`` alias (see ``record_schema``).
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    # ``schema`` is taken on BaseModel itself, so the run-record schema string
    # lives under ``record_schema`` and is read from the JSON ``schema`` key.
    record_schema: str = Field(validation_alias="schema", pattern=r"^textlayout\.qiskit-dynamics-rabi-run\.v1$")
    max_p1: float = Field(ge=0, le=1)
    p1_at_midpoint: float = Field(ge=0, le=1)
    max_abs_p1_error: float = Field(ge=0)
    rms_p1_error: float = Field(ge=0)
    max_norm_error: float = Field(ge=0)
    p1_max_abs_error: float
    nfev: int = Field(ge=0)
    solver_success: bool
    all_gates_pass: bool


def default_input() -> RabiInput:
    """The one predeclared smoke case, from the module-level truth."""

    return RabiInput(
        omega_rad_per_us=RABI_TRUTH["omega_rad_per_us"],
        delta_rad_per_us=RABI_TRUTH["delta_rad_per_us"],
    )


def qiskit_dynamics_version() -> str | None:
    """Top-level ``qiskit_dynamics.__version__`` (light import: version only)."""

    try:
        module = importlib.import_module("qiskit_dynamics")
    except Exception:
        return None
    version = getattr(module, "__version__", None)
    return str(version) if isinstance(version, str) else None


def _installed_version(distribution: str) -> str | None:
    """Installed distribution version via importlib.metadata.

    Reading the version this way never imports the package, so it works
    for distributions (``qiskit``, ``scipy``) that ship no type stubs
    and must not be imported under mypy strict.
    """

    try:
        return _metadata_version(distribution)
    except PackageNotFoundError:
        return None


def discover_qiskit_dynamics(explicit: str | None = None) -> str | None:
    """Return the installed ``qiskit_dynamics`` package directory, or None.

    Order: explicit path, ``TEXTLAYOUT_QISKIT_DYNAMICS``, then the
    importable ``qiskit_dynamics`` module. Discovery never installs,
    downloads, or executes any Qiskit Dynamics workload.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(QISKIT_DYNAMICS_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        package = (
            candidate / "qiskit_dynamics"
            if candidate.name != "qiskit_dynamics"
            else candidate
        )
        if (package / "__init__.py").is_file():
            return str(package)
        if candidate.is_dir() and (candidate / "__init__.py").is_file():
            return str(candidate)
    try:
        spec = importlib.util.find_spec("qiskit_dynamics")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def qiskit_dynamics_available(explicit: str | None = None) -> bool:
    """True only when the pinned Qiskit Dynamics 0.6.0 package is discoverable."""

    if discover_qiskit_dynamics(explicit) is None:
        return False
    return qiskit_dynamics_version() == QISKIT_DYNAMICS_VERSION


def assess_rabi_run(run: dict[str, Any]) -> RabiRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded errors, never trusted
    from the record's own ``all_gates_pass`` flag, so a tampered record
    cannot pass by editing the flag.
    """

    try:
        results = run["results"]
        first_principles = run["first_principles_p1_max"]
        all_pass = (
            bool(results["solver_success"])
            and float(results["max_abs_p1_error"]) <= GATE_MAX_ABS_P1
            and float(results["rms_p1_error"]) <= GATE_RMS_P1
            and float(results["max_norm_error"]) <= GATE_MAX_NORM
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Qiskit Dynamics run record is missing required fields: {exc}") from exc
    return RabiRunAssessment(
        record_schema=run["schema"],
        max_p1=float(results["max_p1"]),
        p1_at_midpoint=float(results["p1_at_midpoint"]),
        max_abs_p1_error=float(results["max_abs_p1_error"]),
        rms_p1_error=float(results["rms_p1_error"]),
        max_norm_error=float(results["max_norm_error"]),
        p1_max_abs_error=float(first_principles["abs_error"]),
        nfev=int(results["nfev"]),
        solver_success=bool(results["solver_success"]),
        all_gates_pass=all_pass,
    )


@dataclass(frozen=True, slots=True)
class QiskitDynamicsAdapter:
    """Fixed-probe Qiskit Dynamics adapter satisfying ``SolverAdapter``."""

    name: str = "qiskit-dynamics"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_qiskit_dynamics(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return qiskit_dynamics_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed Rabi smoke-case inputs; no evolution is run here.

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
                solver="qiskit-dynamics",
                readiness_level=0,
                reason=f"Qiskit Dynamics probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="qiskit-dynamics",
                readiness_level=0,
                reason=f"Qiskit Dynamics probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        payload = out / "qiskit_dynamics_input.json"
        payload.write_text(
            default_input().model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        return SimulationResult(
            status="prepared",
            solver="qiskit-dynamics",
            readiness_level=2,
            reason="Qiskit Dynamics Rabi probe inputs prepared; no evolution run.",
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
        """Evolve |0> under the fixed detuned drive and compare P1(t)."""

        _ = (executable, timeout_seconds)
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="qiskit-dynamics",
                readiness_level=prepared.readiness_level,
                reason="Prepared Qiskit Dynamics run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = RabiInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="qiskit-dynamics",
                readiness_level=prepared.readiness_level,
                reason=f"Qiskit Dynamics probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="qiskit-dynamics",
                readiness_level=prepared.readiness_level,
                reason=(
                    "Qiskit Dynamics 0.6.0 is not installed; returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        try:
            import numpy as np

            from qiskit_dynamics import Solver
        except ImportError as exc:
            return SimulationResult(
                status="skipped",
                solver="qiskit-dynamics",
                readiness_level=prepared.readiness_level,
                reason=(
                    "Qiskit Dynamics is not importable "
                    f"({type(exc).__name__}: {exc}); returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            omega = inputs.omega_rad_per_us
            delta = inputs.delta_rad_per_us
            omega_r = rabi_frequency(omega, delta)
            t_period = rabi_period_us(omega, delta)
            p1_max = p1_max_analytic(omega, delta)
            sigma_x = np.array([[0, 1], [1, 0]], dtype=complex)
            sigma_z = np.array([[1, 0], [0, -1]], dtype=complex)
            hamiltonian = 0.5 * (delta * sigma_z + omega * sigma_x)
            solver = Solver(static_hamiltonian=hamiltonian)
            y0 = np.array([1.0, 0.0], dtype=complex)
            t_eval = np.linspace(0.0, t_period, inputs.n_points)
            result = solver.solve(
                t_span=[0.0, float(t_eval[-1])],
                y0=y0,
                t_eval=t_eval,
                rtol=inputs.rtol,
                atol=inputs.atol,
            )
            states = np.asarray(result.y)
            if states.shape != (inputs.n_points, 2):
                raise ValueError(
                    f"Qiskit Dynamics returned unexpected state shape: {states.shape}"
                )
            p1 = np.abs(states[:, 1]) ** 2
            p0 = np.abs(states[:, 0]) ** 2
            analytic = np.array(
                [analytic_p1(float(t), omega, delta) for t in t_eval]
            )
            errors = p1 - analytic
            max_abs = float(np.max(np.abs(errors)))
            rms = float(np.sqrt(np.mean(errors**2)))
            max_norm = float(np.max(np.abs(p0 + p1 - 1.0)))
            max_p1 = float(np.max(p1))
            mid_idx = inputs.n_points // 2
            gates = {
                "max_abs_p1_error": max_abs <= GATE_MAX_ABS_P1,
                "rms_p1_error": rms <= GATE_RMS_P1,
                "max_norm_error": max_norm <= GATE_MAX_NORM,
                "solver_success": bool(result.success),
            }
            record = {
                "schema": "textlayout.qiskit-dynamics-rabi-run.v1",
                "engine": (
                    "qiskit_dynamics.Solver(static_hamiltonian) "
                    "solve_ivp backend (scipy)"
                ),
                "qiskit_dynamics_version": qiskit_dynamics_version(),
                "qiskit_version": _installed_version("qiskit"),
                "numpy_version": np.__version__,
                "scipy_version": _installed_version("scipy"),
                "truth": {
                    "omega_rad_per_us": omega,
                    "delta_rad_per_us": delta,
                    "omega_r_rad_per_us": omega_r,
                    "rabi_period_us": t_period,
                    "p1_max_analytic": p1_max,
                },
                "solver_options": {"rtol": inputs.rtol, "atol": inputs.atol},
                "sweep": {
                    "n_points": inputs.n_points,
                    "t_start_us": float(t_eval[0]),
                    "t_stop_us": float(t_eval[-1]),
                    "t_mid_us": float(t_eval[mid_idx]),
                },
                "results": {
                    "max_p1": max_p1,
                    "p1_at_midpoint": float(p1[mid_idx]),
                    "max_abs_p1_error": max_abs,
                    "rms_p1_error": rms,
                    "max_norm_error": max_norm,
                    "solver_success": bool(result.success),
                    "solver_status": int(result.status),
                    "solver_message": str(result.message),
                    "nfev": int(result.nfev),
                },
                "gates": {
                    "max_abs_p1_error": GATE_MAX_ABS_P1,
                    "rms_p1_error": GATE_RMS_P1,
                    "max_norm_error": GATE_MAX_NORM,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "first_principles_p1_max": {
                    "analytic": p1_max,
                    "from_solver": max_p1,
                    "abs_error": max_p1 - p1_max,
                },
            }
            np.savetxt(
                out / "qiskit_dynamics_p1.csv",
                np.column_stack([t_eval, p1, analytic]),
                delimiter=",",
                header="t_us,p1_solver,p1_analytic",
                comments="",
                fmt="%.17g",
            )
            run_path = out / "qiskit_dynamics_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "Qiskit Dynamics run record")
            require_artifact(out / "qiskit_dynamics_p1.csv", "Qiskit Dynamics P1 sweep")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="qiskit-dynamics",
                readiness_level=prepared.readiness_level,
                reason=f"Qiskit Dynamics Rabi run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "max_p1": max_p1,
            "p1_at_midpoint": float(p1[mid_idx]),
            "p1_max_analytic": p1_max,
            "p1_max_abs_error": max_p1 - p1_max,
            "max_abs_p1_error": max_abs,
            "rms_p1_error": rms,
            "max_norm_error": max_norm,
            "nfev": int(result.nfev),
            "solver_success": bool(result.success),
            "all_gates_pass": all_pass,
            "qiskit_dynamics_version": record["qiskit_dynamics_version"],
            "qiskit_version": record["qiskit_version"],
        }
        artifacts.update(
            {
                "run": str(out / "qiskit_dynamics_run.json"),
                "p1": str(out / "qiskit_dynamics_p1.csv"),
            }
        )
        return SimulationResult(
            status="executed",
            solver="qiskit-dynamics",
            readiness_level=4 if all_pass else 3,
            reason=(
                "Qiskit Dynamics 0.6.0 Rabi evolution executed; solver P1(t) "
                "agrees with the analytic two-level formula within gates."
                if all_pass
                else "Qiskit Dynamics 0.6.0 Rabi evolution executed; one or more gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                max_p1, p1_max, 1.25e-4, "rabi P1 maximum"
            ),
            warnings=(
                "Fixed two-level Rabi probe only; not a measured device and "
                "not a Lindblad, pulse-schedule, or JAX-backend claim.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"qiskit-dynamics {record['qiskit_dynamics_version']}",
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

    def parse(self, output: Path) -> RabiRunAssessment:
        """Read a ``qiskit_dynamics_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "qiskit_dynamics_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"Qiskit Dynamics run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("Qiskit Dynamics run record is not a JSON object")
        return assess_rabi_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "qiskit-dynamics"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: a fixed two-level Rabi evolution recovers
        the analytic P1(t) within the stated gates, with a state-norm
        check and a P1-maximum cross-check. No Lindblad, pulse-schedule,
        JAX-backend, or full-toolkit claim is implied.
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
            "schema": "textlayout.qiskit-dynamics-adapter-evidence.v1",
            "solver": "qiskit-dynamics",
            "required_qiskit_dynamics_version": QISKIT_DYNAMICS_VERSION,
            "source_pin": QISKIT_DYNAMICS_PIN,
            "quantity": "two-level Rabi-oscillation P1(t) vs analytic formula",
            "gates": {
                "max_abs_p1_error": GATE_MAX_ABS_P1,
                "rms_p1_error": GATE_RMS_P1,
                "max_norm_error": GATE_MAX_NORM,
            },
            "status": status.value,
            "parser": "textlayout.solvers.qiskit_dynamics_adapter.QiskitDynamicsAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "GATE_MAX_ABS_P1",
    "GATE_MAX_NORM",
    "GATE_RMS_P1",
    "QISKIT_DYNAMICS_CACHE_DIRNAME",
    "QISKIT_DYNAMICS_ENV_VAR",
    "QISKIT_DYNAMICS_PIN",
    "QISKIT_DYNAMICS_SOURCE",
    "QISKIT_DYNAMICS_VERSION",
    "RABI_ATOL",
    "RABI_N_POINTS",
    "RABI_RTOL",
    "RABI_TRUTH",
    "QiskitDynamicsAdapter",
    "RabiInput",
    "RabiRunAssessment",
    "_installed_version",
    "analytic_p1",
    "assess_rabi_run",
    "default_input",
    "discover_qiskit_dynamics",
    "p1_max_analytic",
    "qiskit_dynamics_available",
    "qiskit_dynamics_version",
    "rabi_frequency",
    "rabi_period_us",
]
