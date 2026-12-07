"""CAD package: desktop editing document + DRC against process profiles.

Names are resolved lazily (PEP 562, see :mod:`textlayout._lazy`) so importing
this package does not load the document/DRC/profile modules until one of
them is actually used.
"""

from __future__ import annotations

from textlayout._lazy import lazy_getattr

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

__getattr__ = lazy_getattr(
    {
        "CAD_DOCUMENT_SCHEMA": ("textlayout.cad.document", "CAD_DOCUMENT_SCHEMA"),
        "CadDocument": ("textlayout.cad.document", "CadDocument"),
        "CadLayer": ("textlayout.cad.document", "CadLayer"),
        "CadPort": ("textlayout.cad.document", "CadPort"),
        "CadShape": ("textlayout.cad.document", "CadShape"),
        "CadState": ("textlayout.cad.document", "CadState"),
        "DrcContext": ("textlayout.cad.drc", "DrcContext"),
        "DrcFinding": ("textlayout.cad.drc", "DrcFinding"),
        "DrcReport": ("textlayout.cad.drc", "DrcReport"),
        "run_drc": ("textlayout.cad.drc", "run_drc"),
        "FORBIDDEN_COMBOS": ("textlayout.cad.profiles", "FORBIDDEN_COMBOS"),
        "PROFILES": ("textlayout.cad.profiles", "PROFILES"),
        "ForbiddenCombo": ("textlayout.cad.profiles", "ForbiddenCombo"),
        "ProcessProfile": ("textlayout.cad.profiles", "ProcessProfile"),
        "get_profile": ("textlayout.cad.profiles", "get_profile"),
        "list_profiles": ("textlayout.cad.profiles", "list_profiles"),
    },
    globals(),
)
