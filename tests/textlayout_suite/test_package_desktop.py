"""Regression tests for the desktop packaging smoke launch.

The Windows one-file build hung the Desktop workflow for 6h (run
47529971531): ``subprocess.run(capture_output=True, timeout=...)`` kills
only the PyInstaller bootloader on timeout, then blocks in
``communicate()`` waiting for pipe EOF while the orphaned GUI child still
holds the pipe write ends. The smoke launch must therefore redirect to a
file and terminate the whole process tree.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import time
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load_package_desktop() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "package_desktop", REPO / "scripts" / "package_desktop.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong(0)
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    # A terminated child adopted by a PID 1 that does not reap stays a
    # zombie: os.kill(pid, 0) still succeeds for it, but it is not a
    # running orphan. Treat zombie state as dead where /proc exposes it.
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except FileNotFoundError:
        if Path("/proc").exists():
            return False
    except OSError:
        pass
    else:
        state = stat.rsplit(") ", 1)[-1].split(maxsplit=1)[0]
        return state != "Z"
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def test_smoke_terminates_whole_process_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bootloader-style parent + GUI-style child must not hang or orphan."""
    module = _load_package_desktop()
    monkeypatch.setattr(module, "REPO", tmp_path)
    child_pid_file = tmp_path / "child.pid"
    parent = (
        "import subprocess, sys, time;"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']);"
        f"open({str(child_pid_file)!r}, 'w').write(str(child.pid));"
        "time.sleep(60)"
    )
    start = time.monotonic()
    module._smoke([sys.executable, "-c", parent], timeout=2)
    elapsed = time.monotonic() - start
    assert elapsed < 20, f"smoke launch took {elapsed:.1f}s; it must stay bounded"
    child_pid = int(child_pid_file.read_text(encoding="utf-8"))
    deadline = time.monotonic() + 10
    while _pid_alive(child_pid) and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not _pid_alive(child_pid), f"smoke child {child_pid} was orphaned"


def test_smoke_early_exit_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_package_desktop()
    monkeypatch.setattr(module, "REPO", tmp_path)
    with pytest.raises(SystemExit, match="exited early"):
        module._smoke([sys.executable, "-c", "raise SystemExit(3)"], timeout=10)


def test_smoke_traceback_while_up_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module = _load_package_desktop()
    monkeypatch.setattr(module, "REPO", tmp_path)
    code = (
        "import sys, time; print('Traceback (most recent call last):', flush=True); time.sleep(60)"
    )
    start = time.monotonic()
    with pytest.raises(SystemExit, match="traceback"):
        module._smoke([sys.executable, "-c", code], timeout=2)
    assert time.monotonic() - start < 20
