# PSCAN2 acceptance work — checklist entry 042

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the single-JJ RSJ transient probe only.**
The supported operation is a run of the pinned PSCAN2 1.0.33
Linux package on one fixed netlist: a single overdamped
Josephson junction (RSJ, `rsj(Ic, Rn, C)` with `Ic = 1.0 Iu =
100 uA`, `Rn = 0.7462686567164178 Ru = 5 ohm`, `C = 0`),
DC-biased at `2.0 Iu = 200 uA`, simulated for 1000 PSCAN time
units (PUT) with `DTMax = 0.1` PUT; the node voltage `V(1)` and
the node phase `P(1)` are recorded per step, and the settled
200–1000 PUT window is compared against the first-principles
RSJ truth (mean voltage `<V> = R*sqrt(I^2 - Ic^2) =
866.0254037844386 uV`, voltage swing `[500 uV, 1500 uV]`, and the
flux-quantum pulse-area identity `∫V dt = Delta_phi` in PSCAN
units, where `dphi/dt = V` exactly). No SFQ logic cell, no JTL,
no SQUID, no noise source, no parameter sweep, no margins /
optimisation, no GUI, and no full-toolkit claim is covered.

## Pinned source and scope

Upstream is PSCAN2 (`pscan2sim.org`, by Pavel Shevchenko), the
catalog `source_hint` (`pscan2sim`), confirmed — as a website,
not a GitHub repository — pillar 5 (Superconducting Electronics
& RSFQ SPICE Engines). There is no canonical GitHub repository
for PSCAN2: a GitHub search finds only an empty `GD-go/PSCAN2`
(size 0), `tangzheng1/PSCAN2020` (a simulation-study code base,
MIT), `djca/pscan2_xschem` (an XSCHEM library), and
`levochkinanna/JTWPA_Numerical_Simulations` (a user of PSCAN2).
Distribution is through the site's download listing
(`downloads.html` embeds `cgi-bin/listdir.pl`). PSCAN2 is the
superconductor circuit simulator for SFQ/RSFQ electronics,
implemented as a Python module plus a KLU-based sparse solver:
it reads SPICE-style netlists (`.cir`) plus circuit-definition
files (`.hdl`), and performs transient simulation of Josephson
junction circuits with the RSJ junction model, parameter
expressions, hierarchical subcircuits, SFQHDL rules, margins,
and optimisation, through a Python module (`pscan2`) with a
PyQt GUI (`python -m pscan2.gui`). It is therefore an
independent upstream project in its own right — not JoSIM
(checklist #041, a C++ transient SPICE with its own engine),
and not WRspice / JSIM (checklist #043–#046, separate items):
this adapter drives PSCAN2's own transient engine — the
isolated Python 3.8 interpreter runs a driver that calls
`pscan2.initialize` / `TimeStep` on one fixed netlist, and the
adapter parses the JSON trace it writes back with stdlib only.
The exact numbers are the point: the RSJ mean voltage is
866.0254 uV, the voltage swings exactly between 500 uV and
1500 uV, and each `2*pi` phase slip carries exactly one flux
quantum.

- Canonical upstream: `http://www.pscan2sim.org` (index,
  `downloads.html`, `install.html`, `cgi-bin/listdir.pl`).
- Version: **PSCAN2 1.0.33**, the upstream latest *Linux* build
  (`pscan2-1.0.33-py38_0.tar.bz2`, listed 2021-11-10,
  1,496,971 bytes, sha256
  `09ebd72267fdc6e8d5dd5c892686523a487372e49f8f50ffc00c5661
  047c49aa`). There is **no commit SHA pin** (no public
  repository exists); the pin is the tarball sha256. There is a
  pin-vs-latest gap to record, not a stale choice: the Windows
  builds reach **1.0.36-py312 (2025-03-22)**, but no Linux build
  above 1.0.33 exists, so 1.0.33 is the Linux latest. Older
  Linux builds are 1.0.30-py38 (2021-10-10) and 1.0.23-py37
  (2019-12-13); the source tarball is
  `pscan2_1.0.23.src.tar.gz` (2019-12-13, 489,021 bytes, sha256
  `bea5f0b64ea5c037628c204b778b5badb486473377a4111563b70997b
  f9b4596`). The manual is `PSCAN2_UserGuide_ak.pdf`, rev 1.5,
  2022-07-13. The conda package contains the Python module
  `pscan2` (plus the compiled `KLUSolver` and `ElementModels_c`
  cpython-38 extensions) and **no console script at all** — which
  is why the install below creates a `pscan2` launcher, and why
  the probe spec is corrected (see below). Core (non-GUI)
  imports are only numpy/scipy/ply (only `pstest.py` imports
  matplotlib; `gui.py` imports PyQt5). The version string is
  `PSCAN2_VERSION = "1.0.33"`. The package declares
  `python >=3.8,<3.9`, `pyqt>=5`, `pyqtgraph>=0.10`, `qt>=5`.
- Distribution channel checked (2026-12-03): there is NO PSCAN2
  distribution on PyPI — PSCAN2 is distributed as a conda
  package from its own site, not a Python package — so there is
  no `pip-extra` / `pip-pinned` route; the manifest kind is
  `foreign-runtime` (a foreign Python 3.8 runtime plus compiled
  libraries, installed isolated, not a single external binary).
  The install (verbatim in the manifest) uses pinned micromamba
  2.10.0 (7,317,886 bytes, sha256
  `9a97976244929bbae28fb1fae504e74a3e7e6d1932870e3a03321f0
  1b7fbd07b`) to create an isolated conda-forge environment
  (Python 3.8.20, numpy 1.24.4, scipy 1.10.1, ply 3.11),
  extracts the PSCAN2 conda package into that environment's
  site-packages only, and builds SuiteSparse 4.5.3 (the version
  the upstream install page names; 30,006,262 bytes, sha256
  `6199a3a35fbce82b155fd2349cf81d2b7cddaf0dac218c08cb172f9b
  c143f37a`) — only SuiteSparse_config, AMD, BTF, COLAMD, KLU
  (`make library`) — into `$PREFIX/SuiteSparse/lib`. One
  compatibility shim was required and is recorded here:
  KLUSolver links `libsuitesparseconfig.so.5`, while the 4.5.3
  build ships `libsuitesparseconfig.so.4`, so the install adds
  the symlink `libsuitesparseconfig.so.5 ->
  libsuitesparseconfig.so.4.5.3`; KLUSolver uses no
  SuiteSparse_config symbol (`nm -D` verified) and `ldd` is
  clean (0 not found). The launcher `$PREFIX/bin/pscan2` sets
  `LD_LIBRARY_PATH` to `$PREFIX/SuiteSparse/lib` for the child
  only and execs `$PREFIX/env/bin/python`. The install prefix
  is `$HOME/.cache/textlayout-pscan2`; plain `tar` without
  `--no-same-owner` exits non-zero on this VM (restoring
  uid-1001 ownership fails), so the manifest command uses
  `--no-same-owner`. The install was repeated into a second
  prefix (`$HOME/.cache/textlayout-pscan2-repeat`); both give
  the same tarball sha, the same `.so` hashes (KLUSolver
  `cba048372a79c0513754cee58bfd97184974f3595c0ebd12b0928aca2
  9de2228`, ElementModels_c
  `edea47883bc750af03bfb57a91915f94f0bbe30dec11618bb17da67a0
  95fbfd3`), and the same version 1.0.33.
- License: **LGPL-2.1-or-later** — verified from the pinned
  conda package, not assumed. The package's `info/about.json`
  and `info/index.json` both say `"license": "LGPL2"`, and its
  license file `copyright.txt` reads "PSCAN2 is free software;
  you can redistribute it and/or modify it under the terms of
  the GNU Lesser General Public License … either version 2.1 of
  the License, or (at your option) any later version."
  (Copyright (C) 2015, 2016 Pavel Shevchenko.) The source
  tarball carries the same `copyright.txt`. Compatibility
  verdict for **this integration pattern only**, following the
  #014 FastHenry2 analysis (the repository ships no upstream
  code and never links it; the adapter invokes a user-installed
  external program) and the #039 Gmsh / #040 OpenCASCADE
  analyses (private use and running the program carry no
  copyleft obligation): the repository ships no PSCAN2 code; the
  adapter only writes a netlist, a circuit-definition file, and
  a driver, invokes the user-installed launcher as a
  subprocess, and parses the JSON trace it writes back; and the
  manifest installs the upstream package from the upstream site
  for local use only. LGPL-2.1-or-later attaches its copyleft to
  distribution of the library and of works that link it; this
  pattern neither distributes PSCAN2 nor links it (a subprocess
  boundary, no shared address space, no header inclusion), so
  no LGPL source-offer or re-linking duty arises from this
  integration. Anyone who later redistributes PSCAN2 itself (or
  a modified copy) must comply with LGPL-2.1 — retain the
  copyright notice, ship the licence text, and make the
  corresponding source available; that restriction is recorded
  here and in the manifest.
- One correction to the dispatch brief is recorded here, in the
  same spirit as #035 (which found the brief's Gdspy license
  wrong), #039 (which found the brief's Gmsh upstream path and
  license wrong), and #040 (which found the brief's "LGPL"
  unqualified): the brief wrote the PSCAN2 source hint as
  `pscan2sim`, which is correct as far as it goes — it is the
  upstream website, not a GitHub repository — but the
  pre-existing inventory probe spec for this target was wrong,
  in the #037/#040/#041 class of error. It listed executables
  `("pscan2", "pscan")`; no `pscan` executable exists anywhere
  — the upstream conda package ships no console script at all,
  and the module is driven as `python -m pscan2.gui <netlist>`
  or `import pscan2`. The spec is corrected by this item to
  executables `("pscan2",)`, env var `TEXTLAYOUT_PSCAN2`, kind
  `executable`; the install creates the `bin/pscan2` launcher
  the spec now names. See the probe section below.

## Relation to the repository's existing Josephson surfaces

The repository already has two Josephson surfaces:
`src/textlayout/solvers/josephsoncircuits.py`, a
process-isolated JosephsonCircuits.jl adapter that prepares
JPA/JTWPA netlists and invokes Julia for harmonic-balance
S-parameter work, and `src/textlayout/solvers/josim_adapter.py`
(#041), a typed adapter for the JoSIM C++ transient SPICE.
PSCAN2 is complementary, not a duplicate: it is a
Python-module transient simulator for JJ circuits (RSFQ logic,
JTLs, SQUIDs) with SFQHDL rules, margins, and optimisation
through a Python API (`initialize()`, `find()`, `simulate(tseq)`,
`margins()`, `ivcurve()`, `TestVector`, `psfq()`), where
JosephsonCircuits.jl is a frequency-domain harmonic-balance
tool for parametric amplifiers and JoSIM is a separate
C++ transient engine. The three share no code: the PSCAN2
adapter is a new typed adapter
(`src/textlayout/solvers/pscan2_adapter.py`) following the
`SolverAdapter` protocol and the shared evidence contract, and
it does not touch `josephsoncircuits.py` or
`josim_adapter.py`. The same single-JJ circuit was run under
both PSCAN2 and JoSIM as a cross-check (see below); that
comparison is a cross-check only, not a source.

## Three facts found during this item

1. **`pscan2.simulate()` aborts a rule-free circuit at the
   first JJ 2π slip.** `simulate()` is the SFQ-logic
   verification entry point: after every step it runs
   `Circuit.CheckJunctions()`, which reports any Josephson
   junction 2π slip as an "invalid INC" unless an SFQHDL rule
   is waiting for it. A rule-free running junction therefore
   aborts the simulation at the first slip (observed:
   `simulate()` returns False after 13 samples at t = 12.09
   PUT). The driver therefore drives `TimeStep()` directly —
   the pattern upstream's own documented `ivcurve()` uses (it
   sets `DTMax = 1.0` and loops `TimeStep()` with no rule
   check), so this driver follows that precedent with a
   tighter `DTMax = 0.1` PUT cap for trace resolution.
2. **The junction's own Rn is the shunt.** The RSJ model
   `rsj(Ic, Rn, C)` already carries the shunt resistance, so
   adding an external resistor of the same value in parallel
   halves the effective resistance: with an external `r1`
   the observed voltage extrema were exactly half the RSJ
   truth (vmin 0.3726, vmax 1.1195 vs truth 0.7463 / 2.2388).
   The final circuit therefore has no external resistor — the
   netlist is just the current source and the junction.
3. **The pulse-area identity is gated in PSCAN units, not SI.**
   In PSCAN2's dimensionless units `dphi/dt = V` exactly (the
   time unit is defined as `tu = Phi_u / Vu`), so the identity
   is `integral V dt (Vu·tu) = Delta_phi (rad)`. The SI form
   carries the manual's rounded unit definitions (`1 Vu =
   0.67 mV`, `1 tu = 0.49 ps`; `Phi0/2*pi = 0.329e-15 Wb` vs
   CODATA-2018 exact `0.329106e-15 Wb`, a ~0.24%
   unit-definition offset), so the SI identity is recorded
   but not gated. PSCAN2's units (manual Appendix A,
   `psglobals.DimUnits` defaults): flux unit `Phi0/2*pi ≈
   0.329e-15 Wb` (so flux in those units equals the
   superconductor phase in radians); `1 Iu = 0.1 mA`,
   `1 Vu = 0.67 mV`, `1 Ru = 6.7 ohm`, `1 tu = 0.49 ps`.

## Adapter

`src/textlayout/solvers/pscan2_adapter.py` implements the
`SolverAdapter` protocol. `prepare` writes the fixed netlist
(`probe.cir`), the circuit-definition file (`probe.hdl`), the
driver (`run_pscan2_probe.py`), and its typed input record
(`pscan2_smoke_input.json`); `execute` discovers the pinned
launcher (`TEXTLAYOUT_PSCAN2` — a launcher/interpreter path or
an install-prefix directory — then `pscan2` on `PATH`, then
the repository `.tools` tree and every
`$HOME/.cache/textlayout-*` directory), verifies the version
with the `-c "import pscan2; print(pscan2.PscanVersion())"`
probe (expecting `1.0.33`), runs the driver through the shared
`run_subprocess` helper (stdout/stderr retained), parses the
JSON trace with stdlib `json` + `math.fsum` trapezoid
integration, and writes the run record (`pscan2_run.json`).
The launcher sets `LD_LIBRARY_PATH` itself; for a
raw-interpreter fallback the adapter supplies the SuiteSparse
lib dir around the subprocess call and restores the environment
afterwards. Missing launcher returns `SKIPPED_SOLVER_ABSENT`,
never a fake pass. The assessment (`assess_pscan2_run`)
recomputes every relative error and every gate from the
recorded quantities against the predeclared RSJ truth, so a
tampered flag, gate entry, or relative error assesses as
failed.

## Execute and inspect

Primary run (2026-12-03, Linux, isolated install): exit code 0,
10,001 samples on the adaptive grid capped at 0.1 PUT (first
`t = 0`, last `t = 1000.0000000001588` PUT), trace 882,329
bytes, sha256
`93ed2f846ec2ddfd8eb1c6b770912793e5a8417f9410b2704de535d3
2ae30b53`. Settled 200–1000 PUT window (8,000 samples): mean
voltage 865.9488 uV (RSJ 866.0254 uV, relative error
8.847e-05), voltage integral 1033.839453597115 Vu·tu against
`Delta_phi = 1033.8446170855652 rad` (relative error
4.994e-06), sampled extrema 0.7462686048402247 Vu / 2.238809631879576 Vu
(500 uV / 1500 uV, relative errors 6.95e-08 / 1.64e-06),
phase monotonic in the window, max step 0.1 PUT. All 7 gates
pass at the 1% threshold (~113x above the observed
mean-voltage error, ~2000x above the observed pulse-area
error). A repeat run in a fresh output dir is byte-identical
(same trace sha256) with identical numbers. The retained trace
was independently re-read from disk (fresh parse, 23 checks,
all pass) and agrees with the run record exactly and with the
RSJ truth within the gates.

Two comparisons were made, and their status is stated
explicitly. **Upstream source comparison:** upstream's shipped
`ivcurve.zip` test1 circuit (RSJN model) was reproduced via
`pscan2.ivcurve()` at `I = 2.0 Iu`: observed 3.9476724179258427
Vu vs the shipped `curve.txt` 3.9513334236979296 Vu (forward
sweep; back sweep 3.951259671664125), relative error
9.265e-04. RSJN is nonlinear, so 3.95 Vu differs from the
linear-RSJ value 8.66 Vu — the comparison is against the
upstream file, not RSJ theory. **JoSIM cross-check (not a
source):** the same single-JJ circuit under JoSIM #041 gives a
mean of 866.0521 uV; PSCAN2 gives 865.9488 uV; relative
difference 1.193e-04. This agrees with both engines simulating
the same physics, and is recorded as a cross-check only.

## Probe

`textlayout doctor` before install: `MISSING` ("not located on
PATH, .tools, or $HOME/.cache/textlayout-*"), reproduced live
with a clean HOME and minimal PATH. After install: `FOUND`
("executable /home/hatch/.cache/textlayout-pscan2/bin/pscan2").
The inventory probe's `version` field is `None` by design for
this target (it records a version only for importable Python
modules, and PSCAN2 is an external launcher); the pinned
version is read from the launcher's `-c` probe (`1.0.33`) by
the adapter's `pscan2_version()` / `pscan2_available()`. The
corrected probe spec (executables `("pscan2",)`) is verified by
the real probe behaviour in `docs/progress/evidence/2026-12-03-170914/
pscan2-probe.json`.

## Acceptance record and remaining scope

- Scope: single-JJ RSJ transient probe only, pinned PSCAN2
  1.0.33 Linux conda package (`pscan2-1.0.33-py38_0.tar.bz2`,
  sha256
  `09ebd72267fdc6e8d5dd5c892686523a487372e49f8f50ffc00c5661
  047c49aa`, LGPL-2.1-or-later; Windows latest 1.0.36, Linux has
  no newer build), single overdamped JJ (RSJ, Ic 1.0 Iu =
  100 uA, Rn 0.7462686567164178 Ru = 5 ohm, C = 0), DC-biased
  at 2.0 Iu = 200 uA, transient to 1000 PUT with DTMax 0.1 PUT,
  10,001 samples, settled 200–1000 PUT window (8,000 samples):
  mean 865.9488 uV vs RSJ truth 866.0254 uV (rel 8.85e-05),
  pulse-area identity rel 4.99e-06, extrema 500/1500 uV, all 7
  gates at 1%, repeat run byte-identical; upstream ivcurve
  reproduced within 9.3e-04; JoSIM cross-check within 1.2e-04;
  no SFQ logic cell, JTL, SQUID, noise, sweep, GUI, or
  full-toolkit claim. On Linux (Ubuntu 24.04.5 LTS, kernel
  7.0.0-44-generic, x86_64, system Python 3.12.3; PSCAN2 Python
  3.8.20; isolated install under `$HOME/.cache/textlayout-pscan2`,
  repeat install into a second prefix with the same tarball
  sha, `.so` hashes, and version).
- Evidence: `docs/progress/evidence/2026-12-03-170914/`
  (`pscan2_run.json`, `pscan2_run_repeat.json`,
  `pscan2-reference-comparison.json`, `pscan2-platform-run.json`,
  `pscan2-probe.json`, `pscan2-install.json`,
  `pscan2_smoke_input.json`, `pscan2-independent-reread.json`,
  `probe.cir`, `probe.hdl`, `run_pscan2_probe.py`,
  `probe_trace.json`).
- Remaining scope:
  - An SFQ logic cell through the adapter (e.g. the upstream
    testnot JTL / NOT cell, with the output pulse area checked
    against Phi0)
  - A SQUID / DC-SFQ converter case through the adapter
  - Noise sources, margins, and optimisation through the adapter
  - `ivcurve()` through the adapter (sweep, not just the one-point
    upstream reproduction done here)
  - The PyQt GUI module (`python -m pscan2.gui`)
  - Windows adapter execution (py312 build 1.0.36)
  - macOS (no upstream build exists)
  - A CI job that installs pscan2 from the manifest so the
    live test executes in CI (it currently skips in every CI
    job, which installs from the lockfile)
