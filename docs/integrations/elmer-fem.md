# Elmer FEM acceptance work — checklist entry 017

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the upstream AnalyticalTest Poisson
probe only.** The supported operation is a run of the pinned Elmer
26.2.1 (release tag `release-26.2.1`) binaries on the official
upstream test case `fem/tests/AnalyticalTest`: a steady-state 1D
heat equation (Poisson equation) on a unit beam (`1.0 x 0.1`, 100 x
2 linear elements) with unit heat source, unit conductivity, and
`T = 0` at both ends. The analytic solution is the parabola
`T(x) = 0.5 * x * (1 - x)` (peak `0.125` at `x = 0.5`), and
ElmerSolver itself compares the computed solution against that
analytic solution and against the pinned reference norm
`9.083405E-02` — the exact discrete RMS of the analytic parabola
over the mesh nodes — writing `TEST.PASSED` with `1` when both
comparisons pass. No electrostatics, magnetostatics,
structural-mechanics, fluid-dynamics, transient, MPI, ElmerGUI, or
full-toolkit claim is covered.

## Pinned source and scope

Upstream is `ElmerCSC/elmerfem` — the catalog `source_hint`
`ElmerCSC/elmerfem` is **correct** (verified 2026-12-03 via GitHub
API: the repository exists, is actively maintained, last push
2026-12-02). Elmer FEM is the open-source multiphysics
finite-element suite from CSC — IT Center for Science (Finland),
covering fluid dynamics, structural mechanics, electromagnetics,
heat transfer, and acoustics. The supported distribution channel
here is a source build from the pinned release tag into an
isolated prefix (no prebuilt Linux binaries are published upstream:
the `bin/linux` directory on the CSC file server holds only a
readme; no conda-forge package exists; the Ubuntu PPA installs
system-wide and is not used).

- Canonical upstream: `https://github.com/ElmerCSC/elmerfem`
- Tag: `release-26.2.1` ("Elmer FEM v26.2.1", released 2026-04-29);
  annotated tag object `38fbce9fa264cb4b6f740cc045f1e8fbb876e06e`
  pointing at commit `a19504ac53ec222e3355e182b08f2ff280c2203a`
  (verified 2026-12-03 via GitHub API and via `git rev-parse HEAD`
  after a `--branch release-26.2.1 --depth 1` clone). This is the
  newest upstream release as of 2026-12-03 (the release list starts
  at v26.2.1, 2026-04-29), so no newer version is remaining scope
  yet.
- Version: `26.2` as reported by `ElmerSolver --version` (`Version:
  26.2-... (Rev: ...)`); the CMake version is major.minor only
  (`ELMER_FEM_MAJOR_VERSION 26`, `ELMER_FEM_MINOR_VERSION 2`), so
  the binary reports `26.2` for the `26.2.1` release. The adapter
  pins the binary-reported `26.2` together with the release tag and
  commit above.
- License: **GNU General Public License v2 or later**
  (`GPL-2.0-or-later` for the program overall). The repository root
  `LICENSE.md` is the GPL v2 text; `license_texts/LICENSES` states
  the program is redistributable "under the terms of the GNU General
  Public License ... either version 2 of the License, or (at your
  option) any later version"; the licensing policy
  (`license_texts/ElmerLicensePolicy.md`) records the mixed layout:
  the ElmerSolver main library (`libelmersolver`, `fem/src/*.F90`)
  and the `matc`/`fhutiter` libraries are LGPL-2.1-or-later, while
  ElmerGUI, ElmerGrid, and most physical solver modules are
  GPL-2.0-or-later. Compatibility verdict for **this integration
  pattern only**: the repository ships no Elmer code and never
  links it; the adapter invokes a user-installed isolated build,
  and the manifest builds that install from the pinned source for
  local use only, which the license permits. Distributing Elmer
  itself (or a derivative work built on it) would engage the GPL
  copyleft terms; that restriction is recorded here and in the
  manifest, and no Elmer source, object, or binary is vendored
  into this repository.
- System requirements as shipped (upstream Ubuntu compilation
  instructions): CMake, a C/C++/Fortran toolchain, BLAS/LAPACK
  development files; the minimal serial build used here needs no
  MPI runtime, no GUI libraries, no netCDF/MUMPS, and no GPU. The
  verification machine provides CMake 3.28.3 and GCC 13.3.0; the
  Fortran compiler and BLAS/LAPACK/OpenMPI development files were
  installed via apt as build prerequisites only (see the manifest).

## Relation to the repository's existing Elmer surfaces

This item does not invent the Elmer integration. The repository
already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 17,
  `executables=("ElmerSolver", "ElmerGrid")`,
  `env_var="TEXTLAYOUT_ELMER"`, kind `executable`. No adapter,
  bridge, or solver surface for Elmer existed anywhere in the
  repository.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually built from the pinned
release tag, a real execution with a source-backed numeric
comparison, and the `completed.json` entry.

## Adapter

`src/textlayout/solvers/elmer_adapter.py::ElmerAdapter` satisfies
`textlayout.solvers.base.SolverAdapter` (lazy discovery; missing
Elmer returns `SKIPPED_SOLVER_ABSENT`, never a pass). It discovers
the ElmerSolver binary from `TEXTLAYOUT_ELMER` (a file named
`ElmerSolver` is used as-is; a directory resolves to its
`bin/ElmerSolver`), then the `ElmerSolver` binary on PATH / `.tools`
(via `textlayout.simulation.runners.find_executable`), then the
isolated install at
`$HOME/.cache/textlayout-elmer/install/bin/ElmerSolver`; ElmerGrid
is found as the `bin/` sibling of the discovered solver, then on
PATH / `.tools`, then in the isolated install. Version is read from
`ElmerSolver --version` (`26.2`). Probe: inventory id 17
(`textlayout doctor` reports `MISSING` before install, `FOUND`
after; verified by the equivalent `shutil.which` / cache-glob
check in the install record and by CI tests). The adapter never
imports Elmer itself: it runs ElmerGrid and ElmerSolver as
subprocesses and reads the solver-owned `TEST.PASSED` file and
stdout log.

Fixed smoke case (predeclared): the upstream
`fem/tests/AnalyticalTest` inputs at `release-26.2.1`, verbatim:
`beam.grd` (blob sha
`7938b2cfa5a681082f5f926ef5a93bd6dd15701d`, sha256
`e1cc08c382b62ce1c9f7b6c945fac8d3eba63d2c5aa1e4d217658f50ee05d1f6`),
`case.sif` (blob sha
`3ea22a163d5ca37e51c0fff1bf9134f4d25bd0c3`, sha256
`c9dc85324e60e6ae29f99bede087edf0795750ca131ce324cae0ff955a8847cf`),
and `ELMERSOLVER_STARTINFO` (`case.sif`). The mesh is the
structured ElmerGrid input for the unit beam (`1.0 x 0.1`,
`Element Divisions 1 = 100`, `Element Divisions 2 = 2`, linear
quadrilaterals); the case is steady-state HeatEq with `Heat Source
= 1.0`, `Heat Conductivity = 1.0`, `T = 0` at the left (`x = 0`)
and right (`x = 1`) boundaries, and the solver's own `Reference
Norm = Real 9.083405E-02` plus `Reference Solution = Variable
"Coordinate 1" Real MATC "0.5*tx*(1-tx)"` comparison. The adapter
runs `ElmerGrid 1 2 beam` (creating `beam/`), then bare
`ElmerSolver` (which reads `ELMERSOLVER_STARTINFO`), with
`ELMER_HOME`/`ELMER_LIB` pointed at the isolated install's
`share/elmersolver` tree when it exists (mirroring upstream's own
test harness), and parses the solver's stdout for its
`CompareToReferenceSolution` lines.

First-principles reference: the case is `-T'' = 1` with `T(0) =
T(1) = 0`, whose solution is `T(x) = 0.5*x*(1-x)`, peak `0.125`
at `x = 0.5`. The discrete RMS of that parabola over the 101
x-nodes is `0.09083405198492468`, which is the upstream Reference
Norm `9.083405E-02` to the eight digits the case file records
(relative difference `2.2e-8`) — so the reference norm is not an
arbitrary regression value but the exact analytic RMS on this
mesh. The continuous RMS is `sqrt(1/120) = 0.09128709291752768`;
the discrete value differs from it by `0.50%`, which is the
trapezoidal-node weighting of the 100-division mesh, not a solver
error. Gates: `TEST.PASSED` must read `1`, both of ElmerSolver's
comparisons must print `PASSED`, `PASSED all 1 tests!` must appear,
the relative norm error must be `<= 1e-4`, the computed solution
RMS must agree with the printed analytic RMS within `1e-4`
relative, and the printed analytic RMS must agree with the
first-principles discrete RMS within `1e-4` relative
(`GATE_MAX_REL_NORM_ERROR = GATE_MAX_REL_SOLUTION_RMS_ERROR =
1e-4`). The gates sit 10x above ElmerSolver's own default
tolerance (`1e-5`) while still rejecting a wrong mesh, case file,
or binary.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-elmer/{src,build,install,work,tmp}`,
Ubuntu 24.04.5 LTS x86_64, system Python 3.12.3; full command list
in `docs/integrations/plugins/017-elmer-fem.json`, step record in
`docs/progress/evidence/2026-12-02-184417/elmer-install.json`):

- `git clone --branch release-26.2.1 --depth 1
  https://github.com/ElmerCSC/elmerfem.git` (HEAD verified:
  `a19504ac53ec222e3355e182b08f2ff280c2203a`, the commit the
  `release-26.2.1` annotated tag object `38fbce9f...` points at).
- `sudo apt-get install -y --no-install-recommends gfortran
  libopenmpi-dev libblas-dev liblapack-dev` (gfortran
  4:13.2.0-7ubuntu1, libopenmpi-dev 4.1.6-7ubuntu2, libblas-dev and
  liblapack-dev 3.12.0-3build1.1; cmake 3.28.3 and GCC 13.3.0 were
  already present). The apt frontend lock on this VM is held
  nearly continuously by the runtime's own package replay, so the
  install was retried in a tight loop (53 attempts, success at
  18:28 UTC); no lock was killed or forced.
- `cmake -S src -B build -DCMAKE_BUILD_TYPE=Release
  -DCMAKE_INSTALL_PREFIX=$HOME/.cache/textlayout-elmer/install
  -DWITH_ELMERGUI:BOOL=FALSE -DWITH_MPI:BOOL=FALSE
  -DWITH_ElmerIce:BOOL=FALSE -DWITH_OpenMP:BOOL=TRUE`
  (Fortran GNU 13.3.0; serial build, no MPI, no GUI, no Elmer/Ice).
- `cmake --build build --parallel 2` (~16 minutes, 334 targets),
  then `cmake --build build --target preinstall --parallel 2`,
  then `cmake --install build`. The `preinstall` step is required:
  a bare `cmake --install` fails with `file INSTALL cannot find
  .../matc/src/CMakeFiles/CMakeRelink.dir/libmatc.so`, because the
  install step's relink copies are produced by that target.
- `ElmerSolver --version` exits 0 and prints `MAIN: Version:
  26.2-unknown (Rev: a19504a, Compiled: 2026-12-02)`; `ElmerGrid`
  prints `Version: 26.2 (Rev: NA, Compiled: NA)`.
- Installed binaries (sha256): ElmerSolver
  `68f5f41b7d8e657f2541c5919b76479826d46c51316e111a64d568ab60e55633`,
  ElmerGrid
  `81db06d4b040f6ad9c5d4cea0ee6d9d0015021131c24b1011a57bee61d5066ec`.

Smoke run, 2026-12-02 (evidence in
`docs/progress/evidence/2026-12-02-184417/`):

- `elmer_run.json`: `all_gates_pass: true`; `TEST.PASSED` reads
  `1`; ElmerSolver prints `Solver 1 PASSED: Norm =
  9.08340520E-02 RefNorm = 9.08340500E-02`, `Relative Error to
  reference norm: 2.185219E-08`, `Solver 1 PASSED: Solution =
  9.08340520E-02 RefSolution = 9.08340520E-02`, and `PASSED all 1
  tests!` (the test count is per solver, so the two comparisons in
  solver 1 count as one test); return code 0; runtime 0.39 s;
  mesh 303 nodes, 200 4-node elements, bounding box X:[0,1]
  Y:[0,0.1].
- The full-precision `HeatSolve: Result Norm :
  9.0834051984922837E-002` in the stdout agrees with the
  first-principles discrete RMS `0.09083405198492468` to
  `1.8e-18` absolute — the linear-element solution is exact at the
  mesh nodes, as 1D Poisson theory predicts for a constant
  source — so the `2.19e-08` relative error against the pinned
  `9.083405E-02` is entirely the eight-digit rounding of the
  reference norm in the case file, not a solver error.
- `elmer-reference-comparison.json`: independent stdlib-only
  re-read of the retained `elmer.stdout.txt` reproduces the run
  record's numbers, re-derives the analytic RMS from first
  principles, and confirms `TEST.PASSED` reads `1`.
- Repeat determinism: the AnalyticalTest case was run 4 times at
  the pinned 26.2.1 install (one initial probe plus three
  evidence-builder runs); every run produced the identical parsed
  numbers and `TEST.PASSED` content, and the three evidence runs
  additionally produced identical mesh-header hashes.

Two install notes found while building the case, documented here so
the next reader does not re-discover them:

1. **The bare `cmake --install` fails on the relink step.** See
   the `preinstall` note above; the manifest records the working
   sequence.
2. **The apt frontend lock is held by the runtime replay.**
   Retrying `apt-get install` in a tight loop (a few seconds
   apart) eventually lands in a gap; never kill the replay or
   remove a lock file.
3. **`PASSED all 1 tests!`, not 2.** `CompareToReferenceSolution`
   counts one test per solver, even though solver 1 performs two
   comparisons (norm and solution); the adapter's
   `EXPECTED_TEST_COUNT` is 1.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (GPL-2.0-or-later overall, ElmerSolver library LGPL-2.1-or-later,
  distribution restriction recorded and scoped to
  external-binary invocation; 26.2.1, tag object `38fbce9f...`,
  commit `a19504ac...`; the catalog `source_hint` was correct and
  is confirmed here — upstream is `ElmerCSC/elmerfem`), typed
  adapter with lazy discovery and absent-tool honesty, isolated
  install reproduced from the manifest (source build into
  `$HOME/.cache/textlayout-elmer`), real AnalyticalTest execution
  with the solver's own reference comparison and the analytic
  parabola gate passing, independent re-read, Linux platform run
  with repeat runs. Source/license, execution, reference and
  platform records are retained in completed.json. Entry 017
  covers only the upstream AnalyticalTest Poisson probe.
- Remaining scope: electrostatics (incl. capacitance extraction
  for quantum-chip geometries) and magnetostatics; structural
  mechanics; fluid dynamics; transient runs; MPI/parallel
  execution; ElmerGUI-driven cases; Elmer/Ice; mesh adaptivity and
  higher-order elements; macOS and Windows adapter execution.
