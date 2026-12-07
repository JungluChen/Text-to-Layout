# Layout Report - GalleryCell

- Verification: **PASS**
- Technology: `gallery_p2_manhattan_ebeam`
- Bounding box: `152.5000 um x 700.5000 um`
- Polygons: `7`
- Ports: `3`

## Target and analytical model

- Model: Process-premise checks + conformal-mapping CPW readout (analytical only)
- Target `junction_size_um`: `0.5`
- Target `overlay_error_um`: `0.05`
- Estimate `substrate_eps_r`: `11.9`
- Estimate `junction_survival_margin_um`: `0.4`
- Estimate `avoidance_margin_um`: `0.45`
- Estimate `m1_m2_min_separation_um`: `0.5`

## Verification

- `PASS` component_generated
- `PASS` positive_dimensions
- `PASS` minimum_width
- `PASS` minimum_gap
- `PASS` layer_exists
- `PASS` bounding_box
- `PASS` ports_exist
- `PASS` geometry_min_spacing
- `PASS` research_evidence
- `PASS` simulation_workflow_documented
- `PASS` gdsfactory_component_sanity
- `PASS` output_gds_exists
- `PASS` output_svg_exists
- `PASS` output_json_exists
- `PASS` output_png_exists
- `PASS` output_layout_dsl_exists
- `PASS` output_verification_exists
- `PASS` output_evidence_exists
- `PASS` output_analytical_estimate_exists
- `PASS` output_simulation_plan_exists
- `PASS` output_report_exists
- `PASS` klayout_gds_readback

## Artifacts

- `gds`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/08_junction_ebeam_variant/output.gds`
- `svg`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/08_junction_ebeam_variant/output.svg`
- `json`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/08_junction_ebeam_variant/output.json`
- `png`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/08_junction_ebeam_variant/output.png`
- `layout_dsl`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/08_junction_ebeam_variant/output.layout.json`
- `verification`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/08_junction_ebeam_variant/output.verification.json`
- `evidence`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/08_junction_ebeam_variant/output.evidence.md`
- `analytical_estimate`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/08_junction_ebeam_variant/output.analytical_estimate.md`
- `simulation_plan`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/08_junction_ebeam_variant/output.simulation_plan.md`
- `report`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/08_junction_ebeam_variant/output.report.md`

## Simulation status

No EM solver was executed by this workflow. The analytical estimate is a design starting point only.

## Limitations

- All estimates are analytical. No EM solver validates a gallery cell in this PR; the Palace/Göppl comparison in docs/process-gallery.md is a separate, explicitly labelled run.
- The quarter-wave frequency uses the PEC length and the single-layer conformal-mapping eps_eff. Kinetic inductance (theory ch.16: Al/Nb/Ta wide-line alpha_k ~0.02-0.07, f0 -1% to -4%) is not applied.
- Profile PDKs are illustrative projections of the process profiles, not foundry-calibrated decks. A clean DRC against one is a geometry check, not a fabrication signoff; gallery entries stay NOT_FABRICATION_READY.
- The premise checks assume the stated overlay error is the worst case. A larger real overlay error invalidates the layout (see each entry's 'what fails if a premise is violated').

## Gallery premise

- E-beam lithography (P2 Manhattan process): overlay 0.02-0.05 um, min feature 1.0 um, junction 0.1-0.5 um^2.
- Same cell kind and same routing strategy as entry 07; only the premise changed. The junction shrinks 40x (20 -> 0.5 um) and the avoidance clearance 14x (7 -> 0.5 um).
- The M1 island stays 1.0 um — the P2 optical min feature. Only the JJ square is e-beam scale (0.5 um side, 0.25 um^2, inside the P2 junction range). A 0.2 um junction would sit below the junction-area floor (0.04 um^2 < 0.1 um^2).
- The 0.5 um avoidance clearance is kept from the nearest M1 edge — here the 2 um lead, which is wider than the 1.0 um island, so the M2 approach sits 1.0 um from the island edge.
- Pads stay 150 um: bond pads are set by the packaging premise, not the lithography profile, so they do not shrink.

## Trade-offs

- E-beam is slow and expensive per wafer; the fine premise buys density, not throughput.
- The 0.05 um overlay leaves 0.4 um of junction-survival slack (0.5 - 2 x 0.05). The floor here is the P2 junction-area range, not the overlay: a smaller junction needs a different profile, not just a better aligner.
- Lead width 2 um is 2x the P2 min feature: comfortable, but a 1 um lead would be at the profile limit.

## What fails if a premise is violated

- Overlay error > 0.25 um eats the 0.5 um junction from both sides.
- Overlay error > 0.5 um closes the avoidance clearance.
- Dose drift that grows the junction past 0.5 um^2 leaves the P2 junction range (see the dose-matrix test structure in docs/process-gallery.md).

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
