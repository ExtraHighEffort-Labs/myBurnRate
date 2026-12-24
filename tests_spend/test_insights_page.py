"""The insight cards in a real browser: they fit, stay readable and keep the keyboard where it was."""

from __future__ import annotations

import copy
import json

import pytest

from spend_app.native_desktop import DemoClient
from spend_app.provider_directory import directory
from spend_app.wealthfront_window import DesktopBridge
from tests_spend.test_wealthfront_ui import (
    FAST,
    browser,
    build_page,
    demo_report,
    needs_chrome,
    probe,
)

LONG = "northwind-customer-portal-and-billing-service-rewrite"

ISSUES = [
    {"kind": "source", "key": "grok_local", "name": "Grok Build", "short": "Grok", "state": "stale", "severity": "warn",
     "ageSeconds": 90000, "detail": "No successful read for over a day."},
    {"kind": "sync", "key": "hub", "name": "Sync", "short": "Sync", "state": "failed", "severity": "warn",
     "ageSeconds": 4000, "detail": "This computer could not reach your sync server."},
]


def week_report() -> dict:
    """The sample week with a gap of every kind."""
    report = copy.deepcopy(demo_report("week"))
    tool = report["tools"][0]
    for row in (report["total"], tool, tool["models"][0]):
        row.update(unpricedEvents=5, pendingRateEvents=3, incompleteEvents=2, pricedEvents=row["events"] - 5,
                   complete=False, telemetryComplete=False)
    report["machines"] = [
        {"id": "local", "name": "Desktop", "isLocal": True, "online": True, "lastSeenAt": report["generatedAt"]},
        {"id": "shop", "name": "Northwind workshop laptop", "isLocal": False, "online": False, "lastSeenAt": "2026-12-05T15:20:00Z"},
    ]
    report["sync"] = {"role": "spoke", "pendingEvents": 12, "failing": True, "lastError": "timeout"}
    return report


def page(tmp_path, body: str, pref: str = "light") -> str:
    bridge = DesktopBridge(DemoClient(), demo=True, preferences=tmp_path / "prefs.json")
    changes = bridge.fetch_changes({"period": "week"})
    changes["report"]["projects"]["rows"][0]["project"] = LONG
    targets = bridge.get_project_targets()
    answers = {
        "fetch_changes": changes,
        "fetch_runs": bridge.fetch_runs({"period": "week"}),
        "get_project_targets": targets,
        "fetch_plans": bridge.fetch_plans("month"),
        "get_plan_settings": {"ok": True, "plans": []},
        "get_diagnostics_data": {"ok": True, "health": {}, "freshness": {"issues": ISSUES}},
        "get_usage_coverage": {"ok": False},
        "refresh_pricing": {"ok": True},
        "trigger_sync": {"ok": True},
    }
    api_js = "".join(
        f"api.{name} = async (...args) => {{ window.__calls.push(['{name}', ...args]); return structuredClone({json.dumps(answer)}); }};"
        for name, answer in answers.items()
    ) + "api.set_project_target = async (...args) => { window.__calls.push(['set_project_target', ...args]); return { ok: true, targets: [] }; };"
    return build_page(
        pref=pref, color_scheme=pref, report=week_report(), init={"demo": False, "period": "week"}, extra_css=FAST, api_js=api_js,
        settings={"ok": True, "connections": [], "machines": [], "setup": {}, "hubAvailable": False, "directory": directory()},
        probe=SCENES % {"project": json.dumps(targets["targets"][0]["project"])} + body,
    )


SCENES = """
const PROJECT = %(project)s;
const calls = name => window.__calls.filter(c => c[0] === name);
await until(() => state.report);
switchReportView('spend');
await until(() => !document.getElementById('changesBtn').hidden);
const sheet = document.getElementById('sheet');
const press = todo => [...sheet.querySelectorAll('[data-do]')].find(b => b.dataset.do === todo).click();
const type = (id, value) => { const el = document.getElementById(id); el.value = value; el.dispatchEvent(new Event('input', { bubbles: true })); };
const scenes = {
  line: () => document.getElementById('paneSpend') || document.querySelector('[data-pane="spend"]'),
  included: async () => { document.getElementById('includedBtn').click(); await until(() => sheet.textContent.includes('has not been read lately')); return sheet; },
  changes: async () => { document.getElementById('changesBtn').click(); await until(() => sheet.querySelector('.change-row')); return sheet; },
  target: async () => { openEntityCard('project::' + PROJECT); await until(() => sheet.querySelector('.target .meter')); return sheet; },
  form: async () => { openEntityCard('project::' + PROJECT); await until(() => sheet.querySelector('.target .meter')); press('target-edit:' + PROJECT); type('targetUsd', '-1');
    sheet.querySelector('#targetForm').requestSubmit(); await until(() => document.getElementById('targetUsdError').textContent); return sheet; },
  price: async () => { switchReportView('plans'); await until(() => document.querySelector('#plansList [data-do="plan:codex"]')); openPlanCard('codex');
    press('other-price:codex'); type('otherPrice', '100'); return sheet; },
  plan: async () => { switchReportView('plans'); await until(() => document.querySelector('#plansList [data-do="plan:codex"]')); openPlanCard('codex'); return sheet; },
  model: async () => { switchReportView('spend'); document.querySelector('#h9ModelBody .entry').click(); return sheet; },
  empty: async () => { targetBook.report.targets = []; openEntityCard('project::' + PROJECT); return sheet; },
  directory: async () => { await openSettings('sources'); await until(() => document.getElementById('directoryCard')); directoryBook.open.clear();
    document.querySelectorAll('#directoryCard details').forEach(d => { d.open = true; }); await wait(30); return document.getElementById('sheetBody'); },
};
const visibleText = root => [...root.querySelectorAll('*')].filter(el => !el.closest('svg, .sr-only, [hidden]') && el.checkVisibility() &&
  [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim()));
"""

FIT = """
const out = {};
for (const [name, open] of Object.entries(scenes)) {
  const root = await open();
  const seen = out[name] = { over: [], small: [], faint: [], overlap: [], words: root.textContent.match(/undefined|NaN|\\[object|Invalid/g) };
  for (const width of [480, 380, 336, 304]) {
    await setWidth(width);
    const box = root.getBoundingClientRect();
    if (root.scrollWidth > root.clientWidth + 1 || box.right > innerWidth + 0.5) seen.over.push([width, 'root', root.scrollWidth, root.clientWidth]);
    for (const el of visibleText(root)) {
      const r = el.getBoundingClientRect();
      if (r.right > box.right + 0.5 || r.left < box.left - 0.5) seen.over.push([width, el.textContent.trim().slice(0, 40)]);
    }
    const buttons = [...root.querySelectorAll('button, input, summary')].filter(el => el.checkVisibility() && !el.closest('.sr-only')).map(el => [el, el.getBoundingClientRect()]);
    buttons.forEach(([a, p], i) => buttons.slice(i + 1).forEach(([b, q]) => {
      if (a.contains(b) || b.contains(a)) return;
      if (Math.min(p.right, q.right) - Math.max(p.left, q.left) > 1.5 && Math.min(p.bottom, q.bottom) - Math.max(p.top, q.top) > 1.5) seen.overlap.push([width, a.id || a.textContent, b.id || b.textContent]);
    }));
  }
  await setWidth(380);
  seen.small = smallText().slice(0, 5);
  if (name !== 'line') for (const el of visibleText(root)) {
    if (el.closest(':disabled')) continue;
    const ratio = textContrast(el);
    if (ratio < 4.5) seen.faint.push([el.textContent.trim().slice(0, 40), Math.round(ratio * 100) / 100]);
  }
  seen.over = seen.over.slice(0, 5); seen.faint = seen.faint.slice(0, 5); seen.overlap = seen.overlap.slice(0, 5);
  if (cardOpen()) closeCard();
}
report(out);
"""


@needs_chrome
@browser
@pytest.mark.parametrize("pref", ["light", "dark"])
def test_every_new_card_fits_and_is_readable(tmp_path, pref):
    result = probe(page(tmp_path, FIT, pref), 440, tmp_path, height=760)
    assert set(result) == {"line", "included", "changes", "target", "form", "price", "plan", "model", "empty", "directory"}
    for name, seen in result.items():
        assert seen == {"over": [], "small": [], "faint": [], "overlap": [], "words": None}, (name, seen)


KEYS = """
const out = {};
const button = document.getElementById('includedBtn');
button.focus(); button.click();
await until(() => sheet.textContent.includes('has not been read lately'));
out.included = [document.querySelector('.verdict').textContent, ...[...sheet.querySelectorAll('.check.is-gap b')].map(b => b.textContent)];
out.reads = calls('get_diagnostics_data').length;
// A redraw keeps the open list, the focus in it and the message for a screen reader.
const fold = () => sheet.querySelector('[data-fold]');
const spoken = () => sheet.querySelector('[role=status]').textContent;
await until(spoken);
out.spoken = spoken();
state.report.tools[0].models = ['a', 'b', 'c'].map(name => ({ name, unpricedEvents: 1, pendingRateEvents: 1 }));
refreshCard();
fold().open = true; fold().querySelector('summary').focus();
const old = fold();
state.report.total.pendingRateEvents = 4;
refreshCard();
out.fold = [fold() !== old, fold().open, document.activeElement === fold().querySelector('summary')];
showToast('Saved'); await until(() => spoken() === 'Saved');
out.toast = [spoken(), sheet.querySelectorAll('[role=status]').length];
// A price refresh that fails gives the button its focus back.
const refresh = () => [...sheet.querySelectorAll('[data-do]')].find(b => b.dataset.do === 'included:prices');
window.pywebview.api.refresh_pricing = async () => { await wait(60); return { ok: false, error: 'No connection' }; };
refresh().focus(); refresh().click();
await until(() => spoken() === 'No connection'); await wait(30);
out.retry = document.activeElement === refresh();
// A message is still heard when the card closes right after it.
announce('Done'); closeCard(); await wait(60);
out.late = document.getElementById('liveRegion').textContent;
out.back = document.activeElement.id;

document.getElementById('changesBtn').click();
sheet.querySelector('[data-do="changes-by:models"]').focus();
press('changes-by:models'); await wait(20);
out.by = [document.activeElement.dataset.do, document.activeElement.getAttribute('aria-pressed')];
closeCard();

await scenes.form();
out.wrong = [document.activeElement.id, document.activeElement.getAttribute('aria-invalid'), calls('set_project_target').length];
type('targetUsd', '750'); sheet.querySelector('[name=targetWarn][value="70"]').click();
await loadUsage(true); await wait(50);
out.kept = [document.getElementById('targetUsd').value, sheet.querySelector('[name=targetWarn]:checked').value];
sheet.querySelector('#targetForm').requestSubmit();
await until(() => !document.getElementById('targetForm'));
out.saved = calls('set_project_target')[0];
out.after = document.getElementById('cardTitle').textContent;
closeCard();

await scenes.price();
await loadUsage(true); await wait(50);
out.price = [document.getElementById('otherPrice').value, document.getElementById('otherPriceResult').textContent];
out.writes = window.__calls.map(c => c[0]).filter(n => /plan/.test(n) && !/^(get|fetch)/.test(n));
closeCard();

await scenes.directory();
const query = document.getElementById('dirQuery_settings');
query.focus(); query.value = 'glm'; query.dispatchEvent(new Event('input', { bubbles: true }));
out.found = [...document.querySelectorAll('#dirTools_settings details:not([hidden])')].map(d => d.dataset.dirTool);
renderSettingsBody(); await wait(30);
out.typing = [document.activeElement.id, document.activeElement.value, document.activeElement.selectionStart];
document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
out.cleared = [document.getElementById('dirQuery_settings').value, state.settingsOpen];
report(out);
"""


@needs_chrome
@browser
def test_the_new_cards_keep_focus_typing_and_settings(tmp_path):
    result = probe(page(tmp_path, KEYS), 440, tmp_path, height=760)
    assert result["included"] == [
        "5 things to check", "3 events without a price", "2 events with incomplete token counts",
        "Northwind workshop laptop is offline", "Grok Build has not been read lately", "12 events are waiting to sync"]
    assert (result["reads"], result["back"]) == (1, "includedBtn")
    assert result["spoken"] == "5 things to check"
    assert result["retry"] is True and result["late"] == "Done"
    assert result["fold"] == [True, True, True] and result["toast"] == ["Saved", 1]
    assert result["by"] == ["changes-by:models", "true"]
    assert result["wrong"] == ["targetUsd", "true", 0]
    assert result["kept"] == ["750", "70"]
    assert result["saved"][2:] == [750, [70, 100]]
    assert result["after"] == result["saved"][1]
    assert result["price"][0] == "100" and "a fee up to" in result["price"][1]
    assert result["writes"] == []
    assert result["found"] == ["zai", "zcode"]
    assert result["typing"] == ["dirQuery_settings", "glm", 3]
    assert result["cleared"] == ["", True]
