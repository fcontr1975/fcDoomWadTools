from __future__ import annotations

from types import SimpleNamespace

from fcdoomwad.ui.map3d_tab import Map3DTab
from fcdoomwad.ui.mouse_capture import MouseCapture


class FakeX11:
    def __init__(self) -> None:
        self.calls = []

    def XDefineCursor(self, _display, window, cursor):
        self.calls.append(("define", window, cursor))
        return 1

    def XUndefineCursor(self, _display, window):
        self.calls.append(("undefine", window))
        return 1

    def XWarpPointer(self, _display, _src, window, x, y, w, h, dest_x, dest_y):
        self.calls.append(("warp", window, dest_x, dest_y))

    def XFreeCursor(self, _display, cursor):
        self.calls.append(("free", cursor))

    def XFlush(self, _display):
        self.calls.append(("flush",))


def test_capture_hides_and_recenters_without_xlib_pointer_grab() -> None:
    fake = FakeX11()
    capture = MouseCapture.__new__(MouseCapture)
    capture.display = 1
    capture.window = 0
    capture.cursor = 123
    capture._x11 = fake
    capture._available = True

    assert capture.capture(42, 200, 100) is True
    assert ("define", 42, 123) in fake.calls
    assert ("warp", 42, 100, 50) in fake.calls
    assert not any(call[0] in ("grab", "ungrab") for call in fake.calls)

    capture.warp_to_center(300, 200)
    assert ("warp", 42, 150, 100) in fake.calls

    capture.release()
    assert ("undefine", 42) in fake.calls
    assert ("free", 123) in fake.calls
    assert capture.window == 0


def test_mouse_look_applies_relative_delta_when_captured() -> None:
    warps = []
    view = object.__new__(Map3DTab)
    view._capture_active = True
    view.keys = set()
    view._orbit_center = None
    view._orbit_radius = 0.0
    view._pointer_inside = False
    view._last_mouse = None
    view.mouse_sens_x = 4
    view.mouse_sens_y = 4
    view.mouse_speed = 500
    view.invert_y = False
    view.yaw = 0.0
    view.pitch = 0.0
    view.mouse_capture = SimpleNamespace(
        warp_to_center=lambda width, height: warps.append((width, height))
    )
    view.canvas = SimpleNamespace(
        winfo_width=lambda: 400,
        winfo_height=lambda: 200,
    )

    event = SimpleNamespace(x=280, y=100)
    view._on_mouse_look(event)
    assert view.yaw < 0.0
    assert view.pitch == 0.0
    assert warps == [(400, 200)]
