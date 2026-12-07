"""The six process profiles (research file §9, P1–P6) as typed data.

Every number is a sourced range from
``~/workspace/goals/text-to-layout-q1/files/process-profiles-research.md``.
A profile is the *premise* a gallery layout is designed under; it projects
to a :class:`textlayout.pdk.models.PDK` via :func:`profile_to_pdk` so the
real DRC deck can check gallery geometry. The projection carries only what
the PDK schema can express (layers, min width/spacing, substrate,
thickness); the rest of the process knowledge (methods, undercut,
forbidden combos, what the profile cannot do) stays on the profile.
"""

from __future__ import annotations

from textlayout.pdk.models import (
    PDK,
    PDKGrid,
    PDKLayer,
    PDKSeparation,
    PDKSubstrate,
)
from textlayout.process_gallery.models import (
    CONFIDENCE_ROUGH,
    CONFIDENCE_TYPICAL,
    CONFIDENCE_WELL_ESTABLISHED,
    ProcessProfile,
    SourcedRange,
)

# ---------------------------------------------------------------------------
# P1 — University optical-lithography evaporation lab (baseline teaching)
# ---------------------------------------------------------------------------
P1 = ProcessProfile(
    id="P1",
    name="University optical-lithography evaporation lab",
    description=(
        "The most common university qubit lab: optical lithography for circuits, "
        "e-beam only for junctions, Al evaporation + lift-off throughout."
    ),
    substrate="High-ρ intrinsic Si (100), >10 kΩ·cm, 525 µm; HF dip 1% 60 s + 300 °C bake",
    deposition_method="E-beam evaporated Al, rate 0.5 nm/s, base pressure <1e-7 Torr",
    lithography_method="Contact mask aligner, i-line, resolution 1–2 µm",
    junction_method="Dolan bridge, 100 nm bridge; 30 nm Al + static oxidation 1 mbar O₂ × 10 min + 50 nm Al",
    patterning_method="Lift-off, hot NMP; resist ≥ 3× metal",
    min_feature_um=SourcedRange(
        low=2.0, high=2.0, unit="µm",
        source="Research §9 P1; contact lithography 1–2 µm (Rogue Valley guide)",
        confidence=CONFIDENCE_WELL_ESTABLISHED,
    ),
    min_spacing_um=SourcedRange(
        low=2.0, high=2.0, unit="µm",
        source="Research §9 P1",
        confidence=CONFIDENCE_WELL_ESTABLISHED,
    ),
    overlay_um=SourcedRange(
        low=0.5, high=0.5, unit="µm",
        source="Research §3a: mask-aligner overlay ±0.5 µm",
        confidence=CONFIDENCE_TYPICAL,
    ),
    film_thickness_nm=SourcedRange(
        low=100.0, high=400.0, unit="nm",
        source="Research §2: Al circuit film 100–400 nm; Bal et al. 2021 ~200 nm",
        confidence=CONFIDENCE_WELL_ESTABLISHED,
    ),
    undercut_um=SourcedRange(
        low=0.5, high=1.0, unit="µm",
        source="Research §3b: bilayer resist undercut ~0.5–1 µm; Bal et al. 0.7 µm",
        confidence=CONFIDENCE_WELL_ESTABLISHED,
    ),
    resist_to_metal_ratio=3.0,
    junction_area_um2=SourcedRange(
        low=0.04, high=0.25, unit="µm²",
        source="Research §9 P1: 0.04–0.25 µm² (200×200 nm nominal)",
        confidence=CONFIDENCE_TYPICAL,
    ),
    ic_spread_pct=SourcedRange(
        low=2.0, high=2.0, unit="%",
        source="Research §9 P1: ~2% RSD chip-scale (good lab)",
        confidence=CONFIDENCE_TYPICAL,
    ),
    target_specs="Transmon f 4–6 GHz, Qi ~1e6, T1 50–150 µs",
    cannot_do=[
        "Sub-µm circuit features",
        "Wafer-scale uniformity",
        "TSVs",
    ],
    forbidden_combo_ids=["F1", "F2", "F3", "F4", "F5", "F6", "F7", "F13", "F14"],
    sources=[
        "Kreikebaum et al. 2020 (arXiv:1909.09165)",
        "Bal et al. 2021 (arXiv:2005.10908)",
        "Verjauw et al. 2024 (arXiv:2403.00723)",
        "Rogue Valley Microdevices photolithography / evaporation guides",
    ],
    pdk_name="gallery_p1_evaporation_optical",
)

# ---------------------------------------------------------------------------
# P2 — E-beam Manhattan junction lab (wafer-scale uniformity)
# ---------------------------------------------------------------------------
P2 = ProcessProfile(
    id="P2",
    name="E-beam Manhattan junction lab",
    description=(
        "As P1 but Manhattan (bridgeless) junctions, dynamic oxidation, and "
        "uniformity control — the Kreikebaum / Muthusubramanian route."
    ),
    substrate="High-ρ intrinsic Si (100), >8 kΩ·cm, 100/150 mm wafers",
    deposition_method="E-beam evaporated Al 200 nm",
    lithography_method="Contact/stepper optical for circuits (min feature 1 µm); 100 kV e-beam for junctions",
    junction_method="Manhattan (bridgeless), 100 kV e-beam; dynamic O₂ oxidation, calibrated dose → Jc",
    patterning_method="Lift-off, hot NMP; ultrasonically assisted development, uniform O₂ ashing",
    min_feature_um=SourcedRange(
        low=1.0, high=1.0, unit="µm",
        source="Research §9 P2: circuit min feature 1 µm",
        confidence=CONFIDENCE_TYPICAL,
    ),
    min_spacing_um=SourcedRange(
        low=1.0, high=1.0, unit="µm",
        source="Research §9 P2 (stepper optical); e-beam overlay <20–50 nm for junctions",
        confidence=CONFIDENCE_TYPICAL,
    ),
    overlay_um=SourcedRange(
        low=0.02, high=0.05, unit="µm",
        source="Research §3b: e-beam overlay <20 nm (good tool), <50 nm (typical)",
        confidence=CONFIDENCE_WELL_ESTABLISHED,
    ),
    film_thickness_nm=SourcedRange(
        low=100.0, high=400.0, unit="nm",
        source="Research §2: Al circuit film 100–400 nm",
        confidence=CONFIDENCE_WELL_ESTABLISHED,
    ),
    undercut_um=SourcedRange(
        low=0.5, high=1.0, unit="µm",
        source="Research §3b: bilayer resist undercut ~0.5–1 µm",
        confidence=CONFIDENCE_WELL_ESTABLISHED,
    ),
    resist_to_metal_ratio=3.0,
    junction_area_um2=SourcedRange(
        low=0.1, high=0.5, unit="µm²",
        source="Research §9 P2",
        confidence=CONFIDENCE_TYPICAL,
    ),
    ic_spread_pct=SourcedRange(
        low=1.8, high=3.5, unit="%",
        source="Research §9 P2: 1.8% chip / <3.5% wafer RSD (Kreikebaum et al. 2020)",
        confidence=CONFIDENCE_WELL_ESTABLISHED,
    ),
    target_specs="Multi-qubit chips, f targeting ±50 MHz (enables laser-anneal trimming, 300 MHz range), T1 100 µs+",
    cannot_do=[
        "TSV substrates without re-validation",
        "Sub-100 nm junctions without dose/PEC control",
    ],
    forbidden_combo_ids=["F1", "F2", "F3", "F5", "F6", "F9", "F11", "F13", "F14"],
    sources=[
        "Kreikebaum et al. 2020 (arXiv:1909.09165)",
        "Muthusubramanian et al. 2024, QST 9, 025006",
        "Sci. Rep. 2026, doi:10.1038/s41598-026-70944-1",
    ],
    pdk_name="gallery_p2_manhattan_ebeam",
)

# ---------------------------------------------------------------------------
# P3 — Sputtered Nb etch fab (foundry-style Nb trilayer)
# ---------------------------------------------------------------------------
P3 = ProcessProfile(
    id="P3",
    name="Sputtered Nb etch fab",
    description=(
        "Sputtered Nb, etched (not lift-off) patterning, optical lithography "
        "throughout — the SIMIT / Nb-trilayer route. Scalable, no e-beam needed."
    ),
    substrate="High-ρ Si or c-plane sapphire",
    deposition_method="Sputtered Nb 150–300 nm (DC magnetron); or NbTiN 160–300 nm",
    lithography_method="i-line/KrF stepper, 248 nm (Canon FPA-3000 EX4 class)",
    junction_method="Nb/Al-AlOₓ/Nb trilayer, sputtered in situ; Jc up to 15 kA/cm²",
    patterning_method="ICP Cl₂ or SF₆ RIE for Nb; RIE CF₄ for SiO₂; F etch selective against Al",
    min_feature_um=SourcedRange(
        low=0.5, high=1.0, unit="µm",
        source="Research §9 P3; SIMIT Nb04 table: min feature 0.5–1.6 µm per layer",
        confidence=CONFIDENCE_WELL_ESTABLISHED,
    ),
    min_spacing_um=SourcedRange(
        low=0.8, high=1.0, unit="µm",
        source="Research §9 P3; SIMIT Nb04 table: min space 0.8–2.0 µm",
        confidence=CONFIDENCE_WELL_ESTABLISHED,
    ),
    overlay_um=SourcedRange(
        low=0.05, high=0.1, unit="µm",
        source="Research §3a: stepper overlay ~50–100 nm",
        confidence=CONFIDENCE_TYPICAL,
    ),
    film_thickness_nm=SourcedRange(
        low=150.0, high=300.0, unit="nm",
        source="Research §2/§9 P3: sputtered Nb 150–300 nm (SIMIT Nb04)",
        confidence=CONFIDENCE_WELL_ESTABLISHED,
    ),
    undercut_um=SourcedRange(
        low=0.0, high=0.0, unit="µm",
        source="Etched process — no lift-off undercut; dry-etch sidewall ~85°",
        confidence=CONFIDENCE_TYPICAL,
    ),
    resist_to_metal_ratio=3.0,
    junction_area_um2=SourcedRange(
        low=0.25, high=0.36, unit="µm²",
        source="Research §5: Nb trilayer 500×600 nm (Anferov et al. 2024)",
        confidence=CONFIDENCE_TYPICAL,
    ),
    ic_spread_pct=SourcedRange(
        low=3.0, high=5.0, unit="%",
        source="Research §9 P3: ~3–5% (optical CD control worse than e-beam)",
        confidence=CONFIDENCE_TYPICAL,
    ),
    target_specs="Transmon f 4–8 GHz (up to 24 GHz with Nb trilayer), Q ~1e5–1e6, T1 up to 62 µs (all-Nb)",
    cannot_do=[
        "Sub-500 nm junctions",
        "Al-style shadow evaporation",
        "Low-loss without dielectric removal",
    ],
    forbidden_combo_ids=["F3", "F5", "F6", "F8", "F12", "F13"],
    sources=[
        "SIMIT Nb04 process table",
        "Anferov et al. 2024 (arXiv:2306.05883)",
        "Adelerhof et al. 1993, Physica C 209",
    ],
    pdk_name="gallery_p3_nb_trilayer",
)

# ---------------------------------------------------------------------------
# P4 — Tantalum-on-sapphire high-coherence lab
# ---------------------------------------------------------------------------
P4 = ProcessProfile(
    id="P4",
    name="Tantalum-on-sapphire high-coherence lab",
    description=(
        "Ta base layer + sapphire, aggressive cleaning — the Place et al. "
        "route; highest published 2D transmon coherence at publication."
    ),
    substrate="C-plane sapphire, 430 µm; solvent + O₂ plasma clean",
    deposition_method="Sputtered Ta (α-phase), 100–200 nm; Tc ~4.4 K",
    lithography_method="Optical (min feature ~1 µm) + e-beam for junctions",
    junction_method="Al/AlOₓ/Al Dolan or Manhattan, as P1/P2",
    patterning_method="Photolithography + wet chemical etch (Place) or ICP/RIE dry etch (Wang 2022)",
    min_feature_um=SourcedRange(
        low=1.0, high=1.0, unit="µm",
        source="Research §9 P4: optical min feature ~1 µm",
        confidence=CONFIDENCE_TYPICAL,
    ),
    min_spacing_um=SourcedRange(
        low=1.0, high=1.0, unit="µm",
        source="Research §9 P4",
        confidence=CONFIDENCE_TYPICAL,
    ),
    overlay_um=SourcedRange(
        low=0.05, high=0.5, unit="µm",
        source="Research §3a/§3b: stepper 50–100 nm; mask aligner ±0.5 µm",
        confidence=CONFIDENCE_TYPICAL,
    ),
    film_thickness_nm=SourcedRange(
        low=100.0, high=200.0, unit="nm",
        source="Research §9 P4: sputtered Ta 100–200 nm; Wang et al. 2022: 120 nm",
        confidence=CONFIDENCE_WELL_ESTABLISHED,
    ),
    undercut_um=SourcedRange(
        low=0.5, high=1.0, unit="µm",
        source="Research §3b: bilayer resist undercut ~0.5–1 µm (junction step)",
        confidence=CONFIDENCE_WELL_ESTABLISHED,
    ),
    resist_to_metal_ratio=3.0,
    junction_area_um2=SourcedRange(
        low=0.04, high=0.5, unit="µm²",
        source="Research §9 P4: junctions as P1/P2",
        confidence=CONFIDENCE_TYPICAL,
    ),
    ic_spread_pct=None,
    target_specs="T1 200–500 µs (Ta-on-sapphire); Q up to 1e7",
    cannot_do=[
        "Si-substrate processing (Ta phase control on Si is hard — β-Ta risk)",
        "Cheap/fast iteration",
    ],
    forbidden_combo_ids=["F1", "F3", "F5", "F6", "F13", "F14"],
    sources=[
        "Place et al. 2021, Nat. Commun. 12, 1779",
        "Wang et al. 2022, npj Quantum Inf. 8, 11",
    ],
    pdk_name="gallery_p4_ta_sapphire",
)

# ---------------------------------------------------------------------------
# P5 — Tantalum-on-silicon wafer-scale lab (record profile)
# ---------------------------------------------------------------------------
P5 = ProcessProfile(
    id="P5",
    name="Tantalum-on-silicon wafer-scale lab",
    description=(
        "Ta on high-ρ Si — the Crowley et al. 2025 record (T1 up to 1.68 ms, "
        "Q up to 2.5×10⁷). Highest performance, hardest materials control. "
        "All numbers are lab-record, not typical."
    ),
    substrate="High-ρ intrinsic Si; native oxide cleared, Ta grown directly on Si",
    deposition_method="Sputtered Ta, α-phase control on Si (seed/anneal critical)",
    lithography_method="Optical + e-beam for junctions (as P4)",
    junction_method="Al/AlOₓ/Al, low-contamination deposition",
    patterning_method="Etch (as P4); α-phase control is the hard step",
    min_feature_um=SourcedRange(
        low=1.0, high=1.0, unit="µm",
        source="Research §9 P5 (as P4); record device geometry not dimensioned in the paper",
        confidence=CONFIDENCE_ROUGH,
    ),
    min_spacing_um=SourcedRange(
        low=1.0, high=1.0, unit="µm",
        source="Research §9 P5 (as P4)",
        confidence=CONFIDENCE_ROUGH,
    ),
    overlay_um=SourcedRange(
        low=0.05, high=0.5, unit="µm",
        source="Research §3a/§3b (as P4)",
        confidence=CONFIDENCE_TYPICAL,
    ),
    film_thickness_nm=SourcedRange(
        low=100.0, high=200.0, unit="nm",
        source="Research §9 P5 (as P4)",
        confidence=CONFIDENCE_ROUGH,
    ),
    undercut_um=SourcedRange(
        low=0.5, high=1.0, unit="µm",
        source="Research §3b (junction step, as P4)",
        confidence=CONFIDENCE_TYPICAL,
    ),
    resist_to_metal_ratio=3.0,
    junction_area_um2=SourcedRange(
        low=0.04, high=0.5, unit="µm²",
        source="Research §9 P5: junctions as P1/P2",
        confidence=CONFIDENCE_ROUGH,
    ),
    ic_spread_pct=None,
    target_specs="Q up to 2.5×10⁷, T1 up to 1.68 ms, single-qubit gates 99.994% — RECORD, not typical",
    cannot_do=[
        "Routine reproduction yet — α-Ta-on-Si growth is the hard step",
    ],
    forbidden_combo_ids=["F1", "F3", "F5", "F6", "F13", "F14"],
    sources=[
        "Crowley et al. 2025 (arXiv:2503.14798)",
    ],
    pdk_name="gallery_p5_ta_silicon",
)

# ---------------------------------------------------------------------------
# P6 — Overlap-junction minimal-infrastructure lab
# ---------------------------------------------------------------------------
P6 = ProcessProfile(
    id="P6",
    name="Overlap-junction minimal-infrastructure lab",
    description=(
        "Photolithography-only junctions, no e-beam evaporator needed for "
        "junctions — the Fermilab/SQMS route. Good for teaching and "
        "amplifier devices."
    ),
    substrate="Intrinsic Si 76 mm, native oxide",
    deposition_method="Evaporated Al ~200 nm, base pressure ~2.7e-5 Pa",
    lithography_method="Optical only (2 photolithography steps for junctions)",
    junction_method="Overlap; Ar RF-plasma clean + controlled O₂ oxidation; PMMA protective layer vs TMAH developer",
    patterning_method="Lift-off; undercut ~0.7 µm (LOR process)",
    min_feature_um=SourcedRange(
        low=1.0, high=2.0, unit="µm",
        source="Research §9 P6 / §3a: optical 1–2 µm",
        confidence=CONFIDENCE_WELL_ESTABLISHED,
    ),
    min_spacing_um=SourcedRange(
        low=2.0, high=2.0, unit="µm",
        source="Research §9 P6 (optical); lift-off min spacing ~2× resist thickness (rule of thumb)",
        confidence=CONFIDENCE_ROUGH,
    ),
    overlay_um=SourcedRange(
        low=0.5, high=1.0, unit="µm",
        source="Research §3a: mask-aligner overlay ±0.5 µm (manual), ±0.2–0.5 µm with good marks",
        confidence=CONFIDENCE_TYPICAL,
    ),
    film_thickness_nm=SourcedRange(
        low=200.0, high=200.0, unit="nm",
        source="Research §9 P6: evaporated Al ~200 nm (Bal et al. 2021)",
        confidence=CONFIDENCE_WELL_ESTABLISHED,
    ),
    undercut_um=SourcedRange(
        low=0.7, high=0.7, unit="µm",
        source="Research §9 P6: ~0.7 µm undercut (LOR process, Bal et al. 2021)",
        confidence=CONFIDENCE_WELL_ESTABLISHED,
    ),
    resist_to_metal_ratio=3.0,
    junction_area_um2=SourcedRange(
        low=0.5, high=5.0, unit="µm²",
        source="Research §9 P6: µm-scale junctions (0.5–5 µm²)",
        confidence=CONFIDENCE_TYPICAL,
    ),
    ic_spread_pct=None,
    target_specs="JPAs with ~30 dB gain; qubits with long coherence (sub-µm version)",
    cannot_do=[
        "Sub-µm junctions without e-beam",
        "Tight Ic spread at µm scale (area control by optical CD)",
    ],
    forbidden_combo_ids=["F1", "F2", "F3", "F6", "F13"],
    sources=[
        "Bal et al. 2021 (arXiv:2005.10908)",
    ],
    pdk_name="gallery_p6_overlap_junction",
)

PROFILES: dict[str, ProcessProfile] = {
    profile.id: profile for profile in (P1, P2, P3, P4, P5, P6)
}


def get_profile(profile_id: str) -> ProcessProfile:
    """Return the profile with this id, or raise KeyError."""
    try:
        return PROFILES[profile_id]
    except KeyError:
        raise KeyError(
            f"unknown process profile {profile_id!r}; have {sorted(PROFILES)}"
        ) from None


def profile_to_pdk(profile: ProcessProfile) -> PDK:
    """Project a profile down to a PDK the real DRC deck can check.

    Only what the PDK schema expresses is carried over: layer min
    width/spacing from the profile ranges (worst case — the *largest*
    min feature, so a layout passing this DRC passes the whole range),
    substrate permittivity, film thickness, and a layer-separation rule
    from the overlay tolerance (two layers that must not overlap must
    stay at least one overlay apart where the design avoids overlap).
    The profile remains the source of truth for methods, undercut,
    forbidden combos, and what the process cannot do.
    """
    min_feature = profile.min_feature_um.high
    min_spacing = profile.min_spacing_um.high
    sapphire = "sapphire" in profile.substrate.lower()
    junction_min_um = max(0.1, profile.junction_area_um2.low**0.5)
    return PDK(
        name=profile.pdk_name,
        version=profile.pdk_version,
        foundry_validated=False,
        calibration_status="illustrative",
        source=(
            f"Projected from process profile {profile.id} ({profile.name}); "
            "illustrative only — see process-profiles-research.md §9. "
            + "; ".join(profile.sources)
        ),
        grid=PDKGrid(
            grid_nm=5.0,
            default_min_spacing_um=min_spacing,
            default_min_width_um=min_feature,
        ),
        layers=[
            PDKLayer(
                name="M1", purpose="metal", gds_layer=1, gds_datatype=0,
                min_width_um=min_feature, min_spacing_um=min_spacing,
                thickness_nm=profile.film_thickness_nm.low,
            ),
            PDKLayer(
                name="M2", purpose="metal", gds_layer=2, gds_datatype=0,
                min_width_um=min_feature, min_spacing_um=min_spacing,
                thickness_nm=profile.film_thickness_nm.low,
            ),
            PDKLayer(
                name="JJ", purpose="junction", gds_layer=3, gds_datatype=0,
                min_width_um=junction_min_um, min_spacing_um=0.2,
            ),
            PDKLayer(
                name="GND", purpose="ground", gds_layer=10, gds_datatype=0,
                min_width_um=min_feature, min_spacing_um=min_spacing,
            ),
            PDKLayer(
                name="TEXT", purpose="text", gds_layer=63, gds_datatype=0,
                min_width_um=1.0, min_spacing_um=1.0,
            ),
        ],
        substrate=PDKSubstrate(
            material="c-plane sapphire" if sapphire else "high-resistivity silicon",
            epsilon_r=10.0 if sapphire else 11.9,
            loss_tangent=1.0e-6,
            thickness_um=430.0 if sapphire else 525.0,
        ),
        junction_process=None,
        separations=[
            PDKSeparation(
                a="M1", b="M2", min_um=profile.overlay_um.high,
                rule_id=f"{profile.id}.M1_M2_AVOIDANCE",
                description=(
                    "Where the design avoids M1/M2 overlap (evaporation step "
                    "rule F1), the layers must stay at least one overlay apart."
                ),
            ),
        ],
        notes=[
            f"Projected from process profile {profile.id}; illustrative only.",
            "A clean DRC against this PDK is a geometry check, not a fabrication signoff.",
        ],
    )
