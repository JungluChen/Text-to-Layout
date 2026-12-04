# Plotly acceptance work — checklist entry 095

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the visualization probe only.**
The supported operation is a run of the pinned Plotly 7.2.0
building one triangulated 60 x 50 x 10 um box (8 points, 12
triangles) through the `plotly.graph_objects.Mesh3d` figure,
measuring the figure's own trace arrays, writing the figure as a
Plotly figure JSON file (`PlotlyProbe.json`) and as an HTML file
(`PlotlyProbe.html`, `include_plotlyjs=False`, pinned
`div_id="PlotlyProbe"`), and re-reading both files with stdlib-only
parsers (a JSON figure reader and an HTML figure-data extractor
anchored on the `Plotly.newPlot(` call) — with volume, surface
area, bounds, point count, and cell count recomputed by the
divergence theorem and triangle cross products. The adapter
compares every number against the analytic first-principles value
(box 30000.0 um^3 / 8200.0 um^2). No other trace type, no subplot,
no animation, no widget, no Dash application, no `plotly.express`
interface, no template beyond the default, no static-image export
via Kaleido, and no full-toolkit claim is covered.

## Pinned source and scope

Upstream is the GitHub project `plotly/plotly.py` — the catalog
`source_hint` for this item is `null`, so the upstream was
established by research, not taken from the catalog: Plotly is the
open-source interactive data-visualization library for Python,
whose figures are JSON specifications rendered by the plotly.js
front end, and it is an independent upstream project in its own
right — not a wrapper around any other item in this catalog. It is
the visualization counterpart of the mesh-measure probe (#091
PyVista), the mesh-I/O probe (#092 Meshio), and the 3D pipeline
probe (#093 Mayavi); this adapter drives Plotly itself —
`plotly.graph_objects.Mesh3d` builds the figure, the figure's own
trace arrays are measured, and `fig.write_json` / `fig.write_html`
serialize it. Plotly's own documentation lists interactive
graphing, 3D mesh traces, and the JSON figure specification among
its core capabilities; this probe exercises the scripted figure
plus two serializations and their independent re-reads.

- Canonical upstream: `https://github.com/plotly/plotly.py`
- Version: `7.2.0` (GitHub tag `v7.2.0`, released 2026-11-24; the
  tag points directly at commit
  `38ff53b046da39a623f49b943c0f9d5de6f78cf1`). 7.2.0 is the latest
  release at review time (PyPI latest, 2026-12-05; no tags newer
  than v7.2.0). PyPI wheel
  `plotly-7.2.0-py3-none-any.whl` (9,702,562 bytes), SHA-256
  `51ed86a5e71b0abfe4df9679a1da0564f9e7e93d5dc7cb35d433256b2cfce854`
  — verified before install against the PyPI JSON API record.
  Plotly publishes a universal wheel, so the wheel — not the
  sdist — is the pinned artifact. The sdist
  `plotly-7.2.0.tar.gz` (6,699,266 bytes), SHA-256
  `0c8299da0556ba9bf18d157f23982d189b627492a6c3cafba9d010b1b6ccb746`,
  and the codeload tarball of the pinned tag (9,953,469 bytes),
  SHA-256
  `fef9c2b7b64d6f53344553a22433ca2e277d9e4e9311770aaaaba8fac45efc58`,
  are recorded for completeness. The installed package reports
  `plotly.__version__ == '7.2.0'`. The wheel install resolves
  narwhals 2.30.0 and packaging 26.4; the full freeze is recorded
  in `docs/progress/evidence/2026-12-05-050837/plotly-install.json`.
  Plotly requires Python `>=3.10`; the pinned install was built
  with system Python 3.12.3.
- License: **MIT** — the repository's `LICENSE.txt` file is the
  MIT License (Copyright (c) 2016-2026, Plotly Technologies Inc.;
  the PyPI record `license_expression` is `MIT`), verified
  against the `LICENSE.txt` file itself on 2026-12-05. MIT is a
  permissive license. Compatibility verdict for **this
  integration pattern only**: the repository ships no Plotly code;
  the adapter imports the user-installed isolated package lazily,
  and the manifest installs that package from the pinned PyPI
  wheel for local use only, which the license permits. No Plotly
  source, object, or binary is vendored into this repository.
- Distribution channels checked (2026-12-05): PyPI (`plotly`,
  universal wheel plus the sdist, hashes above) is the pinned
  channel. There is no conda channel used, per the isolation
  contract (an isolated venv, not a conda environment).

## Relation to the repository's existing Plotly surfaces

This item does not invent the Plotly integration. The repository
already contains, prior to this item:

- `src/textlayout/integrations/inventory.py`: probe spec id 95,
  `modules=("plotly",)`, kind `python` (no `executables`, no
  `env_var`). No adapter, bridge, or solver surface for Plotly
  existed anywhere in the repository.
- `pyproject.toml` / `uv.lock`: Plotly is declared in **no**
  optional extra and is locked nowhere in `uv.lock` — so the live
  test **skips in CI** (never fails), unlike the Meshio live test,
  which runs in CI from the lockfile. The `viz` extra already
  carries PyVista (`pyvista>=0.43`), not Plotly, and this item
  deliberately does **not** add Plotly to any extra or to the
  lockfile: no single-item precedent exists for adding a new
  lockfile dependency. Re-evaluate if the `viz` extra grows;
  until then the manifest's pip-pinned isolated install is the
  reproducible install, and the live test runs wherever that
  install is present.
- `pyproject.toml` `[tool.mypy.overrides]`: no Plotly entry is
  needed — the adapter imports Plotly only through `importlib`
  (lazy), never statically, so mypy never resolves the optional
  package.

What was missing, and what this item supplies: the source/license
review (this document), the typed `SolverAdapter`, the plugin
manifest, an isolated install actually built from the pinned
wheel, a real headless execution with the source-backed geometric
comparison and the two serialized re-reads, and the
`completed.json` entry. The probe spec is unchanged: `inventory.py`
is not touched by this item. One probe subtlety is recorded, not
hidden: Plotly ships no executable of its own that this probe
uses, so the probe is module-only and its `FOUND` status comes
from the importable `plotly` module alone — and on this machine
the system python3 already ships the Ubuntu dist-package plotly
5.15.0, so the module probe reports `FOUND` even before the
isolated install; what the isolated install provides is the
*pinned* 7.2.0 that the adapter's exact-version gate accepts (the
gate rejects 5.15.0, verified with the system interpreter in
`plotly-probe.json`). On a machine without the system package the
probe would read `MISSING` before install and `FOUND` after.

## Four facts found during this item

**Plotly computes no mesh volume or area itself.** The "plotly
reported" numbers are stdlib mesh math applied to the figure's
own Mesh3d trace arrays (`x` / `y` / `z` / `i` / `j` / `k`). The
verification value is that Plotly accepts the mesh and serializes
it losslessly to two formats, both of which re-parse to the
identical mesh (mesh sha256
`d1ac795830612e3ef1ad8967bc0e2cbeca3a7cab12ef4ad88261241f068d26d4`
for both). This is stated in the adapter docstring and in the
evidence, not hidden behind a "Plotly measured" claim.

**`write_html` defaults the `<div>` id to a random UUID.** The
adapter pins `div_id="PlotlyProbe"`; with the id pinned, both the
JSON and the HTML files are byte-deterministic across runs
(verified by the repeat run: JSON and HTML bytes identical).
Without the pin, repeat HTML bytes would differ while the
embedded figure stayed the same.

**`include_plotlyjs=False` embeds the figure JSON but no
library.** The HTML contains the full figure JSON in the
`Plotly.newPlot(` call and no plotly.js library (and no CDN
`<script>` tag either), so the file renders only where plotly.js
is provided separately. The re-read verifies the embedded JSON
payload, not the rendering; that is recorded as remaining scope.

**The figure JSON round-trip is exact.** Plotly serializes
floats with repr, so the parsed coordinates are the same doubles
and the independent re-read volume and area are exact (observed
errors 0.0). The negative controls are recorded in the run
evidence (`plotly-negative-controls.json`): a truncated JSON file
fails `json.loads`, a garbage JSON file fails `json.loads`, a
truncated HTML file leaves the figure data array unclosed, and a
garbage HTML file has no `Plotly.newPlot(` call — the stdlib
parsers reject all four with `ValueError`, verified by a
subprocess in the smoke harness and by the live test.
