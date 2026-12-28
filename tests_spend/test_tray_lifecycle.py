"""All tray transitions use doubles. No HWND, hotkey or activation is registered."""

import threading
from types import SimpleNamespace

import pytest

from spend_app import tray_lifecycle as lifecycle


class Timer:
    def __init__(self, delay, tick):
        self.tick = tick
        self.cancelled = False

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True


def test_reactivation_invalidates_already_queued_and_duplicate_ticks():
    queued = []
    idle = lifecycle.TrayIdle(queued.append, timer=Timer)
    idle.arm()
    old = idle._pending
    old.tick()
    idle.cancel()
    idle.arm()
    current = idle._pending
    current.tick()
    assert old.cancelled and queued == [old, current]
    assert not idle.claim(old)
    assert idle.claim(current)
    assert not idle.claim(current)


class EdgeChrome:
    def __init__(self, form, window, storage):
        self.user_data_folder = storage
        self.webview = SimpleNamespace(IsDisposed=False, CoreWebView2=object())
        self.webview.Dispose = lambda: setattr(self.webview, "IsDisposed", True)


def simulated_host():
    events = SimpleNamespace(
        loaded=threading.Event(),
        before_load=threading.Event(),
        _pywebviewready=threading.Event(),
    )
    for event in vars(events).values():
        event.set()
    native = SimpleNamespace(Visible=False, InvokeRequired=False, IsDisposed=False)
    window = SimpleNamespace(native=native, events=events)
    native.browser = EdgeChrome(native, window, "synthetic")
    native.webview = native.browser.webview
    observers = []
    return SimpleNamespace(
        window=window,
        quitting=False,
        unloaded=False,
        crash_guard=SimpleNamespace(
            detach=lambda: observers.clear(), attach=observers.append
        ),
    )


def test_unload_preserves_form_and_rebuilds_only_the_controller():
    host = simulated_host()
    form = host.window.native
    control = form.webview
    lifecycle.release_view(host)
    assert host.unloaded and control.IsDisposed
    assert not any(event.is_set() for event in vars(host.window.events).values())
    lifecycle.restore_view(host)
    restored = form.webview
    assert host.window.native is form and restored is not control
    assert not host.unloaded and not restored.IsDisposed
    assert form.browser.user_data_folder == "synthetic"
    lifecycle.restore_view(host)
    assert form.webview is restored


@pytest.mark.parametrize("block", ["visible", "unready", "closed", "unsupported"])
def test_do_not_unload_an_ineligible_surface(block):
    host = simulated_host()
    form = host.window.native
    if block == "visible":
        form.Visible = True
    elif block == "unready":
        host.window.events.loaded.clear()
    elif block == "closed":
        host.quitting = True
    else:
        form.browser = None
    lifecycle.release_view(host)
    assert not host.unloaded and not form.webview.IsDisposed


@pytest.mark.parametrize(
    ("policy", "low_memory", "enabled"),
    [
        (None, None, True),
        (None, "off", False),
        ("0", "1", False),
        ("invalid", None, False),
        ("1", "0", True),
    ],
)
def test_tray_unload_policy(policy, low_memory, enabled):
    from spend_app.native_memory import unload_in_tray

    env = {}
    if policy is not None:
        env["BURNRATE_TRAY_UNLOAD"] = policy
    if low_memory is not None:
        env["BURNRATE_WEBVIEW_LOW_MEMORY"] = low_memory
    assert unload_in_tray(env) is enabled


@pytest.mark.parametrize(
    "block",
    ["visible", "tab", "icon", "dialog", "refresh", "mutation", "unsupported", None],
)
def test_only_a_successful_idle_unload_reclaims_memory(monkeypatch, block):
    import sys

    from spend_app import platform_paths
    from spend_app.wealthfront.host import WindowHost

    host = simulated_host()
    events = []
    idle = threading.Event()
    if block != "refresh":
        idle.set()
    host.bridge = SimpleNamespace(
        _ui_busy=block == "dialog",
        _refresh_idle=idle,
        _mutations={"pending": True} if block == "mutation" else {},
    )
    host.tray_ready = lambda: block != "icon"
    host.is_visible = lambda: block == "visible"
    host.surfaces = SimpleNamespace(
        tab=SimpleNamespace(visible=block == "tab", window=None),
        schedule_unload=lambda: events.append("retry"),
    )
    if block == "unsupported":
        host.window.native.browser = None
    monkeypatch.delenv("BURNRATE_TRAY_UNLOAD", raising=False)
    fake_gc = SimpleNamespace(Collect=lambda: events.append("gc"))
    monkeypatch.setitem(sys.modules, "System", SimpleNamespace(GC=fake_gc))
    monkeypatch.setattr(
        platform_paths, "trim_windows_working_set", lambda: events.append("trim")
    )
    WindowHost.unload_if_hidden(host)
    if not block:
        WindowHost.unload_if_hidden(host)
        assert host.unloaded and events == ["gc", "trim"]
        # A tray user can reopen just the pill and hide it again.
        WindowHost.hide(host)  # Showing only the tab leaves the main view parked.
        tab = host.surfaces.tab = simulated_host()
        tab.visible = False
        WindowHost.unload_if_hidden(host)
        assert tab.unloaded and events == ["gc", "trim"] * 2
    else:
        assert not host.unloaded
        assert events == (["retry"] if block == "refresh" else [])
