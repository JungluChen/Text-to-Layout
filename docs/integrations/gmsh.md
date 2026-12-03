# Gmsh acceptance work — checklist entry 039

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the unit-cube tetrahedral-mesh probe only.**
The supported operation is a run of the pinned gmsh 4.15.2
meshing, for a 1 x 1 x 1 um unit cube at the origin corner, the
OCC kernel building the solid and the Delaunay 3D mesher filling
it with tetrahedra at characteristic length 0.5 um: the mesh's
node count, tetrahedron / surface-triangle / edge-line / point
element counts, volume summed over Gmsh's tetrahedra, surface
area summed over its surface triangles, and bounds, with the mesh
exported as ASCII MSH 4.1 to `GmshProbe.msh`. The adapter parses
the written file back with a stdlib-only MSH 4.1 reader and
compares the recomputed volume (determinant/6 per tetrahedron)
and area (triangle cross products), bounds, and element counts
against the predeclared analytic truth, against Gmsh's own
in-memory node/element data, and against the file's own byte
identity. No CAD booleans beyond the single box, no mesh-size
refinement study, no second-order elements, no physical groups,
no solver coupling, and no full-toolkit claim is covered.

## Pinned source and scope

Upstream is the GitLab project `gmsh/gmsh` — the catalog
`source_hint` (`gmsh`) is confirmed, pillar 4 (Layout
Compilation, Geometry Cores & Meshing). Gmsh is the
three-dimensional finite-element mesh generator with a built-in
CAD engine (OpenCASCADE) and post-processor: it builds geometry,
generates 2D/3D meshes (triangles, quadrangles, tetrahedra,
hexahedra, prisms, pyramids), and writes them to disk in its MSH
format (among others). It is therefore an independent upstream
project in its own right — not a wrapper around Shapely (#036),
Clipper2 (#037), or Trimesh (#038). Those probe 2D geometry
(Shapely/GEOS, Clipper2 integer grids) or analyse meshes they are
handed (Trimesh); this adapter drives Gmsh itself —
`model.occ.addBox` builds the solid, `model.mesh.generate(3)`
fills it with tetrahedra, `model.mesh.getNodes` /
`model.mesh.getElements` report on it, `gmsh.write` writes MSH.
Gmsh's own documentation lists the OCC CAD kernel, the Delaunay
3D mesher, and MSH import/export among its core features; this
probe exercises those. The exact binary coordinates are the point:
the tetrahedra exactly tile the cube and the surface triangles
exactly tile its faces, so every volume and area is exact up to
float rounding and there is no meshing-approximation question at
all.

- Canonical upstream: `https://gitlab.onelab.info/gmsh/gmsh`
  (GitLab project id 3, default branch `master`). Two corrections
  to the dispatch brief are recorded here, in the same spirit as
  #035 (which found the brief's Gdspy license wrong): the brief
  wrote "GitLab geuz/gmsh", but `geuz/gmsh` does not exist on
  GitLab (API 404) — the canonical path is `gmsh/gmsh`; and the
  brief wrote only "GPL", where the actual license is
  GPL-2.0-or-later (see below), not GPL-3.0.
- Version: `gmsh 4.15.2` (GitLab tag `gmsh_4_15_2`, commit
  `657c8e915f60405e6cad0c8ec7faf812bfff1a60`, committed
  2026-03-24, "Release 4.15.2"). 4.15.2 is the version the
  repository's `uv.lock` resolves (`gmsh>=4.11` in the `fem`
  and `mesh` extras of `pyproject.toml`), and it is pinned here
  on purpose; it is also the upstream latest at review time
  (PyPI latest 4.15.2, released 2026-03-24; the newest
  `gmsh_4_*` tag on GitLab is `gmsh_4_15_2`), so there is no
  pin-vs-latest gap to record as remaining scope. PyPI wheel
  `gmsh-4.15.2-py2.py3-none-manylinux_2_24_x86_64.whl`
  (40,006,930 bytes), SHA-256
  `4076a948ce22625330d1413d4982e22b5c69fc2f0f7951f5df64c778cf54108c`
  — verified before install against the downloaded file and
  identical to the `uv.lock` wheel hash. Gmsh publishes wheels
  only, no sdist, so there is no sdist hash to record. The wheel
  bundles the compiled libgmsh (the `gmsh.py` module is a ctypes
  wrapper around it) plus a `gmsh` console script, and has no
  Python dependencies. The pinned install was built with system
  Python 3.12.3.
- License: **GPL-2.0-or-later** — the repository's `LICENSE.txt`
  (tag `gmsh_4_15_2`, verified three ways: the GitLab file at
  the pinned tag, the `gmsh.info` source tarball, and the GitLab
  tag archive, all carrying the same text) opens "Gmsh is
  provided under the terms of the GNU General Public License
  (GPL), Version 2 or later, with the following exception: The
  copyright holders of Gmsh give you permission to combine Gmsh
  with code included in the standard release of Netgen (from
  Joachim Schöberl), METIS (from George Karypis at the
  University of Minnesota), OpenCASCADE (from Open CASCADE
  S.A.S) and ParaView (from Kitware, Inc.) under their
  respective licenses." The `README.txt` at the same tag agrees
  ("distributed under the terms of the GNU General Public
  License, Version 2 or later, with an exception to allow for
  easier linking with external libraries"), the PyPI classifier
  is `License :: OSI Approved :: GNU General Public License v2
  or later (GPLv2+)` and the PyPI license field is `GPLv2+`,
  and the repository's own `THIRD_PARTY_NOTICES.md` already
  records SPDX `GPL-2.0-or-later` for this exact tag and commit
  (see below). The license was verified, not assumed.
  Compatibility verdict for **this integration pattern only**:
  the repository ships no Gmsh code; the adapter imports the
  installed package lazily, and the manifest installs that
  package from the pinned PyPI wheel for local use only, which
  the GPL permits (private use and running the program carry no
  copyleft obligation; the obligations to offer corresponding
  source attach to distributing or conveying Gmsh or a work
  based on it, which this repository does not do). No Gmsh
  source, object, or binary is vendored into this repository,
  and the adapter's own code is original repository code that
  merely calls the Gmsh API at runtime. The linking exception
  matters for the wheel itself: the bundled libgmsh is built
  against OpenCASCADE, and the exception expressly permits that
  combination. Anyone who later distributes a bundle containing
  Gmsh (or a derivative of it) must comply with
  GPL-2.0-or-later, including offering the corresponding source;
  that restriction is recorded here and in the manifest.
- Distribution channels checked (2026-12-03): PyPI (`gmsh`,
  platform wheels, hash above) is the pinned channel. The
  gmsh.info source tarball
  (`gmsh-4.15.2-source.tgz`, 18,496,049 bytes) and the GitLab
  tag archive were also downloaded and their `LICENSE.txt`
  contents verified identical to the tag's. One open flag, not
  a blocker: the source-archive SHA-256 recorded in the
  repository's own `THIRD_PARTY_NOTICES.md`
  (`9c743bcddc5199bbcb9ee5aaf333a47d2c450e6157b042716c549650a990dcd9`)
  matches neither the gmsh.info source tarball downloaded today
  (SHA-256
  `be3f66f225d27ba9fa014f07e83169285da8a051b0e8ab7103d88066b39bdd3e`)
  nor the GitLab tag archive (SHA-256
  `19e2a736149aef51682a2a51c8625c584d45f1fa4736f3caec79d39a3a0cd95a`,
  32,822,713 bytes). The reason is not established — release
  tarballs are not reproducible across regenerations (embedded
  timestamps), or the record names a different artifact. It
  does not affect this item, which pins the PyPI wheel (hash
  verified twice: download and `uv.lock`), not the source
  archive; the flag is recorded here for the coordinator to
  reconcile against `THIRD_PARTY_NOTICES.md`.
- This review corroborates, rather than corrects, the
  repository's own Gmsh records: `THIRD_PARTY_NOTICES.md`
  already names upstream `https://gitlab.onelab.info/gmsh/gmsh`,
  pinned ref `gmsh_4_15_2`, resolved commit
  `657c8e915f60405e6cad0c8ec7faf812bfff1a60`, SPDX
  `GPL-2.0-or-later`, copyright holders Christophe Geuzaine and
  Jean-Francois Remacle, install mode "uv optional dependency
  group mesh; external GPL runtime, source not vendored into
  the MIT package", and integration mode "external GPL mesh
  runtime producing .msh files for process-isolated file
  exchange with Palace", redistributing neither source nor
  binaries; `external_tools/gmsh/manifest.json` likewise
  records version 4.15.2, distribution `gmsh==4.15.2`,
  installation `uv sync --extra mesh`, and license "GNU GPL v2
  or later with upstream exception terms". The adapter in this
  item follows exactly that recorded integration mode.

## Relation to the repository's existing Gmsh surfaces

This item does not invent the Gmsh integration. The repository
already contains, prior to this item:

- `src/textlayout/mesh/gmsh_export.py`: writes a deterministic
  Gmsh GEO script for a substrate/metal extrusion (preparation
  only — it never runs Gmsh).
- `src/textlayout/fem/gmsh_physical.py`: `mesh_quarter_wave`
  lazily imports `gmsh` and generates a real tetrahedral mesh
  for the Palace quarter-wave benchmark (raising a
  `RuntimeError` when gmsh is absent).
- `src/textlayout/mesh/gmsh_pipeline.py`: headless pipeline
  (2D layout geometry + substrate stack -> Palace `.msh`),
  importing `gmsh` lazily and reporting
  `SKIPPED_SOLVER_ABSENT` when absent, falling back to writing
  a `.geo` script.
- `pyproject.toml` / `uv.lock`: `gmsh>=4.11` in the `fem` and
  `mesh` extras, resolved to 4.15.2 in the lockfile.
- `scripts/check_python_packages.py`: already probes the `gmsh`
  import (it runs in CI's all-extras job), and the CI workflow
  already installs `libglu1-mesa` on Linux Python 3.12 as the
  "Linux Gmsh shared-library prerequisite" for that job.
- `external_tools/gmsh/manifest.json` and
  `THIRD_PARTY_NOTICES.md`: the version/license records quoted
  above.
- `src/textlayout/integrations/inventory.py`: probe spec id 39,
  `modules=("gmsh",)`, `executables=("gmsh", "gmsh.exe")`,
  `env_var="TEXTLAYOUT_GMSH"`, kind `python+executable`. The spec
  was checked and is correct — `gmsh` is the importable module
  name (the PyPI distribution is a single-file `gmsh.py`
  ctypes wrapper around the bundled libgmsh), and the wheel
  also ships a `gmsh` console script (see below), so the
  executables entry is genuinely satisfied by the pip install,
  not only by a system binary — so no correction was needed
  (unlike #037, which fixed a wrong spec). The spec reports
  `MISSING` before install and `FOUND` after, verified here
  with the real inventory probe code (see the probe record).

What was missing, and what this item supplies: the
source/license review (this document), the typed
`SolverAdapter`, the plugin manifest, an isolated install
actually performed from the pinned wheel, a real execution with
the source-backed geometric comparison, and the
`completed.json` entry. The pre-existing `gmsh_export` /
`gmsh_physical` / `gmsh_pipeline` surfaces are not adapters,
do not parse MSH back, and do not compare against analytic
truth; they were not re-executed here.

## Three writer facts found during this item

Gmsh's ASCII MSH 4.1 `$Nodes` section does not interleave tags
and coordinates: each block lists all node tags first (one per
line), then all coordinates (one `x y z` line per node). A
parser written from the MSH 2.2 habit (tag and coordinates on
one line) misreads the file; the adapter's parser implements
the 4.1 layout and asserts the declared block/total counts and
tag range, so a misaligned read is a hard failure, never a
silent partial read.

Second: the volume/area sums are sensitive to the summation
method at the 1e-15 level. A manual `+=` loop over the same
1140 tetrahedra accumulates to volume 0.9999999999999996 and
over the same 540 triangles to area 6.0000000000000115, while
`math.fsum` (exactly rounded, on every supported Python) over
the same elements gives exactly 1.0 and 6.0. The adapter uses
`math.fsum` on both paths (API-side and file-side) so the two
independent readings are computed the same way, and so the
result does not depend on the Python version: the plain
built-in `sum` is Neumaier-compensated only since Python 3.12,
so on 3.11 it gives the same 0.9999999999999996 as the manual
loop — CI's Python 3.11 test jobs initially failed on the
tests' exact-equality assertions for exactly that reason, and
the switch from `sum` to `math.fsum` fixed them with no change
to any gate or recorded value. Both summation methods are
inside the 1e-9 gates either way.

Third: the MSH writer rounds coordinates to 16 significant
digits, so the in-memory API nodes and the file nodes agree to
~1e-15, not exactly (for example node 10: in-memory z
0.33333333333333237 vs file z 0.3333333333333324). The test
therefore compares API nodes against file nodes with a 1e-15
absolute tolerance, while the volume/area/bounds gates compare
against the analytic truth at 1e-9. Relatedly, the `$Entities`
bounding boxes in the file show the OCC tolerance as -1e-07
perturbations (for example `1 -1e-07 -1e-07 ...`), but the node
coordinates themselves are exact 0/1 at the corners — the
perturbation is in the entity metadata, not in the mesh.

## Adapter

`src/textlayout/solvers/gmsh_adapter.py::GmshAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy
discovery; missing or wrong-version gmsh returns
`SKIPPED_SOLVER_ABSENT`, never a pass). It discovers the
`gmsh` module from `TEXTLAYOUT_GMSH` (a directory holding
`gmsh.py`, or the file itself), then from the importable
`gmsh` module via `find_spec`. Identity is checked by reading
`gmsh.__version__`, which must be `4.15.2`. The adapter never
imports gmsh at module top level: the import happens inside
`execute()`, after the availability check, and an `ImportError`
there degrades to `SKIPPED_SOLVER_ABSENT`. Each run brackets
the Gmsh session with `initialize()` / `finalize()` in a
`try`/`finally`, so repeated runs in one process work.

Fixed smoke case (predeclared): the unit cube is the 1 x 1 x 1
um box at the origin corner (`occ.addBox(0, 0, 0, 1, 1, 1)`),
meshed in 3D at characteristic length 0.5 um
(`Mesh.CharacteristicLengthMax 0.5`, `Mesh.MshFileVersion 4.1`,
`General.Terminal 0`). The cube volume is 1.0 um^3 and its
surface area 6.0 um^2; its bounds are (0, 0, 0)-(1, 1, 1).
Observed on the pinned 4.15.2 on Linux (five byte-identical
runs, plus two adapter repeats): 341 nodes (8 corner + 12
edges x 5 + 6 faces x 34 + 69 volume), 1140 tetrahedra (MSH
type 4), 540 surface triangles (type 2), 72 edge lines (type
1), 8 point elements (type 15); the ASCII MSH 4.1 file is
50,449 bytes, format line `4.1 0 8`. Gmsh's own numbers come
from `model.mesh.getNodes` / `model.mesh.getElements(3)` /
`model.mesh.getElements(2)`; the independent re-read is the
stdlib-only MSH 4.1 parser in the adapter, with volume
recomputed from the tetrahedra and area from the surface
triangles.

First-principles reference: the truth is the declared geometry
itself, in exact arithmetic: cube 1*1*1 = 1.0 um^3, 6*1*1 =
6.0 um^2; the tetrahedra exactly tile the cube and the surface
triangles exactly tile its faces. The independent reader parses
the MSH file and computes bounds by min/max, volume by
determinant/6 per tetrahedron, and area from cross products.
Gates: gmsh version is 4.15.2; every volume/area within 1e-9
relative of its predeclared value, and the API and independent
values within 1e-9 of each other; every bound exact; node count
341, tet count 1140, tri count 540, line count 72, point count
8; the MSH file is exactly 50,449 bytes with format `4.1 0 8`;
the total volume is 1.0 um^3 (`GATE_MAX_REL_ERROR = 1e-9`). The
gates sit above the observed errors (every observed error is
exactly 0.0) while still rejecting a wrong geometry, case, or
install.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-gmsh/{venv,tmp}`,
Ubuntu 24.04.5 LTS x86_64, system Python 3.12.3; full command list
in `docs/integrations/plugins/039-gmsh.json`, step record in
`docs/progress/evidence/2026-12-03-145440/gmsh-install.json`):

- `python3 -m venv $HOME/.cache/textlayout-gmsh/venv`
  (system Python 3.12.3).
- `pip download gmsh==4.15.2 --no-deps`
  (40,006,930-byte wheel, sha256 `4076a948...` verified before
  install and identical to the `uv.lock` wheel hash).
- `pip install <local wheel>` (3 s; freeze: only `gmsh` from
  the pinned wheel — gmsh has no Python dependencies; the
  system `libGLU.so.1` the bundled libgmsh links against was
  already present on this machine, so no apt install was
  needed).
- `import gmsh` reports `__version__ == '4.15.2'` and the
  distribution metadata reports `4.15.2`; `gmsh.initialize`,
  `gmsh.model.occ.addBox`, `gmsh.model.mesh.generate`,
  `gmsh.model.mesh.getNodes`, `gmsh.model.mesh.getElements`,
  `gmsh.write` are importable, and the wheel's `gmsh` console
  script (`venv/bin/gmsh`, a 99-byte Python script calling
  `gmsh.initialize(sys.argv, run=True)`) prints `4.15.2` for
  `gmsh --version`. No system paths modified; no global
  install; base install unchanged.
- Repeat install: the same wheel (sha256 re-checked: OK)
  installed into a second isolated venv
  (`$HOME/.cache/textlayout-gmsh-repeat/venv`, 3 s) and imports
  as gmsh 4.15.2, meshing the same unit cube to the
  byte-identical MSH (sha256 `a2df4c06...`).

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-145440/`):

- `gmsh_run.json`: `all_gates_pass: true` (17/17 gates); return
  code 0; runtime 0.09 s; MSH sha256
  `a2df4c06d69e5ab77a2a3466a12303595d38444f058ad9d41a47b41b276df1f1`;
  volume 1.0 um^3, area 6.0 um^2, bounds (0, 0, 0)-(1, 1, 1),
  341 nodes, 1140 tetrahedra, 540 surface triangles, 72 edge
  lines, 8 point elements; independent MSH re-read volume
  1.0 um^3, area 6.0 um^2, bounds exact, same counts; Gmsh's
  own in-memory volume 1.0 um^3, area 6.0 um^2, bounds exact.
- `gmsh-reference-comparison.json`: independent stdlib-only
  re-read of the retained `GmshProbe.msh` and `gmsh_run.json`
  reproduces the run record's numbers exactly (35/35 checks),
  re-derives the volume/area from the predeclared truth, and
  confirms the gates pass.
- Repeat determinism: the run was repeated twice more at the
  pinned 4.15.2 install (primary run plus 2 repeats); all three
  MSH files are byte-identical (sha256 `a2df4c06...`) and the
  parsed geometry hash matches in all three
  (`geometry_sha256`
  `716eacee474d5b08367d613533d66a114e2ccf4ff23622cb7fd8c17a22c69407`
  in the run records). Five earlier direct Gmsh runs produced
  the same bytes as well.
- `gmsh-probe.json`: real inventory-probe runs — `MISSING`
  before install (reproduced live with a clean HOME and
  minimal PATH; the identical output was also observed directly
  before the install: `module(s) gmsh not importable; not
  located on PATH, .tools, or $HOME/.cache/textlayout-*`),
  `FOUND` after install two ways: under the isolated venv
  python via the importable module (version 4.15.2), and under
  system python3 via the wheel's `gmsh` console script found
  by the probe's `$HOME/.cache/textlayout-*` search (version
  None there, since the version is read from the module only).
- Local test run: 30 passed, including the live test executed
  against the real pinned 4.15.2 isolated install; the adapter
  is also mypy-strict clean (checked locally against stub
  signatures mirroring the real ones) and ruff clean.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (Gmsh GPL-2.0-or-later, verified three ways; gmsh 4.15.2,
  PyPI wheel sha256 `4076a948...`, GitLab tag `gmsh_4_15_2`
  commit `657c8e915f60405e6cad0c8ec7faf812bfff1a60`, upstream
  latest 4.15.2 — no pin-vs-latest gap; the catalog
  `source_hint` is confirmed and the brief's `geuz/gmsh` path
  corrected to `gmsh/gmsh`), typed adapter with lazy discovery
  and absent-tool honesty, probe-spec verification (already
  correct, no change), isolated install reproduced from the
  manifest (PyPI wheel installed into
  `$HOME/.cache/textlayout-gmsh/venv`, repeated once into a
  second venv), real unit-cube mesh execution with the
  independent MSH 4.1 re-read and exact analytic comparison
  passing, Linux platform run with repeat runs. Source/license,
  execution, reference and platform records are retained in
  completed.json. Entry 039 covers only the unit-cube mesh
  probe. One open flag (not a blocker): the source-archive
  SHA-256 in `THIRD_PARTY_NOTICES.md` matches neither the
  gmsh.info source tarball nor the GitLab tag archive as
  downloaded today; see the pinned-source section.
- Remaining scope: CAD booleans beyond the single box (fuse,
  cut, fragment) through the adapter; a mesh-size refinement
  study (convergence of a quantity under h-refinement);
  second-order (10-node tetrahedron) elements; physical groups
  and the existing `gmsh_pipeline.py` / `gmsh_physical.py`
  Palace-mesh path under the typed adapter; MSH 4.0 / MSH 2.2
  and binary-MSH reading; mesh-quality metrics (the
  `gmsh_physical.py` minimum/mean quality path); coupling the
  mesh to a solver run (Palace eigenmode on the generated mesh);
  macOS and Windows adapter execution (pending CI live-test
  results on those runners).
