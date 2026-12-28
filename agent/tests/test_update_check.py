"""Auto-update check (#54): version compare and quiet failure."""
from __future__ import annotations

from remotecontrol import __version__
from remotecontrol.updates import (
    UpdateChecker,
    compare_versions,
    is_newer,
    parse_version,
    update_message,
)


def test_parse_version_accepts_v_prefix_and_numbers():
    assert parse_version("v0.7.0") == (0, 7, 0)
    assert parse_version("0.8.0") == (0, 8, 0)
    assert parse_version(" V1.2 ") == (1, 2)
    assert parse_version("2") == (2,)


def test_parse_version_ignores_pre_release_and_bad_text():
    assert parse_version("v0.8.0-rc1") is None
    assert parse_version("0.8.0-beta") is None
    assert parse_version("latest") is None
    assert parse_version("") is None
    assert parse_version("1.2.x") is None
    assert parse_version("v") is None
    assert parse_version(None) is None


def test_numeric_compare_not_text():
    assert is_newer("0.10.0", "0.9.0") is True
    assert is_newer("0.9.0", "0.10.0") is False
    assert compare_versions("v1.2", "1.2.0") == 0
    assert compare_versions("1.2.1", "1.2") == 1
    assert compare_versions("1.1", "1.2") == -1


def test_equal_and_older_are_not_newer():
    assert is_newer("v0.7.0", "0.7.0") is False
    assert is_newer("0.6.9", "0.7.0") is False


def test_bad_text_is_not_newer():
    assert compare_versions("nope", "0.7.0") is None
    assert is_newer("0.8.0-rc1", "0.7.0") is False
    assert is_newer("0.8.0", "bad") is False


def test_update_message_line():
    assert update_message("v0.8.0", "0.7.0") == "Update available: v0.8.0 (running 0.7.0)"
    assert update_message("0.10.0", "0.9.0") == "Update available: v0.10.0 (running 0.9.0)"
    assert update_message("v0.7.0", "0.7.0") is None
    assert update_message("v0.8.0-rc1", "0.7.0") is None


def test_checker_reports_newer_release_once():
    seen = []
    checker = UpdateChecker(
        current_version="0.7.0",
        on_update=seen.append,
        fetch=lambda: "v0.8.0",
        interval_s=60.0,
    )
    assert checker.check_once() == "Update available: v0.8.0 (running 0.7.0)"
    assert seen == ["Update available: v0.8.0 (running 0.7.0)"]
    assert checker.message == "Update available: v0.8.0 (running 0.7.0)"


def test_checker_stays_quiet_on_network_error_or_same_version():
    seen = []
    checker = UpdateChecker(
        current_version=__version__,
        on_update=seen.append,
        fetch=lambda: None,
        interval_s=60.0,
    )
    assert checker.check_once() is None
    checker._fetch = lambda: f"v{__version__}"
    assert checker.check_once() is None
    assert seen == []
    assert checker.message is None


def test_fetch_failure_returns_none(monkeypatch):
    from remotecontrol import updates

    def boom(*args, **kwargs):
        raise OSError("network down")

    monkeypatch.setattr(updates.urllib.request, "urlopen", boom)
    assert updates.fetch_latest_tag() is None
