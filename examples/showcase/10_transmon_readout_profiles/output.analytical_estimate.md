# Analytical Estimate - GalleryCell

- Model: **Process-premise checks + conformal-mapping CPW readout (analytical only)**
- Status: **analytical** (not simulated or measured)

## Target

- `frequency_ghz`: `6.0`
- `coupling_gap_um`: `4.0`

## Calculated values

- `substrate_eps_r`: `11.9`
- `readout_z0_ohm`: `50.04`
- `readout_eps_eff`: `6.45`
- `readout_f0_ghz_pec`: `6.0`
- `junction_gap_um`: `2.0`
- `coupling_gap_um`: `4.0`

## Equations

- **Junction overlay survival:** `junction_um >= 2 * overlay_um` - The junction square must survive misregistration by the overlay error on both sides; otherwise the overlap area (and Ic) is undefined. Enforced by the GalleryCellSpec validator.
- **Avoidance clearance:** `clearance_um >= overlay_um` - The layer-2 route must stay at least one overlay error away from any layer-1 edge it avoids, so misregistration cannot close the gap.
- **CPW impedance (conformal mapping):** `Z0 = 30*pi/sqrt(eps_eff) * K(k')/K(k)` - Readout resonator feed estimate; k = w/(w+2g).
- **Quarter-wave resonance:** `f0 = c / (4 * L * sqrt(eps_eff))` - Readout resonator frequency from its PEC length; kinetic inductance is NOT included (see limitations).

## Assumptions

- Substrate eps_r = 11.9 (from technology 'gallery_p1_evaporation_optical').
- The stated overlay error is the worst case; the premise checks are evaluated at that value.
- The readout resonator frequency is a PEC-length estimate; kinetic inductance is excluded and documented.

## Limitations

- All estimates are analytical. No EM solver validates a gallery cell in this PR; the Palace/Göppl comparison in docs/process-gallery.md is a separate, explicitly labelled run.
- The quarter-wave frequency uses the PEC length and the single-layer conformal-mapping eps_eff. Kinetic inductance (theory ch.16: Al/Nb/Ta wide-line alpha_k ~0.02-0.07, f0 -1% to -4%) is not applied.
- Profile PDKs are illustrative projections of the process profiles, not foundry-calibrated decks. A clean DRC against one is a geometry check, not a fabrication signoff; gallery entries stay NOT_FABRICATION_READY.
- The premise checks assume the stated overlay error is the worst case. A larger real overlay error invalidates the layout (see each entry's 'what fails if a premise is violated').
