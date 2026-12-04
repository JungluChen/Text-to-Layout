# OpenROAD acceptance work — checklist entry 061

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the two-buffer floorplan+placement probe only.**
The supported operation is a run of the pinned OpenROAD build
(`2.0-17598-ga008522d8`, release `2024-12-14`, source commit
`a008522d88b669ac4c985609533cf5a3d2649222`) on one fixed design: a
two-buffer chain (`BUF_X1 u1 (.A(a),.Y(n1))`, `BUF_X1 u2
(.A(n1),.Y(y))`, module `top(a,y)`) in a 200×200 um die with a
180×180 um core, through `read_lef` / `read_verilog` /
`link_design` / `initialize_floorplan` / `make_tracks` /
`place_pins` / `global_placement` / `detailed_placement` /
`check_placement` / `write_def`. The placed DEF is re-read with a
stdlib-only parser and compared against the predeclared floorplan
geometry and against OpenROAD's own log numbers: die 40,000 um²,
core 32,400 um², 2 cells, 40 um² cell area, utilization
0.12345679%, per-net HPWL a 18.25 / n1 2.5 / y 16.25 um, total
37.0 um exactly matching the log's legalized HPWL 37.0 u. No
routing, no CTS, no timing-driven placement, no DRC/LVS, no GDS,
no GUI, and no full-toolkit claim is covered.

## Pinned source and scope

Upstream is OpenROAD, the OpenROAD Project's RTL-to-GDS digital
place-and-route application — pillar 7 (digital PnR / EDA flow
tools; the first pillar-7 item, ahead of #062 OpenLane, #063 Magic
VLSI, #064 Netgen, #065 ALIGN, #066 SiliconCompiler). This item
covers a genuinely independent capability no completed item runs:
a digital floorplan+placement flow driven by OpenROAD's own
`openroad` binary and its own Tcl commands, producing a placed
DEF that is re-read independently. It does not repeat any earlier
probe: no earlier item floorplans, pin-places, globally places,
or legalizes a design, and no earlier item writes or parses a
DEF.

- Canonical upstream: `https://github.com/The-OpenROAD-Project/OpenROAD`
  (default branch `master`, not archived, latest commit at check
  time `62ce4062a9052e0d31578f286d50c0681c4348b3`, 2026-12-04
  04:23 UTC). The catalog `source_hint` for this target was
  `The-OpenROAD-Project/OpenROAD`, verified correct. The project
  home is `https://theopenroadproject.org/`.
- Version: **prebuilt binary `2.0-17598-ga008522d8`**, release
  **`2024-12-14`**, built from source commit
  **`a008522d88b669ac4c985609533cf5a3d2649222`** (2024-12-11,
  "Merge pull request #6336 … rsz: add report_dont_* commands"),
  from the Precision Innovations release channel
  (`https://github.com/Precision-Innovations/OpenROAD/releases/download/2024-12-14/openroad_2.0-17598-ga008522d8_amd64-ubuntu-22.04.deb`,
  56,971,996 bytes, sha256
  `40ed178396b0276a5d5dfbbe695c9de9aac9088157a6655be02b39a0cef07207`,
  verified on the downloaded bytes). `openroad -version` prints
  `v2.0-17598-ga008522d8 ` (trailing space; the adapter and the
  install script strip whitespace). The installed binary is
  83,704,232 bytes, sha256
  `93fe61454a52b927602fd6c798c4402214c19e80e7d614636345f0f427ea2f46`.
  There **is a pin-vs-latest gap**, stated honestly: the .deb is
  built from a December 2024 commit while upstream master has
  moved on (latest commit above). Newer prebuilt builds exist
  only via OpenROAD VaultLink
  (`https://vaultlink.precisioninno.com/`, latest shown
  2026-12-04: `26Q2-1164-g08f67ee5ec`, Ubuntu 24.04 .deb,
  60.84 MB), whose download links are JS-gated with no stable
  direct URL exposed, and via a Bazel source build from current
  master — both out of scope for this item. Older
  Precision-Innovations GitHub releases are the last
  GitHub-hosted .debs (2024-12-14 is the newest; the `26Q1`
  release note says "Releases have been moved"). The upgrade
  path is recorded in remaining scope.
- Build procedure (upstream `docs/user/Build.md`, adapted to an
  isolated prefix, verbatim in the manifest): the upstream docs
  say CMake was removed 2026-11-01 and **Bazel is the only
  supported build system**; the recommended obtain methods in
  order are prebuilt binaries, Docker, Bazel source build.
  Docker is unavailable on this VM (no `docker` binary;
  containers cannot start in this unprivileged user namespace
  per prior findings), and a Bazel source build of OpenROAD
  (Yosys, OpenSTA and the rest of the toolkit) is out of scope
  for this item, so the pinned prebuilt .deb is used. The
  install script (`install_openroad.sh`) downloads the .deb
  plus nine pinned Ubuntu 22.04 (jammy) runtime .debs with
  sha256 verification (skip-if-present-and-matching),
  extracts everything with `dpkg-deb -x` into `$PREFIX`
  (default `$HOME/.cache/textlayout-openroad`), checks `ldd`
  clean and `-version`, and writes marker files
  (`.textlayout-openroad-version` /
  `.textlayout-openroad-commit`). No apt, no sudo, no system
  paths, no `/tmp` (this VM's `/tmp` is a 512 MB tmpfs — it
  filled to 100% during an apt attempt; a full noble
  `apt-get update` into a user-local lists dir ran >8 min
  without finishing, while a minimal jammy update with
  `Acquire::Languages=none` finished in 10 s — but the final
  script needs no apt at all). The install was verified
  end-to-end twice: a fresh install into a test prefix
  (`$HOME/.cache/textlayout-openroad-test`, exit 0, 314 MB)
  and an idempotent re-run (all "have … (sha256 ok)"), then
  the canonical install with the default prefix (exit 0).
  Both prefixes have the identical binary sha256 above; the
  canonical prefix is 321,941,558 bytes.
- The .deb is Ubuntu 22.04/jammy-built; on this Ubuntu 24.04
  VM ten SONAMEs were missing after extraction (six first,
  then four more from Qt5's closure). All nine are supplied
  as pinned jammy .debs extracted into the prefix only
  (verified: direct pool URLs from `archive.ubuntu.com` give
  byte-identical files to `apt-get download` from the jammy
  index): `libpython3.10_3.10.4-3` (`220139c6…`),
  `libqt5charts5_5.15.3-1` (`98623383…`),
  `libqt5core5a_5.15.3+dfsg-2` (`0ad0aa30…`),
  `libqt5gui5_5.15.3+dfsg-2` (`714eea4c…`),
  `libqt5widgets5_5.15.3+dfsg-2` (`b4c8a9a6…`),
  `tcl-tclreadline_2.3.8-1` (`7f8f3cb3…`),
  `libmd4c0_0.4.8-1` (`a4b590a9…`),
  `libdouble-conversion3_3.1.7-4` (`541e10ca…`, pool path
  `universe/d/double-conversion/`, not `main/`),
  `libicu70_70.1-2` (`58a154f6…`). System already provides
  libtcl8.6, libz, libgomp, libstdc++, libc. The binary's
  RUNPATH is absolute `/opt/or-tools/lib64:/opt/or-tools/lib`
  (a build-machine path that does not exist here); the
  adapter sets `LD_LIBRARY_PATH` around subprocess calls and
  restores it after (the xschem precedent — `run_subprocess`
  takes no `env`).
- License: **BSD-3-Clause** — verified from the upstream
  `LICENSE` file read in full; the GitHub license field
  agrees. This is OSI open source — no #056-style freeware
  flag is needed. Compatibility verdict for **this
  integration pattern only**, following the #014 FastHenry2 /
  #039 Gmsh / #040 OpenCASCADE / #042 PSCAN2 / #043 WRspice /
  #060 GnuCAP analyses: the repository ships no OpenROAD
  code; the adapter only writes a LEF/Verilog/Tcl input set,
  invokes the user-installed binary as a subprocess, and
  parses the DEF it writes; and the manifest installs the
  upstream prebuilt binary from the upstream channel for
  local use only. BSD-3-Clause imposes no duty on this
  pattern (a subprocess boundary, no shared address space,
  no header inclusion, no distribution of OpenROAD code);
  anyone who later redistributes OpenROAD itself must retain
  the copyright notice and the licence text.
  `docs/simulators/licenses.md` gains an OpenROAD row with
  this item.
- The pre-existing inventory probe spec for this target was
  checked and is **incomplete** (the #037/#040/#041/#042/
  #044/#052/#054/#055/#056/#060 class of error): it was a
  bare `executables=("openroad",)` entry with no install
  note. The executables and env var
  (`TEXTLAYOUT_OPENROAD`) were already correct; it is
  corrected by adding the install note naming the manifest
  and the adapter. See the probe section below.

## Relation to the repository's existing surfaces

The repository already has related surfaces, and this item
touches none of their code:

- `src/textlayout/solvers/gnucap_adapter.py` (#060),
  `src/textlayout/solvers/ngspice_adapter.py` (#051),
  `src/textlayout/solvers/xyce_adapter.py` (#052),
  `src/textlayout/solvers/wrspice_adapter.py` (#043),
  `src/textlayout/solvers/spice_opus_adapter.py` (#056),
  `src/textlayout/solvers/ahkab_adapter.py` (#057) and
  `src/textlayout/solvers/pycircuit_adapter.py` (#058) — typed
  adapters for circuit simulators. OpenROAD is not a circuit
  simulator: it is a digital place-and-route application, the
  first pillar-7 item, and its adapter drives a Tcl PnR flow
  and parses a DEF, not a netlist or a stdout table of
  voltages.
- There is no `src/textlayout/simulation/openroad.py` and no
  `scripts/install_openroad.py` detection script; the manifest
  (`docs/integrations/plugins/061-openroad.json`) is the
  install record for this item.

## Five facts found during this item

1. **`write_gds` does not exist in the pinned binary.**
   `write_gds` returns `invalid command name "write_gds"`.
   GDS output is therefore out of scope for this item and is
   recorded in remaining scope (newer upstream builds do
   have it; the pinned 2024 build predates its inclusion in
   the prebuilt binary).
2. **`place_pins` needs tracks first, and the layers must
   match the layer directions.** `place_pins` fails without
   a prior `make_tracks` (a Tcl proc in
   `openroad/ifp/src/InitFloorplan.tcl`), and `-hor_layers`
   / `-ver_layers` must name layers whose LEF directions are
   HORIZONTAL / VERTICAL respectively (`metal1` HORIZONTAL,
   `metal2` VERTICAL here).
3. **The LEF MACRO must contain a `SITE core;` statement.**
   Without it `master->getSite()` is null: an IFP-0052
   warning at floorplan time, then a DPL-0036
   detailed-placement failure on every instance. With the
   SITE statement the flow legalizes cleanly.
4. **`MANUFACTURINGGRID` must come after `END UNITS`, and
   `NAMESCASESENSITIVE` is obsolete.** A `MANUFACTURINGGRID`
   before `UNITS` is a LEF error (LEFPARS-1505);
   `NAMESCASESENSITIVE` in LEF 5.6+ is a warning only and
   was removed from the fixture.
5. **OpenROAD's own log numbers use different definitions
   and must not be conflated.** The detailed-placement report
   says "legalized HPWL 37.0 u" — that is the total HPWL
   recomputed from the DEF pin geometry (37.0 um exactly),
   and it is the gated reference. The pre-legalization HPWL
   (37.9 u) is recorded, not gated. The pin-placement report
   says "I/O nets HPWL: 204.00 um" under a different
   definition — observed only, not a gate. The
   global-placement "Util: 0.123 %" agrees with the
   DEF-recomputed 0.12345679% to its printed precision (gate
   tolerance 5e-4 percentage points). DPL displacement
   (total 9.3 u, avg 4.7 u, max 6.0 u) is observed, not
   gated.

## Adapter

`src/textlayout/solvers/openroad_adapter.py` implements the
`SolverAdapter` protocol. `prepare` writes the fixed input set
(`tech.lef`, `cells.lef`, `top.v`, `flow.tcl`) and its typed
input record (`openroad_smoke_input.json`); `execute`
discovers the pinned binary (`TEXTLAYOUT_OPENROAD` — an
explicit path or an install-prefix directory — then `openroad`
on `PATH`, then the repository `.tools` tree and every
`$HOME/.cache/textlayout-*` directory, including the
`usr/bin/openroad` layout of the isolated install), verifies
the version with the `-version` probe (expecting
`2.0-17598-ga008522d8`, whitespace-stripped), runs
`[openroad, "-exit", "-no_init", "-no_splash", "flow.tcl"]`
through the shared `run_subprocess` helper (stdout/stderr
retained; the DEF it writes is the parse input), parses the
DEF with stdlib only (strict: 1000 dbu/um, die and row span
present, every component `PLACED` with the known master and
orientation `N`, every top-level pin with a `PORT` rect and a
`PLACED` position, every net endpoint resolving to a known
instance pin or top-level pin), and writes the run record
(`openroad_run.json`). Missing binary returns
`SKIPPED_SOLVER_ABSENT`, never a fake pass. The assessment
(`assess_openroad_run`) recomputes the total HPWL from the
recorded per-net values with `math.fsum` and every gate from
the recorded quantities against the predeclared floorplan
truth, so a tampered HPWL total, log HPWL, die area, gate
entry, or gate flag assesses as failed. Verification itself
is routed through the shared evidence contract
(`textlayout.evidence.contract.QuantityEvidence`): `verify()`
promotes a run to `PHYSICS_VERIFIED` only when the contract
accepts a record carrying a finite extracted total HPWL, an
in-tolerance target comparison, and existing non-empty solver
output on disk — a hand-built result carrying only
`all_gates_pass: true`, or a run whose DEF output was deleted
afterwards, does not verify. `execute()` also removes any
stale stdout/stderr, DEF, and run record before launching, so
a re-run never re-promotes the previous run's output;
resolves the output directory and the executable to absolute
paths without resolving symlinks (the #056 lesson) before
launching (a relative output directory, a bare `openroad`
name on `PATH`, or an install-prefix directory all resolve
correctly); and hashes the resolved executable path.

## Execute and inspect

Primary run (2026-12-04, Linux, isolated install): exit code
0, DEF 1,910 bytes, sha256
`6e47d7fe29f77b91d0b538b100f55f106809470383a6447507c8532c9f491cd5`,
stdout 3,230 bytes, sha256
`069d8eadc32474bde0ee836b6290b18579f02ff82e19b900ecae4a4b5813ea48`,
stderr 46 bytes (the `run_subprocess` "no stderr output"
marker). Die area 40,000 um² (DIEAREA (0 0) (200000 200000));
core area 32,400 um² (18 ROWs spanning (10000,10000)–
(190000,190000)); components 2; rows 18; nets 3; pins 2; cell
area 40 um²; utilization 0.0012345679012345679 (0.12345679%).
Placements: u1 at (101000, 10000) N, u2 at (99000, 10000) N
(adjacent, no overlap, inside core). Pins: a PLACED
(98000, 500), y PLACED (102000, 500) on metal2. HPWL from DEF
pin geometry: net a 18.25 um, n1 2.5 um, y 16.25 um, total
37.0 um — exactly equals OpenROAD's own log "legalized HPWL
37.0 u" (pre-legalization HPWL 37.9 u, recorded not gated).
Log "Util: 0.123 %" agrees with 0.12345679% to printed
precision. DPL displacement: total 9.3 u, avg 4.7 u, max 6.0 u
(observed, not gated). All 7 gates pass (die 40000 exact;
core 32400 exact; 2 components placed inside core, no
overlap; counts rows 18 / nets 3 / pins 2; cell area 40
exact; total HPWL equals log legalized HPWL at 1e-9 rel and
within (0, 720] um; utilization equals 40/32400 at 1e-9 rel
and log Util within 5e-4 percentage points). A repeat run
from the repeat-prefix binary reproduces the numbers
exactly; the DEF and the log are byte-identical across the
canonical and repeat runs. The retained DEF was
independently re-read from disk (fresh standalone parsers,
14 checks, all pass) and agrees with the run record and with
the floorplan truth within the gates.

Two comparisons were made, and their status is stated
explicitly. **Predeclared floorplan truth:** the die/core
areas, counts, cell area, and utilization are the
predeclared geometry (`initialize_floorplan -die_area "0 0
200 200" -core_area "10 10 190 190"`, 18 rows × 180 sites,
2 cells × (2.0 × 10.0 um)); they are first principles, not
an upstream file. **OpenROAD's own log:** the total HPWL
and the utilization are compared against the numbers
OpenROAD itself prints in the run log (legalized HPWL
37.0 u, Util 0.123 %), at the stated tolerances. There is no
second-engine cross-check: no other completed item runs a
digital PnR flow, so there is nothing independent to cross
against; the independent DEF re-read is the second
measurement.

## Probe

`textlayout doctor` before install: `MISSING` ("not located
on PATH, .tools, or $HOME/.cache/textlayout-*"), reproduced
live with a clean HOME and minimal PATH. After install:
`FOUND` (executable
`/home/hatch/.cache/textlayout-openroad/usr/bin/openroad`;
the probe's `version` field is `None` by design — it records
a version only for importable Python modules, and OpenROAD
is an external binary; the pinned version is read from the
binary's `-version` probe by the adapter's
`openroad_version()` / `openroad_available()`). The probe
spec was checked against the real install (executables and
env var correct; install note missing) and corrected.
Verified in
`docs/progress/evidence/2026-12-04-050320/openroad-probe.json`.

## Acceptance record and remaining scope

- Scope: two-buffer floorplan+placement probe only, pinned
  OpenROAD `2.0-17598-ga008522d8` (release `2024-12-14`,
  commit `a008522d88b669ac4c985609533cf5a3d2649222`,
  .deb 56,971,996 bytes, sha256
  `40ed178396b0276a5d5dfbbe695c9de9aac9088157a6655be02b39a0cef07207`,
  BSD-3-Clause) installed isolated under
  `$HOME/.cache/textlayout-openroad` (deb extraction + 9
  pinned jammy runtime debs, no system install) run on the
  two-buffer chain in a 200×200 um die / 180×180 um core
  through read_lef/read_verilog/link_design/
  initialize_floorplan/make_tracks/place_pins/
  global_placement/detailed_placement/check_placement/
  write_def; DEF re-read independently: die 40000 um², core
  32400 um², 2 cells, 40 um², utilization 0.12345679%,
  per-net HPWL a 18.25 / n1 2.5 / y 16.25 um, total 37.0 um
  exactly matching the log's legalized HPWL 37.0 u; all 7
  gates pass; repeat run byte-identical DEF and log; no
  routing, CTS, timing, DRC/LVS, GDS, GUI, or full-toolkit
  claim. On Linux (Ubuntu 24.04.5 LTS, kernel
  7.0.0-44-generic, x86_64, 4 CPUs, system Python 3.12.3;
  isolated install under
  `$HOME/.cache/textlayout-openroad`, repeat install into a
  second prefix with the same binary sha256).
- Evidence: `docs/progress/evidence/2026-12-04-050320/`
  (`openroad_run.json`, `openroad_run_repeat.json`,
  `openroad-reference-comparison.json`,
  `openroad-platform-run.json`, `openroad-probe.json`,
  `openroad-install.json`, `openroad_smoke_input.json`,
  `openroad_smoke_case.json`,
  `openroad-independent-reread.json`, `tech.lef`,
  `cells.lef`, `top.v`, `flow.tcl`, `install_openroad.sh`,
  `install_openroad.log`, `install_openroad_repeat.log`,
  `openroad.stdout.txt`, `openroad_repeat.stdout.txt`,
  `openroad.stderr.txt`, `openroad_repeat.stderr.txt`,
  `out.def`, `out_repeat.def`).
- Remaining scope:
  - GDS output (`write_gds` is absent from the pinned
    binary; newer upstream builds have it)
  - Routing, CTS, and timing-driven placement through the
    adapter (only floorplan, pin placement, global placement
    and legalization are covered)
  - DRC/LVS through the adapter (only `check_placement` is
    covered)
  - The OpenROAD GUI (batch Tcl flow only here)
  - Upgrade to a newer upstream build (VaultLink 26Q2
    prebuilt binary or a Bazel source build from current
    master; the pinned build is from a December 2024 commit)
  - Windows adapter execution (no upstream build verified)
  - macOS adapter execution (no upstream build verified)
  - A CI job that installs OpenROAD from the manifest so the
    live test executes in CI (it currently skips in every CI
    job, which installs from the lockfile)
