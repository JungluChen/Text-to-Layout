# Layout Report - QuarterWaveResonator

- Verification: **PASS**
- Technology: `gallery_p2_manhattan_ebeam`
- Bounding box: `500.0000 um x 4974.5000 um`
- Polygons: `8`
- Ports: `6`

## Target and analytical model

- Model: Quarter-wave CPW hanger (Simons/Pozar initial model)
- Target `frequency_ghz`: `6.0`
- Estimate `substrate_eps_r`: `11.9`
- Estimate `eps_eff`: `6.45`
- Estimate `estimated_z0_ohm`: `58.02`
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

- `gds`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/variants/p2/output.gds`
- `svg`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/variants/p2/output.svg`
- `json`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/variants/p2/output.json`
- `png`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/variants/p2/output.png`
- `layout_dsl`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/variants/p2/output.layout.json`
- `verification`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/variants/p2/output.verification.json`
- `evidence`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/variants/p2/output.evidence.md`
- `analytical_estimate`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/variants/p2/output.analytical_estimate.md`
- `simulation_plan`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/variants/p2/output.simulation_plan.md`
- `report`: `/home/hatch/workspace/ttl-window-shot/examples/showcase/09_cpw_resonator_process/variants/p2/output.report.md`

## Simulation status

No EM solver was executed by this workflow. The analytical estimate is a design starting point only.

## Limitations

- Quasi-static, infinitely thick substrate, zero metal thickness, lossless.
- No universal accuracy bound is established; a matching independent comparison is required. The thick-substrate estimate omits dispersion, radiation and coupling; f0 needs EM.
