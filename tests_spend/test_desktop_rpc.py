"""The native page can request only the methods approved for its own window."""

import inspect
import json
import re
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from spend_app import desktop_rpc as rpc
from spend_app.tab_window import TabBridge, load_tab_html
from spend_app.wealthfront_window import DesktopBridge, load_ui_html

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("bridge", "methods"), [(DesktopBridge, rpc.DASHBOARD), (TabBridge, rpc.TAB)]
)
def test_methods_are_real_public_api(bridge, methods):
    for method in methods:
        assert not method.startswith("_") and method != "call_page"
        assert inspect.isfunction(getattr(bridge, method))


def test_both_pages_keep_the_existing_bridge():
    for tab, original in [(True, load_tab_html()), (False, load_ui_html())]:
        doc = rpc.document(original, tab=tab)
        methods = rpc.TAB if tab else rpc.DASHBOARD
        assert doc.index("Content-Security-Policy") < doc.index(
            "const transport = window.chrome.webview"
        )
        assert json.dumps(sorted(methods)) in doc
        assert all(name in methods for name in re.findall(r"\.api\.(\w+)", original))
        assert "/*METHODS*/[]" not in doc
    with pytest.raises(ValueError, match="bundled"):
        rpc.document("<script>alert(0)</script>", tab=False)


def test_cannot_call_other_surface_or_host_side_methods():
    calls = []
    bridge = SimpleNamespace(
        get_initial_state=lambda: calls.append("initial"),
        call_page=lambda *a: calls.append(a),
    )
    d = rpc.Dispatcher(
        bridge,
        tab=True,
        reply=lambda *_: calls.append("replied"),
        drag=lambda: calls.append("drag"),
    )
    d.bind(1)
    for method in [
        "get_initial_state",
        "set_account_email",
        "call_page",
        "__class__",
        "_attach",
    ]:
        d.accept(1, json.dumps({"id": 1, "method": method, "args": []}).encode())
    for malformed in [
        b"null",
        b"[]",
        b"not json",
        b'{"action":"drag"}',
        b'{"id":true,"args":[],"method":"get_state"}',
    ]:
        d.accept(1, malformed)
    assert d._last == 0
    assert not calls


def test_replays_and_late_replies_cannot_reach_new_window():
    calls = []
    answer = threading.Event()
    done = threading.Event()
    started = threading.Event()

    def get_state():
        started.set()
        assert answer.wait(5)
        return {"revision": 1}

    def reply(view, data):
        calls.append((view, json.loads(data)))
        done.set()

    d = rpc.Dispatcher(
        SimpleNamespace(get_state=get_state), tab=True, reply=reply, drag=lambda: None
    )
    data = b'{"id":1,"method":"get_state","args":[]}'
    d.bind(9)
    d.accept(9, data)
    assert started.wait(5)
    d.accept(9, data)
    d.bind(10)
    d.accept(9, data)
    answer.set()
    assert done.wait(5)
    assert calls == [(9, {"id": 1, "ok": True, "result": {"revision": 1}})]
    assert d._last == 0


def test_errors_do_not_expose_form_values(caplog):
    form_value = "Northwind demo input"

    def fail(_value):
        raise ValueError(form_value)

    done = threading.Event()
    calls = []

    def send(view, data):
        calls.append(json.loads(data))
        done.set()

    d = rpc.Dispatcher(
        SimpleNamespace(sign_in=fail), tab=False, reply=send, drag=lambda: None
    )
    d.bind(4)
    d.accept(4, json.dumps({"id": 1, "method": "sign_in", "args": [form_value]}).encode())
    assert done.wait(5)
    assert calls == [{"id": 1, "ok": False}]
    assert form_value not in caplog.text


def test_installer_uses_the_pinned_library_and_includes_its_notices():
    builder = (ROOT / "packaging/build_native.py").read_text(encoding="utf8")
    spec = (ROOT / "packaging/burnrate-native.spec").read_text(encoding="utf8")
    assert "--locked" in builder and "WEBVIEW_SHA256" in builder
    assert "burnrate_webview.dll" in spec
    assert '"webview", "clr", "pythonnet", "clr_loader"' in spec
    assert "webview2-com" in (ROOT / "native/desktop/NOTICE").read_text(encoding="utf8")
