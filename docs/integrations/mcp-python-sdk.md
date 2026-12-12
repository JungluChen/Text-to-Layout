# MCP Python SDK acceptance work — checklist entry 088

**Scope (bounded):** MCP Python SDK stdio tool-call probe only: a real
`ClientSession` in the isolated venv spawns the generated `MCPServer`
(mcp 2.3.0) over stdio, negotiates protocol `2025-11-25`, lists the
single typed `rc_lowpass` tool (input/output JSON Schemas gated), and
calls it for the driven series-RC low-pass (R = 1 kOhm, C = 10 nF) at
f = fc and f = 10·fc; structured content recovers
fc = 15915.494309189537 Hz, |H(fc)| = 0.7071067811865475,
phase(fc) = −0.7853981633974483 rad (all errors 0.0 against the
analytic formulas, 1e-12 gates), text content carries identical JSON,
and an invalid-argument control call is rejected by schema validation.
No HTTP/SSE transport, resources/prompts, sampling, elicitation, or
full-toolkit claim.

This replaces the deleted #088 GDS2Touchstone catalog label (no such
upstream; see the goal workspace deletion record). The catalog probe
spec was incomplete (`modules=("mcp",)` only) and is corrected here
with the smoke launcher, env var, and a note.

## Pinned source and scope

- Upstream: https://github.com/modelcontextprotocol/python-sdk
  (official Model Context Protocol Python SDK), MIT license
  (verified via the GitHub API: `license.spdx_id = MIT`).
- Pinned release: **v2.3.0**, tag commit
  `2118f14f8a19bc158d8a1cf90af58d85d187f849` (GitHub tags API);
  `main` HEAD at review time (2026-12-12)
  `643f5e9242b1f6012ba713f0e820bca44cacb15e`. v2.3.0 is the latest
  release on PyPI (uploaded 2026-10-02), so there is no pin-vs-latest
  gap.
- Install artifact: PyPI wheel `mcp-2.3.0-py3-none-any.whl`,
  368,664 bytes, sha256
  `dd0c44c089d16453e8ae31a3877a0054d7a2314caaa81f5e0541b9b1734b2377`,
  downloaded and hash-verified against the PyPI record before install
  into the isolated venv `$HOME/.cache/textlayout-mcp-python-sdk/venv`
  (Python 3.12.3). Resolved dependencies include mcp-types 2.3.0,
  pydantic 2.14.4, anyio 4.16.0 (full list in the install evidence).
  First install attempt succeeded; no host packages were installed.
  Install command and isolation details:
  `docs/integrations/plugins/088-mcp-python-sdk.json`.
- Attribution: `external_tools/registry.toml` +
  `external_tools/lock.toml` entries and the generated
  `THIRD_PARTY_NOTICES.md` section. No SDK code is vendored;
  repository code never imports `mcp` in the adapter (only the
  generated driver/server, running under the isolated venv python,
  touch the upstream package).

## Relation to the repository's existing surfaces

The repository already depends on the SDK: `pyproject.toml` requires
`mcp[cli]>=1.2.0` and `uv.lock` resolves **mcp 1.27.2**, which the
frozen legacy server (`src/textlayout/_legacy/server.py`, the
`text_to_gds` MCP surface) uses through the v1
`mcp.server.fastmcp.FastMCP` API. That existing use is exactly why
this item needs its own bounded scope instead of an import check:

- **v2 is a different API generation.** In mcp 2.x,
  `mcp.server.fastmcp` raises `ModuleNotFoundError` with a migration
  message; the server class is `mcp.server.mcpserver.MCPServer`, and
  result models use snake_case fields (`protocol_version`,
  `structured_content`, `is_error`, `input_schema`). The probe
  exercises the v2 surface end to end — initialize, list_tools with
  generated JSON Schemas, typed tool calls, structured content, and
  schema-validation rejection — which the v1 core dependency cannot
  demonstrate.
- **The adapter is version-gated.** Because `mcp` is importable from
  the core install, presence alone proves nothing; availability
  requires the pinned 2.3.0 (isolated venv, or a developer interpreter
  that genuinely has 2.3.0). With only the core 1.27.2 present the
  adapter reports `SKIPPED_SOLVER_ABSENT`, never a v1 run dressed as
  v2 evidence. An explicitly named but absent install never falls
  back to another interpreter.
- Migrating the legacy server or the core dependency to v2 is
  remaining scope, not claimed here.

## Adapter

`src/textlayout/solvers/mcp_python_sdk_adapter.py`
(`McpPythonSdkAdapter`, satisfying
`textlayout.solvers.base.SolverAdapter`; shared evidence contract via
`QuantityEvidence`):

- `prepare` writes the typed input record, the client driver
  (`run_mcp_probe.py`), and the server script (`mcp_rc_server.py`)
  into a fresh output directory. No call is run.
- `execute` runs the driver under the isolated venv python. The
  driver spawns the server as a stdio subprocess, initializes a real
  `ClientSession`, records the negotiated protocol version and server
  identity, lists tools, and calls `rc_lowpass` at f = fc and
  f = 10·fc, writing `mcp_run.json`. A typed (pydantic) tool return
  is required for structured content: a plain `dict` return yields
  only a text block and no `output_schema` (verified experimentally
  before the probe was written).
- `assess_mcp_run` recomputes fc = 1/(2πRC), |H(f)|, and phase(f)
  from first principles and gates: SDK version, protocol version,
  server name, exactly one tool with the exact input/output schema
  fields and types, call arguments, `is_error` false, structured
  values within 1e-12 (relative fc, absolute magnitude/phase), and
  text content JSON identical to structured content. Record flags
  are never trusted; tampered truth, values, schemas, or text fail.
- Control: `assess_mcp_control_run` requires the
  `r_ohm="not-a-number"` call to be rejected (`is_error` true, error
  text naming `r_ohm`), proving the typed boundary is enforced over
  the wire.
- `verify` recomputes the fc/magnitude/phase gates from the extracted
  quantities and requires retained outputs before minting
  `PHYSICS_VERIFIED`; a gate-failed run withholds the result-level
  target comparison so it cannot report `physics_verified`.
- Doctor probe: `modules=("mcp",)`,
  `executables=("mcp-python-sdk-smoke",)`,
  `env_var="TEXTLAYOUT_MCP_PYTHON_SDK"` in
  `src/textlayout/integrations/inventory.py`. The launcher prints the
  isolated version; it is never a solver run.

Observed probe numbers (Linux, Ubuntu 24.04.5 LTS, Python 3.12.3):
protocol `2025-11-25`, server `textlayout-rc-probe` (empty version
string), fc = 15915.494309189537 Hz (rel error 0.0),
|H(fc)| = 0.7071067811865475 (error 0.0 vs the 1/√2 float;
`sqrt(0.5)` spells 1 ulp higher), phase(fc) = −0.7853981633974483 rad
(error 0.0 vs −π/4); at 10·fc, |H| = 0.09950371902099892 and
phase = −1.4711276743037347 rad (errors 0.0). Repeat execution
reproduced `mcp_run.json` byte-for-byte except
`results.runtime_seconds`. The same RC case anchors ngspice (#051)
and SKiDL (#045); their text fc 15915.494309189533 Hz (C spelled
`10e-9`) is 1 ulp below this probe's 15915.494309189537 Hz
(C spelled `1e-8`).

## Evidence

`docs/progress/evidence/2026-12-12-032804/`:

- `mcp_run.json` (2,757 bytes, sha256
  `9e6ddb69fc8b0cb85a0ff3b9981f1c5f9b549af68102bd8bdeb600376f1fc819`)
  — the recorded initialize/list/call round trip.
- `mcp_control_run.json` — invalid-argument control, rejected.
- `mcp_smoke_input.json`, `run_mcp_probe.py`, `mcp_rc_server.py`,
  `mcp.stdout.txt`, `mcp.stderr.txt` — prepared inputs and retained
  process logs.
- `mcp-install.json` — pinned artifact, hash, resolved packages,
  launcher output.
- `mcp-platform-run.json` — platform, runtime, repeat-run and
  control notes; macOS/Windows explicitly not run.
- `mcp-reference-comparison.json` + `mcp-verify.py` — independent
  stdlib-only re-read (no adapter import): 13/13 checks pass, all
  errors 0.0.

Tests: `tests/textlayout_suite/test_mcp_python_sdk_adapter.py`
(hermetic stub-install path, assessment tamper cases, verify
honesty, retained-evidence checks; live probe gated on
`TEXTLAYOUT_MCP_PYTHON_SDK_LIVE=1`).

## Remaining scope

- Streamable HTTP and SSE transports (client and server).
- Resources, prompts, sampling, elicitation, and roots surfaces.
- Wrapping the repository layout tools as MCP tools on the v2 API
  (the legacy server still targets v1 FastMCP; core dependency
  remains mcp 1.27.2).
- OAuth/auth flows and the `mcp[cli]` console script.
- macOS and Windows adapter execution.
