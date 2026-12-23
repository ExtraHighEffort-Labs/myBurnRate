"""Settings failures and overlapping edits, with a private store and controlled host."""

import inspect
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

import pytest

from spend_app.native_desktop import DemoClient
from spend_app.tab_window import TabBridge
from spend_app.wealthfront_window import DesktopBridge
from tests_spend.test_wealthfront_ui import browser, build_page, needs_chrome, probe


def desktop(path):
    return DesktopBridge(DemoClient(), preferences=path, demo=True)


def test_range_bridge_parameters_do_not_shadow_pywebview_globals():
    for method in (DesktopBridge.save_analytics_window, DesktopBridge.fetch_analytics_summary,
                   DesktopBridge.fetch_entity_detail):
        # pywebview builds new Function(params, body) with these positional names.
        args = inspect.getfullargspec(method).args[1:]
        assert not {"window", "Promise", "Array", "Math", "arguments"}.intersection(args)


@pytest.mark.parametrize(
    ("method", "key", "initial", "changed"),
    [
        ("set_theme", "theme", "dark", "light"),
        ("set_topmost", "topmost", False, True),
        ("set_auto_fade", "autoFade", True, False),
        ("set_close_to_tray", "closeToTray", False, True),
        ("set_close_to_tab", "closeToTab", False, True),
        ("set_hide_from_taskbar", "hideFromTaskbar", False, True),
        ("set_low_quota_alerts", "lowQuotaAlerts", False, True),
        ("set_glass_window", "glassWindow", False, True),
        ("set_idle_opacity", "idleOpacity", 0.38, 0.7),
        ("set_pill_limit", "pillLimit", "codex", "grok::5h"),
        ("set_pill_limit", "pillLimit", "codex", None),
        ("set_hud_density", "hudDensity", "compact", "comfortable"),
    ],
)
def test_only_committed_changes_reach_the_host_and_restart(
    tmp_path, method, key, initial, changed
):
    path = tmp_path / "prefs.json"
    original = {key: initial, "surface": "tab", "window": {"x": 12}, "future": 9}
    path.write_text(json.dumps(original))
    bridge = desktop(path)
    host = Mock()
    host.glass = None
    bridge._attach_host(host)
    save = getattr(bridge, method)

    def read(instance):
        state = instance.get_initial_state()
        return state["glass"]["enabled"] if key == "glassWindow" else state[key]

    with patch.object(Path, "replace", side_effect=PermissionError) as replace:
        result = save(changed)
    assert not result["ok"] and result["error"] and replace.call_count == 5
    assert not host.method_calls
    assert read(bridge) == read(desktop(path)) == initial
    assert json.loads(path.read_text()) == original
    assert save(changed)["ok"]
    assert read(bridge) == read(desktop(path)) == changed
    expected = {**original, key: changed}
    if changed is None:
        del expected[key]
    assert json.loads(path.read_text()) == expected


@pytest.mark.parametrize("window", ["mtd", "1mo"])
def test_theme_cannot_overwrite_range_waiting_for_disk(tmp_path, monkeypatch, window):
    path = tmp_path / "prefs.json"
    path.write_text(
        json.dumps({"theme": "dark", "period": "today", "analyticsWindow": "1d"})
    )
    bridge = desktop(path)
    at_replace, theme_queued = Event(), Event()
    replace, update = Path.replace, bridge._prefs.update

    def pause(temp, target):
        if target == path and not at_replace.is_set():
            at_replace.set()
            assert theme_queued.wait(5)
        return replace(temp, target)

    def observe(changes):
        if changes.get("theme") == "light":
            theme_queued.set()
        return update(changes)

    monkeypatch.setattr(Path, "replace", pause)
    monkeypatch.setattr(bridge._prefs, "update", observe)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(bridge.save_analytics_window, window)
        assert at_replace.wait(5)
        second = pool.submit(bridge.set_theme, "light")
        assert first.result()["ok"] and second.result()["ok"]
    assert json.loads(path.read_text()) == {
        "theme": "light",
        "period": "month",
        "analyticsWindow": window,
    }
    assert desktop(path).get_initial_state()["analyticsWindow"] == window


def test_legacy_period_save_keeps_the_matching_range(tmp_path):
    path = tmp_path / "prefs.json"
    bridge = desktop(path)
    assert bridge.save_analytics_window("6h")["ok"]
    assert bridge.save_period("month")["ok"]
    saved = desktop(path).get_initial_state()
    assert (saved["period"], saved["analyticsWindow"]) == ("month", "mtd")


def test_failed_pin_save_undoes_native_window_change(tmp_path):
    bridge = desktop(tmp_path / "prefs.json")
    bridge._attach(object(), lambda: 0)
    with (
        patch("spend_app.wealthfront_window._set_window_topmost") as apply,
        patch.object(bridge._prefs, "update", return_value=False),
    ):
        result = bridge.set_topmost(True)
    assert [call.args[-1] for call in apply.call_args_list] == [True, False]
    assert not result["ok"] and not result["topmost"]
    assert not bridge.get_initial_state()["topmost"]


def test_pill_bridge_passes_on_failure_without_changing_selection(tmp_path):
    bridge = desktop(tmp_path / "prefs.json")
    assert bridge.set_pill_limit("codex")["ok"]
    tab = TabBridge(bridge, bridge._tab_model)
    with patch.object(bridge._prefs, "update", return_value=False):
        result = tab.set_pill_limit("grok")
    assert not result["ok"] and result["error"]
    assert bridge._tab_model.pill_limit == result["pillLimit"] == "codex"


@browser
@needs_chrome
def test_latest_range_wins_without_blocking_the_view_and_failure_can_retry(tmp_path):
    html = build_page(
        api_js="""
window.saves = [];
window.blocked = false;
api.save_period = async p => { saves.push('old '+p); return {ok:true}; };
api.save_analytics_window = async key => {
  saves.push(key);
  if (key === '1w') await new Promise(resolve => { window.releaseWeek = resolve; });
  if (blocked) throw Error('offline');
  window.saved = key;
  return {ok:true, analyticsWindow:key};
};
""",
        probe="""
await until(() => state.report);
const click = name => document.querySelector('#periodBar [data-period="'+name+'"]').click();
click('week');
await until(() => window.releaseWeek);
click('month');
const during = [state.period, saves.slice()];
releaseWeek();
await until(() => window.saved === 'mtd');
window.blocked = true;
setH9Window('1h');
await until(() => toast.textContent.includes('not saved'));
const failed = [state.analyticsWindow, window.saved, toast.classList.contains('show')];
window.blocked = false;
setH9Window('1h');
await until(() => window.saved === '1h');
report({during, failed, saves, saved});
""",
    )
    result = probe(html, 380, tmp_path)
    assert result["during"] == ["month", ["1w"]]
    assert result["failed"] == ["1h", "mtd", True]
    assert result["saves"] == ["1w", "mtd", "1h", "1h"]
    assert result["saved"] == "1h"


@browser
@needs_chrome
@pytest.mark.parametrize(
    "fail_first,fail_last,expected",
    [(False, False, False), (False, True, True), (True, True, False)],
)
def test_rapid_tray_toggles_use_the_last_confirmed_value(
    tmp_path, fail_first, fail_last, expected
):
    html = build_page(
        init={"trayAvailable": True, "closeToTray": False},
        api_js="window.fail = "
        + json.dumps([fail_first, fail_last])
        + """;
window.writes = [];
window.saved = false;
api.set_close_to_tray = async value => {
  const i = writes.push(value)-1;
  if (!i) await new Promise(resolve => { window.releaseFirst = resolve; });
  if (fail[i]) return {ok:false,error:'Save failed'};
  window.saved = value;
  return {ok:true, closeToTray:value};
};
""",
        probe="""
await until(() => state.report);
await openSettings("general");
const btn = document.getElementById("sw_tray");
btn.focus();
btn.click();
await until(() => window.releaseFirst);
btn.click();
const pending = [writes.length, btn.getAttribute("aria-checked")];
releaseFirst();
await until(() => writes.length === 2);
await wait(30);
report({pending, writes, saved, checked:btn.getAttribute("aria-checked"), flag:state.closeToTray,
        focused:document.activeElement === btn, warning: toast.textContent.includes("Save failed")});
""",
    )
    result = probe(html, 380, tmp_path)
    assert result["pending"] == [1, "false"]
    assert result["writes"] == [True, False]
    assert result["checked"] == str(expected).lower()
    assert result["flag"] == result["saved"] == expected
    assert result["focused"] and result["warning"] == fail_last


def test_failed_alert_mirror_reports_service_result_without_overwriting_preferences(
    tmp_path,
):
    path = tmp_path / "prefs.json"
    path.write_text(json.dumps({"lowQuotaAlerts": False}))
    client = Mock(settings=None)
    kinds = [{"key": "threshold", "on": True}, {"key": "dry", "on": False}]
    client.request.return_value = {"kinds": kinds}
    bridge = DesktopBridge(client, preferences=path)
    with patch.object(bridge._prefs, "update", return_value=False):
        result = bridge.set_notification_kind("threshold", True)
    assert not result["ok"] and result["kinds"] == kinds
    assert not result["lowQuotaAlerts"] and "service was updated" in result["error"]
    assert not desktop(path).get_initial_state()["lowQuotaAlerts"]


@browser
@needs_chrome
def test_legacy_host_can_retry_the_selected_period(tmp_path):
    html = build_page(
        api_js="""
window.periodWrites = [];
api.save_period = async key => ({ok:periodWrites.push(key) > 1});
""",
        probe="""
await until(() => state.report);
const btn = document.querySelector('#periodBar [data-period="week"]');
btn.click();
await until(() => toast.textContent.includes("not saved"));
const first = [state.period, toast.getAttribute('role')];
btn.click();
await until(() => toast.textContent === "Range saved.");
report({first, periodWrites});
""",
    )
    result = probe(html, 380, tmp_path)
    assert result["first"] == ["week", "status"]
    assert result["periodWrites"] == ["week", "week"]


@browser
@needs_chrome
def test_general_controls_restore_confirmed_values_and_show_save_failures(tmp_path):
    html = build_page(
        init={
            "theme": "dark",
            "autoFade": True,
            "idleOpacity": 0.38,
            "pillLimit": "codex",
            "glass": {"enabled": False, "supported": True, "active": False},
        },
        api_js="""
for (const method of ['set_theme','set_auto_fade','set_idle_opacity','set_pill_limit','set_glass_window']) {
  api[method] = async () => ({ok:false, error:method+' failed'});
}
""",
        probe="""
await until(() => state.report);
await openSettings('general');
const errors = [];
for (const change of [() => selectTheme('light'), () => toggleAutoFade(),
    () => selectIdleOpacity(0.7), () => toggleGlassWindow(), () => selectPillLimit(null)]) {
  await change();
  errors.push(toast.textContent);
}
const sel = id => document.getElementById(id).getAttribute('aria-checked');
report({errors, theme:document.documentElement.dataset.theme, dark:sel('theme_dark'),
  fade:sel('sw_autofade'),glass:sel('sw_glass'), opacity:document.getElementById('opacity_38').getAttribute('aria-pressed'),
  pill:document.getElementById('pillLimitSelect').dataset.value});
""",
    )
    result = probe(html, 380, tmp_path)
    assert result["errors"] == [
        f"set_{key} failed"
        for key in ["theme", "auto_fade", "idle_opacity", "glass_window", "pill_limit"]
    ]
    assert result["theme"] == "dark" and result["dark"] == "true"
    assert result["fade"] == result["opacity"] == "true"
    assert result["glass"] == "false" and result["pill"] == "codex"


@browser
@needs_chrome
def test_floating_picker_reports_rejected_save_and_allows_retry(tmp_path):
    from tests_spend.test_tab_page import demo_payload_json, run_page

    result = run_page(
        tmp_path,
        """
      const p = """
        + demo_payload_json()
        + """;
      let attempts=0;
      window.pywebview = {api:{
        set_pill_limit:async () => ({ok:++attempts > 1, state:p}),
        expand:async () => ({ok:true,up:false}),collapse:async () => ({ok:true})
      }};
      window.burnrateTab.update(p);
      window.burnrateTab.show();
      await tick();
      document.querySelector('#card [data-toggle-picker]').click();
      await tick();
      const choose=()=>document.querySelector('#card [data-pick-limit]').click();
      choose();
      await tick();
      report.alert=document.querySelector('#card [role=alert]')?.textContent;
      choose();
      await tick();
      report.attempts=attempts;
      report.closed=!document.querySelector('#card [data-pick-limit],#card [role=alert]');
    """,
    )
    assert "error" not in result, result
    assert "Could not save" in result["alert"]
    assert result["attempts"] == 2 and result["closed"]


@pytest.mark.parametrize("attached", [True, False])
def test_quick_peek_keeps_registered_shortcut_when_save_fails(tmp_path, attached):
    from spend_app.native_hotkey import HotkeyController
    from tests_spend.test_hotkey_and_diagnostics_bundle import (
        _FakeNative,
        _FakeWin32Hotkey,
    )

    path = tmp_path / "prefs.json"
    bridge = desktop(path)
    controller = HotkeyController(
        store=bridge._prefs,
        on_trigger=lambda: None,
        api_factory=_FakeWin32Hotkey,
        platform_name="win32",
    )
    if attached:
        controller.attach(_FakeNative(hwnd=8888))
        bridge._attach_hotkey(controller)
    try:
        before = bridge.set_quick_peek_hotkey("ctrl+alt+b")
        assert before["ok"] and before["registered"] == attached
        with patch.object(bridge._prefs, "update", return_value=False):
            res = bridge.set_quick_peek_hotkey("off")
        assert not res["ok"] and res["error"] and res["registered"] == attached
        assert bridge.hotkey_state() == before
        assert desktop(path).hotkey_state()["shortcut"] == "ctrl+alt+b"
        assert bridge.set_quick_peek_hotkey("off")["ok"]
        assert desktop(path).hotkey_state()["shortcut"] == "off"
    finally:
        controller.dispose()


@pytest.mark.parametrize("recovery", ["same", "shutdown", "changed"])
def test_unsaved_pill_surface_retries_only_the_latest_choice(tmp_path, recovery):
    from spend_app.wealthfront.host import WindowHost

    path = tmp_path / "prefs.json"
    path.write_text(json.dumps({"surface": "full", "theme": "dark"}))
    bridge = desktop(path)
    with patch.object(bridge._prefs, "update", return_value=False):
        bridge._remember_surface("tab")
    assert bridge.get_initial_state()["surface"] == "tab"
    assert desktop(path).get_initial_state()["surface"] == "full"
    assert bridge.set_theme("light")["ok"]
    if recovery == "same":
        bridge._remember_surface("tab")
    elif recovery == "changed":
        bridge._remember_surface("full")
    WindowHost._shutdown_surfaces(Mock(bridge=bridge))
    assert json.loads(path.read_text()) == {
        "surface": "full" if recovery == "changed" else "tab",
        "theme": "light",
    }


def test_serialized_notification_updates_do_not_save_a_stale_snapshot(tmp_path):
    path = tmp_path / "prefs.json"
    captured, release, entered, second_sent = Event(), Event(), Event(), Event()
    flags = {"threshold": True, "dry": True, "held": True}

    def request(endpoint, body):
        assert endpoint == "/api/setup/notifications"
        flags.update(body["kinds"])
        snapshot = [{"key": key, "on": on} for key, on in flags.items()]
        if "threshold" in body["kinds"]:
            captured.set()
            assert release.wait(5)
        else:
            second_sent.set()
        return {"available": True, "kinds": snapshot}

    client = Mock(settings=None)
    client.request.side_effect = request
    bridge = DesktopBridge(client, preferences=path)

    def second():
        entered.set()
        return bridge.set_notification_kind("dry", False)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(bridge.set_notification_kind, "threshold", False)
        assert captured.wait(5)
        last = pool.submit(second)
        try:
            assert entered.wait(5)
            assert not second_sent.wait(0.1)
        finally:
            release.set()
        assert first.result()["ok"]
        assert last.result()["ok"]
    assert second_sent.is_set()
    assert flags == {"threshold": False, "dry": False, "held": True}
    assert not bridge.get_initial_state()["lowQuotaAlerts"]
    assert not desktop(path).get_initial_state()["lowQuotaAlerts"]


def test_master_switch_reports_partial_save_then_retries_without_changing_other_kinds(
    tmp_path,
):
    client = Mock(settings=None)
    path = tmp_path / "prefs.json"
    bridge = DesktopBridge(client, preferences=path)
    kinds = [
        {"key": "threshold", "on": False},
        {"key": "dry", "on": False},
        {"key": "held", "on": True},
    ]
    client.request.side_effect = [OSError(), {"available": True, "kinds": kinds}]
    failed = bridge.set_low_quota_alerts(False)
    assert not failed["ok"] and failed["servicePending"] and failed["error"]
    assert not desktop(path).get_initial_state()["lowQuotaAlerts"]
    saved = bridge.set_low_quota_alerts(False)
    assert saved["ok"] and saved["kinds"] == kinds
    assert client.request.call_count == 2
    assert client.request.call_args.args[1] == {
        "kinds": {"threshold": False, "dry": False}
    }


NOTIFICATION_API = """
window.flags={threshold:true,dry:true,held:true};
window.fetches=0;
window.saves=[];
window.snapshotAlerts=()=>({ok:true,available:true,kinds:Object.entries(flags).map(([key,on])=>({key,on,label:key}))});
api.get_notification_settings=async()=>{fetches++;return snapshotAlerts();};
api.set_low_quota_alerts=async value=>{
  saves.push(['master',value]);
  if(window.offline)return {ok:false,lowQuotaAlerts:value,servicePending:true,error:'Could not sync.'};
  flags.threshold=flags.dry=value;
  return {ok:true,lowQuotaAlerts:value};
};
api.set_notification_kind=async(key,value)=>{
  saves.push([key,value]);
  flags[key]=value;
  const snapshot={...snapshotAlerts(),lowQuotaAlerts:flags.threshold||flags.dry};
  if(key==='threshold')await new Promise(r=>{window.finishFirst=r});
  return snapshot;
};
window.shownAlerts=()=>['alerts','notify_threshold','notify_dry','notify_held'].map(id=>
  document.getElementById('sw_'+id).getAttribute('aria-checked')==='true');
"""


@browser
@needs_chrome
@pytest.mark.parametrize("restart", [False, True])
def test_alert_sync_retry_and_master_switch_preserve_unrelated_kind(tmp_path, restart):
    html = build_page(
        init={"lowQuotaAlerts": not restart, "demo": False},
        api_js=NOTIFICATION_API,
        probe="""
await until(()=>state.report);
await openSettings("general");
await until(()=>state.notifications.status==="ready");
const warning=()=>document.getElementById("alertSyncWarning").offsetHeight>0;
const initial=warning();
if(state.lowQuotaAlerts){
  window.offline=true;
  await toggleLowQuotaAlerts();
  closeSettings(false);
  await openSettings("general");
}
const failed=[warning(),shownAlerts()];
window.offline=false;
const button=document.getElementById("retryAlertSync");
button.focus();
button.click();
await until(()=>!warning());
const focused=document.activeElement?.id;
closeSettings(false);
await openSettings("general");
report({initial,failed,focused,shown:shownAlerts(),saves,retried:warning()});
""",
    )
    obj = probe(html, 380, tmp_path)
    assert obj["initial"] is restart
    assert obj["failed"] == [True, [False, True, True, True]]
    assert obj["focused"] == "sw_alerts"
    assert obj["shown"] == [False, False, False, True]
    assert obj["saves"] == [["master", False]] * (1 if restart else 2)
    assert not obj["retried"]


@browser
@needs_chrome
def test_delayed_notification_snapshot_preserves_second_click(tmp_path):
    html = build_page(
        init={"lowQuotaAlerts": True, "demo": False},
        api_js=NOTIFICATION_API,
        probe="""
await until(()=>state.report);
await openSettings("general");
await until(()=>state.notifications.status==="ready");
document.getElementById('sw_notify_threshold').click();
await until(()=>window.finishFirst);
document.getElementById('sw_notify_dry').click();
await wait(20);
const pending=[shownAlerts(),saves.length];
finishFirst();
await until(()=>!state.notifications.pending.length);
closeSettings(false);
await openSettings("general");
report({pending,saves,shown:shownAlerts(),master:state.lowQuotaAlerts});
""",
    )
    obj = probe(html, 380, tmp_path)
    assert obj["pending"] == [[False, False, False, True], 1]
    assert obj["saves"] == [["threshold", False], ["dry", False]]
    assert obj["shown"] == [False, False, False, True]
    assert obj["master"] is False


@browser
@needs_chrome
def test_failed_notification_load_retries_on_reopen(tmp_path):
    html = build_page(
        init={"lowQuotaAlerts": True},
        api_js=NOTIFICATION_API
        + """
api.get_notification_settings=async()=>++fetches===1?{ok:false}:snapshotAlerts();
""",
        probe="""
await until(()=>state.report);
await openSettings("general");
await until(()=>state.notifications.status==="failed");
const first=fetches;
closeSettings(false);
await openSettings("general");
await until(()=>state.notifications.status==="ready");
report({first,fetches,shown:shownAlerts()});
""",
    )
    assert probe(html, 380, tmp_path) == {"first": 1, "fetches": 2, "shown": [True] * 4}


@browser
@needs_chrome
def test_late_settings_read_cannot_replace_reopened_sources(tmp_path):
    from tests_spend.test_wealthfront_ui import SETTINGS_FIXTURE

    html = build_page(
        settings=SETTINGS_FIXTURE,
        api_js="""
const read=api.get_settings_data;
let reads=0;
api.get_settings_data=async()=>{
  const first=++reads===1;
  const result=structuredClone(await read());
  result.connections[0].name=first?'Previous source':'Updated source';
  if(first)await new Promise(r=>{window.releaseRead=r});
  return result;
};
""",
        probe="""
await until(()=>state.report);
const first=openSettings("sources");
await until(()=>window.releaseRead);
closeSettings(false);
await openSettings("sources");
releaseRead();
await first;
report({name:state.settingsData.connections[0].name,displayed:document.getElementById("sourceGroups").innerText});
""",
    )
    result = probe(html, 380, tmp_path)
    assert result["name"] == "Updated source"
    assert "Updated source" in result["displayed"]
    assert "Previous source" not in result["displayed"]


@browser
@needs_chrome
def test_glass_third_toggle_uses_latest_choice_despite_previous_reply(tmp_path):
    html = build_page(
        init={
            "glass": {"enabled": False, "active": False, "supported": True, "rev": 0}
        },
        api_js="""
window.choices=[];
api.set_glass_window=async value=>{
  const rev=choices.push(value);
  if(rev<3)await new Promise(r=>{window["allow"+rev]=r});
  return {ok:true,glass:{active:value,enabled:value,supported:true,rev}};
};
""",
        probe="""
await until(()=>state.report);
await openSettings("general");
const sw=document.getElementById('sw_glass');
sw.click();
await until(()=>window.allow1);
sw.click();
allow1();
await until(()=>window.allow2);
const middle=[sw.getAttribute('aria-checked'),document.documentElement.dataset.glass];
sw.click();
allow2();
await glassQueue;
report({middle,choices,checked:sw.getAttribute('aria-checked'),active:state.glass.active});
""",
    )
    assert probe(html, 380, tmp_path) == {
        "middle": ["false", "on"],
        "choices": [True, False, True],
        "checked": "true",
        "active": True,
    }


def test_source_switch_saves_in_order_through_the_desktop_bridge(tmp_path):
    first_started, second_started, release, second_sent = (Event() for _ in range(4))
    writes = []
    client = Mock(settings=None)
    bridge = DesktopBridge(client, preferences=tmp_path / "prefs.json")

    def request(endpoint, body):
        assert endpoint == "/api/setup/consent"
        enabled = body["switches"]["opencode_go"]
        if enabled:
            first_started.set()
            assert release.wait(5)
        else:
            second_sent.set()
        writes.append(enabled)
        return {"consent": [{"key": "opencode_go", "enabled": enabled}]}

    def turn_off():
        second_started.set()
        return bridge.set_setup_consent("opencode_go", False)

    client.request.side_effect = request
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(bridge.set_setup_consent, "opencode_go", True)
        assert first_started.wait(5)
        second = pool.submit(turn_off)
        try:
            assert second_started.wait(5)
            assert not second_sent.wait(0.1)
        finally:
            release.set()
        assert first.result()["ok"]
        result = second.result()
    assert writes == [True, False]
    assert result["ok"] and not result["consent"][0]["enabled"]


def scan_page(tmp_path, action, extra=""):
    from tests_spend.test_h11_desktop_settings import _h11_api_js
    from tests_spend.test_wealthfront_ui import SETTINGS_FIXTURE

    html = build_page(
        settings=SETTINGS_FIXTURE,
        init={"demo": False},
        api_js=_h11_api_js(extra_js=extra),
        probe="""
await until(()=>state.report);
await openSettings('sources');
const scan=state.setupScan;
await until(()=>['ready','failed'].includes(scan.status));
const status=()=>document.getElementById('srcScanStatus')?.textContent;
const busy=()=>document.getElementById('srcScanBtn').disabled;
const choice=()=>document.getElementById('src_consent_opencode_go');
"""
        + action,
    )
    return probe(html, 380, tmp_path)


@browser
@needs_chrome
@pytest.mark.parametrize("fail_last", [False, True])
def test_queued_tool_choices_and_failed_rollback(tmp_path, fail_last):
    result = scan_page(
        tmp_path,
        """
choice().click();
await until(()=>window.releaseFirst);
choice().click();
await wait(20);
const pending=[choice().getAttribute('aria-checked'),writes.length];
releaseFirst();
await until(()=>writes.length===2 && !scan.pendingConsent.length);
report({pending,writes,saved:stored,shown:choice().getAttribute('aria-checked'),error:scan.error});
""",
        "window.failLast="
        + json.dumps(fail_last)
        + """;
window.writes=[];
window.stored=false;
api.set_setup_consent=async(key,value)=>{
  writes.push(value);
  if(writes.length===1) await new Promise(r=>{window.releaseFirst=r});
  else if(failLast)return {ok:false,error:"Save failed"};
  stored=value;
  __h11Scan.consent.find(c=>c.key===key).enabled=value;
  return {ok:true,consent:structuredClone(__h11Scan.consent)};
};
""",
    )
    assert result["pending"] == ["false", 1]
    assert result["writes"] == [True, False]
    assert result["saved"] == fail_last
    assert result["shown"] == str(fail_last).lower()
    assert bool(result["error"]) == fail_last


@browser
@needs_chrome
def test_old_scan_read_cannot_undo_saved_tool_switch(tmp_path):
    result = scan_page(
        tmp_path,
        """
window.delayRead=true;
const read=h11RefreshSetupScan(true);
await until(()=>window.finishRead);
await h11ToggleConsent("opencode_go");
finishRead();
await read;
report({seen:choice().getAttribute("aria-checked")});
""",
        """
const readScan=api.get_setup_scan;
api.get_setup_scan=async()=>{
  const snapshot=await readScan();
  if(window.delayRead)await new Promise(r=>{window.finishRead=r});
  return snapshot;
};
""",
    )
    assert result == {"seen": "true"}


@browser
@needs_chrome
def test_reopen_sources_retries_after_one_failed_scan_load(tmp_path):
    result = scan_page(
        tmp_path,
        """
const before=[scan.status,reads];
closeSettings(false);
await openSettings("sources");
await until(()=>scan.status==="ready");
report({before,reads,shown:!!choice()});
""",
        """
window.reads=0;
api.get_setup_scan=async()=>++reads===1?{ok:false,error:"Read failed"}:structuredClone(__h11Scan);
""",
    )
    assert result == {"before": ["failed", 1], "reads": 2, "shown": True}


@browser
@needs_chrome
@pytest.mark.parametrize("failure", ["rejected", "unsuccessful", "held"])
def test_scan_deadline_always_releases_recheck(tmp_path, failure):
    result = scan_page(
        tmp_path,
        """
const running=h11RunSetupScan();
await until(()=>window.pollCount===1);
scan.pollStarted=Date.now()-601000;
await h11PollSetupProgress();
if(window.releasePoll)releasePoll();
await running;
const timedOut=[busy(),!!scan.pollTimer,status()];
window.recovered=true;
await h11RunSetupScan();
report({timedOut,completed:status(),busy:busy()});
""",
        "window.failure="
        + json.dumps(failure)
        + """;
const good=api.get_setup_progress;
window.pollCount=0;
api.get_setup_progress=async()=>{
  ++pollCount;
  if(!window.recovered){
    if(failure==='rejected')throw Error('offline');
    if(failure==='unsuccessful')return {ok:false};
    await new Promise(r=>{window.releasePoll=r});
  }
  return good();
};
""",
    )
    assert result["timedOut"][:2] == [False, False]
    assert "Check again" in result["timedOut"][2]
    assert result["completed"] == "Checked 2 tools." and not result["busy"]


@browser
@needs_chrome
def test_scan_completion_wins_over_late_progress_and_old_failures(tmp_path):
    result = scan_page(
        tmp_path,
        """
const first=h11RunSetupScan();
await until(()=>window.releasePoll);
await h11PollSetupProgress();
const done=status();
releasePoll();
await first;
report({done,shown:status(),polling:!!scan.pollTimer});
""",
        """
const good=api.get_setup_progress;
api.get_setup_progress=async()=>{
  if(!window.releasePoll){
    await new Promise(r=>{window.releasePoll=r});
    return {ok:true,sources:[],heartbeat:{}};
  }
  const result=await good();
  result.sources.push({name:"Past tool",status:"failed",finishedAt:"2026-11-15T12:00:03Z"},
                      {name:"Current tool",status:"failed",finishedAt:"2026-11-16T12:00:06Z"});
  return result;
};
""",
    )
    assert (
        result["done"]
        == result["shown"]
        == "Checked 3 tools. Could not read Current tool."
    )
    assert not result["polling"]


@browser
@needs_chrome
@pytest.mark.parametrize("pause_at", ["start", "poll", "active"])
def test_scan_suspends_and_resumes_when_sources_reopens(tmp_path, pause_at):
    result = scan_page(
        tmp_path,
        """
const run=h11RunSetupScan();
if(pauseAt==='active')await run;
else await until(()=>window.releaseScan);
closeSettings(false);
if(window.releaseScan)releaseScan();
await run;
const paused=[!!scan.pollTimer,requests];
window.complete=true;
await openSettings('sources');
await until(()=>status()==="Checked 2 tools.");
report({paused,requests,busy:busy(),polling:!!scan.pollTimer});
""",
        "window.pauseAt="
        + json.dumps(pause_at)
        + """;
window.requests=0;
const start=api.run_setup_scan, good=api.get_setup_progress;
api.run_setup_scan=async()=>{
  if(pauseAt==='start')await new Promise(r=>{window.releaseScan=r});
  return start();
};
api.get_setup_progress=async()=>{
  requests++;
  if(window.complete)return good();
  if(pauseAt==='poll')await new Promise(r=>{window.releaseScan=r});
  return {ok:true,sources:[],heartbeat:{}};
};
""",
    )
    before = 0 if pause_at == "start" else 1
    assert result == {
        "paused": [False, before],
        "requests": before + 1,
        "busy": False,
        "polling": False,
    }


def quick_plan_page(tmp_path, action):
    html = build_page(
        init={"demo": False},
        api_js="""
window.plansToTry = ["codex", "claude-code"].map(lane =>
  ({lane,tool_key:lane,name:lane,amount_usd:20,cadence:"monthly"}));
window.sentPrices=[];
api.get_setup_check=async()=>{
  const suggestions=plansToTry.slice();
  if(window.holdRead) {
    window.holdRead=false;
    await new Promise(resolve=>{window.releaseRead=resolve});
  }
  return window.failRead ? {ok:false} : {ok:true,check:{plans:{suggestions}}};
};
api.confirm_suggested_plan=async data=>{
  sentPrices.push(data.amount_usd);
  if(window.holdSave)await new Promise(resolve=>{window.releaseSave=resolve});
  if(window.failSave)return {ok:false,error:"Save failed"};
  plansToTry.shift();
  return {ok:true};
};
""",
        probe="""
const banner=document.getElementById("hudQuickPlan");
await until(()=>banner.dataset.planKey==="codex");
const price=document.getElementById("quickPlanPriceInput");
const confirmBtn=document.getElementById("quickPlanConfirmBtn");
const dismiss=document.getElementById("quickPlanDismissBtn");
"""
        + action,
    )
    return probe(html, 380, tmp_path)


@browser
@needs_chrome
def test_quick_plan_ignores_a_pre_save_read_after_confirmation(tmp_path):
    result = quick_plan_page(
        tmp_path,
        """
window.holdRead=true;
const old=checkSuggestedPlan(true);
await until(()=>window.releaseRead);
confirmBtn.click();
await until(()=>banner.dataset.planKey==="claude-code");
releaseRead();
await old;
report([banner.dataset.planKey,sentPrices]);
""",
    )
    assert result == ["claude-code", [20]]


@browser
@needs_chrome
def test_quick_plan_blocks_edit_and_dismiss_then_allows_retry(tmp_path):
    result = quick_plan_page(
        tmp_path,
        """
window.holdSave=window.failSave=true;
price.value="22.15";
price.dispatchEvent(new Event("input",{bubbles:true}));
confirmBtn.click();
await until(()=>window.releaseSave);
const locked=[price.readOnly,dismiss.disabled,confirmBtn.disabled];
dismiss.click();
releaseSave();
await until(()=>!state.savingQuickPlan);
const retry=[price.isConnected,price.value,price.readOnly,dismiss.disabled,confirmBtn.disabled,
             document.getElementById("quickPlanError")?.textContent];
window.holdSave=window.failSave=false;
confirmBtn.click();
await until(()=>banner.dataset.planKey==="claude-code");
report({locked,retry,sentPrices});
""",
    )
    assert result == {
        "locked": [True, True, True],
        "retry": [True, "22.15", False, False, False, "Save failed"],
        "sentPrices": [22.15, 22.15],
    }


@browser
@needs_chrome
def test_refresh_retries_failed_suggestion_without_waiting_a_minute(tmp_path):
    result = quick_plan_page(
        tmp_path,
        """
window.failRead=true;
await checkSuggestedPlan(true);
plansToTry.shift();
window.failRead=false;
document.getElementById("refreshBtn").click();
await until(()=>banner.dataset.planKey==="claude-code");
report([banner.dataset.planKey,sentPrices]);
""",
    )
    assert result == ["claude-code", []]


def test_plan_retry_after_lost_confirmation_uses_local_month_once(tmp_path):
    from datetime import UTC, date, datetime

    from spend_app.db import connect, initialize
    from spend_app.plan_service import apply_mutation, list_plans
    from spend_app.setup_checks import plan_suggestions
    from tests_spend.test_h10_ops_hud import FakeClient

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 1, 2, 30, tzinfo=UTC).astimezone(tz)

    db = tmp_path / "plans.db"
    initialize(db)
    client = FakeClient()
    bridge = DesktopBridge(client)
    today = date(2026, 12, 31)
    rows = [{"key": "claude-code", "meter": {"state": "ok"}}]
    with (
        connect(db) as conn,
        patch("spend_app.wealthfront.ops_bridge.datetime", Clock),
        patch("spend_app.setup_checks.datetime", Clock),
        patch(
            "spend_app.setup_checks._plan_hint", return_value=("Claude Pro", 20, "test")
        ),
    ):
        suggestion = plan_suggestions(conn, rows, "America/New_York")["suggestions"][0]

        def save(path, body):
            result = apply_mutation(conn, body, today)
            conn.commit()
            if len(client.requests) == 1:
                raise OSError("reply lost after commit")
            return result

        client.routes["/api/subscriptions"] = save
        assert not bridge.confirm_suggested_plan(suggestion)["ok"]
        assert bridge.confirm_suggested_plan(suggestion)["ok"]
        (plan,) = list_plans(conn, today)["plans"]
        assert plan["terms"][0]["start_date"] == "2026-12-01"
        assert client.requests[0] == client.requests[1]

        # A price change doesn't cover a second measured account.
        apply_mutation(
            conn,
            {
                "operation": "schedule",
                "request_id": "next-month",
                "plan_id": plan["id"],
                "expected_version": 1,
                "effective_date": "2027-01-10",
                "values": {"amount_usd": "22", "cadence": "monthly"},
            },
            today,
        )
        rows.append({"key": "claude-code-work", "meter": {"state": "ok"}})
        data = plan_suggestions(conn, rows, "America/New_York")
        assert [item["amount_usd"] for item in data["active"]] == [20]
        assert [item["lane"] for item in data["suggestions"]] == ["claude-code-work"]


@browser
@needs_chrome
def test_managed_plan_draft_and_failed_post_save_refresh(tmp_path):
    from tests_spend.test_d2_full_window import PLAN_SETTINGS_API

    result = probe(
        build_page(
            init={"demo": False},
            api_js=PLAN_SETTINGS_API
            + """
rejectFirst=false;
api.get_setup_check=async()=>({ok:true,check:{plans:{suggestions:[{
  lane:"codex",tool_key:"codex",name:"Starter",amount_usd:20,cadence:"monthly"
}]}}});
""",
            probe="""
const banner=document.getElementById("hudQuickPlan");
await until(()=>banner.dataset.planKey==="codex");
await openSettings("plans");
await until(()=>document.getElementById("addPlanBtn"));
document.getElementById("addPlanBtn").click();
const form=()=>document.getElementById("planEditor");
form().elements.name.value="My draft";
form().elements.amount_usd.value="42.25";
setSettingsTab("general");
setSettingsTab("plans");
closeSettings(false);
await openSettings("plans");
const draft=[form().elements.name.value,form().elements.amount_usd.value];
const api=window.pywebview.api;
api.get_setup_check=api.get_plan_settings=api.fetch_usage=async()=>({ok:false});
form().requestSubmit();
await until(()=>state.report.plans?.pending && !state.planSettings.loading);
report({draft,hidden:banner.hidden,saves:window.planChanges.length,
  pending:!!state.report.plans?.pending,rows:document.getElementById("plansList").childElementCount});
""",
        ),
        380,
        tmp_path,
    )
    assert result == {
        "draft": ["My draft", "42.25"],
        "hidden": True,
        "saves": 1,
        "pending": True,
        "rows": 0,
    }
