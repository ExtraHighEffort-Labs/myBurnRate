"""Isolated lifecycle tests. No real window, tray, service or browser is opened."""

import ctypes
import threading
from concurrent.futures import Future
from itertools import count
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from spend_app import native_tray, tray_lifecycle
from spend_app import win32_webview as native


def window(*, tab=False):
    app = object.__new__(native.Windows)
    app._forms = {}
    app.storage = "synthetic"
    app._callback = None
    app._ui = threading.get_ident()
    app._lock = threading.Lock()
    app._calls = {}
    app._next = count(1)
    app.user = Mock()
    app.user.IsWindowVisible.return_value = False
    app.user.GetDpiForWindow.return_value = 144
    app.dll = Mock()
    view = native.Window(
        app,
        "Example",
        html='<meta http-equiv="Content-Security-Policy"><script></script>',
        js_api=object(),
        width=360,
        height=480,
        min_size=(240, 320),
        background_color="#223344",
        resizable=not tab,
    )
    view.hwnd = 123
    app._forms[123] = view
    app.windows = [view]
    return view


def test_unload_releases_only_a_hidden_view_and_drops_stale_work():
    view = window()
    host = SimpleNamespace(window=view, unloaded=False)
    app = view.app
    app.dll.wv_create.side_effect = [4, 6]
    view.restore()
    app._deliver(4, 3, 0, b"")
    app.user.IsWindowVisible.return_value = True
    assert not tray_lifecycle.release_view(host)
    app.user.IsWindowVisible.return_value = False
    pending = view._pending[77] = Future()
    view._reply(4, "{}")
    assert tray_lifecycle.release_view(host)
    assert isinstance(pending.exception(timeout=1), native.WindowError)
    app.dll.wv_close.assert_called_once_with(4)
    assert not view.events.loaded.is_set()
    assert view.hwnd == 123 and not view.dispatcher.view
    tray_lifecycle.restore_view(host)
    app._invoke(1)
    app.dll.wv_send.assert_not_called()
    app._deliver(4, 3, 0, b"")
    assert not view.events.loaded.is_set()
    app._deliver(6, 3, 0, b"")
    assert view.events.loaded.is_set() and not host.unloaded


def test_reentrant_creation_binds_before_delivering_initial_messages():
    view = window()
    loaded = []
    view.events.loaded += lambda: loaded.append(view.dispatcher.view)

    def create(*_args):
        view.app._deliver(2, 3, 0, b"")
        view.app._deliver(5, 3, 0, b"")
        return 5

    view.dll.wv_create.side_effect = create
    view.restore()
    assert loaded == [5]
    assert not view._early
    assert not view._creating


def test_failed_controller_creation_can_restore_later():
    view = window()
    view.dll.wv_create.side_effect = [0, 7]
    with pytest.raises(native.WindowError):
        view.restore()
    assert view.view == 0 and not view._creating
    view.restore()
    assert view.view == 7


def test_quick_peek_posts_to_the_owner_thread_and_rejects_disposed():
    view = window()
    view.app._ui = -1
    calls = []
    assert native_tray.run_on_ui(view, lambda: calls.append(True))
    view.user.PostMessageW.assert_called_once_with(123, native.INVOKE, 1, 0)
    assert not calls
    view.app._route(123, native.INVOKE, 1, 0)
    assert calls == [True]
    view.hwnd = 0
    assert not native_tray.run_on_ui(view, lambda: calls.append(False))


def test_dpi_minimum_and_native_close():
    view = window()
    points = (native.w.POINT * 5)()
    view.message(0x24, 0, ctypes.addressof(points))
    assert (points[3].x, points[3].y) == (360, 480)
    view.on_close = Mock()
    view.message(0x10, 0, 0)
    view.on_close.assert_called_once_with()
    view.user.DestroyWindow.assert_not_called()
    view.message(2, 0, 0)
    view.user.PostQuitMessage.assert_called_once_with(0)
    tab = window(tab=True)
    tab.message(2, 0, 0)
    tab.user.PostQuitMessage.assert_not_called()


def test_dialog_is_owned_by_the_requesting_window(monkeypatch):
    from spend_app import win32_dialogs

    view = window()
    choose = Mock(return_value=["synthetic.csv"])
    monkeypatch.setattr(win32_dialogs, "choose", choose)
    assert view.create_file_dialog(
        native.FileDialog.SAVE, save_filename="synthetic.csv"
    ) == ["synthetic.csv"]
    choose.assert_called_once_with(123, native.FileDialog.SAVE, "synthetic.csv", ())


def test_dll_pin_is_checked_before_loading(monkeypatch, tmp_path):
    dll = tmp_path / "test.dll"
    dll.write_bytes(b"not a renderer")
    loader = Mock()
    from contextlib import nullcontext

    import spend_app.native_launch as launch

    monkeypatch.setattr(launch, "locked_binary", lambda _path: nullcontext())
    monkeypatch.setattr(native.c, "WinDLL", loader, raising=False)
    with pytest.raises(native.WindowError, match="Invalid"):
        native.library(dll, "0" * 64)
    loader.assert_not_called()


def test_second_launch_asks_the_host_to_restore_a_parked_dashboard(monkeypatch):
    from spend_app import wealthfront_window
    from spend_app.wealthfront import host

    view = window()
    view.on_activate = Mock()
    api = view.user
    api.FindWindowW.return_value = view.hwnd
    api.GetClassNameW.side_effect = lambda _h, buf, _n: setattr(
        buf, "value", native.WINDOW_CLASS_PREFIX + "123"
    )
    monkeypatch.setattr(host.sys, "platform", "win32")
    monkeypatch.setattr(host, "_win32_user32", lambda: api)
    monkeypatch.setattr(wealthfront_window, "signal_running_instance", lambda: False)
    assert host._focus_existing_window("myBurnRate")
    api.PostMessageW.assert_called_once_with(123, native.ACTIVATE, 0, 0)
    api.ShowWindow.assert_not_called()
    view.message(native.ACTIVATE, 0, 0)
    view.on_activate.assert_called_once_with()
