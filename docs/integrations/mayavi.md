# Mayavi acceptance work — checklist entry 093

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the visualization probe only.**
The supported operation is a run of the pinned Mayavi 4.9.0
building one triangulated 60 x 50 x 10 um box (8 points, 12
triangles) through the `mlab.triangular_mesh` pipeline, measuring
the pipeline's TVTK `PolyData` dataset, writing it as ASCII legacy
VTK `POLYDATA` (`MayaviProbe.vtk`), re-reading that file with TVTK
and with a stdlib-only POLYDATA parser, and rendering a 640x480
off-screen screenshot (`MayaviProbe.png`) whose header is re-parsed
with a stdlib-only PNG IHDR parser — with volume, surface area,
bounds, point count, and cell count recomputed by the divergence
theorem and triangle cross products. The adapter compares every
number against the analytic first-principles value (box 30000.0
um^3 / 8200.0 um^2). No other mlab call, no mayavi2 application,
no Envisage plugin, no Jupyter support, no interactive rendering,
no volume rendering, no file-format reader, and no full-toolkit
claim is covered.

## Pinned source and scope

Upstream is the GitHub project `enthought/mayavi` — the catalog
`source_hint` for this item is `null`, so the upstream was
established by research, not taken from the catalog: Mayavi is the
Enthought 3D scientific-data visualization library for Python,
built on VTK and the Enthought Tool Suite (Traits / TraitsUI /
Pyface / Envisage), and it is an independent upstream project in
its own right — not a wrapper around any other item in this
catalog. It is the visualization counterpart of the mesh-measure
probe (#091 PyVista) and the mesh-I/O probe (#092 Meshio); this
adapter drives Mayavi itself — `mayavi.mlab.triangular_mesh`
builds the pipeline, the pipeline's TVTK dataset is measured, and
`mlab.savefig` renders the off-screen screenshot. Mayavi's own
documentation lists interactive 3D visualization, the mlab
scripting interface, and VTK-backed rendering among its core
capabilities; this probe exercises the scripted pipeline plus one
off-screen render.

- Canonical upstream: `https://github.com/enthought/mayavi`
- Version: `4.9.0` (GitHub tag `4.9.0`, released 2026-08-04; the
  tag points directly at commit
  `2c6750fcbdf3f49cd948cc4613fccc517c84c56a`). 4.9.0 is the latest
  release at review time (PyPI latest, 2026-12-05; no tags newer
  than 4.9.0). PyPI wheel
  `mayavi-4.9.0-py3-none-manylinux_2_17_x86_64.whl` (19,599,446
  bytes), SHA-256
  `8de928cc7714d452aae4eac03e1246fb75d1ee1ec17fd51aa643fcfd521f016b`
  — verified before install against the PyPI JSON API record.
  Mayavi publishes platform wheels, so the manylinux wheel — not
  the sdist — is the pinned artifact. The sdist
  `mayavi-4.9.0.tar.gz` (8,578,140 bytes), SHA-256
  `d12cfb362a658b0d99f088184abb6dca805d8accc437bd5e8131c221987783de`,
  and the codeload tarball of the pinned tag (10,497,719 bytes),
  SHA-256
  `65403a4554df960b6751856a1ac39b247032573bc2454af219f97dd485254635`,
  are recorded for completeness. The installed package reports
  `mayavi.__version__ == '4.9.0'`. The wheel install resolves VTK
  9.7.2 (the same wheel #091 pinned, SHA-256
  `2a68d4c3fe9bc710cb27f59f32a1ed3aba6e1993a1f35fa9b8e0096f3e7c48b5`),
  NumPy 2.5.5, Traits 7.3.0, TraitsUI 8.0.0, Pyface 8.0.0, and
  Envisage 8.0.1; the full freeze is recorded in
  `docs/progress/evidence/2026-12-05-035141/mayavi-install.json`.
  Mayavi requires Python `>=3.10`; the pinned install was built
  with system Python 3.12.3.
- License: **BSD-3-Clause** — the repository's `LICENSE.txt` file
  is the BSD 3-Clause License (Copyright (c) 2006, Enthought,
  Inc.; `pyproject.toml` declares `license = "BSD-3-Clause"` and
  the PyPI record `license_expression` is `BSD-3-Clause`),
  verified against the `LICENSE.txt` file itself on 2026-12-05.
  BSD-3-Clause is a permissive license. Compatibility verdict for
  **this integration pattern only**: the repository ships no
  Mayavi code; the adapter imports the user-installed isolated
  package lazily, and the manifest installs that package from the
  pinned PyPI wheels for local use only, which the license
  permits. No Mayavi source, object, or binary is vendored into
  this repository.
- Distribution channels checked (2026-12-05): PyPI (`mayavi`,
  platform wheels plus the sdist, hashes above) is the pinned
  channel. There is no conda channel used, per the isolation
  contract (an isolated venv, not a conda environment).

## Relation to the repository's existing Mayavi surfaces

This item does not invent the Mayavi integration. The repository
already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 93,
  `modules=("mayavi",)`, kind `python` (no `executables`, no
  `env_var`). No adapter, bridge, or solver surface for Mayavi
  existed anywhere in the repository.
- `pyproject.toml` / `uv.lock`: Mayavi is declared in **no**
  optional extra and is locked nowhere in `uv.lock` — so the live
  test **skips in CI** (never fails), unlike the Meshio live test,
  which runs in CI from the lockfile. The `viz` extra already
  carries PyVista (`pyvista>=0.43`), not Mayavi, and this item
  deliberately does **not** add Mayavi to any extra or to the
  lockfile: the VTK + ETS stack is ~200 MB of new locked
  dependencies, and no single-item precedent exists for adding a
  new lockfile dependency. Re-evaluate if the `viz` extra grows;
  until then the manifest's pip-pinned isolated install is the
  reproducible install, and the live test runs wherever that
  install is present.
- `pyproject.toml` `[tool.mypy.overrides]`: no Mayavi entry is
  needed — the adapter imports Mayavi only through `importlib`
  (lazy), never statically, so mypy never resolves the optional
  package.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually built from the pinned
wheels, a real headless execution with the source-backed geometric
comparison and the off-screen screenshot, and the `completed.json`
entry. The probe spec is unchanged: it already reports `MISSING`
before install and `FOUND` after (verified by the probe
simulation in the install record and by CI tests), so
`inventory.py` is not touched by this item. One probe subtlety is
recorded, not hidden: Mayavi ships no executable of its own that
this probe uses, so the probe is module-only and its `FOUND`
status comes from the importable `mayavi` module alone.

## Three facts found during this item

**Headless Mayavi needs the null toolkit and off-screen mode, and
still warns about X.** `ETS_TOOLKIT=null` must be set before any
Mayavi import and `mlab.options.offscreen = True` before building
the pipeline; the adapter sets both itself. The run still emits
one harmless VTK warning on stderr when no X server is present
(`vtkXOpenGLRenderWindow: bad X server connection. DISPLAY=`).
The screenshot is a real render, not a blank image: the retained
640x480 PNG has 24 distinct colors (blue box on a gray
background, verified with Pillow in the probe).

**TVTK's `PolyDataWriter` takes no `input` trait.** The trait is
read-only, so the dataset is written with
`vtk.vtkPolyDataWriter` driven through `tvtk.to_vtk(dataset)`.
The writer is VTK — Mayavi's own engine dependency — and the
dataset it writes comes from the Mayavi pipeline. The writer
emits VTK 5.1 `POLYGONS` in the `OFFSETS` / `CONNECTIVITY` form
plus a trailing `POINT_DATA` section (the z-coordinates as
scalars), which the stdlib parser ignores after the POLYGONS
section.

**The VTK reader never raises on a bad file.** A truncated file
re-reads as 8 points / 0 cells and a garbage file as 0 points /
0 cells (both with VTK errors on stderr, no exception), so the
adapter's TVTK re-read treats any point or cell count other than
8 / 12 as a hard failure. The negative controls are recorded in
the run evidence (`mayavi-negative-controls.json`) and verified
by a subprocess in the smoke harness and by the live test.
