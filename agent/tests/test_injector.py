"""Injector tests. WinSendInput/X11 are environment-gated; data mapping is tested."""
from __future__ import annotations

import sys

import pytest

from remotecontrol.inputs import (
    KEY_DOWN,
    KEY_LEFT,
    KEY_RETURN,
    KEY_TAB,
    MOD_ALT,
    MOD_CTRL,
    MOD_SHIFT,
    MOD_SUPER,
    MOUSE_LEFT,
    InputEvent,
)
from remotecontrol.injector import (
    MODIFIER_KEYSYMS,
    MODIFIER_VKS,
    RecordingInjector,
    WinSendInput,
    X11Xdotool,
    build_vk_map,
    create_injector,
    key_sequence,
    modifier_values,
)


def test_recording_injector_records_events():
    inj = RecordingInjector()
    e = InputEvent.mouse_move(1, 2)
    inj.apply(e)
    assert inj.events == [e]


def test_create_injector_recording():
    inj = create_injector("recording")
    assert isinstance(inj, RecordingInjector)


def test_vk_map_covers_letters_digits_and_special_keys():
    vk = build_vk_map()
    assert vk[ord("a")] == ord("A") == 0x41
    assert vk[ord("Z")] == 0x5A
    assert vk[ord("5")] == 0x35
    assert vk[KEY_RETURN] == 0x0D
    assert vk[KEY_LEFT] == 0x25
    assert vk[KEY_DOWN] == 0x28
    # F1..F12
    for i in range(12):
        assert vk[0xFFBE + i] == 0x70 + i


@pytest.mark.skipif(sys.platform == "win32", reason="checks non-Windows failure path")
def test_win_injector_requires_windows():
    with pytest.raises(RuntimeError):
        WinSendInput(1920, 1080)


def test_modifier_values_in_fixed_order():
    assert modifier_values(0, MODIFIER_VKS) == []
    assert modifier_values(MOD_CTRL, MODIFIER_VKS) == [0x11]
    assert modifier_values(
        MOD_SHIFT | MOD_CTRL | MOD_ALT | MOD_SUPER, MODIFIER_VKS
    ) == [0x10, 0x11, 0x12, 0x5B]


def test_ctrl_c_holds_ctrl_around_c():
    # Ctrl+C: ctrl down, C down ... C up, ctrl up.
    press = key_sequence(0x43, True, MOD_CTRL, MODIFIER_VKS)
    release = key_sequence(0x43, False, MOD_CTRL, MODIFIER_VKS)
    assert press == [(0x11, False), (0x43, False)]
    assert release == [(0x43, True), (0x11, True)]


def test_alt_tab_holds_alt_around_tab():
    vk = build_vk_map()
    tab = vk[KEY_TAB]
    press = key_sequence(tab, True, MOD_ALT, MODIFIER_VKS)
    release = key_sequence(tab, False, MOD_ALT, MODIFIER_VKS)
    assert press == [(0x12, False), (0x09, False)]
    assert release == [(0x09, True), (0x12, True)]


def test_shift_ctrl_combo_presses_modifiers_in_order_and_releases_reverse():
    press = key_sequence(0x41, True, MOD_SHIFT | MOD_CTRL, MODIFIER_VKS)
    release = key_sequence(0x41, False, MOD_SHIFT | MOD_CTRL, MODIFIER_VKS)
    assert press == [(0x10, False), (0x11, False), (0x41, False)]
    assert release == [(0x41, True), (0x11, True), (0x10, True)]


def test_win_and_f_keys_map_to_keysyms_and_vks():
    vk = build_vk_map()
    assert vk[0xFFC2] == 0x74  # F5
    assert MODIFIER_VKS[MOD_SUPER] == 0x5B
    assert MODIFIER_KEYSYMS[MOD_SUPER] == 0xFFEB
    # No modifiers: one plain key event, no modifier strokes.
    assert key_sequence(0x7A, True, 0, MODIFIER_VKS) == [(0x7A, False)]
    assert key_sequence(0x7A, False, 0, MODIFIER_VKS) == [(0x7A, True)]


def test_create_injector_unknown_backend():
    with pytest.raises(ValueError):
        create_injector("nope")


def test_x11_injector_requires_display_and_xdotool():
    # In this sandbox neither xdotool nor DISPLAY exists; creation must fail cleanly.
    try:
        X11Xdotool(1920, 1080)
    except RuntimeError:
        return
    pytest.skip("xdotool is available in this environment")
