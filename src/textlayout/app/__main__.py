"""Entry point for the native desktop workbench (``textlayout-desktop``).

PySide6 is imported lazily here so that importing ``textlayout`` never pulls
Qt; the ``desktop`` extra provides it.

Startup order is deliberate: Qt imports → ``QApplication`` → splash screen
→ snapshot → window module import → window construction. The splash is
shown as soon as Qt is up so the user sees progress while the (still slow)
window import and construction finish; it is closed the moment the main
window is shown and never hides an error — see
:mod:`textlayout.app.splash`.
"""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    """Open the workbench on the retained ``02_cpw_50ohm`` snapshot."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox

    from textlayout.app.snapshot import SnapshotError, load_snapshot
    from textlayout.app.splash import create_splash, show_progress

    app = QApplication(list(argv) if argv is not None else sys.argv)
    app.setApplicationName("Text-to-Layout")
    # Best-effort: create_splash() returns None instead of raising, and the
    # splash is only cosmetic — startup continues identically without it.
    splash = create_splash()
    if splash is not None:
        splash.show()
        show_progress(splash, "Loading workbench…")
        app.processEvents()
    try:
        snapshot = load_snapshot()
    except SnapshotError as exc:
        # Close the splash before the error dialog so it never covers it.
        if splash is not None:
            splash.close()
        QMessageBox.critical(
            None, "Text-to-Layout", f"Could not load the retained snapshot:\n{exc}"
        )
        return 1
    # Imported after the splash is visible: this is the slow import
    # (window + panels + geometry stack).
    from textlayout.app.window import MainWindow

    show_progress(splash, "Building main window…")
    app.processEvents()
    try:
        window = MainWindow(snapshot)
        window.show()
    except BaseException:
        # Never leave the splash on screen when startup fails; the
        # exception itself propagates so the failure stays visible.
        if splash is not None:
            splash.close()
        raise
    if splash is not None:
        splash.finish(window)
    # Deferred until the event loop starts; the check itself runs on a
    # worker thread and is silent unless a newer release is available.
    QTimer.singleShot(0, window.start_update_check)
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
