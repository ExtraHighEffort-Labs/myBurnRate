"""Setup asks a new installation once before it uses another tool's sign-in or command, on the built page."""
from __future__ import annotations

import json

import pytest

from spend_app.setup_checks import CONSENT_SWITCHES
from tests_spend.test_wealthfront_ui import (
    DEFAULT_ONBOARDING,
    FAST,
    browser,
    build_page,
    demo_report,
    empty_report,
    needs_chrome,
    probe,
)

CHECKS = tuple(switch["key"] for switch in CONSENT_SWITCHES)
WAITING = "Waiting for your OK. Turn it on in Settings → Sources."
QUESTION = "Show how much is left of these plans too?"
READ = [{**tool, "detected": True, "active": True} for tool in DEFAULT_ONBOARDING["tools"]]
NO_TOOL = [{**tool, "detected": False, "active": False} for tool in DEFAULT_ONBOARDING["tools"]]


def scan(found=CHECKS, on=(), off=(), lanes=()) -> dict:
    """What GET /api/setup/checks answers: a switch without an answer is waiting."""
    return {
        "ok": True, "lanes": list(lanes), "usageOnly": [], "notFound": [], "sources": [], "sourceDetails": {},
        "consent": [{"key": s["key"], "label": s["label"], "detail": s["detail"], "enabled": s["key"] in on,
                     "waiting": s["key"] not in on and s["key"] not in off, "found": s["key"] in found}
                    for s in CONSENT_SWITCHES],
    }


API = """
window.__scan = %s;
const answer = function (switches) {
  window.__calls.push(["save", switches]);
  if (window.__fail) return { ok: false, error: window.__fail };
  window.__scan.consent = window.__scan.consent.map(c => c.key in switches ? { ...c, enabled: switches[c.key], waiting: false } : c);
  return { ok: true, consent: window.__scan.consent, warning: null };
};
api.get_setup_scan = async () => JSON.parse(JSON.stringify(window.__scan));
api.run_setup_scan = async () => ({ ok: true, started: "2026-12-22T10:00:00Z" });
api.set_setup_consent = async (key, on) => answer({ [key]: on });
api.set_setup_consents = async switches => answer(switches);
api.complete_onboarding = async () => ({ ok: true, setup: { completed: true } });
"""

HELPERS = """
const page = () => document.getElementById('providerList');
const asks = () => !!page().querySelector('.ob-ask');
const switches = () => Object.fromEntries([...page().querySelectorAll('[data-consent-key]')].map(b => [b.dataset.consentKey, b.getAttribute('aria-checked') === 'true']));
const buttons = () => [...page().querySelectorAll('[data-ob-answer]')].map(b => b.textContent);
const saves = () => window.__calls.filter(c => c[0] === 'save').map(c => c[1]);
const live = () => document.getElementById('liveRegion').textContent;
const press = async sel => { const el = page().querySelector(sel); el.focus(); el.click(); await wait(80); };
"""


def show(tmp_path, body: str, answers: dict, *, tools=READ, usage=None, completed=False, demo=False, width=380) -> dict:
    html = build_page(
        report=usage or empty_report(),
        init={"demo": demo, "setupOpen": not completed and not demo},
        onboarding={**DEFAULT_ONBOARDING, "tools": tools, "apiSources": [], "setupCompleted": completed},
        api_js=API % json.dumps(answers),
        probe=HELPERS + body,
        extra_css=FAST,
    )
    return probe(html, width, tmp_path, height=900)


pytestmark = [needs_chrome, browser]


@pytest.mark.parametrize(("answer", "label", "says"), [
    ("on", "Turn on all 5", "Turned on. The first readings take a moment."),
    ("off", "Keep them off", "Kept off. You can turn them on later in Settings, Sources."),
])
def test_setup_asks_once_and_one_button_answers_for_everything(tmp_path, answer, label, says):
    r = show(tmp_path, f"""
await until(asks);
const [yes, no] = page().querySelectorAll('[data-ob-answer]');
const look = el => [el.className, getComputedStyle(el).backgroundColor, getComputedStyle(el).fontSize, el.getBoundingClientRect().height];
const out = {{ title: page().querySelector('.ob-ask-title').textContent, buttons: buttons(), before: switches(), saved: saves(),
  even: JSON.stringify(look(yes)) === JSON.stringify(look(no)), intro: page().querySelector('.ob-hero, .ob').textContent }};
await press('[data-ob-answer={answer}]');
Object.assign(out, {{ after: switches(), asks: asks(), saves: saves(), live: live(),
  focusInSetup: page().contains(document.activeElement) && document.activeElement !== page(), focus: document.activeElement.textContent }});
report(out);
""", scan())
    assert r["title"] == QUESTION
    assert r["buttons"] == ["Turn on all 5", "Keep them off"] and label in r["buttons"]
    assert r["even"] is True, "saying no must be as easy as saying yes"
    assert r["before"] == dict.fromkeys(CHECKS, False) and r["saved"] == []
    assert "There is one question below." in r["intro"] and "nothing else to set up" not in r["intro"]
    assert r["saves"] == [dict.fromkeys(CHECKS, answer == "on")]
    assert r["after"] == dict.fromkeys(CHECKS, answer == "on")
    assert r["asks"] is False and r["live"] == says
    assert r["focusInSetup"] is True and r["focus"] == "Read limits with a saved sign-in"


def test_one_switch_answers_for_one_tool_and_the_question_stays_for_the_rest(tmp_path):
    r = show(tmp_path, """
await until(asks);
await press('[data-consent-key=muse]');
const out = { saves: saves(), asks: asks(), switches: switches(), buttons: buttons(), focus: document.activeElement.dataset.consentKey };
await press('[data-ob-answer=off]');
report({ ...out, after: switches(), last: saves().at(-1), stillAsks: asks() });
""", scan())
    assert r["saves"] == [{"muse": True}]
    assert r["switches"] == {**dict.fromkeys(CHECKS, False), "muse": True}
    assert r["asks"] is True and r["buttons"] == ["Turn on the other 4", "Keep them off"] and r["focus"] == "muse"
    # The rest is answered. What was turned on stays on.
    assert r["last"] == dict.fromkeys(set(CHECKS) - {"muse"}, False)
    assert r["after"] == r["switches"] and r["stillAsks"] is False


@pytest.mark.parametrize(("answers", "tools", "asks", "switches", "buttons"), [
    (scan(found=()), READ, False, [], []),
    (scan(found=()), NO_TOOL, False, [], []),
    (scan(found=("zai",)), READ, True, ["zai"], ["Turn it on", "Keep it off"]),
    (scan(found=("agy",)), NO_TOOL, True, ["agy"], ["Turn it on", "Keep it off"]),
    # An updated installation has its answers: its switches are there as before, without a question.
    (scan(on=CHECKS), READ, False, list(CHECKS), []),
], ids=["none-of-the-five", "no-tool-at-all", "one", "only-the-agy-command", "updated"])
def test_setup_asks_only_about_what_is_here_and_not_answered(tmp_path, answers, tools, asks, switches, buttons):
    r = show(tmp_path, """
await until(() => state.setupScan.data || state.onboarding.data?.scan);
await wait(150);
report({ asks: asks(), switches: Object.keys(switches()), buttons: buttons(), saves: saves() });
""", answers, tools=tools)
    assert r == {"asks": asks, "switches": switches, "buttons": buttons, "saves": []}


def test_done_without_an_answer_saves_nothing_and_says_what_that_means(tmp_path):
    r = show(tmp_path, """
await until(asks);
const note = document.getElementById('obDoneNote').textContent;
await press('[data-ob-complete]');
report({ note, saves: saves(), waiting: window.__scan.consent.every(c => c.waiting) });
""", scan())
    assert "What you have not turned on above stays off." in r["note"]
    assert r["saves"] == [] and r["waiting"] is True


def test_an_answer_that_cannot_be_saved_leaves_the_question_and_says_why(tmp_path):
    r = show(tmp_path, """
await until(asks);
window.__fail = 'The settings file is read-only.';
await press('[data-ob-answer=on]');
report({ asks: asks(), switches: switches(), live: live(), shown: page().textContent.includes(window.__fail) });
""", scan())
    assert r == {"asks": True, "switches": dict.fromkeys(CHECKS, False), "live": "The settings file is read-only.", "shown": True}


def test_usage_that_arrives_first_does_not_hide_the_question(tmp_path):
    """The first files are read in seconds, often before the window has asked for setup."""
    r = show(tmp_path, """
await until(asks);
const out = { asks: asks() };
await loadUsage(true);
await wait(60);
out.afterRefresh = asks();
await press('[data-ob-complete]');
out.done = asks();
state.period = 'week';
await loadUsage(true);
await wait(150);
report({ ...out, later: asks(), rows: !!document.querySelector('.provider-row') });
""", scan(), usage=demo_report())
    assert r == {"asks": True, "afterRefresh": True, "done": False, "later": False, "rows": True}


@pytest.mark.parametrize("kwargs", [{"completed": True}, {"demo": True}], ids=["setup-is-done", "sample-data"])
def test_overview_is_not_interrupted_once_setup_is_done_or_for_sample_data(tmp_path, kwargs):
    r = show(tmp_path, """
await until(() => document.querySelector('.provider-row'));
await wait(300);
report({ asks: asks(), rows: !!document.querySelector('.provider-row'), saves: saves() });
""", scan(), usage=demo_report(), **kwargs)
    assert r == {"asks": False, "rows": True, "saves": []}


@pytest.mark.parametrize(("why", "meter", "badge", "detail"), [
    (WAITING, {"state": "waiting", "text": "Waiting for your OK", "detail": None, "fix": "Turn on the switch below to read this limit."},
     "Not turned on", "Not turned on yet. Uses the saved Muse Code session"),
    ("Turned off. Switch it on in Settings → Sources.", {"state": "off", "text": "Turned off", "detail": None, "fix": None},
     "Turned off", "Uses the saved Muse Code session"),
], ids=["no-answer-yet", "said-no"])
def test_settings_and_overview_say_not_turned_on_instead_of_failed(tmp_path, why, meter, badge, detail):
    usage = demo_report()
    shown = {**usage["providers"][0], "key": "muse", "name": "Muse Code", "windows": [], "urgency": None, "quotaNote": why}
    usage["providers"] = [shown]
    lane = {"key": "muse", "name": "Muse Code", "tool": "muse", "usage": {"state": "ok", "text": "Read today"}, "consent": "muse", "meter": meter}
    r = show(tmp_path, """
await until(() => document.querySelector('.provider-row'));
const row = document.querySelector('.provider-row');
const out = { reading: row.querySelector('.reading').textContent, spoken: row.getAttribute('aria-label'),
  fits: row.querySelector('.reading').scrollWidth <= row.querySelector('.reading').clientWidth + 1,
  overview: document.getElementById('ovSay').textContent + ' ' + document.getElementById('ovThen').textContent };
document.querySelector('#ovThen [data-do=add-source]').click();
await until(() => state.settingsOpen && document.querySelector('.h11-scan-row'));
const lane = document.querySelector('.h11-scan-row');
out.tab = state.settingsTab;
out.badge = lane.querySelector('.state-badge').textContent;
out.attention = lane.classList.contains('is-attention') || !!lane.querySelector('.h11-fix-hint');
out.limit = [...lane.querySelectorAll('.h11-fact-val')].at(-1).textContent;
out.detail = lane.querySelector('.h11-consent-detail').textContent;
lane.querySelector('[data-consent-key]').click();
await wait(80);
report({ ...out, saves: saves(), on: document.querySelector('.h11-scan-row [data-consent-key]').getAttribute('aria-checked') });
""", scan(found=("muse",), off=() if why == WAITING else ("muse",), lanes=[lane]), usage=usage, completed=True)
    assert r["reading"] == "Not on" and r["fits"] is True
    assert r["spoken"].startswith("Muse Code, Not turned on")
    assert r["overview"] == "No limits to show yet Muse Code is not turned on. Open Sources"
    assert r["tab"] == "sources" and r["badge"] == badge and r["attention"] is False
    assert r["limit"] == meter["text"] and r["detail"].startswith(detail)
    assert r["saves"] == [{"muse": True}] and r["on"] == "true"


def test_overview_waits_only_for_tools_that_can_report(tmp_path):
    usage = demo_report()
    first = {**usage["providers"][0], "windows": [], "urgency": None}
    usage["providers"] = [{**first, "key": "muse", "name": "Muse Code", "quotaNote": "Turned off. Switch it on in Settings → Sources."},
                          {**first, "key": "antigravity", "name": "Antigravity", "quotaNote": WAITING},
                          {**first, "key": "grok", "name": "Grok Build", "quotaNote": "No reading yet."}]
    r = show(tmp_path, """
await until(() => document.querySelectorAll('.provider-row').length === 3);
report({ then: document.getElementById('ovThen').textContent, readings: [...document.querySelectorAll('.provider-row .reading')].map(el => el.textContent) });
""", scan(off=("muse",)), usage=usage, completed=True)
    assert r["then"] == "They appear after Grok Build reports one. Add a source"
    assert sorted(r["readings"]) == ["Not on", "Not on", "—"]
