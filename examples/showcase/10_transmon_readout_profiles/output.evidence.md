# Evidence — GalleryCell

**Model:** Process-premise checks + conformal-mapping CPW readout (analytical only)
**Target:** frequency_ghz = 6.0, coupling_gap_um = 4.0

## Analytical estimate

- `substrate_eps_r` = 11.9
- `readout_z0_ohm` = 50.04
- `readout_eps_eff` = 6.45
- `readout_f0_ghz_pec` = 6.0
- `junction_gap_um` = 2.0
- `coupling_gap_um` = 4.0

## First-principles equations

- **Junction overlay survival:** `junction_um >= 2 * overlay_um` — The junction square must survive misregistration by the overlay error on both sides; otherwise the overlap area (and Ic) is undefined. Enforced by the GalleryCellSpec validator.
- **Avoidance clearance:** `clearance_um >= overlay_um` — The layer-2 route must stay at least one overlay error away from any layer-1 edge it avoids, so misregistration cannot close the gap.
- **CPW impedance (conformal mapping):** `Z0 = 30*pi/sqrt(eps_eff) * K(k')/K(k)` — Readout resonator feed estimate; k = w/(w+2g).
- **Quarter-wave resonance:** `f0 = c / (4 * L * sqrt(eps_eff))` — Readout resonator frequency from its PEC length; kinetic inductance is NOT included (see limitations).

## Design rationale

- The M2 route never crosses the M1 island step: evaporation over the island edge at step/film = 1.0 is marginal (rule F1), so the strategy routes around it.
- Changing the profile changes the layout: a finer overlay error lets the clearance close in and the junction shrink — that shape change is the gallery's content.

## Assumptions

- Substrate eps_r = 11.9 (from technology 'gallery_p1_evaporation_optical').
- The stated overlay error is the worst case; the premise checks are evaluated at that value.
- The readout resonator frequency is a PEC-length estimate; kinetic inductance is excluded and documented.

## Limitations

- All estimates are analytical. No EM solver validates a gallery cell in this PR; the Palace/Göppl comparison in docs/process-gallery.md is a separate, explicitly labelled run.
- The quarter-wave frequency uses the PEC length and the single-layer conformal-mapping eps_eff. Kinetic inductance (theory ch.16: Al/Nb/Ta wide-line alpha_k ~0.02-0.07, f0 -1% to -4%) is not applied.
- Profile PDKs are illustrative projections of the process profiles, not foundry-calibrated decks. A clean DRC against one is a geometry check, not a fabrication signoff; gallery entries stay NOT_FABRICATION_READY.
- The premise checks assume the stated overlay error is the worst case. A larger real overlay error invalidates the layout (see each entry's 'what fails if a premise is violated').

## Recommended simulation

- **readout_resonator:** Full-wave EM (Palace/openEMS) for the resonator frequency including kinetic inductance — not performed on the gallery cell here.
- **junction:** No junction model: Ic spread is a profile parameter (see docs/process-gallery.md), not a simulated quantity.

## References

- M. Göppl et al., 'Coplanar waveguide resonators for circuit quantum electrodynamics', J. Appl. Phys. 104, 113904 (2008). — Evaporation + lift-off CPW process (200 nm Al on Si/SiO2, optical lithography): the P1/P6 evaporation premise and the step-height rule F1.
- M. Bal et al., 'Overlap Josephson junctions', arXiv:2401.07863 (2024). — Overlap-junction process (P6): junction area survives overlay only when the overlap exceeds the overlay error on every side.
- R. N. Simons, 'Coplanar Waveguide Circuits, Components, and Systems', Wiley, 2001, Ch. 2. — CPW characteristic impedance and effective permittivity by conformal mapping (readout resonator estimate).
- A. Place et al., 'New material platform for superconducting transmon qubits with coherence times exceeding 0.3 milliseconds', Nat. Commun. 12, 1779 (2021). — Ta-on-sapphire transmon process (P4): sputtered Ta, wet etch, e-beam junction — the fine-profile transmon premise.

See the repository [REFERENCES.md](../../../REFERENCES.md).

## Evidence status

- A citation supports the analytical **method/model**, not this specific layout.
- This generated geometry has **not** been EM-simulated (no solver executed).
- This generated geometry has **not** been measured.
- This generated geometry is **not** fabrication-ready.
