"""Tests for doctor provisioning and confirmed setup installs.

No real installs run: the executor is tested with a stubbed subprocess and
a stubbed doctor probe. Install commands are never executed without
``--confirm`` (here: ``confirm=True`` on the API).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from textlayout.doctor import provisioning_entries, render_text, run_doctor
from textlayout.provisioning import CHECK_TO_TOOL, install_route, list_tools
from textlayout.setup import confirmed_install


def test_install_routes_known_tools() -> None:
    assert "gmsh" in list_tools()
    assert "palace" in list_tools()
    assert "openems" in list_tools()
    assert "pyside6" in list_tools()
    gmsh = install_route("gmsh")
    assert gmsh is not None
    assert gmsh.method == "pip"
    assert "gmsh==4.15.2" in gmsh.command
    assert gmsh.argv is not None and gmsh.argv[-1] == "gmsh==4.15.2"
    # Source-only tools have no executable route: never run, plainly stated.
    palace = install_route("palace")
    assert palace is not None and palace.argv is None
    assert "Spack" in palace.note
    openems = install_route("openems")
    assert openems is not None and openems.argv is None
    assert "No verified one-command installer" in openems.note
    assert install_route("not-a-tool") is None


def test_octave_route_is_platform_specific() -> None:
    assert install_route("octave", "Linux").method == "apt"
    assert install_route("octave", "Darwin").method == "brew"
    assert install_route("octave", "Windows").method == "winget"


def test_provisioning_entries_only_for_missing_tools() -> None:
    report = run_doctor(probe_catalog=False)
    entries = provisioning_entries(report.checks)
    by_tool = {entry["tool"]: entry for entry in entries}
    # Every entry is a genuinely missing tool with a recorded route.
    for entry in entries:
        assert entry["status"] == "MISSING"
        assert entry["tool"] in CHECK_TO_TOOL.values()
        assert isinstance(entry["runnable"], bool)
    # gmsh is absent in this environment: it must appear with a pip route.
    assert "gmsh" in by_tool
    assert by_tool["gmsh"]["method"] == "pip"
    assert "gmsh==4.15.2" in by_tool["gmsh"]["install_command"]
    # The JSON report carries the same provisioning section.
    assert report.to_dict()["provisioning"] == entries


def test_doctor_text_lists_provisioning() -> None:
    report = run_doctor(probe_catalog=False)
    text = render_text(report)
    assert "[Provisioning" in text
    assert "gmsh" in text
    assert "setup install" in text


def test_plan_install_requires_confirmation() -> None:
    planned = confirmed_install("gmsh", confirm=False)
    assert planned.status == "planned"
    assert "gmsh==4.15.2" in planned.command
    assert "--confirm" in planned.detail
    assert confirmed_install("not-a-tool", confirm=True).status == "unknown_tool"
    manual = confirmed_install("palace", confirm=True)
    assert manual.status == "manual"
    assert "Spack" in manual.detail


class _Completed:
    returncode = 0
    stdout = "Successfully installed gmsh-4.15.2\n"
    stderr = ""


def test_every_installable_tool_reaches_a_probe() -> None:
    # Codex review on PR #115: meshio/scqubits installs reported
    # still_missing after a successful install because no doctor check
    # mapped to them. Every tool with an install route must reach a
    # real probe (FOUND or MISSING), never NOT_PROBED.
    from textlayout.setup import _probe_tool

    for tool in list_tools():
        assert _probe_tool(tool) in {"FOUND", "MISSING"}, tool


def test_confirmed_install_success_reprobes(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    def fake_run(argv: list[str], **kwargs: object) -> _Completed:
        seen.append(argv)
        return _Completed()

    monkeypatch.setattr("textlayout.setup.subprocess.run", fake_run)
    monkeypatch.setattr("textlayout.setup._probe_tool", lambda tool: "FOUND")
    result = confirmed_install("gmsh", confirm=True)
    assert result.status == "installed"
    assert seen and seen[0][1:3] == ["-m", "pip"]
    assert "gmsh==4.15.2" in seen[0][-1]
    assert result.probe_status == "FOUND"


def test_confirmed_install_zero_exit_but_probe_still_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "textlayout.setup.subprocess.run", lambda argv, **kwargs: _Completed()
    )
    monkeypatch.setattr("textlayout.setup._probe_tool", lambda tool: "MISSING")
    result = confirmed_install("gmsh", confirm=True)
    # Never claim installed when the probe disagrees with the exit code.
    assert result.status == "still_missing"


def test_confirmed_install_launch_failure_is_structured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Codex review on PR #115: a missing launcher (brew/sudo) raised
    # FileNotFoundError out of confirmed_install instead of returning
    # a failed result with a log entry.
    def _missing(argv: list[str], **kwargs: object) -> None:
        raise FileNotFoundError(2, "No such file or directory", argv[0])

    monkeypatch.setattr("textlayout.setup.subprocess.run", _missing)
    log = tmp_path / "install-log.json"
    result = confirmed_install("octave", confirm=True, log_path=log)
    assert result.status == "failed"
    assert "could not start" in result.detail
    entries = json.loads(log.read_text(encoding="utf-8"))
    assert entries[0]["tool"] == "octave"
    assert entries[0]["status"] == "failed"


def test_confirmed_install_failure_and_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Failed:
        returncode = 1
        stdout = ""
        stderr = "ERROR: could not install"

    monkeypatch.setattr(
        "textlayout.setup.subprocess.run", lambda argv, **kwargs: _Failed()
    )
    log = tmp_path / "install-log.json"
    result = confirmed_install("gmsh", confirm=True, log_path=log)
    assert result.status == "failed"
    assert result.detail == "Install command exited 1."
    entries = json.loads(log.read_text(encoding="utf-8"))
    assert entries[0]["tool"] == "gmsh"
    assert entries[0]["status"] == "failed"


def test_frozen_app_disables_pip_installs(monkeypatch: pytest.MonkeyPatch) -> None:
    # Codex review on PR #116: in a frozen desktop build sys.executable
    # is the packaged workbench, so a pip install would launch a second
    # workbench instead of installing anything.
    import sys

    import textlayout.provisioning as provisioning

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert provisioning.is_frozen_app() is True
    report = run_doctor(probe_catalog=False)
    entries = provisioning_entries(report.checks)
    gmsh = next(e for e in entries if e["tool"] == "gmsh")
    assert gmsh["runnable"] is False
    assert "packaged desktop app" in gmsh["note"]

    def _must_not_run(argv: list[str], **kwargs: object) -> None:
        raise AssertionError("pip install must not run in a frozen build")

    monkeypatch.setattr("textlayout.setup.subprocess.run", _must_not_run)
    result = confirmed_install("gmsh", confirm=True)
    assert result.status == "manual"
    assert "packaged desktop app" in result.detail
