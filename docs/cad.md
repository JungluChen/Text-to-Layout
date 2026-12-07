# CAD editing and DRC

Drawn layouts for Text-to-Layout: a desktop editing document
(`src/textlayout/cad/`) with layers, primitives, undo/redo, snap and
measure, plus DRC-style checks against the process profiles P1–P6.

## Honesty state

A CAD document is **Draft** until `CadDocument.verify(profile)` runs the
DRC checks and passes with no edits since. Any edit — add, move, resize,
delete, port, layer change — returns it to **Draft**. A document loaded
from disk is always **Draft** until re-verified in the session: the file
cannot prove the DRC run that produced its stored state. This follows the
honesty states in `Design.md` (Draft / Prepared / Running / Executed /
Failed): a drawn layout is Draft until verified.

## Layers and shapes

- Layers have visibility and locking. Hidden layers are excluded from
  export; locked layers refuse edits.
- Snap grid: `grid_um` (default 1 µm). Polygon vertices snap on add;
  primitive parameters are stored exactly.
- Primitives (`CadShape.kind`):
  - `rect` — axis-aligned rectangle (`x0, y0, x1, y1`).
  - `polygon` — explicit vertex list (via `add_polygon()`).
  - `circle` — centre + radius, stored exactly, tessellated to 64
    segments only on export, so round trips never degrade it.
  - `cpw` — centre strip + two ground planes (`x0, x1, cy, w, gap,
    ground`).
  - `transmon` — two capacitor pads + a Josephson-junction rectangle
    (`cx, cy, pad_w, pad_h, gap, jj_w, jj_h`); the junction is drawn on
    the technology's junction layer `JJ` (GENERIC_2METAL, gds_layer 3)
    so DRC and mesh refinement can treat it separately — and so GDS
    export, which rejects unknown layers, can write it.
- Undo/redo is snapshot-based over the immutable shape list; `can_undo` /
  `can_redo` report availability.
- Measure: `measure_distance()` (Euclidean, µm) and `measure_shape()`
  (bounding-box width/height/area).
- Export: `to_geometry()` lowers the document to the deterministic
  Geometry IR — the only route from a drawing to the rest of the
  pipeline. `cad export` writes Geometry JSON or GDSII (via
  `GdsExporter` + `GENERIC_2METAL`).

## Process profiles and DRC

Profiles P1–P6 and forbidden combinations F1–F14 come from the
process-profiles research survey (`process-profiles-research.md`,
2026-12-07, 28 sources). Values are **typical published/lab values, not
universal constants**; each profile records its source section and a
confidence flag (`well-established` / `typical` / `rough`).

| Profile | Min feature | Min spacing | Note |
| --- | --- | --- | --- |
| P1 University optical evaporation lab | 2.0 µm | 2.0 µm | Baseline teaching profile |
| P2 E-beam Manhattan junction lab | 1.0 µm | 1.0 µm | Wafer-scale uniformity |
| P3 Sputtered Nb etch fab | 1.0 µm | 0.8 µm | SIMIT Nb04 layer table |
| P4 Ta-on-sapphire high-coherence lab | 1.0 µm | 1.0 µm | Place et al. route |
| P5 Ta-on-silicon wafer-scale lab | 1.0 µm | 1.0 µm | Record, not typical |
| P6 Overlap-junction minimal-infrastructure lab | 1.0 µm | 1.0 µm | Photolithography only |

`run_drc(geometry, profile, context)` checks, per profile:

- `min_feature` (error): narrowest local width of each polygon
  (vertex-to-non-adjacent-edge distance; exact for axis-aligned
  rectangles, a labelled approximation otherwise).
- `min_clearance` (error): exact edge-to-edge clearance between
  same-layer polygons.
- `lift_off_resist_ratio` (error, F2): sputtering + lift-off with
  resist < 3× film thickness.
- `wet_etch_min_feature` (error, F3): wet etch with a feature <
  ~2× film thickness.
- `dicing_keepout` (warning, F13): geometry within the profile's
  100 µm edge keep-out of the chip bounds.

Checks whose inputs were not supplied are listed in the report's
`skipped` field — never assumed. Warnings do not fail a document.

These are **DRC-style** checks, not a foundry signoff and not a KLayout
run. KLayout DRC remains a separate, external-tool step
(`docs/klayout_drc.md`).

## Licensing

KLayout is GPL-3.0 and is used only as an external tool (CLI/API, the
existing `klayout-signoff` pattern), never vendored. CAD geometry is
produced with the pure-Python Geometry IR and MIT/BSD geometry
(gdsfactory/gdspy). Every upstream tool used is attributed in
`THIRD_PARTY_NOTICES.md` (see `external_tools/registry.toml`).

## Commands

```bash
textlayout cad new my-chip --out doc.json --grid-um 1.0 --layer M2
textlayout cad drc doc.json --profile P1 --json
textlayout cad drc doc.json --profile P3 --patterning wet-etch --film-thickness-um 0.2
textlayout cad drc doc.json --profile P1 --chip-bounds-um 0 0 5000 5000
textlayout cad export doc.json --out layout.json --format json
textlayout cad export doc.json --out layout.gds --format gds
```

Exit codes: `cad drc` exits 0 on pass, 1 on DRC failure, 2 on invalid
input; `cad export` exits 1 when the export itself fails (e.g. a layer
missing from the technology).

`cad export` verifies the document against an explicit profile
(`--profile`, default P1) **before writing anything** and refuses to
write when verification fails (exit 1, `DrcFailed`, no file) — the
repo invariant "failed verification never exports" (AGENTS.md §3).
Loading a document always resets it to Draft, so a stored verdict
cannot authorise an export; run `cad drc` with the process context
(deposition/patterning/film thickness) when F2/F3/F13 inputs matter,
because export verification uses the default context and those checks
are skipped rather than assumed.

## Desktop panel

The workbench's **CAD** tab (`src/textlayout/app/cad_panel.py`) is a
`QGraphicsView` canvas over the same `CadDocument`: Select / Rect /
Polygon / Circle / CPW / Transmon tools, snap-to-grid, drag-to-move,
object table, undo/redo, measure, DRC profile selector + Run DRC, Save
and Export GDS. The state pill shows Draft / Verified(profile) exactly
as the CLI reports it. Export GDS verifies against the selected
profile first and refuses to write on failure, same as the CLI.
