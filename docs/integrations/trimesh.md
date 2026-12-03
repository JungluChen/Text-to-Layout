# Trimesh acceptance work — checklist entry 038

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the box/cube/STL probe only.**
The supported operation is a run of the pinned trimesh 4.12.2
computing, for a 2 x 3 x 4 um box and a 1 x 1 x 1 um unit cube, both
centred on the origin: each mesh's volume, surface area,
watertightness, winding consistency, Euler number, vertex/face
counts, bounds, and centre of mass; the box exported as binary STL
to `TrimeshProbe.stl`. The adapter parses the written file back
with a stdlib-only binary-STL reader and compares the recomputed
volume (divergence theorem) and area (triangle cross products),
bounds, and vertex set against the predeclared analytic truth,
against Trimesh's own reported volume/area, and against Trimesh's
own `load` re-read of the written file. No boolean operations,
convex hulls, ray queries, voxelisation, smoothing, subdivision,
scene graphs, and no full-toolkit claim is covered.

## Pinned source and scope

Upstream is the GitHub project `mikedh/trimesh` — the catalog
`source_hint` (`mikedh/trimesh`) is confirmed, pillar 4 (Layout
Compilation, Geometry Cores & Meshing). Trimesh is the pure-Python
library for loading and using triangular meshes: it loads, creates,
and analyses triangle meshes (STL/OBJ/PLY/GLTF and others),
computes mass properties (volume, surface area, centre of mass,
moments of inertia), checks watertightness and winding consistency,
and exports meshes back to disk. It is therefore an independent
upstream project in its own right — not a wrapper around Shapely
(#036), Clipper2 (#037), or the layout libraries (#031–#035).
Those probe 2D geometry (Shapely/GEOS, Clipper2 integer grids) or
Python layout libraries; this adapter drives Trimesh itself —
`trimesh.creation.box` builds the meshes, `mesh.volume` /
`mesh.area` / `mesh.is_watertight` / `mesh.euler_number` report on
them, `mesh.export` writes STL, `trimesh.load` re-reads it.
Trimesh's own documentation lists mass properties, watertightness
checks, and STL import/export among its core features; this probe
exercises those. The exact binary coordinates are the point: with
halves and integers every smoke-case coordinate is exact in binary
floating point, so every volume and area is exact and there is no
floating-point robustness question at all.

- Canonical upstream: `https://github.com/mikedh/trimesh`
- Version: `trimesh 4.12.2` (GitHub tag `4.12.2`, a lightweight
  tag pointing directly at commit
  `c2f5a3b5b3260c670641cb2bf3804b117f3ffa97`, committed
  2026-05-01, "Release: CI Hotfix (#2536)"). 4.12.2 is the version
  the repository's `uv.lock` resolves (`trimesh>=4.0` in
  `pyproject.toml`), and it is pinned here on purpose, so the live
  test executes in CI — the same reason #033 KLayout pins its
  uv.lock version 0.30.9. PyPI wheel
  `trimesh-4.12.2-py3-none-any.whl` (741,043 bytes), SHA-256
  `b5b5afa63c5272345f2858f7676bc8c217dc8a89f4fadf6193fe10a81b5ff2aa`
  — verified before install against the downloaded file and
  identical to the `uv.lock` wheel hash. PyPI sdist
  `trimesh-4.12.2.tar.gz` (842,220 bytes), SHA-256
  `c8ca31571ac00b112e4e160e66a2d4c3491df321f056bd33806be0485d1af9d9`
  per `uv.lock` (recorded, not installed). The wheel is the pinned
  artifact; it installs with only `numpy` (trimesh's sole hard
  dependency, `numpy>=1.21`; the isolated install resolved
  `numpy 2.5.5`). The pinned install was built with system Python
  3.12.3.
- Upstream latest at review time is `5.2.2` (released 2026-11-22,
  GitHub tag `5.2.2`, commit
  `28802bd988de46663ed599de475f72f3315f5d7c`, "Release: Alpha
  Transparency Cleanups (#2684)"; PyPI wheel SHA-256
  `579ab2cf8e4eef32d15b2915843f16dac87c8142530c833309c28c3e54dee7c9`,
  sdist SHA-256
  `720b37ba1c72617c96fa1906cfd8beccd7abab808dbd63799d8600a0e95a891a`).
  The pinned 4.12.2 is the lockfile version, not the upstream
  latest. The gap is recorded here rather than silently upgraded:
  this item pins what the lockfile actually resolves (4.12.2), and
  a move to 5.2.2 (with a lockfile bump) is remaining scope.
  A local dev venv that drifted to a newer trimesh (this machine's
  ttl-venv has 5.2.2) makes the live test skip there, never fail.
- License: **MIT** — the repository's `LICENSE.md` is the MIT
  License (GitHub API `license.spdx_id` is `MIT` for
  `mikedh/trimesh`; the PyPI classifier is `License :: OSI
  Approved :: MIT License` and the PyPI license text is the MIT
  license, Copyright (c) 2023 Michael Dawson-Haggerty). The license
  was verified three ways (GitHub API, PyPI classifier, PyPI
  license text), not assumed. Compatibility verdict for **this
  integration pattern only**: the repository ships no Trimesh
  code; the adapter imports the installed package lazily, and the
  manifest installs that package from the pinned PyPI wheel for
  local use only, which the MIT license permits. No Trimesh source,
  object, or binary is vendored into this repository.
- Distribution channels checked (2026-12-03): PyPI (`trimesh`,
  universal wheel, hash above) is the pinned channel. There is no
  conda channel used, per the isolation contract (an isolated venv,
  not a conda environment).

## Relation to the repository's existing Trimesh surfaces

This item does not invent the Trimesh integration. The repository
already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 38,
  `modules=("trimesh",)`, kind `python` (no `executables`, no
  `env_var`). The spec was checked and is correct — `trimesh` is
  the importable module name — so no correction was needed (unlike
  #037, which fixed a wrong spec). The spec reports `MISSING`
  before install and `FOUND` after, verified here with the real
  inventory probe code (see the probe record).
- `pyproject.toml` / `uv.lock`: `trimesh>=4.0` is a core
  dependency, resolved to 4.12.2 in the lockfile. That is why the
  live test executes in CI instead of skipping (the #036/#037
  tools are not core dependencies, so their live tests skip in
  CI). The adapter still lazy-imports trimesh and still reports
  `SKIPPED_SOLVER_ABSENT` when the pinned version is absent, so
  the core never depends on the adapter's execution path.
- `src/textlayout/_legacy/cad_export.py`: the frozen legacy code
  already calls `trimesh.creation.box` (the same API this adapter
  uses) to build a box mesh. No typed `SolverAdapter` for Trimesh
  existed anywhere in the repository, and the CI package probe
  (`scripts/check_python_packages.py`, which lists `trimesh`)
  only proves the package imports — it is not an adapter, an
  execution, or a comparison.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually performed from the pinned
wheel, a real execution with the source-backed geometric
comparison, and the `completed.json` entry. One probe subtlety is
recorded, not hidden: trimesh ships no executable, so the probe
is module-only, its `FOUND` status comes from the importable
`trimesh` package alone, and the adapter gates on the exact
version `4.12.2` (read from `trimesh.__version__`, with the
distribution metadata as fallback).

## Two writer facts found during this item

Trimesh's binary STL export is byte-deterministic for this case:
the 2 x 3 x 4 um box always writes 684 bytes (84-byte header + 12
triangles of 50 bytes), and the primary run plus two repeats are
byte-identical (sha256
`09ecb0fe943709ccdc45156b8ee4947f17f48b6cbc0931782ea6df86d1efc37d`),
so the STL hash is a usable identity for the run. The parser
asserts the binary layout (byte length must equal 84 + 50 x the
header count), so an ASCII STL or a truncated file is a hard
failure, never a silent partial read; stored normals are ignored
and volume/area are recomputed from the vertices alone.

Second: `trimesh.creation.box` in 4.12.2 returns a plain `Trimesh`
object (not a `Box` primitive subclass instance with extra
state), and the adapter reads every number through plain-Python
coercions (`float`/`int`/`bool`/`len`) in one helper, never
assuming NumPy scalars — the same code runs against the real
trimesh and against the test doubles.

## Adapter

`src/textlayout/solvers/trimesh_adapter.py::TrimeshAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy discovery;
missing or wrong-version trimesh returns `SKIPPED_SOLVER_ABSENT`,
never a pass). It discovers the `trimesh` package from
`TEXTLAYOUT_TRIMESH` (a directory holding a `trimesh` package, or
the package directory itself), then from the importable `trimesh`
module via `find_spec`. Identity is checked by reading
`trimesh.__version__`, which must be `4.12.2`. The adapter never
imports trimesh at module top level: the import happens inside
`execute()`, after the availability check, and an `ImportError`
there degrades to `SKIPPED_SOLVER_ABSENT`.

Fixed smoke case (predeclared): the box is the 2 x 3 x 4 um
rectangular box centred on the origin (bounds (-1, -1.5, -2)-
(1, 1.5, 2)); the cube is the 1 x 1 x 1 um unit cube centred on
the origin (bounds (-0.5, -0.5, -0.5)-(0.5, 0.5, 0.5)). The box
volume is 24.0 um^3 and its area 52.0 um^2; the cube volume is
1.0 um^3 and its area 6.0 um^2; the total volume is 25.0 um^3.
Both meshes have 8 vertices, 12 triangular faces, Euler number 2,
are watertight with consistent winding, and have centre of mass at
the origin. The box is exported as binary STL to
`TrimeshProbe.stl` (684 bytes, 12 triangles). Trimesh's own
numbers come from `mesh.volume` / `mesh.area` / `mesh.bounds` /
`mesh.is_watertight` / `mesh.euler_number` and friends; Trimesh's
own re-read is `trimesh.load` of the written file (volume 24.0,
area 52.0, watertight, 12 triangles). The independent re-read is
the stdlib-only binary-STL parser in the adapter, with volume
recomputed by the divergence theorem and area from triangle cross
products.

First-principles reference: the truth is the declared geometry
itself, in exact arithmetic: box 2*3*4 = 24.0 um^3,
2*(2*3 + 3*4 + 4*2) = 52.0 um^2; cube 1*1*1 = 1.0 um^3,
6*1*1 = 6.0 um^2; total 25.0 um^3; binary STL 84 + 50*12 =
684 bytes. The independent reader parses the STL with `struct`
and computes bounds by min/max, volume by the divergence theorem,
and area from cross products. Gates: trimesh version is 4.12.2;
every volume/area within 1e-9 relative of its predeclared value,
of Trimesh's own reported value, and of Trimesh's own re-read
value; every bound exact; every vertex set exact; both meshes
watertight, winding-consistent, enclosing a volume, Euler number
2, 8 vertices, 12 faces, centre of mass at the origin; the STL
has exactly 12 triangles and 684 bytes; the total volume is
25.0 um^3 (`GATE_MAX_REL_ERROR = 1e-9`). The gates sit above the
observed errors (every observed error is exactly 0.0) while still
rejecting a wrong geometry, case, or install.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-trimesh/{venv,tmp}`,
Ubuntu 24.04.5 LTS x86_64, system Python 3.12.3; full command list
in `docs/integrations/plugins/038-trimesh.json`, step record in
`docs/progress/evidence/2026-12-03-142655/trimesh-install.json`):

- `python3 -m venv $HOME/.cache/textlayout-trimesh/venv`
  (system Python 3.12.3).
- `pip download trimesh==4.12.2 --no-deps`
  (741,043-byte wheel, sha256 `b5b5afa6...` verified before
  install and identical to the `uv.lock` wheel hash).
- `pip install <local wheel>` (8 s; freeze: `trimesh` from the
  pinned wheel and `numpy 2.5.5` — trimesh's only hard dependency;
  see the install record).
- `import trimesh` reports `__version__ == '4.12.2'` and the
  distribution metadata reports `4.12.2`; `trimesh.creation.box`,
  `mesh.volume`, `mesh.area`, `mesh.is_watertight`,
  `mesh.is_winding_consistent`, `mesh.euler_number`, `mesh.export`,
  `trimesh.load` are importable. No system paths modified; no
  global install; base install unchanged.
- Repeat install: the same wheel (sha256 re-checked: OK) installed
  into a second isolated venv
  (`$HOME/.cache/textlayout-trimesh-repeat/venv`, 7 s) and imports
  as trimesh 4.12.2, reporting box volume 24.0, area 52.0,
  watertight True.

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-142655/`):

- `trimesh_run.json`: `all_gates_pass: true` (31/31 gates); return
  code 0; runtime 0.01 s; STL sha256
  `09ecb0fe943709ccdc45156b8ee4947f17f48b6cbc0931782ea6df86d1efc37d`;
  box volume 24.0 um^3, area 52.0 um^2, bounds
  (-1.0, -1.5, -2.0)-(1.0, 1.5, 2.0), watertight, winding
  consistent, Euler 2, 8 vertices, 12 faces, centre of mass
  (0, 0, 0); cube volume 1.0 um^3, area 6.0 um^2, bounds
  (-0.5, -0.5, -0.5)-(0.5, 0.5, 0.5), watertight, winding
  consistent, Euler 2, 8 vertices, 12 faces, centre of mass
  (0, 0, 0); total volume 25.0 um^3 vs expected 25.0 um^3
  (relative error 0.0); independent STL re-read volume 24.0 um^3,
  area 52.0 um^2, bounds exact, 12 triangles, 684 bytes;
  Trimesh's own `load` re-read volume 24.0 um^3, area 52.0 um^2,
  watertight, 12 triangles.
- `trimesh-reference-comparison.json`: independent stdlib-only
  re-read of the retained `TrimeshProbe.stl` and `trimesh_run.json`
  reproduces the run record's numbers exactly (50/50 checks),
  re-derives the volumes/areas from the predeclared truth, and
  confirms the gates pass.
- Repeat determinism: the run was repeated twice more at the
  pinned 4.12.2 install (primary run plus 2 repeats); all three
  STL files are byte-identical (sha256 `09ecb0fe...`) and the
  parsed geometry hash matches in all three
  (`geometry_sha256` in the run records).
- `trimesh-probe.json`: real inventory-probe run — `MISSING`
  under the system python3 (3.12.3, no trimesh:
  `find_spec('trimesh')` returns `None`), `FOUND` at the isolated
  venv's `site-packages/trimesh/__init__.py` after install,
  trimesh 4.12.2 (probe run with `import_modules=True`).
- Local test run: 23 passed, 1 skipped (the live test skips
  under the ttl-venv's drifted trimesh 5.2.2, as designed); the
  live test was additionally executed against the real pinned
  4.12.2 isolated install and passes.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (Trimesh MIT, verified three ways; trimesh 4.12.2, PyPI wheel
  sha256 `b5b5afa6...`, GitHub tag 4.12.2 commit
  `c2f5a3b5b3260c670641cb2bf3804b117f3ffa97`, upstream latest
  5.2.2, tag 5.2.2 commit
  `28802bd988de46663ed599de475f72f3315f5d7c`; the catalog
  `source_hint` is confirmed), typed adapter with lazy discovery
  and absent-tool honesty, probe-spec verification (already
  correct, no change), isolated install reproduced from the
  manifest (PyPI wheel installed into
  `$HOME/.cache/textlayout-trimesh/venv`, repeated once into a
  second venv), real box/cube/STL execution with the independent
  binary-STL re-read and exact analytic comparison passing,
  Linux platform run with repeat runs. Source/license, execution,
  reference and platform records are retained in completed.json.
  Entry 038 covers only the box/cube/STL probe.
- Remaining scope: a move to upstream trimesh 5.2.2 (with a
  `uv.lock` bump; the adapter currently pins the lockfile version
  4.12.2); boolean operations on meshes (intersection, union,
  difference, via Manifold3D or Blender); convex hulls; ray-mesh
  queries; voxelisation; Laplacian smoothing and subdivision;
  cross sections / slicing; scene graphs and transforms; nearest
  point / signed distance; PLY/OBJ/GLTF I/O beyond the single
  written STL; macOS and Windows adapter execution (pending CI
  live-test results on those runners).
