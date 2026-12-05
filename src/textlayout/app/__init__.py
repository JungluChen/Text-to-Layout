"""Native desktop workbench (PySide6).

This package is optional: the base install stays lean and importing
``textlayout`` never pulls Qt. The Qt window lives in
:mod:`textlayout.app.window` and is imported lazily by
:mod:`textlayout.app.__main__` (entry point ``textlayout-desktop``).
No physics lives in Qt — geometry comes from the deterministic generators
and evidence from the retained snapshot (see :mod:`textlayout.app.snapshot`).
"""

from __future__ import annotations

__all__ = ["Snapshot", "SnapshotError", "load_snapshot"]

from textlayout.app.snapshot import Snapshot, SnapshotError, load_snapshot
