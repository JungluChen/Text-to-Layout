# ATLC acceptance work — checklist entry 030

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the upstream coaxial-line probe
only.** The supported operation is a run of the pinned ATLC
4.6.1 on the coaxial bitmap of the upstream man-page example 1
(`create_bmp_for_circ_in_circ(1)`): `create_bmp_for_circ_in_circ
12 3.9 0 1.0 coaxial_1.bmp` then `atlc coaxial_1.bmp` — a centred
coaxial line, outer diameter 12, inner diameter 3.9, offset 0,
vacuum dielectric (Er = 1.0). The adapter runs the pinned
generator and atlc on that case, independently re-reads the
bitmap (24-bit header, colour census, circle diameters from
pixel areas), parses the one-line atlc result, and compares Zo
against the exact first-principles coaxial value Zo = (eta0 /
2*pi) * ln(D/d), with the generator's own theoretical Zo, the
sqrt(L/C) identity, the propagation velocity against c, and the
analytic C and L as independent consistency gates. No
directional-coupler analysis, no other bitmap generator, no
field bitmaps/binaries, and no full-toolkit claim is covered.

## Pinned source and scope

Upstream is the SourceForge project `atlc` — the catalog
`source_hint` is `null`, which is **correct in the sense that
there is no GitHub source to hint at**: ATLC is not on GitHub;
its canonical home is `https://sourceforge.net/projects/atlc/`
(homepage `http://atlc.sourceforge.net/`), maintained by
Dr. David Kirkby (G8WRB). ATLC is a CAD package for the design
and analysis of electrical transmission lines and directional
couplers of totally arbitrary cross section, with an arbitrary
number of different dielectrics, using a finite-difference
approximation to Laplace's equation on a 24-bit bitmap of the
cross section. It is listed in the FSF Free Software Directory
and packaged by Debian (`atlc` 4.6.1-5, tracker
`tracker.debian.org/pkg/atlc`).

- Canonical upstream: `https://sourceforge.net/projects/atlc/`
- Version: `4.6.1` (latest release on SourceForge; the Axotron
  build notes and the Debian package agree it is the current
  release; no newer release exists as of 2026-12-03). Release
  tarball `atlc-4.6.1.tar.bz2` (1,784,110 bytes), downloaded
  from
  `https://downloads.sourceforge.net/project/atlc/atlc/atlc-4.6.1/atlc-4.6.1.tar.bz2`,
  SHA-256
  `0ad8f9bb2a9c59ed452ffd8fdbad85a53d0c3022e69d479caa4ab9c0a6841321`
  — verified before install, and identical to the Debian
  `atlc_4.6.1.orig.tar.bz2` SHA-256 published on Launchpad,
  which cross-checks the file against an independent mirror.
  `configure.ac` carries `AC_INIT([atlc], [4.6.1],
  [drkirkby@gmail.com])`; the installed binary reports
  `VERSION= 4.6.1` in its result line and `atlc 4.6.1: options
  are:` in its usage header.
- License: **GPL-2.0-or-later** (tarball root `COPYING` carries
  the GPLv2 text; `src/print_copyright.c` states "either version
  2 of the License, or (at your option) any later version", and
  the binary's `-C` output prints the same). SourceForge
  reports GPLv2; the FSF directory concurs. Compatibility
  verdict for **this integration pattern only**: the repository
  ships no ATLC code and never links it; the adapter invokes a
  user-installed isolated build, and the manifest builds that
  install from the pinned upstream tarball for local use only,
  which the license permits. No ATLC source, object, or binary
  is vendored into this repository.
- Distribution channels checked (2026-12-03): there is no
  PyPI, conda-forge, or GitHub release of ATLC — SourceForge
  is the only upstream channel. The Debian/Ubuntu `atlc`
  package installs system-wide and is not used, per the
  isolation contract; the pre-compiled Windows binaries on
  SourceForge are for an outdated version and are not used.
  The pinned channel is the SourceForge 4.6.1 tarball, built
  from source into `$HOME/.cache/textlayout-atlc`.

## Relation to the repository's existing ATLC surfaces

This item does not invent the ATLC integration. The repository
already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 30,
  `executables=("atlc",)`, `env_var="TEXTLAYOUT_ATLC"`, kind
  `executable`. No adapter, bridge, or solver surface for ATLC
  existed anywhere in the repository.

What was missing, and what this item supplies: the
source/license review (this document), the typed
`SolverAdapter`, the plugin manifest, an isolated install
actually built from the pinned tarball, a real execution with
a source-backed numeric comparison, and the `completed.json`
entry. The probe spec needed no change: the isolated install
lands at `$HOME/.cache/textlayout-atlc/bin/atlc`, which the
existing probe's cache-root glob (`*/bin/atlc`) resolves, so
`textlayout doctor` reports `MISSING` before install and
`FOUND` after (verified by the probe simulation in the install
record and by CI tests).

## Adapter

`src/textlayout/solvers/atlc_adapter.py::AtlcAdapter` satisfies
`textlayout.solvers.base.SolverAdapter` (lazy discovery; missing
ATLC returns `SKIPPED_SOLVER_ABSENT`, never a pass). It
discovers the `atlc` binary from `TEXTLAYOUT_ATLC` (a file named
`atlc` is used as-is; a directory resolves to its `bin/atlc`),
then the `atlc` binary on PATH / `.tools` (via
`textlayout.simulation.runners.find_executable`), then the
isolated install at `$HOME/.cache/textlayout-atlc/bin/atlc`.
The companion generator `create_bmp_for_circ_in_circ` is
resolved as the sibling of the discovered `atlc` binary (same
`bin/` directory in the isolated install), falling back to
PATH / `.tools`. Identity is checked by running bare `atlc`
(no arguments), which prints `atlc 4.6.1: options are:` on
stderr and exits 8 (usage); the version is parsed from that
line, so no bitmap is needed for the probe, and it must be
`4.6.1`. The adapter never imports ATLC (there is nothing to
import: it is a C program): it runs the generator and atlc as
subprocesses and independently re-reads the solver-owned
bitmap and stdout line (stdlib only).

Fixed smoke case (predeclared): the upstream man-page example 1
(`create_bmp_for_circ_in_circ(1)`, Debian unstable manpages):
outer diameter 12, inner diameter 3.9, offset 0, vacuum
(Er = 1.0), default bitmap size 4. The generator draws it on a
410 x 410 grid at 0.03 units per pixel (outer diameter 400 px,
inner diameter 130 px). The adapter runs `atlc -s -S` (skip
writing the Ex/Ey/E/V/U/Er field bitmaps and binaries, which
are not evidence for this probe), parses the single result
line, and requires `VERSION= 4.6.1` and Er = 1.0 in it.

First-principles reference: a coaxial line has Zo = (eta0 /
2*pi) * ln(D/d) with eta0 = mu0 * c = 376.73031346177066 ohm
(mu0 = 4*pi*1e-7 H/m exact SI, c = 299792458 m/s), so the exact
Zo is 67.38915325912009 ohm; C = 2*pi*eps0 / ln(D/d) =
49.49818759911642 pF/m (eps0 = 8.8541878128e-12 F/m, CODATA
2018) and L = (mu0 / 2*pi) * ln(D/d) = 224.78601933047992
nH/m. Two independent cross-checks pin the reference down:
the generator itself prints `Zo is theoretically 67.389153
Ohms` on stdout, which agrees with the recomputed exact value
to 3.8e-09 relative; and the man page's documented exact value
67.4358 is 60*ln(D/d) — the textbook approximation eta0/(2*pi)
~= 60 — which differs from the first-principles exact value by
0.069%, exactly the 60-vs-59.9585 ratio. Gates: Zo within 1%
relative of the exact value; sqrt(L/C), v against c, C and L
against their analytic values each within 1%; the generator's
theoretical Zo within 1e-6 relative of the exact value; the
bitmap independently re-read as 410 x 410, 24-bit, exactly
three colours (red live, green ground, white vacuum), inner
diameter 130 +- 2 px, outer diameter 400 +- 2 px
(`GATE_MAX_REL_ZO_ERROR = GATE_MAX_REL_CONSISTENCY_ERROR =
0.01`, `GATE_MAX_REL_THEORY_ERROR = 1e-6`). The gates sit far
above the observed errors (Zo 1.3e-5, consistency 2e-7..6e-5,
theory 3.8e-9) while still rejecting a wrong geometry, case,
or install. The man page's documented atlc value for this case
(67.3667 Ohms, from an older release) is compared for
information only, not gated: the 4.6.1 value 67.390 differs
from it by 0.035%.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-atlc/{bin,share,tmp,work}`,
Ubuntu 24.04.5 LTS x86_64, system Python 3.12.3, gcc 13.3.0;
full command list in `docs/integrations/plugins/030-atlc.json`,
step record in
`docs/progress/evidence/2026-12-03-091900/atlc-install.json`):

- `curl -sL https://downloads.sourceforge.net/project/atlc/atlc/atlc-4.6.1/atlc-4.6.1.tar.bz2`
  (1,784,110 bytes, tarball sha256
  `0ad8f9bb2a9c59ed452ffd8fdbad85a53d0c3022e69d479caa4ab9c0a6841321`,
  verified before extraction).
- `CFLAGS="-g -O2 -fcommon" ./configure
  --prefix=$HOME/.cache/textlayout-atlc && make -j4 && make
  install` (exit 0; about 30 s). Build note: upstream 4.6.1
  predates the gcc >= 10 `-fno-common` default — the tentative
  definition of `oddity` in `atlc.c` and
  `swap_conductor_voltages.c` fails to link without it (first
  build attempt failed at the `atlc` link step with
  `multiple definition of 'oddity'`). No upstream source was
  patched; `-fcommon` only restores the pre-gcc-10
  common-symbol behaviour.
- Installed `bin/atlc` sha256
  `c20c9b1b3899d1e93f37fd330d9b0a22e9777b98067434d19d769da589969fe1`
  (257,624 bytes); installed
  `bin/create_bmp_for_circ_in_circ` sha256
  `f28f17750f8f030da763045a6ac77a12b303bcfa4dd48034f69dc91e7d41022b`
  (155,640 bytes). `atlc` with no arguments prints `atlc 4.6.1:
  options are:` on stderr.

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-091900/`):

- `atlc_run.json`: `all_gates_pass: true`; return code 0;
  runtime 2.06 s; `coaxial_1.bmp 2 Er=  1.00 Zo=  67.390 Ohms
  C=   49.5 pF/m L=  224.8 nH/m v= 2.998e+08 m/s v_f= 1.000
  VERSION= 4.6.1`; Zo 67.390 vs exact 67.38915325912009
  (relative error 1.2564943154159261e-05); sqrt(L/C) =
  67.39001514626734 (relative error 2.25e-07 against Zo); v =
  2.998e8 m/s vs c (relative error 2.52e-05); C = 49.5 pF/m vs
  analytic 49.49818759911642 (relative error 3.66e-05); L =
  224.8 nH/m vs analytic 224.78601933047992 (relative error
  6.22e-05); generator theoretical Zo 67.389153 vs exact
  (relative error 3.84513066372915e-09).
- `atlc-reference-comparison.json`: independent stdlib-only
  re-read of the retained `atlc.stdout.txt`, the generator
  stdout carried in `atlc_run.json`, and `coaxial_1.bmp`
  reproduces the run record's numbers exactly, re-derives the
  exact Zo/C/L from first principles, and confirms the gates
  pass. Bitmap geometry re-read: 410 x 410, 24-bit, exactly
  three colours (white vacuum 112,336 px, green ground 42,491
  px, red live 13,273 px); inner diameter from the red area
  129.9988787538947 px (nominal 130); outer diameter from
  red + white 399.9129229902918 px (nominal 400); grid
  0.03 units/px, so D = 11.997 (nominal 12).
- Repeat determinism: the atlc run was repeated twice more at
  the pinned 4.6.1 install (primary run plus 2 repeats); all
  three stdout lines are byte-identical (sha256
  `1cbf648ac3528eb38140b83826adc605ad5d0ac9feaa4fd75f5d3280669dd5ad`).
- `atlc-probe.json`: doctor-probe simulation — `MISSING` in a
  synthetic clean environment (empty HOME/.cache, empty PATH
  dir, `TEXTLAYOUT_ATLC` unset), `FOUND` at
  `$HOME/.cache/textlayout-atlc/bin/atlc` after install, via
  the cache root; version probe `atlc 4.6.1: options are:`
  (return code 8, usage).

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (GPL-2.0-or-later; 4.6.1, SourceForge tarball sha256
  `0ad8f9bb...`; the catalog `source_hint` was `null` and is
  confirmed here — upstream is SourceForge, not GitHub),
  typed adapter with lazy discovery and absent-tool honesty,
  isolated install reproduced from the manifest (SourceForge
  tarball built from source into `$HOME/.cache/textlayout-atlc`),
  real coaxial-line execution with the first-principles exact
  coaxial-value comparison passing, independent bitmap and
  stdout re-read, Linux platform run with repeat runs.
  Source/license, execution, reference and platform records are
  retained in completed.json. Entry 030 covers only the
  upstream coaxial-line probe.
- Remaining scope: directional-coupler analysis (odd/even-mode
  impedances, `design_coupler`); the other bitmap generators
  (rectangular, stripline, microstrip couplers); field
  bitmaps/binaries (Ex, Ey, E, V, U, Er) and `readbin`
  post-processing; eccentric-coax and other cross sections;
  macOS and Windows adapter execution.
