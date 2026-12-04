# -*- coding: utf-8 -*-
"""Safe NDI sender for LP Ghana AI Studio.

The stream is always advertised as ``LP-Ghana-Live``. ``cyndilib`` is optional:
if it is not installed the manager records a clear status message and the rest
of the Studio keeps working. Frames are prepared on the GUI thread as RGBA
``QImage`` objects and handed to NDI as a tight byte buffer with real alpha, so
Lower Third output can overlay a live camera in OBS/vMix.
"""
from __future__ import annotations

import threading
from fractions import Fraction
from typing import Optional, Tuple

from PySide6.QtGui import QImage

NDI_STREAM_NAME = "LP-Ghana-Live"
NDI_UNAVAILABLE_MESSAGE = "NDI unavailable — run: pip install cyndilib"


class NDIOutputManager:
    """Own one cyndilib Sender/VideoSendFrame pair and a cached frame buffer."""

    def __init__(self, name: str = NDI_STREAM_NAME, *, library=None):
        self.name = str(name or NDI_STREAM_NAME)
        self._lib = None
        self._error = ""
        self._sender = None
        self._video_frame = None
        self._entered = False
        self._resolution: Tuple[int, int] = (0, 0)
        self._last_frame: Optional[bytes] = None
        self._lock = threading.RLock()
        if library is not None:
            self._lib = library
        else:
            try:
                import cyndilib  # type: ignore
                self._lib = cyndilib
            except Exception as exc:  # pragma: no cover - environment dependent
                self._lib = None
                self._error = f"{NDI_UNAVAILABLE_MESSAGE} ({exc})"

    @property
    def available(self) -> bool:
        return self._lib is not None

    @property
    def active(self) -> bool:
        return self._sender is not None and self._video_frame is not None

    @property
    def error(self) -> str:
        return str(self._error or "")

    @property
    def resolution(self) -> Tuple[int, int]:
        return self._resolution

    @property
    def last_frame(self) -> Optional[bytes]:
        return self._last_frame

    def _fourcc_value(self):
        fourcc = getattr(self._lib, "FourCC", None)
        rgba = getattr(fourcc, "RGBA", None)
        if rgba is None:
            return None
        return getattr(rgba, "value", rgba)

    def start(self, width: int, height: int, *, fps: int = 2) -> bool:
        """Create the sender at ``width x height`` with alpha-capable RGBA."""
        width, height = max(16, int(width)), max(16, int(height))
        with self._lock:
            self.stop()
            if not self.available:
                self._error = NDI_UNAVAILABLE_MESSAGE
                return False
            try:
                sender = self._lib.Sender(
                    self.name, discovery={"enabled": True})
                frame = self._lib.VideoSendFrame()
                frame.set_resolution(width, height)
                frame.set_frame_rate(Fraction(max(1, int(fps)), 1))
                fourcc = self._fourcc_value()
                if fourcc is not None:
                    frame.set_fourcc(fourcc)
                enter = getattr(sender, "__enter__", None)
                if callable(enter):
                    enter()
                    self._entered = True
                sender.set_video_frame(frame)
                self._sender = sender
                self._video_frame = frame
                self._resolution = (width, height)
                self._last_frame = None
                self._error = ""
                return True
            except Exception as exc:
                self._error = f"NDI start failed: {exc}"
                self.stop()
                return False

    def stop(self) -> None:
        """Close and release the Sender and VideoSendFrame."""
        with self._lock:
            sender, self._sender = self._sender, None
            self._video_frame = None
            self._last_frame = None
            self._resolution = (0, 0)
            if sender is None:
                return
            try:
                if self._entered:
                    exit_fn = getattr(sender, "__exit__", None)
                    if callable(exit_fn):
                        exit_fn(None, None, None)
                else:
                    close = getattr(sender, "close", None)
                    if callable(close):
                        close()
            except Exception:
                pass
            finally:
                self._entered = False

    def send_image(self, image: QImage) -> bool:
        """Convert one RGBA QImage into a frame and send it immediately."""
        if image is None or not self.active:
            return False
        try:
            source = image if image.format() == QImage.Format.Format_RGBA8888 \
                else image.convertToFormat(QImage.Format.Format_RGBA8888)
            width, height = source.width(), source.height()
            expected = (width, height)
            if self._resolution != expected:
                self._error = "NDI frame size does not match the sender"
                return False
            stride = width * 4
            buffer = bytearray(stride * height)
            for row in range(height):
                line = bytes(source.constScanLine(row))
                buffer[row * stride:(row + 1) * stride] = line[:stride]
            with self._lock:
                self._last_frame = bytes(buffer)
            return self.send_cached()
        except Exception as exc:
            self._error = f"NDI frame prepare failed: {exc}"
            return False

    def send_cached(self) -> bool:
        """Cheap 1-2 fps keep-alive: resend the last frame without re-rendering."""
        with self._lock:
            sender = self._sender
            frame = self._last_frame
        if sender is None or frame is None:
            return False
        try:
            sender.write_video_async(memoryview(frame))
            self._error = ""
            return True
        except Exception as exc:
            self._error = f"NDI send failed: {exc}"
            return False
