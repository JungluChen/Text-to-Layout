# Transmon + readout under the coarse (P1) vs fine (P2) process

Process-gallery entry `10_transmon_readout_profiles` — profile **P1** (`gallery_p1_evaporation_optical`).

## Premise

- Coarse profile P1 governs pads, loop traces, resonator and coupling gap (all >= 2 um).
- The 0.2 um SQUID junction is a placeholder patterned in a DEDICATED e-beam step, as in the Place 2021 / Wang 2022 flows (optical patterning first, e-beam junction second). It does NOT survive the P1 optical overlay of 0.5 um on its own — that is recorded as an explicit premise exception in drc_report.json, not hidden. Under P2 the placeholder is drawn at 0.5 um wide (the P2 PDK's JJ min width is 0.316 um, the square root of the junction-area floor) and passes the overlay check.
- Readout frequency is the PEC quarter-wave estimate (6.0 GHz); kinetic inductance unmodelled (see entry 09).

## Parameters

- `cell_kind`: `transmon_readout`
- `junction_size_um`: `0.2`
- `pad_width_um`: `200.0`
- `pad_height_um`: `100.0`
- `loop_width_um`: `20.0`
- `loop_height_um`: `20.0`
- `trace_width_um`: `4.0`
- `junction_gap_um`: `2.0`
- `resonator_width_um`: `10.0`
- `resonator_gap_um`: `6.0`
- `resonator_length_um`: `4918.5`
- `coupling_gap_um`: `4.0`
- `ground_width_um`: `50.0`
- `feedline_length_um`: `500.0`

## Trade-offs

- P1: everything is optical and cheap, but the junction needs its own e-beam step — two lithographies, one alignment between them.
- P2 variant: traces 4 -> 2 um, junction gap 2 -> 1 um, resonator 10/6 -> 2/2 um, coupling gap 4 -> 2 um. The cell shrinks and the junction exception disappears, at e-beam cost.
- Coupling gap 4 um (P1) is a weak-coupling choice: g is set by geometry, and tightening the gap is the P2 lever for stronger coupling.

## What fails if a premise is violated

- If the junction were patterned with the P1 optical step instead of the dedicated e-beam step, the 0.5 um overlay would destroy the 0.2 um junction (see the premise exception in drc_report.json).
- Coupling gap < 2 um under P1 violates the profile min spacing and risks a pad-to-resonator short.
- Junction gap < 2 um under P1 violates the SQUID loop spacing.

## Variant: p2 (gallery_p2_manhattan_ebeam)

- Same cell under P2: traces 2 um, junction gap 1 um, resonator 2/2 um, coupling gap 2 um. The junction placeholder is drawn at 0.5 um wide (P2 JJ min width 0.316 um), so the P1 premise exception disappears (0.5 um >= 2 x 0.05 um overlay).

Parameters differ as follows:

- `junction_size_um`: `0.2` -> `0.5`
- `trace_width_um`: `4.0` -> `2.0`
- `junction_gap_um`: `2.0` -> `1.0`
- `resonator_width_um`: `10.0` -> `2.0`
- `resonator_gap_um`: `6.0` -> `2.0`
- `coupling_gap_um`: `4.0` -> `2.0`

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
- Evidence id: `9e5429350d3678d3c32dde5fa38dbd67`
- Analysis scope: `transmon_readout_cell`
- Extracted geometry: **none** — no value was extracted from this run

- **Fabrication readiness:** `NOT_FABRICATION_READY` — no DRC/LVS signoff has been performed for this showcase.
<!-- END GENERATED: evidence-status -->
