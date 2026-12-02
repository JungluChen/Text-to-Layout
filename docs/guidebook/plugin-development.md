# Plugin development guide

**Document class: MANUAL_DOCUMENTATION.**

**Status:** worked example verified end-to-end on Linux (Ubuntu 24.04,
Python 3.12) 2026-12-02; macOS and Windows are untested for the sample and
recorded in the sample manifest's `remaining_scope`. This guide is part of
the software paper's evidence base (Quantum journal track of the two-paper
strategy: PRL for the physics result, Quantum for the software). The PRL
track needs a stronger bar than this guide alone — an independent comparison
source and, where claimed, measurement anchors — see §9.

**Audience:** a quantum lab (or an AI agent working for one — "aiagen") that
wants to add its own tool to Text-to-Layout as an on-demand plugin. Every
step below is written so an agent can follow it without guessing: explicit
commands, the output to expect, and the gate that must pass before moving
on. If a step's output does not match, stop — do not work around it by
weakening a gate.

**What this is not.** This is the *solver-integration* plugin: an external
tool wrapped as a typed adapter and installed only when needed. It is not
the GPT Action / ChatGPT plugin (local OpenAPI manifest), which is
`docs/plugin_design.md` and `docs/plugin_manifest.example.json`. It is also
not a checklist completion: the worked example in §3 is deliberately not one
of the 100 checklist items, has no `docs/integrations/completed.json`
entry, and changes nothing in `docs/integrations/checklist.md`.

## 0. Why plugins, and which pain points this answers

The first-principles research report
(`~/workspace/research_notes/text-to-layout-papers-first-principles-20261202-0826/report.md`,
2026-12-02) found two lab pain points this guide is built to solve:

1. **No open end-to-end flow.** The standard design loop (Levenson-Falk &
   Shanto 2025, P1 in the report) runs layout → EM → Hamiltonian extraction
   → fabrication → measurement → iterate, but in practice it is manual,
   takes days to weeks, and stitches together tools that do not share a
   typed contract (Qiskit Metal has no full automation; mqt-scpd automates
   placement/routing but not the whole loop). A lab's own tool can only join
   such a flow if the join is mechanical: typed inputs in, typed evidence
   out, no silent promotion of an estimate into a result.
2. **Poor reproducibility.** The report could not verify the project's
   0.698 pF IDC claim because the finger width, gap, and finger-count
   definition were never written down (44 fingers → ~0.62 pF at η = 0.5,
   ~0.70 pF at η = 0.6). A plugin whose install cannot be reproduced from
   its manifest, whose tolerance is unstated, or whose comparison numbers
   cannot be found in its evidence files repeats exactly that failure.
   Every plugin therefore pins its source, writes its tolerance down, and
   keeps its numbers in files an independent reader can re-open.

The contract that enforces both is the on-demand plugin contract
(`~/workspace/text-to-layout-staging/integration-queue/PLUGIN_CONTRACT.md`,
v1, 2026-12-02) and the per-item worker brief
(`.../integration-queue/WORKER_BRIEF.md`, steps (a)–(f)). This guide
documents that contract against real code. Read those two files first;
this guide does not replace them.

## 1. The contract in one page

| Rule | What it means in practice |
| --- | --- |
| **C1 Core independence** | `import textlayout` and the core CLI work with the plugin absent. The adapter lazy-imports the tool inside `execute()`; the module top level never imports it. Absent → `SKIPPED_SOLVER_ABSENT`, never a claim. |
| **C2 Probe** | Register a `ToolProbeSpec` (`modules` / `executables` / `env_var`) so `textlayout doctor` reports `MISSING` before install and `FOUND` (with path and version) after. Probing never installs, downloads, or runs a workload. |
| **C3 Isolated on-demand install** | The manifest states the install command and version pins. Python packages go through an extra or a pinned pip install; compiled/foreign executables go under `.tools/` or `$HOME/.cache/textlayout-*`. Never system paths, never a global install, never a change to the base install. Include an integrity hash where one exists. The install must be reproducible from the manifest alone. |
| **C4 Smoke execution** | After install, run a defined smoke case through the typed adapter and pass it. The output must be independently re-readable (geometry / S-parameters / waveform — whatever the tool produces). |
| **C5 Sourced comparison** | Compare numbers or geometry against a stated source (upstream docs, committed evidence, a first-principles hand calculation) with a written tolerance. Every compared number must be findable in the evidence files. Nothing is invented. |
| **C6 Evidence and ticking** | Source/licence doc (`docs/integrations/<slug>.md`), evidence pack (`docs/progress/evidence/<timestamp>/…`), a `docs/integrations/completed.json` entry (schema `textlayout.integration-completion.v1`, `implementation_commit` a full 40-char SHA, four evidence fields pointing at files that exist), and a regenerated `docs/integrations/checklist.md` (`scripts/generate_integration_checklist.py`, CI `--check`). Small PR, green CI, then merge. |
| **C7 Manifest** | `docs/integrations/plugins/<nnn>-<slug>.json`, fields: `schema` (`textlayout.integration-plugin.v1`), `id`, `name`, `install` (`kind`: `pip-extra` / `pip-pinned` / `external-binary` / `foreign-runtime`; `command`; `pins`; `integrity`), `probe`, `smoke`, `scope`, `remaining_scope`. |

The worker brief's six steps map onto the rules: (a) source/licence/version
review → C6 doc; (b) typed adapter → §6; (c) on-demand install verification
→ §5; (d) real execution + comparison → §7; (e) platform verification → §8;
(f) completion record + merge → §9. A step that cannot be done blocks the
item: do not tick, do not open a PR, do not merge — report it blocked with
the evidence found.

The adapter contract is `src/textlayout/solvers/base.SolverAdapter`
(`name`, `discover`, `available`, `prepare`, `execute`, `run`, `parse`,
`verify`, `to_evidence`). New adapters satisfy it or document a necessary
contract change; there is no second protocol. The evidence contract is
`src/textlayout/evidence/` — the strict vocabulary is `EvidenceStatus`
(`ANALYTICAL_ONLY`, `SIMULATION_INPUT_PREPARED`, `SIMULATION_EXECUTED`,
`PHYSICS_VERIFIED`, `REFERENCE_AGREED`, `MEASUREMENT_CORRELATED`,
`SKIPPED_SOLVER_ABSENT`, `SIMULATION_INVALID`, `CONVERGENCE_FAILED`,
`FAILED`, `NOT_FABRICATION_READY`). Three rules from that module decide
almost every argument about what a plugin may claim:

- `PHYSICS_VERIFIED` requires a named solver, a named parser, at least one
  solver-owned output file that exists and is non-empty, an extracted value,
  and an error within tolerance. An import, a version probe, or a process
  exit code 0 cannot promote a number.
- `ANALYTICAL_ONLY` must not name a solver or claim solver output files.
- `SKIPPED_SOLVER_ABSENT` and `SIMULATION_INPUT_PREPARED` must not carry
  an extracted value — no solver ran, so there is nothing to extract.

`SimulationResult` (`src/textlayout/simulation/models.py`) carries the same
honesty in its `evidence_stage` ladder (`solver_missing` → `input_prepared`
→ `executed` → `parsed` → `compared` → `failed_gracefully`), derived from
the result's status and artifacts so it can never disagree with the files
on disk.

## 2. Prerequisites

Run from the repository root. Python 3.11 or 3.12; the project
recommendation is 3.12.

```sh
uv sync --frozen --python 3.12
uv run textlayout --help
uv run textlayout doctor --json
```

Expected: `--help` lists the CLI; `doctor --json` reports the environment,
`external_solvers`, and `integration_targets` (the 100 catalog items, each
with `probe_status`, `probe_scope`, `source_verified`,
`license_verified`, `execution_verified`). `NOT_PROBED` means no detector
exists yet; `FOUND` on an import or version probe is not a simulation, not
a convergence claim, and not a licence. A missing optional solver is never
a core failure.

Model to study before writing code: **#012 openEMS**
(`docs/integrations/openems.md`,
`src/textlayout/simulation/open_source.py`, the committed 02 result in
`examples/showcase/02_cpw_50ohm/openems_result.json` — Z0
49.71253451171291 Ω vs 50 Ω, error −0.574931%, tolerance 5%) and **#009
pycqed** (`docs/integrations/pycqed.md`,
`src/textlayout/solvers/pycqed_adapter.py`,
`docs/integrations/plugins/009-pycqed.json`,
`tests/textlayout_suite/test_pycqed_adapter.py`). The pycqed adapter is
the closest template: fixed smoke case, lazy import, `SKIPPED_SOLVER_ABSENT`
when absent, gates recomputed in `parse()` rather than trusted from the
record, and a test file that covers the absent path, the strict parser on
retained output, and the live path behind a stub. The sample in §3 follows
the pycqed adapter's shape step for step.

## 3. Worked example: `sample-lc`

The sample is a tiny dependency-free "solver" — a series-LC resonator
calculator — wrapped as a full plugin. It is **not one of the 100 checklist
items** (it is not scikit-rf, ngspice, or any listed tool) and it claims no
real-tool integration. Its only job is to let a reader run every contract
step and watch the gates move.

| File | Role |
| --- | --- |
| `docs/guidebook/examples/sample-lc/sample_lc.py` | The "tool": stdlib-only script. Finds the series-LC resonance by golden-section minimisation of `\|Z(f)\|` and writes `sample_lc_result.json` + `sample_lc_sweep.csv`. |
| `docs/guidebook/examples/sample-lc/sample-lc-plugin.json` | The manifest (C7), with the script's sha256 and the exact expected results. |
| `src/textlayout/solvers/sample_lc_adapter.py` | `SampleLcAdapter`, satisfying `SolverAdapter`. |
| `tests/textlayout_suite/test_sample_lc_plugin.py` | The executable gate: probe, install, execute, compare, evidence. |

Why these locations: the guide lives in `docs/guidebook/` because that is
where agent-followable how-tos live (linked from `docs/guidebook/README.md`
under *Integration acceptance*), and the sample sits next to it so example
and documentation cannot drift apart; the adapter lives with the other
adapters in `src/textlayout/solvers/` because it must satisfy
`SolverAdapter` and be importable by the test suite; the test lives in
`tests/textlayout_suite/` with the other adapter tests. The sample's
manifest is deliberately **not** in `docs/integrations/plugins/` — that
directory holds manifests for checklist items only, and the sample has no
checklist number (its manifest `id` is the slug `"sample-lc"`).

The smoke case is fixed: L = 2.0 nH, C = 0.352 pF, closed-form
f0 = 1 / (2π√(LC)) = 5998377610.979351 Hz (~5.998 GHz, the project's 6 GHz
resonator theme). Gate: relative error between the numerically minimised
resonance and the closed form ≤ 0.001 (0.1%).

## 4. Step 1 — Probe: MISSING before install (C2)

The sample tool is an executable, so its probe is an executable probe:
`executables=("sample-lc",)`, `env_var="TEXTLAYOUT_SAMPLE_LC"`, no modules.
Before installing anything, confirm absence:

```sh
uv run python -c "
from textlayout.solvers.sample_lc_adapter import discover_sample_lc, sample_lc_available
print('discover:', discover_sample_lc())
print('available:', sample_lc_available())
"
```

Expected output:

```text
discover: None
available: False
```

The same check through the real probe machinery (this is what
`textlayout doctor` does for catalog items — see the note at the end of
this section):

```sh
uv run python -c "
from textlayout.integrations.catalog import IntegrationTarget
from textlayout.integrations.inventory import ToolProbeSpec, probe_target
target = IntegrationTarget(id=0, pillar=1, name='sample-lc', source_hint=None)
spec = ToolProbeSpec(target_id=0, executables=('sample-lc',), env_var='TEXTLAYOUT_SAMPLE_LC')
print(probe_target(target, spec).to_dict())
"
```

Expected: `status: MISSING`, `detail` containing `not located on PATH,
.tools, or $HOME/.cache/textlayout-*`.

Discovery order (implemented in `discover_sample_lc`, mirroring
`textlayout.integrations.inventory._locate_executable`): explicit path →
`TEXTLAYOUT_SAMPLE_LC` (a file path, or a command name resolved with
`shutil.which`) → `sample-lc` on `PATH` → `.tools/` and every
`$HOME/.cache/textlayout-*` directory (`*/sample-lc`, `*/bin/sample-lc`,
`*/*/sample-lc`). Discovery never installs, downloads, or executes a
workload — not even `--version`. The version check lives in
`sample_lc_available()`, which runs `sample-lc --version` and requires the
exact output `sample-lc 0.1.0`; that is a version probe, not a workload,
and it is the only execution discovery-adjacent code performs.

> **Known boundary (found while writing this guide).** `textlayout doctor`
> reports probes only for the 100 catalog ids: `load_probe_specs()`
> validates its specs against the catalog exactly, so a non-checklist tool
> has no doctor slot. The sample therefore demonstrates its probe with the
> snippets above and in its test file, not via `doctor`. A real plugin
> registers its `ToolProbeSpec` in `src/textlayout/integrations/inventory.py`
> under its checklist id, and then `textlayout doctor --json` shows it in
> `integration_targets` with `MISSING` before install and `FOUND` after.

## 5. Step 2 — Manifest and isolated install (C3, C7)

The manifest is
`docs/guidebook/examples/sample-lc/sample-lc-plugin.json`. Read it: `kind`
is `external-binary` (the other kinds are `pip-extra`, `pip-pinned`,
`foreign-runtime`); `install.command` is a POSIX `sh` recipe that copies
the bundled script to `$HOME/.cache/textlayout-sample-lc/bin/sample-lc`
and runs `--version`; `pins` is empty (the script has no dependencies);
`integrity.script_sha256` is the sha256 of the bundled script; `smoke`
states the case, the expected results, and the gates; `scope` says what
the sample proves and `remaining_scope` lists everything a real plugin
still needs. Verify the hash before installing:

```sh
sha256sum docs/guidebook/examples/sample-lc/sample_lc.py
```

Expected: `fd88874be145df5760a06f107d2c18debc818d3f6cf65f6185dd3fc6608a8ea8`
— the value in the manifest. If it differs, stop: the manifest no longer
describes the script.

Install from the repository root (this is the manifest's command, verbatim):

```sh
set -eu
SRC="$(pwd)/docs/guidebook/examples/sample-lc/sample_lc.py"
DEST="$HOME/.cache/textlayout-sample-lc/bin/sample-lc"
mkdir -p "$(dirname "$DEST")"
cp "$SRC" "$DEST"
chmod +x "$DEST"
"$DEST" --version
```

Expected output: `sample-lc 0.1.0`. Nothing was written to a system path
and nothing was installed globally; the base install is unchanged. On
Windows the same steps in PowerShell are:

```powershell
$src = "$PWD\docs\guidebook\examples\sample-lc\sample_lc.py"
$dest = "$HOME\.cache\textlayout-sample-lc\bin\sample-lc"
New-Item -ItemType Directory -Force -Path (Split-Path $dest) | Out-Null
Copy-Item $src $dest
python $dest --version
```

(The `python` prefix is needed on Windows because an extensionless script
has no shebang support there; the adapter handles this itself — see §6.)

Now re-run the probe from §4. Expected:

```text
discover: /home/<you>/.cache/textlayout-sample-lc/bin/sample-lc
available: True
```

`MISSING` → `FOUND` is the C2 gate. For a real plugin this is also the
moment `textlayout doctor --json` flips the catalog entry to `FOUND` with
the path (and, for a module probe, the version).

## 6. Step 3 — The adapter (b)

`src/textlayout/solvers/sample_lc_adapter.py` is the whole adapter. It
follows the pycqed adapter's shape; the points a reviewer checks are:

- **Top level imports nothing optional.** Only stdlib, `textlayout.models`,
  `textlayout.schemas.dsl`, `textlayout.simulation.models`,
  `textlayout.evidence.contract`, `textlayout.integrations.inventory`
  (for `tool_cache_roots`), and `textlayout.solvers.base`. The tool itself
  is never imported — it is an executable, found by `discover_sample_lc()`.
- **`prepare()` writes inputs, runs nothing.** It refuses an existing
  output directory (never reuse one), writes `sample_lc_input.json` (the
  typed `SampleLcInput`: L = 2.0 nH, C = 0.352 pF), and returns
  `status="prepared"`, `readiness_level=2`. The `LayoutSpec` / `Geometry` /
  `Technology` arguments are accepted for protocol conformance; the fixed
  smoke case does not use them — exactly as the pycqed adapter does.
- **`execute()` is the only place the tool runs.** If the tool is absent
  it returns `status="skipped"` with the reason naming
  `SKIPPED_SOLVER_ABSENT` and no extracted quantities. Otherwise it runs
  the executable through `run_subprocess()` (which retains
  `sample_lc.stdout.txt` / `sample_lc.stderr.txt` in the output directory),
  rejects a non-zero exit as `failed`, requires the output files to exist
  and be non-empty (`require_artifact`), parses them, and returns
  `status="executed"` with `readiness_level=4` when the gates pass (3 when
  they do not — executed but not compared), the extracted quantities, and
  a `target_comparison` built by the shared `target_comparison()` helper.
  A timeout surfaces as `failed`, never as a partial success.
- **Launching.** `_launch_command()` sniffs the discovered file's first
  line: a `#!` line naming python launches it as
  `[sys.executable, path]`; anything else launches as `[path]`. This is
  what makes the script tool runnable on Windows, where shebangs do not
  work. Real compiled binaries take the direct path.
- **`parse()` re-reads and recomputes.** `parse()` accepts a directory
  (→ `sample_lc_result.json` inside it) or the file itself, validates the
  JSON, and calls `assess_sample_lc()`, which recomputes the gate from the
  recorded numbers and the record's schema/version — it never trusts a
  pass flag in the record (the record carries none). A tampered record
  (frequency edited ×1.10) fails the gate; a truncated record raises
  `ValueError`. Both cases are covered by tests.
- **`verify()` is the gate, not the claim.** It returns true only for
  `solver == "sample-lc"`, `status == "executed"`, and
  `all_gates_pass is True`.
- **`to_evidence()` maps status, and caps the claim.** `skipped` →
  `SKIPPED_SOLVER_ABSENT`; `prepared` → `SIMULATION_INPUT_PREPARED`;
  `failed` → `FAILED`; executed + gates pass → `SIMULATION_EXECUTED`;
  executed + gates fail → `SIMULATION_INVALID`. The cap is deliberate —
  see §7.

## 7. Step 4 — Execute, compare, evidence (C4, C5)

Run the adapter end to end (from the repository root, with the tool
installed per §5):

```sh
uv run python -c "
from pathlib import Path
from textlayout.models import Geometry, Technology
from textlayout.schemas.dsl import LayoutSpec
from textlayout.solvers.sample_lc_adapter import SampleLcAdapter
adapter = SampleLcAdapter()
prepared = adapter.prepare(
    LayoutSpec(component='SampleLcProbe', parameters={}),
    Geometry(name='probe', polygons=()),
    Technology(name='generic_2metal', layers={}),
    Path('out/sample-lc-run'),
)
result = adapter.execute(prepared)
print(result.status, '| readiness', result.readiness_level, '| stage', result.evidence_stage)
print(result.extracted_quantities)
print(result.target_comparison)
print(adapter.to_evidence(result)['status'])
"
```

Expected (the `out/sample-lc-run` directory must not exist yet — `prepare`
refuses to reuse one; delete it before re-running):

```text
executed | readiness 4 | stage compared
{'extracted_f0_hz': 5998377610.979353, 'analytic_f0_hz': 5998377610.979351,
 'f0_rel_error': 3.1797741931440164e-16, 'impedance_min_ohm': 1.4210854715202004e-14,
 'n_evaluations': 201, 'all_gates_pass': True, 'inductance_nh': 2.0,
 'capacitance_pf': 0.352, 'sample_lc_version': '0.1.0'}
{'quantity': 'series-LC resonance f0', 'extracted': 5998377610.979353,
 'target': 5998377610.979351, 'error_pct': 0.0, 'tolerance_pct': 0.1,
 'within_tolerance': True}
SIMULATION_EXECUTED
```

(The `impedance_min_ohm` last digits are floating-point noise — ~1e-14 Ω
either way; the gate is on f0, not on it. `error_pct` prints as `0.0`
because `target_comparison()` rounds to 3 decimals; the unrounded relative
error is 3.18e-16.)

Independently re-read the outputs — the step C4 requires and the test
`test_parse_retained_sweep_is_independently_readable` performs: open
`out/sample-lc-run/sample_lc_sweep.csv` (201 rows, `f_hz,abs_z_ohm`) and
check the dip is present (minimum |Z| < 1 Ω) at the analytic f0 within
0.2%, and that `sample_lc_result.json`'s `frequency_hz` agrees with the
sweep's argmin within 0.2%. The evidence record is the adapter's
`to_evidence()` dict: schema
`textlayout.sample-lc-adapter-evidence.v1`, `worked_example: true`, the
gate, the parser path, and the full `result.to_dict()`.

**Why the cap is `SIMULATION_EXECUTED`, not `PHYSICS_VERIFIED`.** The
comparison source here is the closed-form lumped-resonator formula — the
same formula family the script uses to place its search bracket. The
passing gate therefore proves the *plumbing* (the tool ran, its output
was parsed, the numbers were compared) and the self-consistency of the
numeric minimiser. It proves nothing about a device. The adapter says so
in its `claim_ceiling` field, and the guide repeats it: **do not cite the
sample's evidence record as device evidence.** A real plugin earns
`PHYSICS_VERIFIED` only when its comparison source is independent of the
tool's own computation — upstream documentation values, a measured device,
or a different method — within a stated tolerance. The pycqed precedent
shows the shape: synthetic S21 generated at predeclared truth, fitted back
with the tool's own model, plus a first-principles dip-depth check, all
with gates written down; the openEMS precedent shows the other side, a
rerun whose five gates all failed and was recorded as `SIMULATION_INVALID`
rather than papered over.

## 8. Step 5 — Platform verification (e)

Record only platforms actually run. The sample was verified on Linux
(Ubuntu 24.04, Python 3.12). macOS and Windows are **not** claimed; they
are in the manifest's `remaining_scope`. A real plugin records the same
way: the platform it ran on, with its evidence file, goes in the
completion record; every platform not run goes in `remaining_scope`, never
in the claim. CI runs the suite on Ubuntu, Windows, and macOS, so a
plugin's tests must pass (or explicitly skip, with a reason) on all three
— the sample's tests are written to run on all three, with only the
manifest's literal `sh` command skipped on non-POSIX (its steps are
covered there by the Python install helper; see §10).

## 9. Step 6 — From sample to real plugin: record, checklist, PR (f)

The sample stops before this step on purpose. A real plugin finishes it:

1. **Source/licence/version review (a).** Write
   `docs/integrations/<slug>.md` (or extend it if it exists — never
   overwrite an existing review): upstream source, licence, pinned version
   (full commit SHA or registry integrity), scope, and remaining scope.
   The openEMS doc is the model, including its honest recording of the
   failed 05 resonator rerun.
2. **Adapter + probe + manifest (b, c).** As in §4–§6, with the probe
   registered in `PROBE_SPECS` under the checklist id and the manifest at
   `docs/integrations/plugins/<nnn>-<slug>.json`.
3. **Evidence pack (d, e).** Keep the solver-owned outputs, logs, and
   comparison under `docs/progress/evidence/<timestamp>/…`.
4. **Completion record (f).** Add the entry to
   `docs/integrations/completed.json` — copy an existing entry's field
   structure exactly. The fields are: `name`, `scope`,
   `implementation_commit` (full 40-char SHA of the merge commit),
   `source_license_evidence`, `solver_evidence`, `reference_evidence`,
   `platform_evidence` (all four pointing at files that exist),
   `acceptance`, `remaining_scope`. Example (entry 012, openEMS):
   `solver_evidence` is the committed result
   `examples/showcase/02_cpw_50ohm/openems_result.json`,
   `platform_evidence` is the local run record
   `docs/progress/evidence/2026-12-02-132700/openems-platform-run.json`.
5. **Regenerate the checklist.** `docs/integrations/checklist.md` is
   generated by `scripts/generate_integration_checklist.py`; verify with
   `python scripts/generate_integration_checklist.py --check` (CI runs
   this — the file must match the generator output exactly). Do not edit
   the checklist by hand beyond what the generator produces.
6. **One small PR per item.** Reference the checklist number, scope, and
   remaining scope in the PR body. Merge only on green CI; the only
   accepted exception is `klayout-signoff` (a known environment failure
   on every PR — record the exception in the PR body if it applies) and a
   proven flaky test (same SHA green on another run). If main moves
   before merging, update the branch and re-apply your
   `completed.json` / `checklist.md` entries on the new main without
   deleting anyone else's. After merging, verify the merge commit is the
   main tip via the GitHub API.
7. **Do not touch** `.github/workflows/` files, labels,
   `STATE.json` / `REPORT.md` (the pipeline coordinator owns those), or
   any other checklist item's files.

For the PRL track, step 4's `reference_evidence` carries extra weight:
the comparison must be against an independent source, and the tolerance
must be set at the scale the research report establishes (solver-vs-
measurement agreement is ~0.16–0.24% for a Palace Nb CPW vs measurement,
~6% RMSE for transmon frequency — not the 0.1% of an analytic formula).
Synthetic data stays labelled synthetic.

## 10. The executable gate: tests

The guide's steps are all executable as one command — if this passes, the
sample's contract holds; if it fails, the guide is wrong, not the reader:

```sh
uv run pytest tests/textlayout_suite/test_sample_lc_plugin.py -v
```

Expected: 17 passed (probe MISSING/FOUND via the real probe machinery
and via env var; adapter shape; absent → skipped with
`SKIPPED_SOLVER_ABSENT`; prepare refusing an existing directory; execute
without an output directory failing; execution with a relative output
directory; manifest shape and sha256; the manifest's literal install
command on POSIX; installed-tool execution with comparison inside the gate
and evidence capped at `SIMULATION_EXECUTED`; independent sweep re-read;
tampered record failing the gate; truncated output raising; version probe;
guide/sample consistency).

Then the repo gates, which must also pass before any PR:

```sh
uv run ruff check .
uv run mypy
uv run pytest tests/textlayout_suite/test_sample_lc_plugin.py -q
```

Notes for test authors: the tests are hermetic — they point
`TEXTLAYOUT_SAMPLE_LC`, `PATH`, `XDG_CACHE_HOME`, and `HOME` at
`tmp_path`, so an ambient `sample-lc` can neither rescue nor break them.
Redirect the cache with `XDG_CACHE_HOME`, not `HOME` alone: on Windows,
`Path.home()` ignores a redirected `HOME` (it reads `USERPROFILE`), which
is why the execute tests set both — with `HOME` only, discovery kept
looking at the real profile and the tests failed on Windows CI while
passing everywhere else. No test installs anything outside
`tmp_path`, and no test touches the network.

## 11. Common failures

| Symptom | Cause | Fix |
| --- | --- | --- |
| Core import fails when the tool is absent | Adapter imports the tool at module top level | Move the import (or the subprocess call) inside `execute()`; top level stays dependency-free (C1). |
| `doctor` shows `FOUND` but the adapter returns `skipped` | Probe found a module/executable, but `available()` demands a pinned version the install does not have | Pin the version in the manifest and install exactly it; `available()` must check the version, not just presence. |
| `PHYSICS_VERIFIED` claimed from a version probe or exit 0 | The evidence model forbids it (§1) — a probe is not a run, and a run without parsed output is not a number | Require parsed solver-owned output + in-tolerance comparison; otherwise `SIMULATION_EXECUTED` at most. |
| Tampered output still passes | `parse()` trusted the record's own pass flag | Recompute every gate in `parse()` from the recorded numbers (pycqed and sample-lc both do this). |
| Checklist CI `--check` fails | `checklist.md` edited by hand | Regenerate with `scripts/generate_integration_checklist.py`; never hand-edit. |
| PR merges a platform claim nobody ran | `remaining_scope` left empty to look complete | List every unrun platform in `remaining_scope` (§8). An empty `remaining_scope` is a claim, not a default. |
| Install works on the author's machine only | Manifest command assumed a global install or a system path | Re-derive the install from the manifest alone on a clean machine; isolate under `.tools/` or `$HOME/.cache/textlayout-*` (C3). |
| `sample-lc` runs on Linux but not Windows | Extensionless script executed directly | Launch script tools via the interpreter (`_launch_command()` in the sample adapter); binaries directly. |

## 12. Gaps this guide exposed

- **Probe registration is catalog-bound.** A tool that is not one of the
  100 checklist items cannot register a `ToolProbeSpec` — `load_probe_specs()`
  validates specs against the catalog exactly — so it has no
  `textlayout doctor` slot (§4). If labs routinely bring non-catalog tools,
  the inventory needs a registry for non-catalog probes; until then, such
  tools demonstrate probing adapter-side, as the sample does. Not fixed in
  this PR; recorded here for the coordinator.
- **The sample's comparison is self-consistency, not physics.** Stated in
  §7 and in the adapter's `claim_ceiling`. This is by design for a worked
  example, but it means the sample must never be quoted as a verification
  precedent for a real tool's `PHYSICS_VERIFIED` claim.

## Appendix — file inventory and links

- Contract: `~/workspace/text-to-layout-staging/integration-queue/PLUGIN_CONTRACT.md`
  (C1–C7), `.../integration-queue/WORKER_BRIEF.md` (steps (a)–(f)).
- Architecture: `docs/architecture/integrations.md` (integration boundary,
  the 100-candidate inventory, doctor flags).
- Evidence: `src/textlayout/evidence/contract.py`
  (`QuantityEvidence`, `EvidenceStatus`),
  `src/textlayout/evidence/canonical.py` (new code should use the canonical
  record; `QuantityEvidence` is its compatibility projection),
  `src/textlayout/simulation/models.py` (`SimulationResult`).
- Adapter protocol: `src/textlayout/solvers/base.py` (`SolverAdapter`,
  `run_subprocess`, `require_artifact`).
- Models: `src/textlayout/solvers/pycqed_adapter.py` (template),
  `docs/integrations/plugins/009-pycqed.json` (manifest model),
  `docs/integrations/openems.md` (acceptance-doc model),
  `docs/integrations/completed.json` (completion-record model).
- First principles: `src/textlayout/verification/first_principles.py`
  (CPW Z0, λ/4 length, IDC — the independent checks a real plugin's
  comparison can build on).
- Guide files: this document; `docs/guidebook/examples/sample-lc/`
  (`sample_lc.py`, `sample-lc-plugin.json`);
  `src/textlayout/solvers/sample_lc_adapter.py`;
  `tests/textlayout_suite/test_sample_lc_plugin.py`.
