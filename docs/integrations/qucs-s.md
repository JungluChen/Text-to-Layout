# Qucs-S acceptance work — checklist entry 022

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the qucsator RC AC-sweep probe only.**
The supported operation is a run of the pinned qucsator 1.0.8
backend (shipped as `qucsator_rf` inside the Qucs-S 26.2.0 Linux
AppImage) on the probe netlist `qucs_rc_ac.net`: a series RC
low-pass (R = 1 kOhm, C = 10 nF, Vac 1 V) with an AC log sweep
from 1 kHz to 1 MHz, 101 points. The adapter reads the Qucs
dataset the solver writes (`qucs_rc_ac.dat`), cross-checks it
against the `NOTIFY: AC1: solving AC netlist` stdout line and
the echoed netlist lines, recomputes the transfer function
H(f) = out.v/in.v, and compares it against the exact
first-principles RC values (H(f) = 1/(1 + j\*2\*pi\*f\*R\*C)),
with the source-current KCL check |V1.i| = |in.v - out.v|/R as
a second, independent consistency gate. No GUI, ngspice/Xyce/
SpiceOpus kernel, transient, S-parameter, noise, or
full-toolkit claim is covered.

## Pinned source and scope

Upstream is `ra3xdh/qucs_s` — the catalog `source_hint`
`ra3xdh/qucs_s` is **correct** (verified 2026-12-03 via
GitHub API: the repository exists, is actively maintained, last
push 2026-12-01). Qucs-S is the open-source, GPL-2.0 Qt circuit
simulation program with SPICE kernels, covering schematic
capture, passive and active device models, and the simulation
kernels Ngspice (recommended), Xyce, SpiceOpus, and Qucsator
(non-SPICE). The supported distribution channel here is the
pinned Linux AppImage install into an isolated cache directory
(see below for why the other channels are not used).

- Canonical upstream: `https://github.com/ra3xdh/qucs_s`
- Tag: `26.2.0` (released 2026-12-01); the tag is annotated
  (tag object `1887960835fe57ce22c8d3108e7eaa7eb22a3e42`) and
  points at commit
  `c0edcb025a4e32269c1203b81f0839996b4fda81` (verified 2026-12-03
  via GitHub API). It is the newest release as of 2026-12-03.
- Version: `26.2.0` as pinned by the release tag and by the
  Linux AppImage `Qucs-S-26.2.0-linux-x86_64.AppImage`
  (43,817,464 bytes, sha256
  `0e0b5b14a90869709efa17231f7ec2c529461fbde0e87ce8190f9c7c201295ba`,
  verified against the release `hashes.sha256` before
  extraction). `qucsator --version` reports `Qucsator 1.0.8`;
  the qucsator backend version is recorded separately from the
  Qucs-S release version because the binary reports only its
  own version. The source tarball `qucs-s-26.2.0.tar.gz` is
  recorded, not used.
- License: **GPL-2.0** (repository root `COPYING` carries the
  GPL-2.0 text; the GitHub API reports `GPL-2.0`).
  Compatibility verdict for **this integration pattern only**:
  the repository ships no Qucs-S code and never imports it; the
  adapter invokes a user-installed isolated AppImage extraction,
  and the manifest installs that environment from the pinned
  release AppImage for local use only, which the license
  permits. No Qucs-S source, object, or binary is vendored into
  this repository.
- Distribution channels checked (2026-12-03): the GitHub
  release carries the Linux AppImage used here, macOS DMGs, and
  Windows installers/zips. A build from the source tarball was
  not used (it would need a Qt/CMake toolchain and a
  distribution build, and the AppImage already pins the exact
  released binaries). The Windows/macOS installers are not used
  because this item runs on Linux only; macOS and Windows are
  remaining scope. No `apt` package was used (no system paths
  are modified by this integration).

## Relation to the repository's existing Qucs-S surfaces

This item does not invent the Qucs-S integration. The
repository already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 22,
  `executables=("qucs-s", "qucsator")`, `env_var="TEXTLAYOUT_QUCS"`,
  kind `executable`. No adapter, bridge, or solver surface for
  Qucs-S existed anywhere in the repository.

What was missing, and what this item supplies: the
source/license review (this document), the typed
`SolverAdapter`, the plugin manifest, an isolated install
actually built from the pinned AppImage, a real execution with
a source-backed numeric comparison, and the `completed.json`
entry. The probe spec needed no change: the thin `qucsator`
launcher installed in the isolated prefix is exactly what the
existing spec probes (`*/bin/qucsator` under
`$HOME/.cache/textlayout-*`).

## Adapter

`src/textlayout/solvers/qucs_adapter.py::QucsAdapter` satisfies
`textlayout.solvers.base.SolverAdapter` (lazy discovery; missing
qucsator returns `SKIPPED_SOLVER_ABSENT`, never a pass). It
discovers the qucsator binary from `TEXTLAYOUT_QUCS` (a file
named `qucsator`/`qucsator_rf`/`qucs-s` is used as-is; a
directory resolves to its `bin/qucsator` or
`usr/bin/qucsator_rf`), then the `qucsator` / `qucsator_rf` /
`qucs-s` binary on PATH / `.tools` (via
`textlayout.simulation.runners.find_executable`), then the
isolated install at
`$HOME/.cache/textlayout-qucs-s/bin/qucsator` (and the extracted
AppImage binary under it). Identity is checked by running that
binary with `--version` (which must report `Qucsator 1.0.8`).
Probe: inventory id 22 (`textlayout doctor` reports `MISSING`
before install, `FOUND` after; verified by the equivalent
`shutil.which` / cache-glob check in the install record and by
CI tests). The adapter never imports Qucs-S itself: it runs
qucsator as a subprocess on the probe netlist and independently
re-reads the solver-owned `qucs_rc_ac.dat` (stdlib only, with
the Qucs `real+jimag` complex-token grammar) plus the
`qucs.stdout.txt` notification line.

Fixed smoke case (predeclared): the series RC low-pass from
the upstream Qucs text-mode tutorial
(`qucs.sourceforge.net/docs/tutorial/textmode.pdf`, chapter 3),
which gives the exact example netlist — `Vac:V1 in gnd U="1 V"
f="1 kHz"`, `R:R1 out in R="1 kOhm"`, `C:C1 out gnd C="10 nF"`,
`.AC:AC1 Type="log" Start="1 Hz" Stop="10 MHz" Points="300"
Noise="no"` — with the sweep window changed to 1 kHz to 1 MHz,
101 points, so the corner frequency
fc = 1/(2\*pi\*R\*C) = 15915.494309189537 Hz falls inside the
sweep. The netlist writes `qucs_rc_ac.dat` (Qucs dataset
`1.0.8`: a 101-point `acfrequency` grid and the `out.v` /
`in.v` / `V1.i` dependent sections). The adapter parses all
three sections, requires the grid to match the ideal log grid
within `1e-9` relative, requires `in.v` to be 1 V at every
point, and requires the stdout AC-solve notification line.

First-principles reference: H(f) = Vout/Vin = 1/(1 +
j\*2\*pi\*f\*R\*C). At f = fc the reactances balance and
|H(fc)| = 1/sqrt(2) = 0.7071067811865476, with H(fc) = 1/(1 +
j) = 0.5 - 0.5j. The KCL check is |V1.i| = |in.v - out.v|/R
(the source current magnitude equals the series-resistor
current magnitude; the sign convention of `V1.i` is not
asserted, only the magnitudes). Gates:
`GATE_MAX_COMPLEX_ERR = GATE_MAX_MAG_ERR = 1e-12`,
`GATE_MAX_PHASE_ERR_DEG = 1e-9`, `GATE_MAX_SOURCE_ERR = 1e-12`,
`GATE_MAX_KCL_ERR_A = 1e-12`. The gates sit well above the
observed error (worst |complex error| `1.5700924586837752e-16`,
worst |magnitude error| `1.1102230246251565e-16`, worst phase
error `1.4210854715202004e-14` deg, worst KCL error
`2.168404344971009e-19` A) while still rejecting a wrong R, C,
sweep, or install.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-qucs-s/{appimage,bin,tmp,work}`,
Ubuntu 24.04.5 LTS x86_64; full command list in
`docs/integrations/plugins/022-qucs-s.json`, step record in
`docs/progress/evidence/2026-12-03-081858/qucs-install.json`):

- Probe before install (2026-12-03 08:15 CST):
  `shutil.which('qucs-s')` and `shutil.which('qucsator')` are
  None; `TEXTLAYOUT_QUCS` unset; no
  `$HOME/.cache/textlayout-qucs-s` directory existed —
  inventory probe id 22 `MISSING`.
- `curl` download of `Qucs-S-26.2.0-linux-x86_64.AppImage`
  (43,817,464 bytes, exit 0; sha256
  `0e0b5b14a90869709efa17231f7ec2c529461fbde0e87ce8190f9c7c201295ba`,
  verified against the release `hashes.sha256` before
  extraction).
- `./qucs-s.AppImage --appimage-extract` (exit 0) into
  `$HOME/.cache/textlayout-qucs-s/appimage/squashfs-root`
  (125M extracted; `qucsator_rf` at `usr/bin/qucsator_rf`,
  sha256
  `436c9a151001f6c530ed59546369641d0ec14170869d54461d0053488de99901`).
- Thin launcher `$HOME/.cache/textlayout-qucs-s/bin/qucsator`
  added in the isolated prefix only (the 26.2.0 AppImage ships
  no `qucsator` executable: the headless simulator backend is
  `qucsator_rf` inside the AppImage; the launcher delegates to
  the pinned extracted binary). `qucsator --version` prints
  `Qucsator 1.0.8`; launcher sha256
  `f7c369c29783ea13ebdc88fd98606e42f0a2353aa4d5ff191dd23d0ea19ddd64`.
- Total install size 208M (AppImage 42M + extracted tree 125M +
  work files).

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-081858/`):

- `qucs_run.json`: `all_gates_pass: true`; return code 0;
  runtime 0.025 s; worst |complex error| over 101 points
  `1.5700924586837752e-16`, worst |magnitude error|
  `1.1102230246251565e-16`, worst phase error
  `1.4210854715202004e-14` deg, max |in.v - 1| `0.0`, worst KCL
  error `2.168404344971009e-19` A; check points: 1 kHz
  H = 0.9960676824071726 - 0.06258477827057168j, grid point
  nearest fc (15848.93192461113 Hz, index 40)
  |H| = 0.7085869683561588 vs exact 0.7085869683561586, 1 MHz
  H = 0.0002532388129651605 - 0.01591146388830294j.
- `qucs-reference-comparison.json`: independent stdlib-only
  re-read of the retained `qucs.stdout.txt`,
  `qucs_rc_ac.dat`, `qucs_rc_ac.net`, and `qucs_run.json`
  reproduces the run record's numbers exactly, re-derives the
  exact transfer function from first principles (R and C
  alone), and confirms the gates pass.
- Repeat determinism: the RC AC-sweep case was run 4 times at
  the pinned 26.2.0 install (the primary run plus 3 repeats);
  every run produced a byte-identical `qucs_rc_ac.dat`
  (sha256
  `f4db9adee60aeaa502e5c2adc598f8e9fe0525de7e3bb025ca94f37e53dfb0f6`).

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (GPL-2.0; 26.2.0, tag `26.2.0`, commit
  `c0edcb02...`; the catalog `source_hint` was correct and is
  confirmed here — upstream is `ra3xdh/qucs_s`), typed adapter
  with lazy discovery and absent-tool honesty, isolated install
  reproduced from the manifest (pinned AppImage into
  `$HOME/.cache/textlayout-qucs-s`), real RC AC-sweep execution
  with the first-principles exact-value comparison passing,
  independent dataset re-read, Linux platform run with repeat
  runs. Source/license, execution, reference and platform
  records are retained in completed.json. Entry 022 covers only
  the qucsator RC AC-sweep probe.
- Remaining scope: the Qucs-S GUI application (`qucs-s`) and
  schematic capture; the ngspice, Xyce, and SpiceOpus kernels;
  transient (`.TR`), S-parameter (`.SP`), harmonic-balance,
  noise, and parameter-sweep analyses; device models beyond R/C
  (diodes, BJTs, MOSFETs, transmission lines); Touchstone /
  dataset conversion via `qucsconv_rf`; macOS and Windows
  adapter execution.
