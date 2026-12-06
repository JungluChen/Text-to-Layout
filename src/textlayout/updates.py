"""Opt-out update checks against the project's GitHub Releases feed.

Privacy boundary: this module makes at most one unauthenticated HTTPS GET to
GitHub's ``releases/latest`` endpoint.  It sends no telemetry, account data,
project data, or custom identifier; urllib's default User-Agent is left
unchanged.  A newer release is only reported to the caller.  Nothing is
downloaded or installed automatically.
"""

from __future__ import annotations

import json
import os
import platform
import re
import time
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

LATEST_RELEASE_URL = "https://api.github.com/repos/JungluChen/Text-to-Layout/releases/latest"
CHECK_INTERVAL_SECONDS = 24 * 60 * 60
DISABLE_ENV = "TEXTLAYOUT_DISABLE_UPDATE_CHECK"
ENABLE_ENV = "TEXTLAYOUT_UPDATE_CHECK"
STATE_FILE_ENV = "TEXTLAYOUT_UPDATE_STATE_FILE"
_MAX_RESPONSE_BYTES = 1_000_000
_VERSION_RE = re.compile(
    r"^v?(?P<core>\d+(?:\.\d+){0,2})"
    r"(?:-(?P<prerelease>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
_FALSE_VALUES = {"0", "false", "no", "off"}
_TRUE_VALUES = {"1", "true", "yes", "on"}


class UpdateStatus(StrEnum):
    UPDATE_AVAILABLE = "update_available"
    UP_TO_DATE = "up_to_date"
    NO_RELEASE = "no_release"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class Version:
    core: tuple[int, int, int]
    prerelease: tuple[int | str, ...] = ()

    def _key(self) -> tuple[Any, ...]:
        identifiers = tuple(
            (0, value, "") if isinstance(value, int) else (1, 0, value) for value in self.prerelease
        )
        # A release outranks every prerelease of the same core version.
        return (*self.core, 0 if self.prerelease else 1, identifiers)

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._key() < other._key()


def parse_version(value: str) -> Version | None:
    """Parse a SemVer-like version, accepting an optional ``v`` prefix."""
    match = _VERSION_RE.fullmatch(value.strip())
    if match is None:
        return None
    core_parts = [int(part) for part in match.group("core").split(".")]
    core_parts.extend([0] * (3 - len(core_parts)))
    prerelease: list[int | str] = []
    raw_prerelease = match.group("prerelease")
    if raw_prerelease:
        for identifier in raw_prerelease.split("."):
            prerelease.append(int(identifier) if identifier.isdigit() else identifier)
    return Version((core_parts[0], core_parts[1], core_parts[2]), tuple(prerelease))


def current_version() -> str:
    """Installed distribution version, without importing the full package."""
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as distribution_version

    try:
        return distribution_version("text-to-gds")
    except PackageNotFoundError:
        return "0.0.0+unknown"


def normalize_version(value: str) -> str:
    return value.strip().removeprefix("v")


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    url: str


@dataclass(frozen=True)
class ReleaseInfo:
    version: str
    tag_name: str
    html_url: str
    assets: tuple[ReleaseAsset, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "tag_name": self.tag_name,
            "html_url": self.html_url,
            "assets": [{"name": asset.name, "url": asset.url} for asset in self.assets],
        }

    @classmethod
    def from_dict(cls, data: object) -> ReleaseInfo | None:
        if not isinstance(data, dict):
            return None
        version = data.get("version")
        tag_name = data.get("tag_name")
        html_url = data.get("html_url")
        raw_assets = data.get("assets", [])
        if (
            not isinstance(version, str)
            or not isinstance(tag_name, str)
            or not isinstance(html_url, str)
        ):
            return None
        if parse_version(version) is None or not _trusted_github_url(html_url):
            return None
        assets: list[ReleaseAsset] = []
        if isinstance(raw_assets, list):
            for raw_asset in raw_assets:
                if not isinstance(raw_asset, dict):
                    continue
                name = raw_asset.get("name")
                url = raw_asset.get("url")
                if isinstance(name, str) and isinstance(url, str) and _trusted_github_url(url):
                    assets.append(ReleaseAsset(name=name, url=url))
        return cls(
            version=normalize_version(version),
            tag_name=tag_name,
            html_url=html_url,
            assets=tuple(assets),
        )


@dataclass(frozen=True)
class UpdateResult:
    status: UpdateStatus
    current_version: str
    latest_version: str | None = None
    release: ReleaseInfo | None = None
    download_url: str | None = None
    message: str = ""

    @property
    def update_available(self) -> bool:
        return self.status is UpdateStatus.UPDATE_AVAILABLE

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "current_version": self.current_version,
            "latest_version": self.latest_version,
            "release_url": self.release.html_url if self.release else None,
            "download_url": self.download_url,
            "message": self.message,
        }


def _trusted_github_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme == "https" and parsed.netloc == "github.com"


def select_download_asset(
    assets: tuple[ReleaseAsset, ...], system: str | None = None
) -> ReleaseAsset | None:
    """Choose the desktop asset for this OS, if the release provides one."""
    os_name = (system or platform.system()).lower()
    preferences: tuple[tuple[str, ...], ...]
    if os_name == "darwin":
        preferences = ((".dmg",), ("macos", ".zip"), ("mac", ".zip"), ("darwin", ".tar.gz"))
    elif os_name == "windows":
        preferences = ((".exe",), (".msi",), ("windows", ".zip"), ("win", ".zip"))
    elif os_name == "linux":
        preferences = ((".appimage",), ("linux", ".tar.gz"), (".deb",), ("linux", ".zip"))
    else:
        return None
    for needles in preferences:
        for asset in assets:
            name = asset.name.lower()
            if all(needle in name for needle in needles):
                return asset
    return None


def result_for_release(
    current_version: str,
    release: ReleaseInfo,
    *,
    system: str | None = None,
) -> UpdateResult:
    current = parse_version(current_version)
    latest = parse_version(release.version)
    if current is None or latest is None:
        return UpdateResult(
            status=UpdateStatus.UNAVAILABLE,
            current_version=normalize_version(current_version),
            latest_version=release.version,
            release=release,
            message="The current or latest version could not be parsed.",
        )
    asset = select_download_asset(release.assets, system)
    available = current < latest
    return UpdateResult(
        status=UpdateStatus.UPDATE_AVAILABLE if available else UpdateStatus.UP_TO_DATE,
        current_version=normalize_version(current_version),
        latest_version=release.version,
        release=release,
        download_url=asset.url if asset else None,
        message=(
            f"Text-to-Layout {release.version} is available."
            if available
            else "Text-to-Layout is up to date."
        ),
    )


def parse_release_payload(payload: object) -> ReleaseInfo | None:
    if not isinstance(payload, dict):
        return None
    if payload.get("draft") is True or payload.get("prerelease") is True:
        return None
    tag_name = payload.get("tag_name")
    html_url = payload.get("html_url")
    if not isinstance(tag_name, str) or not isinstance(html_url, str):
        return None
    version = normalize_version(tag_name)
    if parse_version(version) is None or not _trusted_github_url(html_url):
        return None
    assets: list[ReleaseAsset] = []
    raw_assets = payload.get("assets", [])
    if isinstance(raw_assets, list):
        for raw_asset in raw_assets:
            if not isinstance(raw_asset, dict):
                continue
            name = raw_asset.get("name")
            url = raw_asset.get("browser_download_url")
            if isinstance(name, str) and isinstance(url, str) and _trusted_github_url(url):
                assets.append(ReleaseAsset(name=name, url=url))
    return ReleaseInfo(
        version=version,
        tag_name=tag_name,
        html_url=html_url,
        assets=tuple(assets),
    )


def check_for_updates(
    current_version: str,
    *,
    timeout: float = 5.0,
    opener: Callable[..., Any] = urlopen,
    system: str | None = None,
) -> UpdateResult:
    """Check GitHub Releases once; every failure is a typed, silent result."""
    current = normalize_version(current_version)
    request = Request(
        LATEST_RELEASE_URL,
        headers={"Accept": "application/vnd.github+json"},
        method="GET",
    )
    try:
        with opener(request, timeout=timeout) as response:
            body = response.read(_MAX_RESPONSE_BYTES + 1)
        if len(body) > _MAX_RESPONSE_BYTES:
            raise ValueError("release response too large")
        payload = json.loads(body.decode("utf-8"))
    except HTTPError as exc:
        if exc.code == 404:
            return UpdateResult(
                status=UpdateStatus.NO_RELEASE,
                current_version=current,
                message="No published Text-to-Layout release was found.",
            )
        message = (
            "GitHub rate-limited the update check."
            if exc.code in {403, 429}
            else f"GitHub returned HTTP {exc.code} for the update check."
        )
        return UpdateResult(
            status=UpdateStatus.UNAVAILABLE,
            current_version=current,
            message=message,
        )
    except (OSError, URLError, TimeoutError, UnicodeDecodeError, ValueError):
        return UpdateResult(
            status=UpdateStatus.UNAVAILABLE,
            current_version=current,
            message="The update check could not reach GitHub.",
        )
    release = parse_release_payload(payload)
    if release is None:
        return UpdateResult(
            status=UpdateStatus.UNAVAILABLE,
            current_version=current,
            message="GitHub returned release data that could not be verified.",
        )
    return result_for_release(current, release, system=system)


@dataclass
class UpdateState:
    last_checked_at: float | None = None
    automatic_update_check: bool = True
    dismissed_version: str | None = None
    cached_release: ReleaseInfo | None = None


def default_state_path(
    *,
    system: str | None = None,
    environ: dict[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    env = os.environ if environ is None else environ
    override = env.get(STATE_FILE_ENV)
    if override:
        return Path(override).expanduser()
    os_name = (system or platform.system()).lower()
    home_dir = home or Path.home()
    if os_name == "windows":
        base = Path(env.get("APPDATA") or home_dir / "AppData" / "Roaming")
        return base / "Text-to-Layout" / "update-check.json"
    if os_name == "darwin":
        return home_dir / "Library" / "Application Support" / "Text-to-Layout" / "update-check.json"
    config_home = env.get("XDG_CONFIG_HOME")
    base = Path(config_home).expanduser() if config_home else home_dir / ".config"
    return base / "text-to-layout" / "update-check.json"


def load_update_state(path: Path) -> UpdateState:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return UpdateState()
    if not isinstance(data, dict):
        return UpdateState()
    last_checked = data.get("last_checked_at")
    dismissed = data.get("dismissed_version")
    automatic = data.get("automatic_update_check", True)
    return UpdateState(
        last_checked_at=(
            float(last_checked)
            if isinstance(last_checked, (int, float)) and not isinstance(last_checked, bool)
            else None
        ),
        automatic_update_check=automatic if isinstance(automatic, bool) else True,
        dismissed_version=(normalize_version(dismissed) if isinstance(dismissed, str) else None),
        cached_release=ReleaseInfo.from_dict(data.get("cached_release")),
    )


def save_update_state(path: Path, state: UpdateState) -> bool:
    """Persist state best-effort; update UX must never crash the app."""
    payload = {
        "last_checked_at": state.last_checked_at,
        "automatic_update_check": state.automatic_update_check,
        "dismissed_version": state.dismissed_version,
        "cached_release": state.cached_release.to_dict() if state.cached_release else None,
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(f"{path.suffix}.tmp")
        temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
    except OSError:
        return False
    return True


def environment_allows_update_check(environ: dict[str, str] | None = None) -> bool:
    env = os.environ if environ is None else environ
    if env.get(DISABLE_ENV, "").strip().lower() in _TRUE_VALUES:
        return False
    setting = env.get(ENABLE_ENV, "").strip().lower()
    return setting not in _FALSE_VALUES


def automatic_check_due(
    state: UpdateState,
    *,
    now: float | None = None,
    environ: dict[str, str] | None = None,
) -> bool:
    if not state.automatic_update_check or not environment_allows_update_check(environ):
        return False
    if state.last_checked_at is None:
        return True
    return (time.time() if now is None else now) - state.last_checked_at >= CHECK_INTERVAL_SECONDS


def record_update_result(
    state: UpdateState, result: UpdateResult, *, now: float | None = None
) -> UpdateState:
    state.last_checked_at = time.time() if now is None else now
    if result.release is not None:
        state.cached_release = result.release
    elif result.status is UpdateStatus.NO_RELEASE:
        state.cached_release = None
    return state


def should_show_update(result: UpdateResult, state: UpdateState, *, manual: bool = False) -> bool:
    if not result.update_available:
        return False
    return manual or result.latest_version != state.dismissed_version
