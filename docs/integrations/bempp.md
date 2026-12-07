# BEMPP acceptance work — checklist entry 019

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the isolated-sphere capacitance probe
only.** The supported operation is a run of the pinned BEMPP-cl 0.4.2
isolated install on a deterministically generated unit-sphere grid
(BEMPP's shipped `regular_sphere`, refinement level 4: 2048
triangular elements), with the Laplace single-layer operator assembled
on the piecewise-constant space, `V phi = 1` solved with GMRES, and
the density integrated over the sphere to give the capacitance, which
is compared against the exact analytic isolated-sphere value
`C = 4 * pi * eps_0 * R`. No Helmholtz, Maxwell, dielectric-interface,
mutual-capacitance, or full-toolkit claim is covered. BEMPP is the
parity-gap-2 cross-check for the FasterCap capacitance surface
(#013): the same R = 1 m air sphere, the same analytic reference.

## Pinned source and scope

Upstream is `bempp/bempp-cl` — the catalog `source_hint` is correct
here. BEMPP-cl is a just-in-time compiling boundary-element library
for Laplace, Helmholtz, modified Helmholtz, and Maxwell problems. It
is a Python package (pip `bempp-cl` / conda-forge), not a compiled
binary: it is installed with pip into an isolated venv.

- Canonical upstream: `https://github.com/bempp/bempp-cl`
- Default branch: `main`; pinned release `v0.4.2` (published
  2025-04-01), tag commit
  `d4f23c4b77b4e86e0b2c9da42db39fea2995bb33` (verified 2026-12-07 via
  GitHub API; the tag message is `v0.4.2`). `main` HEAD at review
  time is `a1eaaef9f96b9dd3d7c56b076740e06852a6e1c0` (2025-11-17,
  "remove build-requirements.txt (#234)"); the install pins the
  release, not `main`.
- Version: `0.4.2` (latest release at review time; PyPI
  `bempp-cl 0.4.2`). The pinned install artifact is the universal
  wheel `bempp_cl-0.4.2-py3-none-any.whl` (sha256
  `4f1f862f6c735ce250dc48d977a4225e22bed26e418b7626de95d540c4f03c4b`);
  the sdist `bempp_cl-0.4.2.tar.gz` hashes to
  `40527c4266980e78ec26ab3ab871fd5b4d6e69c16a4feccba285bf61c6fe81c3`.
- License: MIT (`LICENSE` in the wheel; GitHub reports `MIT`).
  MIT is compatible.
- Resolved by pip for `bempp-cl==0.4.2` at install time: numba
  0.68.1, llvmlite 0.50.0, numpy 2.5.5, scipy 1.18.1, meshio 5.3.5
  (plus rich 15.0.0, markdown-it-py 4.3.0, mdurl 0.1.2, Pygments
  2.21.0).

## Relation to the repository's existing surfaces

This item does not invent the BEMPP integration. The repository
already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 19,
  `modules=("bempp",)`, `env_var="TEXTLAYOUT_BEMPP"`. That spec was
  **wrong** and is corrected here: the 0.4.x wheel installs the
  `bempp_cl` package (`bempp_cl.api`); the bare `bempp` name belongs
  to the legacy 3.x line and `import bempp` raises
  `ModuleNotFoundError` in this install (verified 2026-12-07). The
  spec is now `modules=("bempp_cl",)`, `executables=("bempp-smoke",)`,
  `env_var="TEXTLAYOUT_BEMPP"`.
- `src/textlayout/solvers/fastercap_adapter.py`: the FasterCap
  isolated-sphere probe (#013) that this item cross-checks — same
  R = 1 m sphere, same analytic reference, same 1% gate.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually performed from the pinned
wheel, a real execution with a source-backed numeric comparison,
and the `completed.json` entry.

## Adapter

`src/textlayout/solvers/bempp_adapter.py::BemppAdapter` satisfies
`textlayout.solvers.base.SolverAdapter` (lazy discovery of the
isolated venv python; missing install returns
`SKIPPED_SOLVER_ABSENT`, never a pass). It mirrors the BAG Framework
adapter's discovery shape: `discover_bempp` returns the install
prefix, `bempp_python` the venv interpreter, `bempp_version` the
`importlib.metadata` version in that venv. Probe: inventory id 19
(`textlayout doctor` reports `MISSING` before install, `FOUND`
after; verified by the hermetic probe tests and by the live probe
test against the real install).

Fixed smoke case (predeclared): an isolated conducting sphere, radius
1 m, in air. The adapter uses BEMPP's own shipped unit-sphere grid —
`bempp.api.shapes.regular_sphere(4)`, 8 * 4**4 = 2048 triangular
elements, vertices on the unit sphere — assembles the Laplace
single-layer operator on the piecewise-constant (`DP`, 0) space,
solves `V phi = 1` with GMRES (tolerance 1e-5), and integrates the
density: for unit potential the total charge is the capacitance. The
driver is a generated self-contained script
(`run_bempp_sphere.py`, written by `prepare()` into the output
directory); it imports no repository code and runs under the
isolated venv python.

Two anti-tamper rules, added during Codex review of PR #130:
`assess_bempp_run` recomputes the relative error from the recorded
capacitance and the canonical analytic value (it never trusts the
record's own `rel_cap_error`/`all_gates_pass`), and `verify()` only
returns true when the result also carries an in-tolerance target
comparison and a `QuantityEvidence` record that the shared
`evidence/` contract accepts — a hand-built result with
`all_gates_pass=True` but no extracted capacitance or no retained
solver outputs cannot mint `PHYSICS_VERIFIED`.

First-principles reference: the capacitance of an isolated conducting
sphere is exactly `C = 4 * pi * eps_0 * R` with
`eps_0 = 8.8541878128e-12` F/m (CODATA-2018), i.e.
`1.1126500554478704e-10` F = `111.26500554478704` pF for R = 1 m.
Gate: relative error <= 1% (`GATE_MAX_REL_CAP_ERROR = 0.01`). The
pinned 0.4.2 install converges to a relative error of ~0.20% (see
below), so the gate sits ~5x above the observed error while still
rejecting a wrong grid, operator, or install.

Three BEMPP facts found while building the case, documented here so
the next reader does not re-discover them:

1. **The import name is `bempp_cl`, not `bempp`.** See above. The
   catalog spec was corrected, and the adapter's version probe uses
   `importlib.metadata.version("bempp-cl")` (the distribution name),
   never `import bempp`.
2. **`bempp.api.shapes.sphere` needs Gmsh; `regular_sphere` does
   not.** The `sphere(r, h)` helper generates its mesh through a
   Gmsh `.geo` string and raises `RuntimeError: Gmsh is not found`
   when no Gmsh binary is present (verified on this machine). The
   `regular_sphere(level)` helper instead loads a bundled `.npz`
   grid, so the smoke case uses it and Gmsh stays out of the
   install. The space identifier for piecewise constants is `"DP"`
   with degree 0 (`"P"` only implements degree 1 and raises
   `ValueError` for degree 0).
3. **BEMPP's Laplace operators carry no `eps_0` factor.** The
   kernel is `1/(4*pi*r)`, so the density for a unit right-hand side
   integrates to ~`4*pi` (the sphere area, 12.566...) and the SI
   capacitance is `C = eps_0 * integral`. A first probe that took
   the integral itself as the capacitance read 12.54... — the sphere
   area, not a capacitance — and was corrected before any evidence
   was recorded. The driver records both the raw integral and the
   scaled capacitance, so the factor is auditable in the run record.
4. **No OpenCL platform is present, so BEMPP runs on the Numba CPU
   backend.** There is no `/etc/OpenCL/vendors` directory and no
   `pyopencl` in the venv (only the ICD loader
   `/usr/lib/x86_64-linux-gnu/libOpenCL.so.1` with no driver behind
   it). Assembly and the GMRES solve are CPU-only; that is recorded,
   not claimed otherwise.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-bempp/{venv,bin,tmp,pip-cache}`,
Ubuntu 24.04.5 LTS x86_64, Python 3.12.3; full command list in
`docs/integrations/plugins/019-bempp.json`, step record in
`docs/progress/evidence/2026-12-07-121005/bempp-install.json`):

- Pinned wheel `bempp_cl-0.4.2-py3-none-any.whl` (sha256 verified,
  see the manifest) installed with
  `pip install 'bempp-cl==0.4.2'` into a fresh venv; resolved
  numba 0.68.1 / llvmlite 0.50.0 / numpy 2.5.5 / scipy 1.18.1 /
  meshio 5.3.5.
- One install failure, recorded honestly: the first attempt (default
  `TMPDIR=/tmp`, a 512 MB tmpfs with 143 MB free) failed with
  `OSError: [Errno 28] No space left on device` while downloading
  the 59.7 MB llvmlite wheel at 47.4/59.7 MB. The retry with
  `TMPDIR` and `PIP_CACHE_DIR` inside the isolated prefix
  succeeded. `/tmp` is small on this machine; set `TMPDIR` first.
- Launcher `$HOME/.cache/textlayout-bempp/bin/bempp-smoke`
  (resolves its own prefix, execs the venv python with
  `importlib.metadata.version('bempp-cl')`); `bempp-smoke` prints
  `bempp-cl 0.4.2`. This is the executable the doctor probe looks
  for (BEMPP ships no CLI of its own).
- `TEXTLAYOUT_BEMPP` accepts the install prefix directory, the
  `bempp-smoke` launcher, or the venv python (adapter discovery);
  the doctor probe resolves it as a file or `PATH` name, so a
  directory value reports `BROKEN` there — pre-existing inventory
  behaviour, also true of the BAG item. Point it at the launcher or
  the venv python for the doctor to report `FOUND`.

Smoke run, 2026-12-07 (evidence in
`docs/progress/evidence/2026-12-07-121005/`):

- `bempp_run.json`: `all_gates_pass: true`; capacitance
  `1.1104619016839261e-10` F = `111.04619016839261` pF (analytic
  `1.1126500554478704e-10` F, relative error
  `0.001966614528288077`); GMRES info 0, 4 iterations; return code
  0. Density integral (BEMPP units) `12.541657407341122`, i.e.
  `eps_0 * 12.541657407341122`.
- Cross-check against FasterCap (#013, same sphere): FasterCap
  measured `110.954` pF; BEMPP `111.04619016839261` pF differs from
  it by `0.0008308863888874245` relative (0.083%), and both sit
  within 0.3% of the analytic value, on opposite sides of it
  (FasterCap 0.28% low, BEMPP 0.20% low). The two independent
  boundary-element implementations agree with each other to 0.083%.
- The 0.20% shortfall is the known faceting bias, not a solver
  error: the grid is a flat-faceted polyhedron inscribed in the
  unit sphere, so the computed value is the polyhedron's
  capacitance, converging toward the analytic value from below as
  the grid refines — the same bias FasterCap shows (depth-2 1.17%
  low, depth-3 0.28% low). The 1% gate bounds this bias with ~5x
  margin.
- Runtime: the canonical adapter run took 244.1 s of driver runtime
  (62.8 s grid build, 0.14 s SLP assembly, 138.8 s GMRES solve at 4
  strong-form iterations; adapter total ~266 s including the
  runner), well inside the 1800 s adapter timeout. The first
  successful probe used plain GMRES (527 s wall, density integral
  12.54165674, capacitance 1.11046184e-10 F, relative error
  0.001967); the canonical run uses strong-form GMRES and
  reproduces that capacitance to 5.6e-8 relative, confirming the
  solver path is not sensitive to the GMRES variant. The retained
  stderr holds one harmless `SparseEfficiencyWarning` (the
  strong-form mass-matrix solve converts its input to CSC format).
  Two earlier canonical-run attempts were abandoned under extreme
  machine load (load average 30–60 from sibling workers, the
  driver starved to ~2% CPU and page-cache thrash re-read 3.7 GB);
  a runtime restart cleared the load and the run completed in one
  pass. The numbers above are from the completed run, not the
  abandoned attempts.
- `bempp-reference-comparison.json`: independent stdlib-only
  re-read of the retained run record recomputes the analytic value,
  the relative error, and the FasterCap cross-check from first
  principles.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (MIT, 0.4.2, tag commit `d4f23c4b...`, wheel/sdist hashes
  verified; the catalog `source_hint` was correct; the catalog
  probe spec's module name was wrong and is corrected here —
  `bempp_cl`, not `bempp`), typed adapter with lazy discovery and
  absent-tool honesty, isolated install reproduced from the
  manifest (including the `TMPDIR` failure and retry), real
  isolated-sphere execution with the gate passing, first-principles
  analytic comparison plus the FasterCap cross-check on the
  identical sphere, independent re-read, Linux platform run.
  Source/license, execution, reference and platform records are
  retained in completed.json. Entry 019 covers only the
  isolated-sphere capacitance probe.
- Remaining scope: Helmholtz / Maxwell operators; dielectric
  interfaces; two-conductor mutual-capacitance extraction;
  higher-refinement convergence study (level 5, 8192 elements);
  Gmsh-based mesh generation (`shapes.sphere`); OpenCL/GPU
  execution; measured-device comparison; macOS and Windows adapter
  execution.
