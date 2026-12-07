# Layout Report - GalleryCell

- Verification: **PASS**
- Technology: `gallery_p2_manhattan_ebeam`
- Bounding box: `505.0000 um x 4974.5000 um`
- Polygons: `20`
- Ports: `8`

## Target and analytical model

- Model: Process-premise checks + conformal-mapping CPW readout (analytical only)
- Target `frequency_ghz`: `6.0`
- Target `coupling_gap_um`: `4.0`
- Estimate `substrate_eps_r`: `11.9`
- Estimate `readout_z0_ohm`: `58.02`
- Estimate `readout_eps_eff`: `6.45`
- Estimate `readout_f0_ghz_pec`: `6.0`
- Estimate `junction_gap_um`: `1.0`
- Estimate `coupling_gap_um`: `2.0`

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

- `gds`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/variants/p2/output.gds`
- `svg`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/variants/p2/output.svg`
- `json`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/variants/p2/output.json`
- `png`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/variants/p2/output.png`
- `layout_dsl`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/variants/p2/output.layout.json`
- `verification`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/variants/p2/output.verification.json`
- `evidence`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/variants/p2/output.evidence.md`
- `analytical_estimate`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/variants/p2/output.analytical_estimate.md`
- `simulation_plan`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/variants/p2/output.simulation_plan.md`
- `report`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/10_transmon_readout_profiles/variants/p2/output.report.md`

## Simulation status

No EM solver was executed by this workflow. The analytical estimate is a design starting point only.

## Limitations

- All estimates are analytical. No EM solver validates a gallery cell in this PR; the Palace/Göppl comparison in docs/process-gallery.md is a separate, explicitly labelled run.
- The quarter-wave frequency uses the PEC length and the single-layer conformal-mapping eps_eff. Kinetic inductance (theory ch.16: Al/Nb/Ta wide-line alpha_k ~0.02-0.07, f0 -1% to -4%) is not applied.
- Profile PDKs are illustrative projections of the process profiles, not foundry-calibrated decks. A clean DRC against one is a geometry check, not a fabrication signoff; gallery entries stay NOT_FABRICATION_READY.
- The premise checks assume the stated overlay error is the worst case. A larger real overlay error invalidates the layout (see each entry's 'what fails if a premise is violated').
