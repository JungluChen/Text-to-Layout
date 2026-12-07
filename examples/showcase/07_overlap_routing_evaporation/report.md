# Layout Report - GalleryCell

- Verification: **PASS**
- Technology: `gallery_p6_overlap_junction`
- Bounding box: `172.0000 um x 710.0000 um`
- Polygons: `7`
- Ports: `3`

## Target and analytical model

- Model: Process-premise checks + conformal-mapping CPW readout (analytical only)
- Target `junction_size_um`: `20.0`
- Target `overlay_error_um`: `5.0`
- Estimate `substrate_eps_r`: `11.9`
- Estimate `junction_survival_margin_um`: `10.0`
- Estimate `avoidance_margin_um`: `2.0`
- Estimate `m1_m2_min_separation_um`: `7.0`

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

- `gds`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/07_overlap_routing_evaporation/output.gds`
- `svg`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/07_overlap_routing_evaporation/output.svg`
- `json`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/07_overlap_routing_evaporation/output.json`
- `png`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/07_overlap_routing_evaporation/output.png`
- `layout_dsl`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/07_overlap_routing_evaporation/output.layout.json`
- `verification`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/07_overlap_routing_evaporation/output.verification.json`
- `evidence`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/07_overlap_routing_evaporation/output.evidence.md`
- `analytical_estimate`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/07_overlap_routing_evaporation/output.analytical_estimate.md`
- `simulation_plan`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/07_overlap_routing_evaporation/output.simulation_plan.md`
- `report`: `/home/hatch/workspace/ttl-gallery-recovery/examples/showcase/07_overlap_routing_evaporation/output.report.md`

## Simulation status

No EM solver was executed by this workflow. The analytical estimate is a design starting point only.

## Limitations

- All estimates are analytical. No EM solver validates a gallery cell in this PR; the Palace/Göppl comparison in docs/process-gallery.md is a separate, explicitly labelled run.
- The quarter-wave frequency uses the PEC length and the single-layer conformal-mapping eps_eff. Kinetic inductance (theory ch.16: Al/Nb/Ta wide-line alpha_k ~0.02-0.07, f0 -1% to -4%) is not applied.
- Profile PDKs are illustrative projections of the process profiles, not foundry-calibrated decks. A clean DRC against one is a geometry check, not a fabrication signoff; gallery entries stay NOT_FABRICATION_READY.
- The premise checks assume the stated overlay error is the worst case. A larger real overlay error invalidates the layout (see each entry's 'what fails if a premise is violated').

## Gallery premise

- Evaporation only (P6 overlap-junction process, Bal et al. 2024): 200 nm Al, lift-off, no etching step for the junction.
- Layer-to-layer overlay error 5 um — coarser than P6's own 0.5-1.0 um range. This entry is a P6 *variant* with an explicit premise override; the M1/M2 separation in the DRC PDK is overridden to 5 um to match.
- Junction 20 um survives the overlay error on both sides (20 >= 2 x 5).
- M2 never crosses the M1 island step: evaporation over the 200 nm edge at step/film = 1.0 is marginal (rule F1), so the strategy routes around it with 7 um clearance (>= 5 um overlay).

## Trade-offs

- The avoidance routing costs area: the M2 lead detours 7 um around the island instead of crossing it, and the 150 um pads dominate the cell.
- A 20 um junction is huge for a qubit (Ic spread and capacitance scale with area); this is a process-demonstration cell, not a qubit design.
- The 5 um overlay premise is pessimistic for a modern stepper but honest for a contact aligner; tightening it is exactly what entry 08 shows.

## What fails if a premise is violated

- Overlay error > 7 um closes the avoidance clearance and the M2 route can land on the M1 island edge (step coverage failure, F1).
- Overlay error > 10 um eats the junction from both sides (junction < 2 x overlay) and the overlap area — hence Ic — is undefined.
- Film thinner than the 200 nm step (step/film > 1) opens the M2 lead wherever it does cross a step.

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
