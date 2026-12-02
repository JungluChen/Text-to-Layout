# AWS Palace acceptance work — checklist entry 011

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the Palace official cavity2d eigenmode
probe only.** The supported operation is a serial run of the pinned
Palace 0.17.0 binary on upstream `examples/cavity2d` (a closed PEC
rectangular cavity, 1.0 m x 0.5 m, relative permittivity 2.08, loss
tangent 0.0004), with the five lowest eigenfrequencies and quality
factors parsed from Palace's own `eig.csv`/`domain-E.csv` and compared
against the closed-form rectangular-cavity values plus the dielectric
quality factor `Q_d = 1 / tan(delta) = 2500`. No quarter-wave resonator
AMR benchmark, driven simulation, electrostatic/magnetostatic
extraction, EPR postprocessing, or full-toolkit claim is covered.

## Pinned source and scope

Upstream is `awslabs/palace` — the catalog `source_hint` is correct
(verified 2026-12-02 via GitHub API). Palace is a parallel 3D finite
element solver for full-wave computational electromagnetics in the
frequency or time domain, built on the MFEM finite element library and
libCEED, developed by the Design and Simulation group in the AWS Center
for Quantum Computing. It is a compiled C++ solver, not a Python
package: there is no PyPI distribution, and it is installed either via
Spack (`spack install palace`) or from source with CMake (the build
downloads and builds MFEM, HYPRE, libCEED, SLEPc/PETSc, SuperLU_DIST
and the other dependencies automatically).

**Version decision (material to this scope): the adapter pins 0.17.0,
not the latest upstream tag.** Upstream's latest release at review time
is v0.20.0 (2026-11-23). The repository already pins 0.17.0 in five
places guarded by `tests/textlayout_suite/test_palace_toolchain_pins.py`
(`external_tools/registry.toml`, `external_tools/palace/spack.yaml`,
`external_tools/palace/README.md`, `scripts/external/_palace_common.py`,
`external_tools/palace/smoke/eigenmode/manifest.json`), plus
`docker/palace.Dockerfile` and `docs/install/palace.md`, and its
internal quarter-wave benchmark module is written against 0.17
(`src/textlayout/solvers/palace/benchmark_v017.py`). Moving the
repository-wide pin to 0.20.0 would require updating the Spack
environment, the Dockerfile, the install guide, and the drift guard
together, and re-validating the benchmark configs against the 0.18–0.20
schema changes; that is a separate toolchain decision, listed under
remaining scope, not part of this item. This item pins the same 0.17.0
the rest of the repository already uses.

- Canonical upstream: `https://github.com/awslabs/palace`
- Default branch: `main`; pinned tag `v0.17.0`, commit
  `12d8069afb5aa9e169a17e303d735e120968e9f2` (verified 2026-12-02 via
  GitHub API; the commit-archive tarball
  `https://github.com/awslabs/palace/archive/12d8069afb5aa9e169a17e303d735e120968e9f2.tar.gz`
  hashes to
  `169f7fe210ea6e771a29bfe0803dd84a774b25b00d2aa3a1f33b9d97a510ff9d`,
  exactly the value already recorded in `external_tools/registry.toml`
  and `docker/palace.Dockerfile`).
- Version: `0.17.0` (release published 2026-06-29). Install docs
  prescribe `spack install palace` for users and the CMake superbuild
  for developers; this item uses the CMake superbuild because Spack is
  not installed on the verification machine and the superbuild is the
  documented developer path.
- License: Apache License 2.0 (`LICENSE`). Apache-2.0 is compatible.
  622 stars / 142 forks (2026-12-02).
- System requirements as shipped (upstream install docs): CMake 3.27+,
  C++20 compiler, C and Fortran compilers, MPI distribution, BLAS and
  LAPACK libraries; CUDA/ROCm only for GPU support. The verification
  machine provides CMake 3.28.3, g++ 13.3.0, gfortran 13.2.0, Open MPI
  4.1.6, and OpenBLAS; `gfortran`, `libopenblas-dev`, and
  `libopenmpi-dev` were installed via apt for this build (system
  prerequisites for any CMake/MPI C++ build, recorded in the install
  evidence; no Palace file touches a system path).

## Relation to the repository's existing Palace surfaces

This item does not invent the Palace integration. The repository
already contains, prior to this item:

- `docs/install/palace.md`: the 0.17.0 + Gmsh 4.15.2 install guide
  (pinned Spack 1.1.0 path, WSL-first).
- `scripts/external/install_palace.py`, `check_palace.py`,
  `run_palace_smoke.py`, `external_tools/palace/spack.yaml`, and the
  smoke manifest: the pinned Spack toolchain whose smoke case is this
  same official `examples/cavity2d` eigenmode example.
- `src/textlayout/solvers/palace/`: the executable Palace eigenmode
  backend (`PalaceBackend`, capability detection, config generation,
  AMR quarter-wave benchmark `benchmark_v017.py`, strict output
  parsers). The backend's `detect_palace()` already resolves the
  binary from `TEXTLAYOUT_PALACE`, PATH, the repository `.tools`
  tree, and `.tools/palace/install.json`.
- Prior execution evidence: a real Palace 0.17.0 Spack build ran the
  cavity2d smoke in CI on 2026-09-23 (run retained under
  `docs/progress/evidence/2026-09-24-031656/`, mode 1
  0.103934328377 GHz, five modes, exit 0, 13.6 s). That evidence was
  never tied to a checklist acceptance: it has no source/license
  review document, no typed `SolverAdapter`, no plugin manifest, and
  no `completed.json` entry. This item supplies exactly those missing
  pieces, plus a fresh local execution on the pinned binary built from
  source on this machine.

The pre-existing experimental comparison sometimes cited for Palace
(an EPR comparison module that never executes the binary) is not part
of this scope and is not relied on for any number below.

## Adapter

`src/textlayout/solvers/palace_adapter.py::PalaceAdapter` satisfies
`textlayout.solvers.base.SolverAdapter` (lazy binary discovery; missing
binary returns `SKIPPED_SOLVER_ABSENT`, never a pass). Probe:
`src/textlayout/integrations/inventory.py` id 11,
`executables=("palace", "palace.exe")`,
`env_var="TEXTLAYOUT_PALACE"`, kind `executable`
(`textlayout doctor` reports `MISSING` before install, `FOUND` after;
verified by the equivalent `shutil.which`/`TEXTLAYOUT_PALACE` check in
the install record and by CI tests).

Fixed smoke case (predeclared): upstream `examples/cavity2d` at the
pinned commit, config `cavity2d.json` (sha256
`a606f861b4ac7dfefdd180dd2b00321f46abb85e08f84227e6f0b2b242a6a75d`) and
mesh `mesh/cavity2d.msh` (sha256
`4ab22f7051abb00e881a9a098d5dcda082dd1fcfde7784f8c2ff3a7c2a95d6f1`),
both hashes taken from the repository's smoke manifest and verified
against the downloaded pinned source tree. The adapter stages copies
of both files, verifies their hashes, runs `palace -serial
cavity2d.json` (one process, no MPI run), and parses
`postpro/eigenmode/eig.csv` and `postpro/eigenmode/domain-E.csv` with
`textlayout.solvers.palace.parser`.

First-principles reference: the cavity is the 1.0 m x 0.5 m rectangle
generated by upstream `examples/cavity2d/mesh/mesh.jl` (defaults
`a = 1.0`, `b = 0.5`) with the config's material (relative
permittivity 2.08, loss tangent 0.0004) and PEC on every boundary
(config attributes [2, 3] cover the bottom edge and the remaining
walls). The PEC rectangular-cavity frequencies are
`f_mn = (c / (2 * sqrt(eps_r))) * sqrt((m / a)^2 + (n / b)^2)` with
`c = 299792458` m/s exactly; the five lowest modes are (1, 0), (0, 1),
(2, 0), (1, 1), (2, 1), with (0, 1) and (2, 0) degenerate. Analytic
frequencies (GHz): 0.10393433454965234, 0.20786866909930468,
0.20786866909930468, 0.23240423724922762, 0.2939706910326818. Analytic
`Q_d = 1 / 0.0004 = 2500`. Gates: max relative frequency error <=
1e-4, max relative Q error <= 1e-3, exactly 5 modes in ascending
order, positive finite domain energy for mode 1. The 2026-09-23 CI
smoke run on the same pinned inputs agreed with the analytic table to
a worst relative frequency error of 5.94e-08 and a Q error of
6.00e-08, so the gates sit roughly three orders of magnitude above the
observed discretisation error while still rejecting a wrong mesh,
config, or binary.

One upstream build note found while building the case, documented here
so the next reader does not re-discover it: Palace 0.17.0 embeds its
version string only from git metadata (`git describe --tags` in
`palace/CMakeLists.txt`); a bare tarball extract reports "UNKNOWN" from
`palace --version`, which the repository's version probe cannot parse.
The isolated build therefore initialises a git repository in the
verified extracted source tree and tags it `v0.17.0` (the commit hash
is local to that scratch repository; the upstream identity remains the
verified source-archive hash). The `PALACE_GIT_COMMIT_ID` CMake
variable does not exist in 0.17.0 (it arrived in a later release), so
it is not passed. The 0.17.0 superbuild also downloads each dependency
with a full `git clone`, so the build is network-bound for its first
phase; two clones had to retry after HTTP/2 stream failures, and the
build sets `git config --global http.version HTTP/1.1` for reliability.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-palace/{src,build,install}`,
Ubuntu 24.04.5 LTS x86_64, Python 3.12.3; full command list in
`docs/progress/evidence/2026-12-02-223210/palace-install.json`):

- Pinned source archive (sha256
  `169f7fe210ea6e771a29bfe0803dd84a774b25b00d2aa3a1f33b9d97a510ff9d`)
  extracted to the isolated source tree; CMake 3.28.3 superbuild,
  Release, install prefix inside the isolated directory,
  `-DPALACE_WITH_MAGMA=OFF` (no GPU toolkit on the machine),
  `-j2` (7.7 GB RAM; kept to two parallel jobs to leave headroom).
  The build took four resumed runs across three VM restarts (each
  restart killed the build and wiped the apt-installed prerequisites,
  which the boot replay restored; the superbuild resumed from its
  stamps each time). The installed binary is
  `install/bin/palace` (launcher script, sha256
  `ad43ec030f51435f32150a5c72cb324ca03083d2ffc2f91405bbf41c6bc2240f` —
  identical to the 2026-09-23 CI run's binary hash) wrapping
  `palace-x86_64.bin` (sha256
  `040dc474c4ddf8954eeb1622c7bd6a093be71c637cf529e82c3ee9e990f1379f`).
- `palace -serial --version` reports 0.17.0 (plain `--version` routes
  through `mpirun`, which refuses to run as root on this machine; the
  adapter's version probe falls back to the serial form); the installed
  binary sha256 is recorded in `palace_run.json`.

Smoke run, 2026-12-02 (evidence in
`docs/progress/evidence/2026-12-02-223210/`):

- `palace_run.json`: `all_gates_pass: true`; mode-1
  frequency 0.103934328377 GHz (analytic 0.10393433454965234 GHz,
  relative error -5.939e-08); five frequencies
  0.103934328377, 0.2078686586233, 0.207868659177, 0.232404226549,
  0.2939706870913 GHz; max relative frequency error
  5.939e-08; max relative Q error 6.447e-08;
  domain energy (mode 1) 1.667820475991e-09 J; return code 0; runtime
  90.0 s, serial (one process).
- The solver converged seven eigenpairs for the five requested; the
  extra two are the real (3,0) (solver 0.3118030002 GHz, analytic
  0.3118030036 GHz) and (3,1) (solver 0.3747406049 GHz, analytic
  0.3747405725 GHz) cavity modes, both inside the frequency gate.
  The acceptance assesses the five lowest frequencies;
  `mode_count_returned: 7` is recorded in `palace_run.json`.
- A second run produced byte-identical `eig.csv` and `domain-E.csv`
  and identical frequencies, quality factors, and domain energy (the
  run records differ only in `runtime_seconds`).
- `palace-reference-comparison.json`: independent standard-library
  re-read of the retained `eig.csv` (no Palace module import),
  analytic frequencies recomputed from the closed-form formula above,
  and comparison against the 2026-09-23 CI smoke run on the same
  pinned inputs: max relative difference vs that run
  2.405e-12 (mode-1 frequency and domain energy identical to that run);
  all gates pass.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (Apache-2.0, 0.17.0, commit `12d8069a...`, source-archive hash
  verified, 0.20.0 deliberately not chased), typed adapter with lazy
  binary discovery and absent-tool honesty, isolated install
  reproduced from the manifest, real cavity2d eigenmode execution
  with all gates passing, first-principles analytic comparison plus
  comparison against the prior CI smoke run, independent re-read,
  Linux platform run with a byte-identical repeat. Source/license,
  execution, reference and platform records are retained in
  completed.json. Entry 011 covers only the official cavity2d
  eigenmode probe.
- Remaining scope: quarter-wave resonator AMR benchmark execution
  under the new adapter (the `PalaceBackend`/`benchmark_v017.py`
  surface is pre-existing and keeps its own evidence; it was not
  re-executed here); driven, electrostatic, magnetostatic, and
  transient Palace problem types; EPR and participation-ratio
  postprocessing; the repository-wide Palace pin move to 0.20.0 (needs
  the Spack environment, Dockerfile, install guide, and drift guard
  updated together); macOS and Windows platform runs; any
  measured-device comparison.
