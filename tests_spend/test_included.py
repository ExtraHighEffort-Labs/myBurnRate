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


def checks(markup: str) -> dict[str, tuple[str, str, list[str]]]:
    """Each line of the list: its title, and (what kind it is, the text below it, what its button does)."""
    listed = markup.split('<ul class="checks">')[1]
    return {
        plain(title): (kind, plain(rest.split("<button")[0].replace("<", " <")).strip(), re.findall(r'data-do="included:(.*?)"', rest))
        for kind, title, rest in re.findall(
            r'<li class="check is-(\w+)".*?<b>(.*?)</b>(.*?)(?=<li class="check is-|<p class="(?:help|included-limit)")', listed, re.DOTALL)
    }


def gaps(found) -> list[str]:
    return [title for title, (kind, _line, _fix) in found.items() if kind == "gap"]


def verdict(markup: str) -> str:
    return plain(re.search(r'<h2 class="verdict">(.*?)</h2>', markup)[1])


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


def shown(tmp_path, report, **fixture):
    return checks(open_card(tmp_path, report, **fixture)["html"])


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

    price, offline = "1 event without a price", "Northwind <laptop> is offline"
    pending, found = card(before)
    assert pending == 1 and gaps(found) == [price, offline]
    assert found[price][2] == ["prices"] and found[offline][2] == ["computers"]
    assert "Last seen 10m ago" in found[offline][1]

    pending, found = card(after)
    assert pending == 0 and gaps(found) == [offline]
    assert found["Every recorded event has a price"][0] == "pass"

    _push(settings, before, NOW)
    pending, found = card(before)
    assert pending == 1 and gaps(found) == [price]
    assert found["No computer in this view is offline"][0] == "pass"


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
    html = open_card(tmp_path, report)["html"]
    found = checks(html)
    assert gaps(found) == ["1 event with incomplete token counts"]
    assert "Real usage may be higher. A pricing refresh cannot fix this." in found["1 event with incomplete token counts"][1]
    assert "It has no value, so the API value leaves it out." in found["1 event with incomplete token counts"][1]
    assert "Every recorded event has a price" not in found and "1 of 2 recorded events has a price" in plain(html)

    # A tool's own amount can price an event whose counts are incomplete.
    priced, both = _empty(), _empty()
    tokens = dict.fromkeys(("tokens", "input", "cached", "writes", "output", "unclassified"), 1)
    _add(priced, {**tokens, "telemetryComplete": False}, both["knownValue"])
    _merge_parts(both, priced)
    _merge_parts(both, priced)
    total = _public(both)
    assert (total["pricedEvents"], total["pendingRateEvents"], total["incompleteEvents"]) == (2, 0, 2)
    report = {**report, "total": total, "tools": []}
    found = shown(tmp_path, report)
    assert found["Every recorded event has a price"][0] == "pass" and gaps(found) == ["2 events with incomplete token counts"]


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
    found = shown(tmp_path, _without(old, "pendingRateEvents", "incompleteEvents"))
    assert gaps(found) == ["2 events without a value", "Some token counts are incomplete"]
    assert "<b>New · Northwind. A price or part of the token counts is missing." in found["2 events without a value"][1]

    bare = _without(_report(), "pendingRateEvents", "incompleteEvents", "unpricedEvents", "pricedEvents", "telemetryComplete")
    html = open_card(tmp_path, bare)["html"]
    found = checks(html)
    assert found["How many events have a price is not known"][0] == "open"
    assert found["Whether token counts are incomplete is not known"][0] == "open"
    # Without the numbers there is no bar, and nothing is called fine.
    assert "share-bar" not in html and verdict(html) == "Nothing found, but not all is known"


def test_a_missing_or_partial_computer_list_is_unknown(tmp_path):
    report = _report()
    del report["machines"]
    assert shown(tmp_path, report)["Which computers are online is not known"][0] == "open"
    found = shown(tmp_path, _report(machines=[{"id": "x", "name": "Shed"}]))
    assert found["Whether Shed is online is not known"][0] == "open"


def test_the_verdict_counts_gaps_and_promises_nothing(tmp_path):
    hub = {"localMachineId": "me", "machines": [{"id": "me", "name": "Desk", "online": True}], "sync": SPOKE}
    assert verdict(open_card(tmp_path, _report(**hub))["html"]) == "Nothing known is missing"
    away = {**hub, "machines": [{"id": "a", "name": "A", "online": False}, {"id": "b", "name": "B", "online": False}]}
    out = open_card(tmp_path, _report(**away))
    assert verdict(out["html"]) == "2 things to check"
    # Problems come first, and one button is enough for both computers.
    assert list(checks(out["html"]))[:2] == ["A is offline", "B is offline"]
    assert [fix for _kind, _line, fix in checks(out["html"]).values() if fix] == [["computers"]]
    assert verdict(open_card(tmp_path, _report(**hub))["first"]) == "Checking…"
    one = {**hub, "machines": away["machines"][:1]}
    assert verdict(open_card(tmp_path, _report(**one))["html"]) == "1 thing to check"


def test_the_selected_tool_uses_its_own_row(tmp_path):
    row = {"events": 4, "pricedEvents": 3, "unpricedEvents": 1, "pendingRateEvents": 1, "incompleteEvents": 0}
    report = _report(tools=[{"key": "northwind", "name": "Northwind", **row, "models": [{"key": "n", "name": "New", **row}]}])
    out = open_card(tmp_path, report, state={"tool": "northwind"})
    assert "Today · All computers · Northwind" in plain(out["html"])
    assert checks(out["html"])["1 event without a price"][1].startswith("New.")
    assert "3 of 4 recorded events have a price" in plain(out["html"])
    assert "not only the selected one" in plain(out["html"])

    found = shown(tmp_path, report, state={"tool": "contoso"})
    assert found["No usage is recorded for this selection"][0] == "open"
    assert not any("token counts" in title for title in found)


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
        {"records": 9, "unpricedTokens": 0, "unpricedModels": [], "trackedValue": 3},
        {"records": 9, "unpricedTokens": 50, "unpricedModels": [], "trackedValue": 3},
        {"records": 9, "trackedValue": 3},
        {"records": 9, "trackedValue": None},
    ]})
    loading, gap, priced, unnamed, bare, partial = map(checks, views)
    assert loading["Prices are not known yet"][0] == "open"
    assert gaps(gap) == ["2 events without a value"] and gap["2 events without a value"][1].startswith("New.")
    assert gap["Incomplete token counts are not listed for this range"][0] == "open"
    assert priced["Every recorded event has a price"][0] == "pass"
    for found in (unnamed, bare):
        assert found["How many events have a price is not known"][0] == "open"
    assert gaps(partial) == ["Some usage has no known price"]


def test_both_kinds_of_missing_value_add_up_and_name_their_models(tmp_path):
    def model(name, pending, lost):
        return {"key": name, "name": name, "unpricedEvents": pending + lost, "pendingRateEvents": pending}
    row = {"events": 100, "pricedEvents": 90, "unpricedEvents": 10, "pendingRateEvents": 3, "incompleteEvents": 8, "complete": False}
    tools = [{"key": "n", "name": "Northwind", **row, "models": [model("New", 3, 1), model("Old", 0, 4), model("<b>Odd", 0, 2)]}]
    html = open_card(tmp_path, _report(row, tools=tools))["html"]
    found = checks(html)
    assert gaps(found) == ["3 events without a price", "8 events with incomplete token counts"]
    assert "New · Northwind." in found["3 events without a price"][1]
    assert "90 of 100 recorded events have a price. 7 more have no value because their token counts are incomplete." in plain(html)
    assert "7 of them have no value, so the API value leaves them out." in found["8 events with incomplete token counts"][1]
    assert html.count("share-bar") == 1 and 'data-fold="incomplete"' in html and "&lt;b&gt;Odd" in html
    # A tool's own amount can value such an event, so nothing is said to be left out.
    row = {**row, "pricedEvents": 97, "unpricedEvents": 3}
    assert "no value" not in plain(open_card(tmp_path, _report(row))["html"])


def test_a_partial_amount_always_has_a_reason_in_the_card(tmp_path):
    # The button says "May be incomplete" for these, so the card must not say every event has a price.
    for report in (_report({"complete": False}), _without(_report({"complete": False}), "unpricedEvents", "pendingRateEvents")):
        found = shown(tmp_path, report)
        assert gaps(found) == ["Some usage has no known price"]
        assert found["Some usage has no known price"][1:] == ("How much is not known.", ["prices"])
        assert "Every recorded event has a price" not in found


def test_sources_are_read_once_and_failures_are_not_called_fine(tmp_path):
    issues = [
        {"kind": "source", "key": "openrouter", "name": "OpenRouter", "short": "OpenRouter", "state": "failed", "severity": "warn",
         "ageSeconds": 7200, "detail": "The key was rejected."},
        {"kind": "source", "key": "codex_local", "name": "Codex", "short": "Codex", "state": "stale", "severity": "warn",
         "ageSeconds": 90000, "detail": "No successful read for over a day."},
        {"kind": "source", "key": "grok_local", "name": "Grok", "short": "Grok", "state": "stale", "severity": "warn",
         "ageSeconds": None, "detail": "<i>Old</i>"},
        {"kind": "lane", "key": "codex:weekly", "short": "Codex weekly", "state": "held", "severity": "warn", "detail": "A limit"},
    ]
    out = open_card(tmp_path, _report(), diagnostics={"ok": True, "freshness": {"issues": issues}})
    assert out["reads"] == 1
    assert checks(out["first"])["Checking the tools on this computer…"][0] == "busy"
    found = checks(out["html"])
    assert gaps(found) == ["OpenRouter could not be read", "Codex has not been read lately", "Grok Build has not been read lately"]
    assert found["OpenRouter could not be read"][1:] == ("Last read 2h ago. The key was rejected.", ["key:openrouter"])
    assert found["Codex has not been read lately"][1:] == ("Last read 25h ago. Newer usage may be missing.", ["sources"])
    assert found["Grok Build has not been read lately"][1] == "<i>Old</i>"

    for diagnostics in ({"ok": False, "error": "no"}, {"ok": True, "freshness": None}):
        found = shown(tmp_path, _report(), diagnostics=diagnostics)
        assert found["The tools on this computer could not be checked"] == ("open", "", ["check"])
    warming = {"kind": "ingest", "key": "local-ingest", "state": "warming", "severity": "info", "detail": ""}
    found = shown(tmp_path, _report(), diagnostics={"ok": True, "freshness": {"issues": [warming]}})
    assert found["Still reading your tools after the service started"][0] == "open"
    assert "No tool on this computer failed or is overdue" not in found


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
    assert checks(out[1])["No tool on this computer failed or is overdue"][0] == "pass"


def test_waiting_events_are_separate_from_a_stuck_sync(tmp_path):
    hub = {"localMachineId": "me", "machines": [{"id": "me", "name": "Desk", "online": True}, {"id": "other", "name": "Shed", "online": True}]}
    assert shown(tmp_path, _report(**hub, sync=SPOKE))["Nothing found waiting to sync"][0] == "pass"
    found = shown(tmp_path, _report(**hub, sync={**SPOKE, "pendingEvents": 1000, "pendingEventsCapped": True}))
    # Waiting for the next sync is normal, so it is no gap.
    assert found["1,000+ events are waiting to sync"] == ("open", "These events can be from any date and join the totals after the next sync.", [])
    found = shown(tmp_path, _report(**hub, sync={**SPOKE, "failing": True}))
    assert found["Sync is not working"][0] == "gap" and found["Sync is not working"][2] == ["sync"]
    found = shown(tmp_path, _report(**hub, sync={**SPOKE, "failing": True, "pendingEvents": 1, "lastError": "hub_rejected"}))
    assert found["1 event is waiting to sync"][2] == ["signin"]
    assert not any("sync" in title for title in shown(tmp_path, _report(sync={"role": "local", "pendingEvents": 0})))
    assert shown(tmp_path, _report())["What waits to sync could not be checked"][0] == "open"

    out = open_card(tmp_path, _report(**hub, sync=SPOKE), state={"machine": "other"})
    assert out["reads"] == 0
    found = checks(out["html"])
    assert found["Sources and sync are not shown for another computer"][0] == "open"
    assert "Nothing found waiting to sync" not in found


def test_a_price_from_the_sync_server_is_not_promised_to_change(tmp_path):
    gap = {"pricedEvents": 1, "unpricedEvents": 2, "pendingRateEvents": 2}
    note = "Your sync server prices these figures"
    assert note in shown(tmp_path, _report(gap, localMachineId="me"))["2 events without a price"][1]
    assert note not in shown(tmp_path, _report(gap))["2 events without a price"][1]
    assert "saved copy from your sync server, read 5m ago" in plain(open_card(
        tmp_path, _report(localMachineId="me", hubCached=True, hubCacheAgeSeconds=300))["html"])


@pytest.mark.parametrize("scope", ["local-fallback", "unavailable"])
def test_a_missing_server_is_named(tmp_path, scope):
    report = _report({"events": 0}, scope=scope, warning="Check your sync server.", sync={**SPOKE, "failing": True})
    out = open_card(tmp_path, report, state={"machine": "other" if scope == "unavailable" else "all"})
    assert "Check your sync server." in plain(out["html"])
    found = checks(out["html"])
    assert found["Sync is not working"][2] == ["sync"]
    if scope == "unavailable":
        assert gaps(found) == list(found) == ["This computer’s usage could not be read", "Sync is not working"]
    else:
        assert "Only this computer is counted" in gaps(found)
        assert "Today · This computer only" in plain(out["html"])


def test_the_sample_and_an_empty_window_open_safely(tmp_path):
    found = shown(tmp_path, demo_report(), state={"demo": True})
    assert "Every recorded event has a price" in found and not any("wait" in title for title in found)
    assert list(checks(open_card(tmp_path, None)["html"])) == ["Your usage has not loaded yet"]


def test_page_actions_close_the_card_first_and_a_refresh_repaints_it(tmp_path):
    out = run_page(tmp_path, OPEN + """
    const seen = [];
    const note = name => (...args) => { seen.push([name, sheet.open, ...args]); };
    window.openRecoverySignIn = note("signin");
    window.openUpdateApiKey = note("key");
    window.openDiagnostics = note("counted");
    openSettings = note("settings");
    return (async () => {
      for (const what of ["signin", "key:openrouter", "counted", "computers"]) { openIncluded(); await fixIncluded(what); }
      openIncluded();
      window.triggerRefreshPricing = async () => { state.report = fixture.fixed; };
      const before = sheet.innerHTML;
      await fixIncluded("prices");
      await read();
      return { seen, before, after: sheet.innerHTML, reads };
    })();
    """, fixture={"report": _report({"pricedEvents": 1, "unpricedEvents": 2, "pendingRateEvents": 2}), "fixed": _report()}, api=API)
    assert out["seen"] == [["signin", False], ["key", False, "openrouter"], ["counted", False, {"coverage": True, "from": "includedBtn"}], ["settings", False, "computers"]]
    assert "2 events without a price" in checks(out["before"])
    assert "Every recorded event has a price" in checks(out["after"])
    assert out["reads"] == 5  # one per opening, none for the price refresh


def test_the_button_says_when_the_report_itself_shows_a_gap(tmp_path):
    out = run_page(tmp_path, OPEN + """
    const marks = [];
    const button = document.getElementById("includedBtn");
    let marked;
    button.classList.toggle = (name, on) => { marked = on; };
    for (const [report, ...args] of fixture.reports) { state.report = report; markIncluded(...args); marks.push([marked, button.textContent]); }
    return marks;
    """, fixture={"report": None, "reports": [
        [_report(), False, True], [_report(), True, True], [_report(), True, False],
        [_report(scope="local-fallback"), False, True], [None, False, False],
        # A closed laptop is normal, so it is listed in the card and not flagged here.
        [_report(machines=[{"id": "x", "name": "Shed", "online": False}]), False, True]]}, api=API)
    quiet = [False, "What’s included?"]
    assert out == [quiet, [True, "May be incomplete"], [True, "Why unpriced?"], [True, "May be incomplete"], quiet, quiet]
