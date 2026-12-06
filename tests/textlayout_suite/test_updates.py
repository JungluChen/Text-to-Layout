"""Update-check tests: all network access is mocked."""

from __future__ import annotations

import io
import json
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest

from textlayout import cli
from textlayout.updates import (
    ReleaseAsset,
    ReleaseInfo,
    UpdateState,
    UpdateStatus,
    automatic_check_due,
    check_for_updates,
    default_state_path,
    environment_allows_update_check,
    load_update_state,
    parse_release_payload,
    parse_version,
    record_update_result,
    result_for_release,
    save_update_state,
    select_download_asset,
    should_show_update,
)


def _payload(version: str = "v0.4.0") -> dict[str, object]:
    return {
        "tag_name": version,
        "html_url": "https://github.com/JungluChen/Text-to-Layout/releases/tag/v0.4.0",
        "draft": False,
        "prerelease": False,
        "assets": [
            {
                "name": "Text-to-Layout-0.4.0-macos.dmg",
                "browser_download_url": (
                    "https://github.com/JungluChen/Text-to-Layout/releases/"
                    "download/v0.4.0/Text-to-Layout-0.4.0-macos.dmg"
                ),
            },
            {
                "name": "textlayout-desktop.exe",
                "browser_download_url": (
                    "https://github.com/JungluChen/Text-to-Layout/releases/"
                    "download/v0.4.0/textlayout-desktop.exe"
                ),
            },
            {
                "name": "Text-to-Layout-0.4.0-x86_64.AppImage",
                "browser_download_url": (
                    "https://github.com/JungluChen/Text-to-Layout/releases/"
                    "download/v0.4.0/Text-to-Layout-0.4.0-x86_64.AppImage"
                ),
            },
        ],
    }


class _Response(io.BytesIO):
    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()


@pytest.mark.parametrize(
    ("older", "newer"),
    [
        ("0.3.1", "0.3.2"),
        ("v0.3.9", "0.4.0"),
        ("1.0.0-alpha", "1.0.0-alpha.1"),
        ("1.0.0-alpha.1", "1.0.0-alpha.beta"),
        ("1.0.0-beta", "1.0.0-beta.2"),
        ("1.0.0-rc.1", "1.0.0"),
        ("0.3", "0.3.1"),
    ],
)
def test_version_ordering(older: str, newer: str) -> None:
    old_version = parse_version(older)
    new_version = parse_version(newer)
    assert old_version is not None and new_version is not None
    assert old_version < new_version


@pytest.mark.parametrize("value", ["", "latest", "1.0.x", "1.0.0-", "v1..2"])
def test_invalid_versions_are_rejected(value: str) -> None:
    assert parse_version(value) is None


def test_release_payload_and_platform_assets() -> None:
    release = parse_release_payload(_payload())
    assert release is not None
    assert release.version == "0.4.0"
    assert select_download_asset(release.assets, "Darwin").name.endswith(".dmg")  # type: ignore[union-attr]
    assert select_download_asset(release.assets, "Windows").name.endswith(".exe")  # type: ignore[union-attr]
    assert select_download_asset(release.assets, "Linux").name.endswith(".AppImage")  # type: ignore[union-attr]
    result = result_for_release("0.3.1", release, system="Linux")
    assert result.status is UpdateStatus.UPDATE_AVAILABLE
    assert result.download_url is not None and result.download_url.endswith(".AppImage")


def test_untrusted_or_prerelease_payload_is_rejected() -> None:
    payload = _payload()
    payload["html_url"] = "https://example.invalid/release"
    assert parse_release_payload(payload) is None
    payload = _payload()
    payload["prerelease"] = True
    assert parse_release_payload(payload) is None


def test_check_for_updates_parses_mocked_response() -> None:
    seen: dict[str, object] = {}

    def opener(request: object, timeout: float) -> _Response:
        seen["url"] = request.full_url  # type: ignore[attr-defined]
        seen["timeout"] = timeout
        seen["headers"] = dict(request.header_items())  # type: ignore[attr-defined]
        return _Response(json.dumps(_payload()).encode())

    result = check_for_updates("0.3.1", opener=opener, system="Darwin")
    assert result.update_available
    assert result.latest_version == "0.4.0"
    assert seen["timeout"] == 5.0
    assert "User-agent" not in seen["headers"]  # type: ignore[operator]


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (HTTPError("url", 404, "not found", {}, None), UpdateStatus.NO_RELEASE),
        (HTTPError("url", 403, "rate limited", {}, None), UpdateStatus.UNAVAILABLE),
        (HTTPError("url", 429, "rate limited", {}, None), UpdateStatus.UNAVAILABLE),
        (URLError("offline"), UpdateStatus.UNAVAILABLE),
        (TimeoutError(), UpdateStatus.UNAVAILABLE),
    ],
)
def test_check_failures_are_typed_and_silent(error: Exception, status: UpdateStatus) -> None:
    def opener(*_args: object, **_kwargs: object) -> _Response:
        raise error

    result = check_for_updates("0.3.1", opener=opener)
    assert result.status is status
    assert not result.update_available


def test_state_round_trip_cache_and_dismissal(tmp_path: Path) -> None:
    release = ReleaseInfo(
        version="0.4.0",
        tag_name="v0.4.0",
        html_url="https://github.com/JungluChen/Text-to-Layout/releases/tag/v0.4.0",
        assets=(ReleaseAsset("app.dmg", "https://github.com/example/app.dmg"),),
    )
    result = result_for_release("0.3.1", release, system="Darwin")
    state = record_update_result(UpdateState(), result, now=1000.0)
    path = tmp_path / "config" / "update-check.json"
    assert save_update_state(path, state)
    loaded = load_update_state(path)
    assert loaded.last_checked_at == 1000.0
    assert loaded.cached_release == release
    assert not automatic_check_due(loaded, now=1000.0 + 60, environ={})
    assert automatic_check_due(loaded, now=1000.0 + 24 * 60 * 60, environ={})
    loaded.dismissed_version = "0.4.0"
    assert not should_show_update(result, loaded)
    assert should_show_update(result, loaded, manual=True)


def test_opt_out_environment_and_state_paths(tmp_path: Path) -> None:
    assert not environment_allows_update_check({"TEXTLAYOUT_DISABLE_UPDATE_CHECK": "1"})
    assert not environment_allows_update_check({"TEXTLAYOUT_UPDATE_CHECK": "off"})
    assert environment_allows_update_check({})
    assert not automatic_check_due(
        UpdateState(automatic_update_check=False), now=10**10, environ={}
    )
    assert (
        default_state_path(
            system="Linux", environ={"XDG_CONFIG_HOME": str(tmp_path)}, home=tmp_path
        )
        == tmp_path / "text-to-layout" / "update-check.json"
    )
    assert (
        default_state_path(system="Windows", environ={"APPDATA": str(tmp_path)}, home=tmp_path)
        == tmp_path / "Text-to-Layout" / "update-check.json"
    )


def test_cli_update_check_exit_codes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    release = parse_release_payload(_payload())
    assert release is not None
    monkeypatch.setenv("TEXTLAYOUT_UPDATE_STATE_FILE", str(tmp_path / "state.json"))
    monkeypatch.setattr(
        "textlayout.updates.check_for_updates",
        lambda _version, timeout: result_for_release("0.3.1", release, system="Linux"),
    )
    assert cli.main(["update", "check", "--json"]) == 10
    assert json.loads(capsys.readouterr().out)["status"] == "update_available"
    assert load_update_state(tmp_path / "state.json").cached_release == release
