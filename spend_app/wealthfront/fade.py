"""Win32 layered-window auto-fade controller for frameless desktop windows."""

from __future__ import annotations

import logging
import sys
import threading
import time
from typing import TYPE_CHECKING

from spend_app.wealthfront import _wf_attr, win32_user32

if TYPE_CHECKING:
    from spend_app.wealthfront_window import DesktopBridge

LOGGER = logging.getLogger("spend_app.wealthfront_window")


class Win32Fade:
    """The few user32 calls the fader makes, behind one seam so tests can fake them."""

    LWA_ALPHA = 0x02
    WS_EX_LAYERED = 0x00080000
    GWL_EXSTYLE = -20

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._wintypes = wintypes
        self._u = win32_user32(
            "IsWindow",
            "IsIconic",
            "IsWindowVisible",
            "GetCursorPos",
            "GetWindowRect",
            "GetAsyncKeyState",
            "GetWindowLongW",
            "SetWindowLongW",
            "SetLayeredWindowAttributes",
        )

    def is_window(self, hwnd: int) -> bool:
        return bool(self._u.IsWindow(hwnd))

    def is_iconic(self, hwnd: int) -> bool:
        return bool(self._u.IsIconic(hwnd))

    def is_visible(self, hwnd: int) -> bool:
        return bool(self._u.IsWindowVisible(hwnd))

    def cursor_pos(self):
        point = self._wintypes.POINT()
        if not self._u.GetCursorPos(self._ctypes.byref(point)):
            return None
        return point.x, point.y

    def window_rect(self, hwnd: int):
        rect = self._wintypes.RECT()
        if not self._u.GetWindowRect(hwnd, self._ctypes.byref(rect)):
            return None
        return rect.left, rect.top, rect.right, rect.bottom

    def left_button_down(self) -> bool:
        return bool(self._u.GetAsyncKeyState(0x01) & 0x8000)

    def ensure_layered(self, hwnd: int) -> bool:
        try:
            style = self._u.GetWindowLongW(hwnd, self.GWL_EXSTYLE)
            if not (style & self.WS_EX_LAYERED):
                self._u.SetWindowLongW(hwnd, self.GWL_EXSTYLE, style | self.WS_EX_LAYERED)
            return bool(self._u.SetLayeredWindowAttributes(hwnd, 0, 255, self.LWA_ALPHA))
        except OSError:
            return False

    def set_alpha(self, hwnd: int, alpha: int) -> None:
        self._u.SetLayeredWindowAttributes(hwnd, 0, max(0, min(255, int(alpha))), self.LWA_ALPHA)


class FadeTarget:
    """One window the opacity controller fades.

    ``hit_test(point)`` says whether the cursor is over the window's visible
    part (default: its rectangle plus a 4 px margin); ``hold()`` keeps it
    opaque for reasons the cursor cannot tell (a hover card, keyboard focus);
    ``leave_delay`` is how long it stays opaque after the cursor leaves.
    """

    def __init__(self, hwnd_getter, *, hit_test=None, hold=None, leave_delay: float = 0.16,
                 follows_ui_busy: bool = True) -> None:
        self.hwnd_getter = hwnd_getter
        self.hit_test = hit_test
        self.hold = hold
        self.leave_delay = leave_delay
        self.follows_ui_busy = follows_ui_busy
        self.layered_hwnd = 0
        self.alpha = 255.0
        self.shown = False
        self.last_inside_at = 0.0
        self.dragging = False
        self.awake_until = 0.0


class WindowOpacityController:
    """Fades the app's frameless windows when the cursor leaves them (Auto-fade).

    One loop serves every window (the full window and the tab), so there is a
    single set of rules and a single owner of the layered-window calls.
    """

    MARGIN = 4
    FLOOR = 46.0
    CEILING = 235.0
    FRAME = 0.016
    POLL = 0.055
    PARKED = 1.0  # fallback for changes that bypass the host's notifications

    def __init__(self, bridge: DesktopBridge, hwnd_getter, *, api=None) -> None:
        self._bridge = bridge
        self._api = api
        self._stop = _wf_attr("threading", threading).Event()
        self._changed = _wf_attr("threading", threading).Event()
        self._start_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        # The main window stays opaque while glass is on it: fading the whole
        # window to the idle opacity would wash the blur out. The tab is
        # unaffected, and Auto-fade resumes the moment glass is off.
        self._targets: list[FadeTarget] = [
            FadeTarget(hwnd_getter, hold=self._glass_holds_opaque)
        ]

    def _glass_holds_opaque(self) -> bool:
        return bool(getattr(self._bridge, "glass_active", False))

    @property
    def main(self) -> FadeTarget:
        return self._targets[0]

    def add_target(self, target: FadeTarget) -> FadeTarget:
        self._targets.append(target)
        self.request_tick()
        return target

    def request_tick(self, *_size) -> None:
        """Interrupt a parked wait without extending either window's opacity hold."""
        self._changed.set()

    def wake(self, seconds: float = 2.5, target: FadeTarget | None = None) -> None:
        """Hold full opacity for a moment, e.g. right after a tray click shows
        the window while the cursor is still over the taskbar."""
        until = _wf_attr("time", time).monotonic() + seconds
        for item in ([target] if target is not None else self._targets[:1]):
            item.awake_until = until
        self.request_tick()

    def start(self) -> None:
        if sys.platform != "win32":
            return
        # Shown and loaded can race, and either can supply the first usable HWND.
        with self._start_lock:
            if self._stop.is_set():
                return
            if self._thread is not None:
                self.request_tick()
                return
            self._thread = _wf_attr("threading", threading).Thread(
                target=self._run, name="burnrate-opacity", daemon=True
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._changed.set()

    def _win32(self):
        if self._api is None:
            self._api = _wf_attr("Win32Fade", Win32Fade)()
        return self._api

    def _inside(self, target: FadeTarget, api, point) -> bool:
        if target.hit_test is not None:
            return bool(target.hit_test(point))
        rect = api.window_rect(int(target.hwnd_getter() or 0))
        if rect is None:
            return False
        margin = self.MARGIN
        return (rect[0] - margin) <= point[0] <= (rect[2] + margin) and (
            rect[1] - margin
        ) <= point[1] <= (rect[3] + margin)

    def tick_target(self, target: FadeTarget, now: float) -> bool:
        """One pass for one window; True while it is still mid-fade."""
        return self._advance(target, now) == self.FRAME

    def _advance(self, target: FadeTarget, now: float) -> float:
        """Advance one window and return its next check interval."""
        api = self._win32()
        hwnd = int(target.hwnd_getter() or 0)
        valid = bool(hwnd) and api.is_window(hwnd)
        if not valid or api.is_iconic(hwnd) or not api.is_visible(hwnd):
            if not valid:
                target.layered_hwnd = 0  # a future window may reuse this value
            target.shown = False
            # A show request can arrive just before the window becomes visible.
            return self.POLL if now < target.awake_until else self.PARKED
        if target.layered_hwnd != hwnd:
            target.shown = False
            if not api.ensure_layered(hwnd):
                return self.POLL
            target.layered_hwnd = hwnd
        if not target.shown:
            target.shown = True
            target.alpha = 255.0
            target.dragging = False
            target.last_inside_at = now
            api.set_alpha(hwnd, 255)

        auto_fade, idle_opacity, ui_busy = self._bridge.opacity_state()
        if not auto_fade and target.alpha == 255.0:
            return self.PARKED

        held = bool(target.hold()) if target.hold is not None else False
        if held:
            target.last_inside_at = now  # the fade delay starts when the hold ends
        hovered = True
        point = api.cursor_pos()
        if point is not None:
            inside = self._inside(target, api, point)
            left_down = api.left_button_down()
            if inside and left_down:
                target.dragging = True
            elif not left_down:
                target.dragging = False
            if inside or target.dragging:
                target.last_inside_at = now
                hovered = True
            else:
                hovered = (now - target.last_inside_at) < target.leave_delay

        if (
            not auto_fade
            or (ui_busy and target.follows_ui_busy)
            or hovered
            or held
            or now < target.awake_until
        ):
            goal = 255.0
        else:
            goal = max(self.FLOOR, min(self.CEILING, round(idle_opacity * 255.0)))

        diff = goal - target.alpha
        if abs(diff) >= 0.75:
            # Snappy fade-in on hover (~130ms), silky fade-out on leave (~250ms)
            rate = 0.30 if diff > 0 else 0.15
            step = diff * rate
            if abs(step) < 1.1:
                target.alpha = goal
            else:
                target.alpha += step
            try:
                api.set_alpha(hwnd, max(35, min(255, round(target.alpha))))
            except OSError:
                pass
            return self.FRAME
        if target.alpha != goal:
            target.alpha = goal
            try:
                api.set_alpha(hwnd, round(goal))
            except OSError:
                pass
        return self.POLL

    def tick(self, now: float | None = None) -> float:
        """One pass over every window; returns how long to sleep before the next."""
        now = _wf_attr("time", time).monotonic() if now is None else now
        delay = self.PARKED
        for target in list(self._targets):
            try:
                delay = min(delay, self._advance(target, now))
            except OSError:
                delay = min(delay, self.POLL)
                LOGGER.debug("Fade pass skipped", exc_info=True)
        return delay

    def _run(self) -> None:
        try:
            import ctypes  # noqa: F401 -- Win32Fade needs it; stop quietly where it is missing
        except ImportError:
            return
        while True:
            # Clear before reading state so a show, setting change or stop
            # during the pass still interrupts the upcoming parked wait.
            self._changed.clear()
            if self._stop.is_set():
                return
            delay = self.tick()
            # Resize notifications must not speed up a fade in progress.
            waiter = self._changed if delay == self.PARKED else self._stop
            waiter.wait(delay)
