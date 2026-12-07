# Same overlap routing under the e-beam profile (P2)

Process-gallery entry `08_junction_ebeam_variant` — profile **P2** (`gallery_p2_manhattan_ebeam`).

## Premise

- E-beam lithography (P2 Manhattan process): overlay 0.02-0.05 um, min feature 1.0 um, junction 0.1-0.5 um^2.
- Same cell kind and same routing strategy as entry 07; only the premise changed. The junction shrinks 40x (20 -> 0.5 um) and the avoidance clearance 14x (7 -> 0.5 um).
- The M1 island stays 1.0 um — the P2 optical min feature. Only the JJ square is e-beam scale (0.5 um side, 0.25 um^2, inside the P2 junction range). A 0.2 um junction would sit below the junction-area floor (0.04 um^2 < 0.1 um^2).
- The 0.5 um avoidance clearance is kept from the nearest M1 edge — here the 2 um lead, which is wider than the 1.0 um island, so the M2 approach sits 1.0 um from the island edge.
- Pads stay 150 um: bond pads are set by the packaging premise, not the lithography profile, so they do not shrink.

## Parameters

- `cell_kind`: `overlap_routing`
- `junction_size_um`: `0.5`
- `overlay_error_um`: `0.05`
- `avoidance_clearance_um`: `0.5`
- `lead_width_um`: `2.0`
- `pad_size_um`: `150.0`
- `segment_length_um`: `200.0`
- `junction_gap_um`: `1.0`

## Trade-offs

- E-beam is slow and expensive per wafer; the fine premise buys density, not throughput.
- The 0.05 um overlay leaves 0.4 um of junction-survival slack (0.5 - 2 x 0.05). The floor here is the P2 junction-area range, not the overlay: a smaller junction needs a different profile, not just a better aligner.
- Lead width 2 um is 2x the P2 min feature: comfortable, but a 1 um lead would be at the profile limit.

## What fails if a premise is violated

- Overlay error > 0.25 um eats the 0.5 um junction from both sides.
- Overlay error > 0.5 um closes the avoidance clearance.
- Dose drift that grows the junction past 0.5 um^2 leaves the P2 junction range (see the dose-matrix test structure in docs/process-gallery.md).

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
- Evidence id: `da54b622497cfc791f58fffd8f812abb`
- Analysis scope: `overlap_routing_cell`
- Extracted geometry: **none** — no value was extracted from this run

- **Fabrication readiness:** `NOT_FABRICATION_READY` — no DRC/LVS signoff has been performed for this showcase.
<!-- END GENERATED: evidence-status -->
