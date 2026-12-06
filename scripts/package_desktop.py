"""Build the native desktop app with PyInstaller.

Usage (run from the repository root)::

    python scripts/package_desktop.py [--appimage] [--appimagetool PATH] [--dmg]

- Default: run PyInstaller with packaging/textlayout-desktop.spec and print
  the produced artifact paths and sizes.
- ``--appimage`` (Linux only): wrap the onedir output as an AppImage using
  appimagetool (pass ``--appimagetool`` or set ``APPIMAGETOOL``). The icon is
  generated with Pillow; the .desktop file comes from packaging/.
- ``--dmg`` (macOS only): wrap the .app bundle as a UDZO .dmg with hdiutil.
  The build is unsigned; Gatekeeper will warn until signing/notarisation
  is configured with the owner's Apple Developer identity.

Exit 0 only when the expected artifact exists on disk.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys

REPO = Path(__file__).resolve().parents[1]
SPEC = REPO / "packaging" / "textlayout-desktop.spec"
DIST = REPO / "out" / "desktop" / "dist"
WORK = REPO / "out" / "desktop" / "build"


def _run(command: list[str], *, env: dict[str, str] | None = None) -> None:
    print("+", " ".join(command), flush=True)
    subprocess.run(command, check=True, cwd=REPO, env=env)


def _size(path: Path) -> str:
    total = path.stat().st_size if path.is_file() else sum(
        p.stat().st_size for p in path.rglob("*") if p.is_file()
    )
    return f"{total / 1_000_000:.1f} MB"


def _expected_artifacts() -> list[Path]:
    if sys.platform == "darwin":
        return [DIST / "Text-to-Layout.app"]
    if sys.platform == "win32":
        return [DIST / "textlayout-desktop.exe"]
    return [DIST / "textlayout-desktop" / "textlayout-desktop"]


def _make_icon(path: Path) -> None:
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (256, 256), "#075CB3")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 96)
    except OSError:
        font = ImageFont.load_default()
    draw.text((128, 128), "TL", fill="white", font=font, anchor="mm")
    image.save(path, format="PNG")


def _resolve_appimagetool(tool: str) -> str:
    """Return a runnable appimagetool.

    AppImage tools are AppImages themselves and need FUSE to run directly,
    which minimal CI/VM images lack. Extract once and run the AppRun inside
    instead; reuse the extraction on later runs. Falls back to the given
    path when it is not an AppImage.
    """
    extract_dir = REPO / "out" / "desktop" / "appimagetool-extracted"
    apprun = extract_dir / "squashfs-root" / "AppRun"
    if apprun.is_file():
        return str(apprun)
    extract_dir.mkdir(parents=True, exist_ok=True)
    probe = subprocess.run(
        [tool, "--appimage-extract"], capture_output=True, text=True, cwd=extract_dir
    )
    if probe.returncode == 0 and apprun.is_file():
        print(f"Extracted appimagetool to {apprun} (no FUSE needed).", flush=True)
        return str(apprun)
    return tool


def _build_appimage(tag: str, appimagetool: str) -> Path:
    onedir = DIST / "textlayout-desktop"
    appdir = REPO / "out" / "desktop" / "AppDir"
    if appdir.exists():
        shutil.rmtree(appdir)
    (appdir / "usr" / "bin").mkdir(parents=True)
    shutil.copytree(onedir, appdir / "usr" / "bin", dirs_exist_ok=True)
    shutil.copy(REPO / "packaging" / "textlayout-desktop.desktop", appdir / "textlayout-desktop.desktop")
    _make_icon(appdir / "textlayout-desktop.png")
    apprun = appdir / "AppRun"
    if apprun.exists() or apprun.is_symlink():
        apprun.unlink()
    apprun.symlink_to("usr/bin/textlayout-desktop")
    # appimagetool refuses modes that other users cannot read/execute.
    subprocess.run(["chmod", "-R", "a+rX", str(appdir)], check=True)
    output = REPO / "out" / "desktop" / f"Text-to-Layout-{tag}-x86_64.AppImage"
    env = os.environ.copy()
    env["ARCH"] = "x86_64"
    _run([_resolve_appimagetool(appimagetool), "--no-appstream", str(appdir), str(output)], env=env)
    return output


def _build_dmg(tag: str) -> Path:
    output = REPO / "out" / "desktop" / f"Text-to-Layout-{tag}-macos.dmg"
    if output.exists():
        output.unlink()
    _run(
        [
            "hdiutil",
            "create",
            "-volname",
            "Text-to-Layout",
            "-srcfolder",
            str(DIST / "Text-to-Layout.app"),
            "-ov",
            "-format",
            "UDZO",
            str(output),
        ]
    )
    return output


def _terminate_tree(process: subprocess.Popen[bytes]) -> None:
    """Terminate a smoke-launch process and any children it spawned.

    The Windows build is a PyInstaller one-file executable: the process we
    start is the bootloader, and the GUI runs as its child. Killing only the
    bootloader orphans the GUI, so the whole tree must go.
    """
    if process.poll() is not None:
        return
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            process.kill()
    else:
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def _smoke(command: list[str], timeout: float = 20) -> None:
    """Launch the built app offscreen; it must stay up (timeout) with no traceback.

    Output goes to a log file, never to pipes: with ``capture_output=True``
    the Windows one-file build hung forever, because ``subprocess.run``
    kills only the bootloader on timeout and then blocks in ``communicate()``
    waiting for pipe EOF while the orphaned GUI child still holds the pipe
    write ends (Desktop run 47529971531, cancelled after 6h). A file has no
    EOF to wait for, and ``_terminate_tree`` removes the GUI child as well.
    """
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    log_path = REPO / "out" / "desktop" / "smoke.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w+b") as log:
        process = subprocess.Popen(
            command,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            cwd=REPO,
            start_new_session=sys.platform != "win32",
        )
        try:
            returncode = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            output = log_path.read_bytes().decode("utf-8", "replace")
            _terminate_tree(process)
            if "Traceback" in output:
                raise SystemExit(f"Smoke launch failed with a traceback:\n{output}") from None
            print(
                f"Smoke launch: app stayed up for {timeout:g}s offscreen, no traceback.",
                flush=True,
            )
            return
    output = log_path.read_bytes().decode("utf-8", "replace")
    raise SystemExit(f"Smoke launch exited early (code {returncode}):\n{output}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--appimage", action="store_true", help="Wrap Linux output as an AppImage.")
    parser.add_argument("--appimagetool", default=os.environ.get("APPIMAGETOOL", ""))
    parser.add_argument("--dmg", action="store_true", help="Wrap the macOS .app as a .dmg.")
    parser.add_argument("--tag", default="0.3.1", help="Version tag used in artifact names.")
    parser.add_argument("--smoke", action="store_true", help="Launch the built app offscreen.")
    args = parser.parse_args(argv)
    args.tag = args.tag.removeprefix("v")  # tags arrive as v0.3.1; artifacts use 0.3.1
    if args.appimage and sys.platform != "linux":
        parser.error("--appimage is Linux-only.")
    if args.dmg and sys.platform != "darwin":
        parser.error("--dmg is macOS-only.")
    _run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            str(SPEC),
            "--distpath",
            str(DIST),
            "--workpath",
            str(WORK),
            "--noconfirm",
            "--clean",
        ]
    )
    artifacts: list[Path] = []
    for artifact in _expected_artifacts():
        if not artifact.exists():
            print(f"Expected artifact missing: {artifact}", file=sys.stderr)
            return 1
        print(f"Built {artifact} ({_size(artifact)})", flush=True)
        artifacts.append(artifact)
    if args.appimage:
        if not args.appimagetool:
            print("appimagetool path required: pass --appimagetool or set APPIMAGETOOL.", file=sys.stderr)
            return 1
        output = _build_appimage(args.tag, args.appimagetool)
        print(f"Built {output} ({_size(output)})", flush=True)
        artifacts.append(output)
    if args.dmg:
        output = _build_dmg(args.tag)
        print(f"Built {output} ({_size(output)})", flush=True)
        artifacts.append(output)
    if args.smoke:
        binary = artifacts[0]
        if sys.platform == "darwin":
            binary = binary / "Contents" / "MacOS" / "Text-to-Layout"
        _smoke([str(binary)])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
