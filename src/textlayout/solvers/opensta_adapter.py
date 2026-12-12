"""Typed OpenSTA adapter: two-buffer static timing probe.

OpenSTA (``github.com/The-OpenROAD-Project/OpenSTA``, GPL-3.0) is a
gate-level static timing analyser: it reads a liberty library and a
Verilog netlist, applies SDC constraints, and reports path arrival
times and slack.  It is checklist item #082 (pillar 9,
interoperability/tool bridges).  No earlier completed item runs
OpenSTA itself: #066 SiliconCompiler *drove* a source-built OpenSTA
as one stage of its flow, but that item covers SiliconCompiler, not a
typed OpenSTA adapter with its own timing probe.

Licence handling: OpenSTA is GPL-3.0 (copyleft), so it is only ever
invoked as a separate external process with file exchange (liberty /
Verilog / Tcl in, timing report out).  Nothing is linked into,
vendored by, or redistributed with this repository; attribution is
recorded in ``THIRD_PARTY_NOTICES.md``.

Install: no prebuilt release binary and no conda-forge package exist
(checked 2026-12-12), so the pinned install is a source build of
master commit ``e58fa374ef29a4abe9ac9f4f297631fa100abf5b``
(version 3.2.0) from the sha256-verified GitHub tarball, with CUDD
(pinned commit ``d47718fedea39fa2ef7d4907432b92b032a8ff72``) built
first and build tools (cmake/swig/bison/flex/tcl/eigen/zlib) from
conda-forge, all into the isolated prefix
``$HOME/.cache/textlayout-opensta`` via sha256-verified micromamba --
no apt, no sudo, no system paths; see ``docs/integrations/opensta.md``
and ``docs/integrations/plugins/082-opensta.json``.

The bounded scope is one deterministic, hand-computable probe: a
liberty ``BUF1`` cell whose NLDM tables are flat (cell_rise 0.10 ns,
cell_fall 0.12 ns at every slew/load point, so the delay is exact
regardless of interpolation), two buffers in series, a 1.0 ns clock,
zero input/output delay, and ``set_max_delay 1.0`` on the
combinational path.  Hand calculation: the worst (fall) arrival is
``2 x 0.12 = 0.24 ns`` and the slack is ``1.0 - 0.24 = 0.76 ns``.
The adapter parses OpenSTA's ``report_checks`` output and
``sta::worst_slack`` and gates on those numbers (tolerance 0.001 ns,
the report's 4-decimal precision).  The gate is proved non-vacuous
by a control constraint (``set_max_delay 0.20`` must report negative
slack ``-0.04 ns``; see the reference-comparison evidence) and by
tampered-report tests.  Sequential timing, SPEF/SDF annotation,
multi-corner, power, and any full-toolkit claim are out of scope.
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

OPENSTA_SOURCE = "https://github.com/The-OpenROAD-Project/OpenSTA"
OPENSTA_LICENSE = "GPL-3.0"
OPENSTA_ENV_VAR = "TEXTLAYOUT_OPENSTA"
OPENSTA_CACHE_DIRNAME = "textlayout-opensta"
#: Pinned source build: master commit e58fa374 (2026-12-11), v3.2.0.
OPENSTA_VERSION = "3.2.0"
OPENSTA_COMMIT = "e58fa374ef29a4abe9ac9f4f297631fa100abf5b"
OPENSTA_TARBALL_URL = (
    "https://github.com/The-OpenROAD-Project/OpenSTA/archive/" + OPENSTA_COMMIT + ".tar.gz"
)
OPENSTA_TARBALL_SHA256 = "d7164807105827dc14768f43f3fbb1341763d4488ad7d196a7afb3ce7d2605c2"
OPENSTA_TARBALL_BYTES = 95749451
CUDD_COMMIT = "d47718fedea39fa2ef7d4907432b92b032a8ff72"
CUDD_TARBALL_SHA256 = "a2ca2f8fc405f734eb9affb9b74d8ac1cb04c9cd5ebd639dec4610a7c7c66c44"
CUDD_TARBALL_BYTES = 1171755

EVIDENCE_SCHEMA = "textlayout.opensta-evidence.v1"
RUN_SCHEMA = "textlayout.opensta-run.v1"
INPUT_SCHEMA = "textlayout.opensta-smoke-input.v1"

LIBERTY_FILE = "probe.lib"
NETLIST_FILE = "probe.v"
TCL_FILE = "probe.tcl"
REPORT_FILE = "timing_report.txt"
RUN_RECORD_FILE = "opensta_run.json"
INPUT_FILE = "opensta_smoke_input.json"
STDOUT_FILE = "opensta.stdout.txt"
STDERR_FILE = "opensta.stderr.txt"

#: Hand-calculated probe truth (ns).  Flat NLDM tables make the cell
#: delays exact: fall 0.12 ns is the worst arc, two buffers in series.
CELL_RISE_NS = 0.10
CELL_FALL_NS = 0.12
BUFFER_COUNT = 2
CLOCK_PERIOD_NS = 1.0
EXPECTED_ARRIVAL_NS = BUFFER_COUNT * CELL_FALL_NS  # 0.24
EXPECTED_SLACK_NS = CLOCK_PERIOD_NS - EXPECTED_ARRIVAL_NS  # 0.76
CONTROL_MAX_DELAY_NS = 0.20
EXPECTED_CONTROL_SLACK_NS = CONTROL_MAX_DELAY_NS - EXPECTED_ARRIVAL_NS  # -0.04
#: Report precision is 4 decimals; gate well above that, far below
#: any plausible wrong-delay error (one arc is 0.10 ns).
GATE_MAX_ABS_ERROR_NS = 0.001
GATE_TOLERANCE_PCT = GATE_MAX_ABS_ERROR_NS / EXPECTED_SLACK_NS * 100.0

LIBERTY_TEXT = """\
library(probe) {
  time_unit : "1ns";
  delay_model : table_lookup;
  technology(cmos);
  voltage_unit : "1V";
  current_unit : "1mA";
  capacitive_load_unit(1, pf);
  lu_table_template(delay_template) {
    variable_1 : input_net_transition;
    variable_2 : total_output_net_capacitance;
    index_1("0.01, 0.10");
    index_2("0.01, 0.10");
  }
  cell(BUF1) {
    area : 1.0;
    pin(A) { direction : input; capacitance : 0.01; }
    pin(Y) {
      direction : output;
      function : "A";
      timing() {
        related_pin : "A";
        timing_sense : positive_unate;
        cell_rise(delay_template) { values("0.10, 0.10", "0.10, 0.10"); }
        cell_fall(delay_template) { values("0.12, 0.12", "0.12, 0.12"); }
        rise_transition(delay_template) { values("0.02, 0.02", "0.02, 0.02"); }
        fall_transition(delay_template) { values("0.03, 0.03", "0.03, 0.03"); }
      }
    }
  }
}
"""

NETLIST_TEXT = """\
// Fixed Text-to-Layout OpenSTA probe design (#082): two buffers.
module top(input clk, input d, output q);
  wire n1;
  BUF1 u1 (.A(d), .Y(n1));
  BUF1 u2 (.A(n1), .Y(q));
endmodule
"""

TCL_TEXT = """\
read_liberty probe.lib
read_verilog probe.v
link_design top
create_clock -name clk -period 1.0 [get_ports clk]
set_input_delay -clock clk 0.0 [get_ports d]
set_output_delay -clock clk 0.0 [get_ports q]
set_input_transition 0.01 [get_ports d]
set_max_delay 1.0 -from [get_ports d] -to [get_ports q]
report_checks -path_delay max -digits 4 > timing_report.txt
puts "WORST_SLACK_NS [sta::worst_slack -max]"
exit
"""

_ARRIVAL_RE = re.compile(r"([0-9]+\.[0-9]+)\s+data arrival time")
_SLACK_RE = re.compile(r"(-?[0-9]+\.[0-9]+)\s+slack \((MET|VIOLATED)\)")
_WORST_SLACK_RE = re.compile(r"WORST_SLACK_NS\s+(-?[0-9.eE+-]+)")
_STAGE_RE = re.compile(r"^\s*([0-9]+\.[0-9]+)\s+([0-9]+\.[0-9]+)\s+[v^]\s+(u[12]/Y)\b", re.M)


def parse_timing_report(text: str) -> dict[str, Any]:
    """Extract arrival/slack/stage delays from a report_checks output."""

    arrival = _ARRIVAL_RE.search(text)
    slack = _SLACK_RE.search(text)
    stages = [(name, float(delay)) for delay, _time, name in _STAGE_RE.findall(text)]
    return {
        "arrival_ns": float(arrival.group(1)) if arrival else None,
        "slack_ns": float(slack.group(1)) if slack else None,
        "slack_status": slack.group(2) if slack else None,
        "stage_delays_ns": [delay for _name, delay in stages],
        "stage_pins": [name for name, _delay in stages],
    }


class OpenStaInput(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    top_module: str = "top"
    buffer_count: int = BUFFER_COUNT
    cell_rise_ns: float = CELL_RISE_NS
    cell_fall_ns: float = CELL_FALL_NS
    clock_period_ns: float = CLOCK_PERIOD_NS
    expected_arrival_ns: float = EXPECTED_ARRIVAL_NS
    expected_slack_ns: float = EXPECTED_SLACK_NS
    liberty_file: str = LIBERTY_FILE
    netlist_file: str = NETLIST_FILE
    tcl_file: str = TCL_FILE
    report_file: str = REPORT_FILE
    run_record: str = RUN_RECORD_FILE


def default_input() -> OpenStaInput:
    return OpenStaInput()


class OpenStaRunAssessment(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version_ok: bool
    arrival_ns: float | None
    slack_ns: float | None
    worst_slack_ns: float | None
    slack_status: str | None
    stage_delays_ns: list[float]
    arrival_abs_error_ns: float | None
    slack_abs_error_ns: float | None
    all_gates_pass: bool


def assess_opensta_run(
    record: dict[str, Any], report_path: str | Path, stdout_text: str = ""
) -> OpenStaRunAssessment:
    """Recompute every gate from the report file, never trusted."""

    version_ok = record.get("opensta_version") == OPENSTA_VERSION and record.get("return_code") == 0
    text = Path(report_path).read_text(encoding="utf-8", errors="replace")
    parsed = parse_timing_report(text)
    worst_match = _WORST_SLACK_RE.search(stdout_text)
    worst_slack = float(worst_match.group(1)) if worst_match else None
    arrival = parsed["arrival_ns"]
    slack = parsed["slack_ns"]
    arrival_err = abs(arrival - EXPECTED_ARRIVAL_NS) if arrival is not None else None
    slack_err = abs(slack - EXPECTED_SLACK_NS) if slack is not None else None
    stages_ok = len(parsed["stage_delays_ns"]) == BUFFER_COUNT and all(
        abs(delay - CELL_FALL_NS) <= GATE_MAX_ABS_ERROR_NS for delay in parsed["stage_delays_ns"]
    )
    all_pass = bool(
        version_ok
        and arrival_err is not None
        and arrival_err <= GATE_MAX_ABS_ERROR_NS
        and slack_err is not None
        and slack_err <= GATE_MAX_ABS_ERROR_NS
        and parsed["slack_status"] == "MET"
        and stages_ok
        and worst_slack is not None
        and abs(worst_slack - EXPECTED_SLACK_NS) <= GATE_MAX_ABS_ERROR_NS
    )
    return OpenStaRunAssessment(
        version_ok=version_ok,
        arrival_ns=arrival,
        slack_ns=slack,
        worst_slack_ns=worst_slack,
        slack_status=parsed["slack_status"],
        stage_delays_ns=parsed["stage_delays_ns"],
        arrival_abs_error_ns=arrival_err,
        slack_abs_error_ns=slack_err,
        all_gates_pass=all_pass,
    )


def _candidate_from_value(value: str | None) -> Path | None:
    if not value:
        return None
    candidate = Path(value).expanduser()
    if candidate.is_file():
        return candidate.resolve()
    if candidate.is_dir():
        for relative in (Path("bin") / "sta", Path("sta")):
            exe = candidate / relative
            if exe.is_file():
                return exe.resolve()
    return None


def discover_opensta(explicit: str | None = None) -> str | None:
    """Locate the sta executable without executing it."""

    found = _candidate_from_value(explicit)
    if found is not None:
        return str(found)
    if explicit:
        return None
    found = _candidate_from_value(os.environ.get(OPENSTA_ENV_VAR))
    if found is not None:
        return str(found)
    for root in tool_cache_roots():
        # Only the dedicated prefix counts: other tools' prefixes
        # (e.g. textlayout-siliconcompiler) also contain a sta binary.
        if root.name != OPENSTA_CACHE_DIRNAME:
            continue
        for relative in (Path("bin") / "sta", Path("sta")):
            exe = root / relative
            if exe.is_file():
                return str(exe.resolve())
    on_path = shutil.which("sta")
    return str(Path(on_path).resolve()) if on_path else None


def opensta_version(explicit: str | None = None) -> str | None:
    exe = discover_opensta(explicit)
    if exe is None:
        return None
    try:
        completed = subprocess.run(
            [exe, "-version"], capture_output=True, text=True, timeout=60, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"(\d+\.\d+\.\d+)", completed.stdout + completed.stderr)
    return match.group(1) if match else None


def opensta_available(explicit: str | None = None) -> bool:
    return opensta_version(explicit) == OPENSTA_VERSION


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class OpenStaAdapter:
    """Fixed-probe OpenSTA adapter satisfying ``SolverAdapter``."""

    name: str = "opensta"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_opensta(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return opensta_available(explicit)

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
                solver="opensta",
                readiness_level=0,
                reason=f"OpenSTA probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        (out / inputs.liberty_file).write_text(LIBERTY_TEXT, encoding="utf-8")
        (out / inputs.netlist_file).write_text(NETLIST_TEXT, encoding="utf-8")
        (out / inputs.tcl_file).write_text(TCL_TEXT, encoding="utf-8")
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
            solver="opensta",
            readiness_level=2,
            reason="OpenSTA two-buffer timing probe inputs prepared; no run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "liberty": str(out / inputs.liberty_file),
                "netlist": str(out / inputs.netlist_file),
                "tcl": str(out / inputs.tcl_file),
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
                solver="opensta",
                readiness_level=prepared.readiness_level,
                reason="Prepared OpenSTA run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="opensta",
                readiness_level=prepared.readiness_level,
                reason="OpenSTA 3.2.0 is not installed; returning SKIPPED_SOLVER_ABSENT.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            exe = discover_opensta(executable)
            if exe is None:
                raise ValueError("OpenSTA executable disappeared after availability check")
            version = opensta_version(executable)
            command = [exe, "-no_init", "-exit", TCL_FILE]
            execution = run_subprocess(
                command, cwd=out, timeout_seconds=timeout_seconds, log_prefix="opensta"
            )
            if execution.returncode != 0:
                raise ValueError(
                    f"OpenSTA probe run failed with return code {execution.returncode}"
                )
            report_path = out / REPORT_FILE
            require_artifact(report_path, "OpenSTA timing report")
            record: dict[str, Any] = {
                "schema": RUN_SCHEMA,
                "opensta_version": version,
                "opensta_commit": OPENSTA_COMMIT,
                "executable": exe,
                "command": list(execution.command),
                "return_code": execution.returncode,
                "runtime_seconds": execution.runtime_seconds,
                "report_file": REPORT_FILE,
                "report_sha256": _sha256(report_path),
                "worst_slack_line": next(
                    (
                        line
                        for line in execution.stdout.splitlines()
                        if line.startswith("WORST_SLACK_NS")
                    ),
                    None,
                ),
            }
            assessment = assess_opensta_run(record, report_path, execution.stdout)
            record["assessment"] = assessment.model_dump(mode="json")
            run_path = out / RUN_RECORD_FILE
            run_path.write_text(
                json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            require_artifact(run_path, "OpenSTA run record")
            require_artifact(execution.stdout_path, "OpenSTA stdout")
            require_artifact(execution.stderr_path, "OpenSTA stderr")
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            return SimulationResult(
                status="failed",
                solver="opensta",
                readiness_level=prepared.readiness_level,
                reason=f"OpenSTA probe run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = assessment.all_gates_pass
        slack_comparison = (
            target_comparison(
                assessment.slack_ns,
                EXPECTED_SLACK_NS,
                GATE_TOLERANCE_PCT,
                "two-buffer path slack (ns)",
            )
            if assessment.slack_ns is not None
            else None
        )
        quantities: dict[str, Any] = {
            "arrival_ns": assessment.arrival_ns,
            "expected_arrival_ns": EXPECTED_ARRIVAL_NS,
            "arrival_abs_error_ns": assessment.arrival_abs_error_ns,
            "slack_ns": assessment.slack_ns,
            "expected_slack_ns": EXPECTED_SLACK_NS,
            "slack_abs_error_ns": assessment.slack_abs_error_ns,
            "worst_slack_ns": assessment.worst_slack_ns,
            "slack_status": assessment.slack_status,
            "stage_delays_ns": assessment.stage_delays_ns,
            "version_ok": assessment.version_ok,
            "slack_comparison": slack_comparison,
            "all_gates_pass": all_pass,
            "opensta_version": version,
            "opensta_commit": OPENSTA_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / RUN_RECORD_FILE),
                "report": str(report_path),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="opensta",
            readiness_level=4 if all_pass else 3,
            reason=(
                "OpenSTA 3.2.0 two-buffer arrival 0.24 ns / slack 0.76 ns "
                "matches the hand calculation."
                if all_pass
                else "OpenSTA 3.2.0 probe executed; the timing gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=slack_comparison if all_pass else None,
            warnings=(
                "Fixed two-buffer combinational timing probe only; not "
                "sequential timing, SPEF/SDF, multi-corner, power, or a "
                "full-toolkit claim. OpenSTA (GPL-3.0) ran as an "
                "external process only.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"OpenSTA {version}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> OpenStaRunAssessment:
        path = Path(output)
        directory = path if path.is_dir() else path.parent
        try:
            record = json.loads((directory / RUN_RECORD_FILE).read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"OpenSTA run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("OpenSTA run record is not a JSON object")
        stdout_path = directory / STDOUT_FILE
        stdout_text = (
            stdout_path.read_text(encoding="utf-8", errors="replace")
            if stdout_path.is_file()
            else str(record.get("worst_slack_line") or "")
        )
        return assess_opensta_run(record, directory / REPORT_FILE, stdout_text)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        extracted = result.extracted_quantities.get("slack_ns")
        error_pct: float | None = None
        if isinstance(extracted, (int, float)) and math.isfinite(extracted):
            error_pct = abs(float(extracted) - EXPECTED_SLACK_NS) / EXPECTED_SLACK_NS * 100.0
        return QuantityEvidence(
            quantity="two-buffer path slack (ns)",
            target_value=EXPECTED_SLACK_NS,
            target_unit="ns",
            extracted_value=(float(extracted) if isinstance(extracted, (int, float)) else None),
            extracted_unit="ns",
            analytical_value=EXPECTED_SLACK_NS,
            analytical_model=(
                "flat NLDM tables: fall delay 0.12 ns per buffer, two "
                "buffers, arrival 0.24 ns, slack 1.0 - 0.24 = 0.76 ns"
            ),
            error_percent=error_pct,
            tolerance_percent=GATE_TOLERANCE_PCT,
            status=status,
            solver=result.solver_version or "OpenSTA 3.2.0",
            command=" ".join(result.command) if result.command else None,
            input_files=[
                result.artifacts[key]
                for key in ("input", "liberty", "netlist", "tcl")
                if key in result.artifacts
            ],
            output_files=[
                result.artifacts[key]
                for key in ("run", "report", "stdout", "stderr")
                if key in result.artifacts
            ],
            parser="textlayout.solvers.opensta_adapter.OpenStaAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        if result.solver != "opensta" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        slack = result.extracted_quantities.get("slack_ns")
        arrival = result.extracted_quantities.get("arrival_ns")
        if not isinstance(slack, (int, float)) or (
            abs(float(slack) - EXPECTED_SLACK_NS) > GATE_MAX_ABS_ERROR_NS
        ):
            return False
        if not isinstance(arrival, (int, float)) or (
            abs(float(arrival) - EXPECTED_ARRIVAL_NS) > GATE_MAX_ABS_ERROR_NS
        ):
            return False
        slack_comparison = result.extracted_quantities.get("slack_comparison")
        if not isinstance(slack_comparison, dict) or (
            slack_comparison.get("within_tolerance") is not True
        ):
            return False
        # Reassess the retained run record/report/stdout: cached
        # quantities alone must not verify if the files on disk were
        # replaced with out-of-tolerance contents (Codex P2).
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
            "solver": "opensta",
            "required_opensta_version": OPENSTA_VERSION,
            "opensta_commit": OPENSTA_COMMIT,
            "tarball_sha256": OPENSTA_TARBALL_SHA256,
            "license": OPENSTA_LICENSE,
            "integration_mode": "external process only (GPL-3.0)",
            "quantity": "two-buffer path slack (ns)",
            "gates": {"max_abs_error_ns": GATE_MAX_ABS_ERROR_NS},
            "status": status.value,
            "parser": "textlayout.solvers.opensta_adapter.OpenStaAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "BUFFER_COUNT",
    "CELL_FALL_NS",
    "CELL_RISE_NS",
    "CLOCK_PERIOD_NS",
    "CONTROL_MAX_DELAY_NS",
    "CUDD_COMMIT",
    "CUDD_TARBALL_BYTES",
    "CUDD_TARBALL_SHA256",
    "EVIDENCE_SCHEMA",
    "EXPECTED_ARRIVAL_NS",
    "EXPECTED_CONTROL_SLACK_NS",
    "EXPECTED_SLACK_NS",
    "GATE_MAX_ABS_ERROR_NS",
    "INPUT_FILE",
    "LIBERTY_FILE",
    "LIBERTY_TEXT",
    "NETLIST_FILE",
    "NETLIST_TEXT",
    "OPENSTA_CACHE_DIRNAME",
    "OPENSTA_COMMIT",
    "OPENSTA_ENV_VAR",
    "OPENSTA_LICENSE",
    "OPENSTA_SOURCE",
    "OPENSTA_TARBALL_BYTES",
    "OPENSTA_TARBALL_SHA256",
    "OPENSTA_TARBALL_URL",
    "OPENSTA_VERSION",
    "REPORT_FILE",
    "RUN_RECORD_FILE",
    "RUN_SCHEMA",
    "TCL_FILE",
    "TCL_TEXT",
    "OpenStaAdapter",
    "OpenStaInput",
    "OpenStaRunAssessment",
    "assess_opensta_run",
    "default_input",
    "discover_opensta",
    "opensta_available",
    "opensta_version",
    "parse_timing_report",
]
