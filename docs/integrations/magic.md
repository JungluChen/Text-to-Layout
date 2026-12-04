# Magic VLSI acceptance work — checklist entry 063

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the one-transistor layout+DRC+extraction+GDS
probe only.** The supported operation is a run of the pinned Magic build
(`8.3.709`, release `2026-11-27`, source commit
`6ca126a72484ac58d1a7116fe5a32ce162b9a15c`, 2026-11-26) on one fixed cell
(`magicprobe`) in the shipped `scmos` technology (style
`lambda=1.0(gen)`, so 1 lambda == 1 um here), painted in batch Tcl mode
as three rectangles — ndiff (0,0)-(20,10), poly (8,-5)-(12,15) crossing
it, metal1 (30,0)-(50,10) — then `save`, `drc check` + `drc catchup` +
`drc count total`, `extract`, and `gds write`. The produced GDS, .mag
and .ext are re-read with stdlib-only parsers and compared against the
predeclared painted geometry and the scmos tech file's derived-layer
rules: GDS total 1416 um², 0 DRC errors, 1 extracted nfet (L=4, W=10
lambda), 4 nodes. No routing, no LVS, no CIF, no GUI, and no
full-toolkit claim is covered.

## Pinned source and scope

Upstream is Magic VLSI, Open Circuit Design's Magic VLSI layout editor
— pillar 7 (physical design & signoff; the third pillar-7 item, after
#061 OpenROAD and #062 OpenLane). This item covers a genuinely
independent capability no completed item runs: it paints layout in an
editor, runs that editor's own DRC deck, extracts a transistor from
painted diffusion and poly, and writes GDS with that editor's own
binary and Tcl commands. It does not repeat any earlier probe: #031
gdsfactory *generates* GDS from Python, #033 KLayout *views and edits*
GDS, #061 OpenROAD *places* a digital netlist and writes a DEF — none
of them runs Magic's own `magic` binary, its scmos DRC rules, or its
extractor. #062 OpenLane will *drive* Magic as one of its stages; this
item covers Magic's own binary and its own Tcl commands, not a wrapper
around it.

- Canonical upstream: `https://github.com/RTimothyEdwards/magic`
  (default branch `master`, not archived, latest commit at check time
  `6ca126a72484ac58d1a7116fe5a32ce162b9a15c`, 2026-11-26 — the pinned
  commit **is** the master head, so there is no pin-vs-latest gap).
  The catalog `source_hint` for this target was
  `RTimothyEdwards/magic`, verified correct. The project home is
  `https://opencircuitdesign.com/magic/`.
- Version: **Magic `8.3.709`**, release **`2026-11-27`**, built from
  source commit **`6ca126a72484ac58d1a7116fe5a32ce162b9a15c`**
  (2026-11-26, "Corrected an issue with Euclidean-measure DRC
  rules"), from the release-tag tarball
  (`https://api.github.com/repos/RTimothyEdwards/magic/tarball/8.3.709`,
  3,969,551 bytes, sha256
  `f24fade6fbf3d1b479129f9a66a51a5716d2a9f9458e55475716efad6b050bdf`,
  verified on the downloaded bytes). `magic --version` prints
  `8.3.709`. The installed wrapper is 2,152 bytes, sha256
  `7c2f24a9247da8f1c956f6fa24bafc0b973ae2562434ee8221f27e77c035ac34`;
  the engine `lib/magic/tcl/tclmagic.so` is 8,006,024 bytes, sha256
  `b47b40b7dbb38b8bdf06b64a2fe080cb281dcc8394d0f8e7b105c4393f239131`;
  the headless stand-in `lib/magic/tcl/magicdnull` is 19,008 bytes,
  sha256 `6c298813b11a0bc013c6d7f25f3682f8a16b83e4b868cdcfe8544428e4e70534`.
- Build procedure (upstream `INSTALL` / autoconf build, adapted to an
  isolated prefix, verbatim in the manifest): the tarball is fetched
  from the GitHub API tarball endpoint — the codeload endpoint returns
  404 through this VM's proxy — and sha256-verified before extraction.
  The build is a plain autoconf build (`./configure
  --prefix=$PREFIX --disable-magic-builddate; make; make install`)
  into `$PREFIX` only (default `$HOME/.cache/textlayout-magic`):
  no apt, no sudo, no system paths, no `/tmp` (this VM's `/tmp` is a
  512 MB tmpfs). `--disable-magic-builddate` omits the build date
  from the binary, so two builds of the same commit into the same
  prefix reproduce the binaries byte-for-byte. The full X11/Tk/Cairo/
  OpenGL display stack is kept (all host libraries were already
  installed on this VM); the smoke test runs headless with
  `magic -dnull -noconsole` and needs no X server (`-dnull` selects
  the NULL graphics device; the wrapper then runs the `magicdnull`
  stand-in instead of `wish`). Host prerequisites are checked by the
  script's step 0 (curl, sha256sum, tar, gcc, make, m4, flex, bison,
  tclsh, plus tcl.h / tk.h / tclConfig.sh / tkConfig.sh); no installer
  is attempted. The install was verified end-to-end twice: a fresh
  install into a test prefix (`$HOME/.cache/textlayout-magic-test`,
  exit 0, 11,834,584 bytes) and the canonical install with the
  default prefix (exit 0, 11,834,385 bytes). The repeat build's
  binaries differ in bytes only because the longer prefix path is
  baked into them; a rebuild into the same prefix reproduces the
  canonical hashes byte-for-byte.
- License: **UC Berkeley permissive licence** — verified from the
  upstream `LICENSE` file read in full ("Permission to use, copy,
  modify, and distribute this software and its documentation for any
  purpose and without fee is hereby granted, provided that the above
  copyright notice appear in all copies", copyright Regents of the
  University of California 1985, 1990). The GitHub license field
  reports NOASSERTION — a detection failure, since the licence text
  carries no SPDX identifier; the LICENSE file governs (the #055
  Xschem precedent). This is a permissive open-source licence — no
  #056-style freeware flag is needed. Compatibility verdict for **this
  integration pattern only**, following the #014 FastHenry2 / #039
  Gmsh / #040 OpenCASCADE / #042 PSCAN2 / #043 WRspice / #060 GnuCAP
  analyses: the repository ships no Magic code; the adapter only
  writes a Tcl input, invokes the user-installed binary as a
  subprocess, and parses the GDS/.mag/.ext it writes; and the manifest
  installs the upstream release tarball from the upstream channel for
  local use only. The licence imposes no duty on this pattern (a
  subprocess boundary, no shared address space, no header inclusion,
  no distribution of Magic code); anyone who later redistributes Magic
  itself must retain the copyright notice.
  `docs/simulators/licenses.md` gains a Magic row with this item.
- The pre-existing inventory probe spec for this target was checked
  and is **incomplete** (the #037/#040/#041/#042/#044/#052/#054/#055/
  #056/#060/#061 class of error): it was a bare
  `executables=("magic",)` entry with no install note. The executables
  and env var (`TEXTLAYOUT_MAGIC`) were already correct; it is
  corrected by adding the install note naming the manifest and the
  adapter. See the probe section below.

## Relation to the repository's existing surfaces

The repository already has related surfaces, and this item touches
none of their code:

- `src/textlayout/solvers/gdsfactory_adapter.py` (#031),
  `src/textlayout/solvers/klayout_adapter.py` (#033) and
  `src/textlayout/solvers/openroad_adapter.py` (#061) — typed adapters
  for layout-adjacent tools. Magic is none of those: gdsfactory
  generates GDS from Python, KLayout views and edits GDS, OpenROAD
  places a digital netlist and writes a DEF. Magic paints layout in
  its own editor, runs its own DRC deck, extracts a transistor, and
  writes GDS — and its adapter parses GDS, .mag and .ext with
  stdlib-only parsers, not a DEF.
- There is no `src/textlayout/simulation/magic.py` and no
  `scripts/install_magic.py` detection script; the manifest
  (`docs/integrations/plugins/063-magic.json`) is the install record
  for this item.

## Five facts found during this item

1. **`drc check` is asynchronous; `drc count` alone returns
   nothing.** `drc check` returns before the checker finishes, and
   `drc count` then returns an empty string. The count is only
   observable as the printed line `Total DRC errors found: 0` after
   `drc check` + `drc catchup` + `drc count total` — the adapter
   parses that line, and the flow always runs all three commands.
2. **The GDS writer emits derived layers, not just the painted
   ones.** The scmos tech file's `calma` section derives pwell from
   ndiff bloated by 5 um and nselect from ndiff bloated by 2 um, so
   the GDS has 5 BOUNDARY elements, not 3: pwell (layer 41) 600 um²
   and nselect (layer 45) 336 um² join the painted metal1 (layer 49)
   200 um², poly (layer 46) 80 um² and ndiff (layer 43) 200 um² —
   total 1416 um². The predeclared truth must include the tech
   file's rules, not just the painted rects.
3. **The .mag file fragments the painted geometry.** Magic stores the
   painted geometry split at the transistor channel (the tile plane
   fragments overlapping paint), so the .mag re-read checks per-layer
   union areas instead of the painted rects: metal1 200,
   polysilicon 40, ndiffusion 160, ntransistor 40 um² — the
   polysilicon and ndiffusion areas are the painted rects minus the
   4×10 channel, which is stored as ntransistor. The `checkpaint`
   halo rects in the .mag are ignored.
4. **The codeload tarball endpoint is unusable from this VM.**
   `https://codeload.github.com/RTimothyEdwards/magic/tarball/refs/tags/8.3.709`
   returns 404 through this VM's proxy; the API endpoint
   `https://api.github.com/repos/RTimothyEdwards/magic/tarball/8.3.709`
   works and its bytes verify against the recorded sha256.
5. **The repeat build is byte-different only through the prefix
   path.** The canonical and repeat prefixes hold the same commit
   built with the same flags, but the repeat wrapper/engine/dnull
   hashes differ (wrapper 2,157 vs 2,152 bytes) because the install
   prefix path is baked into the binaries. A rebuild into the *same*
   prefix reproduces the canonical hashes byte-for-byte
   (`--disable-magic-builddate`). The repeat run is therefore checked
   numerically, not byte-for-byte — except the run log, which is
   byte-identical.

## Adapter

`src/textlayout/solvers/magic_adapter.py` implements the
`SolverAdapter` protocol. `prepare` writes the fixed input set
(`flow.tcl` and its typed input record `magic_smoke_input.json`);
`execute` discovers the pinned binary (`TEXTLAYOUT_MAGIC` — an
explicit path, a `PATH` name, or an install-prefix directory —
then `magic` on `PATH`, then the repository `.tools` tree and every
`$HOME/.cache/textlayout-*` directory), verifies the version with
the `--version` probe (expecting `8.3.709`), runs `[magic,
"-dnull", "-noconsole", "-T", "scmos", "flow.tcl"]` through the
shared `run_subprocess` helper (stdout/stderr retained; the GDS,
.mag and .ext it writes are the parse inputs), parses all three
with stdlib only (GDS: record-walk with the GDSII 8-byte real
decoder; .mag: line-based, per-layer union areas by coordinate
compression; .ext: line-based device/node parse — strict: 1000
dbu/um, the 5 expected boundaries with exact layer/rect pairs, the
expected fet and nodes, the expected .mag union areas), and writes
the run record (`magic_run.json`). Missing binary returns
`SKIPPED_SOLVER_ABSENT`, never a fake pass. The assessment
(`assess_magic_run`) recomputes the total GDS area from the recorded
per-layer values with `math.fsum` and every gate from the recorded
quantities against the predeclared probe truth, so a tampered layer
area, gate flag, or fet width assesses as failed. Verification
itself is routed through the shared evidence contract
(`textlayout.evidence.contract.QuantityEvidence`): `verify()`
promotes a run to `PHYSICS_VERIFIED` only when the contract
accepts a record carrying a finite extracted total GDS area, an
in-tolerance target comparison, and existing non-empty solver
output on disk — a hand-built result carrying only
`all_gates_pass: true`, or a run whose GDS output was deleted
afterwards, does not verify. `execute()` also removes any stale
stdout/stderr, .mag, .ext, GDS, and run record before launching, so
a re-run never re-promotes the previous run's output; resolves the
output directory and the executable to absolute paths without
resolving symlinks (the #056 lesson) before launching (a relative
output directory, a bare `magic` name on `PATH`, or an
install-prefix directory all resolve correctly); and hashes the
resolved executable path plus the engine files under its prefix
(wrapper, `magicdnull`, `tclmagic.so`).

## Execute and inspect

Primary run (2026-12-04, Linux, isolated install): exit code 0,
runtime 0.23 s, GDS 438 bytes, sha256
`d075be37ab120868d4d24de537b3dfe8391af2434b5d1bbe3f51b4d2bd40b9e3`,
stdout 1,856 bytes, sha256
`2d6d006a2a3cadd30742470392af1f7c3954ab4671581ef02b77a9547c3cd595`,
stderr 46 bytes (the `run_subprocess` "no stderr output" marker),
.mag 278 bytes, .ext 521 bytes. DRC: `Total DRC errors found: 0`
in the run log. GDS: exactly 5 BOUNDARY elements at 1000 dbu/um —
metal1 (layer 49) 200 um², poly (layer 46) 80 um², ndiff (layer 43)
200 um², pwell (layer 41) 600 um², nselect (layer 45) 336 um² —
total 1416 um², top-cell bbox (-5,-5)-(50,15) um, UNITS (1e-3 m
user, 1e-9 m dbu). Extraction: exactly 1 device, an nfet with L=4
lambda and W=10 lambda, 4 nodes, gate node `a_8_n5#`,
source/drain `a_0_0#`/`a_12_0#`, substrate `Gnd!`. .mag union
areas: metal1 200, polysilicon 40, ndiffusion 160, ntransistor 40
um². All 7 gates pass (DRC 0; GDS 5 expected boundaries; GDS
areas match predeclared at 1e-9 rel; GDS bbox exact; GDS units
1 nm at 1e-9 rel; extraction is 1 nfet 4×10; .mag repaint
matches). A repeat run from the repeat-prefix binary reproduces
every number; the GDS/.mag/.ext files differ only by their
timestamps, and the run log is byte-identical. The retained
GDS/.mag/.ext were independently re-read from disk (fresh
standalone parsers, 23 checks, all pass) and agree with the run
record and with the painted truth within the gates.

Two comparisons were made, and their status is stated explicitly.
**Predeclared painted truth plus the tech file's derived-layer
rules:** the GDS areas, bbox, units, fet geometry and .mag union
areas are first principles from the painted rects plus the scmos
`calma` section (pwell = ndiff bloated by 5 um, nselect = ndiff
bloated by 2 um), at the stated tolerances. **Magic's own DRC
summary and a non-vacuous control:** the 0-error count is compared
against Magic's own log line, and the gate is proved non-vacuous by
a control run (two metal1 rects 1 um apart, which the scmos deck
flags with exactly 1 error against its 3 um metal1 spacing rule).
There is no second-engine cross-check: no other completed item
paints layout, runs a DRC deck, or extracts a transistor, so there
is nothing independent to cross against; the independent GDS/.mag/
.ext re-read is the second measurement.

## Probe

`textlayout doctor` before install: `MISSING` ("not located on
PATH, .tools, or $HOME/.cache/textlayout-*"), reproduced through
the shared probe machinery under a neutralized environment (no
`magic` on `PATH`, no `TEXTLAYOUT_MAGIC`, clean cache roots:
discovery returns `None`, version `None`, available `False`).
After install: `FOUND` (executable
`/home/hatch/.cache/textlayout-magic/bin/magic`; the probe's
`version` field is `None` by design — it records a version only
for importable Python modules, and Magic is an external binary;
the pinned version is read from the binary's `--version` probe by
the adapter's `magic_version()` / `magic_available()`). The probe
spec was checked against the real install (executables and env var
correct; install note missing) and corrected. Verified in
`docs/progress/evidence/2026-12-04-055954/magic-probe.json`.

## Acceptance record and remaining scope

- Scope: one-transistor layout+DRC+extraction+GDS probe only, pinned
  Magic `8.3.709` (release `2026-11-27`, commit
  `6ca126a72484ac58d1a7116fe5a32ce162b9a15c`, tarball 3,969,551
  bytes, sha256
  `f24fade6fbf3d1b479129f9a66a51a5716d2a9f9458e55475716efad6b050bdf`,
  UC Berkeley permissive licence) built from source into an isolated
  prefix (`$HOME/.cache/textlayout-magic`, autoconf build, no system
  install) run headless (`magic -dnull -noconsole -T scmos`) on the
  fixed `magicprobe` cell (ndiff (0,0)-(20,10), poly (8,-5)-(12,15),
  metal1 (30,0)-(50,10), scmos lambda=1.0(gen)) through `save` / `drc
  check` + `drc catchup` + `drc count total` / `extract` / `gds
  write`; GDS re-read independently: 5 boundaries, total 1416 um²
  (metal1 200, poly 80, ndiff 200, pwell 600, nselect 336), bbox
  (-5,-5)-(50,15) um, units 1e-3 m / 1e-9 m dbu, 0 DRC errors
  (control: 1 error on a 1 um metal1 gap), 1 nfet L=4 W=10 lambda,
  4 nodes, .mag union areas metal1 200 / polysilicon 40 /
  ndiffusion 160 / ntransistor 40 um²; all 7 gates pass; repeat run
  reproduces every number (files differ only by timestamps); no
  routing, LVS, CIF, GUI, or full-toolkit claim. On Linux (Ubuntu
  24.04.5 LTS, kernel 7.0.0-44-generic, x86_64, 4 CPUs, system
  Python 3.12.3; isolated install under
  `$HOME/.cache/textlayout-magic`, repeat install into a second
  prefix with the same commit).
- Evidence: `docs/progress/evidence/2026-12-04-055954/`
  (`magic_run.json`, `magic_run_repeat.json`,
  `magic-reference-comparison.json`, `magic-platform-run.json`,
  `magic-probe.json`, `magic-install.json`,
  `magic-independent-reread.json`, `magic-drc-control.json`,
  `magic_smoke_input.json`, `magic_smoke_case.json`, `flow.tcl`,
  `install_magic.sh`, `install_magic.log`,
  `install_magic_repeat.log`, `magic.stdout.txt`,
  `magic_repeat.stdout.txt`, `magic.stderr.txt`,
  `magic_repeat.stderr.txt`, `magicprobe.mag`, `magicprobe.ext`,
  `magicprobe.gds`, `magicprobe_repeat.mag`,
  `magicprobe_repeat.ext`, `magicprobe_repeat.gds`).
- Remaining scope:
  - Routing, LVS, and CIF output through the adapter (only layout,
    DRC, extraction, and GDS are covered)
  - The Magic GUI (batch Tcl mode only here)
  - Other technology files / PDKs (only the shipped scmos tech is
    covered)
  - Upgrade to a newer upstream build (the pinned commit is the
    master head at check time; no gap)
  - Windows adapter execution (no upstream build verified)
  - macOS adapter execution (no upstream build verified)
  - A CI job that installs Magic from the manifest so the live test
    executes in CI (it currently skips in every CI job, which
    installs from the lockfile)
