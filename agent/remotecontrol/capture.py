"""Screen capture sources.

Backends:
  synthetic : generated test pattern, works everywhere (used in tests/bench)
  mss       : X11/Wayland desktop capture through the `mss` package (optional)
  dxgis     : Windows DXGI Desktop Duplication through `dxcam` (optional)

`synthetic` and `mss` are tested in the sandbox (`mss` against Xvfb). `dxgis`
is a thin adapter with no automated test. docs/TESTING.md records its runs on
real Windows hardware.
"""
from __future__ import annotations

import sys
import time
from abc import ABC, abstractmethod
from typing import Optional

import numpy as np


class MonitorError(ValueError):
    """The chosen monitor does not exist."""


class CaptureSource(ABC):
    width: int
    height: int
    # Place of the picture on the desktop, so the pointer lands on this monitor.
    left: int = 0
    top: int = 0

    @abstractmethod
    def grab(self) -> np.ndarray:
        """Return the next frame as an HxWx3 BGR uint8 array."""

    def close(self) -> None:
        pass


class SyntheticCapture(CaptureSource):
    """Deterministic moving test pattern in BGR, cheap enough for 60+ fps."""

    def __init__(self, width: int = 1280, height: int = 720):
        self.width = width
        self.height = height
        self.frame_index = 0
        base = np.empty((height, width, 3), dtype=np.uint8)
        # Static gradient background so encoders see realistic texture.
        xs = np.linspace(0, 255, width, dtype=np.uint8)
        ys = np.linspace(0, 255, height, dtype=np.uint8)
        base[:, :, 0] = xs[None, :]
        base[:, :, 1] = ys[:, None]
        base[:, :, 2] = 80
        self._base = base

    def grab(self) -> np.ndarray:
        i = self.frame_index
        self.frame_index += 1
        img = self._base.copy()
        # Moving bar: exercises per-frame change.
        bar = (i * 12) % self.width
        img[:, bar : bar + 24] = (255, 255, 255)
        # Moving block with a binary stamp of the frame counter.
        y0, x0 = 40, 40
        img[y0 : y0 + 64, x0 : x0 + 64] = (20, 20, 20)
        for bit in range(16):
            if (i >> bit) & 1:
                by = y0 + 8 + (bit // 8) * 28
                bx = x0 + 8 + (bit % 8) * 7
                img[by : by + 20, bx : bx + 5] = (0, 255, 0)
        return img


class MssCapture(CaptureSource):
    """Desktop capture through mss. Tested path: Linux X11 (needs DISPLAY)."""

    def __init__(self, monitor: int = 0, region: Optional[dict] = None):
        import mss  # type: ignore

        if sys.platform == "win32":
            # mss copies the screen with BitBlt + CAPTUREBLT on Windows. That hides
            # and redraws the hardware cursor on every grab, so the cursor blinks
            # in the stream. Clear the flag so BitBlt copies with SRCCOPY only.
            from mss.windows import gdi as mss_gdi  # type: ignore

            mss_gdi.CAPTUREBLT = 0

        self._sct = mss.mss()
        # The first entry is the whole desktop, the monitors follow.
        count = len(self._sct.monitors) - 1
        if monitor >= count:
            self._sct.close()
            raise MonitorError(f"no monitor {monitor}: there are {count}, numbered from 0")
        mon = self._sct.monitors[monitor + 1 if monitor >= 0 else 0]
        self._region = region or {
            "left": mon["left"],
            "top": mon["top"],
            "width": mon["width"],
            "height": mon["height"],
        }
        self.left = int(self._region["left"])
        self.top = int(self._region["top"])
        self.width = int(self._region["width"])
        self.height = int(self._region["height"])

    def grab(self) -> np.ndarray:
        shot = self._sct.grab(self._region)
        arr = np.asarray(shot)  # BGRA
        return arr[:, :, :3]

    def close(self) -> None:
        self._sct.close()


class DxgiCapture(CaptureSource):
    """Windows DXGI Desktop Duplication through dxcam. UNTESTED in sandbox."""

    def __init__(self, monitor: int = 0, target_fps: int = 60):
        import dxcam  # type: ignore

        self.width = 0
        self.height = 0
        try:
            self._cam = dxcam.create(output_idx=monitor, output_color="BGR")
        except IndexError:
            raise MonitorError(f"no monitor {monitor} on the first graphics adapter") from None
        if self._cam is None:
            raise RuntimeError("dxcam could not create a DXGI output")
        # dxcam has no public name for the place of its output.
        place = self._cam._output.desc.DesktopCoordinates
        self.left, self.top = place.left, place.top
        frame = self._cam.grab()
        if frame is None:
            # Headless or locked desktop: fall back to size query.
            raise RuntimeError("DXGI capture returned no frame; is the screen locked?")
        self.height, self.width = frame.shape[:2]
        self._last = frame
        self._target_fps = target_fps

    def grab(self) -> np.ndarray:
        frame = self._cam.grab()
        if frame is not None:
            self._last = frame
        # DXGI only produces a new frame when the desktop changes. Re-send the
        # last frame so the stream keeps a steady clock.
        return self._last


def create_capture(
    backend: str = "auto",
    width: int = 1280,
    height: int = 720,
    monitor: int = 0,
) -> CaptureSource:
    if monitor < 0:
        raise MonitorError(f"no monitor {monitor}: they are numbered from 0")
    backend = (backend or "auto").lower()
    if backend == "synthetic":
        return SyntheticCapture(width, height)
    if backend == "auto":
        if sys.platform == "win32":
            try:
                return DxgiCapture(monitor)
            except Exception:
                pass
        try:
            return MssCapture(monitor)
        except MonitorError:
            raise
        except Exception:
            return SyntheticCapture(width, height)
    if backend == "mss":
        return MssCapture(monitor)
    if backend == "dxgi" or backend == "dxgis":
        return DxgiCapture(monitor)
    raise ValueError(f"unknown capture backend {backend!r}")


def capture_fps_timer(fps: int):
    """Yield monotonic deadlines for a fixed-rate capture loop."""
    period = 1e9 / fps
    next_t = time.monotonic_ns()
    while True:
        now = time.monotonic_ns()
        if now < next_t:
            time.sleep((next_t - now) / 1e9)
        yield time.monotonic_ns()
        next_t += int(period)
        # If we fell far behind, resync instead of bursting.
        if time.monotonic_ns() - next_t > int(period * 3):
            next_t = time.monotonic_ns()
