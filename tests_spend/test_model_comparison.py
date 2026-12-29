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


def test_desktop_preview_buttons_share_projects_and_intervals(tmp_path, workload):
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
      el("replayTo").value = key;
      el("replayFrom").value = "codex:" + key;
      el("replayShare").value = "100";
      paintReplayResult();
      const same = el("replayResult").innerHTML.includes("Same value");
      let finish;
      window.pywebview.api.fetch_runs = () => new Promise(resolve => { finish = resolve; });
      el("replayFrom").value = "";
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
      await until(() => find('#whatIfModels .is-more'));
      find('#whatIfModels .is-more').click();
      const choose = (id, value) => {
        const el = document.getElementById(id);
        el.value = value;
        el.dispatchEvent(new Event('input', {bubbles: true}));
      };
      choose('replayFrom', 'codex:gpt-6.3-astra');
      choose('replayTo', 'gpt-6.3-astra');
      const same = find('#replayResult').textContent.includes('Same value');
      choose('replayFrom', '');
      await until(() => !find('[data-do="apply-replay"]').disabled);
      find('[data-do="apply-replay"]').click();
      await until(() => find('#heroValue').textContent === '$3.20');
      const rows = [...document.querySelectorAll('#h9ModelBody .cost')];
      const wrap = find('#chartWrap');
      const values = wrap._repriced?.filter(Boolean);
      const result = {same, total: find('#heroValue').textContent, values,
        changed: rows.map(r => !!r.querySelector('s')), note: find('#whatIfNote').textContent};
      find('#whatIfCustom').click();
      await until(() => find('#heroValue').textContent === '$2.00');
      result.reset = find('#heroValue').textContent;
      report(result);
    """
    html = build_page(report=workload["report"], init={"demo": False}, probe=scenario, api_js=api, extra_css=FAST)
    result = probe(html, 380, tmp_path, height=800)
    assert result["same"] and result["changed"] == [False, True]
    assert result["total"] == "$3.20" and result["values"] == [1.6, 1.6]
    assert result["reset"] == "$2.00"
