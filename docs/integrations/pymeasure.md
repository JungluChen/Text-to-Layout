# pymeasure acceptance work — checklist entry 027

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the PyMeasure experiment framework
only.** The supported operation is the framework surface that can be
exercised without hardware: an ``Instrument`` with ``control`` /
``measurement`` properties, a ``FloatParameter`` sweep ``Procedure``,
``Results`` CSV recording, and a ``Worker`` run to completion, against
a deterministic simulated instrument whose ``MEAS:VOLT?`` reply is
exactly twice the set voltage. No GUI, live plot, physical instrument,
or full-toolkit claim is covered.

## Pinned source and scope

Upstream is `pymeasure/pymeasure` on GitHub. PyMeasure is the
experiment-automation framework for instrument measurement: sweep
procedures, typed parameters, result recording and worker execution.
It is a measurement framework, not an instrument driver; the adapter
scope below is the one hardware-free numeric surface it exposes that
can be executed and checked against a source-anchored reference.

- Canonical upstream: `https://github.com/pymeasure/pymeasure`
- Pinned version: `0.16.0` (PyPI, 2026-12-07; verified via PyPI JSON API
  and `pip install`); requires Python >= 3.10, so it runs on the
  repo's Python 3.11+ CI runners.
- License: MIT. MIT is compatible.
- Discovery: `TEXTLAYOUT_PYMEASURE` environment variable or the
  importable `pymeasure` module; `textlayout doctor` reports `MISSING`
  before install, `FOUND` after (verified by the equivalent
  `importlib.util.find_spec` check and by CI tests).

## Adapter

`src/textlayout/solvers/pymeasure_adapter.py::PymeasureAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy import; missing
package returns `SKIPPED_SOLVER_ABSENT`, never a pass). Probe:
`src/textlayout/integrations/inventory.py` id 27,
`modules=("pymeasure",)`, `env_var="TEXTLAYOUT_PYMEASURE"`, kind
`python`.

Fixed smoke case (predeclared): a simulated meter behind a
state-machine SCPI adapter. `VOLT <v>` stores the set voltage;
`VOLT?` returns it; `MEAS:VOLT?` returns exactly twice it;
`*IDN?` returns `ACME,SIM-METER,SN002,1.0`; anything else returns
`0`. The adapter checks nine gates: (1) the `idn` measurement
property returns the predeclared string exactly; (2) setting
`voltage_set = 1.5` reads back 1.5 V (abs err ≤ 1e-12); (3) the
measurement at that set point is 3.0 V (abs err ≤ 1e-9); (4) the
`Worker` finishes (not alive after `join(timeout=60)`); (5) the
sweep CSV has 5 rows; (6) the set voltages are
`[0.0, 0.5, 1.0, 1.5, 2.0]`; (7) the measured values are
`[0.0, 1.0, 2.0, 3.0, 4.0]`; (8) the max absolute error against the
gain-2 truth is ≤ 1e-9; (9) the procedure parameters re-read from the
CSV `#Parameters:` block match start 0.0 / stop 2.0 / step 0.5.

Three upstream facts found while building the case, documented here
so the next reader does not re-discover them:

- `FakeAdapter` is an echo adapter (it returns the sent command), so
  it cannot express a gain model; the probe uses a custom
  state-machine adapter instead.
- `Instrument(includeSCPI=...)` left unset triggers a deprecation
  warning in 0.16.0; the adapter passes `includeSCPI=False`
  explicitly.
- A `measurement` reply containing commas is split on the default
  `separator=","` into a list (each part cast separately), so the IDN
  property uses `cast=str, separator=";"` to keep it one scalar
  string. The default `cast=float` would also fail on the IDN reply.
- The `Results` CSV starts with `#Procedure:` / `#Parameters:` /
  `#Data:` comment lines before the `DATA_COLUMNS` header; a plain
  `csv.DictReader` over the file misreads the first comment line as
  the header (an early probe script hit exactly this `KeyError`). The
  adapter's `read_sweep_csv` skips `#` lines before parsing.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-lab-measurement/venv`,
Python 3.12.3, Linux x86_64; full command list and freeze in
`docs/progress/evidence/2026-12-07-224539/pymeasure-install.json`):

- `pymeasure==0.16.0` (MIT). The same venv also holds the other
  lab-measurement-stack tools (`qcodes==0.63.0`, `pyvisa==1.16.2`,
  `pyvisa-py==0.8.1`) and the repository editable as the test harness;
  the smoke run used that venv's Python with the repository on the path.

Smoke probe, 2026-12-07 22:45 CST (evidence in
`docs/progress/evidence/2026-12-07-224539/`):

- `pymeasure_run.json`: `all_gates_pass: true`; IDN
  `ACME,SIM-METER,SN002,1.0`; set readback 1.5 V (abs err 0.0);
  set-point measurement 3.0 V; worker finished; 5 rows;
  voltages `[0.0, 0.5, 1.0, 1.5, 2.0]`; measured
  `[0.0, 1.0, 2.0, 3.0, 4.0]`; max abs error 0.0; parameters match.
- `pymeasure_sweep.csv`: the `Results` file itself, independently
  re-read by the adapter (header comments, parameters block, data
  rows all as predeclared).
- A repeat run produced identical measured values, gate results and
  sweep-CSV bytes (recorded in `pymeasure-platform-run.json`).
- `pymeasure-reference-comparison.json`: the run record re-parsed
  through the adapter's strict parser (gates recomputed from the
  recorded values, never trusted from the record's own flag or stored
  residuals); all gates pass; run-record SHA-256 matches the
  platform-run record.
- `pymeasure-verify.py` re-verifies the retained record and exits 0.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review (MIT,
  0.16.0), typed adapter with lazy import and absent-tool honesty,
  isolated install reproduced from the manifest, real sweep execution
  with all gates passing, strict re-parse of the retained record,
  Linux platform run with an identical repeat. Source/license,
  execution, reference and platform records are retained in
  completed.json. Entry 027 covers only the PyMeasure experiment
  framework sweep probe.
- Remaining scope: the GUI and live plotting (pymeasure.display, Qt
  widgets); real hardware instruments (need a VISA / serial / TCP
  adapter to physical equipment); the `FakeAdapter` echo adapter as
  a test double (cannot express a gain model); other experiment types
  (other `Procedure` shapes, parameter types beyond `FloatParameter`,
  other `Results` formats); macOS and Windows platform runs.
