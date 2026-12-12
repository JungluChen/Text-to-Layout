# qcodes acceptance work — checklist entry 023

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the QCoDeS dataset / Measurement loop
only.** The supported operation is the framework surface that can be
exercised without hardware: an ``Instrument`` with typed parameters,
a ``Measurement`` registering setpoints and measured parameters, a
datasaver run into a SQLite dataset database, and two independent
re-reads of the recorded sweep. No GUI, live plot, ``dond`` sweep
execution, physical instrument, or full-toolkit claim is covered.

## Pinned source and scope

Upstream is `microsoft/Qcodes` on GitHub. QCoDeS is the measurement
framework for quantum-device experiments: instrument control,
parameter bookkeeping, dataset storage and retrieval. It is a
measurement framework, not an instrument driver; the adapter scope
below is the one hardware-free numeric surface it exposes that can be
executed and checked against a source-anchored reference.

- Canonical upstream: `https://github.com/microsoft/Qcodes`
- Pinned version: `0.63.0` (PyPI, 2026-12-07; verified via PyPI JSON API
  and `pip install`); requires Python >= 3.12, so the live test skips
  on the repo's Python 3.11 CI runners and runs on the 3.12 runners.
- License: MIT. MIT is compatible.
- Discovery: `TEXTLAYOUT_QCODES` environment variable or the
  importable `qcodes` module; `textlayout doctor` reports `MISSING`
  before install, `FOUND` after (verified by the equivalent
  `importlib.util.find_spec` check and by CI tests).

## Adapter

`src/textlayout/solvers/qcodes_adapter.py::QcodesAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy import; missing
package returns `SKIPPED_SOLVER_ABSENT`, never a pass). Probe:
`src/textlayout/integrations/inventory.py` id 23,
`modules=("qcodes",)`, `env_var="TEXTLAYOUT_QCODES"`, kind
`python` (already registered with the env var by PR #97; no inventory
change was needed for this item).

Fixed smoke case (predeclared): a simulated resonator with f0 =
6.0 GHz and Q = 10000. Its |S21| is the exact Lorentzian
`1 / (1 + x**2)` with `x = (f - f0) / (f0 / 2Q)`. The adapter sweeps
five frequencies — 6.0 GHz +/- 600/300/0 kHz — through a
``Measurement`` and datasaver, then checks ten gates: (1) the N-d
sweep entry point `dond` is importable and callable; (2) the run id
is 1 (fresh database); (3) the GUID is present; (4) the run is marked
completed in the database; (5) 5 rows were recorded; (6) the
frequencies are exactly the predeclared five; (7) the |S21| values are
exactly `[0.2, 0.5, 1.0, 0.5, 0.2]`; (8) the max relative error
against the analytic Lorentzian is ≤ 1e-9; (9) the direct `sqlite3`
re-read matches the QCoDeS API re-read exactly; (10) the experiment
name/sample re-read from the database are `probe-exp` / `sim-sample`.

Three upstream facts found while building the case, documented here
so the next reader does not re-discover them:

- `initialise_database(db_path=...)` alone does NOT route the dataset
  to that file: it only creates/initialises the file, while
  `Measurement` / the datasaver connect through the config location
  (`config["core"]["db_location"]`, default `~/experiments.db`). The
  adapter sets `config["core"]["db_location"]` to the run database
  first (and restores the previous value afterwards), then calls
  `initialise_database(db_path=...)`. An early probe script missed
  this and wrote its runs into `~/experiments.db` instead of its
  intended temporary database; the adapter does not repeat that.
- In 0.63 the N-d sweep entry point is the function `dond`,
  importable as `from qcodes.dataset import dond` and living in the
  `qcodes.dataset.dond.do_nd` submodule. `from qcodes.dataset.dond
  import do_nd` yields the submodule, not a callable — an early
  adapter version gated on `callable(do_nd)` and failed; the gate
  checks the callable `dond`.
- The dataset file schema (0.63, observed): `runs` carries `run_id`,
  `guid`, `result_table_name`, `is_completed`; each run gets a
  `results-<exp>-<run>` table with an `id` column plus one column per
  parameter full name (`sim_res_frequency`, `sim_res_s21_mag`);
  `layouts` records the parameter/label/unit rows; `experiments`
  records the experiment. The adapter's independent re-read uses only
  these tables through plain `sqlite3`.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-lab-measurement/venv`,
Python 3.12.3, Linux x86_64; full command list and freeze in
`docs/progress/evidence/2026-12-07-231228/qcodes-install.json`):

- `qcodes==0.63.0` (MIT). The same venv also holds the other
  lab-measurement-stack tools (`pyvisa==1.16.2`, `pyvisa-py==0.8.1`,
  `pymeasure==0.16.0`) and the repository editable as the test harness;
  the smoke run used that venv's Python with the repository on the path.

Smoke probe, 2026-12-07 23:12 CST (evidence in
`docs/progress/evidence/2026-12-07-231228/`):

- `qcodes_run.json`: `all_gates_pass: true`; run id 1; GUID present;
  completed; `dond` importable; frequencies
  `[5999400000.0, 5999700000.0, 6000000000.0, 6000300000.0, 6000600000.0]`;
  |S21| `[0.2, 0.5, 1.0, 0.5, 0.2]`; max rel error 0.0; 5 rows;
  `sqlite_matches_api: true`; `experiment_match: true`.
- `qcodes_run.db`: the dataset file itself, retained as evidence;
  its `results-1-1` rows re-read independently are the five
  predeclared pairs.
- A repeat run produced identical measured values (except the
  per-run GUID, which QCoDeS generates fresh each run), gate results
  and results-table rows (recorded in `qcodes-platform-run.json`).
- `qcodes-reference-comparison.json`: the run record re-parsed
  through the adapter's strict parser (gates recomputed from the
  recorded values, never trusted from the record's own flag or stored
  residuals); all gates pass; run-record SHA-256 matches the
  platform-run record.
- `qcodes-verify.py` re-verifies the retained record and exits 0.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review (MIT,
  0.63.0), typed adapter with lazy import and absent-tool honesty,
  isolated install reproduced from the manifest, real sweep execution
  with all gates passing, strict re-parse of the retained record,
  Linux platform run with an identical repeat. Source/license,
  execution, reference and platform records are retained in
  completed.json. Entry 023 covers only the QCoDeS dataset /
  Measurement sweep probe.
- Remaining scope: the N-d sweep entry point `dond` executed as a
  sweep (only checked importable; the probe drives
  Measurement/datasaver directly); the GUI and live plotting
  (qcodes.plots, Jupyter widgets); real hardware instruments (need
  drivers and physical equipment); other dataset shapes
  (multi-dimensional sweeps, other parameter types, in-memory
  datasets); macOS and Windows platform runs (the live test skips on
  Python < 3.12, so the CI 3.11 runners never run it).
