"""Private mode: blank the laptop screen and mute sound while the phone controls it.

Windows only for the visible part. The screen shows a black always-on-top
window with a clear note and a stop button. The mute key toggles the current
audio state, so the same toggle on exit restores the first state. Other
systems still track the on/off state so the phone sees the toggle, but no
window or mute is made.

No new package: tkinter and ctypes are in the Python standard library.
"""
from __future__ import annotations

import sys
import threading

PRIVATE_TITLE = "RemoteControl: private mode"
PRIVATE_NOTE = "You are being controlled"


class PrivateMode:
    """Tracks the private-mode on/off state and drives the screen and mute."""

    def __init__(self, blanker=None, muter=None, on_change=None):
        self._lock = threading.Lock()
        self._active = False
        self._blanker = blanker if blanker is not None else _default_blanker()
        self._muter = muter if muter is not None else _default_muter()
        self._on_change = on_change
        self._muted = False
        self._blanked = False

    @property
    def active(self) -> bool:
        return self._active

    def set(self, on: bool) -> bool:
        """Turn private mode on or off. Returns True when the state changed."""
        on = bool(on)
        with self._lock:
            if on == self._active:
                return False
            self._active = on
            if on:
                self._start_locked()
            else:
                self._stop_locked()
        if self._on_change is not None:
            self._on_change(on)
        return True

    def close(self) -> None:
        self.set(False)

    def _start_locked(self) -> None:
        try:
            self._blanker.start(self._user_stop)
            self._blanked = True
        except Exception:
            self._blanked = False
        try:
            self._muter(True)
            self._muted = True
        except Exception:
            self._muted = False

    def _stop_locked(self) -> None:
        if self._muted:
            try:
                self._muter(False)
            except Exception:
                pass
            self._muted = False
        if self._blanked:
            try:
                self._blanker.hide()
            except Exception:
                pass
            self._blanked = False

    def _user_stop(self) -> None:
        """Stop button in the private window: leave private mode."""
        self.set(False)


class _NoBlanker:
    """Used on systems without a screen blanking backend."""

    def start(self, stop_cb) -> None:
        pass

    def hide(self) -> None:
        pass


class _TkBlanker:
    """Full-screen black tkinter window with a note and a stop button."""

    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._root = None
        self._ready = threading.Event()

    def start(self, stop_cb) -> None:
        self._ready.clear()
        self._root = None
        self._thread = threading.Thread(
            target=self._run, args=(stop_cb,), daemon=True, name="rc-private"
        )
        self._thread.start()
        self._ready.wait(2.0)

    def _run(self, stop_cb) -> None:
        import tkinter as tk

        root = tk.Tk()
        self._root = root
        root.title(PRIVATE_TITLE)
        root.configure(bg="black")
        try:
            root.attributes("-fullscreen", True)
            root.attributes("-topmost", True)
        except Exception:
            pass
        # Closing the window with Alt+F4 or the X button also stops private mode.
        root.protocol("WM_DELETE_WINDOW", stop_cb)
        label = tk.Label(
            root,
            text=PRIVATE_NOTE,
            fg="white",
            bg="black",
            font=("Segoe UI", 28),
        )
        label.pack(expand=True)
        tk.Button(
            root,
            text="Stop private mode",
            command=stop_cb,
            font=("Segoe UI", 14),
        ).pack(pady=32)
        self._ready.set()
        root.mainloop()
        self._root = None

    def hide(self) -> None:
        root = self._root
        if root is not None:
            try:
                root.after(0, root.destroy)
            except Exception:
                pass
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        self._thread = None


class _WinMute:
    """Toggles the Windows master mute key. Two toggles restore the state."""

    VK_VOLUME_MUTE = 0xAD
    KEYEVENTF_KEYUP = 0x0002

    def __init__(self) -> None:
        self.toggles = 0

    def __call__(self, on: bool) -> None:
        if sys.platform != "win32":
            return
        import ctypes

        user32 = ctypes.windll.user32
        user32.keybd_event(self.VK_VOLUME_MUTE, 0, 0, 0)
        user32.keybd_event(self.VK_VOLUME_MUTE, 0, self.KEYEVENTF_KEYUP, 0)
        self.toggles += 1


def _default_blanker():
    if sys.platform == "win32":
        try:
            import tkinter  # noqa: F401
        except Exception:
            return _NoBlanker()
        return _TkBlanker()
    return _NoBlanker()


def _default_muter():
    if sys.platform == "win32":
        return _WinMute()
    return lambda on: None
