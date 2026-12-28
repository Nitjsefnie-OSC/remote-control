"""Clipboard text packets and laptop clipboard backends."""
from __future__ import annotations

import time

import pytest

from remotecontrol.clipboard import (
    ClipboardError,
    MemoryClipboard,
    UnavailableClipboard,
    X11Clipboard,
)
from remotecontrol.client import PhoneClient
from remotecontrol.protocol import (
    CLIPBOARD_MAX_BYTES,
    CLIPBOARD_STATUS_ERROR,
    CLIPBOARD_STATUS_OK,
    ProtocolError,
    encode_clipboard_text,
    pack_clipboard_data,
    truncate_utf8,
    unpack_clipboard_data,
)

from .helpers import make_host, wait_until


def test_clipboard_text_fits_one_limit():
    raw = encode_clipboard_text("hello \u2713")
    assert raw == "hello \u2713".encode("utf-8")
    assert len(raw) <= CLIPBOARD_MAX_BYTES


def test_truncate_does_not_split_utf8_character():
    # 'a' + 3-byte char: a 3-byte cut must drop the 3-byte char.
    assert truncate_utf8("a\u2713", 3) == "a"
    assert truncate_utf8("a\u2713", 4) == "a\u2713"
    assert truncate_utf8("a\u2713", 2) == "a"
    assert truncate_utf8("a\u2713", 1) == "a"
    assert truncate_utf8("\u2713\u2713", 5) == "\u2713"
    long = "a" + "\u2713" * 4000
    cut = truncate_utf8(long)
    # 1 + 3*2730 = 8191 bytes; the next 3-byte character would cross 8192.
    assert len(cut.encode("utf-8")) == 8191
    assert cut.encode("utf-8").decode("utf-8") == cut


def test_clipboard_data_roundtrip_and_bad_payloads():
    payload = pack_clipboard_data(CLIPBOARD_STATUS_OK, "laptop text \u2713")
    assert unpack_clipboard_data(payload) == (CLIPBOARD_STATUS_OK, "laptop text \u2713")
    err = pack_clipboard_data(CLIPBOARD_STATUS_ERROR, "")
    assert unpack_clipboard_data(err) == (CLIPBOARD_STATUS_ERROR, "")
    with pytest.raises(ValueError):
        pack_clipboard_data(9, "")
    with pytest.raises(ProtocolError):
        unpack_clipboard_data(b"")
    with pytest.raises(ProtocolError):
        unpack_clipboard_data(b"\x09abc")


def test_missing_xclip_is_reported():
    clip = X11Clipboard(tool="/no/such/xclip")
    with pytest.raises(ClipboardError) as err:
        clip.read()
    assert "xclip" in str(err.value)
    with pytest.raises(ClipboardError) as err:
        clip.write("x")
    assert "xclip" in str(err.value)
    none = X11Clipboard(tool="")
    with pytest.raises(ClipboardError):
        none.read()


def test_unavailable_clipboard_raises():
    clip = UnavailableClipboard("no clipboard here")
    with pytest.raises(ClipboardError):
        clip.write("x")


def _connect(host):
    host.start()
    client = PhoneClient("127.0.0.1", host.address[1], host.code, host.host_id.hex(), decode=False)
    assert client.connect(3.0)
    return client


def _wait_reply(client, expected, timeout_s=2.0):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        client.poll(0.02)
        if client.clipboard_replies:
            break
    return client.clipboard_replies == expected


def test_host_sets_and_gets_clipboard_text():
    host = make_host()
    host.clipboard = MemoryClipboard("from laptop")
    client = _connect(host)
    try:
        client.request_clipboard()
        assert _wait_reply(client, [(CLIPBOARD_STATUS_OK, "from laptop")])
        assert host.stats_snapshot()["clipboard_gets"] == 1

        text = "phone \u2713 clipboard"
        sent = client.send_clipboard(text)
        assert sent == len(text.encode("utf-8"))
        assert wait_until(lambda: host.clipboard.text == text)
        assert wait_until(lambda: host.stats_snapshot()["clipboard_sets"] == 1)
    finally:
        client.close(send_close=False)
        host.stop()


def test_long_clipboard_text_is_truncated_on_host():
    host = make_host()
    host.clipboard = MemoryClipboard("")
    client = _connect(host)
    try:
        long = "a" + "\u2713" * 4000
        client.send_clipboard(long)
        assert wait_until(lambda: host.clipboard.text != "")
        assert host.clipboard.text == truncate_utf8(long)
        assert len(host.clipboard.text.encode("utf-8")) == 8191
    finally:
        client.close(send_close=False)
        host.stop()


def test_get_reports_unavailable_clipboard():
    host = make_host()
    host.clipboard = UnavailableClipboard("xclip not found")
    client = _connect(host)
    try:
        client.request_clipboard()
        assert _wait_reply(client, [(CLIPBOARD_STATUS_ERROR, "")])
    finally:
        client.close(send_close=False)
        host.stop()
