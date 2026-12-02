"""Worked-example plugin adapter for the plugin development guide.

GUIDE EXAMPLE ONLY — not a real tool integration and not one of the 100
checklist items. :class:`SampleLcAdapter` wraps the bundled
``docs/guidebook/examples/sample-lc/sample_lc.py`` script (installed as the
``sample-lc`` executable under ``$HOME/.cache/textlayout-sample-lc/``) as a
:class:`~textlayout.solvers.base.SolverAdapter`, so the guide can walk the
whole on-demand plugin contract against code that actually runs:

* ``discover`` / ``available`` — locate the executable without executing a
  workload (env var, then ``PATH``, then ``.tools`` /
  ``$HOME/.cache/textlayout-*``, mirroring
  :mod:`textlayout.integrations.inventory`);
* ``prepare`` — write the fixed smoke-case inputs, no execution;
* ``execute`` — run the executable via
  :func:`~textlayout.solvers.base.run_subprocess`, keep its stdout/stderr
  logs, and parse the solver-owned output files;
* ``parse`` / ``verify`` — re-read the output record and recompute the
  acceptance gate from the recorded numbers (never trust the record's own
  pass flag);
* ``to_evidence`` — map the result onto the shared evidence vocabulary.

Evidence ceiling
----------------
The comparison source here is the closed-form lumped-resonator formula
``f0 = 1 / (2*pi*sqrt(L*C))`` — the same formula family the script uses to
place its search bracket. That makes the comparison a *self-consistency*
check of the numeric minimiser, not physics validation of a device. The
adapter therefore caps its evidence at ``SIMULATION_EXECUTED`` even when
every gate passes; it never emits ``PHYSICS_VERIFIED``. A real plugin earns
``PHYSICS_VERIFIED`` only by comparing against an *independent* source
(upstream documentation, a measured device, or a different method) within a
stated tolerance. See ``docs/guidebook/plugin-development.md``.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus
from textlayout.integrations.inventory import tool_cache_roots
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact, run_subprocess

SAMPLE_LC_VERSION = "0.1.0"
SAMPLE_LC_EXECUTABLE = "sample-lc"
SAMPLE_LC_ENV_VAR = "TEXTLAYOUT_SAMPLE_LC"
SAMPLE_LC_CACHE_DIRNAME = "textlayout-sample-lc"
SAMPLE_LC_RESULT_SCHEMA = "textlayout.sample-lc-result.v1"
SAMPLE_LC_EVIDENCE_SCHEMA = "textlayout.sample-lc-adapter-evidence.v1"

#: Acceptance gate: minimised resonance vs closed form, relative error.
GATE_F0_REL = 0.001

#: The one predeclared smoke case (L = 2.0 nH, C = 0.352 pF -> f0 ~ 5.998 GHz,
#: the project's 6 GHz resonator theme).
SMOKE_INDUCTANCE_NH = 2.0
SMOKE_CAPACITANCE_PF = 0.352


def analytic_f0_hz(inductance_nh: float, capacitance_pf: float) -> float:
    """Closed-form lumped-resonator resonance ``f0 = 1 / (2*pi*sqrt(L*C))``."""

    return 1.0 / (2.0 * math.pi * math.sqrt(inductance_nh * 1e-9 * capacitance_pf * 1e-12))


class SampleLcInput(BaseModel):
    """Typed smoke-case inputs written by :meth:`SampleLcAdapter.prepare`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    inductance_nh: float = Field(default=SMOKE_INDUCTANCE_NH, gt=0)
    capacitance_pf: float = Field(default=SMOKE_CAPACITANCE_PF, gt=0)


class SampleLcAssessment(BaseModel):
    """Judgement of one ``sample-lc`` output record against the gate."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record_schema: str
    inductance_nh: float
    capacitance_pf: float
    analytic_f0_hz: float
    extracted_f0_hz: float
    f0_rel_error: float
    impedance_min_ohm: float
    n_evaluations: int
    all_gates_pass: bool


def default_input() -> SampleLcInput:
    """The one predeclared smoke case."""

    return SampleLcInput()


def discover_sample_lc(explicit: str | None = None) -> str | None:
    """Return the installed ``sample-lc`` executable path, or None.

    Order: explicit path, ``TEXTLAYOUT_SAMPLE_LC`` (a file path or a command
    name), ``sample-lc`` on ``PATH``, then ``.tools`` and
    ``$HOME/.cache/textlayout-*``. Discovery never installs, downloads, or
    executes any workload — not even ``--version`` (see :func:`sample_lc_available`).
    """

    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env = os.environ.get(SAMPLE_LC_ENV_VAR)
    if env:
        candidates.append(Path(env).expanduser())
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
        resolved = shutil.which(str(candidate))
        if resolved:
            return resolved
    resolved = shutil.which(SAMPLE_LC_EXECUTABLE)
    if resolved:
        return resolved
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for pattern in (
            SAMPLE_LC_EXECUTABLE,
            f"*/{SAMPLE_LC_EXECUTABLE}",
            f"*/bin/{SAMPLE_LC_EXECUTABLE}",
            f"*/*/{SAMPLE_LC_EXECUTABLE}",
        ):
            for candidate in sorted(root.glob(pattern)):
                try:
                    if candidate.is_file() and os.access(candidate, os.X_OK):
                        return str(candidate)
                except OSError:
                    continue
    return None


def _launch_command(executable_path: str) -> list[str]:
    """How to invoke a discovered tool: scripts via the interpreter, binaries directly.

    A tool installed as a Python script (a ``#!`` line naming python, as the
    sample is) cannot be executed directly on every platform — Windows has
    no shebang support — so it is launched as ``[sys.executable, path]``.
    A compiled binary is launched as ``[path]``. The rule is decided from
    the file's own first line, never from its name or location.
    """

    try:
        with Path(executable_path).open("rb") as handle:
            first_line = handle.readline(256)
    except OSError:
        return [executable_path]
    if first_line.startswith(b"#!") and b"python" in first_line:
        return [sys.executable, executable_path]
    return [executable_path]


def sample_lc_available(explicit: str | None = None) -> bool:
    """True only when the pinned ``sample-lc`` 0.1.0 is discoverable.

    This runs the executable's ``--version`` probe (a version probe, not a
    workload); :func:`discover_sample_lc` alone never executes anything.
    """

    executable = discover_sample_lc(explicit)
    if executable is None:
        return False
    try:
        probed = subprocess.run(
            [*_launch_command(executable), "--version"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probed.returncode == 0 and probed.stdout.strip() == (
        f"{SAMPLE_LC_EXECUTABLE} {SAMPLE_LC_VERSION}"
    )


def assess_sample_lc(record: dict[str, Any]) -> SampleLcAssessment:
    """Validate a ``sample-lc`` result record and judge it against the gate.

    The gate is recomputed here from the recorded numbers, never trusted
    from the record's own pass flag (the record carries none), so a tampered
    record cannot pass by editing a flag.
    """

    try:
        schema = record["schema"]
        version = record["version"]
        inductance_nh = float(record["inductance_nh"])
        capacitance_pf = float(record["capacitance_pf"])
        extracted_f0_hz = float(record["frequency_hz"])
        impedance_min = float(record["impedance_min_ohm"])
        n_evaluations = int(record["n_evaluations"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"sample-lc result record is missing required fields: {exc}") from exc
    if schema != SAMPLE_LC_RESULT_SCHEMA:
        raise ValueError(f"sample-lc result schema mismatch: {schema!r}")
    if version != SAMPLE_LC_VERSION:
        raise ValueError(f"sample-lc version mismatch: {version!r}")
    analytic = analytic_f0_hz(inductance_nh, capacitance_pf)
    rel_error = (extracted_f0_hz - analytic) / analytic
    return SampleLcAssessment(
        record_schema=schema,
        inductance_nh=inductance_nh,
        capacitance_pf=capacitance_pf,
        analytic_f0_hz=analytic,
        extracted_f0_hz=extracted_f0_hz,
        f0_rel_error=rel_error,
        impedance_min_ohm=impedance_min,
        n_evaluations=n_evaluations,
        all_gates_pass=abs(rel_error) <= GATE_F0_REL and math.isfinite(impedance_min),
    )


@dataclass(frozen=True, slots=True)
class SampleLcAdapter:
    """Fixed-probe sample adapter satisfying ``SolverAdapter``."""

    name: str = "sample-lc"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_sample_lc(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return sample_lc_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed LC smoke-case inputs; no execution happens here.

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
                solver="sample-lc",
                readiness_level=0,
                reason=f"sample-lc probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="sample-lc",
                readiness_level=0,
                reason=f"sample-lc probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        payload = out / "sample_lc_input.json"
        payload.write_text(default_input().model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="sample-lc",
            readiness_level=2,
            reason="sample-lc LC probe inputs prepared; no execution yet.",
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
        """Run the installed ``sample-lc`` executable on the prepared inputs."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="sample-lc",
                readiness_level=prepared.readiness_level,
                reason="Prepared sample-lc run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        # The subprocess runs with cwd=out, so every path handed to it must be
        # absolute: a relative output_dir would make the script resolve its
        # --output/--sweep against out/ instead of the caller's directory.
        out = out.resolve()
        artifacts = dict(prepared.artifacts)
        try:
            inputs = SampleLcInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="sample-lc",
                readiness_level=prepared.readiness_level,
                reason=f"sample-lc probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="sample-lc",
                readiness_level=prepared.readiness_level,
                reason=(
                    "sample-lc 0.1.0 is not installed; returning SKIPPED_SOLVER_ABSENT. "
                    "Install it from the manifest in "
                    "docs/guidebook/examples/sample-lc/sample-lc-plugin.json."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        executable_path = self.discover(executable)
        assert executable_path is not None  # available() just proved it exists
        result_path = out / "sample_lc_result.json"
        sweep_path = out / "sample_lc_sweep.csv"
        started_command: tuple[str, ...] = (
            *_launch_command(executable_path),
            "--inductance-nh",
            repr(inputs.inductance_nh),
            "--capacitance-pf",
            repr(inputs.capacitance_pf),
            "--output",
            str(result_path),
            "--sweep",
            str(sweep_path),
        )
        try:
            execution = run_subprocess(
                list(started_command),
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="sample_lc",
            )
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            return SimulationResult(
                status="failed",
                solver="sample-lc",
                readiness_level=prepared.readiness_level,
                reason=f"sample-lc execution failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if execution.returncode != 0:
            return SimulationResult(
                status="failed",
                solver="sample-lc",
                readiness_level=prepared.readiness_level,
                reason=f"sample-lc exited with code {execution.returncode}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=execution.runtime_seconds,
            )
        try:
            require_artifact(result_path, "sample-lc result record")
            require_artifact(sweep_path, "sample-lc sweep")
            assessment = self.parse(result_path)
        except (OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="sample-lc",
                readiness_level=prepared.readiness_level,
                reason=f"sample-lc output is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
                command=execution.command,
                return_code=execution.returncode,
                runtime_seconds=execution.runtime_seconds,
            )
        all_pass = assessment.all_gates_pass
        quantities: dict[str, Any] = {
            "extracted_f0_hz": assessment.extracted_f0_hz,
            "analytic_f0_hz": assessment.analytic_f0_hz,
            "f0_rel_error": assessment.f0_rel_error,
            "impedance_min_ohm": assessment.impedance_min_ohm,
            "n_evaluations": assessment.n_evaluations,
            "all_gates_pass": all_pass,
            "inductance_nh": assessment.inductance_nh,
            "capacitance_pf": assessment.capacitance_pf,
            "sample_lc_version": SAMPLE_LC_VERSION,
        }
        artifacts.update(
            {
                "result": str(result_path),
                "sweep": str(sweep_path),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="sample-lc",
            readiness_level=4 if all_pass else 3,
            reason=(
                "sample-lc 0.1.0 LC resonance executed; minimised f0 within gate."
                if all_pass
                else "sample-lc 0.1.0 LC resonance executed; gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                assessment.extracted_f0_hz,
                assessment.analytic_f0_hz,
                GATE_F0_REL * 100.0,
                "series-LC resonance f0",
            ),
            warnings=(
                "Worked example only: the comparison is a self-consistency check "
                "of the numeric minimiser against the closed-form formula, not "
                "physics validation of any device.",
            ),
            command=execution.command,
            return_code=execution.returncode,
            runtime_seconds=execution.runtime_seconds,
            solver_version=f"sample-lc {SAMPLE_LC_VERSION}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> SampleLcAssessment:
        """Read a ``sample_lc_result.json`` and judge it against the gate."""

        path = Path(output)
        if path.is_dir():
            path = path / "sample_lc_result.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"sample-lc result record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("sample-lc result record is not a JSON object")
        return assess_sample_lc(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "sample-lc"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is deliberately capped: a passing gate proves the
        execute -> parse -> compare *plumbing* works, and nothing about a
        device. ``PHYSICS_VERIFIED`` is never emitted for this worked
        example; a real plugin earns it only with an independent comparison
        source. See the module docstring.
        """

        if result.status == "skipped":
            status = EvidenceStatus.SKIPPED_SOLVER_ABSENT
        elif result.status == "prepared":
            status = EvidenceStatus.SIMULATION_INPUT_PREPARED
        elif result.status == "failed":
            status = EvidenceStatus.FAILED
        elif self.verify(result):
            status = EvidenceStatus.SIMULATION_EXECUTED
        elif result.status == "executed":
            status = EvidenceStatus.SIMULATION_INVALID
        else:
            status = EvidenceStatus.FAILED
        return {
            "schema": SAMPLE_LC_EVIDENCE_SCHEMA,
            "solver": "sample-lc",
            "required_sample_lc_version": SAMPLE_LC_VERSION,
            "worked_example": True,
            "claim_ceiling": (
                "SIMULATION_EXECUTED: the comparison source is the same closed-form "
                "formula family the script uses to place its search bracket, so a "
                "passing gate is a self-consistency check of the numeric minimiser, "
                "not physics validation. Do not cite this record as device evidence."
            ),
            "quantity": "series-LC resonance f0: numerically minimised |Z| vs closed form",
            "gates": {"f0_rel": GATE_F0_REL},
            "status": status.value,
            "parser": "textlayout.solvers.sample_lc_adapter.SampleLcAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "GATE_F0_REL",
    "SAMPLE_LC_CACHE_DIRNAME",
    "SAMPLE_LC_ENV_VAR",
    "SAMPLE_LC_EXECUTABLE",
    "SAMPLE_LC_RESULT_SCHEMA",
    "SAMPLE_LC_VERSION",
    "SMOKE_CAPACITANCE_PF",
    "SMOKE_INDUCTANCE_NH",
    "SampleLcAdapter",
    "SampleLcAssessment",
    "SampleLcInput",
    "analytic_f0_hz",
    "assess_sample_lc",
    "default_input",
    "discover_sample_lc",
    "sample_lc_available",
]
