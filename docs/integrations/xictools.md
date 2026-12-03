# XicTools (Xic) acceptance work — checklist entry 044

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the Xic batch-mode geometry probe only.**
The supported operation is a run of the pinned Xic 4.3.15 Linux
build (built from the pinned XicTools source with the Qt5 graphics
toolkit, run headless through the Qt offscreen platform plugin) on
one fixed native script: two rectangles and one triangle are drawn
on the current layer with known micron coordinates into the
batch-mode default cell, that cell is renamed to `XicProbe`, and
the cell is saved as GDSII. The GDSII file is re-read with a strict
stdlib parser and the boundary vertices (raw database-unit
integers) and shoelace areas are compared against the predeclared
probe truth (Box A `(0, 0)-(10, 5)` um, area exactly `50 um^2`;
Box B `(20, 0)-(23, 7)` um, area exactly `21 um^2`; triangle
`(40, 0), (46, 0), (43, 4)` um, area exactly `12 um^2`; total
exactly `83 um^2`; exactly 3 boundaries, all on one GDS
layer/datatype, in one structure named `XicProbe`). No DRC, no
extraction, no schematic, no PCell, no server mode, no GUI, and no
full-toolkit claim is covered.

## Pinned source and scope

Upstream is XicTools, the Whiteley Research CAD suite — the catalog
`source_hint` (`wrcad.com`), confirmed — pillar 5 (Superconducting
Electronics & RSFQ SPICE Engines). Xic is the suite's graphical
layout editor, a hierarchical mask layout editor with batch-mode
DRC, arbitrary-angle polygon support, and GDSII/CIF/OASIS/CGX
import and export. It is therefore an independent upstream program
in its own right — not KLayout (checklist #033), not gdspy (#035),
not gdsfactory (#031): this adapter drives Xic's own batch-mode
engine — the isolated binary runs one fixed native script in batch
mode (`xic -B<script>`), and the adapter parses the GDSII file it
writes back with stdlib only. The exact numbers are the point: the
two rectangles and the triangle come back with exactly the vertices
that were drawn and exactly the areas that plane geometry predicts.

- Canonical upstream: `https://github.com/wrcad/xictools`
  (default branch `master`, tip at review `c1244c23a99118843db48
  cee9860218befe98753`, 2026-11-22) and `http://wrcad.com`
  (distribution site). The upstream README (§3.2) says packages
  are not kept up to date and only Windows may have current ones;
  the `wrcad.com/ftp/pub/` listing carries only old sources —
  **there is no prebuilt Linux Xic distribution**, so the install
  form chosen is **build from pinned source**, recorded here as
  the reason.
- Version: **Xic 4.3.15**, pinned to XicTools tag `xt-4.3.24`
  (tag object `73a8f594e7895aff6772c957c7bc84ba3dca327b`,
  2026-11-09) → commit
  `8591744a22359b14d7b7bcb015aa625f4fef43bc` ("@RELEASE
  wrspice-4.3.24@ @RELEASE xic-4.3.15@"). The codeload tarball
  for that commit is 112,205,607 bytes, sha256
  `b71cf8d9dbf1b2f206cbf1a8114519cf66f3365e093331ea7410909a028c
  669c` (same tarball as #043 — same upstream, same tag). There
  is **no pin-vs-latest gap**: `xt-4.3.24` is the upstream
  latest tag; the master tip is newer but untagged, so the
  release tag is pinned. The installed binary reports
  `xic --v` → `4.3.15 LinuxUbuntu24 x86_64` (exit 0),
  `xic --vv` → `xic-4-3-15`, `xic --vb` → the build date
  (`Thu Dec 3 12:15:12 UTC 2026` for the isolated install).
  There is no `--version` flag: it is unrecognized, prints the
  startup banner, and exits 1.
- Build procedure (upstream README §3.3 + `Makefile.sample`,
  verbatim in the manifest): copy `Makefile.sample` →
  `Makefile`, set `PREFIX`, `ITOPOK=yes` (allows `make
  install` to the prefix), **Qt5 graphics toolkit**
  (`GFXLOC = --enable-qt5=/usr/lib/qt5`; `qtbase5-dev`
  5.15.13), and only the Xic dependency closure is built
  (`SUBDIRS = xt_base mrouter xic`). `make config` (autoconf +
  configure in `xt_base`, then `make depend`), `make -C xt_base`,
  serial `make -C mrouter`, `make -j2 all`, `make install` →
  installs under `$PREFIX/xictools`. Build notes (all verified
  on this VM, 2026-12-03):
  - **No-GUI build is broken at this tag.** Without a GUI
    toolkit the binary links but dies at startup: `main()` calls
    `XM()->InitializeMenus()` unconditionally and `MenuMain` is
    only ever instantiated by the GUI-toolkit classes, so batch
    mode dies with `Singleton class MenuMain used before
    instantiated.` (exit 1, no GDS). The `Makefile.sample`
    comment "Xic can be used in server-mode only" describes
    intent, not behaviour at this tag. A toolkit is therefore
    required even for batch mode.
  - **GTK2 is blocked on this VM.** `libgtk2.0-dev` needs
    `libtiff-dev`, which needs `libzstd-dev`, which needs
    `libzstd1 = 1.5.5+dfsg2-2build1.1` exactly, but the cell
    holds `libzstd1 1.5.5+dfsg2-2build1.1+hatch2` ("held broken
    packages"). Downgrading the held system library was not
    attempted (unknown Hatch dependency; out of scope).
  - **Qt5 chosen.** `qtbase5-dev` resolves cleanly (its chain
    needs no libtiff-dev). The installed binary is the Qt5
    build; `make install` leaves a GUI-dispatch wrapper at
    `$PREFIX/xictools/bin/xic` that defaults to `grpref=GTK2`,
    so the build copies the Qt5 binary over the wrapper (the
    wrapper is retained as `xic.current/bin/xic.sh`).
  - **Two source patches** (in the manifest and in the
    evidence `patches/`), both minimal and upstream-shaped:
    `001-qt-nulldev-qapplication.patch` — batch mode runs with
    screen device NULLdev, so no QApplication exists, but
    `QTpkg::Initialize` constructs QWidget subclasses
    (`QTltab`, `QTedit`) and Qt aborts with `Must construct a
    QApplication before a QWidget`; the patch creates a minimal
    never-shown QApplication first. `002-qtedit-null-viewport.patch`
    — the NULL-device `QTedit` is built with `nogr=true`, so its
    `gd_viewport` is never created and the batch prompt path
    dereferences null (`QTedit::win_width` segfault); the patch
    returns the default 600×400 window size when the viewport
    is null.
  - **mrouter is not parallel-safe and not link-order-free.**
    `-j4`/`-j2` races were observed (bison `def.tab.cpp` race,
    `libdef.a`/`libdefzlib.a` install races), so mrouter is
    built serially — but only AFTER xt_base, because mrouter's
    link step archives into `xt_base/lib/*.a`: a fresh-tree
    repeat install failed with `ar: ../lib/miscutil.a: No such
    file or directory` when serial mrouter ran first (the
    main-prefix build had survived that ordering only because
    an earlier `-j4` run had already built xt_base before the
    VM rebooted mid-build at 11:43 UTC, which also reverted
    #043's apt-installed `-dev` packages). The script order is
    now `make -C xt_base`, serial `make -C mrouter`,
    `make -j2 all`.
  - **Headless display.** With `QT_QPA_PLATFORM=offscreen`
    the batch run needs no X server at all (exit 0, GDS
    written); `xvfb-run` also works. The adapter prepends
    `env QT_QPA_PLATFORM=offscreen` on POSIX when neither
    `DISPLAY` nor `QT_QPA_PLATFORM` is set. Normal (GUI) mode
    works under `xvfb-run` (app loop alive, killed by the 15 s
    timeout, exit 124).
  - The `.configured` flag trap: the top-level `config` target
    is guarded by `.configured`, so a changed `GFXLOC` silently
    does not take effect on re-runs; the script removes the
    flag before `make config`.
  - The build is not bit-reproducible: the binary embeds a
    build code/date (`--vb`), so rebuilds differ in sha. The
    isolated install's binary is 12,807,976 bytes, sha256
    `6307e5e654d945c2e3279ee46edee6c6940256b14d6bb2364479c046ae78618e`
    (`--vb` Thu Dec 3 12:15:12 UTC 2026). A repeat install from
    the same script into a second prefix
    (`$HOME/.cache/textlayout-xictools-repeat`) succeeded with
    identical geometry numbers and a different binary sha
    (see `xictools-install.json`).
- License: **Apache-2.0** — verified from the pinned source,
  not assumed. The upstream README (revised 2024-06-18) states
  the XicTools software is released under Apache-2.0, and the
  `license/` directory contains `LICENSE-2.0.txt`, `README`,
  `header`, and `newhdr`. Caveats recorded from the same
  README: mozy is derived from GNU-licensed code ("only this
  program code is derived from GNU-licensed code. Commercial
  users may wish to build the XicTools without the mozy
  package"), so the help viewer is GNU-tainted; mrouter is
  derived from Tim Edwards' Qrouter. **This build excludes
  mozy entirely**, so the GNU-tainted help viewer is not
  installed. GitHub's API reports `license: null` for the repo
  (there is no root `LICENSE` file — the licence lives in the
  `license/` directory), so the API field alone would have
  missed it.
  Compatibility verdict for **this integration pattern only**,
  following the #014 FastHenry2 analysis (the repository ships
  no upstream code and never links it; the adapter invokes a
  user-installed external program) and the #043 WRspice
  analysis: the repository ships no Xic code; the adapter only
  writes a native script, invokes the user-installed binary as
  a subprocess, and parses the GDSII file it writes back; and
  the manifest builds the upstream source from the upstream
  repository for local use only. Apache-2.0 imposes no duty on
  this pattern (a subprocess boundary, no shared address space,
  no header inclusion, no distribution of Xic code); anyone who
  later redistributes Xic itself must retain the copyright
  notice and the licence text.
- The pre-existing inventory probe spec for this target was
  checked and is **wrong** (a #037/#040/#041/#042 class of
  error): it read `executables=("xic", "wrspice")` with no env
  var — the `wrspice` entry is #043's binary, so doctor would
  have reported #044 FOUND on a machine with WRspice installed
  but no Xic. Corrected to `executables=("xic", "xic.exe")`,
  env var `TEXTLAYOUT_XIC`, kind `executable` — the binary is
  named `xic`, and the install provides it at
  `$PREFIX/xictools/bin/xic`. See the probe section below.

## Relation to #043 WRspice (scope boundary)

#043 and #044 share one upstream repository and one pinned tag,
but they cover disjoint programs and disjoint adapter surfaces,
and neither re-reports the other's results:

- #043 (WRspice): the SPICE simulator. Built with `SUBDIRS =
  xt_base adms KLU vl wrspice` — Xic and mozy were not built at
  all. Its adapter runs a single-JJ RSJ transient netlist
  (`wrspice -b`) and gates a voltage trace against RSJ theory.
  Its remaining scope explicitly lists "The Xic GUI and the mozy
  help viewer (not built; GUI toolkits excluded)".
- #044 (XicTools/Xic): the layout editor. Built with `SUBDIRS =
  xt_base mrouter xic` — WRspice, adms, KLU and vl are not
  built. Its adapter runs a native layout script in batch mode
  (`xic -B<script>`) and gates GDSII geometry against plane
  geometry. WRspice is not executed anywhere in this adapter,
  and no #043 number appears as a #044 result.
- The shared pinned source (same commit, same tarball, same
  sha256) is a property of the upstream monorepo, not a scope
  overlap: the two items build disjoint subsets of it.
- #044 is therefore **not** a duplicate of #043, and the
  checklist keeps both entries. (If a future item ever covered
  only "the XicTools suite as a whole" with no new program, that
  would be the duplicate to delete — this item is not it.)

## Relation to the repository's existing layout surfaces

The repository already has layout-related surfaces, and this item
touches none of their code:

- `src/textlayout/solvers/klayout_adapter.py` (#033), `gdspy_adapter.py`
  (#035), `gdsfactory_adapter.py` (#031) — typed adapters for
  other layout tools. Xic is a fourth, separate layout engine:
  its batch script language, its native cell database, and its
  GDSII writer are its own. The probe geometry (two rectangles
  plus a triangle) is deliberately simple so that the comparison
  is against plane geometry, not against another tool's output.
- `src/textlayout/solvers/wrspice_adapter.py` (#043) — see the
  scope boundary above.
- `scripts/install_wrspice.py` — detection plus manual install
  instructions for WRspice only; it does not cover Xic. The
  manifest's install command builds Xic from the upstream
  source repository, which that script itself names as the
  alternative for WRspice ("or build from
  https://github.com/wrcad/xictools").

## Facts found during this item

- **Script API, verified against the pinned source**
  (`xic/src/edit/funcs_geom2.cc`, `funcs_misc1.cc`,
  `funcs_misc3.cc`, `funcs_cvrt.cc`, `save.cc`).
  `Box(left, bottom, right, top)` creates a box on the current
  layer (microns in physical mode) and returns 1.0;
  `Polygon(nverts, array)` takes a closed polygon;
  `CreateCell(name)` creates a cell **from the selection
  queue** and does NOT make it current, so geometry drawn
  after it still lands in the default cell — it must not be
  used to open a blank cell. The probe therefore draws first
  into the default cell, then `RenameCell("noname",
  "XicProbe")` (verified: `CurCellName()` goes from `"noname"`
  to `"XicProbe"`, `RenameCell` returns 1), then
  `Save("gds XicProbe.gds")`. The `Save()` cellname argument
  is ignored by the script `Save()` (`Unexpected argument
  "XicProbe" ignored`), so it is not used.
  `VersionString()` returns e.g. `"4.3.15"`;
  `GetCurLayer()` returns the current layer name.
- **GDSII output, observed.** One structure named `XicProbe`;
  GDS version 7; UNITS `(0.001, 1e-9)`; LIBNAME `XicTools.db`;
  2048 bytes (records end at offset 308, rest zero padding to
  a 2048-byte block). The current layer is **CWN**, GDS layer
  **42**, datatype **0** (from the shipped default tech file
  `xic/startup/xic_tech.c4s1`, SeeQC S1 process: `PhysLayer
  CWN`, `StreamIn 42, 0-255`). Boundary order in the file is
  **[Box B, Box A, triangle]** (not creation order); the
  adapter matches by vertex set, order-independent. Areas are
  exactly 50/21/12/83 µm² (relative error 0.0, float noise
  ~1e-15; gates at 1e-9). UNITS semantics: Xic writes the
  second value as metres per **database** unit (1e-9 m = 1 nm
  per db unit), not the standard metres per user unit —
  verified in `fio_gds_write.cc` (`dbl_copy(uunit);
  dbl_copy(munit)` with `munit=1e-6/CDphysResolution`) and
  `fio_gds_read.cc` (expects `in_munit == 1e-9`) — so db units
  per metre is 1/UNITS[1] = 1e9, not the raw 1e-9. The adapter
  computes it that way.
- **Version probe.** Upstream has no `--version` flag
  (`xic/bin/xic.cc`, `sCmdLine::process_args`): `--version`
  is unrecognized, prints the banner, exits 1. The real probes
  are `xic --v` (`4.3.15 LinuxUbuntu24 x86_64`, exit 0),
  `xic --vv` (`xic-4-3-15`), `xic --vb` (build date).
- **Batch mode.** `xic -B<scriptfile>` runs the script
  without graphics and exits (manual §4.4). Server mode
  (`xic -S[port]`) and `FileTool` (`xic -F`) were not
  exercised; they are in remaining scope.
- **mrouter.** A runtime dlopen plugin (`xic/src/edit/
  mrouter_if.cc` opens `libmrouter`), not a link dependency.
  Serial build succeeded; installed plugin at
  `$PREFIX/xictools/mrouter/lib/libmrouter.so`; Xic prints
  `Loading MRouter` at startup.
- **libtiff is optional.** The configure check
  (`AC_CHECK_LIB(tiff, main)`) only sets `HAVE_LIBTIFF`;
  missing `libtiff-dev` does not fail configure. It was not
  installed (blocked by the held `libzstd1` pin, see above);
  it is only needed for Xic image support.

## Adapter

`src/textlayout/solvers/xictools_adapter.py` implements the
`SolverAdapter` protocol. `prepare` writes the fixed native
script (`XicProbe.scr`) and its typed input record
(`xictools_smoke_input.json`); `execute` discovers the pinned
binary (`TEXTLAYOUT_XIC` — an explicit path or an
install-prefix directory — then `xic` on `PATH`, then the
repository `.tools` tree and every
`$HOME/.cache/textlayout-*` directory, including the
`*/xictools/bin/xic` layout of the isolated install),
verifies the version with the `--v` probe (expecting
`4.3.15`), runs `[env, QT_QPA_PLATFORM=offscreen, xic,
"-B<script>"]` through the shared `run_subprocess` helper
(the offscreen prefix only on POSIX when no display is set;
stdout/stderr retained), parses the GDSII file with stdlib
only (strict record stream, GDS 8-byte reals for UNITS,
4-byte integers for XY, exactly one structure, exactly 3
boundaries), and writes the run record (`xictools_run.json`). Missing binary returns
`SKIPPED_SOLVER_ABSENT`, never a fake pass. The assessment
(`assess_xictools_run`) re-analyses the boundary vertex sets
recorded in the run record with the same `analyse_gds` /
`gate_results` used on the live GDSII file and recomputes every
relative error and every gate from the recorded areas against
the predeclared probe truth, so a tampered flag, gate entry, or
relative error assesses as failed. Verification itself is routed
through the shared evidence contract
(`textlayout.evidence.contract.QuantityEvidence`): `verify()`
promotes a run to `PHYSICS_VERIFIED` only when the contract
accepts a record carrying a finite extracted total area, an
in-tolerance target comparison, and existing non-empty solver
output on disk — a hand-built result carrying only
`all_gates_pass: true`, or a run whose GDSII output was deleted
afterwards, does not verify. `execute()` also removes any stale
GDSII file and run record before launching, so a re-run never
re-promotes the previous run's geometry; resolves the output
directory, the script path, and the executable to absolute
paths before launching (a relative output directory, a bare
`xic` name on `PATH`, or an install-prefix directory all
resolve correctly); and hashes the resolved executable path.

## Execute and inspect

Primary run (isolated install, `QT_QPA_PLATFORM=offscreen`,
2026-12-03 12:47 UTC): exit code 0, runtime 0.26 s. GDSII
2048 bytes, sha256
`fbda846a5c821a2b3401bbc2a1a7fe16c1c1d155c4546e1e672d25851412e3b2`,
cell `XicProbe`, 1 structure, 3 boundaries, 0 other elements,
layer 42, datatype 0, single layer, units 0.001 µm/db,
1e9 db/m, GDS version 7. Areas: Box A 50.0, Box B 21.0,
triangle 12.0, total 83.0 µm²; all four relative errors 0.0.
All 12 gates pass. The script stdout ends with
`XicProbe cell before: noname`, `XicProbe rename: 1`,
`XicProbe cell after: XicProbe`, `XicProbe version: 4.3.15`,
`XicProbe layer: CWN`.

Repeat run (same binary, fresh output directory): exit 0,
runtime 0.43 s, same areas 50/21/12/83, all 12 gates pass;
GDS sha256
`0ea8eee88468a965c5fdd66be270b7556386503ae87f3fa69d36f18ce0d90075`
(different bytes only because GDSII embeds creation
timestamps). Repeat install (second prefix, same script): binary sha differs (build embeds a date), same
geometry numbers; see `xictools-install.json`.

Independent re-read: the retained GDSII was re-read with a
second, from-scratch parser (written for the evidence, not
the adapter's code) and recomputed independently: same
version 7, units, 1 structure, 3 boundaries, same vertex
sets, total area 83.0 µm², cross-check agrees on every field
(`xictools_independent_reread.json`).

## Probe

`textlayout doctor` before install: `MISSING` ("not located
on PATH, .tools, or $HOME/.cache/textlayout-*"), reproduced
live with a clean HOME and minimal PATH. After install:
`FOUND` (`/home/hatch/.cache/textlayout-xictools/xictools/bin/xic`,
version 4.3.15 from the `--v` probe, `available: true`).
The inventory probe's `version` field is `None` by design for
this target (it records a version only for importable Python
modules, and Xic is an external binary); the pinned version
is read from the binary's `--v` probe by the adapter's
`xic_version()` / `xic_available()`. The probe spec was
verified wrong against the real install (see above) and
corrected. Verified in
`docs/progress/evidence/2026-12-03-125100/xictools-probe.json`.

## Acceptance record and remaining scope

- Scope: the pinned Xic 4.3.15 batch-mode geometry probe —
  one fixed native script drawing two rectangles and one
  triangle into the default cell, renaming it to `XicProbe`,
  and saving it as GDSII, with the GDSII file re-read and
  gated against predeclared plane geometry (areas 50/21/12/83
  µm², vertices exact to 1 database unit, 1e-9 area gates).
- Evidence: `docs/progress/evidence/2026-12-03-125100/`
  (`xictools_run.json`, `xictools_repeat_run.json`,
  `xictools_repeat_install_run.json`, `xictools-probe.json`,
  `xictools-install.json`, `xictools-platform-run.json`,
  `xictools_smoke_input.json`, `XicProbe.scr`, `XicProbe.gds`,
  `xictools_independent_reread.json`, `xictools.stdout.txt`,
  `xictools.stderr.txt`, `patches/001-qt-nulldev-qapplication.patch`,
  `patches/002-qtedit-null-viewport.patch`).
- Remaining scope:
  - DRC through the adapter (e.g. a batch DRC run on the probe
    cell with a rule deck, with the violation count checked)
  - Extraction through the adapter (e.g. capacitance/inductance
    extraction of the probe geometry via fastcap/fasthenry)
  - A PCell / parameterized-cell case through the adapter
  - Server-mode (`xic -S`) operation through the adapter
  - The Xic GUI itself (not built; GUI toolkits excluded) and
    the mozy help viewer (not built; GNU-licensed)
  - The mrouter maze router as a standalone tool or Xic plugin
    (built as a runtime plugin; not exercised)
  - fastcap / fasthenry as standalone extraction tools
    (in the upstream tree; not built)
  - Windows adapter execution (`xic.exe`; upstream Windows
    packages exist but were not verified)
  - macOS adapter execution (no upstream build verified)
  - A CI job that installs Xic from the manifest so the live
    test executes in CI (it currently skips in every CI job,
    which installs from the lockfile)
