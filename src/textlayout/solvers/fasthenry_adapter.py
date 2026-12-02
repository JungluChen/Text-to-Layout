"""Typed FastHenry adapter: single-bar inductance probe.

FastHenry is the M.I.T. inductance solver (multipole-accelerated
partial-element equivalent-circuit extraction), maintained for Linux by
FastFieldSolvers S.R.L. as ``ediloren/FastHenry2`` (master branch,
FastHenry 3.0.1). The bounded scope is the one hardware-free numeric
surface it exposes that can be executed on this machine and checked
against exact first-principles references: a single straight copper bar
of 100 mm x 1 mm x 1 mm at 1 kHz, modelled as one filament (uniform
current), whose resistance is exactly ``R = l / (sigma * w * h)`` and
whose self-inductance follows the Grover rectangular-bar formula. The
adapter generates the input deterministically, runs the pinned
FastHenry 3.0.1 binary, parses the 1x1 impedance matrix from ``Zc.mat``,
and gates resistance and inductance against those references. Ground
planes, mutual inductance, the superconducting WRCad branch, and the
rest of the toolkit are out of scope; the pre-existing ``run_fasthenry``
surface lives in ``textlayout.simulation.runners`` and keeps its own
evidence.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from textlayout.evidence.contract import EvidenceStatus
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.simulation.runners import _FASTHENRY_NAMES, find_executable
from textlayout.solvers.base import require_artifact, run_subprocess

FASTHENRY_SOURCE = "https://github.com/ediloren/FastHenry2"
FASTHENRY_VERSION = "3.0.1"
FASTHENRY_COMMIT = "363e43ed57ad3b9affa11cba5a86624fad0edaa9"
FASTHENRY_SOURCE_SHA256 = (
    "b9d1fdb48a958940ad6f28cd9f8ecb32df301ab0eb1c6d50bec5b23b9575ef03"
)
FASTHENRY_ENV_VAR = "TEXTLAYOUT_FASTHENRY"
FASTHENRY_CACHE_DIRNAME = "textlayout-fasthenry"

#: Fixed smoke case: a single straight copper bar, 100 mm long with a
#: 1 mm x 1 mm cross-section, modelled as one filament (``nwinc=1
#: nhinc=1``, uniform current) at 1 kHz. At 1 kHz the copper skin depth
#: is 2.09 mm, over 4x the 0.5 mm half-width, so the DC resistance
#: formula and the DC self-inductance formula apply.
BAR_LENGTH_M = 0.100
BAR_WIDTH_M = 0.001
BAR_HEIGHT_M = 0.001
BAR_FREQUENCY_HZ = 1000.0
SIGMA_COPPER_S_PER_M = 5.8e7

#: Vacuum permeability, exact in SI (H/m).
MU_0_H_PER_M = 4.0 * math.pi * 1e-7

#: Acceptance gates for the solver values against the references. The
#: isolated 3.0.1 build on this machine agrees to 1.2e-6 on resistance
#: and 2.0e-4 on inductance (see ``docs/integrations/fasthenry2.md``),
#: so the 1% / 2% gates sit ~100x above the observed error while still
#: rejecting a wrong geometry, units, or binary.
GATE_MAX_REL_RESISTANCE_ERROR = 0.01
GATE_MAX_REL_INDUCTANCE_ERROR = 0.02

_VERSION_RE = re.compile(r"FastHenry Version (\d+\.\d+\.\d+)")
_ZC_HEADING_RE = re.compile(
    r"Impedance matrix for frequency\s*=\s*"
    r"([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)\s+(\d+)\s*x\s*(\d+)"
)
_NUMBER_RE = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")


def analytic_resistance_ohm(
    length_m: float = BAR_LENGTH_M,
    width_m: float = BAR_WIDTH_M,
    height_m: float = BAR_HEIGHT_M,
    sigma_s_per_m: float = SIGMA_COPPER_S_PER_M,
) -> float:
    """Exact DC resistance of a uniform bar, ``R = l / (sigma * w * h)``."""

    return length_m / (sigma_s_per_m * width_m * height_m)


def grover_inductance_h(
    length_m: float = BAR_LENGTH_M,
    width_m: float = BAR_WIDTH_M,
    height_m: float = BAR_HEIGHT_M,
) -> float:
    """Grover rectangular-bar self-inductance (long-bar approximation).

    ``L = (mu0 * l / 2pi) * [ln(2l/(w+h)) + 0.5 + 0.2235*(w+h)/l]``
    (Grover 1946). Valid for ``l >> w, h``; here ``l/(w+h) = 50``.
    """

    return (MU_0_H_PER_M * length_m / (2.0 * math.pi)) * (
        math.log(2.0 * length_m / (width_m + height_m))
        + 0.5
        + 0.2235 * (width_m + height_m) / length_m
    )


def bar_input_text() -> str:
    """Return the ``.inp`` contents for the bar probe.

    Units are millimetres and conductivity is in 1/(mm*ohm), copper
    5.8e4, exactly as in section 1.1 of the FastHenry User Guide. The
    first line is the (ignored) title line; the file ends with ``.end``.
    """

    return (
        "* Text-to-Layout FastHenry bar probe: single straight copper bar,"
        " 100 mm x 1 mm x 1 mm\n"
        "* Units are millimetres; conductivity in 1/(mm*ohm), copper 5.8e4"
        " (guide section 1.1).\n"
        ".Units MM\n"
        ".Default z=0 sigma=5.8e4\n"
        "N1 x=0 y=0 z=0\n"
        "N2 x=100 y=0 z=0\n"
        "E1 N1 N2 w=1 h=1 nwinc=1 nhinc=1\n"
        ".external N1 N2\n"
        ".freq fmin=1e3 fmax=1e3 ndec=1\n"
        ".end\n"
    )


class BarInput(BaseModel):
    """Explicit inputs for the fixed single-bar smoke case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    fasthenry_version: str = Field(default=FASTHENRY_VERSION, pattern=r"^3\.0\.1$")
    fasthenry_commit: str = Field(
        default=FASTHENRY_COMMIT, min_length=40, max_length=40
    )
    source_archive_sha256: str = Field(
        default=FASTHENRY_SOURCE_SHA256, min_length=64, max_length=64
    )
    input_file: str = Field(default="bar.inp")
    bar_length_m: float = Field(default=BAR_LENGTH_M, gt=0)
    bar_width_m: float = Field(default=BAR_WIDTH_M, gt=0)
    bar_height_m: float = Field(default=BAR_HEIGHT_M, gt=0)
    sigma_copper_s_per_m: float = Field(default=SIGMA_COPPER_S_PER_M, gt=0)
    frequency_hz: float = Field(default=BAR_FREQUENCY_HZ, gt=0)
    analytic_resistance_ohm: float = Field(default=analytic_resistance_ohm(), gt=0)
    grover_inductance_h: float = Field(default=grover_inductance_h(), gt=0)


class FastHenryRunAssessment(BaseModel):
    """Strict reading of a ``fasthenry_run.json`` produced by this adapter."""

    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, populate_by_name=True
    )
    record_schema: str = Field(
        validation_alias="schema", pattern=r"^textlayout\.fasthenry-bar-run\.v1$"
    )
    resistance_ohm: float = Field(gt=0)
    inductance_h: float = Field(gt=0)
    analytic_resistance_ohm: float = Field(gt=0)
    grover_inductance_h: float = Field(gt=0)
    rel_resistance_error: float = Field(ge=0)
    rel_inductance_error: float = Field(ge=0)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


def default_input() -> BarInput:
    """The one predeclared smoke case, from the module-level truth."""

    return BarInput()


def parse_impedance_zcmat(text: str) -> tuple[float, float, float]:
    """Parse the first 1x1 impedance block of a FastHenry ``Zc.mat``.

    Returns ``(frequency_hz, re_ohm, im_ohm)``. The block looks like::

        Impedance matrix for frequency = 1000 1 x 1
            0.00172414  +0.000641967j

    A block that is not 1x1, has no data line, or carries non-finite
    values is a hard parser failure, never a number.
    """

    lines = text.splitlines()
    for index, line in enumerate(lines):
        match = _ZC_HEADING_RE.search(line)
        if match is None:
            continue
        frequency = float(match.group(1))
        rows, cols = int(match.group(2)), int(match.group(3))
        if (rows, cols) != (1, 1):
            raise ValueError(
                f"expected a 1x1 FastHenry impedance matrix, found {rows}x{cols}"
            )
        if not math.isfinite(frequency) or frequency <= 0:
            raise ValueError("non-positive frequency in FastHenry impedance matrix")
        for entry in lines[index + 1 :]:
            if "j" not in entry:
                continue
            numbers = _NUMBER_RE.findall(entry)
            if len(numbers) < 2:
                continue
            re_ohm, im_ohm = float(numbers[0]), float(numbers[1])
            if not (math.isfinite(re_ohm) and math.isfinite(im_ohm)):
                raise ValueError("non-finite value in FastHenry impedance matrix")
            if re_ohm < 0:
                raise ValueError(
                    "non-physical impedance matrix: negative resistance "
                    f"{re_ohm:g} ohm (unconverged or invalid solve)"
                )
            return frequency, re_ohm, im_ohm
        raise ValueError("no impedance entry after FastHenry matrix heading")
    raise ValueError("missing 'Impedance matrix for frequency' heading")


def discover_fasthenry(explicit: str | None = None) -> str | None:
    """Return the discovered FastHenry binary path, or None.

    Order: explicit path, ``TEXTLAYOUT_FASTHENRY``, PATH and the
    repository ``.tools`` tree (via ``textlayout.simulation.runners``),
    then the isolated install at
    ``$HOME/.cache/textlayout-fasthenry/install/bin/fasthenry``.
    Discovery never installs, downloads, or executes any FastHenry
    workload beyond its ``-h`` version probe.
    """

    found = find_executable(_FASTHENRY_NAMES, explicit, env_var=FASTHENRY_ENV_VAR)
    if found is not None:
        return found
    cache_binary = (
        Path.home()
        / ".cache"
        / FASTHENRY_CACHE_DIRNAME
        / "install"
        / "bin"
        / "fasthenry"
    )
    if cache_binary.is_file() and os.access(cache_binary, os.X_OK):
        return str(cache_binary)
    return None


def fasthenry_version(explicit: str | None = None) -> str | None:
    """Version string reported by the discovered FastHenry binary, or None."""

    executable = discover_fasthenry(explicit)
    if executable is None:
        return None
    try:
        completed = subprocess.run(
            [executable, "-h"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _VERSION_RE.search(completed.stdout + "\n" + completed.stderr)
    return match.group(1) if match else None


def fasthenry_available(explicit: str | None = None) -> bool:
    """True only when the pinned FastHenry 3.0.1 binary is discoverable."""

    if discover_fasthenry(explicit) is None:
        return False
    return fasthenry_version(explicit) == FASTHENRY_VERSION


def assess_fasthenry_run(run: dict[str, Any]) -> FastHenryRunAssessment:
    """Validate a run record and judge it against the acceptance gates.

    The gates are recomputed here from the recorded errors, never
    trusted from the record's own ``all_gates_pass`` flag, so a tampered
    record cannot pass by editing the flag.
    """

    try:
        results = run["results"]
        all_pass = (
            bool(results["solver_success"])
            and int(results["return_code"]) == 0
            and float(results["rel_resistance_error"]) <= GATE_MAX_REL_RESISTANCE_ERROR
            and float(results["rel_inductance_error"]) <= GATE_MAX_REL_INDUCTANCE_ERROR
            and float(results["resistance_ohm"]) > 0
            and float(results["inductance_h"]) > 0
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(
            f"FastHenry run record is missing required fields: {exc}"
        ) from exc
    return FastHenryRunAssessment(
        record_schema=run["schema"],
        resistance_ohm=float(results["resistance_ohm"]),
        inductance_h=float(results["inductance_h"]),
        analytic_resistance_ohm=float(results["analytic_resistance_ohm"]),
        grover_inductance_h=float(results["grover_inductance_h"]),
        rel_resistance_error=float(results["rel_resistance_error"]),
        rel_inductance_error=float(results["rel_inductance_error"]),
        return_code=int(results["return_code"]),
        solver_success=bool(results["solver_success"]),
        all_gates_pass=all_pass,
    )


@dataclass(frozen=True, slots=True)
class FastHenryAdapter:
    """Fixed-probe FastHenry adapter satisfying ``SolverAdapter``."""

    name: str = "fasthenry"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_fasthenry(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return fasthenry_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed bar smoke-case input; no solve is run here.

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
                solver="fasthenry",
                readiness_level=0,
                reason=f"FastHenry probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="fasthenry",
                readiness_level=0,
                reason=f"FastHenry probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        (out / inputs.input_file).write_text(bar_input_text(), encoding="ascii")
        payload = out / "fasthenry_smoke_input.json"
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="fasthenry",
            readiness_level=2,
            reason="FastHenry bar probe input prepared; no solve run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "input_file": str(out / inputs.input_file),
            },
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
        """Run the pinned FastHenry binary on the bar and compare to reference."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="fasthenry",
                readiness_level=prepared.readiness_level,
                reason="Prepared FastHenry run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = BarInput.model_validate_json(
                Path(artifacts["input"]).read_bytes()
            )
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="fasthenry",
                readiness_level=prepared.readiness_level,
                reason=f"FastHenry probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="fasthenry",
                readiness_level=prepared.readiness_level,
                reason=(
                    "FastHenry 3.0.1 is not installed; returning SKIPPED_SOLVER_ABSENT."
                ),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            executable_path = self.discover(executable)
            if executable_path is None:
                raise ValueError(
                    "FastHenry 3.0.1 binary disappeared after availability check"
                )
            command = [executable_path, inputs.input_file]
            execution = run_subprocess(
                command,
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="fasthenry",
            )
            if execution.returncode != 0:
                raise ValueError(
                    f"FastHenry bar run failed with return code {execution.returncode}"
                )
            zc_path = out / "Zc.mat"
            require_artifact(zc_path, "FastHenry impedance matrix")
            frequency, re_ohm, im_ohm = parse_impedance_zcmat(
                zc_path.read_text(encoding="utf-8")
            )
            resistance_ohm = re_ohm
            inductance_h = im_ohm / (2.0 * math.pi * frequency)
            analytic_r = inputs.analytic_resistance_ohm
            grover_l = inputs.grover_inductance_h
            rel_r_error = abs(resistance_ohm - analytic_r) / analytic_r
            rel_l_error = abs(inductance_h - grover_l) / grover_l
            gates = {
                "rel_resistance_error": rel_r_error <= GATE_MAX_REL_RESISTANCE_ERROR,
                "rel_inductance_error": rel_l_error <= GATE_MAX_REL_INDUCTANCE_ERROR,
                "solver_success": execution.returncode == 0,
            }
            record = {
                "schema": "textlayout.fasthenry-bar-run.v1",
                "engine": "fasthenry bar.inp (single straight copper bar, 1 kHz)",
                "fasthenry_version": fasthenry_version(executable),
                "fasthenry_commit": FASTHENRY_COMMIT,
                "fasthenry_executable": executable_path,
                "fasthenry_executable_sha256": _file_sha256(Path(executable_path)),
                "truth": {
                    "bar_length_m": inputs.bar_length_m,
                    "bar_width_m": inputs.bar_width_m,
                    "bar_height_m": inputs.bar_height_m,
                    "sigma_copper_s_per_m": inputs.sigma_copper_s_per_m,
                    "frequency_hz": inputs.frequency_hz,
                    "analytic_resistance_ohm": analytic_r,
                    "grover_inductance_h": grover_l,
                },
                "solver_options": {
                    "filaments": "nwinc=1 nhinc=1 (single filament)",
                    "timeout_seconds": timeout_seconds,
                },
                "results": {
                    "impedance_re_ohm": re_ohm,
                    "impedance_im_ohm": im_ohm,
                    "frequency_hz": frequency,
                    "resistance_ohm": resistance_ohm,
                    "inductance_h": inductance_h,
                    "inductance_nh": inductance_h * 1e9,
                    "analytic_resistance_ohm": analytic_r,
                    "grover_inductance_h": grover_l,
                    "rel_resistance_error": rel_r_error,
                    "rel_inductance_error": rel_l_error,
                    "return_code": execution.returncode,
                    "solver_success": execution.returncode == 0,
                    "runtime_seconds": execution.runtime_seconds,
                },
                "gates": {
                    "max_rel_resistance_error": GATE_MAX_REL_RESISTANCE_ERROR,
                    "max_rel_inductance_error": GATE_MAX_REL_INDUCTANCE_ERROR,
                },
                "gate_results": gates,
                "all_gates_pass": all(gates.values()),
                "input_file_hashes": {
                    inputs.input_file: _file_sha256(out / inputs.input_file),
                },
            }
            run_path = out / "fasthenry_run.json"
            run_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
            require_artifact(run_path, "FastHenry run record")
            require_artifact(execution.stdout_path, "FastHenry stdout")
            require_artifact(execution.stderr_path, "FastHenry stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="fasthenry",
                readiness_level=prepared.readiness_level,
                reason=f"FastHenry bar run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = bool(record["all_gates_pass"])
        quantities: dict[str, Any] = {
            "resistance_ohm": resistance_ohm,
            "inductance_h": inductance_h,
            "inductance_nh": inductance_h * 1e9,
            "analytic_resistance_ohm": analytic_r,
            "grover_inductance_h": grover_l,
            "rel_resistance_error": rel_r_error,
            "rel_inductance_error": rel_l_error,
            "all_gates_pass": all_pass,
            "fasthenry_version": record["fasthenry_version"],
            "fasthenry_commit": FASTHENRY_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / "fasthenry_run.json"),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
                "zc_matrix": str(out / "Zc.mat"),
            }
        )
        return SimulationResult(
            status="executed",
            solver="fasthenry",
            readiness_level=4 if all_pass else 3,
            reason=(
                "FastHenry 3.0.1 bar resistance and inductance agree with the "
                "analytic references within the gates."
                if all_pass
                else "FastHenry 3.0.1 bar run executed; a resistance or inductance "
                "gate failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=target_comparison(
                inductance_h,
                grover_l,
                GATE_MAX_REL_INDUCTANCE_ERROR * 100.0,
                "single-bar self-inductance",
            ),
            warnings=(
                "Fixed single-bar inductance probe only; not a ground-plane, "
                "mutual-inductance, superconducting, or full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"FastHenry {record['fasthenry_version']}",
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

    def parse(self, output: Path) -> FastHenryRunAssessment:
        """Read a ``fasthenry_run.json`` and judge it against the gates."""

        path = Path(output)
        if path.is_dir():
            path = path / "fasthenry_run.json"
        try:
            record = json.loads(path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(
                f"FastHenry run record is missing or invalid: {exc}"
            ) from exc
        if not isinstance(record, dict):
            raise ValueError("FastHenry run record is not a JSON object")
        return assess_fasthenry_run(record)

    def verify(self, result: SimulationResult) -> bool:
        return (
            result.solver == "fasthenry"
            and result.status == "executed"
            and result.extracted_quantities.get("all_gates_pass") is True
        )

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the single-bar resistance and inductance
        from FastHenry 3.0.1 agree with the exact DC resistance ``l /
        (sigma * w * h)`` and the Grover rectangular-bar self-inductance
        within the stated gates. No ground-plane, mutual-inductance,
        superconducting, or full-toolkit claim is implied.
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
            "schema": "textlayout.fasthenry-adapter-evidence.v1",
            "solver": "fasthenry",
            "required_fasthenry_version": FASTHENRY_VERSION,
            "source_pin": FASTHENRY_COMMIT,
            "source_archive_sha256": FASTHENRY_SOURCE_SHA256,
            "quantity": "single-bar resistance vs l/(sigma*w*h) and inductance "
            "vs Grover rectangular-bar formula",
            "gates": {
                "max_rel_resistance_error": GATE_MAX_REL_RESISTANCE_ERROR,
                "max_rel_inductance_error": GATE_MAX_REL_INDUCTANCE_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.fasthenry_adapter.FastHenryAdapter.parse",
            "result": result.to_dict(),
        }


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


__all__ = [
    "BAR_FREQUENCY_HZ",
    "BAR_HEIGHT_M",
    "BAR_LENGTH_M",
    "BAR_WIDTH_M",
    "FASTHENRY_CACHE_DIRNAME",
    "FASTHENRY_COMMIT",
    "FASTHENRY_ENV_VAR",
    "FASTHENRY_SOURCE",
    "FASTHENRY_SOURCE_SHA256",
    "FASTHENRY_VERSION",
    "GATE_MAX_REL_INDUCTANCE_ERROR",
    "GATE_MAX_REL_RESISTANCE_ERROR",
    "MU_0_H_PER_M",
    "SIGMA_COPPER_S_PER_M",
    "BarInput",
    "FastHenryAdapter",
    "FastHenryRunAssessment",
    "analytic_resistance_ohm",
    "assess_fasthenry_run",
    "bar_input_text",
    "default_input",
    "discover_fasthenry",
    "fasthenry_available",
    "fasthenry_version",
    "grover_inductance_h",
    "parse_impedance_zcmat",
]
