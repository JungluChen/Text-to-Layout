"""DXF exporter — planar polygons for HFSS/CST/COMSOL/ADS/AutoCAD interchange."""

from __future__ import annotations

from typing import ClassVar

from textlayout.interchange.dxf import render_dxf
from textlayout.models import Geometry, Technology
from textlayout.ports.exporter import Exporter


class DxfExporter(Exporter):
    """Serialises closed Geometry IR polygons to ASCII DXF (micrometres)."""

    format: ClassVar[str] = "dxf"
    extension: ClassVar[str] = "dxf"

    def render(self, geometry: Geometry, tech: Technology) -> str:
        return render_dxf(geometry)
