"""Tests for CAD DRC checks against process profiles P1-P6.

Fixed reference geometry only — no solver runs, no fabricated data.
"""

from __future__ import annotations

import math

import pytest

from textlayout.cad import CadDocument, DrcContext
from textlayout.cad.drc import polygon_gap, polygon_min_width
from textlayout.cad.profiles import FORBIDDEN_COMBOS, get_profile, list_profiles
from textlayout.models import Polygon


def _doc_with_rects(*rects: tuple[float, float, float, float]) -> CadDocument:
    doc = CadDocument("drc")
    for x0, y0, x1, y1 in rects:
        doc.add_shape("rect", "M1", x0=x0, y0=y0, x1=x1, y1=y1)
    return doc


def test_profiles_p1_to_p6() -> None:
    profiles = list_profiles()
    assert [p.profile_id for p in profiles] == ["P1", "P2", "P3", "P4", "P5", "P6"]
    assert get_profile("p1").min_feature_um == 2.0
    assert get_profile("P3").min_spacing_um == 0.8
    assert get_profile("P5").confidence == "rough"
    assert len(FORBIDDEN_COMBOS) == 14
    assert sum(1 for c in FORBIDDEN_COMBOS if c.checkable) == 3


def test_polygon_gap_and_min_width_reference() -> None:
    a = Polygon("M1", ((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)))
    b = Polygon("M1", ((16.0, 0.0), (26.0, 0.0), (26.0, 10.0), (16.0, 10.0)))
    assert polygon_gap(a, b) == 6.0
    assert polygon_min_width(a) == 10.0
    thin = Polygon("M1", ((0.0, 0.0), (100.0, 0.0), (100.0, 1.0), (0.0, 1.0)))
    assert polygon_min_width(thin) == 1.0
    overlap = Polygon("M1", ((5.0, 5.0), (15.0, 5.0), (15.0, 15.0), (5.0, 15.0)))
    assert polygon_gap(a, overlap) == 0.0


def test_circle_min_width_is_diameter_not_chord() -> None:
    # Codex review on PR #115: a 64-gon circle of radius 10 um used to
    # measure ~0.98 um (vertex-to-nearby-edge chord) and fail P1; its
    # width is its diameter, ~19.98 um after tessellation.
    points = tuple(
        (10.0 * math.cos(2.0 * math.pi * i / 64), 10.0 * math.sin(2.0 * math.pi * i / 64))
        for i in range(64)
    )
    circle = Polygon("M1", points)
    assert polygon_min_width(circle) == pytest.approx(19.976, rel=1e-3)
    doc = CadDocument("circle")
    doc.add_shape("circle", "M1", cx=0.0, cy=0.0, r=10.0)
    assert doc.verify(get_profile("P1")).passed


def test_min_feature_p1() -> None:
    # 1 um-wide strip fails P1 (min feature 2 um) but passes P3 (1 um).
    doc = _doc_with_rects((0.0, 0.0, 100.0, 1.0))
    report = doc.verify(get_profile("P1"))
    assert not report.passed
    assert report.errors[0].rule_id == "min_feature"
    assert report.errors[0].value_um == 1.0
    assert report.errors[0].limit_um == 2.0
    assert doc.verify(get_profile("P3")).passed


def test_min_clearance_p1() -> None:
    # Two 10 um squares with a 1 um gap fail P1 (min spacing 2 um).
    doc = _doc_with_rects((0.0, 0.0, 10.0, 10.0), (11.0, 0.0, 21.0, 10.0))
    report = doc.verify(get_profile("P1"))
    assert not report.passed
    assert any(f.rule_id == "min_clearance" and f.value_um == 1.0 for f in report.errors)
    # Same geometry with a 6 um gap passes.
    doc = _doc_with_rects((0.0, 0.0, 10.0, 10.0), (16.0, 0.0, 26.0, 10.0))
    assert doc.verify(get_profile("P1")).passed


def test_cpw_gap_passes_p1() -> None:
    doc = CadDocument("cpw")
    doc.add_shape("cpw", "M1", x0=0.0, x1=1000.0, cy=0.0, w=10.0, gap=6.0, ground=100.0)
    report = doc.verify(get_profile("P1"))
    assert report.passed, [f.message for f in report.findings]


def test_empty_geometry_fails() -> None:
    doc = CadDocument("empty")
    report = doc.verify(get_profile("P1"))
    assert not report.passed
    assert report.errors[0].rule_id == "empty_geometry"


def test_f2_sputtered_liftoff_resist_ratio() -> None:
    doc = _doc_with_rects((0.0, 0.0, 10.0, 10.0))
    ctx = DrcContext(
        deposition="sputtering", patterning="lift-off",
        film_thickness_um=0.2, resist_thickness_um=0.5,
    )
    report = doc.verify(get_profile("P1"), ctx)
    assert any(f.rule_id == "lift_off_resist_ratio" for f in report.errors)
    # 0.6 um resist is exactly 3x the film: passes.
    ctx = DrcContext(
        deposition="sputtering", patterning="lift-off",
        film_thickness_um=0.2, resist_thickness_um=0.6,
    )
    assert doc.verify(get_profile("P1"), ctx).passed
    # Evaporation + lift-off does not trigger F2 at all.
    ctx = DrcContext(
        deposition="evaporation", patterning="lift-off",
        film_thickness_um=0.2, resist_thickness_um=0.5,
    )
    report = doc.verify(get_profile("P1"), ctx)
    assert not any(f.rule_id == "lift_off_resist_ratio" for f in report.errors)
    assert any("F2" in s for s in report.skipped)


def test_f3_wet_etch_min_feature() -> None:
    doc = _doc_with_rects((0.0, 0.0, 10.0, 0.3))
    ctx = DrcContext(patterning="wet-etch", film_thickness_um=0.2)
    report = doc.verify(get_profile("P1"), ctx)
    # 0.3 um < 2x film (0.4 um): F3 fires (and P1 min-feature also fires).
    assert any(f.rule_id == "wet_etch_min_feature" for f in report.errors)
    doc = _doc_with_rects((0.0, 0.0, 10.0, 10.0))
    assert doc.verify(get_profile("P1"), ctx).passed


def test_f13_dicing_keepout_is_warning() -> None:
    doc = _doc_with_rects((0.0, 0.0, 100.0, 100.0))
    ctx = DrcContext(chip_bounds_um=(0.0, 0.0, 5000.0, 5000.0))
    report = doc.verify(get_profile("P1"), ctx)
    assert report.passed  # warnings do not fail the document
    assert len(report.warnings) == 1
    assert report.warnings[0].rule_id == "dicing_keepout"
    assert report.warnings[0].value_um == 0.0
    # Geometry inset by 200 um clears the 100 um keep-out.
    doc = _doc_with_rects((200.0, 200.0, 300.0, 300.0))
    assert doc.verify(get_profile("P1"), ctx).warnings == []


def test_report_serialises() -> None:
    doc = _doc_with_rects((0.0, 0.0, 100.0, 1.0))
    payload = doc.verify(get_profile("P1")).to_dict()
    assert payload["schema"] == "textlayout.cad-drc.v1"
    assert payload["profile"] == "P1"
    assert payload["passed"] is False
    assert payload["errors"] == 1
