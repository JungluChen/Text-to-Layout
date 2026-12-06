"""Entry point for the native desktop workbench (``textlayout-desktop``).

PySide6 is imported lazily here so that importing ``textlayout`` never pulls
Qt; the ``desktop`` extra provides it.
"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    """Open the workbench on the retained ``02_cpw_50ohm`` snapshot."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox

    from textlayout.app.snapshot import SnapshotError, load_snapshot
    from textlayout.app.window import MainWindow

    app = QApplication(list(argv) if argv is not None else sys.argv)
    app.setApplicationName("Text-to-Layout")
    try:
        snapshot = load_snapshot()
    except SnapshotError as exc:
        QMessageBox.critical(
            None, "Text-to-Layout", f"Could not load the retained snapshot:\n{exc}"
        )
        return 1
    window = MainWindow(snapshot)
    window.show()
    # Deferred until the event loop starts; the check itself runs on a
    # worker thread and is silent unless a newer release is available.
    QTimer.singleShot(0, window.start_update_check)
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
