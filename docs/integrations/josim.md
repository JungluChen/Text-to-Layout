# JoSIM acceptance work — checklist entry 041

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the single-JJ RSJ transient probe only.**
The supported operation is a run of the pinned prebuilt
`josim-cli` 3.1.0 binary on one fixed netlist: a single overdamped
Josephson junction (RCSJ, `RTYPE=0`, `Ic = 100 uA`, `R0 = RN =
5 ohm`, `C = 0`), DC-biased at `200 uA`, simulated for 500 ps on
the uniform 0.05 ps grid; the node voltage `V(1)` and the junction
phase `P(B1)` are printed, and the settled 100–500 ps window is
compared against the first-principles RSJ truth (mean voltage
`<V> = R*sqrt(I^2 - Ic^2) = 866.0254037844386 uV`, voltage swing
`[500 uV, 1500 uV]`, and the flux-quantum pulse-area identity
`∫V dt = (Phi0/2*pi)*Delta_phi`). No SFQ logic cell, no JTL, no
SQUID, no noise source, no parameter sweep, no phase analysis
beyond the printed junction phase, and no full-toolkit claim is
covered.

## Pinned source and scope

Upstream is JoSIM (`github.com/JoeyDelp/JoSIM`), the catalog
`source_hint` (`JoeyDelp/JoSIM`), confirmed, pillar 5
(Superconducting Electronics & RSFQ SPICE Engines). JoSIM is the
open-source transient circuit simulator for superconducting
electronics, including Josephson junctions: it reads SPICE-style
netlists (`.cir`), solves the resulting sparse system with KLU,
and writes voltage / phase / current traces as CSV, DAT, or raw
SPICE output. It implements the RCSJ junction model, parameter
expressions, hierarchical subcircuits, gate-controlled junctions,
and white/colored noise sources, through a command-line
executable (`josim-cli`) and a C++ library (`libjosim`). It is
therefore an independent upstream project in its own right — not
JosephsonCircuits.jl, which the repository already wraps for
JPA/JTWPA harmonic-balance work (`src/textlayout/solvers/
josephsoncircuits.py`, Julia, S-parameters), and not WRspice /
JSIM / PSCAN2 (checklist #042–#046, separate items): this adapter
drives JoSIM's own transient engine — `josim-cli -m 1 -a 1 -o
JoSIMProbe.csv JoSIMProbe.cir` runs the netlist, and the adapter
parses the CSV it writes back with stdlib only. The exact numbers
are the point: the RSJ mean voltage is 866.0254 uV, the voltage
swings exactly between 500 uV and 1500 uV, and each `2*pi` phase
slip carries exactly one flux quantum.

- Canonical upstream: `https://github.com/JoeyDelp/JoSIM`.
- Version: **JoSIM 3.1.0** (GitHub release v3.1.0, tag `v3.1.0`,
  commit `098537c1e59f4e6ac68a207ba716155ce6cf8c34`), the upstream
  latest at review time (GitHub releases list), so there is no
  pin-vs-latest gap. The release ships prebuilt archives per
  OS/CPU; the pinned install is the Linux x86-64 archive
  `JoSIM-v3.1.0-linux-x64-rhel6.tar.gz` (2,435,353 bytes,
  sha256 `ddb1eec2d577defd20c552dbdac2bd194b4d427fc340e69c8e071b5e
  bbb3a17a`, verified against the release's own `.sha256` file
  before install; minimum runtime x86_64, glibc 2.12). Its
  `bin/` holds the single executable `josim-cli` (2,864,680
  bytes, sha256 `62b3c43fbea1ebb57e3685f52f0124e6d0f7b35901dac1
  a7a5c3efa2a622a6f8`), whose banner reads
  `v3.1.0.098537c compiled on Nov  7 2026 at 07:48:28`.
  The archive also ships the C++ library (`lib64/libjosim.a`),
  headers, and docs; the adapter uses only the CLI. The
  release manifest (`MANIFEST.json` in the archive) records the
  same source revision
  (`098537c1e59f4e6ac68a207ba716155ce6cf8c34`) and a clean working
  tree. A source build was checked and rejected as the install
  route: the README build (`cmake -S . -B build/dev` +
  `cmake --build`, C++17 / CMake 3.21+) needs a full toolchain
  and SuiteSparse fetch, while the maintainer-published prebuilt
  archive is the documented install path ("Prebuilt binaries
  can be found here: GitHub Releases") and carries its own
  checksum — pinning the prebuilt archive is stronger provenance
  than an ad-hoc local build.
- Distribution channel checked (2026-12-03): there is NO JoSIM
  distribution on PyPI at all — JoSIM is a C++ program, not a
  Python package — so there is no `pip-extra` / `pip-pinned`
  route; the manifest kind is `external-binary`. The install
  extracts the release archive with `--no-same-owner` into
  `$HOME/.cache/textlayout-josim` (plain `tar xzf` without that
  flag exits 2 on this VM because restoring uid-1001 ownership
  fails, even though every file extracts; the manifest command
  uses `--no-same-owner` so the install exits 0). The binary
  links only system libraries (`librt`, `libm`, `libpthread`,
  `libc` — `ldd` verified), so it has no runtime dependency on
  the archive's `lib64/`. The install was repeated into a
  second prefix (`$HOME/.cache/textlayout-josim-repeat`); both
  extracts give the same binary sha256.
- License: **MIT** — verified from the pinned tag, not assumed.
  The repository at `v3.1.0` ships a `LICENSE` carrying the MIT
  text ("MIT License / Copyright (c) 2020 Johannes Delport /
  Permission is hereby granted, free of charge, to any person
  obtaining a copy ..."), and GitHub repository metadata reports
  `MIT`. Compatibility verdict for **this integration pattern
  only**, following the #014 FastHenry2 analysis (the repository
  ships no upstream code and never links it; the adapter invokes
  a user-installed external binary) and the #039 Gmsh analysis
  (private use and running the program carry no copyleft
  obligation): the repository ships no JoSIM code; the adapter
  only writes a netlist, invokes the user-installed `josim-cli`
  as a subprocess, and parses its CSV output; and the manifest
  installs the prebuilt binary from the upstream release for
  local use only. MIT is permissive in any case — it permits
  use, copying, modification, and distribution with only the
  copyright-notice condition — so there is no copyleft
  obligation to analyse for this pattern at all, and no
  GPL-style source-offer duty arises. Anyone who later
  redistributes the JoSIM binary itself must retain its MIT
  copyright notice; that restriction is recorded here and in
  the manifest.
- One correction to the dispatch brief is recorded here, in the
  same spirit as #035 (which found the brief's Gdspy license
  wrong), #039 (which found the brief's Gmsh upstream path and
  license wrong), and #040 (which found the brief's "LGPL"
  unqualified): the brief wrote the JoSIM source hint as
  `JoeyDelp/JoSIM` with no license claim, which is correct as
  far as it goes — but the pre-existing inventory probe spec
  for this target was wrong, in the #037/#040 class of error.
  It listed executables `("josim-cli", "josim")`; no JoSIM
  release ships an executable named `josim` — the v2.7 and
  v3.1.0 Linux tarballs both contain only `bin/josim-cli`
  (verified by listing both tarballs), and the v3.1.0 README
  build produces `build/dev/josim-cli`. The spec is corrected
  by this item to executables `("josim-cli",)`,
  env var `TEXTLAYOUT_JOSIM`, kind `executable`; see the probe
  section below.

## Relation to the repository's existing Josephson surfaces

The repository already has one Josephson surface:
`src/textlayout/solvers/josephsoncircuits.py`, a
process-isolated JosephsonCircuits.jl adapter that prepares
JPA/JTWPA netlists and invokes Julia for harmonic-balance
S-parameter work. JoSIM is complementary, not a duplicate: it
is a time-domain transient SPICE for JJ circuits (RSFQ logic,
JTLs, SQUIDs), where JosephsonCircuits.jl is a frequency-domain
harmonic-balance tool for parametric amplifiers. The two share
no code: the JoSIM adapter is a new typed adapter
(`src/textlayout/solvers/josim_adapter.py`) following the
`SolverAdapter` protocol and the shared evidence contract, and
it does not touch `josephsoncircuits.py`.

## Three facts found during this item

1. **The RSJ truth is exact for this circuit, not approximate.**
   With `R0 = RN = 5 ohm` the quasiparticle shunt is ohmic at
   every voltage (the subgap/normal resistance interpolation
   collapses to one resistance), and with `CAP = 0` the
   Stewart-McCumber parameter is exactly zero, so the junction
   is overdamped and the RSJ equation `I = Ic*sin(phi) + V/R`
   with `V = (Phi0/2*pi)*dphi/dt` holds exactly. Its
   time-averaged voltage is exactly `<V> = R*sqrt(I^2 - Ic^2)`,
   and the instantaneous voltage swings exactly between
   `R*(I - Ic)` and `R*(I + Ic)`. The observed settled-window
   mean (866.0521 uV) sits 3.1e-5 relative from the analytic
   value, and the sampled extrema are exactly 500 uV / 1500 uV
   at the CSV's 6-significant-figure precision.
2. **The pulse-area identity is model-independent.** Integrating
   the voltage trace over any window gives
   `(Phi0/2*pi)*Delta_phi` with JoSIM's own `PHI_ZERO =
   2.067833831170082e-15 Wb` (`include/JoSIM/Constants.hpp` at
   the pinned tag), because the Josephson relation is definitional
   in any JJ model JoSIM implements. The CODATA-2018 exact value
   `2.067833848e-15` differs by 8e-9 relative, far below every
   gate here; the adapter uses JoSIM's own constant so the check
   tests JoSIM's dynamics, not the CODATA value. Observed
   identity error: 3.9e-6 relative.
3. **The first printed sample is not the initial condition.**
   The CSV's `t = 0` row reads `V = 1.000000e-03 V` (which is
   exactly `R*I`, consistent with `phi = 0`) but `P(B1) =
   0.1012845 rad`, not 0 — the first printed sample is taken
   after the first internal step. All checks therefore use the
   settled 100–500 ps window only, and the pulse-area check
   uses the phase *difference* over that window, which is
   unaffected.

## Adapter

`src/textlayout/solvers/josim_adapter.py` implements the
`SolverAdapter` protocol. `prepare` writes the fixed netlist
(`JoSIMProbe.cir`) and its typed input record
(`josim_smoke_input.json`); `execute` discovers the pinned
binary (`TEXTLAYOUT_JOSIM`, then `josim-cli` on `PATH`, then
the repository `.tools` tree and every
`$HOME/.cache/textlayout-*` directory), runs `josim-cli -m 1
-a 1 -o JoSIMProbe.csv JoSIMProbe.cir` through the shared
`run_subprocess` helper (stdout/stderr retained), parses the
CSV with stdlib `csv` + `math.fsum` trapezoid integration, and
writes the run record (`josim_run.json`). Missing binary returns
`SKIPPED_SOLVER_ABSENT`, never a fake pass. The assessment
(`assess_josim_run`) recomputes every relative error and every
gate from the recorded quantities against the predeclared RSJ
truth, so a tampered flag, gate entry, or relative error
assesses as failed.

## Execute and inspect

Primary run (2026-12-03, Linux, isolated install): exit code 0,
10,000 samples on the uniform 0.05 ps grid (first `t = 0`, last
`t = 499.95 ps`), CSV 390,020 bytes, sha256
`1e8bec9296a8dcbc5bbbe7c8f81e48bb34293c018fce64924853cc504a
b7a5ea`. Settled 100–500 ps window (8,000 samples): mean voltage
866.0521 uV (RSJ 866.0254 uV, relative error 3.086e-05),
voltage integral 3.4637755017e-13 V·s against
`(Phi0/2*pi)*Delta_phi = 3.4637890540e-13 V·s` (relative error
3.913e-06, `Delta_phi = 1052.4844 rad = 167.5081` slips),
sampled extrema exactly 500 uV / 1500 uV (relative error 0.0),
phase monotonic in the window. All 7 gates pass at the 1%
threshold (~300x above the observed mean-voltage error,
~2500x above the observed pulse-area error). A repeat run in a
fresh output dir is byte-identical (same CSV sha256) with
identical numbers. The retained CSV was independently re-read
from disk (fresh parse, 37 checks, all pass) and agrees with
the run record exactly and with the RSJ truth within the gates.

## Probe

`textlayout doctor` before install: `MISSING` ("not located on
PATH, .tools, or $HOME/.cache/textlayout-*"), reproduced live
with a clean HOME and minimal PATH. After install: `FOUND`
("executable /home/hatch/.cache/textlayout-josim/bin/josim-cli").
The inventory probe's `version` field is `None` by design for
this target (it records a version only for importable Python
modules, and JoSIM is an external binary); the pinned version is
read from `josim-cli -v` (`v3.1.0.098537c ...`) by the adapter's
`josim_version()` / `josim_commit()`. The corrected probe spec
(executables `("josim-cli",)`) is verified by the real probe
behaviour in `docs/progress/evidence/2026-12-03-161740/
josim-probe.json`.

## Acceptance record and remaining scope

- Scope: single-JJ RSJ transient probe only, pinned josim-cli
  3.1.0 (tag `v3.1.0`, commit
  `098537c1e59f4e6ac68a207ba716155ce6cf8c34`, MIT; release
  archive sha256
  `ddb1eec2d577defd20c552dbdac2bd194b4d427fc340e69c8e071b5e
  bbb3a17a`; binary sha256
  `62b3c43fbea1ebb57e3685f52f0124e6d0f7b35901dac1a7a5c3efa2a
  622a6f8`), on Linux (Ubuntu 24.04.5 LTS, kernel
  7.0.0-44-generic, x86_64, system Python 3.12.3; isolated
  install under `$HOME/.cache/textlayout-josim`, repeat install
  into a second prefix with the same binary sha256).
- Evidence: `docs/progress/evidence/2026-12-03-161740/`
  (`josim_run.json`, `josim_run_repeat.json`,
  `josim-reference-comparison.json`, `josim-platform-run.json`,
  `josim-probe.json`, `josim-install.json`,
  `josim_smoke_input.json`, `JoSIMProbe.cir`,
  `JoSIMProbe.csv`).
- Remaining scope:
  - An SFQ logic cell through the adapter (e.g. the upstream
    `test/ex_jtl_basic.cir` JTL, with the output pulse area
    checked against Phi0)
  - A SQUID / DC-SFQ converter case through the adapter
  - Noise sources (white/colored) and parameter sweeps
  - Phase analysis (`-a 1` is the default used here; voltage
    analysis `-a 0` cross-check on the same netlist)
  - The C++ library (`libjosim.a`) as a linked consumer
    (headers + CMake config ship in the release archive)
  - The JoSIM 3.1.0 `BETA_C` damping input and capacitor
    initial-voltage features through the adapter
  - macOS and Windows adapter execution (pending CI live-test
    results on those runners)
  - A CI job that installs josim-cli from the manifest so the
    live test executes in CI (it currently skips in every CI
    job, which installs from the lockfile)
