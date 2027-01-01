"""The Spend preview must price each request before combining projects, models or chart intervals."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from spend_app import aggregate
from spend_app.api import create_app
from spend_app.comparison_rates import comparison_rates
from spend_app.db import UsageEvent, connect, initialize, upsert_usage_event
from spend_app.native_usage import usage_report
from spend_app.spend_runs import runs_report
from spend_app.wealthfront_window import _runs_query
from tests_spend.local_client_fixture import local_client
from tests_spend.test_api import make_settings
from tests_spend.test_page_math import run_page
from tests_spend.test_wealthfront_ui import FAST, build_page, needs_chrome, probe

NOW = datetime(2026, 12, 28, 19, tzinfo=UTC)
ASTRA = "gpt-6.3-astra"
SOL = "gpt-6.2-sol"


@pytest.fixture
def settings(tmp_path):
    result = make_settings(tmp_path / "compare.db")
    initialize(result.database_path)
    return result


def record(db, key, model, hours, *, inp=300_000, cached=250_000, writes=0, hour=0, output=10_000,
           project="Northwind", tool="codex", source="codex_local", cost=None):
    stamp = (NOW - timedelta(hours=hours)).isoformat()
    upsert_usage_event(db, UsageEvent(
        source=source, tool_key=tool, model_key=model, occurred_at=stamp, session_id="sample",
        project=project, input_tokens=inp, cached_input_tokens=cached, cache_write_tokens=writes,
        cache_write_1h_tokens=hour, output_tokens=output, reasoning_tokens=output // 3,
        cost_usd=cost, computed_cost_usd=0, raw_id=key, ingested_at=stamp,
    ))


def test_replay_uses_request_lengths_not_model_or_session_totals(settings, pricing_engine):
    with connect(settings.database_path) as db:
        record(db, "long", SOL, 8)
        for i in (1, 2):
            record(db, str(i), SOL, i, inp=150_000, cached=125_000, output=5_000, project="Two short")
        record(db, "existing", ASTRA, 4)
    client = local_client(create_app(settings, now=NOW, enable_scheduler=False), settings.database_path)
    query = _runs_query({"period": "today", "end": NOW.isoformat(), "compare": ASTRA, "limit": 1})
    preview = client.get("/api/spend/runs?" + query).json()
    assert preview["comparison"] == ASTRA
    assert {m["key"]: m["changeUsd"] for m in preview["models"]} == {SOL: pytest.approx(1.875), ASTRA: 0}
    amounts = {p["project"]: p["valueUsd"] + sum(m["changeUsd"] for m in p["models"]) for p in preview["projects"]}
    # Identical total counts. One request reaches the >272k tier, two smaller ones don't.
    assert amounts == {"Northwind": pytest.approx(3.20), "Two short": pytest.approx(0.90)}
    original = runs_report(settings, pricing_engine, now=NOW)
    assert original["total"] == preview["total"]
    assert "changeUsd" not in original["models"][0]
    assert "comparison" not in original


@pytest.mark.parametrize("inp", [272_000, 272_001])
def test_every_target_matches_the_pricing_engine(settings, pricing_engine, inp):
    with connect(settings.database_path) as db:
        record(db, "mixed", "claude-opus-5-6", 1, inp=inp, cached=180_000, writes=20_000,
               hour=15_000, output=8000, tool="claude-code", source="claude_local")
    for rate in comparison_rates(pricing_engine, NOW):
        expected = pricing_engine.compute(
            model_key=rate["key"], occurred_at=NOW - timedelta(hours=1), input_tokens=inp,
            cached_input_tokens=180_000, cache_write_tokens=20_000, cache_write_1h_tokens=15_000,
            output_tokens=8000,
        )
        row, = runs_report(settings, pricing_engine, now=NOW, compare=rate["key"])["models"]
        assert row["valueUsd"] + row["changeUsd"] == pytest.approx(float(expected)), rate["key"]
        assert sum(row["intervalChanges"]) == pytest.approx(row["changeUsd"])
        if rate["key"] == ASTRA:
            assert expected == (Decimal("1.328") if inp == 272_000 else Decimal("2.496016"))


def test_same_card_alias_and_reported_value_are_unchanged(settings, pricing_engine):
    with connect(settings.database_path) as db:
        record(db, "alias", "opencode:openai/gpt-6.3-astra", 2, tool="opencode", source="opencode_local")
        record(db, "actual", ASTRA, 1, tool="traycer", source="traycer_local", cost=7.25)
    preview = runs_report(settings, pricing_engine, now=NOW, compare=ASTRA)
    assert {m["key"]: m["valueUsd"] for m in preview["models"]} == {
        "opencode:openai/gpt-6.3-astra": 1.6, ASTRA: 7.25,
    }
    assert all(m["changeUsd"] == 0 for m in preview["models"])


def test_priced_and_missing_rows_reconcile_on_the_uncached_path(settings, pricing_engine, monkeypatch):
    with connect(settings.database_path) as db:
        record(db, "priced", SOL, 2)
        record(db, "missing", "no-such-price", 1)
        record(db, "different", SOL, 5, project="Second", inp=100_000, cached=80_000)
    expected = runs_report(settings, pricing_engine, now=NOW, compare=ASTRA)
    monkeypatch.setattr(aggregate, "_cached_slices", lambda *args, **kwargs: None)
    actual = runs_report(settings, pricing_engine, now=NOW, compare=ASTRA)
    assert actual == expected
    rows = {m["key"]: m for m in actual["models"]}
    assert rows["no-such-price"]["changeUsd"] is None
    assert rows["no-such-price"]["valueUsd"] is None
    assert sum(rows[SOL]["intervalChanges"]) == pytest.approx(rows[SOL]["changeUsd"])
    project = runs_report(settings, pricing_engine, now=NOW, compare=ASTRA, project="Northwind")
    switched = next(m for m in project["models"] if m["key"] == SOL)
    assert sum(switched["intervalChanges"]) == switched["changeUsd"] == 1.2


@pytest.mark.parametrize("period", ["today", "week", "month", "all"])
def test_filtered_chart_keeps_each_change_in_its_own_interval(settings, pricing_engine, period):
    with connect(settings.database_path) as db:
        record(db, "old", ASTRA, 11 if period == "today" else 35)
        record(db, "new", SOL, 1)
    window = {"today": "1d", "week": "1w", "month": "mtd", "all": "all"}[period]
    summary = aggregate.aggregate_summary(
        database_path=settings.database_path, pricing=pricing_engine, window_key=window, tool="codex",
        timezone=settings.timezone, cache_threshold=settings.cache_hit_threshold, now=NOW,
    )
    series = (summary["today"] if period == "today" else summary)["series"]
    preview = runs_report(settings, pricing_engine, now=NOW + timedelta(minutes=5), end=NOW,
                          period=period, tool="codex", compare=ASTRA)
    switched = next(m for m in preview["models"] if m["key"] == SOL)
    assert len(series) == len(switched["intervalChanges"])
    assert sum(switched["intervalChanges"]) == 1.2
    assert series[switched["intervalChanges"].index(1.2)]["bucketUsd"] == pytest.approx(0.4)


@pytest.fixture
def workload(settings, pricing_engine):
    with connect(settings.database_path) as db:
        record(db, "existing", ASTRA, 8)
        record(db, "switch", SOL, 1, project="Second")
    return {
        "report": usage_report(settings, pricing_engine, now=NOW),
        "preview": runs_report(settings, pricing_engine, now=NOW, compare=ASTRA),
        "rates": comparison_rates(pricing_engine, NOW),
        "key": ASTRA,
    }


SETUP = """
state.report = fixture.report;
state.period = "today";
state.tool = state.machine = "all";
state.chartUnit = "usd";
whatIf.rates = fixture.rates;
const key = fixture.key;
"""


def test_same_model_never_changes_even_before_loading_prices(tmp_path, workload):
    out = run_page(tmp_path, SETUP + """
      Object.assign(whatIf, {key, from: "codex:" + key, share: 50});
      const view = whatIfView();
      paintHeroFigures();
      return [view.value, document.getElementById("heroDiff").textContent,
              reportModels().map(m => [m.value, m.was ?? null]), replayAmounts(state.report.series)];
    """, fixture=workload)
    assert out == [2, "Same value", [[1.6, None], [0.4, None]], None]


def test_desktop_preview_shares_projects_and_intervals(tmp_path, workload):
    out = run_page(tmp_path, SETUP + """
      const calls = [];
      window.pywebview.api.fetch_runs = async q => {
        calls.push(q);
        return {ok: true, report: fixture.preview};
      };
      return (async () => {
        whatIf.key = key;
        const waiting = whatIfView();
        await loadReplay(key);
        const full = whatIfView();
        const bars = replayAmounts(state.report.series);
        const models = reportModels().map(m => [m.value, m.was ?? null]);
        const projects = full.report.projects.map(p => projectRows(p, full).value);
        const tools = toolRows().map(t => t.value);
        Object.assign(whatIf, {from: "codex:gpt-6.2-sol", share: 50});
        await loadReplay(key);
        const half = whatIfView();
        const partial = replayAmounts(state.report.series);
        setReplay({});
        return {waiting, calls, full: full.value, bars, projects, tools, models, half: half.value, partial,
          reset: whatIfView(), original: state.report.total.valueUsd};
      })();
    """, fixture=workload, api=("fetch_runs",))
    assert out["waiting"] is None and out["reset"] is None
    assert out["calls"] == [{"period": "today", "machine": "all", "compare": ASTRA,
                             "limit": 1, "end": workload["report"]["to"]}]
    assert out["original"] == 2 and out["full"] == 3.2 and out["half"] == 2.6
    assert out["models"] == [[1.6, None], [1.6, 0.4]]
    assert out["projects"] == [1.6, 1.6] and out["tools"] == [3.2]
    assert [v for v in out["bars"] if v] == [1.6, 1.6]
    assert [v for v in out["partial"] if v] == [1.6, 1.0]


def test_custom_picker_only_applies_the_selected_model_after_pricing(tmp_path, workload):
    out = run_page(tmp_path, SETUP + """
      const el = id => document.getElementById(id);
      const apply = document.querySelector('[data-do="apply-replay"]');
      el("sheet").open = true;
      el("sheet").close = () => { el("sheet").open = false; };
      el("replayTo").dataset.value = key;
      el("replayFrom").dataset.value = "codex:" + key;
      el("replayShare").value = "100";
      paintReplayResult();
      const same = el("replayResult").innerHTML.includes("already on GPT-6.3 Astra");
      let finish;
      window.pywebview.api.fetch_runs = () => new Promise(resolve => { finish = resolve; });
      el("replayFrom").dataset.value = "";
      paintReplayResult();
      const waiting = apply.disabled;
      return (async () => {
        finish({ok: true, report: fixture.preview});
        await Promise.resolve();
        const ready = !apply.disabled && el("replayResult").innerHTML.includes("$3.20");
        applyReplay();
        paintHeroFigures();
        const amounts = el("chartWrap")._repriced;
        scrubTo(amounts.lastIndexOf(1.6));
        const costs = el("h9ModelBody").innerHTML;
        return [same, waiting, ready, el("heroValue").textContent, el("chartTip").textContent.includes("$1.60"),
                costs.includes("<s>$0.40</s>"), costs.includes("<s>$1.60</s>")];
      })();
    """, fixture=workload, api=("fetch_runs",))
    assert out == [True, True, True, "$3.20", True, True, False]


def test_mismatched_and_legacy_replies_never_fall_back_to_flat_rates(tmp_path, workload):
    out = run_page(tmp_path, SETUP + """
      return (async () => {
        whatIf.key = key;
        const views = [];
        for (const report of [{...fixture.preview, comparison: null},
                              {...fixture.preview, scope: "local-fallback"},
                              {...fixture.preview, to: "2026-12-26T12:00:00Z"}]) {
          previews.clear();
          window.pywebview.api.fetch_runs = async () => ({ok: true, report});
          await loadReplay(key);
          views.push(whatIfView());
        }
        previews.clear();
        window.pywebview.api.fetch_runs = async () => {
          usageViewEpoch = 2;
          return {ok: true, report: fixture.preview, viewEpoch: 1};
        };
        await loadReplay(key);
        views.push(whatIfView());
        return views;
      })();
    """, fixture=workload, api=("fetch_runs",))
    assert out == [None] * 4


@needs_chrome
@pytest.mark.browser
def test_built_preview_changes_only_the_other_model_and_its_bar(tmp_path, workload):
    api = """
      const rates = %s, costs = %s;
      api.get_comparison_rates = async () => ({ok: true, models: rates});
      api.fetch_runs = async q => ({ok: true, report: q.compare ? costs : {...costs, comparison: null}});
    """ % (json.dumps(workload["rates"]), json.dumps(workload["preview"]))
    scenario = """
      const find = s => document.querySelector(s);
      await until(() => find('#h9ModelBody .entry'));
      find('#viewNavBar [data-view="spend"]').click();
      await until(() => find('#whatIfModel'));
      find('#whatIfCustom').click();
      const blank = find('[data-do="apply-replay"]').disabled;
      const choose = (id, value) => {
        document.getElementById(id).click();
        find(`#${id}Slot [data-cp-opt-value="${value}"]`).click();
      };
      choose('replayFrom', 'codex:gpt-6.3-astra');
      choose('replayTo', 'gpt-6.3-astra');
      const same = find('#replayResult').textContent.includes('already on GPT-6.3 Astra');
      choose('replayFrom', '');
      await until(() => !find('[data-do="apply-replay"]').disabled);
      find('[data-do="apply-replay"]').click();
      await until(() => find('#heroValue').textContent === '$3.20');
      const rows = [...document.querySelectorAll('#h9ModelBody .cost')];
      const wrap = find('#chartWrap');
      const values = wrap._repriced?.filter(Boolean);
      const result = {blank, same, total: find('#heroValue').textContent, values,
        changed: rows.map(r => !!r.querySelector('s')), note: find('#whatIfNote').textContent,
        card: find('#whatIfResult').textContent.replace(/\\s+/g, ' ').trim(), tag: !find('#heroSimulated').hidden,
        key: find('#chartKeyText').textContent, tried: find('#whatIfModels .is-selected .cp-select-opt-sub').textContent};
      find('#whatIfReset').click();
      await until(() => find('#heroValue').textContent === '$2.00');
      result.reset = find('#heroValue').textContent;
      result.after = [find('#whatIfReset').hidden, find('#heroSimulated').hidden, document.activeElement.id];
      report(result);
    """
    html = build_page(report=workload["report"], init={"demo": False}, probe=scenario, api_js=api, extra_css=FAST)
    result = probe(html, 380, tmp_path, height=800)
    assert result["same"] and result["changed"] == [False, True]
    assert result["total"] == "$3.20" and result["values"] == [1.6, 1.6]
    assert result["reset"] == "$2.00"
    assert result["blank"] and result["tag"] and result["key"] == "SimulatedOriginal"
    assert result["card"] == "Original$2.00 Simulated$3.20$1.20 higher"
    assert result["tried"] == "$3.20 · $1.20 higher"
    assert result["note"] == "Moves 100% of all usage. Estimate, not your bill."
    assert result["after"] == [True, True, "whatIfModel"]


def test_models_are_listed_by_maker_then_rate(pricing_engine):
    rates = comparison_rates(pricing_engine, NOW)
    makers = ("Haiku", "Sonnet", "Opus", "GPT", "GPT", "Gemini", "GLM", "Grok", "DeepSeek")
    assert [rate["name"].split("-")[0].split(" ")[0] for rate in rates] == list(makers)
    for family in (rates[:3], rates[3:5]):
        assert [rate["input"] for rate in family] == sorted(rate["input"] for rate in family)


STATES = SETUP + """
  const text = id => document.getElementById(id).innerHTML.replace(/<[^>]+>/g, " ").replace(/\\s+/g, " ").trim();
  const shown = [];
  const look = () => {
    paintWhatIf();
    paintHeroFigures();
    shown.push([text("whatIfResult"), document.getElementById("whatIfNote").textContent,
                !document.getElementById("heroSimulated").hidden]);
  };
"""


def test_each_state_says_what_is_on_screen(tmp_path, workload):
    out = run_page(tmp_path, STATES + """
      let answer = () => new Promise(() => {});
      window.pywebview.api.fetch_runs = () => answer();
      return (async () => {
        look();
        whatIf.key = key;
        look();
        previews.clear();
        answer = async () => ({ok: false});
        await loadReplay(key);
        look();
        previews.clear();
        answer = async () => ({ok: true, report: fixture.preview});
        await loadReplay(key);
        look();
        whatIf.from = "codex:" + key;
        look();
        whatIf.from = "codex:gone";
        look();
        return shown;
      })();
    """, fixture=workload, api=("fetch_runs",))
    none, pricing, failed, higher, already, gone = out
    assert none == ["", "Same tokens at another model’s API rates.", False]
    assert pricing == ["Pricing each request…", "Moves 100% of all usage.", False]
    assert failed[0].startswith("Request prices couldn’t be loaded. Original values shown.") and "Try again" in failed[0]
    assert higher[0] == "Original $2.00 Simulated $3.20 $1.20 higher" and higher[2]
    assert already == ["This usage is already on GPT-6.3 Astra, so its value stays the same.", "Moves 100% of GPT-6.3 Astra.", False]
    assert gone == ["The workload you chose has no usage in this period. Original values shown.", "Choose another workload.", False]


def test_usage_already_on_the_model_is_told_apart_from_usage_without_a_price(tmp_path, settings, pricing_engine):
    with connect(settings.database_path) as db:
        record(db, "existing", ASTRA, 1)
        record(db, "unpriced", "no-such-price", 1)
    text, note, simulated, value = run_page(tmp_path, STATES + """
      window.pywebview.api.fetch_runs = async () => ({ok: true, report: fixture.preview});
      return (async () => {
        whatIf.key = key;
        await loadReplay(key);
        look();
        return [...shown[0], document.getElementById("heroValue").textContent];
      })();
    """, fixture={
        "report": usage_report(settings, pricing_engine, now=NOW),
        "preview": runs_report(settings, pricing_engine, now=NOW, compare=ASTRA),
        "rates": comparison_rates(pricing_engine, NOW), "key": ASTRA,
    }, api=("fetch_runs",))
    assert text.startswith("The priced usage is already on GPT-6.3 Astra, so its value stays the same. 1 model keeps its original value")
    assert "lack the price" not in text and note == "Moves 100% of priced usage."
    assert not simulated and value == "$1.60"


@pytest.mark.parametrize("window, first_hours, caption", [("1w", 10, "Every 6 hours"), ("30d", 34, "Every day")])
def test_the_chart_caption_gives_the_usual_interval_not_the_first(
    tmp_path, settings, pricing_engine, window, first_hours, caption
):
    with connect(settings.database_path) as db:
        record(db, "old", ASTRA, 35)
        record(db, "new", SOL, 1)
    summary = aggregate.aggregate_summary(
        database_path=settings.database_path, pricing=pricing_engine, window_key=window, tool="codex",
        timezone="America/New_York", cache_threshold=settings.cache_hit_threshold, now=NOW,
    )
    starts = [datetime.fromisoformat(bucket["bucketStart"]) for bucket in summary["series"]]
    assert starts[1] - starts[0] == timedelta(hours=first_hours)
    out = run_page(tmp_path, """
      state.report = {period: "week"};
      state.tool = "codex";
      state.h9Summary = fixture.summary;
      state.h9SummaryScope = h9ScopeKey();
      const wrap = document.getElementById("chartWrap");
      wrap._coords = fixture.summary.series.map(() => 0);
      const usual = chartStepText();
      // Three bars of three different lengths have no usual one.
      fixture.summary.series = [0, 1, 3].map(h => ({bucketStart: new Date(Date.UTC(2026, 11, 21, h)).toISOString()}));
      fixture.summary.window = {to: new Date(Date.UTC(2026, 11, 21, 6)).toISOString()};
      wrap._coords = [0, 0, 0];
      return [usual, chartStepText()];
    """, fixture={"summary": summary})
    assert out == [caption, ""]


def test_models_without_a_result_show_only_their_rate(tmp_path, workload):
    out = run_page(tmp_path, SETUP + """
      window.pywebview.api.fetch_runs = async () => ({ok: true, report: fixture.preview});
      return (async () => {
        await loadReplay(key);
        const options = modelPicker({key: "", from: "", share: 100}).options;
        const half = modelPicker({key: "", from: "", share: 50}).options.find(o => o.value === key).sub;
        return [options.filter(o => o.sub).map(o => [o.value, o.sub]), options.find(o => o.value === key).figure, half];
      })();
    """, fixture=workload, api=("fetch_runs",))
    assert out == [[[ASTRA, "$3.20 · $1.20 higher"]], "$8 / $40", "$2.60 · $0.60 higher"]


def test_workloads_show_their_original_value(tmp_path, workload):
    out = run_page(tmp_path, SETUP + "return workloadPicker('', {}).options.map(o => [o.label, o.figure]);", fixture=workload)
    assert out == [["All models", "$2.00"], ["GPT-6.3 Astra", "$1.60"], ["GPT-6.2 Sol", "$0.40"]]


@needs_chrome
@pytest.mark.browser
@pytest.mark.parametrize("width", [304, 380, 440])
def test_the_model_list_works_by_keyboard_and_stays_in_the_window(tmp_path, workload, width):
    api = """
      const rates = %s;
      api.get_comparison_rates = async () => ({ok: true, models: rates});
      api.fetch_runs = async () => ({ok: false});
    """ % json.dumps(workload["rates"])
    scenario = """
      const find = s => document.querySelector(s);
      const press = key => document.activeElement.dispatchEvent(new KeyboardEvent('keydown', {key, bubbles: true, cancelable: true}));
      const name = () => document.activeElement.dataset.cpOptLabel;
      await until(() => find('#h9ModelBody .entry'));
      find('#viewNavBar [data-view="spend"]').click();
      await until(() => find('#whatIfModel'));
      find('#whatIfCustom').click();
      find('#replayTo').focus();
      const seen = [];
      for (const key of ['ArrowDown', 'End', 'ArrowDown', 'ArrowUp', 'Home', 'g', 'g']) { press(key); seen.push(name()); }
      const box = find('#replayToSlot .cp-select-menu').getBoundingClientRect();
      const inside = box.top >= 0 && box.left >= 0 && box.bottom <= innerHeight && box.right <= innerWidth;
      const notCut = document.elementFromPoint(box.left + 20, box.bottom - 12)?.closest('.cp-select-menu') !== null;
      const held = !press('Escape');
      report({seen, inside, notCut, held, sheet: find('#sheet').open, list: !!find('.cp-select.open'), focus: document.activeElement.id,
        wide: find('#sheet').scrollWidth <= find('#sheet').clientWidth && find('#paneSpend').scrollWidth <= find('#paneSpend').clientWidth});
    """
    html = build_page(report=workload["report"], init={"demo": False}, probe=scenario, api_js=api, extra_css=FAST)
    result = probe(html, width, tmp_path, height=520)
    names = [rate["name"] for rate in workload["rates"]]
    assert result == {"seen": [names[0], names[-1], names[0], names[-1], names[0], names[3], names[4]], "inside": True, "notCut": True,
                      "held": True, "sheet": True, "list": False, "focus": "replayTo", "wide": True}


POLL = SETUP + """
  const calls = [];
  let answer = async () => ({ok: true, report: fixture.preview});
  window.pywebview.api.fetch_runs = q => { calls.push(q.end); return answer(q); };
  // Each poll brings a new reading time. `move` puts the same usage into other bars.
  const poll = (to, move = false) => {
    const series = [...state.report.series];
    if (move) series.unshift(series.pop());
    state.report = {...state.report, to, series};
  };
  const at = to => ({...fixture.preview, to});
  const tick = async () => { for (let i = 0; i < 6; i++) await null; };
  const card = () => document.getElementById("whatIfResult").innerHTML.replace(/<[^>]+>/g, " ").replace(/\\s+/g, " ").trim();
"""


def test_a_refresh_without_new_usage_keeps_every_result(tmp_path, workload):
    out = run_page(tmp_path, POLL + """
      return (async () => {
        whatIf.key = key;
        // The reading time moves on while the first request is still out.
        const first = loadReplay(key);
        poll("2026-12-28T19:00:15Z");
        await first;
        paintWhatIf();
        poll("2026-12-28T19:00:30Z");
        paintWhatIf();
        const tried = modelPicker(whatIf).options.find(o => o.value === key).sub;
        const kept = [calls.length, card(), tried, replayBarsMoved(chartSeries())];
        // New usage is a new question.
        state.report.tools[0].models[0].tokens += 1;
        return [...kept, whatIfView()];
      })();
    """, fixture=workload, api=("fetch_runs",))
    assert out == [1, "Original $2.00 Simulated $3.20 $1.20 higher", "$3.20 · $1.20 higher", "", None]


def test_moved_bars_are_priced_again_without_taking_the_result_away(tmp_path, workload):
    out = run_page(tmp_path, POLL + """
      return (async () => {
        whatIf.key = key;
        await loadReplay(key);
        renderChart();
        const before = document.getElementById("chartWrap")._repriced;
        let finish;
        answer = () => new Promise(resolve => { finish = resolve; });
        const later = "2026-12-28T19:00:15Z";
        poll(later, true);
        paintWhatIf();
        renderChart();
        const during = [card(), replayBarsMoved(chartSeries()), document.getElementById("chartWrap")._repriced === before];
        paintWhatIf();
        finish({ok: true, report: at(later)});
        await tick();
        const after = [card(), replayBarsMoved(chartSeries()), calls.length];
        // A renewal that fails keeps the totals, shows the recorded bars, and waits for the next refresh.
        answer = async () => ({ok: false});
        poll("2026-12-28T19:00:30Z", true);
        paintWhatIf();
        await tick();
        paintWhatIf();
        renderChart();
        const failed = [card(), replayBarsMoved(chartSeries()), calls.length, document.getElementById("chartWrap")._repriced];
        // The next refresh brings the same bars, and the simulated chart comes back.
        const last = "2026-12-28T19:00:45Z";
        answer = async () => ({ok: true, report: at(last)});
        poll(last);
        paintWhatIf();
        await tick();
        paintWhatIf();
        renderChart();
        return [during, after, failed, [card(), replayBarsMoved(chartSeries()), calls.length, document.getElementById("chartWrap")._repriced !== null]];
      })();
    """, fixture=workload, api=("fetch_runs",))
    result = "Original $2.00 Simulated $3.20 $1.20 higher"
    assert out == [[result, "loading", True], [result, "", 2], [result, "failed", 3, None], [result, "", 4, True]]


def test_failed_prices_are_tried_again_at_the_next_refresh(tmp_path, workload):
    out = run_page(tmp_path, POLL + """
      return (async () => {
        whatIf.key = key;
        answer = async () => ({ok: false});
        await loadReplay(key);
        paintWhatIf();
        const failed = [calls.length, card().slice(0, 14)];
        const later = "2026-12-28T19:00:15Z";
        answer = async () => ({ok: true, report: at(later)});
        poll(later);
        paintWhatIf();
        const waiting = card().slice(0, 14);
        await tick();
        paintWhatIf();
        return [...failed, waiting, calls.length, card()];
      })();
    """, fixture=workload, api=("fetch_runs",))
    assert out == [1, "Request prices", "Request prices", 2, "Original $2.00 Simulated $3.20 $1.20 higher"]


@needs_chrome
@pytest.mark.browser
def test_an_open_list_follows_a_resize_and_tab_leaves_it(tmp_path, workload):
    api = """
      const rates = %s, costs = %s;
      api.get_comparison_rates = async () => ({ok: true, models: rates});
      api.fetch_runs = async q => ({ok: true, report: q.compare ? {...costs, comparison: q.compare, models: costs.models.map(m => ({...m, changeUsd: 0}))} : costs});
    """ % (json.dumps(workload["rates"]), json.dumps(workload["preview"]))
    scenario = """
      const find = s => document.querySelector(s);
      const frame = window.parent.document.getElementById('f');
      const inside = menu => { const b = menu.getBoundingClientRect(); return b.top >= 0 && b.left >= 0 && b.bottom <= innerHeight && b.right <= innerWidth; };
      const resize = async (w, h) => { frame.style.width = w + 'px'; frame.style.height = h + 'px'; await wait(80); };
      const out = {};
      await until(() => find('#h9ModelBody .entry'));
      find('#viewNavBar [data-view="spend"]').click();
      await until(() => find('#whatIfModel'));
      out.adjust = find('#whatIfCustom').getBoundingClientRect().height >= 40;
      for (const [name, button] of [['card', '#whatIfModel'], ['sheet', '#replayTo']]) {
        await resize(440, 640);
        if (name === 'sheet') find('#whatIfCustom').click();
        find(button).click();
        const menu = find(button).closest('.cp-select').querySelector('.cp-select-menu');
        await resize(380, 520);
        out[name] = [innerHeight, inside(menu)];
        const tab = new KeyboardEvent('keydown', {key: 'Tab', bubbles: true, cancelable: true});
        // The browser moves on by itself, so the key must stay live and no option may be a stop.
        out[name].push(document.activeElement.dispatchEvent(tab), !!find('.cp-select.open'), '#' + document.activeElement.id === button,
          [...menu.querySelectorAll('button')].every(o => o.tabIndex === -1));
      }
      closeCard();
      find('#whatIfModel').click();
      find('#whatIfModels [data-cp-opt-value="gpt-6.3-astra"]').click();
      await until(() => !find('#heroDiff').hidden);
      out.same = [find('#heroDiff').textContent, getComputedStyle(find('#heroDiff')).color === getComputedStyle(find('#heroValue')).color];
      report(out);
    """
    html = build_page(report=workload["report"], init={"demo": False}, probe=scenario, api_js=api, extra_css=FAST)
    assert "(pointer: coarse)" in html
    result = probe(html.replace("(pointer: coarse)", "all"), 440, tmp_path, height=640)
    assert result["card"] == result["sheet"] == [520, True, True, False, True, True]
    assert result["adjust"] and result["same"] == ["Same value", True]
