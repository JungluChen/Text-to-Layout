# FEniCS acceptance work — checklist entry 020

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the upstream sine Poisson probe
only.** The supported operation is a run of the pinned DOLFINx
0.11.0 (tag `v0.11.0`) conda-forge Python on the probe script
`poisson.py`: the Poisson problem `-Delta u =
2*pi^2*sin(pi*x)*sin(pi*y)` with homogeneous Dirichlet boundary
conditions on the unit square (`1.0 x 1.0`, `32 x 32` triangles,
continuous Lagrange elements of degree 1, 2,048 cells, 1,089
vertices, 1,089 unknowns), solved with a serial LU solve via
PETSc. The structure follows the upstream DOLFINx demo
`python/demo/demo_poisson.py` at `v0.11.0`. The adapter reads the
`fenics_solution.json` the script writes, cross-checks it against
the `fenics:` line the script prints, and compares the computed
centre value and L2 norm against the exact solution `u =
sin(pi*x)*sin(pi*y)` (centre value `1.0`, L2 norm `0.5`),
recomputed from first principles. No electromagnetics, elasticity,
fluids, transient runs, MPI execution, or full-toolkit claim is
covered.

## Pinned source and scope

Upstream is `FEniCS/dolfinx` — the catalog `source_hint`
`FEniCS/dolfinx` is **correct** (verified 2026-12-03 via GitHub
API: the repository exists, is actively maintained, last push
2026-12-02). FEniCS is the open-source computing platform for
solving partial differential equations with the finite element
method; DOLFINx is its C++/Python problem-solving environment,
covering scalar and vector finite element discretizations for
diffusion, electromagnetics, elasticity, and fluids. The supported
distribution channel here is a conda-forge install of the pinned
release into an isolated prefix (see below for why the other
channels are not used).

- Canonical upstream: `https://github.com/FEniCS/dolfinx`
- Tag: `v0.11.0` (released 2026-06-09); the tag is lightweight, so
  it points directly at commit
  `8abf363ca545c5fe4fe1ed357f407d70dbfe8470` (verified 2026-12-03
  via GitHub API). The newest release tag as of 2026-12-03 is
  `v0.11.0.post0` (2026-06-10, commit
  `fefdb2201b80a8f59527de2d461b9056906661d8`), a post-release of
  `v0.11.0`; conda-forge ships version `0.11.0`, so `v0.11.0` is
  the pinned release and the post-release is noted, not used.
- Version: `0.11.0` as pinned by the release tag and by the
  conda-forge build `py312h347f9e7_101` (sha256
  `8331441562bec57694122efc6f1218fb3cd96d31ef93ab3857a09d833cab8f00`,
  verified via the Anaconda API and via the installed package
  metadata). `dolfinx.__version__` reports `0.11.0`; the bundled
  components report UFL `2026.1.0`, Basix `0.11.0`, FFCx `0.11.0`.
- License: **LGPL-3.0-or-later** (repository root `COPYING.LESSER`
  carries the LGPL-3.0 text with `COPYING` carrying the GPL-3.0
  text it incorporates; source files carry
  `SPDX-License-Identifier: LGPL-3.0-or-later`; conda-forge
  metadata reports `LGPL-3.0-or-later`). Compatibility verdict for
  **this integration pattern only**: the repository ships no
  DOLFINx code and never links it; the adapter invokes a
  user-installed isolated conda environment, and the manifest
  installs that environment from the pinned conda-forge build for
  local use only, which the license permits. No FEniCS source,
  object, or binary is vendored into this repository.
- Distribution channels checked (2026-12-03): PyPI has **no**
  `fenics-dolfinx` release (the project page and the Simple index
  both return 404; `pip download fenics-dolfinx` finds no
  distribution), so a pip install is impossible — only beta
  development wheels of `main` (`0.12.0.dev0`) exist on TestPyPI,
  built without PETSc, which is not a pinned release and is not
  used here. The upstream README recommends conda or pip (beta)
  for most users on Linux; the conda-forge `fenics-dolfinx`
  `0.11.0` build is the pinned channel. The Ubuntu PPA
  (`fenicsx`) and Debian packages install system-wide and are not
  used, per the isolation contract; the Docker image
  (`dolfinx/dolfinx:stable`) cannot run on this machine (containers
  cannot start in this VM, see the Docker entry in memory).

## Relation to the repository's existing FEniCS surfaces

This item does not invent the FEniCS integration. The repository
already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 20,
  `modules=("dolfinx", "dolfin")`, kind `python`. No adapter,
  bridge, or solver surface for FEniCS existed anywhere in the
  repository.

What was missing, and what this item supplies: the source/license
review (this document), the corrected probe spec (a module-only
probe can never report `FOUND` for an isolated conda install
under a different interpreter, so the spec gains the thin
`fenicsx` launcher executable and `env_var="TEXTLAYOUT_FENICS"`,
kind `python+executable`), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually built from the pinned
conda-forge build, a real execution with a source-backed numeric
comparison, and the `completed.json` entry.

## Adapter

`src/textlayout/solvers/fenics_adapter.py::FenicsAdapter` satisfies
`textlayout.solvers.base.SolverAdapter` (lazy discovery; missing
FEniCS returns `SKIPPED_SOLVER_ABSENT`, never a pass). It discovers
the FEniCS-capable Python from `TEXTLAYOUT_FENICS` (a file named
`python`/`python3` is used as-is; a file named `fenicsx` resolves
to the sibling `bin/python`; a directory resolves to its
`bin/python`), then the `fenicsx` launcher on PATH / `.tools`
(via `textlayout.simulation.runners.find_executable`), then the
isolated install at
`$HOME/.cache/textlayout-fenics/env/bin/python`. Identity is
checked by running that Python with `import dolfinx;
print(dolfinx.__version__)` (which must report `0.11.0`). Probe:
inventory id 20 (`textlayout doctor` reports `MISSING` before
install, `FOUND` after; verified by the equivalent
`importlib.util.find_spec` / cache-glob check in the install
record and by CI tests). The adapter never imports DOLFINx itself:
it runs the probe script as a subprocess of the discovered Python
and independently re-reads the solver-owned
`fenics_solution.json` (stdlib only).

Fixed smoke case (predeclared): the sine Poisson problem
`-Delta u = 2*pi^2*sin(pi*x)*sin(pi*y)` with `u = 0` on the
boundary of the unit square, CG1 on a `32 x 32` triangular mesh
(`create_unit_square`, 2,048 cells, 1,089 vertices, 1,089 dofs),
serial LU via PETSc (`ksp_type: preonly`, `pc_type: lu`). The
script writes `fenics_solution.json` (mesh sizes, centre value, L2
norm, L2 error norm, relative errors, runtime) and prints one
`fenics:` line with the same eight numbers; the adapter parses
both and requires agreement (integers exact, floats within
`1e-12`).

First-principles reference: the case is `-Delta u =
2*pi^2*sin(pi*x)*sin(pi*y)` with `u = 0` on the boundary of the
unit square, whose exact solution is `u(x, y) =
sin(pi*x)*sin(pi*y)`, centre value `1.0` and L2 norm `0.5`
(`||u||^2 = (int_0^1 sin^2(pi*x) dx)(int_0^1 sin^2(pi*y) dy) =
(1/2)(1/2) = 1/4`). The L2 norm is cross-checked a second way in
the evidence (a 400-interval Simpson quadrature of
`sin^2(pi*x)*sin^2(pi*y)`, which agrees exactly: `sin^2(pi*x) =
(1 - cos(2*pi*x))/2`, and the symmetric Simpson weights over
whole periods annihilate the cosine term). Gates: 2,048 cells,
1,089 vertices, 1,089 dofs (pinning the mesh), the centre value
within `5e-3` relative of the exact centre, the L2 norm within
`5e-3` relative of the exact L2 norm, and the L2 error norm within
`5e-3` relative of the exact L2 norm
(`GATE_MAX_REL_CENTER_ERROR = GATE_MAX_REL_L2_ERROR =
GATE_MAX_REL_L2_ERROR_NORM = 5e-3`). The gates sit well above the
observed `O(h^2)` discretization error of the order-1 solution on
the `33 x 33` grid (`h = 1/32`) while still rejecting a wrong mesh,
case file, or install.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-fenics/{env,root,tmp,work}`,
Ubuntu 24.04.5 LTS x86_64, system Python 3.12.3; full command list
in `docs/integrations/plugins/020-fenics.json`, step record in
`docs/progress/evidence/2026-12-03-055019/fenics-install.json`):

- `curl -sL https://micro.mamba.pm/api/micromamba/linux-64/latest`
  (micromamba 2.10.0, tarball sha256
  `9a97976244929bbae28fb1fae504e74a3e7e6d1932870e3a03321f01b7fbd07b`,
  verified).
- `micromamba create -y --prefix
  $HOME/.cache/textlayout-fenics/env -c conda-forge
  'fenics-dolfinx=0.11.0=py312h347f9e7_101' 'python=3.12.*'` (exit
  0; about 3 minutes; env 1.8G; resolved fenics-libdolfinx
  `0.11.0=py312hf02e3b9_101`, fenics-basix `0.11.0=py312h9f08889_0`,
  fenics-ffcx `0.11.0=pyh4a40500_0`, fenics-ufl
  `2026.1.0=pyhc364b38_0`, Python 3.12.16, mpich 5.0.1, mpi4py
  4.1.2, petsc 3.25.6, numpy 2.5.5).
- Thin launcher `$HOME/.cache/textlayout-fenics/env/bin/fenicsx`
  added in the isolated prefix only (the conda-forge
  `fenics-dolfinx` package installs zero files under `bin/`,
  verified from the installed package metadata, so no `fenicsx`
  CLI exists upstream; the launcher delegates to the pinned
  environment Python). `fenicsx --version` prints `0.11.0`.
- Installed Python sha256
  `1857df92ff2016b49afdee3dd68635eca9bf37c719a10e9e8cb2ab881cd927c0`;
  launcher sha256
  `8abfcd9200f3d4b86ce207b03c4d433dbfbd6da3ffbf1bb8be58c68b3132de67`.

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-055019/`):

- `fenics_run.json`: `all_gates_pass: true`; return code 0;
  runtime 1.93 s (subprocess wall time; the solver's internal
  timer reads 0.036 s, the rest is interpreter startup); 2,048
  cells, 1,089 vertices, 1,089 dofs; centre value
  `0.9991971965178037` vs exact `1.0` (relative error
  `8.028034821963015e-04`); L2 norm `0.49879712256563274` vs exact
  `0.5` (relative error `2.405754868734511e-03`); L2 error norm
  `0.0004073877941059859` (relative `8.147755882119718e-04`).
- `fenics-reference-comparison.json`: independent stdlib-only
  re-read of the retained `fenics.stdout.txt` and
  `fenics_solution.json` reproduces the run record's numbers
  exactly, re-derives the exact centre value and L2 norm from
  first principles (plus the Simpson cross-check above), and
  confirms the gates pass.
- Repeat determinism: the Poisson case was run 4 times at the
  pinned 0.11.0 install (the primary run plus 3 repeats); every
  run produced the identical parsed numbers.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (LGPL-3.0-or-later; 0.11.0, tag `v0.11.0`, commit
  `8abf363c...`; the catalog `source_hint` was correct and is
  confirmed here — upstream is `FEniCS/dolfinx`), corrected probe
  spec (`fenicsx` launcher executable, `TEXTLAYOUT_FENICS`), typed
  adapter with lazy discovery and absent-tool honesty, isolated
  install reproduced from the manifest (conda-forge via micromamba
  into `$HOME/.cache/textlayout-fenics`), real Poisson execution
  with the first-principles exact-solution comparison passing,
  independent re-read, Linux platform run with repeat runs.
  Source/license, execution, reference and platform records are
  retained in completed.json. Entry 020 covers only the upstream
  sine Poisson probe.
- Remaining scope: electromagnetics (Maxwell problems, e.g. the
  DOLFINx Maxwell demo with its built-in exact solution) and
  elasticity; fluid dynamics; transient runs; MPI/parallel
  execution (`mpiexec -n N`); higher-order elements (degree > 1)
  and mesh adaptivity; the legacy FEniCS (`dolfin`) interface;
  the TestPyPI beta pip wheels; macOS and Windows adapter
  execution.
