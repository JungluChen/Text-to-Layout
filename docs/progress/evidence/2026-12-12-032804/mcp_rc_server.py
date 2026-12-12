"""Generated MCP server for the #088 probe: one rc_lowpass tool.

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
