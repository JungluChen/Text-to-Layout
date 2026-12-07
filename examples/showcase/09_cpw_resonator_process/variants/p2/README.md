# Variant p2 — 09_cpw_resonator_process

Same cell as [`..`](../README.md) under profile **gallery_p2_manhattan_ebeam**.

- Same PEC length (4918.5 um) at 2 um centre / 2 um gap under P2. The transverse footprint shrinks ~5x; the PEC frequency estimate is unchanged by construction, and the kinetic-inductance caveat grows (narrow lines). See the entry README.

## Parameters

- `center_width_um`: `2.0`
- `gap_um`: `2.0`
- `length_um`: `4918.5`
- `ground_width_um`: `50.0`
- `coupling_gap_um`: `2.0`
- `feedline_length_um`: `500.0`
- `short_width_um`: `2.0`

- DRC against the gallery_p2_manhattan_ebeam PDK: `passed` (see `drc_report.json`).
- No separate simulation or canonical evidence: this is a supporting artifact of the parent entry, not a separate showcase. The parent entry's `ANALYTICAL_ONLY` verdict covers it.
- **Fabrication readiness:** `NOT_FABRICATION_READY` — the PDK is illustrative; no foundry signoff.
