"""Relative mouse capture for the 3D visual mode (X11/Xlib).

Tk can confine the pointer to a widget but cannot hide and repeatedly recenter
it for relative mouse-look. This small wrapper grabs the X pointer, hides it
with a blank cursor, and warps it back to the view centre after each motion
event. It degrades to a no-op on systems without libX11.
"""

from __future__ import annotations

import ctypes
import ctypes.util
from typing import Optional

PointerMotionMask = 1 << 6
ButtonPressMask = 1 << 2
ButtonReleaseMask = 1 << 3
GrabModeAsync = 1
GrabSuccess = 0
CurrentTime = 0


class _XColor(ctypes.Structure):
    _fields_ = [
        ("pixel", ctypes.c_ulong),
        ("red", ctypes.c_ushort),
        ("green", ctypes.c_ushort),
        ("blue", ctypes.c_ushort),
        ("flags", ctypes.c_char),
        ("pad", ctypes.c_char),
    ]


class MouseCapture:
    def __init__(self) -> None:
        self.display = None
        self.window = 0
        self.cursor = 0
        self._source = 0
        self._mask = 0
        self._x11 = None
        self._available = False
        self._load()

    def _load(self) -> None:
        try:
            name = ctypes.util.find_library("X11")
            if not name:
                return
            x11 = ctypes.CDLL(name)
            x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
            x11.XFlush.argtypes = [ctypes.c_void_p]
            x11.XGrabPointer.argtypes = [
                ctypes.c_void_p,
                ctypes.c_ulong,
                ctypes.c_int,
                ctypes.c_uint,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_ulong,
                ctypes.c_ulong,
                ctypes.c_ulong,
            ]
            x11.XGrabPointer.restype = ctypes.c_int
            x11.XUngrabPointer.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            x11.XWarpPointer.argtypes = [
                ctypes.c_void_p,
                ctypes.c_ulong,
                ctypes.c_ulong,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_uint,
                ctypes.c_uint,
                ctypes.c_int,
                ctypes.c_int,
            ]
            x11.XCreateBitmapFromData.argtypes = [
                ctypes.c_void_p,
                ctypes.c_ulong,
                ctypes.c_char_p,
                ctypes.c_uint,
                ctypes.c_uint,
            ]
            x11.XCreateBitmapFromData.restype = ctypes.c_ulong
            x11.XCreatePixmapCursor.argtypes = [
                ctypes.c_void_p,
                ctypes.c_ulong,
                ctypes.c_ulong,
                ctypes.POINTER(_XColor),
                ctypes.POINTER(_XColor),
                ctypes.c_uint,
                ctypes.c_uint,
            ]
            x11.XCreatePixmapCursor.restype = ctypes.c_ulong
            x11.XFreePixmap.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            x11.XFreeCursor.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            display = x11.XOpenDisplay(None)
            if not display:
                return
            self._x11 = x11
            self.display = display
            self._available = True
        except Exception:
            self._available = False

    @property
    def available(self) -> bool:
        return self._available

    def _make_cursor(self, x11, display, window) -> None:
        if self.cursor:
            return
        blank = ctypes.c_char_p(b"\x00")
        source = x11.XCreateBitmapFromData(display, window, blank, 1, 1)
        mask = x11.XCreateBitmapFromData(display, window, blank, 1, 1)
        if not source or not mask:
            if source:
                x11.XFreePixmap(display, source)
            if mask:
                x11.XFreePixmap(display, mask)
            return
        color = _XColor(0, 0, 0, 0, 0, 0)
        cursor = x11.XCreatePixmapCursor(
            display,
            source,
            mask,
            ctypes.byref(color),
            ctypes.byref(color),
            0,
            0,
        )
        x11.XFreePixmap(display, source)
        x11.XFreePixmap(display, mask)
        if cursor:
            self.cursor = cursor
            self._source = source
            self._mask = mask

    def capture(self, window: int, width: int, height: int) -> bool:
        if not self._available or not self.display:
            return False
        try:
            x11 = self._x11
            assert x11 is not None
            self._make_cursor(x11, self.display, window)
            mask = PointerMotionMask | ButtonPressMask | ButtonReleaseMask
            result = x11.XGrabPointer(
                self.display,
                window,
                0,
                mask,
                GrabModeAsync,
                GrabModeAsync,
                window,
                self.cursor,
                CurrentTime,
            )
            if result != GrabSuccess:
                return False
            self.window = window
            x11.XWarpPointer(
                self.display,
                0,
                window,
                0,
                0,
                0,
                0,
                max(1, width) // 2,
                max(1, height) // 2,
            )
            x11.XFlush(self.display)
            return True
        except Exception:
            self.release()
            return False

    def warp_to_center(self, width: int, height: int) -> None:
        if not self._available or not self.display or not self.window:
            return
        try:
            x11 = self._x11
            assert x11 is not None
            x11.XWarpPointer(
                self.display,
                0,
                self.window,
                0,
                0,
                0,
                0,
                max(1, width) // 2,
                max(1, height) // 2,
            )
            x11.XFlush(self.display)
        except Exception:
            pass

    def release(self) -> None:
        if not self._available or not self.display:
            return
        try:
            x11 = self._x11
            assert x11 is not None
            x11.XUngrabPointer(self.display, CurrentTime)
            if self.cursor:
                x11.XFreeCursor(self.display, self.cursor)
            self.cursor = 0
            x11.XFlush(self.display)
        except Exception:
            pass
        self.window = 0

    def close(self) -> None:
        self.release()
        if self.display and self._x11 is not None:
            try:
                self._x11.XCloseDisplay(self.display)
            except Exception:
                pass
        self.display = None
        self._available = False
