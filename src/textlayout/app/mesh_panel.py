"""Mesh control panel for the desktop workbench.

Preset/custom cell sizes, live coarse/medium/fine classification with
reasons, user-editable thresholds, GCI inputs, mesh ladder, and Gmsh
mesh generation from the CAD document's geometry. All classification
is pure computation over :class:`~textlayout.mesh.MeshSpec`; nothing
here claims solver evidence.

The same spec also drives the openEMS FDTD grid: the panel shows the
grid derived from the current spec live, and "Prepare openEMS inputs"
writes ``openems_model.json`` / ``openems_model.m`` for the retained
device with that grid (input preparation only — no solver runs here).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot, QThread
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from textlayout.mesh import (
    GciResult,
    MeshSpec,
    MeshThresholds,
    build_ladder,
    classify,
    fdtd_grid_from_spec,
    richardson_gci,
    two_point_gci,
)
from textlayout.mesh.gmsh_pipeline import SubstrateStack, mesh_geometry, write_manifest
from textlayout.models import Geometry


class _MeshWorker(QObject):  # type: ignore[misc]  # PySide6 is untyped
    finished = Signal(object)

    def __init__(self, work: Callable[[], object]) -> None:
        super().__init__()
        self._work = work

    def run(self) -> None:
        try:
            self.finished.emit(self._work())
        except Exception as exc:  # noqa: BLE001 - worker errors are shown, not fatal
            self.finished.emit(exc)


class MeshPanel(QWidget):  # type: ignore[misc]  # PySide6 is untyped
    """Mesh tab: spec controls, live classification, ladder, GCI, generate.

    ``fdtd_defaults_provider`` supplies the device's geometry-derived
    FDTD defaults as ``(edge_rule_um, coarse_default_um, air_default_um)``
    so the panel can show the openEMS grid this spec produces; ``None``
    means no simulation device is connected and the grid preview is
    unavailable. ``openems_preparer`` writes openEMS inputs for the
    current spec into a directory and returns a one-line status; ``None``
    disables the prepare button.
    """

    def __init__(
        self,
        geometry_provider: Callable[[], Geometry],
        parent: QWidget | None = None,
        *,
        fdtd_defaults_provider: Callable[[], tuple[float, float, float] | None] | None = None,
        openems_preparer: Callable[[MeshSpec, Path], str] | None = None,
    ) -> None:
        super().__init__(parent)
        self._geometry_provider = geometry_provider
        self._fdtd_defaults_provider = fdtd_defaults_provider
        self._openems_preparer = openems_preparer
        self._gci: GciResult | None = None
        self._thread: QThread | None = None
        self._worker: _MeshWorker | None = None
        self._closing = False
        self._build_ui()
        self._reclassify()

    def begin_shutdown(self) -> None:
        """Stop starting new mesh-generation work (MainWindow.closeEvent)."""
        self._closing = True

    # -- ui ------------------------------------------------------------------
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)

        spec_box = QGroupBox("Mesh specification", self)
        spec_layout = QVBoxLayout(spec_box)
        row = QHBoxLayout()
        row.addWidget(QLabel("Preset", self))
        self._preset_combo = QComboBox(self)
        self._preset_combo.addItems(["coarse", "medium", "fine", "custom"])
        self._preset_combo.setCurrentText("custom")
        self._preset_combo.currentTextChanged.connect(self._reclassify)
        row.addWidget(self._preset_combo)
        row.addWidget(QLabel("Cell (µm)", self))
        self._cell_spin = QDoubleSpinBox(self)
        self._cell_spin.setRange(0.001, 100000.0)
        self._cell_spin.setDecimals(3)
        self._cell_spin.setValue(50.0)
        self._cell_spin.valueChanged.connect(self._reclassify)
        row.addWidget(self._cell_spin)
        row.addWidget(QLabel("Order", self))
        self._order_combo = QComboBox(self)
        self._order_combo.addItems(["1", "2"])
        self._order_combo.setCurrentText("2")
        self._order_combo.currentTextChanged.connect(self._reclassify)
        row.addWidget(self._order_combo)
        row.addStretch(1)
        spec_layout.addLayout(row)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Frequency (GHz)", self))
        self._freq_spin = QDoubleSpinBox(self)
        self._freq_spin.setRange(0.001, 1000.0)
        self._freq_spin.setDecimals(3)
        self._freq_spin.setValue(6.0)
        self._freq_spin.valueChanged.connect(self._reclassify)
        row2.addWidget(self._freq_spin)
        row2.addWidget(QLabel("ε_eff", self))
        self._eps_spin = QDoubleSpinBox(self)
        self._eps_spin.setRange(1.001, 100.0)
        self._eps_spin.setDecimals(3)
        self._eps_spin.setValue(6.225)
        self._eps_spin.valueChanged.connect(self._reclassify)
        row2.addWidget(self._eps_spin)
        row2.addWidget(QLabel("Smallest feature (µm)", self))
        self._feature_spin = QDoubleSpinBox(self)
        self._feature_spin.setRange(0.001, 100000.0)
        self._feature_spin.setDecimals(3)
        self._feature_spin.setValue(6.0)
        self._feature_spin.valueChanged.connect(self._reclassify)
        row2.addWidget(self._feature_spin)
        self._jj_check = QCheckBox("Has JJ", self)
        self._jj_check.stateChanged.connect(self._reclassify)
        row2.addWidget(self._jj_check)
        row2.addStretch(1)
        spec_layout.addLayout(row2)

        row3 = QHBoxLayout()
        row3.addWidget(QLabel("Per-axis cells x/y/z (µm, empty = uniform)", self))
        self._axis_spins: list[QDoubleSpinBox] = []
        for _ in range(3):
            spin = QDoubleSpinBox(self)
            spin.setRange(0.0, 100000.0)
            spin.setDecimals(3)
            spin.setSpecialValueText("uniform")
            spin.setValue(0.0)
            spin.valueChanged.connect(self._reclassify)
            self._axis_spins.append(spin)
            row3.addWidget(spin)
        row3.addStretch(1)
        spec_layout.addLayout(row3)
        layout.addWidget(spec_box)

        self._label = QLabel("—", self)
        self._label.setObjectName("sectionTitle")
        layout.addWidget(self._label)
        self._reasons = QTextBrowser(self)
        self._reasons.setReadOnly(True)
        self._reasons.setMaximumHeight(120)
        layout.addWidget(self._reasons)

        fdtd_box = QGroupBox("openEMS FDTD grid — derived from this spec", self)
        fdtd_layout = QVBoxLayout(fdtd_box)
        self._fdtd_label = QLabel("", self)
        self._fdtd_label.setObjectName("utility")
        self._fdtd_label.setWordWrap(True)
        fdtd_layout.addWidget(self._fdtd_label)
        layout.addWidget(fdtd_box)

        thresholds_box = QGroupBox("Classification thresholds (editable — re-classifies live)", self)
        thresholds_layout = QHBoxLayout(thresholds_box)
        self._threshold_spins: dict[str, QDoubleSpinBox] = {}
        for key, label, default in (
            ("elements_per_wavelength_fine", "λ/20 fine", 20.0),
            ("elements_per_wavelength_medium", "λ/10 med", 10.0),
            ("elements_across_feature_fine", "feature fine", 5.0),
            ("elements_across_feature_medium", "feature med", 3.0),
            ("gci_fine_pct", "GCI fine %", 0.2),
            ("gci_medium_pct", "GCI med %", 1.0),
        ):
            thresholds_layout.addWidget(QLabel(label, self))
            spin = QDoubleSpinBox(self)
            spin.setRange(0.001, 1000.0)
            spin.setDecimals(3)
            spin.setValue(default)
            spin.valueChanged.connect(self._reclassify)
            self._threshold_spins[key] = spin
            thresholds_layout.addWidget(spin)
        thresholds_layout.addStretch(1)
        layout.addWidget(thresholds_box)

        gci_box = QGroupBox("GCI — convergence evidence (optional)", self)
        gci_layout = QHBoxLayout(gci_box)
        gci_layout.addWidget(QLabel("Values (fine,medium,coarse)", self))
        self._gci_edit = QLineEdit(self)
        self._gci_edit.setPlaceholderText("e.g. 6.001, 6.000, 5.998")
        gci_layout.addWidget(self._gci_edit)
        gci_layout.addWidget(QLabel("Ratio r", self))
        self._gci_ratio = QDoubleSpinBox(self)
        self._gci_ratio.setRange(1.01, 10.0)
        self._gci_ratio.setDecimals(2)
        self._gci_ratio.setValue(1.4)
        gci_layout.addWidget(self._gci_ratio)
        gci_button = QPushButton("Compute GCI", self)
        gci_button.clicked.connect(self._compute_gci)
        gci_layout.addWidget(gci_button)
        self._gci_label = QLabel("No GCI evidence — label caps at medium.", self)
        self._gci_label.setObjectName("utility")
        self._gci_label.setWordWrap(True)
        gci_layout.addWidget(self._gci_label, 1)
        layout.addWidget(gci_box)

        ladder_box = QGroupBox("Mesh ladder (coarse → fine)", self)
        ladder_layout = QHBoxLayout(ladder_box)
        ladder_layout.addWidget(QLabel("Steps", self))
        self._ladder_steps = QSpinBox(self)
        self._ladder_steps.setRange(2, 6)
        self._ladder_steps.setValue(3)
        ladder_layout.addWidget(self._ladder_steps)
        ladder_layout.addWidget(QLabel("Ratio", self))
        self._ladder_ratio = QDoubleSpinBox(self)
        self._ladder_ratio.setRange(1.3, 4.0)
        self._ladder_ratio.setDecimals(2)
        self._ladder_ratio.setValue(1.4)
        ladder_layout.addWidget(self._ladder_ratio)
        ladder_button = QPushButton("Build ladder", self)
        ladder_button.clicked.connect(self._build_ladder)
        ladder_layout.addWidget(ladder_button)
        self._ladder_list = QListWidget(self)
        self._ladder_list.setMaximumHeight(80)
        ladder_layout.addWidget(self._ladder_list, 1)
        layout.addWidget(ladder_box)

        generate_row = QHBoxLayout()
        self._generate_button = QPushButton("Generate Gmsh mesh from CAD geometry", self)
        self._generate_button.clicked.connect(self._generate_mesh)
        generate_row.addWidget(self._generate_button)
        self._generate_label = QLabel("", self)
        self._generate_label.setObjectName("utility")
        self._generate_label.setWordWrap(True)
        generate_row.addWidget(self._generate_label, 1)
        layout.addLayout(generate_row)

        prepare_row = QHBoxLayout()
        self._prepare_button = QPushButton("Prepare openEMS inputs from this spec", self)
        self._prepare_button.clicked.connect(self._prepare_openems)
        self._prepare_button.setEnabled(self._openems_preparer is not None)
        if self._openems_preparer is None:
            self._prepare_button.setToolTip("No simulation device connected in this build.")
        prepare_row.addWidget(self._prepare_button)
        self._prepare_label = QLabel("", self)
        self._prepare_label.setObjectName("utility")
        self._prepare_label.setWordWrap(True)
        prepare_row.addWidget(self._prepare_label, 1)
        layout.addLayout(prepare_row)
        layout.addStretch(1)

    # -- spec ------------------------------------------------------------------
    def current_spec(self) -> MeshSpec:
        preset = str(self._preset_combo.currentText())
        freq = self._freq_spin.value()
        feature = self._feature_spin.value()
        order = int(self._order_combo.currentText())
        if preset != "custom":
            return MeshSpec.from_preset(
                preset,  # type: ignore[arg-type]
                frequency_ghz=freq,
                epsilon_eff=self._eps_spin.value(),
                smallest_feature_um=feature,
                has_jj=self._jj_check.isChecked(),
                element_order=order,
            )
        axes = tuple(
            spin.value() if spin.value() > 0 else None for spin in self._axis_spins
        )
        return MeshSpec(
            preset="custom",
            cell_size_um=self._cell_spin.value(),
            cell_size_x_um=axes[0],
            cell_size_y_um=axes[1],
            cell_size_z_um=axes[2],
            element_order=order,
            frequency_ghz=freq,
            epsilon_eff=self._eps_spin.value(),
            smallest_feature_um=feature,
            has_jj=self._jj_check.isChecked(),
        )

    def current_thresholds(self) -> MeshThresholds:
        return MeshThresholds(
            **{key: spin.value() for key, spin in self._threshold_spins.items()}
        )

    def _reclassify(self) -> None:
        # Presets derive their sizes; the explicit cell/axis spins do
        # not apply to them, so they are disabled rather than silently
        # discarded (the CLI preserves explicit sizes instead — spins
        # have no explicit/unset state, so disabling is the honest
        # analogue here).
        preset = str(self._preset_combo.currentText()) != "custom"
        self._cell_spin.setEnabled(not preset)
        for spin in self._axis_spins:
            spin.setEnabled(not preset)
        try:
            spec = self.current_spec()
            result = classify(spec, self.current_thresholds(), gci=self._gci)
        except ValueError as exc:
            self._label.setText("Invalid mesh spec")
            self._reasons.setPlainText(str(exc))
            return
        self._label.setText(f"Mesh classification: {result.label.upper()}")
        lines = list(result.reasons)
        lines.extend(f"WARNING: {w}" for w in result.warnings)
        self._reasons.setPlainText("\n".join(f"• {line}" for line in lines))
        self._update_fdtd_label(spec)

    def _update_fdtd_label(self, spec: MeshSpec) -> None:
        """Show the openEMS FDTD grid this spec produces, live.

        Classification still displays even when the grid cannot be
        derived (e.g. an anisotropic spec): the grid label reports the
        failure on its own instead of hiding the classification.
        """
        provider = self._fdtd_defaults_provider
        if provider is None:
            self._fdtd_label.setText(
                "FDTD grid preview unavailable — no simulation device connected."
            )
            return
        defaults = provider()
        if defaults is None:
            self._fdtd_label.setText(
                "FDTD grid preview unavailable — no simulation device connected."
            )
            return
        edge_rule, coarse_default, air_default = defaults
        try:
            grid = fdtd_grid_from_spec(
                spec,
                coarse_default_um=coarse_default,
                air_default_um=air_default,
                edge_rule_um=edge_rule,
            )
        except ValueError as exc:
            self._fdtd_label.setText(f"FDTD grid: cannot derive — {exc}")
            return
        text = (
            f"FDTD grid: fine {grid.fine_um:g} µm · coarse {grid.coarse_um:g} µm "
            f"· air {grid.air_um:g} µm (from cell {spec.cell_size_um:g} µm, "
            f"{spec.preset}; edge rule {edge_rule:g} µm)"
        )
        if grid.warnings:
            text += "\n" + "\n".join(f"WARNING: {w}" for w in grid.warnings)
        self._fdtd_label.setText(text)

    def _compute_gci(self) -> None:
        raw = self._gci_edit.text().strip()
        if not raw:
            self._gci = None
            self._gci_label.setText("No GCI evidence — label caps at medium.")
            self._reclassify()
            return
        try:
            values = [float(v) for v in raw.split(",")]
            ratio = self._gci_ratio.value()
            if len(values) == 3:
                self._gci = richardson_gci(values[0], values[1], values[2], ratio=ratio)
            elif len(values) == 2:
                self._gci = two_point_gci(
                    values[0], values[1], ratio=ratio, assumed_order=2.0
                )
            else:
                raise ValueError("enter 2 or 3 comma-separated values")
        except ValueError as exc:
            # A rejected computation must not leave the previous GCI
            # installed: clear it and reclassify so a stale FINE cannot
            # survive invalid input.
            self._gci = None
            self._gci_label.setText(f"GCI error: {exc}")
            self._reclassify()
            return
        assert self._gci is not None
        if self._gci.gci_fine_pct is None:
            # Nonconvergent ladder (non-positive observed order): no
            # percentage exists to format. Show the diagnostics and
            # still reclassify — a stale fine label must not survive.
            self._gci_label.setText(
                "GCI not computed: " + " ".join(self._gci.warnings)
            )
        else:
            self._gci_label.setText(
                f"GCI (fine) = {self._gci.gci_fine_pct:.3g}%"
                + ("; asymptotic range reached." if self._gci.in_asymptotic_range else "; NOT in asymptotic range.")
                + (" " + " ".join(self._gci.warnings) if self._gci.warnings else "")
            )
        self._reclassify()

    def _build_ladder(self) -> None:
        try:
            ladder = build_ladder(
                self.current_spec(),
                steps=self._ladder_steps.value(),
                ratio=self._ladder_ratio.value(),
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Mesh ladder", str(exc))
            return
        self._ladder_list.clear()
        for index, spec in enumerate(ladder):
            self._ladder_list.addItem(
                f"level {index}: cell {spec.cell_size_um:g} µm, order {spec.element_order}"
            )

    def _generate_mesh(self) -> None:
        if self._closing:
            return
        geometry = self._geometry_provider()
        if geometry.is_empty:
            QMessageBox.information(
                self, "Generate mesh", "The CAD document is empty — draw geometry first."
            )
            return
        directory = QFileDialog.getExistingDirectory(self, "Choose mesh output directory", "out/mesh")
        if not directory:
            return
        out = Path(directory)
        try:
            spec = self.current_spec()
            controls = spec.to_controls()
        except ValueError as exc:
            QMessageBox.warning(self, "Generate mesh", str(exc))
            return
        # Meshing runs in a worker thread: mesh_geometry() does 3-D
        # generation, quality calculations and file I/O, and a fine mesh
        # would otherwise freeze the workbench for a substantial period.
        self._generate_button.setEnabled(False)
        self._generate_label.setText("Generating mesh…")
        self._run_in_thread(
            lambda: self._run_mesh_generation(geometry, out, controls),
            self._generate_finished,
        )

    @staticmethod
    def _run_mesh_generation(geometry: Geometry, out: Path, controls: object) -> object:
        from textlayout.mesh.gmsh_pipeline import MeshControls

        assert isinstance(controls, MeshControls)
        manifest = mesh_geometry(
            geometry, SubstrateStack(), out / "model.msh", controls=controls
        )
        write_manifest(manifest, out / "mesh-manifest.json")
        return manifest

    @Slot(object)  # type: ignore[untyped-decorator]
    def _generate_finished(self, result: object) -> None:
        from textlayout.mesh.gmsh_pipeline import MeshManifest

        self._generate_button.setEnabled(True)
        if isinstance(result, Exception):
            QMessageBox.warning(self, "Generate mesh", str(result))
            self._generate_label.setText("Mesh generation failed — see the message.")
            return
        assert isinstance(result, MeshManifest)
        manifest = result
        status = f"Mesh status: {manifest.status}"
        if manifest.reason:
            status += f" — {manifest.reason}"
        status += " (The openEMS FDTD grid above is derived from the same spec.)"
        self._generate_label.setText(status)

    def _prepare_openems(self) -> None:
        """Write openEMS inputs for the current spec (worker thread)."""
        if self._closing or self._openems_preparer is None:
            return
        if self._thread is not None and self._thread.isRunning():
            QMessageBox.information(
                self, "Prepare openEMS inputs", "Wait for the running mesh task to finish."
            )
            return
        directory = QFileDialog.getExistingDirectory(
            self, "Choose openEMS output directory", "out/openems"
        )
        if not directory:
            return
        out = Path(directory)
        try:
            spec = self.current_spec()
        except ValueError as exc:
            QMessageBox.warning(self, "Prepare openEMS inputs", str(exc))
            return
        preparer = self._openems_preparer
        self._prepare_button.setEnabled(False)
        self._prepare_label.setText("Preparing openEMS inputs…")
        self._run_in_thread(
            lambda: preparer(spec, out),
            self._prepare_finished,
        )

    @Slot(object)  # type: ignore[untyped-decorator]
    def _prepare_finished(self, result: object) -> None:
        self._prepare_button.setEnabled(True)
        if isinstance(result, Exception):
            QMessageBox.warning(self, "Prepare openEMS inputs", str(result))
            self._prepare_label.setText("Preparation failed — see the message.")
            return
        assert isinstance(result, str)
        self._prepare_label.setText(result)

    # -- threading --------------------------------------------------------------
    def wait_for_worker(self, timeout_ms: int = 6000) -> bool:
        """Wait for a running mesh-generation worker to finish.

        Same contract as :meth:`SetupPanel.wait_for_worker`: True when
        no worker is running (or it finished in time); a worker that
        outlasts the timeout means the caller must defer and retry.
        """
        thread = self._thread
        if thread is None or not thread.isRunning():
            return True
        thread.quit()
        finished = bool(thread.wait(timeout_ms))
        if finished:
            self._thread = None
            self._worker = None
        return finished

    def _run_in_thread(
        self, work: Callable[[], object], on_finished: Callable[[object], None]
    ) -> None:
        if self._closing:
            return
        if self._thread is not None and self._thread.isRunning():
            return
        thread = QThread(self)
        worker = _MeshWorker(work)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(on_finished)
        worker.finished.connect(thread.quit)
        thread.finished.connect(self._thread_finished)
        self._thread = thread
        self._worker = worker
        thread.start()

    @Slot()
    def _thread_finished(self) -> None:
        if self.sender() is self._thread:
            self._thread = None
            self._worker = None


__all__ = ["MeshPanel"]
