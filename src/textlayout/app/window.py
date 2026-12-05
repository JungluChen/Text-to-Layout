"""PySide6 native workbench window.

Implements the first design increment from ``docs/design/macos-app.md``:
sidebar navigation, header, evidence ribbon, Intent view (editable prompt
plus unit-labelled numeric fields), Layout view (``QGraphicsView`` polygons
plus a semantic object table sharing stable object IDs), and a Runs view
over the retained preparation record.

No physics lives in Qt. Geometry comes from the deterministic
:class:`~textlayout.generators.cpw.CPWGenerator` and evidence from the
retained snapshot (see :mod:`textlayout.app.snapshot`). Anything the app
cannot do yet is labelled planned or disabled with a reason, never faked.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import cast

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QAction, QBrush, QColor, QKeySequence, QPalette, QPolygonF, QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDoubleSpinBox,
    QFileDialog,
    QGraphicsEllipseItem,
    QGraphicsPolygonItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from textlayout.app.snapshot import (
    PARAM_FIELDS,
    Snapshot,
    is_stale,
    ribbon_stages,
    validate_parameters,
)
from textlayout.generators.cpw import CPWGenerator
from textlayout.knowledge import GENERIC_2METAL
from textlayout.models import Geometry
from textlayout.schemas.dsl.cpw import CPWSpec

TOKENS_LIGHT = {
    "surface": "#FFFFFF",
    "content": "#18212B",
    "secondary": "#4D5B68",
    "action": "#075CB3",
    "passed": "#17633A",
    "attention": "#92421A",
}
TOKENS_DARK = {
    "surface": "#161B22",
    "content": "#E7EDF4",
    "secondary": "#ABB8C8",
    "action": "#89BFFF",
    "passed": "#85D6A2",
    "attention": "#FFC18B",
}
NAV_ITEMS = ("Project", "Runs", "Compare", "Artifacts", "Functions", "Guidebook")
STATUS_COLORS = {"pass": "passed", "input_files_prepared": "attention", "pending": "attention"}


def _tokens() -> dict[str, str]:
    dark = QApplication.palette().color(QPalette.ColorRole.Window).lightness() < 128
    return TOKENS_DARK if dark else TOKENS_LIGHT


class MainWindow(QMainWindow):  # type: ignore[misc]  # PySide6 is untyped (optional extra)
    """Native workbench for one retained benchmark revision."""

    def __init__(self, snapshot: Snapshot) -> None:
        super().__init__()
        self._snapshot = snapshot
        self._stages = ribbon_stages(snapshot)
        self._selected = 0
        self._tokens = _tokens()
        self._generator = CPWGenerator()
        self._geometry = self._generate_geometry(snapshot.parameters)
        # Parameters the canvas currently displays; the stale marker tracks
        # these as well as the draft controls, so returning the fields to
        # their original values cannot clear the warning while generated
        # geometry is still on screen.
        self._displayed_parameters: dict[str, float] = dict(snapshot.parameters)
        self._scene_items: list[QGraphicsPolygonItem] = []
        self._ribbon_buttons: list[QPushButton] = []
        self.setWindowTitle("Text-to-Layout — 02_cpw_50ohm")
        self.resize(1280, 800)
        self._build_header()
        self._build_ribbon()
        self._build_pages()
        self._build_menus()
        self._build_toolbar()
        self._build_layout()
        self._refresh_draft()
        self._select_stage(2)
        self._select_polygon(0)

    # -- construction -----------------------------------------------------
    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        export_action = QAction("Export Evidence…", self)
        export_action.setShortcut(QKeySequence.StandardKey.Save)
        export_action.triggered.connect(self._export_evidence)
        file_menu.addAction(export_action)
        file_menu.addSeparator()
        quit_action = QAction("&Quit", self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)
        edit_menu = self.menuBar().addMenu("&Edit")
        undo_action = QAction("&Undo", self)
        undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        undo_action.triggered.connect(lambda: self._prompt_edit.undo())
        edit_menu.addAction(undo_action)
        redo_action = QAction("&Redo", self)
        redo_action.setShortcut(QKeySequence.StandardKey.Redo)
        redo_action.triggered.connect(lambda: self._prompt_edit.redo())
        edit_menu.addAction(redo_action)
        view_menu = self.menuBar().addMenu("&View")
        self._inspector_action = QAction("Selection &Inspector", self, checkable=True)
        self._inspector_action.setChecked(True)
        self._inspector_action.triggered.connect(self._toggle_inspector)
        view_menu.addAction(self._inspector_action)
        help_menu = self.menuBar().addMenu("&Help")
        about_action = QAction("&About Text-to-Layout", self)
        about_action.triggered.connect(self._about)
        help_menu.addAction(about_action)

    def _build_toolbar(self) -> None:
        toolbar = QToolBar("Context actions", self)
        self.addToolBar(toolbar)
        review_action = QAction("Review Inputs", self)
        review_action.setStatusTip("Open the Intent view for review.")
        review_action.triggered.connect(self._review_inputs)
        toolbar.addAction(review_action)
        self._generate_action = QAction("Generate Layout", self)
        self._generate_action.setStatusTip(
            "Regenerate the CPW geometry from the current parameters (deterministic)."
        )
        self._generate_action.triggered.connect(self._generate_layout)
        toolbar.addAction(self._generate_action)
        prepare_action = QAction("Prepare Simulation", self)
        prepare_action.setStatusTip("Show the retained prepared simulation inputs.")
        prepare_action.triggered.connect(self._prepare_simulation)
        toolbar.addAction(prepare_action)
        self._run_action = QAction("Run Simulation", self)
        self._run_action.setEnabled(False)
        self._run_action.setStatusTip(
            "No solver connected in this build (openEMS is not bundled)."
        )
        toolbar.addAction(self._run_action)
        export_action = QAction("Export Evidence", self)
        export_action.setStatusTip("Write the retained evidence summary to a Markdown file.")
        export_action.triggered.connect(self._export_evidence)
        toolbar.addAction(export_action)
        self._no_solver_label = QLabel(
            "Run Simulation unavailable: no solver connected in this build."
        )
        self._no_solver_label.setStyleSheet(f"color: {self._tokens['attention']};")
        self.statusBar().addPermanentWidget(self._no_solver_label)

    def _build_header(self) -> None:
        self._project_label = QLabel("02_cpw_50ohm")
        self._project_label.setStyleSheet("font-size: 20px; font-weight: 600;")
        self._revision_label = QLabel(f"Revision {self._snapshot.revision_short} · retained artifact")
        self._draft_label = QLabel("Saved")
        self._destination_label = QLabel("Local")
        self._connection_label = QLabel("Ready")
        header = QWidget(self)
        row = QHBoxLayout(header)
        row.setContentsMargins(8, 4, 8, 4)
        for widget in (
            self._project_label,
            self._revision_label,
            self._draft_label,
        ):
            row.addWidget(widget)
        row.addStretch(1)
        row.addWidget(QLabel("Destination:"))
        row.addWidget(self._destination_label)
        row.addWidget(QLabel("Status:"))
        row.addWidget(self._connection_label)
        self._header = header

    def _build_ribbon(self) -> None:
        ribbon = QWidget(self)
        row = QHBoxLayout(ribbon)
        row.setContentsMargins(8, 4, 8, 4)
        for index, stage in enumerate(self._stages):
            role = STATUS_COLORS.get(stage.status, "secondary")
            if stage.status == "Unknown":
                role = "secondary"
            button = QPushButton(f"{stage.name}\n{stage.status}", self)
            button.setCheckable(True)
            button.setStyleSheet(f"color: {self._tokens[role]}; text-align: left;")
            button.clicked.connect(lambda _checked=False, i=index: self._select_stage(i))
            row.addWidget(button)
            self._ribbon_buttons.append(button)
        self._stage_detail = QTextBrowser(self)
        self._stage_detail.setReadOnly(True)
        self._stage_detail.setMaximumHeight(96)
        self._ribbon = ribbon

    def _build_pages(self) -> None:
        self._prompt_edit = QPlainTextEdit(self)
        self._prompt_edit.setPlainText(self._snapshot.prompt)
        self._prompt_edit.textChanged.connect(self._refresh_draft)
        self._spins: dict[str, QDoubleSpinBox] = {}
        intent = QWidget(self)
        intent_layout = QVBoxLayout(intent)
        intent_layout.addWidget(QLabel("Design prompt"))
        intent_layout.addWidget(self._prompt_edit)
        intent_layout.addWidget(QLabel("Typed parameters"))
        for key, label, unit in PARAM_FIELDS:
            row = QHBoxLayout()
            row.addWidget(QLabel(f"{label} ({unit})"))
            spin = QDoubleSpinBox(self)
            spin.setSuffix(f" {unit}")
            spin.setDecimals(3)
            spin.setMinimum(0.0)
            spin.setMaximum(100000.0)
            spin.setValue(self._snapshot.parameters[key])
            spin.valueChanged.connect(self._refresh_draft)
            self._spins[key] = spin
            row.addWidget(spin)
            row.addStretch(1)
            intent_layout.addLayout(row)
        self._validation_label = QLabel("", self)
        self._validation_label.setStyleSheet(f"color: {self._tokens['attention']};")
        intent_layout.addWidget(self._validation_label)
        self._stale_label = QLabel("Evidence is from an earlier revision.", self)
        self._stale_label.setStyleSheet(f"color: {self._tokens['attention']};")
        intent_layout.addWidget(self._stale_label)
        reset_button = QPushButton("Reset to retained inputs", self)
        reset_button.clicked.connect(self._reset_draft)
        intent_layout.addWidget(reset_button)
        intent_layout.addStretch(1)

        layout_page = QWidget(self)
        page_layout = QVBoxLayout(layout_page)
        controls = QHBoxLayout()
        for label, slot in (
            ("Fit", self._fit_view),
            ("Zoom in", lambda: self._view.scale(1.25, 1.25)),
            ("Reset view", self._fit_view),
        ):
            button = QPushButton(label, self)
            button.clicked.connect(slot)
            controls.addWidget(button)
        controls.addStretch(1)
        page_layout.addLayout(controls)
        self._scene: QGraphicsScene = QGraphicsScene(self)
        self._scene.selectionChanged.connect(self._scene_selection_changed)
        self._view: QGraphicsView = QGraphicsView(self._scene, self)
        page_layout.addWidget(self._view, 1)
        self._object_table = QTableWidget(self)
        self._object_table.setColumnCount(3)
        self._object_table.setHorizontalHeaderLabels(["Object", "Layer", "Vertices"])
        self._object_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._object_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._object_table.itemSelectionChanged.connect(self._table_selection_changed)
        page_layout.addWidget(self._object_table)
        self._ports_text = QPlainTextEdit(self)
        self._ports_text.setReadOnly(True)
        self._ports_text.setMaximumHeight(96)
        page_layout.addWidget(self._ports_text)
        self._populate_layout()

        self._project_tabs = QTabWidget(self)
        self._project_tabs.addTab(intent, "Intent")
        self._project_tabs.addTab(layout_page, "Layout")

        self._runs_table = QTableWidget(self)
        self._runs_table.setColumnCount(7)
        self._runs_table.setHorizontalHeaderLabels(
            ["Revision", "Stage", "Solver", "Solver executed", "Prepared files", "Physics", "Generated"]
        )
        self._populate_runs()

        self._pages = QStackedWidget(self)
        self._pages.addWidget(self._project_tabs)
        self._pages.addWidget(self._runs_table)
        for name in NAV_ITEMS[2:]:
            placeholder = QLabel(
                f"{name} is planned — the function catalog is not yet wired into this view.",
                self,
            )
            placeholder.setWordWrap(True)
            self._pages.addWidget(placeholder)

        self._nav = QListWidget(self)
        self._nav.addItems(NAV_ITEMS)
        self._nav.setCurrentRow(0)
        self._nav.setMaximumWidth(240)
        self._nav.currentRowChanged.connect(self._pages.setCurrentIndex)

        self._inspector = QTextBrowser(self)
        self._inspector.setReadOnly(True)
        self._inspector.setMinimumWidth(280)
        self._inspector.setMaximumWidth(360)

    def _build_layout(self) -> None:
        central = QWidget(self)
        main_row = QHBoxLayout(central)
        main_row.setContentsMargins(0, 0, 0, 0)
        main_row.addWidget(self._nav)
        center = QVBoxLayout()
        center.addWidget(self._header)
        center.addWidget(self._ribbon)
        center.addWidget(self._stage_detail)
        center.addWidget(self._pages, 1)
        main_row.addLayout(center, 1)
        main_row.addWidget(self._inspector)
        self.setCentralWidget(central)

    # -- data -------------------------------------------------------------
    def _generate_geometry(self, parameters: dict[str, float]) -> Geometry:
        spec = CPWSpec(**parameters)
        return self._generator.generate(spec, GENERIC_2METAL, (0.0, 0.0))

    def _geometry_bbox(self) -> dict[str, float]:
        """Bounding box computed from the currently displayed geometry.

        The retained snapshot's bbox is only valid for the retained inputs;
        regenerated geometry (e.g. a longer segment) needs its own bounds
        or Fit/Reset would frame the wrong extent.
        """
        xs = [x for polygon in self._geometry.polygons for x, _y in polygon.points]
        ys = [y for polygon in self._geometry.polygons for _x, y in polygon.points]
        xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
        return {
            "xmin": xmin,
            "ymin": ymin,
            "xmax": xmax,
            "ymax": ymax,
            "width": xmax - xmin,
            "height": ymax - ymin,
        }

    def _populate_layout(self) -> None:
        self._scene.clear()
        self._scene_items = []
        for index, polygon in enumerate(self._geometry.polygons):
            shape = QPolygonF([QPointF(x, -y) for x, y in polygon.points])
            item = QGraphicsPolygonItem(shape)
            item.setFlag(QGraphicsPolygonItem.GraphicsItemFlag.ItemIsSelectable, True)
            item.setFlag(QGraphicsPolygonItem.GraphicsItemFlag.ItemIsFocusable, True)
            item.setData(int(Qt.ItemDataRole.UserRole), index)
            self._scene.addItem(item)
            self._scene_items.append(item)
        for port in self._geometry.ports:
            x, y = port.center
            marker = QGraphicsEllipseItem(x - 2.0, -y - 2.0, 4.0, 4.0)
            marker.setBrush(QBrush(QColor(self._tokens["action"])))
            self._scene.addItem(marker)
        bbox = self._geometry_bbox()
        self._scene.setSceneRect(bbox["xmin"] - 10, -bbox["ymax"] - 10, bbox["width"] + 20, bbox["height"] + 20)
        self._object_table.setRowCount(len(self._geometry.polygons))
        for index, polygon in enumerate(self._geometry.polygons):
            self._object_table.setItem(index, 0, QTableWidgetItem(f"Polygon {index + 1}"))
            self._object_table.setItem(index, 1, QTableWidgetItem(polygon.layer))
            self._object_table.setItem(index, 2, QTableWidgetItem(str(len(polygon.points))))
        self._ports_text.setPlainText(
            json.dumps(
                {
                    "bbox_um": bbox,
                    "ports": [
                        {
                            "name": port.name,
                            "center_um": [port.center[0], port.center[1]],
                            "width_um": port.width,
                            "orientation_deg": port.orientation,
                            "layer": port.layer,
                        }
                        for port in self._geometry.ports
                    ],
                },
                indent=2,
            )
        )
        self._fit_view()

    def _populate_runs(self) -> None:
        verification = self._snapshot.verification
        simulation: dict[str, object] = verification["simulation_evidence"]
        physics: dict[str, object] = verification["physics_verification"]
        prepared: list[str] = cast("list[str]", simulation["prepared_input_files"])
        values = [
            self._snapshot.revision_short,
            str(simulation["status"]),
            str(simulation["solver"]),
            "No" if not simulation["solver_executed"] else "Yes",
            ", ".join(prepared),
            str(physics["status"]),
            str(verification["provenance"]["generated_at"]),
        ]
        self._runs_table.setRowCount(1)
        for column, value in enumerate(values):
            self._runs_table.setItem(0, column, QTableWidgetItem(value))

    # -- interaction ------------------------------------------------------
    def _select_stage(self, index: int) -> None:
        for position, button in enumerate(self._ribbon_buttons):
            button.setChecked(position == index)
        stage = self._stages[index]
        self._stage_detail.setPlainText(f"{stage.name}\n{stage.detail}")
        self.statusBar().showMessage(f"Evidence stage: {stage.name} — {stage.status}", 5000)

    def _select_polygon(self, index: int) -> None:
        if not 0 <= index < len(self._scene_items):
            return
        self._selected = index
        for position, item in enumerate(self._scene_items):
            item.setSelected(position == index)
        self._object_table.selectRow(index)
        polygon = self._geometry.polygons[index]
        vertices = "; ".join(f"({x}, {y})" for x, y in polygon.points)
        self._inspector.setPlainText(
            f"Polygon {index + 1}\nLayer: {polygon.layer}. "
            f"Original vertices (x, y), µm: {vertices}."
        )

    def _table_selection_changed(self) -> None:
        rows = self._object_table.selectionModel().selectedRows()
        if rows and rows[0].row() != self._selected:
            self._select_polygon(rows[0].row())

    def _scene_selection_changed(self) -> None:
        selected = self._scene.selectedItems()
        if not selected:
            return
        index = selected[0].data(int(Qt.ItemDataRole.UserRole))
        if isinstance(index, int) and index != self._selected:
            self._select_polygon(index)

    def _fit_view(self) -> None:
        self._view.fitInView(self._scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def _current_parameters(self) -> dict[str, float]:
        return {key: spin.value() for key, spin in self._spins.items()}

    def _refresh_draft(self) -> None:
        valid, _parsed = validate_parameters(
            {key: spin.value() for key, spin in self._spins.items()}
        )
        if valid:
            self._validation_label.setText("")
        else:
            self._validation_label.setText(
                "Enter positive finite values in µm. Invalid draft values are retained for correction."
            )
        self._generate_action.setEnabled(valid)
        stale = is_stale(self._prompt_edit.toPlainText(), self._current_parameters(), self._snapshot)
        stale = stale or self._displayed_parameters != self._snapshot.parameters
        self._stale_label.setVisible(stale)
        self._draft_label.setText(
            "Draft — evidence from an earlier revision" if stale else "Saved"
        )

    def _reset_draft(self) -> None:
        self._prompt_edit.setPlainText(self._snapshot.prompt)
        for key, spin in self._spins.items():
            spin.setValue(self._snapshot.parameters[key])
        # Restoring the inputs must also restore the displayed geometry and
        # revision label; otherwise the window would claim "Saved" while
        # showing generated polygons that do not match the retained inputs.
        self._geometry = self._generate_geometry(self._snapshot.parameters)
        self._displayed_parameters = dict(self._snapshot.parameters)
        self._populate_layout()
        self._select_polygon(0)
        self._revision_label.setText(
            f"Revision {self._snapshot.revision_short} · retained artifact"
        )
        self._refresh_draft()

    def _review_inputs(self) -> None:
        self._nav.setCurrentRow(0)
        self._project_tabs.setCurrentIndex(0)

    def _generate_layout(self) -> None:
        valid, parsed = validate_parameters(self._current_parameters())
        if not valid:
            self.statusBar().showMessage("Cannot generate: fix the invalid parameter values.", 5000)
            return
        self._geometry = self._generate_geometry(parsed)
        self._displayed_parameters = dict(parsed)
        self._populate_layout()
        self._select_polygon(0)
        if parsed == self._snapshot.parameters:
            self._revision_label.setText(
                f"Revision {self._snapshot.revision_short} · retained artifact"
            )
        else:
            self._revision_label.setText("Revision draft · generated, not simulated")
        self._refresh_draft()
        self.statusBar().showMessage(
            "Generated layout from current parameters. No solver executed.", 5000
        )

    def _prepare_simulation(self) -> None:
        self._nav.setCurrentRow(1)
        self._runs_table.selectRow(0)
        simulation: dict[str, object] = self._snapshot.verification["simulation_evidence"]
        prepared: list[str] = cast("list[str]", simulation["prepared_input_files"])
        self.statusBar().showMessage(
            "Inputs already prepared for this revision: " + ", ".join(prepared) + ". No solver executed.",
            8000,
        )

    def _export_evidence(self) -> None:
        path, _selected = QFileDialog.getSaveFileName(
            self, "Export Evidence", "02_cpw_50ohm-evidence.md", "Markdown (*.md)"
        )
        if not path:
            return
        try:
            Path(path).write_text(self._evidence_markdown(), encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Export Evidence", f"Could not write {path}:\n{exc}")
            return
        self.statusBar().showMessage(f"Evidence exported to {path}", 5000)

    def _evidence_markdown(self) -> str:
        verification = self._snapshot.verification
        lines = [
            "# Text-to-Layout evidence — 02_cpw_50ohm",
            "",
            f"Original input SHA-256: {self._snapshot.revision}",
            f"Technology: {self._snapshot.technology}",
            "",
            "## Prompt",
            "",
            self._snapshot.prompt.strip(),
            "",
            "## Parameters (µm)",
            "",
        ]
        for key, label, unit in PARAM_FIELDS:
            lines.append(f"- {label}: {self._snapshot.parameters[key]} {unit}")
        lines += ["", "## Evidence ribbon", ""]
        for stage in self._stages:
            lines += [f"### {stage.name} — {stage.status}", "", stage.detail, ""]
        lines += [
            "## Fabrication readiness",
            "",
            str(verification["fabrication_readiness"]["status"])
            + ": "
            + str(verification["fabrication_readiness"]["note"]),
            "",
        ]
        return "\n".join(lines)

    def _toggle_inspector(self) -> None:
        self._inspector.setVisible(self._inspector_action.isChecked())

    def _about(self) -> None:
        QMessageBox.about(
            self,
            "About Text-to-Layout",
            "Text-to-Layout 0.3.1 — local-first evidence-driven cQED layout.\n"
            "This workbench shows the retained 02_cpw_50ohm benchmark revision.\n"
            "No solver is connected in this build.",
        )

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self.width() < 1200:
            self._inspector.setVisible(False)
            self._inspector_action.setChecked(False)
        elif not self._inspector.isVisible():
            self._inspector.setVisible(True)
            self._inspector_action.setChecked(True)
