# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the Text-to-Layout native workbench.

One parametrized spec for all three OSs; the output differs by platform:
- macOS: ``Text-to-Layout.app`` bundle (unsigned — signing/notarisation
  needs the owner's Apple Developer identity; see docs/design/macos-app.md).
- Windows: one-file ``textlayout-desktop.exe`` (no console).
- Linux: onedir ``textlayout-desktop/`` (wrapped as an AppImage by
  scripts/package_desktop.py --appimage).

The retained 02_cpw_50ohm snapshot (web/assets) is bundled as
``textlayout/data/workbench`` — the same bytes the wheel ships via the
hatch force-include, and the same source of truth. No solver binaries
are bundled: Run Simulation stays disabled in this build.
"""

import os
import sys

from PyInstaller.utils.hooks import copy_metadata

REPO = os.path.dirname(SPECPATH)

a = Analysis(
    [os.path.join(REPO, "src", "textlayout", "app", "__main__.py")],
    pathex=[os.path.join(REPO, "src")],
    binaries=[],
    datas=[
        (os.path.join(REPO, "web", "assets"), "textlayout/data/workbench"),
        # The update checker reads the installed distribution version; a
        # frozen app has no site-packages metadata unless it is bundled.
        *copy_metadata("text-to-gds"),
    ],
    hiddenimports=[
        "textlayout.app.window",
        "textlayout.app.snapshot",
        "textlayout.updates",
        # Lazy-import targets (PEP 562, textlayout._lazy): the desktop
        # launch path reaches these modules only through string targets in
        # a package __getattr__, which PyInstaller's static analysis cannot
        # see. Without them the frozen app raises ModuleNotFoundError
        # before showing its main window. Keep this list in sync with what
        # textlayout.app.window / cad_panel / mesh_panel actually use;
        # tests/textlayout_suite/test_lazy_imports.py pins it.
        "textlayout.cad.document",
        "textlayout.cad.drc",
        "textlayout.cad.profiles",
        "textlayout.knowledge.technology_library",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

if sys.platform == "darwin":
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="Text-to-Layout",
        console=False,
    )
    coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Text-to-Layout")
    app = BUNDLE(
        coll,
        name="Text-to-Layout.app",
        icon=None,
        bundle_identifier="com.textlayout.workbench",
    )
elif sys.platform == "win32":
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="textlayout-desktop",
        console=False,
        icon=None,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="textlayout-desktop",
        console=False,
    )
    coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="textlayout-desktop")
