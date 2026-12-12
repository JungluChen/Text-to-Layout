"""Layout DSL schemas.

The spec names are resolved lazily (PEP 562, see :mod:`textlayout._lazy`):
importing this package must not pay for every spec module — in particular
the desktop workbench only needs :class:`CPWSpec` at launch, and the CLI
only needs :class:`LayoutSpec` when it actually loads a spec file.
"""

from __future__ import annotations

from textlayout._lazy import lazy_getattr

__all__ = [
    "DSL_VERSION",
    "CPWEulerBendSpec",
    "CPWSpec",
    "GalleryCellSpec",
    "IDCSpec",
    "JosephsonJunctionSpec",
    "KeepOutRect",
    "LayoutSpec",
    "PerforationSpec",
    "ProcessTestStructureSpec",
    "QuarterWaveResonatorSpec",
    "SQUIDSpec",
    "SpiralInductorSpec",
]

__getattr__ = lazy_getattr(
    {
        "DSL_VERSION": ("textlayout.schemas.dsl.base", "DSL_VERSION"),
        "LayoutSpec": ("textlayout.schemas.dsl.base", "LayoutSpec"),
        "CPWSpec": ("textlayout.schemas.dsl.cpw", "CPWSpec"),
        "CPWEulerBendSpec": ("textlayout.schemas.dsl.euler_bend", "CPWEulerBendSpec"),
        "GalleryCellSpec": ("textlayout.schemas.dsl.gallery_cell", "GalleryCellSpec"),
        "IDCSpec": ("textlayout.schemas.dsl.idc", "IDCSpec"),
        "JosephsonJunctionSpec": ("textlayout.schemas.dsl.junction", "JosephsonJunctionSpec"),
        "KeepOutRect": ("textlayout.schemas.dsl.perforation", "KeepOutRect"),
        "PerforationSpec": ("textlayout.schemas.dsl.perforation", "PerforationSpec"),
        "ProcessTestStructureSpec": (
            "textlayout.schemas.dsl.process_test_structure",
            "ProcessTestStructureSpec",
        ),
        "QuarterWaveResonatorSpec": (
            "textlayout.schemas.dsl.resonator",
            "QuarterWaveResonatorSpec",
        ),
        "SpiralInductorSpec": ("textlayout.schemas.dsl.spiral", "SpiralInductorSpec"),
        "SQUIDSpec": ("textlayout.schemas.dsl.squid", "SQUIDSpec"),
    },
    globals(),
)
