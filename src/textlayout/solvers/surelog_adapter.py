"""Typed Surelog adapter: SystemVerilog parse/elaborate probe.

Surelog (``github.com/chipsalliance/Surelog``, Apache-2.0) is a
SystemVerilog 2017 pre-processor, parser and elaborator that writes
a UHDM design database.  It is checklist item #084 (pillar 9,
interoperability/tool bridges) and pairs with #085 UHDM, which
reads the database Surelog writes.  Surelog is only ever invoked as
a separate external process with file exchange (SystemVerilog in,
UHDM database and elaboration log out); nothing is linked into,
vendored by, or redistributed with this repository.  Attribution is
recorded in ``THIRD_PARTY_NOTICES.md``.

Install: the pinned install is the conda-forge package
``surelog 1.96 py312he23b093_0`` (upstream tag ``v1.96``, commit
``448c7fe960c56dc5293d9428a9b384e214f61bac``; ``.conda`` sha256
``a49caf35a3855dfbf248fc7186b64f26189cbf4acc504305719c5a83a44741e4``,
verified against the conda-forge package metadata) created by
sha256-verified micromamba into the isolated prefix
``$HOME/.cache/textlayout-surelog`` -- no apt, no sudo, no system
paths; see ``docs/integrations/surelog.md`` and
``docs/integrations/plugins/084-surelog.json``.

The bounded scope is one deterministic probe design: a ``leaf``
adder module instantiated twice (``u_add1``, ``u_add2``) under a
``top`` module.  Counting from the source by hand: 2 module
definitions, 1 top-level module, 3 elaborated instances in total
(top plus the two leaves), 2 leaf instances, maximum instance
depth 2, and zero fatal/syntax/error diagnostics.  The adapter
parses Surelog's elaboration log, re-reads the written UHDM
database (byte count and sha256), and gates on those numbers
exactly (counts are integers; the tolerance is zero).  The gate is
proved non-vacuous by a syntax-error control design (Surelog exits
3 with ``[ SYNTAX] : 3`` and writes no UHDM database; see the
reference-comparison evidence) and by tampered-log tests.
Pre-processing macros, packages/classes, assertions, coverage,
separate compilation, and any full-front-end claim are out of
scope.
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

SURELOG_SOURCE = "https://github.com/chipsalliance/Surelog"
SURELOG_LICENSE = "Apache-2.0"
SURELOG_ENV_VAR = "TEXTLAYOUT_SURELOG"
SURELOG_CACHE_DIRNAME = "textlayout-surelog"
#: Pinned conda-forge build of upstream tag v1.96.
SURELOG_VERSION = "1.96"
SURELOG_COMMIT = "448c7fe960c56dc5293d9428a9b384e214f61bac"
SURELOG_CONDA_BUILD = "py312he23b093_0"
SURELOG_PACKAGE_URL = (
    "https://conda.anaconda.org/conda-forge/linux-64/surelog-1.96-py312he23b093_0.conda"
)
SURELOG_PACKAGE_SHA256 = "a49caf35a3855dfbf248fc7186b64f26189cbf4acc504305719c5a83a44741e4"
SURELOG_PACKAGE_BYTES = 8310981
#: Surelog 1.96 depends on the matching UHDM 1.96 conda package.
UHDM_CONDA_BUILD = "hacd6ef6_0"
UHDM_PACKAGE_SHA256 = "9c15d4e7abb2b1cecbfa5b50b306e9912d016b822f39fa17ce7f1698908423d5"

EVIDENCE_SCHEMA = "textlayout.surelog-evidence.v1"
RUN_SCHEMA = "textlayout.surelog-run.v1"
INPUT_SCHEMA = "textlayout.surelog-smoke-input.v1"

SOURCE_FILE = "probe.sv"
UHDM_FILE = "surelog.uhdm"
LOG_FILE = "surelog.log"
RUN_RECORD_FILE = "surelog_run.json"
INPUT_FILE = "surelog_smoke_input.json"
STDOUT_FILE = "surelog.stdout.txt"
STDERR_FILE = "surelog.stderr.txt"

#: Hand-counted probe truth, from the source text below: ``top``
#: instantiates ``leaf`` twice, so elaboration must report
#: 1 top module, 3 instances (top + u_add1 + u_add2), 2 of them
#: leaves, at maximum depth 2, with no error diagnostics.
EXPECTED_TOP_MODULES = 1
EXPECTED_INSTANCES = 3
EXPECTED_LEAF_INSTANCES = 2
EXPECTED_MAX_DEPTH = 2
EXPECTED_COMPILED_MODULES = ("leaf", "top")
EXPECTED_ERRORS = 0
#: Counts are exact integers; a 1% comparison band still rejects
#: any off-by-one count (33% error) while admitting the exact 3.
GATE_TOLERANCE_PCT = 1.0

SOURCE_TEXT = """\
// Fixed Text-to-Layout Surelog probe design (#084): two leaf adders.
module leaf #(parameter int WIDTH = 4) (
  input  logic [WIDTH-1:0] a,
  input  logic [WIDTH-1:0] b,
  output logic [WIDTH-1:0] y
);
  assign y = a + b;
endmodule

module top (
  input  logic [3:0] a,
  input  logic [3:0] b,
  input  logic [3:0] c,
  output logic [3:0] y
);
  logic [3:0] mid;
  leaf #(.WIDTH(4)) u_add1 (.a(a), .b(b), .y(mid));
  leaf #(.WIDTH(4)) u_add2 (.a(mid), .b(c), .y(y));
endmodule
"""

#: Non-vacuity control: a missing comma is a syntax error; Surelog
#: must exit non-zero, report syntax diagnostics, write no UHDM.
CONTROL_SOURCE_TEXT = """\
module top(input logic a output logic y);
  assign y = a
endmodule
"""

_COMPILE_RE = re.compile(r'Compile module "work@([A-Za-z_][A-Za-z0-9_]*)"')
_TOP_MODULES_RE = re.compile(r"Nb Top level modules:\s*(\d+)")
_MAX_DEPTH_RE = re.compile(r"Max instance depth:\s*(\d+)")
_INSTANCES_RE = re.compile(r"Nb instances:\s*(\d+)")
_LEAF_INSTANCES_RE = re.compile(r"Nb leaf instances:\s*(\d+)")
_DIAGNOSTIC_RE = re.compile(r"\[\s*(FATAL|SYNTAX|ERROR|WARNING|NOTE)\s*\]\s*:\s*(\d+)")


def expected_from_source(text: str = SOURCE_TEXT) -> dict[str, Any]:
    """Independently recount the probe truth from the source text.

    Module definitions and ``leaf`` instantiations are counted with
    plain text patterns, not via Surelog, so the elaboration log is
    checked against a source-derived expectation.
    """

    modules = re.findall(r"(?m)^module\s+([A-Za-z_][A-Za-z0-9_]*)", text)
    leaf_instances = re.findall(r"(?m)^\s*leaf\s+#\(.*?\)\s+(u_[A-Za-z0-9_]+)\s*\(", text)
    return {
        "compiled_modules": sorted(modules),
        "top_modules": 1 if "top" in modules else 0,
        "instances": 1 + len(leaf_instances),
        "leaf_instances": len(leaf_instances),
        "leaf_instance_names": leaf_instances,
        "max_depth": 2 if leaf_instances else 1,
    }


def parse_elaboration_log(text: str) -> dict[str, Any]:
    """Extract elaboration counts and diagnostic totals from a log."""

    def _count(pattern: re.Pattern[str]) -> int | None:
        match = pattern.search(text)
        return int(match.group(1)) if match else None

    diagnostics = {name: int(count) for name, count in _DIAGNOSTIC_RE.findall(text)}
    return {
        "compiled_modules": sorted(set(_COMPILE_RE.findall(text))),
        "top_modules": _count(_TOP_MODULES_RE),
        "max_depth": _count(_MAX_DEPTH_RE),
        "instances": _count(_INSTANCES_RE),
        "leaf_instances": _count(_LEAF_INSTANCES_RE),
        "diagnostics": diagnostics,
        "errors": sum(diagnostics.get(name, 0) for name in ("FATAL", "SYNTAX", "ERROR")),
        "writes_uhdm": "Writing UHDM DB" in text,
    }


class SurelogInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    top_module: str = "top"
    expected_top_modules: int = EXPECTED_TOP_MODULES
    expected_instances: int = EXPECTED_INSTANCES
    expected_leaf_instances: int = EXPECTED_LEAF_INSTANCES
    expected_max_depth: int = EXPECTED_MAX_DEPTH
    expected_compiled_modules: tuple[str, ...] = EXPECTED_COMPILED_MODULES
    source_file: str = SOURCE_FILE
    uhdm_file: str = UHDM_FILE
    run_record: str = RUN_RECORD_FILE


def default_input() -> SurelogInput:
    return SurelogInput()


class SurelogRunAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version_ok: bool
    compiled_modules: list[str]
    top_modules: int | None
    instances: int | None
    leaf_instances: int | None
    max_depth: int | None
    errors: int | None
    uhdm_bytes: int | None
    uhdm_sha256_ok: bool
    all_gates_pass: bool


def assess_surelog_run(
    record: dict[str, Any], stdout_text: str, uhdm_path: str | Path
) -> SurelogRunAssessment:
    """Recompute every gate from the log and UHDM file, never trusted."""

    version_ok = record.get("surelog_version") == SURELOG_VERSION and record.get("return_code") == 0
    parsed = parse_elaboration_log(stdout_text)
    expected = expected_from_source()
    path = Path(uhdm_path)
    uhdm_bytes = path.stat().st_size if path.is_file() else None
    uhdm_sha256_ok = bool(
        uhdm_bytes
        and record.get("uhdm_bytes") == uhdm_bytes
        and record.get("uhdm_sha256") == _sha256(path)
    )
    all_pass = bool(
        version_ok
        and parsed["compiled_modules"] == expected["compiled_modules"]
        and parsed["top_modules"] == expected["top_modules"] == EXPECTED_TOP_MODULES
        and parsed["instances"] == expected["instances"] == EXPECTED_INSTANCES
        and parsed["leaf_instances"] == expected["leaf_instances"] == EXPECTED_LEAF_INSTANCES
        and parsed["max_depth"] == expected["max_depth"] == EXPECTED_MAX_DEPTH
        and parsed["errors"] == EXPECTED_ERRORS
        and parsed["diagnostics"].get("FATAL") == 0
        and parsed["diagnostics"].get("SYNTAX") == 0
        and parsed["diagnostics"].get("ERROR") == 0
        and parsed["writes_uhdm"]
        and uhdm_sha256_ok
    )
    return SurelogRunAssessment(
        version_ok=version_ok,
        compiled_modules=parsed["compiled_modules"],
        top_modules=parsed["top_modules"],
        instances=parsed["instances"],
        leaf_instances=parsed["leaf_instances"],
        max_depth=parsed["max_depth"],
        errors=parsed["errors"],
        uhdm_bytes=uhdm_bytes,
        uhdm_sha256_ok=uhdm_sha256_ok,
        all_gates_pass=all_pass,
    )


def _candidate_from_value(value: str | None) -> Path | None:
    if not value:
        return None
    candidate = Path(value).expanduser()
    if candidate.is_file():
        return candidate.resolve()
    if candidate.is_dir():
        for relative in (Path("bin") / "surelog", Path("surelog")):
            exe = candidate / relative
            if exe.is_file():
                return exe.resolve()
    return None


def discover_surelog(explicit: str | None = None) -> str | None:
    """Locate the surelog executable without executing it."""

    found = _candidate_from_value(explicit)
    if found is not None:
        return str(found)
    if explicit:
        return None
    found = _candidate_from_value(os.environ.get(SURELOG_ENV_VAR))
    if found is not None:
        return str(found)
    for root in tool_cache_roots():
        # Only the dedicated prefix counts: other tools' prefixes
        # may also contain a surelog binary.
        if root.name != SURELOG_CACHE_DIRNAME:
            continue
        for relative in (Path("bin") / "surelog", Path("surelog")):
            exe = root / relative
            if exe.is_file():
                return str(exe.resolve())
    on_path = shutil.which("surelog")
    return str(Path(on_path).resolve()) if on_path else None


def surelog_version(explicit: str | None = None) -> str | None:
    exe = discover_surelog(explicit)
    if exe is None:
        return None
    try:
        completed = subprocess.run(
            [exe, "--version"], capture_output=True, text=True, timeout=60, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"VERSION:\s*(\d+\.\d+)", completed.stdout + completed.stderr)
    return match.group(1) if match else None


def surelog_available(explicit: str | None = None) -> bool:
    return surelog_version(explicit) == SURELOG_VERSION


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class SurelogAdapter:
    """Fixed-probe Surelog adapter satisfying ``SolverAdapter``."""

    name: str = "surelog"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_surelog(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return surelog_available(explicit)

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
                solver="surelog",
                readiness_level=0,
                reason=f"Surelog probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        (out / inputs.source_file).write_text(SOURCE_TEXT, encoding="utf-8")
        payload = out / INPUT_FILE
        payload.write_text(
            json.dumps(
                {"schema": INPUT_SCHEMA, **inputs.model_dump(mode="json")},
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        return SimulationResult(
            status="prepared",
            solver="surelog",
            readiness_level=2,
            reason="Surelog two-leaf elaboration probe inputs prepared; no run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "source": str(out / inputs.source_file),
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
                solver="surelog",
                readiness_level=prepared.readiness_level,
                reason="Prepared Surelog run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="surelog",
                readiness_level=prepared.readiness_level,
                reason="Surelog 1.96 is not installed; returning SKIPPED_SOLVER_ABSENT.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            exe = discover_surelog(executable)
            if exe is None:
                raise ValueError("Surelog executable disappeared after availability check")
            version = surelog_version(executable)
            command = [exe, "-parse", "-elabuhdm", "-top", "top", SOURCE_FILE]
            execution = run_subprocess(
                command, cwd=out, timeout_seconds=timeout_seconds, log_prefix="surelog"
            )
            if execution.returncode != 0:
                raise ValueError(
                    f"Surelog probe run failed with return code {execution.returncode}"
                )
            # Surelog writes slpp_all/surelog.uhdm + slpp_all/surelog.log
            # relative to the working directory; retain flat copies.
            raw_uhdm = require_artifact(out / "slpp_all" / UHDM_FILE, "Surelog UHDM database")
            shutil.copyfile(raw_uhdm, out / UHDM_FILE)
            raw_log = out / "slpp_all" / LOG_FILE
            if raw_log.is_file():
                shutil.copyfile(raw_log, out / LOG_FILE)
            record: dict[str, Any] = {
                "schema": RUN_SCHEMA,
                "surelog_version": version,
                "surelog_commit": SURELOG_COMMIT,
                "executable": exe,
                "command": list(execution.command),
                "return_code": execution.returncode,
                "runtime_seconds": execution.runtime_seconds,
                "source_file": SOURCE_FILE,
                "uhdm_file": UHDM_FILE,
                "uhdm_bytes": (out / UHDM_FILE).stat().st_size,
                "uhdm_sha256": _sha256(out / UHDM_FILE),
            }
            assessment = assess_surelog_run(record, execution.stdout, out / UHDM_FILE)
            record["assessment"] = assessment.model_dump(mode="json")
            run_path = out / RUN_RECORD_FILE
            run_path.write_text(
                json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            require_artifact(run_path, "Surelog run record")
            require_artifact(execution.stdout_path, "Surelog stdout")
            require_artifact(execution.stderr_path, "Surelog stderr")
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            return SimulationResult(
                status="failed",
                solver="surelog",
                readiness_level=prepared.readiness_level,
                reason=f"Surelog probe run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = assessment.all_gates_pass
        instances_comparison = (
            target_comparison(
                float(assessment.instances),
                float(EXPECTED_INSTANCES),
                GATE_TOLERANCE_PCT,
                "elaborated instance count",
            )
            if assessment.instances is not None
            else None
        )
        quantities: dict[str, Any] = {
            "compiled_modules": assessment.compiled_modules,
            "top_modules": assessment.top_modules,
            "instances": assessment.instances,
            "expected_instances": EXPECTED_INSTANCES,
            "leaf_instances": assessment.leaf_instances,
            "max_depth": assessment.max_depth,
            "errors": assessment.errors,
            "uhdm_bytes": assessment.uhdm_bytes,
            "uhdm_sha256": record["uhdm_sha256"],
            "version_ok": assessment.version_ok,
            "instances_comparison": instances_comparison,
            "all_gates_pass": all_pass,
            "surelog_version": version,
            "surelog_commit": SURELOG_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / RUN_RECORD_FILE),
                "uhdm": str(out / UHDM_FILE),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        if (out / LOG_FILE).is_file():
            artifacts["log"] = str(out / LOG_FILE)
        return SimulationResult(
            status="executed",
            solver="surelog",
            readiness_level=4 if all_pass else 3,
            reason=(
                "Surelog 1.96 elaborated top with 3 instances "
                "(2 leaf, depth 2, 0 errors), matching the source count."
                if all_pass
                else "Surelog 1.96 probe executed; the elaboration gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=instances_comparison if all_pass else None,
            warnings=(
                "Fixed two-leaf elaboration probe only; not macros, "
                "packages/classes, assertions, coverage, separate "
                "compilation, or a full-front-end claim. Surelog "
                "(Apache-2.0) ran as an external process only.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"Surelog {version}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> SurelogRunAssessment:
        path = Path(output)
        directory = path if path.is_dir() else path.parent
        try:
            record = json.loads((directory / RUN_RECORD_FILE).read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"Surelog run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("Surelog run record is not a JSON object")
        stdout_path = directory / STDOUT_FILE
        stdout_text = (
            stdout_path.read_text(encoding="utf-8", errors="replace")
            if stdout_path.is_file()
            else ""
        )
        return assess_surelog_run(record, stdout_text, directory / UHDM_FILE)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        extracted = result.extracted_quantities.get("instances")
        error_pct: float | None = None
        if isinstance(extracted, (int, float)) and math.isfinite(extracted):
            error_pct = abs(float(extracted) - EXPECTED_INSTANCES) / EXPECTED_INSTANCES * 100.0
        return QuantityEvidence(
            quantity="elaborated instance count",
            target_value=float(EXPECTED_INSTANCES),
            target_unit="instances",
            extracted_value=(float(extracted) if isinstance(extracted, (int, float)) else None),
            extracted_unit="instances",
            analytical_value=float(EXPECTED_INSTANCES),
            analytical_model=(
                "source count: top instantiates leaf twice (u_add1, "
                "u_add2), so 1 top + 2 leaf = 3 elaborated instances, "
                "2 leaf instances, maximum depth 2"
            ),
            error_percent=error_pct,
            tolerance_percent=GATE_TOLERANCE_PCT,
            status=status,
            solver=result.solver_version or "Surelog 1.96",
            command=" ".join(result.command) if result.command else None,
            input_files=[
                result.artifacts[key] for key in ("input", "source") if key in result.artifacts
            ],
            output_files=[
                result.artifacts[key]
                for key in ("run", "uhdm", "stdout", "stderr")
                if key in result.artifacts
            ],
            parser="textlayout.solvers.surelog_adapter.SurelogAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        if result.solver != "surelog" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        if result.extracted_quantities.get("instances") != EXPECTED_INSTANCES:
            return False
        if result.extracted_quantities.get("leaf_instances") != EXPECTED_LEAF_INSTANCES:
            return False
        if result.extracted_quantities.get("errors") != EXPECTED_ERRORS:
            return False
        instances_comparison = result.extracted_quantities.get("instances_comparison")
        if not isinstance(instances_comparison, dict) or (
            instances_comparison.get("within_tolerance") is not True
        ):
            return False
        # Reassess the retained run record/log/UHDM: cached
        # quantities alone must not verify if the files on disk were
        # replaced with out-of-tolerance contents (Codex P2 pattern).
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
            "solver": "surelog",
            "required_surelog_version": SURELOG_VERSION,
            "surelog_commit": SURELOG_COMMIT,
            "package_sha256": SURELOG_PACKAGE_SHA256,
            "license": SURELOG_LICENSE,
            "integration_mode": "external process only (Apache-2.0)",
            "quantity": "elaborated instance count",
            "gates": {"expected_instances": EXPECTED_INSTANCES, "exact_counts": True},
            "status": status.value,
            "parser": "textlayout.solvers.surelog_adapter.SurelogAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "CONTROL_SOURCE_TEXT",
    "EVIDENCE_SCHEMA",
    "EXPECTED_COMPILED_MODULES",
    "EXPECTED_ERRORS",
    "EXPECTED_INSTANCES",
    "EXPECTED_LEAF_INSTANCES",
    "EXPECTED_MAX_DEPTH",
    "EXPECTED_TOP_MODULES",
    "GATE_TOLERANCE_PCT",
    "INPUT_FILE",
    "LOG_FILE",
    "RUN_RECORD_FILE",
    "RUN_SCHEMA",
    "SOURCE_FILE",
    "SOURCE_TEXT",
    "SURELOG_CACHE_DIRNAME",
    "SURELOG_COMMIT",
    "SURELOG_CONDA_BUILD",
    "SURELOG_ENV_VAR",
    "SURELOG_LICENSE",
    "SURELOG_PACKAGE_BYTES",
    "SURELOG_PACKAGE_SHA256",
    "SURELOG_PACKAGE_URL",
    "SURELOG_SOURCE",
    "SURELOG_VERSION",
    "UHDM_CONDA_BUILD",
    "UHDM_FILE",
    "UHDM_PACKAGE_SHA256",
    "SurelogAdapter",
    "SurelogInput",
    "SurelogRunAssessment",
    "assess_surelog_run",
    "default_input",
    "discover_surelog",
    "expected_from_source",
    "parse_elaboration_log",
    "surelog_available",
    "surelog_version",
]
