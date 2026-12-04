# PyVista acceptance work — checklist entry 091

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the mesh-measure probe only.**
The supported operation is a run of the pinned PyVista 0.49.3
(VTK 9.7.2) building one triangulated 60 x 50 x 10 um box and one
radius-10 um sphere (theta/phi resolution 60), measuring volume,
surface area, bounds, point count, and cell count; writing the box
as ASCII `PyVistaProbe.vtk`; re-reading that file with a stdlib-only
VTK legacy parser and with PyVista itself; and taking one 640 x 480
off-screen screenshot to `PyVistaProbe.png`. The adapter compares
every number against the analytic first-principles value (box
30000.0 um^3 / 8200.0 um^2; sphere 4/3*pi*10^3 um^3 /
4*pi*10^2 um^2). No boolean mesh operation, no interactive plotting,
no Jupyter / Trame surface, no volume rendering, no mesh I/O beyond
the single ASCII `.vtk` file, and no full-toolkit claim is covered.

## Pinned source and scope

Upstream is the GitHub project `pyvista/pyvista` — the catalog
`source_hint` (`pyvista/pyvista`) is confirmed, pillar 10
(Visualization & Data). PyVista is the Python library for 3D
visualization and mesh analysis on top of VTK: mesh construction,
geometric measurement, file I/O, and plotting. It is therefore an
independent upstream project in its own right — not a wrapper around
any other item in this catalog. Those probe 2D geometry cores
(#036 Shapely, #037 Clipper2) or mesh file I/O (#092 Meshio, not yet
done); this adapter drives PyVista itself — `pyvista.Box` /
`pyvista.Sphere` build the meshes, `mesh.volume` / `mesh.area` /
`mesh.bounds` measure them, `mesh.save` writes the VTK file, and
`pyvista.read` re-reads it. PyVista's own documentation lists mesh
creation, geometric analysis, and file I/O among its core
capabilities; this probe exercises those.

- Canonical upstream: `https://github.com/pyvista/pyvista`
- Version: `0.49.3` (GitHub tag `v0.49.3`, tagged 2026-11-24,
  released 2026-11-24; the tag points directly at commit
  `587a5b7873777fdf6b028bf34639038cf5abc261`, "Bump version to
  0.49.3"). 0.49.3 is the latest release at review time (PyPI latest,
  2026-12-05). PyPI wheel
  `pyvista-0.49.3-py3-none-any.whl` (2,734,876 bytes), SHA-256
  `284f09c4b6d8cb2e2042f149a1deefef67adc09cab511535acdd11c1c74f1e63`
  — verified before install against the PyPI JSON API record.
  PyVista publishes a universal wheel, so the wheel — not the sdist —
  is the pinned artifact. The sdist `pyvista-0.49.3.tar.gz`
  (2,707,287 bytes), SHA-256
  `459490c04201ac9126cb73e5e6788fd10d9839f6e1d7f177b6ba7ffa448070d3`,
  and the codeload tarball of the pinned tag (166,785,719 bytes),
  SHA-256
  `6f9ffcbb71dae10dd9d6ed5bef8f24d20f1fa86546c49163605ec3ff766c2188`,
  are recorded for completeness. The installed package reports
  `pyvista.__version__ == '0.49.3'`. The wheel install resolves VTK
  9.7.2 (the latest satisfying `vtk>=9.3.1,<9.8.0,!=9.4.0,!=9.4.1`):
  wheel
  `vtk-9.7.2-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.whl`
  (139,659,026 bytes), SHA-256
  `2a68d4c3fe9bc710cb27f59f32a1ed3aba6e1993a1f35fa9b8e0096f3e7c48b5`,
  also verified before install; the full freeze is recorded in
  `docs/progress/evidence/2026-12-05-011013/pyvista-install.json`.
  PyVista requires Python `>=3.10`; the pinned install was built
  with system Python 3.12.3.
- License: **MIT** — the repository's `LICENSE` file is the MIT
  License (Copyright (c) 2017-2026 The PyVista Developers; GitHub API
  `license.spdx_id` is `MIT`; PyPI record `License-Expression` is
  `MIT`), verified against the `LICENSE` file itself on 2026-12-05.
  MIT is a permissive license. Compatibility verdict for **this
  integration pattern only**: the repository ships no PyVista code;
  the adapter imports the user-installed isolated package lazily, and
  the manifest installs that package from the pinned PyPI wheel for
  local use only, which the license permits. No PyVista source,
  object, or binary is vendored into this repository. The VTK
  dependency is **BSD** (PyPI metadata `License: BSD`; the wheel's
  LICENSE file is VTK's BSD-style Copyright.txt, Copyright (c)
  1993-2015 Ken Martin, Will Schroeder, Bill Lorensen) — also
  permissive and compatible with the same pattern.
- Distribution channels checked (2026-12-05): PyPI (`pyvista`,
  universal wheel plus the sdist, hashes above) is the pinned
  channel. There is no conda channel used, per the isolation
  contract (an isolated venv, not a conda environment).

## Relation to the repository's existing PyVista surfaces

This item does not invent the PyVista integration. The repository
already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 91,
  `modules=("pyvista",)`, kind `python` (no `executables`, no
  `env_var`). No adapter, bridge, or solver surface for PyVista
  existed anywhere in the repository; PyVista is not a core
  dependency (`pyproject.toml` / `uv.lock` carry no `pyvista`
  entry — it appears only in the optional `viz` and `all` extras as
  `pyvista>=0.43`), so the live test skips in CI and runs wherever
  the pinned isolated install is present.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually built from the pinned wheels,
a real execution with the source-backed geometric comparison, and
the `completed.json` entry. The probe spec is unchanged: it already
reports `MISSING` before install and `FOUND` after (verified by the
probe simulation in the install record and by CI tests), so
`inventory.py` is not touched by this item. One probe subtlety is
recorded, not hidden: PyVista ships no executable of its own, so the
probe is module-only and its `FOUND` status comes from the importable
`pyvista` module alone (the `vtk` version is checked by the adapter,
not by the probe).

## Two facts found during this item

**The VTK boolean filter is wrong for overlapping boxes, so booleans
are excluded.** PyVista's `boolean_union` / `boolean_intersection` /
`boolean_difference` wrap VTK 9.7.2's
`vtkBooleanOperationPolyDataFilter`, which returns wrong volumes for
overlapping boxes on this machine. The adapter runs both pairs as a
recorded negative control (see "Adapter" below); the numbers are
kept in the run record as the evidence for the exclusion. This was
checked three ways — PyVista's wrapper, the raw VTK filter, and
manually-built triangulated boxes — and all three disagree with the
analytic truth, so it is the filter, not the wrapper or the mesh
construction. Do not re-enable booleans without re-verifying against
the analytic values in the run record.

**The VTK 5.1 ASCII writer emits POLYGONS in OFFSETS/CONNECTIVITY
form.** The retained `PyVistaProbe.vtk` is 315 bytes: `POINTS 8
float`, then `POLYGONS 13 36` followed by an `OFFSETS vtktypeint64`
section (13 offsets) and a `CONNECTIVITY vtktypeint64` section (36
indices). The stdlib parser in the adapter handles that form and the
classic counted form. Every box coordinate is an integer, so the
writer emits it exactly and the independent re-read volume and area
are exact (relative error 0.0), not merely within tolerance. The
sphere is an inscribed triangulation, so its vertices lie inside the
true sphere: its bounds are ±9.996456146240234 um in x/y and ±10.0 um
in z, and its volume/area are 0.25% / 0.13% below the analytic values
— inside the stated 1% gates.

## Adapter

`src/textlayout/solvers/pyvista_adapter.py::PyVistaAdapter`
satisfies `textlayout.solvers.base.SolverAdapter` (lazy discovery;
missing PyVista returns `SKIPPED_SOLVER_ABSENT`, never a pass).
It discovers the `pyvista` package from `TEXTLAYOUT_PYVISTA`
(a directory containing `pyvista/__init__.py`, or the package
directory itself), then from the importable `pyvista` module via
`find_spec`. Identity is checked by importing the top-level module
and reading `__version__`, which must be `0.49.3`, and by reading
`vtk.VTK_VERSION`, which must be `9.7.2`. The adapter never imports
pyvista at module top level: the import happens inside `execute()`,
after the availability check, and an `ImportError` there degrades to
`SKIPPED_SOLVER_ABSENT`.

Fixed smoke case (predeclared): the box is
`pyvista.Box(bounds=(0, 60, 0, 50, 0, 10))`, triangulated (12
triangles, 8 points); the sphere is `pyvista.Sphere(radius=10.0,
center=(0, 0, 0), theta_resolution=60, phi_resolution=60)`. The box
volume is 60x50x10 = 30000.0 um^3 and its surface area is
2*(60x50 + 60x10 + 50x10) = 8200.0 um^2; the sphere volume is
4/3*pi*10^3 = 4188.790204786391 um^3 and its area is 4*pi*10^2 =
1256.6370614359173 um^2. The box is written as ASCII VTK to
`PyVistaProbe.vtk`. PyVista's own numbers come from each mesh's
`.volume`, `.area`, `.bounds`, `.n_points`, `.n_cells`; PyVista's own
re-read (`pyvista.read` of the written file) reports the same numbers
a second time. The independent re-read is the stdlib-only VTK legacy
parser in the adapter (POINTS / POLYGONS, OFFSETS/CONNECTIVITY or
classic form), recomputing volume by the divergence theorem
(`math.fsum`) and area by triangle cross products. The screenshot is
taken with `Plotter(off_screen=True, window_size=(640, 480))` and
checked by its PNG IHDR dimensions, not by trusting the writer.

Discovery is consistent end to end (Codex review on PR #91): the
version helpers and `execute()` resolve the module through the same
`discover_pyvista()` selection (explicit path, `TEXTLAYOUT_PYVISTA`,
or the ambient package) instead of importing whatever the ambient
interpreter happens to hold. The selected location is put at the
front of `sys.path` and, when a *different* copy of the module is
already loaded (its origin is not under the selected location), it
is evicted and re-imported from the selected one -- selection means
selection. `execute()` accepts `executable` for protocol
conformance only (there is no separate solver binary; the clipper2
module adapter follows the same convention) and runs in-process
against the discovered installation.

Verification never trusts the cached flag (Codex review on PR #91):
`verify()` and the `PHYSICS_VERIFIED` branch of `to_evidence()`
re-validate the result from its own data via
`_validated_quantity_evidence()` -- the extracted numbers are
recomputed against the analytic constants and gated, every number
must be finite, the retained run record, VTK file, and screenshot
must exist and be non-empty, and the headline triangulated-box
volume is built as a shared-contract `QuantityEvidence` (whose
validator re-enforces file existence, finite values, and error
within tolerance) and included as `quantity_evidence`. A result
whose artifacts were deleted, whose quantities were tampered with,
or whose `all_gates_pass` flag was forged is `SIMULATION_INVALID`.
The retained run record itself is still judged by
`assess_pyvista_run()`, which recomputes from the recorded mesh and
never trusts the flag.

Boolean negative control (recorded, never gated to pass): pair 1,
B = Box (40, 0, 0)-(100, 50, 10), coplanar overlap with A — true
union 50000.0 um^3, intersection 10000.0 um^3, A minus B 20000.0 um^3;
pair 2, B = Box (40, 10, 5)-(100, 60, 15), fully offset, no shared
face plane — true union 56000.0 um^3, intersection 4000.0 um^3, A
minus B 26000.0 um^3. The observed VTK-filter numbers are in the run
record (pair 1 union 41428.57142857142 um^3, relative error 0.171;
pair 2 intersection 3851.8518518518704 um^3 with bounds
(40, 60, 10, 50, 5, 15) — z extends to 15, beyond the true overlap
z 5..10). The control gate asserts only that the pair-1 union
discrepancy is real (relative error above 5%), so a silently-fixed
filter cannot hide behind this record.

First-principles reference: the truth is the declared geometry
itself, in exact arithmetic: box 60x50x10 = 30000.0 um^3;
2*(3000 + 600 + 500) = 8200.0 um^2; sphere 4/3*pi*1000 and 4*pi*100
as above. The independent reader parses the VTK points and triangles
and computes bounds by min/max, volume by the divergence theorem,
and area by triangle cross products. Gates (25 total):
PyVista version is 0.49.3; VTK version is 9.7.2; box volume and area
within 1e-9 relative of truth; box bounds exact; box n_points 8 and
n_cells 12; sphere volume and area within 1e-2 relative of truth;
sphere bounds within 0.1 um of ±10; re-read volume and area within
1e-9 relative of truth and of PyVista's own reported numbers; re-read
bounds exact; re-read n_points 8 and n_cells 12; PyVista re-read
volume and area within 1e-9 relative of truth and of the stdlib
re-read; PyVista re-read bounds exact; screenshot is 640x480 and
non-empty; boolean negative control recorded with a real discrepancy.
The gates sit above the observed errors (box volume error 2.4e-16,
area error 0.0, re-read errors 0.0, sphere errors 0.25% / 0.13%)
while still rejecting a wrong geometry, case, or install.

## Execute and inspect

Isolated install (`$HOME/.cache/textlayout-pyvista/{venv,tmp}`,
Linux-7.0.0-44-generic x86_64, system Python 3.12.3; full command
list in `docs/integrations/plugins/091-pyvista.json`, step record in
`docs/progress/evidence/2026-12-05-011013/pyvista-install.json`):

- `python3 -m venv $HOME/.cache/textlayout-pyvista/venv`
  (system Python 3.12.3).
- `pip download pyvista==0.49.3 --no-deps --only-binary=:all:`
  (2,734,876-byte universal wheel, sha256 `284f09c4...` verified
  before install, matching the PyPI JSON API record) and `pip
  download vtk==9.7.2 --no-deps --only-binary=:all:`
  (139,659,026-byte cp312 manylinux wheel, sha256 `2a68d4c3...`
  verified before install).
- `pip install <both local wheels>` (freeze: pyvista 0.49.3 and vtk
  9.7.2 from the pinned wheels, numpy 2.5.5, matplotlib 3.11.2; see
  the install record; pydantic 2.14.4 in the freeze is harness-only).
- `import pyvista` reports `0.49.3`, `vtk.VTK_VERSION` reports
  `9.7.2`. No system paths modified; no global install; base install
  unchanged.
- One install quirk, recorded not hidden: the first `pip install`
  attempt failed with `OSError: [Errno 2] No such file or directory`
  for the vtk wheel seconds after that same file had passed
  `sha256sum -c` and `ls` showed it present (139,659,026 bytes); the
  identical command retried immediately succeeded with no change.
  Treated as a transient filesystem quirk; the full transcript is in
  `docs/progress/evidence/2026-12-05-011013/pyvista-build.log`.

Smoke run, 2026-12-05 (evidence in
`docs/progress/evidence/2026-12-05-011013/`):

- `pyvista_run.json`: `all_gates_pass: true` (25/25 gates); return
  code 0; runtime 3.32 s; peak RSS 387.47 MB; VTK sha256
  `1999418fcd5e550b19543eda0011e6e6092ab841ac3681d5a3005e5ee013d5c4`
  (315 bytes); screenshot sha256
  `696f8e1e1035709ac88177a7cbc671b193226020c2e947c1b5a49d086827199c`
  (21,760 bytes, 640x480).
- Box: volume 29999.999999999993 um^3 vs 30000.0 (relative error
  2.4253192047278088e-16), area 8200.0 um^2 (error 0.0), bounds
  (0.0, 60.0, 0.0, 50.0, 0.0, 10.0) exact, 8 points, 12 cells.
- Sphere: volume 4178.175601463019 um^3 vs 4188.790204786391
  (relative error 0.002534049881811408), area 1255.0442519717385 um^2
  vs 1256.6370614359173 (relative error 0.0012675174981380455),
  bounds (-9.996456146240234, 9.996456146240234, -9.996456146240234,
  9.996456146240234, -10.0, 10.0).
- Independent stdlib re-read of `PyVistaProbe.vtk`: volume 30000.0
  um^3 (relative error 0.0), area 8200.0 um^2 (error 0.0), bounds
  exact, 8 points, 12 triangles; PyVista's own re-read agrees
  (volume 29999.999999999993, area 8200.0, bounds exact).
- Off-screen screenshot: `Plotter(off_screen=True)` produces a valid
  640x480 RGB PNG with no X server (VTK emits a `bad X server
  connection` warning on stderr and still renders off-screen via the
  wheel's OSMesa path).
- Repeat run reproduces every number; the VTK bytes and the
  screenshot bytes are byte-identical (run records differ only in
  `runtime_seconds`).
- `pyvista-verify.py` (stdlib only, run with system python3)
  independently re-reads the retained `.vtk` and run record: 22/22
  checks pass; see `pyvista-reference-comparison.json`.

## Remaining scope

- Boolean mesh operations (`boolean_union` / `boolean_intersection` /
  `boolean_difference`): excluded — VTK 9.7.2's boolean filter
  returns wrong volumes for overlapping boxes (negative control in
  the run record). Re-verify before enabling.
- Interactive plotting, Jupyter / Trame surfaces, volume rendering,
  and widgets: not run.
- Mesh I/O beyond the single ASCII `.vtk` file (binary VTK, STL,
  PLY, OBJ, meshio round-trips, `pyvista` extras `io` /
  `io-override`): not run.
- Point clouds, structured grids, `UnstructuredGrid`, multi-block
  datasets, and datasets other than the box and the sphere: not run.
- macOS and Windows adapter execution (pending CI live-test results
  on those runners; the live test currently skips in every CI job,
  which installs from the lockfile).
- A CI job that installs PyVista from the manifest so the live test
  executes in CI (it currently skips in every CI job, which installs
  from the lockfile).
