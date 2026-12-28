"""Private mode (#51): on/off state, screen blanker and mute calls, host handler."""
from __future__ import annotations

import pytest

from remotecontrol.client import PhoneClient
from remotecontrol.host import Host, HostConfig
from remotecontrol.injector import RecordingInjector
from remotecontrol.private_mode import PrivateMode
from remotecontrol.protocol import (
    T_PRIVATE,
    ProtocolError,
    pack_private,
    unpack_private,
)

from .helpers import wait_until


class FakeBlanker:
    def __init__(self):
        self.starts = 0
        self.hides = 0
        self.stop_cb = None

    def start(self, stop_cb):
        self.starts += 1
        self.stop_cb = stop_cb

    def hide(self):
        self.hides += 1


class FakeMuter:
    def __init__(self):
        self.calls = []

    def __call__(self, on):
        self.calls.append(on)


def test_private_payload_roundtrip():
    assert pack_private(True) == b"\x01"
    assert pack_private(False) == b"\x00"
    assert unpack_private(pack_private(True)) is True
    assert unpack_private(pack_private(False)) is False
    with pytest.raises(ProtocolError):
        unpack_private(b"\x01\x00")


def test_private_mode_turns_on_and_off():
    blanker, muter = FakeBlanker(), FakeMuter()
    changes = []
    pm = PrivateMode(blanker=blanker, muter=muter, on_change=changes.append)

    assert pm.active is False
    assert pm.set(False) is False  # already off: no change
    assert changes == []

    assert pm.set(True) is True
    assert pm.active is True
    assert blanker.starts == 1
    assert muter.calls == [True]
    assert changes == [True]

    assert pm.set(True) is False  # already on: no second window
    assert blanker.starts == 1
    assert muter.calls == [True]

    assert pm.set(False) is True
    assert pm.active is False
    assert blanker.hides == 1
    assert muter.calls == [True, False]
    assert changes == [True, False]


def test_stop_button_leaves_private_mode():
    blanker, muter = FakeBlanker(), FakeMuter()
    pm = PrivateMode(blanker=blanker, muter=muter)
    pm.set(True)
    # The window stop button calls this callback.
    assert blanker.stop_cb is not None
    blanker.stop_cb()
    assert pm.active is False
    assert blanker.hides == 1
    assert muter.calls == [True, False]


def test_close_restores_screen_and_mute():
    blanker, muter = FakeBlanker(), FakeMuter()
    pm = PrivateMode(blanker=blanker, muter=muter)
    pm.set(True)
    pm.close()
    assert pm.active is False
    assert blanker.hides == 1
    assert muter.calls[-1] is False


def test_host_turns_private_mode_on_from_phone_and_off_on_disconnect():
    blanker, muter = FakeBlanker(), FakeMuter()
    cfg = HostConfig(
        port=0,
        width=320,
        height=180,
        fps=30,
        bitrate=1_000_000,
        capture="synthetic",
        injector="recording",
        verbose=False,
        private_blanker=blanker,
        private_muter=muter,
    )
    h = Host(cfg)
    h.injector = RecordingInjector()
    try:
        h.start()
        c = PhoneClient("127.0.0.1", h.address[1], h.code, h.host_id.hex())
        try:
            assert c.connect(3.0)
            assert h.stats_snapshot()["private"] is False
            c.sock.sendto(c.c2h.seal(T_PRIVATE, pack_private(True)), c.host_addr)
            assert wait_until(lambda: h.stats_snapshot()["private"] is True, 2.0)
            assert blanker.starts == 1
            assert muter.calls == [True]
            # The phone can also turn it off.
            c.sock.sendto(c.c2h.seal(T_PRIVATE, pack_private(False)), c.host_addr)
            assert wait_until(lambda: h.stats_snapshot()["private"] is False, 2.0)
            assert blanker.hides == 1
            assert muter.calls == [True, False]
            # On, then the phone goes away: private mode ends with the session.
            c.sock.sendto(c.c2h.seal(T_PRIVATE, pack_private(True)), c.host_addr)
            assert wait_until(lambda: h.stats_snapshot()["private"] is True, 2.0)
            c.close()
            assert wait_until(lambda: h.stats_snapshot()["private"] is False, 2.0)
            assert blanker.starts == 2
            assert blanker.hides == 2
            assert muter.calls == [True, False, True, False]
        finally:
            c.close()
    finally:
        h.stop()
        assert h.private is False
