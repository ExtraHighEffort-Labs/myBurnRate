"""Behavior checks using the bundled page and a controlled desktop bridge."""

import json

import pytest

from spend_app.native_desktop import demo_entity, demo_summary
from tests_spend.test_wealthfront_ui import (
    browser,
    build_page,
    demo_report,
    needs_chrome,
    probe,
)

pytestmark = [browser, needs_chrome]


GESTURE = """
await until(() => document.querySelector('.provider-row'));
const list = document.getElementById('providerList');
const scroller = document.getElementById('scrollBody');
const cards = () => [...list.querySelectorAll('.provider-item')];
const keys = () => cards().map(c => c.dataset.key);
const saves = () => window.__calls.filter(c => c[0] === 'save_provider_order').map(c => c[1]);
scroller.scrollTo({top: list.getBoundingClientRect().top + scroller.scrollTop - 120, behavior: 'instant'});
function gesture(item, id = 7) {
  const grip = item.querySelector('.drag-grip');
  const rect = grip.getBoundingClientRect();
  const dispatch = (type, dy, options = {}) => grip.dispatchEvent(new PointerEvent(type, {
    pointerId: id, pointerType: 'mouse', isPrimary: true, bubbles: true, button: 0,
    buttons: type === 'pointerup' ? 0 : 1, clientX: rect.x + rect.width / 2,
    clientY: rect.y + rect.height / 2 + dy, ...options
  }));
  dispatch('pointerdown', 0);
  return dispatch;
}
"""


@pytest.mark.parametrize("width", [304, 380, 440, 480])
def test_steady_grip_drag_follows_pointer_and_moves_once_on_release(tmp_path, width):
    html = build_page(
        probe=GESTURE
        + """
const item = cards()[0], before = keys();
const y0 = item.getBoundingClientRect().top;
const send = gesture(item);
send('pointermove', 45);
const travel = item.getBoundingClientRect().top - y0;
const dy = cards()[1].offsetTop - item.offsetTop + 10;
const positions = [], targets = [];
for (let i = 0; i < 15; ++i) {
  send('pointermove', dy, { clientX: 20 + (i % 2) });
  positions.push(cards().indexOf(item));
  targets.push(dragState.before?.dataset.key);
}
const indicator = list.hasAttribute('data-drop');
const held = item.getBoundingClientRect().top;
scroller.scrollBy({top: 90, behavior: 'instant'});
scroller.dispatchEvent(new Event('scroll'));
const drift = item.getBoundingClientRect().top - held;
scroller.scrollBy({top: -90, behavior: 'instant'});
send('pointerup', dy);
await orderWrite;
const after = keys();
renderReport(structuredClone(state.report), false);
report({before, travel, positions, targets, indicator, drift, after, saved: saves(), refreshed: keys()});
"""
    )
    result = probe(html, width, tmp_path, height=820)
    original = result["before"]
    expected = [original[1], original[0], *original[2:]]
    assert result["travel"] == pytest.approx(45, abs=1)
    assert result["drift"] == pytest.approx(0, abs=1)
    assert result["indicator"] and result["positions"] == [0] * 15
    assert result["targets"] == [original[2]] * 15
    assert result["after"] == result["refreshed"] == expected
    assert result["saved"] == [expected]


def test_first_reorder_in_short_report_preserves_unavailable_provider_slots(tmp_path):
    html = build_page(
        probe=GESTURE
        + """
const original = keys();
const full = structuredClone(state.report);
const visible = [original[0], original[2], original[3]];
renderReport({...full, providers:full.providers.filter(p=>visible.includes(p.key))}, false);
const shortened = keys();
cards()[0].querySelector('button').dispatchEvent(
  new KeyboardEvent('keydown', {key:'ArrowDown', altKey:true, bubbles:true}));
await orderWrite;
renderReport(full, false);
report({original, shortened, after: keys(), saved: saves()});
"""
    )
    result = probe(html, 440, tmp_path)
    expected = result["original"][:]
    assert result["shortened"] == [expected[0], expected[2], expected[3]]
    expected[0], expected[2] = expected[2], expected[0]
    assert result["after"] == expected
    assert result["saved"] == [expected]


def test_abort_and_no_op_never_save_and_pending_refresh_is_delivered(tmp_path):
    html = build_page(
        probe=GESTURE
        + """
const original = keys(), clean = [], held = [];
for (const end of ['noop', 'escape', 'blur', 'pointercancel', 'lostpointercapture', 'no-buttons']) {
  const send = gesture(cards()[0]);
  const distance = end === 'noop' ? 8 : 115;
  send('pointermove', distance);
  gesture(cards()[1], 35)('pointerup', 115);
  held.push(dragState.active && dragState.pointerId === 7);
  renderReport(structuredClone(state.report), false);
  if (end === 'escape') window.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}));
  if (end === 'blur') window.dispatchEvent(new Event('blur'));
  if (end === 'no-buttons') send('pointermove', distance, {buttons: 0});
  if (end === 'pointercancel' || end === 'lostpointercapture') send(end, distance);
  send('pointerup', distance);
  await wait(15);
  clean.push(dragState.pointerId === null && !dragState.pendingRender &&
    !document.body.classList.contains('dragging-active') && !list.hasAttribute('data-drop'));
}
report({original, after: keys(), held, clean, writes: saves(), custom: state.providerOrder});
"""
    )
    result = probe(html, 440, tmp_path, height=800)
    assert result["original"] == result["after"]
    assert all(result["held"]) and all(result["clean"])
    assert result["writes"] == result["custom"] == []


def test_fast_release_regrab_then_failed_save_restores_last_success(tmp_path):
    html = build_page(
        probe=GESTURE
        + """
const original = keys(), item = cards()[0];
const first = gesture(item);
first('pointermove', 8);
first('pointerup', cards()[2].offsetTop);
await orderWrite;
const moved = keys();
await wait(40);
const second = gesture(item);
second('pointermove', -45);
const translate = item.style.translate;
await wait(260);
const intact = dragState.active && item.classList.contains('dragging') && item.style.translate === translate;
window.pywebview.api.save_provider_order = async () => ({ok:false});
second('pointerup', -180);
const ok = await orderWrite;
report({original, moved, intact, ok, restored: keys(), custom: state.providerOrder});
"""
    )
    result = probe(html, 440, tmp_path, height=900)
    assert result["moved"][2] == result["original"][0]
    assert result["intact"] and result["ok"] is False
    assert result["restored"] == result["moved"] == result["custom"]


def test_chart_distinguishes_unpriced_measured_zero_and_subtotal(tmp_path):
    data = demo_report()
    data["total"].update(
        valueUsd=5.0, complete=False, cacheReusePct=None, unpricedEvents=1
    )
    data["series"] = [
        {
            "label": "1 AM",
            "tokens": 100,
            "bucketUsd": None,
            "bucketUsdComplete": False,
            "cumulativeTokens": 100,
            "cumulativeUsd": None,
            "cumulativeUsdComplete": False,
        },
        {
            "label": "2 AM",
            "tokens": 100,
            "bucketUsd": 0,
            "bucketUsdComplete": True,
            "cumulativeTokens": 200,
            "cumulativeUsd": 0,
            "cumulativeUsdComplete": False,
        },
        {
            "label": "3 AM",
            "tokens": 100,
            "bucketUsd": 5,
            "bucketUsdComplete": True,
            "cumulativeTokens": 300,
            "cumulativeUsd": 5,
            "cumulativeUsdComplete": False,
        },
    ]
    html = build_page(
        report=data,
        probe="""
await until(() => state.report);
const points = state.report.series.map((_, index) => {
  scrubTo(index);
  return [heroValue.textContent, heroTokensContext.textContent];
});
report({points, cache:metricCache.textContent});
""",
    )
    result = probe(html, 440, tmp_path)
    assert result["cache"] == "—"
    assert result["points"] == [
        ["Unpriced", "through 1 AM (unpriced)"],
        ["≥$0.00", "through 2 AM (+$0.00)"],
        ["≥$5.00", "through 3 AM (+$5.00)"],
    ]


def test_generic_fallback_offers_retry_and_only_rejection_requests_sign_in(tmp_path):
    html = build_page(
        init={"demo": False},
        probe="""
await until(() => state.report);
const actions = [null, 'hub_unreachable', 'hub_rejected'].map(lastError => {
  renderReport({...state.report, scope:'local-fallback', sync:{role:'spoke', lastError},
    warning:'Sign in from Settings for All computers, or reconnect your hub.'});
  return document.querySelector('#noticeBanner [data-recovery-action]')?.dataset.recoveryAction;
});
report({actions});
""",
    )
    assert probe(html, 440, tmp_path)["actions"] == [
        "retry_sync",
        "retry_sync",
        "sign_in",
    ]


def test_share_suppresses_stale_data_and_keeps_long_amount_inside_column(tmp_path):
    html = build_page(
        probe="""
await until(() => state.report);
const week = {usd: 123456.78, planUsd: 19, tokens: 20000, complete: false,
              tools: [{name: 'OpenCode Go', usd: 123456.78}], scope: 'all-computers'};
const api = window.pywebview.api;
let copies = 0;
api.copy_image_to_clipboard = async () => { copies++; return {ok:true}; };
for (const bad of [{scope:'unavailable'}, {hubCached:true}, {scope:'local-fallback'}, {scope:'computer'}]) {
  api.get_week_share_data = async () => ({ok:true, week: {...week, ...bad}});
  await shareWeek();
}
const blocked = copies === 0 && drawWeekCard({...week, scope:'unavailable'}) === null;
const calls = [], raw = CanvasRenderingContext2D.prototype.fillText;
CanvasRenderingContext2D.prototype.fillText = function(text, x, y, ...args) {
  calls.push({text, x, y, right:x+this.measureText(text).actualBoundingBoxRight});
  return raw.call(this, text, x, y, ...args);
};
api.get_week_share_data = async () => ({ok:true, week});
await shareWeek();
report({blocked, copies, headline:calls.find(c=>c.y===265), tool:calls.find(c=>c.text==='OpenCode Go'),
        ratio:calls.find(c=>c.y===352).text, footer:calls.find(c=>c.y===572).text});
"""
    )
    result = probe(html, 440, tmp_path)
    assert result["blocked"] and result["copies"] == 1
    assert result["headline"]["right"] < result["tool"]["x"]
    assert result["headline"]["text"].startswith("≥$")
    assert "≥6497.7×" in result["ratio"]
    assert "All computers" in result["footer"]


def test_detail_keeps_last_reading_with_warning_and_back_reloads_correct_period(
    tmp_path,
):
    reports = {key: demo_report(key) for key in ("today", "week", "month")}
    summaries = {key: demo_summary(key) for key in ("1d", "1w", "1mo")}
    details = {key: demo_entity("tool", "codex", key) for key in ("1d", "1w")}
    html = build_page(
        init={"demo": False},
        api_js=f"""
const reports = {json.dumps(reports)}, summaries = {json.dumps(summaries)}, details = {json.dumps(details)};
api.fetch_usage = async period => ({{ok:true, report:reports[period]}});
api.fetch_analytics_summary = async key => ({{ok:true, summary:summaries[key]}});
api.fetch_entity_detail = async (_,k,w) => window.fail ? {{ok:false}} : {{ok:true, entity:details[w]}};
""",
        probe="""
await until(() => state.report);
switchReportView('spend');
await openH9Detail('tool', 'codex');
window.fail = true;
await loadH9Detail(false);
const retained = !!state.h9EntityData && !h9DetailStatus.hidden && /last reading/.test(h9DetailStatus.textContent);
window.fail = false;
await loadH9Detail(false);
const recovered = h9DetailStatus.hidden;
setH9Window('1w');
closeH9Detail();
switchReportView('limits');
await until(() => state.report.period === 'week');
const week = state.report.period;
setH9Window('1mo');
switchReportView('plans');
await until(() => state.report.period === 'month');
const month = state.report.period;
renderReport({...state.report, hubCached:true}, false);
const cached = liveText.textContent;
window.pywebview.api.fetch_usage = async () => { throw Error('offline'); };
await loadUsage();
report({retained, recovered, week, month, cached, failed:liveText.textContent});
""",
    )
    assert probe(html, 440, tmp_path) == {
        "retained": True,
        "recovered": True,
        "week": "week",
        "month": "month",
        "cached": "Cached",
        "failed": "Unavailable",
    }
