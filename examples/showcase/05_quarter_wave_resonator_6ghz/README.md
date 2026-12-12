# Quarter-wave CPW resonator, 6 GHz

**Target.** 6 GHz quarter-wave CPW resonator layout candidate

## Prompt

```text
Create a 6 GHz quarter-wave resonator on silicon with a weakly coupled input line, open end, shorted end, and port labels.
```

## Parsed intent

- Component: `QuarterWaveResonator`
- Technology: `generic_2metal`
- Targets: `{"frequency_ghz": 6.0}`
- Constraints: `{}`

## Layout DSL summary

- DSL component: `QuarterWaveResonator` (schema v1.0)
- Parameters: `{"center_width_um": 10.0, "gap_um": 6.0, "length_um": 4918.4652, "coupling_gap_um": 4.0}`

## Generated geometry

![layout](output.png)

- GDS: [`output.gds`](output.gds), SVG: [`output.svg`](output.svg)

## KLayout readback

- Status: **PASS**
- Top cell: `QuarterWaveResonator_2e857cf6`
- Bounding box: `{"width": 500.0, "height": 4988.465}` um
- Layers (GDS layer/datatype -> polygons): `{"1/0": 8}`
- Database unit: `0.001` um

## Verification result

- Verification: **PASS** (23/24 checks passed)

## Simulation preparation

- Solver: `openEMS+scikit-rf`
- Prepared input artifacts: `["driver", "manifest", "model", "result", "solver_stderr", "solver_stdout", "touchstone"]`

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

## Limitation

Resonance verified by direct-drive probe ring-down (openEMS 0.0.35, H2 mesh + PEC boundaries): f0 = 6.000 GHz, loaded Q calibrated as Q = 1.44 x 0.0158 x R for R in [63.3 kOhm, 633 kOhm]. The lossless Q is not claimed and no physical device Q is claimed. Not fabrication-ready.

## Files

- [`prompt.txt`](prompt.txt)
- [`intent.json`](intent.json)
- [`layout.json`](layout.json)
- [`output.gds`](output.gds)
- [`output.svg`](output.svg)
- [`output.png`](output.png)
- [`verification.json`](verification.json)
- [`klayout_readback.json`](klayout_readback.json)
- [`simulation.json`](simulation.json)
- [`optimization.json`](optimization.json)
- [`workflow_trace.json`](workflow_trace.json)
- [`report.md`](report.md)
- [`extraction/`](extraction/) — solver inputs and solver-owned outputs (when executed)

Regenerate with: `uv run python scripts/generate_showcase_examples.py --force`
