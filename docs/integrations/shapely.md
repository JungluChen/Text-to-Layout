# Shapely acceptance work — checklist entry 036

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the boolean/buffer probe only.**
The supported operation is a run of the pinned Shapely 2.2.0
computing, for two overlapping 60 x 50 um rectangles A = (0, 0)-(60, 50)
and B = (40, 0)-(100, 50) and one explicit 60 x 30 um polygon
C = (200, 100)-(260, 130): the union, intersection, difference, and
symmetric difference of A and B; the mitre buffer of A by 10 um; and
the unary union of A and B; written as WKT to `ShapelyProbe.wkt`.
The adapter parses the written WKT back with a stdlib-only WKT reader
(POLYGON / MULTIPOLYGON, ring closure) and compares the per-geometry
vertex sets, bounding boxes, and shoelace areas against the predeclared
truth, against Shapely's own reported areas and bounds, and against
Shapely's own WKT re-read of the written file (`shapely.from_wkt`).
No STRtree, no vectorized (array) API, no I/O beyond the single WKT
file, no plotting, and no full-toolkit claim is covered.

## Pinned source and scope

Upstream is the GitHub project `shapely/shapely` — the catalog
`source_hint` (`shapely/shapely`) is confirmed, pillar 4 (Layout
Compilation, Geometry Cores & Meshing). Shapely is the general-purpose
Python library for manipulation and analysis of planar geometric
objects, built on GEOS: polygon booleans, area, bounds, buffering,
and predicates, with no layout, cell, layer, or GDSII surface of its
own. It is therefore an independent upstream project in its own
right — not a wrapper around gdsfactory (#031), kfactory (#032),
KLayout (#033), PHIDL (#034), or Gdspy (#035). Those probe Python
layout libraries built on top of KLayout or on top of Gdspy itself,
while this adapter drives Shapely itself — `shapely.geometry.box` /
`Polygon` build the polygons, `Polygon.union` / `intersection` /
`difference` / `symmetric_difference` do the booleans,
`Polygon.buffer` with a mitre join does the offset,
`shapely.ops.unary_union` unions a list, and `shapely.to_wkt` /
`shapely.from_wkt` write and re-read the geometry. Shapely's own
documentation lists set-theoretic operations and buffering among its
core operations; this probe exercises those.

- Canonical upstream: `https://github.com/shapely/shapely`
- Version: `2.2.0` (GitHub tag `2.2.0`, tagged 2026-10-07, released
  2026-10-07; the tag points directly at commit
  `229c71f7128713b37201f3c77336d32b52467454`). 2.2.0 is the latest
  release at review time (PyPI latest, 2026-12-03). PyPI wheel
  `shapely-2.2.0-cp312-cp312-manylinux_2_24_x86_64.manylinux_2_28_x86_64.whl`
  (2,300,970 bytes), SHA-256
  `650a5f4d8a8e3c96982079d8c99b6ddbe6602bbd1e34c75c2b95dbc0d28ac997`
  — verified before install against the PyPI JSON API record.
  Shapely publishes wheels, so the wheel — not the sdist — is the
  pinned artifact; the wheel bundles GEOS 3.14.1. The sdist
  `shapely-2.2.0.tar.gz` (380,326 bytes), SHA-256
  `e8865e553d874a1ec4a032057ea81fca9def37b188cd8fb550af3b3480b3f88c`,
  is recorded for completeness. The installed package reports
  `shapely.__version__ == '2.2.0'` and `shapely.geos_version ==
  (3, 14, 1)`. The wheel install resolves only numpy 2.5.5
  (`numpy>=1.26` is the only `requires_dist`); the full freeze is
  recorded in
  `docs/progress/evidence/2026-12-03-133537/shapely-install.json`.
  Shapely requires Python `>=3.11`; the pinned install was built
  with system Python 3.12.3.
- License: **BSD-3-Clause** — the repository's `LICENSE.txt` file
  is the BSD 3-Clause License (GitHub API `license.spdx_id` is
  `BSD-3-Clause`; PyPI record `license_expression` is
  `BSD-3-Clause`), verified against the `LICENSE.txt` file itself
  on 2026-12-03. BSD-3-Clause is a permissive license.
  Compatibility verdict for **this integration pattern only**: the
  repository ships no Shapely code; the adapter imports the
  user-installed isolated package lazily, and the manifest installs
  that package from the pinned PyPI wheel for local use only, which
  the license permits. No Shapely source, object, or binary is
  vendored into this repository.
- Distribution channels checked (2026-12-03): PyPI (`shapely`,
  wheels for CPython 3.11–3.15 plus the sdist, hashes above) is the
  pinned channel. There is no conda channel used, per the isolation
  contract (an isolated venv, not a conda environment).

## Relation to the repository's existing Shapely surfaces

This item does not invent the Shapely integration. The repository
already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 36,
  `modules=("shapely",)`, kind `python` (no `executables`, no
  `env_var`). No adapter, bridge, or solver surface for Shapely
  existed anywhere in the repository; Shapely is not a core
  dependency (`pyproject.toml` / `uv.lock` carry no `shapely`
  entry), so the live test skips in CI and runs wherever the
  pinned isolated install is present.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually built from the pinned wheel,
a real execution with the source-backed geometric comparison, and
the `completed.json` entry. The probe spec is unchanged: it already
reports `MISSING` before install and `FOUND` after (verified by the
probe simulation in the install record and by CI tests), so
`inventory.py` is not touched by this item. One probe subtlety is
recorded, not hidden: Shapely ships no executable, so the probe is
module-only and its `FOUND` status comes from the importable
`shapely` module alone.

## One writer fact found during this item

Shapely's WKT writer emits each geometry's ring in GEOS's own
order — the union ring starts at (60, 50), not at (0, 0) — so
comparison is by vertex set, bounding box, and shoelace area,
never by ring order. The run record stores both the sorted vertex
set and the ring order; the assessment recomputes areas from the
ring, never from recorded areas, and additionally checks that
recorded areas match the recomputed ones.

## Adapter

`src/textlayout/solvers/shapely_adapter.py::ShapelyAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy discovery;
missing Shapely returns `SKIPPED_SOLVER_ABSENT`, never a pass).
It discovers the `shapely` package from `TEXTLAYOUT_SHAPELY`
(a directory containing `shapely/__init__.py`, or the package
directory itself), then from the importable `shapely` module via
`find_spec`. Identity is checked by importing the top-level module
and reading `__version__`, which must be `2.2.0`. The adapter never
imports shapely at module top level: the import happens inside
`execute()`, after the availability check, and an `ImportError`
there degrades to `SKIPPED_SOLVER_ABSENT`.

Fixed smoke case (predeclared): A is `box(0, 0, 60, 50)` and B is
`box(40, 0, 100, 50)`; C is `Polygon([(200, 100), (260, 100),
(260, 130), (200, 130)])`. The union is the 100 x 50 um rectangle
(the 20 x 50 um overlap counted once, so the union area is
5000.0 um^2, not 6000.0); the intersection is (40, 0)-(60, 50)
(1000.0 um^2); A minus B is (0, 0)-(40, 50) (2000.0 um^2); the
symmetric difference is the two 40 x 50 um side pieces
(4000.0 um^2, a MultiPolygon); the mitre buffer of A by 10 um is
the 80 x 70 um rectangle (-10, -10)-(70, 60) (5600.0 um^2 — a round
join would add quarter-circle corners and no exact area, so the
mitre join is what makes the buffer exactly checkable); the unary
union of [A, B] is the same 100 x 50 um rectangle (5000.0 um^2).
The union, C, and buffer are written as WKT to `ShapelyProbe.wkt`.
Shapely's own numbers come from each geometry's `.area`,
`.bounds`, `.is_valid`, `.geom_type`, and exterior-vertex set;
Shapely's own re-read (`shapely.from_wkt` of each written line)
reports the same numbers a second time. The independent re-read is
the stdlib-only WKT parser in the adapter (POLYGON / MULTIPOLYGON,
ring closure).

First-principles reference: the truth is the declared geometry
itself, in exact arithmetic: union 60x50 + 60x50 − 20x50 overlap =
5000.0 um^2; intersection 20x50 = 1000.0 um^2; difference 40x50 =
2000.0 um^2; symmetric difference 2 × 40x50 = 4000.0 um^2;
C 60x30 = 1800.0 um^2; buffer (60+20)x(50+20) = 5600.0 um^2;
union + C = 6800.0 um^2. The independent reader parses the WKT
rings and computes bbox by min/max and area by shoelace. Gates:
Shapely's version is 2.2.0; union/buffer are Polygons, the
symmetric difference is a MultiPolygon, union and buffer are valid;
every area within 1e-12 relative of its predeclared value, of
Shapely's own reported area, and of Shapely's own re-read area;
every bbox exact; every vertex set exact (Shapely's own exterior
coordinates, the independent WKT parse, and Shapely's own re-read,
all three); the unary union agrees with the union; the WKT file
holds exactly three geometries
(`GATE_MAX_REL_AREA_ERROR = 1e-12`). The gates sit above the
observed errors (every observed error is exactly 0.0) while still
rejecting a wrong geometry, case, or install.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-shapely/{venv,tmp,work}`,
Ubuntu 24.04.5 LTS x86_64, system Python 3.12.3; full command list
in `docs/integrations/plugins/036-shapely.json`, step record in
`docs/progress/evidence/2026-12-03-133537/shapely-install.json`):

- `python3 -m venv $HOME/.cache/textlayout-shapely/venv`
  (system Python 3.12.3).
- `pip download shapely==2.2.0 --no-deps --only-binary=:all:`
  (2,300,970-byte cp312 manylinux wheel, sha256 `650a5f4d...`
  verified before install, matching the PyPI JSON API record).
- `pip install <local wheel>` (freeze: shapely 2.2.0 from the pinned
  wheel, numpy 2.5.5 — the only resolved dependency; see the
  install record).
- `import shapely` reports `2.2.0`, GEOS `3.14.1` (bundled in the
  wheel); `shapely.geometry.box`, `shapely.geometry.Polygon`,
  `shapely.ops.unary_union`, `shapely.to_wkt` / `shapely.from_wkt`
  are importable. No system paths modified; no global install;
  base install unchanged.

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-133537/`):

- `shapely_run.json`: `all_gates_pass: true` (35/35 gates); return
  code 0; runtime 0.00 s; WKT sha256
  `cf8a57bd9710dd3e21f539cb2e393009b7a0f9c1fc3ac6e8c88854d3e86d2236`;
  union area 5000.0 um^2, bounds (0.0, 0.0, 100.0, 50.0);
  intersection 1000.0 um^2, bounds (40.0, 0.0, 60.0, 50.0);
  difference 2000.0 um^2, bounds (0.0, 0.0, 40.0, 50.0);
  symmetric difference 4000.0 um^2 (MultiPolygon, 2 polygons);
  C 1800.0 um^2, bounds (200.0, 100.0, 260.0, 130.0); buffer
  5600.0 um^2, bounds (-10.0, -10.0, 70.0, 60.0); unary union
  5000.0 um^2; total 6800.0 um^2 vs expected 6800.0 um^2
  (relative error 0.0); Shapely's own WKT re-read agrees exactly
  (same areas, bounds, and vertex sets).
- `shapely-reference-comparison.json`: independent stdlib-only
  re-read of the retained `ShapelyProbe.wkt` and
  `shapely_run.json` reproduces the run record's numbers exactly
  (43/43 checks), re-derives the areas from the predeclared truth,
  and confirms the gates pass.
- Repeat determinism: the build was repeated twice more at the
  pinned 2.2.0 install (primary run plus 2 repeats); all three
  WKT files are byte-identical (sha256 `cf8a57bd...`) and the
  parsed geometry hash matches in all three
  (`geometry_sha256` in the run records).
- `shapely-probe.json`: doctor-probe simulation — `MISSING`
  under the system python3 (3.12.3, no shapely:
  `find_spec('shapely')` returns `None`),
  `FOUND` at the isolated venv's
  `site-packages/shapely/__init__.py` after install, version
  2.2.0.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (BSD-3-Clause; 2.2.0, PyPI cp312 manylinux wheel sha256
  `650a5f4d...`, GitHub tag 2.2.0 commit
  `229c71f7128713b37201f3c77336d32b52467454`, bundled GEOS 3.14.1;
  the catalog `source_hint` is confirmed), typed adapter with lazy
  discovery and absent-tool honesty, isolated install reproduced
  from the manifest (PyPI wheel into
  `$HOME/.cache/textlayout-shapely/venv`), real boolean/buffer
  execution with the independent WKT re-read and exact geometric
  comparison passing, Linux platform run with repeat runs.
  Source/license, execution, reference and platform records are
  retained in completed.json. Entry 036 covers only the
  boolean/buffer probe.
- Remaining scope: STRtree spatial indexing; the vectorized
  (array) API (`shapely.*` ufuncs over geometry arrays);
  predicates beyond the probed booleans (contains, within,
  crosses, overlaps, Hausdorff / Frechet distance); line and
  point geometry, collections, and MultiPolygon inputs beyond the
  symmetric-difference result; WKT/WKB I/O beyond the single
  written file (including WKB and GeoJSON); plotting and
  visualization; macOS and Windows adapter execution (pending CI
  live-test results on those runners).
