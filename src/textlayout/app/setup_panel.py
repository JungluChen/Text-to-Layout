"""Setup / environment panel for the desktop workbench.

Shows the ``textlayout doctor`` checks with their honest statuses and,
for every missing tool, its install route with a per-item install button.
Installs are never silent: the button asks for confirmation with the
exact command, and the result is re-probed afterwards — the panel never
claims a solver is available when the probe says it is not. Availability
shown is always the last doctor probe, labelled with when it ran.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal, Slot, QThread
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from textlayout.doctor import DoctorReport, provisioning_entries, run_doctor
from textlayout.setup import InstallResult, confirmed_install


class _SetupWorker(QObject):  # type: ignore[misc]  # PySide6 is untyped
    finished = Signal(object)

    def __init__(self, work: Callable[[], object]) -> None:
        super().__init__()
        self._work = work

    def run(self) -> None:
        try:
            self.finished.emit(self._work())
        except Exception as exc:  # noqa: BLE001 - worker errors are shown, not fatal
            self.finished.emit(exc)


class SetupPanel(QWidget):  # type: ignore[misc]  # PySide6 is untyped
    """Setup tab: doctor checks + per-item confirmed installs."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._thread: QThread | None = None
        self._worker: _SetupWorker | None = None
        self._last_probe: str | None = None
        self._closing = False
        self._build_ui()

    def begin_shutdown(self) -> None:
        """Stop starting follow-up work (called from MainWindow.closeEvent).

        Without this, an install finishing while closeEvent waits for it
        would deliver _install_finished, which re-probes via
        run_doctor_check() and starts a fresh worker *after* the
        shutdown wait already succeeded — the app could then exit with
        a running QThread.
        """
        self._closing = True

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        layout.addWidget(QLabel("Environment", self))
        header = QHBoxLayout()
        self._check_button = QPushButton("Run doctor check", self)
        self._check_button.clicked.connect(self.run_doctor_check)
        header.addWidget(self._check_button)
        self._probe_label = QLabel("No probe has run yet in this session.", self)
        self._probe_label.setObjectName("utility")
        header.addWidget(self._probe_label, 1)
        layout.addLayout(header)

        self._checks_table = QTableWidget(self)
        self._checks_table.setColumnCount(3)
        self._checks_table.setHorizontalHeaderLabels(["Check", "Status", "Detail"])
        self._checks_table.setMaximumHeight(260)
        layout.addWidget(self._checks_table)

        layout.addWidget(QLabel("Missing tools — install one at a time, with confirmation.", self))
        self._provision_table = QTableWidget(self)
        self._provision_table.setColumnCount(3)
        self._provision_table.setHorizontalHeaderLabels(["Tool", "Install command / note", ""])
        self._provision_table.setMaximumHeight(200)
        layout.addWidget(self._provision_table)
        self._provision_label = QLabel(
            "Run the doctor check to list missing tools and their install routes.", self
        )
        self._provision_label.setWordWrap(True)
        self._provision_label.setObjectName("utility")
        layout.addWidget(self._provision_label)
        layout.addStretch(1)

    # -- doctor ---------------------------------------------------------------
    def run_doctor_check(self) -> None:
        if self._closing:
            return
        self._check_button.setEnabled(False)
        self._run_in_thread(lambda: run_doctor(probe_catalog=False), self._doctor_finished)

    @Slot(object)  # type: ignore[untyped-decorator]
    def _doctor_finished(self, result: object) -> None:
        self._check_button.setEnabled(True)
        if isinstance(result, Exception):
            QMessageBox.warning(self, "Doctor check", f"The doctor check failed:\n{result}")
            return
        assert isinstance(result, DoctorReport)
        self.populate(result)

    def populate(self, report: DoctorReport) -> None:
        self._last_probe = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        self._probe_label.setText(f"Last probe: {self._last_probe} (doctor probe, not a claim).")
        checks = report.checks
        self._checks_table.setRowCount(len(checks) + 1)
        rows = [(c.name, c.status, c.detail) for c in checks]
        rows.append(
            ("PySide6 (desktop runtime)", "FOUND", "This app is running on it.")
        )
        for row_index, (name, status, detail) in enumerate(rows):
            for column, value in enumerate((name, status, detail)):
                self._checks_table.setItem(row_index, column, QTableWidgetItem(value))
        entries = provisioning_entries(report.checks)
        self._provision_table.setRowCount(len(entries))
        for row_index, entry in enumerate(entries):
            self._provision_table.setItem(row_index, 0, QTableWidgetItem(str(entry["tool"])))
            command = str(entry["install_command"]) or str(entry["note"])
            self._provision_table.setItem(row_index, 1, QTableWidgetItem(command))
            button = QPushButton("Install…", self)
            button.setEnabled(bool(entry["runnable"]))
            tool = str(entry["tool"])
            if not entry["runnable"]:
                button.setToolTip("No executable installer — see the note.")
            button.clicked.connect(lambda _checked=False, t=tool: self._confirm_install(t))
            self._provision_table.setCellWidget(row_index, 2, button)
        if entries:
            self._provision_label.setText(
                f"{len(entries)} tool(s) missing. Each install asks for confirmation "
                "and is re-probed afterwards; nothing is installed silently."
            )
        else:
            self._provision_label.setText("No missing tools with install routes.")

    # -- installs ---------------------------------------------------------------
    def _confirm_install(self, tool: str) -> None:
        from textlayout.provisioning import install_route

        route = install_route(tool)
        command = route.command if route else ""
        answer = QMessageBox.question(
            self,
            f"Install {tool}?",
            f"This will run:\n{command}\n\nNothing else will be installed.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._run_in_thread(
            lambda: confirmed_install(tool, confirm=True, log_path="out/setup/install-log.json"),
            self._install_finished,
        )

    @Slot(object)  # type: ignore[untyped-decorator]
    def _install_finished(self, result: object) -> None:
        if isinstance(result, Exception):
            QMessageBox.warning(self, "Install", f"The install failed:\n{result}")
            return
        assert isinstance(result, InstallResult)
        QMessageBox.information(
            self,
            f"Install {result.tool}: {result.status}",
            result.detail or result.status,
        )
        if not self._closing:
            self.run_doctor_check()

    # -- threading --------------------------------------------------------------
    def wait_for_worker(self, timeout_ms: int = 6000) -> bool:
        """Wait for a running doctor/install worker to finish.

        Returns True when no worker is running (or it finished within the
        timeout). A worker blocked in a long install can outlast the
        timeout; the caller must defer the close and retry rather than
        tearing the thread down mid-install.
        """
        thread = self._thread
        if thread is None or not thread.isRunning():
            return True
        thread.quit()
        finished = bool(thread.wait(timeout_ms))
        if finished:
            # The thread is done; clear the references now instead of
            # waiting for the queued _thread_finished slot (which only
            # runs when the event loop spins). The slot is sender-guarded,
            # so it will not clobber a worker started afterwards.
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
        worker = _SetupWorker(work)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(on_finished)
        worker.finished.connect(thread.quit)
        thread.finished.connect(self._thread_finished)
        self._thread = thread
        self._worker = worker
        thread.start()

    @Slot()  # type: ignore[untyped-decorator]
    def _thread_finished(self) -> None:
        # Guard by sender: a stale finished signal must not clear a
        # worker that started after wait_for_worker() already cleared
        # the references for this thread.
        if self.sender() is self._thread:
            self._thread = None
            self._worker = None


__all__ = ["SetupPanel"]
