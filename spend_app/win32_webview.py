"""Windows installer renderer: a pinned WebView2 library and two HWNDs.

All COM and window calls execute on the owning STA. No HTTP listener, directory
mapping, COM host object or service credential is exposed to either document.
"""

from __future__ import annotations

import ctypes as c
import hashlib
import logging
import os
import sys
import threading
from concurrent.futures import Future
from ctypes import wintypes as w
from enum import Enum
from itertools import count
from pathlib import Path
from types import SimpleNamespace

from spend_app.desktop_rpc import MAX_MESSAGE, Dispatcher, document

LOG = logging.getLogger(__name__)
WINDOW_CLASS_PREFIX = "myBurnRate.Desktop."
INVOKE = 0x8000 + 0x41
ACTIVATE = 0x8000 + 0x42
UINT = c.c_uint
PTR = c.c_void_p
SIZE = c.c_size_t
VIEW = c.c_uint64
RESULT = c.c_ssize_t


class WindowError(RuntimeError):
    """The native window could not be opened."""


class FileDialog(Enum):
    OPEN = 1
    SAVE = 2
    FOLDER = 3


def packaged():
    return (
        sys.platform == "win32"
        and getattr(sys, "frozen", False)
        and hasattr(sys, "_MEIPASS")
    )


def backend():
    if packaged():
        from spend_app import _build_config

        path = Path(sys._MEIPASS) / "burnrate_webview.dll"
        return Windows(path, _build_config.WEBVIEW_SHA256)
    import webview

    return webview


def bind(func, result, *params):
    func.argtypes = list(params)
    func.restype = result
    return func


def library(path, digest):
    from spend_app.native_launch import locked_binary

    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise WindowError("Missing myBurnRate renderer")
    with locked_binary(path), path.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != digest:
            raise WindowError("Invalid myBurnRate renderer")
        # Search system components only, never the current or profile directory.
        module = c.WinDLL(str(path), winmode=0x800)
    callback = c.WINFUNCTYPE(None, VIEW, UINT, VIEW, PTR, SIZE)
    module.callback = callback
    bind(module.wv_create, VIEW, PTR, c.c_wchar_p, c.c_char_p, SIZE, callback, UINT)
    bind(module.wv_eval, c.c_int, VIEW, VIEW, c.c_char_p, SIZE)
    bind(module.wv_send, c.c_int, VIEW, c.c_char_p, SIZE)
    bind(module.wv_resize, c.c_int, VIEW)
    bind(module.wv_focus, c.c_int, VIEW)
    bind(module.wv_show, c.c_int, VIEW, c.c_int)
    bind(module.wv_color, c.c_int, VIEW, UINT)
    bind(module.wv_close, c.c_int, VIEW)
    return module


def _user32():
    u = c.WinDLL("user32", use_last_error=True)
    bind(u.RegisterClassW, w.ATOM, PTR)
    bind(u.UnregisterClassW, w.BOOL, w.LPCWSTR, PTR)
    bind(
        u.CreateWindowExW,
        PTR,
        w.DWORD,
        w.LPCWSTR,
        w.LPCWSTR,
        w.DWORD,
        c.c_int,
        c.c_int,
        c.c_int,
        c.c_int,
        PTR,
        PTR,
        PTR,
        PTR,
    )
    bind(u.PostMessageW, w.BOOL, PTR, UINT, SIZE, RESULT)
    bind(u.DefWindowProcW, RESULT, PTR, UINT, SIZE, RESULT)
    bind(u.SendMessageW, RESULT, PTR, UINT, SIZE, RESULT)
    bind(u.DestroyWindow, w.BOOL, PTR)
    bind(u.GetMessageW, c.c_int, PTR, PTR, UINT, UINT)
    bind(u.TranslateMessage, w.BOOL, PTR)
    bind(u.DispatchMessageW, RESULT, PTR)
    bind(u.PostQuitMessage, None, c.c_int)
    bind(u.IsWindowVisible, w.BOOL, PTR)
    bind(u.IsIconic, w.BOOL, PTR)
    bind(u.ShowWindow, w.BOOL, PTR, c.c_int)
    bind(u.SetWindowPos, w.BOOL, PTR, PTR, c.c_int, c.c_int, c.c_int, c.c_int, UINT)
    bind(u.SetForegroundWindow, w.BOOL, PTR)
    bind(u.LoadCursorW, PTR, PTR, PTR)
    bind(u.LoadImageW, PTR, PTR, w.LPCWSTR, UINT, c.c_int, c.c_int, UINT)
    bind(u.DestroyIcon, w.BOOL, PTR)
    bind(u.GetDpiForWindow, UINT, PTR)
    bind(u.GetDpiForSystem, UINT)
    bind(u.GetSystemMetrics, c.c_int, c.c_int)
    bind(u.SetProcessDpiAwarenessContext, w.BOOL, PTR)
    bind(u.ReleaseCapture, w.BOOL)
    bind(u.InvalidateRect, w.BOOL, PTR, PTR, w.BOOL)
    return u


class _Event:
    def __init__(self):
        self.callbacks = []

    def __iadd__(self, callback):
        self.callbacks.append(callback)
        return self

    def __isub__(self, callback):
        self.callbacks.remove(callback)
        return self

    def fire(self, *args):
        for fn in tuple(self.callbacks):
            fn(*args)


class Windows:
    native_host = True
    FileDialog = FileDialog

    def __init__(self, dll_path, digest):
        self.settings = {}
        self.windows = []
        self._forms = {}
        self._ui = None
        self._next = count(1)
        self._lock = threading.Lock()
        self._calls = {}
        self._class = WINDOW_CLASS_PREFIX + str(os.getpid())
        self.user = _user32()
        self.dll = library(dll_path, digest)
        self._callback = self.dll.callback(self._message)
        self._instance = bind(c.WinDLL("kernel32").GetModuleHandleW, PTR, w.LPCWSTR)(
            None
        )
        self._wndproc = c.WINFUNCTYPE(RESULT, PTR, UINT, SIZE, RESULT)(self._route)

    def create_window(self, title, **kwargs):
        window = Window(self, title, **kwargs)

        def create():
            self.windows.append(window)
            if self._ui is not None:
                try:
                    window.realize()
                except BaseException:
                    window.close()
                    self.windows.remove(window)
                    raise

        if self._ui is not None:
            self.call(create)
        else:
            create()
        return window

    def _submit(self, work):
        future = Future()
        with self._lock:
            hwnd = self.windows[0].hwnd
            if not self._ui or not hwnd:
                return None
            number = next(self._next)
            self._calls[number] = (future, work)
            if not self.user.PostMessageW(hwnd, INVOKE, number, 0):
                self._calls.pop(number)
                return None
        return future

    def call(self, work):
        if self._ui == threading.get_ident():
            return work()
        future = self._submit(work)
        if future is None:
            raise WindowError("Desktop is closed")
        return future.result()

    def _invoke(self, number):
        with self._lock:
            item = self._calls.pop(number, None)
        if item is None:
            return
        future, work = item
        try:
            future.set_result(work())
        except BaseException as error:  # noqa: BLE001 -- deliver to the original caller
            future.set_exception(error)

    def _route(self, hwnd, msg, wp, lp):
        try:
            if msg == INVOKE:
                self._invoke(wp)
                return 0
            window = self._forms.get(hwnd)
            if window is not None:
                result = window.message(msg, wp, lp)
                if result is not None:
                    return result
        except Exception as exc:  # noqa: BLE001 -- no callback may unwind through Win32.
            LOG.warning("Native window message %d failed (%s)", msg, type(exc).__name__)
        return self.user.DefWindowProcW(hwnd, msg, wp, lp)

    def _message(self, view, kind, token, buf, length):
        try:
            if length > MAX_MESSAGE or (length and not buf):
                return
            data = c.string_at(buf, length) if length else b""
            # Leave the WebView2 callback before dispatch, teardown or a modal loop.
            self._submit(lambda: self._deliver(view, kind, token, data))
        except Exception as exc:  # noqa: BLE001 -- COM callback boundary
            LOG.warning("WebView2 event unavailable (%s)", type(exc).__name__)

    def _deliver(self, view, kind, token, data):
        for form in tuple(self._forms.values()):
            if view and form.view == view:
                form.deliver(kind, token, data)
                return
        # Creating a controller can pump window messages before wv_create
        # returns. Hold only bootstrap events until the owning handle is known.
        if view and kind in (1, 3, 4):
            for form in tuple(self._forms.values()):
                if (
                    getattr(form, "_creating", False)
                    and not form.view
                    and len(form._early) < 48
                ):
                    form._early.append((view, kind, token, data))

    def start(self, *, storage_path, **_options):
        class WindowClass(c.Structure):
            _fields_ = [
                ("style", UINT),
                ("proc", PTR),
                ("clsExtra", c.c_int),
                ("wndExtra", c.c_int),
                ("instance", PTR),
                ("icon", PTR),
                ("cursor", PTR),
                ("brush", PTR),
                ("menu", w.LPCWSTR),
                ("name", w.LPCWSTR),
            ]

        self.storage = str(Path(storage_path).resolve(strict=True))
        self.user.SetProcessDpiAwarenessContext(PTR(-4))
        ole = c.WinDLL("ole32")
        hr = bind(ole.CoInitializeEx, c.c_long, PTR, w.DWORD)(None, 2)
        if hr < 0:
            raise WindowError("The desktop needs a Windows STA thread")
        self._ui = threading.get_ident()
        wc = WindowClass(
            proc=c.cast(self._wndproc, PTR),
            instance=self._instance,
            cursor=self.user.LoadCursorW(None, 32512),
            name=self._class,
        )
        try:
            if not self.user.RegisterClassW(c.byref(wc)):
                raise c.WinError(c.get_last_error())
            for window in tuple(self.windows):
                window.realize()
            for window in tuple(self.windows):
                if not window.hidden:
                    window.show()
            self.windows[0].events.shown.fire()
            msg = w.MSG()
            while True:
                status = self.user.GetMessageW(c.byref(msg), None, 0, 0)
                if status < 0:
                    raise c.WinError(c.get_last_error())
                if not status:
                    break
                self.user.TranslateMessage(c.byref(msg))
                self.user.DispatchMessageW(c.byref(msg))
        finally:
            for window in reversed(self.windows):
                window.close()
            with self._lock:
                self._ui = None
                jobs, self._calls = self._calls, {}
            for future, _work in jobs.values():
                future.set_exception(WindowError("The window closed"))
            self.user.UnregisterClassW(self._class, self._instance)
            ole.CoUninitialize()


class _TrayOwner:
    is_win32 = True

    def __init__(self, app):
        self.app = app
        self.hwnd = app.user.CreateWindowExW(
            0x80,
            app._class,
            "",
            0x80000000,
            0,
            0,
            0,
            0,
            None,
            None,
            app._instance,
            None,
        )
        if not self.hwnd:
            raise c.WinError(c.get_last_error())
        self.tray = None
        app._forms[self.hwnd] = self

    view = 0

    @property
    def InvokeRequired(self):
        return self.app._ui != threading.get_ident()

    @property
    def IsDisposed(self):
        return not self.hwnd

    @property
    def IsHandleCreated(self):
        return bool(self.hwnd)

    def invoke_async(self, work):
        if not self.hwnd:
            return False
        if not self.InvokeRequired:
            work()
            return True
        return self.app._submit(work) is not None

    def message(self, msg, wp, lp):
        if self.tray is not None:
            handled = self.tray.handle_message(msg, wp, lp)
            if handled is not None:
                return handled
        return 0 if msg == 0x10 else None

    def close(self):
        if self.hwnd:
            if self.tray is not None:
                self.tray.dispose()
            self.app.user.DestroyWindow(self.hwnd)
            self.app._forms.pop(self.hwnd, None)
            self.hwnd = 0


class Window(_TrayOwner):
    """An HWND survives parking. Its WebView2 controller and pending calls do not."""

    is_win32 = True
    FileDialog = FileDialog

    def __init__(
        self,
        app,
        title,
        *,
        html,
        js_api,
        width,
        height,
        min_size,
        background_color,
        hidden=False,
        resizable=True,
        on_top=False,
        **_options,
    ):
        self.app, self.title = app, title
        self.user, self.dll = app.user, app.dll
        self.hidden = hidden
        self.width, self.height, self.min_size = width, height, min_size
        self.topmost, self.resizable = on_top, resizable
        self.hwnd = self.view = self.icon = 0
        self._pending = {}
        self._loaded = threading.Event()
        self._creating = False
        self._fatal = False
        self._early = []
        self.tray_owner = None
        self.on_close = self.on_dpi = self.on_wake = None
        self.on_system = self.on_failure = self.on_activate = None
        self.background = _background(background_color)
        self.events = SimpleNamespace(
            **{
                name: _Event()
                for name in (
                    "before_show",
                    "shown",
                    "loaded",
                    "closed",
                    "moved",
                    "resized",
                )
            }
        )
        self.events.loaded.is_set = self._loaded.is_set
        self.is_tab = not resizable
        self.source = document(html, tab=self.is_tab).encode("utf-8")
        self.dispatcher = Dispatcher(
            js_api, tab=self.is_tab, reply=self._reply, drag=self._drag
        )

    @property
    def native(self):
        return self if self.hwnd else None

    @property
    def Handle(self):
        return SimpleNamespace(ToInt64=lambda: self.hwnd)

    @property
    def Visible(self):
        return bool(self.hwnd and self.user.IsWindowVisible(self.hwnd))

    def tray_window(self):
        if self.tray_owner is None:
            self.tray_owner = _TrayOwner(self.app)
        return self.tray_owner

    def realize(self):
        dpi = self.user.GetDpiForSystem() or 96
        width, height = self.width * dpi // 96, self.height * dpi // 96
        x, y = (
            (self.user.GetSystemMetrics(0) - width) // 2,
            (self.user.GetSystemMetrics(1) - height) // 2,
        )
        # WS_POPUP | WS_CLIPCHILDREN plus minimize/system menu for the main surface.
        style = 0x82000000 | (0 if self.is_tab else 0xA0000)
        ex = (0x80 if self.is_tab else 0x40000) | (8 if self.topmost else 0)
        self.hwnd = self.user.CreateWindowExW(
            ex,
            self.app._class,
            self.title,
            style,
            x,
            y,
            width,
            height,
            None,
            None,
            self.app._instance,
            None,
        )
        if not self.hwnd:
            raise c.WinError(c.get_last_error())
        self.app._forms[self.hwnd] = self
        self.events.before_show.fire()
        self._restore()

    def _restore(self):
        if self.view or not self.hwnd or self._creating:
            return
        self._creating = True
        try:
            view = self.dll.wv_create(
                self.hwnd,
                self.app.storage,
                self.source,
                len(self.source),
                self.app._callback,
                self.background,
            )
            if not view:
                raise WindowError("Could not create WebView2")
            if not self.hwnd:
                self.dll.wv_close(view)
                return
            self.view = view
            self.dispatcher.bind(view)
            self.dll.wv_resize(view)
            self.dll.wv_show(view, int(self.Visible))
            for owner, kind, token, data in self._early:
                if owner == self.view:
                    self.deliver(kind, token, data)
        finally:
            self._early.clear()
            self._creating = False

    def _release(self):
        self.dispatcher.bind(0)
        view, self.view = self.view, 0
        self._loaded.clear()
        for future in self._pending.values():
            future.set_exception(WindowError("Page closed"))
        self._pending.clear()
        if view:
            self.dll.wv_close(view)

    def park(self):
        def attempt():
            if self.Visible or self._creating or not self.view:
                return False
            self._release()
            return True

        return self.app.call(attempt)

    def restore(self):
        self.app.call(self._restore)

    def load_html(self, source):
        def reload():
            self._release()
            self.source = document(source, tab=self.is_tab).encode("utf-8")
            self._restore()

        self.app.call(reload)

    def _reply(self, view, data):
        raw = data.encode("utf-8")

        def send():
            if self.view == view:
                self.dll.wv_send(view, raw, len(raw))

        self.app._submit(send)

    def _drag(self):
        if not self.is_tab and self.Visible:
            self.user.ReleaseCapture()
            self.user.PostMessageW(self.hwnd, 0xA1, 2, 0)

    def deliver(self, kind, token, data):
        if kind == 1:
            self.dispatcher.accept(self.view, data)
        elif kind == 2:
            import json

            future = self._pending.pop(token, None)
            if future:
                try:
                    result = json.loads(data)
                except (ValueError, RecursionError):
                    result = None
                future.set_result(result)
        elif kind == 3:
            self._loaded.set()
            self._fatal = False
            self.events.loaded.fire()
        elif kind == 4 and not self._fatal and self.on_failure:
            self._fatal = True
            threading.Thread(
                target=self.on_failure, args=("WebView2",), daemon=True
            ).start()

    def evaluate_js(self, script):
        # This entry point belongs to trusted host code only. Page requests
        # cannot submit scripts or select another view.
        if not self.InvokeRequired:
            raise WindowError("Cannot block the WebView2 thread")
        if not self._loaded.wait(10):
            raise WindowError("Page is not ready")
        view = self.view
        token = next(self.app._next)
        future = Future()
        raw = script.encode("utf-8")

        def evaluate():
            if not view or self.view != view:
                raise WindowError("Page changed")
            self._pending[token] = future
            if not self.dll.wv_eval(view, token, raw, len(raw)):
                self._pending.pop(token, None)
                raise WindowError("Script could not be delivered")

        self.app.call(evaluate)
        try:
            return future.result(timeout=12)
        except TimeoutError:
            self.app._submit(lambda: self._pending.pop(token, None))
            raise WindowError("Script timed out") from None

    def set_icon(self, path):
        if not self.icon:
            self.icon = self.user.LoadImageW(None, str(path), 1, 0, 0, 0x50)
            if self.icon:
                for small in (0, 1):
                    self.user.SendMessageW(self.hwnd, 0x80, small, self.icon)

    def set_background(self, color):
        self.background = _background(color) if color is not None else 0
        if self.view and not self.dll.wv_color(self.view, self.background):
            raise WindowError("Background is unavailable")
        self.user.InvalidateRect(self.hwnd, None, True)

    def place(self, width, height, position=None):
        x, y = position or (0, 0)
        if not self.user.SetWindowPos(
            self.hwnd, None, x, y, width, height, 0x14 if position else 0x16
        ):
            raise c.WinError(c.get_last_error())

    def resize(self, width, height):
        def change():
            scale = self.user.GetDpiForWindow(self.hwnd) or 96
            self.place(width * scale // 96, height * scale // 96)

        self.app.call(change)

    def show(self):
        def display():
            self._restore()
            self.user.ShowWindow(self.hwnd, 9 if self.user.IsIconic(self.hwnd) else 5)
            self.user.SetForegroundWindow(self.hwnd)
            if self.view:
                self.dll.wv_show(self.view, 1)
                self.dll.wv_focus(self.view)

        self.app.call(display)

    def hide(self):
        self.app.call(lambda: self.user.ShowWindow(self.hwnd, 0))

    def minimize(self):
        self.app.call(lambda: self.user.ShowWindow(self.hwnd, 6))

    def create_file_dialog(self, kind, *, save_filename="", file_types=()):
        from spend_app.win32_dialogs import choose

        return self.app.call(lambda: choose(self.hwnd, kind, save_filename, file_types))

    def destroy(self):
        if self.hwnd:
            self.app.call(self.close)

    def close(self):
        if not self.hwnd:
            return
        if self.tray_owner is not None:
            self.tray_owner.close()
        self._release()
        self.user.DestroyWindow(self.hwnd)
        self.app._forms.pop(self.hwnd, None)
        self.hwnd = 0
        if self.icon:
            self.user.DestroyIcon(self.icon)
            self.icon = 0
        self.events.closed.fire()

    def message(self, msg, wp, lp):
        if msg == ACTIVATE and not self.is_tab:
            if self.on_activate:
                self.on_activate()
            return 0
        if msg == 0x10:  # WM_CLOSE, Alt+F4 and the taskbar
            if self.on_close:
                self.on_close()
            else:
                self.close()
            return 0
        if msg == 2:  # WM_DESTROY
            if not self.is_tab:
                self.user.PostQuitMessage(0)
            return 0
        if msg == 0x11:  # WM_QUERYENDSESSION
            return 1
        if msg == 0x16 and wp:  # WM_ENDSESSION
            self.close()
            return 0
        if msg == 0x24 and self.resizable:  # WM_GETMINMAXINFO
            points = (w.POINT * 5).from_address(lp)
            scale = self.user.GetDpiForWindow(self.hwnd) or 96
            points[3].x, points[3].y = (n * scale // 96 for n in self.min_size)
            return 0
        if msg == 0x2E0:  # WM_DPICHANGED
            rect = w.RECT.from_address(lp)
            self.place(
                rect.right - rect.left, rect.bottom - rect.top, (rect.left, rect.top)
            )
            if self.on_dpi:
                self.on_dpi()
            return 0
        if msg in (3, 5):  # WM_MOVE, WM_SIZE
            if self.view:
                self.dll.wv_resize(self.view)
                if msg == 5:
                    self.dll.wv_show(self.view, int(wp != 1 and self.Visible))
            (self.events.moved if msg == 3 else self.events.resized).fire()
        elif msg == 0x18 and self.view:  # WM_SHOWWINDOW, including tab restore
            self.dll.wv_show(self.view, int(bool(wp)))
        elif msg == 7 and self.view:
            self.dll.wv_focus(self.view)
        elif msg == 0x218 and wp in (7, 18) and self.on_wake:
            threading.Thread(target=self.on_wake, daemon=True).start()
        elif msg in (0x1A, 0x31A) and self.on_system:
            self.on_system()
        elif msg == 0x14:
            return 1
        return None


def _background(value):
    return 0xFF000000 | int(value.removeprefix("#"), 16)
