"""Device generators (plugins) and the registry that discovers them.

Generator names are resolved lazily (PEP 562, see :mod:`textlayout._lazy`):
importing this package must not load every generator — each one pulls its
own research formulas and schemas, and the desktop workbench only needs
:class:`CPWGenerator` at launch.
"""

from __future__ import annotations

from textlayout._lazy import lazy_getattr

__all__ = [
    "ENTRY_POINT_GROUP",
    "CPWGenerator",
    "GeneratorRegistry",
    "IDCGenerator",
    "QuarterWaveResonatorGenerator",
    "SQUIDGenerator",
    "SpiralInductorGenerator",
    "default_registry",
]

__getattr__ = lazy_getattr(
    {
        "CPWGenerator": ("textlayout.generators.cpw", "CPWGenerator"),
        "IDCGenerator": ("textlayout.generators.idc", "IDCGenerator"),
        "QuarterWaveResonatorGenerator": (
            "textlayout.generators.resonator",
            "QuarterWaveResonatorGenerator",
        ),
        "ENTRY_POINT_GROUP": ("textlayout.generators.registry", "ENTRY_POINT_GROUP"),
        "GeneratorRegistry": ("textlayout.generators.registry", "GeneratorRegistry"),
        "default_registry": ("textlayout.generators.registry", "default_registry"),
        "SpiralInductorGenerator": (
            "textlayout.generators.spiral",
            "SpiralInductorGenerator",
        ),
        "SQUIDGenerator": ("textlayout.generators.squid", "SQUIDGenerator"),
    },
    globals(),
)
