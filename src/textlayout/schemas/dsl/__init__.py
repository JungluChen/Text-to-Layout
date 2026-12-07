"""Layout DSL schemas."""

from __future__ import annotations

from textlayout.schemas.dsl.base import DSL_VERSION, LayoutSpec
from textlayout.schemas.dsl.cpw import CPWSpec
from textlayout.schemas.dsl.euler_bend import CPWEulerBendSpec
from textlayout.schemas.dsl.gallery_cell import GalleryCellSpec
from textlayout.schemas.dsl.idc import IDCSpec
from textlayout.schemas.dsl.junction import JosephsonJunctionSpec
from textlayout.schemas.dsl.perforation import KeepOutRect, PerforationSpec
from textlayout.schemas.dsl.process_test_structure import ProcessTestStructureSpec
from textlayout.schemas.dsl.resonator import QuarterWaveResonatorSpec
from textlayout.schemas.dsl.spiral import SpiralInductorSpec
from textlayout.schemas.dsl.squid import SQUIDSpec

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
