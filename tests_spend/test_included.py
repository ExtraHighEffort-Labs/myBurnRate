"""The "What's included?" card on Spend: separate gaps, and never a claim of completeness."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest

from spend_app.db import UnpricedUsageEvent, connect, initialize, upsert_unpriced_event
from spend_app.native_desktop import demo_report
from spend_app.native_usage import usage_report
from spend_app.pricing import PricingEngine
from spend_app.sync import apply_sync_push
from tests_spend.test_api import make_settings
from tests_spend.test_page_math import plain, run_page

NOW = datetime(2026, 12, 7, 12, tzinfo=UTC)
CARDS = """provider: northwind
exactness: derived
source_policy: owner-asserted
prices:
"""
CARD = """  - model_key: northwind:{model}
    input_per_mtok: 2.00
    cached_input_per_mtok: 0.20
    cache_write_per_mtok: 2.50
    output_per_mtok: 8.00
    effective_from: 2026-11-03T00:00:00Z
    source_url: https://docs.example.com/pricing
    source_note: Invented for this test.
"""
NOTHING_MISSED = "This covers recorded usage only. It cannot show usage that was never read."
SPOKE = {"role": "spoke", "pendingEvents": 0, "lastError": None, "circuitOpen": False, "failing": False}

# Opens the card as the button does, answers the one diagnostics read, and returns each section's text.
OPEN = """
const read = async () => { for (let i = 0; i < 6; i++) await null; };
let reads = 0;
window.pywebview.api.get_diagnostics_data = async () => { reads++; return fixture.diagnostics || { ok: true, freshness: { issues: [] } }; };
const sheet = document.getElementById("sheet");
sheet.showModal = () => { sheet.open = true; };
sheet.close = () => { sheet.open = false; card.live = null; };
sheet.contains = () => true;
document.activeElement = sheet;
document.getElementById("opsMenu").close = () => {};
document.getElementById("heroTitle").textContent = "Today";
document.getElementById("scopeLabel").textContent = "All computers";
Object.assign(state, fixture.state || {});
state.report = fixture.report;
"""
API = ("get_diagnostics_data", "refresh_pricing", "trigger_sync", "restart_service", "get_usage_coverage")


def sections(markup: str) -> dict[str, str]:
    return {
        plain(title): plain(re.sub(r"(</(?:p|div|li|span|strong|button)>)", r"\1 ", body))
        for title, body in re.findall(r'<section class="included-part"><h3>(.*?)</h3>(.*?)</section>', markup, re.DOTALL)
    }


def open_card(tmp_path, report, *, api=API, **fixture):
    out = run_page(
        tmp_path,
        OPEN + "openIncluded(); const first = sheet.innerHTML; return read().then(() => ({ first, html: sheet.innerHTML, reads }));",
        fixture={"report": report, **fixture},
        api=api,
    )
    assert NOTHING_MISSED in plain(out["html"])
    assert not re.search(r"complete(?!d)\b|\d%", plain(out["html"]).replace("incomplete", "").replace("Incomplete", ""))
    return out


def shown(tmp_path, report, **fixture) -> dict[str, str]:
    return sections(open_card(tmp_path, report, **fixture)["html"])


def _pricing(folder, *models):
    folder.mkdir()
    (folder / "northwind.yaml").write_text(CARDS + "".join(CARD.format(model=m) for m in models), encoding="utf-8")
    return PricingEngine.load(folder)


def _event(connection, raw_id, model, *, complete=True):
    upsert_unpriced_event(
        connection,
        UnpricedUsageEvent(
            source="synthetic", tool_key="northwind", model_key=f"northwind:{model}",
            occurred_at="2026-12-07T11:00:00Z", session_id=None, project=None,
            input_tokens=100, cached_input_tokens=0, cache_write_tokens=0, cache_write_1h_tokens=0,
            output_tokens=10, reasoning_tokens=0, unclassified_tokens=0, telemetry_complete=complete,
            cost_usd=None, raw_id=raw_id, ingested_at="2026-12-07T11:00:00Z",
        ),
    )


def _push(settings, pricing, now):
    apply_sync_push(
        settings.database_path, pricing, machine_id="machine-test", now=now,
        body={"machine": {"name": "Northwind <laptop>", "os": "test"},
              "usageEvents": [], "unpricedEvents": [], "sessions": [], "quotas": []},
    )


def test_a_missing_price_and_an_offline_computer_clear_separately(tmp_path):
    settings = make_settings(tmp_path / "usage.db")
    initialize(settings.database_path)
    before, after = _pricing(tmp_path / "before", "known"), _pricing(tmp_path / "after", "known", "new")
    with connect(settings.database_path) as connection:
        _event(connection, "a", "known")
        _event(connection, "b", "new")
    _push(settings, before, NOW - timedelta(minutes=10))

    def card(pricing):
        report = usage_report(settings, pricing, now=NOW, period="today")
        assert report["total"]["incompleteEvents"] == 0
        return report["total"]["pendingRateEvents"], shown(tmp_path, report)

    def missing_price(parts):
        return "No price for the model 1" in parts["Recorded events"] and "1 event" in parts["Recorded events"]

    def offline(parts):
        return "Northwind <laptop> Last seen 10m ago" in parts.get("Offline computers", "")

    pending, parts = card(before)
    assert pending == 1 and missing_price(parts) and offline(parts)
    assert "Refresh pricing" in parts["Recorded events"] and "Open Computers" in parts["Offline computers"]

    pending, parts = card(after)
    assert pending == 0 and offline(parts)
    assert parts["Recorded events"] == "Recorded 2 With a price 2 Every recorded event has a price."

    _push(settings, before, NOW)
    pending, parts = card(before)
    assert pending == 1 and missing_price(parts)
    assert parts["Computers"] == "No computer in this view is offline."


def test_incomplete_counts_are_their_own_gap_even_when_priced(tmp_path):
    from spend_app.native_usage import _add, _empty, _merge_parts, _public

    settings = make_settings(tmp_path / "usage.db")
    initialize(settings.database_path)
    pricing = _pricing(tmp_path / "cards", "known")
    with connect(settings.database_path) as connection:
        _event(connection, "a", "known")
        _event(connection, "b", "known", complete=False)
    report = usage_report(settings, pricing, now=NOW, period="today")
    for row in (report["total"], report["tools"][0], report["tools"][0]["models"][0]):
        assert (row["pricedEvents"], row["unpricedEvents"], row["pendingRateEvents"], row["incompleteEvents"]) == (1, 1, 0, 1)
    parts = shown(tmp_path, report)
    assert "Refresh pricing" not in parts["Recorded events"]
    assert "The others have incomplete token counts." in parts["Recorded events"]
    assert "Events 1" in parts["Incomplete token counts"]
    assert "1 event could not be given a price because of this." in parts["Incomplete token counts"]

    # A tool's own amount can price an event whose counts are incomplete.
    priced, both = _empty(), _empty()
    tokens = dict.fromkeys(("tokens", "input", "cached", "writes", "output", "unclassified"), 1)
    _add(priced, {**tokens, "telemetryComplete": False}, both["knownValue"])
    _merge_parts(both, priced)
    _merge_parts(both, priced)
    total = _public(both)
    assert (total["pricedEvents"], total["pendingRateEvents"], total["incompleteEvents"]) == (2, 0, 2)
    report = {**report, "total": total, "tools": []}
    parts = shown(tmp_path, report)
    assert "Every recorded event has a price." in parts["Recorded events"]
    assert "Events 2" in parts["Incomplete token counts"] and "could not be given" not in parts["Incomplete token counts"]


def _report(total=None, **extra):
    base = {"events": 3, "pricedEvents": 3, "unpricedEvents": 0, "pendingRateEvents": 0, "incompleteEvents": 0,
            "telemetryComplete": True, "complete": True}
    return {"scope": "all-computers", "total": {**base, **(total or {})}, "tools": [],
            "machines": [{"id": "local", "name": "Desk", "isLocal": True, "online": True}], **extra}


def _without(report, *keys):
    return {**report, "total": {k: v for k, v in report["total"].items() if k not in keys}}


def test_an_older_server_leaves_the_split_unknown(tmp_path):
    old = _report({"pricedEvents": 1, "unpricedEvents": 2, "telemetryComplete": False}, tools=[
        {"key": "northwind", "name": "Northwind", "models": [{"key": "n", "name": "<b>New", "unpricedEvents": 2}]}])
    parts = shown(tmp_path, _without(old, "pendingRateEvents", "incompleteEvents"))
    assert "Without a value 2 <b>New · Northwind 2 events" in parts["Recorded events"]
    assert "How many is not known." in parts["Incomplete token counts"]

    bare = _without(_report(), "pendingRateEvents", "incompleteEvents", "unpricedEvents", "pricedEvents", "telemetryComplete")
    parts = shown(tmp_path, bare)
    assert parts["Recorded events"] == "Recorded 3 How many of them have a price is not known."
    assert parts["Incomplete token counts"] == "Not known for this selection."


def test_a_missing_or_partial_computer_list_is_unknown(tmp_path):
    report = _report()
    del report["machines"]
    assert shown(tmp_path, report)["Computers"] == "Could not check which computers are online."
    parts = shown(tmp_path, _report(machines=[{"id": "x", "name": "Shed"}]))
    assert parts["Computers"] == "Shed Not known"


def test_the_selected_tool_uses_its_own_row(tmp_path):
    row = {"events": 4, "pricedEvents": 3, "unpricedEvents": 1, "pendingRateEvents": 1, "incompleteEvents": 0}
    report = _report(tools=[{"key": "northwind", "name": "Northwind", **row, "models": [{"key": "n", "name": "New", **row}]}])
    out = open_card(tmp_path, report, state={"tool": "northwind"})
    assert "Today · All computers · Northwind" in plain(out["html"])
    parts = sections(out["html"])
    assert parts["Recorded events"].startswith("Recorded 4 With a price 3 No price for the model 1 New 1 event")
    assert "every tool, not only the selected one" in parts["Sources on this computer"]

    parts = shown(tmp_path, report, state={"tool": "contoso"})
    assert parts["Recorded events"] == "No usage is recorded for this selection."
    assert "Incomplete token counts" not in parts


def test_a_more_range_reads_the_summary_and_says_what_it_cannot_split(tmp_path):
    more = """
    window.pywebview.api.fetch_analytics_summary = async () => ({ ok: false });
    state.analyticsWindow = "1mo";
    """
    script = OPEN + more + """
    const views = [includedView().body];
    state.h9SummaryScope = h9ScopeKey();
    for (const totals of fixture.totals) { state.h9Summary = { totals }; views.push(includedView().body); }
    return views;
    """
    views = run_page(tmp_path, script, api=(*API, "fetch_analytics_summary"), fixture={"report": _report(), "totals": [
        {"records": 9, "unpricedTokens": 50, "unpricedModels": [{"modelKey": "n", "name": "New", "records": 2}]},
        {"records": 9, "unpricedTokens": 0, "unpricedModels": []},
        {"records": 9, "unpricedTokens": 50, "unpricedModels": []},
        {"records": 9},
    ]})
    loading, gap, priced, unnamed, bare = map(sections, views)
    assert "has not loaded yet" in loading["Recorded events"]
    assert "Recorded 9 Without a value 2 New 2 events" in gap["Recorded events"]
    assert "does not count them separately" in gap["Incomplete token counts"]
    assert "Every recorded event has a price." in priced["Recorded events"]
    for parts in (unnamed, bare):
        assert "is not known" in parts["Recorded events"]


def test_sources_are_read_once_and_failures_are_not_called_fine(tmp_path):
    issues = [
        {"kind": "source", "key": "openrouter", "name": "OpenRouter", "short": "OpenRouter", "state": "failed", "severity": "warn",
         "ageSeconds": 7200, "detail": "The key was rejected."},
        {"kind": "source", "key": "codex_local", "name": "Codex", "short": "Codex", "state": "stale", "severity": "warn",
         "ageSeconds": None, "detail": "<i>Old</i>"},
        {"kind": "lane", "key": "codex:weekly", "short": "Codex weekly", "state": "held", "severity": "warn", "detail": "A limit"},
    ]
    out = open_card(tmp_path, _report(), diagnostics={"ok": True, "freshness": {"issues": issues}})
    assert out["reads"] == 1
    assert sections(out["first"])["Sources on this computer"] == "Checking…"
    text = sections(out["html"])["Sources on this computer"]
    assert "OpenRouter Failed The key was rejected. Last read 2h ago." in text
    assert "Codex Out of date <i>Old</i>" in text and "A limit" not in text
    assert 'data-do="included:key:openrouter"' in out["html"] and 'data-do="included:sources"' in out["html"]

    for diagnostics in ({"ok": False, "error": "no"}, {"ok": True, "freshness": None}):
        assert shown(tmp_path, _report(), diagnostics=diagnostics)["Sources on this computer"] == "Could not check. Try again"
    warming = {"kind": "ingest", "key": "local-ingest", "state": "warming", "severity": "info", "detail": ""}
    text = shown(tmp_path, _report(), diagnostics={"ok": True, "freshness": {"issues": [warming]}})["Sources on this computer"]
    assert "Still reading your tools" in text and "No source failed" not in text


def test_an_older_answer_never_replaces_a_newer_one(tmp_path):
    out = run_page(tmp_path, OPEN + """
    const answers = [];
    window.pywebview.api.get_diagnostics_data = () => new Promise(done => answers.push(done));
    openIncluded();
    fixIncluded("check");
    return read().then(() => {
      answers[1]({ ok: true, freshness: { issues: [] } });
      return read();
    }).then(() => { answers[0]({ ok: false }); return read(); }).then(() => [answers.length, sheet.innerHTML]);
    """, fixture={"report": _report()}, api=API)
    assert out[0] == 2
    assert sections(out[1])["Sources on this computer"] == "No source failed or is out of date."


def test_waiting_events_are_separate_from_a_stuck_sync(tmp_path):
    hub = {"localMachineId": "me", "machines": [{"id": "me", "name": "Desk", "online": True}, {"id": "other", "name": "Shed", "online": True}]}
    parts = shown(tmp_path, _report(**hub, sync=SPOKE))
    assert parts["Waiting to sync"] == "Events on this computer None found"
    text = shown(tmp_path, _report(**hub, sync={**SPOKE, "pendingEvents": 1000, "pendingEventsCapped": True}))["Waiting to sync"]
    assert "1,000+" in text and "after the next sync" in text and "Sync now" not in text
    assert "Sync now" in shown(tmp_path, _report(**hub, sync={**SPOKE, "failing": True}))["Waiting to sync"]
    text = shown(tmp_path, _report(**hub, sync={**SPOKE, "failing": True, "lastError": "hub_rejected"}))["Waiting to sync"]
    assert "Sign in again" in text and "Sync now" not in text
    assert "Waiting to sync" not in shown(tmp_path, _report(sync={"role": "local", "pendingEvents": 0}))
    assert shown(tmp_path, _report())["Waiting to sync"] == "Could not check."

    out = open_card(tmp_path, _report(**hub, sync=SPOKE), state={"machine": "other"})
    assert out["reads"] == 0
    parts = sections(out["html"])
    assert parts["Sources and sync"].startswith("Not shown for another computer.") and "Waiting to sync" not in parts


def test_a_price_from_the_sync_server_is_not_promised_to_change(tmp_path):
    gap = {"pricedEvents": 1, "unpricedEvents": 2, "pendingRateEvents": 2}
    note = "Your sync server prices these figures"
    assert note in shown(tmp_path, _report(gap, localMachineId="me"))["Recorded events"]
    assert note not in shown(tmp_path, _report(gap))["Recorded events"]
    assert "saved copy from your sync server, read 5m ago" in shown(
        tmp_path, _report(localMachineId="me", hubCached=True, hubCacheAgeSeconds=300))["Recorded events"]


@pytest.mark.parametrize("scope", ["local-fallback", "unavailable"])
def test_a_missing_server_is_named(tmp_path, scope):
    report = _report({"events": 0}, scope=scope, warning="Check your sync server.", sync={**SPOKE, "failing": True})
    out = open_card(tmp_path, report, state={"machine": "other" if scope == "unavailable" else "all"})
    assert "Check your sync server." in plain(out["html"])
    assert "Sync now" in sections(out["html"])["Waiting to sync"]
    if scope == "unavailable":
        assert set(sections(out["html"])) == {"Waiting to sync"}
    else:
        assert "Today · This computer only" in plain(out["html"])


def test_the_sample_and_an_empty_window_open_safely(tmp_path):
    parts = shown(tmp_path, demo_report(), state={"demo": True})
    assert "Every recorded event has a price." in parts["Recorded events"]
    assert "Waiting to sync" not in parts
    assert "Your usage has not loaded yet." in plain(open_card(tmp_path, None)["html"])


def test_page_actions_close_the_card_first_and_a_refresh_repaints_it(tmp_path):
    out = run_page(tmp_path, OPEN + """
    const seen = [];
    const note = name => (...args) => { seen.push([name, sheet.open, ...args]); };
    window.openRecoverySignIn = note("signin");
    window.openUpdateApiKey = note("key");
    window.openDiagnostics = note("counted");
    return (async () => {
      for (const what of ["signin", "key:openrouter", "counted"]) { openIncluded(); await fixIncluded(what); }
      openIncluded();
      window.triggerRefreshPricing = async () => { state.report = fixture.fixed; };
      const before = sheet.innerHTML;
      await fixIncluded("prices");
      await read();
      return { seen, before, after: sheet.innerHTML, reads };
    })();
    """, fixture={"report": _report({"pricedEvents": 1, "unpricedEvents": 2, "pendingRateEvents": 2}), "fixed": _report()}, api=API)
    assert out["seen"] == [["signin", False], ["key", False, "openrouter"], ["counted", False, {"coverage": True, "from": "includedBtn"}]]
    assert "No price for the model 2" in sections(out["before"])["Recorded events"]
    assert "Every recorded event has a price." in sections(out["after"])["Recorded events"]
    assert out["reads"] == 4  # one per opening, none for the price refresh
