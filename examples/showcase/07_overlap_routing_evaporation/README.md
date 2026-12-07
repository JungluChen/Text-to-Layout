# Overlap routing under evaporation-only premises (P6 variant)

Process-gallery entry `07_overlap_routing_evaporation` — profile **P6** (`gallery_p6_overlap_junction`).

## Premise

- Evaporation only (P6 overlap-junction process, Bal et al. 2024): 200 nm Al, lift-off, no etching step for the junction.
- Layer-to-layer overlay error 5 um — coarser than P6's own 0.5-1.0 um range. This entry is a P6 *variant* with an explicit premise override; the M1/M2 separation in the DRC PDK is overridden to 5 um to match.
- Junction 20 um survives the overlay error on both sides (20 >= 2 x 5).
- M2 never crosses the M1 island step: evaporation over the 200 nm edge at step/film = 1.0 is marginal (rule F1), so the strategy routes around it with 7 um clearance (>= 5 um overlay).

## Parameters

- `cell_kind`: `overlap_routing`
- `junction_size_um`: `20.0`
- `overlay_error_um`: `5.0`
- `avoidance_clearance_um`: `7.0`
- `lead_width_um`: `10.0`
- `pad_size_um`: `150.0`
- `segment_length_um`: `200.0`
- `junction_gap_um`: `2.0`

## Trade-offs

- The avoidance routing costs area: the M2 lead detours 7 um around the island instead of crossing it, and the 150 um pads dominate the cell.
- A 20 um junction is huge for a qubit (Ic spread and capacitance scale with area); this is a process-demonstration cell, not a qubit design.
- The 5 um overlay premise is pessimistic for a modern stepper but honest for a contact aligner; tightening it is exactly what entry 08 shows.

## What fails if a premise is violated

- Overlay error > 7 um closes the avoidance clearance and the M2 route can land on the M1 island edge (step coverage failure, F1).
- Overlay error > 10 um eats the junction from both sides (junction < 2 x overlay) and the overlap area — hence Ic — is undefined.
- Film thinner than the 200 nm step (step/film > 1) opens the M2 lead wherever it does cross a step.

## Artifacts

- GDS: [`output.gds`](output.gds), SVG: [`output.svg`](output.svg)
- Layout: [`layout.json`](layout.json), verification: [`verification.json`](verification.json)
- DRC + premise checks: [`drc_report.json`](drc_report.json)
- Simulation (analytical only): [`simulation.json`](simulation.json)
- Evidence: [`evidence/canonical.json`](evidence/canonical.json)

<!-- BEGIN GENERATED: evidence-status -->

## Evidence status

<!-- Generated from evidence/canonical.json. Do not edit by hand. -->

- **Scientific validation level:** `ANALYTICAL_ONLY`
- **Target tolerance passed:** `None`
- **Confidence:** `ANALYTICAL`
- Evidence id: `56dfa97b4f849136631dcf7fc4e1f917`
- Analysis scope: `overlap_routing_cell`
- Extracted geometry: **none** — no value was extracted from this run

- **Fabrication readiness:** `NOT_FABRICATION_READY` — no DRC/LVS signoff has been performed for this showcase.
<!-- END GENERATED: evidence-status -->
