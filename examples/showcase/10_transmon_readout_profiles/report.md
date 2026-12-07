# Layout Report - GalleryCell

- Verification: **PASS**
- Technology: `gallery_p1_evaporation_optical`
- Bounding box: `515.0000 um x 4988.5000 um`
- Polygons: `20`
- Ports: `8`

## Target and analytical model

- Model: Process-premise checks + conformal-mapping CPW readout (analytical only)
- Target `frequency_ghz`: `6.0`
- Target `coupling_gap_um`: `4.0`
- Estimate `substrate_eps_r`: `11.9`
- Estimate `readout_z0_ohm`: `50.04`
- Estimate `readout_eps_eff`: `6.45`
- Estimate `readout_f0_ghz_pec`: `6.0`
- Estimate `junction_gap_um`: `2.0`
- Estimate `coupling_gap_um`: `4.0`

## Verification

- `PASS` component_generated
- `PASS` positive_dimensions
- `PASS` minimum_width
- `PASS` minimum_gap
- `PASS` layer_exists
- `PASS` bounding_box
- `PASS` ports_exist
- `PASS` geometry_min_spacing
- `WARN` analytical_estimate: Readout resonator frequency (quarter-wave, pec) is an analytical estimate only. EM extraction is required before fabrication.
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

- `gds`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/output.gds`
- `svg`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/output.svg`
- `json`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/output.json`
- `png`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/output.png`
- `layout_dsl`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/output.layout.json`
- `verification`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/output.verification.json`
- `evidence`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/output.evidence.md`
- `analytical_estimate`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/output.analytical_estimate.md`
- `simulation_plan`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/output.simulation_plan.md`
- `report`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/output.report.md`

## Simulation status

No EM solver was executed by this workflow. The analytical estimate is a design starting point only.

## Limitations

- All estimates are analytical. No EM solver validates a gallery cell in this PR; the Palace/Göppl comparison in docs/process-gallery.md is a separate, explicitly labelled run.
- The quarter-wave frequency uses the PEC length and the single-layer conformal-mapping eps_eff. Kinetic inductance (theory ch.16: Al/Nb/Ta wide-line alpha_k ~0.02-0.07, f0 -1% to -4%) is not applied.
- Profile PDKs are illustrative projections of the process profiles, not foundry-calibrated decks. A clean DRC against one is a geometry check, not a fabrication signoff; gallery entries stay NOT_FABRICATION_READY.
- The premise checks assume the stated overlay error is the worst case. A larger real overlay error invalidates the layout (see each entry's 'what fails if a premise is violated').

## Gallery premise

- Coarse profile P1 governs pads, loop traces, resonator and coupling gap (all >= 2 um).
- The 0.2 um SQUID junction is a placeholder patterned in a DEDICATED e-beam step, as in the Place 2021 / Wang 2022 flows (optical patterning first, e-beam junction second). It does NOT survive the P1 optical overlay of 0.5 um on its own — that is recorded as an explicit premise exception in drc_report.json, not hidden. Under P2 the placeholder is drawn at 0.5 um wide (the P2 PDK's JJ min width is 0.316 um, the square root of the junction-area floor) and passes the overlay check.
- Readout frequency is the PEC quarter-wave estimate (6.0 GHz); kinetic inductance unmodelled (see entry 09).

## Trade-offs

- P1: everything is optical and cheap, but the junction needs its own e-beam step — two lithographies, one alignment between them.
- P2 variant: traces 4 -> 2 um, junction gap 2 -> 1 um, resonator 10/6 -> 2/2 um, coupling gap 4 -> 2 um. The cell shrinks and the junction exception disappears, at e-beam cost.
- Coupling gap 4 um (P1) is a weak-coupling choice: g is set by geometry, and tightening the gap is the P2 lever for stronger coupling.

## What fails if a premise is violated

- If the junction were patterned with the P1 optical step instead of the dedicated e-beam step, the 0.5 um overlay would destroy the 0.2 um junction (see the premise exception in drc_report.json).
- Coupling gap < 2 um under P1 violates the profile min spacing and risks a pad-to-resonator short.
- Junction gap < 2 um under P1 violates the SQUID loop spacing.

<!-- BEGIN GENERATED: evidence-status -->

## Evidence status

<!-- Generated from evidence/canonical.json. Do not edit by hand. -->

- **Scientific validation level:** `ANALYTICAL_ONLY`
- **Target tolerance passed:** `None`
- **Confidence:** `ANALYTICAL`
- Evidence id: `9e5429350d3678d3c32dde5fa38dbd67`
- Analysis scope: `transmon_readout_cell`
- Extracted geometry: **none** — no value was extracted from this run

- **Fabrication readiness:** `NOT_FABRICATION_READY` — no DRC/LVS signoff has been performed for this showcase.
<!-- END GENERATED: evidence-status -->
