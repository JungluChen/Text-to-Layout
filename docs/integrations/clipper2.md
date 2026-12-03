# Clipper2 acceptance work — checklist entry 037

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the boolean/offset probe only.**
The supported operation is a run of the pinned pyclipper2 0.0.8
(Clipper2 1.5.4) computing, for two overlapping 60 x 50 um rectangles
A = (0, 0)-(60, 50) and B = (40, 0)-(100, 50) and one explicit
60 x 30 um polygon C = (200, 100)-(260, 130), all on a 1000 units/um
integer grid: the union, intersection, difference, and symmetric
difference (xor) of A and B; the mitre offset of A by 10 um; and
point-in-polygon probes inside and outside A; written as plain-text
paths to `Clipper2Probe.txt`. The adapter parses the written file
back with a stdlib-only plain-text path reader and compares the
per-geometry vertex sets, bounding boxes, and shoelace areas against
the predeclared truth, against Clipper2's own reported areas and
bounds, and against Clipper2's own area re-read of the written file
(`pyclipper2.area` on paths rebuilt from the file). No RectClip,
Minkowski sum, triangulation, variable offset, C#/Delphi surface,
and no full-toolkit claim is covered.

## Pinned source and scope

Upstream is the GitHub project `AngusJohnson/Clipper2` — the catalog
`source_hint` (`AngusJohnson/Clipper2`) is confirmed, pillar 4 (Layout
Compilation, Geometry Cores & Meshing). Clipper2 is the C++ library
for polygon clipping, offsetting, and triangulation on integer
coordinates: boolean operations (intersection, union, difference,
xor) on simple and complex polygons, plus polygon offsetting and
path inflation. It is therefore an independent upstream project in
its own right — not a wrapper around Shapely (#036) or around
gdsfactory (#031), kfactory (#032), KLayout (#033), PHIDL (#034), or
Gdspy (#035). Those probe floating-point geometry (Shapely/GEOS) or
Python layout libraries; this adapter drives Clipper2 itself through
its Python binding `pyclipper2` — `pyclipper2.union` /
`intersection` / `difference` / `xor_` do the booleans,
`pyclipper2.inflate_paths` with a mitre join does the offset, and
`pyclipper2.area` / `point_in_polygon` report on the results.
Clipper2's own documentation lists boolean operations and
offsetting among its core operations; this probe exercises those.
The integer grid is the point: with 1 um = 1000 int64 units every
smoke-case coordinate is an exact integer, so every area is exact
and there is no floating-point robustness question at all.

- Canonical upstream: `https://github.com/AngusJohnson/Clipper2`
- Binding: `https://github.com/olly-writes-code/pyclipper2`
  (Python bindings for Clipper2, nanobind-based; PyPI package
  `pyclipper2`).
- Version: `pyclipper2 0.0.8` (GitHub tag `v0.0.8`, tagged
  2025-11-24; the tag points directly at commit
  `1bdedbec9051301ec97484d37965946421775530`). 0.0.8 is the latest
  release at review time (PyPI latest, 2026-12-03). PyPI sdist
  `pyclipper2-0.0.8.tar.gz` (640,375 bytes), SHA-256
  `bd0100e5179bc3c6d3c538c073d456468f611f75ba5228f3fd8bfb1d0aa98553`
  — verified before install against the downloaded file.
  pyclipper2 publishes no Linux wheel for this version (its README
  warns wheels exist only for Python 3.13 on ARM Macs), so the
  sdist — not a wheel — is the pinned artifact; it is built from
  source in the isolated venv (meson-python backend, nanobind).
  The locally built wheel
  (`pyclipper2-0.0.8-cp312-cp312-linux_x86_64.whl`, 132,226 bytes)
  is build output, not the pin: two builds of the same sdist
  produced different wheel hashes (`7cc1ba33...` and `8f112d3b...`),
  so wheel reproducibility is not claimed. The sdist vendors
  Clipper2 1.5.4 as a submodule (`external/clipper2`,
  `CLIPPER2_VERSION` in `clipper.version.h`); the installed
  binding reports `pyclipper2.VERSION == '1.5.4'` and the
  distribution metadata reports version `0.0.8`. The sdist has no
  runtime dependencies beyond the build backend (the install
  freeze is just `pyclipper2` itself; see the install record).
  The pinned install was built with system Python 3.12.3.
- Clipper2 engine version inside the binding: `1.5.4` (upstream
  tag `Clipper2_1.5.4`, tagged 2025-06-06, commit
  `ef88ee97c0e759792e43a2b2d8072def6c9244e8`). Upstream latest at
  review time is `Clipper2_2.0.1` (released 2025-12-19, commit
  `21ebba05db8894f0c7217ad35ea518080f324946`), which the binding
  does not yet vendor. The gap is recorded here rather than
  silently upgraded: this item pins what the binding actually
  ships (1.5.4), and a binding release vendoring 2.0.1 is
  remaining scope. The alternative binding `pyclipr`
  (drlukeparry/pyclipr, also BSL-1.0, latest 0.1.8, 2026-02-01)
  was checked and not used: it publishes no Linux wheels either
  and is a separate, less-maintained binding; `pyclipper2` is the
  binding whose PyPI name matches the catalog's intent and whose
  sdist builds cleanly on this machine.
- License: **BSL-1.0 for Clipper2, MIT for pyclipper2** — the
  repository's `LICENSE` file is the Boost Software License 1.0
  (GitHub API `license.spdx_id` is `BSL-1.0` for
  `AngusJohnson/Clipper2`), and the binding repository reports
  `MIT` (GitHub API `license.spdx_id` is `MIT` for
  `olly-writes-code/pyclipper2`; the sdist carries its own MIT
  `LICENSE`). Both are permissive licenses. Compatibility verdict
  for **this integration pattern only**: the repository ships no
  Clipper2 or pyclipper2 code; the adapter imports the
  user-installed isolated package lazily, and the manifest installs
  that package from the pinned PyPI sdist for local use only, which
  both licenses permit. No Clipper2 or pyclipper2 source, object,
  or binary is vendored into this repository.
- Distribution channels checked (2026-12-03): PyPI (`pyclipper2`,
  sdist only for Linux, hash above) is the pinned channel. There
  is no conda channel used, per the isolation contract (an
  isolated venv, not a conda environment).

## Relation to the repository's existing Clipper2 surfaces

This item does not invent the Clipper2 integration. The repository
already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 37,
  `modules=("pyclipper", "clipper2")`, kind `python` (no
  `executables`, no `env_var`). No adapter, bridge, or solver
  surface for Clipper2 existed anywhere in the repository;
  Clipper2 is not a core dependency (`pyproject.toml` / `uv.lock`
  carry no `pyclipper2` entry), so the live test skips in CI and
  runs wherever the pinned isolated install is present.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually built from the pinned
sdist, a real execution with the source-backed geometric
comparison, and the `completed.json` entry. The probe spec is
corrected by this item, and the correction is recorded, not
hidden: the pre-existing `modules=("pyclipper", "clipper2")`
was wrong — `pyclipper` is the Clipper1 Cython binding (a
different library generation, MIT, wrapping Clipper 6.4.2), and
`clipper2` is not an importable module name at all — so a machine
with old `pyclipper` installed would have been misreported as
having Clipper2. The spec is corrected to
`modules=("pyclipper2",)`. The corrected spec reports `MISSING`
before install and `FOUND` after (verified by the probe
simulation in the install record and by CI tests). One probe
subtlety is recorded, not hidden: pyclipper2 ships no executable
and no `__version__` attribute (`VERSION` is the Clipper2 engine
version), so the probe is module-only, its `FOUND` status comes
from the importable `pyclipper2` module alone, and the adapter
gates on both the distribution metadata version (`0.0.8`) and
`VERSION` (`1.5.4`).

## Two writer facts found during this item

Clipper2's union output keeps collinear vertices on straight edges
— the 100 x 50 um union ring has six vertices
`(60, 0), (100, 0), (100, 50), (40, 50), (0, 50), (0, 0)`, not the
four corners — so comparison is by vertex set after dropping
exactly-collinear middle points, bounding box, and shoelace area,
never by ring order or raw vertex count. The normalisation is an
exact integer-arithmetic test (cross product == 0 and the middle
point between its neighbours), applied identically to the
engine-reported ring and to the independently re-read ring. The
run record stores both the raw ring and the normalised vertex set;
the assessment recomputes areas from the ring, never from recorded
areas, and additionally checks that recorded areas match the
recomputed ones.

Second: pyclipper2's `VERSION` constant is the vendored Clipper2
engine version (`1.5.4`), not the binding version — the binding
version (`0.0.8`) exists only in the installed distribution
metadata. The adapter therefore checks both, and the manifest
pins both.

## Adapter

`src/textlayout/solvers/clipper2_adapter.py::Clipper2Adapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy discovery;
missing pyclipper2 returns `SKIPPED_SOLVER_ABSENT`, never a pass).
It discovers the `pyclipper2` extension module from
`TEXTLAYOUT_CLIPPER2` (a directory holding a `pyclipper2*.so`, or
the `.so` file itself), then from the importable `pyclipper2`
module via `find_spec`. Identity is checked by reading the
distribution metadata version, which must be `0.0.8`, and the
module `VERSION`, which must be `1.5.4`. The adapter never imports
pyclipper2 at module top level: the import happens inside
`execute()`, after the availability check, and an `ImportError`
there degrades to `SKIPPED_SOLVER_ABSENT`.

Fixed smoke case (predeclared): A is `(0, 0)-(60, 50)` and B is
`(40, 0)-(100, 50)`; C is `[(200, 100), (260, 100), (260, 130),
(200, 130)]`, all scaled by 1000 units/um onto the int64 grid.
The union is the 100 x 50 um rectangle (the 20 x 50 um overlap
counted once, so the union area is 5000.0 um^2, not 6000.0); the
intersection is (40, 0)-(60, 50) (1000.0 um^2); A minus B is
(0, 0)-(40, 50) (2000.0 um^2); the symmetric difference is the two
40 x 50 um side pieces (4000.0 um^2, two 2000.0 um^2 paths); the
mitre offset of A by 10 um is the 80 x 70 um rectangle
(-10, -10)-(70, 60) (5600.0 um^2 — a round join would add
quarter-circle corners and no exact area, so the mitre join is
what makes the offset exactly checkable); point (50, 25) is inside
A and point (150, 150) is outside A. The union, C, and offset are
written as plain-text paths to `Clipper2Probe.txt`. Clipper2's own
numbers come from `pyclipper2.area` on each int64 path and the
min/max bounds of the int64 coordinates; Clipper2's own re-read
(rebuilding int64 paths from the written file and calling
`pyclipper2.area` on them) reports the same numbers a second time.
The independent re-read is the stdlib-only plain-text path parser
in the adapter, with shoelace areas recomputed from the parsed
rings.

First-principles reference: the truth is the declared geometry
itself, in exact arithmetic: union 60x50 + 60x50 − 20x50 overlap =
5000.0 um^2; intersection 20x50 = 1000.0 um^2; difference 40x50 =
2000.0 um^2; symmetric difference 2 × 40x50 = 4000.0 um^2;
C 60x30 = 1800.0 um^2; offset (60+20)x(50+20) = 5600.0 um^2;
union + C = 6800.0 um^2. The independent reader parses the path
lines and computes bbox by min/max and area by shoelace. Gates:
pyclipper2 version is 0.0.8 and the Clipper2 engine is 1.5.4;
every area within 1e-12 relative of its predeclared value, of
Clipper2's own reported area, and of Clipper2's own re-read area;
every bbox exact; every vertex set exact after collinear
normalisation (Clipper2's own coordinates, the independent parse,
and Clipper2's own re-read, all three); the xor is exactly two
paths of 2000.0 um^2 each; the point-in-polygon probes return
IS_INSIDE and IS_OUTSIDE; the text file holds exactly three
geometries (`GATE_MAX_REL_AREA_ERROR = 1e-12`). The gates sit
above the observed errors (every observed error is exactly 0.0)
while still rejecting a wrong geometry, case, or install.

Cross-engine reference: the same smoke geometry was already
executed with Shapely 2.2.0 in #036
(`docs/progress/evidence/2026-12-03-133537/shapely_run.json`:
union 5000.0, intersection 1000.0, difference 2000.0, symmetric
difference 4000.0, C 1800.0, buffer 5600.0, total 6800.0 um^2).
Clipper2's numbers agree with Shapely's exactly, area for area;
the independent verification script checks all seven against the
retained #036 record.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-clipper2/{venv,tmp}`,
Ubuntu 24.04.5 LTS x86_64, system Python 3.12.3; full command list
in `docs/integrations/plugins/037-clipper2.json`, step record in
`docs/progress/evidence/2026-12-03-140706/clipper2-install.json`):

- `python3 -m venv $HOME/.cache/textlayout-clipper2/venv`
  (system Python 3.12.3).
- `pip download pyclipper2==0.0.8 --no-deps`
  (640,375-byte sdist, sha256 `bd0100e5...` verified before
  install).
- `pip install <local sdist>` (49 s; freeze: pyclipper2 0.0.8
  from the pinned sdist — the only installed package; see the
  install record). The sdist builds with the meson-python backend
  (nanobind); the build dependencies are resolved by pip's build
  isolation.
- `import pyclipper2` reports `VERSION == '1.5.4'` and the
  distribution metadata reports `0.0.8`; `pyclipper2.union`,
  `intersection`, `difference`, `xor_`, `inflate_paths`, `area`,
  `point_in_polygon`, `make_path`, `Point64` are importable. No
  system paths modified; no global install; base install
  unchanged.
- Repeat install: the same sdist (sha256 re-checked: OK) installed
  into a second isolated venv
  (`$HOME/.cache/textlayout-clipper2-repeat/venv`, 39 s) and
  imports as pyclipper2 0.0.8 with Clipper2 `VERSION` 1.5.4.

Smoke run, 2026-12-03 (evidence in
`docs/progress/evidence/2026-12-03-140706/`):

- `clipper2_run.json`: `all_gates_pass: true` (34/34 gates); return
  code 0; runtime 0.00 s; text sha256
  `d1291d102a0d128633f6758bf783511d8edb202fd0335c640fabbc4f2b6f4d9c`;
  union area 5000.0 um^2, bounds (0.0, 0.0, 100.0, 50.0);
  intersection 1000.0 um^2, bounds (40.0, 0.0, 60.0, 50.0);
  difference 2000.0 um^2, bounds (0.0, 0.0, 40.0, 50.0);
  xor 4000.0 um^2 (2 paths of 2000.0 um^2 each); C 1800.0 um^2,
  bounds (200.0, 100.0, 260.0, 130.0); offset 5600.0 um^2, bounds
  (-10.0, -10.0, 70.0, 60.0); point-in-polygon IS_INSIDE /
  IS_OUTSIDE as expected; total 6800.0 um^2 vs expected 6800.0 um^2
  (relative error 0.0); Clipper2's own area re-read of the written
  file agrees exactly (same areas, bounds, and vertex sets).
- `clipper2-reference-comparison.json`: independent stdlib-only
  re-read of the retained `Clipper2Probe.txt` and
  `clipper2_run.json` reproduces the run record's numbers exactly
  (55/55 checks), re-derives the areas from the predeclared truth,
  and confirms the gates pass — including agreement with the
  retained Shapely #036 run record on all seven areas.
- Repeat determinism: the run was repeated twice more at the
  pinned 0.0.8 install (primary run plus 2 repeats); all three
  text files are byte-identical (sha256 `d1291d10...`) and the
  parsed geometry hash matches in all three
  (`geometry_sha256` in the run records).
- `clipper2-probe.json`: doctor-probe simulation — `MISSING`
  under the system python3 (3.12.3, no pyclipper2:
  `find_spec('pyclipper2')` returns `None`),
  `FOUND` at the isolated venv's
  `site-packages/pyclipper2.cpython-312-x86_64-linux-gnu.so`
  after install, pyclipper2 0.0.8, Clipper2 engine 1.5.4.

## Acceptance record and remaining scope

- DONE for this scope: pinned source/license/version review
  (Clipper2 BSL-1.0, pyclipper2 MIT; pyclipper2 0.0.8, PyPI sdist
  sha256 `bd0100e5...`, GitHub tag v0.0.8 commit
  `1bdedbec9051301ec97484d37965946421775530`, vendored Clipper2
  1.5.4, upstream tag Clipper2_1.5.4 commit
  `ef88ee97c0e759792e43a2b2d8072def6c9244e8`; the catalog
  `source_hint` is confirmed), typed adapter with lazy discovery
  and absent-tool honesty, probe-spec correction from the wrong
  `("pyclipper", "clipper2")` to `("pyclipper2",)`, isolated
  install reproduced from the manifest (PyPI sdist built from
  source into `$HOME/.cache/textlayout-clipper2/venv`, repeated
  once into a second venv), real boolean/offset execution with
  the independent plain-text re-read and exact geometric
  comparison passing, including cross-engine agreement with
  Shapely #036, Linux platform run with repeat runs.
  Source/license, execution, reference and platform records are
  retained in completed.json. Entry 037 covers only the
  boolean/offset probe.
- Remaining scope: a pyclipper2 release vendoring Clipper2 2.0.1
  (upstream latest; the binding currently vendors 1.5.4);
  RectClip (rectangle clipping); Minkowski sum/difference;
  triangulation (`Triangulate`); variable offset
  (`ClipperOffset` with per-vertex deltas); `ClipperOffset`
  class-based offsetting beyond the probed `inflate_paths`;
  open-path offsetting and end types beyond POLYGON
  (JOINED/BUTT/SQUARE/ROUND); `PointInPolygon` beyond the two
  probed points; the C# and Delphi surfaces; macOS and Windows
  adapter execution (pending CI live-test results on those runners).
