"""Generated MCP client driver for the #088 probe.

Runs under the isolated venv python (pinned mcp 2.3.0). Spawns the
generated server script as a stdio subprocess, initializes a real
ClientSession, lists tools, and calls rc_lowpass at f = fc and
f = 10*fc (probe mode) or with a non-numeric r_ohm (control mode).
Imports no repository code.
"""

import asyncio
import importlib.metadata
import json
import math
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
        handle.write("\n")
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
