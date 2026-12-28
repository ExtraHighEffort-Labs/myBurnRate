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
const scroller = scrollRoot('limits');
const cards = () => [...list.querySelectorAll('.provider-item')];
const keys = () => cards().map(c => c.dataset.key);
const saves = () => window.__calls.filter(c => c[0] === 'save_provider_order').map(c => c[1]);
const sameGrid = order => order.filter(key => keys().includes(key));
list.style.paddingBottom = '600px';   // room to scroll under the pointer
scroller.scrollTo({top: list.getBoundingClientRect().top + scroller.scrollTop - 120, behavior: 'instant'});
function gesture(item, id = 7) {
  const row = item.querySelector('.provider-row');
  const rect = row.getBoundingClientRect();
  const dispatch = (type, dx = 0, dy = 0, options = {}) => row.dispatchEvent(new PointerEvent(type, {
    pointerId: id, pointerType: 'mouse', isPrimary: true, bubbles: true, button: 0,
    buttons: type === 'pointerup' ? 0 : 1, clientX: rect.x + rect.width / 2 + dx,
    clientY: rect.y + rect.height / 2 + dy, ...options
  }));
  dispatch('pointerdown');
  return dispatch;
}
"""


@pytest.mark.parametrize("width", [304, 380, 440, 480])
def test_a_held_tool_follows_the_pointer_and_moves_once_on_release(tmp_path, width):
    html = build_page(
        probe=GESTURE
        + """
const item = cards()[0], before = keys();
const at = () => { const r = item.getBoundingClientRect(); return [r.left, r.top]; };
const [x0, y0] = at();
const send = gesture(item);
send('pointermove', 30, 20);
const travel = at().map((v, i) => v - [x0, y0][i]);
const held = at()[1];
scroller.scrollBy({top: 20, behavior: 'instant'});
scroller.dispatchEvent(new Event('scroll'));
const drift = at()[1] - held;
scroller.scrollBy({top: -20, behavior: 'instant'});
const dx = cards()[1].offsetLeft - item.offsetLeft + 10;
const positions = [], targets = [];
for (let i = 0; i < 15; ++i) {
  send('pointermove', dx + (i % 2), 0);
  positions.push(cards().indexOf(item));
  targets.push(dragState.before?.dataset.key);
}
const indicator = list.hasAttribute('data-drop');
send('pointerup', dx, 0);
await orderWrite;
const after = keys();
renderReport(structuredClone(state.report));
report({before, travel, positions, targets, indicator, drift, after, saved: saves().map(sameGrid), refreshed: keys()});
"""
    )
    result = probe(html, width, tmp_path, height=820)
    original = result["before"]
    expected = [original[1], original[0], *original[2:]]
    assert result["travel"] == pytest.approx([30, 20], abs=1)
    assert result["drift"] == pytest.approx(0, abs=1)
    assert result["indicator"] and result["positions"] == [0] * 15
    assert result["targets"] == [original[2]] * 15
    assert result["after"] == result["refreshed"] == expected
    assert result["saved"] == [expected]


def test_a_tool_can_be_dropped_in_another_row_or_at_the_end(tmp_path):
    html = build_page(
        probe=GESTURE
        + """
const original = keys(), drop = async (item, target, past) => {
  const send = gesture(item);
  const dx = target.offsetLeft - item.offsetLeft + past, dy = target.offsetTop - item.offsetTop;
  send('pointermove', dx, dy);
  send('pointerup', dx, dy);
  await orderWrite;
  await wait(200);
};
await drop(cards()[0], cards()[4], -10);
const down = keys();
await drop(cards()[1], cards().at(-1), 10);
report({original, down, end: keys()});
"""
    )
    result = probe(html, 440, tmp_path, height=820)
    first, *rest = result["original"]
    assert result["down"] == [*rest[:3], first, *rest[3:]]
    moved = result["down"][1]
    assert result["end"] == [k for k in result["down"] if k != moved] + [moved]


def test_a_press_that_barely_moves_or_scrolls_opens_nothing_and_saves_nothing(tmp_path):
    html = build_page(
        probe=GESTURE
        + """
const original = keys(), opened = [];
for (const kind of ['escape', 'scroll', 'plain']) {
  const send = gesture(cards()[1]);
  send('pointermove', 2, 2);
  if (kind === 'escape') window.dispatchEvent(new KeyboardEvent('keydown', {key:'Escape'}));
  if (kind === 'scroll') scroller.scrollBy({top:scroller.scrollTop >= 100 ? -100 : 100, behavior:'instant'});
  if (kind === 'scroll') await wait(60);
  send('pointerup', 2, 2);
  cards()[1].querySelector('.provider-row').dispatchEvent(new MouseEvent('click', {bubbles:true, detail:1}));
  opened.push(cardOpen());
  closeCard();
}
cards()[0].querySelector('.provider-row').dispatchEvent(new PointerEvent('pointerdown',
  {pointerId: 11, pointerType: 'touch', isPrimary: true, bubbles: true, button: 0, buttons: 1}));
const touchHeld = dragState.pointerId;
await orderWrite;
report({original, after:keys(), opened, touchHeld, writes:saves()});
"""
    )
    result = probe(html, 380, tmp_path, height=640)
    assert result["original"] == result["after"]
    assert result["opened"] == [False, False, True]
    assert result["touchHeld"] is None  # a finger scrolls the page
    assert not result["writes"]


def test_first_reorder_in_short_report_preserves_unavailable_provider_slots(tmp_path):
    html = build_page(
        probe=GESTURE
        + """
const original = keys();
const full = structuredClone(state.report), all = full.providers.map(p => p.key);
const missing = original[1];
renderReport({...full, providers:full.providers.filter(p => p.key !== missing)});
const shortened = keys();
cards()[0].querySelector('button').dispatchEvent(
  new KeyboardEvent('keydown', {key:'ArrowDown', altKey:true, bubbles:true}));
await orderWrite;
renderReport(full);
report({original, shortened, after: keys(), saved: saves(), total: all.length});
"""
    )
    result = probe(html, 440, tmp_path)
    expected = result["original"][:]
    assert result["shortened"] == [k for k in expected if k != expected[1]]
    # the tool that was away keeps its place between the two that swapped
    expected[0], expected[2] = expected[2], expected[0]
    assert result["after"] == expected
    (saved,) = result["saved"]
    assert len(saved) == result["total"] and [k for k in saved if k in expected] == expected


def test_abort_and_no_op_never_save_and_pending_refresh_is_delivered(tmp_path):
    html = build_page(
        probe=GESTURE
        + """
const original = keys(), clean = [], held = [];
for (const end of ['noop', 'escape', 'blur', 'pointercancel', 'lostpointercapture', 'no-buttons']) {
  const send = gesture(cards()[0]);
  const far = end === 'noop' ? [8, 0] : [150, 30];
  send('pointermove', ...far);
  gesture(cards()[1], 35)('pointerup', 150, 30);
  held.push(dragState.active && dragState.pointerId === 7);
  renderReport(structuredClone(state.report));
  if (end === 'escape') window.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}));
  if (end === 'blur') window.dispatchEvent(new Event('blur'));
  if (end === 'no-buttons') send('pointermove', ...far, {buttons: 0});
  if (end === 'pointercancel' || end === 'lostpointercapture') send(end, ...far);
  send('pointerup', ...far);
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
first('pointerup', cards()[2].offsetLeft - item.offsetLeft + 10);
await orderWrite;
const moved = keys();
await wait(40);
const second = gesture(item);
second('pointermove', -45);
const translate = item.style.translate;
await wait(260);
const intact = dragState.active && item.classList.contains('dragging') && item.style.translate === translate;
window.pywebview.api.save_provider_order = async () => ({ok:false});
second('pointerup', -400);
const ok = await orderWrite;
report({original, moved, intact, ok, restored: keys(), custom: sameGrid(state.providerOrder)});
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
switchReportView('spend');
const points = state.report.series.map((_, index) => {
  scrubTo(index);
  return chartTip.textContent.split(' · ').at(-1);
});
report({points, cache:metricCache.textContent});
""",
    )
    result = probe(html, 440, tmp_path)
    assert result["cache"] == "—"
    assert result["points"] == ["Unpriced", "$0.00", "$5.00"]


def test_expired_readings_and_hidden_profiles_do_not_rewrite_plan_history(tmp_path):
    html = build_page(
        probe="""
await until(() => state.report);
const quota = {limitKey:'5h', label:'5-hour', remainingPct:0, resetsAt:new Date(Date.now()-5000).toISOString()};
const provider = {key:'grok', name:'Grok', windows:[quota], urgency:{limitKey:'5h',level:'out'}};
const expired = cardSummary(provider, provider.windows);
const current = limitInfo({...quota, resetsAt:new Date(Date.now()+3600000).toISOString()});
const plan = {name:'Work', amountUsd:30, toolKey:'codex', cadence:'monthly',
    comparison:{accruedUsd:0.54, valueUsd:0.24, events:1, complete:true}};
const base = {...state.report, subscriptions:[plan], plans:{reference:plan.comparison, accruedUsd:0.54,
  multiple:0.24/0.54}, tools:[{key:'codex-work', valueUsd:2.75}]};
const shown = data => {
  state.report = {...base, ...data};
  renderPlans();
  return [plansList.querySelector('.entry-top'), planSay, planLine].map(el => el.textContent.replace(/\\s+/g, ' ').trim())
      .concat([planMetrics.hidden, planValue.textContent, planFees.textContent, planRecurring.textContent]);
};
switchReportView('plans');
report({expired, current:current.rem, drawer:renderWindowItem(quota), paid:shown({}),
    free:shown({subscriptions:[{...plan, amountUsd:null, comparison:{accruedUsd:0, events:0}}]}),
    pending:shown({plans:{pending:true}, subscriptions:[{...plan,comparison:null}]})});
"""
    )
    result = probe(html, 380, tmp_path)
    assert result["expired"]["sub"] == "Awaiting reading" and result["current"] == 0
    assert "0% left" not in result["drawer"]
    # The plan is compared with its own usage, never with the $2.75 another account used.
    assert result["paid"][0] == "Work$0.24 / $0.54" and result["paid"][1] == "0.4× plan cost"
    assert result["paid"][2] == "$0.24 at API rates · $0.54 in fees"
    assert result["paid"][3:] == [False, "$0.24", "$0.54", "$30"]
    assert result["free"][0] == "Workno paid plan"
    assert result["pending"][:4] == [
        "Work$30/mo",
        "Your plans changed",
        "Refresh usage to compare the updated plans.",
        True,
    ]


def test_small_window_menus_fit_and_all_options_can_receive_focus(tmp_path):
    html = build_page(
        probe="""
await until(() => state.report);
state.report.machines = Array.from({length:16}, (_,i) => ({id:'pc'+i, name:'PC '+i}));
const failures = [];
for (const pop of [h9RangePopover, scopePopover]) {
  if (pop === scopePopover) toggleScopePopover();
  else openH9RangePopover('h9MoreRangeBtn');
  await wait(310);
  const bounds = pop.getBoundingClientRect();
  if (bounds.top < 0 || bounds.bottom > innerHeight) failures.push(pop.id);
  for (const option of pop.children) {
    option.focus();
    const r = option.getBoundingClientRect();
    if (!option.contains(document.elementFromPoint(r.left+r.width/2, r.top+r.height/2))) failures.push(option.innerText);
  }
  closeH9RangePopover();
}
report({failures, computers:scopePopover.children.length});
"""
    )
    assert probe(html, 380, tmp_path, height=520) == {"failures": [], "computers": 17}


def test_calendar_intervals_and_pins_match_across_spend_detail_and_keyboard(tmp_path):
    summary = demo_summary("1mo")
    detail = demo_entity("tool", "codex", "1mo")
    for data in (summary, detail):
        data["window"]["to"] = "2026-10-12T16:00:00Z"
        data["series"] = [
            {
                "label": "Oct 10",
                "bucketKey": "Oct 10#0",
                "bucketStart": "2026-10-10T04:00:00Z",
                "total": 43000,
                "tokens": 43000,
                "byTool": {"codex": 43000},
            },
            {
                "label": "Oct 12",
                "bucketKey": "Oct 12#0",
                "bucketStart": "2026-10-12T04:00:00Z",
                "total": 5000,
                "tokens": 5000,
                "byTool": {"codex": 5000},
            },
        ]
    summary["displayTimezone"] = "America/New_York"
    summary["totals"].update(
        records=2, trackedValue=0.24, knownValue=0.24, tokens=48000
    )
    html = build_page(
        init={"demo": False},
        api_js=f"""
window.summaryData={json.dumps(summary)};
window.detailData={json.dumps(detail)};
api.fetch_analytics_summary = async () => ({{ok:true, summary:structuredClone(summaryData)}});
api.fetch_entity_detail = async () => ({{ok:true, entity:structuredClone(detailData)}});
""",
        probe="""
await until(() => state.report);
switchReportView('spend');
setH9Window('1mo');
await until(() => state.h9Summary?.window.key === '1mo');
chartWrap.dispatchEvent(new KeyboardEvent('keydown', {key:'End', bubbles:true}));
const lastDay = chartTip.textContent;
endScrub();
const endValue = heroValue.textContent;
document.querySelector('#breakdownTabs [data-group="details"]').click();
await until(() => h9ChartHits.children.length);
h9ChartHits.children[0].click();
const labels = [h9HoverLabel.textContent,h9ChartHits.children[0].ariaLabel,
                h9ChartTableBody.rows[0].cells[0].textContent,h9ChartTooltip.innerText];
summaryData.series[0].bucketStart = '2026-10-11T04:00:00Z';
await loadH9Analytics(false);
const pinned = state.h9Pinned;
await openH9Detail('tool','codex');
h9DetailHits.children[0].click();
labels.push(h9DetailHoverLabel.textContent, h9DetailHits.children[0].ariaLabel);
detailData.series[1].bucketStart = '2026-10-11T12:00:00Z';
await loadH9Detail(false);
report({labels, lastDay, endValue, pinned, detail:state.h9DetailPinned, fees:h9DetailSub.textContent});
""",
    )
    result = probe(html, 440, tmp_path)
    assert "5.0K tokens" in result["lastDay"] and result["endValue"] == "$0.24"
    assert all("Oct 10" in text and "Oct 11" in text for text in result["labels"])
    assert result["pinned"] is result["detail"] is None
    assert "Subscription fees are separate" in result["fees"]


def test_custom_plan_comparison_and_week_share_ignore_unrelated_usage(tmp_path):
    summary = demo_summary("1mo")
    summary["totals"].update(subscriptionUsd=0.54, trackedValue=40.08, records=1)
    summary["planComparison"] = {"multiple": None, "basis": "unavailable"}
    html = build_page(
        api_js=f"api.fetch_analytics_summary = async () => ({{ok:true, summary:{json.dumps(summary)}}});",
        probe="""
await until(() => state.report);
setH9Window('1mo');
await until(() => state.h9Summary?.planComparison);
const lines = [], raw = CanvasRenderingContext2D.prototype.fillText;
CanvasRenderingContext2D.prototype.fillText = function(text, x, y, ...args) {
  if (y === 352 || y === 108) lines.push(text);
  return raw.call(this, text, x, y, ...args);
};
drawWeekCard({usd:40.08, planUsd:0.54, planMultiple:null, tokens:100, scope:'all-computers',
              from:'2026-12-09T03:25:00Z', to:'2026-12-16T03:25:00Z', timezone:'America/New_York'});
const hours = labelH9Intervals({
  window:{key:'3h',to:'2026-11-01T06:30:00Z'}, displayTimezone:'America/New_York',
  series:[{bucketStart:'2026-11-01T05:20:00Z'}, {bucketStart:'2026-11-01T06:20:00Z'}]
}).series;
report({amount:heroValue.textContent, multiple:metricPlans.textContent, lines, labels:hours.map(b=>b.label)});
""",
    )
    result = probe(html, 440, tmp_path)
    assert result["amount"] == "$40.08" and result["multiple"] == "—"
    assert any("Dec 8 – Dec 15" in text for text in result["lines"])
    assert "Plan cost $0.54" in result["lines"]
    assert "EDT" in result["labels"][0] and "EST" in result["labels"][1]


def test_late_period_reply_and_failed_detail_switch_both_finish_loading(tmp_path):
    reports = {key: demo_report(key) for key in ("today", "week", "month")}
    html = build_page(
        init={"demo": False},
        api_js=f"""
const reports = {json.dumps(reports)}, detail = {json.dumps(demo_entity("tool", "codex", "mtd"))};
api.fetch_usage = async (p, m) => {{
  if (p === 'week') await new Promise(resolve => window.release = resolve);
  if (window.fail) return {{ok:false, error:'Offline'}};
  return {{ok:true, report:{{...reports[p], machine:m, scope:m==='all'?'all-computers':'computer',subscriptions:[]}}}};
}};
api.fetch_entity_detail = async (_,k,w,m) => ({{ok:true,entity:{{...detail,scope:m==='all'?'all-computers':'computer'}}}});
""",
        probe="""
await until(() => state.report);
switchReportView('spend');
setH9Window('1w');
await until(() => window.release);
setH9Window('mtd');
await until(() => state.report.period==='month' && !state.h9InFlight);
window.release();
await until(() => !usageInFlight);
const dim = heroSection.classList.contains('is-switching');
await openH9Detail('tool','codex');
const plan = h9DetailPlan.textContent;
window.fail = true;
selectScope('other');
await until(() => h9DetailStatus.querySelector('button'));
const retry = h9DetailStatus.querySelector('button');
const safe = !state.h9EntityData && retry.offsetHeight > 0;
window.fail = false;
retry.click();
await until(() => state.h9EntityData && h9DetailStatus.hidden);
report({dim, plan, safe, scope:state.h9EntityData?.scope});
""",
    )
    assert probe(html, 380, tmp_path, height=520) == {
        "dim": False,
        "plan": "No configured plan",
        "safe": True,
        "scope": "computer",
    }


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
              tools: [{name: 'OpenCode Go', usd: 123456.78, complete:false}], scope: 'all-computers'};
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
        amount:calls.find(c=>c.x===1120 && c.y===240).text, caption:calls.find(c=>c.y===312).text,
        ratio:calls.find(c=>c.y===352).text, footer:calls.find(c=>c.y===572).text});
"""
    )
    result = probe(html, 440, tmp_path)
    assert result["blocked"] and result["copies"] == 1
    assert result["headline"]["right"] < result["tool"]["x"]
    assert result["headline"]["text"].startswith("≥$")
    assert result["amount"].startswith("≥$")
    assert result["caption"] == "in recorded usage value"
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
