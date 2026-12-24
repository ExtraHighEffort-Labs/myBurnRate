"""The 440 x 640 full window: limits first, provider cards, profiles and states, light and dark."""

from __future__ import annotations

import re

import pytest

from spend_app.wealthfront_window import merge_provider_entries
from tests_spend.d2_fixtures import OVERVIEW, _pace, _window, d2_report
from tests_spend.test_h9_desktop_analytics import _h9_api_js
from tests_spend.test_wealthfront_ui import (
    FAST,
    build_page,
    needs_chrome,
    probe,
)

browser = pytest.mark.browser


def test_disabled_profile_hides_local_capacity_and_history_from_live_providers():
    report = {
        "tools": [
            {"key": "claude-code", "tokens": 17},
            {"key": "claude-code-work", "tokens": 23},
        ]
    }
    hud = {
        "capacity": [
            {"providerKey": "claude-code", "rows": [{"source": "sync:desk:usage"}]}
        ]
    }
    connections = [
        {
            "source": "claude_local",
            "profiles": [
                {"key": "default", "state": "disabled"},
                {"key": "claude-code-work", "state": "receiving"},
            ],
        }
    ]
    scopes = {"connections": connections, "local_machine_id": "desk"}
    assert [
        row["key"] for row in merge_provider_entries(report, hud=hud, **scopes)
    ] == ["claude-code-work"]
    assert report["tools"][0] == {"key": "claude-code", "tokens": 17}
    hud["capacity"][0]["rows"][0]["source"] = "sync:laptop:usage"
    assert {
        row["key"] for row in merge_provider_entries(report, hud=hud, **scopes)
    } == {"claude-code", "claude-code-work"}
    assert [
        row["key"]
        for row in merge_provider_entries(report, hud=hud, machine="desk", **scopes)
    ] == ["claude-code-work"]


def test_removed_profile_does_not_reappear_from_cached_quota_or_old_usage():
    report = {"tools": [{"key": "claude-code-work", "tokens": 23}]}
    hud = {
        "capacity": [
            {"providerKey": "claude-code-work", "rows": [{"source": "sync:desk:usage"}]}
        ]
    }
    connections = [
        {
            "source": "claude_local",
            "profiles": [{"key": "default", "state": "receiving"}],
            "removedProfileKeys": ["claude-code-work"],
        }
    ]
    assert (
        merge_provider_entries(
            report, hud=hud, connections=connections, local_machine_id="desk"
        )
        == []
    )
    connections[0]["profiles"].append({"key": "claude-code-work", "state": "receiving"})
    assert [
        p["key"]
        for p in merge_provider_entries(
            report, hud=hud, connections=connections, local_machine_id="desk"
        )
    ] == ["claude-code-work"]



@needs_chrome
@browser
def test_configured_codex_speed_is_labeled_as_local_preference(tmp_path):
    report = d2_report()
    report["providers"][1]["configuredSpeed"] = "ultrafast"
    script = OVERVIEW + "report([toolCard('codex').data, toolCard('grok').data]);"
    html = build_page(report=report, pref="dark", probe=script, extra_css=FAST)
    codex, grok = probe(html, 380, tmp_path, height=520)
    assert codex["Default speed on this PC"] == "Ultrafast"
    assert "Default speed on this PC" not in grok


LIMITS_PROBE = (
    OVERVIEW
    + """
report({
  tools: shownTools(),
  cards: Object.fromEntries(['claude-code', 'opencode-go', 'grok', 'openrouter'].map(k => [k, toolCard(k)])),
  say: [...document.querySelectorAll('#ovSay span')].map(tidy),
  then: tidy(document.getElementById('ovThen')),
  decision: tidy(document.getElementById('ovDecision')),
  title: tidy(document.getElementById('providersTitle')),
  plans: [...document.querySelectorAll('#plansList .entry')].map(e => [tidy(e.querySelector('b')), tidy(e.querySelector('small'))]),
  spoken: document.querySelector('#providerList .provider-row').getAttribute('aria-label'),
});
"""
)


@needs_chrome
@browser
def test_overview_leads_with_the_run_out_and_shows_every_tool_once(tmp_path):
    html = build_page(
        pref="dark",
        color_scheme="dark",
        report=d2_report(),
        probe=LIMITS_PROBE,
        extra_css=FAST,
    )
    r = probe(html, 440, tmp_path, height=640)

    # The tool in use that runs out leads, then the others by when they run out. The rest share the grid.
    tools = r["tools"]
    assert [(t["key"], t["place"]) for t in tools] == [
        ("claude-code", "lane"),
        ("codex", "lane"),
        ("opencode-go", "lane"),
        ("grok", "grid"),
        ("openrouter", "grid"),
    ]
    assert [t["name"] for t in tools] == ["Claude Code", "Codex", "OpenCode Go", "Grok", "Router"]
    assert [t["left"] for t in tools] == ["39% left", "62% left", "46% left", "88%", "$23.40"]
    assert [t["active"] for t in tools] == [True, False, False, False, False]
    assert all(re.match(r"^Out .*\d.*Back .*\d", t["caption"]) for t in tools[:3])
    # the real provider logos, never letters
    assert [t["logo"] for t in tools] == ["#claude", "#codex", "#opencode", "#grok", "#openrouter"]
    assert r["spoken"] == "Grok Build, 88% left"
    assert r["title"] == "Availability"

    assert r["say"][0] == "Claude Code runs out" and re.match(r"^around \d", r["say"][1])
    assert re.match(r"^1h (09|10)m left ?· ?(6[34] min|1h 0[34]m) gap", r["then"])
    assert re.match(r"^Use Grok Build until (?:[A-Z][a-z]{2} )?\d.*Preview$", r["decision"])

    claude = r["cards"]["claude-code"]
    assert claude["title"] == "Claude Code" and claude["sub"] == "Claude Max · In use now"
    assert claude["outlook"][0].startswith("Out around ") and claude["outlook"][1].startswith("Back ")
    assert [(q["name"], q["left"], q["fill"]) for q in claude["quotas"]] == [
        ("5-hour limit", "54% left", "54%"),
        ("Weekly limit", "39% left", "39%"),
    ]
    assert [(q["name"], q["left"]) for q in r["cards"]["opencode-go"]["quotas"]] == [
        ("5-hour limit", "69% left"),
        ("Weekly limit", "56% left"),
        ("Monthly limit", "46% left"),
    ]
    assert r["cards"]["grok"]["outlook"] == ["No gap in the next 7 days", "At 1.0× pace"]
    assert r["cards"]["openrouter"]["data"]["Prepaid balance"] == "$23.40"
    assert r["cards"]["openrouter"]["quotas"] == []
    assert r["plans"] == [
        ["Claude Code", "Claude Max"],
        ["Codex", "ChatGPT Pro"],
        ["OpenCode Go", "Go"],
        ["Grok Build", "SuperGrok Heavy"],
    ]


@needs_chrome
@browser
def test_codex_is_no_backup_while_its_five_hour_window_is_full(tmp_path):
    """Its weekly limit has the most room of any tool, but a full five-hour window still stops it."""
    decisions = {}
    for name, five_hour in (("weekly only", None), ("room in both", 90.0), ("five-hour full", 0.0)):
        report = d2_report()
        codex = report["providers"][1]
        codex["windows"] = [_window("weekly", "Weekly", 96.0, 100.0, pace=_pace("safe", None, None))]
        if five_hour is not None:
            codex["windows"].append(_window("5h", "5-hour", five_hour, 3.0, pace=_pace("safe", None, None) if five_hour else None))
        decisions[name] = probe(build_page(pref="dark", color_scheme="dark", report=report, probe=LIMITS_PROBE, extra_css=FAST),
                                440, tmp_path, height=640)["decision"]
    assert decisions["weekly only"].startswith("Use Codex until ")
    assert decisions["room in both"].startswith("Use Codex until ")
    assert decisions["five-hour full"].startswith("Use Grok Build until ")


TOOLS_PROBE = OVERVIEW + "report({ tools: shownTools(), say: tidy(document.getElementById('ovSay')) });"


@needs_chrome
@browser
def test_an_older_service_without_the_contract_fields_still_renders(tmp_path):
    report = d2_report("old-service")
    html = build_page(
        pref="light",
        report=report,
        probe=OVERVIEW + "report({ tools: shownTools(), cards: shownTools().map(t => toolCard(t.key)), say: tidy(document.getElementById('ovSay')) });",
        extra_css=FAST,
    )
    r = probe(html, 440, tmp_path, height=640)
    # no forecast was sent, so none is claimed, and the service's own order is kept
    keys = [p["key"] for p in report["providers"]]
    assert [t["key"] for t in r["tools"]] == keys
    assert r["say"] == "Claude Code has39% left"
    assert {t["caption"] for t in r["tools"] if t["place"] == "lane"} == {"No pace forecast yet"}
    limits = [[w for w in p["windows"] if w.get("unit") != "usd"] for p in report["providers"]]
    for card, windows in zip(r["cards"], limits):
        assert [(q["limit"], q["left"], q["fill"]) for q in card["quotas"]] == [
            (w["limitKey"], f"{round(w['remainingPct'])}% left", f"{w['remainingPct']:g}%") for w in windows
        ]
        assert card["outlook"] == (["No pace forecast yet", "Needs a few readings"] if windows else [])
    assert r["cards"][4]["notes"] == ["Runway ~42d at recent pace"]


@needs_chrome
@browser
def test_two_profiles_of_one_provider_stay_apart_in_the_services_order(tmp_path):
    html = build_page(
        pref="dark",
        color_scheme="dark",
        report=d2_report("profiles"),
        probe=TOOLS_PROBE,
        extra_css=FAST,
    )
    tools = probe(html, 440, tmp_path, height=640)["tools"]
    # the healthy Work account does not jump ahead of Codex or OpenCode Go
    assert [t["key"] for t in tools] == [
        "claude-code",
        "codex",
        "opencode-go",
        "claude-code-work",
        "grok",
        "openrouter",
    ]
    assert (tools[0]["name"], tools[3]["name"]) == ("Claude Code Personal", "Work")
    assert tools[0]["logo"] == tools[3]["logo"] == "#claude"


@needs_chrome
@browser
def test_a_tool_that_is_out_leads_and_the_healthy_account_never_hides_a_risk(tmp_path):
    """Claude Primary out, Claude Work ok, Codex soon must render out, soon, ok."""
    html = build_page(
        pref="light", report=d2_report("mixed-profiles"), probe=TOOLS_PROBE, extra_css=FAST
    )
    r = probe(html, 440, tmp_path, height=640)
    assert [t["key"] for t in r["tools"]] == ["claude-code", "codex", "claude-code-work"]
    assert r["say"].startswith("Claude Code is out")
    assert [t["left"] for t in r["tools"]] == ["Out", "50% left", "88% left"]


@needs_chrome
@browser
def test_a_saved_order_decides_the_grid_and_run_outs_stay_on_top(tmp_path):
    report = d2_report("profiles")
    saved = [p["key"] for p in report["providers"]][::-1]
    html = build_page(
        pref="light",
        report=report,
        init={"providerOrder": saved},
        probe=TOOLS_PROBE,
        extra_css=FAST,
    )
    tools = probe(html, 440, tmp_path, height=640)["tools"]
    lanes = [t["key"] for t in tools if t["place"] == "lane"]
    assert lanes == ["claude-code", "codex", "opencode-go"]
    assert [t["key"] for t in tools][3:] == [k for k in saved if k not in lanes]


FORECASTLESS_PROBE = OVERVIEW + "report({ tool: shownTools()[0], card: toolCard('lane-states'), say: tidy(document.getElementById('ovSay')) });"


@needs_chrome
@browser
def test_an_empty_limit_stops_the_tool_and_unread_pace_claims_nothing(tmp_path):
    html = build_page(
        pref="dark",
        color_scheme="dark",
        report=d2_report("lane-states"),
        probe=FORECASTLESS_PROBE,
        extra_css=FAST,
    )
    r = probe(html, 440, tmp_path, height=640)
    # Two limits are empty: the tool is out until the last of them refills, whatever the others have left.
    assert r["say"].startswith("Lane states is outuntil ")
    assert r["tool"]["left"] == "Out" and r["tool"]["caption"].startswith("Out now")
    quotas = {q["limit"]: q for q in r["card"]["quotas"]}
    assert {k: q["left"] for k, q in quotas.items()} == {
        "5h": "40% left",
        "weekly": "35% left",
        "monthly": "Out",
        "credits": "70% left",
        "extra": "Out",
    }
    assert {k: q["fill"] for k, q in quotas.items()} == {
        "5h": "40%", "weekly": "35%", "monthly": "0%", "credits": "70%", "extra": "0%",
    }
    assert [k for k, q in quotas.items() if q["out"]] == ["monthly", "extra"]
    assert not any("pace" in (q["note"] or "") for q in quotas.values())


@needs_chrome
@browser
def test_an_unavailable_provider_shows_a_dash_and_its_reason(tmp_path):
    html = build_page(
        pref="light",
        report=d2_report("unavailable"),
        probe=OVERVIEW + "report({ tool: shownTools().find(t => t.key === 'codex'), card: toolCard('codex'), spoken: toolEl('codex').querySelector('button').getAttribute('aria-label') });",
        extra_css=FAST,
    )
    r = probe(html, 440, tmp_path, height=640)
    assert (r["tool"]["place"], r["tool"]["left"]) == ("grid", "—")
    assert r["spoken"] == "Codex, No reading"
    (quota,) = r["card"]["quotas"]
    assert (quota["name"], quota["left"], quota["fill"], quota["note"]) == (
        "Weekly limit", "—", None, "Sign in to Codex to read limits",
    )


EMPTY_PROBE = (
    OVERVIEW
    + """
const button = document.querySelector('#ovThen button');
const out = {
  say: tidy(document.getElementById('ovSay')),
  then: tidy(document.getElementById('ovThen')),
  tools: shownTools().map(t => [t.place, t.left]),
  note: toolCard('claude-code').notes[0],
  dial: document.getElementById('paceGauge').getBoundingClientRect().height,
};
closeCard();
button.click();
await until(() => state.settingsOpen);
report({ ...out, settings: state.settingsOpen && state.settingsTab });
"""
)


@needs_chrome
@browser
def test_connected_but_idle_sources_wait_for_readings_with_add_a_source_as_a_link(
    tmp_path,
):
    html = build_page(
        pref="light", report=d2_report("no-limits"), probe=EMPTY_PROBE, extra_css=FAST
    )
    assert probe(html, 440, tmp_path, height=640) == {
        "say": "No limits to show yet",
        "then": "They appear after a tool reports one. Add a source",
        "tools": [["grid", "—"]] * 5,
        "note": "Waiting for fresh reading",
        "dial": 0,
        "settings": "sources",
    }


@needs_chrome
@browser
def test_an_older_service_headline_without_windows_still_lists_every_tool(tmp_path):
    html = build_page(
        pref="light", report=d2_report("summary-only"), probe=TOOLS_PROBE, extra_css=FAST
    )
    r = probe(html, 440, tmp_path, height=640)
    assert r["say"] == "No plan limits to forecast"
    assert [(t["place"], t["left"]) for t in r["tools"]][0] == ("grid", "54%")
    assert len(r["tools"]) == 5


PLANS_PROBE = """
await until(() => state.report);
document.querySelector('#viewNavBar [data-view="plans"]').click();
await until(() => state.h9Summary && document.querySelectorAll('#plansList .entry').length === 4);
const rows = [...document.querySelectorAll('#plansList .entry')].map(n => {
  const name = n.querySelector('b').textContent;
  if (n.tagName !== 'BUTTON') return name + ' ' + n.querySelector('.cost').textContent;
  n.click();
  return name + ' ' + [...document.querySelectorAll('#sheet .datum')].find(d => d.firstElementChild.textContent === 'Full price').querySelector('strong').textContent;
});
closeCard();
report({ rows, say: document.getElementById('planSay').textContent, shown: getComputedStyle(document.getElementById('plansCard')).display });
"""


@needs_chrome
@browser
def test_plans_show_their_price_from_the_analytics_summary(tmp_path):
    api_js = (
        _h9_api_js()
        + """
    var __sum = api.fetch_analytics_summary;
    api.fetch_analytics_summary = async function () {
      var res = await __sum.apply(null, arguments);
      res.summary.subscriptions = [
        { name: "Claude Max 20x", toolKey: "claude-code", amountUsd: 200, cadence: "monthly", planState: "paid" },
        { name: "ChatGPT Pro", toolKey: "codex", amountUsd: 200, cadence: "monthly", planState: "paid" },
        { name: "Cursor annual", toolKey: "cursor", amountUsd: 192.5, cadence: "annual", planState: "paid" },
        { name: "Grok free", toolKey: "grok", amountUsd: null, cadence: "monthly", planState: "no paid plan" },
      ];
      return res;
    };
    """
    )
    html = build_page(
        pref="light",
        report=d2_report(),
        api_js=api_js,
        probe=PLANS_PROBE,
        extra_css=FAST,
    )
    r = probe(html, 440, tmp_path, height=640)
    assert r["rows"] == [
        "Claude Max 20x $200/mo",
        "ChatGPT Pro $200/mo",
        "Cursor annual $192.50/yr",
        "Grok free no paid plan",
    ]
    assert re.match(r"^\d[\d.]*× plan cost$", r["say"]) and r["shown"] != "none"


PLAN_SETTINGS_API = """
const testPlans = { plans: [], authority: "local", today: "2026-09-20",
    tools: ["codex", "claude-code"], cadences: ["monthly", "annual"] };
let rejectFirst = true;
window.planChanges = [];
api.get_plan_settings = async () => ({ok: true, result: structuredClone(testPlans)});
api.change_plan = async (authority, body) => {
  window.planChanges.push({ authority, ...body });
  if (rejectFirst) { rejectFirst = false; return {ok: false, error: "Please retry"}; }
  if (body.operation === "add") {
    testPlans.plans = [{ id: 8, version: 1, terms: [{ id: 17, status: "active", ...body.values }] }];
  } else if (body.preview) {
    return {ok: true, result: { from: "2026-09-01", through: "2026-09-20", before_usd: "10", after_usd: "12", preview_token: "preview" }};
  } else if (body.operation === "end") {
    testPlans.plans[0].terms[0].status = "ended";
  }
  return {ok: true, result: {id: 8, version: 2}};
};
"""


PLAN_SETTINGS_PROBE = """
const byId = id => document.getElementById(id);
const pick = selector => document.querySelector(selector);
const submit = () => byId('planEditor').requestSubmit();
await until(() => !byId('managePlansBtn').hidden);
const out = { inferredPlans: document.querySelectorAll('#plansList .entry').length };
byId('managePlansBtn').click();
await until(() => byId('addPlanBtn'));
byId('addPlanBtn').click();
pick('#planEditor [name=name]').value = 'Synthetic Plan';
pick('#planEditor [name=amount_usd]').value = '18.25';
pick('#planEditor [name=start_date]').value = '2026-09-01';
submit();
await until(() => pick('#sheetBody [role=alert]')?.textContent === 'Please retry');
out.retainedPrice = pick('#planEditor [name=amount_usd]').value;
submit();
await until(() => pick('[data-plan-action=end]'));
out.savedPlan = byId('sheetBody').textContent.includes('Synthetic Plan');
out.reusedRequest = window.planChanges[0].request_id === window.planChanges[1].request_id;
pick('#sheetBody details').open = true;
pick('[data-plan-action=correct]').click();
pick('#planEditor [name=name]').value = 'Corrected Plan';
submit();
await until(() => pick('#planEditor [type=submit]')?.textContent === 'Confirm correction');
out.preview = byId('planEditor').textContent.includes('Accrued cost $10 → $12');
submit();
await until(() => pick('[data-plan-action=end]'));
pick('[data-plan-action=end]').click();
submit();
await until(() => byId('endedPlans'));
out.historyPreserved = byId('endedPlans').textContent.includes('Synthetic Plan') && !byId('endedPlans').open;
out.requests = window.planChanges;
out.hiddenProviders = getNormalizedProviders({providers: [], providersAuthoritative: true, tools: [{key: 'codex'}]}).length;
report(out);
"""


@needs_chrome
@browser
def test_manage_plans_uses_configured_terms_and_preserves_draft_on_retry(tmp_path):
    html = build_page(
        pref="dark",
        report=d2_report(),
        init={"demo": False},
        api_js=PLAN_SETTINGS_API,
        probe=PLAN_SETTINGS_PROBE,
        extra_css=FAST,
    )
    result = probe(html, 380, tmp_path, height=520)
    assert result["inferredPlans"] == result["hiddenProviders"] == 0
    assert result["retainedPrice"] == "18.25"
    assert all(
        result[key]
        for key in ("savedPlan", "reusedRequest", "preview", "historyPreserved")
    )
    add, retry, preview, correction, end = result["requests"]
    assert add == retry
    assert add["authority"] == "local" and add["values"]["amount_usd"] == "18.25"
    assert preview["preview"] is True and preview["term_id"] == 17
    assert correction["confirmed"] is True and correction["preview_token"] == "preview"
    assert correction["values"]["name"] == "Corrected Plan"
    assert (
        end["operation"],
        end["plan_id"],
        end["expected_version"],
        end["end_date"],
    ) == ("end", 8, 1, "2026-09-20")


LOADING_PROBE = """
await wait(120);
report({
  skeleton: !!document.querySelector('#providerList .limits-skel'),
  status: (document.querySelector('#providerList .limits-skel .sr-only') || {}).textContent,
  heroLoading: document.getElementById('heroSection').classList.contains('is-loading'),
  heroBusy: document.getElementById('heroSection').getAttribute('aria-busy'),
  fakeValues: document.querySelectorAll('#ovLanes [data-tool], #providerList [data-tool], .reading').length,
});
"""


@needs_chrome
@browser
def test_loading_shows_skeletons_and_no_invented_values(tmp_path):
    api_js = "api.fetch_usage = function () { return new Promise(function () {}); };"
    html = build_page(pref="light", api_js=api_js, probe=LOADING_PROBE, extra_css=FAST)
    r = probe(html, 440, tmp_path, height=640)
    assert r == {
        "skeleton": True,
        "status": "Loading your AI providers…",
        "heroLoading": True,
        "heroBusy": "true",
        "fakeValues": 0,
    }


ERROR_PROBE = (
    OVERVIEW
    + """
const banner = document.getElementById('errorBanner');
const before = { hidden: banner.hidden, stale: document.getElementById('sectionStack').classList.contains('is-stale') };
window.__fail = { ok: false, error: "Can't reach the hub. Error NET-001" };
await loadUsage(true);
await wait(30);
const during = {
  hidden: banner.hidden,
  message: banner.querySelector('span').textContent,
  code: banner.querySelector('code').textContent,
  note: banner.querySelector('small').textContent,
  role: banner.getAttribute('role'),
  stale: document.getElementById('sectionStack').classList.contains('is-stale'),
  toolsKept: shownTools().length,
  pill: document.getElementById('liveText').textContent,
  hubAddress: /https?:|\\d+\\.\\d+\\.\\d+\\.\\d+/.test(banner.textContent),
};
window.__fail = { ok: false, error: 'Usage service stopped', code: 'SVC-210' };
await loadUsage(true);
await wait(30);
const coded = { message: banner.querySelector('span').textContent, code: banner.querySelector('code').textContent };
window.__fail = null;
await loadUsage(true);
await wait(30);
report({ before, during, coded, after: { hidden: banner.hidden, stale: document.getElementById('sectionStack').classList.contains('is-stale') } });
"""
)


@needs_chrome
@browser
def test_a_failed_refresh_shows_the_message_and_code_and_marks_values_stale(tmp_path):
    api_js = """
    var __usage = api.fetch_usage;
    api.fetch_usage = async function () { return window.__fail ? window.__fail : __usage.apply(null, arguments); };
    """
    html = build_page(
        pref="dark",
        color_scheme="dark",
        report=d2_report(),
        api_js=api_js,
        probe=ERROR_PROBE,
        extra_css=FAST,
    )
    r = probe(html, 440, tmp_path, height=640)
    assert r["before"] == {"hidden": True, "stale": False}
    d = r["during"]
    assert d["hidden"] is False and d["role"] == "alert"
    assert d["message"] == "Can't reach the hub." and d["code"] == "NET-001"
    assert d["note"] == "Showing the last known values."
    assert d["stale"] is True and d["toolsKept"] == 5
    assert d["pill"] == "Unavailable"
    assert d["hubAddress"] is False
    assert r["coded"] == {"message": "Usage service stopped", "code": "SVC-210"}
    assert r["after"] == {"hidden": True, "stale": False}


WINDOW_BUTTONS_PROBE = """
await until(() => state.report);
const shown = sel => [...document.querySelectorAll(sel)].filter(b => b.getBoundingClientRect().width).map(b => b.id);
const top = shown('.topbar button');
document.getElementById('tabBtn').click();
document.getElementById('moreBtn').click();
const menu = shown('#opsMenu button[id]');
document.getElementById('pinBtn').click();
await wait(40);
report({ top, menu, calls: window.__calls.map(c => c[0]).filter(n => ['show_tab', 'minimize_window', 'set_topmost'].includes(n)) });
"""


@needs_chrome
@browser
def test_title_bar_shrinks_to_the_mini_monitor_and_the_pin_lives_in_the_menu(tmp_path):
    api_js = """
    api.show_tab = async function () { window.__calls.push(['show_tab']); return { ok: true }; };
    api.minimize_window = function () { window.__calls.push(['minimize_window']); };
    api.set_topmost = async function (v) { window.__calls.push(['set_topmost', v]); return { ok: true, topmost: v }; };
    """
    html = build_page(
        pref="light", api_js=api_js, probe=WINDOW_BUTTONS_PROBE, extra_css=FAST
    )
    r = probe(html, 440, tmp_path, height=640)
    assert r["top"] == ["refreshBtn", "scopeBtn", "tabBtn", "moreBtn", "closeBtn"]
    assert {"diagBtn", "pinBtn", "settingsBtn"} <= set(r["menu"])
    assert r["calls"] == ["show_tab", "set_topmost"]


FALLBACK_PROBE = """
await until(() => state.report);
document.getElementById('tabBtn').click();
await wait(30);
report(window.__calls.map(c => c[0]).filter(n => ['show_tab', 'minimize_window'].includes(n)));
"""


@needs_chrome
@browser
def test_shrink_falls_back_to_minimize_on_a_host_without_show_tab(tmp_path):
    api_js = "api.minimize_window = function () { window.__calls.push(['minimize_window']); };"
    html = build_page(pref="light", api_js=api_js, probe=FALLBACK_PROBE, extra_css=FAST)
    assert probe(html, 440, tmp_path, height=640) == ["minimize_window"]


FIT_PROBE = (
    OVERVIEW
    + """
const out = [];
for (const view of ['limits', 'spend', 'details', 'plans']) {
  if (view === 'details') document.querySelector('#breakdownTabs [data-group="details"]').click();
  else switchReportView(view);
  await until(() => view !== 'plans' || document.querySelector('#plansList .entry'));
  await until(() => view !== 'details' || document.querySelector('.h9-heat-cell')?.checkVisibility());
  for (const width of [480, 440, 380, 360, 336, 304]) {
    await setWidth(width);
    const body = document.getElementById('scrollBody'), inner = window.innerWidth, over = [], cut = [];
    document.querySelectorAll('body *').forEach(el => {
      if (el.closest('svg, [hidden], .sr-only, .settings-sheet, .scope-popover, .rz, .toast, .track, .track *')) return;
      const cs = getComputedStyle(el), r = el.getBoundingClientRect();
      if (!r.width || cs.display === 'none' || cs.position === 'fixed') return;
      if (r.right > inner + 0.5 || r.left < -0.5) over.push((el.id || el.className || el.tagName).toString().slice(0, 40));
      // Words may only be shortened with an ellipsis, never sliced.
      if (!el.children.length && el.textContent.trim() && el.scrollWidth > el.clientWidth + 1 && cs.overflowX !== 'visible' && cs.textOverflow !== 'ellipsis') cut.push(el.textContent.trim().slice(0, 40));
    });
    const controls = [...body.querySelectorAll('button, input, select, summary')].filter(el => el.checkVisibility() && !el.closest('.sr-only')).map(el => [el, el.getBoundingClientRect()]);
    const overlap = [];
    controls.forEach(([a, p], i) => controls.slice(i + 1).forEach(([b, q]) => {
      if (a.contains(b) || b.contains(a) || a.id === 'paceDial') return;   // its steps sit on the dial
      if (Math.min(p.right, q.right) - Math.max(p.left, q.left) > 1.5 && Math.min(p.bottom, q.bottom) - Math.max(p.top, q.top) > 1.5) overlap.push((a.id || a.className) + ' × ' + (b.id || b.className));
    }));
    out.push({ view, width, inner, overlap: overlap.slice(0, 6), page: document.documentElement.scrollWidth - inner, body: body.scrollWidth - body.clientWidth,
      over: over.slice(0, 6), cut: cut.slice(0, 6),
      track: Math.round(document.querySelector('#ovLanes .track')?.getBoundingClientRect().width || 0) });
  }
}
report(out);
"""
)


@needs_chrome
@browser
def test_nothing_overflows_overlaps_or_is_cut_off_from_480_down_to_304(tmp_path):
    html = build_page(
        pref="dark",
        color_scheme="dark",
        report=d2_report("profiles"),
        probe=FIT_PROBE,
        extra_css=FAST,
    )
    r = probe(html, 440, tmp_path, height=640)
    assert len(r) == 24
    for case in r:
        assert case["inner"] == case["width"], case
        assert case["page"] <= 0 and case["body"] <= 1, case
        assert case["over"] == [] and case["cut"] == [] and case["overlap"] == [], case
    assert r[0]["track"] > r[5]["track"] > 200


CONTRAST_PROBE = (
    OVERVIEW
    + """
const pairs = {
  headline: '#ovSay span', then: '#ovThen b', gap: '#ovThen .t-warn', decision: '#ovDecision span', act: '#ovDecision b',
  name: '.lane-name b', left: '.provider-lane .reading', caption: '.gap-caption b', back: '.gap-caption span span',
  tick: '#ovTicks span', cell: '.provider-name', cell_left: '.tool .reading', pace: '#paceValue', nav: '#viewNavBar .view-tab:not(.active)',
};
const out = {};
for (const [k, sel] of Object.entries(pairs)) { const el = document.querySelector(sel); out[k] = el ? textContrast(el) : null; }
document.getElementById('errorBanner').hidden = false;
document.getElementById('errorBanner').innerHTML = '<span>Can\\'t reach the hub.</span><code>NET-001</code><small>Showing the last known values.</small>';
out.err = textContrast(document.querySelector('#errorBanner span'));
out.err_small = textContrast(document.querySelector('#errorBanner small'));
toolCard('claude-code');
out.card_limit = textContrast(document.querySelector('.quota b'));
out.card_reset = textContrast(document.querySelector('.quota .meter-row span'));
report(out);
"""
)


@needs_chrome
@browser
@pytest.mark.parametrize("pref", ["light", "dark"])
def test_overview_text_meets_contrast_in_light_and_dark(tmp_path, pref):
    html = build_page(
        pref=pref,
        color_scheme=pref,
        report=d2_report(),
        probe=CONTRAST_PROBE,
        extra_css=FAST,
    )
    for key, ratio in probe(html, 440, tmp_path, height=640).items():
        assert ratio is not None, key
        assert ratio >= 4.5, (pref, key, ratio)


REAL_DATA_PROBE = (
    OVERVIEW
    + """
const tools = shownTools(), cards = tools.map(t => toolCard(t.key));
closeCard();
report({ tools, cards, glitches: (document.getElementById('paneLimits').textContent + JSON.stringify(cards)).match(/undefined|NaN|\\[object|Invalid/g) });
"""
)


@needs_chrome
@browser
def test_real_demo_data_shows_every_tool_once_in_the_services_order(tmp_path):
    """The demo snapshot as the real ``merge_provider_entries`` sends it, not a hand-made fixture."""
    from tests_spend.test_wealthfront_ui import demo_report

    report = demo_report()
    html = build_page(
        pref="dark",
        color_scheme="dark",
        report=report,
        probe=REAL_DATA_PROBE,
        extra_css=FAST,
    )
    r = probe(html, 440, tmp_path, height=640)
    ranked = [p["key"] for p in sorted(report["providers"], key=lambda p: p["displayRank"])]
    lanes = [t["key"] for t in r["tools"] if t["place"] == "lane"]
    assert lanes[0] == "claude-code" and len(lanes) == 3
    # one source of order for both surfaces: the grid follows exactly the service's ranking
    assert [t["key"] for t in r["tools"]] == lanes + [k for k in ranked if k not in lanes]
    assert r["glitches"] is None
    names = [t["name"] for t in r["tools"]]
    assert len(names) == len(set(names))
    cards = dict(zip([t["key"] for t in r["tools"]], r["cards"]))
    assert "Work" in cards["claude-code-work"]["sub"]
    assert any(card["data"].get("Prepaid balance") == "$23.40" for card in r["cards"])


REFRESH_PROBE = (
    OVERVIEW
    + """
const snap = () => { const t = shownTools().find(t => t.key === 'claude-code'); return [tidy(document.getElementById('ovSay')), t.caption]; };
const grid = () => document.querySelector('#providerList [data-tool="grok"]');
const kept = grid(), out = [snap()];
// one limit gets a forecast and loses it again: only what it changes is redrawn
for (const pace of [{ state: 'tight', hoursToDry: 1.2, hoursDryBeforeReset: 1, runsDryAt: null }, null]) {
  state.report.providers[0].windows[0].pace = pace;
  renderReport(state.report);
  out.push(snap());
}
report({ out, kept: kept === grid() });
"""
)


@needs_chrome
@browser
def test_a_forecast_that_comes_and_goes_is_redrawn_in_place(tmp_path):
    html = build_page(pref="light", report=d2_report("level-only"), probe=REFRESH_PROBE, extra_css=FAST)
    r = probe(html, 440, tmp_path, height=640)
    before, during, after = r["out"]
    assert before == after == ["Claude Code has39% left", "No pace forecast yet"]
    assert during[0].startswith("Claude Code runs out") and during[1].startswith("Out ")
    assert r["kept"] is True
