"""Browser tests for the tools on Overview and the card each one opens."""

from __future__ import annotations

import copy
import re

import pytest

from tests_spend.d2_fixtures import OVERVIEW, _iso, _pace, _provider, _rank, _window, d2_report
from tests_spend.test_wealthfront_ui import (
    FAST,
    build_page,
    needs_chrome,
    probe,
)

pytestmark = [pytest.mark.browser, needs_chrome]

EVERY_CARD = OVERVIEW + "report(Object.fromEntries(shownTools().map(t => [t.key, { ...t, card: toolCard(t.key) }])));"


def _cards(tmp_path, *providers: dict, height: int = 640, pref: str = "light") -> dict:
    report = d2_report()
    report["providers"] = list(providers)
    _rank(report, [p["key"] for p in providers])
    html = build_page(pref=pref, color_scheme=pref, report=report, probe=EVERY_CARD, extra_css=FAST)
    return probe(html, 440, tmp_path, height=height)


def test_every_limit_gets_its_own_line_in_the_card_for_one_to_six_limits(tmp_path):
    names = ["5h", "weekly", "monthly", "extra", "daily", "burst"]
    providers = []
    for count in range(1, 7):
        limits = [
            _window(key, f"{key} window", 40.0 + i * 7, 2.0 + i, pace=_pace("safe", None, None))
            for i, key in enumerate(names[:count])
        ]
        providers.append(_provider(f"p-{count}", f"Provider {count}", "Pro", limits, level="ok", text=""))
    r = _cards(tmp_path, *providers)
    for count in range(1, 7):
        quotas = r[f"p-{count}"]["card"]["quotas"]
        assert [q["limit"] for q in quotas] == names[:count]
        assert [q["left"] for q in quotas] == [f"{40 + i * 7}% left" for i in range(count)]
        assert [q["fill"] for q in quotas] == [f"{40 + i * 7}%" for i in range(count)]
        assert all(re.match(r"^Resets .*\d", q["reset"]) for q in quotas)
    # the tool itself shows the least that is left
    assert r["p-6"]["left"] in ("40% left", "40%")


def test_balances_show_the_money_and_how_long_it_lasts(tmp_path):
    router = d2_report()["providers"][4]
    low, critical = copy.deepcopy(router), copy.deepcopy(router)
    low.update(key="deepseek", name="DeepSeek", fundsRunwayInfo={"state": "learning"})
    low["windows"][0]["remainingUsd"] = 3.2
    critical.update(key="crit", name="CritAI", fundsRunwayInfo={"state": "idle"})
    critical["windows"][0]["remainingUsd"] = 0.5
    r = _cards(tmp_path, router, low, critical)

    assert [r[k]["left"] for k in ("openrouter", "deepseek", "crit")] == ["$23.40", "$3.20", "$0.50"]
    for key, money, runway in (
        ("openrouter", "$23.40", "Runway ~42d at recent pace"),
        ("deepseek", "$3.20", "Runway after a day of readings"),
        ("crit", "$0.50", "No recent spend"),
    ):
        card = r[key]["card"]
        assert card["data"]["Prepaid balance"] == money and card["notes"] == [runway], key
        assert card["quotas"] == [], key


def test_limits_without_readings_show_a_dash_and_the_reason(tmp_path):
    signed_out = _provider(
        "codex",
        "Codex",
        "ChatGPT Pro",
        [_window("weekly", "Weekly", None, None, unavailable=True, reason="Sign in to Codex to read limits")],
        level="idle",
        text="Sign in to Codex to read limits",
    )
    waiting = _provider(
        "grok", "Grok Build", "Heavy", [_window("weekly", "Weekly", None, None, reason="")], level="idle", text=""
    )
    half = _provider(
        "claude-code",
        "Claude Code",
        "Claude Max",
        [
            _window("5h", "5-hour window", 65.0, 3.0, pace=_pace("safe", None, None)),
            _window("weekly", "Weekly window", None, None, unavailable=True, reason="Quota endpoint timed out"),
        ],
        level="ok",
        text="resets in 3h",
    )
    r = _cards(tmp_path, signed_out, waiting, half)

    assert r["codex"]["left"] == r["grok"]["left"] == "—"
    for key, reason in (("codex", "Sign in to Codex to read limits"), ("grok", "Awaiting reading")):
        (quota,) = r[key]["card"]["quotas"]
        assert (quota["left"], quota["fill"], quota["note"]) == ("—", None, reason), key

    # The five-hour limit is read, the weekly one is not, so nothing is promised about the tool.
    assert r["claude-code"]["left"] == "65% left"
    assert r["claude-code"]["caption"] == "No pace forecast yet"
    read, unread = r["claude-code"]["card"]["quotas"]
    assert (read["left"], read["fill"]) == ("65% left", "65%")
    assert (unread["left"], unread["fill"], unread["note"]) == ("—", None, "Quota endpoint timed out")


USAGE_CARDS = OVERVIEW + """
report(Object.fromEntries(shownTools().map(t => {
  const card = toolCard(t.key), sheet = document.getElementById('sheet');
  const all = sel => [...sheet.querySelectorAll(sel)].map(tidy);
  return [t.key, { ...card, burnCells: all('.burn-stat-val'), burnNote: tidy(sheet.querySelector('.burn-note')),
    labels: all('.burn-section-label'), rows: all('.model-row'), text: tidy(sheet) }];
})));
"""


def test_not_used_today_qoder_credits_and_antigravity_quota_note_render(tmp_path):
    base = d2_report()
    router = copy.deepcopy(base["providers"][4])
    router["burn"] = {"dayTokens": 0, "sessionTokens": None, "hasSession": False,
                      "weekTokens": 306156474, "weekBasis": "rolling"}
    router["tokens"] = 0
    router["valueUsd"] = None
    router["models"] = []
    router["fallbackModels"] = [
        {"key": "openrouter:xiaomi/mimo-v2.6-pro", "name": "OpenRouter MiMo V2.6 Pro",
         "tokens": 103364193, "valueUsd": 1.1196}
    ]
    router["fallbackPeriod"] = "Last 7 days"

    qoder = _provider("qoder", "Qoder", "API", [], level="ok", text="")
    qoder["remaining"] = {"kind": "usage_only", "headline": "Tracked", "sub": "usage only",
                          "barPct": 0.0, "tone": "muted", "resetsAt": None,
                          "summary": "3 models recorded"}
    qoder["burn"] = {"dayTokens": 0, "sessionTokens": None, "hasSession": False,
                     "weekTokens": 0, "weekBasis": "rolling", "creditMetered": True,
                     "dayCredits": 0.0, "weekCredits": 1412.2753}
    qoder["tokens"] = 0
    qoder["valueUsd"] = None
    qoder["models"] = []
    qoder["fallbackModels"] = [
        {"key": "qoder:qwen4-max", "name": "Qoder Qwen4 Max", "tokens": 0,
         "valueUsd": 9.1326, "credits": 684.9414},
        {"key": "qoder:minimax-m4", "name": "Qoder MiniMax M4", "tokens": 0,
         "valueUsd": 7.8154, "credits": 586.1582},
    ]
    qoder["fallbackPeriod"] = "Last 7 days"

    plain = "Update the Antigravity CLI (agy) to see quota here."
    antigravity = _provider("antigravity", "Antigravity", "Google AI", [],
                            level="idle", text=plain)
    antigravity["remaining"] = {"kind": "idle", "headline": "Idle", "sub": "Google AI",
                                "barPct": 0.0, "tone": "muted", "resetsAt": None,
                                "summary": plain}
    antigravity["quotaNote"] = plain
    antigravity["burn"] = {"dayTokens": 0, "sessionTokens": None, "hasSession": False,
                           "weekTokens": 1366600525, "weekBasis": "rolling"}
    antigravity["tokens"] = 0
    antigravity["valueUsd"] = None
    antigravity["models"] = []
    antigravity["fallbackModels"] = [
        {"key": "gemini-4-hydrogen", "name": "Gemini 4 Hydrogen",
         "tokens": 1031460004, "valueUsd": 214.2076}
    ]
    antigravity["fallbackPeriod"] = "Last 7 days"

    base["providers"] = [router, qoder, antigravity]
    _rank(base, ["openrouter", "qoder", "antigravity"])
    html = build_page(pref="light", report=base, probe=USAGE_CARDS, extra_css=FAST)
    r = probe(html, 440, tmp_path, height=640)

    assert r["openrouter"]["burnCells"] == ["0", "306.2M"]
    assert r["openrouter"]["burnNote"] == "— Not used today"
    assert "Last 7 days" in r["openrouter"]["labels"]
    assert any("OpenRouter MiMo V2.6 Pro" in row for row in r["openrouter"]["rows"])

    assert r["qoder"]["labels"][0] == "Credits used"
    assert r["qoder"]["burnCells"] == ["0", "1.4K"]
    assert r["qoder"]["burnNote"] == "— Not used today"
    assert any("684.9414 credits" in row and "≈ $9.13" in row for row in r["qoder"]["rows"])
    assert any("586.1582 credits" in row and "≈ $7.82" in row for row in r["qoder"]["rows"])

    assert r["antigravity"]["quotas"] == []
    assert r["antigravity"]["notes"] == [plain]
    assert r["antigravity"]["burnCells"] == ["0", "1.37B"]
    for row in r.values():
        assert "No reading available" not in row["text"]


def test_missing_today_reading_says_no_reading_not_not_used(tmp_path):
    """Today's report was never fetched (dayTokens None): the card must
    say there is no reading, never claim a measured "not used" zero."""
    base = d2_report()
    minimax = _provider("minimax", "MiniMax Agent", "API", [], level="ok", text="")
    minimax["remaining"] = {"kind": "usage_only", "headline": "Tracked", "sub": "usage only",
                            "barPct": 0.0, "tone": "muted", "resetsAt": None,
                            "summary": "2 models recorded"}
    minimax["burn"] = {"dayTokens": None, "sessionTokens": None, "hasSession": False,
                       "weekTokens": 15576091, "weekBasis": "rolling"}
    minimax["tokens"] = 15576091
    minimax["valueUsd"] = 1.88
    minimax["models"] = [
        {"key": "minimax:minimax-m4", "name": "MiniMax M4",
         "tokens": 14438251, "valueUsd": 1.86}
    ]
    base["providers"] = [minimax]
    _rank(base, ["minimax"])
    html = build_page(pref="light", report=base, probe=USAGE_CARDS,
                      extra_css=FAST, init={"period": "week"})
    r = probe(html, 440, tmp_path, height=640)["minimax"]
    assert r["burnCells"] == ["—", "15.6M"]
    assert r["burnNote"] == "— No reading available for this period"
    assert "Not used" not in r["text"]
    assert any("MiniMax M4" in row for row in r["rows"])


def test_tools_that_only_report_usage_or_wait_for_a_reading(tmp_path):
    def quiet(key, name, plan, remaining, **extra):
        prov = _provider(key, name, plan, [], level=extra.pop("level", "ok"), text="", **extra)
        prov["remaining"] = {"barPct": 0.0, "tone": "muted", "resetsAt": None, "sub": "", "summary": "", **remaining}
        return prov

    r = _cards(
        tmp_path,
        d2_report()["providers"][0],
        quiet("idle-src", "Muse Code", "Standard", {"kind": "idle", "headline": "Idle", "summary": "Waiting for fresh reading"}, level="idle"),
        quiet("payg-api", "Anthropic API", "PAYG", {"kind": "usage_only", "headline": "$14.25", "sub": "API value", "resetsAt": _iso(4.0), "summary": "3 models"}, isPayg=True),
        quiet("opencode-provider:acme", "Acme", "PAYG", {"kind": "usage_only", "headline": "$6.50", "sub": "Session"}),
    )
    assert [r[k]["left"] for k in ("idle-src", "payg-api", "opencode-provider:acme")] == ["—", "$14.25", "$6.50"]
    assert r["idle-src"]["card"]["notes"] == ["Waiting for fresh reading"]
    payg = r["payg-api"]["card"]
    ((label, value),) = payg["data"].items()
    assert re.match(r"^API value · (3h 5\dm|4h)$", label) and value == "$14.25"
    assert payg["notes"] == ["3 models"] and payg["sub"] == "Pay as you go · Now"
    acme = r["opencode-provider:acme"]["card"]
    assert acme["data"] == {"Session": "$6.50"}
    assert acme["notes"] == ["Usage recorded by OpenCode. No provider allowance is connected."]


def test_a_tool_shows_the_limit_the_service_ranked_first_or_the_least_left(tmp_path):
    def pair():
        return [
            _window("5h", "5-hour window", 54.0, 2.2, pace=_pace("tight", 1.1, 1.1)),
            _window("weekly", "Weekly window", 39.0, 76.0, pace=_pace("safe", None, None)),
        ]

    def ranked(key, name, limits, limit_key, level="ok"):
        prov = _provider(key, name, "Pro", limits, level=level, text="")
        prov["urgency"]["limitKey"] = limit_key
        return prov

    down = [
        _window("5h", "5-hour window", None, None, unavailable=True, reason="Down"),
        _window("weekly", "Weekly window", 72.0, 48.0, pace=_pace("safe", None, None)),
    ]
    r = _cards(
        tmp_path,
        ranked("named", "Claude Code", pair(), "5h", "soon"),
        ranked("unnamed", "Codex", pair(), None, "warn"),
        ranked("out", "OpenCode Go", [_window("5h", "5-hour window", 0.0, 2.0)], "5h", "out"),
        ranked("named-but-unread", "Cursor", down, "5h"),
    )
    left = {key: row["left"].removesuffix(" left") for key, row in r.items()}
    assert left == {"named": "54%", "unnamed": "39%", "out": "Out", "named-but-unread": "72%"}
    assert re.match(r"^Out now ?Back ", r["out"]["caption"])
    assert r["out"]["card"]["quotas"][0]["out"] is True


def test_a_tool_names_its_account_plan_and_state_once(tmp_path):
    work = _provider(
        "claude-code-work",
        "Claude Code",
        "Claude Max",
        [_window("credits", "Credits", 75.0, 24.0, unit="credits", remainingCredits=120, pace=_pace("safe", None, None))],
        level="soon",
        text="dry in ~1h",
        profile="Work",
        badge="Work",
        inUse=True,
    )
    zai = _provider(
        "zcode",
        "Z.AI Coding Plan",
        "PAYG",
        [_window("weekly", "Weekly", 90.0, 72.0, pace=_pace("safe", None, None))],
        level="ok",
        text="resets in 3d",
        profile=None,
        badge="OpenCode",
    )
    r = _cards(tmp_path, work, zai)
    row, card = r["claude-code-work"], r["claude-code-work"]["card"]
    assert row["name"] == "Claude Code Work" and row["active"] is True
    assert card["title"] == "Claude Code" and card["sub"] == "Claude Max · Work · In use now"
    assert card["quotas"][0]["name"] == "Credits limit" and card["quotas"][0]["note"] == "120 credits left"
    # A badge that only says where a tool came from is not an account.
    assert r["zcode"]["name"] == "Z.AI Coding Plan" and r["zcode"]["active"] is False
    assert r["zcode"]["card"]["sub"] == "Pay as you go · Now"


INTERACTION_PROBE = OVERVIEW + """
const list = document.getElementById('providerList');
const keys = () => [...list.children].map(el => el.dataset.key);
const row = key => [...list.querySelectorAll('.provider-row')].find(el => el.dataset.rowKey === key);
const press = async (key, code) => {
  row(key).focus();
  row(key).dispatchEvent(new KeyboardEvent('keydown', { key: code, altKey: true, bubbles: true }));
  await orderWrite;
  await wait(40);
};
const sheet = document.getElementById('sheet');
const before = keys(), first = before[0];
row(first).focus();
row(first).click();
const opened = [sheet.open, tidy(sheet.querySelector('h1')), sheet.contains(document.activeElement)];
sheet.querySelector('[data-close-dialog]').click();
await wait(30);
const closed = [sheet.open, document.activeElement === row(first)];
await press(first, 'ArrowDown');
const down = keys(), focusStays = document.activeElement === row(first);
renderReport(structuredClone(state.report));
const refreshed = keys();
await press(first, 'ArrowUp');
report({ before, opened, closed, down, focusStays, refreshed, up: keys(),
  saved: window.__calls.filter(c => c[0] === 'save_provider_order').map(c => c[1]) });
"""


def test_a_tool_opens_its_card_and_alt_arrows_reorder_the_grid(tmp_path):
    html = build_page(pref="dark", color_scheme="dark", probe=INTERACTION_PROBE, extra_css=FAST)
    r = probe(html, 440, tmp_path, height=640)
    before = r["before"]
    assert r["opened"][0] is True and r["opened"][1] and r["opened"][2] is True
    assert r["closed"] == [False, True]
    assert r["down"] == r["refreshed"] == [before[1], before[0], *before[2:]]
    assert r["focusStays"] is True and r["up"] == before
    # Tools with a timeline above keep their slots in the saved order.
    first, second = r["saved"]
    assert [k for k in first if k in before] == r["down"] and [k for k in second if k in before] == before
    assert len(first) == len(second) > len(before)


ANNOUNCE_PROBE = OVERVIEW + """
const move = async (key, code) => {
  const row = document.querySelector('#providerList .provider-row[data-row-key="' + key + '"]');
  row.focus();
  row.dispatchEvent(new KeyboardEvent('keydown', { key: code, altKey: true, bubbles: true }));
  await wait(120);
  return document.getElementById('liveRegion').textContent;
};
report({
  edge: await move('claude-code-work', 'ArrowUp'),
  work: await move('claude-code-work', 'ArrowDown'),
  plain: await move('openrouter', 'ArrowDown'),
});
"""


def test_alt_arrow_announcement_names_the_profile_as_well_as_the_provider(tmp_path):
    html = build_page(
        pref="dark",
        report=d2_report("profiles"),
        probe=ANNOUNCE_PROBE,
        extra_css=FAST,
        motion="reduce",
    )
    r = probe(html, 440, tmp_path, height=640)
    # two profiles of one provider must not both announce as "Claude Code"
    assert r["work"] == "Claude Code Work moved to position 2 of 3"
    # At either end it says so instead of staying silent.
    assert r["edge"] == "Claude Code Work is already first"
    assert r["plain"] == "OpenRouter is already last"


def test_a_provider_with_both_a_balance_and_percent_limits_keeps_its_balance_visible(tmp_path):
    mixed = _provider(
        "mixed",
        "Mixed AI",
        "Max",
        [
            _window("5h", "5-hour window", 60.0, 2.0, pace=_pace("safe", 9.0, None)),
            _window("balance", "Balance", None, None, unit="usd", remainingUsd=23.4),
        ],
        level="ok",
        text="resets in 2h",
    )
    r = _cards(tmp_path, mixed)["mixed"]
    assert r["left"] == "60% left"
    assert [q["limit"] for q in r["card"]["quotas"]] == ["5h"]
    assert r["card"]["data"]["Prepaid balance"] == "$23.40"
