"""The deterministic geometry engine (DSL → Geometry IR).

The engine names are resolved lazily (PEP 562, see :mod:`textlayout._lazy`)
so importing this package does not pull in the generator registry or the
DSL schemas until the engine is actually used.
"""

from __future__ import annotations

from textlayout._lazy import lazy_getattr

__all__ = ["BuildResult", "GeometryEngine"]

__getattr__ = lazy_getattr(
    {
        "BuildResult": ("textlayout.geometry.engine", "BuildResult"),
        "GeometryEngine": ("textlayout.geometry.engine", "GeometryEngine"),
    },
    globals(),
)
