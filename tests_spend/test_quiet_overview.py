"""What Overview forecasts, what a replay and a pause preview change, and the corner pill's wording.

The page's own arithmetic runs in Node through ``run_page``: no browser, no network
and a fixed clock.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

from spend_app import tab_window
from spend_app.api import create_app
from spend_app.comparison_rates import comparison_rates
from spend_app.native_desktop import DemoClient
from spend_app.pricing import PricingEngine
from spend_app.wealthfront_window import DesktopBridge
from tests_spend.local_client_fixture import local_client
from tests_spend.test_api import make_settings
from tests_spend.test_page_math import NOW, run_page

MOMENT = datetime.fromisoformat(NOW)


def ahead(hours: float) -> str:
    return (MOMENT + timedelta(hours=hours)).isoformat().replace("+00:00", "Z")


# ---- Overview: when the main tool runs out, and what covers it ------------------------


def limit(key: str, left: float, *, refill: float | None = None, dry: float | None = None, safe: bool = False) -> dict:
    """One limit. ``dry`` is when it runs out at today's pace. ``safe`` says it lasts. Neither: no forecast."""
    window = {
        "limitKey": key,
        "label": key,
        "remainingPct": left,
        "resetsAt": ahead(refill) if refill else None,
        "hasCurrentReading": True,
    }
    if dry is not None:
        window["pace"] = {"state": "dry", "hoursToDry": dry, "runsDryAt": ahead(dry)}
    elif safe:
        window["pace"] = {"state": "safe"}
    return window


def tool(key: str, *windows: dict, name: str | None = None, level: str = "ok", **extra) -> dict:
    return {
        "key": key,
        "name": name or key.replace("-", " ").title(),
        "urgency": {"level": level, "limitKey": windows[0]["limitKey"] if windows else None},
        "windows": list(windows),
        **extra,
    }


FORECAST = r"""
const now = Date.now();
const plain = html => html.replace(/<svg.*?<\/svg>/g, "").replace(/<[^>]+>/g, "").replace(/\s+/g, " ").trim();
const html = id => document.getElementById(id).innerHTML;
const hours = ms => Number.isFinite(ms) ? Number(((ms - now) / HZ_HOUR).toFixed(4)) : null;
const spans = list => list.map(g => [hours(g.from), hours(g.to)]);
state.report = { scope: "all-computers", period: "month", machine: "all", total: {}, tools: [], providers: fixture.tools,
  subscriptions: fixture.plans || [], ...fixture.report };
state.primaryTool = fixture.primary || "";
const sent = [];
window.pywebview.api.share_backups = async value => { sent.push(JSON.parse(JSON.stringify(value))); };
renderForecast(fixture.tools.map(prov => readTool(prov, cardSummary(prov, prov.windows), now)));
if (fixture.pace) setPace(fixture.pace);
if (fixture.cover) previewCover(fixture.cover);
const { cover, eligible } = leadInfo();
const length = forecast.hours * HZ_HOUR;
return {
  say: Array.from(html("ovSay").matchAll(/<span>(.*?)<\/span>/g), m => plain(m[1])),
  then: plain(html("ovThen")),
  decision: plain(html("ovDecision")),
  lead: forecast.lead && forecast.lead.key,
  cover: cover && cover.key,
  backups: eligible.map(t => t.key),
  gaps: Object.fromEntries(forecast.tools.map(t => [t.key, spans(t.gaps)])),
  partial: Object.fromEntries(forecast.tools.map(t => [t.key, t.partial.map(p => p.name)])),
  tracks: Object.fromEntries(forecast.tools.map(t => [t.key, trackHtml(t, length)])),
  captions: Object.fromEntries(forecast.tools.map(t => [t.key, plain(captionHtml(t, length))])),
  readings: (fixture.at || []).map(h => forecast.tools.map(t => readingAt(t, now + h * HZ_HOUR))),
  pauses: (fixture.pauses || []).map(ids => pauseImpact(new Set(ids), planFacts())),
  afterPause: forecast.tools.map(t => t.paused),
  clocks: Object.fromEntries((fixture.clocks || []).map(h => [h, plain(hzWhen(now + h * HZ_HOUR))])),
  sent,
};
"""


def forecast(tmp_path, *tools: dict, **extra) -> dict:
    return run_page(tmp_path, FORECAST, fixture={"tools": list(tools), **extra}, api=("share_backups",))


CLAUDE = tool("claude-code", limit("weekly", 18, refill=3, dry=1), name="Claude Code", level="soon", inUse=True)
WORK = tool("claude-code-work", limit("weekly", 60, refill=90, safe=True), name="Claude Code", profile="Work")
GROK = tool("grok", limit("weekly", 88, refill=90, safe=True))


def test_the_headline_names_the_run_out_and_how_long_the_gap_is(tmp_path):
    out = forecast(
        tmp_path,
        tool("codex", limit("weekly", 60, refill=40, dry=20), level="warn", inUse=True),
        CLAUDE,
        clocks=[1, 3],
    )

    assert out["lead"] == "claude-code"
    assert out["say"] == ["Claude Code runs out", f"around {out['clocks']['1']}"]
    assert out["then"] == "1h left·2h gap"
    # Codex has room for these two hours, so it is offered. Trying it changes nothing outside this page.
    assert out["decision"] == f"Use Codex until {out['clocks']['3']}Preview"
    assert out["gaps"]["claude-code"][0] == [1, 3]


def test_a_tool_without_a_forecast_is_never_called_clear_or_offered_as_a_backup(tmp_path):
    unknown = tool("muse", limit("weekly", 88, refill=90))
    out = forecast(tmp_path, CLAUDE, unknown, at=[0, 1])

    assert out["backups"] == [] and out["decision"].startswith("No backup covers this entire gap")
    assert "is-unknown" in out["tracks"]["muse"] and out["captions"]["muse"] == "No pace forecast yet"
    assert out["readings"] == [["18% left", "88% left"], ["Out", "—"]]
    alone = forecast(tmp_path, unknown)
    assert alone["say"] == ["Muse has", "88% left"] and alone["then"] == "No pace forecast yet"
    assert alone["decision"].startswith("The next 4 hours have no forecast yet")


def test_the_same_tools_other_account_is_the_first_backup_and_a_preview_marks_the_gap_covered(tmp_path):
    first = forecast(tmp_path, CLAUDE, GROK, WORK)
    assert first["backups"] == ["claude-code-work", "grok"] and first["cover"] == "claude-code-work"
    assert first["sent"] == [{"claude-code": {"key": "claude-code-work", "name": "Claude Work"}}]

    tried = forecast(tmp_path, CLAUDE, GROK, WORK, cover="grok", clocks=[1, 3])
    assert tried["then"] == "1h left·2h covered"
    assert tried["decision"] == f"Grok · {tried['clocks']['1']} – {tried['clocks']['3']}Edit"
    assert 'class="gap linked"' in tried["tracks"]["claude-code"]
    # A choice tried out here never reaches the corner pill.
    assert tried["sent"] == first["sent"]


def test_the_pace_dial_moves_the_run_out_but_not_the_tool_or_the_refill(tmp_path):
    faster = forecast(tmp_path, CLAUDE, WORK, pace=2)
    assert faster["lead"] == "claude-code" and faster["gaps"]["claude-code"][0] == [0.5, 3]
    slower = forecast(tmp_path, CLAUDE, WORK, pace=0.5)
    assert slower["gaps"]["claude-code"][0] == [2, 3]
    assert faster["sent"] == slower["sent"]


def test_the_chosen_primary_tool_leads_even_when_another_runs_out_first(tmp_path):
    out = forecast(tmp_path, CLAUDE, GROK, primary="grok")
    assert out["lead"] == "grok" and out["say"] == ["Grok is clear", "for 7 days"]
    assert out["decision"] == "No switch needed in the next 4 hoursDetails"


def test_one_model_familys_limit_does_not_empty_the_whole_tool(tmp_path):
    shared = tool(
        "claude-code",
        limit("weekly", 80, refill=90, safe=True),
        limit("weekly-fable", 10, refill=90, dry=5),
        name="Claude Code",
        level="warn",
    )
    # Antigravity has no shared limit: it stops only while both families are out.
    split = tool(
        "antigravity",
        limit("gemini-weekly", 20, refill=8, dry=2),
        limit("3p-weekly", 20, refill=6, dry=4),
        level="warn",
    )

    out = forecast(tmp_path, shared, split)

    assert out["gaps"]["claude-code"] == [] and out["gaps"]["antigravity"][0] == [4, 6]
    assert out["partial"]["claude-code"][0] == "Fable"
    assert out["captions"]["claude-code"].startswith("Fable out ")
    assert "is-part" in out["tracks"]["claude-code"]


def test_an_empty_limit_without_a_refill_time_stays_empty(tmp_path):
    out = forecast(tmp_path, tool("codex", limit("weekly", 0), level="out"), at=[0, 100])

    assert out["gaps"] == {"codex": [[0, None]]}
    assert out["say"] == ["Codex is out", "right now"] and out["then"] == "No refill time"
    assert out["readings"] == [["Out"], ["Out"]]


def test_a_limit_that_lasts_until_its_refill_is_no_run_out(tmp_path):
    out = forecast(tmp_path, tool("codex", limit("weekly", 60, refill=9, dry=12)))

    assert out["gaps"]["codex"][0][0] > 9
    assert out["say"] == ["Codex lasts", "at least 4 hours"]


@pytest.mark.parametrize("pace", [0.5, 1, 2])
def test_no_line_ever_reaches_past_its_end(tmp_path, pace):
    out = forecast(
        tmp_path,
        tool("a", limit("5h", 60, refill=3, dry=1), level="warn"),
        tool("b", limit("weekly", 0, refill=9), level="out"),
        tool("c", limit("weekly", 60, refill=100, dry=20), level="warn"),
        tool("d", limit("weekly", 60, refill=100, dry=90), level="warn"),
        tool("e", limit("weekly", 0), level="out"),
        pace=pace,
    )

    for track in out["tracks"].values():
        gaps = [(float(at), float(wide)) for at, wide in re.findall(r"--from:([\d.]+)%;--width:([\d.]+)%", track)]
        ends = [at + wide for at, wide in gaps]
        assert all(at >= 0 and end <= 100.02 for (at, _), end in zip(gaps, ends, strict=True)), track
        assert all(start >= end - 0.02 for (start, _), end in zip(gaps[1:], ends, strict=False)), track


def plan(name: str, key: str, amount: float) -> dict:
    return {"name": name, "toolKey": key, "amountUsd": amount, "cadence": "monthly", "planState": "paid"}


def test_pausing_a_plan_says_what_the_route_loses_and_changes_nothing(tmp_path):
    codex = tool("codex", limit("weekly", 90, refill=90, safe=True))
    plans = [plan("Claude Max", "claude-code", 200), plan("Grok", "grok", 30), plan("Codex", "codex", 20)]
    out = forecast(tmp_path, CLAUDE, GROK, codex, plans=plans,
                   pauses=[[], ["codex|Codex|20"], ["grok|Grok|30"], ["grok|Grok|30", "codex|Codex|20"], ["claude-code|Claude Max|200"]])

    nothing, backup, spare, both, main = out["pauses"]
    assert out["cover"] == "codex"
    assert nothing == "Choose a plan to see what you would lose."
    assert backup == "Grok would replace Codex for the 2h gap. Unavailable: Codex."
    assert spare == "Your current route stays available. Unavailable: Grok."
    assert both.startswith("The 2h gap would be uncovered.")
    assert main.startswith("You would lose your primary tool, Claude Code. ")
    assert out["afterPause"] == [False, False, False]


def test_range_previews_follow_spend_even_when_its_summary_is_cached(tmp_path):
    out = run_page(tmp_path, """
return (async () => {
  state.report = { period: "today", scope: "all-computers", sync: { role: "spoke" }, subscriptions: [] };
  usageViewEpoch = 1;
  state.h9Deferred = false;
  document.getElementById("toolFilterBtn").firstElementChild = document.createElement("span");
  h9SummaryCache.set(h9ScopeKey(), { at: Date.now(), summary: { window: { key: "1d" } } });
  let pending;
  window.setTimeout = fn => { pending = fn; return 1; };
  window.clearTimeout = () => { pending = null; };
  const tick = () => { const fn = pending; pending = null; return fn?.(); };
  const reads = [];
  window.pywebview.api.preview_range = async (epoch, machine, range, summary) => {
    reads.push((summary ? "summary:" : "usage:") + range);
    return summary ? { summary: { window: { key: range } } } : { report: { period: range, machine } };
  };

  scheduleRangePreviews();
  await tick();
  const overview = reads.splice(0);
  setActiveViewTab("spend");
  setActiveViewTab("plans");
  await tick();
  const leftBeforeStart = reads.splice(0);
  setActiveViewTab("spend");
  const first = tick();
  setActiveViewTab("limits");
  await first;
  const leftDuringRead = reads.splice(0);
  window.innerWidth = 800;
  refitPanes();  // Spend is beside Overview, with the same cached summary.
  await tick();
  return { overview, leftBeforeStart, leftDuringRead, beside: reads.sort() };
})();
""", api=("fetch_analytics_summary",))
    assert out["overview"] == out["leftBeforeStart"] == []
    assert out["leftDuringRead"] == ["usage:week"]
    assert out["beside"] == ["summary:1w", "summary:all", "summary:mtd", "usage:all", "usage:month"]


# ---- Spend: one model doing it all --------------------------------------------------

RATE = {"key": "model-x", "name": "Model X", "input": 2.0, "cached": 0.2, "write": 2.5, "output": 10.0}


def used_model(key: str, value: float | None, **extra) -> dict:
    return {
        "key": key,
        "name": key,
        "tokens": 4_000_000,
        "valueUsd": value,
        "complete": True,
        "input": 1_000_000,
        "cached": 2_000_000,
        "writes": 400_000,
        "output": 600_000,
        **extra,
    }


WHAT_IF = """
state.report = fixture.report;
state.demo = true;
state.tool = fixture.tool || "all";
whatIf.rates = fixture.rates;
const before = whatIfView();
Object.assign(whatIf, { key: "model-x", from: fixture.from || "", share: fixture.share || 100 });
const view = whatIfView();
return {
  before,
  view: view && [view.used, Number(view.value.toFixed(6)), view.left],
  chart: replayAmounts([{bucketUsd: 1}]),
  models: view && reportModels().map(m => [m.key, m.was === undefined ? null : m.was, m.value === null ? null : Number(m.value.toFixed(6))]),
};
"""


def what_if(tmp_path, *models: dict, **extra) -> dict:
    total = {"events": len(models), "valueUsd": sum(m["valueUsd"] or 0 for m in models) or None}
    report = {"scope": "all-computers", "total": total, "tools": [{"key": "codex", "models": list(models)}]}
    return run_page(tmp_path, WHAT_IF, fixture={"report": report, "rates": [RATE], **extra})


def test_the_sample_tokens_are_priced_at_the_picked_models_rates(tmp_path):
    out = what_if(tmp_path, used_model("a", 6.0), used_model("b", 12.0))

    # 1M x $2 + 2M x $0.20 + 0.4M x $2.50 + 0.6M x $10 = $9.40 for each model.
    assert out["before"] is None
    assert out["view"] == [18.0, 18.8, 0]
    assert out["chart"] is None  # Demo has no request timing to reprice.
    assert out["models"] == [["a", 6.0, 9.4], ["b", 12.0, 9.4]]


def test_part_of_one_models_usage_can_be_replayed(tmp_path):
    out = what_if(tmp_path, used_model("a", 6.0), used_model("b", 12.0), **{"from": "codex:a", "share": 50})

    assert out["view"] == [18.0, 19.7, 0]
    assert out["models"] == [["a", 6.0, 7.7], ["b", None, 12.0]]


def test_usage_that_cannot_be_repriced_keeps_its_amount(tmp_path):
    out = what_if(
        tmp_path,
        used_model("known", 6.0),
        used_model("unpriced", None, complete=False),
        used_model("partly priced", 3.0, complete=False),
        used_model("unsplit", 5.0, unclassified=1_000),
        used_model("no split", 5.0, cached=None),
        used_model("credits only", 2.0, tokens=0),
        used_model("nothing", None, tokens=0),
    )

    # Only the first model moves, from $6.00 to $9.40. The other $15 stays in both totals.
    assert out["view"] == [21.0, 24.4, 5]
    assert [row[0] for row in out["models"] if row[1] is not None] == ["known"]
    assert ["unpriced", None, None] in out["models"]


def test_there_is_no_what_if_without_a_fair_comparison(tmp_path):
    assert what_if(tmp_path, used_model("a", None, complete=False))["view"] is None
    assert what_if(tmp_path, used_model("a", 6.0), rates=[])["view"] is None


def rate_card(tmp_path, *rows: tuple[str, str, str]) -> PricingEngine:
    lines = ["provider: openai", "exactness: exact", "prices:"]
    for key, since, write in rows:
        lines += [
            f"  - model_key: {key}",
            "    input_per_mtok: 2.00",
            "    cached_input_per_mtok: 0.20",
            f"    cache_write_per_mtok: {write}",
            "    output_per_mtok: 10.00",
            f"    effective_from: {since}T00:00:00Z",
            "    source_url: https://developers.openai.com/api/docs/pricing",
        ]
    folder = tmp_path / "pricing"
    folder.mkdir()
    (folder / "sample.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return PricingEngine.load(folder)


def test_the_newest_priced_version_of_each_family_is_compared(tmp_path):
    pricing = rate_card(
        tmp_path,
        ("claude-haiku-5-5", "2026-01-01", "2.50"),
        ("gpt-6.9-sol", "2026-01-01", "0"),
        ("gpt-6.10-sol", "2026-06-01", "0"),
        ("gpt-7.0-sol", "2027-01-01", "0"),  # not on sale yet
        ("gpt-9.0-sol-mini", "2026-01-01", "0"),
        ("some-other-model", "2026-01-01", "0"),
    )

    sol, haiku = comparison_rates(pricing, datetime(2026, 12, 7, tzinfo=UTC))

    # An explicit zero for writes is different from the fresh input price.
    assert sol == {
        "key": "gpt-6.10-sol", "name": "GPT-6.10 Sol",
        "input": 2.0, "cached": 0.2, "write": 0.0, "output": 10.0,
    }
    assert (haiku["name"], haiku["write"]) == ("Haiku 5.5", 2.5)


def test_the_shipped_price_cards_supply_a_model_per_family(tmp_path):
    database = tmp_path / "rates.db"
    client = local_client(create_app(make_settings(database), enable_scheduler=False), database)
    models = client.get("/api/spend/rates").json()["models"]

    assert [m["name"].split()[0].split("-")[0] for m in models] == [
        "Sonnet", "GPT", "GLM", "Haiku", "Opus", "GPT", "Gemini", "Grok", "DeepSeek",
    ]
    assert all(0 < m["cached"] < m["input"] < m["output"] and m["write"] >= 0 for m in models)
    assert DesktopBridge(DemoClient(), demo=True).get_comparison_rates()["ok"] is True


# ---- The corner pill ----------------------------------------------------------------


def window(left: float, *, refill: float | None = None, dry: float | None = None) -> dict:
    return limit("5h", left, refill=refill, dry=dry)


def test_the_pill_names_the_run_out_or_the_return():
    moment = tab_window.pill_moment
    assert moment(window(40, refill=3, dry=1), "soon", MOMENT) == {
        "kind": "out", "at": ahead(1), "backAt": ahead(3), "left": "1h", "track": {"out": 25, "back": 75},
    }
    # A forecast that has already passed is "now", never a time in the past.
    assert moment(window(1, refill=3, dry=-1), "soon", MOMENT)["at"] == ahead(0)
    back = moment(window(0, refill=3), "out", MOMENT)
    assert (back["kind"], back["at"], back["backAt"], back["track"]) == ("back", ahead(3), ahead(3), {"out": 0, "back": 75})
    assert moment(window(0), "out", MOMENT) is None
    assert moment(window(80, refill=3), "ok", MOMENT) is None
    assert moment(None, "idle", MOMENT) is None


def test_the_pill_names_the_account_only_when_there_are_two():
    work = {"name": "Claude Code", "profile": "Work"}
    assert tab_window.brief_name(work, Counter({"Claude Code": 1})) == "Claude"
    assert tab_window.brief_name(work, Counter({"Claude Code": 2})) == "Claude Work"
    first = {"name": "Claude Code", "profile": "Primary"}
    assert tab_window.brief_name(first, Counter({"Claude Code": 2})) == "Claude"
    assert len(tab_window.brief_name({"name": "A very long tool name"}, Counter())) <= tab_window.BRIEF_CHARS


def test_an_unknown_letter_is_counted_as_the_widest_one():
    assert tab_window.text_width("") == 0
    assert tab_window.text_width("\u6f22") == tab_window.text_width("W")
    assert tab_window.text_width("Claude Work") > tab_window.text_width("Claude")
