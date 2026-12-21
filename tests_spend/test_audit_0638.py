"""Regression cover for the 0.6.38 bug round: readers, hub sync and account totals."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from spend_app import aggregate, sync, sync_backoff
from spend_app.adapters import claude_local, codex_local, file_cache
from spend_app.adapters.common import UsageRow, persist_rows
from spend_app.db import connect, initialize, upsert_quota
from spend_app.hud_data import recorded_usage, week_card
from spend_app.native_desktop import DemoClient
from spend_app.plan_service import create_plan
from spend_app.plans_value_store import load_unpriced_usage_events
from spend_app.pricing import PricingEngine
from spend_app.wealthfront_window import DesktopBridge
from tests_spend.test_api import make_settings

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 20, 18, tzinfo=UTC)


@pytest.fixture(scope="module")
def pricing() -> PricingEngine:
    return PricingEngine.load(ROOT / "pricing")


@pytest.fixture(autouse=True)
def fresh_state():
    aggregate.reset_memo()
    sync_backoff.reset_spoke_sync_backoff()
    file_cache._MALFORMED.clear()


def usage(raw_id: str, **changes) -> UsageRow:
    base = UsageRow(
        source="codex_local", tool_key="codex", model_key="gpt-5.3-codex", occurred_at=NOW - timedelta(hours=2),
        session_id="s", project="p", input_tokens=100_000, cached_input_tokens=0, cache_write_tokens=0,
        cache_write_1h_tokens=0, output_tokens=10_000, reasoning_tokens=0, cost_usd=None, raw_id=raw_id,
    )
    return replace(base, **changes)


def store(database: Path, pricing, *rows: UsageRow, source: str = "codex_local") -> dict:
    return persist_rows(database_path=database, pricing=pricing, source=source, usage_rows=rows)


def ids(database: Path, table: str = "usage_events") -> list[str]:
    with connect(database) as connection:
        return [row[0] for row in connection.execute(f"SELECT raw_id FROM {table} ORDER BY raw_id")]


# -- hub sync ----------------------------------------------------------------------------


@pytest.mark.parametrize("odd", [{"model_key": "C:/models/" + "x" * 130}, {"project": "p" * 300}, {"model_key": " "}])
def test_one_unusual_row_does_not_stop_the_sync(tmp_path, pricing, odd) -> None:
    spoke, hub = tmp_path / "spoke.db", tmp_path / "hub.db"
    initialize(spoke)
    initialize(hub)
    store(spoke, pricing, usage("odd", **odd), usage("good"))
    payload, _cursor = sync.export_sync_batch(spoke, pricing=pricing)
    assert all("id" not in row for row in payload["usageEvents"] + payload["unpricedEvents"])
    sync.apply_sync_push(hub, pricing, machine_id="m1", body=json.loads(json.dumps(payload)))
    assert sorted(ids(hub) + ids(hub, "unpriced_usage_events")) == ["m:m1:good", "m:m1:odd"]


def test_a_row_no_hub_accepts_is_skipped_and_the_rest_arrives(tmp_path, pricing) -> None:
    spoke, hub = tmp_path / "spoke.db", tmp_path / "hub.db"
    initialize(spoke)
    initialize(hub)
    store(spoke, pricing, usage("huge"), usage("good"))
    with connect(spoke) as connection:  # stored by a release that had no limit
        connection.execute("UPDATE usage_events SET input_tokens=? WHERE raw_id='huge'", (10**13,))
    payload, _cursor = sync.export_sync_batch(spoke, pricing=pricing)
    sync.apply_sync_push(hub, pricing, machine_id="m1", body=json.loads(json.dumps(payload)))
    assert ids(hub) == ["m:m1:good"]


def test_dashboard_reads_do_not_cancel_every_push_wait(tmp_path) -> None:
    args = (tmp_path / "x.db", "https://hub.example", "print")
    sync_backoff.record_spoke_sync_failure(*args, "hub_unreachable", now=NOW)
    assert sync_backoff.clear_hub_unreachable_backoff(*args[:2]) is True  # the hub is back: try at once
    assert not sync_backoff.should_skip_spoke_sync(*args, now=NOW)
    status = sync_backoff.record_spoke_sync_failure(*args, "hub_unreachable", now=NOW)
    assert status["consecutiveFailures"] == 2
    assert sync_backoff.clear_hub_unreachable_backoff(*args[:2]) is False  # reads work, pushes do not
    assert sync_backoff.should_skip_spoke_sync(*args, now=NOW)
    sync_backoff.record_spoke_sync_success(*args)
    sync_backoff.record_spoke_sync_failure(*args, "hub_unreachable", now=NOW)
    assert sync_backoff.clear_hub_unreachable_backoff(*args[:2]) is True


# -- log readers -------------------------------------------------------------------------


def line(kind: str, payload: dict, at: str) -> str:
    return json.dumps({"type": kind, "timestamp": at, "payload": payload}) + "\n"


def tokens(count: int) -> dict:
    return {"input_tokens": 100 * count, "cached_input_tokens": 0, "output_tokens": 20 * count, "total_tokens": 120 * count}


def counter(total: int, last: int, at: str) -> str:
    info = {"last_token_usage": tokens(last), "total_token_usage": tokens(total)}
    return line("event_msg", {"type": "token_count", "info": info}, at)


HEAD = (line("session_meta", {"id": "s", "originator": "codex_cli_rs"}, "2026-12-08T10:00:00Z")
        + line("turn_context", {"model": "gpt-5.3-codex", "turn_id": "a"}, "2026-12-08T10:00:01Z"))


def codex_total(tmp_path: Path, pricing, text: str) -> int:
    (tmp_path / "rollout-s.jsonl").write_text(text, encoding="utf-8")
    result = codex_local.ingest(database_path=tmp_path / "x.db", pricing=pricing, session_glob=str(tmp_path / "*.jsonl"))
    assert not result["issues"]
    with connect(tmp_path / "x.db") as connection:
        return connection.execute("SELECT SUM(input_tokens + output_tokens) FROM usage_events").fetchone()[0] // 120


@pytest.mark.parametrize("first", [60, 101, 130])
def test_a_restarted_codex_counter_keeps_its_first_request(tmp_path, pricing, first) -> None:
    text = (HEAD + counter(100, 100, "2026-12-08T10:01:00Z") + counter(first, first, "2026-12-08T10:02:00Z")
            + counter(first + 10, 10, "2026-12-08T10:03:00Z"))
    assert codex_total(tmp_path, pricing, text) == 110 + first


def test_codex_usage_is_kept_after_the_clock_steps_back(tmp_path, pricing) -> None:
    text = (HEAD + counter(1, 1, "2026-12-08T11:30:00Z") + counter(2, 1, "2026-12-08T10:03:00Z")
            + counter(2, 1, "2026-12-08T10:03:30Z") + counter(3, 1, "2026-12-08T10:04:00Z"))
    assert codex_total(tmp_path, pricing, text) == 3


def claude_line(name: str, **usage_changes) -> str:
    message = {"id": f"msg_{name}", "role": "assistant", "model": "claude-opus-5-5", "stop_reason": "end_turn",
               "usage": {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 0,
                         "cache_creation_input_tokens": 0, **usage_changes}}
    return json.dumps({"type": "assistant", "sessionId": name, "requestId": f"req_{name}", "uuid": f"u_{name}",
                       "timestamp": "2026-12-08T10:00:00Z", "cwd": "C:\\work\\p", "message": message}) + "\n"


def read_claude(tmp_path: Path, pricing) -> dict:
    return claude_local.ingest(database_path=tmp_path / "x.db", pricing=pricing, session_glob=str(tmp_path / "*.jsonl"))


@pytest.mark.parametrize("bad", [claude_line("bad", input_tokens=10**30), claude_line("bad").replace("opus-5-5", "\\ud800")])
def test_a_malformed_record_does_not_stop_the_other_sessions(tmp_path, pricing, bad) -> None:
    (tmp_path / "bad.jsonl").write_text(bad, encoding="utf-8")
    (tmp_path / "good.jsonl").write_text(claude_line("good"), encoding="utf-8")
    assert read_claude(tmp_path, pricing)["status"] in {"success", "partial"}
    with connect(tmp_path / "x.db") as connection:
        assert connection.execute("SELECT COUNT(*) FROM usage_events WHERE session_id='good'").fetchone()[0] == 1


def test_a_file_the_reader_cannot_parse_is_skipped_until_it_changes(tmp_path, pricing, monkeypatch) -> None:
    (tmp_path / "bad.jsonl").write_text(claude_line("bad"), encoding="utf-8")
    (tmp_path / "good.jsonl").write_text(claude_line("good"), encoding="utf-8")
    parse, tried = claude_local._parse_for_ingest, []

    def fragile(path, *args, **kwargs):
        if path.name == "bad.jsonl" and "fixed" not in path.read_text(encoding="utf-8"):
            tried.append(path)
            raise TypeError("unhashable type: 'dict'")
        return parse(path, *args, **kwargs)

    monkeypatch.setattr(claude_local, "_parse_for_ingest", fragile)
    for _ in range(2):
        result = read_claude(tmp_path, pricing)
        assert result["issues"] == ["claude_file_malformed"]
    assert len(tried) == 1
    (tmp_path / "bad.jsonl").write_text(claude_line("bad") + claude_line("fixed"), encoding="utf-8")
    assert read_claude(tmp_path, pricing)["issues"] == []
    assert len(ids(tmp_path / "x.db")) == 3


# -- account totals ----------------------------------------------------------------------


def quota(connection, limit: str, pct: float, *, source: str = "claude_oauth", polled: datetime = NOW) -> None:
    upsert_quota(connection, provider_key="claude-code", limit_key=limit, label=limit, unit="pct", source=source,
                 polled_at=polled.isoformat().replace("+00:00", "Z"), used=None, allowance=None, pct=pct,
                 resets_at=(NOW + timedelta(days=2)).isoformat().replace("+00:00", "Z"), is_payg=False)


def waste(database: Path, pricing) -> list[str]:
    summary = aggregate.aggregate_summary(
        database_path=database, pricing=pricing, window_key="1w", tool="all", timezone="UTC", cache_threshold=0.0, now=NOW
    )
    return [item["key"] for item in summary["waste"]["items"]]


@pytest.fixture
def claude_plan(tmp_path):
    database = tmp_path / "x.db"
    initialize(database)
    with connect(database) as connection:
        create_plan(connection, {"name": "Claude Max", "tool_key": "claude-code", "amount_usd": "20",
                                 "cadence": "monthly", "start_date": "2026-12-01", "end_date": None})
    return database


@pytest.mark.parametrize(("weekly", "idle"), [(85, False), (0, True)])
def test_a_plan_is_idle_only_when_every_window_is(claude_plan, pricing, weekly, idle) -> None:
    store(claude_plan, pricing, usage("c", source="claude_local", tool_key="claude-code", model_key="claude-opus-5-5",
                                      input_tokens=10_000_000), source="claude_local")
    with connect(claude_plan) as connection:
        quota(connection, "session", 0)
        quota(connection, "weekly", weekly)
    assert ("idle_plan" in waste(claude_plan, pricing)) is idle


@pytest.mark.parametrize(("tool", "under"), [("claude-code-work", False), ("codex", True)])
def test_a_plan_used_in_a_second_profile_is_not_underused(claude_plan, pricing, tool, under) -> None:
    store(claude_plan, pricing, usage("c", source="claude_local", tool_key=tool, model_key="claude-opus-5-5",
                                      input_tokens=10_000_000), source="claude_local")
    with connect(claude_plan) as connection:
        quota(connection, "weekly", 50)
    assert ("plan_underuse" in waste(claude_plan, pricing)) is under


def test_a_reading_confirmed_in_place_is_seen(claude_plan) -> None:
    with connect(claude_plan) as connection:
        quota(connection, "weekly", 40, source="sync:a", polled=NOW - timedelta(hours=1))
        quota(connection, "monthly", 40, source="sync:b")  # the newest row overall

    def polled() -> str:
        with connect(claude_plan) as connection:
            return next(row["polled_at"] for row in aggregate._load_quota_rows(connection, now=NOW)
                        if row["limit_key"] == "weekly")

    before = polled()
    with connect(claude_plan) as connection:
        connection.execute("UPDATE quotas SET polled_at='2026-12-20T17:30:00Z' WHERE limit_key='weekly'")
    assert polled() == "2026-12-20T17:30:00Z" != before


@pytest.mark.parametrize("scope", [None, "org-1"])
def test_organization_usage_stays_out_of_the_hud_and_the_share_card(tmp_path, pricing, scope) -> None:
    settings = replace(make_settings(tmp_path / "x.db"), timezone="UTC")
    initialize(settings.database_path)
    mine = usage("mine", source="claude_local", tool_key="claude-code", model_key="claude-opus-5-5")
    yesterday = NOW - timedelta(days=1)
    store(settings.database_path, pricing, mine, replace(mine, raw_id="mine-1", occurred_at=yesterday), source="claude_local")

    def figures():
        aggregate.reset_memo()
        hud = recorded_usage(settings, pricing, now=NOW)
        card = week_card(settings, pricing, now=NOW)
        return hud["navigation"], hud["repos"], card["usd"], card["tokens"]

    expected = figures()
    assert expected[0]["todayTokens"] == 110_000
    org = replace(mine, source="anthropic_admin", input_tokens=9_000_000, admin_request_count=50, organization_scope=scope)
    store(settings.database_path, pricing, replace(org, raw_id="anthropic-usage:1"),
          replace(org, raw_id="anthropic-usage:2", occurred_at=yesterday), source="anthropic_admin")
    if scope is None:  # an unscoped row stays in the pace average, which has no event to look at
        assert figures()[0]["todayUsd"] == expected[0]["todayUsd"]
        assert figures()[1:] == expected[1:]
    else:
        assert figures() == expected


def test_plans_and_value_counts_a_record_in_both_tables_once(tmp_path, pricing) -> None:
    database = tmp_path / "x.db"
    initialize(database)
    store(database, pricing, usage("twin"), usage("waiting", model_key="no-such-model"))
    with connect(database) as connection:
        columns = [row[1] for row in connection.execute("PRAGMA table_info(unpriced_usage_events)") if row[1] not in ("id", "raw_id")]
        names = ",".join(columns)
        connection.execute(f"INSERT INTO unpriced_usage_events({names}, raw_id) "
                           f"SELECT {names}, 'twin' FROM unpriced_usage_events WHERE raw_id='waiting'")
        rows = load_unpriced_usage_events(connection, NOW - timedelta(days=1), NOW)
    assert [row["raw_id"] for row in rows] == ["waiting"]


def test_the_waste_figures_still_name_real_money(claude_plan, pricing) -> None:
    with connect(claude_plan) as connection:
        quota(connection, "weekly", 0)
    summary = aggregate.aggregate_summary(database_path=claude_plan, pricing=pricing, window_key="1w", tool="all",
                                          timezone="UTC", cache_threshold=0.0, now=NOW)
    assert Decimal(str(summary["waste"]["perDay"])) == Decimal("0.67")


# -- desktop window ----------------------------------------------------------------------


def test_a_closed_plan_suggestion_stays_closed_after_a_restart(tmp_path) -> None:
    prefs = tmp_path / "prefs.json"
    first = DesktopBridge(DemoClient(), preferences=prefs, demo=True)
    assert first.save_dismissed_plans([" codex ", "codex", "", 7, "claude-code"])["ok"] is True

    again = DesktopBridge(DemoClient(), preferences=prefs, demo=True)

    assert again.get_initial_state()["dismissedPlans"] == ["codex", "claude-code"]
