"""Tell the person when Microsoft Edge WebView2 is missing, before a window opens.

pywebview does not report a missing WebView2. It quietly uses the old Internet
Explorer engine instead, where this app's page cannot run.
"""

from __future__ import annotations

import ctypes
import logging
import sys

LOGGER = logging.getLogger("spend_app.webview2_runtime")

DOWNLOAD_URL = "https://developer.microsoft.com/en-us/microsoft-edge/webview2/"
# learn.microsoft.com/microsoft-edge/webview2/concepts/distribution: "Detect if a
# WebView2 Runtime is already installed". HKLM holds a per-machine install and
# HKCU a per-user one; both are readable without administrator rights.
CLIENTS_KEY = r"SOFTWARE\Microsoft\EdgeUpdate\Clients"
CLIENT_IDS = (
    "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",  # WebView2 Runtime
    "{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}",  # Edge Beta
    "{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}",  # Edge Dev
    "{65C35B14-6C1D-4122-AC46-7148CC9D6497}",  # Edge Canary
)
MINIMUM_MAJOR = 86  # what pywebview needs

TITLE = "myBurnRate"
HEADING = "myBurnRate needs Microsoft Edge WebView2"
MESSAGE = (
    "This free Windows component is missing or too old on this PC. "
    "Install it from Microsoft, then open myBurnRate again.\n\n"
    "You can also use the basic window now. It works without WebView2."
)
GET_WEBVIEW2 = 100
BASIC_WINDOW = 101
CANCELLED = 2


class WebView2Missing(RuntimeError):
    """The full window cannot open on this PC."""


def installed_version(registry=None) -> str | None:
    """The newest usable runtime in the registry, or None."""
    if registry is None:
        import winreg as registry
    # Edge's updater is a 32-bit program, so its machine-wide keys are in the
    # 32-bit view (WOW6432Node) on 64-bit Windows.
    access = registry.KEY_READ | registry.KEY_WOW64_32KEY
    for client in CLIENT_IDS:
        for hive in (registry.HKEY_LOCAL_MACHINE, registry.HKEY_CURRENT_USER):
            try:
                with registry.OpenKey(hive, rf"{CLIENTS_KEY}\{client}", 0, access) as key:
                    version = str(registry.QueryValueEx(key, "pv")[0] or "")
            except OSError:
                continue
            major = version.split(".")[0]
            if major.isdecimal() and int(major) >= MINIMUM_MAJOR:
                return version
    return None


def available() -> bool:
    """True when pywebview will draw the window with WebView2."""
    if sys.platform != "win32":
        return True
    if installed_version() is None:
        return False
    try:
        # start() loads this module anyway. Its choice is final, so ask it too.
        from webview.platforms import winforms
    except Exception:
        return True  # start() reports its own failure
    return getattr(winforms, "renderer", None) != "mshtml"


def _task_dialog() -> int:
    """Show the message with named buttons. Raises when Windows cannot."""

    class Button(ctypes.Structure):
        _pack_ = 1
        _fields_ = [("id", ctypes.c_int), ("text", ctypes.c_wchar_p)]

    class Config(ctypes.Structure):
        _pack_ = 1
        _fields_ = [
            ("cbSize", ctypes.c_uint),
            ("hwndParent", ctypes.c_void_p),
            ("hInstance", ctypes.c_void_p),
            ("dwFlags", ctypes.c_uint),
            ("dwCommonButtons", ctypes.c_uint),
            ("pszWindowTitle", ctypes.c_wchar_p),
            ("pszMainIcon", ctypes.c_void_p),
            ("pszMainInstruction", ctypes.c_wchar_p),
            ("pszContent", ctypes.c_wchar_p),
            ("cButtons", ctypes.c_uint),
            ("pButtons", ctypes.POINTER(Button)),
            ("nDefaultButton", ctypes.c_int),
            ("cRadioButtons", ctypes.c_uint),
            ("pRadioButtons", ctypes.c_void_p),
            ("nDefaultRadioButton", ctypes.c_int),
            ("pszVerificationText", ctypes.c_wchar_p),
            ("pszExpandedInformation", ctypes.c_wchar_p),
            ("pszExpandedControlText", ctypes.c_wchar_p),
            ("pszCollapsedControlText", ctypes.c_wchar_p),
            ("hFooterIcon", ctypes.c_void_p),
            ("pszFooter", ctypes.c_wchar_p),
            ("pfCallback", ctypes.c_void_p),
            ("lpCallbackData", ctypes.c_void_p),
            ("cxWidth", ctypes.c_uint),
        ]

    show = ctypes.WinDLL("comctl32").TaskDialogIndirect
    show.argtypes = [ctypes.POINTER(Config), ctypes.POINTER(ctypes.c_int), ctypes.c_void_p, ctypes.c_void_p]
    show.restype = ctypes.c_long
    buttons = (Button * 2)(
        Button(GET_WEBVIEW2, "Get WebView2"), Button(BASIC_WINDOW, "Open the basic window")
    )
    config = Config(
        cbSize=ctypes.sizeof(Config),
        dwFlags=0x8,  # TDF_ALLOW_DIALOG_CANCELLATION: Esc and the close button work
        pszWindowTitle=TITLE,
        pszMainIcon=0xFFFF,  # TD_WARNING_ICON
        pszMainInstruction=HEADING,
        pszContent=MESSAGE,
        cButtons=2,
        pButtons=buttons,
        nDefaultButton=GET_WEBVIEW2,
        pszFooter=f"Download page: {DOWNLOAD_URL}",
        cxWidth=260,  # wide enough to show the whole address
    )
    pressed = ctypes.c_int(0)
    if show(ctypes.byref(config), ctypes.byref(pressed), None, None) != 0:
        raise OSError("TaskDialogIndirect failed")
    return pressed.value


def _message_box(text: str, flags: int) -> int:
    return ctypes.windll.user32.MessageBoxW(None, text, TITLE, flags)


def ask() -> int:
    """Show the message and return the button that was pressed."""
    try:
        return _task_dialog()
    except (OSError, AttributeError):
        # python.exe can lack the newer Windows dialog. Yes and No have fixed names there.
        LOGGER.debug("Task dialog unavailable", exc_info=True)
    pressed = _message_box(
        f"{HEADING}\n\n{MESSAGE}\n\nYes: open Microsoft's download page.\nNo: open the basic window.",
        0x10033,  # MB_SETFOREGROUND | MB_ICONWARNING | MB_YESNOCANCEL
    )
    return {6: GET_WEBVIEW2, 7: BASIC_WINDOW}.get(pressed, CANCELLED)


def offer_basic_window() -> bool:
    """Explain what is missing. True when the person wants the basic window."""
    choice = ask()
    if choice == GET_WEBVIEW2:
        from spend_app.wealthfront.theme import open_in_browser

        if not open_in_browser(DOWNLOAD_URL):
            _message_box(f"Your browser did not open. Go to:\n\n{DOWNLOAD_URL}", 0x10040)
    return choice == BASIC_WINDOW
