"""Headless Qt tests for the CAD / Mesh / Setup panels (offscreen platform).

Skipped when PySide6 is absent (it is an optional ``desktop`` extra); the
desktop CI job installs it and runs these tests.
"""

from __future__ import annotations

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6", reason="PySide6 (desktop extra) not installed")

from PySide6.QtWidgets import QApplication  # noqa: E402

from textlayout.app.snapshot import load_snapshot  # noqa: E402
from textlayout.app.window import MainWindow  # noqa: E402
from textlayout.doctor import run_doctor  # noqa: E402


@pytest.fixture(scope="module")
def app() -> QApplication:
    application = QApplication.instance()
    if application is None:
        application = QApplication([])
    assert isinstance(application, QApplication)
    return application


@pytest.fixture
def window(app: QApplication) -> MainWindow:
    return MainWindow(load_snapshot())


def test_project_tabs_include_cad_mesh_setup(window: MainWindow) -> None:
    tabs = window._project_tabs
    labels = [tabs.tabText(i) for i in range(tabs.count())]
    assert labels == ["Intent", "Layout", "CAD", "Mesh", "Setup"]


def test_cad_panel_draw_drc_state(window: MainWindow) -> None:
    panel = window._cad_panel
    assert panel.document.state == "Draft"
    panel.add_rect((0.0, 0.0), (100.0, 20.0))
    assert len(panel.document.shapes) == 1
    assert panel._object_table.rowCount() == 1
    panel._run_drc()
    assert panel.document.state == "Verified"
    assert "PASS" in panel._drc_text.text()
    assert "Verified" in panel._state_label.text()
    # Any edit returns the document to Draft.
    panel.move_selected(panel.document.shapes[0].shape_id, 1.0, 0.0)
    assert panel.document.state == "Draft"
    assert "Draft" in panel._state_label.text()


def test_cad_panel_drc_failure_shown(window: MainWindow) -> None:
    panel = window._cad_panel
    panel.add_rect((0.0, 0.0), (100.0, 1.0))  # 1 um wide: fails P1 (min 2 um)
    panel._run_drc()
    assert panel.document.state == "Draft"
    assert "FAIL" in panel._drc_text.text()
    assert "min_feature" in panel._drc_text.text()


def test_cad_panel_undo_redo(window: MainWindow) -> None:
    panel = window._cad_panel
    panel.add_rect((0.0, 0.0), (10.0, 10.0))
    panel.add_circle((50.0, 50.0), 5.0)
    assert len(panel.document.shapes) == 2
    panel._undo()
    assert len(panel.document.shapes) == 1
    panel._redo()
    assert len(panel.document.shapes) == 2
    panel.select_shape(panel.document.shapes[0].shape_id)
    panel._delete_selected()
    assert len(panel.document.shapes) == 1


def test_cad_panel_primitives(window: MainWindow) -> None:
    panel = window._cad_panel
    panel.set_tool("cpw")
    panel.place_primitive("cpw", (0.0, 0.0))
    panel.set_tool("transmon")
    panel.place_primitive("transmon", (500.0, 500.0))
    assert len(panel.document.shapes) == 2
    geometry = panel.document.to_geometry()
    assert len(geometry.polygons) == 3 + 3  # CPW strip+grounds, pads+JJ
    assert panel._object_table.rowCount() == 2


def test_mesh_panel_live_classification(window: MainWindow) -> None:
    panel = window._mesh_panel
    panel._preset_combo.setCurrentText("fine")
    assert "MEDIUM" in panel._label.text()  # fine rules, no GCI: capped
    assert "5.0 elements across" in panel._reasons.toPlainText()
    # Tight asymptotic GCI lifts it to fine.
    panel._gci_edit.setText("6.001, 6.000, 5.998")
    panel._compute_gci()
    assert "FINE" in panel._label.text()
    # Editing a threshold re-classifies live.
    panel._threshold_spins["gci_fine_pct"].setValue(0.001)
    assert "MEDIUM" in panel._label.text()


def test_mesh_panel_jj_order1_warning(window: MainWindow) -> None:
    panel = window._mesh_panel
    panel._preset_combo.setCurrentText("custom")
    panel._cell_spin.setValue(1.0)
    panel._order_combo.setCurrentText("1")
    panel._jj_check.setChecked(True)
    assert "COARSE" in panel._label.text()
    assert "Order-1" in panel._reasons.toPlainText()


def test_mesh_panel_ladder(window: MainWindow) -> None:
    panel = window._mesh_panel
    panel._preset_combo.setCurrentText("fine")
    panel._build_ladder()
    assert panel._ladder_list.count() == 3
    assert "1.2" in panel._ladder_list.item(2).text()


def test_setup_panel_populate_from_doctor(window: MainWindow) -> None:
    panel = window._setup_panel
    report = run_doctor(probe_catalog=False)
    panel.populate(report)
    assert panel._checks_table.rowCount() == len(report.checks) + 1
    names = [
        panel._checks_table.item(row, 0).text()
        for row in range(panel._checks_table.rowCount())
    ]
    assert "Gmsh" in names
    assert "PySide6 (desktop runtime)" in names
    assert "Last probe" in panel._probe_label.text()
    # gmsh is missing here: a row with a runnable pip install exists.
    tools = [
        panel._provision_table.item(row, 0).text()
        for row in range(panel._provision_table.rowCount())
    ]
    assert "gmsh" in tools
    gmsh_row = tools.index("gmsh")
    assert "gmsh==4.15.2" in panel._provision_table.item(gmsh_row, 1).text()
    button = panel._provision_table.cellWidget(gmsh_row, 2)
    assert button is not None and button.isEnabled()


def test_cad_panel_select_enables_delete(window: MainWindow) -> None:
    # Codex review on PR #116: selecting a shape on the canvas must
    # refresh the Delete action; previously it stayed disabled until an
    # unrelated action refreshed state.
    panel = window._cad_panel
    assert not panel._delete_button.isEnabled()
    panel.add_rect((0.0, 0.0), (10.0, 10.0))
    assert not panel._delete_button.isEnabled()
    panel.select_shape(panel.document.shapes[0].shape_id)
    assert panel._delete_button.isEnabled()
    panel.select_shape(None)
    assert not panel._delete_button.isEnabled()


def test_setup_panel_wait_for_worker(window: MainWindow) -> None:
    # Codex review on PR #116: MainWindow.closeEvent waits for the
    # setup worker; the wait itself is a no-op when idle and returns
    # once a real doctor check finishes.
    panel = window._setup_panel
    assert panel.wait_for_worker() is True
    panel.run_doctor_check()
    assert panel.wait_for_worker(timeout_ms=10000) is True
    assert panel._thread is None


def test_mesh_panel_nonconvergent_gci_shows_diagnostics(window: MainWindow) -> None:
    # Codex review on PR #116: a ladder with a non-positive observed
    # order (6,7,8) returns gci_fine_pct=None; formatting it raised
    # TypeError and left a stale fine label. The diagnostics must show
    # and the classification must recompute.
    panel = window._mesh_panel
    panel._preset_combo.setCurrentText("fine")
    panel._gci_edit.setText("6.001, 6.000, 5.998")
    panel._compute_gci()
    assert "FINE" in panel._label.text()
    panel._gci_edit.setText("6, 7, 8")
    panel._compute_gci()  # must not raise
    assert "not computed" in panel._gci_label.text()
    assert "not positive" in panel._gci_label.text()
    assert "FINE" not in panel._label.text()


def test_cad_panel_undo_clears_invalid_selection(window: MainWindow) -> None:
    # Codex review on PR #116: undoing a draw (or redoing a delete)
    # must clear a selection that no longer exists, or Delete raises
    # KeyError on the missing shape.
    panel = window._cad_panel
    panel.add_rect((0.0, 0.0), (10.0, 10.0))
    shape_id = panel.document.shapes[0].shape_id
    panel.select_shape(shape_id)
    assert panel._delete_button.isEnabled()
    panel._undo()  # removes the drawn shape
    assert panel._selected is None
    assert not panel._delete_button.isEnabled()
    panel._redo()  # shape back
    panel.select_shape(shape_id)
    panel._delete_selected()
    assert len(panel.document.shapes) == 0
    panel._undo()  # delete undone: shape back, selection was cleared
    assert len(panel.document.shapes) == 1
    panel.select_shape(shape_id)
    panel._redo()  # delete redone: shape gone, selection must clear
    assert len(panel.document.shapes) == 0
    assert panel._selected is None
    assert not panel._delete_button.isEnabled()


def test_cad_panel_table_row_selection(window: MainWindow) -> None:
    # Codex review on PR #116: the object table used cell selection,
    # so selectedRows() was empty and clicking a row never updated the
    # selection. Row selection must select the clicked object.
    panel = window._cad_panel
    panel.add_rect((0.0, 0.0), (10.0, 10.0))
    panel.add_rect((50.0, 50.0), (60.0, 60.0))
    panel._object_table.selectRow(1)
    second = panel.document.shapes[1].shape_id
    assert panel._selected == second
    assert panel._delete_button.isEnabled()
    assert "10 × 10 µm" in panel._measure_label.text()
    # Codex review on PR #116: deselecting on the canvas must clear
    # the table selection too, or the highlighted row cannot be
    # clicked again to restore the selection.
    panel.select_shape(None)
    assert panel._selected is None
    assert panel._object_table.selectionModel().selectedRows() == []
    panel._object_table.selectRow(1)
    assert panel._selected == second
    assert panel._delete_button.isEnabled()


def test_mesh_panel_invalid_gci_clears_stale_fine(window: MainWindow) -> None:
    # Codex review on PR #116: invalid GCI input after a FINE result
    # left the previous _gci installed and the FINE label visible.
    panel = window._mesh_panel
    panel._preset_combo.setCurrentText("fine")
    panel._gci_edit.setText("6.001, 6.000, 5.998")
    panel._compute_gci()
    assert "FINE" in panel._label.text()
    panel._gci_edit.setText("6, bad, 8")
    panel._compute_gci()
    assert panel._gci is None
    assert "GCI error" in panel._gci_label.text()
    assert "FINE" not in panel._label.text()


def test_mesh_panel_generate_runs_in_worker(
    window: MainWindow, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Codex review on PR #116: mesh generation must not block the GUI
    # thread. With gmsh absent it reports SKIPPED_SOLVER_ABSENT from
    # the worker and the button is re-enabled afterwards.
    from PySide6.QtWidgets import QFileDialog

    panel = window._mesh_panel
    window._cad_panel.add_rect((0.0, 0.0), (100.0, 20.0))
    monkeypatch.setattr(
        QFileDialog, "getExistingDirectory", staticmethod(lambda *args: str(tmp_path))
    )
    panel._generate_mesh()
    assert panel.wait_for_worker(timeout_ms=10000) is True
    QApplication.processEvents()
    assert "SKIPPED_SOLVER_ABSENT" in panel._generate_label.text()
    assert panel._generate_button.isEnabled()
    assert (tmp_path / "mesh-manifest.json").is_file()


def test_no_followup_workers_during_shutdown(
    window: MainWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Codex review on PR #116: an install finishing while closeEvent
    # waits would deliver _install_finished, which re-probes and starts
    # a fresh worker after the shutdown wait succeeded. Once shutdown
    # begins, no new worker may start.
    from PySide6.QtWidgets import QMessageBox

    from textlayout.setup import InstallResult

    setup = window._setup_panel
    setup.begin_shutdown()
    setup.run_doctor_check()
    assert setup._thread is None

    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *args: None))
    setup._install_finished(InstallResult(tool="gmsh", status="installed", detail="ok"))
    assert setup._thread is None  # no re-probe worker started

    mesh = window._mesh_panel
    mesh.begin_shutdown()
    window._cad_panel.add_rect((0.0, 0.0), (100.0, 20.0))
    mesh._generate_mesh()
    assert mesh._thread is None


def test_mesh_panel_preset_disables_explicit_size_spins(window: MainWindow) -> None:
    # Codex review on PR #115 (same silent-discard issue as the CLI):
    # presets derive their sizes, so the explicit cell/axis spins are
    # disabled while a preset is selected instead of being ignored.
    panel = window._mesh_panel
    panel._preset_combo.setCurrentText("custom")
    assert panel._cell_spin.isEnabled()
    assert all(spin.isEnabled() for spin in panel._axis_spins)
    panel._preset_combo.setCurrentText("fine")
    assert not panel._cell_spin.isEnabled()
    assert all(not spin.isEnabled() for spin in panel._axis_spins)
    panel._preset_combo.setCurrentText("custom")
    assert panel._cell_spin.isEnabled()


def test_mesh_panel_fdtd_grid_shows_derived_grid(window: MainWindow) -> None:
    # The FDTD grid the current spec produces is shown live: the default
    # custom 50 um cell governs every region, a fine preset refines only
    # the fine region, and an exact cell size is adopted verbatim.
    panel = window._mesh_panel
    assert "fine 50 µm · coarse 50 µm · air 300 µm" in panel._fdtd_label.text()
    panel._preset_combo.setCurrentText("fine")
    assert "fine 1.2 µm · coarse 40 µm · air 300 µm" in panel._fdtd_label.text()
    panel._preset_combo.setCurrentText("custom")
    panel._cell_spin.setValue(3.5)
    assert "fine 3.5 µm · coarse 40 µm · air 300 µm" in panel._fdtd_label.text()
    assert "from cell 3.5 µm, custom" in panel._fdtd_label.text()


def test_mesh_panel_prepare_openems_writes_spec_driven_inputs(
    window: MainWindow, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The setting must reach the simulation: preparing openEMS inputs
    # from the panel writes a driver whose fine region uses the panel's
    # cell, and records the spec + grid in openems_model.json.
    from PySide6.QtWidgets import QFileDialog

    panel = window._mesh_panel
    panel._preset_combo.setCurrentText("fine")
    monkeypatch.setattr(
        QFileDialog, "getExistingDirectory", staticmethod(lambda *args: str(tmp_path))
    )
    panel._prepare_openems()
    assert panel.wait_for_worker(timeout_ms=10000) is True
    QApplication.processEvents()
    assert panel._prepare_button.isEnabled()
    model = json.loads((tmp_path / "openems_model.json").read_text(encoding="utf-8"))
    assert model["mesh"]["spec"]["cell_size_um"] == 1.2
    assert model["mesh"]["fdtd_grid_um"]["fine_um"] == 1.2
    driver = (tmp_path / "openems_model.m").read_text(encoding="utf-8")
    assert "mesh.y = SmoothMeshLines([4.6 5.8 10.2 11.4], 1.2, 1.3, 0);" in driver
    assert "FDTD grid fine 1.2 µm" in panel._prepare_label.text()
    assert "no solver executed" in panel._prepare_label.text()


def test_cad_panel_move_snaps_to_grid(window: MainWindow) -> None:
    # Codex review on PR #116: dragging a shape must commit a
    # grid-snapped translation, not raw mouse displacement.
    panel = window._cad_panel
    panel.add_rect((0.0, 0.0), (10.0, 10.0))
    shape_id = panel.document.shapes[0].shape_id
    panel.move_selected(shape_id, 5.4, -2.6)
    shape = panel.document.shapes[0]
    assert shape.params["x0"] == 5.0 and shape.params["y1"] == 7.0
