"""Tests for the CAD editing document (layers, shapes, undo/redo, state).

Fixed reference geometry only — no solver runs, no fabricated data.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from textlayout.cad import CadDocument, CadLayer, CadPort
from textlayout.cad.profiles import get_profile


def test_layers_visible_locked() -> None:
    doc = CadDocument("demo")
    assert [layer.name for layer in doc.layers] == ["M1"]
    doc.add_layer(CadLayer("M2"))
    doc.set_layer("M2", locked=True)
    with pytest.raises(ValueError, match="locked"):
        doc.add_shape("rect", "M2", x0=0.0, y0=0.0, x1=10.0, y1=10.0)
    doc.set_layer("M2", locked=False)
    shape = doc.add_shape("rect", "M2", x0=0.0, y0=0.0, x1=10.0, y1=10.0)
    assert shape.shape_id == "shape-1"
    assert len(doc.to_geometry().polygons) == 1


def test_rect_and_snap() -> None:
    doc = CadDocument("demo", grid_um=1.0)
    shape = doc.add_shape("rect", "M1", x0=0.4, y0=0.4, x1=10.4, y1=5.4)
    assert doc.snap(10.4) == 10.0
    assert doc.snap(10.6) == 11.0
    poly = shape.to_polygons()[0]
    assert poly.points[0] == (0.4, 0.4)  # rect params are not snapped on add
    doc.add_polygon("M1", [(0.4, 0.4), (10.4, 0.4), (10.4, 5.4)])
    assert doc.shapes[1].points[0] == (0.0, 0.0)  # polygon vertices snap
    assert doc.shapes[1].points[1] == (10.0, 0.0)


def test_cpw_primitive_geometry() -> None:
    doc = CadDocument("cpw")
    shape = doc.add_shape(
        "cpw", "M1", x0=0.0, x1=1000.0, cy=0.0, w=10.0, gap=6.0, ground=100.0
    )
    polys = shape.to_polygons()
    assert len(polys) == 3
    # Centre strip is 10 um wide; grounds start 6 um beyond each edge.
    assert polys[0].bbox.height == 10.0
    assert polys[1].bbox.ymin == 11.0
    assert polys[2].bbox.ymax == -11.0
    assert polys[0].bbox.width == 1000.0


def test_transmon_primitive_geometry() -> None:
    doc = CadDocument("transmon")
    shape = doc.add_shape(
        "transmon", "M1", cx=0.0, cy=0.0, pad_w=200.0, pad_h=100.0, gap=30.0, jj_w=20.0, jj_h=30.0
    )
    polys = shape.to_polygons()
    assert len(polys) == 3
    left, right, junction = polys
    assert left.bbox.xmax == -15.0
    assert right.bbox.xmin == 15.0
    assert junction.layer == "JJ"  # the technology's junction layer, not "M1_JJ"
    assert junction.bbox.width == 20.0
    assert junction.bbox.height == 30.0


def test_circle_tessellation_is_deterministic() -> None:
    doc = CadDocument("circle")
    shape = doc.add_shape("circle", "M1", cx=0.0, cy=0.0, r=5.0)
    first = shape.to_polygons()[0].points
    assert len(first) == 64
    assert first[0] == (5.0, 0.0)
    # Re-exporting the same shape gives identical vertices.
    assert shape.to_polygons()[0].points == first


def test_move_resize_delete_and_undo_redo() -> None:
    doc = CadDocument("edit")
    shape = doc.add_shape("rect", "M1", x0=0.0, y0=0.0, x1=10.0, y1=10.0)
    moved = doc.move_shape(shape.shape_id, 5.0, -2.0)
    assert moved.params["x0"] == 5.0 and moved.params["y1"] == 8.0
    resized = doc.resize_shape(shape.shape_id, scale=2.0)
    assert resized.params["x0"] == 0.0 and resized.params["x1"] == 20.0
    assert doc.can_undo and not doc.can_redo
    assert doc.undo()
    assert doc.shapes[0].params["x1"] == 15.0  # back to moved state
    assert doc.undo()
    assert doc.shapes[0].params["x1"] == 10.0  # back to original
    assert doc.redo()
    assert doc.shapes[0].params["x1"] == 15.0
    doc.delete_shape(shape.shape_id)
    assert doc.shapes == []
    assert doc.undo()
    assert len(doc.shapes) == 1
    assert doc.redo()
    assert doc.shapes == []


def test_measure() -> None:
    doc = CadDocument("measure")
    shape = doc.add_shape("rect", "M1", x0=0.0, y0=0.0, x1=30.0, y1=40.0)
    assert doc.measure_distance((0.0, 0.0), (30.0, 40.0)) == 50.0
    measured = doc.measure_shape(shape.shape_id)
    assert measured == {"width_um": 30.0, "height_um": 40.0, "bbox_area_um2": 1200.0}


def test_hidden_layer_excluded_from_geometry() -> None:
    doc = CadDocument("layers")
    doc.add_shape("rect", "M1", x0=0.0, y0=0.0, x1=10.0, y1=10.0)
    doc.add_layer(CadLayer("M2"))
    doc.add_shape("rect", "M2", x0=0.0, y0=0.0, x1=10.0, y1=10.0)
    assert len(doc.to_geometry().polygons) == 2
    doc.set_layer("M2", visible=False)
    assert len(doc.to_geometry().polygons) == 1


def test_state_draft_until_verified() -> None:
    doc = CadDocument("state")
    doc.add_shape("rect", "M1", x0=0.0, y0=0.0, x1=100.0, y1=20.0)
    assert doc.state == "Draft"
    report = doc.verify(get_profile("P1"))
    assert report.passed
    assert doc.state == "Verified"
    assert doc.verified_profile == "P1"
    doc.move_shape(doc.shapes[0].shape_id, 1.0, 0.0)
    assert doc.state == "Draft"
    assert doc.verified_profile is None


def test_visibility_change_invalidates_verification() -> None:
    # Codex review on PR #115: a hidden layer's failing shape must not
    # become exported geometry under a stale Verified verdict.
    doc = CadDocument("state")
    doc.add_shape("rect", "M1", x0=0.0, y0=0.0, x1=100.0, y1=20.0)
    doc.add_layer(CadLayer("M2"))
    doc.add_shape("rect", "M2", x0=0.0, y0=0.0, x1=1.0, y1=1.0)
    doc.set_layer("M2", visible=False)
    report = doc.verify(get_profile("P1"))
    assert report.passed
    assert doc.state == "Verified"
    doc.set_layer("M2", visible=True)  # failing 1 um shape re-enters geometry
    assert doc.state == "Draft"
    assert doc.verified_profile is None
    assert not doc.verify(get_profile("P1")).passed
    # A no-op set_layer call does not disturb a verified state.
    doc2 = CadDocument("state2")
    doc2.add_shape("rect", "M1", x0=0.0, y0=0.0, x1=100.0, y1=20.0)
    assert doc2.verify(get_profile("P1")).passed
    doc2.set_layer("M1", visible=True)
    assert doc2.state == "Verified"


def test_move_shape_snaps_translation_to_grid() -> None:
    # Codex review on PR #116: a canvas drag reports raw mouse
    # displacement; move_shape must snap the committed translation to
    # the document grid so an on-grid shape stays on-grid.
    doc = CadDocument("snap-move", grid_um=1.0)
    shape = doc.add_shape("rect", "M1", x0=0.0, y0=0.0, x1=10.0, y1=10.0)
    moved = doc.move_shape(shape.shape_id, 5.4, -2.6)
    assert moved.params["x0"] == 5.0 and moved.params["y1"] == 7.0


def test_shape_params_are_immutable() -> None:
    # Codex review on PR #115: a frozen dataclass with a mutable params
    # dict let outside code change exported geometry without
    # invalidating verification (and corrupted shallow undo snapshots).
    doc = CadDocument("immutable")
    shape = doc.add_shape("rect", "M1", x0=0.0, y0=0.0, x1=10.0, y1=10.0)
    assert doc.verify(get_profile("P1")).passed
    with pytest.raises(TypeError):
        shape.params["x1"] = 0.5  # type: ignore[index]
    assert doc.state == "Verified"
    assert doc.shapes[0].params["x1"] == 10.0


def test_delete_shape_respects_layer_lock() -> None:
    # Codex review on PR #115: delete_shape ignored the layer lock,
    # unlike add/move/resize.
    doc = CadDocument("locked")
    shape = doc.add_shape("rect", "M1", x0=0.0, y0=0.0, x1=10.0, y1=10.0)
    doc.set_layer("M1", locked=True)
    with pytest.raises(ValueError, match="locked"):
        doc.delete_shape(shape.shape_id)
    assert len(doc.shapes) == 1
    doc.set_layer("M1", locked=False)
    doc.delete_shape(shape.shape_id)
    assert doc.shapes == []


def test_hidden_jj_layer_excludes_junction() -> None:
    # Codex review on PR #115: to_geometry() checked visibility only
    # against the shape's parent layer, so a hidden JJ layer still
    # exported the transmon junction. Visibility is judged per polygon.
    doc = CadDocument("jj-visibility")
    doc.add_shape(
        "transmon", "M1", cx=0.0, cy=0.0, pad_w=200.0, pad_h=100.0,
        gap=30.0, jj_w=20.0, jj_h=30.0,
    )
    assert [p.layer for p in doc.to_geometry().polygons] == ["M1", "M1", "JJ"]
    doc.add_layer(CadLayer("JJ"))
    doc.set_layer("JJ", visible=False)
    assert [p.layer for p in doc.to_geometry().polygons] == ["M1", "M1"]
    doc.set_layer("JJ", visible=True)
    assert [p.layer for p in doc.to_geometry().polygons] == ["M1", "M1", "JJ"]


def test_save_load_round_trip(tmp_path: Path) -> None:
    doc = CadDocument("roundtrip", grid_um=0.5)
    doc.add_shape("cpw", "M1", x0=0.0, x1=500.0, cy=0.0, w=10.0, gap=6.0, ground=50.0)
    doc.add_port(CadPort("in", (0.0, 0.0), 10.0, 180.0, "M1"))
    path = doc.save(tmp_path / "doc.json")
    loaded = CadDocument.load(path)
    assert loaded.name == "roundtrip"
    assert loaded.grid_um == 0.5
    assert loaded.shapes[0].kind == "cpw"
    assert loaded.ports[0].name == "in"
    # A loaded document is Draft until re-verified in this session.
    assert loaded.state == "Draft"
    assert json.loads(path.read_text(encoding="utf-8"))["schema"] == "textlayout.cad-document.v1"


def test_unknown_layer_and_bad_polygon() -> None:
    doc = CadDocument("errors")
    with pytest.raises(KeyError, match="Layer"):
        doc.add_shape("rect", "NOPE", x0=0.0, y0=0.0, x1=1.0, y1=1.0)
    with pytest.raises(ValueError, match="at least 3"):
        doc.add_polygon("M1", [(0.0, 0.0), (1.0, 1.0)])
    with pytest.raises(ValueError, match="add_polygon"):
        doc.add_shape("polygon", "M1")
