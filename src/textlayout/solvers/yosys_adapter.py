"""Typed Yosys adapter: 4-bit adder synthesis + truth-table readback probe.

Yosys (``github.com/YosysHQ/yosys``, ISC licence) is an RTL synthesis
framework: it reads Verilog, synthesises it to a gate-level netlist, and
writes that netlist back out.  It is checklist item #062 (pillar 7,
physical design).  No earlier completed item runs Yosys itself:
#066 SiliconCompiler *drove* a source-built Yosys as one stage of its
RTL-to-GDS flow, but that item covers SiliconCompiler's flow, not a
typed Yosys adapter with its own synthesis probe.

The pinned install is the conda-forge package ``yosys 0.71``
(build ``py312h51a3fdd_2``, linux-64 ``.conda`` archive sha256
``54f9e7007c813eea0d1e3086d1d75b3a23e003d66b7f63a8a7a7fe9d8bf77c13``)
installed with a sha256-verified micromamba into the isolated prefix
``$HOME/.cache/textlayout-yosys`` -- no apt, no sudo, no system paths;
see ``docs/integrations/yosys.md`` and
``docs/integrations/plugins/062-yosys.json``.  The binary reports
``Yosys 0.71+ (git sha1 f99e90aa6-dirty, ...)``: that is the
conda-forge build identity, recorded as-is.  Upstream release ``v0.71``
(2026-11-12) points at tag commit
``b4c586fd37d0ec61bb38fc1a85fd6a2fde48fcd1``; the conda-forge build
does not claim that exact commit and neither does this adapter.
Yosys is only ever invoked as an external process; no Yosys source or
binary is vendored, linked, or redistributed by this repository.

The bounded scope is one deterministic probe: a fixed 4-bit adder
(``s = a + b``, 5-bit sum) synthesised with
``synth -top adder4 -flatten`` followed by ``abc -g AND,XOR`` and
written as a JSON netlist.  The netlist is then re-read with a
stdlib-only evaluator in this module and simulated over **all 256**
input combinations; every output must equal the independently computed
integer sum ``a + b``.  The gate is proved non-vacuous by a control:
the same netlist evaluated against subtraction (``a - b`` mod 32)
mismatches on most rows (see the reference-comparison evidence), and
the test suite tampers with a netlist cell to show the assessment
rejects it.  Sequential logic, FPGA/ASIC technology mapping, formal
verification, and any full-toolkit claim are out of scope; see
``remaining_scope`` in the plugin manifest.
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
from collections import Counter
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from textlayout.evidence.contract import EvidenceError, EvidenceStatus, QuantityEvidence
from textlayout.integrations.inventory import tool_cache_roots
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact, run_subprocess

YOSYS_SOURCE = "https://github.com/YosysHQ/yosys"
YOSYS_LICENSE = "ISC"
YOSYS_ENV_VAR = "TEXTLAYOUT_YOSYS"
YOSYS_CACHE_DIRNAME = "textlayout-yosys"
#: Pinned install: conda-forge yosys 0.71, build py312h51a3fdd_2.
YOSYS_VERSION = "0.71"
YOSYS_CONDA_BUILD = "py312h51a3fdd_2"
YOSYS_PACKAGE_URL = (
    "https://conda.anaconda.org/conda-forge/linux-64/yosys-0.71-py312h51a3fdd_2.conda"
)
YOSYS_PACKAGE_SHA256 = "54f9e7007c813eea0d1e3086d1d75b3a23e003d66b7f63a8a7a7fe9d8bf77c13"
YOSYS_PACKAGE_BYTES = 23905382
#: Upstream release v0.71 (2026-11-12) tag commit.  The conda-forge
#: binary reports its own build identity (git sha1 f99e90aa6-dirty);
#: the two are recorded separately and never conflated.
YOSYS_UPSTREAM_TAG = "v0.71"
YOSYS_UPSTREAM_TAG_COMMIT = "b4c586fd37d0ec61bb38fc1a85fd6a2fde48fcd1"
YOSYS_BINARY_SHA256 = "56a668de0456e3b9a633e666e29879f9680575d22be73c9d24a3fe40c95b8c26"
YOSYS_BINARY_BYTES = 34491912

EVIDENCE_SCHEMA = "textlayout.yosys-evidence.v1"
RUN_SCHEMA = "textlayout.yosys-run.v1"
INPUT_SCHEMA = "textlayout.yosys-smoke-input.v1"

RTL_FILE = "adder4.v"
FLOW_FILE = "flow.ys"
NETLIST_FILE = "netlist.json"
NETLIST_VERILOG_FILE = "netlist.v"
LOG_FILE = "yosys.log"
RUN_RECORD_FILE = "yosys_run.json"
INPUT_FILE = "yosys_smoke_input.json"
STDOUT_FILE = "yosys.stdout.txt"
STDERR_FILE = "yosys.stderr.txt"

TOP_MODULE = "adder4"
INPUT_BITS = 4
OUTPUT_BITS = 5
TRUTH_ROWS = 256
#: The truth table is exact integer arithmetic: zero mismatches allowed.
GATE_MAX_MISMATCHES = 0
#: Evidence-contract tolerance: strictly below one row (1/256 = 0.39%),
#: so only a perfect 256/256 truth table is within tolerance.  The
#: mismatch gate above remains the exact, zero-tolerance criterion.
GATE_TOLERANCE_PCT = 0.1

RTL_TEXT = """\
// Fixed Text-to-Layout Yosys probe design (#062): 4-bit adder.
module adder4(input [3:0] a, input [3:0] b, output [4:0] s);
  assign s = a + b;
endmodule
"""

FLOW_TEXT = """\
read_verilog adder4.v
synth -top adder4 -flatten
abc -g AND,XOR
opt_clean
stat
write_json netlist.json
write_verilog -noattr netlist.v
"""

#: Gate cell types the independent evaluator understands.  Anything else
#: in the netlist fails the assessment instead of being silently skipped.
_GATE_TYPES = frozenset(
    {
        "$_AND_",
        "$_OR_",
        "$_XOR_",
        "$_XNOR_",
        "$_NAND_",
        "$_NOR_",
        "$_NOT_",
        "$_BUF_",
    }
)

_VERSION_RE = re.compile(r"Yosys\s+(\d+\.\d+)")


def _gate_value(cell_type: str, inputs: dict[str, int]) -> int:
    a = inputs["A"]
    if cell_type == "$_NOT_":
        return 1 - a
    if cell_type == "$_BUF_":
        return a
    b = inputs["B"]
    if cell_type == "$_AND_":
        return a & b
    if cell_type == "$_OR_":
        return a | b
    if cell_type == "$_XOR_":
        return a ^ b
    if cell_type == "$_XNOR_":
        return 1 - (a ^ b)
    if cell_type == "$_NAND_":
        return 1 - (a & b)
    if cell_type == "$_NOR_":
        return 1 - (a | b)
    raise ValueError(f"unsupported Yosys cell type: {cell_type}")


def evaluate_netlist(module: dict[str, Any], a_value: int, b_value: int) -> int:
    """Simulate one input row of a Yosys JSON netlist module.

    Independent of Yosys: bits are propagated through the gate cells
    until a fixed point, then the ``s`` port bits are assembled LSB
    first.  Raises ``ValueError`` on unknown cell types, multi-bit
    gate connections, or undriven output bits.
    """

    ports = module["ports"]
    values: dict[int, int] = {0: 0, 1: 1}
    for name, value in (("a", a_value), ("b", b_value)):
        for index, bit in enumerate(ports[name]["bits"]):
            if isinstance(bit, int):
                values[bit] = (value >> index) & 1
    cells = list(module["cells"].values())
    for _ in range(len(cells) + 2):
        changed = False
        for cell in cells:
            cell_type = cell["type"]
            if cell_type not in _GATE_TYPES:
                raise ValueError(f"unsupported Yosys cell type: {cell_type}")
            connections = cell["connections"]
            inputs: dict[str, int] = {}
            ready = True
            for port, bits in connections.items():
                if port == "Y":
                    continue
                if len(bits) != 1:
                    raise ValueError(f"gate input {port} is not single-bit")
                bit = bits[0]
                if isinstance(bit, str):  # constant "0"/"1" in Yosys JSON
                    inputs[port] = int(bit)
                elif bit in values:
                    inputs[port] = values[bit]
                else:
                    ready = False
                    break
            if not ready:
                continue
            out_bits = connections["Y"]
            if len(out_bits) != 1 or not isinstance(out_bits[0], int):
                raise ValueError("gate output Y is not a single net bit")
            result = _gate_value(cell_type, inputs)
            if values.get(out_bits[0]) != result:
                values[out_bits[0]] = result
                changed = True
        if not changed:
            break
    total = 0
    for index, bit in enumerate(ports["s"]["bits"]):
        if isinstance(bit, str):
            bit_value = int(bit)
        elif bit in values:
            bit_value = values[bit]
        else:
            raise ValueError(f"output bit s[{index}] is undriven")
        total |= bit_value << index
    return total


def truth_table_mismatches(
    module: dict[str, Any], operation: str = "add"
) -> tuple[int, list[tuple[int, int, int, int]]]:
    """Count rows where the netlist disagrees with integer arithmetic.

    ``operation="add"`` is the probe truth (``a + b``);
    ``operation="sub"`` is the non-vacuity control (``a - b`` mod 32),
    which a correct adder netlist must fail on most rows.
    """

    if operation not in ("add", "sub"):
        raise ValueError(f"unknown operation: {operation}")
    mismatches: list[tuple[int, int, int, int]] = []
    for a_value in range(1 << INPUT_BITS):
        for b_value in range(1 << INPUT_BITS):
            expected = (
                a_value + b_value
                if operation == "add"
                else (a_value - b_value) % (1 << OUTPUT_BITS)
            )
            got = evaluate_netlist(module, a_value, b_value)
            if got != expected:
                mismatches.append((a_value, b_value, expected, got))
    return len(mismatches), mismatches


class YosysInput(BaseModel):
    """The fixed probe inputs (predeclared, not caller-tunable)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    top_module: str = TOP_MODULE
    input_bits: int = INPUT_BITS
    output_bits: int = OUTPUT_BITS
    truth_rows: int = TRUTH_ROWS
    rtl_file: str = RTL_FILE
    flow_file: str = FLOW_FILE
    netlist_file: str = NETLIST_FILE
    run_record: str = RUN_RECORD_FILE


def default_input() -> YosysInput:
    return YosysInput()


class YosysRunAssessment(BaseModel):
    """Gate judgement recomputed from the netlist file, never trusted."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    version_ok: bool
    ports_ok: bool
    cell_types_ok: bool
    cell_count: int
    cell_counts: dict[str, int]
    truth_rows: int
    mismatches: int
    matching_rows: int
    control_mismatches: int
    all_gates_pass: bool


def _load_module(netlist_path: Path) -> dict[str, Any]:
    data = json.loads(netlist_path.read_bytes())
    if not isinstance(data, dict) or not isinstance(data.get("modules"), dict):
        raise ValueError("Yosys netlist JSON has no modules object")
    module = data["modules"].get(TOP_MODULE)
    if not isinstance(module, dict):
        raise ValueError(f"Yosys netlist JSON has no {TOP_MODULE} module")
    return module


def assess_yosys_run(record: dict[str, Any], netlist_path: str | Path) -> YosysRunAssessment:
    """Recompute every gate from the run record + netlist on disk."""

    version = record.get("yosys_version")
    version_ok = version == YOSYS_VERSION and record.get("return_code") == 0
    module = _load_module(Path(netlist_path))
    ports = module.get("ports", {})
    ports_ok = (
        set(ports) == {"a", "b", "s"}
        and ports["a"].get("direction") == "input"
        and ports["b"].get("direction") == "input"
        and ports["s"].get("direction") == "output"
        and len(ports["a"].get("bits", [])) == INPUT_BITS
        and len(ports["b"].get("bits", [])) == INPUT_BITS
        and len(ports["s"].get("bits", [])) == OUTPUT_BITS
    )
    cells = module.get("cells", {})
    counts = Counter(str(cell.get("type")) for cell in cells.values())
    cell_types_ok = bool(cells) and set(counts) <= _GATE_TYPES
    if ports_ok and cell_types_ok:
        mismatches, _ = truth_table_mismatches(module, "add")
        control_mismatches, _ = truth_table_mismatches(module, "sub")
    else:
        mismatches, control_mismatches = TRUTH_ROWS, 0
    matching = TRUTH_ROWS - mismatches
    all_pass = bool(
        version_ok
        and ports_ok
        and cell_types_ok
        and mismatches <= GATE_MAX_MISMATCHES
        and control_mismatches > 0
    )
    return YosysRunAssessment(
        version_ok=version_ok,
        ports_ok=ports_ok,
        cell_types_ok=cell_types_ok,
        cell_count=sum(counts.values()),
        cell_counts=dict(sorted(counts.items())),
        truth_rows=TRUTH_ROWS,
        mismatches=mismatches,
        matching_rows=matching,
        control_mismatches=control_mismatches,
        all_gates_pass=all_pass,
    )


def _candidate_from_value(value: str | None) -> Path | None:
    if not value:
        return None
    candidate = Path(value).expanduser()
    if candidate.is_file():
        return candidate.resolve()
    if candidate.is_dir():
        for relative in (Path("bin") / "yosys", Path("yosys")):
            exe = candidate / relative
            if exe.is_file():
                return exe.resolve()
    return None


def discover_yosys(explicit: str | None = None) -> str | None:
    """Locate the yosys executable without executing it."""

    found = _candidate_from_value(explicit)
    if found is not None:
        return str(found)
    if explicit:
        return None
    found = _candidate_from_value(os.environ.get(YOSYS_ENV_VAR))
    if found is not None:
        return str(found)
    for root in tool_cache_roots():
        for relative in (Path("bin") / "yosys", Path("yosys")):
            exe = root / relative
            # Only the dedicated cache prefix counts: other tools'
            # prefixes (e.g. textlayout-siliconcompiler) also contain a
            # yosys binary, and silently using one of those would
            # misreport which install satisfied this probe.
            if root.name == YOSYS_CACHE_DIRNAME and exe.is_file():
                return str(exe.resolve())
    on_path = shutil.which("yosys")
    return str(Path(on_path).resolve()) if on_path else None


def yosys_version(explicit: str | None = None) -> str | None:
    """Version string from ``yosys -V`` (e.g. ``0.71``), or None."""

    exe = discover_yosys(explicit)
    if exe is None:
        return None
    try:
        completed = subprocess.run(
            [exe, "-V"], capture_output=True, text=True, timeout=60, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = _VERSION_RE.search(completed.stdout + completed.stderr)
    return match.group(1) if match else None


def yosys_available(explicit: str | None = None) -> bool:
    return yosys_version(explicit) == YOSYS_VERSION


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class YosysAdapter:
    """Fixed-probe Yosys adapter satisfying ``SolverAdapter``."""

    name: str = "yosys"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_yosys(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return yosys_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed adder RTL + synthesis flow; no run here."""

        _ = (spec, geometry, technology)
        out = Path(output_dir)
        try:
            out.mkdir(parents=True, exist_ok=False)
        except (FileExistsError, OSError) as exc:
            return SimulationResult(
                status="failed",
                solver="yosys",
                readiness_level=0,
                reason=f"Yosys probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        (out / inputs.rtl_file).write_text(RTL_TEXT, encoding="utf-8")
        (out / inputs.flow_file).write_text(FLOW_TEXT, encoding="utf-8")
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
            solver="yosys",
            readiness_level=2,
            reason="Yosys adder probe inputs prepared; no synthesis run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "rtl": str(out / inputs.rtl_file),
                "flow": str(out / inputs.flow_file),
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
        """Run pinned Yosys on the adder and read back the netlist."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="yosys",
                readiness_level=prepared.readiness_level,
                reason="Prepared Yosys run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="yosys",
                readiness_level=prepared.readiness_level,
                reason="Yosys 0.71 is not installed; returning SKIPPED_SOLVER_ABSENT.",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            exe = discover_yosys(executable)
            if exe is None:
                raise ValueError("Yosys executable disappeared after availability check")
            version = yosys_version(executable)
            command = [exe, "-q", "-l", LOG_FILE, FLOW_FILE]
            execution = run_subprocess(
                command, cwd=out, timeout_seconds=timeout_seconds, log_prefix="yosys"
            )
            if execution.returncode != 0:
                raise ValueError(f"Yosys probe run failed with return code {execution.returncode}")
            netlist_path = out / NETLIST_FILE
            require_artifact(netlist_path, "Yosys JSON netlist")
            require_artifact(out / NETLIST_VERILOG_FILE, "Yosys Verilog netlist")
            require_artifact(out / LOG_FILE, "Yosys log")
            record: dict[str, Any] = {
                "schema": RUN_SCHEMA,
                "yosys_version": version,
                "executable": exe,
                "command": list(execution.command),
                "return_code": execution.returncode,
                "runtime_seconds": execution.runtime_seconds,
                "netlist_file": NETLIST_FILE,
                "netlist_sha256": _sha256(netlist_path),
                "netlist_bytes": netlist_path.stat().st_size,
                "log_sha256": _sha256(out / LOG_FILE),
            }
            assessment = assess_yosys_run(record, netlist_path)
            record["assessment"] = assessment.model_dump(mode="json")
            run_path = out / RUN_RECORD_FILE
            run_path.write_text(
                json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            require_artifact(run_path, "Yosys run record")
            require_artifact(execution.stdout_path, "Yosys stdout")
            require_artifact(execution.stderr_path, "Yosys stderr")
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            return SimulationResult(
                status="failed",
                solver="yosys",
                readiness_level=prepared.readiness_level,
                reason=f"Yosys probe run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        all_pass = assessment.all_gates_pass
        rows_comparison = target_comparison(
            float(assessment.matching_rows),
            float(TRUTH_ROWS),
            GATE_TOLERANCE_PCT,
            "adder truth-table rows matching a+b",
        )
        quantities: dict[str, Any] = {
            "matching_rows": assessment.matching_rows,
            "truth_rows": assessment.truth_rows,
            "mismatches": assessment.mismatches,
            "control_mismatches": assessment.control_mismatches,
            "cell_count": assessment.cell_count,
            "cell_counts": assessment.cell_counts,
            "version_ok": assessment.version_ok,
            "ports_ok": assessment.ports_ok,
            "cell_types_ok": assessment.cell_types_ok,
            "rows_comparison": rows_comparison,
            "all_gates_pass": all_pass,
            "yosys_version": version,
            "upstream_tag_commit": YOSYS_UPSTREAM_TAG_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / RUN_RECORD_FILE),
                "netlist": str(netlist_path),
                "netlist_verilog": str(out / NETLIST_VERILOG_FILE),
                "log": str(out / LOG_FILE),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="yosys",
            readiness_level=4 if all_pass else 3,
            reason=(
                "Yosys 0.71 synthesised the 4-bit adder; the JSON netlist "
                "reproduces a+b on all 256 truth-table rows."
                if all_pass
                else "Yosys 0.71 probe executed; the version/ports/cell/truth-table gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            # Withheld on a rejected run so a passing row count alone
            # cannot mint physics_verified (see mitiq_adapter).
            target_comparison=rows_comparison if all_pass else None,
            warnings=(
                "Fixed 4-bit adder synthesis probe only; not sequential "
                "logic, technology mapping, formal verification, or a "
                "full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"Yosys {version}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> YosysRunAssessment:
        """Read a ``yosys_run.json`` + netlist and recompute the gates."""

        path = Path(output)
        directory = path if path.is_dir() else path.parent
        try:
            record = json.loads((directory / RUN_RECORD_FILE).read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"Yosys run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("Yosys run record is not a JSON object")
        return assess_yosys_run(record, directory / NETLIST_FILE)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        quantities = result.extracted_quantities
        extracted = quantities.get("matching_rows")
        error_pct: float | None = None
        if isinstance(extracted, (int, float)) and math.isfinite(extracted):
            error_pct = abs(float(extracted) - TRUTH_ROWS) / TRUTH_ROWS * 100.0
        return QuantityEvidence(
            quantity="adder truth-table rows matching a+b (of 256)",
            target_value=float(TRUTH_ROWS),
            target_unit="rows",
            extracted_value=(float(extracted) if isinstance(extracted, (int, float)) else None),
            extracted_unit="rows",
            analytical_value=float(TRUTH_ROWS),
            analytical_model=(
                "integer addition: for every 4-bit a and b the 5-bit sum "
                "s must equal a+b; all 256 combinations are enumerated"
            ),
            error_percent=error_pct,
            tolerance_percent=GATE_TOLERANCE_PCT,
            status=status,
            solver=result.solver_version or "Yosys 0.71",
            command=" ".join(result.command) if result.command else None,
            input_files=[
                result.artifacts[key] for key in ("input", "rtl", "flow") if key in result.artifacts
            ],
            output_files=[
                result.artifacts[key]
                for key in ("run", "netlist", "log", "stdout", "stderr")
                if key in result.artifacts
            ],
            parser="textlayout.solvers.yosys_adapter.YosysAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid claim."""

        if result.solver != "yosys" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        matching = result.extracted_quantities.get("matching_rows")
        if matching != TRUTH_ROWS:
            return False
        if result.extracted_quantities.get("mismatches") != 0:
            return False
        rows_comparison = result.extracted_quantities.get("rows_comparison")
        if not isinstance(rows_comparison, dict) or (
            rows_comparison.get("within_tolerance") is not True
        ):
            return False
        # Reassess the retained files: cached quantities alone must
        # not verify if the netlist/run record on disk was replaced.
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
            "solver": "yosys",
            "required_yosys_version": YOSYS_VERSION,
            "conda_build": YOSYS_CONDA_BUILD,
            "package_sha256": YOSYS_PACKAGE_SHA256,
            "upstream_tag": YOSYS_UPSTREAM_TAG,
            "upstream_tag_commit": YOSYS_UPSTREAM_TAG_COMMIT,
            "quantity": "adder truth-table rows matching a+b (of 256)",
            "gates": {"max_mismatches": GATE_MAX_MISMATCHES},
            "status": status.value,
            "parser": "textlayout.solvers.yosys_adapter.YosysAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "EVIDENCE_SCHEMA",
    "FLOW_FILE",
    "FLOW_TEXT",
    "GATE_MAX_MISMATCHES",
    "INPUT_BITS",
    "INPUT_FILE",
    "LOG_FILE",
    "NETLIST_FILE",
    "NETLIST_VERILOG_FILE",
    "OUTPUT_BITS",
    "RTL_FILE",
    "RTL_TEXT",
    "RUN_RECORD_FILE",
    "RUN_SCHEMA",
    "TOP_MODULE",
    "TRUTH_ROWS",
    "YOSYS_BINARY_BYTES",
    "YOSYS_BINARY_SHA256",
    "YOSYS_CACHE_DIRNAME",
    "YOSYS_CONDA_BUILD",
    "YOSYS_ENV_VAR",
    "YOSYS_LICENSE",
    "YOSYS_PACKAGE_BYTES",
    "YOSYS_PACKAGE_SHA256",
    "YOSYS_PACKAGE_URL",
    "YOSYS_SOURCE",
    "YOSYS_UPSTREAM_TAG",
    "YOSYS_UPSTREAM_TAG_COMMIT",
    "YOSYS_VERSION",
    "YosysAdapter",
    "YosysInput",
    "YosysRunAssessment",
    "assess_yosys_run",
    "default_input",
    "discover_yosys",
    "evaluate_netlist",
    "truth_table_mismatches",
    "yosys_available",
    "yosys_version",
]
