"""Figures the desktop page computes itself: the headline, Burn rate and plan chips.

Regression cover for audit findings T8a-1 (headline of unpriced-only usage),
T8b-1 (rate on the 15m and 30m ranges) and T8a-2 (the per-plan value chip).

Most tests load the real JavaScript partials into a Node ``vm`` context with a
stub DOM: no browser, no network, a fixed clock and locale, and animation
frames that run only when a scenario flushes them. The last three repeat one
case per finding in the built page in headless Chrome.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import UTC, datetime
from html import unescape

import pytest

from spend_app import aggregate
from spend_app.db import UsageEvent, connect, initialize, upsert_usage_event
from spend_app.native_usage import usage_report
from spend_app.plan_service import apply_mutation, list_plans
from spend_app.pricing import PricingEngine
from spend_app.ui.build import JS_PARTS, UI_DIR
from tests_spend.test_api import make_settings
from tests_spend.test_h9_desktop_analytics import _build_h9_fixtures, _h9_api_js
from tests_spend.test_wealthfront_ui import (
    FAST,
    browser,
    build_page,
    demo_report,
    needs_chrome,
    probe,
)

NODE = shutil.which("node")

NOW = "2026-12-07T12:00:00Z"

HARNESS_JS = r"""
"use strict";
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const job = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));

function makeElement(id) {
  const classes = new Set();
  const attrs = new Map();
  return {
    id, textContent: "", innerHTML: "", value: "", hidden: false, disabled: false, inert: false,
    isConnected: true, children: [], dataset: {},
    style: { setProperty() {}, removeProperty() {} },
    scrollTop: 0, scrollLeft: 0, clientWidth: 0, clientHeight: 0, offsetWidth: 0, offsetHeight: 0,
    classList: {
      add: (...names) => names.forEach(name => classes.add(name)),
      remove: (...names) => names.forEach(name => classes.delete(name)),
      toggle(name, force) {
        const on = force === undefined ? !classes.has(name) : Boolean(force);
        if (on) classes.add(name); else classes.delete(name);
        return on;
      },
      contains: name => classes.has(name),
    },
    setAttribute: (key, value) => { attrs.set(key, String(value)); },
    toggleAttribute: (key, on) => { if (on) attrs.set(key, ""); else attrs.delete(key); return on; },
    getAttribute: key => (attrs.has(key) ? attrs.get(key) : null),
    removeAttribute: key => { attrs.delete(key); },
    hasAttribute: key => attrs.has(key),
    addEventListener() {}, removeEventListener() {}, dispatchEvent: () => true,
    querySelector: selector => (/^[a-z]+$/.test(selector) ? byId(id + " " + selector) : null), querySelectorAll: () => [],
    closest: () => null, matches: () => false, contains: () => false,
    appendChild: child => child, insertBefore: child => child, removeChild: child => child,
    append() {}, prepend() {}, remove() {}, replaceChildren() {}, insertAdjacentHTML() {},
    focus() {}, blur() {}, click() {}, scrollTo() {}, scrollIntoView() {},
    setPointerCapture() {}, releasePointerCapture() {},
    getBoundingClientRect: () => ({ left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 }),
    animate: () => ({ finished: Promise.resolve(), cancel() {} }),
    getContext: () => null,
  };
}

const elements = new Map();
const byId = id => {
  if (!elements.has(id)) elements.set(id, makeElement(id));
  return elements.get(id);
};

byId("ovZoom").children = [makeElement("short"), makeElement("long")];

const NOW = Date.parse(job.now);
class FixedDate extends Date {
  constructor(...args) { if (args.length) super(...args); else super(NOW); }
  static now() { return NOW; }
}

// Frames never run on their own: a scenario counts them or flushes them.
const frames = new Map();
let nextFrame = 1;
const quiet = (...args) => console.error(...args);
const observer = class { observe() {} unobserve() {} disconnect() {} };
const events = new EventTarget();

const sandbox = {
  console: { log: quiet, info: quiet, debug: quiet, warn: quiet, error: quiet },
  queueMicrotask,
  Date: FixedDate,
  document: {
    getElementById: byId,
    querySelector: selector => byId("qs:" + selector),
    querySelectorAll: () => [],
    addEventListener() {}, removeEventListener() {},
    createElement: tag => makeElement("created:" + tag),
    createElementNS: (ns, tag) => makeElement("created:" + tag),
    createDocumentFragment: () => makeElement("fragment"),
    documentElement: byId("documentElement"),
    body: byId("body"),
    hidden: false,
    activeElement: null,
    fonts: { ready: Promise.resolve() },
  },
  setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0, clearInterval() {},
  requestAnimationFrame(fn) { const id = nextFrame++; frames.set(id, fn); return id; },
  cancelAnimationFrame(id) { frames.delete(id); },
  pendingFrames: () => frames.size,
  runFrames(timestamp) {
    for (let round = 0; round < 50 && frames.size; round++) {
      const due = [...frames.values()];
      frames.clear();
      due.forEach(fn => fn(timestamp));
    }
  },
  performance: { now: () => 0 },
  navigator: { userAgent: "node", platform: "Win32", clipboard: { writeText: async () => {} } },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  matchMedia: () => ({
    matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {},
  }),
  getComputedStyle: () => ({ getPropertyValue: () => "" }),
  ResizeObserver: observer, IntersectionObserver: observer, MutationObserver: observer,
  CSS: { escape: value => String(value), supports: () => false },
  innerWidth: 440, innerHeight: 640, devicePixelRatio: 1,
  Event, addEventListener: events.addEventListener.bind(events),
  removeEventListener: events.removeEventListener.bind(events), dispatchEvent: events.dispatchEvent.bind(events),
  burnrateTheme: {
    onChange() {}, pref: () => "light", apply() {}, get: () => "light", set() {}, resolved: () => "light",
  },
  pywebview: undefined, // set after the partials load, so the page does not boot itself
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
sandbox.self = sandbox;
const context = vm.createContext(sandbox);

// Pin the viewer's money locale for both direct and reusable formatters.
vm.runInContext(`(() => {
  const native = Number.prototype.toLocaleString;
  Number.prototype.toLocaleString = function (locales, options) {
    return native.call(this, locales || "en-US", options);
  };
  Intl.NumberFormat = class extends Intl.NumberFormat {
    constructor(locales = "en-US", options) { super(locales, options); }
  };
})();`, context);

// One script, as in the built page: a partial may use a function that a later one declares.
vm.runInContext(job.parts.map(part => fs.readFileSync(path.join(job.jsDir, part), "utf8")).join(""), context, { filename: "page.js" });
sandbox.pywebview = { api: Object.fromEntries(job.api.map(name => [name, async () => ({ ok: false })])) };
vm.runInContext("globalThis.fixture = " + JSON.stringify(job.fixture) + ";", context);
const result = vm.runInContext("(function () {\n" + job.scenario + "\n})()", context, { filename: "scenario.js" });
// A scenario that drives an async page call returns a promise; its value is the result.
Promise.resolve(result).then(value => process.stdout.write(JSON.stringify(value === undefined ? null : value)));
"""


def run_page(
    tmp_path, scenario: str, *, fixture: dict | None = None, api: tuple[str, ...] = ()
):
    """Run ``scenario`` (a JavaScript function body) in the page and return what it returns."""
    if NODE is None:
        pytest.skip("node is needed to run the page's JavaScript")
    harness = tmp_path / "page_harness.js"
    harness.write_text(HARNESS_JS, encoding="utf-8")
    job = tmp_path / "page_job.json"
    job.write_text(
        json.dumps(
            {
                "jsDir": str(UI_DIR / "js"),
                "parts": list(JS_PARTS),
                "api": list(api),
                "now": NOW,
                "fixture": fixture or {},
                "scenario": scenario,
            }
        ),
        encoding="utf-8",
    )
    result = subprocess.run(
        [NODE, str(harness), str(job)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def chips(html: str) -> list[str]:
    """Text of every plan comparison in the rendered Settings list."""
    return re.findall(r'<span class="plan-roi-badge[^"]*">([^<]*)</span>', html)


def plain(html: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", "", html)).split())


def plan_rows(html: str) -> list[str]:
    """Every row of the Plans view, as "name: what it returned / what it cost"."""
    rows = re.findall(r'<span class="entry-top">.*?<b>(.*?)</b>.*?<span class="cost[^"]*">(.*?)</span></span>', html, re.DOTALL)
    return [f"{plain(name)}: {plain(cost)}" for name, cost in rows]


def test_a_count_that_rounds_up_to_the_next_unit_uses_that_unit(tmp_path):
    counts = [999, 999_949, 999_950, 1_200_000, 999_949_999, 999_950_000]

    out = run_page(tmp_path, "return fixture.counts.map(fmtTokens);", fixture={"counts": counts})

    assert out == ["999", "999.9K", "1.0M", "1.2M", "999.9M", "1.00B"]


def test_dashboard_money_keeps_distinct_rounding_and_missing_values(tmp_path):
    result = run_page(
        tmp_path,
        """
        return [null, undefined, "", NaN, Infinity, -0.001, -0, 0, "0.004", 0.005,
                2.675, 999.999, 1000.5, -1001.25].map(n => [fmtMoney(n), h9Usd(n)]);
        """,
    )
    assert result == [
        ["Unpriced", "—"], ["Unpriced", "—"], ["$0.00", "—"],
        ["Unpriced", "—"], ["Unpriced", "—"], ["Unpriced", "$-0.00"],
        ["$-0.00", "$-0.00"], ["$0.00", "$0.00"], ["<$0.01", "<$0.01"],
        ["$0.01", "$0.01"], ["$2.68", "$2.68"], ["$1,000.00", "$1,000.00"],
        ["$1,000.50", "$1,001"], ["Unpriced", "$-1,001.25"],
    ]


def test_hover_labels_follow_report_zone_dst_and_invalid_dates(tmp_path):
    out = run_page(
        tmp_path,
        """
        Intl.DateTimeFormat = class extends Intl.DateTimeFormat {
          constructor(locales, options) { super(locales?.length ? locales : "en-US", options); }
        };
        const ny = "America/New_York", hour = 3600000;
        const spring = Date.parse("2026-03-08T06:30:00Z");
        const fall = Date.parse("2026-11-01T05:30:00Z");
        const label = (t, zone) => intervalLabel(t, t + hour, zone);
        let invalidZone;
        try { label(spring, "invalid/zone"); } catch (e) { invalidZone = e.name; }
        return [label(spring, ny), label(spring, "UTC"), label(fall, ny),
          intervalLabel(spring, spring + 23 * hour, ny),
          intervalLabel(NaN, NaN, ny), invalidZone,
          intervalLabel(spring, spring + 24 * hour, "invalid/zone") ===
            intervalLabel(spring, spring + 24 * hour)];
        """,
    )
    assert out == [
        "Sun Mar 8 1:30 – 3:30\xa0AM",
        "Sun Mar 8 6:30 – 7:30\xa0AM",
        "Sun Nov 1 1:30 – 1:30\xa0AM",
        "Mar 8 – 9",
        "Invalid Date Invalid\xa0Date – Invalid\xa0Date",
        "RangeError",
        True,
    ]


def test_dashboard_formatters_follow_language_changes(tmp_path):
    out = run_page(
        tmp_path,
        """
        // Simulate a change to the webview's default locale without reloading the page.
        let locale = "en-US", count = 0;
        Intl.NumberFormat = class extends Intl.NumberFormat {
          constructor(locales, options) { super(locales ?? locale, options); count++; }
        };
        Intl.DateTimeFormat = class extends Intl.DateTimeFormat {
          constructor(locales, options) { super(locales?.length ? locales : locale, options); count++; }
        };
        const read = () => [fmtMoney(1234.56), h9Usd(1234.56),
          wlMapWeekday("2026-12-07") === new Date("2026-12-07T12:00:00Z")
            .toLocaleDateString(locale, { weekday: "short", timeZone: "UTC" }),
          intervalLabel(Date.now(), Date.now() + 3600000, "UTC")];
        const before = read(), first = count;
        read();
        const reused = first > 0 && count === first;
        locale = "de-DE";
        window.dispatchEvent(new Event("languagechange"));
        return [before, reused, read()];
        """,
    )
    assert out == [
        ["$1,234.56", "$1,235", True, "12:00 – 1:00\xa0PM"],
        True,
        ["$1.234,56", "$1,235", True, "12:00 – 13:00"],
    ]


# ---- T8a-1: the headline of a period whose usage has no price ----------------------


def _report(total: dict, **extra) -> dict:
    return {
        "scope": "all-computers",
        "total": total,
        "tools": [],
        "machines": [],
        **extra,
    }


UNPRICED_ONLY = _report(
    {"events": 5, "tokens": 1_200_000, "valueUsd": None, "complete": False}
)

HERO_UNPRICED = """
const shown = () => document.getElementById("heroValue").textContent;
const out = {};
state.report = fixture.report;
state.displayedUsd = 0;                    // first paint after start-up
paintHeroText(fixture.report, true);       // the animated path renderReport takes
out.firstPaint = shown();
state.displayedUsd = 12.34;                // arriving from a priced period: the counter would run
paintHeroText(fixture.report, true);
out.afterPricedPeriod = shown();
out.framesQueued = pendingFrames();
runFrames(10000);                          // let any count animation finish
out.afterAnimation = shown();
out.countsFrom = state.displayedUsd;
out.gapButton = document.getElementById("includedBtn").textContent;
paintHeroText(fixture.report, false);      // the non-animated path
out.plainPath = shown();
return out;
"""


def test_unpriced_only_usage_never_shows_a_zero_dollar_headline(tmp_path):
    out = run_page(tmp_path, HERO_UNPRICED, fixture={"report": UNPRICED_ONLY})

    assert out == {
        "firstPaint": "Unpriced",
        "afterPricedPeriod": "Unpriced",
        "framesQueued": 0,
        "afterAnimation": "Unpriced",
        "countsFrom": 0,
        "gapButton": "Why unpriced?",
        "plainPath": "Unpriced",
    }


FULL_RENDER = """
state.report = fixture.report;
renderReport(fixture.report);              // what the window does with every report
runFrames(10000);
return {
  value: document.getElementById("heroValue").textContent,
  tokens: document.getElementById("heroTokens").innerHTML,
};
"""


def test_full_render_of_unpriced_only_usage_shows_unpriced(tmp_path):
    out = run_page(tmp_path, FULL_RENDER, fixture={"report": UNPRICED_ONLY})

    assert out == {"value": "Unpriced", "tokens": "1.2M tokens"}


def test_a_measured_zero_is_a_price_and_no_tool_at_all_is_a_dash(tmp_path):
    out = run_page(
        tmp_path,
        """
        const shown = () => document.getElementById("heroValue").textContent;
        const out = {};
        const paintHeroText = (report, animate) => { state.report = report; globalThis.paintHeroText(report, animate); };
        state.displayedUsd = 0;
        paintHeroText(fixture.priced, true);
        out.pricedFramesQueued = pendingFrames();
        runFrames(10000);
        out.priced = shown();
        out.pricedCountsFrom = state.displayedUsd;
        paintHeroText(fixture.measuredZero, true);
        runFrames(10000);
        out.measuredZero = shown();
        paintHeroText(fixture.empty, true);
        runFrames(10000);
        out.empty = shown();
        paintHeroText(fixture.unavailable, true);
        out.unavailable = shown();
        return out;
        """,
        fixture={
            "priced": _report(
                {"events": 5, "tokens": 900_000, "valueUsd": 12.34, "complete": True}
            ),
            "measuredZero": _report(
                {"events": 5, "tokens": 900_000, "valueUsd": 0, "complete": True}
            ),
            "empty": _report(
                {"events": 0, "tokens": 0, "valueUsd": None, "complete": True}
            ),
            "unavailable": {**UNPRICED_ONLY, "scope": "unavailable"},
        },
    )

    assert out == {
        "pricedFramesQueued": 1,
        "priced": "$12.34",
        "pricedCountsFrom": 12.34,
        "measuredZero": "$0.00",
        "empty": "\u2014",
        "unavailable": "Unavailable",
    }


# ---- T8b-1: Burn rate and plan multiple on the ranges picked from More -------------

MORE_RANGE = """
const out = {};
for (const row of fixture.rows) {
  const to = Date.parse(fixture.now);
  state.report = fixture.report;
  state.period = "today";
  state.analyticsWindow = row.window;
  state.tool = "all";
  state.machine = "all";
  state.h9Summary = {
    window: {
      key: row.window, label: row.window,
      from: new Date(to - row.minutes * 60000).toISOString(), to: new Date(to).toISOString(),
    },
    totals: { records: 5, trackedValue: row.usd, knownValue: row.usd, tokens: 1000000, cacheReusePct: 50,
              subscriptionUsd: row.accrued },
    subscriptions: [{ name: "Plan", toolKey: "claude-code", amountUsd: 200, cadence: "monthly" }],
    tools: [], series: [],
  };
  state.h9SummaryScope = h9ScopeKey();
  h9SyncHeroFromFilter(false);
  const text = id => document.getElementById(id).textContent;
  out[row.name] = [
    text("heroValue"),
    text("metricRate") + " " + text("metricRateNote"),
    text("metricPlans") + " " + text("metricPlansNote"),
  ];
}
return out;
"""


def _more_range(tmp_path, rows: list[dict]) -> dict:
    return run_page(
        tmp_path,
        MORE_RANGE,
        fixture={
            "now": NOW,
            # The summary service supplies the same-window accrual, including
            # the calendar floor in this fixture. The desktop must use it directly.
            "rows": [
                {"accrued": 200 * (60 if r["window"] == "ytd" else r["minutes"]) / (30 * 1440), **r}
                for r in rows
            ],
            "report": _report(
                {"events": 5, "tokens": 1_000_000, "valueUsd": 40, "complete": True}
            ),
        },
        api=("fetch_analytics_summary",),
    )


def test_short_ranges_use_their_real_length_for_rate_and_plan_multiple(tmp_path):
    # A $200 a month plan accrues $200 * hours / 24 / 30 over a fixed-length range.
    out = _more_range(
        tmp_path,
        [
            {"name": "15m $2.00", "window": "15m", "minutes": 15, "usd": 2.0},
            {"name": "30m $2.00", "window": "30m", "minutes": 30, "usd": 2.0},
            {"name": "15m $0.50", "window": "15m", "minutes": 15, "usd": 0.5},
            {"name": "30m $1.00", "window": "30m", "minutes": 30, "usd": 1.0},
            {"name": "1h $2.00", "window": "1h", "minutes": 60, "usd": 2.0},
            {"name": "6h $12.00", "window": "6h", "minutes": 360, "usd": 12.0},
        ],
    )

    assert out == {
        # 28.8x and 14.4x: the page prints a multiple of ten or more as a whole number.
        "15m $2.00": ["$2.00", "$8.00 per hour", "29× of plan cost"],
        "30m $2.00": ["$2.00", "$4.00 per hour", "14× of plan cost"],
        "15m $0.50": ["$0.50", "$2.00 per hour", "7.2× of plan cost"],
        "30m $1.00": ["$1.00", "$2.00 per hour", "7.2× of plan cost"],
        "1h $2.00": ["$2.00", "$2.00 per hour", "7.2× of plan cost"],
        "6h $12.00": ["$12.00", "$2.00 per hour", "7.2× of plan cost"],
    }


def test_more_range_uses_actual_accrual_and_never_guesses_from_monthly_price(tmp_path):
    rows = [
        {"name": key, "window": "1mo", "minutes": 30 * 1440, "usd": 8.00206, "accrued": cost}
        for key, cost in [("late start", 0.5), ("missing", None), ("free", 0)]
    ]
    out = _more_range(tmp_path, rows)
    assert out["late start"][2] == "16× of plan cost"
    assert out["missing"][2] == out["free"][2] == "— no plan data"


def test_calendar_range_that_just_started_keeps_the_one_hour_floor(tmp_path):
    # Year to date, half an hour into the year: the floor that guards an
    # early-morning Today still applies to a range that starts at a calendar boundary.
    out = _more_range(
        tmp_path, [{"name": "ytd", "window": "ytd", "minutes": 30, "usd": 1.0}]
    )

    assert out == {"ytd": ["$1.00", "$24.00 per day", "3.6× of plan cost"]}


# ---- T8a-2: the per-plan value chip ------------------------------------------------


def _provider(
    key: str, value: float | None, *, tokens: int = 4_000_000, complete: bool = True
) -> dict:
    return {
        "key": key,
        "name": key,
        "tokens": tokens,
        "valueUsd": value,
        "complete": complete,
    }


def _plan_report(
    value: float | None,
    providers: list[dict],
    plans: dict | None,
    *,
    complete: bool = True,
) -> dict:
    return _report(
        {"events": 40, "tokens": 4_000_000, "valueUsd": value, "complete": complete},
        providers=providers,
        providersAuthoritative=True,
        plans=plans,
    )


def _subscription(
    name: str, tool_key: str, amount: float, cadence: str = "monthly"
) -> dict:
    return {
        "name": name,
        "toolKey": tool_key,
        "amountUsd": amount,
        "cadence": cadence,
        "planState": "paid",
    }


PLANS_CARD = """
state.period = fixture.period;
state.machine = fixture.machine || "all";
state.report = fixture.report;
state.h9Summary = { subscriptions: fixture.subscriptions };
paintSummary(fixture.report);
renderPlans();
return {
  html: document.getElementById("plansList").innerHTML,
  unused: document.getElementById("planNotes").innerHTML,
  save: document.getElementById("saveTitle").textContent + ": " + document.getElementById("saveNote").textContent,
  say: document.getElementById("planSay").innerHTML,
  line: document.getElementById("planLine").innerHTML,
  headline: document.getElementById("metricPlans").textContent,
  headlineNote: document.getElementById("metricPlansNote").textContent,
};
"""


def _plans_card(
    tmp_path, period: str, report: dict, subscriptions: list[dict], **extra
) -> dict:
    out = run_page(
        tmp_path,
        PLANS_CARD,
        fixture={
            "period": period,
            "report": report,
            "subscriptions": subscriptions,
            **extra,
        },
    )
    unused = re.findall(r'data-do="plan:[^"]*"[^>]*>(.*?)</button>', out["unused"])
    return {**out, "rows": plan_rows(out["html"]), "unused": [plain(u) for u in unused], "say": plain(out["say"])}


CODEX_20 = [_subscription("Codex", "codex", 20)]


def test_plans_use_report_rows_even_when_spend_failed(tmp_path):
    report = _plan_report(50, [_provider("codex", 50)], {"accruedUsd": 10, "multiple": 5})
    report["subscriptions"] = CODEX_20
    result = run_page(tmp_path, """
        state.report = fixture;
        state.tool = "codex";
        showAnalysisNotice("Failed");
        setActiveViewTab("plans");
        renderPlans();
        const rows = document.getElementById("plansList").innerHTML;
        const notice = document.getElementById("analysisNotice").hidden;
        const needsSpend = h9NeedsSummary();
        state.report.subscriptions = [];
        const emptyNeedsSpend = h9NeedsSummary();
        delete state.report.subscriptions;
        return [rows, notice, needsSpend, emptyNeedsSpend, h9NeedsSummary()];
    """, fixture=report, api=("get_plan_settings",))
    assert "Codex" in result[0]
    assert result[1:] == [True, False, False, True]


def test_shared_plans_do_not_each_claim_the_whole_usage_value(tmp_path):
    report = _plan_report(
        70,
        [
            _provider("opencode", 10),
            _provider("zcode", 20),
            _provider("opencode-go", 30),
            _provider("opencode-go-work", 10),
        ],
        {"accruedUsd": 30, "multiple": 70 / 30, "basis": "ratio",
         "accruedByTool": {"opencode": 20, "opencode-go": 10}},
    )
    settings = _plan_settings(
        _term("Plan A", "opencode", "20"),
        _term("Plan B", "zcode", "20"),
        _term("Go", "opencode-go", "20"),
    )
    subscriptions = [
        _subscription("Plan A", "opencode", 20),
        _subscription("Plan B", "zcode", 20),
        _subscription("Go", "opencode-go", 20),
    ]
    # Plan A and Plan B feed one source: one row, both prices, the usage once.
    assert _plans_card(tmp_path, "month", report, subscriptions)["rows"] == [
        "Go: $40 / $10",
        "Plan A + Plan B: $30 / $20",
    ]
    assert _settings_chips(tmp_path, "month", report, settings) == [
        "Shared usage",
        "Shared usage",
        "4.0× · $40.00",
    ]
    report["plans"]["accruedByTool"] = {"opencode": 15, "opencode-go": 15}
    assert _plans_card(tmp_path, "month", report, subscriptions[1:])["rows"] == [
        "Go: $40 / $15",
        "Plan B: $30 / $15",
    ]


def test_missing_rates_and_published_rates_are_distinct_in_the_selected_window(
    tmp_path,
):
    result = run_page(
        tmp_path,
        """
const scope = { coverage: { derivedProviders: ["Elsewhere"] },
  tools: [{value: 3, isExact:true}], models: [{value:3, isExact:true}],
  health: {pricingGaps:["history"]} };
const kind = (extra) => h9PricingState({...scope,
  totals: {records: 2, trackedValue:3, priced:3, ...extra}}).kind;
return [kind({}), kind({publishedRate:1}), kind({unpricedTokens:1}),
  kind({trackedValue:null, knownValue:3}), h9PricingState({totals:{records:0}}).kind];
""",
    )
    assert result == ["exact", "mixed", "partial", "partial", "quiet"]


def test_unclassified_tokens_survive_combined_and_individual_desktop_cards():
    from spend_app.wealthfront.providers import merge_provider_entries

    tools = [
        {"key": "opencode", "tokens": 80, "unclassified": 13},
        {"key": "zcode", "tokens": 20, "unclassified": 2},
        {"key": "codex", "tokens": 90, "unclassified": 10},
    ]
    providers = merge_provider_entries(
        {"tools": tools},
        {"capacity": [{"providerKey": "opencode", "title": "OpenCode", "rows": []}]},
    )
    assert {p["key"]: (p["tokens"], p["unclassified"]) for p in providers} == {
        "opencode": (100, 15),
        "codex": (90, 10),
    }


def test_missing_credits_stay_unknown_and_fractional_readings_survive(tmp_path):
    assert run_page(
        tmp_path,
        """
return [fmtCredits(.25),fmtCredits(null),fmtCredits(0),
  creditReading({creditEvents:1,credits:1.25,billedCredits:0}),
  creditReading({creditEvents:1,credits:1.25,billedCredits:null}),
  providerCountText([{tokens:0}, {tokens:10}, {tokens:20,organization:true}]),
  h9MatchToolKey("codex-work", "codex"), h9MatchToolKey("opencode-go", "opencode")];
""",
    ) == [
        "0.25",
        "—",
        "0",
        "1.25 list credits · 0 billed credits",
        "1.25 list credits · Billed amount unknown",
        "across 1 provider",
        False,
        False,
    ]


def test_all_time_row_sets_value_against_plan_cost_accrued_over_the_whole_span(tmp_path):
    # $600 of value over six months of a $20 a month plan: $120 accrued, so 5x, not 30x.
    report = _plan_report(
        600,
        [_provider("codex", 600)],
        {"accruedUsd": 120.0, "multiple": 5.0, "basis": "ratio"},
    )

    card = _plans_card(tmp_path, "all", report, CODEX_20)

    assert card["rows"] == ["Codex: $600 / $120"]
    assert card["say"] == "5.0× plan cost"
    assert (card["headline"], card["headlineNote"]) == ("5.0×", "of plan cost")


def test_this_month_row_agrees_with_the_of_plan_cost_figure(tmp_path):
    # Day three: $10 of value against $2 accrued so far, not against the whole month's $20.
    report = _plan_report(
        10,
        [_provider("codex", 10)],
        {"accruedUsd": 2.0, "multiple": 5.0, "basis": "ratio"},
    )

    card = _plans_card(tmp_path, "month", report, CODEX_20)

    assert card["rows"] == ["Codex: $10 / $2.00"]
    assert card["say"] == "5.0× plan cost"
    assert card["headline"] == "5.0×"


@pytest.mark.parametrize(
    ("period", "accrued", "value", "row"),
    [
        ("today", 0.4, 1.0, "$1.00 / $0.40"),
        ("week", 4.0, 10.0, "$10 / $4.00"),
    ],
)
def test_today_and_week_rows_use_the_same_accrued_cost(
    tmp_path, period, accrued, value, row
):
    report = _plan_report(
        value,
        [_provider("codex", value)],
        {"accruedUsd": accrued, "multiple": 2.5, "basis": "ratio"},
    )

    card = _plans_card(tmp_path, period, report, CODEX_20)

    assert card["rows"] == [f"Codex: {row}"]
    assert card["headline"] == "2.5×"


def test_plan_with_only_unpriced_usage_reads_unpriced_not_unused(tmp_path):
    report = _plan_report(
        None,
        [_provider("codex", None, complete=False)],
        {"accruedUsd": 2.0, "multiple": None, "basis": "unavailable"},
        complete=False,
    )

    card = _plans_card(tmp_path, "month", report, CODEX_20)

    assert card["rows"] == ["Codex: Unpriced / $2.00"]
    assert card["unused"] == []
    assert "is-under" not in card["html"]


def _unused_codex(events: int = 0, value: float | None = None, **window) -> dict:
    """A paid Codex plan the server compared with this period's usage."""
    report = _plan_report(
        value or 0,
        [_provider("codex", value, tokens=0) | ({"windows": [window]} if window else {})],
        {"accruedUsd": 2.0, "multiple": 0.0, "basis": "ratio"},
    )
    comparison = {"events": events, "valueUsd": value, "complete": True, "accruedUsd": 2.0}
    report["subscriptions"] = [{**CODEX_20[0], "comparison": comparison}]
    report["generatedAt"] = NOW
    return report


def test_a_plan_without_usage_is_listed_as_unused(tmp_path):
    report = _unused_codex()

    # A week into the month says little, so it only states the fact.
    early = _plans_card(tmp_path, "month", {**report, "activeFrom": "2026-12-01T00:00:00Z"}, [])
    assert early["rows"] == []
    assert early["unused"] == ["Codex · $20/mo"]
    assert early["save"] == "Review plan costs: Try pausing a subscription"

    late = _plans_card(tmp_path, "all", {**report, "activeFrom": "2026-11-01T12:00:00Z"}, [])
    assert late["save"] == "Review $20/mo: No usage recorded for 1 plan since November 1"


def test_a_plan_is_not_called_unused_when_something_shows_it_in_use(tmp_path):
    # An older hub does not say whether the plan was compared at all.
    legacy = _unused_codex()
    del legacy["subscriptions"][0]["comparison"]
    # The provider reports part of the limit gone, whatever the local logs say.
    limit = _unused_codex(limitKey="weekly", label="Weekly", remainingPct=70)
    cases = {
        "measured": (_unused_codex(events=3, value=1.5), {}),
        "legacy": (legacy, {}),
        "limit": (limit, {}),
        "one computer": (_unused_codex(), {"machine": "laptop"}),
    }
    for name, (report, extra) in cases.items():
        card = _plans_card(tmp_path, "month", report, [], **extra)
        assert card["unused"] == [], name
        assert len(card["rows"]) == 1, name


def test_equal_monthly_prices_have_distinct_accruals_and_no_guess_on_old_hubs(tmp_path):
    report = _plan_report(
        8.5,
        [_provider("codex", 8), _provider("claude-code", 0.5)],
        {"accruedUsd": 15.0, "multiple": 8.5 / 15, "basis": "ratio",
         "accruedByTool": {"codex": 14.5, "claude-code": 0.5}},
    )
    subs = [_subscription("Codex", "codex", 31), _subscription("Claude", "claude-code", 31)]
    settings = _plan_settings(_term("Codex", "codex", "31"), _term("Claude", "claude-code", "31"))
    assert _plans_card(tmp_path, "month", report, subs)["rows"] == [
        "Codex: $8.00 / $15", "Claude: $0.50 / $0.50",
    ]
    assert _settings_chips(tmp_path, "month", report, settings) == ["0.6× · $8.00", "1.0× · $0.50"]
    del report["plans"]["accruedByTool"]
    assert _plans_card(tmp_path, "month", report, subs)["rows"] == [
        "Codex: $8.00", "Claude: $0.50",
    ]
    assert _settings_chips(tmp_path, "month", report, settings) == []


def test_each_plan_uses_its_accrued_cost(tmp_path):
    # $30 accrued across a $200 and a $100 plan (one of them billed yearly): $20 and $10.
    report = _plan_report(
        55,
        [_provider("codex", 50), _provider("claude-code", 5)],
        {"accruedUsd": 30.0, "multiple": 1.83, "basis": "ratio",
         "accruedByTool": {"codex": 20, "claude-code": 10}},
    )
    subscriptions = [
        _subscription("Codex", "codex", 200),
        _subscription("Claude", "claude-code", 1200, "annual"),
    ]

    card = _plans_card(tmp_path, "month", report, subscriptions)

    assert card["rows"] == [
        "Codex: $50 / $20",
        "Claude: $5.00 / $10",
    ]
    assert card["html"].count("is-under") == 1


@pytest.mark.parametrize(
    "plans",
    [
        None,
        {"accruedUsd": None, "multiple": None, "basis": "unavailable"},
        {"accruedUsd": 0.0, "multiple": None},
    ],
)
def test_without_an_accrued_cost_the_row_shows_value_and_no_multiple(tmp_path, plans):
    report = _plan_report(600, [_provider("codex", 600)], plans)

    card = _plans_card(tmp_path, "all", report, CODEX_20)

    assert card["rows"] == ["Codex: $600"]
    assert card["say"] == "$600.00 of usage"
    assert card["headline"] == "—"


def test_single_computer_view_has_no_plan_multiple(tmp_path):
    report = _plan_report(600, [_provider("codex", 600)], None)

    card = _plans_card(tmp_path, "all", report, CODEX_20, machine="laptop")

    assert card["rows"] == ["Codex: $600"]
    assert card["say"] == "$600.00 of usage"
    assert (card["headline"], card["headlineNote"]) == ("—", "all computers")


def _plan_settings(*terms: dict) -> dict:
    return {
        "authority": "local",
        "today": "2026-12-07",
        "tools": ["codex", "claude-code"],
        "cadences": ["monthly", "quarterly", "annual"],
        "plans": [
            {
                "id": index,
                "version": 1,
                "end_date": None,
                "terms": [{"id": 10 + index, **term}],
            }
            for index, term in enumerate(terms, start=1)
        ],
    }


def _term(
    name: str,
    tool_key: str,
    amount: str,
    cadence: str = "monthly",
    status: str = "active",
) -> dict:
    return {
        "name": name,
        "tool_key": tool_key,
        "amount_usd": amount,
        "cadence": cadence,
        "start_date": "2026-06-07",
        "end_date": None,
        "status": status,
    }


SETTINGS_CHIPS = """
state.period = fixture.period;
state.machine = "all";
state.report = fixture.report;
state.planSettings = { data: fixture.settings, loading: false, saving: false, editor: null, error: "" };
return planSettingsHtml();
"""


def _settings_chips(tmp_path, period: str, report: dict, settings: dict) -> list[str]:
    html = run_page(
        tmp_path,
        SETTINGS_CHIPS,
        fixture={"period": period, "report": report, "settings": settings},
        api=("get_plan_settings",),
    )
    return chips(html)


@pytest.mark.parametrize(
    ("total", "eligible", "hidden", "expected"),
    [
        (40.08, None, False, "No comparable usage"),
        (40.32, 0.24, False, "0.4× · $0.24"),
        (2.75, 0.24, False, "0.4× · $0.24"),
        (0.24, 0.24, True, "0.4× · $0.24"),
        (0, 0, False, "0×"),
    ],
)
def test_settings_uses_the_paid_term_reference_even_with_a_free_plan(
    tmp_path, total, eligible, hidden, expected
):
    report = _plan_report(
        total,
        [] if hidden else [_provider("codex", total)],
        {"accruedUsd": 10, "accruedByTool": {"codex": 10}},
    )
    paid = _subscription("Paid", "codex", 30)
    paid["comparison"] = {
        "accruedUsd": 0.6,
        "valueUsd": eligible,
        "events": int(eligible is not None),
        "complete": True,
    }
    report["subscriptions"] = [_subscription("Free", "codex", 0), paid]
    settings = _plan_settings(_term("Paid", "codex", "30"), _term("Free", "codex", "0"))
    assert _settings_chips(tmp_path, "month", report, settings) == [expected]


def test_settings_waits_for_report_matching_changed_terms(tmp_path):
    report = _plan_report(50, [_provider("codex", 50)], {"accruedUsd": 10})
    report["subscriptions"] = [_subscription("Paid", "codex", 20)]
    settings = _plan_settings(_term("Paid", "codex", "30"))
    assert _settings_chips(tmp_path, "month", report, settings) == []
    report["subscriptions"][0]["amountUsd"] = 30
    report["plans"]["pending"] = True
    assert _settings_chips(tmp_path, "month", report, settings) == []


def test_settings_chip_uses_the_accrued_cost_too(tmp_path):
    report = _plan_report(
        600,
        [_provider("codex", 600)],
        {"accruedUsd": 120.0, "multiple": 5.0, "basis": "ratio"},
    )

    assert _settings_chips(
        tmp_path, "all", report, _plan_settings(_term("Codex", "codex", "20"))
    ) == ["5.0× · $600.00"]


def test_settings_chip_splits_between_active_plans_and_dashes_unpriced_usage(tmp_path):
    report = _plan_report(
        50,
        [_provider("codex", 50), _provider("claude-code", None, complete=False)],
        {"accruedUsd": 30.0, "multiple": 1.67, "basis": "lower_bound",
         "accruedByTool": {"codex": 20, "claude-code": 10}},
        complete=False,
    )
    settings = _plan_settings(
        _term("Codex", "codex", "200"),
        _term("Claude", "claude-code", "1200", "annual"),
        _term("Old Codex", "codex", "500", status="ended"),
    )

    assert _settings_chips(tmp_path, "month", report, settings) == [
        "2.5× · $50.00",
        "—",
    ]


def test_settings_chip_for_a_plan_with_no_usage_is_still_zero(tmp_path):
    report = _plan_report(
        0,
        [_provider("codex", None, tokens=0)],
        {"accruedUsd": 2.0, "multiple": 0.0, "basis": "ratio"},
    )

    assert _settings_chips(
        tmp_path, "month", report, _plan_settings(_term("Codex", "codex", "20"))
    ) == ["0×"]


# ---- The chip against the report the server really sends ---------------------------


SYNTHETIC_MODEL = "synthetic-page-math-1"
MODEL_WITHOUT_A_PRICE = "synthetic-page-math-new"


def _usage(
    connection, raw_id: str, occurred_at: datetime, input_tokens: int, model: str
) -> None:
    stamp = occurred_at.isoformat().replace("+00:00", "Z")
    upsert_usage_event(
        connection,
        UsageEvent(
            source="codex_local",
            tool_key="codex",
            model_key=model,
            occurred_at=stamp,
            session_id=None,
            project=None,
            input_tokens=input_tokens,
            cached_input_tokens=0,
            cache_write_tokens=0,
            cache_write_1h_tokens=0,
            output_tokens=0,
            reasoning_tokens=0,
            cost_usd=0.0,
            computed_cost_usd=0.0,
            raw_id=raw_id,
            ingested_at=stamp,
            is_exact=True,
        ),
    )


def _six_months_of_a_twenty_dollar_plan(tmp_path, model: str = SYNTHETIC_MODEL):
    """A $20 a month plan and six months of usage in a temporary database.

    On ``SYNTHETIC_MODEL`` the usage is worth $600; on a model without a price
    card the server can put no value on it.
    """
    pricing_dir = tmp_path / "pricing"
    pricing_dir.mkdir()
    (pricing_dir / "synthetic.yaml").write_text(
        "\n".join(
            [
                "provider: openai",
                "exactness: exact",
                "prices:",
                f"  - model_key: {SYNTHETIC_MODEL}",
                "    input_per_mtok: 10.00",
                "    cached_input_per_mtok: 1.00",
                "    cache_write_per_mtok: 10.00",
                "    output_per_mtok: 30.00",
                "    effective_from: 2026-01-01T00:00:00Z",
                "    source_url: https://developers.openai.com/api/docs/pricing",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    settings = make_settings(tmp_path / "plans.db")
    initialize(settings.database_path)
    now = datetime(2026, 12, 7, 17, tzinfo=UTC)
    with connect(settings.database_path) as connection:
        # $95 on the 7th of June to November, then $30 on 3 December: $600 in all.
        for month in range(6, 12):
            _usage(
                connection,
                f"page-math-{month}",
                datetime(2026, month, 7, 16, tzinfo=UTC),
                9_500_000,
                model,
            )
        _usage(
            connection,
            "page-math-12",
            datetime(2026, 12, 3, 16, tzinfo=UTC),
            3_000_000,
            model,
        )
        apply_mutation(
            connection,
            {
                "operation": "add",
                "request_id": "page-math-plan-1",
                "values": {
                    "name": "Codex",
                    "tool_key": "codex",
                    "amount_usd": "20",
                    "cadence": "monthly",
                    "start_date": "2026-06-01",
                    "end_date": None,
                },
            },
            now.date(),
        )
        plan_settings = {**list_plans(connection, now.date()), "authority": "local"}
    return settings, PricingEngine.load(pricing_dir), now, plan_settings


@pytest.mark.parametrize(
    ("period", "window", "value", "cost", "multiple"),
    [
        # Six months of the plan accrue just under $120, so $600 is 5.0x, not 30x.
        ("all", "all", "$600", "$120", "5.0"),
        # A week into December the plan has accrued $4.19 of its $20.
        ("month", "mtd", "$30", "$4.19", "7.2"),
    ],
)
def test_rows_agree_with_the_headline_on_the_report_the_server_sends(
    tmp_path, period, window, value, cost, multiple
):
    settings, pricing, now, plan_settings = _six_months_of_a_twenty_dollar_plan(
        tmp_path
    )
    report = usage_report(settings, pricing, now=now, period=period)
    summary = aggregate.aggregate_summary(
        database_path=settings.database_path,
        pricing=pricing,
        window_key=window,
        tool="all",
        timezone=settings.timezone,
        cache_threshold=settings.cache_hit_threshold,
        now=now,
    )
    assert report["plans"]["basis"] == "ratio"

    card = _plans_card(tmp_path, period, report, summary["subscriptions"])

    assert (card["headline"], card["headlineNote"]) == (f"{multiple}×", "of plan cost")
    assert card["say"] == f"{multiple}× plan cost"
    assert card["rows"] == [f"Codex: {value} / {cost}"]
    assert _settings_chips(tmp_path, period, report, plan_settings) == [
        f"{multiple}× · {value}.00"
    ]


def test_usage_the_server_could_not_price_is_never_shown_as_zero(tmp_path):
    settings, pricing, now, plan_settings = _six_months_of_a_twenty_dollar_plan(
        tmp_path, MODEL_WITHOUT_A_PRICE
    )
    report = usage_report(settings, pricing, now=now, period="month")
    summary = aggregate.aggregate_summary(
        database_path=settings.database_path,
        pricing=pricing,
        window_key="mtd",
        tool="all",
        timezone=settings.timezone,
        cache_threshold=settings.cache_hit_threshold,
        now=now,
    )
    assert report["total"]["events"] == 1 and report["total"]["valueUsd"] is None

    hero = run_page(tmp_path, FULL_RENDER, fixture={"report": report})
    card = _plans_card(tmp_path, "month", report, summary["subscriptions"])

    assert hero == {"value": "Unpriced", "tokens": "3.0M tokens"}
    assert card["rows"] == ["Codex: Unpriced / $4.19"]
    assert (card["headline"], card["headlineNote"]) == ("—", "no plan data")
    assert _settings_chips(tmp_path, "month", report, plan_settings) == ["—"]


# ---- The same three figures in the built page, in headless Chrome ------------------


@needs_chrome
@browser
def test_window_headline_reads_unpriced_when_no_usage_in_the_period_has_a_price(
    tmp_path,
):
    unpriced = demo_report("week")
    unpriced["total"] = {
        "valueUsd": None,
        "tokens": 1_200_000,
        "events": 5,
        "complete": False,
        "unpricedEvents": 5,
    }
    html = build_page(
        api_js="var __UNPRICED = "
        + json.dumps(unpriced)
        + """;
        var __fetchUsage = api.fetch_usage;
        api.fetch_usage = async function (period) {
          if (period === "week") return { ok: true, report: __UNPRICED };
          return __fetchUsage.apply(null, arguments);
        };
        """,
        probe="""
const shown = () => document.getElementById('heroValue').textContent;
await until(() => shown() === '$127.34');
document.querySelector('.period-pill[data-period="week"]').click();
await until(() => state.report && state.report.total.events === 5);
// The count animation lasts 320 ms: sample well past it, so a tween toward $0.00 would show.
const seen = new Set();
for (let i = 0; i < 24; i++) { seen.add(shown()); await wait(25); }
report({
  title: document.getElementById('heroTitle').textContent,
  seen: [...seen],
  final: shown(),
  tokens: document.getElementById('heroTokens').textContent,
});
""",
        extra_css=FAST,
    )

    r = probe(html, 440, tmp_path)

    assert r == {
        "title": "Last 7 days",
        "seen": ["Unpriced"],
        "final": "Unpriced",
        "tokens": "1.2M tokens",
    }


@needs_chrome
@browser
def test_window_15m_range_shows_the_true_hourly_rate_and_plan_multiple(tmp_path):
    fixtures = _build_h9_fixtures()
    summary = fixtures["summariesAll"]["15m"]
    summary["window"].update(
        {"from": "2026-12-07T11:45:00Z", "to": "2026-12-07T12:00:00Z"}
    )
    summary["totals"].update({"trackedValue": 2.0, "knownValue": 2.0, "records": 5,
                              "subscriptionUsd": 200 / (30 * 24 * 4)})
    summary["subscriptions"] = [_subscription("Plan", "claude-code", 200)]
    html = build_page(
        init={"analyticsWindow": "1d"},
        api_js=_h9_api_js(fixtures),
        probe="""
const text = id => document.getElementById(id).textContent;
await until(() => !document.getElementById('h9MoreRangeBtn').hidden && text('heroValue') === '$127.34');
document.getElementById('h9MoreRangeBtn').click();
const pop = document.getElementById('h9RangePopover');
await until(() => pop.classList.contains('open'));
pop.querySelector('[data-h9-window="15m"]').click();
await until(() => state.h9Summary?.window?.key === '15m' && text('heroTitle') === 'Last 15 min' && text('heroValue') === '$2.00');
report({
  rate: text('metricRate') + ' ' + text('metricRateNote'),
  plans: text('metricPlans') + ' ' + text('metricPlansNote'),
});
""",
        extra_css=FAST,
    )

    r = probe(html, 960, tmp_path, height=900)

    # $2.00 in a quarter of an hour is $8.00 an hour; a $200 plan accrues $0.069 in it (28.8x).
    assert r == {"rate": "$8.00 per hour", "plans": "29× of plan cost"}


@needs_chrome
@browser
def test_window_all_time_plan_row_is_set_against_the_accrued_plan_cost(tmp_path):
    report = demo_report("all")
    for provider in report["providers"]:
        if provider["key"] == "codex":
            provider["valueUsd"] = 600.0
    report["plans"] = {"accruedUsd": 120.0, "multiple": 5.0, "basis": "ratio"}
    del report["subscriptions"]
    fixtures = _build_h9_fixtures()
    for summary in fixtures["summariesAll"].values():
        summary["subscriptions"] = [_subscription("Codex", "codex", 20)]
    html = build_page(
        report=report,
        init={"period": "all", "analyticsWindow": "all"},
        api_js=_h9_api_js(fixtures),
        probe="""
await until(() => state.report);
document.querySelector('#viewNavBar [data-view="plans"]').click();
await until(() => state.h9Summary && document.querySelector('#plansList .cost'));
report({
  title: document.getElementById('heroTitle').textContent,
  plans: [...document.querySelectorAll('#plansList .entry')].map(row => row.querySelector('b').textContent + ' | ' + row.querySelector('.cost').textContent),
  headline: document.getElementById('metricPlans').textContent + ' ' + document.getElementById('metricPlansNote').textContent,
});
""",
        extra_css=FAST,
    )

    r = probe(html, 440, tmp_path)

    # Six months of a $20 plan is $120 accrued: $600 of value is 5x, not 30x.
    assert r == {
        "title": "All time",
        "plans": ["Codex | $600 / $120"],
        "headline": "5.0× of plan cost",
    }
