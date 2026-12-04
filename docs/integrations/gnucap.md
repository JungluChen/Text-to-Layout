# GnuCAP acceptance work — checklist entry 060

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the series-RC low-pass probe only.**
The supported operation is a run of the pinned GnuCAP build
(`pulse_evt 2026.12.03`, develop head
`dc8103a79e73a8f9507a100f24bd807b4cb5d77e`, built from the pinned
source tarball) on one fixed netlist: a series RC low-pass
(`R = 1 kOhm`, `C = 10 nF`, `RC = 10 us`,
`fc = 1/(2*pi*R*C) = 15915.494309189533 Hz`) driven by a 1 V AC
source, swept `.ac dec 10 100 1e6` (41 points), plus the same
circuit's unit-step response (`.tran 0 50u 0.1u`, 1 ps pulse
edges) sampled on the uniform 0.1 us strobe grid. The AC transfer
function is compared against the exact `H(f) = 1/(1 + j*f/fc)`
(`|H(f)| = 1/sqrt(1+(f/fc)^2)`, `phase(f) = -atan(f/fc)`; at the
grid point nearest `fc`, `f = 15848.931924611099 Hz`, the exact
magnitude is `0.7085869683561593`) and the step response against
the exact `Vout(t) = 1 - exp(-t/(R*C))` at 10/20/30/40/50 us
(read by linear interpolation between the bracketing strobe
samples). No JJ transient, no DC sweep, no `.op`, no noise, no
distortion, no sensitivity, no Monte Carlo, no Verilog-A device
load, no plugin (`.so`) model, no GUI, and no full-toolkit claim
is covered.

## Pinned source and scope

Upstream is GnuCAP, the GNU Circuit Analysis Package — the GNU
project's own circuit simulator, started by Albert Davis in 1993
— pillar 6 (Analog / Mixed-Signal SPICE). GnuCAP is explicitly
**not** SPICE-based: it has its own simulation core, its own
netlist language, and its own interactive command language
(some device models derive from Berkeley models, and it accepts
a SPICE-compatible syntax in `--acs` mode). This item therefore
covers a genuinely independent engine, not a re-skin of ngspice
(#051), Xyce (#052), WRspice (#043), SPICE OPUS (#056), Ahkab
(#057), or PyCircuit (#058): the adapter drives GnuCAP's own
batch mode (`gnucap --acs -b`) and parses GnuCAP's own `.print`
columnar stdout tables with stdlib only. The exact numbers are
the point: the AC magnitudes agree with the exact RC transfer
function to 1.0e-8 worst relative, the phase to 5.0e-9 rad worst,
and the step response agrees with `1 - exp(-t/RC)` to 4.8e-6
worst relative.

- Canonical upstream: `https://www.gnu.org/software/gnucap/`
  (official site) and the Savannah git repository
  `https://git.savannah.gnu.org/cgit/gnucap.git`; read-only
  GitHub mirror `https://github.com/gnucap/gnucap` (default
  branch `develop`, last push 2026-12-03 at the time of this
  item). The catalog `source_hint` for this target was `null`,
  so the upstream was established by independent verification,
  not from a hint.
- Version: **develop head
  `dc8103a79e73a8f9507a100f24bd807b4cb5d77e`** (2026-12-03,
  "bm_pulse: drop ambiguous events / test noise: control,
  nexttime and traceadv"), `PATCHLEVEL` **`pulse_evt
  2026.12.03`** (from `include/patchlev.h`). Tags exist (e.g.
  `20260729-dev`, `20260329-dev`, `20251222-dev`) but the pin
  is the commit, not a tag. The old 0.35 release tarball is
  404 on `ftp.gnu.org/gnu/gnucap/`, so there is no usable
  release tarball; the pin is the codeload tarball of the
  commit: `https://codeload.github.com/gnucap/gnucap/tar.gz/
  dc8103a79e73a8f9507a100f24bd807b4cb5d77e`, 1,432,827 bytes,
  sha256
  `f87de21317e7ba632a151908c9110a444bb8c9942370a719a5dc9eba0eb7b7ab`
  (verified on the downloaded bytes; 1,844 files). There is
  **no pin-vs-latest gap**: the pinned commit is the `develop`
  head as of 2026-12-03, the day before this item ran.
- Build procedure (upstream `INSTALL`, adapted to an isolated
  prefix, verbatim in the manifest): unpack the pinned
  tarball, out-of-source build, `./configure
  --prefix=$PREFIX`, `make HAVE_LIBREADLINE= LIBREADLINE=`,
  `make install` → installs under `$PREFIX`
  (`bin/gnucap`, `bin/gnucap-conf`, `bin/gnucap-modelgen`,
  `bin/gnucap-0oconf`, `lib/libgnucap.so`, `lib/gnucap/`
  plugins, `etc/`, `share/`). The `HAVE_LIBREADLINE=`
  `LIBREADLINE=` switch is the upstream-documented
  no-readline build: `configure` enables readline when the
  runtime library exists, but the headers
  (`libreadline-dev`) are absent on this VM and `apt-get
  update` proved unusably slow (mirror
  `mirror.cogentco.com`, the 15 MB universe Packages file,
  killed after >280 s with incomplete lists, so `apt-get
  install` then failed with "Unable to locate package
  libreadline-dev"). Only `lib/ap_construct.cc` uses
  `HAVE_LIBREADLINE`, so the switch is safe: it loses only
  interactive line editing, and batch mode is unaffected.
  **No source patches were needed**: the pinned tree builds
  clean on this VM. The install prefix is
  `$HOME/.cache/textlayout-gnucap` (11 MB installed); the
  installed binary is 95,648 bytes, sha256
  `cd1763d4a19c01088aa906b9ec6b745053ad530ec41f265361f1529e712e5a25`,
  and `lib/libgnucap.so` is 1,552,824 bytes, sha256
  `d6b6f736615f76d43115f42385ea87705687889a7476cbded9bc00f3901f9b9a`.
  The install was repeated into a second prefix
  (`$HOME/.cache/textlayout-gnucap-repeat`, 11 MB) from the
  same script; both give the same tarball sha and the same
  version. The two binaries differ in sha256 (primary
  `cd1763d4…`, repeat `8bc22e78…`; same size 95,648 bytes)
  and the two libraries differ likewise (primary
  `d6b6f736…`, repeat `cfe68079…`; same size 1,552,824
  bytes) because the build embeds the install prefix
  (`PLUGPATH`, `etc` paths) and the source-tree path
  (`__FILE__` in `m_base.h`) in the binaries, so a different
  prefix changes the hash — but the repeat binary reproduces
  the simulation numbers exactly (same AC worst error
  9.997467857992798e-09, same 10 us step value
  0.632123616938767 V; the two stdout files are
  byte-identical).
- The installed binary initially needed `LD_LIBRARY_PATH`
  (`libgnucap.so: cannot open shared object file`). It is
  fixed with a `$ORIGIN`-relative rpath, which took three
  iterations: (i) a bare `$ORIGIN` was expanded to empty by
  `/bin/sh` in the unquoted recipe, giving RUNPATH
  `/../lib`; (ii) command-line `LDFLAGS` replaced the
  generated per-subdir `MakeConf` value `LDFLAGS = -L../lib`,
  so the main/modelgen links failed with `cannot find
  -lgnucap`; (iii) `build/conf/gnucap-conf` had been deleted
  by hand and `make install` failed with "No rule to make
  target 'gnucap-conf'" — it was regenerated via the conf
  configure invocation recorded in `build/conf/config.log`
  (`<src>/conf/configure --prefix=$PREFIX
  --srcdir=<src>/conf --preset=default --top-builddir=..
  --top-srcdir=<src>`), and the install script now
  regenerates it if missing. The final working flag
  (single-quoted in the script) is `LDFLAGS=-L../lib
  -Wl,-rpath,\$$ORIGIN/../lib` (make collapses `$$` to `$`,
  the shell passes a literal `$ORIGIN` to the linker). The
  installed binary carries `RUNPATH [$ORIGIN/../lib]` and
  runs with `LD_LIBRARY_PATH` unset.
- Host build prerequisites (installed by the script's step 0
  with the user's passwordless sudo; generic toolchain, NOT
  the tool itself — GnuCAP itself is never installed into
  system paths): g++ 13.3.0, make. Already present: none
  needed beyond those two. `/tmp` on this VM is a 512 MB
  tmpfs, so the build sets its own work directory under
  `$HOME/.cache` (as in #043/#051).
- License: **GPL-3.0-or-later** — verified from the pinned
  source, not assumed. The pinned tree's `COPYING` is the
  GPLv3 text (35,147 bytes, "Version 3, 29 June 2007");
  source headers grant "either version 3, or (at your
  option) any later version"; the GitHub license field
  reports `GPL-3.0`. The Wikipedia infobox claim of
  GPL-2.0-or-later describes the 0.35 era and does not
  describe the pinned tree — the tree governs, so no
  #056-style freeware flag is needed: this is OSI open
  source. Compatibility verdict for **this integration
  pattern only**, following the #014 FastHenry2 / #039 Gmsh
  / #040 OpenCASCADE / #042 PSCAN2 / #043 WRspice analyses:
  the repository ships no GnuCAP code; the adapter only
  writes a netlist, invokes the user-installed binary as a
  subprocess, and parses the stdout tables it prints; and
  the manifest builds the upstream source from the upstream
  channel for local use only. GPL-3.0-or-later imposes no
  duty on this pattern (a subprocess boundary, no shared
  address space, no header inclusion, no distribution of
  GnuCAP code); anyone who later redistributes GnuCAP
  itself must retain the copyright notice and the licence
  text. `docs/simulators/licenses.md` gains a GnuCAP row
  with this item.
- The pre-existing inventory probe spec for this target was
  checked and is **wrong** (the #037/#040/#041/#042/#044/
  #052/#054/#055/#056 class of error): it was a bare
  `executables=("gnucap",)` entry with no env override, no
  Windows name, and no install note. It is corrected to
  executables `("gnucap", "gnucap.exe")`, env var
  `TEXTLAYOUT_GNUCAP`, kind `executable`, plus an install
  note naming the pinned version, the commit, the license,
  and the manifest. See the probe section below.

## Relation to the repository's existing SPICE surfaces

The repository already has related surfaces, and this item
touches none of their code:

- `src/textlayout/solvers/qucs_adapter.py` (#022) — a typed
  adapter for the qucsator backend of Qucs-S. Its scope
  explicitly excludes the ngspice kernel, and its probe ran
  the identical RC circuit (`R = 1 kOhm`, `C = 10 nF`)
  through qucsator; this item covers the GnuCAP engine
  itself for the first time and uses the identical circuit
  as a cross-check (see below).
- `src/textlayout/solvers/ngspice_adapter.py` (#051),
  `src/textlayout/solvers/xyce_adapter.py` (#052),
  `src/textlayout/solvers/wrspice_adapter.py` (#043),
  `src/textlayout/solvers/spice_opus_adapter.py` (#056),
  `src/textlayout/solvers/ahkab_adapter.py` (#057) and
  `src/textlayout/solvers/pycircuit_adapter.py` (#058) —
  typed adapters for the ngspice, Xyce, WRspice, SPICE OPUS,
  Ahkab and PyCircuit engines. GnuCAP is a seventh,
  independent engine: its own simulation core, its own
  batch mode, its own `.print` tables, its own
  `numdgt` print precision. GnuCAP has no JJ device model
  (see fact 1), so it does not join the JJ comparison; the
  JJ RSJ transient is already covered by JoSIM (#041),
  PSCAN2 (#042) and WRspice (#043). This item covers the
  general-purpose GnuCAP engine itself with the RC probe.
- There is no `src/textlayout/simulation/gnucap.py` and no
  `scripts/install_gnucap.py` detection script; the
  manifest (`docs/integrations/plugins/060-gnucap.json`)
  is the install record for this item.

## Five facts found during this item

1. **GnuCAP has no native Josephson-junction device model.**
   The device list in the pinned source (`bm/`, `d_*`,
   `lib/`) is res, cap, ind, dio, bjt, jfet, mos, bsim, …
   — no `jj`. A JJ in GnuCAP would need a Verilog-A device
   or a plugin (`.so`) model, both out of scope here. The
   JJ RSJ transient is already covered by JoSIM (#041),
   PSCAN2 (#042) and WRspice (#043); this item covers the
   general-purpose GnuCAP engine itself with the RC probe.
2. **GnuCAP's `.print` tables are columnar stdout text with
   engineering suffixes, and `numdgt` controls the printed
   precision.** `.print ac vm(out) vp(out)` gives magnitude
   plus phase in degrees; `.print tran v(out)` gives time
   plus voltage; values use `f/p/n/u/m/K/Meg/G/T` suffixes
   (e.g. `1.p`, `100.n`, `1.K`, `1.Meg`, `125.89`).
   `OPT::numdgt` (default 5, range 3–20, set via `.options
   numdgt=15`) controls the printed digits. With the default
   `numdgt=5` the AC agreement is capped at ~4e-5 by print
   rounding; with `numdgt=15` the residual AC error is
   ~1e-8, which is GnuCAP's own solve accuracy, not print
   rounding. The probe therefore sets `numdgt=15` and
   documents why.
3. **GnuCAP has no `--version` flag.** `gnucap --version`
   prints the sign-on banner (`Gnucap: The Gnu Circuit
   Analysis Package.`, `main version: pulse_evt
   2026.12.03`, `core-lib version: …`, `default plugins:
   …`) and then treats `version` as an interactive command
   (`^? what's this?`) before exiting 0 on stdin EOF. The
   version probe therefore runs `[gnucap, "--version"]`
   with empty stdin and regexes `main version: (.+)` over
   stdout+stderr.
4. **The transient grid is a uniform strobe grid.** `.tran
   0 50u 0.1u` produces 501 points on an exact 0.1 us grid
   from 0 to 50 us (unlike ngspice #051, whose solver grid
   is non-uniform near the input edge and needed 529
   points). The target times are still read by linear
   interpolation between the bracketing strobe samples, not
   by index; the interpolation error is bounded by
   `(h^2/8)*|V''| <= 5e-6 V` for the 0.1 us grid
   (`|V''| = exp(-t/RC)/RC^2 <= 1e10 V/s^2`).
5. **A 1 ns pulse edge is not negligible next to a 10 us
   time constant.** With 1 ns rise/fall the 10 us step
   value is off by 3.1e-5 relative — the input lags the
   ideal step by ~0.5 ns (`dV/dt * 0.5 ns ≈ 1.8e-5 V` at
   10 us). With 1 ps edges the error drops to 4.8e-6
   (solver + interpolation level). The probe therefore
   uses 1 ps edges and documents the residual lag (~2e-8 V)
   as negligible next to the 1e-3 gate.

## Adapter

`src/textlayout/solvers/gnucap_adapter.py` implements the
`SolverAdapter` protocol. `prepare` writes the fixed netlist
(`GnucapProbe.ckt`) and its typed input record
(`gnucap_smoke_input.json`); `execute` discovers the pinned
binary (`TEXTLAYOUT_GNUCAP` — an explicit path or an
install-prefix directory — then `gnucap` on `PATH`, then
the repository `.tools` tree and every
`$HOME/.cache/textlayout-*` directory, including the
`*/bin/gnucap` layout of the isolated install), verifies
the version with the `--version` banner probe (expecting
`pulse_evt 2026.12.03`, matched as `main version: (.+)`
over stdout+stderr), runs `[gnucap, "--acs", "-b", netlist]`
through the shared `run_subprocess` helper (stdout/stderr
retained — the solver output **is** stdout, so the retained
`gnucap.stdout.txt` is both the artifact and the parse
input), parses both `.print` tables with stdlib only
(strict header, exact field counts, engineering-suffix
numbers, magnitude >= 0, phase in [-180, 180], strictly
increasing scale, non-finite rejection), and writes the run
record (`gnucap_run.json`). Missing binary returns
`SKIPPED_SOLVER_ABSENT`, never a fake pass. The assessment
(`assess_gnucap_run`) recomputes the nearest-fc relative
error and every gate from the recorded quantities against
the predeclared RC truth, so a tampered flag, gate entry,
or relative error assesses as failed — including the
`ac_mag_monotonic_decreasing` and `tran_covers_0_to_50us`
flags, which cannot be recomputed from the record alone
(the record stores no sweep series) and are therefore
required to be true as well. Verification itself is routed
through the shared evidence contract
(`textlayout.evidence.contract.QuantityEvidence`):
`verify()` promotes a run to `PHYSICS_VERIFIED` only when
the contract accepts a record carrying a finite extracted
nearest-fc magnitude, an in-tolerance target comparison,
and existing non-empty solver output on disk — a hand-built
result carrying only `all_gates_pass: true`, or a run whose
stdout output was deleted afterwards, does not verify.
`execute()` also removes any stale stdout/stderr and run
record before launching, so a re-run never re-promotes the
previous run's output; resolves the output directory, the
netlist path, and the executable to absolute paths without
resolving symlinks (the #056 lesson) before launching (a
relative output directory, a bare `gnucap` name on `PATH`,
or an install-prefix directory all resolve correctly); and
hashes the resolved executable path.

## Execute and inspect

Primary run (2026-12-04, Linux, isolated install): exit code
0, 0.184 s, 41 AC points (100 Hz–1 MHz, 10/decade) and 501
transient points (0–50 us), stdout 24,828 bytes, sha256
`3436dac47b8fca55d601416e14464c070b713d62338be05aa1cf35b6f9024182`,
stderr empty. AC: worst `|H|` relative error
9.997467857992798e-09 (at 1 MHz), worst phase absolute error
4.999957115003895e-09 rad (at 15848.931924611099 Hz), `|H|`
monotonic decreasing, nearest-fc point
`f = 15848.931924611099 Hz`, `|H| = 0.708586964828072` vs exact
`0.7085869683561593` (relative error 4.979046220627705e-09);
at 1 kHz `|H| = 0.998031904464399` vs exact
`0.9980319045036448` (relative error 3.9323109421239133e-11).
Transient (interpolated at 10/20/30/40/50 us):
0.632123616938767 / 0.864666967726353 / 0.950214173525171 /
0.981684969809843 / 0.993262332384614 V against the exact
`1 - exp(-t/RC)` values 0.6321205588285577 /
0.8646647167633872 / 0.950212931632136 / 0.9816843611112658 /
0.9932620530009145 V (worst relative error 4.837859118130316e-06
at 10 us). All 8 gates pass (AC at 1e-6, phase at 1e-6 rad,
transient at 1e-3; the AC gates sit ~100x above the observed
errors, the phase gate ~200x, the transient gate ~200x). A
repeat run from the repeat-prefix binary reproduces the
numbers exactly (same AC worst error, same 10 us step value);
the two stdout files are byte-identical. The retained stdout
was independently re-read from disk (fresh standalone
parsers, 14 checks, all pass) and agrees with the run record
and with the RC truth within the gates.

Two comparisons were made, and their status is stated
explicitly. **Upstream source comparison:** the exact RC
transfer function and step response above are the source of
truth; they are first-principles, not an upstream file.
**ngspice cross-check (not a source):** ngspice #051 ran the
IDENTICAL circuit (series RC low-pass, `R = 1 kOhm`,
`C = 10 nF`, 1 V AC, `.ac dec 10 100 1e6`, `.tran 0.1u 50u 0
0.1u`) through ngspice 47 and reported worst `|H|` relative
error 5.235987824221713e-16, worst phase 2.220446049250313e-16
rad, nearest-fc `|H| = 0.7085869683561582` vs exact
`0.7085869683561582` (relative error 0.0), and transient
worst relative error 1.7845418765477088e-06 (529 solver
samples). A fresh ngspice run on this item reproduces those
numbers exactly (5.235987824221713e-16 / 1.7845418765477088e-06;
artifacts in `ngspice-xcheck/`). GnuCAP's AC residual
(~1e-8) is its own solve accuracy at `numdgt=15` (ngspice
prints full double precision), not a circuit error. This
agrees with two engines simulating the same physics, and is
recorded as a cross-check only.

## Probe

`textlayout doctor` before install: `MISSING` ("not located
on PATH, .tools, or $HOME/.cache/textlayout-*"), reproduced
live with a clean HOME and minimal PATH. After install:
`FOUND` ("executable
/home/hatch/.cache/textlayout-gnucap/bin/gnucap", version
`pulse_evt 2026.12.03` from the `--version` banner probe).
The inventory probe's `version` field is `None` by design
for this target (it records a version only for importable
Python modules, and GnuCAP is an external binary); the
pinned version is read from the binary's `--version` banner
probe by the adapter's `gnucap_version()` /
`gnucap_available()`. The probe spec was verified wrong
against the real install (see above) and corrected.
Verified in
`docs/progress/evidence/2026-12-04-042420/gnucap-probe.json`.

## Acceptance record and remaining scope

- Scope: series-RC low-pass probe only, pinned GnuCAP
  `pulse_evt 2026.12.03` (develop head
  `dc8103a79e73a8f9507a100f24bd807b4cb5d77e`, 2026-12-03,
  codeload tarball 1,432,827 bytes, sha256
  `f87de21317e7ba632a151908c9110a444bb8c9942370a719a5dc9eba0eb7b7ab`,
  GPL-3.0-or-later; upstream latest head at the time of the
  item, no pin-vs-latest gap) built from source into an
  isolated prefix (no usable release tarball exists; the
  0.35 tarball is 404), run on a series RC low-pass
  (`R = 1 kOhm`, `C = 10 nF`, `RC = 10 us`,
  `fc = 15915.494309189533 Hz`), `.ac dec 10 100 1e6`
  (41 points) plus `.tran 0 50u 0.1u` (501 points, stdout
  24,828 bytes, sha256
  `3436dac47b8fca55d601416e14464c070b713d62338be05aa1cf35b6f9024182`);
  AC worst `|H|` relative error 9.997467857992798e-09 and
  worst phase absolute error 4.999957115003895e-09 rad,
  nearest-fc `|H| = 0.708586964828072` vs exact
  `0.7085869683561593` (relative error 4.979046220627705e-09);
  transient step response interpolated at 10/20/30/40/50 us
  agrees with `1 - exp(-t/RC)` to 4.837859118130316e-06
  worst relative; all 8 gates pass (AC 1e-6, phase 1e-6 rad,
  transient 1e-3); repeat run reproduces the numbers
  exactly (byte-identical stdout); fresh ngspice cross-check
  on the identical circuit agrees with the recorded #051
  numbers exactly; no JJ transient, DC sweep, `.op`, noise,
  distortion, Monte Carlo, Verilog-A device load, plugin
  (`.so`) model, GUI, or full-toolkit claim. On Linux
  (Ubuntu 24.04.5 LTS, kernel 7.0.0-44-generic, x86_64, AMD
  EPYC 9D64, 4 CPUs, system Python 3.12.3; isolated install
  under `$HOME/.cache/textlayout-gnucap`, repeat install
  into a second prefix with the same tarball sha and
  version — the binaries differ in sha256 across prefixes
  because the build embeds the prefix paths, but give
  identical simulation numbers).
- Evidence: `docs/progress/evidence/2026-12-04-042420/`
  (`gnucap_run.json`, `gnucap_run_repeat.json`,
  `gnucap-reference-comparison.json`,
  `gnucap-platform-run.json`, `gnucap-probe.json`,
  `gnucap-install.json`, `gnucap_smoke_input.json`,
  `gnucap_smoke_case.json`,
  `gnucap-independent-reread.json`, `GnucapProbe.ckt`,
  `install_gnucap.sh`, `install_gnucap.log`,
  `install_gnucap_repeat.log`, `gnucap.stdout.txt`,
  `gnucap_repeat.stdout.txt`, `gnucap.stderr.txt`,
  `gnucap_repeat.stderr.txt`, `ngspice-xcheck/`).
- Remaining scope:
  - A Josephson junction through the adapter (Verilog-A JJ
    model or a plugin (`.so`) JJ device, with the settled
    mean voltage checked against the RSJ truth and the
    pulse-area identity — GnuCAP has no native JJ device)
  - DC sweeps, `.op`, noise, distortion, sensitivity and
    Monte Carlo analyses through the adapter (only `.ac`
    and `.tran` are covered)
  - Verilog-A device loading and plugin (`.so`) models
    through the adapter (the `gnucap-modelgen` plugin path
    is installed but not exercised)
  - The GnuCAP interactive command language / GUI frontend
    (batch mode only here)
  - Windows adapter execution (`gnucap.exe`; the probe spec
    names it but no Windows build was verified)
  - macOS adapter execution (no upstream build verified)
  - A CI job that installs GnuCAP from the manifest so the
    live test executes in CI (it currently skips in every CI
    job, which installs from the lockfile)
