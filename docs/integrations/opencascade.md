# OpenCASCADE acceptance work — checklist entry 040

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the B-Rep box + boolean-fuse probe only.**
The supported operation is a run of the pinned pythonocc-core
8.0.1.2 (OCCT 8.0.1) B-Rep construction: a 2 x 3 x 4 um box at the
origin corner, measured (volume, surface area, centre of mass,
bounds); the fuse of two 2 x 2 x 2 um boxes (one at the origin
corner, one shifted +1 um in x) into the 3 x 2 x 2 um union,
measured the same way, with face count; the fused solid
tessellated and its volume/area recomputed from the triangulation
alone with stdlib math; the fused solid written as a BRep file
(`OpenCascadeProbe.brep`) and re-imported into a fresh shape and
re-measured. No CAD operation beyond the single box and the single
fuse, no STEP/IGES round-trip through the adapter, no
meshing-refinement study, no solver coupling, and no full-toolkit
claim is covered.

## Pinned source and scope

Upstream is two projects, pinned together: the kernel OpenCASCADE
Technology (OCCT, `github.com/Open-Cascade-SAS/OCCT`) and its
maintainer-supported Python binding pythonocc-core
(`github.com/tpaviot/pythonocc-core`), which is the catalog
`source_hint` (`tpaviot/pythonocc-core`), confirmed, pillar 4
(Layout Compilation, Geometry Cores & Meshing). OCCT is the
open-source C++ boundary-representation (B-Rep) 3D CAD geometry
kernel: it builds solids, runs boolean operations on them (fuse,
cut, common), measures inertial properties, bounds them,
tessellates them, and writes them in its BRep format (among others,
STEP/IGES/STL). pythonocc-core exposes almost all OCCT C++ classes
under the same names through the `OCC.Core` namespace. It is
therefore an independent upstream project in its own right — not a
wrapper around Shapely (#036), Clipper2 (#037), or Trimesh (#038),
which probe 2D geometry or analyse meshes they are handed, and not
Gmsh (#039), which drives its own OCC kernel only to mesh a box:
this adapter drives the OCCT kernel itself —
`BRepPrimAPI_MakeBox` builds the solids, `BRepAlgoAPI_Fuse` fuses
two of them, `BRepGProp` measures the result,
`BRepMesh_IncrementalMesh` tessellates it, and `BRepTools` writes
the BRep file. The exact numbers are the point: the box volume is
24.0 um^3 and its surface area 52.0 um^2; the fused union is the
3 x 2 x 2 um box, so its volume is 12.0 um^3 and its area
32.0 um^2; all faces are planar, so the triangulation is exact and
every volume and area is exact up to float rounding.

- Canonical upstreams:
  `https://github.com/tpaviot/pythonocc-core` (binding) and
  `https://github.com/Open-Cascade-SAS/OCCT` (kernel).
- Version: **pythonocc-core 8.0.1.2** (GitHub release 2026-10-14,
  tag `8.0.1.2`, commit
  `6c0a2d8abd516b3142d19cb54bc278f6c264b4b0`, built on OpenCascade
  8.0.1 and SWIG 4.5.1), conda-forge build
  `pythonocc-core-8.0.1.2-novtk_h7a2a5ce_1` (conda sha256
  `5c004a2d76e5d308439eb310f380413c8314a74ba11074a36f2f635099c55fb5`).
  **OCCT 8.0.1** (GitHub tag `V8_0_1`, commit
  `b8f597c677811d1f9f4d8a97f5ae2825c0353a42`), conda-forge build
  `occt-8.0.1-novtk_h6e372de_101` (conda sha256
  `a614d7625a2e2278ff877eea340f1a3d980c691e0d3f8522a6da3fd28c38b2d4`).
  8.0.1.2 is the upstream latest pythonocc-core release at review
  time (GitHub releases list), so there is no pin-vs-latest gap on
  the binding. There IS a one-patch gap on the kernel, recorded
  here, not hidden: the upstream latest kernel is **8.0.2** (tag
  `V8_0_2`, commit
  `83f9abe9477af36e4ca218e1468068aed052779f`, released 2026-11-22),
  and there is no pythonocc-core release built on 8.0.2 yet — the
  pin follows the binding, and the binding follows the kernel.
  The binding version is read at runtime from
  `OCC.Core.VERSION` (`"8.0.1.2"`); there is no runtime accessor
  for the kernel version (see the version-probe note below), so
  the kernel version is pinned by the conda build and corroborated
  by the STEP writer header (`'Open CASCADE STEP processor 8.0'`,
  observed in a probe STEP export).
- Distribution channel checked (2026-12-03): there is NO
  `pythonocc-core` distribution on PyPI at all (`pip index
  versions pythonocc-core` returns no matching distribution) —
  the maintainer-supported channel is conda-forge only
  (pythonocc-core README: "Install with conda ...
  `conda install -c conda-forge pythonocc-core=8.0.1.2`", for
  Python 3.10–3.14). Two alternatives were checked and rejected,
  with reasons: `pythonocc-core-wheels` on PyPI (7.9.3.post1) is
  an UNOFFICIAL repack of the conda-forge binary, explicitly "not
  affiliated with, endorsed by, or supported by the
  pythonocc-core or OpenCASCADE (OCCT) maintainers" — pinning an
  unofficial repack as the source of record would be weaker
  provenance than the maintainer channel; and `cadquery-ocp` on
  PyPI (latest 8.0.1.1.0, the CadQuery project's OCCT 8.0.1
  binding, module `OCP`) is a different binding with a different
  API surface (`OCP.*` instead of `OCC.Core.*`) — it is recorded
  as a future alternative in remaining scope, not used here. The
  pinned install is therefore the conda-forge build, installed
  with micromamba 2.10.0 (static binary, tarball sha256
  `9a97976244929bbae28fb1fae504e74a3e7e6d1932870e3a03321f01b7fbd07b`,
  the same tarball #015 Meep and #020 FEniCS pinned) into
  `$HOME/.cache/textlayout-opencascade/env` (Python 3.12.16,
  numpy 2.5.5; 84 conda packages, full freeze in
  `docs/progress/evidence/2026-12-03-153722/opencascade-install.json`).
- License: **OCCT LGPL-2.1-only** (with the Open CASCADE
  exception v1.0) and **pythonocc-core LGPL-3.0-or-later** — both
  verified from the pinned tags, not assumed. The OCCT
  repository at `V8_0_1` (and at `V8_0_2`) ships
  `LICENSE_LGPL_21.txt`, the LGPL 2.1 text, plus
  `OCCT_LGPL_EXCEPTION.txt`: "Open CASCADE exception (version
  1.0) to GNU LGPL version 2.1. The object code (i.e. not a
  source) form of a 'work that uses the Library' can incorporate
  material from a header file that is part of the Library. As a
  special exception ... you may distribute such object code
  incorporating material from header files provided with the Open
  CASCADE Technology libraries ... under terms of your choice,
  provided that you give prominent notice ... that it makes use
  of or is based on facilities provided by the Open CASCADE
  Technology software." Conda-forge metadata agrees:
  `LGPL-2.1-only` for the occt package. The pythonocc-core
  repository at tag `8.0.1.2` ships a `LICENSE` carrying the
  LGPL-3.0 "or any later version" text; conda-forge reports
  `LGPL-3.0-or-later` for the pythonocc-core package (GitHub
  repository metadata shortens this to `LGPL-3.0`).
  Compatibility verdict for **this integration pattern only**,
  following the #014 FastHenry2 analysis (the repository ships no
  upstream code and never links it; the adapter invokes a
  user-installed external install) and the #039 Gmsh analysis
  (private use and running the program carry no copyleft
  obligation): the repository ships no OCCT or pythonocc-core
  code; the adapter imports the installed `OCC` package lazily,
  and the manifest installs that package from conda-forge for
  local use only, which both LGPL versions permit (running the
  library carries no copyleft obligation; the obligations to
  offer corresponding source attach to distributing the library
  or a work based on it, which this repository does not do). The
  adapter's own code is original repository code that merely
  calls the OCCT API at runtime through the binding. The OCCT
  exception matters for the installed libraries themselves: the
  conda-forge `occt` build is dynamically linked, and the
  exception expressly permits distributing object code that
  incorporates OCCT header material. Anyone who later
  distributes a bundle containing OCCT or pythonocc-core must
  comply with LGPL-2.1-only (OCCT) and LGPL-3.0-or-later
  (pythonocc-core), including offering the corresponding source;
  that restriction is recorded here and in the manifest.
- One correction to the dispatch brief is recorded here, in the
  same spirit as #035 (which found the brief's Gdspy license
  wrong) and #039 (which found the brief's Gmsh upstream path and
  license wrong): the brief wrote only "OpenCASCADE is LGPL",
  where the actual licenses are the two distinct ones above —
  OCCT is LGPL-2.1-only with the Open CASCADE exception, and the
  pinned binding pythonocc-core is LGPL-3.0-or-later. Neither is
  "LGPL" unqualified, and the two must not be conflated.

## Relation to the repository's existing OpenCASCADE surfaces

This item does not invent the repository's OpenCASCADE contact.
The repository already contains, prior to this item:

- `src/textlayout/mesh/gmsh_export.py`, `fem/gmsh_physical.py`,
  `mesh/gmsh_pipeline.py`: Gmsh surfaces whose OCC kernel is the
  same OCCT library (Gmsh bundles it), but none of them imports
  OCCT directly — they drive Gmsh, not the kernel.
- `docs/integrations/gmsh.md` and `THIRD_PARTY_NOTICES.md`:
  Gmsh's GPL-2.0-or-later linking exception expressly names
  OpenCASCADE as a permitted combination.
- `src/textlayout/integrations/inventory.py`: probe spec id 40,
  `modules=("OCC", "cadquery")`. The spec was WRONG and is
  corrected by this item (see the probe record): `cadquery` is a
  separate parametric CAD library built on a different OCCT
  binding (OCP), not pythonocc-core — its presence must not mark
  OpenCASCADE FOUND, exactly the #037 class of error (a wrong
  pre-existing spec). The corrected spec is
  `modules=("OCC",)`, `env_var="TEXTLAYOUT_OPENCASCADE"`, kind
  `python`; there is no OCC executable to probe (pythonocc-core
  ships no CLI), so there is no executables entry.

What was missing, and what this item supplies: the
source/license review (this document), the typed
`SolverAdapter`, the probe-spec correction, the plugin manifest,
an isolated install actually performed from the pinned
conda-forge builds (repeated once into a second prefix), a real
execution with the source-backed geometric comparison, and the
`completed.json` entry.

## Three writer facts found during this item

First: pythonocc-core 8.x renamed its SWIG surface. The
lowercase helper classes are the API now: `brepgprop`
(not `BRepGProp`) with `VolumeProperties`/`SurfaceProperties`,
`brepbndlib` (not `BRepBndLib`) with `Add`, `breptools` (not
`BRepTools`) with `Write`/`Read`. The old CamelCase names raise
`ImportError` ("did you mean: '_BRepGProp'"). The downcast
helpers are gone too (`TopoDS.Face_s` does not exist; the
explorer already returns the most derived shape type, and
`BRep_Tool.Triangulation(face, loc)` takes the face directly).
`Standard_Version` is not exposed at all — there is no runtime
accessor for the kernel version; the binding version is
`OCC.Core.VERSION` and the kernel version is pinned by the conda
build.

Second: the OCCT bounding box carries the kernel's tolerance
enlargement (about 1e-7 um on this build): the box bounds read
`[-1e-07, -1e-07, -1e-07, 2.0000001, 3.0000001, 4.0000001]`
and the fused bounds
`[-1e-07, -1e-07, -1e-07, 3.0000001, 2.0000001, 2.0000001]`,
while the triangulation bounds are exact
`[0, 0, 0, 3, 2, 2]`. Bounds are therefore gated at 1e-6 um
absolute, not exact — the same phenomenon #039 recorded for
Gmsh's `$Entities` bounding boxes.

Third: the volume/area sums are sensitive to the summation
method at the 1e-16 level. The GProp volume reads
23.999999999999996 (box) and 11.999999999999995 (fused) — relative
errors 1.48e-16 and 4.44e-16 — while the triangulation sums are
exactly 12.0 and 32.0. The adapter uses `math.fsum` (exactly
rounded, on every supported Python) on the triangulation path,
so the result does not depend on the Python version: the plain
built-in `sum` is Neumaier-compensated only since Python 3.12,
so on 3.11 it would accumulate the same rounding artefacts as a
manual loop (the #039 lesson).

## Adapter

`src/textlayout/solvers/opencascade_adapter.py::OpenCascadeAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy
discovery; missing or wrong-version pythonocc-core returns
`SKIPPED_SOLVER_ABSENT`, never a pass). It discovers the `OCC`
package from `TEXTLAYOUT_OPENCASCADE` (a directory holding the
`OCC` package, a conda environment prefix, or the environment's
Python binary), then from the importable `OCC` module via
`find_spec`. Identity is checked by reading
`OCC.Core.VERSION`, which must be `8.0.1.2`. The adapter never
imports OCC at module top level: the import happens inside
`execute()`, after the availability check, and an `ImportError`
there degrades to `SKIPPED_SOLVER_ABSENT`.

Fixed smoke case (predeclared): box A is the 2 x 3 x 4 um box at
the origin corner (`BRepPrimAPI_MakeBox(gp_Pnt(0, 0, 0),
gp_Pnt(2, 3, 4))`); the fuse is `BRepAlgoAPI_Fuse` of box B
(2 x 2 x 2 um at the origin) with box C (2 x 2 x 2 um at
(1, 0, 0) um); the tessellation is
`BRepMesh_IncrementalMesh(0.1, False, 0.2, True)`. The box volume
is 24.0 um^3 and its surface area 52.0 um^2; the fused union is
the 3 x 2 x 2 um box, volume 12.0 um^3, area 32.0 um^2; its
bounds are (0, 0, 0)-(3, 2, 2) um and its centre of mass is
(1.5, 1.0, 1.0) um. Observed on the pinned 8.0.1.2 on Linux
(two adapter runs, plus the standalone probes): box volume
23.999999999999996, area 52.0, centre (1.0, 1.5, 2.0), 14 fused
faces, 28 triangulation triangles, 16 distinct vertices, the
triangulation volume exactly 12.0 and area exactly 32.0, the
BRep round-trip volume 11.999999999999995 and area 32.0; the
BRep file is 8,433 bytes and byte-identical across both runs
(sha256
`870df95f514cb5dd54494e357b0a71eaa6bb40a0e1874fd29a4713edfe001014`).

First-principles reference: the truth is the declared geometry
itself, in exact arithmetic: box 2*3*4 = 24.0 um^3,
2*(2*3 + 2*4 + 3*4) = 52.0 um^2; fuse 8 + 8 - 4 overlap =
12.0 um^3, 2*(3*2 + 3*2 + 2*2) = 32.0 um^2; the four side faces
are each split into three pieces at the x=1 and x=2 seam planes,
plus the two end faces, for 14 faces; 14 faces x 2 triangles =
28 triangles; the triangulation volume is the divergence-theorem
sum over the triangles and the area the cross-product sum, both
computed with `math.fsum`. Gates: pythonocc version is 8.0.1.2;
every volume/area within 1e-9 relative of its predeclared value;
every centre of mass within 1e-9 um absolute; every bound within
1e-6 um absolute; face count 14, triangle count 28; the BRep file
non-empty; the fuse reports done. The gates sit above the
observed errors (at most ~4.4e-16 relative on the GProp sums,
0.0 on the triangulation sums) while still rejecting a wrong
geometry, case, or install.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-opencascade/{env,root,tmp}`,
Ubuntu 24.04.5 LTS x86_64, system Python 3.12.3; full command list
in `docs/integrations/plugins/040-opencascade.json`, step record in
`docs/progress/evidence/2026-12-03-153722/opencascade-install.json`):

- `curl -sL https://micro.mamba.pm/api/micromamba/linux-64/latest`
  (micromamba 2.10.0 tarball, sha256 `9a979762...` verified before
  use, the same tarball #015 and #020 pinned).
- `micromamba create -y --prefix
  $HOME/.cache/textlayout-opencascade/env -c conda-forge
  'pythonocc-core=8.0.1.2' 'python=3.12.*'` (84 conda packages;
  `pythonocc-core 8.0.1.2 novtk_h7a2a5ce_1`,
  `occt 8.0.1 novtk_h6e372de_101`, Python 3.12.16, numpy 2.5.5).
- `from OCC.Core import VERSION` reports `'8.0.1.2'`;
  `BRepPrimAPI_MakeBox`, `BRepAlgoAPI_Fuse`, `brepgprop`,
  `GProp_GProps`, `Bnd_Box`, `brepbndlib`, `breptools`,
  `BRepMesh_IncrementalMesh`, `TopExp_Explorer`,
  `BRep_Tool.Triangulation` are importable. No system paths
  modified; no global install; base install unchanged.
- Repeat install: the same manifest command installed into a
  second isolated prefix
  (`$HOME/.cache/textlayout-opencascade-repeat/env`, tarball
  sha256 re-checked OK) and imports as pythonocc-core 8.0.1.2,
  building the same 2x3x4 um box with volume
  23.999999999999996 um^3, identical to the primary install.

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-153722/`):

- `opencascade_run.json`: `all_gates_pass: true` (18/18 gates);
  return code 0; runtime 0.02 s; BRep sha256 `870df95f...`;
  box volume 23.999999999999996 um^3, area 52.0 um^2, centre
  (1.0, 1.5, 2.0), bounds within 1e-6; fused volume
  11.999999999999995 um^3, area 32.0 um^2, centre
  (1.5000000000000007, 1.0, 1.0), bounds within 1e-6, 14 faces;
  triangulation 28 triangles, 16 vertices, volume 12.0 um^3,
  area 32.0 um^2, bounds exact; BRep round-trip volume
  11.999999999999995 um^3, area 32.0 um^2, bounds within 1e-6.
- `opencascade-reference-comparison.json`: independent stdlib-only
  re-read of the retained `OpenCascadeProbe.brep` and
  `opencascade_run.json` reproduces the run record's numbers
  exactly (40/40 checks), re-derives the triangulation
  volume/area from the recorded triangles, and confirms the gates
  pass.
- Repeat determinism: the run was repeated once at the pinned
  8.0.1.2 install (primary run plus 1 repeat, retained as
  `opencascade_run_repeat.json`); both BRep files are
  byte-identical (sha256 `870df95f...`) and all numbers identical.
- `opencascade-probe.json`: real probe behaviour — `MISSING`
  before install (reproduced live with a clean HOME and minimal
  PATH: system python3 `find_spec("OCC")` returns None),
  `FOUND` after install (the isolated env python locates the
  `OCC` module at
  `$HOME/.cache/textlayout-opencascade/env/lib/python3.12/site-packages/OCC/__init__.py`).
  The probe's version field is None BY DESIGN for this target:
  it reads the top-level module's `__version__`, and
  pythonocc-core defines no `OCC.__version__` (verified: None);
  the pinned version is read from `OCC.Core.VERSION` by the
  adapter gate and recorded in the probe record's version-probe
  section. The probe-spec correction (`cadquery` removed) is
  verified by the same record.
- Local test run: 20 passed, including the live test executed
  against the real pinned 8.0.1.2 isolated install (run through
  the adapter with stub `textlayout` modules mirroring the real
  package APIs, since no repo checkout exists on this machine);
  the adapter is also mypy-strict clean and ruff clean.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (OCCT LGPL-2.1-only with the Open CASCADE exception, verified
  at tags `V8_0_1` and `V8_0_2`; pythonocc-core LGPL-3.0-or-later,
  verified at tag `8.0.1.2`; pythonocc-core 8.0.1.2, conda-forge
  build `novtk_h7a2a5ce_1`, OCCT 8.0.1, conda-forge build
  `novtk_h6e372de_101`; the catalog `source_hint` is confirmed
  and the brief's unqualified "LGPL" is corrected to the two
  distinct licenses; the kernel pin-vs-latest gap — 8.0.1 pinned
  vs 8.0.2 latest — is recorded), typed adapter with lazy
  discovery and absent-tool honesty, probe-spec correction
  (`cadquery` removed, `TEXTLAYOUT_OPENCASCADE` added),
  isolated install reproduced from the manifest (conda-forge via
  micromamba 2.10.0, repeated once into a second prefix), real
  box + fuse execution with the independent triangulation re-read
  and BRep round-trip against exact analytic values passing,
  Linux platform run with repeat runs. Source/license, execution,
  reference and platform records are retained in completed.json.
  Entry 040 covers only the box + fuse probe.
- Remaining scope: STEP/IGES round-trip through the adapter
  (the STEP writer header already corroborates OCCT 8.0 in a
  probe export); cut/common booleans through the adapter; a
  meshing-refinement study (convergence of a quantity under
  h-refinement); the OCP/cadquery-ocp binding as an alternative
  pip-installable OCCT 8.0.1 route (cadquery-ocp 8.0.1.1.0 on
  PyPI, module `OCP`); coupling the B-Rep solid to a solver run
  (mesh export to Palace/Gmsh); the OCCT 8.0.2 kernel upgrade
  when a pythonocc-core release is built on it; macOS and Windows
  adapter execution (pending CI live-test results on those
  runners); a conda-based CI job so the live test executes in CI
  (it currently skips in every CI job, which installs from the
  lockfile).
