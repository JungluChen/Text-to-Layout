# SPICE OPUS acceptance work — checklist entry 056

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the series-RC low-pass probe only.**
The supported operation is a run of the pinned SPICE OPUS 3.0 r407
Linux build (prebuilt binary tarball from the official download page)
on one fixed netlist: a series RC low-pass (`R = 1 kOhm`, `C = 10 nF`,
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
no sensitivity, no Monte Carlo, no Verilog-A/OSDI device load,
no XSPICE code model, no shared-library embedding, no GUI, and
no full-toolkit claim is covered.

## Pinned source and scope

Upstream is SPICE OPUS, the general-purpose analog circuit
simulator of the Faculty of Electrical Engineering, University
of Ljubljana (EDA Group) — the catalog `source_hint` is `null`
for this item, so there was no hint to confirm or correct; the
upstream was identified from the checklist name alone. SPICE
OPUS is therefore an independent upstream project in its own
right — not ngspice (#051, a SPICE3f5 descendant with its own
release channel), not Xyce (#052), not WRspice (#043, a
different SPICE3 descendant with its own JJ device model), and
not JoSIM (#041) or PSCAN2 (#042) (JJ transient engines):
this adapter drives SPICE OPUS's own AC and transient engine —
the isolated binary runs one fixed netlist in console batch
mode (`spiceopus -c -b`), and the adapter parses the two
ASCII raw files it writes back with stdlib only. The exact
numbers are the point: the AC magnitudes agree with the exact
RC transfer function to 5.2e-16 worst relative, and the step
response agrees with `1 - exp(-t/RC)` to 4.3e-6 worst relative.

- Canonical upstream: `https://www.spiceopus.si/` (home page)
  and `https://www.spiceopus.si/download/downloadl.html`
  (Linux download page). There is **no public source
  repository and no PyPI distribution**: SPICE OPUS is
  distributed as prebuilt binary tarballs (Linux amd64/arm64
  `.tar.gz`, plus `.deb` packages since 3.0 r397) from the
  download page, with registration explicitly optional
  ("You can skip the registration below and navigate directly
  to the operating system of your choice"). The install form
  chosen is therefore **download the pinned prebuilt binary**,
  recorded here as the reason.
- Version: **SPICE OPUS 3.0 r407**, build 2023-08-23 (Debian
  12 Bookworm amd64). The tarball
  `spice_opus3v0r407_linux_x86_64.tar.gz` is 33,772,048
  bytes, sha256
  `3238984426e230be76ecec7296b342298c0e187d72f2d2426f79bc763f22aaa5`
  (observed on first download; upstream publishes no
  SHA256SUMS file, so the pin is the download URL plus the
  observed tarball sha256 and byte count). Version 3.0 is
  still "in progress" in the release history (the last
  numbered stable release is 2.33, 2021-04-30), but r407 is
  the **newest build offered on the download page** as of
  2026-12-04 — there is **no pin-vs-latest gap** for the
  published builds. There is **no git commit SHA pin**:
  upstream publishes no public repository, so the tarball
  sha256 is the pin — the same practice as ngspice #051,
  whose source pin is likewise a package hash because
  releases are tarballs. The installed binary reports
  `Program: SpiceOpus (c), version: 3.0 r407 x86_64`
  (`Date built: Aug 23 2023 -- 08:44:03`) from the Nutmeg
  `version` command in console mode.
- Install procedure (upstream `./install <prefix>`, the
  documented procedure; the README's `/usr/local` is only a
  suggestion): unpack the pinned tarball, run `./install
  $PREFIX` → installs under `$PREFIX` (`bin/spiceopus`,
  `bin/spiceopus.bin`, `lib/spiceopus/`, `src/spiceopus/`).
  **No source build and no host build prerequisites were
  needed**: the prebuilt binary's 76 linked libraries are
  all present on Ubuntu 24.04 (`ldd` reports zero missing);
  the install script's step 0 checks `ldd` and installs the
  X11/xcb runtime libraries with passwordless sudo only when
  actually missing. The install prefix is
  `$HOME/.cache/textlayout-spice-opus`; the installed binary
  `spiceopus.bin` is 60,848,544 bytes, sha256
  `947ef308dcdc250747fd5e652537b55bc12a962e18230e873c348024bb69cc45`.
  The install was repeated into a second prefix
  (`$HOME/.cache/textlayout-spice-opus-repeat`) from the same
  script; both give the same tarball sha, the same version
  3.0 r407, and byte-identical binaries (same sha256 — the
  distribution is a prebuilt binary, so the install is
  bit-reproducible across prefixes, unlike a source build) —
  and the repeat binary reproduces the simulation numbers
  exactly (same AC worst error 5.235987824221713e-16, same
  10 us step value 0.6321233041003257 V; the raw files differ
  only in the `Date:` header line).
- License: **SPICE OPUS License Agreement** — verified from
  the official license page (`www.spiceopus.si/license.html`,
  mirrored in the installed
  `lib/spiceopus/documentation/license.html`), not assumed.
  The agreement grants "the right to use this program free
  of charge for any purpose"; "Verbatim copying and
  distribution of the entire software package including
  documentation is permitted in any medium, provided this
  Copyright notice and License agreement are preserved"; and
  requires acknowledgment of the Berkeley, Georgia Tech, and
  Ljubljana groups in any product or research work based on
  the software. It grants **no modification rights** and the
  program is provided "as is" without warranty. It is
  therefore **freeware, not OSI open source** — stated
  plainly here and in the manifest, not elided.
  Compatibility verdict for **this integration pattern
  only**, following the #014 FastHenry2 / #039 Gmsh / #040
  OpenCASCADE / #042 PSCAN2 / #043 WRspice analyses: the
  repository ships no SPICE OPUS code; the adapter only
  writes a netlist, invokes the user-installed binary as a
  subprocess, and parses the ASCII raw files it writes back;
  and the manifest downloads the official binary tarball from
  the official download channel for local use only. The
  license expressly permits free use for any purpose and
  verbatim redistribution, so downloading and running the
  binary is inside the grant; the no-modification term is
  respected because nothing is modified (no patch, no
  rebuild, no redistribution of a changed copy). Anyone who
  later redistributes SPICE OPUS itself must preserve the
  copyright notice and license agreement and acknowledge the
  three research groups. `docs/simulators/licenses.md`
  gains a SPICE OPUS row with this item (there was no SPICE
  OPUS entry there before; no wrong entry had to be
  corrected).
- The pre-existing inventory probe spec for this target was
  checked and **needed correction** (the #037/#040/#041/
  #042/#044/#052/#054/#055 class of error): it was a bare
  `executables=("spiceopus",)` entry with no env override
  and no install note. The spec now reads
  `executables=("spiceopus", "spiceopus.exe")`,
  `env_var="TEXTLAYOUT_SPICE_OPUS"`, with the install note
  (mirroring ngspice #051, which lists both the POSIX and
  `.exe` names). The binary is named `spiceopus` — the
  launcher, a shell wrapper around `spiceopus.bin` — and the
  isolated install provides it at
  `$PREFIX/bin/spiceopus`. See the probe section below.

## Relation to the repository's existing SPICE surfaces

The repository already has related surfaces, and this item
touches none of their code:

- `src/textlayout/solvers/ngspice_adapter.py` (#051) — a typed
  adapter for the ngspice 47 engine. Its scope is the ngspice
  engine itself; SPICE OPUS is a different SPICE3 descendant
  (Berkeley SPICE 3f4 + XSPICE, per the official license
  page; ngspice descends from SPICE3f5) with its own
  Nutmeg language, optimization loop, and OSDI v0.3
  Verilog-A support. This item covers the SPICE OPUS engine
  for the first time and uses the identical RC circuit as a
  cross-check (see below): the two engines report the
  identical AC numbers (5.235987824221713e-16 / 2.220446049250313e-16),
  which is expected from the same direct linear solve, and
  transient worst errors of the same order (4.3e-6 vs 1.8e-6).
- `src/textlayout/solvers/xyce_adapter.py` (#052) and
  `src/textlayout/solvers/wrspice_adapter.py` (#043) — typed
  adapters for the Xyce and WRspice engines. SPICE OPUS is
  neither; the Xyce AC numbers (worst 3.4891340303485084e-09)
  are a second cross-check only.
- `src/textlayout/solvers/qucs_adapter.py` (#022) — a typed
  adapter for the qucsator backend of Qucs-S. Its scope
  explicitly excludes the ngspice/Xyce/SpiceOpus kernels, so
  it does not cover this engine either.
- `src/textlayout/solvers/josim_adapter.py` (#041),
  `src/textlayout/solvers/pscan2_adapter.py` (#042) — typed
  adapters for the JoSIM and PSCAN2 JJ transient engines.
  SPICE OPUS has no JJ device model (see fact 1), so it does
  not join that comparison.
- There is no `src/textlayout/simulation/spice_opus.py` and no
  `scripts/install_spice_opus.py` detection script; the
  manifest (`docs/integrations/plugins/056-spice-opus.json`)
  is the install record for this item.

## Five facts found during this item

1. **SPICE OPUS has no native Josephson-junction device
   model.** Its device set is the Berkeley SPICE3 set plus
   XSPICE code models (the installed `lib/spiceopus/cm/`
   ships `analog.cm`, `digital.cm`, `xtradev.cm`,
   `xtraevt.cm` — 21 + 26 + 9 + 4 code-model devices) — no
   `jj`. A JJ in SPICE OPUS would need a Verilog-A/OSDI
   model (SPICE OPUS supports OSDI v0.3 models compiled with
   the OpenVAF compiler, #054) or a behavioural B-source
   circuit, both out of scope here. The JJ RSJ transient is
   already covered by JoSIM (#041), PSCAN2 (#042) and
   WRspice (#043); this item covers the general-purpose
   SPICE engine itself with the RC probe.
2. **SPICE OPUS has no `--version` flag.** `spiceopus -c
   --version` prints `Error: bad option --version` plus the
   usage line `Usage: SpiceOpus (c) [-] [-b] [-i] [-s] [-n]
   [-o outfile] [-r rawfile] [-t term] [file ...]`. The
   version comes from the Nutmeg `version` command in
   console mode: `spiceopus -c` with `version` then `quit`
   on stdin prints `Program: SpiceOpus (c), version: 3.0
   r407 x86_64` and `Date built: Aug 23 2023 -- 08:44:03`.
   The adapter's version probe does exactly that and matches
   `version:\s*3\.0 r407` over stdout+stderr.
3. **The launcher is a symlink whose wrapper ends in
   `exec $0.bin`.** `bin/spiceopus` is a symlink to
   `spiceopus-config`, and the wrapper's last line is `exec
   $0.bin $@` — so invoking the launcher as `spiceopus`
   runs `spiceopus.bin`, but resolving the symlink first
   renames it `spiceopus-config`, which then looks for the
   nonexistent `spiceopus-config.bin` and exits 127. The
   adapter therefore makes the discovered path absolute
   WITHOUT resolving symlinks (`Path.absolute()`, not
   `Path.resolve()`), and hashes the sibling `spiceopus.bin`
   as the binary identity, falling back to the launcher
   itself only when no sibling binary exists (e.g. a test
   fake). This was caught by the first adapter run, which
   skipped with `SKIPPED_SOLVER_ABSENT` until the fix; a
   regression test drives a symlinked fake through the same
   path.
4. **SPICE OPUS raw files differ from ngspice's in two small
   ways.** The SPICE3 raw format gains an extra `Sckt.
   naming: from bottom to top` header line, a third column
   on each `Variables:` line (the variable's unit, e.g.
   `frequency grid=3`, `voltage`, `time`), and a blank line
   between points; index lines may also carry a leading
   space (` 0\t...`). The adapter's strict parsers find
   header fields by prefix (never by fixed line number),
   take the variable name as the second whitespace-separated
   field, strip the index, and drop blank body lines — and
   reject a wrong plot name, wrong flags, or a wrong
   variable list, exactly as the ngspice reader does.
5. **The transient grid is non-uniform near the input
   edge.** With 1 ps pulse edges the solver starts at
   2.5e-13 s steps and only settles to the 0.1 us grid after
   ~1 us, so the run has 522 points, not the 501 a uniform
   grid would give (and not ngspice's 529 — each engine
   adapts differently). The target times are therefore read
   by linear interpolation between the bracketing solver
   samples, not by index; the interpolation error is
   bounded by `(h^2/8)*|V''| <= 5e-6 V` for the 0.1 us grid
   (`|V''| = exp(-t/RC)/RC^2 <= 1e10 V/s^2`).

## Adapter

`src/textlayout/solvers/spice_opus_adapter.py` implements the
`SolverAdapter` protocol. `prepare` writes the fixed netlist
(`SpiceOpusProbe.cir`) and its typed input record
(`spice_opus_smoke_input.json`); `execute` discovers the pinned
binary (`TEXTLAYOUT_SPICE_OPUS` — an explicit path or an
install-prefix directory — then `spiceopus` on `PATH`, then
the repository `.tools` tree and every
`$HOME/.cache/textlayout-*` directory, including the
`*/bin/spiceopus` layout of the isolated install), verifies
the version with the stdin `version` probe (expecting
`3.0 r407`, matched as `version:\s*3\.0 r407` over
stdout+stderr), runs `[spiceopus, "-c", "-b", netlist]`
through the shared `run_subprocess` helper (stdout/stderr
retained), parses both ASCII raw files with stdlib only
(strict header, plot names `AC Analysis` / `Transient
Analysis`, flags `complex` / `real`, variable lists
`frequency, v(out)` / `time, v(out)`, strictly increasing
scale, non-finite rejection), and writes the run record
(`spice_opus_run.json`). Missing binary returns
`SKIPPED_SOLVER_ABSENT`, never a fake pass. The assessment
(`assess_spice_opus_run`) recomputes the nearest-fc relative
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
launching (a relative output directory, a bare `spiceopus`
name on `PATH`, or an install-prefix directory all resolve
correctly — the executable path is made absolute without
resolving symlinks, see fact 3); and hashes the sibling
`spiceopus.bin` as the binary identity.

## Execute and inspect

Primary run (2026-12-04, Linux, isolated install): exit code
0, 0.141 s, 41 AC points (100 Hz–1 MHz, 10/decade) and 522
transient points (0–50 us), AC raw 4,153 bytes, sha256
`9f9cc71d2dbe63ffce61dcf70bc4399445ade3431628da59a71dd2a8017d9375`,
tran raw 26,768 bytes, sha256
`e064fa5af50286154f8912bfa118202325fa6beeb6079b9d935b74915d7fb5bf`.
AC: worst `|H|` relative error 5.235987824221713e-16 (at
199526.2314968883 Hz), worst phase absolute error
2.220446049250313e-16 rad (at 10000.00000000001 Hz), `|H|`
monotonic decreasing, nearest-fc point
`f = 15848.93192461115 Hz`,
`|H| = 0.7085869683561582` vs exact `0.7085869683561582`
(relative error 0.0); at 1 kHz `|H| = 0.998031904503645`
vs exact `0.9980319045036448` (relative error
2.2248247167555394e-16). Transient (interpolated at
10/20/30/40/50 us): 0.6321233041003257 / 0.8646668544902527 /
0.9502141329480696 / 0.9816849556789871 / 0.9932623329493878 V
against the exact `1 - exp(-t/RC)` values 0.6321205588285577 /
0.8646647167633872 / 0.950212931632136 / 0.9816843611112658 /
0.9932620530009145 V (worst relative error 4.342955991038666e-06
at 10 us). All 7 gates pass (AC at 1e-6, transient at 1e-3;
the AC gates sit ~2,000,000x above the observed errors, the
transient gate ~230x above). A repeat run from the
repeat-prefix binary reproduces the numbers exactly (same
AC worst error, same 10 us step value; only
`runtime_seconds` differs); the raw files differ only in
the `Date:` header line. The retained raws were
independently re-read from disk (fresh standalone parsers,
15 checks, all pass) and agree with the run record and with
the RC truth within the gates.

Two comparisons were made, and their status is stated
explicitly. **Upstream source comparison:** the exact RC
transfer function and step response above are the source of
truth; they are first-principles, not an upstream file.
**ngspice / Xyce cross-checks (not sources):** ngspice #051
ran the IDENTICAL circuit (series RC low-pass,
`R = 1 kOhm`, `C = 10 nF`, 1 V AC, `.ac dec 10 100 1e6`,
`.tran 0.1u 50u 0 0.1u`) through ngspice 47 and reported
worst `|H|` relative error 5.235987824221713e-16, worst phase
2.220446049250313e-16 rad, nearest-fc `|H| =
0.7085869683561582` vs exact `0.7085869683561582`
(relative error 0.0), and transient worst relative error
1.7845418765477088e-06 (529 solver samples). SPICE OPUS
reports the IDENTICAL AC numbers — the same direct linear
solve at machine precision from a fellow SPICE3 descendant
— and a transient worst relative error of 4.342955991038666e-06
on its own 522-sample grid. Xyce #052 ran the identical
circuit through Xyce 7.10.0 and reported AC worst `|H|`
relative error 3.4891340303485084e-09, worst phase
1.4800561887184926e-09 rad, and transient worst relative
error 1.7856251270730438e-06. This agrees with three engines
simulating the same physics, and is recorded as a
cross-check only.

## Probe

`textlayout doctor` before install: `MISSING` ("not located
on PATH, .tools, or $HOME/.cache/textlayout-*"), reproduced
live with a clean HOME and minimal PATH. After install:
`FOUND` ("executable
/home/hatch/.cache/textlayout-spice-opus/bin/spiceopus",
version 3.0 r407 from the stdin `version` probe). The
inventory probe's `version` field is `None` by design for
this target (it records a version only for importable Python
modules, and SPICE OPUS is an external binary); the pinned
version is read from the binary's stdin version probe by
the adapter's `spice_opus_version()` /
`spice_opus_available()`. The probe spec was corrected (see
above): the bare `executables=("spiceopus",)` entry gained
`env_var="TEXTLAYOUT_SPICE_OPUS"`, the `"spiceopus.exe"`
Windows name, and the install note. Verified in
`docs/progress/evidence/2026-12-04-091400/spice-opus-probe.json`.

## Acceptance record and remaining scope

- Scope: series-RC low-pass probe only, pinned SPICE OPUS
  3.0 r407 (build 2023-08-23, Debian 12 Bookworm amd64,
  download-page tarball
  `spice_opus3v0r407_linux_x86_64.tar.gz`, 33,772,048 bytes,
  sha256
  `3238984426e230be76ecec7296b342298c0e187d72f2d2426f79bc763f22aaa5`,
  SPICE OPUS License Agreement — free use for any purpose,
  verbatim redistribution only, no modification rights, not
  OSI open source; upstream latest published build r407, no
  pin-vs-latest gap; no git commit SHA pin — upstream
  publishes no public repository, so the tarball sha256 is
  the pin) installed as the pinned prebuilt binary
  (60,848,544 bytes, sha256
  `947ef308dcdc250747fd5e652537b55bc12a962e18230e873c348024bb69cc45`;
  the launcher `spiceopus` prints `Program: SpiceOpus (c),
  version: 3.0 r407 x86_64` from the Nutmeg `version`
  command) into an isolated prefix
  (`$HOME/.cache/textlayout-spice-opus`; no host runtime
  prerequisites needed — `ldd` finds all 76 libraries on
  Ubuntu 24.04), run on a series RC low-pass
  (`R = 1 kOhm`, `C = 10 nF`, `RC = 10 us`,
  `fc = 15915.494309189533 Hz`), `.ac dec 10 100 1e6`
  (41 points, AC raw 4,153 bytes, sha256
  `9f9cc71d2dbe63ffce61dcf70bc4399445ade3431628da59a71dd2a8017d9375`)
  plus `.tran 0.1u 50u 0 0.1u` (522 points, tran raw 26,768
  bytes, sha256
  `e064fa5af50286154f8912bfa118202325fa6beeb6079b9d935b74915d7fb5bf`);
  AC worst `|H|` relative error 5.235987824221713e-16 and
  worst phase absolute error 2.220446049250313e-16 rad,
  nearest-fc `|H| = 0.7085869683561582` vs exact
  `0.7085869683561582` (relative error 0.0); transient step
  response interpolated at 10/20/30/40/50 us agrees with
  `1 - exp(-t/RC)` to 4.342955991038666e-06 worst relative;
  all 7 gates pass (AC 1e-6, transient 1e-3); repeat run
  reproduces the numbers exactly; ngspice cross-check on the
  identical circuit gives the identical AC numbers and a
  transient worst of 1.7845418765477088e-06, Xyce cross-check
  3.4891340303485084e-09 / 1.7856251270730438e-06; no JJ
  transient, DC sweep, noise, distortion, Monte Carlo,
  Verilog-A/OSDI device load, XSPICE code model,
  shared-library embedding, GUI, or full-toolkit claim. On
  Linux (Ubuntu 24.04.5 LTS, kernel 7.0.0-44-generic, x86_64,
  AMD EPYC 9D64, 4 CPUs, system Python 3.12.3; isolated
  install under `$HOME/.cache/textlayout-spice-opus`, repeat
  install into a second prefix with the same tarball sha and
  version — the binaries are byte-identical across prefixes
  and give identical simulation numbers).
- Evidence: `docs/progress/evidence/2026-12-04-091400/`
  (`spice_opus_run.json`, `spice_opus_run_repeat.json`,
  `spice-opus-reference-comparison.json`,
  `spice-opus-platform-run.json`, `spice-opus-probe.json`,
  `spice-opus-install.json`, `spice_opus_smoke_input.json`,
  `spice-opus_smoke_case.json`,
  `spice-opus-independent-reread.json`,
  `SpiceOpusProbe.cir`, `SpiceOpusProbe-ac.raw`,
  `SpiceOpusProbe-tran.raw`, `SpiceOpusProbe-ac-repeat.raw`,
  `SpiceOpusProbe-tran-repeat.raw`, `install_spice_opus.sh`,
  `install_spice_opus.log`, `install_spice_opus_repeat.log`,
  `spiceopus.stdout.txt`, `spiceopus.stderr.txt`).
- Remaining scope:
  - A Josephson junction through the adapter (Verilog-A/OSDI
    JJ model or a behavioural B-source RSJ circuit, with the
    settled mean voltage checked against the RSJ truth and
    the pulse-area identity — SPICE OPUS has no native JJ device)
  - DC sweeps, `.op`, noise, distortion, sensitivity and
    Monte Carlo analyses through the adapter (only `.ac`
    and `.tran` are covered)
  - Nutmeg scripting and the `optimize` command through the
    adapter (SPICE OPUS's optimization loop is its headline
    feature; only batch `.ac`/`.tran` are covered)
  - Verilog-A/OSDI device loading through the adapter
    (SPICE OPUS supports OSDI v0.3 models compiled with the
    OpenVAF compiler, #054; only plain SPICE devices are covered)
  - XSPICE code models through the adapter
  - Shared-library embedding through the adapter
  - The SPICE OPUS GUI (Qt5/X11; only console batch mode was run)
  - Windows adapter execution (`spiceopus.exe`; an upstream
    Windows installer exists but was not verified)
  - macOS adapter execution (no upstream macOS build is offered)
  - A CI job that installs SPICE OPUS from the manifest so the
    live test executes in CI (it currently skips in every CI
    job, which installs from the lockfile)
