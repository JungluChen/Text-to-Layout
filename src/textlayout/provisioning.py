"""Dependency provisioning: per-tool, platform-appropriate install routes.

This is the data behind ``textlayout doctor``'s provisioning section and
``textlayout setup install``. Every route is explicit about *how* the tool
is installed on each platform, and says so plainly when there is no
one-command installer (offline / source-only tools) instead of inventing
one.

Rules (dependency-provisioning requirement, 2026-12-07):

- Never silently install: ``setup install`` requires ``--confirm`` and
  prints the exact command first; without it, it only shows the plan.
- Never claim a solver is available when it is not installed: routes are
  only *offers*; availability is always re-probed by ``textlayout doctor``
  after an install attempt.
- Executable routes carry an ``argv`` (run without a shell); display-only
  routes (source builds, manual downloads) carry ``argv=None`` and are
  never executed by this module.
"""

from __future__ import annotations

import platform
import sys
from dataclasses import dataclass


def is_frozen_app() -> bool:
    """True when running inside a frozen (PyInstaller) desktop build.

    In a frozen build ``sys.executable`` is the packaged workbench, not
    a Python interpreter, so pip-backed install routes (``sys.executable
    -m pip install ...``) would launch a second workbench instead of
    installing anything. Callers must disable those routes when this
    is true.
    """
    return bool(getattr(sys, "frozen", False))


@dataclass(frozen=True, slots=True)
class InstallRoute:
    tool: str
    method: str
    """pip | conda | brew | apt | winget | appimage | source | manual."""
    command: str
    """The exact command shown to the user (and run, when ``argv`` is set)."""
    note: str = ""
    argv: tuple[str, ...] | None = None
    """Executable form of ``command``; None means this module never runs it."""


def _pip(package: str) -> tuple[str, tuple[str, ...]]:
    """Display command (shell-quoted where needed) + exact argv to run."""
    display = f'"{package}"' if any(c in package for c in "=<>() ") else package
    return (
        f"{sys.executable} -m pip install {display}",
        (sys.executable, "-m", "pip", "install", package),
    )


_PIP_GMSH = _pip("gmsh==4.15.2")
_PIP_KLAYOUT = _pip("klayout")
_PIP_SCQUBITS = _pip("scqubits")
_PIP_MESHIO = _pip("meshio")
_PIP_PYSIDE6 = _pip("PySide6-Essentials>=6.6")

#: tool key -> platform ("Linux" | "Darwin" | "Windows" | "any") -> route.
#: ``platform.system()`` selects the row; "any" is the fallback.
INSTALL_ROUTES: dict[str, dict[str, InstallRoute]] = {
    "gmsh": {
        "any": InstallRoute(
            tool="gmsh",
            method="pip",
            command=_PIP_GMSH[0],
            note="Pinned to the audited runtime 4.15.2 (textlayout.mesh.runtime).",
            argv=_PIP_GMSH[1],
        ),
    },
    "klayout": {
        "any": InstallRoute(
            tool="klayout",
            method="pip",
            command=_PIP_KLAYOUT[0],
            note="KLayout is GPL-3.0; installed as an external tool, never vendored.",
            argv=_PIP_KLAYOUT[1],
        ),
    },
    "scqubits": {
        "any": InstallRoute(
            tool="scqubits",
            method="pip",
            command=_PIP_SCQUBITS[0],
            argv=_PIP_SCQUBITS[1],
        ),
    },
    "meshio": {
        "any": InstallRoute(
            tool="meshio",
            method="pip",
            command=_PIP_MESHIO[0],
            argv=_PIP_MESHIO[1],
        ),
    },
    "pyside6": {
        "any": InstallRoute(
            tool="pyside6",
            method="pip",
            command=_PIP_PYSIDE6[0],
            note="Desktop extra only; the base install stays Qt-free.",
            argv=_PIP_PYSIDE6[1],
        ),
    },
    "octave": {
        "Linux": InstallRoute(
            tool="octave", method="apt",
            command="sudo apt-get install octave",
            argv=("sudo", "apt-get", "install", "-y", "octave"),
        ),
        "Darwin": InstallRoute(
            tool="octave", method="brew",
            command="brew install octave",
            argv=("brew", "install", "octave"),
        ),
        "Windows": InstallRoute(
            tool="octave", method="winget",
            command="winget install GNU.Octave",
            argv=("winget", "install", "GNU.Octave"),
        ),
    },
    "palace": {
        "any": InstallRoute(
            tool="palace",
            method="source",
            command="python scripts/external/install_palace.py",
            note="No binary package: builds pinned Palace 0.17.0 with Spack under "
            ".tools (needs CMake, MPI, a C++ toolchain; long build). "
            "Run from the repository root.",
        ),
    },
    "openems": {
        "any": InstallRoute(
            tool="openems",
            method="manual",
            command="",
            note="No verified one-command installer: openEMS ships no pip/apt "
            "package. Download the AppImage or build from source — see "
            "https://openems.de/ and docs/install. CSXCAD ships with the "
            "openEMS AppImage.",
        ),
    },
    "csxcad": {
        "any": InstallRoute(
            tool="csxcad",
            method="manual",
            command="",
            note="Ships with the openEMS AppImage / source build; no standalone installer.",
        ),
    },
    "fastercap": {
        "any": InstallRoute(
            tool="fastercap",
            method="source",
            command="",
            note="No binary package: build from the pinned source archive "
            "(scripts/external/install.py --tool fastercap downloads it into "
            ".tools). See AGENTS.md 'FasterCap (WSL on Windows) Guide' for "
            "the CMake build and the -bv version probe.",
        ),
    },
    "fasthenry2": {
        "any": InstallRoute(
            tool="fasthenry2",
            method="source",
            command="",
            note="No binary package: build FastHenry2 from source (GitHub "
            "fastHenry2). No verified one-command installer.",
        ),
    },
    "josim": {
        "any": InstallRoute(
            tool="josim",
            method="manual",
            command="",
            note="Download the JoSIM binary for your platform from the JoSIM "
            "GitHub releases and put it on PATH (TEXTLAYOUT_JOSIM overrides "
            "discovery). No package-manager installer.",
        ),
    },
    "wrspice": {
        "any": InstallRoute(
            tool="wrspice",
            method="source",
            command="",
            note="No binary package: build WRspice from the XicTools source "
            "(Apache-2.0). No verified one-command installer.",
        ),
    },
}

#: Doctor check name -> provisioning tool key.
CHECK_TO_TOOL: dict[str, str] = {
    "Gmsh": "gmsh",
    "Palace": "palace",
    "openEMS": "openems",
    "CSXCAD": "csxcad",
    "Octave": "octave",
    "FasterCap/FastCap": "fastercap",
    "FastHenry/FastHenry2": "fasthenry2",
    "JoSIM": "josim",
    "WRspice / ngspice": "wrspice",
    "klayout.db": "klayout",
    "meshio": "meshio",
    "scqubits": "scqubits",
}


def install_route(tool: str, platform_name: str | None = None) -> InstallRoute | None:
    """Return the install route for ``tool`` on this (or the given) platform."""
    routes = INSTALL_ROUTES.get(tool)
    if routes is None:
        return None
    system = platform_name or platform.system()
    return routes.get(system) or routes.get("any")


def list_tools() -> tuple[str, ...]:
    """Tool keys with a provisioning route, in stable order."""
    return tuple(INSTALL_ROUTES)


def current_platform() -> str:
    return platform.system()


__all__ = [
    "CHECK_TO_TOOL",
    "INSTALL_ROUTES",
    "InstallRoute",
    "current_platform",
    "install_route",
    "list_tools",
]
