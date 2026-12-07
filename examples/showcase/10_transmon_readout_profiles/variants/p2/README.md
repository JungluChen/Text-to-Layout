# Variant p2 — 10_transmon_readout_profiles

Same cell as [`..`](../README.md) under profile **gallery_p2_manhattan_ebeam**.

- Same cell under P2: traces 2 um, junction gap 1 um, resonator 2/2 um, coupling gap 2 um. The junction placeholder is drawn at 0.5 um wide (P2 JJ min width 0.316 um), so the P1 premise exception disappears (0.5 um >= 2 x 0.05 um overlay).

## Parameters

- `cell_kind`: `transmon_readout`
- `junction_size_um`: `0.5`
- `pad_width_um`: `200.0`
- `pad_height_um`: `100.0`
- `loop_width_um`: `20.0`
- `loop_height_um`: `20.0`
- `trace_width_um`: `2.0`
- `junction_gap_um`: `1.0`
- `resonator_width_um`: `2.0`
- `resonator_gap_um`: `2.0`
- `resonator_length_um`: `4918.5`
- `coupling_gap_um`: `2.0`
- `ground_width_um`: `50.0`
- `feedline_length_um`: `500.0`

- DRC against the gallery_p2_manhattan_ebeam PDK: `passed` (see `drc_report.json`).
- No separate simulation or canonical evidence: this is a supporting artifact of the parent entry, not a separate showcase. The parent entry's `ANALYTICAL_ONLY` verdict covers it.
- **Fabrication readiness:** `NOT_FABRICATION_READY` — the PDK is illustrative; no foundry signoff.
