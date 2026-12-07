"""Confirmed dependency installs for ``textlayout setup install``.

Nothing here installs silently: :func:`plan_install` only describes what
would run, and :func:`confirmed_install` refuses to run anything unless
``confirm=True`` was passed by the caller (the CLI maps that to
``--confirm``). After an install attempt the tool is re-probed through
``textlayout doctor`` — an install is only reported as successful when the
probe finds it; a failed probe is reported as still-missing, never as
installed.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from textlayout.provisioning import install_route


@dataclass(frozen=True, slots=True)
class InstallPlan:
    tool: str
    runnable: bool
    command: str
    note: str
    reason: str = ""


@dataclass(slots=True)
class InstallResult:
    tool: str
    status: str
    """planned | installed | still_missing | failed | manual | unknown_tool"""
    command: str = ""
    detail: str = ""
    stdout_tail: str = ""
    probe_status: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "status": self.status,
            "command": self.command,
            "detail": self.detail,
            "stdout_tail": self.stdout_tail,
            "probe_status": self.probe_status,
        }


def plan_install(tool: str) -> InstallPlan:
    """Describe what ``setup install`` would do for ``tool`` — no side effects."""
    route = install_route(tool)
    if route is None:
        return InstallPlan(
            tool=tool, runnable=False, command="", note="", reason=f"Unknown tool {tool!r}."
        )
    if route.argv is None:
        return InstallPlan(
            tool=tool,
            runnable=False,
            command=route.command,
            note=route.note,
            reason=f"No executable installer for {tool} ({route.method}); follow the note.",
        )
    return InstallPlan(tool=tool, runnable=True, command=route.command, note=route.note)


def confirmed_install(
    tool: str,
    *,
    confirm: bool = False,
    timeout_seconds: float = 600.0,
    log_path: str | Path | None = None,
) -> InstallResult:
    """Run the confirmed install for ``tool`` and re-probe afterwards."""
    plan = plan_install(tool)
    if not plan.runnable:
        if install_route(tool) is None:
            return InstallResult(tool=tool, status="unknown_tool", detail=plan.reason)
        return InstallResult(
            tool=tool, status="manual", command=plan.command, detail=f"{plan.reason} {plan.note}".strip()
        )
    if not confirm:
        return InstallResult(
            tool=tool,
            status="planned",
            command=plan.command,
            detail=(
                "Not installed: confirmation required. Re-run with --confirm to "
                f"execute: {plan.command}"
            ),
        )
    route = install_route(tool)
    assert route is not None and route.argv is not None
    from textlayout.provisioning import is_frozen_app

    if is_frozen_app() and route.method == "pip":
        # Frozen desktop build: sys.executable is the packaged
        # workbench, not a Python interpreter — running the pip route
        # would launch a second workbench. Never execute it.
        return InstallResult(
            tool=tool,
            status="manual",
            command=plan.command,
            detail=(
                "Pip installs are disabled in the packaged desktop app: "
                "the install command would launch another workbench. "
                "Install in your Python environment instead."
            ),
        )
    try:
        completed = subprocess.run(
            list(route.argv),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        # Launch failures (missing brew/sudo on macOS/Linux) are
        # structured failures, not tracebacks — and the log is written.
        detail = (
            f"Install command timed out after {timeout_seconds:g}s."
            if isinstance(exc, subprocess.TimeoutExpired)
            else f"Install command could not start: {exc}"
        )
        result = InstallResult(
            tool=tool,
            status="failed",
            command=plan.command,
            detail=detail,
        )
        _write_log(result, log_path)
        return result
    tail = (completed.stdout or "")[-2000:]
    if completed.returncode != 0:
        result = InstallResult(
            tool=tool,
            status="failed",
            command=plan.command,
            detail=f"Install command exited {completed.returncode}.",
            stdout_tail=tail,
        )
        _write_log(result, log_path)
        return result
    probe = _probe_tool(tool)
    if probe == "FOUND":
        result = InstallResult(
            tool=tool,
            status="installed",
            command=plan.command,
            detail=f"{tool} installed and re-probed as FOUND by textlayout doctor.",
            stdout_tail=tail,
            probe_status=probe,
        )
    else:
        result = InstallResult(
            tool=tool,
            status="still_missing",
            command=plan.command,
            detail=(
                f"Install command exited 0 but the doctor probe still reports "
                f"{tool} as {probe}; not claimed as installed."
            ),
            stdout_tail=tail,
            probe_status=probe,
        )
    _write_log(result, log_path)
    return result


def _probe_tool(tool: str) -> str:
    """Re-probe one tool through the doctor; returns its check status."""
    from textlayout.doctor import run_doctor
    from textlayout.provisioning import CHECK_TO_TOOL

    report = run_doctor(probe_catalog=False)
    by_name = {check.name: check for check in report.checks}
    for check_name, key in CHECK_TO_TOOL.items():
        if key == tool and check_name in by_name:
            return by_name[check_name].status
    if tool == "pyside6":
        try:
            import importlib.util

            return "FOUND" if importlib.util.find_spec("PySide6") is not None else "MISSING"
        except (ImportError, ValueError):
            return "MISSING"
    return "NOT_PROBED"


def _write_log(result: InstallResult, log_path: str | Path | None) -> None:
    if log_path is None:
        return
    target = Path(log_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    if target.is_file():
        try:
            entries = json.loads(target.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            entries = []
    entries.append(result.to_dict())
    target.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")


__all__ = ["InstallPlan", "InstallResult", "confirmed_install", "plan_install"]
