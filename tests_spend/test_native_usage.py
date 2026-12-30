"""Synthetic backend regressions for the native usage surface."""

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spend_app import aggregate, native_usage
from spend_app.api import create_app
from spend_app.db import (
    UnpricedUsageEvent,
    UsageEvent,
    connect,
    initialize,
    upsert_unpriced_event,
    upsert_usage_event,
)
from spend_app.native_usage import period_start, usage_report
from spend_app.pricing import PricingEngine
from tests_spend.local_client_fixture import local_client
from tests_spend.test_api import make_settings

ROOT = Path(__file__).resolve().parents[1]
PRICING = PricingEngine.load(ROOT / "pricing")


def _stamp(moment):
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _priced(
    connection,
    *,
    raw_id,
    occurred_at,
    tool="codex",
    model="gpt-5.6-sol",
    source="codex_local",
    input_tokens=1000,
    cached=200,
    writes=50,
    write_1h=0,
    output=100,
    reasoning=30,
    reported_cost=999.0,
):
    upsert_usage_event(
        connection,
        UsageEvent(
            source=source,
            tool_key=tool,
            model_key=model,
            occurred_at=_stamp(occurred_at),
            session_id=None,
            project=None,
            input_tokens=input_tokens,
            cached_input_tokens=cached,
            cache_write_tokens=writes,
            cache_write_1h_tokens=write_1h,
            output_tokens=output,
            reasoning_tokens=reasoning,
            cost_usd=reported_cost,
            computed_cost_usd=reported_cost,
            raw_id=raw_id,
            ingested_at=_stamp(occurred_at),
            is_exact=True,
        ),
    )


def _unpriced(
    connection,
    *,
    raw_id,
    occurred_at,
    telemetry_complete=False,
    tokens=77,
    model="unknown-model",
):
    upsert_unpriced_event(
        connection,
        UnpricedUsageEvent(
            source="synthetic",
            tool_key="codex",
            model_key=model,
            occurred_at=_stamp(occurred_at),
            session_id=None,
            project=None,
            input_tokens=tokens,
            cached_input_tokens=0,
            cache_write_tokens=0,
            cache_write_1h_tokens=0,
            output_tokens=0,
            reasoning_tokens=0,
            unclassified_tokens=0,
            telemetry_complete=telemetry_complete,
            cost_usd=500.0,
            raw_id=raw_id,
            ingested_at=_stamp(occurred_at),
        ),
    )


def test_report_counts_token_classes_and_does_not_sum_reported_cost_or_plans(tmp_path):
    settings = make_settings(tmp_path / "usage.db")
    initialize(settings.database_path)
    now = datetime(2026, 11, 13, 15, tzinfo=UTC)
    occurred = now - timedelta(minutes=1)
    with connect(settings.database_path) as connection:
        _priced(connection, raw_id="local", occurred_at=occurred)
        _priced(
            connection,
            raw_id="org",
            occurred_at=occurred,
            source="openai_admin",
            tool="codex",
            model="gpt-5.6-sol",
            input_tokens=500,
            cached=100,
            writes=0,
            output=20,
            reasoning=7,
        )
        # Persist a large subscription separately; reference usage value must
        # remain a token-price calculation and never include plan cost.
        from spend_app.plan_service import apply_mutation

        apply_mutation(
            connection,
            {
                "operation": "add",
                "request_id": "native-plan-1",
                "values": {
                    "name": "Synthetic",
                    "tool_key": "codex",
                    "amount_usd": "9999",
                    "cadence": "monthly",
                    "start_date": "2026-11-01",
                    "end_date": None,
                },
            },
            now.date(),
        )

    report = usage_report(settings, PRICING, now=now, period="all")
    tracked = report["total"]
    org = report["organizationTotal"]
    local_expected = PRICING.compute(
        model_key="gpt-5.6-sol",
        occurred_at=occurred,
        input_tokens=1000,
        cached_input_tokens=200,
        cache_write_tokens=50,
        output_tokens=100,
    )
    org_expected = PRICING.compute(
        model_key="gpt-5.6-sol",
        occurred_at=occurred,
        input_tokens=500,
        cached_input_tokens=100,
        cache_write_tokens=0,
        output_tokens=20,
    )
    assert tracked["input"] == 800
    assert tracked["cached"] == 200
    assert tracked["writes"] == 50
    assert tracked["output"] == 100
    assert tracked["reasoning"] == 30
    assert tracked["reasoningComplete"] is True
    assert Decimal(str(tracked["valueUsd"])) == local_expected
    assert org["input"] == 400 and org["output"] == 20 and org["reasoning"] == 7
    assert org["reasoningComplete"] is True
    assert Decimal(str(org["valueUsd"])) == org_expected
    assert tracked["valueUsd"] < 9999
    assert len(report["tools"]) == 2
    assert {item["organization"] for item in report["tools"]} == {False, True}


@pytest.mark.parametrize("hour", [5, 18])
def test_ranges_share_live_hour_across_clock_ticks_until_a_correction(tmp_path, monkeypatch, hour):
    settings = make_settings(tmp_path / "slot.db")
    initialize(settings.database_path)
    now = datetime(2026, 12, 15, hour, 25, tzinfo=UTC)
    with connect(settings.database_path) as connection:
        _priced(connection, raw_id="live", occurred_at=now - timedelta(minutes=2))

    calls = []
    original = native_usage._native_slice

    def counted(connection, start, end, *args):
        if start == now.replace(minute=0):
            calls.append(end)
        return original(connection, start, end, *args)

    monkeypatch.setattr(native_usage, "_native_slice", counted)
    for period in ("today", "week", "month", "all"):
        assert usage_report(settings, PRICING, now=now, period=period)["total"]["output"] == 100
    assert calls == [now]
    with connect(settings.database_path) as connection:
        connection.execute("UPDATE usage_events SET output_tokens=output_tokens+1")
    assert usage_report(settings, PRICING, now=now, period="month")["total"]["output"] == 101
    for seconds in (15, 65, 182):
        later = now + timedelta(seconds=seconds)
        report = usage_report(settings, PRICING, now=later)
        assert report["total"]["output"] == 101
        assert report["to"] == report["generatedAt"] == _stamp(later)
    assert calls == [now, now]
    aggregate.reset_memo()
    assert usage_report(settings, PRICING, now=later) == report


def test_first_local_hour_shares_only_identical_rows_and_rebuckets_the_chart(tmp_path, monkeypatch):
    settings = replace(make_settings(tmp_path / "first.db"), timezone="Asia/Kathmandu")
    initialize(settings.database_path)
    midnight = datetime(2026, 12, 14, 18, 15, tzinfo=UTC)
    future = midnight + timedelta(minutes=19, microseconds=1)
    with connect(settings.database_path) as c:
        _priced(c, raw_id="yesterday", occurred_at=midnight - timedelta(microseconds=1))
        _unpriced(c, raw_id="incomplete", occurred_at=midnight)
        _priced(c, raw_id="today", occurred_at=midnight + timedelta(minutes=4))
        _unpriced(c, raw_id="future", occurred_at=future, telemetry_complete=True)
        _priced(c, raw_id="tie", occurred_at=future)

    reads = []
    original = native_usage._rows

    def counted(*args, **kwargs):
        for row in original(*args, **kwargs):
            reads.append(row["occurred_epoch_us"])
            yield row

    monkeypatch.setattr(native_usage, "_rows", counted)
    first = usage_report(settings, PRICING, now=midnight + timedelta(minutes=12))
    assert first["total"]["events"] == len(reads) == 2
    assert first["total"]["incompleteEvents"] == 1
    assert first["series"][0]["bucketUsd"] is None
    same = usage_report(settings, PRICING, now=future)
    assert same["total"] == first["total"] and len(reads) == 2
    assert same["series"][0]["tokens"] == first["total"]["tokens"]
    assert same["series"][0]["bucketUsdComplete"] is False
    after = future + timedelta(microseconds=1)
    changed = usage_report(settings, PRICING, now=after)
    assert changed["total"]["events"] == 4 and len(reads) == 6
    assert changed["total"]["pendingRateEvents"] == 1
    assert usage_report(settings, PRICING, now=after, period="week")["total"]["events"] == 5
    # Clock rollback, then a second partial UTC hour before any full one.
    assert usage_report(settings, PRICING, now=future - timedelta(seconds=1))["total"] == first["total"]
    later = midnight + timedelta(minutes=51)
    assert usage_report(settings, PRICING, now=later)["total"] == changed["total"]
    aggregate.reset_memo()
    monkeypatch.setattr(aggregate, "_cached_slices", lambda *a, **kw: None)
    assert usage_report(settings, PRICING, now=future) == same
    assert usage_report(settings, PRICING, now=after) == changed


def test_moving_week_cutoff_and_implicit_raw_id_conflict(tmp_path):
    settings = make_settings(tmp_path / "week.db")
    initialize(settings.database_path)
    now = datetime(2026, 12, 15, 18, 25, tzinfo=UTC)
    start = now - timedelta(days=7)
    with connect(settings.database_path) as c:
        _unpriced(c, raw_id="leaves", occurred_at=start)
        _priced(c, raw_id="first", occurred_at=start + timedelta(minutes=2))
        _priced(c, raw_id="middle", occurred_at=start + timedelta(minutes=3))
        _priced(c, raw_id="last", occurred_at=start + timedelta(minutes=4))
        _priced(c, raw_id="outside", occurred_at=start - timedelta(days=1))

    def week(offset):
        return usage_report(settings, PRICING, now=now + timedelta(microseconds=offset), period="week")

    assert week(0)["total"]["events"] == 4
    assert week(1)["total"]["events"] == 3
    # SQLite can remove a conflicting raw_id without firing its DELETE
    # trigger. Neither timestamp extreme nor the old hour revision changes.
    with connect(settings.database_path) as c:
        c.execute("PRAGMA recursive_triggers=OFF")
        c.execute("UPDATE OR REPLACE usage_events SET raw_id='middle' WHERE raw_id='outside'")
    assert week(2)["total"]["events"] == 2
    assert week(1)["total"]["events"] == 2


def test_edge_checks_staged_twins_when_a_priced_row_outside_the_range_disappears(tmp_path):
    settings = make_settings(tmp_path / "twins.db")
    initialize(settings.database_path)
    now = datetime(2026, 12, 15, 18, 25, tzinfo=UTC)
    with connect(settings.database_path) as c:
        _unpriced(c, raw_id="shadow", occurred_at=now - timedelta(seconds=4))
        _priced(c, raw_id="outside", occurred_at=now - timedelta(days=2))
        _priced(c, raw_id="other", occurred_at=now - timedelta(days=3))
    assert usage_report(settings, PRICING, now=now)["total"]["events"] == 1
    with connect(settings.database_path) as c:
        c.execute("UPDATE usage_events SET raw_id='shadow' WHERE raw_id='outside'")
    later = now + timedelta(seconds=15)
    assert usage_report(settings, PRICING, now=later)["total"]["events"] == 0
    with connect(settings.database_path) as c:
        # An implicit deletion on a rowid alias also bypasses the link trigger.
        c.execute("PRAGMA recursive_triggers=OFF")
        c.execute("UPDATE OR REPLACE usage_events SET oid=(SELECT id FROM usage_events "
                  "WHERE raw_id='shadow') WHERE raw_id='other'")
    assert usage_report(settings, PRICING, now=later + timedelta(minutes=1))["total"]["incompleteEvents"] == 1


def test_live_edge_keeps_pricing_machine_and_replaced_database_separate(tmp_path):
    from spend_app.db import backup_database

    settings = make_settings(tmp_path / "live.db")
    other = tmp_path / "other.db"
    now = datetime(2026, 12, 15, 18, 25, tzinfo=UTC)
    for path, amount in ((settings.database_path, 111), (other, 222)):
        initialize(path)
        with connect(path) as c:
            _priced(c, raw_id="m:other:event", occurred_at=now - timedelta(seconds=1), output=amount)
    assert usage_report(settings, PRICING, now=now)["total"]["output"] == 111
    assert usage_report(settings, PRICING, now=now, machine="local")["total"]["events"] == 0
    assert usage_report(settings, PricingEngine([]), now=now)["total"]["valueUsd"] is None
    # A restored file may have the same revision and timestamps at the same path.
    backup_database(other, settings.database_path)
    assert usage_report(settings, PRICING, now=now + timedelta(seconds=1))["total"]["output"] == 222
    assert usage_report(settings, PRICING, now=now)["total"]["output"] == 222


@pytest.mark.parametrize("hour", [5, 18])
def test_sqlite_backup_over_the_open_file_invalidates_reports_edges_and_history(tmp_path, hour):
    settings = make_settings(tmp_path / "current.db")
    other = tmp_path / "replacement.db"
    now = datetime(2026, 12, 15, hour, 25, tzinfo=UTC)
    for path, amount in ((settings.database_path, 111), (other, 222)):
        initialize(path)
        with connect(path) as c:
            _priced(c, raw_id="live", occurred_at=now - timedelta(seconds=1), output=amount)
            _priced(c, raw_id="settled", occurred_at=now - timedelta(hours=2), output=amount)

    def outputs(seconds):
        at = now + timedelta(seconds=seconds)
        return [usage_report(settings, PRICING, now=at, period=p)["total"]["output"] for p in ("today", "week")]

    assert outputs(0) == [111 if hour == 5 else 222, 222]
    expected = [222 if hour == 5 else 444, 444]
    # Identical file identity, hour revisions, raw IDs, timestamps and counts.
    with closing(sqlite3.connect(other)) as src, closing(sqlite3.connect(settings.database_path)) as dst:
        src.backup(dst)
        assert outputs(0) == expected
        assert outputs(15) == expected
    initialize(settings.database_path)
    assert outputs(30) == expected
    aggregate.reset_memo()
    assert outputs(30) == expected


@pytest.mark.parametrize("table", ["usage_events", "unpriced_usage_events"])
def test_missing_update_trigger_with_marker_does_not_publish_stale_rows(tmp_path, table):
    settings = make_settings(tmp_path / "missing.db")
    initialize(settings.database_path)
    now = datetime(2026, 12, 15, 18, 25, tzinfo=UTC)
    with connect(settings.database_path) as c:
        put = _priced if table == "usage_events" else _unpriced
        put(c, raw_id="live", occurred_at=now - timedelta(minutes=1))
        put(c, raw_id="history", occurred_at=now - timedelta(hours=2))
        c.execute(f"DROP TRIGGER cache_{table}_update")
        assert c.execute("SELECT 1 FROM app_meta WHERE key='cache.usage-revisions.v1'").fetchone()
    before = usage_report(settings, PRICING, now=now)
    with connect(settings.database_path) as c:
        c.execute(f"UPDATE {table} SET output_tokens=output_tokens+37")
    for seconds in (0, 15):
        after = usage_report(settings, PRICING, now=now + timedelta(seconds=seconds))
        assert after["total"]["output"] == before["total"]["output"] + 74


def test_broken_revision_tracking_preserves_chart_addition_order(tmp_path):
    settings = make_settings(tmp_path / "order.db")
    initialize(settings.database_path)
    now = datetime(2026, 12, 15, 18, 25, tzinfo=UTC)
    with connect(settings.database_path) as c:
        for minute, amount in ((1, .1), (40, .2), (41, .3)):
            _priced(c, raw_id=str(minute), occurred_at=now - timedelta(days=7) + timedelta(minutes=minute),
                    source="grok_local", tool="grok", reported_cost=amount)
    expected = usage_report(settings, PRICING, now=now, period="week")
    with connect(settings.database_path) as c:
        c.execute("DROP TRIGGER cache_staged_insert")
    assert usage_report(settings, PRICING, now=now, period="week") == expected


def test_first_hour_retains_credits_during_a_partial_upgrade(tmp_path):
    settings = make_settings(tmp_path / "partial.db")
    initialize(settings.database_path)
    now = datetime(2026, 12, 15, 5, 25, tzinfo=UTC)
    with connect(settings.database_path) as c:
        _priced(c, raw_id="q", occurred_at=now - timedelta(seconds=1), source="qoder_local", tool="qoder")
        c.execute("UPDATE usage_events SET credit_usage=?", ('[true,"1.25","1.5"]',))
        c.execute("ALTER TABLE unpriced_usage_events DROP COLUMN credit_usage")
    for seconds in (0, 15):
        total = usage_report(settings, PRICING, now=now + timedelta(seconds=seconds))["total"]
        assert (total["credits"], total["billedCredits"]) == (1.5, 1.25)


def test_edge_and_report_use_the_same_revision_during_a_write(tmp_path, monkeypatch):
    settings = make_settings(tmp_path / "concurrent.db")
    initialize(settings.database_path)
    now = datetime(2026, 12, 15, 5, 25, tzinfo=UTC)
    with connect(settings.database_path) as c:
        _priced(c, raw_id="live", occurred_at=now - timedelta(minutes=2))
    fingerprint = aggregate._range_fingerprint

    def correct_during_read(connection, *args):
        before = fingerprint(connection, *args)
        with connect(settings.database_path) as writer:
            writer.execute("UPDATE usage_events SET output_tokens=200")
        return before

    with monkeypatch.context() as patch:
        patch.setattr(aggregate, "_range_fingerprint", correct_during_read)
        assert usage_report(settings, PRICING, now=now)["total"]["output"] == 100
    assert usage_report(settings, PRICING, now=now)["total"]["output"] == 200


def test_edge_rebuilds_after_backfill_and_respects_weight_and_legacy_limits(tmp_path, monkeypatch):
    settings = make_settings(tmp_path / "bounded.db")
    initialize(settings.database_path)
    now = datetime(2026, 12, 15, 5, 25, tzinfo=UTC)
    aggregate.reset_memo()
    with connect(settings.database_path) as c:
        _priced(c, raw_id="start", occurred_at=now - timedelta(minutes=4))
        _priced(c, raw_id="end", occurred_at=now - timedelta(minutes=1))
    for i in range(15):
        assert usage_report(settings, PRICING, now=now + timedelta(seconds=i))["total"]["events"] == 2
    assert len(aggregate._MEMO["native_edge"]) == 1
    with connect(settings.database_path) as c:
        _unpriced(c, raw_id="late", occurred_at=now - timedelta(minutes=2))
    expected = usage_report(settings, PRICING, now=now)
    assert expected["total"]["events"] == 3
    aggregate.reset_memo()
    with monkeypatch.context() as patch:
        patch.setitem(aggregate._MEMO_BUDGETS, "native_edge", 1)
        assert usage_report(settings, PRICING, now=now) == expected
        assert not aggregate._MEMO.get("native_edge")
    aggregate.reset_memo()
    with connect(settings.database_path) as c:
        c.execute("DROP TRIGGER cache_staged_insert")
    assert usage_report(settings, PRICING, now=now) == expected
    assert not aggregate._MEMO.get("native_edge")


def test_cloud_minute_totals_extend_new_rows_and_repair_changed_history(tmp_path, monkeypatch):
    import json
    from spend_app.cloud.usage_snapshot import minute_snapshot

    settings = make_settings(tmp_path / "minute.db")
    initialize(settings.database_path)
    now = datetime(2026, 12, 15, 18, 25, tzinfo=UTC)
    with connect(settings.database_path) as db:
        _priced(db, raw_id="old", occurred_at=now - timedelta(days=10))
        _priced(db, raw_id="first", occurred_at=now - timedelta(minutes=4))
        _priced(db, raw_id="future", occurred_at=now + timedelta(minutes=1, seconds=30))

    ranges = []
    original = native_usage._native_slice

    def counted(connection, start, end, *args):
        ranges.append((start, end))
        return original(connection, start, end, *args)

    monkeypatch.setattr(native_usage, "_native_slice", counted)

    def reports(minutes):
        stamp = now + timedelta(minutes=minutes)
        payload = minute_snapshot(settings, PRICING, stamp)
        assert minute_snapshot(settings, PRICING, stamp + timedelta(seconds=48)) is payload
        return json.loads(payload)["usage"]

    first = reports(0)
    assert first["all"]["total"]["events"] == 2
    ranges.clear()
    with connect(settings.database_path) as db:
        _priced(db, raw_id="second", occurred_at=now + timedelta(seconds=3))
    assert reports(0) == first
    assert reports(1)["all"]["total"]["events"] == 3
    assert len(ranges) == 1 and ranges[0][0] > now - timedelta(minutes=4)
    with connect(settings.database_path) as db:
        db.execute("UPDATE usage_events SET output_tokens=450 WHERE raw_id='first'")
        _priced(db, raw_id="late", occurred_at=now - timedelta(minutes=8))
        db.execute("DELETE FROM usage_events WHERE raw_id='old'")
    latest = reports(2)
    assert latest["all"]["total"]["events"] == 4
    assert latest["today"]["total"]["output"] == 750
    # A clean rebuild must agree with the rolling result, including the chart.
    native_usage.aggregate.reset_memo()
    for period, report in latest.items():
        assert report == usage_report(settings, PRICING, now=now + timedelta(minutes=2), period=period)


def test_cloud_summaries_share_reads_and_match_independent_windows(tmp_path, monkeypatch):
    import json
    from unittest.mock import Mock

    from spend_app import aggregate, sync
    from spend_app.cloud.usage_snapshot import minute_snapshot
    from spend_app.cloud_views import WINDOWS

    monkeypatch.setattr(sync, "_default_hub_name", lambda: "Synthetic")
    settings = make_settings(tmp_path / "windows.db")
    initialize(settings.database_path)
    # The last hour of a 25-hour day. Local midnight is outside the rolling 1d window.
    now = datetime(2026, 11, 2, 4, 50, tzinfo=UTC)
    with connect(settings.database_path) as db:
        _priced(db, raw_id="early", occurred_at=now - timedelta(hours=24, minutes=30))
        _unpriced(db, raw_id="unknown", occurred_at=now - timedelta(hours=2))
        # Competing observations of one organization bucket straddle the live hour.
        scope = "a" * 64
        bucket = f"openai-usage:{'b' * 64}:org:{scope}"
        for prefix, minutes in (("", 61), ("m:desk:", 3)):
            _priced(db, raw_id=prefix + bucket, source="openai_admin",
                    occurred_at=now - timedelta(minutes=minutes), output=minutes)
        db.execute("UPDATE usage_events SET organization_scope=? WHERE source='openai_admin'", (scope,))
        db.execute("INSERT INTO subscriptions(tool_key,name,amount_usd,cadence,start_date) "
                   "VALUES('codex','Synthetic',30,'monthly','2026-11-01')")

    for machine in ("all", "desk"):
        with monkeypatch.context() as calls:
            month = Mock(wraps=aggregate._month_usage)
            heat = Mock(wraps=aggregate._heatmap_cells)
            calls.setattr(aggregate, "_month_usage", month)
            calls.setattr(aggregate, "_heatmap_cells", heat)
            actual = json.loads(minute_snapshot(settings, PRICING, now, machine))["summaries"]
            assert month.call_count == heat.call_count == 1
        expected = {
            window: aggregate.aggregate_summary(
                database_path=settings.database_path, pricing=PRICING, window_key=window, tool="all",
                timezone=settings.timezone, cache_threshold=settings.cache_hit_threshold,
                cadence_seconds=settings.local_ingest_interval_seconds, now=now, machine=machine,
                include_plan_comparison=window not in {"1d", "1w", "mtd", "all"},
            )
            for window in WINDOWS
        }
        assert json.dumps(actual) == json.dumps(expected)


def test_cloud_rechecks_live_quota_scope_between_windows(tmp_path, monkeypatch):
    import json
    from itertools import cycle

    from spend_app import codex_quota, sync
    from spend_app.cloud.usage_snapshot import minute_snapshot
    from spend_app.db import upsert_quota

    monkeypatch.setattr(sync, "_default_hub_name", lambda: "Synthetic")
    settings = make_settings(tmp_path / "scopes.db")
    initialize(settings.database_path)
    now = datetime(2026, 12, 8, 15, tzinfo=UTC)
    reset = _stamp(now + timedelta(days=1))
    with connect(settings.database_path) as db:
        upsert_quota(db, provider_key="codex", limit_key="weekly", label="Weekly", pct=21,
                     unit="percent", source="codex_local_telemetry", resets_at=reset, polled_at=_stamp(now))
        metadata = dict(poolId="codex", scope="original", pct=21, observedAt=_stamp(now),
                        polledAt=_stamp(now), resetsAt=reset)
        db.execute("INSERT INTO app_meta(key,value) VALUES(?,?)", (codex_quota.KEY, json.dumps(metadata)))
    scopes = cycle(("original", "changed"))
    monkeypatch.setattr(codex_quota, "current_scope", lambda: next(scopes))
    summaries = json.loads(minute_snapshot(settings, PRICING, now))["summaries"]
    readings = [
        row["pct"] for summary in summaries.values() for card in summary["capacity"]
        if card["providerKey"] == "codex" for row in card["rows"] if row["limitKey"] == "weekly"
    ]
    assert readings == [21, None] * 6


def test_cloud_first_hour_handles_future_and_late_rows_without_replaying_idle_minutes(tmp_path, monkeypatch):
    import json
    from spend_app.cloud.usage_snapshot import minute_snapshot

    settings = make_settings(tmp_path / "midnight.db")
    initialize(settings.database_path)
    midnight = datetime(2026, 12, 1, 5, 0, tzinfo=UTC)
    with connect(settings.database_path) as db:
        _priced(db, raw_id="yesterday", occurred_at=midnight - timedelta(seconds=1))
        _priced(db, raw_id="first", occurred_at=midnight)
        _unpriced(db, raw_id="future", occurred_at=midnight + timedelta(minutes=2))
    ranges = []
    original = native_usage._native_slice

    def counted(connection, start, end, *args):
        ranges.append((start, end))
        return original(connection, start, end, *args)

    monkeypatch.setattr(native_usage, "_native_slice", counted)

    def today(minute):
        data = minute_snapshot(settings, PRICING, midnight + timedelta(minutes=minute))
        return json.loads(data)["usage"]["today"]["total"]

    assert today(1)["events"] == 1
    ranges.clear()
    assert today(2)["events"] == 1 and not ranges
    assert today(3)["unpricedEvents"] == 1
    assert len(ranges) == 1 and ranges[0][0] > midnight
    ranges.clear()
    assert today(4)["events"] == 2 and not ranges
    with connect(settings.database_path) as db:
        _priced(db, raw_id="late", occurred_at=midnight + timedelta(seconds=10))
    assert today(5)["events"] == 3
    assert ranges == [(midnight, midnight + timedelta(minutes=5))]


def test_unpriced_incomplete_and_zero_usage_are_distinguishable(tmp_path):
    settings = make_settings(tmp_path / "quality.db")
    initialize(settings.database_path)
    now = datetime(2026, 11, 13, 15, tzinfo=UTC)
    with connect(settings.database_path) as connection:
        _priced(
            connection,
            raw_id="zero",
            occurred_at=now - timedelta(minutes=1),
            input_tokens=0,
            cached=0,
            writes=0,
            output=0,
            reasoning=0,
            reported_cost=0,
        )
        _unpriced(
            connection,
            raw_id="unpriced",
            occurred_at=now - timedelta(minutes=1),
            telemetry_complete=True,
        )
        _unpriced(
            connection,
            raw_id="incomplete",
            occurred_at=now - timedelta(minutes=1),
            telemetry_complete=False,
            tokens=5,
        )

    total = usage_report(settings, PRICING, now=now, period="all")["total"]
    assert total["events"] == 3
    assert total["pricedEvents"] == 1
    assert total["unpricedEvents"] == 2
    assert total["pendingRateEvents"] == total["incompleteEvents"] == 1
    assert total["valueUsd"] == 0
    assert total["complete"] is False
    assert total["tokens"] == 82
    assert total["telemetryComplete"] is False


def test_period_ranges_use_local_day_and_month_across_dst_and_keep_all_history(
    tmp_path,
):
    zone = "America/New_York"
    now = datetime(2026, 3, 8, 7, 30, tzinfo=UTC)  # spring-forward day
    assert period_start("today", now, zone) == datetime(2026, 3, 8, 5, tzinfo=UTC)
    assert period_start("month", now, zone) == datetime(2026, 3, 1, 5, tzinfo=UTC)
    assert period_start("all", now, zone) == datetime(1970, 1, 1, tzinfo=UTC)

    settings = make_settings(tmp_path / "history.db")
    initialize(settings.database_path)
    old = datetime(2025, 12, 1, tzinfo=UTC)
    current = datetime(2026, 3, 8, 6, tzinfo=UTC)
    with connect(settings.database_path) as connection:
        _priced(connection, raw_id="old", occurred_at=old)
        _priced(connection, raw_id="current", occurred_at=current)
    report = usage_report(settings, PRICING, now=now, period="all")
    assert report["total"]["events"] == 2
    assert report["from"] == "1970-01-01T00:00:00Z"


def test_imported_machine_rows_are_in_all_computers_report_and_corrections_invalidate(
    tmp_path,
):
    from spend_app.sync import apply_sync_push

    settings = make_settings(tmp_path / "machines.db")
    initialize(settings.database_path)
    now = datetime(2026, 11, 13, 15, tzinfo=UTC)
    body = {
        "usageEvents": [
            {
                "raw_id": "event-1",
                "source": "codex_local",
                "tool_key": "codex",
                "model_key": "gpt-5.6-sol",
                "occurred_at": "2026-11-13T14:00:00Z",
                "input_tokens": 1000,
                "cached_input_tokens": 100,
                "cache_write_tokens": 0,
                "output_tokens": 20,
                "ingested_at": "2026-11-13T14:10:00Z",
            }
        ],
        "unpricedEvents": [],
        "sessions": [],
        "quotas": [],
        "machine": {"name": "Synthetic laptop", "os": "test"},
    }
    apply_sync_push(
        settings.database_path, PRICING, machine_id="machine-test", body=body, now=now
    )
    all_report = usage_report(settings, PRICING, now=now, period="all", machine="all")
    per_machine = usage_report(
        settings, PRICING, now=now, period="all", machine="machine-test"
    )
    assert all_report["scope"] == "all-computers"
    assert all_report["total"]["events"] == 1
    assert per_machine["total"]["events"] == 1
    assert any(machine["id"] == "machine-test" for machine in all_report["machines"])

    corrected = {
        **body,
        "usageEvents": [{**body["usageEvents"][0], "model_key": "gpt-5.6-mini"}],
    }
    apply_sync_push(
        settings.database_path,
        PRICING,
        machine_id="machine-test",
        body=corrected,
        now=now,
    )
    revised = usage_report(settings, PRICING, now=now, period="all", machine="all")
    assert revised["tools"][0]["models"][0]["key"] == "gpt-5.6-mini"
    assert revised["total"]["valueUsd"] != all_report["total"]["valueUsd"]


def test_usage_api_hub_proxy_uses_owner_session_and_spoke_fallback_is_labeled(
    tmp_path, monkeypatch
):
    from spend_app import sync
    from spend_app.connection_secrets import publish_spoke_credentials

    hub_settings = make_settings(tmp_path / "hub.db")
    spoke_settings = make_settings(tmp_path / "spoke.db")
    initialize(hub_settings.database_path)
    initialize(spoke_settings.database_path)
    now = datetime.now(UTC)
    with connect(hub_settings.database_path) as connection:
        _priced(connection, raw_id="hub-local", occurred_at=now - timedelta(minutes=1))
    token = sync.register_machine(
        hub_settings.database_path, name="Spoke", os_name="test"
    )["token"]
    from spend_app.auth_model import Principal, create_session
    with connect(hub_settings.database_path) as connection:
        owner_session = create_session(connection, Principal("owner", "synthetic-owner", "owner"), "Test spoke")
    with monkeypatch.context() as hub_env:
        hub_env.setenv("BURNRATE_CENTRAL_SERVER", "1")
        hub_app = create_app(hub_settings, enable_scheduler=False)
    hub_client = TestClient(hub_app)

    def pair(_connection, state):
        state["role"] = "spoke"
        state["spokeConfig"] = {
            "hubUrl": "https://hub.invalid",
            "ownerSessionExpiresAt": owner_session["expiresAt"],
            "enabled": True,
        }
        state["account"] = {"machineId": "machine-test"}

    publish_spoke_credentials(
        spoke_settings.database_path,
        machine_token=token,
        owner_session=owner_session["sessionToken"],
        apply_state=pair,
    )
    spoke_client = local_client(
        create_app(spoke_settings, enable_scheduler=False), spoke_settings.database_path
    )

    class RecordingHub:
        def __init__(self):
            self.headers = []

        def get(self, path, *, params, headers):
            self.headers.append(headers)
            return hub_client.get(path, params=params, headers=headers)

    recording_hub = RecordingHub()
    monkeypatch.setattr(
        sync, "_HUB_TEST_CLIENTS", {"https://hub.invalid": recording_hub}
    )
    sync.clear_hub_proxy_cache()
    response = spoke_client.get(
        "/api/spend/usage", params={"period": "all", "machine": "all"}
    )
    assert response.status_code == 200, response.text
    assert recording_hub.headers == [{"Authorization": "Bearer " + owner_session["sessionToken"]}]
    assert response.json()["scope"] == "all-computers"
    assert response.json()["total"]["events"] == 1

    class OfflineHub:
        def get(self, *args, **kwargs):
            raise OSError("synthetic offline")

    monkeypatch.setattr(
        sync, "_HUB_TEST_CLIENTS", {"https://hub.invalid": OfflineHub()}
    )
    sync.clear_hub_proxy_cache()
    with connect(spoke_settings.database_path) as connection:
        _priced(
            connection, raw_id="spoke-local", occurred_at=now - timedelta(minutes=1)
        )
    for path in ("/api/spend/usage?period=all", "/api/spend/summary?window=all"):
        assert spoke_client.get(path + "&hub_only=true").json() == {"scope": "unavailable"}
    fallback = spoke_client.get(
        "/api/spend/usage", params={"period": "all", "machine": "all"}
    )
    assert fallback.status_code == 200, fallback.text
    assert fallback.json()["scope"] == "local-fallback"
    assert "this computer" in fallback.json()["warning"]
    assert fallback.json()["total"]["events"] == 1
    sync.clear_hub_proxy_cache()
    hub_client.close()
    spoke_client.close()


def test_spoke_fallback_uses_own_id_and_excludes_stale_hub_rows(
    tmp_path, monkeypatch
):
    from spend_app import sync
    from spend_app.api import create_app
    from spend_app.db import connect, initialize
    from spend_app.setup_wizard import read_setup_state

    hub_url = "https://hub.invalid"
    setup_proof = "synthetic-first-owner-proof"
    hub_settings = make_settings(tmp_path / "pair-hub.db")
    spoke_settings = make_settings(tmp_path / "pair-spoke.db")
    initialize(hub_settings.database_path)
    initialize(spoke_settings.database_path)
    now = datetime(2026, 11, 13, 15, tzinfo=UTC)
    with monkeypatch.context() as hub_env:
        hub_env.setenv("BURNRATE_CENTRAL_SERVER", "1")
        hub_env.setenv("BURNRATE_SETUP_TOKEN", setup_proof)
        hub_app = create_app(hub_settings, enable_scheduler=False, now=now)
    spoke_app = create_app(spoke_settings, enable_scheduler=False, now=now)
    hub_client = TestClient(hub_app, base_url=hub_url)
    spoke_client = local_client(spoke_app, spoke_settings.database_path)
    headers = {"X-BURNRATE-Request": "1"}
    try:
        monkeypatch.setenv("BURNRATE_HUB_URL", hub_url)
        monkeypatch.setitem(sync._HUB_TEST_CLIENTS, hub_url, hub_client)

        with connect(spoke_settings.database_path) as connection:
            _priced(
                connection,
                raw_id="my-local-event",
                occurred_at=now - timedelta(minutes=10),
            )
        # This imported row is stale data left from when this DB was a Hub.
        apply_sync = sync.apply_sync_push
        apply_sync(
            spoke_settings.database_path,
            PRICING,
            machine_id="old-paired-machine",
            body={
                "usageEvents": [
                    {
                        "raw_id": "retained-hub-copy",
                        "source": "codex_local",
                        "tool_key": "codex",
                        "model_key": "gpt-5.6-sol",
                        "occurred_at": _stamp(now - timedelta(days=2, minutes=8)),
                        "input_tokens": 2_000,
                        "cached_input_tokens": 0,
                        "cache_write_tokens": 0,
                        "output_tokens": 20,
                        "ingested_at": _stamp(now - timedelta(minutes=8)),
                    }
                ],
                "unpricedEvents": [],
                "sessions": [],
                "quotas": [],
            },
            now=now,
        )
        connected = spoke_client.post(
            "/api/setup/account",
            headers=headers,
            json={
                "mode": "register",
                "username": "owner@example.com",
                "password": "synthetic-spoke-password",
                "setupToken": setup_proof,
                "computerName": "Travel computer",
                "testSync": False,
            },
        )
        assert connected.status_code == 200, connected.text
        with connect(spoke_settings.database_path) as connection:
            setup = read_setup_state(connection)
        paired_id = setup["account"]["machineId"]
        assert paired_id

        class OfflineHub:
            def get(self, *args, **kwargs):
                raise OSError("synthetic hub outage")

        monkeypatch.setattr(sync, "_HUB_TEST_CLIENTS", {hub_url: OfflineHub()})
        sync.clear_hub_proxy_cache()
        own = spoke_client.get(
            "/api/spend/usage", params={"period": "all", "machine": paired_id}
        )
        assert own.status_code == 200, own.text
        assert own.json()["scope"] == "local-fallback"
        assert own.json()["total"]["events"] == 1
        assert [machine["id"] for machine in own.json()["machines"]] == [paired_id]

        all_local = spoke_client.get(
            "/api/spend/usage", params={"period": "all", "machine": "all"}
        )
        assert all_local.status_code == 200, all_local.text
        assert all_local.json()["scope"] == "local-fallback"
        assert all_local.json()["total"]["events"] == 1
        assert all_local.json()["total"]["input"] == 800

        hub_local = spoke_client.get(
            "/api/spend/usage", params={"period": "all", "machine": "local"}
        )
        assert hub_local.status_code == 200, hub_local.text
        assert hub_local.json()["scope"] == "unavailable"
        assert hub_local.json()["total"]["events"] == 0

        stale_remote = spoke_client.get(
            "/api/spend/usage",
            params={"period": "all", "machine": "old-paired-machine"},
        )
        assert stale_remote.status_code == 200, stale_remote.text
        assert stale_remote.json()["scope"] == "unavailable"
        assert stale_remote.json()["total"]["events"] == 0

        for machine in ("local", "old-paired-machine", "all", paired_id):
            own_history = machine in {"all", paired_id}
            expected_scope = "local-fallback" if own_history else "unavailable"
            expected_tokens = 1_150 if own_history else 0
            query = {"machine": machine}
            summary = spoke_client.get("/api/spend/summary", params={**query, "window": "all"}).json()
            entity = spoke_client.get(
                "/api/spend/entity", params={**query, "window": "all", "kind": "tool", "key": "codex"},
            ).json()
            hud = spoke_client.get("/api/spend/hud", params=query).json()
            hud_usage = spoke_client.get("/api/spend/hud/usage", params=query).json()
            week = spoke_client.get("/api/spend/share/week", params=query).json()
            assert all(view["scope"] == expected_scope for view in (summary, entity, hud, hud_usage, week))
            assert summary["selectedMachine"] == hud["selectedMachine"] == (
                "local" if own_history else "_unavailable"
            )
            assert summary["totals"]["tokens"] == entity["tokens"] == week["tokens"] == expected_tokens
            assert hud_usage["navigation"]["todayTokens"] == expected_tokens
            # The since-midnight block of a tool-filtered 1d summary follows the same scope.
            today = spoke_client.get(
                "/api/spend/summary", params={**query, "window": "1d", "tool": "codex"}
            ).json()["today"]
            assert today["totals"]["tokens"] == expected_tokens
            assert (today["totals"]["trackedValue"] is None) == (not own_history)
            assert bool(today["series"]) == own_history
            if not own_history:
                assert hud["capacity"] == summary["capacity"] == entity["providerLimits"] == []
                assert summary["navigation"]["dayCoverage"] == []
                for view in (summary, entity):
                    assert view["window"]["from"] == view["window"]["to"]
                    assert view["window"]["buckets"] == 0
                    assert view["series"] == []

        with connect(hub_settings.database_path) as connection:
            _priced(connection, raw_id="hub-event", occurred_at=now - timedelta(minutes=5), input_tokens=3_000)
        monkeypatch.setattr(sync, "_HUB_TEST_CLIENTS", {hub_url: hub_client})
        sync.clear_hub_proxy_cache()
        # Run the cold HUD cache fill deterministically, then read the copy
        # on the next GET as the desktop polling loop normally does.
        monkeypatch.setattr(sync, "_renew_hub_copy_in_background", lambda _key, read: read())
        hub_summary = spoke_client.get("/api/spend/summary", params={"machine": "local", "window": "all"}).json()
        assert hub_summary["totals"]["tokens"] == 3_150
        assert hub_summary["window"]["from"] < hub_summary["window"]["to"]
        assert hub_summary["window"]["buckets"] == len(hub_summary["series"]) > 0
        spoke_client.get("/api/spend/hud", params={"machine": "local"})
        hub_hud = spoke_client.get("/api/spend/hud", params={"machine": "local"}).json()
        assert hub_hud["scope"] == "computer"
    finally:
        sync.clear_hub_proxy_cache()
        hub_client.close()
        spoke_client.close()


def test_configured_br_m_admin_token_precedes_machine_token_validation(
    tmp_path, monkeypatch
):
    from spend_app.sync import register_machine, revoke_machine

    admin_token = "br_m_admin-custom"
    monkeypatch.setenv("BURNRATE_CENTRAL_SERVER", "1")
    monkeypatch.setenv("BURNRATE_ACCESS_TOKEN", admin_token)
    settings = make_settings(tmp_path / "configured-machine-prefix-token.db")
    initialize(settings.database_path)
    registration = register_machine(
        settings.database_path, name="Synthetic peer", os_name="test"
    )
    client = TestClient(create_app(settings, enable_scheduler=False))
    endpoint = "/api/spend/usage?period=all&machine=all"
    try:
        admin = client.get(endpoint, headers={"Authorization": f"Bearer {admin_token}"})
        assert admin.status_code == 200, admin.text

        fabricated = client.get(
            endpoint,
            headers={"Authorization": "Bearer br_m_unregistered-test"},
        )
        assert fabricated.status_code == 401

        valid = client.get(
            endpoint, headers={"Authorization": f"Bearer {registration['token']}"}
        )
        assert valid.status_code == 403, valid.text
        own = client.get("/api/spend/usage", params={"machine": registration["machine"]["id"]}, headers={"Authorization": "Bearer " + registration["token"]})
        assert own.status_code == 200

        revoke_machine(settings.database_path, machine_id=registration["machine"]["id"])
        revoked = client.get(
            endpoint, headers={"Authorization": f"Bearer {registration['token']}"}
        )
        assert revoked.status_code == 401
    finally:
        client.close()


def test_burn_rate_and_plan_multiple_use_the_same_span(tmp_path):
    import pytest

    from spend_app import aggregate
    from spend_app.plan_service import apply_mutation

    settings = make_settings(tmp_path / "rate.db")
    initialize(settings.database_path)
    now = datetime(2026, 11, 13, 15, tzinfo=UTC)
    with connect(settings.database_path) as connection:
        _priced(connection, raw_id="r1", occurred_at=now - timedelta(minutes=30))
        apply_mutation(
            connection,
            {
                "operation": "add",
                "request_id": "rate-plan-1",
                "values": {
                    "name": "Synthetic",
                    "tool_key": "codex",
                    "amount_usd": "300",
                    "cadence": "monthly",
                    "start_date": "2026-11-01",
                    "end_date": None,
                },
            },
            now.date(),
        )

    report = usage_report(settings, PRICING, now=now, period="today")
    value = report["total"]["valueUsd"]
    start = period_start("today", now, settings.timezone)
    hours = max(1.0, (now - start).total_seconds() / 3600)
    assert report["activeFrom"] == _stamp(start)
    assert report["rate"]["perHourUsd"] == pytest.approx(value / hours)
    assert report["rate"]["perDayUsd"] == pytest.approx(value / hours * 24)
    assert report["rate"]["complete"] is True

    with connect(settings.database_path) as connection:
        accrued, _ = aggregate._subscription_cost(connection, start, now, settings.timezone, cap_date=now.date())
    assert [(row["name"], row["monthlyEquivalent"]) for row in report["subscriptions"]] == [("Synthetic", 300)]
    assert usage_report(settings, PRICING, now=now, period="today", machine="local")["subscriptions"] == []
    plans = report["plans"]
    assert plans["accruedUsd"] == pytest.approx(float(accrued)) and plans["accruedUsd"] > 0
    assert plans["basis"] == "ratio"
    assert plans["multiple"] == pytest.approx(value / float(accrued))
    # Plans are account-wide: one computer's usage has no fair denominator.
    assert usage_report(settings, PRICING, now=now, period="today", machine="local")["plans"] is None
    # Value never absorbs plan cost.
    assert value < 1


def test_burn_rate_is_a_measured_zero_only_when_nothing_was_recorded(tmp_path):
    settings = make_settings(tmp_path / "zero.db")
    initialize(settings.database_path)
    now = datetime(2026, 11, 13, 15, tzinfo=UTC)
    empty = usage_report(settings, PRICING, now=now, period="today")
    assert empty["rate"]["perHourUsd"] == 0.0 and empty["rate"]["perDayUsd"] == 0.0
    assert usage_report(settings, PRICING, now=now, period="all")["rate"]["perDayUsd"] is None
    assert empty["plans"]["multiple"] is None and empty["plans"]["accruedUsd"] == 0

    with connect(settings.database_path) as connection:
        _unpriced(connection, raw_id="u1", occurred_at=now - timedelta(minutes=5))
    unknown = usage_report(settings, PRICING, now=now, period="today")
    assert unknown["rate"]["perHourUsd"] is None and unknown["rate"]["complete"] is False
