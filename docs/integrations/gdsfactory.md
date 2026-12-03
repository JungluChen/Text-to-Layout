# gdsfactory acceptance work — checklist entry 031

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the rectangle-geometry probe
only.** The supported operation is a run of the pinned gdsfactory
9.43.0 building one top component `GdsfactoryProbe`: an explicit
100 x 50 um polygon on layer (1, 0) plus one library
`gf.components.rectangle` 60 x 30 um on layer (2, 0), referenced at
offset (200, 100) um, written with `write_gds(...,
with_metadata=False)`. The adapter parses the written GDS back with
a stdlib-only GDSII reader (GDS real decoding, BOUNDARY / SREF
resolution with translation and 90-degree rotations) and compares
the per-layer vertex sets, bounding boxes, and shoelace areas
against the predeclared truth and against gdsfactory's own reported
bbox/areas. No routing, no bends, no ports, no netlists, no
cross-section handling, and no full-toolkit claim is covered.

## Pinned source and scope

Upstream is the GitHub project `gdsfactory/gdsfactory` — the catalog
`source_hint` (`gdsfactory/gdsfactory`) is confirmed. gdsfactory is
a Python library for designing chips (photonics, analog, quantum,
MEMS), PCBs, and 3D-printable objects, built on KLayout's `kdb`
geometry core via `kfactory`.

- Canonical upstream: `https://github.com/gdsfactory/gdsfactory`
- Version: `9.43.0` (GitHub tag `v9.43.0`, released 2026-05-16;
  tag peeled to commit
  `19bda4a6e9a5147a8a149fd73b84e05568e8bd19`). The latest release at
  review time is 9.51.0 (2026-09-14); 9.43.0 is pinned deliberately
  because it is the version the repository's `uv.lock` already
  installs as a core dependency (`gdsfactory>=8.0`), so the
  adapter's exact-version gate passes in CI and the live test
  executes there on every matrix job. PyPI wheel
  `gdsfactory-9.43.0-py3-none-any.whl` (802,406 bytes), SHA-256
  `b57f8fc898fa9c44d1adf827b34ffb354aa6aeef0726cd90b62a702ef6649843`
  — verified before install against the PyPI JSON API record;
  sdist `gdsfactory-9.43.0.tar.gz` (551,466 bytes), SHA-256
  `63c9e8af8167a0eb26501c58eb7bbddca8e754e22c3fa89133a945f50358465a`.
  The installed package reports `gdsfactory.__version__ ==
  '9.43.0'` and `kfactory.__version__ == '2.5.3'` (kfactory 2.5.3
  also matches `uv.lock`). Requires Python `>=3.11,<3.14`.
- License: **MIT** (GitHub API `license.spdx_id` is `MIT`; the
  `LICENSE` file is the MIT text, Copyright (c) 2020 PsiQuantum
  Corp). Compatibility verdict for **this integration pattern
  only**: the repository ships no gdsfactory code and never links
  it; the adapter imports the user-installed isolated package
  lazily, and the manifest installs that package from the pinned
  PyPI wheel for local use only, which the license permits. No
  gdsfactory source, object, or binary is vendored into this
  repository.
- Distribution channels checked (2026-12-03): PyPI
  (`gdsfactory`, wheel + sdist with hashes above) and the GitHub
  release tag are the pinned channels; conda-forge also carries
  gdsfactory but is not used, per the isolation contract (an
  isolated venv, not a conda environment).

## Relation to the repository's existing gdsfactory surfaces

This item does not invent the gdsfactory integration. The repository
already contains, prior to this item:

- `pyproject.toml`: core dependency `gdsfactory>=8.0`, mypy
  override `gdsfactory.*` (`ignore_missing_imports`), and
  `uv.lock` pinning 9.43.0 (with kfactory 2.5.3).
- `src/textlayout/integrations/inventory.py`: probe spec id 31,
  `modules=("gdsfactory",)`, kind `python`. No adapter, bridge, or
  solver surface for gdsfactory existed anywhere in the repository.
- Legacy / script surfaces that read gdsfactory source cues but do
  not execute it as a solver: `src/textlayout/_legacy/backends/gdsfactory_backend.py`,
  `scripts/compare_with_gdsfactory.py`,
  `skills/gdsfactory-layout/SKILL.md` and the matching plugin skill.
  `scripts/check_python_packages.py` already probes the installed
  `gdsfactory` package.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually built from the pinned wheel,
a real execution with a source-backed geometric comparison, and the
`completed.json` entry. The probe spec gains one field:
`env_var="TEXTLAYOUT_GDSFACTORY"` (explicit package-dir discovery,
matching the pycqed precedent); the probe kind stays `python`, so
`textlayout doctor` reports `MISSING` before install and `FOUND`
after (verified by the probe simulation in the install record and
by CI tests).

## Adapter

`src/textlayout/solvers/gdsfactory_adapter.py::GdsfactoryAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy discovery;
missing gdsfactory returns `SKIPPED_SOLVER_ABSENT`, never a pass).
It discovers the `gdsfactory` package from `TEXTLAYOUT_GDSFACTORY`
(a directory containing `gdsfactory/__init__.py`, or the package
directory itself), then from the importable `gdsfactory` module via
`find_spec`. Identity is checked by importing the top-level module
and reading `__version__`, which must be `9.43.0`. The adapter never
imports gdsfactory at module top level: the import happens inside
`execute()`, after the availability check, and an `ImportError`
there degrades to `SKIPPED_SOLVER_ABSENT`.

Fixed smoke case (predeclared): the generic PDK is activated
(`gf.gpdk.PDK.activate()` — required in 9.43.0 before any layer
resolves), then `GdsfactoryProbe` is built from one explicit
polygon `[(0, 0), (100, 0), (100, 50), (0, 50)]` um on layer
(1, 0) plus `gf.components.rectangle(size=(60, 30), layer=(2, 0))`
referenced at offset (200, 100) um, and written with
`write_gds('GdsfactoryProbe.gds', with_metadata=False)`.
`with_metadata=False` is a documented choice: the default metadata
cell (`$$$CONTEXT_INFO$$$`, a degenerate zero-area boundary plus
property records) carries no geometry and would make the
independent re-read depend on writer metadata; the geometry is
identical either way.

First-principles reference: the truth is the declared geometry
itself, in integer database units (1 nm, `db = 1e-9` m): layer
(1, 0) is the 100000 x 50000 nm rectangle (area 5,000,000,000
nm^2 = 5000.0 um^2); layer (2, 0) is the 60000 x 30000 nm
rectangle translated by (200000, 100000) nm (area 1,800,000,000
nm^2 = 1800.0 um^2); the top bounding box is (0, 0)–(260000,
130000) nm. The independent reader is a stdlib-only GDSII parser:
it decodes GDS base-16 reals for UNITS, requires HEADER 600,
resolves SREFs (translation plus multiples of 90 degrees, mirror
flag; magnification must be 1.0, AREF is rejected), and computes
bbox by min/max and area by exact integer shoelace. The GDS ring
order is the writer's (kfactory emits rings counter-clockwise from
the origin, which differs from the input order), so comparison is
by vertex set, bounding box, and shoelace area — never by ring
order. The run record stores both the sorted vertex set and the
ring order; the assessment recomputes areas from the ring, never
from recorded areas, and additionally checks that recorded areas
match the recomputed ones. Gates: every vertex set, bbox corner,
and polygon count exact (integer grid); areas within 1e-12
relative of the predeclared values and of gdsfactory's own
reported areas; the database unit within 1e-12 relative of 1 nm;
exactly two cells, the top cell named `GdsfactoryProbe`, the
referenced cell name starting with `rectangle`, exactly one SREF,
no PATH/TEXT/NODE/BOX elements, no skipped record types
(`GATE_MAX_REL_AREA_ERROR = GATE_MAX_REL_DB_UNIT_ERROR = 1e-12`).
The gates sit above the observed errors (every observed error is
exactly 0.0) while still rejecting a wrong geometry, case, or
install.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-gdsfactory/{venv,tmp,work}`,
Ubuntu 24.04.5 LTS x86_64, system Python 3.12.3; full command list
in `docs/integrations/plugins/031-gdsfactory.json`, step record in
`docs/progress/evidence/2026-12-03-103832/gdsfactory-install.json`):

- `python3 -m venv $HOME/.cache/textlayout-gdsfactory/venv`
  (system Python 3.12.3).
- `pip download gdsfactory==9.43.0 --no-deps` (802,406-byte wheel,
  sha256 `b57f8fc8...` verified before install, matching the PyPI
  JSON API record).
- `pip install <local wheel> kfactory==2.5.3` (kfactory pinned to
  the resolved 2.5.3, which also matches `uv.lock`; 99 packages in
  the recorded freeze, including numpy 2.5.5, scipy 1.18.1,
  pydantic 2.12.5, klayout 0.30.14).
- `import gdsfactory` reports `9.43.0`; `import kfactory`
  reports `2.5.3`. No system paths modified; no global install;
  base install unchanged. No gdsfactory dotfiles were created in
  `$HOME` by the install, the PDK activation, or the builds.

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-103832/`):

- `gdsfactory_run.json`: `all_gates_pass: true`; return code 0;
  runtime 4.33 s; GDS 434 bytes, sha256
  `86bff7ef75745f74b9fba76cb119698f0fedea61e32be867a81e6a7b680fefa0`;
  HEADER 600; UNITS user 0.001 m, db 1e-9 m; library `LIB`;
  exactly two cells (`GdsfactoryProbe` and
  `rectangle_gdsfactorypcomponentspshapesprectangle_S60_30_0bcaa106`);
  layer (1, 0): 1 polygon, bbox (0, 0)–(100000, 50000) nm, area
  5,000,000,000 nm^2 = 5000.0 um^2; layer (2, 0): 1 polygon, bbox
  (200000, 100000)–(260000, 130000) nm, area 1,800,000,000 nm^2 =
  1800.0 um^2; total 6800.0 um^2 vs expected 6800.0 um^2
  (relative error 0.0); gdsfactory's own report agrees exactly
  (bbox (0.0, 0.0, 260.0, 130.0) um, areas 5000.0 / 1800.0 um^2).
- `gdsfactory-reference-comparison.json`: independent stdlib-only
  re-read of the retained `GdsfactoryProbe.gds` and
  `gdsfactory_run.json` reproduces the run record's numbers
  exactly, re-derives the areas from the predeclared truth, and
  confirms the gates pass.
- Repeat determinism: the build was repeated twice more at the
  pinned 9.43.0 install (primary run plus 2 repeats); all three
  GDS files are byte-identical (sha256 `86bff7ef...`), and the
  parsed geometry hash matches in all three.
- `gdsfactory-probe.json`: doctor-probe simulation — `MISSING`
  under the system python3 (3.12.3, no gdsfactory:
  `find_spec('gdsfactory')` is `None`), `FOUND` at the isolated
  venv's `site-packages/gdsfactory/__init__.py` after install,
  version 9.43.0.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review (MIT;
  9.43.0, PyPI wheel sha256 `b57f8fc8...`, GitHub tag v9.43.0
  commit `19bda4a6e9a5147a8a149fd73b84e05568e8bd19`; the catalog
  `source_hint` is confirmed), typed adapter with lazy discovery
  and absent-tool honesty, isolated install reproduced from the
  manifest (PyPI wheel into `$HOME/.cache/textlayout-gdsfactory/venv`),
  real rectangle execution with the independent GDS re-read and
  exact geometric comparison passing, Linux platform run with
  repeat runs. Source/license, execution, reference and platform
  records are retained in completed.json. Entry 031 covers only
  the rectangle-geometry probe.
- Remaining scope: waveguide routing and bends (`straight`,
  `bend_euler`, `route_bundle`); ports, netlists, and
  cross-section handling; other library components beyond
  `rectangle`; PDK-specific layers and cross sections beyond the
  generic PDK; macOS and Windows adapter execution (pending CI
  live-test results on those runners).
