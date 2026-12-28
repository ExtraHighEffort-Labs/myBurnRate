"""The Win32 tray against a fake API. No icon, menu or window is ever real."""

import ctypes
import sys
from types import SimpleNamespace

import pytest

from spend_app import win32_tray as wt

HWND = 0x1234
TASKBAR_CREATED = 0xC0DE
ACTIONS = ("toggle", "show", "refresh", "settings", "quit", "tab")


class FakeApi:
    def __init__(self):
        self.calls = []
        self.shell = []
        self.refused = set()  # Shell_NotifyIconW messages that fail
        self.window_icon = 0
        self.file_icon = 77
        self.cursor = (640, 480)
        self.choice = 0
        self.escape = False
        self.right_handed = False
        self.while_open = None
        self.timer_works = True
        self.menu_items = []

    def named(self, name):
        return [args for called, args in self.calls if called == name]

    def sent(self, message):
        return [data for sent, data in self.shell if sent == message]

    def Shell_NotifyIconW(self, message, reference):
        data = reference._obj
        fields = {
            name: getattr(data, name)
            for name in (
                "cbSize",
                "hWnd",
                "uID",
                "uFlags",
                "uCallbackMessage",
                "hIcon",
                "szTip",
                "szInfo",
                "szInfoTitle",
                "dwInfoFlags",
                "uTimeoutOrVersion",
            )
        }
        self.shell.append((message, SimpleNamespace(**fields)))
        return int(message not in self.refused)

    def RegisterWindowMessageW(self, name):
        assert name == "TaskbarCreated"
        return TASKBAR_CREATED

    def GetSystemMetrics(self, index):
        if index == wt.SM_MENUDROPALIGNMENT:
            return int(self.right_handed)
        return 16

    def LoadImageW(self, *args):
        self.calls.append(("LoadImageW", args))
        return self.file_icon

    def LoadIconW(self, instance, name):
        self.calls.append(("LoadIconW", (instance, name)))
        return 99

    def SendMessageW(self, hwnd, message, wp, lp):
        assert message == wt.WM_GETICON
        return self.window_icon

    def GetCursorPos(self, reference):
        if self.cursor is None:
            return 0
        reference._obj.x, reference._obj.y = self.cursor
        return 1

    def GetKeyState(self, key):
        return -127 if key == wt.VK_ESCAPE and self.escape else 0

    def SetTimer(self, *args):
        self.calls.append(("SetTimer", args))
        return int(self.timer_works)

    def CreatePopupMenu(self):
        self.menu_items = []
        return 500

    def AppendMenuW(self, menu, flags, command, text):
        self.menu_items.append((flags, command, text))
        return 1

    def TrackPopupMenuEx(self, *args):
        self.calls.append(("TrackPopupMenuEx", args))
        if self.while_open:
            self.while_open()
        return self.choice

    def __getattr__(self, name):
        if name not in wt._PROTOTYPES["user32"]:
            raise AttributeError(name)

        def record(*args):
            self.calls.append((name, args))
            return 1

        return record


class Form:
    """The documented surface of the native form, with a manual UI queue."""

    def __init__(self):
        self.hwnd = HWND
        self.IsDisposed = False
        self.IsHandleCreated = True
        self.InvokeRequired = False
        self.accepts = True
        self.queue = []

    def invoke_async(self, work):
        if self.accepts:
            self.queue.append(work)
        return self.accepts

    def drain(self):
        while self.queue:
            self.queue.pop(0)()


@pytest.fixture
def api(monkeypatch):
    fake = FakeApi()
    monkeypatch.setattr(wt, "_load_api", lambda: fake)
    return fake


@pytest.fixture
def icon_file(tmp_path):
    path = tmp_path / "northwind.ico"
    path.write_bytes(b"synthetic")
    return path


def build(form, icon_path=None, *, create=True, **overrides):
    fired = []
    handlers = {f"on_{name}": lambda name=name: fired.append(name) for name in ACTIONS}
    handlers.update(overrides)
    tray = wt.TrayController(form, icon_path, **handlers)
    if create:
        assert tray.create()
    return tray, fired


def event(tray, code, *, x=0, y=0):
    """Deliver one version 4 callback."""
    wp = (x & 0xFFFF) | ((y & 0xFFFF) << 16)
    return tray.handle_message(wt.TRAY_MESSAGE, wp, (wt.ICON_ID << 16) | code)


# ---- creation and the icon -------------------------------------------------


def test_create_adds_a_version_4_icon_with_a_tooltip(api, icon_file):
    tray, _ = build(Form(), icon_file, tooltip="myBurnRate · Sample data")
    assert tray.available
    assert [message for message, _ in api.shell] == [wt.NIM_ADD, wt.NIM_SETVERSION]
    added = api.sent(wt.NIM_ADD)[0]
    assert added.cbSize == ctypes.sizeof(wt.NOTIFYICONDATAW)
    assert (added.hWnd, added.uID, added.hIcon) == (HWND, wt.ICON_ID, 77)
    assert added.uCallbackMessage == 0x8045
    assert added.uFlags == wt.NIF_MESSAGE | wt.NIF_ICON | wt.NIF_TIP | wt.NIF_SHOWTIP
    assert added.szTip == "myBurnRate · Sample data"
    assert api.sent(wt.NIM_SETVERSION)[0].uTimeoutOrVersion == 4
    assert api.named("LoadImageW")[0][3:] == (16, 16, wt.LR_LOADFROMFILE)
    assert tray.create() and len(api.sent(wt.NIM_ADD)) == 1


@pytest.mark.parametrize(("window_icon", "expected"), [(55, 55), (0, 99)])
def test_a_missing_file_uses_the_window_icon_then_the_system_one(
    api, tmp_path, window_icon, expected
):
    api.window_icon = window_icon
    tray, _ = build(Form(), tmp_path / "absent.ico")
    assert api.sent(wt.NIM_ADD)[0].hIcon == expected
    tray.dispose()
    assert not api.named("DestroyIcon")  # borrowed, not ours


def test_an_unreadable_icon_file_falls_back(api, icon_file):
    api.file_icon = None
    build(Form(), icon_file)
    assert api.sent(wt.NIM_ADD)[0].hIcon == 99


def test_create_without_windows_or_a_window_does_nothing(api, monkeypatch):
    form = Form()
    form.hwnd = 0
    tray, _ = build(form, create=False)
    assert not tray.create() and not tray.available
    assert not wt.TrayController(
        None, None, **{f"on_{n}": print for n in ACTIONS}
    ).create()
    monkeypatch.setattr(wt, "_load_api", lambda: None)
    tray, _ = build(Form(), create=False)
    assert not tray.create() and api.shell == []


def test_an_error_while_creating_releases_the_icon(api, icon_file, monkeypatch):
    def fail(*_args):
        raise OSError("synthetic")

    tray, _ = build(Form(), icon_file, create=False)
    monkeypatch.setattr(tray, "_install", fail)
    assert not tray.create() and not tray.available
    assert api.named("DestroyIcon") == [(77,)]


def test_an_icon_that_already_exists_is_updated(api):
    api.refused = {wt.NIM_ADD}
    tray, _ = build(Form())
    assert tray.available and len(api.sent(wt.NIM_MODIFY)) == 1
    assert not api.named("SetTimer")


# ---- a late or restarted taskbar -------------------------------------------


def test_a_late_taskbar_is_retried_and_not_called_available(api):
    api.refused = {wt.NIM_ADD, wt.NIM_MODIFY}
    tray, _ = build(Form())
    assert not tray.available
    assert api.named("SetTimer") == [
        (HWND, wt.RETRY_TIMER_ID, wt.RETRY_INTERVAL_MS, None)
    ]
    assert tray.handle_message(wt.WM_TIMER, wt.RETRY_TIMER_ID, 0) == 0
    assert not tray.available and not api.named("KillTimer")
    api.refused = set()
    tray.handle_message(wt.WM_TIMER, wt.RETRY_TIMER_ID, 0)
    assert tray.available and api.named("KillTimer") == [(HWND, wt.RETRY_TIMER_ID)]


def test_retries_are_bounded(api):
    api.refused = {wt.NIM_ADD, wt.NIM_MODIFY}
    tray, _ = build(Form())
    for _ in range(wt.RETRY_LIMIT):
        assert not api.named("KillTimer")
        tray.handle_message(wt.WM_TIMER, wt.RETRY_TIMER_ID, 0)
    assert len(api.named("KillTimer")) == 1 and not tray.available


def test_create_fails_when_neither_icon_nor_timer_works(api):
    api.refused = {wt.NIM_ADD, wt.NIM_MODIFY}
    api.timer_works = False
    tray, _ = build(Form(), create=False)
    assert not tray.create() and not tray.available


def test_an_explorer_restart_adds_the_icon_again_with_the_latest_tooltip(
    api, icon_file
):
    tray, fired = build(Form(), icon_file)
    tray.notify("Northwind", "Nearly used up")
    tray.set_tooltip("myBurnRate · 42%")
    api.shell.clear()
    assert tray.handle_message(TASKBAR_CREATED, 0, 0) == 0
    assert [message for message, _ in api.shell] == [wt.NIM_ADD, wt.NIM_SETVERSION]
    again = api.sent(wt.NIM_ADD)[0]
    assert (again.szTip, again.hIcon) == ("myBurnRate · 42%", 77)
    assert not again.uFlags & wt.NIF_INFO  # the old balloon does not return
    event(tray, wt.NIN_SELECT)
    assert fired == ["toggle"]


def test_a_restart_that_is_refused_starts_the_retries_again(api):
    tray, _ = build(Form())
    api.refused = {wt.NIM_ADD, wt.NIM_MODIFY}
    tray.handle_message(TASKBAR_CREATED, 0, 0)
    assert not tray.available and len(api.named("SetTimer")) == 1


# ---- mouse and keyboard ----------------------------------------------------


def test_one_click_toggles_once(api):
    tray, fired = build(Form())
    for code in (wt.WM_LBUTTONDOWN, wt.WM_LBUTTONUP, wt.NIN_SELECT):
        assert event(tray, code) == 0
    assert fired == ["toggle"]


@pytest.mark.parametrize("second_select", [True, False])
def test_a_double_click_toggles_once_and_the_next_click_works(api, second_select):
    tray, fired = build(Form())
    codes = [
        wt.WM_LBUTTONDOWN,
        wt.WM_LBUTTONUP,
        wt.NIN_SELECT,
        wt.WM_LBUTTONDBLCLK,
        wt.WM_LBUTTONUP,
    ]
    for code in codes + [wt.NIN_SELECT] * second_select:
        event(tray, code)
    assert fired == ["toggle"]
    event(tray, wt.WM_LBUTTONDOWN)
    event(tray, wt.NIN_SELECT)
    assert fired == ["toggle"] * 2


def test_enter_is_reported_twice_but_toggles_once(api, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(wt, "time", SimpleNamespace(monotonic=lambda: now[0]))
    fired = []

    def slow_toggle():
        fired.append("toggle")
        now[0] += 5  # longer than the repeat window

    tray, _ = build(Form(), on_toggle=slow_toggle)
    event(tray, wt.NIN_KEYSELECT)
    event(tray, wt.NIN_KEYSELECT)
    assert fired == ["toggle"]
    now[0] += 1
    event(tray, wt.NIN_KEYSELECT)
    assert fired == ["toggle"] * 2


def test_the_old_protocol_still_works(api):
    api.refused = {wt.NIM_SETVERSION}
    tray, fired = build(Form())
    api.choice = 4
    for code in (
        wt.WM_LBUTTONDOWN,
        wt.WM_LBUTTONUP,
        wt.WM_RBUTTONUP,
        wt.NIN_BALLOONUSERCLICK,
    ):
        assert tray.handle_message(wt.TRAY_MESSAGE, wt.ICON_ID, code) == 0
    assert fired == ["toggle", "settings", "show"]
    assert api.named("TrackPopupMenuEx")[0][2:4] == (640, 480)


def test_another_icon_and_other_messages_are_ignored(api):
    tray, fired = build(Form())
    tray.handle_message(wt.TRAY_MESSAGE, 0, (2 << 16) | wt.NIN_SELECT)
    assert fired == []
    for message, wp in (
        (0x0005, 0),
        (wt.WM_TIMER, 1),
        (wt.WM_APP + 1, 0),
        (wt.WM_CONTEXTMENU, 0),
    ):
        assert tray.handle_message(message, wp, 0) is None


def test_messages_before_create_are_left_to_the_form(api):
    tray, fired = build(Form(), create=False)
    assert event(tray, wt.NIN_SELECT) is None
    assert tray.handle_message(0, 0, 0) is None and fired == []


# ---- the menu --------------------------------------------------------------


@pytest.mark.parametrize(
    ("choice", "action"),
    [(1, "show"), (2, "tab"), (3, "refresh"), (4, "settings"), (6, "quit")],
)
def test_each_menu_entry_runs_its_action(api, choice, action):
    tray, fired = build(Form())
    api.choice = choice
    event(tray, wt.WM_CONTEXTMENU)
    assert fired == [action]
    assert api.named("DestroyMenu") == [(500,)]


def test_menu_entries_default_and_order(api):
    tray, _ = build(Form())
    event(tray, wt.WM_CONTEXTMENU)
    labels = [text and text.replace("&", "") for _, _, text in api.menu_items]
    assert labels == [
        "Open myBurnRate",
        "Show tab",
        "Refresh now",
        "Settings",
        None,
        "Quit",
    ]
    assert api.menu_items[4][0] == wt.MF_SEPARATOR
    keys = [text[text.index("&") + 1].lower() for _, _, text in api.menu_items if text]
    assert len(set(keys)) == len(keys)
    assert api.named("SetMenuDefaultItem") == [(500, 1, 0)]
    order = [name for name, _ in api.calls]
    assert (
        order.index("SetForegroundWindow")
        < order.index("TrackPopupMenuEx")
        < order.index("PostMessageW")
    )


def test_the_tab_entry_opens_the_window_without_a_tab_handler(api):
    tray, fired = build(Form(), on_tab=None)
    api.choice = 2
    event(tray, wt.WM_CONTEXTMENU)
    assert fired == ["show"]


def test_the_menu_opens_at_the_cursor_or_at_the_icon_for_the_keyboard(api):
    tray, _ = build(Form())
    event(tray, wt.WM_RBUTTONUP)
    event(tray, wt.WM_CONTEXTMENU, x=10, y=20)
    event(tray, wt.WM_CONTEXTMENU, x=-300, y=-8)
    api.cursor = None
    event(tray, wt.WM_RBUTTONUP)
    event(tray, wt.WM_CONTEXTMENU, x=30, y=40)
    places = [args[2:4] for args in api.named("TrackPopupMenuEx")]
    assert places == [(640, 480), (-300, -8), (30, 40)]


@pytest.mark.parametrize("right_handed", [True, False])
def test_the_menu_follows_the_system_alignment(api, right_handed):
    api.right_handed = right_handed
    tray, _ = build(Form())
    event(tray, wt.WM_CONTEXTMENU)
    flags = api.named("TrackPopupMenuEx")[0][1]
    assert bool(flags & wt.TPM_RIGHTALIGN) is right_handed
    assert flags & wt.TPM_RETURNCMD and flags & wt.TPM_NONOTIFY


@pytest.mark.parametrize("escape", [True, False])
def test_only_escape_returns_the_focus_to_the_taskbar(api, escape):
    tray, fired = build(Form())
    api.escape = escape
    event(tray, wt.WM_CONTEXTMENU)
    assert fired == [] and len(api.sent(wt.NIM_SETFOCUS)) == int(escape)


def test_a_second_menu_does_not_open_inside_the_first(api):
    tray, _ = build(Form())
    api.while_open = lambda: event(tray, wt.WM_CONTEXTMENU)
    event(tray, wt.WM_CONTEXTMENU)
    assert len(api.named("TrackPopupMenuEx")) == 1


def test_disposing_while_the_menu_is_open_closes_it_and_runs_nothing(api):
    tray, fired = build(Form())
    api.choice = 1
    api.while_open = tray.dispose
    event(tray, wt.WM_CONTEXTMENU)
    assert fired == [] and len(api.named("EndMenu")) == 1
    assert api.named("DestroyMenu") == [(500,)] and not api.named("PostMessageW")


def test_a_menu_error_never_reaches_the_window_procedure(api):
    def fail():
        raise OSError("synthetic")

    tray, fired = build(Form())
    api.while_open = fail
    assert event(tray, wt.WM_CONTEXTMENU) == 0
    api.while_open = None
    api.choice = 1
    event(tray, wt.WM_CONTEXTMENU)
    assert fired == ["show"] and len(api.named("DestroyMenu")) == 2


def test_a_failing_action_is_contained(api):
    def fail():
        raise RuntimeError("synthetic")

    tray, _ = build(Form(), on_toggle=fail, on_show=fail)
    assert event(tray, wt.NIN_SELECT) == 0
    assert event(tray, wt.NIN_BALLOONUSERCLICK) == 0


# ---- tooltip and balloons --------------------------------------------------


def test_the_tooltip_changes_on_the_ui_thread_and_only_when_different(api):
    form = Form()
    tray, _ = build(form)
    form.InvokeRequired = True
    tray.set_tooltip("myBurnRate · 42%")
    assert not api.sent(wt.NIM_MODIFY)
    form.drain()
    changed = api.sent(wt.NIM_MODIFY)
    assert [data.szTip for data in changed] == ["myBurnRate · 42%"]
    assert changed[0].uFlags == wt.NIF_TIP | wt.NIF_SHOWTIP
    tray.set_tooltip("myBurnRate · 42%")
    form.drain()
    assert len(api.sent(wt.NIM_MODIFY)) == 1


def test_a_tooltip_set_before_create_is_used(api):
    tray, _ = build(Form(), create=False)
    tray.set_tooltip("Northwind")
    assert api.shell == []
    tray.create()
    assert api.sent(wt.NIM_ADD)[0].szTip == "Northwind"


@pytest.mark.parametrize(
    ("critical", "kind"), [(True, wt.NIIF_ERROR), (False, wt.NIIF_WARNING)]
)
def test_a_balloon_runs_its_own_action(api, critical, kind):
    tray, fired = build(Form())
    tray.notify(
        "Northwind",
        "Nearly used up",
        critical=critical,
        on_click=lambda: fired.append("balloon"),
    )
    shown = api.sent(wt.NIM_MODIFY)[0]
    assert (shown.szInfoTitle, shown.szInfo) == ("Northwind", "Nearly used up")
    assert (shown.dwInfoFlags, shown.uTimeoutOrVersion) == (kind, wt.BALLOON_TIMEOUT_MS)
    assert shown.uFlags == wt.NIF_INFO | wt.NIF_SHOWTIP
    event(tray, wt.NIN_BALLOONUSERCLICK)
    tray.notify("", "")
    empty = api.sent(wt.NIM_MODIFY)[1]
    assert (empty.szInfoTitle, empty.szInfo) == ("myBurnRate", " ")
    event(tray, wt.NIN_BALLOONUSERCLICK)
    assert fired == ["balloon", "show"]


def test_updates_are_dropped_without_an_icon(api):
    form = Form()
    tray, _ = build(form, create=False)
    tray.notify("Northwind", "Nearly used up")
    tray.create()
    api.shell.clear()
    form.IsHandleCreated = False
    tray.notify("Northwind", "Nearly used up")
    tray.set_tooltip("Northwind")
    form.IsHandleCreated = True
    tray.dispose()
    tray.notify("Northwind", "Nearly used up")
    tray.set_tooltip("Northwind")
    assert [message for message, _ in api.shell] == [wt.NIM_DELETE]


def test_clipping_counts_utf16_units_and_keeps_characters_whole():
    assert wt._clip("a" * 63, 63) == "a" * 63
    assert wt._clip("a" * 64, 63) == "a" * 62 + "…"
    assert wt._clip("ab   cdef", 6) == "ab…"
    assert wt._clip("\U0001f525" * 3, 6) == "\U0001f525" * 3
    clipped = wt._clip("\U0001f525" * 40, 64)
    assert clipped == "\U0001f525" * 31 + "…"
    assert wt._clip("a\0b", 63) == "ab" and wt._clip(None, 63) == ""


# ---- disposal --------------------------------------------------------------


def test_dispose_releases_everything_once(api, icon_file):
    tray, fired = build(Form(), icon_file)
    tray.dispose()
    tray.dispose()
    assert not tray.available
    removed = api.sent(wt.NIM_DELETE)
    assert [(data.hWnd, data.uID) for data in removed] == [(HWND, wt.ICON_ID)]
    assert api.named("DestroyIcon") == [(77,)]
    assert event(tray, wt.NIN_SELECT) is None
    assert tray.handle_message(TASKBAR_CREATED, 0, 0) is None
    assert not tray.create() and fired == []


def test_destroying_the_window_covers_a_dispose_that_never_ran(api, icon_file):
    form = Form()
    tray, _ = build(form, icon_file)
    form.InvokeRequired = True
    tray.dispose()
    assert not tray.available and not api.sent(wt.NIM_DELETE)
    assert tray.handle_message(wt.WM_DESTROY, 0, 0) is None  # the form continues
    assert len(api.sent(wt.NIM_DELETE)) == 1
    form.drain()
    assert len(api.sent(wt.NIM_DELETE)) == 1 and len(api.named("DestroyIcon")) == 1


@pytest.mark.parametrize("state", ["disposed", "refused"])
def test_dispose_works_when_the_form_is_gone(api, state):
    form = Form()
    tray, _ = build(form)
    if state == "disposed":
        form.IsDisposed = True
    else:
        form.InvokeRequired, form.accepts = True, False
    tray.dispose()
    assert len(api.sent(wt.NIM_DELETE)) == 1


def test_one_failed_step_does_not_stop_the_release(api, icon_file, monkeypatch):
    def fail(*_args):
        raise OSError("synthetic")

    tray, _ = build(Form(), icon_file)
    monkeypatch.setattr(api, "Shell_NotifyIconW", fail)
    tray.dispose()
    assert api.named("DestroyIcon") == [(77,)]


# ---- binding ---------------------------------------------------------------


def test_every_function_is_bound_with_its_types(monkeypatch):
    class Library:
        def __init__(self, name):
            self.name = name

        def __getattr__(self, name):
            function = SimpleNamespace()
            setattr(self, name, function)
            return function

    monkeypatch.setattr(wt, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(wt.ctypes, "WinDLL", Library, raising=False)
    api = wt._load_api()
    for functions in wt._PROTOTYPES.values():
        for name, (result, arguments) in functions.items():
            bound = getattr(api, name)
            assert bound.restype is result and bound.argtypes == arguments


def test_nothing_is_loaded_on_other_systems(monkeypatch):
    monkeypatch.setattr(wt, "sys", SimpleNamespace(platform="linux"))
    assert wt._load_api() is None


@pytest.mark.skipif(
    sys.platform != "win32" or ctypes.sizeof(ctypes.c_void_p) != 8,
    reason="The layout is that of 64-bit Windows",
)
def test_the_structure_matches_the_windows_layout():
    data = wt.NOTIFYICONDATAW
    assert ctypes.sizeof(data) == 976
    offsets = [
        getattr(data, name).offset
        for name in ("hIcon", "szTip", "szInfo", "szInfoTitle", "hBalloonIcon")
    ]
    assert offsets == [32, 40, 304, 820, 968]
