"""Best-effort splash screen for the native desktop workbench.

The workbench used to show nothing until the main window appeared — tens of
seconds of blank screen while the Python import graph loaded. The splash is
shown as soon as Qt itself is up (right after ``QApplication`` is created)
so the user sees something while the remaining imports and window
construction finish.

Rules for this module:

* Best-effort only. :func:`create_splash` never raises: any failure returns
  ``None`` and startup continues without a splash.
* The splash never hides errors. It is closed before an error dialog is
  shown, and it is closed (not left on screen) if window construction
  raises — the exception itself always propagates.
* The splash is closed with :meth:`QSplashScreen.finish` as soon as the
  main window is shown, so it never lingers over the workbench.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QSplashScreen

_SPLASH_WIDTH = 560
_SPLASH_HEIGHT = 320
_BACKGROUND = QColor("#14213d")
_TITLE = QColor("#ffffff")
_SUBTITLE = QColor("#b8c4d6")


def create_splash() -> QSplashScreen | None:
    """Build the splash screen, or ``None`` if anything about it fails.

    Callers must still :meth:`QSplashScreen.show` it and pump the event loop
    once (``QApplication.processEvents()``) so it actually paints before the
    slow imports start.
    """
    try:
        pixmap = QPixmap(_SPLASH_WIDTH, _SPLASH_HEIGHT)
        pixmap.fill(_BACKGROUND)
        painter = QPainter(pixmap)
        try:
            title_font = painter.font()
            title_font.setPixelSize(28)
            painter.setFont(title_font)
            painter.setPen(_TITLE)
            painter.drawText(32, 140, "Text-to-Layout")
            subtitle_font = painter.font()
            subtitle_font.setPixelSize(15)
            painter.setFont(subtitle_font)
            painter.setPen(_SUBTITLE)
            painter.drawText(32, 175, "Native workbench")
        finally:
            painter.end()
        splash = QSplashScreen(pixmap)
        splash.setWindowFlags(Qt.WindowType.SplashScreen | Qt.WindowType.WindowStaysOnTopHint)
        return splash
    except Exception:  # noqa: BLE001 - splash is best-effort; never block startup
        return None


def show_progress(splash: QSplashScreen | None, message: str) -> None:
    """Update the splash progress text; a no-op without a splash."""
    if splash is not None:
        splash.showMessage(message, int(Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft))
