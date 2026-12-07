# CPW resonator under the coarse (P1) vs fine (P2) process

Process-gallery entry `09_cpw_resonator_process` — profile **P1** (`gallery_p1_evaporation_optical`).

## Premise

- Coarse profile P1 (Goppl 2008 evaporation/lift-off): 10 um centre, 6.6 um gap — the published Goppl geometry (w=10, s=6.6 um).
- Length 4918.5 um is the PEC quarter-wave length for 6 GHz on silicon (single-layer conformal eps_eff = 6.45). Kinetic inductance is NOT included: Al/Nb/Ta wide-line alpha_k ~0.02-0.07 lowers f0 by ~1-4% (theory ch.16).
- The 550 nm SiO2 layer of the Goppl stack is NOT modelled here: omitting it costs ~11% in f0 (see the Palace comparison in docs/process-gallery.md). This entry is a profile comparison, not a Goppl replication.

## Parameters

- `center_width_um`: `10.0`
- `gap_um`: `6.6`
- `length_um`: `4918.5`
- `ground_width_um`: `50.0`
- `coupling_gap_um`: `4.0`
- `feedline_length_um`: `500.0`
- `short_width_um`: `10.0`

## Trade-offs

- Coarse geometry is cheap (optical lithography, lift-off) and low-loss (wide lines, low participation), but the resonator is millimetres long and the chip area is large.
- The P2 variant (2 um / 2 um, same PEC length) shrinks the transverse footprint ~5x but raises kinetic-inductance and surface-participation corrections — the PEC length is kept identical on purpose so the difference is visible as a caveat, not hidden in a re-tuned length.

## What fails if a premise is violated

- If the real film's kinetic inductance is at the top of the wide-line range, f0 drops ~4% below the PEC estimate and the resonator misses a 6 GHz target window narrower than that.
- If the oxide layer is present but unmodelled, f0 drops ~11% (Goppl: 5.85 GHz measured vs 5.19 GHz single-layer estimate).
- Gap < 2 um under P1 violates the profile min spacing and risks lift-off bridging.

## Variant: p2 (gallery_p2_manhattan_ebeam)

- Same PEC length (4918.5 um) at 2 um centre / 2 um gap under P2. The transverse footprint shrinks ~5x; the PEC frequency estimate is unchanged by construction, and the kinetic-inductance caveat grows (narrow lines). See the entry README.

Parameters differ as follows:

- `center_width_um`: `10.0` -> `2.0`
- `gap_um`: `6.6` -> `2.0`
- `coupling_gap_um`: `4.0` -> `2.0`
- `short_width_um`: `10.0` -> `2.0`

See [`variants/p2/`](variants/p2/) for the variant packet (layout, verification, GDS, readback, DRC).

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
- Evidence id: `1adcd75d7ed68ed3fb41a708fc8cb5e0`
- Analysis scope: `resonator_cell`
- Extracted geometry: **none** — no value was extracted from this run

- **Fabrication readiness:** `NOT_FABRICATION_READY` — no DRC/LVS signoff has been performed for this showcase.
<!-- END GENERATED: evidence-status -->
