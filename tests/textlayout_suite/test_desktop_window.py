"""Headless Qt tests for the desktop workbench window (offscreen platform).

Skipped when PySide6 is absent (it is an optional ``desktop`` extra); the
desktop CI job installs it and runs these tests.
"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6", reason="PySide6 (desktop extra) not installed")

from PySide6.QtWidgets import QApplication  # noqa: E402

from textlayout.app.snapshot import load_snapshot  # noqa: E402
from textlayout.app.window import MainWindow  # noqa: E402


@pytest.fixture(scope="module")
def app() -> QApplication:
    application = QApplication.instance()
    if application is None:
        application = QApplication([])
    assert isinstance(application, QApplication)
    return application


@pytest.fixture
def window(app: QApplication) -> MainWindow:
    win = MainWindow(load_snapshot())
    win.show()
    yield win
    win.close()


def test_ribbon_has_four_stages(window: MainWindow) -> None:
    assert len(window._ribbon_buttons) == 4
    assert [button.text().split("\n")[0] for button in window._ribbon_buttons] == [
        "Inputs",
        "Geometry checks",
        "Solver output",
        "Reference comparison",
    ]
    assert window._ribbon_buttons[2].isChecked()  # Solver output is the default stage
    assert "input_files_prepared" in window._ribbon_buttons[2].text()
    assert "solver_executed: False" in window._stage_detail.toPlainText()
    assert "Process exit status: Unknown" in window._stage_detail.toPlainText()


def test_run_simulation_disabled_with_reason(window: MainWindow) -> None:
    assert not window._run_action.isEnabled()
    assert "No solver connected" in window._run_action.statusTip()
    assert "no solver connected" in window._no_solver_label.text()


def test_table_selection_syncs_with_scene(window: MainWindow) -> None:
    window._object_table.selectRow(1)
    assert window._selected == 1
    assert window._scene_items[1].isSelected()
    assert "Polygon 2" in window._inspector.toPlainText()
    window._select_polygon(2)
    assert window._object_table.currentRow() == 2


def test_editing_prompt_marks_evidence_stale(window: MainWindow) -> None:
    assert not window._stale_label.isVisible()
    window._prompt_edit.setPlainText(window._prompt_edit.toPlainText() + " ")
    assert window._stale_label.isVisible()
    assert "earlier revision" in window._draft_label.text()
    window._reset_draft()
    assert not window._stale_label.isVisible()
    assert window._draft_label.text() == "Saved"


def test_generate_layout_uses_edited_parameters(window: MainWindow) -> None:
    window._spins["gap_um"].setValue(7.0)
    assert window._generate_action.isEnabled()
    window._generate_layout()
    assert len(window._scene_items) == 3
    assert "generated, not simulated" in window._revision_label.text()
    assert window._stale_label.isVisible()
    assert "No solver executed" in window.statusBar().currentMessage()


def test_invalid_parameter_disables_generate(window: MainWindow) -> None:
    window._spins["gap_um"].setValue(0.0)
    assert not window._generate_action.isEnabled()
    assert "positive finite values" in window._validation_label.text()


def test_generate_layout_updates_viewport_bounds(window: MainWindow) -> None:
    """Fit/Reset must frame the generated geometry, not the retained bbox."""
    assert window._scene.sceneRect().height() == pytest.approx(1020.0)
    assert window._scene.sceneRect().width() == pytest.approx(142.0)
    window._spins["length_um"].setValue(2000.0)
    window._generate_layout()
    assert window._scene.sceneRect().height() == pytest.approx(2020.0)
    assert window._scene.sceneRect().width() == pytest.approx(142.0)


def test_reset_restores_retained_geometry(window: MainWindow) -> None:
    """Reset must restore the retained polygons, not just the controls."""
    window._spins["gap_um"].setValue(7.0)
    window._generate_layout()
    assert window._scene_items[1].polygon().boundingRect().x() == pytest.approx(-62.0)
    window._reset_draft()
    assert window._scene_items[1].polygon().boundingRect().x() == pytest.approx(-61.0)
    assert window._snapshot.revision_short in window._revision_label.text()
    assert not window._stale_label.isVisible()


def test_returning_fields_to_originals_keeps_stale_until_regenerated(window: MainWindow) -> None:
    """Returning the fields to the retained values must not clear the stale
    marker while generated geometry is still on the canvas."""
    window._spins["gap_um"].setValue(7.0)
    window._generate_layout()
    assert window._stale_label.isVisible()
    window._spins["gap_um"].setValue(6.0)
    assert window._stale_label.isVisible()
    assert "earlier revision" in window._draft_label.text()
    window._generate_layout()  # regenerate with the retained parameters
    assert not window._stale_label.isVisible()
    assert window._draft_label.text() == "Saved"


def test_design_tokens_and_ribbon_symbols(window: MainWindow) -> None:
    """Design.md: token stylesheet, status symbol + text (not colour alone)."""
    assert window._tokens["surface"] in window.styleSheet()
    assert window._tokens["action"] in window.styleSheet()
    second_lines = [button.text().split("\n")[1] for button in window._ribbon_buttons]
    assert second_lines[1].startswith("✓ ")
    assert second_lines[2].startswith("◐ ")
    assert second_lines[3].startswith("? ")


def test_geometry_is_filled_and_long_axis_horizontal(window: MainWindow) -> None:
    """The 1000x122 µm CPW must render as filled polygons, not a hairline."""
    window.resize(1280, 800)
    window._project_tabs.setCurrentIndex(1)
    for item in window._scene_items:
        assert item.brush().color().alpha() == 255
    # Rotated view: scene length maps to viewport width.
    transform = window._view.transform()
    assert abs(transform.m12()) > abs(transform.m11())
    assert window._dimensions_label.text() == "Extent 122 × 1000 µm"
    assert "RF_IN" in window._ports_summary.text()
    assert not window._ports_text.isVisible()  # raw JSON behind Inspect Data


def test_pane_widths_follow_design(window: MainWindow) -> None:
    window.resize(1280, 800)
    assert 208 <= window._nav.width() <= 240
    assert 280 <= window._inspector_panel.width() <= 360
