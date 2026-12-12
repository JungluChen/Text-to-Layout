# numpy-stl acceptance work — checklist entry 087

**Document class: MANUAL_DOCUMENTATION.** This page records the source,
licence, and version review plus the executed probe for checklist item
087 (numpy-stl, pillar 9: Interoperability, Standards & Tool Bridges).
It is the `source_license_evidence` named in
`docs/integrations/completed.json`; the executed numbers live in the
evidence bundle under `docs/progress/evidence/2026-12-12-112832/`.

## Pinned source and scope

- Upstream: <https://github.com/WoLpH/numpy-stl> (the catalog
  `source_hint` `WoLpH/numpy-stl` is correct; `numpy-stl/numpy-stl`
  is a 404).
- Licence: BSD-3-Clause (GitHub API `license.spdx_id`, and the PyPI
  `License-Expression` of the pinned release). Copyright holder:
  Rick van Hattem (PyPI author metadata).
- Pinned version: **4.1.4**, the latest release at review time
  (GitHub release `v4.1.4`, published 2026-11-13; the tag points
  directly at commit `3f64e7729d6f9e8ed75f2d789278ab975d80a4bf`).
  There is no pin-vs-latest gap.
- Install artifact: PyPI universal wheel
  `numpy_stl-4.1.4-py3-none-any.whl` (37,660 bytes, sha256
  `b54aa2792ed70a52440c0be0167a4cf6bca67e4d2b5f69de73f796bfaaece640`),
  verified against PyPI metadata and the downloaded file. The sdist
  `numpy_stl-4.1.4.tar.gz` (35,933 bytes, sha256
  `d3985564c49a40e1ab7f07f8f85ee8ef8bef906f762f20cef377f1cdf6895d36`)
  is recorded for completeness.
- Isolated install: pip into `$HOME/.cache/textlayout-numpy-stl/venv`
  (TMPDIR under the same prefix; `/tmp` is a 512M tmpfs), resolving
  numpy 2.5.5 and python-utils 5.0.0. The full freeze is in
  `docs/progress/evidence/2026-12-12-112832/numpy-stl-install.json`.
  No system paths were modified and no numpy-stl code is vendored.
- Attribution: `external_tools/registry.toml` (id `numpy-stl`) and
  the generated `THIRD_PARTY_NOTICES.md`.
- Probe registration: `src/textlayout/integrations/inventory.py`
  `_spec(87, modules=("stl",))` — a python-only probe; doctor
  reports `MISSING` before install and `FOUND` after. The plugin
  manifest is `docs/integrations/plugins/087-numpy-stl.json`.

Scope is one deterministic STL surface: a triangulated
60 x 50 x 10 um box (12 triangles) written as binary
`NumpyStlProbe.stl` (684 bytes = 80-byte header + uint32 count +
12 x 50-byte facets) and ASCII `NumpyStlProbe-ascii.stl`
(1,378 bytes), re-read by numpy-stl itself and by two stdlib-only
parsers, with volume, area, and bounds recomputed by the divergence
theorem and triangle cross products against the analytic truth
(30000.0 um^3 / 8200.0 um^2 / bounds (0, 60, 0, 50, 0, 10)).

## Facts found during this item

1. The `stl` package exposes no `__version__` attribute, so the
   adapter's version gate reads the `numpy-stl` distribution
   metadata of the selected installation (after discovery, so a
   neutralised module cannot report a version from metadata alone).
2. The binary STL header embeds a wall-clock timestamp
   (`numpy-stl (4.1.4) 2026-12-12 03:28:32... NumpyStlProbe.stl`),
   so the binary file's sha256 differs between repeat runs while
   every facet byte and every number is identical. The ASCII file
   is byte-identical across repeats (sha256
   `f9dfe5c1494d1a4fb4522fb4929737cf7b870a79d5b49bea042fcba245653236`).
   Repeat-run equality is therefore judged on the numbers, not on
   the binary digest.
3. STL stores vertices as float32. The probe coordinates are small
   integers, exact in float32, so both formats round-trip with
   error exactly 0.0; that exactness does not generalise to
   arbitrary layout coordinates.
4. `Mesh.areas` is an `(n, 1)` array, and `get_mass_properties()`
   returns `(volume, cog, inertia)`; the adapter uses numpy-stl's
   own volume and per-facet areas as the tool-reported numbers and
   recomputes everything else with stdlib math.

## Adapter

`src/textlayout/solvers/numpy_stl_adapter.py` implements the
`SolverAdapter` protocol (`discover` / `available` / `prepare` /
`execute` / `run` / `parse` / `verify` / `to_evidence`) with lazy
import: importing the adapter never imports `stl`, and the core
works with the plugin absent (`SKIPPED_SOLVER_ABSENT`). Discovery
order is explicit path, `TEXTLAYOUT_NUMPY_STL`, then the importable
`stl` package; the selected installation is the one that executes.

`execute` builds the box with `stl.mesh.Mesh`, calls
`update_normals()`, saves binary and ASCII STL, re-reads both with
`Mesh.from_file`, and independently re-reads both files with strict
stdlib parsers (binary: header/count/size-checked 50-byte facet
records; ASCII: line-structured solid/facet/loop/vertex grammar).
21 gates judge version, volume, area, bounds, and triangle count
for the tool-reported and independently re-read numbers of both
formats, plus tool-vs-reread agreement (1e-9 relative). The run
record (`numpy_stl_run.json`) carries every triangle, so
`assess_numpy_stl_run` recomputes all gates from the recorded
geometry and rejects a tampered flag, number, or triangle.
`verify` additionally re-parses the retained STL files and checks
their sha256/byte counts against the claimed quantities, so a
deleted or replaced artifact cannot mint `PHYSICS_VERIFIED`
through the shared `QuantityEvidence` contract.

## Executed evidence (2026-12-12, Linux x86_64, Python 3.12.3)

Evidence bundle: `docs/progress/evidence/2026-12-12-112832/`
(canonical + repeat run records, both STL files, smoke input,
install record, reference comparison, platform record, negative
controls, and the independent `numpy-stl-verify.py` re-reader).

- numpy-stl-reported binary volume 30000.0 um^3, area 8200.0 um^2;
  ASCII volume 30000.0 um^3, area 8200.0 um^2; independent stdlib
  re-reads identical; **all 8 relative errors exactly 0.0**;
  bounds exact; 12 triangles; all 21 gates pass.
- Binary STL 684 bytes, sha256
  `eecf6137375069f9ea3bbf34f6d3cef1b1cb28e5b9f98162ca80785f4b42d7db`
  (canonical run; the header timestamp makes this digest
  run-specific — see fact 2). ASCII STL 1,378 bytes, sha256
  `f9dfe5c1494d1a4fb4522fb4929737cf7b870a79d5b49bea042fcba245653236`.
- Repeat run reproduces every number exactly (run records differ
  only in runtime and the binary header digest); ASCII bytes
  identical.
- Runtime 0.065 s canonical (adapter execute), peak RSS 44.61 MB
  for the harness process.
- Six negative controls rejected: truncated binary STL, ASCII fed
  to the binary parser, binary fed to the ASCII parser, tampered
  gate flag, tampered recorded volume, tampered recorded triangle.
- Independent re-read (`numpy-stl-verify.py`, stdlib only, no
  textlayout imports): all checks pass.

Platforms actually run: Linux (Ubuntu 24.04.5 LTS, x86_64) only.
macOS and Windows adapter execution is in `remaining_scope`, not
claimed. numpy-stl is not a project extra, so the live test skips
in CI and runs wherever the pinned isolated install is present
(`TEXTLAYOUT_NUMPY_STL` pointing at its site-packages); the
deterministic tests (fake `stl` module, parsers, tamper controls,
retained evidence) run everywhere.

## Remaining scope

- Geometries other than the one triangulated box (curved surfaces,
  non-manifold or open meshes, larger facet counts).
- STL attribute bytes and colour extensions (VisCAM / SolidView),
  and `Mesh.from_file` on third-party STL files.
- Coordinates that are not exact in float32 (the binary format's
  precision limit on real layout geometry).
- Mesh repair, normal recomputation quality, and the
  `stl.mesh.Mesh` mass-properties centre-of-gravity / inertia
  outputs beyond the volume used here.
- macOS and Windows adapter execution.
- A CI job that installs numpy-stl from the manifest.
