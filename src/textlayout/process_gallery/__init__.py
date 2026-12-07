"""Process-aware design gallery: profiles, process-rule calculators, test structures.

A gallery entry is a layout *plus its premises*: the process profile it
was designed under, the parameters that profile states as sourced ranges,
and the DRC-style checks that pass or fail under those premises. Nothing
here claims fabrication readiness — every shipped PDK is illustrative,
so every gallery entry stays ``NOT_FABRICATION_READY`` and every verdict
is at most ``PARTIAL`` (geometry + DRC, no solver, no measured anchor).
"""

from textlayout.process_gallery.models import (
    CONFIDENCE_ROUGH,
    CONFIDENCE_TYPICAL,
    CONFIDENCE_WELL_ESTABLISHED,
    FORBIDDEN_COMBOS,
    PROFILE_SCHEMA,
    ForbiddenCombo,
    ProcessProfile,
    SourcedRange,
)
from textlayout.process_gallery.profiles import (
    P1,
    P2,
    P3,
    P4,
    P5,
    P6,
    PROFILES,
    get_profile,
    profile_to_pdk,
)
from textlayout.process_gallery.rules import (
    EvaporationStepResult,
    GalleryResult,
    LiftOffResult,
    OverlayOverlapResult,
    WetEtchResult,
    evaporation_step_check,
    lift_off_check,
    overlay_overlap_check,
    wet_etch_check,
)

__all__ = [
    "CONFIDENCE_ROUGH",
    "CONFIDENCE_TYPICAL",
    "CONFIDENCE_WELL_ESTABLISHED",
    "FORBIDDEN_COMBOS",
    "P1",
    "P2",
    "P3",
    "P4",
    "P5",
    "P6",
    "PROFILES",
    "PROFILE_SCHEMA",
    "EvaporationStepResult",
    "ForbiddenCombo",
    "GalleryResult",
    "LiftOffResult",
    "OverlayOverlapResult",
    "ProcessProfile",
    "SourcedRange",
    "WetEtchResult",
    "evaporation_step_check",
    "get_profile",
    "lift_off_check",
    "overlay_overlap_check",
    "profile_to_pdk",
    "wet_etch_check",
]
