# Meep acceptance work — checklist entry 015

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the normal-incidence Fresnel reflectance
probe only.** The supported operation is a run of the pinned Meep 1.35.1
Python (conda-forge `pymeep`, nompi, Python 3.12) on the official Meep
tutorial case "Angular Reflectance Spectrum of a Planar Interface"
(`examples/refl-angular.py`, run with `-theta 0`): a 1d cell, a Gaussian
planewave pulse spanning wavelengths 0.4–0.8 μm, a dispersionless
dielectric half-space of index 3.5, P-polarisation, with the mean
simulated reflectance over the 50-frequency band compared against the
exact Fresnel normal-incidence value `R = ((1 - n) / (1 + n)) ** 2 =
0.3086419753...`. No waveguide, ring-resonator, Mie-scattering,
adjoint-optimisation, or full-toolkit claim is covered.

## Pinned source and scope

Upstream is `NanoComp/meep` — the catalog `source_hint`
`NanoComp/meep` is **correct** (verified 2026-12-03 via GitHub API:
the repository exists, is actively maintained, last push
2026-12-02). Meep (MIT Electromagnetic Equation Propagation) is the
free finite-difference time-domain (FDTD) solver for electromagnetic
simulations, developed at MIT. It is a compiled C++ solver with a
Python interface; the supported distribution channel is conda-forge
(`pymeep`), not PyPI — the PyPI package named `meep` (1.0.6) is an
unrelated light-weight task runner and must never be installed for
this integration.

- Canonical upstream: `https://github.com/NanoComp/meep`
- Tag: `v1.35.1`; pinned commit
  `339a9f910fc7a36a7bf9c3120bf1914edbbdca9f` (verified 2026-12-03 via
  GitHub API). The conda-forge package `pymeep 1.35.1` build
  `nompi_py312h7a316d3_100` hashes to
  `15d2dca80511082ae39aaad00345ce0d32205c9d8a3477cec2dd6d90ad00d2ea`
  (verified via the Anaconda API). The newer upstream release `v1.36.0`
  (2026-11-19, commit `9da7aae4be36fa32404f85a411e5efbde522330b`) has no
  conda-forge build yet as of 2026-12-03 (Anaconda API
  `latest_version` is 1.35.1), so 1.35.1 is the pinned version; moving
  to 1.36.0 is remaining scope.
- Version: `1.35.1` (reported by `import meep; print(meep.__version__)`
  and by the isolated launcher `meep --version`).
- License: **GNU General Public License, version 2 or (at the user's
  option) any later version** (`GPL-2.0-or-later`). The repository
  `LICENSE` file is the GPL v2 text; the source headers (e.g.
  `src/meep.hpp` at `v1.35.1`) state "either version 2, or (at your
  option) any later version", and conda-forge records
  `GPL-2.0-or-later`. Compatibility verdict for **this integration
  pattern only**: the repository ships no Meep code and never links
  it; the adapter invokes a user-installed conda environment Python,
  and the manifest installs that environment from conda-forge for
  local use only, which the license permits. Distributing Meep itself
  (or a derivative work built on it) would engage the GPL
  copyleft terms; that restriction is recorded here and in the
  manifest, and no Meep source, object, or binary is vendored into
  this repository.
- System requirements as shipped (upstream install documentation):
  conda-forge `pymeep`; the `nompi` build used here needs no MPI
  runtime. The verification machine provides micromamba 2.10.0
  (static binary); no apt install was needed for this install.

## Relation to the repository's existing Meep surfaces

This item does not invent the Meep integration. The repository
already contains, prior to this item:

- `src/textlayout/_legacy/meep_bridge.py`: `meep_available`,
  `write_meep_project` (writes a slab-geometry FDTD starter script
  for a 6 GHz target and optionally reports `skipped` when `meep` is
  not importable). That surface has never executed against a real
  Meep install in this repository's evidence: it only writes a
  script, and its own docstring says to replace the slab geometry
  with the real cross-section before trusting results.
- `src/textlayout/integrations/inventory.py`: probe spec id 15,
  `modules=("meep",)`, `executables=("meep",)`, kind
  `python+executable`. No `env_var` was registered.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually built from the pinned
conda-forge package, a real execution with a source-backed numeric
comparison, and the `completed.json` entry. This item also registers
`env_var="TEXTLAYOUT_MEEP"` on probe spec 15 (it names the
Meep-capable Python, or the `meep` launcher, used by the adapter's
discovery) and records that conda-forge `pymeep` ships no `meep` CLI
executable — the isolated install adds a thin launcher for it (see
below). The `_legacy.meep_bridge` starter is pre-existing and keeps
its own scope; it was not re-executed here.

## Adapter

`src/textlayout/solvers/meep_adapter.py::MeepAdapter` satisfies
`textlayout.solvers.base.SolverAdapter` (lazy discovery; missing
Meep returns `SKIPPED_SOLVER_ABSENT`, never a pass). It discovers
the Meep-capable Python from `TEXTLAYOUT_MEEP` (a file named
`python`/`python3` is used as-is; a file named `meep` resolves to
the sibling `bin/python` of the same prefix; a directory resolves
to its `bin/python`), then the `meep` CLI on PATH / `.tools` (same
sibling rule, via `textlayout.simulation.runners.find_executable`),
then `$HOME/.cache/textlayout-meep/env/bin/python`. Version is read
from `import meep; print(meep.__version__)` (`1.35.1`). Probe:
inventory id 15 (`textlayout doctor` reports `MISSING` before
install, `FOUND` after; verified by the equivalent
`find_spec` / `shutil.which` / cache-glob check in the install
record and by CI tests).

Fixed smoke case (predeclared): the official Meep tutorial script
`python/examples/refl-angular.py` at `v1.35.1` (blob sha
`1f20d3f05b20e2562be4e2f586e87a032475bed0`), specialised to
`-theta 0` with the tutorial defaults — resolution 200 pixels/μm,
PML thickness 1.0, cell `0 x 0 x 12`, wavelengths 0.4–0.8 μm
(`fmin = 1.25`, `fmax = 2.5`, `fcen = 1.875`, `df = 1.25`,
`nfreq = 50`), dielectric index 3.5, P-polarisation (Ex). The
adapter writes that script deterministically as `reflectance.py`
(the only additions to the tutorial script are the fixed constants
and a `meep_flux.json` dump of the raw flux spectra), runs the
discovered Python on it, and parses the **raw flux record**
(`frequencies`, `empty_flux`, `refl_flux`, `reflectance`) — the
solver-owned output; stdout carries the same `refl:` lines plus
Meep progress. A reflectance value outside `[0, 1]`, or a flux
record with the wrong schema or length, is a hard parser failure,
never a number.

First-principles reference: for a dispersionless dielectric the
Fresnel reflectance at normal incidence is exactly `R = ((n1 - n2)
/ (n1 + n2)) ** 2` with `n1 = 1` (air) and `n2 = 3.5`, i.e.
`0.308641975308642`, independent of wavelength — so the mean
simulated reflectance over the pulse band gates directly against
that number. The tutorial states the simulated and analytic
(Fresnel) results agree, and that Brewster's angle
`tan^-1(3.5/1) = 74.1` degrees is verified by the simulated
results. Gate: relative mean-reflectance error <= 5%
(`GATE_MAX_REL_MEAN_REFLECTANCE_ERROR = 0.05`). The isolated
1.35.1 install on this machine agrees to 0.63%, so the gate sits
~8x above the observed error while still rejecting a failed solve,
a wrong flux normalisation, or a wrong geometry.

Two install notes found while building the case, documented here so
the next reader does not re-discover them:

1. **PyPI `meep` is not Meep.** The PyPI package named `meep`
   (1.0.6, "Very light-weight task runner") is unrelated to the
   FDTD solver. The solver is installed only from conda-forge
   (`pymeep`).
2. **conda-forge `pymeep` ships no `meep` CLI.** There is no
   `env/bin/meep` in the installed prefix (verified: 0 files named
   `meep` under `env/bin`). The isolated install adds a thin
   `env/bin/meep` launcher (documented in the manifest and the
   install record): with `--version` it prints the Meep version via
   the environment Python; otherwise it execs the environment Python
   on its arguments. The launcher is what the inventory probe
   locates via the `$HOME/.cache/textlayout-*` glob (`*/bin/meep`),
   and what the adapter's CLI-based discovery resolves to the
   sibling `bin/python`.

Two runtime notes:

3. **Meep stderr is empty on a successful run**; all diagnostics go
   to stdout (including the `Elapsed run time` line). The retained
   `meep.stderr.txt` carries the `[meep] no stderr` marker, as in
   the FastHenry evidence.
4. **The flux record, not stdout, is the parsed evidence.** The
   script prints one `refl:` line per frequency to stdout, exactly
   as the tutorial does; the adapter parses `meep_flux.json` and
   the independent re-read cross-checks both against each other
   (max absolute difference 0.0) and re-derives every `R[i]` as
   `-refl_flux[i] / empty_flux[i]`.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-meep/{env,root,tmp,work}`,
Ubuntu 24.04.5 LTS x86_64, system Python 3.12.3; full command list
in `docs/integrations/plugins/015-meep.json`, step record in
`docs/progress/evidence/2026-12-03-013142/meep-install.json`):

- micromamba 2.10.0 static binary (tarball sha256
  `9a97976244929bbae28fb1fae504e74a3e7e6d1932870e3a03321f01b7fbd07b`).
- `micromamba create -y --prefix $HOME/.cache/textlayout-meep/env
  -c conda-forge 'pymeep=1.35.1=nompi_py312h7a316d3_100'
  'python=3.12.*'` (exit 0; environment 643M, micromamba root 284M).
  Pinned packages include libctl 4.7.1, MPB 1.12.0, Harminv 1.4.3,
  NumPy 2.5.5, SciPy 1.18.1, HDF5 1.14.6, h5py 3.16.0.
- Installed Python `env/bin/python` (Python 3.12.16, sha256
  `f4ced4aa5deca670816129cc4955a56cc2cf5176d6d282b14e93cf32c0e26aa1`).
- Launcher `env/bin/meep` (sha256
  `650843fe9a6a12643f6e96337b60ed8af95141f58a18ee6e3de3e40745c921fc`).
- `meep --version` prints `1.35.1` (exit 0); `python -c "import
  meep; print(meep.__version__)"` prints `1.35.1`.

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-013142/`):

- `meep_run.json`: `all_gates_pass: true`; mean reflectance
  `0.306686060029443` (Fresnel `0.308641975308642`, relative error
  `0.006337165504604848` = 0.63%); per-frequency reflectance spans
  `0.3052442562570316`–`0.3079613589394658`; return code 0; runtime
  22.37 s.
- Repeat determinism: the reflectance case was run 3 times at
  resolution 200 (initial probe, evidence rerun, repeat run); every
  `meep_flux.json` carries the bit-identical 50-value reflectance
  list (max absolute difference 0.0).
- `meep-reference-comparison.json`: independent stdlib-only re-read
  of the retained `meep_flux.json` reproduces the run-record mean
  reflectance and relative error exactly, re-derives every `R[i]`
  from the flux ratio, and matches all 50 stdout `refl:` lines
  element by element (max absolute difference 0.0).
- Second, independent source-anchored check: resolution
  convergence. The same script at resolution 100 (half the tutorial
  default) gives mean reflectance `0.3006422698681838`, relative
  error 2.59% — still inside the 5% gate. The error shrinks from
  2.59% to 0.63% when the resolution doubles (ratio 4.09),
  consistent with the second-order convergence of Meep's FDTD
  discretisation toward the analytic Fresnel value. The tutorial
  itself recommends checking convergence by increasing the
  resolution and cell size and seeing by how much the numbers
  change.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (GPL-2.0-or-later, distribution restriction recorded and scoped to
  external-environment invocation; 1.35.1, commit
  `339a9f91...`, conda build hash verified; the catalog
  `source_hint` was correct and is confirmed here — upstream is
  `NanoComp/meep`; the PyPI `meep` name collision is recorded),
  typed adapter with lazy discovery and absent-tool honesty,
  isolated install reproduced from the manifest (including the
  `meep` launcher, since conda-forge ships no CLI), real
  reflectance execution with the Fresnel gate passing, analytic
  comparison plus the resolution-convergence cross-check,
  independent re-read, Linux platform run with bit-identical
  repeats. Source/license, execution, reference and platform
  records are retained in completed.json. Entry 015 covers only the
  normal-incidence Fresnel reflectance probe.
- Remaining scope: Meep 1.36.0 once conda-forge ships it; waveguide
  (straight/bent) transmittance under the new adapter (the
  `textlayout._legacy.meep_bridge` starter is pre-existing and keeps
  its own scope; it was not re-executed here); ring-resonator modes;
  Mie scattering against analytic theory; adjoint optimisation;
  3D simulations; macOS and Windows adapter execution.
