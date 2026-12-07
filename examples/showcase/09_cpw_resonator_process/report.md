# Layout Report - QuarterWaveResonator

- Verification: **PASS**
- Technology: `gallery_p1_evaporation_optical`
- Bounding box: `500.0000 um x 4989.1000 um`
- Polygons: `8`
- Ports: `6`

## Target and analytical model

- Model: Quarter-wave CPW hanger (Simons/Pozar initial model)
- Target `frequency_ghz`: `6.0`
- Estimate `substrate_eps_r`: `11.9`
- Estimate `eps_eff`: `6.45`
- Estimate `estimated_z0_ohm`: `51.44`
- Estimate `analytical_backend`: `built-in Simons/Hilberg (install text-to-gds[rf] for scikit-rf correlation)`
- Estimate `target_frequency_ghz`: `6.0`
- Estimate `quarter_wave_length_um`: `4918.4652`

## Verification

- `PASS` component_generated
- `PASS` positive_dimensions
- `PASS` minimum_width
- `PASS` minimum_gap
- `PASS` layer_exists
- `PASS` bounding_box
- `PASS` ports_exist
- `PASS` explicit_rf_ground_ports
- `PASS` resonator_open_short_boundaries
- `PASS` geometry_min_spacing
- `WARN` analytical_estimate: Resonance frequency is an analytical estimate only. EM extraction is required before fabrication.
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

- `gds`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/output.gds`
- `svg`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/output.svg`
- `json`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/output.json`
- `png`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/output.png`
- `layout_dsl`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/output.layout.json`
- `verification`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/output.verification.json`
- `evidence`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/output.evidence.md`
- `analytical_estimate`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/output.analytical_estimate.md`
- `simulation_plan`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/output.simulation_plan.md`
- `report`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/output.report.md`

## Simulation status

No EM solver was executed by this workflow. The analytical estimate is a design starting point only.

## Limitations

- Quasi-static, infinitely thick substrate, zero metal thickness, lossless.
- No universal accuracy bound is established; a matching independent comparison is required. The thick-substrate estimate omits dispersion, radiation and coupling; f0 needs EM.

## Gallery premise

- Coarse profile P1 (Goppl 2008 evaporation/lift-off): 10 um centre, 6.6 um gap — the published Goppl geometry (w=10, s=6.6 um).
- Length 4918.5 um is the PEC quarter-wave length for 6 GHz on silicon (single-layer conformal eps_eff = 6.45). Kinetic inductance is NOT included: Al/Nb/Ta wide-line alpha_k ~0.02-0.07 lowers f0 by ~1-4% (theory ch.16).
- The 550 nm SiO2 layer of the Goppl stack is NOT modelled here: omitting it costs ~11% in f0 (see the Palace comparison in docs/process-gallery.md). This entry is a profile comparison, not a Goppl replication.

## Trade-offs

- Coarse geometry is cheap (optical lithography, lift-off) and low-loss (wide lines, low participation), but the resonator is millimetres long and the chip area is large.
- The P2 variant (2 um / 2 um, same PEC length) shrinks the transverse footprint ~5x but raises kinetic-inductance and surface-participation corrections — the PEC length is kept identical on purpose so the difference is visible as a caveat, not hidden in a re-tuned length.

## What fails if a premise is violated

- If the real film's kinetic inductance is at the top of the wide-line range, f0 drops ~4% below the PEC estimate and the resonator misses a 6 GHz target window narrower than that.
- If the oxide layer is present but unmodelled, f0 drops ~11% (Goppl: 5.85 GHz measured vs 5.19 GHz single-layer estimate).
- Gap < 2 um under P1 violates the profile min spacing and risks lift-off bridging.

<!-- BEGIN GENERATED: evidence-status -->

## Evidence status

<!-- Generated from evidence/canonical.json. Do not edit by hand. -->

- **Scientific validation level:** `ANALYTICAL_ONLY`
- **Target tolerance passed:** `None`
- **Confidence:** `ANALYTICAL`
- Evidence id: `1adcd75d7ed68ed3fb41a708fc8cb5e0`
- Analysis scope: `resonator_cell`
- Extracted geometry: **none** — no value was extracted from this run

- **Fabrication readiness:** `NOT_FABRICATION_READY` — no DRC/LVS signoff has been performed for this showcase.
<!-- END GENERATED: evidence-status -->
