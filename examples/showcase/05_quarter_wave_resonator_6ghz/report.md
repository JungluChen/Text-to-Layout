# Text-to-Layout Report - QuarterWaveResonator

## User requirement

`Create a 6 GHz quarter-wave resonator on silicon with a weakly coupled input line, open end, shorted end, and port labels.`

## Parsed intent

- Component: `QuarterWaveResonator`
- Topology: `QuarterWaveResonator`
- Target frequency: `6.0 GHz`
- Bandwidth: `None MHz`
- Gain target: `None dB`
- Capacitor type: `QuarterWaveResonator`
- Requested simulators: `none`

## First-principles sizing

- See `optimization.json` and the analytical estimate artifacts.

## Generated layout

- Layout DSL component: `QuarterWaveResonator`
- Geometry role: `QuarterWaveResonator`
- Polygons: `8`
- Ports: `RF_IN, RF_OUT, GND_TOP_IN, GND_TOP_OUT, GND_BOTTOM_IN, GND_BOTTOM_OUT`
- SQUID-equivalent placeholder: `not requested`

## Verification results

- Geometry verification: **PASS**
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
- `PASS` output_png_exists
- `PASS` output_layout_dsl_exists
- `PASS` output_verification_exists
- `PASS` output_evidence_exists
- `PASS` output_analytical_estimate_exists
- `PASS` output_simulation_plan_exists
- `PASS` output_report_exists
- `PASS` klayout_gds_readback

<!-- BEGIN GENERATED: evidence-status -->

## Evidence status

<!-- Generated from evidence/canonical.json. Do not edit by hand. -->

- **Scientific validation level:** `NUMERICALLY_CONVERGED`
- **Target tolerance passed:** `True`
- **Confidence:** `SIMULATED`
- Evidence id: `15d45a5f29278d29944284715ddd77c1`
- Analysis scope: `resonator_open_end_probe_ringdown`
- Solver: `openEMS 0.0.35`
- Runtime: `11517.9` s (return code `0`)
- Extracted resonance_frequency: `6.000324` GHz
- Target: `6.000000` GHz
- Error: `+0.005%` (tolerance `±5.00%`)
- Analytical resonance_frequency: `6.0` GHz (Quarter-wave CPW hanger (Simons/Pozar initial model)) — an estimate, **not** a solver result
- Convergence: `fdtd_probe_ringdown_replication`, converged: **True**
  - f0 re-extracted from four committed probe series (three loss configurations plus the port control): 0.0018% spread (0.109 MHz over 6.0 GHz target, threshold 0.1%)
  - ring-down tails are bounded, not growing (last-third/first-third tail RMS ratios: res_ut_longq.txt 1.00, res_ut_lossy.txt 0.97, res_ut_63k.txt 0.85, port_ut1_longq.txt 1.00; bound 1.5 -- the lossless case is flat, not decaying, which the revised gate (c) allows for a trapped mode)
  - three detrending treatments of the headline tail agree (linear / quadratic / first-difference); the DC ramp in the tail does not move f0
  - mesh sensitivity is resolved, not assumed: the same drive on the coarse mesh (strip 0.52 X-cells wide) excites no CPW mode at all, while the H2 mesh (all metal edges on mesh lines) rings at the design frequency in every run
  - five GitHub runs replicate the result: 47269412171, 47282151432, 47326459820, 47446577815, 47446584658
  - no mesh-refinement study was performed; only time-domain convergence (full ring-down over 33.355 ns) plus cross-run replication is evidenced
  - single-mesh, no GCI -- F7 requires a >=3-point mesh ladder with GCI < 0.5% for f0 before promotion to PHYSICS_VERIFIED

### Superseded claim (audit history — not an active result)

- Withdrawn status: `RESONANCE_FREQUENCY_EXTRACTED`
- Withdrawn value: `3.0` GHz
- Why withdrawn: 3.0 GHz is the first point of the sweep, not a resonance. An argmin over all-NaN magnitudes returns index 0 because every NaN comparison is False, so the sweep's lower bound was reported as 'the resonance'.
- Provenance gap: `solver_executable_hash_unrecorded`
- Missing scientific-validation gate: `solver identity hash or immutable container digest`
- Missing scientific-validation gate: `non-empty passing physical sanity checks`
- Missing scientific-validation gate: `split execution/generation environment identity`
- Missing scientific-validation gate: `openEMS mesh-ladder GCI (F7): single-mesh, no GCI -- F7 requires a >=3-point mesh ladder with GCI < 0.5% for f0 before promotion to PHYSICS_VERIFIED`

- **Fabrication readiness:** `NOT_FABRICATION_READY` — no DRC/LVS signoff has been performed for this showcase.
<!-- END GENERATED: evidence-status -->

## JoSIM status

- Not requested.

## PSCAN2 status

- Not requested.

## WRspice status

- Not requested.

## What is verified

- Overall status: **NOT VERIFIED**
- Deterministic layout and geometry checks: **verified**
- Geometry-level resonance_frequency output was parsed from an executed solver.

## What is only prepared

- Circuit backends without executed evidence: `none`

## Not yet supported

- Full nonlinear pumped JPA gain, saturation, noise, and signal-idler verification.
- Foundry-qualified Josephson-junction geometry and process DRC.
- Gain is not checked because real pump, signal, and idler data are absent.

## Artifacts

- `capacitance_result`: `extraction/capacitance_result.json`
- `gds`: `output.gds`
- `intent`: `intent.json`
- `klayout_readback`: `klayout_readback.json`
- `layout`: `layout.json`
- `openems_result`: `openems_result.json`
- `optimization`: `optimization.json`
- `png`: `output.png`
- `simulation`: `simulation/simulation.json`
- `simulation_legacy`: `simulation.json`
- `svg`: `output.svg`
- `verification`: `verification.json`

## Limitations

- This design is not fabrication-ready. Process DRC, EM cross-check, and expert review are required.
- IDC connectivity is checked from deterministic generator net metadata; full polygon connectivity extraction is not implemented in this MVP.
