"""Typed PycQED adapter: hanger-resonator S21 fit probe.

PycQED is a QuTech/DiCarlo-lab measurement environment for circuit-QED
experiments, built on QCoDeS; it is not a layout or EM solver. The bounded
scope is the one hardware-free numeric surface it exposes that can be
executed and checked against a source-anchored reference: the hanger
(lambda/4 resonator) complex-S21 model in
``pycqed.analysis.fitting_models``. The adapter generates synthetic S21
from that model at predeclared truth values, fits it back with PycQED's
own residual (``residual_complex_fcn`` / ``hanger_func_complex_SI_pars``)
via lmfit, and compares the recovered resonance frequency, loaded Q and
external Q against the truth, plus a first-principles dip-depth check.

The adapter satisfies ``textlayout.solvers.base.SolverAdapter``; it never
substitutes an analytical estimate, a version probe, or a process exit
code for a PycQED execution. Measurement control, instrument drivers and
the qubit object are out of scope: they need QCoDeS instruments and
physical hardware.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import math
import os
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

PYCQED_SOURCE = "https://github.com/DiCarloLab-Delft/PycQED_py3"
PYCQED_PIN = "dcf05e699608ea434ddd727fe538ce7cfd9ece68"
PYCQED_VERSION = "0.3.0"
PYCQED_ENV_VAR = "TEXTLAYOUT_PYCQED"
PYCQED_CACHE_DIRNAME = "textlayout-pycqed"

#: Predeclared smoke-case truth (SI units). The sweep is f0 +/- span_hz.
HANGER_TRUTH: dict[str, float] = {
    "f0": 6.5e9,
    "Q": 8000.0,
    "Qe": 15000.0,
    "A": 1.0,
    "theta": 0.05,
    "phi_v": 0.0,
    "phi_0": 0.0,
    "slope": 1.0,
}
HANGER_N_POINTS = 401
HANGER_SPAN_HZ = 4.0e6
HANGER_NOISE_SEED = 20261202
HANGER_NOISE_SIGMA = 0.002

#: Acceptance gates for the recovered parameters (relative unless noted).
GATE_F0_REL = 1e-4
GATE_Q_REL = 0.02
GATE_QE_REL = 0.05
GATE_DIP_DEPTH_ABS = 0.005
GATE_RMS_RESIDUAL = 0.005


def dip_depth(q_loaded: float, q_external: float, amplitude: float, theta: float) -> float:
    """First-principles |S21| at resonance: slope and delay are unity at f0.

    From ``hanger_func_complex_SI`` with ``f == f0`` the slope correction is
    1 and the propagation-delay factor has unit modulus, so
    ``|S21(f0)| = A * |1 - (Q/Qe) * exp(i*theta)|``.
    """

    return float(amplitude * abs(1 - (q_loaded / q_external) * complex(math.cos(theta), math.sin(theta))))


class HangerInput(BaseModel):
    """Explicit SI inputs for the fixed hanger-resonator smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    f0_hz: float = Field(gt=0)
    q_loaded: float = Field(gt=0)
    q_external: float = Field(gt=0)
    amplitude: float = Field(gt=0)
    theta_rad: float = 0.0
    phi_v: float = 0.0
    phi_0: float = 0.0
    slope: float = 1.0
    n_points: int = Field(default=HANGER_N_POINTS, ge=11, strict=True)
    span_hz: float = Field(default=HANGER_SPAN_HZ, gt=0)
    noise_seed: int = Field(default=HANGER_NOISE_SEED, strict=True)
    noise_sigma: float = Field(default=HANGER_NOISE_SIGMA, ge=0)


class HangerFitAssessment(BaseModel):
    """Strict reading of a ``pycqed_fit.json`` produced by this adapter."""

    # ``populate_by_name`` lets the constructor take the field name even
    # though input JSON uses the ``schema`` alias (see ``record_schema``).
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    # ``schema`` is taken on BaseModel itself, so the fit-record schema string
    # lives under ``record_schema`` and is read from the JSON ``schema`` key.
    record_schema: str = Field(validation_alias="schema", pattern=r"^textlayout\.pycqed-hanger-fit\.v1$")
    fitted_f0_hz: float = Field(gt=0)
    fitted_q_loaded: float = Field(gt=0)
    fitted_q_external: float = Field(gt=0)
    fitted_amplitude: float = Field(gt=0)
    fitted_theta_rad: float
    f0_rel_error: float
    q_rel_error: float
    qe_rel_error: float
    dip_depth_abs_error: float
    rms_residual: float = Field(ge=0)
    all_gates_pass: bool


def default_input() -> HangerInput:
    """The one predeclared smoke case, from the module-level truth."""

    return HangerInput(
        f0_hz=HANGER_TRUTH["f0"],
        q_loaded=HANGER_TRUTH["Q"],
        q_external=HANGER_TRUTH["Qe"],
        amplitude=HANGER_TRUTH["A"],
        theta_rad=HANGER_TRUTH["theta"],
        phi_v=HANGER_TRUTH["phi_v"],
        phi_0=HANGER_TRUTH["phi_0"],
        slope=HANGER_TRUTH["slope"],
    )


def pycqed_version() -> str | None:
    """Top-level ``pycqed.__version__`` (light import: version only)."""

    try:
        module = importlib.import_module("pycqed")
    except Exception:
        return None
    version = getattr(module, "__version__", None)
    return str(version) if isinstance(version, str) else None


def discover_pycqed(explicit: str | None = None) -> str | None:
    """Return the installed ``pycqed`` package directory, or None.

    Order: explicit path, ``TEXTLAYOUT_PYCQED``, then the importable
    ``pycqed`` module. Discovery never installs, downloads, or executes
    any PycQED workload.
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(PYCQED_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        package = candidate / "pycqed" if candidate.name != "pycqed" else candidate
        if (package / "__init__.py").is_file():
            return str(package)
        if candidate.is_dir() and (candidate / "__init__.py").is_file():
            return str(candidate)
    try:
        spec = importlib.util.find_spec("pycqed")
    except (ImportError, ValueError, AttributeError):
        return None
    if spec is None or spec.origin is None:
        return None
    return str(Path(spec.origin).parent)


def pycqed_available(explicit: str | None = None) -> bool:
    """True only when the pinned PycQED 0.3.0 package is discoverable."""

    if discover_pycqed(explicit) is None:
        return False
    return pycqed_version() == PYCQED_VERSION


def assess_hanger_fit(fit: dict[str, Any]) -> HangerFitAssessment:
    """Validate a fit record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded errors, never trusted
    from the record's own ``all_gates_pass`` flag, so a tampered record
    cannot pass by editing the flag.
    """

    try:
        fitted = fit["fitted"]
        errors = fit["errors"]
        all_pass = (
            bool(fit["fit_success"])
            and abs(float(errors["f0_rel"])) <= GATE_F0_REL
            and abs(float(errors["Q_rel"])) <= GATE_Q_REL
            and abs(float(errors["Qe_rel"])) <= GATE_QE_REL
            and abs(float(errors["dip_abs"])) <= GATE_DIP_DEPTH_ABS
            and float(fit["rms_residual"]) <= GATE_RMS_RESIDUAL
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"PycQED fit record is missing required fields: {exc}") from exc
    return HangerFitAssessment(
        record_schema=fit["schema"],
        fitted_f0_hz=float(fitted["f0"]),
        fitted_q_loaded=float(fitted["Ql"]),
        fitted_q_external=float(fitted["Qe"]),
        fitted_amplitude=float(fitted["A"]),
        fitted_theta_rad=float(fitted["theta"]),
        f0_rel_error=float(errors["f0_rel"]),
        q_rel_error=float(errors["Q_rel"]),
        qe_rel_error=float(errors["Qe_rel"]),
        dip_depth_abs_error=float(errors["dip_abs"]),
        rms_residual=float(fit["rms_residual"]),
        all_gates_pass=all_pass,
    )


def _rel_error(fitted: float, truth: float) -> float:
    return (fitted - truth) / truth


@dataclass(frozen=True, slots=True)
class PycqedAdapter:
    """Fixed-probe PycQED adapter satisfying ``SolverAdapter``."""

    name: str = "pycqed"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_pycqed(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return pycqed_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed hanger smoke-case inputs; no fit is executed here.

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
                solver="pycqed",
                readiness_level=0,
                reason=f"PycQED probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="pycqed",
                readiness_level=0,
                reason=f"PycQED probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        payload = out / "pycqed_input.json"
        payload.write_text(
            default_input().model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        return SimulationResult(
            status="prepared",
            solver="pycqed",
            readiness_level=2,
            reason="PycQED hanger probe inputs prepared; no fit executed.",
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
        """Generate synthetic S21 and fit it back with PycQED's own model."""

        _ = (executable, timeout_seconds)
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="pycqed",
                readiness_level=prepared.readiness_level,
                reason="Prepared PycQED run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = HangerInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="pycqed",
                readiness_level=prepared.readiness_level,
                reason=f"PycQED probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available():
            return SimulationResult(
                status="skipped",
                solver="pycqed",
                readiness_level=prepared.readiness_level,
                reason=(
                    "PycQED 0.3.0 is not installed; returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        try:
            import lmfit
            import numpy as np

            from pycqed.analysis import fitting_models as fm
        except ImportError as exc:
            return SimulationResult(
                status="skipped",
                solver="pycqed",
                readiness_level=prepared.readiness_level,
                reason=(
                    "PycQED fit dependency is not importable "
                    f"({type(exc).__name__}: {exc}); returning "
                    "SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            truth = {
                "f0": inputs.f0_hz,
                "Q": inputs.q_loaded,
                "Qe": inputs.q_external,
                "A": inputs.amplitude,
                "theta": inputs.theta_rad,
                "phi_v": inputs.phi_v,
                "phi_0": inputs.phi_0,
                "slope": inputs.slope,
            }
            freq = truth["f0"] + np.linspace(
                -inputs.span_hz, inputs.span_hz, inputs.n_points
            )
            clean = fm.hanger_func_complex_SI(
                freq,
                truth["f0"],
                truth["Q"],
                truth["Qe"],
                truth["A"],
                truth["theta"],
                truth["phi_v"],
                truth["phi_0"],
                truth["slope"],
            )
            rng = np.random.default_rng(inputs.noise_seed)
            data = clean + (
                rng.normal(0, inputs.noise_sigma, inputs.n_points)
                + 1j * rng.normal(0, inputs.noise_sigma, inputs.n_points)
            )
            f0_guess = float(freq[int(np.argmin(np.abs(data)))])
            params = lmfit.Parameters()
            params.add("f0", value=f0_guess, min=float(freq[0]), max=float(freq[-1]))
            params.add("Ql", value=5000.0, min=1.0, max=50e6)
            params.add("Qe", value=10000.0, min=1.0, max=50e6)
            params.add("A", value=float(np.max(np.abs(data))), min=0.1, max=2.0)
            # Nonzero seeds on purpose: with theta == phi_v == phi_0 == 0,
            # leastsq stalls at the initial point (nfev 15, no movement)
            # because zero-valued parameters get zero finite-difference
            # steps; verified 2026-12-02 against the pinned PycQED.
            params.add("theta", value=0.01, min=-math.pi / 2, max=math.pi / 2)
            params.add("phi_v", value=1e-9)
            params.add("phi_0", value=0.01)
            params.add("alpha", value=1.0)
            initial = {key: float(par.value) for key, par in params.items()}
            minimizer = lmfit.Minimizer(
                fm.residual_complex_fcn,
                params,
                fcn_args=(fm.hanger_func_complex_SI_pars, freq, data),
            )
            fit_out = minimizer.minimize(method="leastsq")
            fitted = {key: float(par.value) for key, par in fit_out.params.items()}
            resid = fm.residual_complex_fcn(
                fit_out.params, fm.hanger_func_complex_SI_pars, freq, data
            )
            rms = float(np.sqrt(np.mean(np.asarray(resid) ** 2)))
            dip_truth = dip_depth(truth["Q"], truth["Qe"], truth["A"], truth["theta"])
            dip_fit = dip_depth(fitted["Ql"], fitted["Qe"], fitted["A"], fitted["theta"])
            errors = {
                "f0_rel": _rel_error(fitted["f0"], truth["f0"]),
                "Q_rel": _rel_error(fitted["Ql"], truth["Q"]),
                "Qe_rel": _rel_error(fitted["Qe"], truth["Qe"]),
                "dip_abs": dip_fit - dip_truth,
            }
            gates = {
                "f0": abs(errors["f0_rel"]) <= GATE_F0_REL,
                "Q": abs(errors["Q_rel"]) <= GATE_Q_REL,
                "Qe": abs(errors["Qe_rel"]) <= GATE_QE_REL,
                "dip_depth": abs(errors["dip_abs"]) <= GATE_DIP_DEPTH_ABS,
                "rms_residual": rms <= GATE_RMS_RESIDUAL,
                "fit_success": bool(fit_out.success),
            }
            record = {
                "schema": "textlayout.pycqed-hanger-fit.v1",
                "engine": (
                    "pycqed.analysis.fitting_models.hanger_func_complex_SI + "
                    "residual_complex_fcn / hanger_func_complex_SI_pars via lmfit"
                ),
                "pycqed_version": pycqed_version(),
                "lmfit_version": lmfit.__version__,
                "numpy_version": np.__version__,
                "truth": truth,
                "initial_guess": initial,
                "fitted": fitted,
                "param_stderr": {
                    key: (
                        float(par.stderr)
                        if par.stderr is not None
                        else None
                    )
                    for key, par in fit_out.params.items()
                },
                "errors": errors,
                "gates": {
                    "f0_rel": GATE_F0_REL,
                    "Q_rel": GATE_Q_REL,
                    "Qe_rel": GATE_QE_REL,
                    "dip_abs": GATE_DIP_DEPTH_ABS,
                    "rms": GATE_RMS_RESIDUAL,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "rms_residual": rms,
                "reduced_chi2": float(fit_out.redchi),
                "nfev": int(fit_out.nfev),
                "fit_success": bool(fit_out.success),
                "sweep": {
                    "n_points": inputs.n_points,
                    "span_hz": inputs.span_hz,
                    "f_start_hz": float(freq[0]),
                    "f_stop_hz": float(freq[-1]),
                },
                "noise": {
                    "seed": inputs.noise_seed,
                    "sigma": inputs.noise_sigma,
                },
                "first_principles_dip_depth": {
                    "analytic_truth": dip_truth,
                    "analytic_from_fitted": dip_fit,
                },
            }
            np.savetxt(
                out / "pycqed_s21.csv",
                np.column_stack([freq, data.real, data.imag]),
                delimiter=",",
                header="f_hz,s21_real,s21_imag",
                comments="",
            )
            fit_path = out / "pycqed_fit.json"
            fit_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(fit_path, "PycQED fit record")
            require_artifact(out / "pycqed_s21.csv", "PycQED S21 sweep")
        except (OSError, ValueError, RuntimeError) as exc:
            return SimulationResult(
                status="failed",
                solver="pycqed",
                readiness_level=prepared.readiness_level,
                reason=f"PycQED hanger fit failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "fitted_f0_hz": fitted["f0"],
            "fitted_q_loaded": fitted["Ql"],
            "fitted_q_external": fitted["Qe"],
            "fitted_amplitude": fitted["A"],
            "fitted_theta_rad": fitted["theta"],
            "f0_rel_error": errors["f0_rel"],
            "q_rel_error": errors["Q_rel"],
            "qe_rel_error": errors["Qe_rel"],
            "dip_depth_abs_error": errors["dip_abs"],
            "rms_residual": rms,
            "all_gates_pass": all_pass,
            "truth_f0_hz": truth["f0"],
            "truth_q_loaded": truth["Q"],
            "truth_q_external": truth["Qe"],
            "pycqed_version": record["pycqed_version"],
            "lmfit_version": record["lmfit_version"],
        }
        artifacts.update(
            {
                "fit": str(out / "pycqed_fit.json"),
                "s21": str(out / "pycqed_s21.csv"),
            }
        )
        return SimulationResult(
            status="executed",
            solver="pycqed",
            readiness_level=4 if all_pass else 3,
            reason=(
                "PycQED 0.3.0 hanger fit executed; recovered f0/Q/Qe within "
                "gates."
                if all_pass
                else "PycQED 0.3.0 hanger fit executed; one or more gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                fitted["f0"], truth["f0"], GATE_F0_REL * 100.0, "hanger f0"
            ),
            warnings=(
                "Synthetic S21 generated from PycQED's own hanger model at "
                "predeclared truth; not a measured device.",
            ),
            return_code=0,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"pycqed {record['pycqed_version']}",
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

    def parse(self, output: Path) -> HangerFitAssessment:
        """Read a ``pycqed_fit.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "pycqed_fit.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"PycQED fit record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("PycQED fit record is not a JSON object")
        return assess_hanger_fit(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "pycqed"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: a hanger-resonator S21 fit recovers the
        predeclared f0/Q/Qe within the stated gates, with a
        first-principles dip-depth check. No measurement, EM, or
        full-toolkit claim is implied.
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
            "schema": "textlayout.pycqed-adapter-evidence.v1",
            "solver": "pycqed",
            "required_pycqed_version": PYCQED_VERSION,
            "source_pin": PYCQED_PIN,
            "quantity": "hanger-resonator S21 fit recovery of f0/Q/Qe vs predeclared truth",
            "gates": {
                "f0_rel": GATE_F0_REL,
                "Q_rel": GATE_Q_REL,
                "Qe_rel": GATE_QE_REL,
                "dip_depth_abs": GATE_DIP_DEPTH_ABS,
                "rms_residual": GATE_RMS_RESIDUAL,
            },
            "status": status.value,
            "parser": "textlayout.solvers.pycqed_adapter.PycqedAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "GATE_DIP_DEPTH_ABS",
    "GATE_F0_REL",
    "GATE_QE_REL",
    "GATE_Q_REL",
    "GATE_RMS_RESIDUAL",
    "HANGER_N_POINTS",
    "HANGER_NOISE_SEED",
    "HANGER_NOISE_SIGMA",
    "HANGER_SPAN_HZ",
    "HANGER_TRUTH",
    "HangerFitAssessment",
    "HangerInput",
    "PYCQED_CACHE_DIRNAME",
    "PYCQED_ENV_VAR",
    "PYCQED_PIN",
    "PYCQED_SOURCE",
    "PYCQED_VERSION",
    "PycqedAdapter",
    "assess_hanger_fit",
    "default_input",
    "dip_depth",
    "discover_pycqed",
    "pycqed_available",
    "pycqed_version",
]
