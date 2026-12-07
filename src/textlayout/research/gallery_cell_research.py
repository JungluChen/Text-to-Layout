"""First-principles research for process-gallery cells.

A gallery cell is a *premise-driven* layout: the same cell drawn under
different process profiles comes out a different shape. The research model
therefore does not size a device to a target — it evaluates the premise
itself: does the junction survive the stated overlay error, does the
avoidance clearance keep layer 2 off the layer-1 step, and (for the
transmon+readout cell) what are the readout resonator's conformal-mapping
impedance and quarter-wave frequency.

Every number below is analytical only. No EM solver validates a gallery
cell here, and no fabrication claim follows from a passing premise check:
the profile PDKs are illustrative projections, not foundry decks.
"""

from __future__ import annotations

import math
from typing import Any

from textlayout.models import Technology
from textlayout.research import formulas as F
from textlayout.research.models import Equation, Reference, ResearchReport

_REFERENCES = (
    Reference(
        "M. Göppl et al., 'Coplanar waveguide resonators for circuit quantum "
        "electrodynamics', J. Appl. Phys. 104, 113904 (2008).",
        "Evaporation + lift-off CPW process (200 nm Al on Si/SiO2, optical "
        "lithography): the P1/P6 evaporation premise and the step-height rule F1.",
    ),
    Reference(
        "M. Bal et al., 'Overlap Josephson junctions', "
        "arXiv:2401.07863 (2024).",
        "Overlap-junction process (P6): junction area survives overlay only "
        "when the overlap exceeds the overlay error on every side.",
    ),
    Reference(
        "R. N. Simons, 'Coplanar Waveguide Circuits, Components, and Systems', "
        "Wiley, 2001, Ch. 2.",
        "CPW characteristic impedance and effective permittivity by conformal "
        "mapping (readout resonator estimate).",
    ),
    Reference(
        "A. Place et al., 'New material platform for superconducting transmon "
        "qubits with coherence times exceeding 0.3 milliseconds', "
        "Nat. Commun. 12, 1779 (2021).",
        "Ta-on-sapphire transmon process (P4): sputtered Ta, wet etch, "
        "e-beam junction — the fine-profile transmon premise.",
    ),
)

_EQUATIONS = (
    Equation(
        "Junction overlay survival",
        "junction_um >= 2 * overlay_um",
        "The junction square must survive misregistration by the overlay "
        "error on both sides; otherwise the overlap area (and Ic) is "
        "undefined. Enforced by the GalleryCellSpec validator.",
    ),
    Equation(
        "Avoidance clearance",
        "clearance_um >= overlay_um",
        "The layer-2 route must stay at least one overlay error away from "
        "any layer-1 edge it avoids, so misregistration cannot close the gap.",
    ),
    Equation(
        "CPW impedance (conformal mapping)",
        "Z0 = 30*pi/sqrt(eps_eff) * K(k')/K(k)",
        "Readout resonator feed estimate; k = w/(w+2g).",
    ),
    Equation(
        "Quarter-wave resonance",
        "f0 = c / (4 * L * sqrt(eps_eff))",
        "Readout resonator frequency from its PEC length; kinetic "
        "inductance is NOT included (see limitations).",
    ),
)

_LIMITATIONS = (
    "All estimates are analytical. No EM solver validates a gallery cell "
    "in this PR; the Palace/Göppl comparison in docs/process-gallery.md is "
    "a separate, explicitly labelled run.",
    "The quarter-wave frequency uses the PEC length and the single-layer "
    "conformal-mapping eps_eff. Kinetic inductance (theory ch.16: Al/Nb/Ta "
    "wide-line alpha_k ~0.02-0.07, f0 -1% to -4%) is not applied.",
    "Profile PDKs are illustrative projections of the process profiles, "
    "not foundry-calibrated decks. A clean DRC against one is a geometry "
    "check, not a fabrication signoff; gallery entries stay "
    "NOT_FABRICATION_READY.",
    "The premise checks assume the stated overlay error is the worst case. "
    "A larger real overlay error invalidates the layout (see each entry's "
    "'what fails if a premise is violated').",
)


def research_gallery_cell(
    target: dict[str, float], parameters: dict[str, Any], tech: Technology
) -> ResearchReport:
    eps_r = tech.substrate_epsilon_r
    kind = str(parameters.get("cell_kind", "overlap_routing"))
    estimates: dict[str, Any] = {"substrate_eps_r": eps_r}

    if kind == "overlap_routing":
        junction = float(parameters.get("junction_size_um", 20.0))
        overlay = float(parameters.get("overlay_error_um", 5.0))
        clearance = float(parameters.get("avoidance_clearance_um", 7.0))
        estimates.update(
            {
                "junction_survival_margin_um": round(junction - 2.0 * overlay, 4),
                "avoidance_margin_um": round(clearance - overlay, 4),
                "m1_m2_min_separation_um": clearance,
            }
        )
    else:
        width = float(parameters.get("resonator_width_um", 10.0))
        gap = float(parameters.get("resonator_gap_um", 6.0))
        length_um = float(parameters.get("resonator_length_um", 4918.5))
        z0, eps_eff = F.cpw_z0(width, gap, eps_r)
        # c = 299792.458 um/ns, so c / (4 * L_um) is already in GHz.
        f0_ghz = 299792.458 / (4.0 * length_um * math.sqrt(eps_eff))
        estimates.update(
            {
                "readout_z0_ohm": round(z0, 2),
                "readout_eps_eff": round(eps_eff, 4),
                "readout_f0_ghz_pec": round(f0_ghz, 4),
                "junction_gap_um": float(parameters.get("junction_gap_um", 1.0)),
                "coupling_gap_um": float(parameters.get("coupling_gap_um", 4.0)),
            }
        )

    return ResearchReport(
        component="GalleryCell",
        model_name="Process-premise checks + conformal-mapping CPW readout (analytical only)",
        physical_target=target,
        equations=_EQUATIONS,
        assumptions=(
            f"Substrate eps_r = {eps_r} (from technology {tech.name!r}).",
            "The stated overlay error is the worst case; the premise checks "
            "are evaluated at that value.",
            "The readout resonator frequency is a PEC-length estimate; "
            "kinetic inductance is excluded and documented.",
        ),
        references=_REFERENCES,
        analytical_estimates=estimates,
        design_notes=(
            "The M2 route never crosses the M1 island step: evaporation over "
            "the island edge at step/film = 1.0 is marginal (rule F1), so the "
            "strategy routes around it.",
            "Changing the profile changes the layout: a finer overlay error "
            "lets the clearance close in and the junction shrink — that "
            "shape change is the gallery's content.",
        ),
        limitations=_LIMITATIONS,
        simulation_recommendation={
            "readout_resonator": "Full-wave EM (Palace/openEMS) for the "
            "resonator frequency including kinetic inductance — not performed "
            "on the gallery cell here.",
            "junction": "No junction model: Ic spread is a profile parameter "
            "(see docs/process-gallery.md), not a simulated quantity.",
        },
    )
