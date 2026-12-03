# ngspice acceptance work — checklist entry 051

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the series-RC low-pass probe only.**
The supported operation is a run of the pinned ngspice 47 Linux
build (built from the pinned SourceForge release tarball) on one
fixed netlist: a series RC low-pass (`R = 1 kOhm`, `C = 10 nF`,
`RC = 10 us`, `fc = 1/(2*pi*R*C) = 15915.494309189533 Hz`) driven
by a 1 V AC source, swept `.ac dec 10 100 1e6` (41 points), plus
the same circuit's unit-step response (`.tran 0.1u 50u 0 0.1u`,
1 ps pulse edges) sampled on the solver grid. The AC transfer
function is compared against the exact `H(f) = 1/(1 + j*f/fc)`
(`|H(f)| = 1/sqrt(1+(f/fc)^2)`, `phase(f) = -atan(f/fc)`; at the
grid point nearest `fc`, `f = 15848.93192461115 Hz`, the exact
magnitude is `0.7085869683561582`) and the step response against
the exact `Vout(t) = 1 - exp(-t/(R*C))` at 10/20/30/40/50 us
(read by linear interpolation between the bracketing solver
samples). No JJ transient, no DC sweep, no noise, no distortion,
no sensitivity, no Monte Carlo, no Verilog-A/OSDI device, no
XSPICE code model, no shared-library (`libngspice`) embedding,
no GUI, and no full-toolkit claim is covered.

## Pinned source and scope

Upstream is ngspice, the open-source mixed-level/mixed-signal
circuit simulator descended from Berkeley SPICE3f5 (with XSPICE
and CIDER1b1) — the catalog `source_hint` (`ngspice`),
confirmed — pillar 6 (Analog / Mixed-Signal SPICE). ngspice is
therefore an independent upstream project in its own right —
not Qucs-S (checklist #022, whose probe used the qucsator
backend and explicitly excluded the ngspice kernel), not
WRspice (#043, a different SPICE3 descendant with its own JJ
device model), and not JoSIM (#041) or PSCAN2 (#042) (JJ
transient engines): this adapter drives ngspice's own AC and
transient engine — the isolated binary runs one fixed netlist
in batch mode (`ngspice -b`), and the adapter parses the two
ASCII raw files it writes back with stdlib only. The exact
numbers are the point: the AC magnitudes agree with the exact
RC transfer function to 5.2e-16 worst relative, and the step
response agrees with `1 - exp(-t/RC)` to 1.8e-6 worst relative.

- Canonical upstream: `https://sourceforge.net/projects/ngspice/`
  (project page) and `https://ngspice.sourceforge.io/` (home
  page); source git at
  `https://sourceforge.net/p/ngspice/ngspice/`. Releases are
  distributed as SourceForge tarballs under
  `ng-spice-rework/`; there is no prebuilt Linux ngspice
  distribution in the release (a Windows `.7z` and the
  source `.tar.gz` are published), so the install form chosen
  is **build from pinned source**, recorded here as the
  reason. The Ubuntu 24.04 apt package (`ngspice
  42+ds-3build1`) is five releases behind and installs
  system-wide, so it was not used.
- Version: **ngspice 47**, released 2026-08-11. The release
  tarball `ng-spice-rework/47/ngspice-47.tar.gz` is
  13,105,136 bytes, sha256
  `894e649651f1838a14095e5a5439e7d3aa63e87ede14d283173fda4fcdef675f`,
  md5 `ae9626cb4631ce90241a400aef42bf40` (both from the
  SourceForge release API, `best_release.json`, and
  re-verified on the downloaded bytes). There is **no
  pin-vs-latest gap**: 47 is the upstream latest release
  (SourceForge best release, the v47 manual dated 2026-08-11,
  and the stable-release record agree). There is **no git
  commit SHA pin**: upstream's canonical source is the
  SourceForge git repository, but releases are distributed
  as these tarballs, so the release tarball sha256 is the
  pin — exactly as the FreeBSD port records it in distinfo
  (the same practice as PSCAN2 #042, whose source pin is
  likewise a package hash because no public repository
  exists). The installed binary reports `ngspice-47 :
  Circuit level simulation program` (plus `Compiled with KLU
  Direct Linear Solver`).
- Build procedure (upstream `compile_linux.sh` + `INSTALL`,
  adapted to an isolated prefix, verbatim in the manifest):
  unpack the pinned tarball, out-of-tree `release/`
  configure `../configure --without-x --disable-debug
  --with-readline=yes --prefix=$PREFIX CFLAGS="-m64 -O2"
  LDFLAGS="-m64 -s"`, `make -j4`, `make install` →
  installs under `$PREFIX` (`bin/ngspice`, `lib/`,
  `share/`). `--without-x` drops the X11 GUI (batch SPICE
  only; `libXaw-dev` is not installed on this VM);
  `--disable-debug` is the upstream release recommendation;
  XSPICE, KLU, OSDI and OpenMP stay at their defaults
  (enabled); CIDER is not enabled. **No source patches were
  needed**: the pinned tree builds clean on this VM
  (unlike WRspice #043, which needed two). The install
  prefix is `$HOME/.cache/textlayout-ngspice` (186 MB
  installed, most of it the source tree and `share/`); the
  installed binary is 8,042,384 bytes, sha256
  `df0aa47f493a4118ab36de21ac42d0d526e6b5ac93be524f0101598ed28f158a`.
  The install was repeated into a second prefix
  (`$HOME/.cache/textlayout-ngspice-repeat`) from the same
  script; both give the same tarball sha and the same
  version 47. The two binaries differ in sha256 (primary
  `df0aa47f…`, repeat `da4da21f3c8000b2a83c157172556b1004f3d1
  2264d5b604b7570719aeead68c`; same size 8,042,384 bytes)
  because the build embeds a build timestamp (`Creation
  Date` in the `--version` banner), so it is not
  bit-reproducible across prefixes — but the repeat binary
  reproduces the simulation numbers exactly (same AC worst
  error 5.235987824221713e-16, same 10 us step value
  0.6321194307829494 V).
- Host build prerequisites (installed with the user's
  passwordless sudo; generic toolchain/dev packages, NOT the
  tool itself — ngspice itself is never installed into system
  paths): libreadline-dev 8.2-4build1, libtool 2.4.7-7build1.
  Already present from earlier items: gcc 13.3.0, make,
  bison 3.8.2, flex 2.6.4, autoconf, automake, libncurses-dev
  6.4. `/tmp` on this VM is a 512 MB tmpfs, so the build
  sets `TMPDIR=$PREFIX/tmp` throughout (as in #043).
- License: **BSD-3-Clause (Modified BSD)** — verified from
  the pinned source, not assumed. The tarball's `COPYING`
  (ngspice team, copyright (c) 2026) states the ngspice
  license is the Modified BSD license, adopted for all of
  its source code, test and example files except the listed
  components: `src/tclspice.c` LGPLv2, `src/maths/sparse`
  MIT, `src/maths/KLU` LGPLv2, `src/osdi` MPLv2.0,
  `src/spicelib/devices/ndev` public domain, `src/xspice`
  public domain except `src/xspice/icm/table` GPLv2-or-newer,
  `src/frontend/numparam` LGPLv2-or-newer, and the manual
  CC-BY-SA v4.0. The FAQ (§1.5) and the developers page say
  the same ("The ngspice code is (with few exceptions)
  licensed according to the new (modified) BSD license").
  Compatibility verdict for **this integration pattern
  only**, following the #014 FastHenry2 / #039 Gmsh / #040
  OpenCASCADE / #042 PSCAN2 / #043 WRspice analyses: the
  repository ships no ngspice code; the adapter only writes
  a netlist, invokes the user-installed binary as a
  subprocess, and parses the ASCII raw files it writes back;
  and the manifest builds the upstream source from the
  upstream release channel for local use only. BSD-3-Clause
  imposes no duty on this pattern (a subprocess boundary,
  no shared address space, no header inclusion, no
  distribution of ngspice code); anyone who later
  redistributes ngspice itself must retain the copyright
  notice and the licence text. Two components are called out
  because they change the picture if the build ever widens:
  the `table` XSPICE code model (`src/xspice/icm/table`,
  GPLv2-or-newer) ships inside the built binary, and the
  KLU solver (`src/maths/KLU`, LGPLv2) is compiled in (the
  banner says `Compiled with KLU Direct Linear Solver`) —
  neither affects the subprocess-only use here, but a
  redistribution of the binary must respect their terms.
  `docs/simulators/licenses.md` gains an ngspice row with
  this item (there was no ngspice entry there before; no
  wrong entry had to be corrected).
- The pre-existing inventory probe spec for this target was
  checked and is **correct** (no #037/#040/#041/#042 class
  of error): executables `("ngspice", "ngspice.exe")`, env
  var `TEXTLAYOUT_NGSPICE`, kind `executable` — the binary
  is named `ngspice`, and the install provides it at
  `$PREFIX/bin/ngspice`. No `inventory.py` change was
  needed. See the probe section below.

## Relation to the repository's existing SPICE surfaces

The repository already has related surfaces, and this item
touches none of their code:

- `src/textlayout/solvers/qucs_adapter.py` (#022) — a typed
  adapter for the qucsator backend of Qucs-S. Its scope
  explicitly excludes the ngspice kernel ("No GUI,
  ngspice/Xyce/SpiceOpus kernels, transient, S-parameter,
  ..."), and its probe ran the identical RC circuit
  (`R = 1 kOhm`, `C = 10 nF`) through qucsator; this item
  covers the ngspice engine itself for the first time and
  uses the identical circuit as a cross-check (see below).
  The Qucs-S doc notes ngspice is Qucs-S's recommended
  kernel — that is Qucs-S's frontend choice, not an ngspice
  integration.
- `src/textlayout/solvers/josim_adapter.py` (#041),
  `src/textlayout/solvers/pscan2_adapter.py` (#042) and
  `src/textlayout/solvers/wrspice_adapter.py` (#043) —
  typed adapters for the JoSIM, PSCAN2 and WRspice
  transient engines, all single-JJ RSJ probes. ngspice has
  no JJ device model (see fact 1), so it does not join that
  comparison; the WRspice RC AC check (#043, `|Vout|` at
  its 1 kHz fc) is the same transfer-function form and is
  used as a cross-check only.
- There is no `src/textlayout/simulation/ngspice.py` and no
  `scripts/install_ngspice.py` detection script; the
  manifest (`docs/integrations/plugins/051-ngspice.json`)
  is the install record for this item.

## Five facts found during this item

1. **ngspice 47 has no native Josephson-junction device
   model.** The device list in the pinned source,
   `src/spicelib/devices/`, is res, cap, ind, dio, bjt,
   jfet, mos, bsim, vbic, vdmos, … — no `jj`. A JJ in
   ngspice needs a Verilog-A/OSDI model or a behavioural
   B-source circuit, both out of scope here. The JJ RSJ
   transient is already covered by JoSIM (#041), PSCAN2
   (#042) and WRspice (#043); this item covers the
   general-purpose SPICE engine itself with the RC probe.
2. **ngspice's complex raw values are comma pairs on one
   line per variable.** A SPICE3 raw file with
   `Flags: complex` is often described as one real line
   plus one imaginary line per variable; ngspice instead
   writes `<index>\t<freq>,0` then `\t<re>,<im>` — one line
   per variable, each a `real,imag` pair, blank-line
   separated. The adapter's strict AC parser handles this
   exact layout (and rejects a `real` flag, a wrong plot
   name, or a wrong variable list).
3. **The transient grid is non-uniform near the input
   edge.** With 1 ps pulse edges the solver starts at
   1e-14 s steps and only settles to the 0.1 us grid after
   ~1 us, so the run has 529 points, not the 501 a uniform
   grid would give (two 8.3996e-08 s steps sit among the
   0.1 us steps). The target times are therefore read by
   linear interpolation between the bracketing solver
   samples, not by index; the interpolation error is
   bounded by `(h^2/8)*|V''| <= 5e-6 V` for the 0.1 us grid
   (`|V''| = exp(-t/RC)/RC^2 <= 1e10 V/s^2`).
4. **A 1 ns pulse edge is not negligible next to a 10 us
   time constant.** With 1 ns rise/fall the 10 us step
   value is off by 3.1e-5 relative — the input lags the
   ideal step by ~0.5 ns (`dV/dt * 0.5 ns ≈ 1.8e-5 V` at
   10 us). With 1 ps edges the error drops to 1.8e-6
   (trapezoidal + interpolation level). The probe
   therefore uses 1 ps edges and documents the residual
   lag (~2e-8 V) as negligible next to the 1e-3 gate.
5. **The binary embeds its build timestamp, and the
   SourceForge mirrors are flaky.** `ngspice --version`
   prints the banner (`ngspice-47 : Circuit level
   simulation program`, `Creation Date: …`) and exits 0;
   the embedded date makes repeat builds differ in sha256
   (same size, identical numbers). The first tarball
   download was truncated twice (12,041,976 then
   12,615,113 of 13,105,136 bytes) before the cfhcable
   mirror delivered the verified bytes; the manifest
   install script therefore retries across four mirrors
   (cfhcable, deac-fra, versaweb,
   downloads.sourceforge.net) and reuses a pre-downloaded
   tarball when present (its sha256 is still verified).

## Adapter

`src/textlayout/solvers/ngspice_adapter.py` implements the
`SolverAdapter` protocol. `prepare` writes the fixed netlist
(`NgspiceProbe.cir`) and its typed input record
(`ngspice_smoke_input.json`); `execute` discovers the pinned
binary (`TEXTLAYOUT_NGSPICE` — an explicit path or an
install-prefix directory — then `ngspice` on `PATH`, then
the repository `.tools` tree and every
`$HOME/.cache/textlayout-*` directory, including the
`*/bin/ngspice` layout of the isolated install), verifies
the version with the `--version` probe (expecting `47`,
matched as `ngspice-(\d+)` over stdout+stderr), runs
`[ngspice, "-b", netlist]` through the shared
`run_subprocess` helper (stdout/stderr retained), parses
both ASCII raw files with stdlib only (strict header, plot
names `AC Analysis` / `Transient Analysis`, flags
`complex` / `real`, variable lists `frequency, v(out)` /
`time, v(out)`, strictly increasing scale, non-finite
rejection), and writes the run record
(`ngspice_run.json`). Missing binary returns
`SKIPPED_SOLVER_ABSENT`, never a fake pass. The assessment
(`assess_ngspice_run`) recomputes the nearest-fc relative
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
AC raw output was deleted afterwards, does not verify.
`execute()` also removes any stale raw files and run record
before launching, so a re-run never re-promotes the
previous run's traces; resolves the output directory, the
netlist path, and the executable to absolute paths before
launching (a relative output directory, a bare `ngspice`
name on `PATH`, or an install-prefix directory all resolve
correctly); and hashes the resolved executable path.

## Execute and inspect

Primary run (2026-12-03, Linux, isolated install): exit code
0, 0.054 s, 41 AC points (100 Hz–1 MHz, 10/decade) and 529
transient points (0–50 us), AC raw 4,174 bytes, sha256
`15a8595e3f8c5b40026967a4f8448938b464a33cb96926a8f4515f51e67c7e26`,
tran raw 27,146 bytes, sha256
`9af49536fc4fdb250cb435fcab9a4b2aeb7aeb829fdc3854667adb78387811d7`.
AC: worst `|H|` relative error 5.235987824221713e-16 (at
199526.2314968883 Hz), worst phase absolute error
2.220446049250313e-16 rad (at 10 kHz), `|H|` monotonic
decreasing, nearest-fc point `f = 15848.93192461115 Hz`,
`|H| = 0.7085869683561582` vs exact `0.7085869683561582`
(relative error 0.0); at 1 kHz `|H| = 0.998031904503645`
vs exact `0.9980319045036448` (relative error
2.225e-16). Transient (interpolated at 10/20/30/40/50 us):
0.6321194307829494 / 0.8646654295882972 / 0.9502136087603049
/ 0.9816847628426913 / 0.9932623325592936 V against the exact
`1 - exp(-t/RC)` values 0.6321205588285577 /
0.8646647167633872 / 0.950212931632136 / 0.9816843611112658 /
0.9932620530009145 V (worst relative error 1.7845418765477088e-06
at 10 us). All 7 gates pass (AC at 1e-6, transient at 1e-3;
the AC gates sit ~2,000,000x above the observed errors, the
transient gate ~560x above). A repeat run from the
repeat-prefix binary reproduces the numbers exactly (same
AC worst error, same 10 us step value); the raw files
differ only in the `Date:` header line. The retained raws
were independently re-read from disk (fresh standalone
parsers, 15 checks, all pass) and agree with the run record
and with the RC truth within the gates.

Two comparisons were made, and their status is stated
explicitly. **Upstream source comparison:** the exact RC
transfer function and step response above are the source of
truth; they are first-principles, not an upstream file.
**Qucs-S / WRspice cross-checks (not sources):** Qucs-S
#022 ran the IDENTICAL circuit (series RC low-pass,
`R = 1 kOhm`, `C = 10 nF`, 1 V AC) through qucsator 1.0.8
and reported worst `|complex error|`
1.5700924586837752e-16 against the same exact `H(f)`;
ngspice's worst `|H|` relative error is 5.236e-16 on the
same circuit and truth. WRspice #043 checked the same
transfer-function form at its own fc = 1 kHz: `|Vout| =
0.7071067812` vs `1/sqrt(2)` (relative error 4.710e-16).
This agrees with three engines simulating the same physics,
and is recorded as a cross-check only.

## Probe

`textlayout doctor` before install: `MISSING` ("not located
on PATH, .tools, or $HOME/.cache/textlayout-*"), reproduced
live with a clean HOME and minimal PATH. After install:
`FOUND` ("executable
/home/hatch/.cache/textlayout-ngspice/bin/ngspice",
version 47 from the `--version` probe). The inventory
probe's `version` field is `None` by design for this target
(it records a version only for importable Python modules,
and ngspice is an external binary); the pinned version is
read from the binary's `--version` probe by the adapter's
`ngspice_version()` / `ngspice_available()`. The probe spec
was verified correct against the real install (see above);
no correction was needed. Verified in
`docs/progress/evidence/2026-12-03-224848/ngspice-probe.json`.

## Acceptance record and remaining scope

- Scope: series-RC low-pass probe only, pinned ngspice 47
  (2026-08-11, SourceForge release tarball
  `ng-spice-rework/47/ngspice-47.tar.gz`, 13,105,136 bytes,
  sha256
  `894e649651f1838a14095e5a5439e7d3aa63e87ede14d283173fda4fcdef675f`,
  md5 `ae9626cb4631ce90241a400aef42bf40`, BSD-3-Clause with
  the component exceptions listed above; upstream latest 47,
  no pin-vs-latest gap; no git commit SHA pin — releases are
  tarballs, so the tarball sha256 is the pin) built from
  source into an isolated prefix (no prebuilt Linux binary
  exists; Ubuntu apt ships 42, five releases behind), run on
  a series RC low-pass (`R = 1 kOhm`, `C = 10 nF`,
  `RC = 10 us`, `fc = 15915.494309189533 Hz`), `.ac dec 10
  100 1e6` (41 points, AC raw 4,174 bytes, sha256
  `15a8595e3f8c5b40026967a4f8448938b464a33cb96926a8f4515f51e67c7e26`)
  plus `.tran 0.1u 50u 0 0.1u` (529 points, tran raw 27,146
  bytes, sha256
  `9af49536fc4fdb250cb435fcab9a4b2aeb7aeb829fdc3854667adb78387811d7`);
  AC worst `|H|` relative error 5.235987824221713e-16 and
  worst phase absolute error 2.220446049250313e-16 rad,
  nearest-fc `|H| = 0.7085869683561582` vs exact
  `0.7085869683561582` (relative error 0.0); transient step
  response interpolated at 10/20/30/40/50 us agrees with
  `1 - exp(-t/RC)` to 1.7845418765477088e-06 worst relative;
  all 7 gates pass (AC 1e-6, transient 1e-3); repeat run
  reproduces the numbers exactly; Qucs-S cross-check on the
  identical circuit within 5.236e-16, WRspice cross-check on
  the same transfer-function form within 4.710e-16; no JJ
  transient, DC sweep, noise, distortion, Monte Carlo,
  Verilog-A/OSDI device, XSPICE code model, shared-library
  embedding, GUI, or full-toolkit claim. On Linux (Ubuntu
  24.04.5 LTS, kernel 7.0.0-44-generic, x86_64, AMD EPYC
  9D64, 4 CPUs, system Python 3.12.3; isolated install under
  `$HOME/.cache/textlayout-ngspice`, repeat install into a
  second prefix with the same tarball sha and version — the
  binaries differ in sha256 across builds but give identical
  simulation numbers).
- Evidence: `docs/progress/evidence/2026-12-03-224848/`
  (`ngspice_run.json`, `ngspice_run_repeat.json`,
  `ngspice-reference-comparison.json`,
  `ngspice-platform-run.json`, `ngspice-probe.json`,
  `ngspice-install.json`, `ngspice_smoke_input.json`,
  `ngspice_smoke_case.json`,
  `ngspice-independent-reread.json`,
  `NgspiceProbe.cir`, `NgspiceProbe-ac.raw`,
  `NgspiceProbe-tran.raw`, `NgspiceProbe-ac-repeat.raw`,
  `NgspiceProbe-tran-repeat.raw`, `install_ngspice.sh`,
  `ngspice.stdout.txt`, `ngspice.stderr.txt`).
- Remaining scope:
  - A Josephson junction through the adapter (Verilog-A/OSDI
    JJ model or a behavioural B-source RSJ circuit, with the
    settled mean voltage checked against the RSJ truth and
    the pulse-area identity — ngspice has no native JJ device)
  - DC sweeps, `.op`, noise, distortion, sensitivity and
    Monte Carlo analyses through the adapter (only `.ac`
    and `.tran` are covered)
  - XSPICE code models through the adapter
  - Shared-library embedding (`libngspice`) through the adapter
  - The ngspice GUI / tclspice frontend (not built; `--without-x`)
  - Windows adapter execution (`ngspice.exe`; upstream Windows
    packages exist but were not verified)
  - macOS adapter execution (no upstream build verified)
  - A CI job that installs ngspice from the manifest so the
    live test executes in CI (it currently skips in every CI
    job, which installs from the lockfile)
