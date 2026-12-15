"""Integration regressions for the desktop reports, preferences and spoke fallback."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from spend_app import aggregate
from spend_app.adapters import grok_native
from spend_app.adapters.common import persist_rows
from spend_app.db import connect, initialize
from spend_app.hud_data import recorded_usage, week_card
from spend_app.native_desktop import DemoClient
from spend_app.native_usage import usage_report
from spend_app.plan_service import apply_mutation
from spend_app.wealthfront_window import DesktopBridge
from tests_spend.test_accounting_audit_fixes import NOW, observation, settings
from tests_spend.test_native_usage import PRICING, _priced
from tests_spend.test_pricing_reconciliation import SID, _usage_record
from tests_spend.test_wealthfront_host import ProfileRecordingClient


def test_provider_order_keeps_absent_slots_until_explicit_reset(tmp_path):
    path = tmp_path / "prefs.json"
    path.write_text(json.dumps({"providerOrder": ["codex", "grok", "claude-code"]}))
    bridge = DesktopBridge(DemoClient(), preferences=path, demo=True)
    order = bridge.save_provider_order(["claude-code", "codex", "codex", "other"])
    assert order["providerOrder"] == ["claude-code", "grok", "codex", "other"]
    assert json.loads(path.read_text())["providerOrder"] == order["providerOrder"]
    assert bridge.save_provider_order([])["ok"]
    assert json.loads(path.read_text())["providerOrder"] == []


def test_busy_preferences_never_erase_or_acknowledge_unsaved_changes(tmp_path):
    path = tmp_path / "prefs.json"
    original = {
        "window": {"x": 34},
        "futureKey": 10,
        "providerOrder": ["codex", "grok"],
    }
    path.write_text(json.dumps(original))
    bridge = DesktopBridge(DemoClient(), preferences=path, demo=True)
    with patch.object(Path, "replace", side_effect=PermissionError) as replace:
        result = bridge.save_provider_order(["grok", "codex"])
    assert not result["ok"] and replace.call_count == 5
    assert bridge.get_initial_state()["providerOrder"] == original["providerOrder"]
    with patch.object(Path, "read_text", side_effect=PermissionError):
        assert not bridge.save_period("month")["ok"]
    assert json.loads(path.read_text()) == original
    path.write_text('{"incomplete":')
    assert not bridge.save_provider_order([])["ok"]
    assert path.read_text() == '{"incomplete":'


@pytest.mark.parametrize(
    ("source", "value"),
    [
        ("grok_local", 0.486),
        ("opencode_local", 1.25),
        ("traycer_local", 2.37),
    ],
)
def test_overview_uses_the_same_event_values_as_spend_hud_and_week(
    tmp_path, source, value
):
    config = settings(tmp_path)
    if source == "grok_local":
        # The two calls are individually below the context tier. Repricing
        # their combined token count as a single call would double the cost.
        record = _usage_record(
            SID, NOW - timedelta(minutes=1), "e1", [(120000, 0, 500)] * 2, 4860000000
        )
        rows, issues = grok_native.reduce_updates([record])
        assert not issues
    elif source == "opencode_local":
        rows = [
            observation(
                source=source,
                tool_key="opencode-go",
                model_key="unknown",
                cost_usd=value,
            )
        ]
    else:
        rows = [observation(source=source, tool_key="claude-code", cost_usd=value)]
    persist_rows(
        database_path=config.database_path,
        pricing=PRICING,
        source=source,
        usage_rows=rows,
    )
    report = usage_report(config, PRICING, now=NOW)
    summary = aggregate.aggregate_summary(
        database_path=config.database_path,
        pricing=PRICING,
        window_key="1d",
        tool="all",
        timezone=config.timezone,
        cache_threshold=0.75,
        now=NOW,
    )
    assert report["total"]["valueUsd"] == pytest.approx(value)
    assert report["series"][-1]["cumulativeUsd"] == pytest.approx(value)
    assert summary["totals"]["trackedValue"] == pytest.approx(value)
    assert recorded_usage(config, PRICING, now=NOW)["navigation"][
        "todayUsd"
    ] == pytest.approx(value)
    assert week_card(config, PRICING, now=NOW)["usd"] == pytest.approx(value)


def test_unpriced_bucket_and_incomplete_cache_split_survive_aggregation(tmp_path):
    config = settings(tmp_path)
    rows = [
        observation(
            occurred_at=NOW - timedelta(hours=3),
            cached_input_tokens=0,
            telemetry_complete=False,
            raw_id="partial",
            cost_usd=1.25,
        ),
        observation(),
    ]
    rows = [
        replace(row, source="opencode_local", tool_key="opencode-go") for row in rows
    ]
    persist_rows(
        database_path=config.database_path,
        pricing=PRICING,
        source="opencode_local",
        usage_rows=rows,
    )
    report = usage_report(config, PRICING, now=NOW)
    assert report["total"]["cacheReusePct"] is None
    assert report["total"]["unpricedEvents"] == 1
    first, last = [point for point in report["series"] if point["tokens"]]
    assert first["bucketUsd"] is first["cumulativeUsd"] is None
    assert not first["bucketUsdComplete"] and not first["cumulativeUsdComplete"]
    assert last["bucketUsdComplete"] and not last["cumulativeUsdComplete"]
    assert last["cumulativeUsd"] == pytest.approx(report["total"]["valueUsd"])
    assert report["series"][0]["bucketUsd"] == 0
    json.dumps(report, allow_nan=False)


def test_early_chart_stops_at_now_and_week_intervals_are_distinct(tmp_path):
    config = settings(tmp_path)
    initialize(config.database_path)
    midnight = datetime(2026, 12, 15, 5, tzinfo=UTC)
    assert usage_report(config, PRICING, now=midnight)["series"] == []
    with connect(config.database_path) as db:
        _priced(db, raw_id="early", occurred_at=midnight + timedelta(minutes=3))
    now = midnight + timedelta(minutes=5)
    assert usage_report(config, PRICING, now=now)["series"][-1]["label"] == "12:05 AM"
    week = usage_report(config, PRICING, now=now, period="week")["series"]
    assert len({p["label"] for p in week}) == len(week) == 14


def test_plans_use_accrual_by_tool_and_exclude_machine_comparisons(tmp_path):
    config = settings(tmp_path)
    initialize(config.database_path)
    now = datetime(2026, 12, 15, 17, tzinfo=UTC)
    with connect(config.database_path) as db:
        for key, day in [("codex", "01"), ("claude-code", "15")]:
            apply_mutation(
                db,
                {
                    "operation": "add",
                    "request_id": "desktop-term-" + key,
                    "values": {
                        "name": key,
                        "tool_key": key,
                        "amount_usd": "31",
                        "cadence": "monthly",
                        "start_date": "2026-12-" + day,
                        "end_date": None,
                    },
                },
                now.date(),
            )
        _priced(db, raw_id="turn", occurred_at=now - timedelta(hours=1))
    plans = usage_report(config, PRICING, now=now, period="month")["plans"]
    assert plans["accruedByTool"] == pytest.approx({"codex": 14.5, "claude-code": 0.5})
    assert plans["accruedUsd"] == pytest.approx(15)
    assert week_card(config, PRICING, now=now)["planUsd"] > 0
    assert week_card(config, PRICING, now=now, machine="local")["planUsd"] is None


@pytest.mark.parametrize("local_week", [True, False])
def test_never_merge_hub_and_local_computer_readings(local_week):
    class Client(ProfileRecordingClient):
        def snapshot(self, period, machine):
            local = (period == "week") == local_week
            values = {"tokens": 17 if local else 5400, "events": 2, "valueUsd": 1}
            return {
                "machine": machine,
                "period": period,
                "total": values,
                "scope": "local-fallback" if local else "all-computers",
                "tools": [{"key": "codex", "name": "Codex", **values}],
                "machines": [],
            }

    client = Client()
    other_scope = "all-computers" if local_week else "local-fallback"
    client.hud = {
        "capacity": [],
        "scope": other_scope,
        "activity": [{"name": "wrong machine"}],
    }
    report = DesktopBridge(client).fetch_usage("week", "all")["report"]
    assert "todayTotal" not in report
    assert not report["activity"]
    assert report["quotaStatus"] == "unavailable"
    burn = report["providers"][0]["burn"]
    assert burn["dayTokens"] is None
    assert burn["weekTokens"] == (17 if local_week else 5400)


def test_cold_quota_scope_mismatch_is_retried_on_period_switch():
    client = ProfileRecordingClient()
    client.hud = {"capacity": [], "scope": "local-fallback"}
    bridge = DesktopBridge(client)
    assert bridge.fetch_usage("today", "all")["report"]["quotaStatus"] == "unavailable"
    client.hud = {"capacity": [], "scope": "all-computers"}
    for period in ("month", "week"):
        result = bridge.fetch_usage(period, "all", from_switch=True)
        assert result["report"]["quotaStatus"] == "fresh"
    assert sum(call[0].startswith("/api/spend/hud?") for call in client.calls) == 2


def test_share_bridge_rejects_stale_or_unavailable_and_drops_account_cost_on_one_pc():
    client = ProfileRecordingClient()
    bridge = DesktopBridge(client)
    with patch.object(client, "request") as request:
        for invalid in ({"scope": "unavailable"}, {"hubCached": True}):
            request.return_value = {"usd": None, "tokens": 0, **invalid}
            assert not bridge.get_week_share_data("shop")["ok"]
        request.return_value = {"usd": 15, "planUsd": 10}
        assert bridge.get_week_share_data("shop")["week"]["planUsd"] is None
        assert bridge.get_week_share_data("all")["week"]["planUsd"] == 10
