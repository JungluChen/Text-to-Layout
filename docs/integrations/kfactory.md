# kfactory acceptance work — checklist entry 032

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the rectangle-geometry probe
only.** The supported operation is a run of the pinned kfactory
2.5.3 building one top cell `KfactoryProbe`: an explicit 100 x 50 um
box on layer (1, 0) plus one `KfactoryRect` cell holding a 60 x 30 um
box on layer (2, 0), instantiated at offset (200, 100) um, written
with `KCell.write(..., set_meta_data=False)`. The adapter parses the
written GDS back with a stdlib-only GDSII reader (GDS real decoding,
BOUNDARY / SREF resolution with translation and 90-degree rotations)
and compares the per-layer vertex sets, bounding boxes, and shoelace
areas against the predeclared truth and against kfactory's own
reported bbox/areas. No routing, no cross sections, no netlists, no
ports, no boolean operations, no DRC helpers, and no full-toolkit
claim is covered.

## Pinned source and scope

Upstream is the GitHub project `gdsfactory/kfactory` — the catalog
`source_hint` (`gdsfactory/kfactory`) is confirmed. kfactory is the
Python API for KLayout: it wraps KLayout's `kdb` geometry core
(cells, shapes, instances, GDS/OASIS I/O) in a Python package and is
the layout backend gdsfactory builds on. It is also the package the
repository already depends on transitively: gdsfactory 9.43.0
(checklist entry 031) installs kfactory as a dependency, and this
item integrates kfactory itself, directly, rather than only as
gdsfactory's dependency.

- Canonical upstream: `https://github.com/gdsfactory/kfactory`
- Version: `2.5.3` (GitHub tag `v2.5.3`, released 2026-05-21; tag
  peeled to commit
  `14327d3ad00a2b282cc91e0f641895d53afe874b`). The latest release at
  review time is 3.5.0 (2026-10-16); 2.5.3 is pinned deliberately
  for three reasons. First, it is the version the repository's
  `uv.lock` already installs (transitively, via `gdsfactory>=8.0`),
  so the adapter's exact-version gate passes in CI and the live
  test executes there on every matrix job. Second, 3.x is a major
  version jump (it requires Python `>=3.12` and restructures the
  package), which this item does not evaluate; pinning the newest
  major would risk an unreviewed API break. Third, 2.5.3 is the
  version already proven to install and run on this machine as part
  of the #031 gdsfactory isolated install. PyPI wheel
  `kfactory-2.5.3-py3-none-any.whl` (253,237 bytes), SHA-256
  `164f4ae69df5056a7e3ca12850c4e624392f73c5958d3292e5bd1afca9ef161b`
  — verified before install against the PyPI JSON API record;
  sdist `kfactory-2.5.3.tar.gz` (13,526,132 bytes), SHA-256
  `1e8fbe04191109e018506f48fde47bdaa4a9a1247864708b33c11ca49c51064b`.
  The installed package reports `kfactory.__version__ ==
  '2.5.3'` and bundles KLayout `0.30.14`
  (`kf.kcl.settings.klayout_version`). Requires Python `>=3.12`.
- License: **MIT** (GitHub API `license.spdx_id` is `MIT`; the
  `LICENSE` file is the MIT text, Copyright (c) 2022 PsiQuantum
  Corp). Compatibility verdict for **this integration pattern
  only**: the repository ships no kfactory code and never links
  it; the adapter imports the user-installed isolated package
  lazily, and the manifest installs that package from the pinned
  PyPI wheel for local use only, which the license permits. No
  kfactory source, object, or binary is vendored into this
  repository.
- Distribution channels checked (2026-12-03): PyPI
  (`kfactory`, wheel + sdist with hashes above) and the GitHub
  release tag are the pinned channels; conda-forge also carries
  kfactory but is not used, per the isolation contract (an
  isolated venv, not a conda environment).

## Relation to the repository's existing kfactory surfaces

This item does not invent the kfactory integration. The repository
already contains, prior to this item:

- `pyproject.toml`: core dependency `gdsfactory>=8.0`, and
  `uv.lock` pinning kfactory 2.5.3 as a transitive dependency of
  gdsfactory.
- `src/textlayout/integrations/inventory.py`: probe spec id 32,
  `modules=("kfactory",)`, kind `python` (no `env_var`). No
  adapter, bridge, or solver surface for kfactory existed anywhere
  in the repository; the only other mentions are incidental
  (README, mission notes, old CI logs).

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually built from the pinned wheel,
a real execution with a source-backed geometric comparison, and the
`completed.json` entry. The probe spec is unchanged: it already
reports `MISSING` before install and `FOUND` after (verified by the
probe simulation in the install record and by CI tests), so
`inventory.py` is not touched by this item.

## Adapter

`src/textlayout/solvers/kfactory_adapter.py::KfactoryAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy discovery;
missing kfactory returns `SKIPPED_SOLVER_ABSENT`, never a pass).
It discovers the `kfactory` package from `TEXTLAYOUT_KFACTORY`
(a directory containing `kfactory/__init__.py`, or the package
directory itself), then from the importable `kfactory` module via
`find_spec`. Identity is checked by importing the top-level module
and reading `__version__`, which must be `2.5.3`. The adapter never
imports kfactory at module top level: the import happens inside
`execute()`, after the availability check, and an `ImportError`
there degrades to `SKIPPED_SOLVER_ABSENT`.

Fixed smoke case (predeclared): a fresh `KCLayout` is created per
run (`kf.KCLayout("KfactoryProbeLayout")` — kfactory refuses
duplicate cell names inside one layout, so building in the shared
default layout would make a second execute in the same process
fail), then `KfactoryProbe` is built from one explicit box
`kdb.Box(0, 0, 100000, 50000)` nm on layer (1, 0) plus a
`KfactoryRect` cell holding `kdb.Box(0, 0, 60000, 30000)` nm on
layer (2, 0), instantiated with
`top.dcreate_inst(rect, kdb.DCplxTrans(1, 0, False, 200, 100))`
(the `DCplxTrans` offset is in um; the integer `Trans` form would
take it in database units instead), and written with
`top.write('KfactoryProbe.gds', set_meta_data=False)`.
`set_meta_data=False` is a documented choice: the default metadata
cell (`$$$CONTEXT_INFO$$$`, a degenerate zero-area boundary plus
property records of types 43/44) carries no geometry and would make
the independent re-read depend on writer metadata; the geometry is
identical either way. kfactory's own numbers come from
`top.dbbox()` for the top bbox and from the per-layer
`top.dbbox(layer_index)` bbox areas (kfactory reports no per-layer
area; both probe shapes are boxes, so area is bbox width x height,
and the per-layer bbox resolves instances).

First-principles reference: the truth is the declared geometry
itself, in integer database units (1 nm, `db = 1e-9` m, `kcl.dbu`
0.001 um): layer (1, 0) is the 100000 x 50000 nm rectangle (area
5,000,000,000 nm^2 = 5000.0 um^2); layer (2, 0) is the 60000 x
30000 nm rectangle translated by (200000, 100000) nm (area
1,800,000,000 nm^2 = 1800.0 um^2); the top bounding box is (0, 0)–
(260000, 130000) nm. The independent reader is a stdlib-only GDSII
parser: it decodes GDS base-16 reals for UNITS, requires HEADER 600,
resolves SREFs (translation plus multiples of 90 degrees, mirror
flag; magnification must be 1.0, AREF is rejected), and computes
bbox by min/max and area by exact integer shoelace. The GDS ring
order is the writer's (kfactory emits rings counter-clockwise from
the origin), so comparison is by vertex set, bounding box, and
shoelace area — never by ring order. The run record stores both the
sorted vertex set and the ring order; the assessment recomputes
areas from the ring, never from recorded areas, and additionally
checks that recorded areas match the recomputed ones. Gates: every
vertex set, bbox corner, and polygon count exact (integer grid);
areas within 1e-12 relative of the predeclared values and of
kfactory's own reported areas; the database unit within 1e-12
relative of 1 nm; exactly two cells, the top cell named
`KfactoryProbe`, the referenced cell named exactly
`KfactoryRect`, exactly one SREF, no PATH/TEXT/NODE/BOX elements,
no skipped record types
(`GATE_MAX_REL_AREA_ERROR = GATE_MAX_REL_DB_UNIT_ERROR = 1e-12`).
The gates sit above the observed errors (every observed error is
exactly 0.0) while still rejecting a wrong geometry, case, or
install.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-kfactory/{venv,tmp,work}`,
Ubuntu 24.04.5 LTS x86_64, system Python 3.12.3; full command list
in `docs/integrations/plugins/032-kfactory.json`, step record in
`docs/progress/evidence/2026-12-03-112455/kfactory-install.json`):

- `python3 -m venv $HOME/.cache/textlayout-kfactory/venv`
  (system Python 3.12.3).
- `pip download kfactory==2.5.3 --no-deps` (253,237-byte wheel,
  sha256 `164f4ae6...` verified before install, matching the PyPI
  JSON API record).
- `pip install <local wheel>` (37 packages in the recorded freeze,
  including klayout 0.30.14, numpy 2.5.5, scipy 1.18.1, pydantic
  2.12.5).
- `import kfactory` reports `2.5.3`; `kf.kcl.settings.klayout_version`
  reports `0.30.14`. No system paths modified; no global install;
  base install unchanged.

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-112455/`):

- `kfactory_run.json`: `all_gates_pass: true`; return code 0;
  runtime 2.29 s; GDS 328 bytes, sha256
  `bfaaf88efc9a94f6fbeed2804a023f066fb255a76cb25cc04c4945dfb5ccc00b`;
  HEADER 600; UNITS user 0.001 m, db 1e-9 m; library `LIB`;
  exactly two cells (`KfactoryRect` and `KfactoryProbe`);
  layer (1, 0): 1 polygon, bbox (0, 0)–(100000, 50000) nm, area
  5,000,000,000 nm^2 = 5000.0 um^2; layer (2, 0): 1 polygon, bbox
  (200000, 100000)–(260000, 130000) nm, area 1,800,000,000 nm^2 =
  1800.0 um^2; total 6800.0 um^2 vs expected 6800.0 um^2
  (relative error 0.0); kfactory's own report agrees exactly
  (bbox (0.0, 0.0, 260.0, 130.0) um, areas 5000.0 / 1800.0 um^2,
  dbu 0.001 um).
- `kfactory-reference-comparison.json`: independent stdlib-only
  re-read of the retained `KfactoryProbe.gds` and
  `kfactory_run.json` reproduces the run record's numbers
  exactly, re-derives the areas from the predeclared truth, and
  confirms the gates pass.
- Repeat determinism: the build was repeated twice more at the
  pinned 2.5.3 install (primary run plus 2 repeats); all three
  GDS files are byte-identical (sha256 `bfaaf88e...`), and the
  parsed geometry hash matches in all three.
- `kfactory-probe.json`: doctor-probe simulation — `MISSING`
  under the system python3 (3.12.3, no kfactory:
  `find_spec('kfactory')` is `None`), `FOUND` at the isolated
  venv's `site-packages/kfactory/__init__.py` after install,
  version 2.5.3.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review (MIT;
  2.5.3, PyPI wheel sha256 `164f4ae6...`, GitHub tag v2.5.3
  commit `14327d3ad00a2b282cc91e0f641895d53afe874b`; the catalog
  `source_hint` is confirmed), typed adapter with lazy discovery
  and absent-tool honesty, isolated install reproduced from the
  manifest (PyPI wheel into `$HOME/.cache/textlayout-kfactory/venv`),
  real rectangle execution with the independent GDS re-read and
  exact geometric comparison passing, Linux platform run with
  repeat runs. Source/license, execution, reference and platform
  records are retained in completed.json. Entry 032 covers only
  the rectangle-geometry probe.
- Remaining scope: routing and cross sections; ports, netlists,
  and pin handling; boolean / sizing / layer operations beyond a
  single box and instance; OASIS I/O and other KLayout formats;
  PCells and the `KCell` factory/parameter system; macOS and
  Windows adapter execution (pending CI live-test results on those
  runners).
