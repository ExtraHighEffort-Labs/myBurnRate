"""Notification-area icon for the native window, using Win32 directly.

The native form owns the window, its ``WndProc`` and the message loop. This
module adds no window and no thread: the form passes each message to
``TrayController.handle_message`` first and stops when that returns a number.
``create`` and ``handle_message`` must run on the UI thread. Every other method
is safe from any thread.

The icon uses version 4 of the shell's notification protocol, which reports
mouse, keyboard and assistive-technology activation in the same way.
"""

from __future__ import annotations

import ctypes
import logging
import sys
import time
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path
from types import SimpleNamespace

LOGGER = logging.getLogger(__name__)

BALLOON_TIMEOUT_MS = 10_000
# UTF-16 units, without the closing NUL.
TOOLTIP_LIMIT = 63
TITLE_LIMIT = 63
MESSAGE_LIMIT = 255

WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CONTEXTMENU = 0x007B
WM_GETICON = 0x007F
WM_TIMER = 0x0113
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_USER = 0x0400
WM_APP = 0x8000
TRAY_MESSAGE = WM_APP + 0x45

NIN_SELECT = WM_USER + 0
NIN_KEYSELECT = WM_USER + 1
NIN_BALLOONUSERCLICK = WM_USER + 5

NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIM_SETFOCUS = 3
NIM_SETVERSION = 4
NIF_MESSAGE = 0x01
NIF_ICON = 0x02
NIF_TIP = 0x04
NIF_INFO = 0x10
NIF_SHOWTIP = 0x80  # version 4 hides the ordinary tooltip without it
NIIF_WARNING = 2
NIIF_ERROR = 3
NOTIFYICON_VERSION_4 = 4

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
IDI_APPLICATION = 32512
SM_MENUDROPALIGNMENT = 40
SM_CXSMICON = 49
SM_CYSMICON = 50

MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
TPM_RIGHTBUTTON = 0x0002
TPM_RIGHTALIGN = 0x0008
TPM_BOTTOMALIGN = 0x0020
TPM_NONOTIFY = 0x0080
TPM_RETURNCMD = 0x0100
VK_ESCAPE = 0x1B

ICON_ID = 1
RETRY_TIMER_ID = 0xB245
RETRY_INTERVAL_MS = 2_000
RETRY_LIMIT = 30
# The shell reports one Enter press as two NIN_KEYSELECT messages.
KEY_REPEAT_SECONDS = 0.4

# The first entry is the default one (bold). None is a separator.
MENU_ITEMS: tuple[tuple[str, str] | None, ...] = (
    ("&Open myBurnRate", "show"),
    ("Show &tab", "tab"),
    ("&Refresh now", "refresh"),
    ("&Settings", "settings"),
    None,
    ("&Quit", "quit"),
)


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", wintypes.DWORD * 4),
        ("hBalloonIcon", wintypes.HICON),
    ]


_PROTOTYPES = {
    "shell32": {
        "Shell_NotifyIconW": (
            wintypes.BOOL,
            [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)],
        ),
    },
    "user32": {
        "RegisterWindowMessageW": (wintypes.UINT, [wintypes.LPCWSTR]),
        "GetSystemMetrics": (ctypes.c_int, [ctypes.c_int]),
        "LoadImageW": (
            wintypes.HANDLE,
            [
                wintypes.HINSTANCE,
                wintypes.LPCWSTR,
                wintypes.UINT,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.UINT,
            ],
        ),
        # The name is an integer resource here, not a string.
        "LoadIconW": (wintypes.HICON, [wintypes.HINSTANCE, ctypes.c_void_p]),
        "DestroyIcon": (wintypes.BOOL, [wintypes.HICON]),
        "SendMessageW": (
            ctypes.c_ssize_t,
            [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t],
        ),
        "PostMessageW": (
            wintypes.BOOL,
            [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t],
        ),
        "SetTimer": (
            ctypes.c_size_t,
            [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p],
        ),
        "KillTimer": (wintypes.BOOL, [wintypes.HWND, ctypes.c_size_t]),
        "GetCursorPos": (wintypes.BOOL, [ctypes.POINTER(wintypes.POINT)]),
        "GetKeyState": (ctypes.c_short, [ctypes.c_int]),
        "SetForegroundWindow": (wintypes.BOOL, [wintypes.HWND]),
        "CreatePopupMenu": (wintypes.HMENU, []),
        "AppendMenuW": (
            wintypes.BOOL,
            [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR],
        ),
        "SetMenuDefaultItem": (
            wintypes.BOOL,
            [wintypes.HMENU, wintypes.UINT, wintypes.UINT],
        ),
        "TrackPopupMenuEx": (
            ctypes.c_int,
            [
                wintypes.HMENU,
                wintypes.UINT,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.HWND,
                ctypes.c_void_p,
            ],
        ),
        "EndMenu": (wintypes.BOOL, []),
        "DestroyMenu": (wintypes.BOOL, [wintypes.HMENU]),
    },
}


def _load_api():
    """Bind private DLL handles, or return ``None`` when this is not Windows."""
    if sys.platform != "win32":
        return None
    api = SimpleNamespace()
    for library, functions in _PROTOTYPES.items():
        dll = ctypes.WinDLL(library)
        for name, (result, arguments) in functions.items():
            function = getattr(dll, name)
            function.restype = result
            function.argtypes = arguments
            setattr(api, name, function)
    return api


def _clip(text: str, limit: int) -> str:
    """Shorten to ``limit`` UTF-16 units, never splitting a character."""
    text = str(text or "").replace("\0", "")
    raw = text.encode("utf-16-le", "surrogatepass")
    if len(raw) // 2 <= limit:
        return text
    return raw[: (limit - 1) * 2].decode("utf-16-le", "ignore").rstrip() + "…"


def _signed_word(value: int) -> int:
    value &= 0xFFFF
    return value - 0x10000 if value & 0x8000 else value


def _dispatch(native, work: Callable[[], None]) -> bool:
    """Run ``work`` on the form's UI thread without blocking the caller.

    Returns whether it ran here or was queued. An error in ``work`` is logged
    and still counts as run.
    """

    def guarded() -> None:
        try:
            work()
        except Exception:
            LOGGER.debug("Tray update failed", exc_info=True)

    try:
        if native is None or native.IsDisposed or not native.IsHandleCreated:
            return False
        if native.InvokeRequired:
            return bool(native.invoke_async(guarded))
    except Exception:
        LOGGER.debug("Tray UI-thread call skipped", exc_info=True)
        return False
    guarded()
    return True


class TrayController:
    def __init__(
        self,
        native,
        icon_path: Path | None,
        *,
        on_toggle: Callable[[], None],
        on_show: Callable[[], None],
        on_refresh: Callable[[], None],
        on_settings: Callable[[], None],
        on_quit: Callable[[], None],
        on_tab: Callable[[], None] | None = None,
        tooltip: str = "myBurnRate",
    ) -> None:
        self._native = native
        self._icon_path = icon_path
        self._handlers = {
            "toggle": on_toggle,
            "show": on_show,
            "tab": on_tab or on_show,
            "refresh": on_refresh,
            "settings": on_settings,
            "quit": on_quit,
        }
        self._tooltip = _clip(tooltip, TOOLTIP_LIMIT)
        self._shown_tooltip: str | None = None
        self._api = None
        self._hwnd = 0  # non-zero from create() until the icon is released
        self._icon = 0
        self._owns_icon = False
        self._taskbar_created = 0
        self._installed = False
        self._version4 = False
        self._retries = 0
        self._disposed = False
        self._menu_open = False
        self._double_click = False
        self._right_click = False
        self._key_handled: float | None = None
        self._balloon_click: Callable[[], None] | None = None

    @property
    def available(self) -> bool:
        """Whether the shell has accepted the icon."""
        return self._installed and not self._disposed

    # -- icon lifetime ------------------------------------------------------

    def create(self) -> bool:
        """Add the icon. Call on the UI thread.

        Returns ``True`` when the icon exists, or when the taskbar is not ready
        yet and the icon will be added once it is. ``available`` tells which.
        """
        if self._disposed or self._hwnd:
            return self.available
        try:
            api = _load_api()
            hwnd = int(getattr(self._native, "hwnd", 0) or 0)
            if api is None or not hwnd:
                return False
            self._api, self._hwnd = api, hwnd
            # Registered first: Explorer may restart while the icon is added.
            self._taskbar_created = api.RegisterWindowMessageW("TaskbarCreated")
            self._load_icon()
            if self._icon and (self._install() or self._start_retry()):
                return True
            LOGGER.warning("Could not create the notification-area icon")
        except Exception:
            LOGGER.warning("Could not create the notification-area icon", exc_info=True)
        self._release()
        return False

    def _load_icon(self) -> None:
        api = self._api
        if self._icon_path is not None and self._icon_path.is_file():
            self._icon = (
                api.LoadImageW(
                    None,
                    str(self._icon_path),
                    IMAGE_ICON,
                    api.GetSystemMetrics(SM_CXSMICON),
                    api.GetSystemMetrics(SM_CYSMICON),
                    LR_LOADFROMFILE,
                )
                or 0
            )
            self._owns_icon = bool(self._icon)
        if not self._icon:
            # The window's own icon: small, small from the system, then large.
            for kind in (0, 2, 1):
                self._icon = api.SendMessageW(self._hwnd, WM_GETICON, kind, 0)
                if self._icon:
                    return
            self._icon = api.LoadIconW(None, IDI_APPLICATION) or 0

    def _data(self, flags: int = 0) -> NOTIFYICONDATAW:
        data = NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        data.hWnd = self._hwnd
        data.uID = ICON_ID
        data.uFlags = flags
        return data

    def _send(self, message: int, data: NOTIFYICONDATAW) -> bool:
        return bool(self._api.Shell_NotifyIconW(message, ctypes.byref(data)))

    def _install(self) -> bool:
        tooltip = self._tooltip
        data = self._data(NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP)
        data.uCallbackMessage = TRAY_MESSAGE
        data.hIcon = self._icon
        data.szTip = tooltip
        # A busy shell can add the icon and still report a timeout, and it
        # announces the taskbar again after a display change. In both cases the
        # icon already exists and only an update succeeds.
        self._installed = self._send(NIM_ADD, data) or self._send(NIM_MODIFY, data)
        if self._installed:
            self._shown_tooltip = tooltip
            data.uTimeoutOrVersion = NOTIFYICON_VERSION_4
            self._version4 = self._send(NIM_SETVERSION, data)
        return self._installed

    def _start_retry(self) -> bool:
        self._retries = RETRY_LIMIT
        return bool(
            self._api.SetTimer(self._hwnd, RETRY_TIMER_ID, RETRY_INTERVAL_MS, None)
        )

    def _on_retry(self) -> None:
        self._retries -= 1
        if self._installed or self._install() or self._retries <= 0:
            self._api.KillTimer(self._hwnd, RETRY_TIMER_ID)
            if not self._installed:
                LOGGER.warning("The taskbar did not accept the notification-area icon")

    def _on_taskbar_created(self) -> None:
        self._double_click = self._right_click = False
        if not self._install():
            self._start_retry()

    def dispose(self) -> None:
        """Remove the icon from the notification area. Idempotent."""
        if self._disposed:
            return
        self._disposed = True
        if not _dispatch(self._native, self._release):
            self._release()

    def _release(self) -> None:
        api, hwnd = self._api, self._hwnd
        icon, installed = self._icon, self._installed
        owns_icon, menu_open = self._owns_icon, self._menu_open
        self._hwnd = self._icon = 0
        self._owns_icon = self._installed = False
        self._balloon_click = None
        if api is None or not hwnd:
            return

        def remove() -> None:
            data = NOTIFYICONDATAW()
            data.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            data.hWnd = hwnd
            data.uID = ICON_ID
            # Also when not installed: a timed-out add may have worked.
            removed = api.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(data))
            if installed and removed:
                LOGGER.info("Notification-area icon removed")

        steps = [remove, lambda: api.KillTimer(hwnd, RETRY_TIMER_ID)]
        if menu_open:
            steps.append(api.EndMenu)  # its opener destroys the menu
        if owns_icon:
            steps.append(lambda: api.DestroyIcon(icon))
        for step in steps:
            try:
                step()
            except Exception:
                LOGGER.debug("Tray resource release skipped", exc_info=True)

    # -- messages -----------------------------------------------------------

    def handle_message(self, msg: int, wp: int, lp: int) -> int | None:
        """Handle one window message on the UI thread.

        Returns the message result, or ``None`` when the form should carry on
        with it. Never raises.
        """
        if msg == WM_DESTROY:
            # Last chance while the window exists. A queued dispose may not run
            # before the message loop ends.
            self._disposed = True
            self._release()
            return None
        if self._disposed or not self._hwnd:
            return None
        try:
            if msg == TRAY_MESSAGE:
                self._on_tray_message(wp, lp)
                return 0
            if msg == WM_TIMER and wp == RETRY_TIMER_ID:
                self._on_retry()
                return 0
            if self._taskbar_created and msg == self._taskbar_created:
                self._on_taskbar_created()
                return 0
        except Exception:
            LOGGER.debug("Tray message failed", exc_info=True)
            return 0
        return None

    def _on_tray_message(self, wp: int, lp: int) -> None:
        if self._version4:
            event, icon_id = lp & 0xFFFF, (lp >> 16) & 0xFFFF
        else:
            event, icon_id = lp & 0xFFFFFFFF, wp
        if icon_id != ICON_ID:
            return

        if event == WM_LBUTTONDOWN:
            self._double_click = False
        elif event == WM_LBUTTONDBLCLK:
            # The first click already toggled. The second must not undo it.
            self._double_click = True
        elif event == NIN_BALLOONUSERCLICK:
            self._on_balloon_clicked()
        elif event == (NIN_SELECT if self._version4 else WM_LBUTTONUP):
            if self._double_click:
                self._double_click = False
            else:
                self._fire("toggle")
        elif event == WM_RBUTTONUP:
            if self._version4:
                self._right_click = True  # WM_CONTEXTMENU follows
            else:
                self._show_menu(self._cursor() or (0, 0))
        elif self._version4 and event == NIN_KEYSELECT:
            self._on_key_select()
        elif self._version4 and event == WM_CONTEXTMENU:
            # The keyboard has no pointer position, so the shell sends the
            # icon's. For the mouse, the cursor is right on every display scale.
            anchor = (_signed_word(wp), _signed_word(wp >> 16))
            position = self._cursor() if self._right_click else None
            self._right_click = False
            self._show_menu(position or anchor)

    def _on_key_select(self) -> None:
        last = self._key_handled
        if last is None or time.monotonic() - last >= KEY_REPEAT_SECONDS:
            self._fire("toggle")
        # Measured from the end, so a slow toggle still absorbs the repeat.
        self._key_handled = time.monotonic()

    def _cursor(self) -> tuple[int, int] | None:
        point = wintypes.POINT()
        if not self._api.GetCursorPos(ctypes.byref(point)):
            return None
        return point.x, point.y

    def _show_menu(self, position: tuple[int, int]) -> None:
        if self._menu_open:
            return
        api, hwnd = self._api, self._hwnd
        menu = api.CreatePopupMenu()
        if not menu:
            LOGGER.debug("Could not create the tray menu")
            return
        try:
            for command, item in enumerate(MENU_ITEMS, start=1):
                if item is None:
                    api.AppendMenuW(menu, MF_SEPARATOR, 0, None)
                else:
                    api.AppendMenuW(menu, MF_STRING, command, item[0])
            api.SetMenuDefaultItem(menu, 1, 0)
            flags = TPM_RETURNCMD | TPM_NONOTIFY | TPM_RIGHTBUTTON | TPM_BOTTOMALIGN
            if api.GetSystemMetrics(SM_MENUDROPALIGNMENT):
                flags |= TPM_RIGHTALIGN
            # Without this the menu ignores the keyboard and stays open when
            # the user clicks somewhere else.
            api.SetForegroundWindow(hwnd)
            self._menu_open = True
            # Runs a nested message loop: the form keeps receiving messages and
            # may dispose this object before the call returns.
            chosen = api.TrackPopupMenuEx(menu, flags, *position, hwnd, None)
        finally:
            self._menu_open = False
            api.DestroyMenu(menu)
        if self._disposed or not self._hwnd:
            return
        api.PostMessageW(hwnd, WM_NULL, 0, 0)  # lets the next menu open at once
        item = MENU_ITEMS[chosen - 1] if 0 < chosen <= len(MENU_ITEMS) else None
        if item is not None:
            self._fire(item[1])
        elif api.GetKeyState(VK_ESCAPE) < 0:
            # Give keyboard users their place back. Not after a click elsewhere,
            # which would take the focus from the window just clicked.
            self._send(NIM_SETFOCUS, self._data())

    def _fire(self, name: str) -> None:
        try:
            self._handlers[name]()
        except Exception:
            LOGGER.debug("Tray action %s failed", name, exc_info=True)

    def _on_balloon_clicked(self) -> None:
        action = self._balloon_click or self._handlers["show"]
        try:
            action()
        except Exception:
            LOGGER.debug("Balloon action failed", exc_info=True)

    # -- updates ------------------------------------------------------------

    def set_tooltip(self, text: str) -> None:
        self._tooltip = _clip(text, TOOLTIP_LIMIT)

        def apply() -> None:
            tooltip = self._tooltip
            if not self.available or tooltip == self._shown_tooltip:
                return
            data = self._data(NIF_TIP | NIF_SHOWTIP)
            data.szTip = tooltip
            if self._send(NIM_MODIFY, data):
                self._shown_tooltip = tooltip

        _dispatch(self._native, apply)

    def notify(
        self,
        title: str,
        message: str,
        *,
        critical: bool = False,
        on_click: Callable[[], None] | None = None,
    ) -> None:
        """Show a balloon; clicking it runs ``on_click`` (default: show the window)."""

        def show() -> None:
            if not self.available:
                return
            self._balloon_click = on_click
            data = self._data(NIF_INFO | NIF_SHOWTIP)
            data.szInfoTitle = _clip(title, TITLE_LIMIT) or "myBurnRate"
            data.szInfo = _clip(message, MESSAGE_LIMIT) or " "
            data.dwInfoFlags = NIIF_ERROR if critical else NIIF_WARNING
            data.uTimeoutOrVersion = BALLOON_TIMEOUT_MS
            if not self._send(NIM_MODIFY, data):
                LOGGER.debug("The shell did not accept the notification")

        _dispatch(self._native, show)
