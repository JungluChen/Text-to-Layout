"""Typed MCP Python SDK adapter: stdio tool-call probe + analytic check.

The Model Context Protocol Python SDK (``github.com/modelcontextprotocol/
python-sdk``, MIT) is the official Python implementation of MCP: a server
exposes typed tools, a client negotiates a protocol version over a
transport (here stdio), lists the tools with their JSON Schemas, and calls
them. The bounded scope is the one surface that can be executed on this
machine and checked against an exact first-principles reference: a real
client/server round trip. The generated driver, running under the isolated
venv python, spawns the generated ``MCPServer`` (the v2 name for what v1
called ``FastMCP``) as a stdio subprocess, initializes a ``ClientSession``,
lists its single ``rc_lowpass`` tool, and calls it for the driven
series-RC low-pass (R = 1 kOhm, C = 10 nF) at f = fc and f = 10*fc. The
adapter independently recomputes ``fc = 1/(2*pi*R*C)``,
``|H(f)| = 1/sqrt(1+(f/fc)^2)``, and ``phase(f) = -atan(f/fc)`` and gates
the returned structured content against them; the text content block must
carry the identical JSON. A control run calls the tool with a
non-numeric ``r_ohm`` and must be rejected by schema validation
(``is_error``), proving the typed boundary is enforced by the SDK, not
assumed.

The same RC case is used by the ngspice (#051), SKiDL (#045), and other
probes, so ``fc = 15915.494309189537 Hz`` is directly comparable; at
f = fc, ``|H| = 1/sqrt(2)`` and ``phase = -pi/4`` exactly.

Three upstream facts a reader must not re-discover:

1. **v2 renamed the server class and the wire models.** In mcp 2.x,
   ``mcp.server.fastmcp.FastMCP`` raises ``ModuleNotFoundError`` with a
   migration message; the class is ``mcp.server.mcpserver.MCPServer``.
   Result models use snake_case fields (``protocol_version``,
   ``structured_content``, ``is_error``, ``input_schema``), not the v1
   camelCase aliases. The repository's own legacy server
   (``textlayout._legacy.server``) still targets the v1 API, and
   ``pyproject.toml``/``uv.lock`` pin the core dependency at mcp 1.27.2;
   this probe therefore runs the pinned 2.3.0 only in the isolated venv
   and never imports ``mcp`` in repository code. The adapter's
   availability check is version-gated, so a core 1.x install reports
   unavailable instead of silently running the wrong API generation.
2. **Structured content needs a typed return.** A tool returning a plain
   ``dict`` produces only a text block (``structured_content is None``,
   no ``output_schema``). Returning a pydantic model yields both an
   ``output_schema`` in ``list_tools`` and ``structured_content`` on the
   call, plus a text block carrying the same JSON; the probe gates all
   three against each other.
3. **The negotiated protocol version is ``2025-11-25``** for the pinned
   2.3.0 client/server pair, and the server reports the name given to
   ``MCPServer`` (``textlayout-rc-probe``) with an empty version string.
   Both are recorded and gated, so a silent protocol or identity change
   fails the probe instead of passing unnoticed.

The SDK ships an ``mcp`` console script (the ``cli`` extra, not installed
here), but no headless probe, so -- like the SKiDL item -- the doctor
probe looks for the ``mcp-python-sdk-smoke`` launcher the isolated install
drops into ``$PREFIX/bin``.
"""

from __future__ import annotations

import importlib.util
import json
import math
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from textlayout.evidence.contract import EvidenceError, EvidenceStatus, QuantityEvidence
from textlayout.integrations.inventory import tool_cache_roots
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.simulation.models import SimulationResult, target_comparison
from textlayout.solvers.base import require_artifact, run_subprocess

MCP_SOURCE = "https://github.com/modelcontextprotocol/python-sdk"
MCP_VERSION = "2.3.0"
#: Release ``v2.3.0`` (PyPI upload 2026-10-02); the tag commit, verified
#: via the GitHub API (``GET /repos/modelcontextprotocol/python-sdk/tags``).
MCP_TAG_COMMIT = "2118f14f8a19bc158d8a1cf90af58d85d187f849"
#: ``main`` HEAD at review time (2026-12-12), verified via the GitHub API.
MCP_MAIN_COMMIT = "643f5e9242b1f6012ba713f0e820bca44cacb15e"
#: PyPI wheel ``mcp-2.3.0-py3-none-any.whl`` (368,664 bytes), downloaded
#: and hash-verified against the PyPI record before install.
MCP_WHEEL = "mcp-2.3.0-py3-none-any.whl"
MCP_WHEEL_SHA256 = "dd0c44c089d16453e8ae31a3877a0054d7a2314caaa81f5e0541b9b1734b2377"
MCP_LICENSE = "MIT"
#: Resolved by pip for the pinned install at install time.
MCP_TYPES_VERSION = "2.3.0"
PYDANTIC_VERSION = "2.14.4"
ANYIO_VERSION = "4.16.0"
MCP_ENV_VAR = "TEXTLAYOUT_MCP_PYTHON_SDK"
MCP_CACHE_DIRNAME = "textlayout-mcp-python-sdk"
MCP_SMOKE_LAUNCHER = "mcp-python-sdk-smoke"

#: Fixed smoke case (predeclared): driven series-RC low-pass, the same
#: circuit the ngspice (#051) and SKiDL (#045) probes use. The MCP tool
#: is called at f = fc and f = 10*fc.
R_OHM = 1000.0
C_F = 1e-8
FC_HZ = 15915.494309189537
MAGNITUDE_AT_FC = 0.7071067811865475  # 1/sqrt(2) (sqrt(0.5) spells 1 ulp higher)
PHASE_AT_FC_RAD = -0.7853981633974483  # -pi/4
TOOL_NAME = "rc_lowpass"
SERVER_NAME = "textlayout-rc-probe"
PROTOCOL_VERSION = "2025-11-25"

#: Acceptance gates (predeclared): the structured content returned over
#: the wire must agree with the analytic values within 1e-12 (relative
#: for fc, absolute for magnitude/phase). The gates sit far above the
#: observed error while still rejecting a wrong formula, a wrong
#: unit, or a mangled JSON round trip. (The observed errors against the
#: recomputed float formulas are exactly 0.0, and the returned
#: magnitude equals the 1/sqrt(2) float exactly.)
GATE_MAX_REL_FC_ERROR = 1e-12
GATE_MAX_ABS_MAGNITUDE_ERROR = 1e-12
GATE_MAX_ABS_PHASE_ERROR = 1e-12

#: Expected tool schemas, as (required fields, property -> JSON type).
EXPECTED_INPUT_FIELDS: dict[str, str] = {
    "r_ohm": "number",
    "c_f": "number",
    "f_hz": "number",
}
EXPECTED_OUTPUT_FIELDS: dict[str, str] = {
    "fc_hz": "number",
    "magnitude": "number",
    "phase_rad": "number",
}

#: The driver script the adapter writes into the prepared output
#: directory. It runs under the isolated venv python (which has the
#: pinned ``mcp`` 2.3.0), reads the typed input record next to it,
#: spawns the generated server script as a stdio subprocess, drives it
#: with a real ``ClientSession``, and writes ``mcp_run.json``. It
#: imports no repository code.
DRIVER_SCRIPT = "run_mcp_probe.py"
SERVER_SCRIPT = "mcp_rc_server.py"
INPUT_RECORD = "mcp_smoke_input.json"
RUN_RECORD = "mcp_run.json"
CONTROL_RUN_RECORD = "mcp_control_run.json"


def rc_corner_frequency(r_ohm: float, c_f: float) -> float:
    """Corner frequency of a series RC low-pass, ``1 / (2*pi*R*C)``."""

    return 1.0 / (2.0 * math.pi * r_ohm * c_f)


def rc_magnitude(f_hz: float, fc_hz: float) -> float:
    """``|H(f)| = 1/sqrt(1+(f/fc)^2)`` for a series RC low-pass."""

    ratio = f_hz / fc_hz
    return 1.0 / math.sqrt(1.0 + ratio * ratio)


def rc_phase_rad(f_hz: float, fc_hz: float) -> float:
    """``phase(f) = -atan(f/fc)`` for a series RC low-pass."""

    return -math.atan(f_hz / fc_hz)


def _server_source() -> str:
    """The generated MCP server: one typed ``rc_lowpass`` tool."""

    return '''"""Generated MCP server for the #088 probe: one rc_lowpass tool.

Runs under the isolated venv python (pinned mcp 2.3.0) as a stdio
subprocess of the probe driver. Imports no repository code.
"""

import math

from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel


class RcResult(BaseModel):
    fc_hz: float
    magnitude: float
    phase_rad: float


server = MCPServer("textlayout-rc-probe")


@server.tool()
def rc_lowpass(r_ohm: float, c_f: float, f_hz: float) -> RcResult:
    """Series RC low-pass: fc, |H(f)|, phase(f)."""
    fc_hz = 1.0 / (2.0 * math.pi * r_ohm * c_f)
    ratio = f_hz / fc_hz
    return RcResult(
        fc_hz=fc_hz,
        magnitude=1.0 / math.sqrt(1.0 + ratio * ratio),
        phase_rad=-math.atan(ratio),
    )


if __name__ == "__main__":
    server.run(transport="stdio")
'''


def _driver_source() -> str:
    """The generated MCP client driver (probe and control modes)."""

    return '''"""Generated MCP client driver for the #088 probe.

Runs under the isolated venv python (pinned mcp 2.3.0). Spawns the
generated server script as a stdio subprocess, initializes a real
ClientSession, lists tools, and calls rc_lowpass at f = fc and
f = 10*fc (probe mode) or with a non-numeric r_ohm (control mode).
Imports no repository code.
"""

import asyncio
import importlib.metadata
import json
import sys
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def _call_record(label, arguments, result):
    text = None
    for block in result.content or []:
        if getattr(block, "type", None) == "text":
            text = block.text
            break
    return {
        "label": label,
        "arguments": arguments,
        "is_error": bool(result.is_error),
        "structured_content": result.structured_content,
        "text_content": text,
    }


async def _run(inputs, control):
    params = StdioServerParameters(
        command=sys.executable, args=[inputs["server_script"]]
    )
    record = {
        "schema": "textlayout.mcp-run.v1",
        "mode": "control-invalid-argument" if control else "probe",
        "engine": "mcp python-sdk stdio client/server",
        "mcp_version": importlib.metadata.version("mcp"),
        "truth": {
            "r_ohm": inputs["r_ohm"],
            "c_f": inputs["c_f"],
            "fc_hz": inputs["fc_hz"],
            "tool_name": inputs["tool_name"],
            "server_name": inputs["server_name"],
            "protocol_version": inputs["protocol_version"],
        },
        "gates": {
            "max_rel_fc_error": inputs["gate_max_rel_fc_error"],
            "max_abs_magnitude_error": inputs["gate_max_abs_magnitude_error"],
            "max_abs_phase_error": inputs["gate_max_abs_phase_error"],
        },
    }
    started = time.perf_counter()
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            init = await session.initialize()
            record["protocol_version"] = init.protocol_version
            record["server_name"] = init.server_info.name
            record["server_version"] = init.server_info.version
            tools = await session.list_tools()
            record["tools"] = [
                {
                    "name": tool.name,
                    "description": tool.description,
                    "input_schema": tool.input_schema,
                    "output_schema": tool.output_schema,
                }
                for tool in tools.tools
            ]
            fc_hz = inputs["fc_hz"]
            if control:
                bad = {"r_ohm": "not-a-number", "c_f": inputs["c_f"], "f_hz": fc_hz}
                result = await session.call_tool(inputs["tool_name"], bad)
                record["calls"] = [_call_record("control_invalid", bad, result)]
            else:
                calls = []
                for label, f_hz in (("at_fc", fc_hz), ("at_10fc", 10.0 * fc_hz)):
                    arguments = {
                        "r_ohm": inputs["r_ohm"],
                        "c_f": inputs["c_f"],
                        "f_hz": f_hz,
                    }
                    result = await session.call_tool(inputs["tool_name"], arguments)
                    calls.append(_call_record(label, arguments, result))
                record["calls"] = calls
    record["results"] = {
        "return_code": 0,
        "solver_success": all(not call["is_error"] for call in record["calls"])
        if not control
        else bool(record["calls"][0]["is_error"]),
        "runtime_seconds": time.perf_counter() - started,
    }
    return record


def main() -> int:
    with open(sys.argv[1], encoding="utf-8") as handle:
        inputs = json.load(handle)
    control = len(sys.argv) > 2 and sys.argv[2] == "control-invalid-argument"
    record = asyncio.run(_run(inputs, control))
    out_name = inputs["control_run_record"] if control else inputs["run_record"]
    with open(out_name, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2, sort_keys=True)
        handle.write("\\n")
    if control:
        print("mcp control: invalid r_ohm rejected:", record["calls"][0]["is_error"])
    else:
        first = record["calls"][0]["structured_content"]
        print(
            "mcp probe: protocol",
            record["protocol_version"],
            "fc =",
            first["fc_hz"],
            "Hz, |H(fc)| =",
            first["magnitude"],
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


class McpInput(BaseModel):
    """Explicit inputs for the fixed RC low-pass MCP tool-call case."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    mcp_version: str = Field(default=MCP_VERSION, pattern=r"^2\.3\.0$")
    mcp_main_commit: str = Field(default=MCP_MAIN_COMMIT, min_length=40, max_length=40)
    mcp_tag_commit: str = Field(default=MCP_TAG_COMMIT, min_length=40, max_length=40)
    wheel_sha256: str = Field(default=MCP_WHEEL_SHA256, min_length=64, max_length=64)
    input_record: str = Field(default=INPUT_RECORD)
    driver_script: str = Field(default=DRIVER_SCRIPT)
    server_script: str = Field(default=SERVER_SCRIPT)
    run_record: str = Field(default=RUN_RECORD)
    control_run_record: str = Field(default=CONTROL_RUN_RECORD)
    tool_name: str = Field(default=TOOL_NAME, min_length=1)
    server_name: str = Field(default=SERVER_NAME, min_length=1)
    protocol_version: str = Field(default=PROTOCOL_VERSION, min_length=1)
    r_ohm: float = Field(default=R_OHM, gt=0)
    c_f: float = Field(default=C_F, gt=0)
    fc_hz: float = Field(default=FC_HZ, gt=0)
    magnitude_at_fc: float = Field(default=MAGNITUDE_AT_FC, gt=0)
    phase_at_fc_rad: float = Field(default=PHASE_AT_FC_RAD, lt=0)
    gate_max_rel_fc_error: float = Field(default=GATE_MAX_REL_FC_ERROR, gt=0)
    gate_max_abs_magnitude_error: float = Field(default=GATE_MAX_ABS_MAGNITUDE_ERROR, gt=0)
    gate_max_abs_phase_error: float = Field(default=GATE_MAX_ABS_PHASE_ERROR, gt=0)

    @model_validator(mode="after")
    def _model_consistent(self) -> "McpInput":
        if abs(rc_corner_frequency(self.r_ohm, self.c_f) - self.fc_hz) > 1e-12 * self.fc_hz:
            raise ValueError("fc_hz is inconsistent with r_ohm/c_f")
        if abs(rc_magnitude(self.fc_hz, self.fc_hz) - self.magnitude_at_fc) > 1e-15:
            raise ValueError("magnitude_at_fc is inconsistent with 1/sqrt(2)")
        if abs(rc_phase_rad(self.fc_hz, self.fc_hz) - self.phase_at_fc_rad) > 1e-15:
            raise ValueError("phase_at_fc_rad is inconsistent with -pi/4")
        return self


class McpRunAssessment(BaseModel):
    """Strict reading of a ``mcp_run.json`` tool-call record."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(validation_alias="schema", pattern=r"^textlayout\.mcp-run\.v1$")
    fc_hz: float = Field(gt=0)
    fc_rel_error: float = Field(ge=0)
    magnitude_at_fc: float = Field(gt=0)
    magnitude_error: float = Field(ge=0)
    phase_at_fc_rad: float = Field(lt=0)
    phase_error: float = Field(ge=0)
    magnitude_at_10fc: float = Field(gt=0)
    phase_at_10fc_rad: float = Field(lt=0)
    magnitude_10fc_error: float = Field(ge=0)
    phase_10fc_error: float = Field(ge=0)
    tool_schema_ok: bool
    text_matches_structured: bool
    protocol_version: str = Field(min_length=1)
    return_code: int
    solver_success: bool
    all_gates_pass: bool


class McpControlAssessment(BaseModel):
    """Strict reading of a ``mcp_control_run.json`` (invalid-arg control)."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, populate_by_name=True)
    record_schema: str = Field(validation_alias="schema", pattern=r"^textlayout\.mcp-run\.v1$")
    mode: str = Field(pattern=r"^control-invalid-argument$")
    call_is_error: bool
    control_detected: bool


def default_input() -> McpInput:
    """The one predeclared smoke case, from the module-level truth."""

    return McpInput()


def _schema_fields_ok(schema: Any, expected: dict[str, str]) -> bool:
    """True when a JSON Schema declares exactly the expected fields."""

    if not isinstance(schema, dict):
        return False
    properties = schema.get("properties")
    required = schema.get("required")
    if not isinstance(properties, dict) or not isinstance(required, list):
        return False
    if set(required) != set(expected) or set(properties) != set(expected):
        return False
    if schema.get("type") != "object":
        return False
    return all(
        isinstance(properties[name], dict) and properties[name].get("type") == json_type
        for name, json_type in expected.items()
    )


def _call_by_label(calls: Any, label: str) -> dict[str, Any]:
    if not isinstance(calls, list):
        raise ValueError("MCP run record calls is not a list")
    for call in calls:
        if isinstance(call, dict) and call.get("label") == label:
            return call
    raise ValueError(f"MCP run record has no call labelled {label!r}")


def _structured_values(call: dict[str, Any]) -> tuple[float, float, float, bool]:
    """(fc, magnitude, phase, text_matches) from one recorded call."""

    structured = call.get("structured_content")
    if not isinstance(structured, dict):
        raise ValueError("MCP call has no structured_content object")
    try:
        fc_hz = float(structured["fc_hz"])
        magnitude = float(structured["magnitude"])
        phase = float(structured["phase_rad"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"MCP structured_content is missing fields: {exc}") from exc
    if not all(math.isfinite(value) for value in (fc_hz, magnitude, phase)):
        raise ValueError("MCP structured_content values are not finite")
    text_matches = False
    text = call.get("text_content")
    if isinstance(text, str):
        try:
            text_matches = json.loads(text) == structured
        except ValueError:
            text_matches = False
    return fc_hz, magnitude, phase, text_matches


def assess_mcp_run(run: dict[str, Any]) -> McpRunAssessment:
    """Validate a run record, judging every gate from first principles.

    The analytic fc/magnitude/phase are recomputed here from the
    canonical R/C, never trusted from the record's own flags: a record
    whose truth was altered, whose tool schema drifted, or whose
    structured values were tampered with must fail. Raises
    ``ValueError`` on a malformed record.
    """

    try:
        results = run["results"]
        truth = run["truth"]
        recorded_version = str(run["mcp_version"])
        protocol_version = str(run["protocol_version"])
        server_name = str(run["server_name"])
        solver_success = bool(results["solver_success"])
        return_code = int(results["return_code"])
        truth_r = float(truth["r_ohm"])
        truth_c = float(truth["c_f"])
        truth_fc = float(truth["fc_hz"])
        tools = run["tools"]
        calls = run["calls"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"MCP run record is missing required fields: {exc}") from exc
    canonical = default_input()
    truth_matches = (
        recorded_version == MCP_VERSION
        and protocol_version == PROTOCOL_VERSION
        and server_name == SERVER_NAME
        and truth_r == canonical.r_ohm
        and truth_c == canonical.c_f
        and truth_fc == canonical.fc_hz
    )
    tool_schema_ok = (
        isinstance(tools, list)
        and len(tools) == 1
        and isinstance(tools[0], dict)
        and tools[0].get("name") == TOOL_NAME
        and _schema_fields_ok(tools[0].get("input_schema"), EXPECTED_INPUT_FIELDS)
        and _schema_fields_ok(tools[0].get("output_schema"), EXPECTED_OUTPUT_FIELDS)
    )
    at_fc = _call_by_label(calls, "at_fc")
    at_10fc = _call_by_label(calls, "at_10fc")
    fc_hz, magnitude, phase, text_ok_fc = _structured_values(at_fc)
    fc_10, magnitude_10, phase_10, text_ok_10 = _structured_values(at_10fc)
    analytic_fc = rc_corner_frequency(canonical.r_ohm, canonical.c_f)
    fc_rel_error = abs(fc_hz - analytic_fc) / analytic_fc
    magnitude_error = abs(magnitude - rc_magnitude(analytic_fc, analytic_fc))
    phase_error = abs(phase - rc_phase_rad(analytic_fc, analytic_fc))
    magnitude_10fc_error = abs(magnitude_10 - rc_magnitude(10.0 * analytic_fc, analytic_fc))
    phase_10fc_error = abs(phase_10 - rc_phase_rad(10.0 * analytic_fc, analytic_fc))
    arguments_ok = True
    for call, f_hz in ((at_fc, analytic_fc), (at_10fc, 10.0 * analytic_fc)):
        arguments = call.get("arguments")
        if not isinstance(arguments, dict):
            arguments_ok = False
            break
        arguments_ok = arguments_ok and (
            arguments.get("r_ohm") == canonical.r_ohm
            and arguments.get("c_f") == canonical.c_f
            and isinstance(arguments.get("f_hz"), (int, float))
            and abs(float(arguments["f_hz"]) - f_hz) <= 1e-12 * f_hz
            and call.get("is_error") is False
        )
    text_matches = text_ok_fc and text_ok_10
    all_pass = (
        solver_success
        and return_code == 0
        and truth_matches
        and tool_schema_ok
        and arguments_ok
        and text_matches
        and abs(fc_10 - analytic_fc) / analytic_fc <= GATE_MAX_REL_FC_ERROR
        and fc_rel_error <= GATE_MAX_REL_FC_ERROR
        and magnitude_error <= GATE_MAX_ABS_MAGNITUDE_ERROR
        and phase_error <= GATE_MAX_ABS_PHASE_ERROR
        and magnitude_10fc_error <= GATE_MAX_ABS_MAGNITUDE_ERROR
        and phase_10fc_error <= GATE_MAX_ABS_PHASE_ERROR
    )
    return McpRunAssessment(
        record_schema=run["schema"],
        fc_hz=fc_hz,
        fc_rel_error=fc_rel_error,
        magnitude_at_fc=magnitude,
        magnitude_error=magnitude_error,
        phase_at_fc_rad=phase,
        phase_error=phase_error,
        magnitude_at_10fc=magnitude_10,
        phase_at_10fc_rad=phase_10,
        magnitude_10fc_error=magnitude_10fc_error,
        phase_10fc_error=phase_10fc_error,
        tool_schema_ok=tool_schema_ok,
        text_matches_structured=text_matches,
        protocol_version=protocol_version,
        return_code=return_code,
        solver_success=solver_success,
        all_gates_pass=all_pass,
    )


def assess_mcp_control_run(run: dict[str, Any]) -> McpControlAssessment:
    """Validate the invalid-argument control: the call must be rejected.

    The control calls ``rc_lowpass`` with ``r_ohm="not-a-number"``. The
    SDK's schema validation must reject it (``is_error`` true) and the
    error text must name the offending field, proving the typed tool
    boundary is enforced over the wire.
    """

    try:
        mode = str(run["mode"])
        call = _call_by_label(run["calls"], "control_invalid")
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"MCP control record is missing required fields: {exc}") from exc
    call_is_error = call.get("is_error") is True
    text = call.get("text_content")
    names_field = isinstance(text, str) and "r_ohm" in text
    return McpControlAssessment(
        record_schema=run["schema"],
        mode=mode,
        call_is_error=call_is_error,
        control_detected=(mode == "control-invalid-argument" and call_is_error and names_field),
    )


def _prefix_from_smoke_launcher(launcher: Path) -> Path | None:
    """Map a ``mcp-python-sdk-smoke`` path to the install prefix, or None.

    Layout is ``$PREFIX/bin/mcp-python-sdk-smoke`` (the install script's
    launcher); anything else is not our install.
    """

    absolute = launcher.absolute()
    if len(absolute.parts) >= 2 and absolute.parts[-2] == "bin":
        return Path(*absolute.parts[:-2])
    return None


def _locate_prefix_from_value(value: str | None) -> Path | None:
    """Resolve one explicit/env-var value to an install prefix."""

    if not value:
        return None
    candidate = Path(value).expanduser()
    if candidate.is_dir():
        if (candidate / "venv" / "bin" / "python").is_file() and (
            candidate / "bin" / MCP_SMOKE_LAUNCHER
        ).is_file():
            return candidate.absolute()
        return None
    if candidate.is_file():
        if candidate.name == MCP_SMOKE_LAUNCHER:
            return _prefix_from_smoke_launcher(candidate)
        if candidate.name == "python":
            venv_bin = candidate.parent
            if venv_bin.name == "bin" and venv_bin.parent.name == "venv":
                return venv_bin.parent.parent.absolute()
        return None
    resolved = shutil.which(value)
    if resolved:
        return _prefix_from_smoke_launcher(Path(resolved))
    return None


def _locate_mcp(explicit: str | None = None) -> Path | None:
    """Locate the isolated MCP SDK prefix without executing a workload.

    Order mirrors :func:`textlayout.integrations.inventory.probe_target`:
    an explicit path, ``TEXTLAYOUT_MCP_PYTHON_SDK`` (a prefix directory,
    the ``mcp-python-sdk-smoke`` launcher or the venv ``python``, or a
    ``PATH`` name), ``mcp-python-sdk-smoke`` on ``PATH``, then the
    repository ``.tools`` tree and every ``$HOME/.cache/textlayout-*``
    directory. The path is made absolute WITHOUT resolving symlinks.
    """

    for value in (
        explicit,
        os.environ.get(MCP_ENV_VAR) if explicit is None else None,
    ):
        prefix = _locate_prefix_from_value(value)
        if prefix is not None:
            return prefix
        if value:
            return None
    resolved = shutil.which(MCP_SMOKE_LAUNCHER)
    if resolved:
        prefix = _prefix_from_smoke_launcher(Path(resolved))
        if prefix is not None:
            return prefix
    for root in tool_cache_roots():
        if not root.is_dir():
            continue
        for candidate in sorted(root.glob(f"bin/{MCP_SMOKE_LAUNCHER}")):
            try:
                if candidate.is_file() and os.access(candidate, os.X_OK):
                    prefix = _prefix_from_smoke_launcher(candidate)
                    if prefix is not None:
                        return prefix
            except OSError:
                continue
    return None


def discover_mcp(explicit: str | None = None) -> str | None:
    """Return the discovered isolated MCP SDK install prefix, or None.

    Discovery never installs, downloads, or executes a solver workload.
    """

    try:
        prefix = _locate_mcp(explicit)
    except (OSError, ValueError):
        return None
    return str(prefix) if prefix is not None else None


def _venv_python(prefix: Path) -> Path | None:
    """The isolated venv interpreter for one prefix, or None."""

    candidate = prefix / "venv" / "bin" / "python"
    return candidate if candidate.is_file() else None


def _venv_package_version(python: Path, package: str) -> str | None:
    """Version of ``package`` in the venv, via importlib.metadata, or None."""

    try:
        completed = subprocess.run(
            [
                str(python),
                "-c",
                f"import importlib.metadata; print(importlib.metadata.version({package!r}))",
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    version = (completed.stdout or "").strip()
    return version or None


def _current_interpreter_has_mcp() -> bool:
    """True when ``mcp`` is importable in the running interpreter.

    A module-level helper (rather than an inline ``find_spec`` call) so
    tests can neutralize the in-process fallback without patching
    ``importlib`` globally. ``find_spec`` never executes the package
    ``__init__``. Note the repository core dependency is mcp 1.27.2, so
    presence alone is not enough: :func:`mcp_available` also gates on
    the pinned 2.3.0 version.
    """

    return importlib.util.find_spec("mcp") is not None


def mcp_python(explicit: str | None = None) -> str | None:
    """Path of the venv python that can run the upstream probe, or None.

    Prefers the isolated install; falls back to the current interpreter
    when ``mcp`` is importable there (a developer install). An explicit
    or env-var location that does not resolve never falls back: the
    caller named an install, and silently using another interpreter
    would misreport which SDK ran.
    """

    prefix = _locate_mcp(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return str(python)
        return None
    if explicit is not None or os.environ.get(MCP_ENV_VAR):
        return None
    if _current_interpreter_has_mcp():
        return sys.executable
    return None


def mcp_version(explicit: str | None = None) -> str | None:
    """Version string of the discovered MCP SDK install, or None."""

    prefix = _locate_mcp(explicit)
    if prefix is not None:
        python = _venv_python(prefix)
        if python is not None:
            return _venv_package_version(python, "mcp")
        return None
    if explicit is not None or os.environ.get(MCP_ENV_VAR):
        return None
    if _current_interpreter_has_mcp():
        try:
            import importlib.metadata

            return importlib.metadata.version("mcp")
        except Exception:
            return None
    return None


def mcp_available(explicit: str | None = None) -> bool:
    """True only when the pinned MCP SDK 2.3.0 install is discoverable."""

    if mcp_python(explicit) is None:
        return False
    return mcp_version(explicit) == MCP_VERSION


@dataclass(frozen=True, slots=True)
class McpPythonSdkAdapter:
    """Fixed-probe MCP Python SDK adapter satisfying ``SolverAdapter``."""

    name: str = "mcp-python-sdk"

    def discover(self, explicit: str | None = None) -> str | None:
        return discover_mcp(explicit)

    def available(self, explicit: str | None = None) -> bool:
        return mcp_available(explicit)

    def prepare(
        self,
        spec: LayoutSpec,
        geometry: Geometry,
        technology: Technology,
        output_dir: str | Path,
    ) -> SimulationResult:
        """Write the fixed RC low-pass MCP probe inputs; no call is run here.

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
                solver="mcp-python-sdk",
                readiness_level=0,
                reason=f"MCP probe output directory already exists: {out}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        except OSError as exc:
            return SimulationResult(
                status="failed",
                solver="mcp-python-sdk",
                readiness_level=0,
                reason=f"MCP probe preparation failed: {exc}",
                output_dir=out,
                warnings=("Prepared inputs are not solver evidence.",),
            )
        inputs = default_input()
        payload = out / inputs.input_record
        payload.write_text(inputs.model_dump_json(indent=2) + "\n", encoding="utf-8")
        driver = out / inputs.driver_script
        driver.write_text(_driver_source(), encoding="utf-8")
        server = out / inputs.server_script
        server.write_text(_server_source(), encoding="utf-8")
        return SimulationResult(
            status="prepared",
            solver="mcp-python-sdk",
            readiness_level=2,
            reason="MCP RC low-pass tool-call probe inputs prepared; no call run.",
            output_dir=out,
            artifacts={
                "input": str(payload),
                "driver": str(driver),
                "server": str(server),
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
        """Run the pinned upstream MCP client/server probe over stdio."""

        if prepared.output_dir is None:
            return SimulationResult(
                status="failed",
                solver="mcp-python-sdk",
                readiness_level=prepared.readiness_level,
                reason="Prepared MCP run has no output directory.",
                artifacts=dict(prepared.artifacts),
                warnings=prepared.warnings,
            )
        out = Path(prepared.output_dir)
        artifacts = dict(prepared.artifacts)
        try:
            inputs = McpInput.model_validate_json(Path(artifacts["input"]).read_bytes())
        except (KeyError, OSError, ValueError) as exc:
            return SimulationResult(
                status="failed",
                solver="mcp-python-sdk",
                readiness_level=prepared.readiness_level,
                reason=f"MCP probe input is missing or invalid: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        if not self.available(executable):
            return SimulationResult(
                status="skipped",
                solver="mcp-python-sdk",
                readiness_level=prepared.readiness_level,
                reason=("MCP SDK 2.3.0 is not installed; returning SKIPPED_SOLVER_ABSENT."),
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        started = time.perf_counter()
        try:
            python = mcp_python(executable)
            if python is None:
                raise ValueError("MCP SDK 2.3.0 python disappeared after availability check")
            command = [python, inputs.driver_script, inputs.input_record]
            execution = run_subprocess(
                command,
                cwd=out,
                timeout_seconds=timeout_seconds,
                log_prefix="mcp",
            )
            if execution.returncode != 0:
                raise ValueError(f"MCP probe run failed with return code {execution.returncode}")
            run_path = out / inputs.run_record
            record = json.loads(run_path.read_bytes())
            if not isinstance(record, dict):
                raise ValueError("MCP run record is not a JSON object")
            assessment = assess_mcp_run(record)
            all_pass = assessment.all_gates_pass
            require_artifact(run_path, "MCP run record")
            require_artifact(execution.stdout_path, "MCP stdout")
            require_artifact(execution.stderr_path, "MCP stderr")
        except (
            OSError,
            ValueError,
            RuntimeError,
            subprocess.TimeoutExpired,
        ) as exc:
            return SimulationResult(
                status="failed",
                solver="mcp-python-sdk",
                readiness_level=prepared.readiness_level,
                reason=f"MCP probe run failed: {type(exc).__name__}: {exc}",
                output_dir=out,
                artifacts=artifacts,
                warnings=prepared.warnings,
            )
        # The fc-only comparison is the truthful record of the returned
        # corner frequency, and it stays in extracted_quantities. The
        # result-level comparison is withheld on a rejected run: the
        # shared ``SimulationResult.physics_verified`` property treats a
        # passing top-level comparison as a physics-verified claim, so a
        # run rejected by any other gate (schema, magnitude, phase, text
        # mismatch) must not carry one.
        fc_comparison = target_comparison(
            assessment.fc_hz,
            FC_HZ,
            GATE_MAX_REL_FC_ERROR * 100.0,
            "series-RC low-pass corner frequency fc",
        )
        quantities: dict[str, Any] = {
            "fc_hz": assessment.fc_hz,
            "fc_rel_error": assessment.fc_rel_error,
            "magnitude_at_fc": assessment.magnitude_at_fc,
            "magnitude_error": assessment.magnitude_error,
            "phase_at_fc_rad": assessment.phase_at_fc_rad,
            "phase_error": assessment.phase_error,
            "magnitude_at_10fc": assessment.magnitude_at_10fc,
            "phase_at_10fc_rad": assessment.phase_at_10fc_rad,
            "magnitude_10fc_error": assessment.magnitude_10fc_error,
            "phase_10fc_error": assessment.phase_10fc_error,
            "tool_schema_ok": assessment.tool_schema_ok,
            "text_matches_structured": assessment.text_matches_structured,
            "protocol_version": assessment.protocol_version,
            "fc_comparison": fc_comparison,
            "all_gates_pass": all_pass,
            "mcp_version": record["mcp_version"],
            "mcp_tag_commit": MCP_TAG_COMMIT,
        }
        artifacts.update(
            {
                "run": str(out / inputs.run_record),
                "stdout": str(execution.stdout_path),
                "stderr": str(execution.stderr_path),
            }
        )
        return SimulationResult(
            status="executed",
            solver="mcp-python-sdk",
            readiness_level=4 if all_pass else 3,
            reason=(
                "MCP SDK 2.3.0 stdio client/server round trip returned "
                "the series-RC low-pass fc, |H|, and phase within the "
                "gates at f = fc and f = 10*fc, with matching tool "
                "schemas and text/structured content."
                if all_pass
                else "MCP SDK 2.3.0 probe executed; the schema/value gates failed."
            ),
            output_dir=out,
            artifacts=artifacts,
            extracted_quantities=quantities,
            target_comparison=(
                target_comparison(
                    assessment.fc_hz,
                    FC_HZ,
                    GATE_MAX_REL_FC_ERROR * 100.0,
                    "series-RC low-pass corner frequency",
                )
                if all_pass
                else None
            ),
            warnings=(
                "Fixed stdio rc_lowpass tool-call probe only; not an "
                "HTTP/SSE transport, resources/prompts, sampling, or "
                "full-toolkit claim.",
            ),
            command=tuple(execution.command),
            return_code=execution.returncode,
            runtime_seconds=time.perf_counter() - started,
            solver_version=f"MCP Python SDK {record['mcp_version']}",
        )

    def run(
        self,
        prepared: SimulationResult,
        *,
        executable: str | None = None,
        timeout_seconds: int = 600,
    ) -> SimulationResult:
        return self.execute(prepared, executable=executable, timeout_seconds=timeout_seconds)

    def parse(self, output: Path) -> McpRunAssessment:
        """Read a ``mcp_run.json`` and judge the gates."""

        path = Path(output)
        directory = path if path.is_dir() else path.parent
        run_path = directory / RUN_RECORD
        try:
            record = json.loads(run_path.read_bytes())
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"MCP run record is missing or invalid: {exc}") from exc
        if not isinstance(record, dict):
            raise ValueError("MCP run record is not a JSON object")
        return assess_mcp_run(record)

    def _quantity_evidence(
        self, result: SimulationResult, status: EvidenceStatus
    ) -> QuantityEvidence:
        """Build the shared-contract record for the returned fc.

        The error is recomputed from the extracted and model fc values,
        never copied from a caller-supplied pass flag, and the contract
        itself rejects a PHYSICS_VERIFIED claim that lacks a solver, a
        parser, an extracted value, or existing non-empty solver outputs.
        """

        quantities = result.extracted_quantities
        extracted = quantities.get("fc_hz")
        target = FC_HZ
        if isinstance(extracted, (int, float)) and math.isfinite(extracted) and target != 0:
            error_pct: float | None = abs(float(extracted) - float(target)) / float(target) * 100.0
        else:
            error_pct = None
        return QuantityEvidence(
            quantity=("series-RC low-pass corner frequency fc vs 1/(2*pi*R*C)"),
            target_value=float(target),
            target_unit="Hz",
            extracted_value=(float(extracted) if isinstance(extracted, (int, float)) else None),
            extracted_unit="Hz",
            analytical_value=float(target),
            analytical_model="series RC low-pass, fc = 1/(2*pi*R*C) (R = 1 kOhm, C = 10 nF)",
            error_percent=error_pct,
            tolerance_percent=GATE_MAX_REL_FC_ERROR * 100.0,
            status=status,
            solver=result.solver_version or "MCP Python SDK 2.3.0",
            command=" ".join(result.command) if result.command else None,
            input_files=(
                [
                    result.artifacts[key]
                    for key in ("input", "driver", "server")
                    if key in result.artifacts
                ]
            ),
            output_files=(
                [
                    result.artifacts[key]
                    for key in ("run", "stdout", "stderr")
                    if key in result.artifacts
                ]
            ),
            parser="textlayout.solvers.mcp_python_sdk_adapter.McpPythonSdkAdapter.parse",
        )

    def verify(self, result: SimulationResult) -> bool:
        """True only when the result mints a contract-valid verified claim.

        A hand-built ``SimulationResult`` with ``all_gates_pass=True``
        but no extracted fc, no in-tolerance target comparisons, or no
        retained solver outputs must not verify. The fc, magnitude, and
        phase gates are recomputed here from the extracted values
        against the analytic constants; supplied pass flags are never
        trusted on their own.
        """

        if result.solver != "mcp-python-sdk" or result.status != "executed":
            return False
        if result.extracted_quantities.get("all_gates_pass") is not True:
            return False
        comparison = result.target_comparison
        if comparison is None or comparison.get("within_tolerance") is not True:
            return False
        fc_value = result.extracted_quantities.get("fc_hz")
        if (
            not isinstance(fc_value, (int, float))
            or not math.isfinite(fc_value)
            or abs(float(fc_value) - FC_HZ) / FC_HZ > GATE_MAX_REL_FC_ERROR
        ):
            return False
        magnitude = result.extracted_quantities.get("magnitude_at_fc")
        if (
            not isinstance(magnitude, (int, float))
            or not math.isfinite(magnitude)
            or abs(float(magnitude) - MAGNITUDE_AT_FC) > GATE_MAX_ABS_MAGNITUDE_ERROR
        ):
            return False
        phase = result.extracted_quantities.get("phase_at_fc_rad")
        if (
            not isinstance(phase, (int, float))
            or not math.isfinite(phase)
            or abs(float(phase) - PHASE_AT_FC_RAD) > GATE_MAX_ABS_PHASE_ERROR
        ):
            return False
        magnitude_10 = result.extracted_quantities.get("magnitude_at_10fc")
        if (
            not isinstance(magnitude_10, (int, float))
            or not math.isfinite(magnitude_10)
            or abs(float(magnitude_10) - rc_magnitude(10.0 * FC_HZ, FC_HZ))
            > GATE_MAX_ABS_MAGNITUDE_ERROR
        ):
            return False
        phase_10 = result.extracted_quantities.get("phase_at_10fc_rad")
        if (
            not isinstance(phase_10, (int, float))
            or not math.isfinite(phase_10)
            or abs(float(phase_10) - rc_phase_rad(10.0 * FC_HZ, FC_HZ)) > GATE_MAX_ABS_PHASE_ERROR
        ):
            return False
        for error_key, gate in (
            ("magnitude_10fc_error", GATE_MAX_ABS_MAGNITUDE_ERROR),
            ("phase_10fc_error", GATE_MAX_ABS_PHASE_ERROR),
        ):
            error_value = result.extracted_quantities.get(error_key)
            if (
                not isinstance(error_value, (int, float))
                or not math.isfinite(error_value)
                or float(error_value) > gate
            ):
                return False
        if result.extracted_quantities.get("tool_schema_ok") is not True:
            return False
        if result.extracted_quantities.get("text_matches_structured") is not True:
            return False
        if result.extracted_quantities.get("protocol_version") != PROTOCOL_VERSION:
            return False
        fc_comparison = result.extracted_quantities.get("fc_comparison")
        if not isinstance(fc_comparison, dict) or fc_comparison.get("within_tolerance") is not True:
            return False
        try:
            self._quantity_evidence(result, EvidenceStatus.PHYSICS_VERIFIED)
        except (EvidenceError, ValidationError):
            return False
        return True

    def to_evidence(self, result: SimulationResult) -> dict[str, Any]:
        """Map the adapter result onto the shared evidence vocabulary.

        The claim is explicit: the fc, |H|, and phase returned by the
        upstream MCP SDK 2.3.0 stdio tool call for the driven series-RC
        low-pass agree with the exact analytic values within the stated
        gates, with matching tool schemas and text/structured content.
        No HTTP/SSE transport, resources/prompts, sampling, or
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
        quantity_evidence = None
        if status is EvidenceStatus.PHYSICS_VERIFIED:
            quantity_evidence = self._quantity_evidence(result, status).model_dump(mode="json")
        return {
            "schema": "textlayout.mcp-python-sdk-adapter-evidence.v1",
            "quantity_evidence": quantity_evidence,
            "solver": "mcp-python-sdk",
            "required_mcp_version": MCP_VERSION,
            "source_pin": MCP_TAG_COMMIT,
            "source_main_commit": MCP_MAIN_COMMIT,
            "wheel_sha256": MCP_WHEEL_SHA256,
            "quantity": "series-RC low-pass corner frequency fc vs 1/(2*pi*R*C)",
            "gates": {
                "max_rel_fc_error": GATE_MAX_REL_FC_ERROR,
                "max_abs_magnitude_error": GATE_MAX_ABS_MAGNITUDE_ERROR,
                "max_abs_phase_error": GATE_MAX_ABS_PHASE_ERROR,
            },
            "status": status.value,
            "parser": "textlayout.solvers.mcp_python_sdk_adapter.McpPythonSdkAdapter.parse",
            "result": result.to_dict(),
        }


__all__ = [
    "ANYIO_VERSION",
    "C_F",
    "CONTROL_RUN_RECORD",
    "DRIVER_SCRIPT",
    "EXPECTED_INPUT_FIELDS",
    "EXPECTED_OUTPUT_FIELDS",
    "FC_HZ",
    "GATE_MAX_ABS_MAGNITUDE_ERROR",
    "GATE_MAX_ABS_PHASE_ERROR",
    "GATE_MAX_REL_FC_ERROR",
    "INPUT_RECORD",
    "MAGNITUDE_AT_FC",
    "MCP_CACHE_DIRNAME",
    "MCP_ENV_VAR",
    "MCP_LICENSE",
    "MCP_MAIN_COMMIT",
    "MCP_SMOKE_LAUNCHER",
    "MCP_SOURCE",
    "MCP_TAG_COMMIT",
    "MCP_TYPES_VERSION",
    "MCP_VERSION",
    "MCP_WHEEL",
    "MCP_WHEEL_SHA256",
    "PHASE_AT_FC_RAD",
    "PROTOCOL_VERSION",
    "PYDANTIC_VERSION",
    "R_OHM",
    "RUN_RECORD",
    "SERVER_NAME",
    "SERVER_SCRIPT",
    "TOOL_NAME",
    "McpControlAssessment",
    "McpInput",
    "McpPythonSdkAdapter",
    "McpRunAssessment",
    "assess_mcp_control_run",
    "assess_mcp_run",
    "default_input",
    "discover_mcp",
    "mcp_available",
    "mcp_python",
    "mcp_version",
    "rc_corner_frequency",
    "rc_magnitude",
    "rc_phase_rad",
]
