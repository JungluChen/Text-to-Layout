"""Research / evidence layer: first-principles models that justify a layout.

The first stage of the safe pipeline. Given a component and a physical target,
produce a :class:`ResearchReport` with equations, references, an analytical
estimate, design rationale, limitations, and a recommended simulation — the
evidence that explains *why* the geometry should work, before any EM solve.

Names are resolved lazily (PEP 562, see :mod:`textlayout._lazy`): importing
this package must not load the research engine — and, critically, importing
:mod:`textlayout.research.formulas` (a stdlib-only module the generators
need) must not drag the engine in through this ``__init__``.
"""

from __future__ import annotations

from textlayout._lazy import lazy_getattr

__all__ = [
    "Equation",
    "Reference",
    "ResearchReport",
    "has_research",
    "research",
    "research_components",
]

__getattr__ = lazy_getattr(
    {
        "has_research": ("textlayout.research.engine", "has_research"),
        "research": ("textlayout.research.engine", "research"),
        "research_components": ("textlayout.research.engine", "research_components"),
        "Equation": ("textlayout.research.models", "Equation"),
        "Reference": ("textlayout.research.models", "Reference"),
        "ResearchReport": ("textlayout.research.models", "ResearchReport"),
    },
    globals(),
)
