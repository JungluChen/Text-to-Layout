"""Process profiles P1-P6 and forbidden combinations for CAD DRC.

Values are the profile defaults from the process-profiles research survey
(``docs`` source: ``process-profiles-research.md``, 2026-12-07, 28 sources).
They are *typical published/lab values, not universal constants* — a single
lab's recipe will differ. Each profile records its source section and a
confidence flag so the CAD surface can show where a limit comes from instead
of presenting it as a foundry rule.

Licensing note: KLayout is GPL-3.0 and is used only as an external tool
(CLI/API, the existing ``klayout-signoff`` pattern), never vendored. CAD
geometry itself is produced with MIT/BSD geometry (gdsfactory/gdspy) or the
pure-Python Geometry IR in this package.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProcessProfile:
    """One named, self-consistent set of process premises (gallery P1-P6)."""

    profile_id: str
    name: str
    min_feature_um: float
    """Smallest manufacturable feature (line width) in micrometres."""
    min_spacing_um: float
    """Smallest manufacturable clearance between same-layer features, in um."""
    edge_keepout_um: float = 100.0
    """Keep devices this far from the dicing street (F13, practice value)."""
    min_bond_pad_um: float = 100.0
    """Smallest bond pad (F12 practice value, >=100x100 um for Al wedge)."""
    confidence: str = "typical"
    """'well-established' | 'typical' | 'rough' — see the research survey."""
    source: str = ""
    notes: str = ""


PROFILES: tuple[ProcessProfile, ...] = (
    ProcessProfile(
        profile_id="P1",
        name="University optical-lithography evaporation lab",
        min_feature_um=2.0,
        min_spacing_um=2.0,
        confidence="well-established",
        source="process-profiles-research.md §9 P1 (contact mask aligner, 1-2 um)",
        notes="Baseline teaching profile: optical circuits, e-beam junctions, Al evaporation + lift-off.",
    ),
    ProcessProfile(
        profile_id="P2",
        name="E-beam Manhattan junction lab",
        min_feature_um=1.0,
        min_spacing_um=1.0,
        confidence="typical",
        source="process-profiles-research.md §9 P2 (optical min feature 1 um)",
        notes="Wafer-scale uniformity route (Kreikebaum / Muthusubramanian).",
    ),
    ProcessProfile(
        profile_id="P3",
        name="Sputtered Nb etch fab",
        min_feature_um=1.0,
        min_spacing_um=0.8,
        confidence="well-established",
        source="process-profiles-research.md §9 P3; SIMIT Nb04 layer table (min size 0.5-1.6 um, min space 0.8-2.0 um)",
        notes="Foundry-style Nb trilayer: sputtered Nb, etched patterning, no e-beam needed.",
    ),
    ProcessProfile(
        profile_id="P4",
        name="Tantalum-on-sapphire high-coherence lab",
        min_feature_um=1.0,
        min_spacing_um=1.0,
        confidence="typical",
        source="process-profiles-research.md §9 P4 (optical min feature ~1 um)",
        notes="Place et al. route; highest published 2D transmon coherence.",
    ),
    ProcessProfile(
        profile_id="P5",
        name="Tantalum-on-silicon wafer-scale lab",
        min_feature_um=1.0,
        min_spacing_um=1.0,
        confidence="rough",
        source="process-profiles-research.md §9 P5 (Crowley et al. 2025 record)",
        notes="Record performance (Q up to 2.5e7, T1 up to 1.68 ms), NOT typical — alpha-Ta-on-Si growth is the hard step.",
    ),
    ProcessProfile(
        profile_id="P6",
        name="Overlap-junction minimal-infrastructure lab",
        min_feature_um=1.0,
        min_spacing_um=1.0,
        confidence="typical",
        source="process-profiles-research.md §9 P6 (optical only, um-scale junctions)",
        notes="Photolithography-only junctions, no e-beam evaporator needed (Fermilab/SQMS route).",
    ),
)

_BY_ID: dict[str, ProcessProfile] = {p.profile_id: p for p in PROFILES}


def get_profile(profile_id: str) -> ProcessProfile:
    """Return the profile for ``P1``..``P6`` (case-insensitive); raise KeyError."""
    try:
        return _BY_ID[profile_id.upper()]
    except KeyError as exc:
        raise KeyError(
            f"Unknown process profile {profile_id!r}; have {sorted(_BY_ID)}"
        ) from exc


def list_profiles() -> tuple[ProcessProfile, ...]:
    return PROFILES


@dataclass(frozen=True, slots=True)
class ForbiddenCombo:
    """One forbidden process combination (research survey §8, F1-F14)."""

    combo_id: str
    description: str
    consequence: str
    checkable: bool
    """True when the CAD/DRC layer can test it from geometry + process context."""
    check_key: str | None = None
    """DRC rule id that implements the check, when ``checkable``."""


FORBIDDEN_COMBOS: tuple[ForbiddenCombo, ...] = (
    ForbiddenCombo("F1", "Evaporated metal over a step taller than the film thickness",
                   "Open circuit at step edge", False),
    ForbiddenCombo("F2", "Sputtered metal + lift-off with resist < 3x metal thickness",
                   "Sidewall coating, lift-off failure, shorts", True, "lift_off_resist_ratio"),
    ForbiddenCombo("F3", "Wet etch for features < ~2x film thickness",
                   "Isotropic undercut removes the feature", True, "wet_etch_min_feature"),
    ForbiddenCombo("F4", "Dolan bridge on TSV / non-planar substrate",
                   "Bridge collapse, yield loss", False),
    ForbiddenCombo("F5", "Junction counter-electrode by sputtering",
                   "Barrier bombardment damage", False),
    ForbiddenCombo("F6", "Al on Si without HF dip / surface prep",
                   "TLS loss, Qi collapse", False),
    ForbiddenCombo("F7", "Airbridge reflow bake after junction fabrication",
                   "Junction resistance drift", False),
    ForbiddenCombo("F8", "Dielectric crossover left in qubit mode volume",
                   "tan-delta ~1e-3 dominates loss", False),
    ForbiddenCombo("F9", "Manhattan junctions without wafer-scale shadowing correction",
                   "Centre-to-edge Ic gradient", False),
    ForbiddenCombo("F10", "Wirebond-only ground stitching for slotline suppression",
                   "mm wires too inductive, modes persist", False),
    ForbiddenCombo("F11", "Design targeting f without laser-annealing headroom (target low)",
                   "Annealing can only lower f", False),
    ForbiddenCombo("F12", "Nb wirebond pads (no Al/Au cap)",
                   "Bond adhesion failure", False),
    ForbiddenCombo("F13", "Devices within ~100 um of dicing street",
                   "Dicing damage, chipping", True, "dicing_keepout"),
    ForbiddenCombo("F14", "Junction area set by dose-uncontrolled e-beam (no PEC, no bias correction)",
                   "Systematic Ic error, all frequencies shifted", False),
)

__all__ = [
    "FORBIDDEN_COMBOS",
    "PROFILES",
    "ForbiddenCombo",
    "ProcessProfile",
    "get_profile",
    "list_profiles",
]
