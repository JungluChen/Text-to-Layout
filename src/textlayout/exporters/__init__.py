"""Exporters: Geometry IR → output artifacts (GDS, DXF, SVG, PNG, JSON).

Exporter classes are resolved lazily (PEP 562, see :mod:`textlayout._lazy`):
importing this package must not load every exporter — :func:`default_exporters`
imports them locally when the full set is actually needed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from textlayout._lazy import lazy_getattr

if TYPE_CHECKING:  # pragma: no cover - annotations only; runtime names are lazy
    from textlayout.ports.exporter import Exporter

__all__ = [
    "DxfExporter",
    "Exporter",
    "GdsExporter",
    "JsonExporter",
    "PngExporter",
    "SvgExporter",
    "default_exporters",
]

__getattr__ = lazy_getattr(
    {
        "DxfExporter": ("textlayout.exporters.dxf_exporter", "DxfExporter"),
        "Exporter": ("textlayout.ports.exporter", "Exporter"),
        "GdsExporter": ("textlayout.exporters.gds_exporter", "GdsExporter"),
        "JsonExporter": ("textlayout.exporters.json_exporter", "JsonExporter"),
        "PngExporter": ("textlayout.exporters.png_exporter", "PngExporter"),
        "SvgExporter": ("textlayout.exporters.svg_exporter", "SvgExporter"),
    },
    globals(),
)


def default_exporters() -> dict[str, Exporter]:
    """Build the built-in exporter map keyed by format name."""
    from textlayout.exporters.dxf_exporter import DxfExporter
    from textlayout.exporters.gds_exporter import GdsExporter
    from textlayout.exporters.json_exporter import JsonExporter
    from textlayout.exporters.png_exporter import PngExporter
    from textlayout.exporters.svg_exporter import SvgExporter

    exporters: list[Exporter] = [
        GdsExporter(),
        DxfExporter(),
        JsonExporter(),
        SvgExporter(),
        PngExporter(),
    ]
    return {exp.format: exp for exp in exporters}
