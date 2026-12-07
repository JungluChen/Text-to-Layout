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

import html
import json
from collections.abc import Callable
from pathlib import Path
from typing import cast

from PySide6.QtCore import (
    QEvent,
    QObject,
    QPointF,
    QRectF,
    Qt,
    QThread,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtGui import (
    QAction,
    QBrush,
    QCloseEvent,
    QColor,
    QDesktopServices,
    QFont,
    QKeySequence,
    QPainter,
    QPalette,
    QPen,
    QPolygonF,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGraphicsEllipseItem,
    QGraphicsPolygonItem,
    QGraphicsScene,
    QGraphicsView,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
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

from textlayout.app.cad_panel import CadPanel
from textlayout.app.mesh_panel import MeshPanel
from textlayout.app.setup_panel import SetupPanel
from textlayout.mesh import MeshSpec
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
from textlayout.updates import (
    UpdateResult,
    UpdateStatus,
    automatic_check_due,
    check_for_updates,
    current_version,
    default_state_path,
    environment_allows_update_check,
    load_update_state,
    record_update_result,
    result_for_release,
    save_update_state,
    should_show_update,
)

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
# Status is never carried by colour alone (Design.md): each ribbon stage also
# gets a distinct symbol next to its text status.
STATUS_SYMBOLS = {
    "pass": "✓",
    "input_files_prepared": "◐",
    "pending": "◐",
    "Unknown": "?",
}
MONO_STACK = '"SF Mono", Menlo, Consolas, "DejaVu Sans Mono", monospace'


def _tokens() -> dict[str, str]:
    dark = QApplication.palette().color(QPalette.ColorRole.Window).lightness() < 128
    return TOKENS_DARK if dark else TOKENS_LIGHT


def _mix(foreground: str, background: str, ratio: float) -> str:
    """Blend two token colours; derived surfaces stay tied to the tokens."""
    front = QColor(foreground)
    back = QColor(background)
    blended = QColor(
        round(front.red() * ratio + back.red() * (1 - ratio)),
        round(front.green() * ratio + back.green() * (1 - ratio)),
        round(front.blue() * ratio + back.blue() * (1 - ratio)),
    )
    return cast("str", blended.name())


def _label(text: str, object_name: str, parent: QWidget | None = None) -> QLabel:
    label = QLabel(text, parent)
    label.setObjectName(object_name)
    return label


def _panel(object_name: str, parent: QWidget | None = None) -> QFrame:
    panel = QFrame(parent)
    panel.setObjectName(object_name)
    panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    return panel


class _LayoutView(QGraphicsView):  # type: ignore[misc]  # PySide6 is untyped (optional extra)
    """Layout canvas: opaque token surface, faint grid, foreground scale bar.

    The retained CPW is 1000 µm long and 122 µm wide, so the view is rotated
    to put the long axis horizontal; scene coordinates (and therefore the
    object table, inspector vertices and scene rect) stay in layout space.
    """

    def __init__(self, scene: QGraphicsScene, parent: QWidget) -> None:
        super().__init__(scene, parent)
        self.tokens: dict[str, str] = TOKENS_LIGHT
        self.fit_mode = True
        self.port_labels: list[tuple[QPointF, str]] = []
        self.setObjectName("layoutCanvas")
        self.setMinimumHeight(190)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.rotate(-90)

    def fit(self) -> None:
        self.fit_mode = True
        self.fitInView(self.scene().sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def zoom(self, factor: float) -> None:
        self.fit_mode = False
        self.scale(factor, factor)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self.fit_mode:
            self.fitInView(self.scene().sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        painter.fillRect(rect, QColor(_mix(self.tokens["content"], self.tokens["surface"], 0.03)))
        step = 50.0
        pen = QPen(QColor(_mix(self.tokens["content"], self.tokens["surface"], 0.10)))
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

    def drawForeground(self, painter: QPainter, rect: QRectF) -> None:
        del rect
        # Port labels are drawn in viewport space so they stay upright and
        # inside the canvas at either end of the rotated device.
        label_font = QFont()
        label_font.setPixelSize(12)
        painter.save()
        painter.resetTransform()
        painter.setFont(label_font)
        for scene_pos, name in self.port_labels:
            point = self.mapFromScene(scene_pos)
            text_width = painter.fontMetrics().horizontalAdvance(name)
            if point.x() < self.viewport().width() / 2:
                x = point.x() + 8
            else:
                x = point.x() - 8 - text_width
            y = point.y() + 4
            painter.fillRect(
                QRectF(x - 2, y - 11, text_width + 4, 14),
                QColor(_mix(self.tokens["surface"], self.tokens["surface"], 1.0)),
            )
            painter.setPen(QPen(QColor(self.tokens["secondary"])))
            painter.drawText(QPointF(x, y), name)
        transform = self.transform()
        scale = (transform.m11() ** 2 + transform.m12() ** 2) ** 0.5  # px per µm
        if scale > 0:
            nice = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000]
            length_um = max((n for n in nice if n * scale <= 120), default=1)
            width = length_um * scale
            x0, y0 = 16.0, self.viewport().height() - 20.0
            pen = QPen(QColor(self.tokens["content"]), 2)
            painter.setPen(pen)
            painter.drawLine(QPointF(x0, y0), QPointF(x0 + width, y0))
            painter.drawLine(QPointF(x0, y0 - 4), QPointF(x0, y0 + 4))
            painter.drawLine(QPointF(x0 + width, y0 - 4), QPointF(x0 + width, y0 + 4))
            font = QFont()
            font.setPixelSize(14)
            painter.setFont(font)
            painter.drawText(QPointF(x0, y0 - 8), f"{length_um:g} µm")
        painter.restore()


class _UpdateCheckWorker(QObject):  # type: ignore[misc]  # PySide6 is untyped
    finished = Signal(object)

    def __init__(self, checker: Callable[[], UpdateResult]) -> None:
        super().__init__()
        self._checker = checker

    def run(self) -> None:
        try:
            result = self._checker()
        except Exception:  # update checks must never crash the workbench
            result = UpdateResult(
                status=UpdateStatus.UNAVAILABLE,
                current_version=current_version(),
                message="The update check could not be completed.",
            )
        self.finished.emit(result)


class MainWindow(QMainWindow):  # type: ignore[misc]  # PySide6 is untyped (optional extra)
    """Native workbench for one retained benchmark revision."""

    def __init__(
        self,
        snapshot: Snapshot,
        *,
        update_state_path: Path | None = None,
        update_checker: Callable[[], UpdateResult] | None = None,
    ) -> None:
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
        self._applying_theme = False
        self._update_state_path = update_state_path or default_state_path()
        self._update_state = load_update_state(self._update_state_path)
        self._update_checker = update_checker or (lambda: check_for_updates(current_version()))
        self._update_result: UpdateResult | None = None
        self._update_thread: QThread | None = None
        self._update_worker: _UpdateCheckWorker | None = None
        self._update_manual_pending = False
        self._update_manual_requested = False
        self.setWindowTitle("Text-to-Layout — 02_cpw_50ohm")
        self.resize(1280, 800)
        body_font = QFont()
        body_font.setPixelSize(16)
        self.setFont(body_font)
        self._build_header()
        self._build_update_banner()
        self._build_ribbon()
        self._build_pages()
        self._build_menus()
        self._build_toolbar()
        self._build_layout()
        self._apply_theme()
        self._refresh_draft()
        self._select_stage(2)
        self._select_polygon(0)

    # -- theme ------------------------------------------------------------
    def _apply_theme(self) -> None:
        """Apply the Design.md tokens for the system light/dark appearance.

        Native chrome (menus, toolbar, dialogs) keeps platform behaviour;
        content surfaces use the six semantic tokens, with derived border /
        muted / hover shades blended from them so light and dark stay in
        step. Type scale: body 16, utility 14, section 20 semibold,
        project title 24 semibold; 4px spacing unit, 6px control corners,
        8px panel corners, pointer controls at least 32px tall.
        """
        self._tokens = _tokens()
        t = self._tokens
        border = _mix(t["content"], t["surface"], 0.18)
        muted = _mix(t["content"], t["surface"], 0.05)
        hover = _mix(t["action"], t["surface"], 0.10)
        selected = _mix(t["action"], t["surface"], 0.18)
        passed_bg = _mix(t["passed"], t["surface"], 0.14)
        attention_bg = _mix(t["attention"], t["surface"], 0.14)
        self._applying_theme = True
        try:
            self.setStyleSheet(
                f"""
                QMainWindow, QWidget {{ background: {t["surface"]}; color: {t["content"]}; }}
                QLabel {{ background: transparent; }}
                QLabel#projectTitle {{ font-size: 24px; font-weight: 600; }}
                QLabel#sectionTitle {{ font-size: 20px; font-weight: 600; }}
                QLabel#utility, QLabel#utilityValue {{ font-size: 14px; }}
                QLabel#utility {{ color: {t["secondary"]}; }}
                QLabel#utilityValue {{ font-weight: 600; }}
                QLabel#mono, QLabel#revisionLabel {{
                    font-family: {MONO_STACK}; font-size: 14px; color: {t["secondary"]}; }}
                QLabel#draftPill {{ font-size: 14px; font-weight: 600; border-radius: 6px;
                    padding: 4px 10px; background: {passed_bg}; color: {t["passed"]}; }}
                QLabel#draftPill[state="attention"] {{
                    background: {attention_bg}; color: {t["attention"]}; }}
                QLabel#attentionBanner {{ font-size: 14px; border-radius: 8px;
                    padding: 8px 12px; background: {attention_bg}; color: {t["attention"]}; }}
                QFrame#updateBanner {{ background: {attention_bg};
                    border-bottom: 1px solid {border};
                    border-left: 4px solid {t["attention"]}; }}
                QLabel#updateBannerText {{ font-size: 14px; color: {t["content"]}; }}
                QLabel#plannedPill {{ font-size: 14px; font-weight: 600; border-radius: 6px;
                    padding: 4px 10px; background: {muted}; color: {t["secondary"]}; }}
                QFrame#headerPanel, QFrame#pagePanel {{
                    background: {t["surface"]}; border-bottom: 1px solid {border}; }}
                QFrame#cardPanel, QFrame#inspectorPanel {{
                    background: {t["surface"]}; border: 1px solid {border};
                    border-radius: 8px; }}
                QFrame#sidebarPanel {{ background: {muted};
                    border-right: 1px solid {border}; }}
                QMenuBar {{ background: {t["surface"]}; color: {t["content"]};
                    font-size: 14px; border-bottom: 1px solid {border}; }}
                QMenuBar::item {{ padding: 6px 10px; background: transparent; }}
                QMenuBar::item:selected {{ background: {hover}; border-radius: 6px; }}
                QToolBar {{ background: {t["surface"]}; border-bottom: 1px solid {border};
                    spacing: 8px; padding: 6px 12px; }}
                QToolButton {{ font-size: 14px; font-weight: 600; color: {t["content"]};
                    background: transparent; border: 1px solid transparent;
                    border-radius: 6px; padding: 6px 12px; min-height: 32px; }}
                QToolButton:hover {{ background: {hover}; }}
                QToolButton:pressed {{ background: {selected}; }}
                QToolButton:disabled {{ color: {t["secondary"]}; }}
                QToolButton:focus {{ border: 2px solid {t["action"]}; }}
                QPushButton {{ font-size: 14px; font-weight: 600; color: {t["content"]};
                    background: {t["surface"]}; border: 1px solid {border};
                    border-radius: 6px; padding: 6px 14px; min-height: 32px; }}
                QPushButton:hover {{ background: {hover}; }}
                QPushButton:pressed {{ background: {selected}; }}
                QPushButton:focus {{ border: 2px dashed {t["action"]}; }}
                QPushButton:disabled {{ color: {t["secondary"]}; }}
                QPushButton#ribbonButton {{ text-align: left; font-size: 16px;
                    border-radius: 8px; padding: 10px 14px; min-height: 56px; }}
                QPushButton#ribbonButton[statusRole="passed"] {{
                    border-left: 4px solid {t["passed"]}; }}
                QPushButton#ribbonButton[statusRole="attention"] {{
                    border-left: 4px solid {t["attention"]}; }}
                QPushButton#ribbonButton[statusRole="secondary"] {{
                    border-left: 4px solid {t["secondary"]}; }}
                QPushButton#ribbonButton:checked {{
                    background: {selected}; border: 2px solid {t["action"]}; }}
                QListWidget#navList {{ background: transparent; border: none;
                    font-size: 16px; outline: none; }}
                QListWidget#navList::item {{ padding: 10px 12px; border-radius: 6px;
                    color: {t["content"]}; }}
                QListWidget#navList::item:hover {{ background: {hover}; }}
                QListWidget#navList::item:selected {{ background: {selected};
                    color: {t["content"]}; font-weight: 600; }}
                QTabWidget::pane {{ background: {t["surface"]};
                    border: 1px solid {border}; border-radius: 8px; top: -1px; }}
                QTabBar::tab {{ font-size: 14px; font-weight: 600;
                    color: {t["secondary"]}; background: transparent;
                    border: 1px solid transparent; border-radius: 6px;
                    padding: 8px 16px; min-height: 32px; margin-right: 4px; }}
                QTabBar::tab:hover {{ background: {hover}; color: {t["content"]}; }}
                QTabBar::tab:selected {{ background: {selected}; color: {t["content"]};
                    border-bottom: 2px solid {t["action"]}; }}
                QPlainTextEdit, QTextBrowser {{ background: {t["surface"]};
                    color: {t["content"]}; border: 1px solid {border};
                    border-radius: 8px; padding: 10px; font-size: 16px;
                    selection-background-color: {selected}; }}
                QTextBrowser#stageDetail, QTextBrowser#inspector {{
                    font-size: 14px; border: none; padding: 4px; }}
                QPlainTextEdit#inspectData {{ font-family: {MONO_STACK};
                    font-size: 14px; }}
                QDoubleSpinBox {{ background: {t["surface"]}; color: {t["content"]};
                    font-family: {MONO_STACK}; font-size: 16px;
                    border: 1px solid {border}; border-radius: 6px;
                    padding: 6px 10px; min-height: 36px;
                    selection-background-color: {selected}; }}
                QDoubleSpinBox:focus {{ border: 2px solid {t["action"]}; }}
                QSpinBox {{ background: {t["surface"]}; color: {t["content"]};
                    font-family: {MONO_STACK}; font-size: 14px;
                    border: 1px solid {border}; border-radius: 6px;
                    padding: 6px 10px; min-height: 32px; }}
                QSpinBox:focus {{ border: 2px solid {t["action"]}; }}
                QComboBox {{ background: {t["surface"]}; color: {t["content"]};
                    font-size: 14px; border: 1px solid {border};
                    border-radius: 6px; padding: 6px 10px; min-height: 32px; }}
                QComboBox:focus {{ border: 2px solid {t["action"]}; }}
                QLineEdit {{ background: {t["surface"]}; color: {t["content"]};
                    font-family: {MONO_STACK}; font-size: 14px;
                    border: 1px solid {border}; border-radius: 6px;
                    padding: 6px 10px; min-height: 32px; }}
                QLineEdit:focus {{ border: 2px solid {t["action"]}; }}
                QCheckBox {{ font-size: 14px; }}
                QGroupBox {{ font-size: 14px; font-weight: 600;
                    border: 1px solid {border}; border-radius: 8px; margin-top: 8px; }}
                QGroupBox::title {{ subcontrol-origin: margin; left: 8px; padding: 0 4px; }}
                QListWidget {{ background: {t["surface"]}; color: {t["content"]};
                    border: 1px solid {border}; border-radius: 8px; font-size: 14px; }}
                QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
                    width: 20px; border-left: 1px solid {border}; background: {muted}; }}
                QTableWidget {{ background: {t["surface"]}; color: {t["content"]};
                    border: 1px solid {border}; border-radius: 8px;
                    gridline-color: {border}; font-size: 14px; outline: none; }}
                QTableWidget::item {{ padding: 8px; }}
                QTableWidget#runsTable::item {{ padding: 4px 6px; }}
                QTableWidget#runsTable QHeaderView::section {{ padding: 4px 6px; }}
                QTableWidget::item:selected {{ background: {selected};
                    color: {t["content"]}; }}
                QHeaderView::section {{ background: {muted}; color: {t["secondary"]};
                    font-size: 14px; font-weight: 600; border: none;
                    border-bottom: 1px solid {border}; padding: 8px; }}
                QGraphicsView#layoutCanvas {{ border: 1px solid {border};
                    border-radius: 8px; }}
                QStatusBar {{ background: {muted}; color: {t["secondary"]};
                    border-top: 1px solid {border}; font-size: 14px; }}
                QStatusBar QLabel {{ font-size: 14px; }}
                QScrollBar:vertical {{ width: 10px; background: transparent; }}
                QScrollBar::handle:vertical {{ background: {border};
                    border-radius: 5px; min-height: 32px; }}
                QScrollBar:horizontal {{ height: 10px; background: transparent; }}
                QScrollBar::handle:horizontal {{ background: {border};
                    border-radius: 5px; min-width: 32px; }}
                """
            )
        finally:
            self._applying_theme = False
        if hasattr(self, "_view"):
            self._view.tokens = self._tokens
            self._view.viewport().update()
        if hasattr(self, "_scene_items"):
            self._style_geometry()

    def _style_geometry(self) -> None:
        """Filled layer polygons; selection is stronger fill plus outline."""
        t = self._tokens
        layer_fill = QColor(_mix(t["action"], t["surface"], 0.42))
        selected_fill = QColor(_mix(t["action"], t["surface"], 0.72))
        for index, item in enumerate(self._scene_items):
            selected = index == self._selected
            item.setBrush(QBrush(selected_fill if selected else layer_fill))
            pen = QPen(QColor(t["action"]), 2 if selected else 1)
            pen.setCosmetic(True)
            item.setPen(pen)
        if hasattr(self, "_layer_swatch"):
            self._layer_swatch.setStyleSheet(
                f"background: {layer_fill.name()}; border: 1px solid {t['action']};"
                " border-radius: 4px;"
            )
            self._port_swatch.setStyleSheet(f"background: {t['action']}; border-radius: 6px;")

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
        self._check_updates_action = QAction("Check for &Updates…", self)
        self._check_updates_action.triggered.connect(lambda: self.start_update_check(manual=True))
        help_menu.addAction(self._check_updates_action)
        self._automatic_updates_action = QAction(
            "Automatically Check for Updates", self, checkable=True
        )
        env_allows = environment_allows_update_check()
        self._automatic_updates_action.setChecked(
            env_allows and self._update_state.automatic_update_check
        )
        self._automatic_updates_action.setEnabled(env_allows)
        if not env_allows:
            self._automatic_updates_action.setToolTip(
                "Disabled by TEXTLAYOUT_DISABLE_UPDATE_CHECK or TEXTLAYOUT_UPDATE_CHECK."
            )
        self._automatic_updates_action.triggered.connect(self._toggle_automatic_update_check)
        help_menu.addAction(self._automatic_updates_action)
        help_menu.addSeparator()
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
        self._run_action.setStatusTip("No solver connected in this build (openEMS is not bundled).")
        toolbar.addAction(self._run_action)
        export_action = QAction("Export Evidence", self)
        export_action.setStatusTip("Write the retained evidence summary to a Markdown file.")
        export_action.triggered.connect(self._export_evidence)
        toolbar.addAction(export_action)
        toolbar.addSeparator()
        self._run_reason_label = _label(
            "Run Simulation: no solver connected in this build.", "utility", self
        )
        toolbar.addWidget(self._run_reason_label)
        self._no_solver_label = QLabel(
            "Run Simulation unavailable: no solver connected in this build."
        )
        self.statusBar().addPermanentWidget(self._no_solver_label)

    def _build_header(self) -> None:
        self._project_label = _label("02_cpw_50ohm", "projectTitle", self)
        self._revision_label = _label(
            f"Revision {self._snapshot.revision_short} · retained artifact",
            "revisionLabel",
            self,
        )
        self._draft_label = _label("Saved", "draftPill", self)
        self._destination_label = _label("Local", "utilityValue", self)
        self._connection_label = _label("Ready", "utilityValue", self)
        header = _panel("headerPanel", self)
        row = QHBoxLayout(header)
        row.setContentsMargins(16, 12, 16, 12)
        row.setSpacing(12)
        row.addWidget(self._project_label)
        row.addWidget(self._revision_label)
        row.addWidget(self._draft_label)
        row.addStretch(1)
        row.addWidget(_label("Destination", "utility", self))
        row.addWidget(self._destination_label)
        row.addSpacing(12)
        row.addWidget(_label("Status", "utility", self))
        row.addWidget(self._connection_label)
        self._header = header

    def _build_update_banner(self) -> None:
        banner = _panel("updateBanner", self)
        row = QHBoxLayout(banner)
        row.setContentsMargins(16, 8, 16, 8)
        row.setSpacing(12)
        self._update_banner_label = _label("", "updateBannerText", self)
        self._update_banner_label.setWordWrap(True)
        self._update_banner_label.setAccessibleName("Update available")
        row.addWidget(self._update_banner_label, 1)
        self._update_notes_button = QPushButton("Release notes", self)
        self._update_notes_button.clicked.connect(self._open_release_notes)
        row.addWidget(self._update_notes_button)
        self._update_download_button = QPushButton("Download", self)
        self._update_download_button.clicked.connect(self._open_update_download)
        row.addWidget(self._update_download_button)
        dismiss_button = QPushButton("Dismiss", self)
        dismiss_button.clicked.connect(self._dismiss_update)
        row.addWidget(dismiss_button)
        banner.setVisible(False)
        self._update_banner = banner

    def _build_ribbon(self) -> None:
        ribbon = QWidget(self)
        row = QHBoxLayout(ribbon)
        row.setContentsMargins(16, 12, 16, 0)
        row.setSpacing(12)
        for index, stage in enumerate(self._stages):
            role = STATUS_COLORS.get(stage.status, "secondary")
            if stage.status == "Unknown":
                role = "secondary"
            symbol = STATUS_SYMBOLS.get(stage.status, "●")
            button = QPushButton(f"{stage.name}\n{symbol} {stage.status}", self)
            button.setObjectName("ribbonButton")
            button.setProperty("statusRole", role)
            button.setCheckable(True)
            button.setAccessibleName(f"{stage.name}: {stage.status}")
            button.clicked.connect(lambda _checked=False, i=index: self._select_stage(i))
            row.addWidget(button, 1)
            self._ribbon_buttons.append(button)
        self._stage_detail = QTextBrowser(self)
        self._stage_detail.setObjectName("stageDetail")
        self._stage_detail.setReadOnly(True)
        self._stage_detail.setMaximumHeight(88)
        self._ribbon = ribbon

    def _build_pages(self) -> None:
        # -- Intent -------------------------------------------------------
        self._prompt_edit = QPlainTextEdit(self)
        self._prompt_edit.setPlainText(self._snapshot.prompt)
        self._prompt_edit.setAccessibleName("Design prompt")
        self._prompt_edit.setMinimumHeight(112)
        self._prompt_edit.textChanged.connect(self._refresh_draft)
        self._spins: dict[str, QDoubleSpinBox] = {}
        intent = QWidget(self)
        intent_layout = QVBoxLayout(intent)
        intent_layout.setContentsMargins(16, 16, 16, 16)
        intent_layout.setSpacing(12)
        intent_layout.addWidget(_label("Design prompt", "sectionTitle", self))
        intent_layout.addWidget(self._prompt_edit)
        intent_layout.addWidget(_label("Typed parameters", "sectionTitle", self))
        params_card = _panel("cardPanel", self)
        params_grid = QGridLayout(params_card)
        params_grid.setContentsMargins(16, 12, 16, 12)
        params_grid.setHorizontalSpacing(16)
        params_grid.setVerticalSpacing(8)
        for row_index, (key, label, unit) in enumerate(PARAM_FIELDS):
            field_label = _label(f"{label} ({unit})", "utility", self)
            field_label.setMinimumWidth(176)
            spin = QDoubleSpinBox(self)
            spin.setSuffix(f" {unit}")
            spin.setDecimals(3)
            spin.setMinimum(0.0)
            spin.setMaximum(100000.0)
            spin.setValue(self._snapshot.parameters[key])
            spin.setAccessibleName(f"{label} ({unit})")
            spin.setMinimumWidth(200)
            spin.setMaximumWidth(240)
            spin.valueChanged.connect(self._refresh_draft)
            self._spins[key] = spin
            params_grid.addWidget(field_label, row_index, 0)
            params_grid.addWidget(spin, row_index, 1)
        params_grid.setColumnStretch(2, 1)
        intent_layout.addWidget(params_card)
        self._validation_label = _label("", "attentionBanner", self)
        self._validation_label.setWordWrap(True)
        self._validation_label.setVisible(False)
        intent_layout.addWidget(self._validation_label)
        self._stale_label = _label(
            "⚠ Evidence is from an earlier revision.", "attentionBanner", self
        )
        self._stale_label.setWordWrap(True)
        intent_layout.addWidget(self._stale_label)
        reset_button = QPushButton("Reset to retained inputs", self)
        reset_button.clicked.connect(self._reset_draft)
        reset_row = QHBoxLayout()
        reset_row.addWidget(reset_button)
        reset_row.addStretch(1)
        intent_layout.addLayout(reset_row)
        intent_layout.addStretch(1)

        # -- Layout -------------------------------------------------------
        layout_page = QWidget(self)
        page_layout = QVBoxLayout(layout_page)
        page_layout.setContentsMargins(16, 12, 16, 12)
        page_layout.setSpacing(8)
        controls = QHBoxLayout()
        controls.setSpacing(8)
        for label, slot in (
            ("Fit", self._fit_view),
            ("Zoom in", lambda: self._view.zoom(1.25)),
            ("Zoom out", lambda: self._view.zoom(0.8)),
            ("Reset view", self._fit_view),
        ):
            button = QPushButton(label, self)
            button.clicked.connect(slot)
            controls.addWidget(button)
        controls.addStretch(1)
        controls.addWidget(_label("Long axis horizontal", "utility", self))
        page_layout.addLayout(controls)
        self._scene: QGraphicsScene = QGraphicsScene(self)
        self._scene.selectionChanged.connect(self._scene_selection_changed)
        self._view: _LayoutView = _LayoutView(self._scene, self)
        page_layout.addWidget(self._view, 1)
        legend = QHBoxLayout()
        legend.setSpacing(8)
        self._layer_swatch = QLabel(self)
        self._layer_swatch.setFixedSize(16, 16)
        legend.addWidget(self._layer_swatch)
        legend.addWidget(_label("M1 metal", "utility", self))
        legend.addSpacing(8)
        self._port_swatch = QLabel(self)
        self._port_swatch.setFixedSize(12, 12)
        legend.addWidget(self._port_swatch)
        legend.addWidget(_label("Port", "utility", self))
        legend.addStretch(1)
        self._dimensions_label = _label("", "mono", self)
        legend.addWidget(self._dimensions_label)
        page_layout.addLayout(legend)
        self._object_table = QTableWidget(self)
        table_font = QFont()
        table_font.setPixelSize(14)
        self._object_table.setFont(table_font)
        self._object_table.setColumnCount(3)
        self._object_table.setHorizontalHeaderLabels(["Object", "Layer", "Vertices"])
        self._object_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._object_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self._object_table.setShowGrid(False)
        self._object_table.verticalHeader().setVisible(False)
        self._object_table.verticalHeader().setDefaultSectionSize(32)
        self._object_table.horizontalHeader().setFixedHeight(32)
        self._object_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self._object_table.setMaximumHeight(140)
        self._object_table.itemSelectionChanged.connect(self._table_selection_changed)
        page_layout.addWidget(self._object_table)
        self._ports_summary = _label("", "utility", self)
        self._ports_summary.setWordWrap(True)
        inspect_row = QHBoxLayout()
        inspect_row.setSpacing(12)
        self._inspect_button = QPushButton("Inspect Data", self)
        self._inspect_button.setCheckable(True)
        self._inspect_button.toggled.connect(self._toggle_inspect_data)
        inspect_row.addWidget(self._inspect_button)
        inspect_row.addWidget(self._ports_summary, 1)
        page_layout.addLayout(inspect_row)
        self._ports_text = QPlainTextEdit(self)
        self._ports_text.setObjectName("inspectData")
        self._ports_text.setReadOnly(True)
        self._ports_text.setMaximumHeight(120)
        self._ports_text.setVisible(False)
        page_layout.addWidget(self._ports_text)
        self._populate_layout()

        self._project_tabs = QTabWidget(self)
        self._project_tabs.addTab(intent, "Intent")
        self._project_tabs.addTab(layout_page, "Layout")
        self._cad_panel = CadPanel(self)
        self._project_tabs.addTab(self._cad_panel, "CAD")
        self._mesh_panel = MeshPanel(
            lambda: self._cad_panel.document.to_geometry(),
            self,
            fdtd_defaults_provider=self._mesh_fdtd_defaults,
            openems_preparer=self._prepare_openems_from_mesh,
        )
        self._project_tabs.addTab(self._mesh_panel, "Mesh")
        self._setup_panel = SetupPanel(self)
        self._project_tabs.addTab(self._setup_panel, "Setup")
        self._project_tabs.currentChanged.connect(self._tab_changed)

        # -- Runs ---------------------------------------------------------
        runs_page = QWidget(self)
        runs_layout = QVBoxLayout(runs_page)
        runs_layout.setContentsMargins(16, 16, 16, 16)
        runs_layout.setSpacing(12)
        runs_layout.addWidget(_label("Runs", "sectionTitle", self))
        runs_layout.addWidget(
            _label("Retained preparation record for this revision.", "utility", self)
        )
        self._runs_table = QTableWidget(self)
        self._runs_table.setObjectName("runsTable")
        self._runs_table.setFont(table_font)
        self._runs_table.setColumnCount(7)
        self._runs_table.setHorizontalHeaderLabels(
            ["Revision", "Stage", "Solver", "Executed", "Prepared", "Physics", "Generated"]
        )
        self._runs_table.setShowGrid(False)
        self._runs_table.verticalHeader().setVisible(False)
        self._runs_table.verticalHeader().setDefaultSectionSize(40)
        self._runs_table.horizontalHeader().setFixedHeight(36)
        self._runs_table.horizontalHeader().setStretchLastSection(False)
        self._runs_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        for column, width in enumerate((114, 154, 80, 72, 72, 74, 94)):
            self._runs_table.setColumnWidth(column, width)
        self._runs_table.setMaximumHeight(148)
        self._populate_runs()
        runs_layout.addWidget(self._runs_table)
        runs_layout.addStretch(1)

        self._pages = QStackedWidget(self)
        self._pages.setMinimumWidth(480)
        self._pages.addWidget(self._project_tabs)
        self._pages.addWidget(runs_page)
        for name in NAV_ITEMS[2:]:
            self._pages.addWidget(self._planned_page(name))

        # -- Sidebar + inspector ------------------------------------------
        self._nav = QListWidget(self)
        self._nav.setObjectName("navList")
        self._nav.addItems(NAV_ITEMS)
        self._nav.setCurrentRow(0)
        self._nav.setFixedWidth(224)
        self._nav.setAccessibleName("Workbench navigation")
        self._nav.currentRowChanged.connect(self._pages.setCurrentIndex)
        sidebar = _panel("sidebarPanel", self)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(12, 16, 12, 16)
        sidebar_layout.setSpacing(8)
        sidebar_layout.addWidget(self._nav, 1)
        sidebar_layout.addWidget(_label(f"Revision {self._snapshot.revision_short}", "mono", self))
        self._sidebar = sidebar

        self._inspector = QTextBrowser(self)
        self._inspector.setObjectName("inspector")
        self._inspector.setReadOnly(True)
        inspector_panel = _panel("inspectorPanel", self)
        inspector_panel.setMinimumWidth(280)
        inspector_panel.setMaximumWidth(360)
        inspector_layout = QVBoxLayout(inspector_panel)
        inspector_layout.setContentsMargins(16, 16, 16, 16)
        inspector_layout.setSpacing(8)
        inspector_layout.addWidget(_label("Selection", "sectionTitle", self))
        inspector_layout.addWidget(self._inspector, 1)
        self._inspector_panel = inspector_panel

    def _planned_page(self, name: str) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        layout.addWidget(_label(name, "sectionTitle", self))
        pill_row = QHBoxLayout()
        pill_row.addWidget(_label("Planned", "plannedPill", self))
        pill_row.addStretch(1)
        layout.addLayout(pill_row)
        card = _panel("cardPanel", self)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(16, 16, 16, 16)
        body = QLabel(
            f"{name} is planned — the function catalog is not yet wired into this view.",
            self,
        )
        body.setWordWrap(True)
        card_layout.addWidget(body)
        layout.addWidget(card)
        layout.addStretch(1)
        return page

    def _tab_changed(self, index: int) -> None:
        if index == 1:
            self._view.fit()
        elif index == 2:
            self._cad_panel.fit_view()

    def _toggle_inspect_data(self, checked: bool) -> None:
        self._ports_text.setVisible(checked)

    def _build_layout(self) -> None:
        central = QWidget(self)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._header)
        outer.addWidget(self._update_banner)
        outer.addWidget(self._ribbon)
        detail_row = QHBoxLayout()
        detail_row.setContentsMargins(16, 8, 16, 12)
        detail_row.addWidget(self._stage_detail, 1)
        outer.addLayout(detail_row)
        panes = QHBoxLayout()
        panes.setContentsMargins(0, 0, 16, 16)
        panes.setSpacing(16)
        panes.addWidget(self._sidebar)
        panes.addWidget(self._pages, 1)
        panes.addWidget(self._inspector_panel)
        outer.addLayout(panes, 1)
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
            marker = QGraphicsEllipseItem(-5.0, -5.0, 10.0, 10.0)
            marker.setPos(x, -y)
            marker.setFlag(QGraphicsEllipseItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
            marker.setBrush(QBrush(QColor(self._tokens["action"])))
            marker_pen = QPen(QColor(self._tokens["surface"]), 2)
            marker_pen.setCosmetic(True)
            marker.setPen(marker_pen)
            marker.setToolTip(f"{port.name} · {port.layer} · width {port.width:g} µm")
            self._scene.addItem(marker)
        self._view.port_labels = [
            (QPointF(port.center[0], -port.center[1]), port.name) for port in self._geometry.ports
        ]
        bbox = self._geometry_bbox()
        self._scene.setSceneRect(
            bbox["xmin"] - 10, -bbox["ymax"] - 10, bbox["width"] + 20, bbox["height"] + 20
        )
        self._dimensions_label.setText(f"Extent {bbox['width']:g} × {bbox['height']:g} µm")
        self._ports_summary.setText(
            "Ports: " + ", ".join(port.name for port in self._geometry.ports)
        )
        self._object_table.setRowCount(len(self._geometry.polygons))
        for index, polygon in enumerate(self._geometry.polygons):
            for column, value in enumerate(
                (f"Polygon {index + 1}", polygon.layer, str(len(polygon.points)))
            ):
                item = QTableWidgetItem(value)
                item.setFont(self._object_table.font())
                self._object_table.setItem(index, column, item)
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
        self._style_geometry()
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
            item = QTableWidgetItem(value)
            item.setFont(self._runs_table.font())
            item.setToolTip(value)
            self._runs_table.setItem(0, column, item)

    # -- interaction ------------------------------------------------------
    def _select_stage(self, index: int) -> None:
        for position, button in enumerate(self._ribbon_buttons):
            button.setChecked(position == index)
        stage = self._stages[index]
        self._stage_detail.setHtml(
            f'<span style="font-size:16px; font-weight:600;">'
            f"{html.escape(stage.name)}</span><br>"
            f'<span style="color:{self._tokens["secondary"]};">'
            f"{html.escape(stage.detail)}</span>"
        )
        self.statusBar().showMessage(f"Evidence stage: {stage.name} — {stage.status}", 5000)

    def _select_polygon(self, index: int) -> None:
        if not 0 <= index < len(self._scene_items):
            return
        self._selected = index
        for position, item in enumerate(self._scene_items):
            item.setSelected(position == index)
        self._style_geometry()
        self._object_table.selectRow(index)
        polygon = self._geometry.polygons[index]
        vertices = "; ".join(f"({x}, {y})" for x, y in polygon.points)
        xs = [x for x, _y in polygon.points]
        ys = [y for _x, y in polygon.points]
        self._inspector.setHtml(
            f'<span style="font-size:20px; font-weight:600;">Polygon {index + 1}</span>'
            f'<p style="color:{self._tokens["secondary"]};">'
            f"Layer: {html.escape(polygon.layer)}<br>"
            f"Bounds: {max(xs) - min(xs):g} × {max(ys) - min(ys):g} µm<br>"
            f"Vertices: {len(polygon.points)}</p>"
            f'<p style="color:{self._tokens["secondary"]};">'
            f"Original vertices (x, y), µm:</p>"
            f'<p style="font-family:{MONO_STACK}; font-size:14px;">'
            f"{html.escape(vertices)}.</p>"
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
        self._view.fit()

    def _current_parameters(self) -> dict[str, float]:
        return {key: spin.value() for key, spin in self._spins.items()}

    def _refresh_draft(self) -> None:
        valid, _parsed = validate_parameters(
            {key: spin.value() for key, spin in self._spins.items()}
        )
        if valid:
            self._validation_label.setText("")
            self._validation_label.setVisible(False)
        else:
            self._validation_label.setText(
                "⚠ Enter positive finite values in µm. "
                "Invalid draft values are retained for correction."
            )
            self._validation_label.setVisible(True)
        self._generate_action.setEnabled(valid)
        stale = is_stale(
            self._prompt_edit.toPlainText(), self._current_parameters(), self._snapshot
        )
        stale = stale or self._displayed_parameters != self._snapshot.parameters
        self._stale_label.setVisible(stale)
        self._draft_label.setText("Draft — evidence from an earlier revision" if stale else "Saved")
        self._draft_label.setProperty("state", "attention" if stale else "saved")
        self._draft_label.style().unpolish(self._draft_label)
        self._draft_label.style().polish(self._draft_label)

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

    def _mesh_fdtd_defaults(self) -> tuple[float, float, float]:
        """Geometry-derived FDTD defaults for the retained CPW device."""
        from textlayout.mesh import cpw_fdtd_defaults

        params = self._snapshot.parameters
        return cpw_fdtd_defaults(params["center_width_um"], params["gap_um"], params["length_um"])

    def _prepare_openems_from_mesh(self, mesh_spec: MeshSpec, out: Path) -> str:
        """Prepare openEMS inputs for the retained CPW using ``mesh_spec``.

        Input preparation only: the driver and model JSON are written with
        the spec-derived FDTD grid, and the returned line says exactly
        which grid was used. No solver runs here (openEMS is not bundled).
        """
        from textlayout.knowledge import GENERIC_2METAL
        from textlayout.mesh import classify
        from textlayout.schemas.dsl import LayoutSpec
        from textlayout.simulation.open_source import prepare_cpw_openems

        layout = LayoutSpec(
            component="CPW",
            technology="generic_2metal",
            target={"frequency_ghz": mesh_spec.frequency_ghz or 6.0},
            parameters=dict(self._snapshot.parameters),
        )
        geometry = self._generate_geometry(self._snapshot.parameters)
        result = prepare_cpw_openems(layout, geometry, GENERIC_2METAL, out, mesh=mesh_spec)
        model = json.loads((out / "openems_model.json").read_text(encoding="utf-8"))
        grid = model["mesh"]["fdtd_grid_um"]
        label = classify(mesh_spec).label
        return (
            f"openEMS inputs prepared in {out} — FDTD grid fine "
            f"{grid['fine_um']:g} µm / coarse {grid['coarse_um']:g} µm / air "
            f"{grid['air_um']:g} µm, classification {label.upper()} "
            f"(retained CPW; {result.status}, no solver executed)."
        )

    def _prepare_simulation(self) -> None:
        self._nav.setCurrentRow(1)
        self._runs_table.selectRow(0)
        simulation: dict[str, object] = self._snapshot.verification["simulation_evidence"]
        prepared: list[str] = cast("list[str]", simulation["prepared_input_files"])
        self.statusBar().showMessage(
            "Inputs already prepared for this revision: "
            + ", ".join(prepared)
            + ". No solver executed.",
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
        self._inspector_panel.setVisible(self._inspector_action.isChecked())

    # -- updates ----------------------------------------------------------
    def start_update_check(self, *, manual: bool = False) -> None:
        """Start a non-blocking GitHub Releases check.

        Automatic checks honour the opt-out preference/environment and run
        at most once per 24 hours.  A cached newer release is shown without
        another network request.  Manual checks always run and report every
        outcome explicitly.
        """
        self._update_state = load_update_state(self._update_state_path)
        if not manual and self._update_state.cached_release is not None:
            cached = result_for_release(current_version(), self._update_state.cached_release)
            if should_show_update(cached, self._update_state):
                self._show_update_banner(cached)
        if self._update_thread is not None and self._update_thread.isRunning():
            self._update_manual_pending = self._update_manual_pending or manual
            return
        if not manual and not automatic_check_due(self._update_state):
            return
        if manual:
            self.statusBar().showMessage("Checking for updates…")
        self._check_updates_action.setEnabled(False)
        self._update_manual_requested = manual
        thread = QThread(self)
        worker = _UpdateCheckWorker(self._update_checker)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        # Bound QObject slots: Qt queues these to the GUI thread.  A plain
        # Python lambda would run in the worker thread and touch widgets.
        worker.finished.connect(self._update_check_finished)
        worker.finished.connect(thread.quit)
        thread.finished.connect(self._update_thread_finished)
        self._update_thread = thread
        self._update_worker = worker
        thread.start()

    @Slot()  # type: ignore[untyped-decorator]
    def _update_thread_finished(self) -> None:
        self._update_thread = None
        self._update_worker = None
        self._check_updates_action.setEnabled(True)

    @Slot(object)  # type: ignore[untyped-decorator]
    def _update_check_finished(self, result: UpdateResult) -> None:
        report_manually = self._update_manual_requested or self._update_manual_pending
        self._update_manual_requested = False
        self._update_manual_pending = False
        self._update_state = record_update_result(
            load_update_state(self._update_state_path), result
        )
        save_update_state(self._update_state_path, self._update_state)
        if should_show_update(result, self._update_state, manual=report_manually):
            self._show_update_banner(result)
        elif result.status in {UpdateStatus.UP_TO_DATE, UpdateStatus.NO_RELEASE}:
            self._update_banner.setVisible(False)
        if report_manually:
            self._report_update_result(result)

    def _show_update_banner(self, result: UpdateResult) -> None:
        self._update_result = result
        self._update_banner_label.setText(
            f"⚠ Update available: Text-to-Layout {result.latest_version} "
            f"(current {result.current_version}). It will not be installed automatically."
        )
        self._update_notes_button.setEnabled(result.release is not None)
        self._update_download_button.setVisible(result.download_url is not None)
        self._update_banner.setVisible(True)

    def _report_update_result(self, result: UpdateResult) -> None:
        if result.status is UpdateStatus.UPDATE_AVAILABLE:
            QMessageBox.information(
                self,
                "Update available",
                f"Text-to-Layout {result.latest_version} is available "
                f"(current {result.current_version}). Use the banner links to "
                "read the release notes or download it; nothing was installed.",
            )
        elif result.status is UpdateStatus.UP_TO_DATE:
            QMessageBox.information(
                self,
                "Text-to-Layout is up to date",
                f"Current version: {result.current_version}\n"
                f"Latest version: {result.latest_version}",
            )
        elif result.status is UpdateStatus.NO_RELEASE:
            QMessageBox.information(
                self,
                "No published release",
                f"Current version: {result.current_version}\n"
                "No published GitHub release was found yet.",
            )
        else:
            QMessageBox.warning(
                self,
                "Update check unavailable",
                result.message or "The update check could not be completed.",
            )

    def _open_release_notes(self) -> None:
        if self._update_result is not None and self._update_result.release is not None:
            QDesktopServices.openUrl(QUrl(self._update_result.release.html_url))

    def _open_update_download(self) -> None:
        if self._update_result is not None and self._update_result.download_url:
            QDesktopServices.openUrl(QUrl(self._update_result.download_url))

    def _dismiss_update(self) -> None:
        self._update_banner.setVisible(False)
        if self._update_result is not None and self._update_result.latest_version:
            self._update_state = load_update_state(self._update_state_path)
            self._update_state.dismissed_version = self._update_result.latest_version
            save_update_state(self._update_state_path, self._update_state)

    def _toggle_automatic_update_check(self, checked: bool) -> None:
        self._update_state = load_update_state(self._update_state_path)
        self._update_state.automatic_update_check = checked
        save_update_state(self._update_state_path, self._update_state)
        if checked:
            self.start_update_check()

    def _about(self) -> None:
        QMessageBox.about(
            self,
            "About Text-to-Layout",
            f"Text-to-Layout {current_version()} — local-first evidence-driven cQED layout.\n"
            "This workbench shows the retained 02_cpw_50ohm benchmark revision.\n"
            "No solver is connected in this build.\n"
            "Automatic update checks only query GitHub Releases and can be "
            "disabled in Help; updates are never installed silently.",
        )

    def closeEvent(self, event: QCloseEvent) -> None:
        # Suppress follow-up workers first: an install finishing while
        # this method waits would otherwise re-probe and start a fresh
        # worker after the wait already succeeded.
        self._setup_panel.begin_shutdown()
        self._mesh_panel.begin_shutdown()
        thread = self._update_thread
        if thread is not None and thread.isRunning():
            # Request shutdown before waiting: quit() is queued to the
            # QThread's event loop, while wait() blocks this GUI thread.
            thread.quit()
            if not thread.wait(6000):
                event.ignore()
                self.statusBar().showMessage(
                    "Finishing the update check before closing…", 5000
                )
                QTimer.singleShot(100, self.close)
                return
            # Deliver the queued result/cleanup slots before teardown.
            QApplication.processEvents()
        if not self._setup_panel.wait_for_worker(6000):
            event.ignore()
            self.statusBar().showMessage(
                "Finishing the setup task before closing…", 5000
            )
            QTimer.singleShot(100, self.close)
            return
        if not self._mesh_panel.wait_for_worker(6000):
            event.ignore()
            self.statusBar().showMessage(
                "Finishing mesh generation before closing…", 5000
            )
            QTimer.singleShot(100, self.close)
            return
        QApplication.processEvents()
        super().closeEvent(event)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if (
            event.type() == QEvent.Type.PaletteChange
            and not self._applying_theme
            and _tokens() != self._tokens
        ):
            self._apply_theme()
            self._select_stage(
                next(
                    (i for i, b in enumerate(self._ribbon_buttons) if b.isChecked()),
                    2,
                )
            )
            self._select_polygon(self._selected)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self.width() < 1200:
            self._inspector_panel.setVisible(False)
            self._inspector_action.setChecked(False)
        elif not self._inspector_panel.isVisible():
            self._inspector_panel.setVisible(True)
            self._inspector_action.setChecked(True)
