# MFEM acceptance work — checklist entry 018

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the upstream ex1 Poisson probe
only.** The supported operation is a run of the pinned MFEM 4.10
(tag `v4.10`) `ex1` binary on the official upstream example
`examples/ex1` with the upstream mesh `data/inline-quad.mesh`: the
Poisson problem `-Delta u = 1` with homogeneous Dirichlet boundary
conditions on the unit square (`1.0 x 1.0`, `4 x 4` quadrilaterals,
order 1). `ex1` uniformly refines that mesh to at most 50,000
elements (5 levels: 16,384 elements, 129 x 129 vertices, 16,641 true
unknowns) and writes the solution as `sol.gf` next to the refined
mesh. The adapter re-reads those two files independently (stdlib
only, no MFEM import) and compares the computed centre value and the
discrete L2 norm against the exact solution of `-Delta u = 1` on the
unit square, recomputed from first principles as a Fourier sine
series (centre `0.07367135126666945`, L2 norm
`0.04126148960856897`). No electromagnetics, elasticity, fluids,
transient runs, MPI execution, GPU backends, or full-toolkit claim
is covered.

## Pinned source and scope

Upstream is `mfem/mfem` — the catalog `source_hint` `mfem/mfem` is
**correct** (verified 2026-12-03 via GitHub API: the repository
exists, is actively maintained, last push 2026-12-02). MFEM is the
lightweight, general, scalable C++ finite element library from
Lawrence Livermore National Laboratory, covering scalar and vector
finite element discretizations for diffusion, electromagnetics,
elasticity, and fluids. The supported distribution channel here is
a source build from the pinned release tag into an isolated prefix
(no prebuilt Linux binaries are published upstream; the PyPI `mfem`
package is the SWIG Python bindings, a different install surface
that is not used here).

- Canonical upstream: `https://github.com/mfem/mfem`
- Tag: `v4.10` (released 2026-09-01); annotated tag object
  `16b0b814a3ba15a56c7a04e02d047188800cc0bf` pointing at commit
  `d964264cdb9a13e94a201b6c236c7721e0c8765f` (verified 2026-12-03
  via GitHub API and via `git rev-parse HEAD` after a `--branch
  v4.10 --depth 1` clone). This is the newest upstream release as
  of 2026-12-03 (the release list starts at v4.10, 2026-09-01), so
  no newer version is remaining scope yet.
- Version: `4.10` as pinned by the release tag and the makefile
  (`MFEM_VERSION = 41000`, `MFEM_VERSION_STRING = 4.10`). `ex1`
  has no `--version` flag, so the adapter does not read a version
  string from the binary; instead it identifies the binary with
  the `ex1 -h` usage probe (which must name the example's own
  options, `Finite element order` and `Mesh file to use`) and
  records the pinned `4.10` together with the binary sha256.
- License: **BSD 3-Clause** (repository root `LICENSE`,
  Copyright (c) 2010-2026 Lawrence Livermore National Security,
  LLC). Compatibility verdict for **this integration pattern
  only**: the repository ships no MFEM code and never links it;
  the adapter invokes a user-installed isolated build, and the
  manifest builds that install from the pinned source for local
  use only, which the license permits. No MFEM source, object, or
  binary is vendored into this repository.
- System requirements as shipped (upstream INSTALL): a modern C++
  compiler is the only prerequisite for the serial build (MFEM 4.9
  and later require C++17); the parallel build additionally needs
  MPI, hypre, and METIS. The verification machine provides g++
  13.3.0 and GNU Make 4.3; the minimal serial build used here
  needs no MPI, no hypre, no METIS, no GPU, and no SuiteSparse.

## Relation to the repository's existing MFEM surfaces

This item does not invent the MFEM integration. The repository
already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 18,
  `modules=("mfem",)`, `executables=("mfem",)`, kind
  `python+executable`. No adapter, bridge, or solver surface for
  MFEM existed anywhere in the repository.

What was missing, and what this item supplies: the source/license
review (this document), the corrected probe spec (the C++ library
ships no `mfem` Python module and no `mfem` executable; the
deterministic surface is the built example binary `ex1`, probed
as `executables=("ex1",)` with `env_var="TEXTLAYOUT_MFEM"`), the
typed `SolverAdapter`, the plugin manifest, an isolated install
actually built from the pinned release tag, a real execution with
a source-backed numeric comparison, and the `completed.json`
entry.

## Adapter

`src/textlayout/solvers/mfem_adapter.py::MfemAdapter` satisfies
`textlayout.solvers.base.SolverAdapter` (lazy discovery; missing
MFEM returns `SKIPPED_SOLVER_ABSENT`, never a pass). It discovers
the `ex1` binary from `TEXTLAYOUT_MFEM` (a file named `ex1` is
used as-is; a directory resolves to its `ex1` or `bin/ex1`), then
the `ex1` binary on PATH / `.tools` (via
`textlayout.simulation.runners.find_executable`), then the
isolated install at
`$HOME/.cache/textlayout-mfem/install/bin/ex1` and the in-source
build at `$HOME/.cache/textlayout-mfem/src/examples/ex1`.
Identity is checked with `ex1 -h` (exit code 1 with the usage text
on stdout, per upstream `general/optparser.cpp`: `-h` sets the
error flag and `ex1` prints usage and returns 1). Probe:
inventory id 18 (`textlayout doctor` reports `MISSING` before
install, `FOUND` after; verified by the equivalent `shutil.which`
/ cache-glob check in the install record and by CI tests). The
adapter never imports MFEM itself: it runs `ex1` as a subprocess
and independently re-reads the solver-owned `refined.mesh` and
`sol.gf` files.

Fixed smoke case (predeclared): the upstream
`data/inline-quad.mesh` at `v4.10`, verbatim (blob sha
`692520ac53023a058fc983bacb6f92468394f95b`, sha256
`fa0f248d1002d12aa1da2128d4d78e089800396275d9066b0ebaad88df112327`):
an inline `4 x 4` quadrilateral mesh on the unit square
(`sx = 1.0`, `sy = 1.0`). The adapter runs `ex1 -m
inline-quad.mesh -o 1 -no-vis` (no GLVis socket connection) and
parses the stdout size lines (`Number of finite element unknowns`,
`Size of linear system`), then parses `refined.mesh` (MFEM mesh
v1.0: `elements` and `vertices` sections) and `sol.gf` (order-1 H1
grid function, `FiniteElementCollection: H1_2D_P1`, one value per
vertex in mesh order) to extract the centre value at the `(0.5,
0.5)` vertex and the composite-trapezoid discrete L2 norm.

First-principles reference: the case is `-Delta u = 1` with `u =
0` on the boundary of the unit square, whose solution is the
Fourier sine series `u(x, y) = sum_{m,n odd} 16/(m n pi^4
(m^2+n^2)) sin(m pi x) sin(n pi y)`, centre value
`0.07367135126666945` and L2 norm `0.04126148960856897` (both
evaluated with 400 odd modes per direction; the 200-mode centre value
agrees to `1.9e-07` relative and the L2 norm to `1.4e-12` relative, and
the 800-mode centre value differs from the 400-mode value by `2.4e-08`
relative, so the 400-mode tail (~3e-08 at most) is not a source of
error at the gate level). Gates: 16,384 elements, 16,641 vertices,
16,641 true unknowns and linear-system size (pinning the 5-level
uniform refinement), the centre value within `5e-3` relative of
the exact centre, and the discrete L2 norm within `5e-3` relative
of the exact L2 norm
(`GATE_MAX_REL_CENTER_ERROR = GATE_MAX_REL_L2_ERROR = 5e-3`).
The gates sit well above the expected `O(h^2)` discretization
error of the order-1 solution on the 129 x 129 grid (`h = 1/128`)
while still rejecting a wrong mesh, case file, or binary.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-mfem/{src,install,work,tmp}`,
Ubuntu 24.04.5 LTS x86_64, system Python 3.12.3; full command list
in `docs/integrations/plugins/018-mfem.json`, step record in
`docs/progress/evidence/2026-12-03-050517/mfem-install.json`):

- `git clone --branch v4.10 --depth 1
  https://github.com/mfem/mfem.git` (HEAD verified:
  `d964264cdb9a13e94a201b6c236c7721e0c8765f`, the commit the
  `v4.10` annotated tag object `16b0b814a...` points at).
- `make config` in the source tree (serial configuration:
  `MFEM_USE_MPI = NO`; `make status` reports `MFEM_VERSION =
  41000 [v4.10]`).
- `make -j2` (library only, `57` minutes).
- `make ex1 -j2` in `examples/`; `make install
  PREFIX=$HOME/.cache/textlayout-mfem/install` (library and
  headers); `cp examples/ex1 install/bin/ex1` (the install step
  does not install example binaries, so the built `ex1` is copied
  to `install/bin/` for the deterministic probe path).
- `ex1 -h` exits 1 and prints the usage text naming `Mesh file to
  use` and `Finite element order`.
- Installed binaries (sha256): ex1 `9d3bf090f629be08caf4859572945e3a36faedb600f5ae4519bdd5b624c11a56`, libmfem.a
  `e7271e5689ce2e882a627989db2f562ca1cbe84af55d95be442940fe771b4a08`.

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-050517/`):

- `mfem_run.json`: `all_gates_pass: true`; return code 0;
  runtime 0.32 s; 16,384 elements, 16,641 vertices,
  16,641 true unknowns, linear system size 16,641; centre value
  `0.073674896` vs exact `0.07367135126666945` (relative
  error `4.811549224509576e-05`); discrete L2 norm
  `0.04126358018806985` vs exact `0.04126148960856897` (relative error
  `5.066660270178126e-05`).
- `mfem-reference-comparison.json`: independent stdlib-only
  re-read of the retained `mfem.stdout.txt`, `refined.mesh`, and
  `sol.gf` reproduces the run record's numbers exactly, re-derives
  the exact centre value and L2 norm from the Fourier series, and
  confirms the gates pass.
- Repeat determinism: the ex1 case was run 3 times at the pinned
  4.10 install; every run produced the identical parsed numbers.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (BSD-3-Clause; 4.10, tag object `16b0b814a...`, commit
  `d964264c...`; the catalog `source_hint` was correct and is
  confirmed here — upstream is `mfem/mfem`), corrected probe spec
  (`ex1` executable, `TEXTLAYOUT_MFEM`), typed adapter with lazy
  discovery and absent-tool honesty, isolated install reproduced
  from the manifest (source build into
  `$HOME/.cache/textlayout-mfem`), real ex1 execution with the
  first-principles Fourier-series comparison passing, independent
  re-read, Linux platform run with repeat runs.
  Source/license, execution, reference and platform records are
  retained in completed.json. Entry 018 covers only the upstream
  ex1 Poisson probe.
- Remaining scope: electromagnetics (H(curl) problems, e.g. ex3
  with its built-in exact solution) and elasticity; fluid
  dynamics; transient runs; MPI/parallel execution (ex1p and the
  parallel examples); GPU backends (CUDA, HIP, OCCA, RAJA,
  libCEED); higher-order elements (order > 1) and NURBS /
  isogeometric meshes; mesh adaptivity and non-conforming
  refinement; the MFEM Python bindings (PyPI `mfem` package);
  macOS and Windows adapter execution.
