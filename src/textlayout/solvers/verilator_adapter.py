"""Typed Verilator adapter: 4-bit counter simulation probe.

Verilator (``github.com/verilator/verilator``, LGPL-3.0-only OR
Artistic-2.0 per the conda-forge package metadata; the upstream
``LICENSE`` file is the LGPL-3.0 text and GitHub reports
NOASSERTION) compiles Verilog/SystemVerilog RTL into a cycle-accurate
C++ model.  It is checklist item #065 (pillar 7, physical design).
It is only ever invoked as an external process; no Verilator source
or binary is vendored, linked, or redistributed, and attribution is
recorded in ``THIRD_PARTY_NOTICES.md``.  (The generated C++ model is
compiled and run inside the probe output directory only; it is not
committed.)

The pinned install is the conda-forge package ``verilator 5.054``
(build ``py312pl5321h9d6c286_0``, archive sha256
``b821929b6aa6389532d358b2b3a30d77bb43118731a094393800b66cac2aa6a6``)
plus the conda-forge C/C++ compilers Verilator's generated makefile
requires (``gxx_linux-64``/``gcc_linux-64``), installed with a
sha256-verified micromamba into ``$HOME/.cache/textlayout-verilator``
-- no apt, no sudo, no system paths; see
``docs/integrations/verilator.md`` and
``docs/integrations/plugins/065-verilator.json``.  Upstream release
``v5.054`` points at tag commit
``bbb60a403932a9f695cb6ff001ceb73de6ad9234``; the conda-forge binary
reports ``Verilator 5.054 2026-11-01 rev conda-forge build``.

The bounded scope is one deterministic probe: a fixed 4-bit
synchronous-reset counter, verilated with ``--cc --exe --build`` and
driven by a fixed C++ harness for 18 clock edges (reset, then 17
increments).  The expected sequence is exact integer arithmetic:
``0,1,...,15,0,1`` (wrap-around included).  The gate is proved
non-vacuous by a control (the same output against a down-counter
sequence mismatches) and by tampered-output tests.  Timing
simulation, waveforms/tracing, coverage, SystemVerilog classes/UVM,
and any full-toolkit claim are out of scope.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from textlayout.evidence.contract import EvidenceError, EvidenceStatus, QuantityEvidence
from textlayout.integrations.inventory import tool_cache_roots
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact, run_subprocess

VERILATOR_SOURCE = "https://github.com/verilator/verilator"
VERILATOR_LICENSE = "LGPL-3.0-only OR Artistic-2.0"
VERILATOR_ENV_VAR = "TEXTLAYOUT_VERILATOR"
VERILATOR_CACHE_DIRNAME = "textlayout-verilator"
VERILATOR_VERSION = "5.054"
VERILATOR_CONDA_BUILD = "py312pl5321h9d6c286_0"
VERILATOR_PACKAGE_URL = (
    "https://conda.anaconda.org/conda-forge/linux-64/verilator-5.054-py312pl5321h9d6c286_0.conda"
)
VERILATOR_PACKAGE_SHA256 = "b821929b6aa6389532d358b2b3a30d77bb43118731a094393800b66cac2aa6a6"
VERILATOR_PACKAGE_BYTES = 6547066
VERILATOR_UPSTREAM_TAG = "v5.054"
VERILATOR_UPSTREAM_TAG_COMMIT = "bbb60a403932a9f695cb6ff001ceb73de6ad9234"
VERILATOR_BINARY_SHA256 = "97ea9179ec0471fcfc339e83f58d29c8d7c34a2d2a8a82abddcdae1f0f2a0bc4"
VERILATOR_BINARY_BYTES = 20612344

EVIDENCE_SCHEMA = "textlayout.verilator-evidence.v1"
RUN_SCHEMA = "textlayout.verilator-run.v1"
INPUT_SCHEMA = "textlayout.verilator-smoke-input.v1"

RTL_FILE = "counter.v"
HARNESS_FILE = "sim_main.cpp"
SIM_OUTPUT_FILE = "sim_output.txt"
RUN_RECORD_FILE = "verilator_run.json"
INPUT_FILE = "verilator_smoke_input.json"
STDOUT_FILE = "verilator.stdout.txt"
STDERR_FILE = "verilator.stderr.txt"
SIM_BINARY = "obj_dir/Vcounter"

TOP_MODULE = "counter"
COUNTER_BITS = 4
CLOCK_EDGES = 18
#: Exact expected sequence: reset to 0, then 17 increments mod 16.
EXPECTED_SEQUENCE: tuple[int, ...] = tuple(i % 16 for i in range(CLOCK_EDGES))
#: Control: a down-counter would produce this instead.
CONTROL_SEQUENCE: tuple[int, ...] = tuple((-i) % 16 for i in range(CLOCK_EDGES))
GATE_MAX_MISMATCHES = 0
#: Below one sample (1/18 = 5.6%), so only a perfect sequence passes.
GATE_TOLERANCE_PCT = 1.0

RTL_TEXT = """\
// Fixed Text-to-Layout Verilator probe design (#065): 4-bit counter.
module counter(input clk, input rst, output reg [3:0] count);
  always @(posedge clk) begin
    if (rst) count <= 4'd0;
    else count <= count + 4'd1;
  end
endmodule
"""

HARNESS_TEXT = """\
// Fixed C++ harness: reset edge, then 17 increment edges (18 total).
#include "Vcounter.h"
#include "verilated.h"
#include <cstdio>
int main(int argc, char** argv) {
  Verilated::commandArgs(argc, argv);
  Vcounter* top = new Vcounter;
  top->rst = 1; top->clk = 0; top->eval();
  top->clk = 1; top->eval();
  std::printf("COUNT %d\\n", top->count);
  top->rst = 0;
  for (int i = 0; i < 17; i++) {
    top->clk = 0; top->eval();
    top->clk = 1; top->eval();
    std::printf("COUNT %d\\n", top->count);
  }
  delete top;
  return 0;
}
"""

_COUNT_RE = re.compile(r"^COUNT\s+(\d+)\s*$", re.M)
_VERSION_RE = re.compile(r"Verilator\s+(\d+\.\d+)")


def parse_sim_output(text: str) -> list[int]:
    return [int(value) for value in _COUNT_RE.findall(text)]


def sequence_mismatches(sequence: list[int], expected: tuple[int, ...]) -> int:
    if len(sequence) != len(expected):
        return max(len(sequence), len(expected))
    return sum(1 for got, want in zip(sequence, expected, strict=True) if got != want)


class VerilatorInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    top_module: str = TOP_MODULE
    counter_bits: int = COUNTER_BITS
    clock_edges: int = CLOCK_EDGES
    expected_sequence: list[int] = list(EXPECTED_SEQUENCE)
    rtl_file: str = RTL_FILE
    harness_file: str = HARNESS_FILE
    sim_output_file: str = SIM_OUTPUT_FILE
    run_record: str = RUN_RECORD_FILE


def default_input() -> VerilatorInput:
    return VerilatorInput()


class VerilatorRunAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version_ok: bool
    sequence: list[int]
    mismatches: int
    matching_samples: int
    control_mismatches: int
    all_gates_pass: bool


def assess_verilator_run(
    record: dict[str, Any], sim_output_path: str | Path
) -> VerilatorRunAssessment:
    version_ok = (
        record.get("verilator_version") == VERILATOR_VERSION
        and record.get("return_code") == 0
        and record.get("sim_return_code") == 0
    )
    text = Path(sim_output_path).read_text(encoding="utf-8", errors="replace")
    sequence = parse_sim_output(text)
    mismatches = sequence_mismatches(sequence, EXPECTED_SEQUENCE)
    control = sequence_mismatches(sequence, CONTROL_SEQUENCE)
    matching = CLOCK_EDGES - mismatches if len(sequence) == CLOCK_EDGES else 0
    all_pass = bool(version_ok and mismatches <= GATE_MAX_MISMATCHES and control > 0)
    return VerilatorRunAssessment(
        version_ok=version_ok,
        sequence=sequence,
        mismatches=mismatches,
        matching_samples=matching,
        control_mismatches=control,
        all_gates_pass=all_pass,
    )


def _candidate_from_value(value: str | None) -> Path | None:
    if not value:
        return None
    candidate = Path(value).expanduser()
    if candidate.is_file():
        return candidate.resolve()
    if candidate.is_dir():
        for relative in (Path("bin") / "verilator", Path("verilator")):
            exe = candidate / relative
            if exe.is_file():
                return exe.resolve()
    return None


def discover_verilator(explicit: str | None = None) -> str | None:
    found = _candidate_from_value(explicit)
    if found is not None:
        return str(found)
    if explicit:
        return None
    found = _candidate_from_value(os.environ.get(VERILATOR_ENV_VAR))
    if found is not None:
        return str(found)
    for root in tool_cache_roots():
        if root.name != VERILATOR_CACHE_DIRNAME:
            continue
        for relative in (Path("bin") / "verilator", Path("verilator")):
            exe = root / relative
            if exe.is_file():
                return str(exe.resolve())
    on_path = shutil.which("verilator")
    return str(Path(on_path).resolve()) if on_path else None


def verilator_version(explicit: str | None = None) -> str | None:
    exe = discover_verilator(explicit)
    if exe is None:
        return None
    try:
        completed = subprocess.run(
            [exe, "--version"], capture_output=True, text=True, timeout=60, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _VERSION_RE.search(completed.stdout + completed.stderr)
    return match.group(1) if match else None


def verilator_available(explicit: str | None = None) -> bool:
    return verilator_version(explicit) == VERILATOR_VERSION


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class VerilatorAdapter:
    """Fixed-probe Verilator adapter satisfying ``SolverAdapter``."""

    name: str = "verilator"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_verilator(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return verilator_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except (FileExistsError, OSError) as exc:
            return SimulationResult(
                status="failed",
                solver="verilator",
                readiness_level=0,
                reason=f"Verilator probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        (out / inputs.rtl_file).write_text(RTL_TEXT, encoding="utf-8")
        (out / inputs.harness_file).write_text(HARNESS_TEXT, encoding="utf-8")
        payload = out / INPUT_FILE
        payload.write_text(
            json.dumps(
                {"schema": INPUT_SCHEMA, **inputs.model_dump()},
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        return SimulationResult(
            status="prepared",
            solver="verilator",
            readiness_level=2,
            reason="Verilator counter probe inputs prepared; no simulation run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "rtl": str(out / inputs.rtl_file),
                "harness": str(out / inputs.harness_file),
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
        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="verilator",
                readiness_level=prepared.readiness_level,
                reason="Prepared Verilator run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="verilator",
                readiness_level=prepared.readiness_level,
                reason="Verilator 5.054 is not installed; returning SKIPPED_SOLVER_ABSENT.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            exe = discover_verilator(executable)
            if exe is None:
                raise ValueError("Verilator executable disappeared after availability check")
            version = verilator_version(executable)
            # Verilator's generated makefile invokes the conda compiler
            # by name; put the install prefix's bin/ first on PATH.
            env = dict(os.environ)
            env["PATH"] = str(Path(exe).parent) + os.pathsep + env.get("PATH", "")
            command = [
                exe,
                "--cc",
                "--exe",
                "--build",
                "-j",
                "2",
                "--top-module",
                TOP_MODULE,
                "-o",
                "Vcounter",
                RTL_FILE,
                HARNESS_FILE,
            ]
            # run_subprocess has no env parameter; PATH is the only
            # override needed, applied process-locally and restored.
            old_path = os.environ.get("PATH")
            os.environ["PATH"] = env["PATH"]
            try:
                execution = run_subprocess(
                    command,
                    cwd=out,
                    timeout_seconds=timeout_seconds,
                    log_prefix="verilator",
                )
            finally:
                if old_path is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = old_path
            if execution.returncode != 0:
                raise ValueError(f"Verilator build failed with return code {execution.returncode}")
            # Resolve before launching with cwd=out: a relative
            # output dir would otherwise be applied twice (Codex P2).
            sim_binary = (out / SIM_BINARY).resolve()
            require_artifact(sim_binary, "Verilated counter binary")
            sim = subprocess.run(
                [str(sim_binary)],
                cwd=out,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
            sim_output_path = out / SIM_OUTPUT_FILE
            sim_output_path.write_text(sim.stdout, encoding="utf-8")
            if sim.returncode != 0:
                raise ValueError(f"Verilated simulation failed with return code {sim.returncode}")
            require_artifact(sim_output_path, "Verilator simulation output")
            record: dict[str, Any] = {
                "schema": RUN_SCHEMA,
                "verilator_version": version,
                "executable": exe,
                "command": list(execution.command),
                "return_code": execution.returncode,
                "sim_return_code": sim.returncode,
                "runtime_seconds": execution.runtime_seconds,
                "sim_output_file": SIM_OUTPUT_FILE,
                "sim_output_sha256": _sha256(sim_output_path),
            }
            assessment = assess_verilator_run(record, sim_output_path)
            record["assessment"] = assessment.model_dump(mode="json")
            run_path = out / RUN_RECORD_FILE
            run_path.write_text(
                json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            require_artifact(run_path, "Verilator run record")
            require_artifact(execution.stdout_path, "Verilator stdout")
            require_artifact(execution.stderr_path, "Verilator stderr")
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            return SimulationResult(
                status="failed",
                solver="verilator",
                readiness_level=prepared.readiness_level,
                reason=f"Verilator probe run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = assessment.all_gates_pass
        samples_comparison = target_comparison(
            float(assessment.matching_samples),
            float(CLOCK_EDGES),
            GATE_TOLERANCE_PCT,
            "counter samples matching expected sequence",
        )
        quantities: dict[str, Any] = {
            "sequence": assessment.sequence,
            "expected_sequence": list(EXPECTED_SEQUENCE),
            "matching_samples": assessment.matching_samples,
            "clock_edges": CLOCK_EDGES,
            "mismatches": assessment.mismatches,
            "control_mismatches": assessment.control_mismatches,
            "version_ok": assessment.version_ok,
            "samples_comparison": samples_comparison,
            "all_gates_pass": all_pass,
            "verilator_version": version,
            "upstream_tag_commit": VERILATOR_UPSTREAM_TAG_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / RUN_RECORD_FILE),
                "sim_output": str(sim_output_path),
                "sim_binary": str(sim_binary),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="verilator",
            readiness_level=4 if all_pass else 3,
            reason=(
                "Verilator 5.054 counter sequence 0..15,0,1 matches the "
                "expected sequence on all 18 clock edges."
                if all_pass
                else "Verilator 5.054 probe executed; the sequence gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=samples_comparison if all_pass else None,
            warnings=(
                "Fixed 4-bit counter simulation probe only; not timing "
                "simulation, tracing, coverage, or a full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"Verilator {version}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> VerilatorRunAssessment:
        path = Path(output)
        directory = path if path.is_dir() else path.parent
        try:
            record = json.loads((directory / RUN_RECORD_FILE).read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"Verilator run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("Verilator run record is not a JSON object")
        return assess_verilator_run(record, directory / SIM_OUTPUT_FILE)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        extracted = result.extracted_quantities.get("matching_samples")
        error_pct: float | None = None
        if isinstance(extracted, (int, float)) and math.isfinite(extracted):
            error_pct = abs(float(extracted) - CLOCK_EDGES) / CLOCK_EDGES * 100.0
        return QuantityEvidence(
            quantity="counter samples matching expected sequence (of 18)",
            target_value=float(CLOCK_EDGES),
            target_unit="samples",
            extracted_value=(float(extracted) if isinstance(extracted, (int, float)) else None),
            extracted_unit="samples",
            analytical_value=float(CLOCK_EDGES),
            analytical_model=(
                "4-bit counter: reset to 0, then count = (count + 1) mod 16 "
                "per clock edge; 18 edges give 0,1,...,15,0,1"
            ),
            error_percent=error_pct,
            tolerance_percent=GATE_TOLERANCE_PCT,
            status=status,
            solver=result.solver_version or "Verilator 5.054",
            command=" ".join(result.command) if result.command else None,
            input_files=[
                result.artifacts[key]
                for key in ("input", "rtl", "harness")
                if key in result.artifacts
            ],
            output_files=[
                result.artifacts[key]
                for key in ("run", "sim_output", "stdout", "stderr")
                if key in result.artifacts
            ],
            parser="textlayout.solvers.verilator_adapter.VerilatorAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        if result.solver != "verilator" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        if result.extracted_quantities.get("matching_samples") != CLOCK_EDGES:
            return False
        if result.extracted_quantities.get("mismatches") != 0:
            return False
        if result.extracted_quantities.get("sequence") != list(EXPECTED_SEQUENCE):
            return False
        samples_comparison = result.extracted_quantities.get("samples_comparison")
        if not isinstance(samples_comparison, dict) or (
            samples_comparison.get("within_tolerance") is not True
        ):
            return False
        run_artifact = result.artifacts.get("run")
        if not run_artifact:
            return False
        try:
            if not self.parse(Path(run_artifact)).all_gates_pass:
                return False
        except (OSError, ValueError):
            return False
        try:
            self._quantity_evidence(result, EvidenceStatus.PHYSICS_VERIFIED)
        except (EvidenceError, ValidationError):
            return False
        return True

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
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
        quantity_evidence = None
        if status is EvidenceStatus.PHYSICS_VERIFIED:
            quantity_evidence = self._quantity_evidence(result, status).model_dump(mode="json")
        return {
            "schema": EVIDENCE_SCHEMA,
            "quantity_evidence": quantity_evidence,
            "solver": "verilator",
            "required_verilator_version": VERILATOR_VERSION,
            "conda_build": VERILATOR_CONDA_BUILD,
            "package_sha256": VERILATOR_PACKAGE_SHA256,
            "upstream_tag": VERILATOR_UPSTREAM_TAG,
            "upstream_tag_commit": VERILATOR_UPSTREAM_TAG_COMMIT,
            "license": VERILATOR_LICENSE,
            "quantity": "counter samples matching expected sequence (of 18)",
            "gates": {"max_mismatches": GATE_MAX_MISMATCHES},
            "status": status.value,
            "parser": "textlayout.solvers.verilator_adapter.VerilatorAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "CLOCK_EDGES",
    "CONTROL_SEQUENCE",
    "COUNTER_BITS",
    "EVIDENCE_SCHEMA",
    "EXPECTED_SEQUENCE",
    "GATE_MAX_MISMATCHES",
    "HARNESS_FILE",
    "HARNESS_TEXT",
    "INPUT_FILE",
    "RTL_FILE",
    "RTL_TEXT",
    "RUN_RECORD_FILE",
    "RUN_SCHEMA",
    "SIM_BINARY",
    "SIM_OUTPUT_FILE",
    "TOP_MODULE",
    "VERILATOR_BINARY_BYTES",
    "VERILATOR_BINARY_SHA256",
    "VERILATOR_CACHE_DIRNAME",
    "VERILATOR_CONDA_BUILD",
    "VERILATOR_ENV_VAR",
    "VERILATOR_LICENSE",
    "VERILATOR_PACKAGE_BYTES",
    "VERILATOR_PACKAGE_SHA256",
    "VERILATOR_PACKAGE_URL",
    "VERILATOR_SOURCE",
    "VERILATOR_UPSTREAM_TAG",
    "VERILATOR_UPSTREAM_TAG_COMMIT",
    "VERILATOR_VERSION",
    "VerilatorAdapter",
    "VerilatorInput",
    "VerilatorRunAssessment",
    "assess_verilator_run",
    "default_input",
    "discover_verilator",
    "parse_sim_output",
    "sequence_mismatches",
    "verilator_available",
    "verilator_version",
]
