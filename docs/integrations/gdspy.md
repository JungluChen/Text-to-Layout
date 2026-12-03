# Gdspy acceptance work — checklist entry 035

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the boolean-geometry probe only.**
The supported operation is a run of the pinned Gdspy 1.6.13 building
one top cell `GdspyProbe`: the boolean OR union of two overlapping
60 x 50 um rectangles on layer (1, 0) — (0, 0)-(60, 50) and
(40, 0)-(100, 50) — which is the 100 x 50 um rectangle; one explicit
60 x 30 um polygon on layer (2, 0) at (200, 100) um; and a
`GdspyRect` cell holding a 40 x 20 um rectangle on layer (3, 0),
referenced at origin (300, 0) um; written with
`GdsLibrary.write_gds('GdspyProbe.gds')`. The adapter parses the
written GDS back with a stdlib-only GDSII reader (GDS real decoding,
BOUNDARY / SREF resolution with translation and 90-degree rotations)
and compares the per-layer vertex sets, bounding boxes, and shoelace
areas against the predeclared truth, against Gdspy's own reported
bbox and total area (`Cell.get_polygons` + `Polygon.area()`,
`Cell.get_bounding_box()`), and against Gdspy's own re-read of the
written file (`GdsLibrary.read_gds`). No offset, no text, no paths,
no flexpaths, no other boolean operation, no labels, no viewer, and
no full-toolkit claim is covered.

## Pinned source and scope

Upstream is the GitHub project `heitzmann/gdspy` — the catalog
`source_hint` (`heitzmann/gdspy`) is confirmed, pillar 4 (Layout
Compilation, Geometry Cores & Meshing). Gdspy is the open-source
Python GDSII layout library: the low-level GDSII reader/writer
that PHIDL (#034) builds on, and an independent upstream project in
its own right — not a wrapper around PHIDL, gdsfactory (#031),
kfactory (#032), or KLayout (#033). Those probe Python layout
libraries built on top of KLayout or on top of Gdspy itself, while
this adapter drives Gdspy itself — `GdsLibrary` / `Cell` build the
cells, `gdspy.boolean` does the boolean union,
`gdspy.Rectangle` / `gdspy.Polygon` / `gdspy.CellReference` build
the geometry, `GdsLibrary.write_gds` writes the GDS, and
`Cell.get_polygons` / `Polygon.area()` / `Cell.get_bounding_box`
report Gdspy's own geometry numbers. Gdspy's own README lists
boolean operations, polygon offset, and point-in-polygon as its key
features; this probe exercises the first of those.

- Canonical upstream: `https://github.com/heitzmann/gdspy`
- Version: `1.6.13` (GitHub tag `v1.6.13`, released 2023-04-26; the
  tag points directly at commit
  `5234778068e8d85dde955056517dd5f95379b6d4`). 1.6.13 is the latest
  release at review time (PyPI latest, 2026-12-03). PyPI sdist
  `gdspy-1.6.13.zip` (157,902 bytes), SHA-256
  `38c61a7267f90767d90b8fcdda96c7a629df26e06f7153084c773f3d6363f4f0`
  — verified before install against the PyPI JSON API record.
  Gdspy publishes no wheel, so the sdist is the pinned artifact.
  The installed package reports `gdspy.__version__ == '1.6.13'`.
  The sdist install resolves only numpy 2.5.5; the full freeze is
  recorded in
  `docs/progress/evidence/2026-12-03-131004/gdspy-install.json`.
  The README requires Python `>=2.7` (tested 2.7/3.6/3.7/3.8) plus
  numpy and a C compiler for the source build; the pinned install
  was built with system Python 3.12.3. The README also states
  version 1.6 will be the last major release of Gdspy, with
  development focused only on bug fixes, and users are encouraged
  to move to Gdstk — 1.6.13 is therefore a stable, terminal pin,
  not a moving target.
- License: **BSL-1.0 (Boost Software License 1.0)** — the
  repository's `LICENSE` file is the Boost Software License 1.0
  (GitHub API `license.spdx_id` is `BSL-1.0`; PyPI record license
  field is "Boost Software License v1.0"). **Correction to the
  task brief:** the brief said Gdspy is LGPL-3.0-or-later; that is
  wrong for this upstream, verified against the `LICENSE` file
  itself on 2026-12-03. BSL-1.0 is a permissive license.
  Compatibility verdict for **this integration pattern only**: the
  repository ships no Gdspy code; the adapter imports the
  user-installed isolated package lazily, and the manifest installs
  that package from the pinned PyPI sdist for local use only, which
  the license permits. No Gdspy source, object, or binary is
  vendored into this repository. (The same pattern would also have
  been compatible with an LGPL upstream, since nothing is linked
  or distributed — but the actual license is BSL-1.0, so no LGPL
  analysis is needed.)
- Distribution channels checked (2026-12-03): PyPI (`gdspy`,
  sdist only, hash above) is the pinned channel. There is no wheel
  and no conda channel used, per the isolation contract (an
  isolated venv, not a conda environment); building from source
  (the sdist builds gdspy's C extension locally) is what `pip
  install` of the sdist already does, and it succeeded here.

## Relation to the repository's existing Gdspy surfaces

This item does not invent the Gdspy integration. The repository
already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 35,
  `modules=("gdspy",)`, kind `python` (no `executables`, no
  `env_var`). No adapter, bridge, or solver surface for Gdspy
  existed anywhere in the repository; Gdspy is not a core
  dependency (`pyproject.toml` / `uv.lock` carry no `gdspy`
  entry), so the live test skips in CI and runs wherever the
  pinned isolated install is present. (Gdspy 1.6.13 was already
  present as a *resolved* dependency of the PHIDL 1.7.2 install
  in entry 034, but it was never itself probed, adapted, or
  executed there — entry 034 drove PHIDL's API, not Gdspy's.)

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually built from the pinned sdist,
a real execution with the source-backed geometric comparison, and
the `completed.json` entry. The probe spec is unchanged: it already
reports `MISSING` before install and `FOUND` after (verified by the
probe simulation in the install record and by CI tests), so
`inventory.py` is not touched by this item. One probe subtlety is
recorded, not hidden: Gdspy ships no executable, so the probe is
module-only and its `FOUND` status comes from the importable
`gdspy` module alone.

## Two writer/global-state facts found during this item

Both are Gdspy behaviours, recorded here so later items do not
re-discover them:

1. The in-memory `GdsLibrary` defaults are unit 1e-6 m /
   precision 1e-9 m, but gdspy's GDS writer emits UNITS user
   0.001 m (1 mm) with db 1e-9 m — the same pair PHIDL's
   gdspy-backed writer emits in entry 034. The gate therefore
   expects user 1e-3 m (`EXPECTED_USER_UNIT_M = 1e-3`); geometry
   lives in database units (1 nm) and is unaffected.
2. `GdsLibrary()` does **not** become gdspy's current library.
   `GdsLibrary.new_cell` registers the cell in the library *and*
   in the module-global `gdspy.current_library` (a default empty
   library at import), and refuses a name already present there.
   A second build in the same process therefore fails with
   `ValueError: [GDSPY] Cell named GdspyRect already present in
   library` unless the fresh library is made current first. The
   adapter does `setattr(gdspy_module, "current_library",
   library)` (setattr, because mypy strict rejects direct
   assignment to a `ModuleType` attribute) before creating cells,
   and again for the re-read library before `read_gds`. Repeat
   builds in the same process were verified to work.

## Adapter

`src/textlayout/solvers/gdspy_adapter.py::GdspyAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy discovery;
missing Gdspy returns `SKIPPED_SOLVER_ABSENT`, never a pass).
It discovers the `gdspy` package from `TEXTLAYOUT_GDSPY`
(a directory containing `gdspy/__init__.py`, or the package
directory itself), then from the importable `gdspy` module via
`find_spec`. Identity is checked by importing the top-level module
and reading `__version__`, which must be `1.6.13`. The adapter never
imports gdspy at module top level: the import happens inside
`execute()`, after the availability check, and an `ImportError`
there degrades to `SKIPPED_SOLVER_ABSENT`.

Fixed smoke case (predeclared): a fresh `gdspy.GdsLibrary` is
created per run (and made current, see above), then `GdspyProbe`
is built from the boolean OR union of `Rectangle((0, 0), (60, 50))`
and `Rectangle((40, 0), (100, 50))` on layer 1 — the union is the
100 x 50 um rectangle, the 20 x 50 um overlap counted once, so the
union area is 5000.0 um^2, not 6000.0 — plus a `Polygon` with
vertices (200, 100), (260, 100), (260, 130), (200, 130) on layer 2,
plus a `CellReference` to `GdspyRect` (a `Rectangle((0, 0),
(40, 20))` on layer 3) at origin (300, 0) um; the whole library is
written with `GdsLibrary.write_gds('GdspyProbe.gds')`. Gdspy's own
numbers come from `Cell.get_polygons(by_spec=True)` with per-layer
areas from `Polygon.area()` and the bbox from
`Cell.get_bounding_box()`; Gdspy's own re-read
(`GdsLibrary.read_gds` into a fresh library) reports the same
numbers a second time. The independent re-read is the stdlib-only
GDSII parser from entry 034 (corrected STRANS 26 / MAG 27 /
ANGLE 28 constants).

First-principles reference: the truth is the declared geometry
itself, in integer database units (1 nm, `db = 1e-9` m): layer
(1, 0) is the 100000 x 50000 nm rectangle (area 5,000,000,000 nm^2
= 5000.0 um^2); layer (2, 0) is the 60000 x 30000 nm polygon
translated by (200000, 100000) nm (area 1,800,000,000 nm^2 =
1800.0 um^2); layer (3, 0) is the 40000 x 20000 nm rectangle
translated by (300000, 0) nm (area 800,000,000 nm^2 = 800.0 um^2);
the top bounding box is (0, 0)–(340000, 130000) nm. The
independent reader decodes GDS base-16 reals for UNITS, requires
HEADER 600, resolves SREFs (translation plus multiples of 90
degrees, mirror flag; magnification must be 1.0, AREF is rejected),
and computes bbox by min/max and area by exact integer shoelace.
The GDS ring order is the writer's, so comparison is by vertex set,
bounding box, and shoelace area — never by ring order. The run
record stores both the sorted vertex set and the ring order; the
assessment recomputes areas from the ring, never from recorded
areas, and additionally checks that recorded areas match the
recomputed ones. Gates: every vertex set, bbox corner, and polygon
count exact (integer grid); areas within 1e-12 relative of the
predeclared values, of Gdspy's own reported total area, and of
Gdspy's own re-read total area; the database unit within 1e-12
relative of 1 nm and the user unit within 1e-12 relative of 1 mm;
exactly two cells, the top cell named `GdspyProbe`, the referenced
cell named exactly `GdspyRect`, exactly one SREF, no PATH/TEXT/NODE/
BOX elements, no skipped record types, and Gdspy's own bbox and
re-read bbox within 1e-12 of (exactly) the predeclared bbox
(`GATE_MAX_REL_AREA_ERROR = GATE_MAX_REL_DB_UNIT_ERROR =
GATE_MAX_REL_USER_UNIT_ERROR = 1e-12`). The gates sit above the
observed errors (every observed error is exactly 0.0) while still
rejecting a wrong geometry, case, or install.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-gdspy/{venv,tmp,work}`,
Ubuntu 24.04.5 LTS x86_64, system Python 3.12.3; full command list
in `docs/integrations/plugins/035-gdspy.json`, step record in
`docs/progress/evidence/2026-12-03-131004/gdspy-install.json`):

- `python3 -m venv $HOME/.cache/textlayout-gdspy/venv`
  (system Python 3.12.3).
- `pip download gdspy==1.6.13 --no-deps` (157,902-byte sdist,
  sha256 `38c61a72...` verified before install, matching the PyPI
  JSON API record; Gdspy publishes no wheel).
- `pip install <local sdist>` (freeze: gdspy 1.6.13 from the pinned
  sdist, numpy 2.5.5 — the only resolved dependency; see the
  install record).
- `import gdspy` reports `1.6.13`; `gdspy.boolean`,
  `gdspy.Rectangle`, `gdspy.Polygon`, `gdspy.CellReference`,
  `GdsLibrary.write_gds` / `read_gds` are importable. No system
  paths modified; no global install; base install unchanged.

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-131004/`):

- `gdspy_run.json`: `all_gates_pass: true` (29/29 gates); return
  code 0; runtime 0.002 s; GDS 388 bytes, sha256
  `14422592f8f6e9d5ab0b75a97c22106d28137594087e6167d6e07a4d2148a1cd`;
  HEADER 600; UNITS user 0.001 m, db 1e-9 m; library `library`;
  exactly two cells (`GdspyRect` then `GdspyProbe`, creation
  order); layer (1, 0): 1 polygon, bbox (0, 0)–(100000, 50000) nm,
  area 5,000,000,000 nm^2 = 5000.0 um^2; layer (2, 0): 1 polygon,
  bbox (200000, 100000)–(260000, 130000) nm, area 1,800,000,000 nm^2
  = 1800.0 um^2; layer (3, 0): 1 polygon, bbox (300000, 0)–
  (340000, 20000) nm, area 800,000,000 nm^2 = 800.0 um^2; total
  7600.0 um^2 vs expected 7600.0 um^2 (relative error 0.0);
  Gdspy's own report agrees exactly (bbox (0.0, 0.0, 340.0, 130.0)
  um, per-layer areas 5000.0 / 1800.0 / 800.0 um^2, total area
  7600.0 um^2) and so does Gdspy's own re-read of the written
  file (same bbox, same per-layer and total areas).
- `gdspy-reference-comparison.json`: independent stdlib-only
  re-read of the retained `GdspyProbe.gds` and
  `gdspy_run.json` reproduces the run record's numbers exactly
  (34/34 checks), re-derives the areas from the predeclared truth,
  and confirms the gates pass.
- Repeat determinism: the build was repeated twice more at the
  pinned 1.6.13 install (primary run plus 2 repeats); all three
  GDS files are byte-identical (sha256 `14422592...`) and the
  parsed geometry hash matches in all three
  (`1da5906daf2e26cb00b084c1f8694214e150f5881e2165852c2464875c503103`).
  One caveat is recorded honestly: the three files agree because
  they were written within the same second — gdspy embeds
  wall-clock timestamps in BGNLIB/BGNSTR, so byte identity across
  runs is not claimed, only geometry identity (the geometry hash
  is timestamp-free and matches).
- `gdspy-probe.json`: doctor-probe simulation — `MISSING`
  under the system python3 (3.12.3, no gdspy:
  `find_spec('gdspy')` returns `None`),
  `FOUND` at the isolated venv's
  `site-packages/gdspy/__init__.py` after install, version
  1.6.13.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (BSL-1.0 — correcting the brief's LGPL claim; 1.6.13, PyPI sdist
  sha256 `38c61a72...`, GitHub tag v1.6.13 commit
  `5234778068e8d85dde955056517dd5f95379b6d4`; the catalog
  `source_hint` is confirmed), typed adapter with lazy discovery
  and absent-tool honesty, isolated install reproduced from the
  manifest (PyPI sdist into `$HOME/.cache/textlayout-gdspy/venv`),
  real boolean execution with the independent GDS re-read and
  exact geometric comparison passing, Linux platform run with
  repeat runs. Source/license, execution, reference and platform
  records are retained in completed.json.
  Entry 035 covers only the boolean-geometry probe.
- Remaining scope: polygon offset (inward/outward rescaling);
  other boolean operations (AND, NOT, XOR) and multi-polygon
  booleans; paths, flexpaths, and text/labels; OASIS and other
  GDSII I/O beyond the single written file; the layout viewer
  (Tkinter GUI) surface; Gdstk migration surface (Gdspy 1.6 is
  the last major release); macOS and Windows adapter execution
  (pending CI live-test results on those runners).
