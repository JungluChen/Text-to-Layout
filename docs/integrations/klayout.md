# KLayout acceptance work — checklist entry 033

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the rectangle-geometry probe with
DRC width checks only.** The supported operation is a run of the
pinned KLayout 0.30.9 building one top cell `KlayoutProbe`: an
explicit 100 x 50 um box on layer (1, 0) plus one `KlayoutRect` cell
holding a 60 x 30 um box on layer (2, 0), instantiated at offset
(200, 100) um, written with `klayout.db.Layout.write`, plus DRC
width rules run through KLayout's own `Region.width_check`: a 10 um
rule both layers pass (0 violations) and deliberately failing rules
(60 um on layer (1, 0), 40 um on layer (2, 0)) that must each report
exactly 1 violation, so the checker is proven to detect, not just
to pass. The adapter parses the written GDS back with a stdlib-only
GDSII reader (GDS real decoding, BOUNDARY / SREF resolution with
translation and 90-degree rotations) and compares the per-layer
vertex sets, bounding boxes, and shoelace areas against the
predeclared truth and against KLayout's own reported bbox/areas. No
routing, no cross sections, no netlists, no ports, no LVS, no GUI,
no boolean operations, and no full-toolkit claim is covered.

## Pinned source and scope

Upstream is the GitHub project `KLayout/klayout` — the catalog
`source_hint` (`KLayout/klayout`) is confirmed. KLayout is the
open-source IC layout viewer/editor and DRC engine (C++ with Qt);
its Python package `klayout` exposes the `klayout.db` geometry core
(`Layout`, cells, shapes, instances, GDS/OASIS I/O, `Region`
boolean and DRC checks) directly, without any wrapper library. This
is what distinguishes this item from entries 031 (gdsfactory) and
032 (kfactory): those probe Python layout libraries built on top of
KLayout, while this adapter drives KLayout itself.

- Canonical upstream: `https://github.com/KLayout/klayout`
- Version: `0.30.9` (GitHub tag `v0.30.9`, released 2026-05-29; the
  tag is lightweight, pointing directly at commit
  `6270877110ef808dd442fd2244164cec06a7b10e`). The latest release at
  review time is 0.30.14 (2026-11-22); 0.30.9 is pinned deliberately
  for one reason: it is the version the repository's `uv.lock`
  already installs (core dependency `klayout>=0.29`), so the
  adapter's exact-version gate passes in CI and the live test
  executes there on every matrix job. Pinning 0.30.14 would make the
  gate fail in CI (0.30.9 is what `uv sync --frozen` installs) and
  the live test would skip instead of executing. Upgrading the lock
  is out of scope for this single item. The probe was verified to
  behave identically on 0.30.14 in a scratch check (same 326-byte
  GDS shape, same bbox, same width counts), so the pin is a
  lock-alignment choice, not an API one. PyPI wheel
  `klayout-0.30.9-cp312-cp312-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl`
  (27,277,862 bytes), SHA-256
  `b6209c7068f1521349de0f0974902e41807d5cfe4e9417ec68c74925e3f30c21`
  — verified before install against the PyPI JSON API record;
  sdist `klayout-0.30.9.tar.gz` (4,481,894 bytes), SHA-256
  `6dd556bc19e19627b5138e9c6c742244e3b56768d6cbdfa0c5988c86f8787c0e`
  — matching the `uv.lock` record for klayout 0.30.9 exactly. The
  installed package reports `klayout.__version__ == '0.30.9'`.
  Requires Python `>=3.12` in practice (the pinned wheel is
  cp312; the project publishes cp310–cp315 wheels).
- License: **GPL-3.0-or-later** (PyPI distribution license; the
  GitHub API `license.spdx_id` is `GPL-3.0`). Compatibility verdict
  for **this integration pattern only**: the repository ships no
  KLayout code and never links it; the adapter imports the
  user-installed isolated package lazily, and the manifest installs
  that package from the pinned PyPI wheel for local use only, which
  the license permits. No KLayout source, object, or binary is
  vendored into this repository. (The GPL copyleft would matter if
  KLayout code were distributed or combined into a shipped work;
  neither happens here. Re-evaluate before any redistribution or
  bundling.)
- Distribution channels checked (2026-12-03): PyPI (`klayout`,
  wheel + sdist with hashes above) is the pinned channel. The
  alternatives were considered and not used: the AppImage / desktop
  installers from klayout.de ship the GUI application, not a
  scriptable module, and cannot be probed or driven headlessly in
  CI; conda-forge also carries KLayout but is not used, per the
  isolation contract (an isolated venv, not a conda environment);
  building from source (C++/Qt) is heavy and unnecessary when the
  published wheel carries the exact same `klayout.db` core.

## Relation to the repository's existing KLayout surfaces

This item does not invent the KLayout integration. The repository
already contains, prior to this item:

- `pyproject.toml`: core dependency `klayout>=0.29`, and `uv.lock`
  pinning klayout 0.30.9.
- `src/textlayout/pdk/klayout_drc.py` plus
  `tests/textlayout_suite/test_klayout_drc.py`: the typed PDK DRC
  layer, which already builds layouts with `klayout.db` and runs
  checks through KLayout's own Region engine.
- `.github/workflows/klayout-signoff.yml`: builds a Docker image
  with KLayout and validates DRC/LVS fixtures against it.
- `src/textlayout/integrations/inventory.py`: probe spec id 33,
  `modules=("klayout.db",)`, `executables=("klayout",
  "klayout_app")`, kind `python+executable` (no `env_var`). No
  adapter, bridge, or solver surface for KLayout itself existed
  anywhere in the repository; the only other mentions are the PDK
  DRC layer above and the indirect use through gdsfactory (031)
  and kfactory (032), which bundle KLayout as a dependency.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually built from the pinned wheel,
a real execution with DRC width checks and the source-backed
geometric comparison, and the `completed.json` entry. The probe spec
is unchanged: it already reports `MISSING` before install and
`FOUND` after (verified by the probe simulation in the install
record and by CI tests), so `inventory.py` is not touched by this
item. One probe subtlety is recorded, not hidden: the pip `klayout`
package ships the `klayout.db` Python module only — no
`klayout`/`klayout_app` executable is installed — so the probe's
`FOUND` status comes from the module (modules are checked first by
`probe_target`); the executables remain unlocated and are not
claimed. The desktop application itself (the `klayout` GUI binary)
is out of scope for this item.

## Adapter

`src/textlayout/solvers/klayout_adapter.py::KlayoutAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy discovery;
missing KLayout returns `SKIPPED_SOLVER_ABSENT`, never a pass).
It discovers the `klayout` package from `TEXTLAYOUT_KLAYOUT`
(a directory containing `klayout/__init__.py`, or the package
directory itself), then from the importable `klayout` module via
`find_spec`. Identity is checked by importing the top-level module
and reading `__version__`, which must be `0.30.9`. The adapter never
imports klayout at module top level: the import happens inside
`execute()`, after the availability check, and an `ImportError`
there degrades to `SKIPPED_SOLVER_ABSENT`.

Fixed smoke case (predeclared): a fresh `klayout.db.Layout` is
created per run (`layout.dbu = 0.001`, i.e. 1 nm per database unit),
then `KlayoutProbe` is built from one explicit box
`kdb.Box(0, 0, 100000, 50000)` nm on layer (1, 0) plus a
`KlayoutRect` cell holding `kdb.Box(0, 0, 60000, 30000)` nm on
layer (2, 0), instantiated with
`top.insert(kdb.CellInstArray(rect, kdb.Trans(0, False, 200000,
100000)))` (the `Trans(rot, mirrx, x, y)` offset is in database
units; the `Trans`/`CellInstArray` overloads used are the ones the
klayout stubs type — there is no `Trans(Point)` overload, and
`CellInstArray` takes the `Cell` itself, not its index), and the
whole layout is written with `layout.write('KlayoutProbe.gds')`.
KLayout reports no per-layer area; both probe shapes are boxes, so
the KLayout-reported area is the bbox area (width x height) of the
KLayout-reported per-layer bbox, which resolves instances.

DRC width rules (fixed): `kdb.Region(top.begin_shapes_rec(layer))`
on each layer, then `width_check(d)`. The 10 um rule (10,000 dbu)
must report exactly 0 violations on both layers (both boxes are at
least 30 um wide); the 60 um rule on layer (1, 0) (box width
50 um) and the 40 um rule on layer (2, 0) (box width 30 um) must
each report exactly 1 violation edge pair. The failing rules are
the point: a checker that only ever passes proves nothing, so the
gates require the detections too.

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
the writer's (KLayout emits rings counter-clockwise from the
origin), so comparison is by vertex set, bounding box, and shoelace
area — never by ring order. The run record stores both the sorted
vertex set and the ring order; the assessment recomputes areas from
the ring, never from recorded areas, and additionally checks that
recorded areas match the recomputed ones. Gates: every vertex set,
bbox corner, and polygon count exact (integer grid); areas within
1e-12 relative of the predeclared values and of KLayout's own
reported areas; the database unit within 1e-12 relative of 1 nm;
exactly two cells, the top cell named `KlayoutProbe`, the
referenced cell named exactly `KlayoutRect`, exactly one SREF, no
PATH/TEXT/NODE/BOX elements, no skipped record types, and the four
DRC counts exactly 0/0/1/1
(`GATE_MAX_REL_AREA_ERROR = GATE_MAX_REL_DB_UNIT_ERROR = 1e-12`).
The gates sit above the observed errors (every observed error is
exactly 0.0) while still rejecting a wrong geometry, case, or
install.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-klayout/{venv,tmp,work}`,
Ubuntu 24.04.5 LTS x86_64, system Python 3.12.3; full command list
in `docs/integrations/plugins/033-klayout.json`, step record in
`docs/progress/evidence/2026-12-03-120304/klayout-install.json`):

- `python3 -m venv $HOME/.cache/textlayout-klayout/venv`
  (system Python 3.12.3).
- `pip download klayout==0.30.9 --no-deps` (27,277,862-byte wheel,
  sha256 `b6209c70...` verified before install, matching the PyPI
  JSON API record).
- `pip install <local wheel>` (freeze is exactly one package:
  klayout 0.30.9).
- `import klayout` reports `0.30.9`; `klayout.db.Layout` is
  importable. No system paths modified; no global install; base
  install unchanged.

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-120304/`):

- `klayout_run.json`: `all_gates_pass: true` (26/26 gates); return
  code 0; runtime 0.01 s; GDS 326 bytes, sha256
  `dcc759ed141be88779c93eedc1608b2b70456d75303e265551b8c9a6eb4d6270`;
  HEADER 600; UNITS user 0.001 m, db 1e-9 m; library `LIB`;
  exactly two cells (`KlayoutRect` and `KlayoutProbe`);
  layer (1, 0): 1 polygon, bbox (0, 0)–(100000, 50000) nm, area
  5,000,000,000 nm^2 = 5000.0 um^2; layer (2, 0): 1 polygon, bbox
  (200000, 100000)–(260000, 130000) nm, area 1,800,000,000 nm^2 =
  1800.0 um^2; total 6800.0 um^2 vs expected 6800.0 um^2
  (relative error 0.0); KLayout's own report agrees exactly
  (bbox (0.0, 0.0, 260.0, 130.0) um, areas 5000.0 / 1800.0 um^2,
  dbu 0.001 um); DRC width checks: 10 um rule 0 violations on
  both layers, 60 um rule on (1, 0) exactly 1 violation, 40 um
  rule on (2, 0) exactly 1 violation.
- `klayout-reference-comparison.json`: independent stdlib-only
  re-read of the retained `KlayoutProbe.gds` and
  `klayout_run.json` reproduces the run record's numbers exactly
  (30/30 checks), re-derives the areas from the predeclared truth,
  and confirms the gates pass.
- Repeat determinism: the build was repeated twice more at the
  pinned 0.30.9 install (primary run plus 2 repeats); all three
  GDS files are byte-identical (sha256 `dcc759ed...`) and the
  parsed geometry hash matches in all three
  (`b34ec148f150072002c37baca539f85b75ba26d366a93c6bc74a34067594b6e8`).
  One caveat is recorded honestly: the three files agree because
  they were written within the same second — KLayout embeds
  wall-clock timestamps in BGNLIB/BGNSTR, so byte identity across
  runs is not claimed, only geometry identity (the geometry hash
  is timestamp-free and matches).
- `klayout-probe.json`: doctor-probe simulation — `MISSING`
  under the system python3 (3.12.3, no klayout:
  `find_spec('klayout.db')` raises `ModuleNotFoundError`),
  `FOUND` at the isolated venv's
  `site-packages/klayout/db/__init__.py` after install, version
  0.30.9.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (GPL-3.0-or-later; 0.30.9, PyPI wheel sha256 `b6209c70...`,
  GitHub tag v0.30.9 commit
  `6270877110ef808dd442fd2244164cec06a7b10e`; the catalog
  `source_hint` is confirmed), typed adapter with lazy discovery
  and absent-tool honesty, isolated install reproduced from the
  manifest (PyPI wheel into `$HOME/.cache/textlayout-klayout/venv`),
  real rectangle execution with DRC width checks and the
  independent GDS re-read and exact geometric comparison passing,
  Linux platform run with repeat runs. Source/license, execution,
  reference and platform records are retained in completed.json.
  Entry 033 covers only the rectangle-geometry probe with DRC
  width checks.
- Remaining scope: the `klayout`/`klayout_app` desktop GUI
  executable (not shipped by the pip package); routing and cross
  sections; ports, netlists, and pin handling; boolean / sizing /
  layer operations beyond a single box and instance; LVS and
  full DRC rule decks beyond the two width rules; OASIS I/O and
  other KLayout formats; PCells and the macro/Ruby scripting
  surface; macOS and Windows adapter execution (pending CI
  live-test results on those runners).
