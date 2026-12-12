"""Knowledge layer: process/PDK data, device libraries, physics references.

Names are resolved lazily (PEP 562, see :mod:`textlayout._lazy`) so importing
this package does not load the technology library until it is actually used.
"""

from __future__ import annotations

from textlayout._lazy import lazy_getattr

__all__ = ["GENERIC_2METAL", "TechnologyLibrary", "default_technology_library"]

__getattr__ = lazy_getattr(
    {
        "GENERIC_2METAL": ("textlayout.knowledge.technology_library", "GENERIC_2METAL"),
        "TechnologyLibrary": (
            "textlayout.knowledge.technology_library",
            "TechnologyLibrary",
        ),
        "default_technology_library": (
            "textlayout.knowledge.technology_library",
            "default_technology_library",
        ),
    },
    globals(),
)
