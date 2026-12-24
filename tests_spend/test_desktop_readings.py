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
from spend_app.native_desktop import DemoClient, NativeClient
from spend_app.native_usage import usage_report
from spend_app.plan_service import apply_mutation, create_plan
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


def test_period_switch_updates_each_cached_reading_without_postponing_expiry():
    class Client(ProfileRecordingClient):
        count = 17

        def snapshot(self, period, machine):
            total = {
                "tokens": self.count * (100 if period == "week" else 1),
                "events": 1,
                "valueUsd": 1,
            }
            return {
                **super().snapshot(period, machine),
                "machine": machine,
                "period": period,
                "total": total,
                "tools": [{"key": "codex", "name": "Codex", **total}],
            }

    client = Client()
    bridge = DesktopBridge(client)
    bridge.fetch_usage("today", "all")
    stamp = bridge._usage_extras[1]
    client.count = 47
    for period in ("week", "today", "month"):
        report = bridge.fetch_usage(period, "all", from_switch=True)["report"]
        assert bridge._usage_extras[1] == stamp
        assert report["providers"][0]["burn"]["weekTokens"] == 4700
    assert (
        report["todayTotal"]["tokens"]
        == report["providers"][0]["burn"]["dayTokens"]
        == 47
    )


def test_background_ranges_are_scoped_and_never_replace_the_tray(tmp_path):
    from urllib.parse import parse_qs, urlsplit

    class Client(ProfileRecordingClient, NativeClient):
        day = "2026-12-15"
        stale = False

        def snapshot(self, period, machine, *, hub_only=False):
            if period == "all":
                assert hub_only
            return {**super().snapshot(period, machine), "period": period, "machine": machine,
                    "to": self.day + "T23:30:00Z", "hubCached": self.stale}

        def request(self, path, body=None):
            if path.startswith("/api/spend/summary"):
                assert parse_qs(urlsplit(path).query) == {
                    "window": ["mtd"], "tool": ["all"], "machine": ["all"], "hub_only": ["true"],
                }
                return {"window": {"key": "mtd"}, "selectedMachine": "all",
                        "generatedAt": self.day + "T23:30:00Z", "displayTimezone": "UTC"}
            return super().request(path, body)

    client = Client()
    bridge = DesktopBridge(client, preferences=tmp_path / "preview.json")
    auth = ("spoke", "example", 1)
    with patch.object(bridge, "_quota_session_scope", return_value=auth):
        epoch = bridge.fetch_usage("today")["viewEpoch"]
        with patch.object(bridge._tab_model, "publish_report") as publish:
            preview = bridge.preview_range(epoch, "all", "all")
            assert preview["report"]["period"] == "all"
            assert 0 < preview["ttlMs"] <= 20000
            assert bridge.preview_range(epoch, "all", "mtd", True)["summary"]["window"]["key"] == "mtd"
            assert not bridge.preview_range(epoch, "other", "all")
            client.stale = True
            assert not bridge.preview_range(epoch, "all", "all")
            client.stale = False
            client.day = "2026-12-16"
            assert not bridge.preview_range(epoch, "all", "all")
            assert not bridge.preview_range(epoch, "all", "mtd", True)
            client.day = "2026-12-15"
            with patch.object(bridge, "_quota_session_scope", side_effect=[auth, ("spoke", "example", 2)]):
                assert not bridge.preview_range(epoch, "all", "all")
            bridge._clear_quota_cache()
            publish.assert_called_once()  # Only the explicit clear is visible to the tray.
            assert not bridge.preview_range(epoch, "all", "week")
        # A cold quota endpoint must neither block history nor leak a
        # local quota into the Cloud preview. The real click retries it.
        client.hud = {"capacity": [], "scope": "local-fallback"}
        epoch = bridge.fetch_usage("today")["viewEpoch"]
        assert bridge.preview_range(epoch, "all", "all")["report"]["quotaStatus"] == "unavailable"
        client.hud = {"capacity": [], "scope": "all-computers"}
        assert bridge.fetch_usage("month", from_switch=True)["report"]["quotaStatus"] == "fresh"
        bridge._usage_extras = bridge._usage_extras._replace(at=bridge._usage_extras.at - 21)
        assert not bridge.preview_range(epoch, "all", "all")


def test_device_renewal_discards_inflight_usage_and_retries_only_the_same_session(tmp_path):
    from spend_app.wealthfront_window import _ConnectionScope

    client = ProfileRecordingClient()
    bridge = DesktopBridge(client, preferences=tmp_path / "renewal.json")
    first = _ConnectionScope("spoke", "https://example.test", 1, "pc", "session-1", "owner")
    rotated = first._replace(generation=2)
    with patch.object(bridge, "_quota_session_scope", side_effect=[first, rotated, rotated, rotated]), \
            patch.object(client, "snapshot", wraps=client.snapshot) as read, \
            patch.object(bridge._tab_model, "publish_report") as publish:
        assert bridge.fetch_usage("all")["ok"]
        assert [call.args[0] for call in read.call_args_list] == ["all", "today", "week"] * 2
        publish.assert_called_once()
    for changed in (rotated._replace(account="other"), rotated._replace(session="session-2"),
                    rotated._replace(machine="other"), rotated._replace(generation=3)):
        with patch.object(bridge, "_quota_session_scope", side_effect=[first, changed, changed]), \
                patch.object(bridge._tab_model, "publish_report") as publish:
            assert not bridge.fetch_usage("all")["ok"]
            publish.assert_not_called()


def test_period_switch_reloads_supporting_readings_after_local_midnight():
    class Client(ProfileRecordingClient):
        before = True

        def snapshot(self, period, machine):
            total = {"tokens": 200 if self.before else 2, "events": 1, "valueUsd": 1}
            return {
                **super().snapshot(period, machine),
                "machine": machine,
                "period": period,
                "total": total,
                "timezone": "America/New_York",
                "to": "2026-12-15T04:59:57Z" if self.before else "2026-12-15T05:00:02Z",
                "tools": [{"key": "codex", "name": "Codex", **total}],
            }

    client = Client()
    bridge = DesktopBridge(client)
    assert bridge.fetch_usage("today", "all")["report"]["todayTotal"]["tokens"] == 200
    client.before = False
    assert (
        bridge.fetch_usage("week", "all", from_switch=True)["report"]["todayTotal"][
            "tokens"
        ]
        == 2
    )


@pytest.mark.parametrize("window", ["1mo", "1h"])
def test_custom_range_and_share_use_eligible_token_prices(tmp_path, window):
    config = settings(tmp_path)
    rows = [
        observation(
            source="traycer_local",
            raw_id=key,
            tool_key=tool,
            cost_usd=27.50,
            occurred_at=at,
        )
        for key, tool, at in [
            ("before", "codex", NOW - timedelta(days=2)),
            ("unrelated", "claude-code", NOW - timedelta(minutes=1)),
            ("eligible", "codex-work", NOW - timedelta(minutes=2)),
        ]
    ]
    persist_rows(
        database_path=config.database_path,
        pricing=PRICING,
        source="traycer_local",
        usage_rows=rows,
    )
    with connect(config.database_path) as db:
        create_plan(
            db,
            {
                "name": "Work",
                "tool_key": "codex",
                "amount_usd": 30,
                "cadence": "monthly",
                "start_date": "2026-11-09",
                "end_date": None,
            },
        )
        db.commit()
    summary = aggregate.aggregate_summary_cached(
        database_path=config.database_path,
        pricing=PRICING,
        window_key=window,
        tool="all",
        timezone=config.timezone,
        cache_threshold=0.75,
        now=NOW,
    )
    assert summary["totals"]["trackedValue"] == 27.50 * (2 if window == "1h" else 3)
    assert summary["planComparison"]["reference"]["valueUsd"] == pytest.approx(0.24)
    assert summary["planComparison"]["multiple"] == pytest.approx(
        0.24 / summary["totals"]["subscriptionUsd"]
    )
    week = week_card(config, PRICING, now=NOW)
    assert week["usd"] == 82.50 and week["timezone"] == config.timezone
    assert week["planMultiple"] == pytest.approx(0.24 / week["planUsd"])


@pytest.mark.parametrize("new_price", [0, 60])
def test_paid_dates_use_token_value_across_profiles_and_separate_replacements(
    tmp_path, new_price
):
    config = settings(tmp_path)
    midnight = NOW.replace(hour=5)
    rows = [
        observation(
            source="traycer_local",
            raw_id=key,
            tool_key=tool,
            cost_usd=2.75,
            occurred_at=at,
        )
        for key, tool, at in [
            ("before", "codex", midnight - timedelta(days=4)),
            ("covered", "codex-work", midnight - timedelta(days=2)),
            ("gap", "codex", midnight - timedelta(microseconds=1)),
            ("boundary", "codex-work", midnight),
            ("other", "claude-code", midnight),
        ]
    ]
    persist_rows(
        database_path=config.database_path,
        pricing=PRICING,
        source="traycer_local",
        usage_rows=rows,
    )
    term = {"tool_key": "codex", "cadence": "monthly"}
    with connect(config.database_path) as db:
        create_plan(
            db,
            dict(
                term,
                name="Old",
                amount_usd=30,
                start_date="2026-11-06",
                end_date="2026-11-07",
            ),
        )
        create_plan(
            db,
            dict(
                term,
                name="New",
                amount_usd=new_price,
                start_date="2026-11-09",
                end_date=None,
            ),
        )
        db.commit()
    report = usage_report(config, PRICING, now=NOW, period="month")
    assert report["total"]["valueUsd"] == 5 * 2.75
    plans = report["plans"]
    covered = 2 if new_price else 1
    assert plans["reference"]["events"] == covered
    assert plans["reference"]["valueUsd"] == pytest.approx(covered * 0.24)
    assert plans["multiple"] == pytest.approx(covered * 0.24 / plans["accruedUsd"])
    (active,) = report["subscriptions"]
    assert active["name"] == "New"
    assert active["comparison"]["accruedUsd"] == pytest.approx(new_price / 30 * 13 / 24)
    assert active["comparison"]["events"] == int(bool(new_price))
    assert (active["comparison"]["startDate"], active["comparison"]["endDate"]) == ("2026-11-09", None)


def test_incomplete_charge_does_not_price_a_plan_and_mixed_export_marks_only_affected_tool(
    tmp_path,
):
    config = settings(tmp_path)
    for row in (
        observation(),
        observation(raw_id="missing", telemetry_complete=False, cached_input_tokens=0),
        observation(
            source="traycer_local",
            tool_key="claude-code",
            raw_id="charge",
            cost_usd=2.75,
            telemetry_complete=False,
            cached_input_tokens=0,
        ),
    ):
        persist_rows(
            database_path=config.database_path,
            pricing=PRICING,
            source=row.source,
            usage_rows=[row],
        )
    with connect(config.database_path) as db:
        create_plan(
            db,
            {
                "name": "Team",
                "tool_key": "claude-code",
                "amount_usd": 30,
                "cadence": "monthly",
                "start_date": "2026-11-09",
                "end_date": None,
            },
        )
        db.commit()
    plans = usage_report(config, PRICING, now=NOW)["plans"]
    assert plans["multiple"] is None and plans["reference"]["valueUsd"] is None
    assert not plans["reference"]["complete"]
    card = week_card(config, PRICING, now=NOW)
    assert not card["complete"]
    assert [(row["usd"], row["complete"]) for row in card["tools"]] == [
        (2.75, True),
        (0.24, False),
    ]


@pytest.mark.parametrize(
    "period,stamp",
    [
        ("today", "2026-12-15T05:00:30Z"),
        ("today", "2026-11-01T07:00:00Z"),
        ("all", "2026-12-15T19:00:00Z"),
    ],
)
def test_early_and_fall_back_chart_labels_keep_distinct_instants(
    tmp_path, period, stamp
):
    config = settings(tmp_path)
    initialize(config.database_path)
    now = datetime.fromisoformat(stamp)
    with connect(config.database_path) as db:
        _priced(db, raw_id="first", occurred_at=now - timedelta(seconds=10))
    report = usage_report(config, PRICING, now=now, period=period)
    labels = [point["label"] for point in report["series"]]
    assert len(set(labels)) == len(labels) > 1
    if period == "all":
        assert datetime.fromisoformat(report["seriesFrom"]) == now - timedelta(days=1)
    if now.month == 11:
        assert any("EDT" in label for label in labels) and any(
            "EST" in label for label in labels
        )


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
