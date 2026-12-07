# ezdxf acceptance work — checklist entry 086

Document class: MANUAL_DOCUMENTATION.

**Scoped adapter accepted for the DXF round-trip probe only.**
The supported operation is a run of the pinned ezdxf 1.4.5
writing two small deterministic DXF files — one 60 x 50 um
rectangle on layer `metal` (area 3000 um^2) and one L-shaped
hexagon on layer `gap` (area 1200 um^2), total 4200 um^2 —
first as DXF R2010 with `$INSUNITS` 13 (micrometres), then
again with `$INSUNITS` 4 (millimetres, coordinates scaled by
0.001), each re-opened with a fresh `ezdxf.readfile` and
independently re-read with the hand-rolled stdlib DXF parser,
and compared against the predeclared vertices and the
shoelace areas recomputed from first principles. No arcs,
no splines, no blocks, no text, no circles, no 3-D entities,
no DXF version other than R2010, no `draw` add-ons, and no
full-toolkit claim is covered.

## Delta over the existing DXF interchange (PR #107)

DXF interchange already exists in main
(`src/textlayout/interchange/dxf.py`,
`docs/commercial-format-interchange.md`): a hand-written,
stdlib-only ASCII DXF R2000 subset that writes and reads
closed straight-segment `LWPOLYLINE`/`POLYLINE` polygons
and rejects everything else. It does **not** import ezdxf —
no `ezdxf` import exists anywhere in `src/` before this
item — so the claim that ezdxf was already the DXF
reader/writer is wrong; the hand-rolled subset is the
existing work, and this item does not duplicate it.

What #086 adds, and only this:

- A typed adapter (`src/textlayout/solvers/ezdxf_adapter.py`)
  satisfying `SolverAdapter`, driving the real ezdxf library
  with lazy import; the core works when ezdxf is absent
  (`SKIPPED_SOLVER_ABSENT`).
- A pinned, hash-verified, isolated install of ezdxf 1.4.5
  (`$HOME/.cache/textlayout-ezdxf`) with the manifest at
  `docs/integrations/plugins/086-ezdxf.json`; the doctor
  probe `_spec(86, modules=("ezdxf",))` was already present
  and is unchanged by this item — it reports `MISSING`
  before the install and `FOUND` (ezdxf 1.4.5, with path and
  version) after it.
- A cross-validated round trip: ezdxf writes, ezdxf re-reads,
  **and** the independent hand-rolled parser re-reads the
  same files; the two readers must agree. This cross-checks
  the ezdxf writer against the parser and the parser against
  a real CAD library's output.
- Unit coverage the hand-rolled writer never exercises: the
  millimetre file proves the mm -> um conversion path
  (gate 1e-9 um; observed worst error 0.0 um).
- Honest non-determinism: ezdxf writes two random GUID
  header lines and two version timestamp lines, so a repeat
  run reproduces every number exactly while the file sha256
  differs; the repeat gate judges the numbers, and the file
  diff is classified line by line (see the evidence).

## Pinned source and scope

Upstream is the GitHub project `mozman/ezdxf` — the catalog
`source_hint` (`mozman/ezdxf`) is confirmed correct. ezdxf is
the Python package for creating and manipulating DXF
drawings, an independent upstream project in its own right —
not a wrapper around any other item in this catalog. It is
the DXF interchange counterpart of the hand-rolled subset:
layout geometry leaves the pipeline as DXF for mechanical/CAD
flows, and this adapter drives ezdxf itself — an
`ezdxf.new("R2010")` write of the two polygons and a fresh
`ezdxf.readfile` re-read, plus the independent parser
re-read. ezdxf's own documentation lists creating and
manipulating DXF drawings as its core capability; this probe
exercises one write, two independent re-reads, and the
comparison.

- Canonical upstream: `https://github.com/mozman/ezdxf`
- Version: `1.4.5` (GitHub tag `v1.4.5`; the tag points
  directly at commit
  `84ae31976940f99e6d5f4d3b2e9131da02b574fe`). 1.4.5 is the
  latest stable release at review time (PyPI latest,
  2026-12-07; a `v1.4.6b0` beta tag exists but is not a
  stable release, so there is no pin-vs-latest-stable gap).
  PyPI wheel
  `ezdxf-1.4.5-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.manylinux_2_28_x86_64.whl`
  (6,190,473 bytes), SHA-256
  `0b2b1bd330a4919433434585a363dc981e0d62833f3bde3582b40bedc0b31425`
  — verified before install against the PyPI JSON API record.
  ezdxf publishes per-version wheels, so the wheel — not the
  sdist — is the pinned artifact. The sdist
  `ezdxf-1.4.5.tar.gz` (1,875,857 bytes), SHA-256
  `a6c3bbc1a65ce764d97c5beafe6ae693d8ed14c6cdae366b50e1974a79d4a00a`,
  and the codeload tarball of the pinned tag (45,258,876
  bytes), SHA-256
  `c6bf3606dbcd99511047008a671f9889a6335cc664267c88637bc06ec113ecf1`,
  are recorded for completeness. The installed package reports
  its version as `1.4.5` through its own `__version__`
  attribute, cross-checked against distribution metadata
  belonging to the same installation. The wheel install
  resolves NumPy 2.5.5, fonttools 4.69.1, pyparsing 3.3.3,
  and typing_extensions 4.16.0; the full freeze is recorded in
  `docs/progress/evidence/2026-12-07-214508/ezdxf-install.json`.
  ezdxf requires Python `>=3.10`; the pinned install was built
  with system Python 3.12.3.
- License: **MIT** — the repository's `LICENSE` file is the
  MIT License (Copyright (c) 2020 Manfred Moitzi; the GitHub
  license field reports MIT), verified against the `LICENSE`
  file itself on 2026-12-07. MIT is a permissive license.
  Compatibility verdict for **this integration pattern only**:
  the repository ships no ezdxf code; the adapter imports the
  user-installed isolated package lazily, and the manifest
  installs that package from the pinned PyPI wheel for local
  use only. No ezdxf code is vendored anywhere.

## Isolated install

The pinned wheel, hash-verified, was installed into an
isolated Python 3.12 venv (`$HOME/.cache/textlayout-ezdxf`;
NumPy 2.5.5, fonttools 4.69.1, pyparsing 3.3.3,
typing_extensions 4.16.0 resolved by pip; the repository
editable was additionally installed into the same venv for
the smoke run only). The install transcript is
`docs/progress/evidence/2026-12-07-214508/ezdxf-build.log`
and the freeze is
`docs/progress/evidence/2026-12-07-214508/ezdxf-install.json`.
`textlayout doctor` reports the probe `MISSING` before the
install and `FOUND` (ezdxf 1.4.5, with path and version)
after it; the probe spec is `src/textlayout/integrations
/inventory.py` `_spec(86, modules=("ezdxf",))`, already
present before this item and unchanged by it.

## Execution and comparison

The adapter (`src/textlayout/solvers/ezdxf_adapter.py`)
prepares the fixed smoke-case input, writes both probe files
(`ezdxf_probe.dxf`, 36106 bytes, sha256
`c3802fd4ddd0282c9894838f1ab877026a7fb423a8b96e625035525b91444d6b`; `ezdxf_probe_mm.dxf`, 36097 bytes,
sha256 `f433cdf1eaa449b5d3b42414516b7ae93bf76a3ca942d18f08a4c6df0c65f4e0`), re-opens them with a fresh
`ezdxf.readfile`, re-reads them with the hand-rolled parser,
and compares the re-read numbers against the predeclared
geometry: the micrometre vertices equal the predeclared
polygons bit-for-bit, the millimetre vertices convert back
to micrometres with worst absolute error 0.0 um
(gate 1e-9 um), the shoelace areas are 3000.0 and 1200.0
um^2 (total 4200.0 um^2, gate 1e-9 um^2, observed worst
error 0.0 um^2), both files are DXF R2010
(`AC1024`) with `$INSUNITS` 13 and 4, and both readers agree
on both files. All 7 gates pass. The repeat run reproduces
every number exactly; the repeat file sha256 differs
(`2b2326772d22b930aa76678446c3acbd2aa2eb51d22ded0764624bff3b26e193`) because ezdxf writes non-deterministic
header content — the canonical-vs-repeat diff is exactly
6 differing lines (2 GUID, 2 `$TDCREATE`/`$TDUPDATE` timestamps,
2 version timestamps; see `ezdxf-reference-comparison.json`).
Runtime 92.61 s canonical, peak RSS 75.18 MB. The reference
comparison
(`docs/progress/evidence/2026-12-07-214508/
ezdxf-reference-comparison.json`) is regenerated by the
committed `ezdxf-verify.py`, which re-opens the retained
probe files with ezdxf and with its own inline stdlib
parser and re-judges the retained run record. Seven
tampered-run negative controls (wrong schema, wrong area,
wrong vertices, wrong millimetre conversion, short file
hash, missing field, truncated JSON) are all rejected by
the strict run-record assessment; the record's own
`all_gates_pass` flag is never trusted — the gates are
recomputed. Evidence: `docs/progress/evidence/
2026-12-07-214508/` (`ezdxf_run.json`, `ezdxf_probe.dxf`,
`ezdxf_probe_mm.dxf`, `ezdxf_smoke_input.json`,
`repeat-ezdxf_run.json`, `repeat-ezdxf_probe.dxf`,
`ezdxf-install.json`, `ezdxf-platform-run.json`,
`ezdxf-reference-comparison.json`,
`ezdxf-negative-controls.json`, `ezdxf-verify.py`,
`ezdxf-build.log`).

## Remaining scope

- Arcs, splines, blocks, text, circles, and 3-D entities.
- DXF versions other than R2010.
- The `draw` add-ons (matplotlib/PyMuPDF backends) and any
  GUI or viewer surface.
- Geometries other than the one fixed two-polygon probe.
- macOS and Windows adapter execution: only the deterministic
  fake-module tests run there -- the live tests skip in CI on
  every platform because the test job runs `uv sync --dev`
  with no optional extras, so the pinned ezdxf is absent;
  live execution evidence covers Linux only (isolated venv).
- A CI job that installs ezdxf from the manifest (the live
  tests skip in CI because the test job installs no extras).
