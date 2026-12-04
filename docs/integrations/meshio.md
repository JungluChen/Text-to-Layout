# Meshio acceptance work — checklist entry 092

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the mesh-I/O probe only.**
The supported operation is a run of the pinned Meshio 5.3.5
writing one triangulated 60 x 50 x 10 um box (8 points, 12
triangles) as ASCII VTK 5.1 (`UNSTRUCTURED_GRID`,
`MeshioProbe.vtk`) and as ASCII Gmsh 4.1 (`MeshioProbe.msh`),
re-reading both files with Meshio itself and with two stdlib-only
parsers (a VTK legacy `UNSTRUCTURED_GRID` parser and a Gmsh 4.1
`$Nodes` / `$Elements` parser), and recomputing volume, surface
area, bounds, point count, and cell count by the divergence theorem
and triangle cross products. The adapter compares every number
against the analytic first-principles value (box 30000.0 um^3 /
8200.0 um^2). No other mesh format, no binary file, no POLYDATA VTK
input, no time series, no CLI use, and no full-toolkit claim is
covered.

## Pinned source and scope

Upstream is the GitHub project `nschloe/meshio` — the catalog
`source_hint` (`nschloe/meshio`) is confirmed, pillar 10
(Visualization & Data). Meshio is the Python library for I/O of
many mesh formats: it reads and writes Abaqus, ANSYS, Gmsh, OBJ,
OFF, PLY, STL, Tecplot, TetGen, VTK, VTU, XDMF, and more, and
converts between them. It is therefore an independent upstream
project in its own right — not a wrapper around any other item in
this catalog. Those probe 3D mesh measurement (#091 PyVista) or 2D
geometry cores (#036 Shapely, #037 Clipper2); this adapter drives
Meshio itself — `meshio.Mesh` builds the mesh, `meshio.write`
writes the VTK and Gmsh files, and `meshio.read` reads them back.
Meshio's own documentation lists mesh I/O and format conversion
among its core capabilities; this probe exercises the read/write
round-trip on two formats.

- Canonical upstream: `https://github.com/nschloe/meshio`
- Version: `5.3.5` (GitHub tag `v5.3.5`, released 2024-01-31; the
  tag points directly at commit
  `b2ee99842e119901349fdeee06b5bf61e01f450a`). 5.3.5 is the latest
  release at review time (PyPI latest, 2026-12-05; no tags newer
  than v5.3.5). PyPI wheel
  `meshio-5.3.5-py3-none-any.whl` (166,162 bytes), SHA-256
  `0736c6e34ecc768f62f2cde5d8233a3529512a9399b25c68ea2ca0d5900cdc10`
  — verified before install against the PyPI JSON API record.
  Meshio publishes a universal wheel, so the wheel — not the sdist —
  is the pinned artifact. The sdist `meshio-5.3.5.tar.gz`
  (490,922 bytes), SHA-256
  `f21f01abd9f29ba06ea119304b3d39e610421cfe93b9dd23362834919f87586d`,
  and the codeload tarball of the pinned tag (161,693 bytes),
  SHA-256
  `a80b429cdea29626972d4febd8391b11621a33497d07cde0f8a3259af1f89a61`,
  are recorded for completeness. The installed package reports
  `meshio.__version__ == '5.3.5'`. The wheel install resolves
  NumPy 2.5.5 (`numpy>=1.20`) and Rich 15.0.0; the full freeze is
  recorded in
  `docs/progress/evidence/2026-12-05-025600/meshio-install.json`.
  Meshio requires Python `>=3.8`; the pinned install was built
  with system Python 3.12.3.
- License: **MIT** — the repository's `LICENSE.txt` file is the MIT
  License (Copyright (c) 2015-2021 Nico Schlömer et al.; GitHub API
  `license.spdx_id` is `MIT`; PyPI record `License-Expression` is
  the MIT license text), verified against the `LICENSE.txt` file
  itself on 2026-12-05. MIT is a permissive license. Compatibility
  verdict for **this integration pattern only**: the repository
  ships no Meshio code; the adapter imports the user-installed
  isolated package lazily, and the manifest installs that package
  from the pinned PyPI wheel for local use only, which the license
  permits. No Meshio source, object, or binary is vendored into
  this repository.
- Distribution channels checked (2026-12-05): PyPI (`meshio`,
  universal wheel plus the sdist, hashes above) is the pinned
  channel. There is no conda channel used, per the isolation
  contract (an isolated venv, not a conda environment).

## Relation to the repository's existing Meshio surfaces

This item does not invent the Meshio integration. The repository
already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 92,
  `modules=("meshio",)`, kind `python` (no `executables`, no
  `env_var`). No adapter, bridge, or solver surface for Meshio
  existed anywhere in the repository.
- `pyproject.toml` / `uv.lock`: Meshio is declared as an optional
  extra (`meshio>=5.3`, in the `dev`, `fem`, `mesh`, and `all`
  extras) and locked at 5.3.5 in `uv.lock` — so the live test
  runs in CI (which installs from the lockfile with
  `uv sync --dev`), unlike the PyVista live test, which skips in
  CI. `mypy` already carries a `meshio` / `meshio.*`
  `ignore_missing_imports` override.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually built from the pinned wheel,
a real execution with the source-backed geometric comparison, and
the `completed.json` entry. The probe spec is unchanged: it already
reports `MISSING` before install and `FOUND` after (verified by the
probe simulation in the install record and by CI tests), so
`inventory.py` is not touched by this item. One probe subtlety is
recorded, not hidden: Meshio ships no executable of its own, so the
probe is module-only and its `FOUND` status comes from the
importable `meshio` module alone.

## Two facts found during this item

**Meshio cannot read POLYDATA VTK, so Meshio-to-PyVista VTK interop
is excluded.** Meshio 5.3.5's VTK reader accepts only
`UNSTRUCTURED_GRID` / `STRUCTURED_POINTS` / `STRUCTURED_GRID` /
`RECTILINEAR_GRID`. Reading the retained #091 `PyVistaProbe.vtk`
(a `POLYDATA` file) prints `Only VTK 'UNSTRUCTURED_GRID,
STRUCTURED_POINTS, STRUCTURED_GRID, RECTILINEAR_GRID' supported
(not POLYDATA).` and exits with code 1. The negative control is
recorded in the run record's evidence
(`meshio-negative-controls.json`) and verified by a subprocess in
the smoke harness and by the live test. Do not claim Meshio reads
PyVista's VTK output without re-verifying.

**A failed `meshio.read` does not raise — it calls `sys.exit(1)`.**
`meshio._helpers._read_file` catches `ReadError`, prints it, then
calls `error(msg)` and `sys.exit(1)`. The adapter therefore wraps
every Meshio call to catch `SystemExit` alongside `Exception`: a
failed read is a failed result, never a dead test process (covered
by a dedicated test with a read that raises `SystemExit(1)`).
Truncated `.vtk` / `.msh` files were verified the same way
(subprocess, exit code 1, `Illegal VTK header` /
`$Element section not found.`).

**The two ASCII writers emit exact coordinates.** The retained
`MeshioProbe.vtk` is 412 bytes: `POINTS 8 double`, then `CELLS 13
36` followed by an `OFFSETS vtktypeint64` section (13 offsets) and
a `CONNECTIVITY vtktypeint64` section (36 indices), then
`CELL_TYPES 12` (all 5 = VTK_TRIANGLE). The retained
`MeshioProbe.msh` is 777 bytes: `$MeshFormat 4.1 0 8`, one `$Nodes`
entity block (`2 0 0 8`, tags 1..8, `%.16e` coordinates), one
`$Elements` entity block (`2 0 2 12`, type 2 = 3-node triangle).
Every box coordinate is an integer, so both writers emit it exactly
and both independent re-read volumes and areas are exact (relative
error 0.0), not merely within tolerance. Meshio's VTK writer prints
a `VTK ASCII files are only meant for debugging.` notice to stderr
via rich on the ASCII write; the notice is expected and harmless,
and it is not a `warnings` warning, so it cannot be filtered with
`catch_warnings`.

## Adapter

`src/textlayout/solvers/meshio_adapter.py::MeshioAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy discovery;
missing Meshio returns `SKIPPED_SOLVER_ABSENT`, never a pass).
It discovers the `meshio` package from `TEXTLAYOUT_MESHIO`
(a directory containing `meshio/__init__.py`, or the package
directory itself), then from the importable `meshio` module via
`find_spec`. Identity is checked by importing the top-level module
and reading `__version__`, which must be `5.3.5`. The adapter never
imports meshio at module top level: the import happens inside
`execute()`, after the availability check, and an `ImportError`
there degrades to `SKIPPED_SOLVER_ABSENT`.

Fixed smoke case (predeclared): the box is the 60 x 50 x 10 um
rectangular prism (0, 0, 0)-(60, 50, 10), triangulated (12
triangles, 8 points, outward orientation). The box volume is
60x50x10 = 30000.0 um^3 and its surface area is
2*(60x50 + 60x10 + 50x10) = 8200.0 um^2. The box is written as ASCII
VTK to `MeshioProbe.vtk` and as ASCII Gmsh 4.1 to `MeshioProbe.msh`.
Meshio's own numbers come from `meshio.read` of each written file
(points / `cells_dict["triangle"]`, measured with the adapter's
stdlib divergence-theorem volume and triangle-area functions).
The independent re-reads are the stdlib-only VTK legacy
`UNSTRUCTURED_GRID` parser (POINTS / CELLS, OFFSETS/CONNECTIVITY
or classic form, CELL_TYPES all 5) and the stdlib-only Gmsh 4.1
parser (`$MeshFormat` / `$Nodes` entity blocks / `$Elements`
entity blocks, type 2 only), recomputing volume by the divergence
theorem (`math.fsum`) and area by triangle cross products.

Discovery is consistent end to end (Codex review on PR #91, same
shape): the version helpers and `execute()` resolve the module
through the same `discover_meshio()` selection (explicit path,
`TEXTLAYOUT_MESHIO`, or the ambient package) instead of importing
whatever the ambient interpreter happens to hold. The selected
location is put at the front of `sys.path` and, when a *different*
copy of the module is already loaded (its origin is not under the
selected location), it and every cached `meshio.*` submodule are
evicted and re-imported from the selected one -- selection means
selection (Codex review round 1 on this PR: evicting only `meshio`
left the previous installation's readers/writers/helpers cached).
`execute()` accepts `executable` for protocol conformance only
(there is no separate solver binary; the clipper2 module adapter
follows the same convention) and runs in-process against the
discovered installation.

Verification never trusts the cached flag (Codex review on PR #91,
strengthened in Codex review round 1 on this PR):
`verify()` and the `PHYSICS_VERIFIED` branch of `to_evidence()`
re-validate the result from its own data via
`_validated_quantity_evidence()` -- the extracted numbers are
recomputed against the analytic constants and *every* acceptance
gate is rechecked (volumes, areas, bounds, and point / cell counts
for both formats, not just volumes and areas), the retained run
record, VTK file, and Gmsh file must exist and be non-empty, the
retained run record is re-judged by `assess_meshio_run()` (which
recomputes from the recorded meshes and never trusts the flag),
and the retained VTK and Gmsh files are re-parsed with the stdlib
parsers and their recomputed numbers must match the claimed
numbers (same mesh sha for both). The headline Meshio-read VTK
volume is built as a shared-contract `QuantityEvidence` (whose
validator re-enforces file existence, finite values, and error
within tolerance) and included as `quantity_evidence`. A result
whose artifacts were deleted, whose retained mesh file was
replaced with unrelated content, whose quantities were tampered
with, or whose `all_gates_pass` flag was forged is
`SIMULATION_INVALID`.

First-principles reference: the truth is the declared geometry
itself, in exact arithmetic: box 60x50x10 = 30000.0 um^3;
2*(3000 + 600 + 500) = 8200.0 um^2. The independent readers parse
the file points and triangles and compute bounds by min/max,
volume by the divergence theorem, and area by triangle cross
products. Gates (25 total): Meshio version is 5.3.5; Meshio-read
VTK and Gmsh volumes and areas within 1e-9 relative of truth;
both bounds exact; both n_points 8 and n_cells 12; stdlib re-read
VTK and Gmsh volumes and areas within 1e-9 relative of truth and
of Meshio's own reported numbers; both re-read bounds exact; both
re-read n_points 8 and n_cells 12. The gates sit above the
observed errors (all 0.0) while still rejecting a wrong geometry,
case, or install.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-meshio/{venv,tmp}`,
Linux-7.0.0-44-generic x86_64, system Python 3.12.3; full command
list in `docs/integrations/plugins/092-meshio.json`, step record in
`docs/progress/evidence/2026-12-05-025600/meshio-install.json`):

- `python3 -m venv $HOME/.cache/textlayout-meshio/venv`
  (system Python 3.12.3).
- `pip download meshio==5.3.5 --no-deps --only-binary=:all:`
  (166,162-byte universal wheel, sha256 `0736c6e3...` verified
  before install, matching the PyPI JSON API record). The wheel
  was served from the local pip cache, not a fresh download; it was
  still verified by sha256 before install.
- `pip install <local wheel>` (freeze: meshio 5.3.5 from the pinned
  wheel, numpy 2.5.5, rich 15.0.0; see the install record; pydantic
  2.14.4, pytest 9.2.0, ruff 0.15.15, mypy 2.4.1 in the freeze are
  harness-only).
- `import meshio` reports `5.3.5`, `numpy.__version__` reports
  `2.5.5`. No system paths modified; no global install; base install
  unchanged.

Smoke run, 2026-12-05 (evidence in
`docs/progress/evidence/2026-12-05-025600/`):

- `meshio_run.json`: `all_gates_pass: true` (25/25 gates); return
  code 0; runtime 0.020 s; peak RSS 47.78 MB; VTK sha256
  `81960aafc270dcbeb455629bed557f4e042c49b126cffbe8a3e6c0c50daf55c9`
  (412 bytes); Gmsh sha256
  `52ae2751e4205b078bce276c23d21bcfc0de7f730b311ef8f6fc38fd03358323`
  (777 bytes); mesh sha256
  `d1ac795830612e3ef1ad8967bc0e2cbeca3a7cab12ef4ad88261241f068d26d4`
  (VTK and Gmsh meshes agree).
- Meshio-read VTK: volume 30000.0 um^3 (error 0.0), area 8200.0 um^2
  (error 0.0), bounds (0.0, 60.0, 0.0, 50.0, 0.0, 10.0) exact, 8
  points, 12 cells. Meshio-read Gmsh: identical numbers.
- Independent stdlib re-read of `MeshioProbe.vtk`: volume 30000.0
  um^3 (error 0.0), area 8200.0 um^2 (error 0.0), bounds exact, 8
  points, 12 triangles. Independent stdlib re-read of
  `MeshioProbe.msh`: identical numbers.
- Repeat run reproduces every number; the VTK and Gmsh bytes are
  byte-identical (run records differ only in `runtime_seconds`).
- `meshio-verify.py` (stdlib only, run with system python3)
  independently re-reads the retained `.vtk`, `.msh`, and run
  record: 31/31 checks pass; see
  `meshio-reference-comparison.json`.

## Remaining scope

- Mesh formats beyond ASCII VTK 5.1 (`UNSTRUCTURED_GRID`) and
  ASCII Gmsh 4.1 (STL, PLY, OBJ, XDMF, VTU, Abaqus, ANSYS, and the
  other ~25 formats Meshio supports): not run.
- Binary VTK / Gmsh files (verified manually in a probe to
  round-trip, but not run through the adapter): not run.
- POLYDATA VTK input (refused by Meshio 5.3.5; negative control in
  the evidence): excluded, re-verify before enabling.
- Time series (XDMF `TimeSeriesReader` / `TimeSeriesWriter`),
  the `meshio` CLI (`convert` / `info` / `compress`), point_data /
  cell_data, and cell types other than triangles: not run.
- Datasets other than the one triangulated box: not run.
- macOS and Windows adapter execution (pending CI live-test results
  on those runners; the live test runs in CI because Meshio is a
  `dev` extra locked in `uv.lock`).
- A CI job that installs Meshio from the manifest (it currently
  runs in CI from the lockfile, which pins the same 5.3.5).
