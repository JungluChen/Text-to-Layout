# OpenQL acceptance work — checklist entry 047

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for OpenQL quantum-program compilation and
independent cQASM readback only.** The supported operation is a run of
the pinned OpenQL 0.12.2 isolated install in which the real upstream
OpenQL compiles a two-qubit Bell-pair program for the built-in
``cc_light`` platform, emits the cQASM program, the repository's own
stdlib cQASM parser reads it back, the two-qubit statevector is
recomputed from the parsed gates and compared against the exact Bell
state ``|Phi+> = (|00> + |11>) / sqrt(2)``, and OpenQL's own
``cQasmReader`` reads the emitted file back and recompiles it as an
upstream cross-check. No simulation, hardware execution, eQASM
micro-code generation, or full-toolkit claim is covered. This item
plugs quantum-circuit compilation into the repository's interchange
flow, which otherwise has no compiler surface at all — the repository
simulates and lays out superconducting circuits, but nothing in it
compiles a quantum program to assembly.

## Pinned source and scope

Upstream is `QuTech-Delft/OpenQL` — a framework for high-level quantum
programming in C++/Python that compiles and optimizes quantum code
into cQASM and, for a target platform, scheduled micro-code. It is a
PyPI package installed with pip from the pinned wheel; the install pins
the release, not `develop`.

- Canonical upstream: `https://github.com/QuTech-Delft/OpenQL`
- Default branch: `develop`; pinned release `0.12.2` (published
  2024-01-09), tag commit `68d1516abd4345e934603b6e0ce13dd5aa7c0b3d`
  (verified 2026-12-10 via GitHub API; the release is `Release
  0.12.2`). `develop` HEAD at review time is
  `67fe6ee9b1e0179ed0db715af693596aa89567d6` (2024-01-09, the same day
  as the release; the repository's last push is 2024-09-03); the
  install pins the release, not `develop`.
- Version: `0.12.2` (latest release at review time). The pinned install
  artifact is the PyPI wheel
  `qutechopenql-0.12.2-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl`
  (6,760,992 bytes, sha256
  `87a38a148be507686cedb87943ce8acc5a2e127ef064582df49771e6917eb606`,
  downloaded and hash-verified against the PyPI record before install).
  The pinned wheel is cp312-only, so the install recipe in
  `docs/integrations/plugins/047-openql.json` selects Python 3.12
  explicitly (`python3.12` when present, else `python3`) and fails
  unless the interpreter reports 3.12, before creating the venv — a
  host `python3` that is not 3.12 would otherwise download a
  different wheel and fail the checksum.
  The PyPI distribution is `qutechopenql`; the importable module is
  `openql` (`import openql as ql`, the original API — the new API has
  no Python bindings yet in 0.12.2). The attribution registry pins the
  GitHub source tarball of the same tag commit instead of the wheel
  (1,933,362 bytes, sha256
  `259586c99a99c1694fa407295e179a2de41b152d3ad6717583c11b0be7ef3382`,
  fetched and hash-recorded): the registry requires a `.tar.gz`
  archive ending in the pinned commit, and PyPI ships no sdist for
  this release — the install artifact remains the wheel above, whose
  hash is recorded in the plugin manifest and the install evidence.
- License: Apache-2.0 (`LICENSE.md` in the repository, `Copyright
  [2016] [Nader Khammassi & Imran Ashraf, QuTech, TU Delft]`;
  the PyPI classifiers and README agree: "OpenQL's source code is
  released under the Apache 2.0 license"). The GitHub license field
  reports `NOASSERTION`; the LICENSE.md text governs and is quoted
  here. Apache-2.0 is compatible with the repository's MIT license.
  No code is vendored; the tool is attributed here, in
  `external_tools/registry.toml` (and the generated
  `THIRD_PARTY_NOTICES.md`), and in
  `docs/integrations/plugins/047-openql.json`.
- Resolved by pip for the pinned install at install time: the wheel is
  self-contained — packaging 26.4, pip 26.3.1, setuptools 84.2.1,
  wheel 0.48.0 (plus `qutechopenql` 0.12.2 itself). No other
  dependencies.

## Relation to the repository's existing surfaces

This item does not invent the compiler surface. The repository already
contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 47,
  with only a note ("C++ compiler with Python bindings, no PyPI
  distribution; no deterministic probe until the worker pins an
  install surface."). That note was **wrong** — a PyPI distribution
  (`qutechopenql`) exists with manylinux wheels — and is corrected
  here: `modules=("openql",)`, `executables=("openql-smoke",)`,
  `env_var="TEXTLAYOUT_OPENQL"`, plus a note recording the
  built-in-platform and reader-version facts (see below).
- The two-qubit Bell state itself: no other item compiles a quantum
  program, so there is no prior Bell-state surface to reuse or
  collide with. The statevector simulator in the adapter is new,
  stdlib-only code written for this probe; it is not a second copy of
  any existing simulator (the repository's simulators solve EM and
  circuit problems, not gate sequences).

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, the attribution-registry entry, an isolated install
actually performed from the pinned wheel, a real execution with the
upstream compiler plus a source-backed numerical comparison, and the
`completed.json` entry.

## Adapter

`src/textlayout/solvers/openql_adapter.py::OpenqlAdapter` satisfies
`textlayout.solvers.base.SolverAdapter` (lazy discovery of the
isolated venv python; missing install returns
`SKIPPED_SOLVER_ABSENT`, never a pass). It mirrors the SKiDL
adapter's discovery shape: `discover_openql` returns the install
prefix, `openql_python` the venv interpreter, `openql_version` the
`importlib.metadata` version of `qutechopenql` in that venv. Probe:
inventory id 47 (`textlayout doctor` reports `MISSING` before
install, `FOUND` after; verified by the hermetic probe tests and by
the live probe test against the real install).

Fixed smoke case (predeclared): a two-qubit Bell pair on the built-in
``cc_light`` platform — `prepz` q[0], `prepz` q[1], `h` q[0], `cnot`
q[0], q[1], `measure` q[0], `measure` q[1]; compiler options
`optimize=no`, `scheduler=ASAP`, `log_level=LOG_WARNING`,
`write_qasm_files=yes`. The driver is a generated self-contained
script (`run_openql_probe.py`, written by `prepare()` into the output
directory); it imports no repository code and runs under the isolated
venv python. It compiles the program with the real upstream OpenQL,
normalizes the emitted cQASM 1.2 file to the 1.1 dialect the bundled
`cQasmReader` accepts, feeds it back through the reader into a fresh
program, recompiles it, and writes `openql_run.json`. The adapter
reads the emitted `bell_pair.qasm` back with its own stdlib cQASM
parser (no upstream reader), checks the gate sequence against the
predeclared one, recomputes the two-qubit statevector from the parsed
gates, and judges the gates.

Two anti-tamper rules, following the #098 h5py lesson:
`assess_openql_run` recomputes the statevector from the cQASM file
itself (read through the repository parser, validated against the
smoke case) and never trusts the record's own flags; it also
re-derives the normalized file from the retained emitted file and
rejects any difference. `verify()` only returns true when the result
also carries an in-tolerance amplitude target comparison and a
`QuantityEvidence` record that the shared `evidence/` contract
accepts — a hand-built result with `all_gates_pass=True` but no
extracted amplitude or no retained solver outputs cannot mint
`PHYSICS_VERIFIED`.

First-principles reference: the programmed circuit prepares
`|Phi+> = (|00> + |11>) / sqrt(2)`. The compiler decomposes the
`cnot` per the platform rule into `ym90 q[1], cz q[0], q[1],
ry90 q[1]`; applied in that order (ym90, then cz, then ry90) the
triple is exactly a CNOT — `|10>` maps to `|11>` with no relative
phase — so the decomposed program still prepares `|Phi+>`. (The
opposite order, `ry90, cz, ym90`, would prepare `|Phi->`; the test
suite proves the simulator distinguishes the two.) The exact
amplitudes are `[1/sqrt(2), 0, 0, 1/sqrt(2)]` with q[0] the
most-significant bit. Gates: emitted sequence exactly the
predeclared eight gates, recorded live decomposition exactly the
pinned rule, normalized file exactly the deterministic normalization,
round-tripped sequence exactly the predeclared eight gates
(`measz q[i], b[i]` reads back as `measure q[i]`), measured qubits
exactly `(0, 1)`, max absolute amplitude error ≤ 1e-9. The pinned
0.12.2 install emits amplitudes `[0.7071067811865476, 0, 1.11e-16,
0.7071067811865476]` (max abs error 1.1102230246251565e-16, one float
ulp in the `|10>` amplitude), with all gates passing.

Five OpenQL facts found while building the case, documented here so
the next reader does not re-discover them:

1. **The platform is a built-in architecture name, not a file.**
   Upstream `test/v1x/python/example/getting_started.py` passes
   `res/v1x/json/config_cc_light.json` to `ql.Platform`, but that
   file is only the *instruction table* (a bare JSON array) and the
   constructor rejects it (`JSON error: 'hardware_settings' section
   is not specified in the hardware config file`). The working
   surface is the built-in architecture — `ql.Platform("myPlatform",
   "cc_light")`, as upstream's own `test_Platform.py` uses — and the
   built-in platform ships inside the pinned wheel, so the wheel
   hash pins the platform too. Its hardware has 7 qubits; the probe
   program uses 2.
2. **The compiler decomposes `cnot`.** The platform's published gate
   decomposition (`ql.Platform.get_platform_json('cc_light')`) is
   `cnot %0,%1 -> [ym90 %1, cz %0,%1, ry90 %1]`, so the emitted
   program contains no `cnot` at all. The expected sequence is the
   programmed gates with that triple substituted, and the adapter
   checks the recorded live rule against the pin.
3. **The bundled reader lags the compiler by one dialect version.**
   The compiler emits cQASM `version 1.2` with a `pragma
   @ql.name(...)` line and platform instruction names (`prepz`,
   `ym90`, `ry90`); `cQasmReader` accepts at most `version 1.1`
   (`cQASM file version is 1.2, but at most 1.1 is supported here`)
   and resolves only standard cQASM 1.1 gate names (`prep_z`,
   `my90`, `y90`) plus a `qubits N` declaration. The round-trip
   therefore normalizes the header and renames exactly three gates
   through the platform config's own name table in reverse; the
   adapter re-derives the normalized file and rejects any
   difference. The reader also maps `measure` to the platform's
   `measz q[i], b[i]` and names the re-read kernel `.bell_pair_0`;
   both are documented normalizations in the round-trip comparison.
   The comparison also validates the classical destination: a
   `measz` reads back as `measure` only when its bit is the qubit's
   own bit (`b[i]` for `q[i]`); a `measz` whose bit is missing or
   points at another bit fails the round-trip gate, so a lossy
   round trip cannot pass the acceptance gate.
4. **The `measure`/`measz` redefinition warnings are expected.**
   Every platform load prints two `[OPENQL] ... Warning:
   instruction 'measure' redefined` / `'measz' redefined` lines to
   stderr (the platform JSON defines `measure` twice, for `Q` and
   `QB` operands). They are warnings, not errors; the compile
   returns 0.
5. **The compiler output is byte-deterministic.** Two separate
   processes (plus the committed evidence run and the live-test
   repeat check) produce byte-identical `bell_pair.qasm`
   (sha256
   `337359650072ad4536ca1100129e7c2f76b4d0c9cdbf952c56e5976c9dfc48df`);
   the output carries no timestamps.

## Evidence

- Install: `docs/progress/evidence/2026-12-10-184500/openql-install.json`
  (isolated venv `$HOME/.cache/textlayout-openql`, 56,553,102 bytes
  excl. the exploratory scratch directory; first attempt succeeded —
  no failure to record).
- Run: `docs/progress/evidence/2026-12-10-184500/openql_run.json`
  (driver runtime 0.0731 s; return code 0) plus the retained
  `bell_pair.qasm` (227 bytes, sha256
  `337359650072ad45...`), `bell_pair_v11.qasm` (208 bytes, sha256
  `1c5373090814730e...`), `bell_pair_rt.qasm` (243 bytes, sha256
  `357f787ab60f8542...`), `bell_pair_scheduled.qasm` and
  `bell_pair_rt_scheduled.qasm` (the scheduler pass ran on both
  programs), `openql_smoke_input.json`, `run_openql_probe.py`, and
  solver stdout/stderr. The 21 per-stage intermediate files
  (`*_in.qasm`, `*_out.qasm`, `*_prescheduler_*.qasm`,
  `*_rcscheduler_*.qasm`, `*_last.qasm` across the three programs)
  are not retained: they are pipeline stage artifacts, not referenced
  by the run record, and the three canonical files plus the three
  scheduled files and the control program carry the probe.
- Control:
  `docs/progress/evidence/2026-12-10-184500/openql_control_run.json`
  plus `bell_pair_control.qasm` (205 bytes, sha256
  `95ae770203efc263...`) and `bell_pair_control_scheduled.qasm` (the
  no-cnot program: sequence differs and the simulated state is
  `(|00> + |10>) / sqrt(2)`, max amplitude error 0.7071067811865476 —
  detected).
- Reference comparison:
  `docs/progress/evidence/2026-12-10-184500/openql-reference-comparison.json`
  (produced by the retained stdlib-only `openql-verify.py`, no adapter
  import: gate sequence exact, normalized file exactly the
  deterministic normalization, round-trip gates exact, amplitudes
  `[0.7071067811865476, 0, 1.11e-16, 0.7071067811865476]` with max abs
  error 1.1102230246251565e-16, control detected).
- Platform run:
  `docs/progress/evidence/2026-12-10-184500/openql-platform-run.json`
  (Linux, Ubuntu 24.04.5 LTS, x86_64, Python 3.12.3; macOS/Windows not
  run — remaining scope).
- Tests: `tests/textlayout_suite/test_openql_adapter.py`
  (45 tests pass, 1 live test skipped without
  `TEXTLAYOUT_OPENQL_LIVE=1`; the live test passes against the real
  install). Tamper coverage: tampered decomposition order, tampered
  truth version, tampered normalization, broken round-trip, wrong
  decomposition rule, control with a clean program (must not
  detect), failing stub run, fabricated pass with/without retained
  outputs, amplitude-out-of-tolerance pass, amplitude flag trusted
  without extracted amplitude, round-trip gate failure with the
  amplitude still exact (must not verify).

## Remaining scope

- eQASM micro-code generation (`eqasm_compiler: cc_light`) and any
  claim about the scheduled micro-code output (the scheduler pass ran
  and its `.qasm` is retained, but the micro-code itself is not
  checked here).
- Compiling from a cQASM file directly (`ql.compile`, new API) and
  the `pragma @ql.platform(...)` annotation it requires.
- Other built-in architectures (`cc`, `cc_light.s5/s7/s17`) and
  custom platform JSON files (a full hardware config with
  `hardware_settings`, `instructions`, `gate_decomposition`,
  `resources`, `topology`).
- Custom gates, parametric rotations, and multi-kernel programs.
- The `getting_started.py` 3-qubit example (`prepz`/`x`/`h`/`cz`/
  `measure` program) as an upstream-example cross-check.
- QX simulation of the compiled cQASM (the cQASM is
  hardware-agnostic and simulatable; no simulator is run here).
- macOS and Windows adapter execution.
