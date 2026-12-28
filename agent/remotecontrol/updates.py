"""Auto-update check: tell the user when a newer release exists.

The host asks GitHub Releases for the latest tag on start, then once a day.
When the latest tag is newer it logs one line. Network errors stay quiet.
No new package: urllib from the standard library.
"""
from __future__ import annotations

import json
import re
import threading
import urllib.request

from . import __version__

RELEASES_URL = "https://api.github.com/repos/gaurav09x/remote-control/releases/latest"
CHECK_INTERVAL_S = 24 * 60 * 60
_TIMEOUT_S = 5.0
_VERSION_RE = re.compile(r"^\d+(?:\.\d+)*$")


def parse_version(text) -> tuple[int, ...] | None:
    """Parse 'v0.7.0' / '0.7.0' into a tuple. None for bad or pre-release text.

    A leading v/V is ignored. A tag with a pre-release or build suffix
    (for example '0.8.0-rc1') returns None, so it is ignored.
    """
    if not isinstance(text, str):
        return None
    value = text.strip()
    if value[:1] in ("v", "V"):
        value = value[1:]
    if not _VERSION_RE.match(value):
        return None
    return tuple(int(part) for part in value.split("."))


def compare_versions(a, b) -> int | None:
    """Return -1, 0 or 1 when a is older, equal or newer than b. None if bad."""
    va = parse_version(a)
    vb = parse_version(b)
    if va is None or vb is None:
        return None
    length = max(len(va), len(vb))
    va = va + (0,) * (length - len(va))
    vb = vb + (0,) * (length - len(vb))
    if va < vb:
        return -1
    if va > vb:
        return 1
    return 0


def is_newer(latest, current) -> bool:
    """True when latest is a newer version than current. Bad text is False."""
    return compare_versions(latest, current) == 1


def update_message(latest_tag: str, current_version: str = __version__) -> str | None:
    """One log line when a newer release exists, else None."""
    if not is_newer(latest_tag, current_version):
        return None
    tag = latest_tag.strip()
    if tag[:1] not in ("v", "V"):
        tag = "v" + tag
    return f"Update available: {tag} (running {current_version})"


def fetch_latest_tag(url: str = RELEASES_URL, timeout_s: float = _TIMEOUT_S) -> str | None:
    """Ask GitHub for the latest release tag. None on any network or data error."""
    try:
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"remotecontrol/{__version__}",
            },
        )
        with urllib.request.urlopen(request, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        tag = data.get("tag_name")
        return tag if isinstance(tag, str) and tag.strip() else None
    except Exception:
        return None


class UpdateChecker(threading.Thread):
    """Checks for a newer release on start, then once a day."""

    def __init__(
        self,
        current_version: str = __version__,
        on_update=None,
        fetch=None,
        interval_s: float = CHECK_INTERVAL_S,
    ):
        super().__init__(name="rc-update", daemon=True)
        self.current_version = current_version
        self.on_update = on_update
        self._fetch = fetch or fetch_latest_tag
        self._interval_s = interval_s
        self._stop = threading.Event()
        self.message: str | None = None

    def check_once(self) -> str | None:
        tag = self._fetch()
        if not tag:
            return None
        message = update_message(tag, self.current_version)
        if message is None:
            return None
        self.message = message
        if self.on_update is not None:
            try:
                self.on_update(message)
            except Exception:
                pass
        return message

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                self.check_once()
            except Exception:
                pass
            self._stop.wait(self._interval_s)
