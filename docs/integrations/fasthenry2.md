# FastHenry2 acceptance work — checklist entry 014

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the single-bar inductance probe
only.** The supported operation is a run of the pinned FastHenry 3.0.1
binary on a deterministically generated single straight copper bar
(100 mm long, 1 mm x 1 mm cross-section, one filament, 1 kHz), with
the 1x1 impedance matrix parsed from `Zc.mat` and its resistance and
inductance compared against the exact DC resistance `R = l / (sigma *
w * h)` and the Grover rectangular-bar self-inductance formula. No
ground-plane extraction, mutual-inductance extraction, superconducting
(WRCad) extraction, or full-toolkit claim is covered.

## Pinned source and scope

Upstream is `ediloren/FastHenry2` — the catalog `source_hint`
`FastFieldSolvers/FastHenry2` is **not** a GitHub repository (verified
2026-12-03 via GitHub API: `FastFieldSolvers/FastHenry2` returns 404).
The sources are hosted under the author's personal account
`ediloren`, as linked from the official download page
(`https://www.fastfieldsolvers.com/dwnld02.htm`, "FastHenry2"). FastHenry
is the multipole-accelerated inductance extraction program originally
developed at M.I.T.; it extracts inductances and resistances of
arbitrary 3D conductive geometries by solving the Maxwell equations in
the quasi-static regime. It is a compiled C solver, not a Python
package: there is no PyPI distribution, and it is installed from source
with the upstream `config` + `make` build.

- Canonical upstream: `https://github.com/ediloren/FastHenry2`
- Branch: `master`; pinned commit
  `363e43ed57ad3b9affa11cba5a86624fad0edaa9` (verified 2026-12-03 via
  GitHub API; the commit-archive tarball
  `https://codeload.github.com/ediloren/FastHenry2/tar.gz/363e43ed57ad3b9affa11cba5a86624fad0edaa9`
  hashes to
  `b9d1fdb48a958940ad6f28cd9f8ecb32df301ab0eb1c6d50bec5b23b9575ef03`).
  No tags exist; the version comes from the `README.mit` header
  ("FastHenry 3.0.1 information") and the binary banner ("FastHenry
  Version 3.0.1 (28May12)").
- Version: `3.0.1` (2012-05-28 sources, last master push 2015-09-08).
  The project is in maintenance state: no master commit since 2015.
  The other two branches are out of scope: `WinMSVS` (the FastHenry2
  Windows port with GUI, active 2026-09-28) does not build on Linux,
  and `WRCad` (Whiteley Research superconducting-elements support,
  2015-08-31) was not built or executed. The vendor's current product
  name "FastHenry2" ships in the FastFieldSolvers bundle 5.2.0
  (Windows 64-bit binary distribution); the Linux-buildable source in
  this repository is the 3.0.1 lineage, and that is what this item pins
  and verifies.
- License: **M.I.T. 1992/1994 license, internal noncommercial use
  only** (`src/fasthenry/induct.h`, `src/fasthenry/mulGlobal.h`):
  "Permission to use, copy and modify for internal, noncommercial
  purposes is hereby granted. Any distribution of this program or any
  part thereof is strictly prohibited without prior written consent of
  M.I.T." GitHub reports no license for the repository. The bundled
  sparse-matrix subpackage (`src/fasthenry/sparse/`, Kundert / U.C.
  Berkeley 1985-88) carries its own permissive license (use, copy,
  modify and distribute for any purpose with attribution).
  Compatibility verdict for **this integration pattern only**: the
  repository ships no FastHenry code and never links it; the adapter
  invokes a user-installed external binary, and the manifest installs
  it by downloading the pinned sources from upstream for internal
  noncommercial use, which the license permits. Commercial use of
  FastHenry requires prior written consent from M.I.T.; that
  restriction is recorded here and in the manifest, and no FastHenry
  source, object, or binary is vendored into this repository.
- System requirements as shipped (upstream README.mit): `config
  default` then `config x64` on 64-bit Linux, then `make all`. The
  verification machine provides GCC 13.3.0 and GNU Make 4.3; no apt
  install was needed for this build.

## Relation to the repository's existing FastHenry surfaces

This item does not invent the FastHenry integration. The repository
already contains, prior to this item:

- `src/textlayout/simulation/runners.py`: `run_fasthenry` (executes a
  prepared `.inp` and extracts inductance from `Zc.mat`) and
  `parse_fasthenry_inductance` (lowest-frequency block, `L = Im(Z) /
  (2*pi*f)`), plus `_FASTHENRY_NAMES = ("fasthenry",
  "fasthenry.exe", "FastHenry", "FastHenry2", "fasthenry2")` and
  `find_executable` discovery with `TEXTLAYOUT_FASTHENRY`. That surface
  has never executed against a real FastHenry binary in this
  repository's evidence: its tests use a fake solver.
- `src/textlayout/doctor.py`: the `FastHenry/FastHenry2` doctor check
  (section "Extraction", capabilities "Spiral PEEC" and "inductance
  matrix"), driven by the same discovery helpers.
- `src/textlayout/integrations/inventory.py`: probe spec id 14,
  `executables=("fasthenry", "FastHenry2")`,
  `env_var="TEXTLAYOUT_FASTHENRY"`, kind `executable`.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin manifest,
an isolated install actually built from the pinned sources, a real
execution with source-backed numeric comparisons, and the
`completed.json` entry. The `runners.run_fasthenry` surface is
pre-existing and keeps its own evidence; it was not re-executed here.

## Adapter

`src/textlayout/solvers/fasthenry_adapter.py::FastHenryAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy binary
discovery; missing binary returns `SKIPPED_SOLVER_ABSENT`, never a
pass). It reuses `textlayout.simulation.runners.find_executable` and
`_FASTHENRY_NAMES` for discovery, and adds a
`$HOME/.cache/textlayout-fasthenry/install/bin` fallback mirroring the
FasterCap adapter's cache lookup. Version is read from the `fasthenry
-h` banner (`FastHenry Version 3.0.1 (28May12)`). Probe: inventory id 14
(`textlayout doctor` reports `MISSING` before install, `FOUND` after;
verified by the equivalent `shutil.which` / `TEXTLAYOUT_FASTHENRY`
check in the install record and by CI tests).

Fixed smoke case (predeclared): a single straight copper bar, 100 mm
long, 1 mm wide, 1 mm thick, one filament (`nwinc=1 nhinc=1`,
uniform current), at 1 kHz. The adapter writes the `.inp` file
deterministically (millimetre units, copper sigma 5.8e4 1/(mm*ohm),
exactly as in section 1.1 of the FastHenry User Guide), runs
`fasthenry bar.inp`, and parses the **first** 1x1 impedance block of
`Zc.mat` (the solver-owned output file; stdout carries only the banner
and progress). A negative resistance is a hard parser failure, never a
number.

First-principles references: the DC resistance of a uniform bar is
exactly `R = l / (sigma * w * h)` = `1.724137931034483e-3` ohm for
copper (sigma 5.8e7 S/m), and the self-inductance follows the Grover
rectangular-bar formula `L = (mu0*l/2pi) * [ln(2l/(w+h)) + 0.5 +
0.2235*(w+h)/l]` = `1.0219280371976185e-7` H = `102.1928037` nH (Grover
1946, long-bar approximation; `l/(w+h) = 50` here). Both apply because
at 1 kHz the copper skin depth is 2.09 mm, over 4x the 0.5 mm
half-width, so the current is uniform across the section. Gates:
relative resistance error <= 1% (`GATE_MAX_REL_RESISTANCE_ERROR =
0.01`), relative inductance error <= 2%
(`GATE_MAX_REL_INDUCTANCE_ERROR = 0.02`). The isolated 3.0.1 build on
this machine agrees to 1.2e-6 on resistance and 2.0e-4 on inductance,
so the gates sit ~100x above the observed error while still rejecting
a wrong geometry, units, or binary.

Two build notes found while building the case, documented here so the
next reader does not re-discover them:

1. **`config` must run under bash, not dash.** The upstream `config`
   script uses `test "$name" == "x64"` on line 17, which dash rejects
   ("unexpected operator"); under `sh` (dash) the x64 branch is
   silently skipped and the sparse library falls back to the 32-bit
   `Makefile.default`. Run `bash ./config x64`.
2. **Modern GCC needs `-fcommon`.** GCC 10+ defaults to
   `-fno-common`, but this 1990s code has tentative definitions of
   `timestuff` and `fp` in several translation units via headers, so
   the link fails with "multiple definition of `timestuff`". The
   isolated tree carries a one-line build adaptation
   (`CFLAGS = -O -DFOUR -m64 -fcommon` in `src/fasthenry/Makefile`);
   solver sources are untouched. Compilation otherwise succeeds under
   GCC 13.3.0 with warnings only (2653 warnings, almost all `-Wformat`
   `%d` vs `long` in `mulGlobal.h` debug macros).

Two runtime notes:

3. **A bare `fasthenry` with no arguments hangs** (it waits on
   stdin); it is never used as a probe. The doctor probe tries
   `--version`, `-v`, `--help`, `-h` in order, all of which return
   promptly with exit 0; the adapter version probe uses `-h`.
4. **The impedance matrix lives in `Zc.mat`, not on stdout.**
   `fasthenry bar.inp` writes `Zc.mat` in the working directory; that
   file is the parsed evidence, mirroring the pre-existing
   `runners.parse_fasthenry_inductance` contract.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-fasthenry/{src,install,tmp}`,
Ubuntu 24.04.5 LTS x86_64, Python 3.12.3; full command list in
`docs/integrations/plugins/014-fasthenry2.json`, step record in
`docs/progress/evidence/2026-12-03-010330/fasthenry-install.json`):

- Pinned source archive (sha256 verified, see the manifest):
  FastHenry2 master commit `363e43ed...`, archive sha256
  `b9d1fdb48a958940ad6f28cd9f8ecb32df301ab0eb1c6d50bec5b23b9575ef03`.
- `bash ./config x64`; `make fasthenry` (exit 0; warnings only, see
  note 2 above). Only the `fasthenry` solver target is built; `zbuf`
  and `misc` are not built (out of scope). Upstream defines no install
  rule, so the built binary is copied into the install prefix by hand.
- Installed binary `install/bin/fasthenry` (sha256
  `bcd646263ac24d6e724ac6f3c11101be1fb42d5bf8e0d80884e53505d7a7e299`).
- `fasthenry -h` stdout line 2: `FastHenry Version 3.0.1 (28May12)`
  (exit 0). Solver stderr on a successful run is empty.

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-010330/`):

- `fasthenry_run.json`: `all_gates_pass: true`; resistance
  `0.00172414` ohm (analytic `0.001724137931034483` ohm, relative error
  `1.2e-6`); inductance `1.0217222135187479e-7` H = `102.1722214` nH
  (Grover `1.0219280371976185e-7` H, relative error `2.014e-4`);
  return code 0; runtime 0.013 s.
- Repeat determinism: the bar case was run 5 times total (initial
  probe, two repeats, and the two runs in the evidence script); every
  `Zc.mat` carries the identical impedance line (`0.00172414 +
  0.000641967j`).
- `fasthenry-reference-comparison.json`: independent stdlib-only
  re-read of the retained `bar-Zc.mat` reproduces the run-record
  resistance and inductance exactly, and recomputes the analytic
  resistance, the Grover inductance, and both relative errors from
  first principles.
- Second, independent source-anchored check: the documented
  `3d_example2.inp` example from the upstream repository
  (`examples/3d_example2.inp`, M5 line over Si substrate), whose
  expected 330 MHz impedance is recorded in
  `examples/trace.test.release` section A (`3.75027 + 3.16843j` ohm).
  Run with the same binary (`fasthenry 3d_example2.inp`, 18.7 s wall):
  `Zc.mat` reads `3.75027 + 3.16843j` — an exact match to every printed
  digit (relative differences 0.0 on both parts). The 3.0.1 build
  reproduces the documented example exactly, exercising ground planes,
  contacts, and the multipole solver path the bar probe does not.
  Inputs and stdout retained as `3d_example2.inp`,
  `ex3d.stdout.txt`, `ex3d-Zc.mat` in the same evidence directory.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review (M.I.T.
  internal-noncommercial license with the no-distribution clause
  recorded and scoped to external-binary invocation; 3.0.1, commit
  `363e43ed...`, source-archive hash verified; the catalog
  `source_hint` was wrong and is corrected here — upstream is
  `ediloren/FastHenry2`, not `FastFieldSolvers/FastHenry2`), typed
  adapter with lazy binary discovery and absent-tool honesty, isolated
  install reproduced from the manifest (including the `bash ./config
  x64` and `-fcommon` build adaptations), real single-bar execution
  with both gates passing, first-principles analytic comparison plus
  the documented `3d_example2` cross-check reproduced to every printed
  digit, independent re-read, Linux platform run with
  identical-impedance repeats. Source/license, execution, reference
  and platform records are retained in completed.json. Entry 014 covers
  only the single-bar inductance probe.
- Remaining scope: ground-plane / nonuniform-plane extraction under
  the new adapter (the `textlayout.simulation.runners.run_fasthenry`
  surface is pre-existing and keeps its own evidence; it was not
  re-executed here); multi-conductor mutual-inductance extraction;
  superconducting extraction from the WRCad branch; frequency-dependent
  (skin/proximity) filament-refinement study; FastHenry2 Windows GUI
  branch (WinMSVS); macOS and Windows adapter execution.
