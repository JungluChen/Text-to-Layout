"""CAD editing panel for the desktop workbench.

A ``QGraphicsView`` canvas over :class:`~textlayout.cad.CadDocument` plus
a tool bar, layer controls, an object table and DRC controls. The document
is the source of truth: every canvas edit goes through it and the scene is
rebuilt from it, so the drawing can never drift from the model that
``textlayout cad`` operates on.

Canvas convention matches the Layout view: scene y is the negation of
layout y (layout y grows upward). The panel converts in both directions;
nothing in the document ever sees scene coordinates.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QMouseEvent, QPainter, QPalette, QPen, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QGraphicsPolygonItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from textlayout.cad import CadDocument, get_profile, list_profiles
from textlayout.exporters.gds_exporter import GdsExporter
from textlayout.exporters.json_exporter import JsonExporter
from textlayout.knowledge import GENERIC_2METAL

LAYER_COLORS = ("#075CB3", "#17633A", "#92421A", "#5B3A8C", "#8C5B00", "#005F5F")


class _CadView(QGraphicsView):  # type: ignore[misc]  # PySide6 is untyped
    """Editable canvas: tools draw into the document; selection moves it."""

    def __init__(self, panel: CadPanel, scene: QGraphicsScene, parent: QWidget) -> None:
        super().__init__(scene, parent)
        self._panel = panel
        self.setObjectName("cadCanvas")
        self.setMinimumHeight(240)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self._anchor: QPointF | None = None
        self._rubber: QGraphicsRectItem | None = None
        self._move_item: QGraphicsPolygonItem | None = None
        self._move_start: QPointF | None = None
        self._move_delta = QPointF(0, 0)

    # -- coordinate conversion -------------------------------------------
    def to_doc(self, scene_point: QPointF) -> tuple[float, float]:
        return (scene_point.x(), -scene_point.y())

    def to_scene(self, doc_point: tuple[float, float]) -> QPointF:
        return QPointF(doc_point[0], -doc_point[1])

    # -- background grid ---------------------------------------------------
    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        painter.fillRect(rect, self.palette().color(QPalette.ColorRole.Base))
        step = float(self._panel.document.grid_um) * 10.0
        if step <= 0:
            step = 10.0
        pen = QPen(self.palette().color(QPalette.ColorRole.Mid))
        pen.setCosmetic(True)
        painter.setPen(pen)
        left = int(rect.left() // step) * step
        top = int(rect.top() // step) * step
        x = left
        while x <= rect.right():
            painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
            x += step
        y = top
        while y <= rect.bottom():
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            y += step

    # -- mouse tools -------------------------------------------------------
    def mousePressEvent(self, event: QMouseEvent) -> None:
        tool = self._panel.tool
        pos = self.mapToScene(event.position().toPoint())
        if tool == "select":
            item = self.scene().itemAt(pos, self.transform())
            if isinstance(item, QGraphicsPolygonItem):
                self._move_item = item
                self._move_start = pos
                self._move_delta = QPointF(0, 0)
                self._panel.select_shape(str(item.data(int(Qt.ItemDataRole.UserRole))))
            else:
                self._panel.select_shape(None)
            super().mousePressEvent(event)
            return
        if tool == "polygon":
            self._panel.polygon_click(self._panel.document.snap_point(self.to_doc(pos)))
            return
        if tool in {"cpw", "transmon"}:
            self._panel.place_primitive(tool, self._panel.document.snap_point(self.to_doc(pos)))
            return
        # rect / circle: anchor a drag.
        self._anchor = pos
        if tool == "rect":
            self._rubber = QGraphicsRectItem(QRectF(pos, pos))
            self._rubber.setPen(QPen(QColor("#075CB3"), 1))
            self._rubber.setBrush(QBrush(QColor(7, 92, 179, 40)))
            self.scene().addItem(self._rubber)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = self.mapToScene(event.position().toPoint())
        if self._move_item is not None and self._move_start is not None:
            self._move_delta = pos - self._move_start
            self._move_item.setPos(self._move_delta)
            return
        if self._rubber is not None and self._anchor is not None:
            self._rubber.setRect(QRectF(self._anchor, pos).normalized())
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        pos = self.mapToScene(event.position().toPoint())
        if self._move_item is not None:
            self._move_item.setPos(QPointF(0, 0))
            shape_id = str(self._move_item.data(int(Qt.ItemDataRole.UserRole)))
            dx, dy = self.to_doc(self._move_delta)
            # Snap the committed translation before the no-op check, so
            # a sub-half-grid drag does not checkpoint (and invalidate
            # verification) for a zero move.
            dx, dy = self._panel.document.snap(dx), self._panel.document.snap(dy)
            self._move_item = None
            self._move_start = None
            self._move_delta = QPointF(0, 0)
            if abs(dx) > 1e-9 or abs(dy) > 1e-9:
                self._panel.move_selected(shape_id, dx, dy)
            else:
                self._panel.rebuild_scene()
            return
        if self._rubber is not None and self._anchor is not None:
            self.scene().removeItem(self._rubber)
            self._rubber = None
            anchor = self._panel.document.snap_point(self.to_doc(self._anchor))
            end = self._panel.document.snap_point(self.to_doc(pos))
            self._anchor = None
            if self._panel.tool == "rect":
                self._panel.add_rect(anchor, end)
            return
        if self._anchor is not None:
            anchor = self._panel.document.snap_point(self.to_doc(self._anchor))
            end = self._panel.document.snap_point(self.to_doc(pos))
            self._anchor = None
            if self._panel.tool == "circle":
                radius = max(
                    abs(end[0] - anchor[0]),
                    abs(end[1] - anchor[1]),
                )
                if radius > 0:
                    self._panel.add_circle(anchor, radius)
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self._panel.tool == "polygon":
            self._panel.finish_polygon()
            return
        super().mouseDoubleClickEvent(event)


class CadPanel(QWidget):  # type: ignore[misc]  # PySide6 is untyped
    """CAD tab: toolbar, canvas, object table, DRC results."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.document = CadDocument("workbench-cad")
        self.tool = "select"
        self._polygon_points: list[tuple[float, float]] = []
        self._selected: str | None = None
        self._scene = QGraphicsScene(self)
        self._view = _CadView(self, self._scene, self)
        self._build_ui()
        self.rebuild_scene()

    # -- ui ----------------------------------------------------------------
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)

        tools = QHBoxLayout()
        tools.setSpacing(8)
        self._tool_buttons: dict[str, QPushButton] = {}
        for tool, label in (
            ("select", "Select"),
            ("rect", "Rect"),
            ("polygon", "Polygon"),
            ("circle", "Circle"),
            ("cpw", "CPW"),
            ("transmon", "Transmon"),
        ):
            button = QPushButton(label, self)
            button.setCheckable(True)
            button.clicked.connect(lambda _checked=False, t=tool: self.set_tool(t))
            tools.addWidget(button)
            self._tool_buttons[tool] = button
        self._tool_buttons["select"].setChecked(True)
        tools.addStretch(1)
        self._state_label = QLabel("Draft", self)
        self._state_label.setObjectName("draftPill")
        tools.addWidget(self._state_label)
        layout.addLayout(tools)

        params = QHBoxLayout()
        params.setSpacing(8)
        params.addWidget(QLabel("Layer", self))
        self._layer_combo = QComboBox(self)
        self._layer_combo.addItems([layer.name for layer in self.document.layers])
        params.addWidget(self._layer_combo)
        params.addWidget(QLabel("Grid (µm)", self))
        self._grid_spin = QDoubleSpinBox(self)
        self._grid_spin.setDecimals(2)
        self._grid_spin.setMinimum(0.01)
        self._grid_spin.setMaximum(100.0)
        self._grid_spin.setValue(self.document.grid_um)
        self._grid_spin.valueChanged.connect(self._grid_changed)
        params.addWidget(self._grid_spin)
        params.addWidget(QLabel("CPW w/gap/ground (µm)", self))
        self._cpw_w = QDoubleSpinBox(self)
        self._cpw_w.setRange(0.1, 10000.0)
        self._cpw_w.setValue(10.0)
        self._cpw_gap = QDoubleSpinBox(self)
        self._cpw_gap.setRange(0.1, 10000.0)
        self._cpw_gap.setValue(6.0)
        self._cpw_ground = QDoubleSpinBox(self)
        self._cpw_ground.setRange(0.1, 10000.0)
        self._cpw_ground.setValue(100.0)
        for spin in (self._cpw_w, self._cpw_gap, self._cpw_ground):
            params.addWidget(spin)
        params.addWidget(QLabel("Transmon pad/gap/JJ (µm)", self))
        self._tm_pad = QDoubleSpinBox(self)
        self._tm_pad.setRange(1.0, 10000.0)
        self._tm_pad.setValue(200.0)
        self._tm_gap = QDoubleSpinBox(self)
        self._tm_gap.setRange(0.1, 10000.0)
        self._tm_gap.setValue(30.0)
        self._tm_jj = QDoubleSpinBox(self)
        self._tm_jj.setRange(0.1, 1000.0)
        self._tm_jj.setValue(20.0)
        for spin in (self._tm_pad, self._tm_gap, self._tm_jj):
            params.addWidget(spin)
        params.addStretch(1)
        layout.addLayout(params)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self._undo_button = QPushButton("Undo", self)
        self._undo_button.clicked.connect(self._undo)
        self._redo_button = QPushButton("Redo", self)
        self._redo_button.clicked.connect(self._redo)
        self._delete_button = QPushButton("Delete selected", self)
        self._delete_button.clicked.connect(self._delete_selected)
        actions.addWidget(self._undo_button)
        actions.addWidget(self._redo_button)
        actions.addWidget(self._delete_button)
        actions.addStretch(1)
        self._measure_label = QLabel("", self)
        self._measure_label.setObjectName("mono")
        actions.addWidget(self._measure_label)
        layout.addLayout(actions)

        layout.addWidget(self._view, 1)

        self._object_table = QTableWidget(self)
        self._object_table.setColumnCount(3)
        self._object_table.setHorizontalHeaderLabels(["Shape", "Kind", "Layer"])
        self._object_table.setMaximumHeight(120)
        # Row selection (as the Layout object table does): a cell click
        # must select its row, otherwise selectedRows() is empty and the
        # selection handler never runs.
        self._object_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._object_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._object_table.itemSelectionChanged.connect(self._table_selection_changed)
        layout.addWidget(self._object_table)

        drc_row = QHBoxLayout()
        drc_row.setSpacing(8)
        drc_row.addWidget(QLabel("DRC profile", self))
        self._profile_combo = QComboBox(self)
        self._profile_combo.addItems([p.profile_id for p in list_profiles()])
        drc_row.addWidget(self._profile_combo)
        run_button = QPushButton("Run DRC", self)
        run_button.clicked.connect(self._run_drc)
        drc_row.addWidget(run_button)
        save_button = QPushButton("Save document…", self)
        save_button.clicked.connect(self._save_document)
        drc_row.addWidget(save_button)
        export_button = QPushButton("Export GDS…", self)
        export_button.clicked.connect(self._export_gds)
        drc_row.addWidget(export_button)
        drc_row.addStretch(1)
        layout.addLayout(drc_row)

        self._drc_text = QLabel("DRC has not run yet. The document is Draft until verified.", self)
        self._drc_text.setWordWrap(True)
        self._drc_text.setObjectName("utility")
        layout.addWidget(self._drc_text)

    # -- tools ---------------------------------------------------------------
    def set_tool(self, tool: str) -> None:
        self.tool = tool
        for name, button in self._tool_buttons.items():
            button.setChecked(name == tool)
        self._polygon_points = []
        if tool == "polygon":
            self._drc_text.setText("Polygon tool: click vertices, double-click to finish.")

    def _grid_changed(self, value: float) -> None:
        self.document.grid_um = value

    def current_layer(self) -> str:
        return str(self._layer_combo.currentText())

    def add_rect(
        self, a: tuple[float, float], b: tuple[float, float]
    ) -> None:
        if abs(b[0] - a[0]) < 1e-9 or abs(b[1] - a[1]) < 1e-9:
            return
        try:
            self.document.add_shape(
                "rect",
                self.current_layer(),
                x0=min(a[0], b[0]),
                y0=min(a[1], b[1]),
                x1=max(a[0], b[0]),
                y1=max(a[1], b[1]),
            )
        except ValueError as exc:
            QMessageBox.warning(self, "CAD", str(exc))
            return
        self.rebuild_scene()

    def add_circle(self, center: tuple[float, float], radius: float) -> None:
        try:
            self.document.add_shape(
                "circle", self.current_layer(), cx=center[0], cy=center[1], r=radius
            )
        except ValueError as exc:
            QMessageBox.warning(self, "CAD", str(exc))
            return
        self.rebuild_scene()

    def polygon_click(self, point: tuple[float, float]) -> None:
        self._polygon_points.append(point)
        self._drc_text.setText(
            f"Polygon tool: {len(self._polygon_points)} vertices — double-click to finish."
        )

    def finish_polygon(self) -> None:
        points = self._polygon_points
        self._polygon_points = []
        if len(points) < 3:
            self._drc_text.setText("Polygon needs at least 3 vertices.")
            return
        try:
            self.document.add_polygon(self.current_layer(), points)
        except ValueError as exc:
            QMessageBox.warning(self, "CAD", str(exc))
            return
        self.rebuild_scene()

    def place_primitive(self, kind: str, point: tuple[float, float]) -> None:
        try:
            if kind == "cpw":
                self.document.add_shape(
                    "cpw",
                    self.current_layer(),
                    x0=point[0],
                    x1=point[0] + 1000.0,
                    cy=point[1],
                    w=self._cpw_w.value(),
                    gap=self._cpw_gap.value(),
                    ground=self._cpw_ground.value(),
                )
            else:
                self.document.add_shape(
                    "transmon",
                    self.current_layer(),
                    cx=point[0],
                    cy=point[1],
                    pad_w=self._tm_pad.value(),
                    pad_h=self._tm_pad.value(),
                    gap=self._tm_gap.value(),
                    jj_w=self._tm_jj.value(),
                    jj_h=self._tm_jj.value(),
                )
        except ValueError as exc:
            QMessageBox.warning(self, "CAD", str(exc))
            return
        self.rebuild_scene()

    def move_selected(self, shape_id: str, dx: float, dy: float) -> None:
        try:
            self.document.move_shape(shape_id, dx, dy)
        except (KeyError, ValueError) as exc:
            QMessageBox.warning(self, "CAD", str(exc))
        self.rebuild_scene()

    def select_shape(self, shape_id: str | None) -> None:
        self._selected = shape_id
        if shape_id is None:
            self._measure_label.setText("")
            # Clear the table selection too: otherwise the row stays
            # highlighted and clicking it again does not fire
            # itemSelectionChanged, so the selection cannot be restored.
            self._object_table.clearSelection()
            self._refresh_state()
            return
        try:
            measured = self.document.measure_shape(shape_id)
        except KeyError:
            self._refresh_state()
            return
        self._measure_label.setText(
            f"{measured['width_um']:g} × {measured['height_um']:g} µm"
        )
        for row, shape in enumerate(self.document.shapes):
            if shape.shape_id == shape_id:
                self._object_table.selectRow(row)
                break
        self._refresh_state()

    def fit_view(self) -> None:
        """Fit the canvas to the drawn scene."""
        self._view.fitInView(self._scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    # -- scene ----------------------------------------------------------------
    def rebuild_scene(self) -> None:
        self._scene.clear()
        layers = {layer.name: layer for layer in self.document.layers}
        for index, shape in enumerate(self.document.shapes):
            layer = layers.get(shape.layer)
            if layer is not None and not layer.visible:
                continue
            color = LAYER_COLORS[index % len(LAYER_COLORS)]
            for poly in shape.to_polygons():
                points = [self._view.to_scene(p) for p in poly.points]
                item = QGraphicsPolygonItem(QPolygonF(points))
                item.setData(int(Qt.ItemDataRole.UserRole), shape.shape_id)
                item.setFlag(QGraphicsPolygonItem.GraphicsItemFlag.ItemIsSelectable, True)
                item.setBrush(QBrush(QColor(color)))
                item.setPen(QPen(QColor(color), 1))
                item.setSelected(shape.shape_id == self._selected)
                self._scene.addItem(item)
        xs = [x for shape in self.document.shapes for poly in shape.to_polygons() for x, _ in poly.points]
        ys = [y for shape in self.document.shapes for poly in shape.to_polygons() for _, y in poly.points]
        if xs and ys:
            self._scene.setSceneRect(min(xs) - 20, -max(ys) - 20, max(xs) - min(xs) + 40, max(ys) - min(ys) + 40)
        else:
            self._scene.setSceneRect(-100, -100, 200, 200)
        self._refresh_table()
        self._refresh_state()

    def _refresh_table(self) -> None:
        self._object_table.setRowCount(len(self.document.shapes))
        for row, shape in enumerate(self.document.shapes):
            for column, value in enumerate((shape.shape_id, shape.kind, shape.layer)):
                self._object_table.setItem(row, column, QTableWidgetItem(value))

    def _refresh_state(self) -> None:
        state = self.document.state
        profile = self.document.verified_profile
        self._state_label.setText(f"{state}" + (f" ({profile})" if profile else ""))
        self._state_label.setProperty("state", "attention" if state == "Draft" else "saved")
        self._state_label.style().unpolish(self._state_label)
        self._state_label.style().polish(self._state_label)
        self._undo_button.setEnabled(self.document.can_undo)
        self._redo_button.setEnabled(self.document.can_redo)
        self._delete_button.setEnabled(self._selected is not None)

    def _table_selection_changed(self) -> None:
        rows = self._object_table.selectionModel().selectedRows()
        if rows:
            shape = self.document.shapes[rows[0].row()]
            if shape.shape_id != self._selected:
                self.select_shape(shape.shape_id)

    def _undo(self) -> None:
        self.document.undo()
        self._clear_invalid_selection()
        self.rebuild_scene()

    def _redo(self) -> None:
        self.document.redo()
        self._clear_invalid_selection()
        self.rebuild_scene()

    def _clear_invalid_selection(self) -> None:
        """Drop a selection the history change removed (undo of a draw,
        redo of a delete): otherwise Delete stays enabled on a missing
        shape and raises KeyError from CadDocument._find()."""
        if self._selected is not None and not any(
            shape.shape_id == self._selected for shape in self.document.shapes
        ):
            self.select_shape(None)

    def _delete_selected(self) -> None:
        if self._selected is None:
            return
        self.document.delete_shape(self._selected)
        self.select_shape(None)
        self.rebuild_scene()

    # -- DRC / export ----------------------------------------------------------
    def _run_drc(self) -> None:
        profile = get_profile(str(self._profile_combo.currentText()))
        report = self.document.verify(profile)
        self._refresh_state()
        if report.passed:
            self._drc_text.setText(
                f"DRC {profile.profile_id} ({profile.name}): PASS — "
                f"{len(report.warnings)} warning(s)."
            )
        else:
            lines = [f"DRC {profile.profile_id}: FAIL — {len(report.errors)} error(s):"]
            lines.extend(f"[{f.severity}] {f.rule_id}: {f.message}" for f in report.findings)
            self._drc_text.setText("\n".join(lines))

    def _save_document(self) -> None:
        path, _selected = QFileDialog.getSaveFileName(
            self, "Save CAD document", "workbench-cad.json", "JSON (*.json)"
        )
        if not path:
            return
        try:
            self.document.save(path)
        except OSError as exc:
            QMessageBox.warning(self, "Save CAD document", f"Could not write {path}:\n{exc}")

    def _export_gds(self) -> None:
        # Same invariant as the CLI (AGENTS.md §3): failed verification
        # never exports. Verify against the selected profile first and
        # refuse to write on failure.
        profile = get_profile(str(self._profile_combo.currentText()))
        report = self.document.verify(profile)
        self._refresh_state()
        if not report.passed:
            self._drc_text.setText(
                f"DRC {profile.profile_id}: FAIL — {len(report.errors)} error(s); "
                "export refused."
            )
            QMessageBox.warning(
                self, "Export GDS",
                f"Refusing to export: DRC profile {profile.profile_id} failed "
                f"({len(report.errors)} error(s)). Run DRC for the findings; "
                "no file was written.",
            )
            return
        path, _selected = QFileDialog.getSaveFileName(
            self, "Export GDS", "workbench-cad.gds", "GDSII (*.gds)"
        )
        if not path:
            return
        try:
            GdsExporter().write(self.document.to_geometry(), GENERIC_2METAL, Path(path))
        except Exception as exc:  # noqa: BLE001 - export errors are user-facing
            QMessageBox.warning(self, "Export GDS", str(exc))
            return
        QMessageBox.information(
            self, "Export GDS", f"Wrote {path} (CAD state: {self.document.state})."
        )

    def export_json_text(self) -> str:
        return JsonExporter().render(self.document.to_geometry(), GENERIC_2METAL)


__all__ = ["CadPanel"]
