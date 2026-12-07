"""CAD package: desktop editing document + DRC against process profiles."""

from textlayout.cad.document import (
    CAD_DOCUMENT_SCHEMA,
    CadDocument,
    CadLayer,
    CadPort,
    CadShape,
    CadState,
)
from textlayout.cad.drc import DrcContext, DrcFinding, DrcReport, run_drc
from textlayout.cad.profiles import (
    FORBIDDEN_COMBOS,
    PROFILES,
    ForbiddenCombo,
    ProcessProfile,
    get_profile,
    list_profiles,
)

__all__ = [
    "CAD_DOCUMENT_SCHEMA",
    "FORBIDDEN_COMBOS",
    "PROFILES",
    "CadDocument",
    "CadLayer",
    "CadPort",
    "CadShape",
    "CadState",
    "DrcContext",
    "DrcFinding",
    "DrcReport",
    "ForbiddenCombo",
    "ProcessProfile",
    "get_profile",
    "list_profiles",
    "run_drc",
]
