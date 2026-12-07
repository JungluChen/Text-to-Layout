# pyvisa-py acceptance work — checklist entry 025

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the PyVISA-py pure-Python VISA backend
only.** The supported operation is opening a
`TCPIP::127.0.0.1::<port>::SOCKET` session through
`pyvisa.ResourceManager("@py")` to a deterministic local SCPI server and
checking the replies against predeclared values, plus confirming the
backend identity (`pyvisa_py.highlevel.PyVisaLibrary`) and the rejection
of an unknown interface name. No physical instrument, NI-VISA backend,
GPIB, USB, or full-toolkit claim is covered.

## Pinned source and scope

Upstream is `pyvisa/pyvisa-py` on GitHub. PyVISA-py is the pure-Python
backend for PyVISA: it transports VISA sessions without the NI-VISA
binary driver. It is a transport backend, not a measurement framework;
the adapter scope below is the one hardware-free numeric surface it
exposes that can be executed and checked against a source-anchored
reference.

- Canonical upstream: `https://github.com/pyvisa/pyvisa-py`
- Pinned version: `0.8.1` (PyPI, 2026-12-07; verified via PyPI JSON API
  and `pip install`); requires Python >= 3.10, so it runs on the
  repo's Python 3.11+ CI runners, unlike QCoDeS 0.63 (Python >= 3.12).
- License: MIT. MIT is compatible.
- Frontend used to reach the backend: PyVISA `1.16.2` (MIT,
  `pyvisa/pyvisa`). The frontend API surface itself is covered by #024
  PyVISA; this item covers the backend only.
- Discovery: `TEXTLAYOUT_PYVISA_PY` environment variable or the
  importable `pyvisa_py` module; `textlayout doctor` reports `MISSING`
  before install, `FOUND` after (verified by the equivalent
  `importlib.util.find_spec` check and by CI tests).

## Adapter

`src/textlayout/solvers/pyvisa_py_adapter.py::PyvisaPyAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy import; missing
package returns `SKIPPED_SOLVER_ABSENT`, never a pass). Probe:
`src/textlayout/integrations/inventory.py` id 25,
`modules=("pyvisa_py",)`, `env_var="TEXTLAYOUT_PYVISA_PY"`, kind
`python`.

Fixed smoke case (predeclared): a local SCPI server on an ephemeral
port answers `*IDN?` with `ACME,MODEL123,SN001,1.0`, `MEAS:CURR?`
with `0.002500`, and `SYST:ERR?` with `0,"No error"`; anything else
returns `0`. The adapter opens the SOCKET session through the
`@py` backend, queries all three, and gates: backend identity must be
`pyvisa_py.highlevel.PyVisaLibrary`, IDN must match exactly, current
relative error <= 1e-9, error queue must match exactly, and opening
`FOO::bar::INSTR` must raise (negative control; the real backend
raises `VisaIOError: VI_ERROR_INV_RSRC_NAME`).

One upstream quirk found while building the case, documented here so
the next reader does not re-discover it: `ResourceManager("@py").list_resources()`
warns that `TCPIP::hislip` resource discovery requires the optional
`zeroconf` package when it is not installed. Discovery is not part of
this probe; the adapter suppresses the warning for the call and records
it in the run record. `list_resources()` returns `()` on this machine
(no physical instrument present); no gate is placed on its contents.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-lab-measurement/venv`,
Python 3.12.3, Linux x86_64; full command list and freeze in
`docs/progress/evidence/2026-12-07-200001/pyvisa-py-install.json`):

- `pyvisa==1.16.2`, `pyvisa-py==0.8.1` (both MIT). The same venv also
  holds the other lab-measurement-stack tools (`qcodes==0.63.0`,
  `PyMeasure==0.16.0`) and the repository editable as the test harness;
  the smoke run used that venv's Python with the repository on the path.
- The repo's own `ttl-venv` is Python 3.12 as well, but the adapter
  never touches it: the isolated venv keeps the tool's dependency
  closure (numpy 2.2.6, scipy 1.18.1, pandas 3.1.2, h5py 3.16.0,
  xarray) separate from the product install.

Smoke probe, 2026-12-07 20:01 CST (evidence in
`docs/progress/evidence/2026-12-07-200001/`):

- `pyvisa_py_run.json`: `all_gates_pass: true`; backend
  `pyvisa_py.highlevel.PyVisaLibrary`; IDN `ACME,MODEL123,SN001,1.0`;
  current 0.0025 A (rel err 0.0); error queue `0,"No error"`;
  negative control raised `VisaIOError: VI_ERROR_INV_RSRC_NAME
  (-1073807342)`.
- A repeat run produced identical measured values and gate results;
  only `resource_name` differs because the SCPI server binds an
  ephemeral port per run (recorded in
  `pyvisa-py-platform-run.json`).
- `pyvisa-py-reference-comparison.json`: the run record re-parsed
  through the adapter's strict parser (gates recomputed from the
  recorded values, never trusted from the record's own flag); all
  gates pass; run-record SHA-256 matches the platform-run record.
- `pyvisa-py-verify.py` re-verifies the retained record and exits 0.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review (MIT,
  0.8.1), typed adapter with lazy import and absent-tool honesty,
  isolated install reproduced from the manifest, real backend-probe
  execution with all gates passing, strict re-parse of the retained
  record, Linux platform run with identical repeat. Source/license,
  execution, reference and platform records are retained in
  completed.json. Entry 025 covers only the PyVISA-py backend probe.
- Remaining scope: physical instruments (need hardware on GPIB/USB/
  TCPIP); the NI-VISA backend (needs the NI-VISA binary driver);
  `TCPIP::hislip` discovery (needs the optional `zeroconf` package);
  the PyVISA frontend API surface (covered by #024 PyVISA); macOS and
  Windows platform runs.
