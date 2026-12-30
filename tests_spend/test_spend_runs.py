"""Run history and projects behind Spend: what is counted, what stays unknown, who may read it."""

from __future__ import annotations

import csv
import sys
import io
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from spend_app import aggregate, organization
from spend_app.api import create_app
from spend_app.db import (
    UnpricedUsageEvent,
    UsageEvent,
    connect,
    initialize,
    upsert_unpriced_event,
    upsert_usage_event,
)
from spend_app.native_desktop import DemoClient, demo_report, demo_runs
from spend_app.native_usage import usage_report
from spend_app.pricing import PricingEngine
from spend_app.spend_changes import changes_report
from spend_app.spend_runs import parse_bounds, runs_csv, runs_report
from spend_app.wealthfront_window import DesktopBridge
from tests_spend.local_client_fixture import local_client
from tests_spend.test_api import make_settings

ROOT = Path(__file__).resolve().parents[1]
PRICING = PricingEngine.load(ROOT / "pricing")
NOW = datetime(2026, 12, 7, 18, 30, tzinfo=UTC)
SCOPE = organization.organization_scope("openai_admin", "org-Northwind")
BUCKET = organization.scoped_raw_id("openai-usage:" + "2" * 64, SCOPE)


def record(connection, raw_id, hours, *, session="a", project="shop", tool="codex", model="gpt-5.6-sol",
           source="codex_local", tokens=(1000, 200, 50, 100), scope=None):
    at = (NOW - timedelta(hours=hours)).isoformat()
    fresh, cached, writes, output = tokens
    upsert_usage_event(connection, UsageEvent(
        source=source, tool_key=tool, model_key=model, occurred_at=at, session_id=session, project=project,
        input_tokens=fresh + cached, cached_input_tokens=cached, cache_write_tokens=writes, cache_write_1h_tokens=0,
        output_tokens=output, reasoning_tokens=0, cost_usd=None, computed_cost_usd=0.0, raw_id=raw_id,
        ingested_at=at, is_exact=True, organization_scope=scope,
    ))


def unpriced(connection, raw_id, hours, *, session, project="shop", source="codex_local", scope=None):
    at = (NOW - timedelta(hours=hours)).isoformat()
    upsert_unpriced_event(connection, UnpricedUsageEvent(
        source=source, tool_key="codex", model_key="mystery-model", occurred_at=at, session_id=session,
        project=project, input_tokens=70, cached_input_tokens=0, cache_write_tokens=0, cache_write_1h_tokens=0,
        output_tokens=7, reasoning_tokens=0, unclassified_tokens=0, cost_usd=None, raw_id=raw_id, ingested_at=at,
        telemetry_complete=True, organization_scope=scope,
    ))


@pytest.fixture
def settings(tmp_path):
    made = make_settings(tmp_path / "runs.db")
    initialize(made.database_path)
    return made


def report(settings, **query):
    return runs_report(settings, PRICING, now=NOW, **{"period": "week", **query})


def test_runs_and_projects_add_up_to_the_spend_report(settings):
    with connect(settings.database_path) as connection:
        record(connection, "1", 30, session="a")
        record(connection, "2", 29.5, session="a", model="gpt-6.2-sol", tokens=(9000, 0, 0, 400))
        record(connection, "3", 3, session="b", project="docs")
        record(connection, "4", 2, session=None, project=None)
        connection.commit()
    got = report(settings)
    spend = usage_report(settings, PRICING, now=NOW, period="week")["total"]

    assert (got["total"]["tokens"], got["total"]["complete"]) == (spend["tokens"], True)
    assert got["total"]["valueUsd"] == pytest.approx(spend["valueUsd"])
    assert sum(p["valueUsd"] for p in got["projects"]) == pytest.approx(spend["valueUsd"])
    assert {p["project"]: p["runs"] for p in got["projects"]} == {"shop": 1, "docs": 1, None: 0}
    # Newest first. A run that switched model is named after the one that did most of the work.
    assert got["runCount"] == 2
    assert [(r["id"], r["model"], r["otherModels"]) for r in got["runs"]] == [
        ("b", "gpt-5.6-sol", 0), ("a", "gpt-6.2-sol", 1),
    ]
    assert got["runs"][1]["startedAt"] < got["runs"][1]["endedAt"]
    assert {m["key"]: m["runs"] for m in got["models"]} == {"gpt-5.6-sol": 2, "gpt-6.2-sol": 1}
    # A session that switched models is one run of its tool.
    assert got["tools"] == [{"key": "codex", "runs": 2}]


def test_usage_without_a_price_stays_unknown(settings):
    with connect(settings.database_path) as connection:
        record(connection, "1", 3, session="part")
        unpriced(connection, "2", 2.5, session="part")
        unpriced(connection, "3", 1, session="none", project="lab")
        connection.commit()
    got = report(settings)
    runs = {r["id"]: r for r in got["runs"]}

    assert (runs["none"]["valueUsd"], runs["none"]["complete"]) == (None, False)
    assert runs["part"]["valueUsd"] > 0 and runs["part"]["complete"] is False
    assert next(p for p in got["projects"] if p["project"] == "lab")["valueUsd"] is None
    assert got["total"]["complete"] is False


def test_filters_and_a_chart_interval(settings):
    with connect(settings.database_path) as connection:
        record(connection, "1", 5, session="a")
        record(connection, "2", 2, session="b", project=None)
        record(connection, "3", 1, session="c", tool="claude-code", source="claude_local", model="claude-sonnet-5")
        connection.commit()

    def ids(**query):
        return [r["id"] for r in report(settings, **query)["runs"]]

    assert ids(tool="claude-code") == ["c"]
    assert ids(model="gpt-5.6-sol") == ["b", "a"]
    assert ids(project="") == ["b"]
    assert ids(project="shop") == ["c", "a"]
    assert ids(start=NOW - timedelta(hours=3), end=NOW - timedelta(hours=1.5)) == ["b"]
    # An interval can only narrow the period, never reach behind it.
    assert ids(period="today", start=NOW - timedelta(days=30)) == ids()
    assert ids(start=NOW + timedelta(hours=1), end=NOW + timedelta(hours=2)) == []
    limited = report(settings, limit=1)
    assert (len(limited["runs"]), limited["runCount"]) == (1, 3)


def test_organization_usage_is_nobodys_run(settings):
    with connect(settings.database_path) as connection:
        record(connection, "1", 2, session="a")
        record(connection, "2", 2, session="org", source="openai_admin", tool="codex-api")
        connection.commit()
    got = report(settings)
    assert [r["id"] for r in got["runs"]] == ["a"]
    assert got["total"]["tokens"] == got["runs"][0]["tokens"]


@pytest.mark.parametrize("machine, presence", [("all", True), ("local", True), ("desk", None)])
def test_billing_copies_do_not_reload_settled_personal_history(settings, monkeypatch, machine, presence):
    with connect(settings.database_path) as db:
        record(db, BUCKET, 80, source="openai_admin", scope=SCOPE)
        unpriced(db, "m:desk:" + BUCKET, 42, source="openai_admin", scope=SCOPE, session=None)
        for prefix in ("", "m:desk:"):
            record(db, prefix + "before", 192, session=prefix + "a")
            record(db, prefix + "after", 3, session=prefix + "a")
            unpriced(db, prefix + "unknown", 4, session=prefix + "b")

    def reports(at):
        return [fn(settings, PRICING, now=at, period="week", machine=machine) for fn in (runs_report, changes_report)]

    # The week also spans a rate change, so Changes reads both periods and reprices the current one.
    later = NOW + timedelta(seconds=30)
    with monkeypatch.context() as m:
        m.setattr(aggregate, "_cached_slices", lambda *a, **kw: None)
        expected = reports(later)
    runs, changes = reports(NOW)
    assert runs["organizationUsage"] is presence
    assert runs["total"]["tokens"] == changes["current"]["tokens"] == (1427 * (2 if machine == "all" else 1))
    assert not runs["total"]["complete"]
    assert changes["change"]["split"]["rateUsd"] > 0
    original = aggregate._iter_usage_table
    decoded = []

    def counted(*args, **kwargs):
        for row in original(*args, **kwargs):
            decoded.append(row["source"])
            yield row

    monkeypatch.setattr(aggregate, "_iter_usage_table", counted)
    assert reports(later) == expected
    assert not decoded


@pytest.mark.parametrize("linked", [True, False])
def test_excluded_priced_bucket_still_shadows_a_staged_raw_id_until_deleted(settings, linked):
    with connect(settings.database_path) as db:
        if not linked:
            db.execute("DROP TRIGGER cache_staged_delete")
        record(db, BUCKET, 50, source="openai_admin", scope=SCOPE)
        unpriced(db, "old", 4, session="old")
        # Older databases could retain both copies in different hours.
        db.execute("UPDATE unpriced_usage_events SET raw_id=?", (BUCKET,))
    assert report(settings)["total"]["tokens"] == 0
    with connect(settings.database_path) as db:
        db.execute("DELETE FROM usage_events WHERE raw_id=?", (BUCKET,))
    got = report(settings)
    assert got["organizationUsage"] is False
    assert got["total"]["tokens"] == 77
    assert got["total"]["valueUsd"] is None


def test_cursor_still_reconciles_across_hours_and_tables_with_billing_present(settings):
    with connect(settings.database_path) as db:
        record(db, BUCKET, 72, source="openai_admin", scope=SCOPE)
        record(db, "cursor-admin:shared", 48, source="cursor_admin", tool="cursor")
        unpriced(db, "m:desk:cursor-csv:shared", 2, source="cursor_csv", session="m:desk:other")
        db.execute("UPDATE unpriced_usage_events SET tool_key='cursor', cost_usd=3")
    assert report(settings, machine="local")["total"]["tokens"] == 1350
    assert report(settings)["total"]["tokens"] == 77
    got = changes_report(settings, PRICING, now=NOW, period="week")
    assert got["current"] == {"events": 1, "tokens": 77, "valueUsd": 3, "complete": True}


@pytest.mark.parametrize("scoped", [True, False])
def test_restore_over_the_same_file_with_matching_hour_revisions(settings, scoped):
    other = make_settings(settings.database_path.with_name("restored.db"))
    initialize(other.database_path)
    for store, fresh in ((settings, 111), (other, 222)):
        with connect(store.database_path) as db:
            if scoped:
                record(db, BUCKET, 60, source="openai_admin", scope=SCOPE)
            record(db, "before", 192)
            record(db, "personal", 4, tokens=(fresh, 0, 0, 0))

    def reports(store, at):
        return [fn(store, PRICING, now=at, period="week") for fn in (runs_report, changes_report)]

    before = reports(settings, NOW)
    expected = reports(other, NOW)
    assert before[0]["total"]["tokens"] == 111 and expected[0]["total"]["tokens"] == 222
    assert before[1]["change"]["split"]["rateUsd"] != expected[1]["change"]["split"]["rateUsd"]
    with connect(other.database_path) as source, connect(settings.database_path) as destination:
        source.backup(destination)
        assert reports(settings, NOW) == expected
    later = NOW + timedelta(seconds=30)
    assert reports(settings, later) == reports(other, later)


@pytest.mark.parametrize("table", ["usage_events", "unpriced_usage_events"])
@pytest.mark.parametrize("fault", ["inert", "raw-id-only"])
def test_a_damaged_revision_trigger_cannot_hide_personal_corrections(settings, table, fault):
    with connect(settings.database_path) as db:
        if table == "usage_events":
            record(db, "personal", 4)
        else:
            unpriced(db, "personal", 4, session="a")
        name = f"cache_{table}_update"
        if fault == "raw-id-only":
            record(db, BUCKET, 6, source="openai_admin", scope=SCOPE)
            original = db.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name=?", (name,)).fetchone()[0]
            damaged = original.replace("AFTER UPDATE ON ", "AFTER UPDATE OF raw_id ON ", 1)
            assert damaged != original
        else:
            damaged = f"CREATE TRIGGER {name} AFTER UPDATE ON {table} BEGIN SELECT 1; END"
        db.execute(f"DROP TRIGGER {name}")
        db.execute(damaged)

    def totals():
        return (report(settings, period="today")["total"]["tokens"],
                changes_report(settings, PRICING, now=NOW)["current"]["tokens"])

    before = totals()
    with connect(settings.database_path) as db:
        db.execute(f"UPDATE {table} SET output_tokens=output_tokens+23 WHERE raw_id='personal'")
    assert totals() == tuple(n + 23 for n in before)


def test_many_projects_are_cut_to_a_list_and_a_remainder(settings):
    with connect(settings.database_path) as connection:
        for number in range(45):
            record(connection, str(number), 2, session=str(number), project=f"p{number}")
        connection.commit()
    got = report(settings)
    assert (len(got["projects"]), got["otherProjects"]["count"]) == (40, 5)
    shown = sum(p["tokens"] for p in got["projects"])
    assert shown + got["otherProjects"]["tokens"] == got["total"]["tokens"]


def test_the_endpoint_reads_and_refuses_a_bad_range(settings):
    client = local_client(create_app(settings, enable_scheduler=False), settings.database_path)
    assert client.get("/api/spend/runs", params={"period": "week"}).json()["runs"] == []
    assert client.get("/api/spend/runs", params={"start": "yesterday"}).status_code == 422
    backwards = {"start": "2026-12-07T02:00:00Z", "end": "2026-12-07T01:00:00Z"}
    assert client.get("/api/spend/runs", params=backwards).status_code == 422
    assert client.get("/api/spend/runs", params={"period": "decade"}).status_code == 422
    assert parse_bounds(None, None) == (None, None)


def test_a_saved_file_cannot_run_a_formula():
    text = runs_csv([{"project": "=HYPERLINK(1)", "toolName": "Codex, work", "valueUsd": None, "complete": False}])
    header, row = csv.reader(io.StringIO(text))
    cells = dict(zip(header, row))
    assert cells["Project"] == "'=HYPERLINK(1)"
    assert cells["Tool"] == "Codex, work"
    assert (cells["Value at API list prices (USD)"], cells["All usage priced"]) == ("", "no")


class _Window:
    def __init__(self, answer):
        self.answer = answer

    def create_file_dialog(self, *_args, **_kwargs):
        return self.answer


def test_saving_runs_writes_the_chosen_file_or_nothing(tmp_path, monkeypatch):
    # pywebview is only installed on Windows.
    webview = SimpleNamespace(FileDialog=SimpleNamespace(SAVE=30))
    monkeypatch.setitem(sys.modules, "webview", webview)
    bridge = DesktopBridge(DemoClient(), demo=True, preferences=tmp_path / "prefs.json")
    assert bridge.save_runs({})["ok"] is False
    bridge._window = _Window(None)
    assert bridge.save_runs({"period": "today"}) == {"ok": False, "cancelled": True}
    target = tmp_path / "runs.csv"
    bridge._window = _Window((str(target),))
    saved = bridge.save_runs({"period": "today", "tool": "codex"})
    assert saved["ok"] is True
    lines = target.read_text("utf-8-sig").splitlines()
    assert len(lines) == saved["saved"] + 1 == saved["total"] + 1
    assert not bridge._ui_busy


@pytest.mark.parametrize("read", ["fetch_runs", "fetch_plans"])
def test_an_answer_for_another_account_is_refused(tmp_path, monkeypatch, read):
    bridge = DesktopBridge(DemoClient(), demo=True, preferences=tmp_path / "prefs.json")
    mine, theirs = ("spoke", "https://hub.example.test", 1), ("spoke", "https://hub.example.test", 2)
    for after, ok in ((mine, True), (theirs, False)):
        scopes = iter((mine, after))
        monkeypatch.setattr(bridge, "_quota_session_scope", lambda scopes=scopes: next(scopes))
        answer = getattr(bridge, read)()
        assert answer["ok"] is ok and ("report" in answer) is ok


def test_the_sample_runs_match_the_sample_report():
    for period in ("today", "week", "month"):
        runs, spend = demo_runs(period), demo_report(period)["total"]
        assert runs["total"]["tokens"] == spend["tokens"]
        assert runs["total"]["valueUsd"] == pytest.approx(spend["valueUsd"])


def test_the_primary_tool_is_remembered(tmp_path):
    prefs = tmp_path / "prefs.json"
    bridge = DesktopBridge(DemoClient(), demo=True, preferences=prefs)
    assert bridge.get_initial_state()["primaryTool"] == ""
    assert bridge.save_primary_tool(" codex ") == {"ok": True, "primaryTool": "codex"}
    assert DesktopBridge(DemoClient(), demo=True, preferences=prefs).get_initial_state()["primaryTool"] == "codex"
    assert bridge.save_primary_tool(None)["primaryTool"] == ""
