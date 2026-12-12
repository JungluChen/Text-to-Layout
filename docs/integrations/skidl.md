# SKiDL acceptance work — checklist entry 045

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for SKiDL KiCad netlist generation and
independent readback only.** The supported operation is a run of the
pinned SKiDL 3.0.0 isolated install in which the real upstream SKiDL
builds a driven series-RC low-pass (VSIN source, R = 1 kOhm,
C = 10 nF), runs ERC, writes the circuit as a KiCad 9 `.net` netlist,
the repository's own stdlib s-expression parser reads it back, the
adapter validates the exact parts/nets/values/connectivity and
recomputes the corner frequency `fc = 1/(2πRC)` from the read-back
values, and SKiDL's own reverse converter (`netlist_to_skidl`) is run
on the same file as an upstream cross-check. No SPICE simulation,
schematic generation, PCB layout, KiCad install, GUI use, or
full-toolkit claim is covered. This item plugs code-described
schematic netlists into the repository's interchange flow, which
otherwise has no netlist-generation surface at all — the repository
reads Touchstone and GDS, but nothing in it writes a schematic
netlist from a typed circuit description.

## Pinned source and scope

Upstream is `devbisme/skidl` — a Python package for describing
electronic circuits in code (parts, nets, ERC) and emitting netlists
for PCB layout tools. It is a PyPI package installed with pip from the
pinned sdist; the install pins the release, not `main`.

- Canonical upstream: `https://github.com/devbisme/skidl`
- Default branch: `master`; pinned release `3.0.0` (published
  2026-10-16), tag commit `babab55d4d953357dd3cb8e1a2519a751f3dfcd1`
  (verified 2026-12-10 via GitHub API; the tag message is
  `Release 3.0.0`). `master` HEAD at review time is
  `efff5d71fe1297c48497266071b27043be476f06` (2026-11-07); the install
  pins the release, not `master`.
- Version: `3.0.0` (latest release at review time). The pinned install
  artifact is the PyPI sdist `skidl-3.0.0.tar.gz` (3,985,768 bytes,
  sha256
  `265f2b188a87c4e7190a46e08ac76e8e010b00232aef5093f5d801e062885b0e`,
  downloaded and hash-verified before install).
- License: MIT (`LICENSE` in the sdist, `Copyright (c) 2016-2021, Dave
  Vandenbout`; GitHub reports `MIT`). MIT is compatible with the
  repository's MIT license. No code is vendored; the tool is
  attributed here, in `external_tools/registry.toml` (and the
  generated `THIRD_PARTY_NOTICES.md`), and in
  `docs/integrations/plugins/045-skidl.json`.
- Resolved by pip for the pinned install at install time: schematizer
  0.3.0, kinet2pcb 1.1.4, inspice 1.7.0.7, numpy 2.5.5 (plus ply 3.11,
  rich 15.0.0, graphviz 0.21, deprecation 2.1.0, simp_sexp 0.3.2,
  hierplace 1.1.0, matplotlib 3.11.2, h5py 3.16.0).

## Relation to the repository's existing surfaces

This item does not invent the netlist surface. The repository already
contains, prior to this item:

- `src/textlayout/interchange/touchstone.py` (PR #107, merged
  2026-12-06): Touchstone 1.x read/write — a different interchange
  format (measured S-parameters, not schematic netlists). **No second
  Touchstone parser is written here**, and no Touchstone code is
  touched.
- `src/textlayout/integrations/inventory.py`: probe spec id 45,
  `modules=("skidl",)`, no `env_var`, no note. That spec was
  **incomplete** and is corrected here:
  `executables=("skidl-smoke",)`, `env_var="TEXTLAYOUT_SKIDL"`,
  plus a note recording the `tool=SKIDL` built-in-library fact (see
  below).
- The series-RC low-pass itself: the ngspice (#051), Xyce (#052),
  xschem (#055), and PyCircuit (#058) probes all use R = 1 kOhm,
  C = 10 nF, `fc = 15915.494309189533 Hz`. #045 reuses the same circuit
  so the read-back fc is directly comparable; the Python-computed
  value here is `15915.494309189537 Hz`, 1 ulp (2.3e-16 relative)
  higher — see "First-principles reference" below.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, the attribution-registry entry, an isolated install
actually performed from the pinned sdist, a real execution with the
upstream netlist writer plus a source-backed numerical comparison,
and the `completed.json` entry.

## Adapter

`src/textlayout/solvers/skidl_adapter.py::SkidlAdapter` satisfies
`textlayout.solvers.base.SolverAdapter` (lazy discovery of the
isolated venv python; missing install returns
`SKIPPED_SOLVER_ABSENT`, never a pass). It mirrors the NanoVNA-Saver
adapter's discovery shape: `discover_skidl` returns the install
prefix, `skidl_python` the venv interpreter, `skidl_version` the
`importlib.metadata` version in that venv. Probe: inventory id 45
(`textlayout doctor` reports `MISSING` before install, `FOUND` after;
verified by the hermetic probe tests and by the live probe test
against the real install).

Fixed smoke case (predeclared): a driven series-RC low-pass — VSIN
(AC 1 V, placeholder footprint `Simulation_SPICE:VSIN`, tag `V1`),
R = 1 kOhm (`Resistor_SMD:R_0603_1608Metric`, tag `R1`),
C = 10 nF (`Capacitor_SMD:C_0603_1608Metric`, tag `C1`); nets IN
(V1.1, R1.1), OUT (R1.2, C1.1), GND (V1.2, C1.2). The driver is a
generated self-contained script (`run_skidl_probe.py`, written by
`prepare()` into the output directory); it imports no repository code
and runs under the isolated venv python. It builds the circuit with
the real upstream SKiDL, runs `ERC()`, writes the KiCad 9 `.net`
netlist with `generate_netlist(tool=KICAD9, file="rc_lowpass.net",
do_backup=False)`, and reverse-converts it with upstream
`netlist_to_skidl` as a cross-check. The adapter reads the `.net`
back with its own stdlib s-expression parser (tokenizer + recursive
parse, no upstream reader), validates the exact components/nets/
values/footprints/tags, parses R/C back out of the `"1k"`/`"10n"`
value strings, recomputes `fc`, and judges the gates.

Two anti-tamper rules, following the #098 h5py lesson:
`assess_skidl_run` recomputes fc from the netlist file itself (read
through the repository parser, validated against the smoke case) and
never trusts the record's own flags, and `verify()` only returns true
when the result also carries an in-tolerance fc target comparison and
a `QuantityEvidence` record that the shared `evidence/` contract
accepts — a hand-built result with `all_gates_pass=True` but no
extracted fc or no retained solver outputs cannot mint
`PHYSICS_VERIFIED`.

First-principles reference: for a series RC low-pass,
`fc = 1/(2πRC)`; with R = 1 kOhm and C = 10 nF the Python-computed
value is `15915.494309189537 Hz`. The #051/#052/#055/#058 text value
is `15915.494309189533 Hz` — 1 ulp (2.3e-16 relative) lower, from the
float rounding of the two spellings of C (`1e-8` vs `10e-9`); all four
Python spellings (`10e-9`, `10.0 * 1e-9`, `1e-8`, JSON `1e-08`)
compute to `...537` here, so the adapter's truth is the `...537`
value and the gate (1e-9 relative) is ~4,000× wider than the 1-ulp
difference. Gates: ERC errors == 0, ERC warnings == 0, netlist
generation errors == 0, |fc − 15915.494309189537| / fc ≤ 1e-9, exact
component/net match, all six `netlist_to_skidl` lines present. The
pinned 3.0.0 install extracts fc = 15915.494309189537 Hz (rel error
0.0), with ERC 0 errors / 0 warnings,
generation 0 errors, and all six cross-check lines present.

Six SKiDL facts found while building the case, documented here so the
next reader does not re-discover them:

1. **No KiCad install is needed — but the default tool is KiCad.**
   `Part("Device", "R")` defaults to `tool=KICAD` and fails without
   KiCad's symbol libraries (`FileNotFoundError: Can't open file:
   Device.`). SKiDL 3.0.0 ships Python-defined copies of the KiCad
   symbol libraries under `skidl/tools/skidl/libs/`
   (`Device_sklib.py`, `Simulation_SPICE_sklib.py`, ...), selected
   with `tool=SKIDL`. The probe uses `tool=SKIDL` throughout, and
   the six `KICAD*_SYMBOL_DIR` import warnings plus the five
   `fp-lib-table` warnings are the expected signature of a
   KiCad-free install (recorded in the run record's `import_counts`).
2. **Tags and timestamps are the only nondeterminism.** Parts without
   an explicit `tag=` get a random 10-character tag
   (`check_tag(create_if_missing=True)`) and the file carries a
   `(date ...)` line plus a random UUID `(tstamps ...)` per component.
   The probe sets explicit tags (`V1`/`R1`/`C1`), and the repeat check
   normalizes the date line and the UUID tstamps; after that
   normalization two runs are byte-identical. The `(source ...)` and
   `SKiDL Line` fields name the driver script, which is fixed, so
   they are deterministic too.
3. **ERC counts live on a separate logger, and the generation summary
   mixes counted and bare warnings.** `Circuit.ERC()` pushes
   `erc_logger` (its own counters, reset at ERC start), so ERC
   errors/warnings must be read from `skidl.logger.erc_logger` right
   after `ERC()`. `generate_netlist` resets the counted
   `active_logger` warning/error counters at its start, but its
   summary prints `warning.count + bare_warning.count` — and the bare
   counter is never reset, so the summary also counts the five
   import-time `fp-lib-table` bare warnings plus the one bare
   `Missing tag on ''` phantom warning (an empty-named object created
   during import, not one of the probe parts). The driver snapshots
   the bare counters before generation and reports deltas; the gates
   use the per-phase counted + bare-delta numbers (0 errors, 0 counted
   warnings, 1 bare phantom warning), never the summary line, which
   reads "6 warnings found while generating netlist" for those
   5 + 1 bare warnings.
4. **An unconnected pin is an ERC *warning*, not an error.** The
   control run (C1 pin 2 left unconnected) reports ERC errors 0,
   warnings 2 — the unconnected pin plus the single-pin GND net. The
   control therefore gates on warnings ≥ 1, and the probe gates on
   warnings == 0.
5. **The VSIN footprint is a placeholder label.** VSIN is
   simulation-only and has no PCB footprint, but the KiCad netlist
   generator reports a missing footprint as an error, so the field
   must be non-empty. The probe uses `Simulation_SPICE:VSIN` and
   records it as a label, not a real footprint, wherever it appears.
6. **The SPICE tool needs PySpice-model parts.** `generate_netlist
   (tool=SPICE)` on the `Device` R/C reports "Part has no SPICE
   model" for every part and raises `TypeError` (it returns a
   `Circuit`, not a string). SPICE export needs the separate
   `skidl.pyspice` mode (which reconfigures SKiDL around InSpice and
   exposes PySpice parts) — that is remaining scope, not attempted
   here; the KiCad `.net` path is the probe.

## Evidence

- Install: `docs/progress/evidence/2026-12-10-132939/skidl-install.json`
  (isolated venv `$HOME/.cache/textlayout-skidl`, 437 MB incl. pip
  cache and dist; first attempt succeeded — no failure to record).
- Run: `docs/progress/evidence/2026-12-10-132939/skidl_run.json`
  (driver runtime 1.42 s; return code 0) plus the retained
  `rc_lowpass.net` (3,548 bytes, sha256
  `382eef2ab29c0946...`, 153 lines), `skidl_roundtrip.py` (561 bytes),
  `skidl_smoke_input.json`, `run_skidl_probe.py`, and solver
  stdout/stderr.
- ERC control:
  `docs/progress/evidence/2026-12-10-132939/skidl_control_run.json`
  (unconnected C1 pin 2: ERC errors 0, warnings 2 — detected).
- Reference comparison:
  `docs/progress/evidence/2026-12-10-132939/skidl-reference-comparison.json`
  (stdlib-only s-expression re-read of the retained file, no adapter
  import: components V1/R1/C1 with values/footprints/tags exact, nets
  IN/OUT/GND with exact pin membership, fc = 15915.494309189537 Hz
  with rel error 0.0, all six roundtrip lines found, repeat runs
  normalized byte-identical).
- Platform run:
  `docs/progress/evidence/2026-12-10-132939/skidl-platform-run.json`
  (Linux, Ubuntu 24.04.5 LTS, x86_64, Python 3.12.3; macOS/Windows not
  run — remaining scope).
- Tests: `tests/textlayout_suite/test_skidl_adapter.py`
  (45 tests pass, 1 live test skipped without
  `TEXTLAYOUT_SKIDL_LIVE=1`; the live test passes against the real
  install). Tamper coverage: tampered R value in the netlist, dropped
  net node, wrong tool string, tampered truth, missing roundtrip line,
  ERC control with clean ERC (must not detect), failing stub run,
  fabricated pass with/without retained outputs, fc-out-of-tolerance
  pass, fc flag trusted without extracted fc.

## Remaining scope

- SPICE netlist export (`skidl.pyspice` mode) and an ngspice
  cross-check of the same RC low-pass AC response (the `Device` R/C
  parts carry no SPICE model; the PySpice part set is a separate
  surface).
- Schematic generation (`generate_schematic`, now via the separate
  `schematizer` package) and SVG/DOT output.
- KiCad-library parts (needs a KiCad install or `KICAD*_SYMBOL_DIR`;
  the probe deliberately uses only the built-in Python libraries).
- Hierarchical circuits, buses, and multi-sheet netlists.
- `netlist_to_skidl` round-trip of a hand-written KiCad netlist
  (only the SKiDL-generated file is reverse-converted here).
- GUI entry point (needs a display; out of scope in CI).
- macOS and Windows adapter execution.
