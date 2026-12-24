"""What changed on Spend: the totals reconcile, the split is honest, and nothing unknown reads as zero."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from spend_app import late_uploads
from spend_app.api import create_app
from spend_app.auth_model import Principal, create_session
from spend_app.db import UsageEvent, connect, initialize, upsert_usage_event
from spend_app.machine_data import delete_machine_data
from spend_app.native_desktop import DemoClient, demo_changes, demo_report
from spend_app.native_usage import usage_report
from spend_app.pricing import PricingEngine
from spend_app.spend_changes import MAX_ROWS, changes_report
from spend_app.sync import apply_sync_push, register_machine, revoke_machine
from spend_app.timeutil import elapsed_baseline, iso_utc
from spend_app.wealthfront_window import DesktopBridge
from tests_spend.local_client_fixture import local_client
from tests_spend.test_api import make_settings
from tests_spend.test_cloud_phase2_api_isolation import (
    HEADERS,
    _make_cloud,
    _register_user,
    _sample_push,
)
from tests_spend.test_page_math import plain, run_page

NOW = datetime(2026, 12, 7, 18, 30, tzinfo=UTC)
ZONE = "America/New_York"
BOUNDARY = datetime(2026, 12, 1, tzinfo=UTC)


def _engine(*rows) -> PricingEngine:
    return PricingEngine.from_documents([(Path("northwind.yaml"), {
        "provider": "northwind", "exactness": "derived", "source_policy": "owner-asserted", "prices": [
            {"model_key": key, "input_per_mtok": rate, "cached_input_per_mtok": rate, "cache_write_per_mtok": rate,
             "output_per_mtok": rate, "effective_from": start, "effective_to": stop, "source_note": "Invented for a test.",
             "source_url": "https://docs.example.com/pricing", **extra}
            for key, rate, start, stop, extra in rows
        ],
    })])


OLD = "2026-01-01T00:00:00Z"
# Northwind Flat keeps its price, Northwind Two doubled on December 1, and Northwind New started then.
PRICING = _engine(
    ("flat", 1, OLD, None, {}),
    ("two", 1, OLD, "2026-12-01T00:00:00Z", {}),
    ("two", 2, "2026-12-01T00:00:00Z", None, {}),
    ("new", 5, "2026-12-01T00:00:00Z", None, {}),
)


@pytest.fixture
def settings(tmp_path):
    made = make_settings(tmp_path / "changes.db")
    initialize(made.database_path)
    return made


def use(settings, *rows):
    """``(days ago, million tokens, extra)`` of recorded usage."""
    with connect(settings.database_path) as connection:
        for days, millions, *extra in rows:
            fields = {"model": "flat", "tool": "codex", "project": "shop", "cost": None, "source": "codex_local",
                      "machine": "", **(extra[0] if extra else {})}
            at = NOW - timedelta(days=days)
            number = connection.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0]
            upsert_usage_event(connection, UsageEvent(
                source=fields["source"], tool_key=fields["tool"], model_key=fields["model"], occurred_at=iso_utc(at),
                session_id=f"{fields['machine']}s{number}", project=fields["project"], input_tokens=round(millions * 1_000_000),
                cached_input_tokens=0, cache_write_tokens=0, cache_write_1h_tokens=0, output_tokens=0, reasoning_tokens=0,
                cost_usd=fields["cost"], computed_cost_usd=0.0, raw_id=f"{fields['machine']}{number}", ingested_at=iso_utc(at),
            ))
        connection.commit()


def changes(settings, period="week", pricing=PRICING, **query):
    return changes_report(settings, pricing, now=query.pop("now", NOW), period=period, **query)


def settles(report):
    """Every ranking and the split add up to the whole change."""
    whole = report["change"]["valueUsd"]
    for name in ("projects", "tools", "models"):
        rows = [*report[name]["rows"], *([report[name]["rest"]] if report[name]["rest"] else [])]
        assert sum(row["changeUsd"] or 0 for row in rows) == pytest.approx(whole)
        assert sum(row["changeTokens"] for row in rows) == report["change"]["tokens"]
    assert sum(report["change"]["split"].values()) == pytest.approx(whole)
    return True


# ---- the period before ----------------------------------------------------------------


def _local(*parts):
    return datetime(*parts, tzinfo=ZoneInfo(ZONE)).astimezone(UTC)


@pytest.mark.parametrize(("period", "start", "end", "before", "until"), [
    ("today", _local(2026, 12, 7), _local(2026, 12, 7, 13, 30), _local(2026, 12, 6), _local(2026, 12, 6, 13, 30)),
    ("week", _local(2026, 11, 30, 13), _local(2026, 12, 7, 13), _local(2026, 11, 23, 13), _local(2026, 11, 30, 13)),
    ("month", _local(2026, 12, 1), _local(2026, 12, 7, 13), _local(2026, 11, 1), _local(2026, 11, 1) + timedelta(days=6, hours=13)),
    # March 30 has no counterpart in February: all of February, and no day of March.
    ("month", _local(2026, 3, 1), _local(2026, 3, 30, 12), _local(2026, 2, 1), _local(2026, 3, 1)),
    ("month", _local(2027, 1, 1), _local(2027, 1, 2), _local(2026, 12, 1), _local(2026, 12, 2)),
    # The clocks went back on November 1, 2026 and forward on March 8: equal elapsed time, not equal clock time.
    ("today", _local(2026, 11, 2), _local(2026, 11, 2, 12), _local(2026, 11, 1), _local(2026, 11, 1, 11)),
    ("today", _local(2026, 3, 9), _local(2026, 3, 9, 23, 30), _local(2026, 3, 8), _local(2026, 3, 9)),
])
def test_the_same_elapsed_stretch_before_a_period(period, start, end, before, until):
    assert elapsed_baseline(period, start, end, ZoneInfo(ZONE)) == (before, until)


def test_all_time_has_nothing_before_it(settings):
    assert elapsed_baseline("all", NOW - timedelta(days=9), NOW, ZoneInfo(ZONE)) is None
    with pytest.raises(ValueError):
        changes(settings, "all")


def test_a_shorter_month_before_is_compared_whole_and_says_so(settings):
    now = datetime(2026, 3, 30, 16, tzinfo=UTC)
    assert changes(settings, "month", now=now, pricing=PRICING)["baseline"] is None
    use(settings, (300, 1))
    report = changes(settings, "month", now=now)
    assert (report["baseline"]["capped"], report["baseline"]["to"]) == (True, report["from"])
    assert changes(settings, "month")["baseline"]["capped"] is False


# ---- totals ---------------------------------------------------------------------------


def test_a_known_increase_adds_up_to_the_spend_report(settings):
    use(
        settings, (30, 1), (10, 3), (9, 1, {"project": "docs"}), (2, 8), (1, 2, {"project": None}),
        (1.5, 4, {"tool": "claude-code", "source": "claude_local"}),
        # Billed to an organization: never part of the headline.
        (1, 50, {"source": "openai_admin", "tool": "codex-api"}),
    )
    end = NOW - timedelta(minutes=5)
    shown = usage_report(settings, PRICING, now=end, period="week")
    before = usage_report(settings, PRICING, now=NOW - timedelta(days=7, minutes=5), period="week")["total"]
    # The page passes the end of the report it shows, whatever the clock says by now.
    report = changes(settings, now=NOW, end=end)

    assert (report["from"], report["to"]) == (shown["from"], shown["to"])
    assert report["current"]["valueUsd"] == shown["total"]["valueUsd"] == 14
    assert report["current"]["tokens"] == shown["total"]["tokens"]
    assert report["baseline"]["valueUsd"] == before["valueUsd"] == 4
    assert (report["change"]["valueUsd"], report["change"]["pct"], report["change"]["pctReason"]) == (10, 250, None)
    assert report["change"]["split"] == {"usageUsd": 10, "rateUsd": 0, "unsplitUsd": 0}
    assert [(row["project"], row["changeUsd"]) for row in report["projects"]["rows"]] == [("shop", 9), (None, 2), ("docs", -1)]
    assert [(row["key"], row["changeUsd"]) for row in report["tools"]["rows"]] == [("codex", 6), ("claude-code", 4)]
    assert report["newTools"] == [{"key": "claude-code", "name": "Claude Code", "tokens": 4_000_000, "events": 1,
                                   "valueUsd": 4, "complete": True}]
    assert settles(report)
    only = changes(settings, tool="claude-code")
    assert (only["current"]["valueUsd"], only["change"]["pctReason"], only["delayed"]) == (4, "no-history", None)


@pytest.mark.parametrize("fields", [
    {"source": "grok_local", "tool": "grok", "cost": 7.5},
    {"source": "opencode_local", "tool": "opencode", "cost": 7.5},
    {"source": "opencode_local", "tool": "opencode", "cost": 7.5, "model": "mystery"},
    {"source": "copilot_local", "tool": "copilot", "cost": 7.5, "model": "mystery"},
])
def test_an_amount_from_the_tool_matches_the_spend_report_and_is_not_split(settings, fields):
    use(settings, (20, 1), (2, 3, fields))
    report = changes(settings)
    value = usage_report(settings, PRICING, now=NOW, period="week")["total"]["valueUsd"]
    assert report["current"]["valueUsd"] == value
    # OpenCode's own estimate counts only where no price exists.
    priced = fields["source"] == "opencode_local" and "model" not in fields
    assert report["change"]["split"]["unsplitUsd"] == (0 if priced else 7.5)
    assert settles(report)


def test_a_long_ranking_keeps_the_rest_in_one_row(settings):
    use(settings, (30, 1), *((2, 1 + number, {"project": f"p{number}"}) for number in range(MAX_ROWS + 3)))
    report = changes(settings)
    assert (len(report["projects"]["rows"]), report["projects"]["rest"]["count"]) == (MAX_ROWS, 3)
    assert report["projects"]["rest"]["changeUsd"] == 6
    assert settles(report)


# ---- no percentage without a full, priced period before ---------------------------------


@pytest.mark.parametrize(("rows", "reason", "value"), [
    ([(2, 1)], "no-history", None),
    ([(10, 1), (2, 3)], "no-history", 2),
    ([(30, 1), (2, 3)], "zero-baseline", 3),
    ([(30, 1), (10, 1, {"model": "mystery"}), (2, 3)], "unpriced", None),
    ([(30, 1), (10, 1), (2, 3, {"model": "mystery"})], "unpriced", None),
    ([(30, 1), (10, 1), (9, 1, {"model": "mystery"}), (2, 3)], "partial", 2),
    ([], "no-history", None),
])
def test_a_percentage_needs_a_full_priced_period_before(settings, rows, reason, value):
    use(settings, *rows)
    change = changes(settings)["change"]
    assert (change["pct"], change["pctReason"], change["valueUsd"]) == (None, reason, value)
    assert (change["split"] is None) is (value is None)


def test_what_is_missing_is_not_a_zero(settings):
    use(settings, (2, 1), (1, 4, {"model": "mystery", "project": "lab"}))
    report = changes(settings)
    assert (report["baseline"], report["change"]["tokens"], report["projects"]["rows"]) == (None, None, [])
    use(settings, (30, 1))
    report = changes(settings)
    assert report["baseline"]["valueUsd"] == 0
    rows = {row["project"]: row for row in report["projects"]["rows"]}
    assert (rows["lab"]["current"]["valueUsd"], rows["lab"]["changeUsd"], rows["lab"]["complete"]) == (None, None, False)
    assert (rows["shop"]["changeUsd"], rows["shop"]["complete"]) == (1, True)


def test_records_that_start_inside_the_period_before_name_their_first_day(settings):
    use(settings, (10, 1), (2, 3))
    assert changes(settings)["historyFrom"] == iso_utc(NOW - timedelta(days=10))


# ---- usage against price ----------------------------------------------------------------


def test_a_price_that_changed_between_the_periods_is_split_from_usage(settings):
    # Three times the tokens, at twice the price from December 1.
    use(settings, (40, 1), (10, 1, {"model": "two"}), (2, 3, {"model": "two"}))
    report = changes(settings)
    assert report["change"]["valueUsd"] == 5
    assert report["change"]["split"] == {"usageUsd": 2, "rateUsd": 3, "unsplitUsd": 0}
    assert settles(report)


def test_only_usage_after_the_boundary_paid_the_new_price(settings):
    # November 30, 8 PM UTC is still the old price, on both sides.
    use(settings, (40, 1), (10, 1, {"model": "two"}), (6.94, 1, {"model": "two"}), (2, 1, {"model": "two"}))
    assert changes(settings)["change"]["split"] == {"usageUsd": 1, "rateUsd": 1, "unsplitUsd": 0}
    # The month before has the old price throughout.
    use(settings, (32, 1, {"model": "two"}))
    assert changes(settings, "month")["change"]["split"]["rateUsd"] == 1


def test_a_corrected_price_moves_both_periods_and_is_no_rate_change(settings):
    use(settings, (40, 1), (10, 1), (2, 3))
    dearer = _engine(("flat", 4, OLD, None, {}))
    assert changes(settings)["change"]["split"] == {"usageUsd": 2, "rateUsd": 0, "unsplitUsd": 0}
    assert changes(settings, pricing=dearer)["change"]["split"] == {"usageUsd": 8, "rateUsd": 0, "unsplitUsd": 0}


def test_a_new_model_is_usage_unless_it_was_used_before_it_had_a_price(settings):
    use(settings, (40, 1), (10, 1), (2, 1), (1, 2, {"model": "new"}))
    report = changes(settings)
    assert report["change"]["split"] == {"usageUsd": 10, "rateUsd": 0, "unsplitUsd": 0}
    assert settles(report)
    use(settings, (9, 1, {"model": "new"}))
    report = changes(settings)
    assert report["change"]["split"] == {"usageUsd": 0, "rateUsd": 0, "unsplitUsd": 10}
    assert report["change"]["pctReason"] == "partial"
    assert settles(report)


def test_a_model_that_came_out_during_the_period_before_did_not_change_its_price(settings):
    # Priced from December 1, 00:00 UTC. The day before this period's first use, it did not exist.
    started = _engine(("flat", 1, OLD, None, {}), ("fresh", 5, "2026-11-26T00:00:00Z", None, {}))
    use(settings, (40, 1), (8, 2, {"model": "fresh"}), (6.5, 2, {"model": "fresh"}))
    report = changes(settings, pricing=started)
    assert (report["change"]["valueUsd"], report["change"]["complete"]) == (0, True)
    assert report["change"]["split"] == {"usageUsd": 0, "rateUsd": 0, "unsplitUsd": 0}
    # A new price after that is still a price change.
    raised = _engine(("flat", 1, OLD, None, {}), ("fresh", 5, "2026-11-26T00:00:00Z", "2026-12-01T00:00:00Z", {}),
                     ("fresh", 6, "2026-12-01T00:00:00Z", None, {}))
    report = changes(settings, pricing=raised)
    assert report["change"]["split"] == {"usageUsd": 0, "rateUsd": 2, "unsplitUsd": 0}


def test_a_price_that_dropped_to_nothing_is_a_price_change(settings):
    free = _engine(("flat", 2, OLD, "2026-12-01T00:00:00Z", {}), ("flat", 0, "2026-12-01T00:00:00Z", None, {}))
    use(settings, (40, 1), (10, 5), (2, 5))
    report = changes(settings, pricing=free)
    assert report["change"]["split"] == {"usageUsd": 0, "rateUsd": -10, "unsplitUsd": 0}


def test_busy_hours_are_usage_not_a_price_change(settings):
    # Monday 18:30 UTC is busy and Sunday is not. The price itself never changed.
    busy = {"peak_hours_utc": [[18, 20]], "peak_weekdays": ["mon"], "peak_multiplier": 2}
    use(settings, (3, 1), (1.01, 1), (0.01, 1))
    report = changes(settings, "today", pricing=_engine(("flat", 1, OLD, None, busy)))
    assert report["change"]["split"] == {"usageUsd": 1, "rateUsd": 0, "unsplitUsd": 0}
    # When it did change, the older price is taken at the same hour: 2 x 3 now against 2 x 1.
    raised = _engine(("flat", 1, OLD, "2026-12-07T05:00:00Z", busy), ("flat", 3, "2026-12-07T05:00:00Z", None, busy))
    assert changes(settings, "today", pricing=raised)["change"]["split"] == {"usageUsd": 1, "rateUsd": 4, "unsplitUsd": 0}


# ---- a computer that sent its usage late --------------------------------------------------


def _event(raw_id, at, tokens=1_000_000, **extra):
    return {"raw_id": raw_id, "source": "codex_local", "tool_key": "codex", "model_key": "flat", "occurred_at": iso_utc(at),
            "input_tokens": tokens, "output_tokens": 0, "project": "shop", **extra}


def _push(settings, machine, at, *events, **body):
    return apply_sync_push(settings.database_path, PRICING, machine_id=machine, now=at,
                           body={"machine": {"name": "Laptop", "os": "Windows"}, "usageEvents": list(events), **body})


@pytest.fixture
def laptop(settings):
    return register_machine(settings.database_path, name="Laptop", now=NOW - timedelta(days=30))["machine"]["id"]


def _ledger(settings, machine):
    with connect(settings.database_path) as connection:
        return late_uploads.read(connection).get(machine)


def test_a_delayed_upload_counts_on_the_day_it_was_used(settings, laptop):
    use(settings, (30, 1), (10, 1), (2, 1))
    used = NOW - timedelta(days=9)
    first = changes(settings)
    _push(settings, laptop, NOW - timedelta(hours=1), _event("late", used), _event("fresh", NOW - timedelta(hours=3)))
    report = changes(settings)

    # The late request joins the earlier period, although it arrived in this one.
    assert (first["baseline"]["valueUsd"], report["baseline"]["valueUsd"]) == (1, 2)
    assert (first["current"]["valueUsd"], report["current"]["valueUsd"]) == (1, 2)
    then = usage_report(settings, PRICING, now=NOW - timedelta(days=7), period="week")["total"]
    assert report["baseline"]["valueUsd"] == then["valueUsd"]
    assert report["delayed"] == [{"id": laptop, "name": "Laptop", "current": None, "baseline": {
        "events": 1, "tokens": 1_000_000, "from": iso_utc(used), "to": iso_utc(used),
        "receivedAt": iso_utc(NOW - timedelta(hours=1)), "partial": False}}]
    # A note, not another term.
    assert settles(report)
    assert changes(settings, machine="local")["delayed"] == []
    assert changes(settings, machine=laptop)["delayed"] == report["delayed"]


def test_sending_or_correcting_a_late_row_again_does_not_count_it_twice(settings, laptop):
    used = NOW - timedelta(days=3)
    mystery = _event("late", used, model_key="mystery")
    _push(settings, laptop, NOW - timedelta(days=1), mystery, mystery)
    _push(settings, laptop, NOW, mystery)
    # The correction gives it a price, which moves the row to the other table.
    _push(settings, laptop, NOW, _event("late", used, tokens=5))
    day = _ledger(settings, laptop)[used.date().isoformat()]
    assert (day["events"], day["tokens"], day["receivedAt"]) == (1, 1_000_000, iso_utc(NOW - timedelta(days=1)))
    _push(settings, laptop, NOW, _event("other", used + timedelta(hours=2), tokens=7))
    assert _ledger(settings, laptop)[used.date().isoformat()]["events"] == 2


def test_the_same_usage_under_another_id_is_not_late(settings, laptop):
    used = NOW - timedelta(days=3)
    copy, twin = _event("copy", used, tool_key="opencode"), _event("native", used, tool_key="opencode-go")
    _push(settings, laptop, used + timedelta(minutes=5), copy)
    with connect(settings.database_path) as connection:
        gone = late_uploads.stored(connection, [f"m:{laptop}:copy", f"m:{laptop}:unknown"])
        assert sum(gone.values()) == 1
        connection.execute("DELETE FROM usage_events")
        connection.commit()
    _push(settings, laptop, used + timedelta(hours=1), twin, _event("more", used + timedelta(minutes=1)))
    with connect(settings.database_path) as connection:
        rows = {f"m:{laptop}:native", f"m:{laptop}:more"}
        late_uploads.record(connection, laptop, rows, registered=None, moment=NOW, replaced=gone)
        connection.commit()
    assert [day["events"] for day in _ledger(settings, laptop).values()] == [1]


def test_a_new_computers_history_is_not_a_delay(settings):
    joined = NOW - timedelta(days=2)
    machine = register_machine(settings.database_path, name="Desk", now=joined)["machine"]["id"]
    use(settings, (30, 1))
    _push(settings, machine, joined + timedelta(minutes=5), _event("old", NOW - timedelta(days=6)))
    _push(settings, machine, NOW, _event("older", NOW - timedelta(days=9)))
    assert _ledger(settings, machine) is None
    report = changes(settings)
    assert (report["newComputers"], report["delayed"]) == ([{"id": machine, "name": "Laptop", "addedAt": iso_utc(joined)}], [])
    # What it used after joining can still be late.
    _push(settings, machine, NOW, _event("late", NOW - timedelta(hours=30)))
    assert changes(settings)["delayed"][0]["current"]["events"] == 1


def test_a_computer_that_comes_back_after_its_data_was_deleted_starts_over(settings, laptop, monkeypatch):
    from spend_app import machine_data

    monkeypatch.setattr(machine_data, "utc_now", lambda: iso_utc(NOW - timedelta(days=2)))
    settings_path, device = settings.database_path, "laptop-device-0001"
    back = NOW - timedelta(hours=1)
    with connect(settings_path) as connection:
        connection.execute("UPDATE app_meta SET value=json_set(value, ?, ?) WHERE key='machines.v1'",
                           (f'$.machines."{laptop}".device_id', device))
        connection.commit()
    revoke_machine(settings_path, machine_id=laptop, now=NOW - timedelta(days=2))
    delete_machine_data(settings_path, laptop, actor=Principal("system", "local-cli"))
    with connect(settings_path) as connection:
        create_session(connection, Principal("owner", "synthetic-owner", "owner"), "Test", password_authenticated=True, now=back)
        session = connection.execute("SELECT id FROM owner_sessions").fetchone()[0]
        connection.commit()
    actor = Principal("owner", "synthetic-owner", "owner", session)
    again = register_machine(settings_path, name="Laptop", device_id=device, now=back, actor=actor)["machine"]["id"]
    assert again == laptop
    # Also what it used between the deletion and its return.
    _push(settings, laptop, NOW, _event("old", NOW - timedelta(days=5)), _event("away", NOW - timedelta(hours=30)))
    assert _ledger(settings, laptop) is None
    assert changes(settings)["newComputers"][0]["addedAt"] == iso_utc(back)


def test_the_late_record_is_short_and_leaves_with_the_computers_data(settings, laptop):
    start = NOW - timedelta(days=29)
    _push(settings, laptop, start + timedelta(days=2), _event("a", start), _event("ancient", start - timedelta(days=200)))
    assert list(_ledger(settings, laptop)) == [start.date().isoformat()]
    later = start + timedelta(days=90)
    _push(settings, laptop, later, _event("b", later - timedelta(days=2)))
    assert list(_ledger(settings, laptop)) == [(later - timedelta(days=2)).date().isoformat()]
    # Organization reports always arrive after the fact.
    _push(settings, laptop, later, _event("org", later - timedelta(days=5), source="openai_admin"))
    assert len(_ledger(settings, laptop)) == 1

    revoke_machine(settings.database_path, machine_id=laptop, now=later)
    delete_machine_data(settings.database_path, laptop, actor=Principal("system", "local-cli"))
    assert _ledger(settings, laptop) is None


def test_a_refused_push_leaves_no_late_record(settings, laptop):
    with pytest.raises(PermissionError):
        apply_sync_push(settings.database_path, PRICING, machine_id=laptop, now=NOW, expected_token_hash="other",
                        body={"usageEvents": [_event("late", NOW - timedelta(days=3))]})
    with pytest.raises(ValueError):
        _push(settings, laptop, NOW, _event("late", NOW - timedelta(days=3)),
              quotas=[{"provider_key": "codex", "limit_key": "x", "label": "x", "polled_at": "2026-13-01"}])
    assert _ledger(settings, laptop) is None


def test_a_computer_that_stopped_syncing_is_named(settings, laptop):
    use(settings, (30, 1), (10, 1))
    seen = NOW - timedelta(days=3)
    _push(settings, laptop, seen, _event("a", seen - timedelta(hours=1)))
    assert changes(settings)["behind"] == [{"id": laptop, "name": "Laptop", "lastSeenAt": iso_utc(seen)}]
    _push(settings, laptop, NOW - timedelta(minutes=2))
    assert changes(settings)["behind"] == []


# ---- who may read it ----------------------------------------------------------------------


def test_the_endpoint_reads_and_refuses_a_bad_range(settings):
    client = local_client(create_app(settings, enable_scheduler=False), settings.database_path)
    assert client.get("/api/spend/changes", params={"period": "week"}).json()["change"]["pctReason"] == "no-history"
    for bad in ({"period": "all"}, {"period": "decade"}, {"end": "yesterday"}, {"end": "x" * 41}):
        assert client.get("/api/spend/changes", params=bad).status_code == 422
    # A time ahead of the clock ends at the clock.
    assert changes(settings, end=NOW + timedelta(days=3))["to"] == iso_utc(NOW)


def test_an_older_sync_server_leaves_only_this_computers_answer(settings, monkeypatch):
    from spend_app import sync

    asked = []
    answers = iter((None, {"detail": "Not Found"}, {"change": {"valueUsd": 3}, "scope": "all-computers"}))
    monkeypatch.setattr(sync, "fetch_from_configured_hub", lambda _settings, path, params, **_: asked.append((path, params)) or next(answers))
    with connect(settings.database_path) as connection:
        connection.execute(
            "INSERT INTO app_meta(key,value) VALUES('app_setup.v1',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            ('{"role":"spoke","spokeConfig":{"enabled":true},"account":{"machineId":"machine-one"}}',))
        connection.commit()
    client = local_client(create_app(settings, enable_scheduler=False), settings.database_path)
    query = {"period": "week", "machine": "all", "tool": "codex"}
    for scope in ("local-fallback", "local-fallback", "all-computers"):
        assert client.get("/api/spend/changes", params=query).json()["scope"] == scope
    assert asked == [("/api/spend/changes", query)] * 3


def test_cloud_accounts_never_see_each_others_changes(tmp_path):
    client, _store, _tenants, mailer, _root = _make_cloud(tmp_path)
    accounts = [_register_user(client, mailer, f"{name}@example.com", f"{name}password1111", name, f"{name}-pc-0001") for name in ("ann", "ben")]
    for account, tokens in zip(accounts, (1000, 50_000)):
        push = _sample_push(f"evt-{tokens}", input_tokens=tokens)
        push["usageEvents"].append({**push["usageEvents"][0], "raw_id": "before", "occurred_at": "2026-11-20T10:00:00Z"})
        push["usageEvents"][1]["project"] = f"northwind-{tokens}"
        sent = client.post("/api/sync/push", json=push, headers={**HEADERS, "Authorization": f"Bearer {account['machineToken']}"})
        assert sent.status_code == 200
    path = "/api/spend/changes"
    assert client.get(path).status_code == 401
    for account, other, tokens in zip(accounts, reversed(accounts), (1250, 50_250)):
        headers = {"Authorization": f"Bearer {account['sessionToken']}"}
        report = client.get(path, params={"period": "week"}, headers=headers).json()
        assert (report["current"]["tokens"], report["baseline"]["tokens"]) == (tokens, tokens)
        assert {row["project"] for row in report["projects"]["rows"]} == {None, f"northwind-{tokens - 250}"}
        theirs = client.get(path, params={"period": "week", "machine": other["machine"]["id"]}, headers=headers).json()
        assert (theirs["current"]["tokens"], theirs["baseline"]) == (0, None)
        assert client.get(path, params={"period": "all"}, headers=headers).status_code == 422
        assert client.get(path, params={"end": "soon"}, headers=headers).status_code == 422
        # A computer's own key reads one combined total, never this.
        assert client.get(path, params={"machine": account["machine"]["id"]},
                          headers={"Authorization": f"Bearer {account['machineToken']}"}).status_code == 403


# ---- the window ---------------------------------------------------------------------------


def test_the_sample_matches_the_sample_report(tmp_path):
    bridge = DesktopBridge(DemoClient(), demo=True, preferences=tmp_path / "prefs.json")
    for period in ("today", "week", "month"):
        spend = demo_report(period)["total"]
        report = bridge.fetch_changes({"period": period, "end": "2026-12-07T10:00:00Z"})["report"]
        assert report["current"]["tokens"] == spend["tokens"]
        assert report["current"]["valueUsd"] == pytest.approx(spend["valueUsd"])
        assert settles(report)
    assert demo_changes("week", "codex")["tools"]["rows"][0]["name"] == "Codex"
    for query in (None, {"period": "all"}, {"period": "decade"}):
        assert bridge.fetch_changes(query) == {"ok": False, "error": "Could not load what changed."}


def test_an_answer_for_another_account_is_refused(tmp_path, monkeypatch):
    bridge = DesktopBridge(DemoClient(), demo=True, preferences=tmp_path / "prefs.json")
    mine, theirs = ("spoke", "https://hub.example.test", 1), ("spoke", "https://hub.example.test", 2)
    for after, ok in ((mine, True), (theirs, False)):
        scopes = iter((mine, after))
        monkeypatch.setattr(bridge, "_quota_session_scope", lambda scopes=scopes: next(scopes))
        answer = bridge.fetch_changes({"period": "week"})
        assert answer["ok"] is ok and ("report" in answer) is ok


PAGE = """
const sent = [];
const answers = fixture.answers;
window.pywebview.api.fetch_changes = async query => { sent.push(query); return answers.shift() || { ok: false }; };
shownViews = () => VIEWS;
state.period = "week"; state.analyticsWindow = "1w"; state.machine = "all"; state.tool = "all";
state.report = { period: "week", scope: "all-computers", to: "2026-12-07T12:00:00Z", total: { events: 4, tokens: 9, valueUsd: 50, complete: true }, tools: [] };
usageViewEpoch = 1;
const line = () => { const b = document.getElementById("changesBtn"); return b.hidden ? null : document.getElementById("changesText").innerHTML.replace(/<[^>]+>/g, ""); };
const settle = async () => { for (let i = 0; i < 20; i++) await null; };
"""


def _page_report(**change):
    side = {"tokens": 5, "events": 2, "valueUsd": 8.0, "complete": True}
    row = {"project": "<b>north</b>wind", "current": {**side, "valueUsd": 50.0}, "baseline": side, "changeUsd": 42.0,
           "changeTokens": 0, "complete": True}
    return {
        "period": "week", "scope": "all-computers", "timezone": "UTC", "tool": None,
        "current": {**side, "valueUsd": 50.0}, "baseline": {**side, "capped": False, "from": "", "to": ""},
        "change": {"valueUsd": 42.0, "tokens": 1200, "complete": True, "pct": 525.0, "pctReason": None,
                   "split": {"usageUsd": 40.0, "rateUsd": 2.0, "unsplitUsd": 0.0}, **change},
        "projects": {"rows": [row, {**row, "project": None, "changeUsd": -3.0}], "rest": {"count": 2, "changeUsd": 3.0}},
        "tools": {"rows": [{**row, "key": "codex", "name": "Codex"}], "rest": None}, "models": {"rows": [], "rest": None},
        "historyFrom": None, "newTools": [], "newComputers": [], "delayed": [], "behind": [],
    }


def _answer(report, epoch=1):
    return {"ok": True, "report": report, "viewEpoch": epoch}


def test_the_line_says_more_or_less_and_never_what_is_not_known(tmp_path):
    base = _page_report()
    cases = {
        "more": base,
        "less": _page_report(valueUsd=-3.5),
        "same": _page_report(valueUsd=0.0),
        "same known": _page_report(valueUsd=0.0, complete=False, pct=None, pctReason="partial"),
        "partial": _page_report(complete=False, pct=None, pctReason="partial"),
        "tokens": _page_report(valueUsd=None, pct=None, pctReason="unpriced", split=None),
        "short": _page_report(complete=False, pct=None, pctReason="no-history"),
        "behind": {**_page_report(valueUsd=-3.5), "behind": [{"name": "Laptop", "lastSeenAt": "2026-12-05T10:00:00Z"}]},
        "local": {**_page_report(valueUsd=-3.5), "scope": "local-fallback"},
        "month": {**_page_report(), "period": "month", "baseline": {**base["baseline"], "capped": True}},
        "unknown": {**base, "baseline": None},
        "older": None,
    }
    out = run_page(tmp_path, PAGE + """
    return Object.fromEntries(Object.entries(fixture.cases).map(([name, report]) => [name, changesLine(report)]));
    """, fixture={"answers": [], "cases": cases}, api=("fetch_changes",))
    assert out == {
        "more": "$42.00 more than the 7 days before",
        "less": "$3.50 less than the 7 days before",
        "same": "No change from the 7 days before",
        "same known": "No change from the 7 days before, where prices are known",
        "partial": "$42.00 more than the 7 days before, where prices are known",
        "tokens": "1.2K more tokens than the 7 days before",
        "short": "Not enough history for a full comparison",
        "behind": "$3.50 less than the 7 days before · 1 computer not synced",
        # Computers missing from the answer must not read as a drop.
        "local": "Compared on this computer only",
        "month": "$42.00 more than all of last month",
        "unknown": "",
        "older": "",
    }


def test_the_card_does_not_count_an_unknown_side_as_zero(tmp_path):
    lost = {"tokens": 5, "events": 2, "valueUsd": None, "complete": False}
    report = _page_report(valueUsd=-8.0, complete=False, pct=None, pctReason="partial")
    report["projects"]["rows"][0].update(current=lost, changeUsd=-8.0, complete=False)
    small = _page_report(valueUsd=0.02, pct=0.3)
    out = run_page(tmp_path, PAGE + """
    return (async () => {
      const cards = [];
      for (const scope of ["all-computers", "local-fallback"]) {
        state.report.scope = scope;                        // the report behind the card can be local too
        changesBook.at = 0;
        await loadChanges();
        cards.push([line(), changesView().body]);
      }
      return cards;
    })();
    """, fixture={"answers": [_answer(report), _answer({**small, "scope": "local-fallback"})]}, api=("fetch_changes",))
    text = plain(out[0][1])
    assert re.search(r"Not known\s*Was \$8.00, now Unpriced", text) and "Only usage with a known price is split." in text
    assert out[1][0] == "Compared on this computer only"
    assert "Only this computer’s usage." in out[1][1] and "under 1%" in plain(out[1][1])


def test_the_card_ranks_splits_and_explains(tmp_path):
    late = {"events": 12, "tokens": 5, "from": "2026-12-02T09:00:00Z", "to": "2026-12-03T09:00:00Z", "partial": False}
    report = {**_page_report(), "newTools": [{"name": "Qoder"}], "newComputers": [{"name": "Desk"}],
              "delayed": [{"name": None, "current": late, "baseline": None}]}
    out = run_page(tmp_path, PAGE + """
    return (async () => {
      await loadChanges();
      const card = changesView();
      changesBook.by = "tools";
      return { sent, line: line(), title: card.title, card: card.body, tools: changesView().body, nothing: changeRanking(fixture.answers[0]?.report || changesBook.report, "models") };
    })();
    """, fixture={"answers": [_answer(report)]}, api=("fetch_changes",))
    assert out["sent"] == [{"period": "week", "machine": "all", "end": "2026-12-07T12:00:00Z"}]
    assert (out["line"], out["title"]) == ("$42.00 more than the 7 days before", "What changed")
    assert "<b>north" not in out["card"]
    text = plain(out["card"])
    assert "+$42.00+525%" in text and "More API value than the 7 days before" in text
    assert "&lt;b&gt;north" in out["card"] and re.search(r"No project−\$3.00\s*Was \$8.00, now \$50.00", text)
    assert "2 more" in text and "+$3.00" in text
    assert "Price changes" in text and "Cannot be split" not in text
    assert "First recorded in this period: Qoder." in text and "Added in this period: Desk." in text
    assert "12 requests from Dec 2 to Dec 3 arrived from a removed computer more than a day late." in text
    assert 'data-do="changes-by:projects" aria-pressed="true"' in out["card"]
    assert "Codex" in out["tools"] and 'data-do="changes-by:tools" aria-pressed="true"' in out["tools"]
    assert "No difference" in out["nothing"]
    # The reason comes before the list, and the bars need a middle only when some went up and some down.
    assert text.index("Why it changed") < text.index("Projects")
    assert "is-one-way" not in out["card"] and "is-one-way" in out["tools"]


def test_part_of_a_day_or_month_is_not_named_as_the_whole(tmp_path):
    cases = [("today", False), ("month", False), ("month", True)]
    reports = [{**_page_report(), "period": period} for period, _capped in cases]
    for report, (_period, capped) in zip(reports, cases, strict=True):
        report["baseline"] = {**report["baseline"], "capped": capped}
    out = run_page(tmp_path, PAGE + """
    return fixture.reports.map(report => {
      state.period = state.report.period = report.period;
      Object.assign(changesBook, { key: runsKey(), report });
      return changesView().body;
    });
    """, fixture={"answers": [], "reports": reports}, api=("fetch_changes",))
    today, month, whole = map(plain, out)
    assert "Yesterday by now$8.00" in today and "Last month by now$8.00" in month
    assert "Last month$8.00" in whole


def test_one_accounts_changes_never_reach_the_next(tmp_path):
    mine, theirs = _page_report(valueUsd=1.0), _page_report(valueUsd=2.0)
    out = run_page(tmp_path, PAGE + """
    return (async () => {
      const out = {};
      // The account changes while the answer is on its way: it is asked for again.
      const first = loadChanges();
      usageViewEpoch = 2;
      await first;
      await settle();
      out.after = line();
      out.asked = sent.length;
      dropRuns();
      renderBreakdown();
      out.dropped = line();
      // A late answer that still names the first account is not shown.
      await loadChanges();
      out.wrong = line();
      return out;
    })();
    """, fixture={"answers": [_answer(mine, 1), _answer(theirs, 2), _answer(mine, 1)]}, api=("fetch_changes",))
    assert out == {"after": "$2.00 more than the 7 days before", "asked": 2, "dropped": None, "wrong": None}


def test_nothing_is_asked_for_all_time_or_without_the_method(tmp_path):
    scenario = PAGE + """
    return (async () => {
      const out = [];
      for (const [period, window] of [["all", "all"], ["week", "6h"], ["week", "1w"]]) {
        state.period = state.report.period = period;
        state.analyticsWindow = window;
        renderBreakdown();
        await loadChanges();
        out.push([sent.length, line()]);
      }
      state.report.scope = "unavailable";
      paintChangesLine();
      out.push(line());
      return out;
    })();
    """
    fixture = {"answers": [_answer(_page_report())]}
    out = run_page(tmp_path, scenario, fixture=fixture, api=("fetch_changes", "fetch_analytics_summary"))
    assert out == [[0, None], [0, None], [1, "$42.00 more than the 7 days before"], None]
    gone = run_page(tmp_path, "document.getElementById('changesBtn').hidden = false; paintChangesLine(); return document.getElementById('changesBtn').hidden;")
    assert gone is True
