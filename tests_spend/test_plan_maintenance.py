"""Synthetic end-to-end checks for the Plans editor and its usage report."""

import json
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from spend_app.db import connect, initialize
from spend_app.native_usage import usage_report
from spend_app.plan_identity import plan_usage_key
from spend_app.plan_service import (
    PlanConflict,
    PlanError,
    apply_mutation,
    create_plan,
    effective_terms,
    list_plans,
)
from spend_app.plans_value_store import (
    _flatten_plans_for_groups,
    fetch_plans_value_report,
)
from spend_app.setup_checks import plan_suggestions
from spend_app.subscriptions import materialize_subscription_days
from spend_app.sync import apply_sync_push
from tests_spend.test_api import make_settings
from tests_spend.test_native_usage import PRICING, _priced
from tests_spend.test_page_math import run_page
from tests_spend.test_plan_management import values
from tests_spend.test_wealthfront_ui import FAST, build_page, needs_chrome, probe

NOW = datetime(2026, 9, 21, 4, tzinfo=UTC)  # Midnight in New York
TODAY = NOW.date()


def page_facts(tmp_path, report):
    return run_page(
        tmp_path,
        """
    state.machine = "all";
    state.period = state.planPeriod = "month";
    state.report = fixture;
    const facts = planFacts();
    return { idle: facts.idle.flatMap(s => s.plans.map(p => p.name)),
             unsaved: unsavedPlans(facts).map(t => t.name),
             rows: facts.sources.map(s => [s.key, s.compared, s.cost, s.value]) };
    """,
        fixture=report,
        api=("get_plan_settings", "fetch_plans"),
    )


@pytest.mark.parametrize("custom", [False, True])
def test_setup_names_and_two_computers_match_without_rewriting_data(tmp_path, custom):
    settings = make_settings(tmp_path / "test.db")
    initialize(settings.database_path)
    remote = []
    with connect(settings.database_path) as db:
        for key, name, price in [
            ("antigravity", "Antigravity Ultra 200", 200),
            ("muse", "Muse Code", 15),
        ]:
            create_plan(
                db,
                values(
                    name=name,
                    tool_key="custom" if custom else key,
                    amount_usd=price,
                ),
            )
            _priced(
                db,
                raw_id=key,
                tool=key,
                source=key + "_local",
                occurred_at=datetime(2026, 9, 10, 12, tzinfo=UTC),
            )
            remote.append(
                {
                    "raw_id": key,
                    "tool_key": key + "-work",
                    "source": key + "_local",
                    "model_key": "gpt-5.6-sol",
                    "occurred_at": "2026-09-11T14:00:00Z",
                    "ingested_at": "2026-09-11T14:00:01Z",
                    "input_tokens": 500,
                    "cached_input_tokens": 0,
                    "cache_write_tokens": 0,
                    "output_tokens": 30,
                }
            )
        before = [tuple(row) for row in db.execute("SELECT * FROM subscriptions")]
    body = {
        "usageEvents": remote,
        "unpricedEvents": [],
        "sessions": [],
        "quotas": [],
        "machine": {"name": "Northwind", "os": "test"},
    }
    for _ in range(2):
        apply_sync_push(
            settings.database_path, PRICING, machine_id="office", body=body, now=NOW
        )
    report = usage_report(settings, PRICING, now=NOW, period="month")
    facts = page_facts(tmp_path, report)
    assert (facts["idle"], facts["unsaved"]) == ([], [])
    assert sorted(
        (s["usageKey"], s["comparison"]["events"]) for s in report["subscriptions"]
    ) == [("antigravity", 2), ("muse", 2)]
    assert report["plans"]["reference"]["events"] == 4
    assert report["plans"]["accruedByTool"] == pytest.approx(
        {"antigravity": 200 * 20 / 30, "muse": 10}
    )
    office = usage_report(settings, PRICING, now=NOW, period="month", machine="office")
    assert office["plans"] is None and office["total"]["events"] == 2
    with connect(settings.database_path) as db:
        valuation = fetch_plans_value_report(
            db, settings, PRICING, "this_month", as_of=NOW
        )
        assert {g["groupId"]: g["events"] for g in valuation["groups"]} == {
            "tool:antigravity": 2,
            "tool:muse": 2,
        }
        assert [
            tuple(row) for row in db.execute("SELECT * FROM subscriptions")
        ] == before


def test_price_change_compares_whole_period_without_losing_prior_name(tmp_path):
    settings = make_settings(tmp_path / "test.db")
    initialize(settings.database_path)
    with connect(settings.database_path) as db:
        pid = create_plan(db, values(name="Codex Pro 200", amount_usd=200))
        for day in (5, 18):
            _priced(
                db, raw_id=str(day), occurred_at=datetime(2026, 9, day, 12, tzinfo=UTC)
            )
        apply_mutation(
            db,
            {
                "operation": "schedule",
                "request_id": "codex-name",
                "plan_id": pid,
                "expected_version": 1,
                "effective_date": "2026-09-11",
                "values": {
                    "name": "Codex Pro 500",
                    "amount_usd": 500,
                    "cadence": "monthly",
                },
            },
            date(2026, 9, 3),
        )
        history = list_plans(db, TODAY)["plans"][0]["terms"]
        assert [(t["name"], t["end_date"]) for t in history] == [
            ("Codex Pro 200", "2026-09-10"),
            ("Codex Pro 500", None),
        ]
    report = usage_report(settings, PRICING, now=NOW, period="month")
    assert report["subscriptions"][0]["comparison"]["events"] == 1
    (row,) = page_facts(tmp_path, report)["rows"]
    assert row[:2] == ["codex", True]
    assert row[2:] == pytest.approx([700 * 10 / 30, report["total"]["valueUsd"]])
    assert report["plans"]["reference"]["events"] == 2


def test_old_hub_suggests_review_instead_of_rebuying_or_inventing_value(
    tmp_path, monkeypatch
):
    from spend_app.native_desktop import NativeClient
    from tests_spend.test_plan_price import report, subscription, used

    data = report(
        subscription("Muse Code", "custom", 15, events=0, valueUsd=None),
        tools=[used("muse", "Muse Code", 20, models=[])],
    )
    monkeypatch.setattr(NativeClient, "request", lambda *args: data)
    snapshot = NativeClient(make_settings(tmp_path / "test.db")).snapshot(
        "month", "all"
    )
    facts = page_facts(tmp_path, snapshot)
    assert not facts["idle"] and not facts["unsaved"]
    assert facts["rows"][0][:2] == ["custom", False]
    assert facts["rows"][0][3] is None


def test_edit_invalidates_inflight_all_computers_report_from_a_single_pc(tmp_path):
    from tests_spend.test_plan_price import report, subscription

    result = run_page(
        tmp_path,
        """
    return (async () => {
      state.machine="office";
      state.period="today";
      state.planPeriod="month";
      state.report={...fixture, period:"today", machine:"office",scope:"computer",subscriptions:[],plans:null};
      let release;
      window.pywebview.api.fetch_plans=()=>new Promise(resolve=>{release=resolve});
      planBook.period="month";
      planBook.report=fixture;
      const previous=loadPlanReport(true);
      markPlanReportPending();
      release({ok:true,report:fixture});
      await previous;
      return {pending:planFacts().pending,paid:planFacts().paid,main:state.report.machine};
    })();
    """,
        fixture=report(subscription()),
        api=("get_plan_settings", "fetch_plans"),
    )
    assert result == {"pending": True, "paid": [], "main": "office"}


def bulk(targets, change="exclude", **fields):
    return dict(
        operation="bulk",
        request_id="batch-" + change,
        change=change,
        targets=[{"plan_id": i, "expected_version": v} for i, v in targets],
        **fields,
    )


def confirm(db, body):
    preview = apply_mutation(db, {**body, "preview": True}, TODAY)
    payload = {**body, "confirmed": True, "preview_token": preview["preview_token"]}
    result = apply_mutation(db, payload, TODAY)
    assert apply_mutation(db, payload, TODAY) == result
    return result


def test_duplicate_preview_exclusion_and_restore_preserve_dates_and_profiles(tmp_path):
    path = tmp_path / "plans.db"
    initialize(path)
    with connect(path) as db:
        personal = create_plan(db, values(name="Codex Pro (Personal)", amount_usd=30))
        work = create_plan(db, values(name="Codex Pro (Work)", amount_usd=30))
        copy = create_plan(
            db,
            values(
                name="codex  PRO (personal)", amount_usd=30, start_date="2026-09-10"
            ),
        )
        ended = create_plan(
            db,
            values(name="Codex Pro (Personal)", amount_usd=30, end_date="2026-09-08"),
        )
        prior = create_plan(
            db,
            values(
                name="Codex Pro (Work)",
                amount_usd=30,
                start_date="2026-08-01",
                end_date="2026-08-31",
            ),
        )
        plans = list_plans(db, TODAY)["plans"]
        assert [p["duplicate_ids"] for p in plans] == [
            [copy, ended],
            [],
            [personal],
            [personal],
            [],
        ]
        materialize_subscription_days(db, start=date(2026, 9, 1), end=TODAY)
        original = [tuple(t) for t in db.execute("SELECT * FROM subscriptions")]
        count = lambda: db.execute(
            "SELECT COUNT(*) FROM subscription_daily_costs"
        ).fetchone()[0]
        body = bulk([(copy, 1), (ended, 1)])
        preview = apply_mutation(db, {**body, "preview": True}, TODAY)
        assert (
            Decimal(preview["before_usd"]) == 20 and Decimal(preview["after_usd"]) == 0
        )
        assert count() == 62 and len(effective_terms(db)) == 5
        with pytest.raises(PlanError):
            apply_mutation(db, body, TODAY)
        with pytest.raises(PlanError):
            apply_mutation(
                db,
                {
                    **bulk([(personal, 1)]),
                    "confirmed": True,
                    "preview_token": preview["preview_token"],
                },
                TODAY,
            )
        with pytest.raises(PlanConflict):
            apply_mutation(db, bulk([(copy, 1), (ended, 2)], preview=True), TODAY)
        with pytest.raises(PlanError):
            apply_mutation(db, bulk([(copy, 1), (copy, 1)], preview=True), TODAY)
        assert count() == 62 and list_plans(db, TODAY)["plans"] == plans
        assert confirm(db, body)["changed"] == [
            {"id": copy, "version": 2},
            {"id": ended, "version": 2},
        ]
        assert count() == 42
        materialize_subscription_days(db, start=date(2026, 9, 1), end=TODAY)
        assert count() == 42
        assert {p["plan_id"] for p in effective_terms(db)} == {personal, work, prior}
        assert {p["plan_id"] for p in _flatten_plans_for_groups(db, TODAY)} == {
            personal,
            work,
            prior,
        }
        assert not any(p["duplicate_ids"] for p in list_plans(db, TODAY)["plans"])
        assert [tuple(t) for t in db.execute("SELECT * FROM subscriptions")] == original
        confirm(db, bulk([(copy, 2), (ended, 2)], "restore"))
        assert count() == 62 and len(effective_terms(db)) == 5
        assert list_plans(db, TODAY)["plans"][3]["end_date"] == "2026-09-08"


@pytest.mark.parametrize("end", [None, "2026-09-10"])
def test_exclusion_preserves_history_and_blocks_pre_upgrade_reaccrual(tmp_path, end):
    from spend_app.subscription_transfer import export_history, import_history

    server, desktop = tmp_path / "server.db", tmp_path / "pc.db"
    initialize(server)
    initialize(desktop)
    with connect(server) as db, connect(desktop) as pc:
        pid = create_plan(db, values(end_date=end))
        confirm(db, bulk([(pid, 1)]))
        history = export_history(db, TODAY)
        (wire,) = history["plans"]
        assert wire["end_date"] < wire["terms"][0]["start_date"]
        assert wire["saved_end"] == end
        assert import_history(pc, history, from_hub=True) == 1
        for store in (db, pc):
            # Previous releases intersect the plan and term dates without
            # consulting the exclusion table.
            assert not store.execute(
                "SELECT 1 FROM subscriptions s JOIN subscription_plans p ON p.id=s.plan_id "
                "WHERE p.end_date IS NULL OR p.end_date>=s.start_date"
            ).fetchall()
            (plan,) = list_plans(store, TODAY)["plans"]
            assert plan["excluded"] and plan["end_date"] == end
            assert plan["terms"][0]["end_date"] == end
        confirm(db, bulk([(pid, 2)], "restore"))
        assert import_history(pc, export_history(db, TODAY), from_hub=True) == 1
        for store in (db, pc):
            assert effective_terms(store)[0]["end_date"] == end


def test_bulk_end_is_inclusive_and_stale_selection_cannot_partially_commit(tmp_path):
    path = tmp_path / "end.db"
    initialize(path)
    with connect(path) as db:
        a, b = [
            create_plan(db, values(name=n, amount_usd=30))
            for n in ("Northwind", "Office")
        ]
        materialize_subscription_days(db, start=date(2026, 9, 1), end=TODAY)
        body = bulk([(a, 1), (b, 1)], "end", end_date="2026-09-10")
        preview = apply_mutation(db, {**body, "preview": True}, TODAY)
        assert Decimal(preview["after_usd"]) == 20
        apply_mutation(
            db,
            {
                "operation": "end",
                "plan_id": b,
                "expected_version": 1,
                "request_id": "other-pc",
                "end_date": "2026-09-17",
            },
            TODAY,
        )
        with pytest.raises(PlanConflict):
            apply_mutation(
                db,
                {**body, "confirmed": True, "preview_token": preview["preview_token"]},
                TODAY,
            )
        assert effective_terms(db)[0]["end_date"] is None
        confirm(db, bulk([(a, 1), (b, 2)], "end", end_date="2026-09-10"))
        assert all(t["end_date"] == "2026-09-10" for t in effective_terms(db))
        assert (
            db.execute("SELECT COUNT(*) FROM subscription_daily_costs").fetchone()[0]
            == 20
        )


@pytest.mark.parametrize(
    ("tool", "name", "key"),
    [
        ("custom", "Google AI Ultra 20x", "antigravity"),
        ("custom", "Muse Code (Work)", "muse"),
        ("custom", "Museum fund", "custom"),
        ("custom", "Muse Code and Antigravity", "custom"),
        ("custom", "Not a Codex account", "custom"),
        ("codex", "Muse Code", "codex"),
        ("zcode-work", "Office", "opencode"),
        ("opencode-go-work", "Work", "opencode-go"),
        ("muse_code", "Home", "muse"),
        ("antigravity_local", "Home", "antigravity"),
    ],
)
def test_associations_are_conservative(tool, name, key):
    assert plan_usage_key({"tool_key": tool, "name": name}) == key


def test_work_profile_saved_first_does_not_suppress_personal_suggestion(
    tmp_path, monkeypatch
):
    path = tmp_path / "suggest.db"
    initialize(path)
    monkeypatch.setattr(
        "spend_app.setup_checks.reported_plan",
        lambda key: "ChatGPT Pro" if key == "codex" else None,
    )
    with connect(path) as db:
        (work,) = plan_suggestions(
            db, [{"key": "codex-work", "meter": {"state": "ok"}}], "UTC"
        )["suggestions"]
        assert work["tool_key"] == "codex" and work["name"].endswith("(Work)")
        assert "ChatGPT Pro" not in work["name"]
    monkeypatch.setattr(
        "spend_app.setup_checks._plan_hint", lambda _: ("Plan", None, "test")
    )
    with connect(path) as db:
        create_plan(db, values(name="Codex Pro (Work)"))
        lanes = [
            {"key": key, "meter": {"state": "ok"}} for key in ("codex", "codex-work")
        ]
        assert [
            s["lane"] for s in plan_suggestions(db, lanes, "UTC")["suggestions"]
        ] == ["codex"]


def test_shared_provider_sums_paid_days_once_and_counts_both_real_fees(tmp_path):
    settings = make_settings(tmp_path / "shared.db")
    initialize(settings.database_path)
    with connect(settings.database_path) as db:
        for name, start in [("Personal", 1), ("Work", 10)]:
            create_plan(
                db, values(name=name, start_date=f"2026-09-{start:02}", amount_usd=30)
            )
        for day in (2, 11, 16):
            _priced(
                db,
                raw_id=str(day),
                tool="codex-work" if day > 10 else "codex",
                occurred_at=datetime(2026, 9, day, 12, tzinfo=UTC),
            )
    report = usage_report(settings, PRICING, now=NOW, period="month")
    assert report["plans"]["reference"]["events"] == 3
    assert report["plans"]["bySource"]["codex"]["events"] == 3
    (row,) = page_facts(tmp_path, report)["rows"]
    assert row[2:] == pytest.approx([31, report["total"]["valueUsd"]])
    assert len({p["planId"] for p in report["subscriptions"]}) == 2


def test_excluding_an_ended_copy_refreshes_all_views_and_leaves_usage_alone(tmp_path):
    settings = make_settings(tmp_path / "copy.db")
    initialize(settings.database_path)
    with connect(settings.database_path) as db:
        create_plan(db, values(name="Muse Code", tool_key="custom", amount_usd=30))
        copy = create_plan(
            db,
            values(
                name="Muse Code", tool_key="muse", amount_usd=30, end_date="2026-09-10"
            ),
        )
        _priced(
            db,
            raw_id="one",
            tool="muse",
            source="muse_local",
            occurred_at=datetime(2026, 9, 5, 10, tzinfo=UTC),
        )
        assert list_plans(db, TODAY)["plans"][0]["duplicate_ids"] == [copy]

    def snapshot():
        usage = usage_report(settings, PRICING, now=NOW, period="month")
        with connect(settings.database_path) as db:
            report = fetch_plans_value_report(
                db, settings, PRICING, "this_month", as_of=NOW
            )
            (group,) = report["groups"]
        assert group["events"] == usage["plans"]["reference"]["events"] == 1
        assert float(group["configuredCostUsd"]) == pytest.approx(
            usage["plans"]["accruedUsd"]
        )
        return usage

    before = snapshot()
    assert before["plans"]["accruedUsd"] == pytest.approx(30)
    with connect(settings.database_path) as db:
        confirm(db, bulk([(copy, 1)]))
    after = snapshot()
    assert after["total"] == before["total"]
    assert after["plans"]["accruedUsd"] == pytest.approx(20)
    with connect(settings.database_path) as db:
        confirm(db, bulk([(copy, 2)], "restore"))
    assert snapshot()["plans"] == before["plans"]


def test_actual_name_only_correction_preserves_earlier_term_and_cost(tmp_path):
    path = tmp_path / "correct.db"
    initialize(path)
    with connect(path) as db:
        pid = create_plan(db, values(name="Codex Pro 200", amount_usd=200))
        apply_mutation(
            db,
            {
                "operation": "schedule",
                "request_id": "legacy-change",
                "plan_id": pid,
                "expected_version": 1,
                "effective_date": "2026-09-11",
                "values": {"amount_usd": 500, "cadence": "monthly"},
            },
            date(2026, 9, 1),
        )
        old, current = effective_terms(db)
        assert current["name"] == "Codex Pro 200" and current["amount_usd"] == 500
        body = {
            "operation": "correct",
            "request_id": "fix-label",
            "plan_id": pid,
            "expected_version": 2,
            "term_id": current["id"],
            "values": values(
                start_date=current["start_date"], name="Codex Pro 500", amount_usd=500
            ),
        }
        preview = apply_mutation(db, {**body, "preview": True}, TODAY)
        assert preview["before_usd"] == preview["after_usd"]
        assert effective_terms(db) == [old, current]
        confirm(db, body)
        assert effective_terms(db) == [old, {**current, "name": "Codex Pro 500"}]


def test_custom_copilot_and_ended_plan_show_period_and_monthly_amounts(tmp_path):
    settings = make_settings(tmp_path / "calendar.db")
    initialize(settings.database_path)
    with connect(settings.database_path) as db:
        create_plan(db, values(name="GitHub Copilot", tool_key="custom", amount_usd=30))
        create_plan(db, values(name="Retired", amount_usd=30, end_date="2026-09-08"))
        _priced(
            db,
            raw_id="copilot-1",
            tool="copilot",
            source="copilot_local",
            occurred_at=datetime(2026, 9, 3, 12, tzinfo=UTC),
        )
    report = usage_report(settings, PRICING, now=NOW, period="month")
    assert report["plans"]["endedPlans"] == {"count": 1, "accruedUsd": 8}
    assert report["plans"]["bySource"]["copilot"]["events"] == 1
    assert page_facts(tmp_path, report)["unsaved"] == []
    result = run_page(
        tmp_path,
        """
        state.machine = "all"; state.period = state.planPeriod = "month";
        state.demo = false; state.report = fixture;
        renderPlans();
        const el = id => document.getElementById(id);
        const result = {scope:el("planScope").textContent, rate:el("planRecurring").textContent,
            fees:el("planFees").textContent, history:el("planHistoryNote").innerHTML,
            visible: !el("planHistoryNote").hidden && !el("planMetrics").hidden};
        markPlanReportPending();
        return {...result, pending:el("planHistoryNote").hidden && el("planMetrics").hidden};
    """,
        fixture=report,
        api=("get_plan_settings",),
    )
    assert (result["scope"], result["rate"], result["fees"]) == (
        "All computers · This month",
        "$30",
        "$28.00",
    )
    assert "$8.00" in result["history"] and "1 ended plan" in result["history"]
    assert result["visible"] and result["pending"]


def test_editor_can_warn_use_a_preset_and_preview_a_selected_subset(tmp_path):
    from spend_app.setup_wizard import SUBSCRIPTION_PRESETS

    path = tmp_path / "editor.db"
    initialize(path)
    with connect(path) as db:
        for name in ("Codex Pro 200", "Codex Pro 200", "Codex Pro (Work)"):
            create_plan(db, values(name=name, amount_usd=500))
        data = {
            **list_plans(db, TODAY),
            "authority": "local",
            "presets": list(SUBSCRIPTION_PRESETS),
        }

    result = run_page(
        tmp_path,
        """
    return (async () => {
      globalThis.FormData = class {
        constructor(form) { this.fields = form.fields || {}; }
        [Symbol.iterator]() { return Object.entries(this.fields)[Symbol.iterator](); }
      };
      let req = 0;
      globalThis.crypto = {getRandomValues: buf => buf.fill(++req)};
      const sent = [];
      window.pywebview.api.change_plan = async (authority, body) => {
        sent.push({authority,...body});
        return body.preview ? { ok:true, result: {from:"2026-09-01", through:fixture.today, before_usd:"350",after_usd:"0",preview_token:"checked"} } : {ok:false, error:"test"};
      };
      state.demo = false;
      const settings = state.planSettings;
      settings.data = fixture;
      const rows = planSettingsHtml();
      editPlan("add");
      applyPlanPreset("codex_pro_500");
      const preset = {...settings.editor.values};
      await submitPlanEdit({fields:{name:"Codex Pro 200"}});
      const duplicate = planSettingsHtml();
      const noWrite = !sent.length;
      cancelPlanEdit();
      editPlan("schedule",1,1);
      const suggested = planSettingsHtml();
      await submitPlanEdit({fields:{name:"Codex Pro 500"}});
      cancelPlanEdit();
      document.querySelectorAll = selector => selector.includes("pickPlan") ? [{value:"2"}] : [];
      editPlanSelection("exclude");
      await submitPlanEdit({});
      const preview = planSettingsHtml();
      await submitPlanEdit({});
      return {rows,preset,duplicate,noWrite,suggested,preview,sent};
    })();
    """,
        fixture=data,
        api=("get_plan_settings",),
    )
    assert result["rows"].count("Possible duplicate") == 2
    assert "never change or cancel" in result["rows"]
    assert result["noWrite"] and "Save separate plan" in result["duplicate"]
    assert (
        result["preset"]["amount_usd"] == 500
        and result["preset"]["tool_key"] == "codex"
    )
    assert "Use Codex Pro 500" in result["suggested"]
    assert (
        "Confirm for 1" in result["preview"]
        and "#2" in result["preview"]
        and "Work)" not in result["preview"]
    )
    schedule, preview, confirmed = result["sent"]
    assert schedule["values"]["name"] == "Codex Pro 500" and schedule["term_id"] == 1
    assert schedule["effective_date"] == TODAY.isoformat()
    assert (
        preview["targets"]
        == confirmed["targets"]
        == [{"plan_id": 2, "expected_version": 1}]
    )
    assert (
        preview["preview"]
        and confirmed["confirmed"]
        and confirmed["preview_token"] == "checked"
    )


@pytest.mark.browser
@needs_chrome
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_plans_metrics_and_history_shortcut_fit_each_width(tmp_path, theme):
    from tests_spend.test_wealthfront_ui import demo_report

    example = demo_report("month")
    example["plans"]["endedPlans"] = {"count": 1, "accruedUsd": 10}
    settings = make_settings(tmp_path / "plans.db")
    initialize(settings.database_path)
    with connect(settings.database_path) as db:
        create_plan(db, values(name="Northwind", end_date="2026-09-07"))
        data = {**list_plans(db, TODAY), "authority": "local"}
    page = build_page(
        pref=theme,
        color_scheme=theme,
        init={"demo": False, "period": "month"},
        report=example,
        extra_css=FAST,
        api_js="api.get_plan_settings=async()=>({ok:true,result:"
        + json.dumps(data)
        + "});",
        probe="""
        await until(()=>state.report);
        switchReportView("plans");
        await until(()=>document.getElementById("planHistoryNote").checkVisibility());
        const issues=[];
        const el=id=>document.getElementById(id);
        for(const w of [304,320,336,364,380,480]){
          await setWidth(w);
          const labels = "#planSay, #planScope, .plan-metrics dt, .plan-metrics dd, .plan-actions button, .plan-return, .plan-meta > span, #planHistoryNote span";
          for (const item of document.querySelectorAll(labels)) {
            if (!item.checkVisibility()) continue;
            const css=getComputedStyle(item);
            if (textContrast(item)<4.5 || parseFloat(css.fontSize)<10.5 || item.scrollWidth>item.clientWidth+1)
              issues.push([w,item.className || item.id || item.tagName,textContrast(item),item.scrollWidth,item.clientWidth]);
          }
          if (el("plansCard").scrollWidth > el("plansCard").clientWidth + 1) issues.push([w,"cards"]);
        }
        const values=["planValue","planFees","planRecurring"].map(id=>el(id).textContent);
        const scores=document.querySelectorAll("#plansList .plan-return").length;
        el("planHistoryNote").click();
        const opened=await until(()=>el("endedPlans")?.open);
        report({issues,values,scores,opened,focus:document.activeElement?.tagName});
        """,
    )
    result = probe(page, 380, tmp_path, height=650)
    assert result["issues"] == []
    assert result["opened"] and result["focus"] == "SUMMARY"
    assert result["scores"] >= 3
    assert all(x.startswith("$") for x in result["values"])


@pytest.mark.browser
@needs_chrome
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_review_overlaps_preset_and_confirm_only_selected_plans(tmp_path, theme):
    from spend_app.setup_wizard import SUBSCRIPTION_PRESETS

    path = tmp_path / "plans.db"
    initialize(path)
    with connect(path) as db:
        for name in ("Codex Pro 200", "Codex Pro 200", "Codex Pro (Work)"):
            create_plan(db, values(name=name, amount_usd=500))
        data = {
            **list_plans(db, TODAY),
            "authority": "local",
            "presets": list(SUBSCRIPTION_PRESETS),
        }
    api_js = (
        "const ledger = "
        + json.dumps(data)
        + ";"
        + """
    window.requests = [];
    api.get_plan_settings = async () => ({ok:true, result:structuredClone(ledger)});
    api.change_plan = async (authority,body) => {
      window.requests.push({authority,...body});
      if (body.preview) return {ok:true,result:{from:"2026-09-01", through:ledger.today,
        before_usd:"350",after_usd:"0",preview_token:"checked"}};
      return {ok:true,result:{changed:[{id:2,version:2}]}};
    };
    """
    )
    page = build_page(
        pref=theme,
        init={"demo": False},
        api_js=api_js,
        extra_css=FAST,
        probe="""
    const by = id => document.getElementById(id);
    const pick = query => document.querySelector(query);
    await openSettings("plans");
    await until(() => by("addPlanBtn"));
    const out={fits:[],warn:by("sheetBody").textContent.includes("differs from the monthly fee"),
      tracker:by("sheetBody").textContent.includes("never change or cancel")};
    const fit = () => by("sheetBody").scrollWidth <= by("sheetBody").clientWidth + 1;
    for (const w of [304,320,336,364,380,480]) { await setWidth(w); out.fits.push(fit()); }
    await setWidth(304);
    by("addPlanBtn").click();
    by("plan-preset").value="codex_pro_500";
    by("plan-preset").dispatchEvent(new Event("change",{bubbles:true}));
    out.preset=[by("plan-name").value,by("plan-tool_key").value,by("plan-amount_usd").value];
    out.fits.push(fit());
    by("plan-name").value="Codex Pro 200";
    by("planEditor").requestSubmit();
    out.duplicate=by("planEditor").textContent.includes("Save separate plan") && !window.requests.length;
    by("cancelPlanEditBtn").click();
    pick('[data-plan-action="schedule"]').click();
    out.schedule=[by("plan-name").value,by("plan-effective_date").min];
    by("cancelPlanEditBtn").click();
    by("filterDuplicates").click();
    out.workHidden=pick('[data-plan-row="3"]').hidden;
    by("pickPlan2").click();
    pick('[data-bulk="exclude"]').click();
    out.fits.push(fit());
    by("planEditor").requestSubmit();
    await until(()=>by("planEditor")?.textContent.includes("Confirm for 1"));
    out.preview=by("planEditor").textContent.includes("350") && window.requests.length===1;
    by("planEditor").requestSubmit();
    await until(()=>by("addPlanBtn"));
    report({...out,requests:window.requests});
    """,
    )
    result = probe(page, 380, tmp_path, height=540)
    assert all(result["fits"]) and len(result["fits"]) == 8
    assert all(
        result[k] for k in ("warn", "tracker", "duplicate", "workHidden", "preview")
    )
    assert result["preset"] == ["ChatGPT Pro 500", "codex", "500"]
    assert result["schedule"] == ["Codex Pro 200", TODAY.isoformat()]
    preview, save = result["requests"]
    assert (
        preview["preview"] and save["confirmed"] and save["preview_token"] == "checked"
    )
    assert (
        preview["targets"] == save["targets"] == [{"plan_id": 2, "expected_version": 1}]
    )
