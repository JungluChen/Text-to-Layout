# VisPy acceptance work — checklist entry 094

**Document class: MANUAL_DOCUMENTATION.** This page records the source,
licence, and version review plus the executed probe for checklist item
094 (VisPy, pillar 10: 3D Visualization, Diagnostics & Workflow
Auditing). It is the `source_license_evidence` named in
`docs/integrations/completed.json`; the executed numbers live in the
evidence bundle under `docs/progress/evidence/2026-12-12-203919/`.

## Pinned source and scope

- Upstream: <https://github.com/vispy/vispy> (the catalog
  `source_hint` `vispy/vispy` is correct).
- Licence: BSD-3-Clause. The GitHub API licence field reports
  `NOASSERTION`, but `LICENSE.txt` at the pinned tag is the BSD
  3-Clause text ("Copyright (c) 2013-2026, Vispy Development Team")
  and the PyPI `License-Expression` of the pinned release is
  `BSD-3-Clause`.
- Pinned version: **0.17.0**, the latest release at review time
  (GitHub release `v0.17.0`, published 2026-09-08; the tag points
  directly at commit `117b054598f4758b598f4b8f48feea48c11fe7b0`).
  There is no pin-vs-latest gap.
- Install artifact: PyPI wheel
  `vispy-0.17.0-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl`
  (2,670,947 bytes, sha256
  `9e8d65572d164a8ab690815feee9f7b6848fe5a3ce761a9082ad0580c398ff3f`),
  verified against PyPI metadata and the downloaded file before
  install. The sdist `vispy-0.17.0.tar.gz` (5,527,987 bytes, sha256
  `20c2b51c3fc6f2700a648ede8560376dabdc5d258184cef8f6a34b3b4c80e46f`)
  is recorded for completeness.
- Isolated install: pip into `$HOME/.cache/textlayout-vispy/venv`
  (TMPDIR under the same prefix), resolving numpy 2.5.5,
  freetype-py 2.5.1, hsluv 5.0.5, and kiwisolver 1.5.1. The full
  freeze is in
  `docs/progress/evidence/2026-12-12-203919/vispy-install.json`.
  No system paths were modified and no VisPy code is vendored.
- Attribution: `external_tools/registry.toml` (id `vispy`) and
  `THIRD_PARTY_NOTICES.md`.
- Probe registration: `src/textlayout/integrations/inventory.py`
  `_spec(94, modules=("vispy",))` — a python-only probe; doctor
  reports `MISSING` before install and `FOUND` after (both recorded
  in the install evidence). The plugin manifest is
  `docs/integrations/plugins/094-vispy.json`.

Scope is one deterministic headless surface: `create_box` builds a
60 x 50 x 10 um box, `create_sphere` builds a latitude-method sphere
of radius 10 um (20 rows x 40 cols), and `MatrixTransform` maps three
fixed points through a scale-then-translate scene transform. Every
number is recomputed from the recorded vertices and faces with stdlib
math against the analytic truth (box area 8200.0 um^2; sphere area
`4*pi*10^2` um^2 and volume `4/3*pi*10^3` um^3). **No canvas is
created, no OpenGL context is opened, and nothing is rendered** —
the evidence machine has no `DISPLAY`, and rendering is explicitly
not claimed.

## Facts found during this item

1. `create_box(width=60, height=50, depth=10)` maps width to x,
   depth to y, and height to z, centred on the origin: bounds
   x (-30, 30), y (-5, 5), z (-25, 25). It returns a structured
   vertex array (`position` / `texcoord` / `normal` / `color`
   fields, 24 vertices), 12 faces, and 24 outline edges; the
   normals are exactly axis-aligned unit vectors.
2. `create_sphere` returns a `MeshData`, not a tuple. The latitude
   sphere's vertices lie on the radius-10 sphere to
   4.27e-8 relative (float32 storage), while the faceted area
   (1250.3156673190447 um^2) sits -0.503% below the analytic
   1256.6370614359173 um^2 and the faceted volume
   (4150.161779693685 um^3) sits -0.922% below the analytic
   4188.790204786391 um^3 — the expected chord-inside-the-sphere
   discretisation bias, gated by sign and magnitude (1% / 2%).
3. `MatrixTransform.scale((2, 3, 4))` then
   `translate((1, 2, 3))` maps p to `(2, 3, 4) * p + (1, 2, 3)`
   exactly for the three probe points, with no display involved:
   the scene-graph transform computation is pure CPU work.

## Adapter

`src/textlayout/solvers/vispy_adapter.py` implements the
`SolverAdapter` protocol (`discover` / `available` / `prepare` /
`execute` / `run` / `parse` / `verify` / `to_evidence`) with lazy
import: importing the adapter never imports `vispy`, and the core
works with the plugin absent (`SKIPPED_SOLVER_ABSENT`). Discovery
order is explicit path, `TEXTLAYOUT_VISPY`, then the importable
`vispy` package; the selected installation is the one that executes.

`execute` builds the box and sphere with `vispy.geometry`, maps the
transform points with `vispy.visuals.transforms.MatrixTransform`,
and records every vertex, face, normal, outline edge, and mapped
point in `vispy_run.json`. 14 gates judge version, box area/bounds/
counts/normals, sphere area/volume signed errors, bounds, counts,
vertex radii, and transform points. `assess_vispy_run` recomputes
all gates from the recorded geometry and rejects a tampered flag,
number, vertex, or mapped point. `verify` additionally checks the
retained run record's sha256/byte count against the claimed
quantities, so a deleted or replaced record cannot mint
`PHYSICS_VERIFIED` through the shared `QuantityEvidence` contract.

## Executed evidence (2026-12-12, Linux x86_64, Python 3.12.3)

Evidence bundle: `docs/progress/evidence/2026-12-12-203919/`
(canonical + repeat run records, smoke input, install record,
reference comparison, platform record, negative controls, and the
independent stdlib-only `vispy-verify.py` re-reader).

- Box area 8200.0 um^2, relative error exactly 0.0; bounds exact;
  24 vertices, 12 faces, 24 outline edges; normals axis-aligned
  unit vectors.
- Sphere area 1250.3156673190447 um^2, signed relative error
  -0.005030405604661503 (-0.503%) vs analytic `4*pi*10^2`;
  volume 4150.161779693685 um^3, signed relative error
  -0.00922185719603863 (-0.922%) vs analytic `4/3*pi*10^3`;
  bounds exact (+/-10 on every axis); 762 vertices, 1520 faces;
  max relative vertex-radius error 4.27e-8.
- Transform mapped points exact (max abs error 0.0).
- All 14 gates pass. Repeat run reproduces every number exactly
  (run records differ only in runtime).
- Runtime 0.195 s canonical (adapter execute, including first
  import), 0.007 s repeat; peak RSS 62.32 MB for the harness
  process.
- Eight negative controls rejected: wrong schema, tampered gate
  flag, tampered sphere area, NaN sphere area, tampered box
  vertex, tampered transform point, wrong version, truncated JSON.
- Independent re-read (`vispy-verify.py`, stdlib only, no
  textlayout or vispy imports): all checks pass.
- Doctor probe: `MISSING` before install, `FOUND` after.

Platforms actually run: Linux (Ubuntu 24.04.5 LTS, x86_64) only,
headless (no `DISPLAY`). macOS and Windows adapter execution is in
`remaining_scope`, not claimed. VisPy is not a project extra, so
the live test skips in CI and runs wherever the pinned isolated
install is present (`TEXTLAYOUT_VISPY` pointing at its
site-packages); the deterministic tests (fake `vispy` module,
geometry math, tamper controls, retained evidence) run everywhere.

## Remaining scope

- Canvas creation, OpenGL rendering, screenshots, and any
  interactive viewer behaviour (headless geometry only here).
- Visuals other than the box/sphere geometry builders and
  `MatrixTransform` (scene graph, cameras, colour, text, plotting).
- Sphere methods other than latitude (`ico`), other row/col
  counts, and geometries other than the one box and one sphere.
- macOS and Windows adapter execution.
- A CI job that installs VisPy from the manifest.
