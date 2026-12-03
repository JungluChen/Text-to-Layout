# WRspice acceptance work — checklist entry 043

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the single-JJ RSJ transient probe only.**
The supported operation is a run of the pinned WRspice 4.3.24
Linux build (built from the pinned XicTools source) on one fixed
netlist: a single overdamped Josephson junction (RSJ,
`.model jjmod jj(level=1 rtype=0 icrit=100u rn=5 r0=500 cap=0
cpic=0 vg=2.8m)`, `Ic = 100 uA`, `R = 5 ohm` realised through
the model's `vshunt` shunt, `C = 0`), DC-biased at `200 uA`,
simulated for `500 ps` on a uniform `0.05 ps` grid with
`.tran ... uic`; the node voltage `v(1)` and the node phase
`v(101)` are recorded per step, and the settled `100–500 ps`
window is compared against the first-principles RSJ truth
(mean voltage `<V> = R*sqrt(I^2 - Ic^2) = 866.0254037844386 uV`,
voltage swing `[500 uV, 1500 uV]`, and the flux-quantum
pulse-area identity `∫V dt = (Phi0/2*pi)*Delta_phi`, CODATA-2018
exact `Phi0 = 2.067833848e-15 Wb`). No SFQ logic cell, no JTL,
no SQUID, no noise source, no parameter sweep, no margins /
optimisation, no AC / noise / `.op` analysis, no GUI, and no
full-toolkit claim is covered.

## Pinned source and scope

Upstream is WRspice, the Whiteley Research SPICE simulator,
part of the XicTools suite — the catalog `source_hint`
(`wrcad.com`), confirmed — pillar 5 (Superconducting
Electronics & RSFQ SPICE Engines). WRspice is a Berkeley
SPICE3 descendant written in C, with a built-in Josephson
junction device (`b` element, `.model ... jj(level=1)` = the
internal RSJ model; `level=2` = Verilog-A; `level=3` =
microscopic) and upstream JJ examples in
`wrspice/examples/JJexamples/` (`jjiv.cir`, `jjdc.cir`,
`jjcntr.cir`, …). It is therefore an independent upstream
project in its own right — not JoSIM (checklist #041, a C++
transient SPICE with its own engine), not PSCAN2 (#042, a
Python-module transient simulator), and not JSIM (#046,
a separate item): this adapter drives WRspice's own transient
engine — the isolated binary runs one fixed netlist in batch
mode (`wrspice -b`), and the adapter parses the ASCII raw file
it writes back with stdlib only. The exact numbers are the
point: the RSJ mean voltage is 866.0254 uV, the voltage swings
between 500 uV and 1500 uV, and each `2*pi` phase slip carries
exactly one flux quantum.

- Canonical upstream: `https://github.com/wrcad/xictools`
  (default branch `master`, tip at review `c1244c23a99118843db48
  cee9860218befe98753`, 2026-11-22) and `http://wrcad.com`
  (distribution site). The upstream README (§3.2) says
  packages are not kept up to date and only Windows may have
  current ones; the `wrcad.com/ftp/pub/` listing checked
  2026-12-03 carries only old sources (`jj.va`, `jjmodel.c`,
  JSIM, …) — **there is no prebuilt Linux WRspice
  distribution**, so the install form chosen is **build from
  pinned source**, recorded here as the reason.
- Version: **WRspice 4.3.24**, pinned to XicTools tag
  `xt-4.3.24` (tag object
  `73a8f594e7895aff6772c957c7bc84ba3dca327b`, 2026-11-09) →
  commit `8591744a22359b14d7b7bcb015aa625f4fef43bc`
  ("@RELEASE wrspice-4.3.24@ @RELEASE xic-4.3.15@"). The
  codeload tarball for that commit is 112,205,607 bytes,
  sha256 `b71cf8d9dbf1b2f206cbf1a8114519cf66f3365e093331ea7410
  909a028c669c`. There is **no pin-vs-latest gap**: `xt-4.3.24`
  is the upstream latest tag; the master tip is newer but
  untagged, so the release tag is pinned. The installed binary
  reports `WRspice circuit simulation system, release 4.3.24,
  build 120326-095058` (plus `Loading KLU fast sparse matrix
  solver...`).
- Build procedure (upstream README §3.5 + `Makefile.sample`,
  verbatim in the manifest): copy `Makefile.sample` →
  `Makefile`, set `PREFIX`, `ITOPOK=yes` (allows `make
  install` to the prefix), no graphics toolkit (WRspice
  command-line only; Xic and mozy are not built at all),
  `make config` (autoconf + configure in `xt_base`, then
  `make depend`), `make all`, `make install` → installs under
  `$PREFIX/xictools`. `SUBDIRS` is narrowed to `xt_base adms
  KLU vl wrspice` (the WRspice dependency closure). KLU is
  **required** despite being listed optional: `wrspice/src/
  sparse/Makefile.in` unconditionally defines `USE_KLU` and
  needs the unpacked SuiteSparse headers (`KLU/AMD/Include`,
  `KLU/KLU/Include`, …); KLU bundles
  `SuiteSparse-4.4.6.tar.gz` in-tree (no download). `vl` is
  required (wrspice links `../vl/libvlog.a`). The install
  prefix is `$HOME/.cache/textlayout-wrspice` (32 MB
  installed); the installed entry is the upstream-provided
  wrapper script `xictools/bin/wrspice` (1,850 bytes, sha256
  `f0f347a49eeaaf1902b541e8d62d7f155374723cf8ce96bd4902e4c86
  0611c25`) that execs `wrspice.current/bin/wrspice` (the
  real binary, 7,822,408 bytes installed / 25,756,536 bytes
  in the build tree, sha256 `baa007a21939025bcc63015dd55ac12
  abbc9a3bd3f901c0a750f1214deb0b319`). The install was repeated
  into a second prefix
  (`$HOME/.cache/textlayout-wrspice-repeat`) from the same
  script; both give the same tarball sha, the same
  wrapper-script hash (`f0f347a4…`) and `klu_wr.so` hash
  (`a3d598fe…`), and the same version 4.3.24. The real binary
  differs in sha256 between the two builds (primary
  `baa007a2…`, repeat `32330a46…`; same size 7,822,408 bytes,
  different Build IDs — the build embeds a build timestamp
  and is not bit-reproducible across prefixes), but the
  repeat binary produces bit-identical simulation numbers
  (same mean 865.7691743902657 uV, same gates).
- Two minimal build patches to the pristine pinned tree,
  recorded here and kept as patch files in the evidence
  package (`patches/001-klu-btf-case.patch`,
  `patches/002-nogui-savefonts-stub.patch`):
  1. `KLU/Makefile.in` line 176: `BTF/Lib/libbtf.a: BTF/LIB`
     → `BTF/Lib/libbtf.a: BTF/Lib` (upstream typo; on a
     case-sensitive filesystem make cannot satisfy the
     `BTF/LIB` prerequisite, so the KLU plugin never built).
  2. `wrspice/src/cp/commands.cc`: `CommandTab::com_savefonts`
     was missing from the existing upstream `#ifndef
     WITH_GRFXTK` no-GUI stub block (it is defined only in
     `src/gtkwrs/gtktoolb.cc` and `src/qtwrs/qttoolb.cc`), so
     a no-GUI build failed to link (the only undefined
     symbol). An empty stub was added in the existing block,
     matching the four neighbouring stubs; the GUI
     implementations return immediately in batch mode or
     without a display.
- Host build prerequisites (installed with the user's
  passwordless sudo; generic toolchain/dev packages, NOT the
  tool itself — WRspice itself is never installed into system
  paths): autoconf 2.71-3, automake 1:1.16.5-1.3ubuntu1,
  flex 2.6.4-8.2build1, bison 2:3.8.2+dfsg-1ubuntu0.24.04.1,
  libgsl-dev 2.7.1+dfsg-6ubuntu2, libncurses-dev
  6.4+20240113-1ubuntu2.2, libjpeg-dev 8c-2ubuntu11. Each was
  verified needed by an actual build failure (flex/bison:
  `vl` regenerates `verilog_lex.cc`; GSL: `wrspice/mmjco/
  mmjco.h` includes `gsl/gsl_math.h`; ncurses: `wrspice/src/
  misc/ttyio.cc` includes `curses.h` and the link needs
  `libncurses.so`; libjpeg: the link needs `libjpeg.so`).
  `libtiff-dev` is intentionally NOT installed: it is blocked
  on this VM by a held `libzstd1` pin (`libzstd-dev` depends
  on `libzstd1 (= 1.5.5+dfsg2-2build1.1)` but
  `1.5.5+dfsg2-2build1.1+hatch2` is to be installed) and is
  only needed for Xic image support, not the WRspice CLI.
  These `-dev` packages are system packages and revert on a
  VM restart (the VM's `/etc` is ephemeral); the WRspice
  install itself is fully isolated under
  `$HOME/.cache/textlayout-wrspice`. `/tmp` on this VM is a
  512 MB tmpfs and was full during the build, so the build
  sets `TMPDIR=$PREFIX/tmp` throughout.
- License: **Apache-2.0** — verified from the pinned source,
  not assumed. The WRspice Reference Manual rel. 4.3.22
  (2025-02-09) states "WRspice, and the entire XicTools
  suite... is provided as open-source under the Apache-2.0
  license, as much as applicable per individual tools, some of
  which are GNU-licensed"; the repo top-level `README`
  (revised 2024-06-18) says the same and notes the help
  viewer (mozy) is GNU-tainted; `license/LICENSE-2.0.txt` +
  `license/README` + the per-file header ("released under the
  Apache License, Version 2.0... compliance with inherited
  licenses... specified in a sub-header if applicable") agree.
  GitHub's API reports `license: null` for the repo (there is
  no root `LICENSE` file — the licence lives in the
  `license/` directory), so the API field alone would have
  missed it. Compatibility verdict for **this integration
  pattern only**, following the #014 FastHenry2 analysis (the
  repository ships no upstream code and never links it; the
  adapter invokes a user-installed external program) and the
  #039 Gmsh / #040 OpenCASCADE / #042 PSCAN2 analyses: the
  repository ships no WRspice code; the adapter only writes a
  netlist, invokes the user-installed binary as a subprocess,
  and parses the ASCII raw file it writes back; and the
  manifest builds the upstream source from the upstream
  repository for local use only. Apache-2.0 imposes no duty
  on this pattern (a subprocess boundary, no shared address
  space, no header inclusion, no distribution of WRspice
  code); anyone who later redistributes WRspice itself must
  retain the copyright notice and the licence text. Two
  components are called out because they change the picture
  if the build ever widens: the KLU plugin
  (`SuiteSparse 4.4.6`, LGPL per `AMD/README.txt`) is loaded
  at runtime via `dlopen` (`wrspice/src/sparse/kluif.cc`,
  `klu_wr.so`, 367,160 bytes, sha256 `a3d598fe3e864969edd4ba
  17760d4111608baedc55d45124583b95940b3e99be`) and is optional
  at run time — WRspice runs without it; and mozy (GNU code)
  is excluded from this build entirely.
- Two corrections to the record are made here, in the same
  spirit as #035 (which found the brief's Gdspy license
  wrong), #039 (which found the brief's Gmsh upstream path
  and license wrong), and #040 (which found the brief's
  "LGPL" unqualified). First, the dispatch brief's source
  hint `wrcad.com` is correct as far as it goes — it is the
  distribution site — but the canonical source is the
  GitHub repository `github.com/wrcad/xictools`, which the
  brief did not name. Second, `docs/simulators/licenses.md`
  line 11 records WRspice as "GPL-3.0 source
  (github.com/wrcad/xictools)": that is wrong as a blanket
  statement — the suite is Apache-2.0 with some GNU-licensed
  components — and is corrected by this item to "Apache-2.0
  (suite; some components GNU-licensed, e.g. the mozy help
  viewer, which this build excludes; KLU plugin LGPL
  SuiteSparse, loaded at runtime via dlopen)".
- The pre-existing inventory probe spec for this target was
  checked and is **correct** (no #037/#040/#041/#042 class
  of error): executables `("wrspice", "wrspice.exe")`, env
  var `TEXTLAYOUT_WRSPICE`, kind `executable` — the binary
  is named `wrspice`, and the install provides it at
  `$PREFIX/xictools/bin/wrspice`. No `inventory.py` change
  was needed. See the probe section below.

## Relation to the repository's existing Josephson and WRspice surfaces

The repository already has three related surfaces, and this
item touches none of their code:

- `src/textlayout/simulation/wrspice.py` — an older
  WRspice surface: an IDC passive-LC transient check
  (`WRspiceAdapter(CircuitSimulatorAdapter)`, name
  `"WRspice"`), deck generation for a passive LC circuit
  plus a JJ-*ready* template, ASCII rawfile parsing, and a
  resonance check. Its JJ deck (`.model JMODEL jj(level=1)
  icrit=2.0e-6 cap=5.0e-14`, `BJ1 JNODE 0 JMODEL`) is a
  "syntax/readiness template, not a parametric-gain
  experiment" by its own docstring — it never runs a gated
  JJ transient. The new typed adapter
  (`src/textlayout/solvers/wrspice_adapter.py`,
  `WRspiceAdapter` satisfying `SolverAdapter`) is
  complementary, not a duplicate: it runs the pinned binary
  on a fixed single-JJ RSJ probe and gates the result against
  the RSJ truth and the flux-quantum identity. The two
  `WRspiceAdapter` classes live in different modules
  (`textlayout.simulation.wrspice` vs
  `textlayout.solvers.wrspice_adapter`) and share no code;
  the JJ element/model syntax is consistent between them
  (`B`-element + `jj(level=1)`), while the new probe adds the
  phase node, `rtype=0`, and the `vshunt` compensation
  needed for the exact-RSJ case (see below). The older
  surface's tests live in
  `tests/textlayout_suite/test_wrspice_adapter.py`; the new
  adapter's tests are in
  `tests/textlayout_suite/test_wrspice_solver_adapter.py`
  because that filename was already taken.
- `src/textlayout/solvers/josim_adapter.py` (#041) and
  `src/textlayout/solvers/pscan2_adapter.py` (#042) — typed
  adapters for the JoSIM C++ transient SPICE and the PSCAN2
  Python-module transient simulator. WRspice is a third,
  separate transient engine. The same single-JJ circuit was
  run under all three as a cross-check (see below); that
  comparison is a cross-check only, not a source.
- `src/textlayout/solvers/josephsoncircuits.py` — a
  process-isolated JosephsonCircuits.jl adapter for
  harmonic-balance S-parameter work (JPA/JTWPA), a
  frequency-domain tool, not a transient SPICE.
- `scripts/install_wrspice.py` — detection plus manual
  install instructions only ("binaries are distributed by
  wrcad.com; automatic download is not attempted"). The
  manifest's install command does not contradict it: it
  downloads no binary, it builds from the upstream source
  repository, which that script itself names as the
  alternative ("or build from
  https://github.com/wrcad/xictools").

## Five facts found during this item

1. **`rtype=0` means no quasiparticle conductance in
   WRspice — the opposite of JoSIM.** In WRspice's `jj_iv`
   (`wrspice/devlib/jj/jjload.cc`), rtype=1 is the piecewise
   quasiparticle model, rtype=2 smooth, rtype=3 polynomial,
   rtype=4 control, and **rtype=0 (or any non-1..4) falls
   through to `js_gqt = 0`** — no quasiparticle conductance.
   JoSIM's RTYPE=0 is ohmic. Do not conflate them: the probe
   uses rtype=0 deliberately, so the only ohmic path is the
   external shunt (see fact 2).
2. **The shunt must be compensated for the model's own
   conductance.** The external shunt is `gshunt =
   JJcriti/JJvshunt - JJgqp` (`jjset.cc:701`), where `JJgqp =
   JJg0 = gfac/r0`; in transient, the device conductance is
   the `jj_iv` gqt plus the separately-loaded `gshunt`. With
   `r0=500`, `g0 = 2 mS`, so the naive `vshunt = Ic*R =
   500 uV` would leave 2 mS uncompensated — a 1%
   resistance error. The probe sets `vshunt =
   Ic/(1/R + g0) = 495.04950495049505 uV`, which makes the
   total ohmic conductance exactly `0.2 S` (`R = 5 ohm`).
   With area=1, `gfac=1` regardless of `gmu`; `cap=0` +
   `cpic=0` gives exactly `JJcap = 0` (`CPICmin = 0.0`);
   default temperature `4.2 K` gives `JJtcf = 1.0` exactly;
   `ics=100u` with model `icrit=100u` gives area 1, so
   `JJcriti = 100 uA` exactly (`jjset.cc:633`). `rn=5` is
   documented intent (unused for rtype=0). `r0` is
   range-checked to `[VmMin/Ic, VmMax/Ic] = [80, 1000] ohm`
   for `Ic = 100 uA`; `vshunt` must be `<=` model `vg`
   (default ~2.6 mV; set 2.8 mV).
3. **A JJ biased above Ic at t=0 needs `.tran ... uic`.**
   The DCOP warning in `jjload.cc` says a JJ biased above
   Ic at t=0 can fail the first step after a DCOP — the
   probe uses `.tran 0.05p 500p 0 0.05p uic`, and the first
   100 ps are discarded as the switch-on transient. The
   first raw row (t=0) carries phase 0.00448 rad, not
   exactly 0 — a first-step artifact, irrelevant because the
   analysis window starts at 100 ps.
4. **The mean voltage is the trapezoid time-average, not
   the plain sample mean.** `analyse_trace` integrates with
   the trapezoid rule (`math.fsum`) and divides by the
   window duration. The plain arithmetic mean of the 8,001
   settled samples differs by 1.6e-5 relative through
   endpoint weighting (865.7833 uV vs 865.7692 uV) — well
   inside the 1% gate, but the two definitions are not
   interchangeable, so the independent re-read recomputes
   the trapezoid mean the same way.
5. **`wrspice --version` warns and still succeeds.** The
   version probe prints `Warning: unrecognized option
   --version` on stderr but exits 0 with the banner on
   stdout (`WRspice circuit simulation system, release
   4.3.24, build 120326-095058`); the adapter matches
   `release (\d+\.\d+\.\d+)` over stdout+stderr. The
   installed wrapper script sources `./.xtrc` or
   `$HOME/.xtrc` if present; the adapter runs with cwd = a
   fresh output directory, so no stray `.xtrc` is picked up.

## Adapter

`src/textlayout/solvers/wrspice_adapter.py` implements the
`SolverAdapter` protocol. `prepare` writes the fixed netlist
(`WRspiceProbe.cir`) and its typed input record
(`wrspice_smoke_input.json`); `execute` discovers the pinned
binary (`TEXTLAYOUT_WRSPICE` — an explicit path or an
install-prefix directory — then `wrspice` on `PATH`, then
the repository `.tools` tree and every
`$HOME/.cache/textlayout-*` directory, including the
`*/xictools/bin/wrspice` layout of the isolated install),
verifies the version with the `--version` probe (expecting
`4.3.24`), runs `[wrspice, "-b", netlist]` through the shared
`run_subprocess` helper (stdout/stderr retained), parses the
ASCII raw file with stdlib only (strict header, variable
list `time, v(1), v(101)`, strictly increasing time,
non-finite rejection), and writes the run record
(`wrspice_run.json`). Missing binary returns
`SKIPPED_SOLVER_ABSENT`, never a fake pass. The assessment
(`assess_wrspice_run`) recomputes every relative error and
every gate from the recorded quantities against the
predeclared RSJ truth, so a tampered flag, gate entry, or
relative error assesses as failed — including the
`phase_monotonic` flag, which cannot be recomputed from the
record alone (the record stores only `Delta_phi`, not the
phase series) and is therefore required to be true as well.
Verification itself is routed through the shared evidence
contract (`textlayout.evidence.contract.QuantityEvidence`):
`verify()` promotes a run to `PHYSICS_VERIFIED` only when
the contract accepts a record carrying a finite extracted
mean voltage, an in-tolerance target comparison, and
existing non-empty solver output on disk — a hand-built
result carrying only `all_gates_pass: true`, or a run whose
raw output was deleted afterwards, does not verify (Codex
review on PR #71). `execute()` also removes any stale raw
file and run record before launching, so a re-run never
re-promotes the previous run's trace; resolves the output
directory, the netlist path, and the executable to absolute
paths before launching (a relative output directory, a bare
`wrspice` name on `PATH`, or an install-prefix directory
all resolve correctly); and hashes the resolved executable
path.

## Execute and inspect

Primary run (2026-12-03, Linux, isolated install): exit code
0, 0.125 s, 10,001 samples on the uniform 0.05 ps grid
(first `t = 0`, last `t = 500 ps`), raw 739,162 bytes,
sha256 `4ca61c55794243af18c7a0dee476be00a72cfb1928f90c8bf24c
885ba6b054b5`. Settled 100–500 ps window (8,001 samples):
mean voltage 865.7692 uV (RSJ 866.0254 uV, relative error
2.959e-04), voltage integral 3.463076697561567e-13 V*s
against `(Phi0/2*pi)*Delta_phi = 3.4630762710849707e-13 V*s`
(relative error 1.231e-07, `Delta_phi = 1052.2678098711226
rad`, 167.474 periods), sampled extrema 500.1409 uV /
1498.7474 uV (relative errors 2.817e-04 / 8.351e-04),
phase monotonic in the window. All 7 gates pass at the 1%
threshold (~34x above the observed mean-voltage error,
~8000x above the observed pulse-area error). A repeat run
in a fresh output dir reproduces the numbers exactly (same
mean 865.7691743902657 uV); the raw file is byte-identical
when the two runs fall in the same second and otherwise
differs only in the `Date:` header line. The retained raw
was independently re-read from disk (fresh standalone
parser, 24 checks, all pass) and agrees with the run record
exactly and with the RSJ truth within the gates.

Secondary check (same install, same day): RC low-pass AC,
`R = 1k`, `C = 159.15494309189535n` (`fc = 1000 Hz`
exactly), 51 points 10 Hz–1 MHz: `|Vout|` at exactly
1000 Hz = 0.7071067811865471 vs `1/sqrt(2)`, relative error
-4.710e-16.

Two comparisons were made, and their status is stated
explicitly. **Upstream source comparison:** the RSJ analytic
truth above (mean, swing, pulse-area identity) is the source
of truth; it is first-principles, not an upstream file.
**JoSIM / PSCAN2 cross-checks (not sources):** the same
single-JJ circuit under JoSIM #041 gives a mean of 866.0521
uV (WRspice differs by 3.27e-04 relative) and under PSCAN2
#042 gives 865.9488 uV (differs by 2.07e-04 relative). This
agrees with three engines simulating the same physics, and
is recorded as a cross-check only.

## Probe

`textlayout doctor` before install: `MISSING` ("not located
on PATH, .tools, or $HOME/.cache/textlayout-*"), reproduced
live with a clean HOME and minimal PATH. After install:
`FOUND` ("executable
/home/hatch/.cache/textlayout-wrspice/xictools/bin/wrspice",
version 4.3.24 from the `--version` probe). The inventory
probe's `version` field is `None` by design for this target
(it records a version only for importable Python modules,
and WRspice is an external binary); the pinned version is
read from the binary's `--version` probe by the adapter's
`wrspice_version()` / `wrspice_available()`. The probe spec
was verified correct against the real install (see above);
no correction was needed. Verified in
`docs/progress/evidence/2026-12-03-181845/wrspice-probe.json`.

## Acceptance record and remaining scope

- Scope: single-JJ RSJ transient probe only, pinned XicTools
  tag xt-4.3.24 (WRspice 4.3.24, commit
  8591744a22359b14d7b7bcb015aa625f4fef43bc, codeload tarball
  112,205,607 bytes sha256
  b71cf8d9dbf1b2f206cbf1a8114519cf66f3365e093331ea7410909a028c
  669c, Apache-2.0; upstream latest tag xt-4.3.24, no
  pin-vs-latest gap; master tip c1244c23a99118843db48cee9860
  218befe98753 is newer but untagged), built from source
  into an isolated prefix (no prebuilt Linux binary exists),
  run on a single overdamped Josephson junction (RSJ,
  level=1 rtype=0, Ic 100 uA, R 5 ohm via vshunt-compensated
  shunt, C = 0), DC-biased at 200 uA, .tran 0.05p 500p uic,
  10,001 samples on the uniform 0.05 ps grid (raw 739,162
  bytes, sha256
  4ca61c55794243af18c7a0dee476be00a72cfb1928f90c8bf24c885ba6b05
  4b5); settled 100-500 ps window (8,001 samples): mean
  voltage 865.7692 uV against the RSJ truth 866.0254 uV
  (relative error 2.959e-04), voltage integral
  3.463076697561567e-13 V*s against the flux-quantum
  pulse-area identity (Phi0/2*pi)*Delta_phi =
  3.4630762710849707e-13 V*s (relative error 1.231e-07,
  Delta_phi 1052.2678 rad), sampled extrema 500.1409 uV /
  1498.7474 uV (relative errors 2.817e-04 / 8.351e-04); all
  7 gates pass at 1%; repeat run reproduces the numbers
  exactly; RC low-pass AC check |Vout| at 1 kHz =
  0.7071067812 vs 1/sqrt(2) (relative error 4.710e-16);
  JoSIM cross-check within 3.27e-04, PSCAN2 cross-check
  within 2.07e-04; no SFQ logic cell, JTL, SQUID, noise,
  sweep, GUI, or full-toolkit claim. On Linux (Ubuntu
  24.04.5 LTS, kernel 7.0.0-44-generic, x86_64, AMD EPYC
  9D64, 4 CPUs, system Python 3.12.3; isolated install under
  `$HOME/.cache/textlayout-wrspice`, repeat install into a
  second prefix with the same tarball sha, wrapper and
  `klu_wr.so` hashes, and version — the real binary differs
  in sha256 across builds but gives identical simulation
  numbers).
- Evidence: `docs/progress/evidence/2026-12-03-181845/`
  (`wrspice_run.json`, `wrspice_run_repeat.json`,
  `wrspice-reference-comparison.json`,
  `wrspice-platform-run.json`, `wrspice-probe.json`,
  `wrspice-install.json`, `wrspice_smoke_input.json`,
  `wrspice_smoke_case.json`,
  `wrspice-independent-reread.json`,
  `wrspice-rc-ac-check.json`, `WRspiceProbe.cir`,
  `WRspiceProbe.raw`, `WRspiceProbe-repeat.cir`,
  `WRspiceProbe-repeat.raw`, `rc.cir`, `rc.raw`,
  `wrspice.stdout.txt`, `wrspice.stderr.txt`,
  `patches/001-klu-btf-case.patch`,
  `patches/002-nogui-savefonts-stub.patch`).
- Remaining scope:
  - An SFQ logic cell through the adapter (e.g. an upstream
    JJexamples counter/JTL, with the output pulse area
    checked against Phi0)
  - A SQUID / DC-SFQ converter case through the adapter
  - Noise sources, parameter sweeps, and margins through
    the adapter
  - AC / noise / `.op` analyses through the adapter (only
    `.tran` is covered)
  - The Xic GUI and the mozy help viewer (not built; GUI
    toolkits excluded)
  - Windows adapter execution (`wrspice.exe`; upstream
    Windows packages exist but were not verified)
  - macOS adapter execution (no upstream build verified)
  - A CI job that installs WRspice from the manifest so the
    live test executes in CI (it currently skips in every CI
    job, which installs from the lockfile)
