# pyvisa acceptance work — checklist entry 024

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the PyVISA frontend API only.** The
supported operation is the frontend surface that can be exercised
without hardware and without network discovery: the default
`ResourceManager()` backend selection, `resource_info()` parsing and
canonicalisation, and a SOCKET session to a deterministic local SCPI
server through `query()`, `query_ascii_values()`, `write()` + `read()`
and the `timeout` attribute, plus the invalid-name error taxonomy
(`VisaIOError` with `VI_ERROR_INV_RSRC_NAME`). No resource discovery,
physical instrument, NI-VISA backend, GPIB, USB, or full-toolkit claim
is covered.

## Pinned source and scope

Upstream is `pyvisa/pyvisa` on GitHub. PyVISA is the Python frontend
for VISA instrument control: it owns resource-name parsing, session
management and the query/write/read API, while a backend (here
PyVISA-py, #025) owns the transport. It is a control frontend, not a
measurement framework; the adapter scope below is the one hardware-free
numeric surface it exposes that can be executed and checked against a
source-anchored reference.

- Canonical upstream: `https://github.com/pyvisa/pyvisa`
- Pinned version: `1.16.2` (PyPI, 2026-12-07; verified via PyPI JSON API
  and `pip install`); requires Python >= 3.10, so it runs on the
  repo's Python 3.11+ CI runners.
- License: MIT. MIT is compatible.
- Backend used to reach a session: PyVISA-py `0.8.1` (MIT,
  `pyvisa/pyvisa-py`). The backend itself is covered by #025 PyVISA-py;
  this item covers the frontend only.
- Discovery: `TEXTLAYOUT_PYVISA` environment variable or the
  importable `pyvisa` module; `textlayout doctor` reports `MISSING`
  before install, `FOUND` after (verified by the equivalent
  `importlib.util.find_spec` check and by CI tests).

## Adapter

`src/textlayout/solvers/pyvisa_adapter.py::PyvisaAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy import; missing
package returns `SKIPPED_SOLVER_ABSENT`, never a pass). Probe:
`src/textlayout/integrations/inventory.py` id 24,
`modules=("pyvisa",)`, `env_var="TEXTLAYOUT_PYVISA"`, kind
`python`.

Fixed smoke case (predeclared): a local SCPI server on an ephemeral
port answers `*IDN?` with `ACME,MODEL123,SN001,1.0`, `MEAS:VOLT?`
with `1.234000`, and `MEAS:VOLT:DC?` with `1.0,2.0,3.0`; anything else
returns `0`. The adapter checks eight gates: the default
`ResourceManager()` (no arguments, no NI-VISA installed) must report
visalib `pyvisa_py.highlevel.PyVisaLibrary`; `resource_info()` must
parse and canonicalise four names (`TCPIP::127.0.0.1::5000::SOCKET` →
interface type 6, class `SOCKET`, canonical
`TCPIP0::127.0.0.1::5000::SOCKET`; `GPIB::1::INSTR` → type 1,
`GPIB0::1::INSTR`; `USB::0x1234::0x5678::SN1::INSTR` → type 7,
`USB0::0x1234::0x5678::SN1::0::INSTR`; `NOT_A_RESOURCE` → type −1,
class and name `None`, never raising); `query(*IDN?)` must match
exactly; `query_ascii_values(MEAS:VOLT:DC?)` must equal
`[1.0, 2.0, 3.0]`; `query_ascii_values(MEAS:VOLT?)` must equal
`[1.234]` (relative error ≤ 1e-9); `write(MEAS:VOLT?)` + `read()` must
equal `query(MEAS:VOLT?)`; the `timeout` attribute must round-trip
5000 ms; opening `FOO::bar::INSTR` must raise `VisaIOError` with
error code −1073807342 (`VI_ERROR_INV_RSRC_NAME`).

Two upstream facts found while building the case, documented here so
the next reader does not re-discover them:

- With no NI-VISA installed, the default `ResourceManager()` does not
  fail: PyVISA 1.16 falls back to the pure-Python backend, so the
  default backend identity is `pyvisa_py.highlevel.PyVisaLibrary`
  on this machine. There is no `InvalidResourceName` class in
  `pyvisa.errors` 1.16.2; the invalid-name error is a `VisaIOError`
  carrying the status code.
- `resource_info()` never raises for a malformed name: it returns
  `InterfaceType.unknown` (−1) with `None` class and name. The
  malformed-name gate is therefore the returned sentinel, not an
  exception.
- No resource discovery is performed in this probe:
  `list_resources()` / `list_resources_info()` send VXI-11 UDP
  discovery broadcasts to LAN broadcast addresses, which is network
  traffic outside this probe's local-only scope (repo `AGENTS.md`
  local-first rule). Discovery semantics are remaining scope.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-lab-measurement/venv`,
Python 3.12.3, Linux x86_64; full command list and freeze in
`docs/progress/evidence/2026-12-07-223652/pyvisa-install.json`):

- `pyvisa==1.16.2`, `pyvisa-py==0.8.1` (both MIT). The same venv also
  holds the other lab-measurement-stack tools (`qcodes==0.63.0`,
  `PyMeasure==0.16.0`) and the repository editable as the test harness;
  the smoke run used that venv's Python with the repository on the path.

Smoke probe, 2026-12-07 22:36 CST (evidence in
`docs/progress/evidence/2026-12-07-223652/`):

- `pyvisa_run.json`: `all_gates_pass: true`; default backend
  `pyvisa_py.highlevel.PyVisaLibrary`; all four `resource_info`
  rows as predeclared; IDN `ACME,MODEL123,SN001,1.0`; voltage
  1.234 V (rel err 0.0); DC list `[1.0, 2.0, 3.0]`;
  write+read equals query; timeout 5000 ms; error code
  −1073807342 (`VisaIOError`).
- A repeat run produced identical measured values, resource_info
  rows and gate results; only `resource_name` differs because the
  SCPI server binds an ephemeral port per run (recorded in
  `pyvisa-platform-run.json`).
- `pyvisa-reference-comparison.json`: the run record re-parsed
  through the adapter's strict parser (gates recomputed from the
  recorded values, never trusted from the record's own flag or stored
  residuals); all gates pass; run-record SHA-256 matches the
  platform-run record.
- `pyvisa-verify.py` re-verifies the retained record and exits 0.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review (MIT,
  1.16.2), typed adapter with lazy import and absent-tool honesty,
  isolated install reproduced from the manifest, real frontend-probe
  execution with all gates passing, strict re-parse of the retained
  record, Linux platform run with identical repeat. Source/license,
  execution, reference and platform records are retained in
  completed.json. Entry 024 covers only the PyVISA frontend API probe.
- Remaining scope: resource discovery (`list_resources()` /
  `list_resources_info()`, VXI-11 broadcasts); physical instruments
  (need hardware on GPIB/USB/TCPIP); the NI-VISA backend (needs the
  NI-VISA binary driver); the PyVISA-py backend itself (covered by
  #025 PyVISA-py); macOS and Windows platform runs.
