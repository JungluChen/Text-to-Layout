# PHIDL acceptance work — checklist entry 034

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the rectangle-geometry probe only.**
The supported operation is a run of the pinned PHIDL 1.7.2 building
one top Device `PhidlProbe`: an explicit 100 x 50 um polygon on layer
(1, 0) plus one `PhidlRect` Device holding a 60 x 30 um rectangle on
layer (2, 0) (built with PHIDL's own `pg.rectangle` geometry library
call), referenced at offset (200, 100) um, written with
`Device.write_gds(cellname='PhidlProbe')`. The adapter parses the
written GDS back with a stdlib-only GDSII reader (GDS real decoding,
BOUNDARY / SREF resolution with translation and 90-degree rotations)
and compares the per-layer vertex sets, bounding boxes, and shoelace
areas against the predeclared truth and against PHIDL's own reported
bbox and total area (`Device.bbox`, `Device.area()`). No routing, no
ports, no booleans, no KLayout-based helpers (`pg.kl_*`), no text, no
waveguides, no packing, no plotting, and no full-toolkit claim is
covered.

## Pinned source and scope

Upstream is the GitHub project `amccaugh/phidl` — the catalog
`source_hint` (`amccaugh/phidl`) is confirmed. PHIDL is the
open-source Python GDS layout and CAD geometry library, built on
gdspy; it is the upstream project gdsfactory grew out of, and it is
independent of entries 031 (gdsfactory), 032 (kfactory), and 033
(KLayout): those probe Python layout libraries built on top of
KLayout, while this adapter drives PHIDL itself — `phidl.geometry`
builds the library cell, `Device.add_polygon` / `Device.add_ref`
build the top cell, `Device.write_gds` writes the GDS, and
`Device.bbox` / `Device.area()` report PHIDL's own geometry numbers.
PHIDL builds on gdspy, not on KLayout (its optional `pg.kl_boolean`
/ `pg.kl_offset` / `pg.kl_outline` / `pg.kl_invert` helpers are the
only KLayout surface, and they are out of scope here).

- Canonical upstream: `https://github.com/amccaugh/phidl`
- Version: `1.7.2` (GitHub tag `1.7.2`, released 2024-07-03; the tag
  points directly at commit
  `88a66073823c0d3c27790ef644990c2322c8c323`). 1.7.2 is the latest
  release at review time. PyPI sdist `phidl-1.7.2.tar.gz`
  (109,412 bytes), SHA-256
  `9cda9fdf52035b11b27ab58e165bd627ebabe8f5f4d1c6764861830c36cf7896`
  — verified before install against the PyPI JSON API record.
  PHIDL publishes no wheel, so the sdist is the pinned artifact.
  The installed package reports `phidl.__version__ == '1.7.2'`.
  The sdist install resolves gdspy 1.6.13 (plus numpy 2.5.5 and
  matplotlib 3.11.2, among others); the full freeze is recorded in
  `docs/progress/evidence/2026-12-03-122705/phidl-install.json`.
  The README requires Python `>=3.6`; the pinned install was built
  with system Python 3.12.3.
- License: **MIT** (GitHub API `license.spdx_id` is `MIT`).
  Compatibility verdict for **this integration pattern only**: the
  repository ships no PHIDL code; the adapter imports the
  user-installed isolated package lazily, and the manifest installs
  that package from the pinned PyPI sdist for local use only, which
  the license permits. No PHIDL source, object, or binary is
  vendored into this repository.
- Distribution channels checked (2026-12-03): PyPI (`phidl`,
  sdist only, hash above) is the pinned channel. There is no wheel
  and no conda channel used, per the isolation contract (an
  isolated venv, not a conda environment); building from source
  (the sdist builds gdspy's C extension locally) is what `pip
  install` of the sdist already does, and it succeeded here.

## Relation to the repository's existing PHIDL surfaces

This item does not invent the PHIDL integration. The repository
already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 34,
  `modules=("phidl",)`, kind `python` (no `executables`, no
  `env_var`). No adapter, bridge, or solver surface for PHIDL
  existed anywhere in the repository; PHIDL is not a core
  dependency (`pyproject.toml` / `uv.lock` carry no `phidl`
  entry), so the live test skips in CI and runs wherever the
  pinned isolated install is present.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually built from the pinned sdist,
a real execution with the source-backed geometric comparison, and
the `completed.json` entry. The probe spec is unchanged: it already
reports `MISSING` before install and `FOUND` after (verified by the
probe simulation in the install record and by CI tests), so
`inventory.py` is not touched by this item. One probe subtlety is
recorded, not hidden: PHIDL ships no executable, so the probe is
module-only and its `FOUND` status comes from the importable
`phidl` module alone.

## Two writer/parser facts found during this item

Both are PHIDL/gdspy behaviours, recorded here so later items do
not re-discover them:

1. `Device.write_gds` takes a `cellname` parameter (default
   `"toplevel"`): without it, the top Device's contents are written
   into a cell literally named `toplevel`, not into a cell named
   after the Device. The adapter passes
   `cellname=inputs.component_name`, so the written top cell is
   `PhidlProbe`. The library name in the GDS is gdspy's default
   `"library"`.
2. The shared stdlib GDSII reader carried wrong SREF record-type
   constants (STRANS 25 / MAG 26 / ANGLE 27). The correct GDSII
   numbers are STRANS 26, MAG 27, ANGLE 28. The mistake never fired
   for entry 033 because KLayout emits no STRANS/MAG/ANGLE records
   for a plain SREF; gdspy emits STRANS (all-zero flags) and ANGLE
   (0.0) on every SREF, so the PHIDL adapter and its independent
   verifier use the corrected numbers. Entry 033's evidence is
   unaffected (its GDS contains no such records).

## Adapter

`src/textlayout/solvers/phidl_adapter.py::PhidlAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy discovery;
missing PHIDL returns `SKIPPED_SOLVER_ABSENT`, never a pass).
It discovers the `phidl` package from `TEXTLAYOUT_PHIDL`
(a directory containing `phidl/__init__.py`, or the package
directory itself), then from the importable `phidl` module via
`find_spec`. Identity is checked by importing the top-level module
and reading `__version__`, which must be `1.7.2`. The adapter never
imports phidl at module top level: the import happens inside
`execute()`, after the availability check, and an `ImportError`
there degrades to `SKIPPED_SOLVER_ABSENT`.

Fixed smoke case (predeclared): a fresh `phidl.Device` is created
per run, then `PhidlProbe` is built from one explicit polygon
`[(0, 0), (100, 0), (100, 50), (0, 50)]` um on layer 1 via
`Device.add_polygon` plus a `PhidlRect` Device built with
`pg.rectangle(size=(60, 30), layer=2)` (renamed from its default
name `"rectangle"`), referenced with `top.add_ref(rect)` moved by
`(200, 100)` um, and the whole Device is written with
`top.write_gds('PhidlProbe.gds', cellname='PhidlProbe')`.
PHIDL reports no per-layer area (`Device.area()` is a total only),
so per-layer comparison is against the predeclared truth, while
the PHIDL total area and bbox are compared against the re-read
total and the predeclared bbox.

First-principles reference: the truth is the declared geometry
itself, in integer database units (1 nm, `db = 1e-9` m): layer
(1, 0) is the 100000 x 50000 nm rectangle (area 5,000,000,000 nm^2
= 5000.0 um^2); layer (2, 0) is the 60000 x 30000 nm rectangle
translated by (200000, 100000) nm (area 1,800,000,000 nm^2 =
1800.0 um^2); the top bounding box is (0, 0)–(260000, 130000) nm.
The independent reader is a stdlib-only GDSII parser: it decodes
GDS base-16 reals for UNITS, requires HEADER 600, resolves SREFs
(translation plus multiples of 90 degrees, mirror flag;
magnification must be 1.0, AREF is rejected), and computes bbox by
min/max and area by exact integer shoelace. The GDS ring order is
the writer's (gdspy emits rings clockwise from the origin), so
comparison is by vertex set, bounding box, and shoelace area —
never by ring order. The run record stores both the sorted vertex
set and the ring order; the assessment recomputes areas from the
ring, never from recorded areas, and additionally checks that
recorded areas match the recomputed ones. Gates: every vertex set,
bbox corner, and polygon count exact (integer grid); areas within
1e-12 relative of the predeclared values and of PHIDL's own
reported total area; the database unit within 1e-12 relative of
1 nm; exactly two cells, the top cell named `PhidlProbe`, the
referenced cell named exactly `PhidlRect`, exactly one SREF, no
PATH/TEXT/NODE/BOX elements, no skipped record types, and PHIDL's
own bbox within 1e-12 of the predeclared bbox
(`GATE_MAX_REL_AREA_ERROR = GATE_MAX_REL_DB_UNIT_ERROR = 1e-12`).
The gates sit above the observed errors (every observed error is
exactly 0.0) while still rejecting a wrong geometry, case, or
install.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-phidl/{venv,tmp,work}`,
Ubuntu 24.04.5 LTS x86_64, system Python 3.12.3; full command list
in `docs/integrations/plugins/034-phidl.json`, step record in
`docs/progress/evidence/2026-12-03-122705/phidl-install.json`):

- `python3 -m venv $HOME/.cache/textlayout-phidl/venv`
  (system Python 3.12.3).
- `pip download phidl==1.7.2 --no-deps` (109,412-byte sdist,
  sha256 `9cda9fdf...` verified before install, matching the PyPI
  JSON API record; PHIDL publishes no wheel).
- `pip install <local sdist>` (freeze: phidl 1.7.2 from the pinned
  sdist, gdspy 1.6.13, numpy 2.5.5, matplotlib 3.11.2, plus the
  remaining resolved dependencies listed in the install record).
- `import phidl` reports `1.7.2`; `phidl.geometry.rectangle` is
  importable. No system paths modified; no global install; base
  install unchanged.

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-122705/`):

- `phidl_run.json`: `all_gates_pass: true` (21/21 gates); return
  code 0; runtime 0.002 s; GDS 342 bytes, sha256
  `a47edcb4deea9f663f1c725b72aa5dc3048ae6b8579e459e40bd0d3f6ed2092b`;
  HEADER 600; UNITS user 0.001 m, db 1e-9 m; library `library`;
  exactly two cells (`PhidlProbe` and `PhidlRect`);
  layer (1, 0): 1 polygon, bbox (0, 0)–(100000, 50000) nm, area
  5,000,000,000 nm^2 = 5000.0 um^2; layer (2, 0): 1 polygon, bbox
  (200000, 100000)–(260000, 130000) nm, area 1,800,000,000 nm^2 =
  1800.0 um^2; total 6800.0 um^2 vs expected 6800.0 um^2
  (relative error 0.0); PHIDL's own report agrees exactly
  (bbox (0.0, 0.0, 260.0, 130.0) um, total area 6800.0 um^2).
- `phidl-reference-comparison.json`: independent stdlib-only
  re-read of the retained `PhidlProbe.gds` and
  `phidl_run.json` reproduces the run record's numbers exactly
  (26/26 checks), re-derives the areas from the predeclared truth,
  and confirms the gates pass.
- Repeat determinism: the build was repeated twice more at the
  pinned 1.7.2 install (primary run plus 2 repeats); all three
  GDS files are byte-identical (sha256 `a47edcb4...`) and the
  parsed geometry hash matches in all three
  (`e57bb068d0aa338e6bf7236f09b3295be274173da8b85165659bca13e4a8945d`).
  One caveat is recorded honestly: the three files agree because
  they were written within the same second — gdspy embeds
  wall-clock timestamps in BGNLIB/BGNSTR, so byte identity across
  runs is not claimed, only geometry identity (the geometry hash
  is timestamp-free and matches: a scratch build minutes earlier
  has a different GDS sha256 but the identical geometry hash
  `e57bb068...`).
- `phidl-probe.json`: doctor-probe simulation — `MISSING`
  under the system python3 (3.12.3, no phidl:
  `find_spec('phidl')` returns `None`),
  `FOUND` at the isolated venv's
  `site-packages/phidl/__init__.py` after install, version
  1.7.2.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (MIT; 1.7.2, PyPI sdist sha256 `9cda9fdf...`,
  GitHub tag 1.7.2 commit
  `88a66073823c0d3c27790ef644990c2322c8c323`; the catalog
  `source_hint` is confirmed), typed adapter with lazy discovery
  and absent-tool honesty, isolated install reproduced from the
  manifest (PyPI sdist into `$HOME/.cache/textlayout-phidl/venv`),
  real rectangle execution with the independent GDS re-read and
  exact geometric comparison passing, Linux platform run with
  repeat runs. Source/license, execution, reference and platform
  records are retained in completed.json.
  Entry 034 covers only the rectangle-geometry probe.
- Remaining scope: routing, ports, and port-based snapping /
  connecting; boolean / offset / outline operations (including
  the KLayout-based `pg.kl_*` helpers); text, waveguides, and the
  photonics / SNSPD geometry library beyond `pg.rectangle`;
  packing (`pg.packer`) and lithography test structures; OASIS
  and other gdspy I/O formats beyond GDSII; the plotting /
  quick-view (matplotlib/Qt) surface; macOS and Windows adapter
  execution (pending CI live-test results on those runners).
