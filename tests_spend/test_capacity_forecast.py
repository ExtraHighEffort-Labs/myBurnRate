"""Run-dry pace and one reset alert per quota window."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from tests_spend.local_client_fixture import local_client

from spend_app.api import create_app
from spend_app.capacity_forecast import (
    apply_forecasts,
    default_preferences,
    dismiss_alert,
    evaluate_alerts,
    in_quiet_hours,
    load_pace_samples,
    load_state,
    project_pace,
    record_pace_samples,
    save_state,
    stale_after_seconds,
    suggestion_line,
    window_pace_samples,
)
from spend_app.config import Settings
from spend_app.db import UsageEvent, connect, connect_readonly, initialize, upsert_quota, upsert_usage_event
from spend_app.pricing import PricingEngine
from spend_app.aggregate import aggregate_summary
from spend_app.quotas import QuotaSample, poll_quotas

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 10, 5, 18, 0, tzinfo=UTC)


def iso(value: datetime) -> str:
    return value.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def pace(provider, limit, pct, when, resets):
    return {
        "provider_key": provider,
        "limit_key": limit,
        "pct": pct,
        "sampled_at": iso(when),
        "resets_at": resets,
    }


def project(samples, *, pct, resets, stale_after, now=NOW):
    return project_pace(samples, now=now, resets_at=resets, pct=pct, stale_after=stale_after)


def test_safe_tight_dry_and_flat_rate():
    resets = iso(NOW + timedelta(days=7))
    soon = iso(NOW + timedelta(hours=18))
    flat = [
        pace("codex", "weekly", 40, NOW - timedelta(minutes=40), resets),
        pace("codex", "weekly", 40, NOW - timedelta(minutes=5), resets),
    ]
    assert project(flat, pct=40, resets=resets, stale_after=300)["state"] == "safe"
    assert project(flat, pct=40, resets=resets, stale_after=300)["line"] == "pace → comfortable"

    tight_reset = soon
    tight = [
        pace("codex", "weekly", 89.5, NOW - timedelta(minutes=30), tight_reset),
        pace("codex", "weekly", 90, NOW - timedelta(minutes=1), tight_reset),
    ]
    # Half a point in 29 minutes leaves about 10 hours, inside the last 12 hours of an 18-hour reset.
    tight_forecast = project(tight, pct=90, resets=tight_reset, stale_after=300)
    assert tight_forecast["state"] == "tight"
    assert "before reset" in tight_forecast["line"]

    dry_reset = iso(NOW + timedelta(days=4))
    dry = [
        pace("grok", "weekly", 50, NOW - timedelta(minutes=30), dry_reset),
        pace("grok", "weekly", 60, NOW - timedelta(minutes=1), dry_reset),
    ]
    dry_forecast = project(dry, pct=60, resets=dry_reset, stale_after=300)
    assert dry_forecast["state"] == "dry"
    assert dry_forecast["line"].startswith("pace → dry in ~")
    assert dry_forecast["hoursRemaining"] == pytest.approx(1.9333, rel=0.05)


def test_zero_rate_does_not_divide_by_zero():
    resets = iso(NOW + timedelta(days=2))
    samples = [
        pace("codex", "weekly", 50, NOW - timedelta(minutes=30), resets),
        pace("codex", "weekly", 50, NOW - timedelta(minutes=1), resets),
    ]
    forecast = project(samples, pct=50, resets=resets, stale_after=300)
    assert forecast["state"] == "safe"
    assert forecast["projectedRunDry"] is None


def test_unknown_reset_and_single_sample_have_no_projection():
    assert project_pace([], now=NOW, resets_at=None, pct=90, stale_after=300) is None
    resets = iso(NOW + timedelta(days=2))
    assert project([pace("codex", "weekly", 90, NOW - timedelta(minutes=1), resets)], pct=90, resets=resets, stale_after=300) is None


def test_reset_inside_the_window_drops_the_previous_cycle():
    old = iso(NOW - timedelta(hours=1))
    new = iso(NOW + timedelta(days=5))
    samples = [
        pace("codex", "weekly", 80, NOW - timedelta(minutes=50), old),
        pace("codex", "weekly", 90, NOW - timedelta(minutes=40), old),
        pace("codex", "weekly", 10, NOW - timedelta(minutes=20), new),
        pace("codex", "weekly", 12, NOW - timedelta(minutes=5), new),
    ]
    forecast = project(samples, pct=12, resets=new, stale_after=300)
    assert forecast["burnPctPerHour"] == pytest.approx(8.0, rel=0.02)
    assert forecast["state"] == "dry"


def test_idle_hour_falls_back_to_24h():
    resets = iso(NOW + timedelta(days=7))
    samples = [
        pace("codex", "weekly", 20, NOW - timedelta(hours=20), resets),
        pace("codex", "weekly", 50, NOW - timedelta(minutes=50), resets),
        pace("codex", "weekly", 50, NOW - timedelta(minutes=5), resets),
    ]
    forecast = project(samples, pct=50, resets=resets, stale_after=300)
    assert forecast["state"] == "dry"
    assert forecast["burnPctPerHour"] == pytest.approx(1.5, rel=0.03)


def test_stale_codex_is_five_minutes_and_cursor_is_thirty_when_active():
    assert stale_after_seconds("codex", active=True) == 300
    assert stale_after_seconds("grok", active=True) == 300
    resets = iso(NOW + timedelta(days=4))
    codex = [
        pace("codex", "weekly", 70, NOW - timedelta(minutes=10), resets),
        pace("codex", "weekly", 80, NOW - timedelta(minutes=6), resets),
    ]
    assert project(codex, pct=80, resets=resets, stale_after=stale_after_seconds("codex", active=True))["state"] == "stale"
    fresh = [
        pace("codex", "weekly", 70, NOW - timedelta(minutes=8), resets),
        pace("codex", "weekly", 80, NOW - timedelta(minutes=4), resets),
    ]
    assert project(fresh, pct=80, resets=resets, stale_after=300)["state"] != "stale"
    grok_stale = [
        pace("grok", "weekly", 40, NOW - timedelta(minutes=50), resets),
        pace("grok", "weekly", 55, NOW - timedelta(minutes=31), resets),
    ]
    assert project(grok_stale, pct=55, resets=resets, stale_after=stale_after_seconds("grok", active=True))["state"] == "stale"
    grok_fresh = [
        pace("grok", "weekly", 40, NOW - timedelta(minutes=40), resets),
        pace("grok", "weekly", 55, NOW - timedelta(minutes=20), resets),
    ]
    assert project(grok_fresh, pct=55, resets=resets, stale_after=1800)["state"] == "dry"


def test_quiet_hours_wrap_midnight():
    assert in_quiet_hours(datetime(2026, 10, 5, 21, 59, tzinfo=UTC), "UTC", "22:00", "07:00") is False
    assert in_quiet_hours(datetime(2026, 10, 5, 22, 0, tzinfo=UTC), "UTC", "22:00", "07:00") is True
    assert in_quiet_hours(datetime(2026, 10, 5, 3, 0, tzinfo=UTC), "UTC", "22:00", "07:00") is True
    assert in_quiet_hours(datetime(2026, 10, 5, 6, 59, tzinfo=UTC), "UTC", "22:00", "07:00") is True
    assert in_quiet_hours(datetime(2026, 10, 5, 7, 0, tzinfo=UTC), "UTC", "22:00", "07:00") is False


def test_suggestion_names_a_measured_model_or_eases_off():
    resets = iso(NOW + timedelta(days=4))
    assert suggestion_line(
        provider_name="Codex", resets_at=resets, timezone="UTC", destination_name="Codex Sol"
    ) == "Shift heavy work to Codex Sol until Friday."
    assert suggestion_line(
        provider_name="Grok Build", resets_at=resets, timezone="UTC", destination_name=None
    ) == "Ease off Grok Build until Friday."


def _database(tmp_path: Path) -> Path:
    database = tmp_path / "spend.db"
    initialize(database)
    return database


def _stored_preferences(database: Path, **changes) -> None:
    """Save forecast preferences the way a database from an older version carries them."""
    with connect(database) as connection:
        state = load_state(connection)
        state["preferences"] = {**default_preferences(), **changes}
        save_state(connection, state)


def _quota(connection, *, provider, pct, resets_at, limit="weekly", label="Weekly", polled_at=None):
    upsert_quota(
        connection,
        provider_key=provider,
        limit_key=limit,
        label=label,
        unit="percent",
        source="test",
        polled_at=polled_at or iso(NOW),
        pct=pct,
        resets_at=resets_at,
        is_payg=False,
    )


def _samples(connection, rows):
    connection.execute("DELETE FROM quota_pace_samples")
    for row in rows:
        connection.execute(
            """
            INSERT INTO quota_pace_samples(provider_key, limit_key, pct, resets_at, sampled_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (row["provider_key"], row["limit_key"], row["pct"], row["resets_at"], row["sampled_at"]),
        )


def test_pace_seeks_match_full_history_with_ties_aliases_and_fractional_cutoffs(tmp_path):
    now = NOW + timedelta(microseconds=1)
    reset = iso(NOW + timedelta(days=2))
    alias = (now + timedelta(days=2)).astimezone(timezone(timedelta(hours=-4))).isoformat()
    cards = [
        {"providerKey": key, "rows": [{"limitKey": "weekly", "pct": 80, "resetsAt": reset}]}
        for key in ("grok", "grok-second", "claude-code", "claude-code-work", "muse")
    ]
    with connect(_database(tmp_path)) as connection:
        _samples(connection, [
            pace("grok", "weekly", 30, NOW - timedelta(hours=1), reset),
            pace("grok", "weekly", "invalid", NOW - timedelta(minutes=59), reset),
            pace("grok", "weekly", 70, NOW - timedelta(minutes=58), alias),
            pace("grok", "weekly", 75, NOW - timedelta(minutes=58), reset),
            pace("grok", "weekly", 77, NOW - timedelta(minutes=10), reset),
            pace("grok", "weekly", 79, NOW, reset),
            pace("grok", "weekly", 80, NOW, alias),
            pace("grok", "weekly", float("inf"), NOW, reset),
            pace("grok", "weekly", 91, NOW, iso(NOW + timedelta(days=3))),
            pace("grok", "weekly", 92, NOW + timedelta(seconds=1), reset),
            pace("grok", "5h", 95, NOW, reset),
            pace("grok-second", "weekly", 10, NOW - timedelta(days=1), reset),
            pace("grok-second", "weekly", 20, NOW - timedelta(hours=20), alias),
            pace("grok-second", "weekly", 22, NOW - timedelta(hours=20), reset),
            pace("grok-second", "weekly", 80, NOW - timedelta(minutes=20), reset),
            pace("grok-second", "weekly", 80, NOW, reset),
            pace("claude-code", "weekly", 50, NOW - timedelta(hours=48), reset),
            pace("claude-code-work", "weekly", 50, NOW - timedelta(hours=48, seconds=1), reset),
            pace("muse", "weekly", 81, NOW, None),
        ])
        full = load_pace_samples(connection, now)
        selected = load_pace_samples(connection, now, cards=cards)
        assert connection.in_transaction  # Do not close a caller's write transaction.
        assert len(selected) <= 7
        assert all(row["limit_key"] == "weekly" for row in selected)
        expected = deepcopy(cards)
        apply_forecasts(expected, full, now=now, active=set())
        apply_forecasts(cards, selected, now=now, active=set())
        assert cards == expected
        results = {card["providerKey"]: card["rows"][0]["forecast"] for card in cards}
        assert results["grok"]["burnPctPerHour"] == pytest.approx(10 * 60 / 58, abs=.0001)
        assert results["grok-second"]["burnPctPerHour"] == 3
        assert results["claude-code"]["state"] == "stale"
        assert results["claude-code-work"] is results["muse"] is None


def test_mixed_sample_times_fall_back_only_for_the_affected_lane(tmp_path):
    reset = iso(NOW + timedelta(days=2))
    lanes = [("grok", "weekly", reset), ("grok", "5h", reset)]
    rows = [
        pace("grok", "5h", 80 - minute, NOW - timedelta(minutes=minute), reset)
        for minute in range(30)
    ]
    for at, pct in (
        ("2026-10-05T18:00:00.000Z", 79),
        ("2026-10-05T18:00:00Z", 80),
        ("2026-10-05T12:00:00-05:00", 60),
        ("2026-10-05T20:30:00+03:00", 70),
        ("2026-10-05T12:00:00-07:00", 99),  # Lexically earlier but in the future.
        ("2026-10-05T19:00:00+01:00", 81),  # Last tied instant in text order.
        ("2026-10-05T18:00:01.001Z", 98),
        ("bad", 97),
    ):
        rows.append({**pace("grok", "weekly", pct, NOW, reset), "sampled_at": at})
    with connect(_database(tmp_path)) as connection:
        _samples(connection, rows)
        for indexed in (True, False):
            if not indexed:
                connection.execute("DROP INDEX idx_quota_pace_samples_window")
            samples = window_pace_samples(connection, NOW, lanes)
            if indexed:
                assert sum(row["limit_key"] == "5h" for row in samples) <= 3
            weekly = [row for row in samples if row["limit_key"] == "weekly"]
            assert project(weekly, pct=81, resets=reset, stale_after=300)["burnPctPerHour"] == 21
        connection.execute("DROP TABLE quota_pace_samples")
        assert window_pace_samples(connection, NOW, lanes) == []


def test_pace_seeks_share_one_snapshot_and_pick_up_late_samples_on_the_next_read(tmp_path):
    path = _database(tmp_path)
    reset = iso(NOW + timedelta(days=2))
    lanes = [("grok", "weekly", reset)]
    with connect(path) as writer:
        _samples(writer, [
            pace("grok", "weekly", 70, NOW - timedelta(minutes=30), reset),
            pace("grok", "weekly", 80, NOW, reset),
        ])
    with connect_readonly(path) as reader, connect(path) as writer:
        inserted = []

        def insert_late_sample(sql):
            if not inserted and "FROM quota_pace_samples" in sql:
                writer.execute(
                    "INSERT INTO quota_pace_samples(provider_key,limit_key,pct,resets_at,sampled_at) "
                    "VALUES('grok','weekly',40,?,?)", (reset, iso(NOW - timedelta(hours=1))),
                )
                writer.commit()
                inserted.append(True)

        reader.set_trace_callback(insert_late_sample)
        first = window_pace_samples(reader, NOW, lanes)
        reader.set_trace_callback(None)
        assert inserted and not reader.in_transaction
        second = window_pace_samples(reader, NOW, lanes)
        assert project(first, pct=80, resets=reset, stale_after=300)["burnPctPerHour"] == 20
        assert project(second, pct=80, resets=reset, stale_after=300)["burnPctPerHour"] == 40


def test_fast_burn_sorts_ahead_of_a_slower_higher_percent(tmp_path: Path):
    database = _database(tmp_path)
    reset = iso(NOW + timedelta(days=7))
    with connect(database) as connection:
        _quota(connection, provider="grok", pct=60, resets_at=reset, label="Grok Build weekly")
        _quota(connection, provider="claude-code", pct=89, resets_at=reset, label="Claude weekly window", limit="weekly")
        _samples(connection, [
            pace("grok", "weekly", 50, NOW - timedelta(minutes=30), reset),
            pace("grok", "weekly", 60, NOW - timedelta(minutes=1), reset),
            pace("claude-code", "weekly", 88.5, NOW - timedelta(minutes=30), reset),
            pace("claude-code", "weekly", 89, NOW - timedelta(minutes=1), reset),
        ])
    summary = aggregate_summary(
        database_path=database,
        pricing=PricingEngine.load(ROOT / "pricing"),
        window_key="1d",
        tool="all",
        timezone="UTC",
        cache_threshold=0.75,
        now=NOW,
    )
    forecasted = [
        card["providerKey"]
        for card in summary["capacity"]
        if (card.get("forecast") or {}).get("projectedRunDry")
    ]
    assert forecasted[0] == "grok"
    assert forecasted.index("grok") < forecasted.index("claude-code")
    # No OpenRouter usage, plan or balance here, so no OpenRouter card.
    assert "openrouter" not in {card["providerKey"] for card in summary["capacity"]}
    grok = next(card for card in summary["capacity"] if card["providerKey"] == "grok")
    assert grok["forecast"]["state"] == "dry"
    assert "capacityForecast" in summary


def test_without_samples_peak_order_keeps_openrouter_last():
    reset = iso(NOW + timedelta(days=3))
    cards = [
        {"providerKey": "grok", "providerName": "Grok Build", "isPayg": False, "peakPct": 60, "rows": [
            {"limitKey": "weekly", "pct": 60, "resetsAt": reset, "isPayg": False}]},
        {"providerKey": "claude-code", "providerName": "Claude Code", "isPayg": False, "peakPct": 89, "rows": [
            {"limitKey": "weekly", "pct": 89, "resetsAt": reset, "isPayg": False}]},
        {"providerKey": "openrouter", "providerName": "OpenRouter", "isPayg": True, "peakPct": None, "rows": [
            {"limitKey": "balance", "pct": None, "resetsAt": None, "isPayg": True}]},
    ]
    apply_forecasts(cards, [], now=NOW, active=set())
    assert [card["providerKey"] for card in cards] == ["claude-code", "grok", "openrouter"]


def test_pace_samples_record_once_a_minute_and_expire(tmp_path: Path):
    database = _database(tmp_path)
    reset = iso(NOW + timedelta(days=4))
    sample = QuotaSample(
        provider_key="grok",
        limit_key="weekly",
        label="Grok Build weekly",
        unit="percent",
        source="test",
        pct=40,
        resets_at=reset,
    )

    def collect():
        return [sample]

    poll_quotas(database, collectors={"grok": collect}, now=lambda: iso(NOW))
    poll_quotas(database, collectors={"grok": collect}, now=lambda: iso(NOW + timedelta(seconds=30)))
    poll_quotas(database, collectors={"grok": collect}, now=lambda: iso(NOW + timedelta(seconds=61)))
    with connect(database) as connection:
        count = connection.execute("SELECT COUNT(*) FROM quota_pace_samples").fetchone()[0]
        quota_rows = connection.execute("SELECT COUNT(*) FROM quotas WHERE provider_key='grok'").fetchone()[0]
    assert count == 2
    assert quota_rows == 1
    with connect(database) as connection:
        connection.execute(
            "INSERT INTO quota_pace_samples(provider_key, limit_key, pct, resets_at, sampled_at) VALUES (?,?,?,?,?)",
            ("grok", "weekly", 1, reset, iso(NOW - timedelta(hours=49))),
        )
        record_pace_samples(connection, [], iso(NOW + timedelta(hours=2)))
        remaining = connection.execute(
            "SELECT COUNT(*) FROM quota_pace_samples WHERE pct=1"
        ).fetchone()[0]
    assert remaining == 0


def _arm(connection, *, provider, pct, resets_at, start_pct, start, end, label, limit="weekly"):
    _quota(connection, provider=provider, pct=pct, resets_at=resets_at, label=label, limit=limit, polled_at=iso(end))
    _samples(connection, [
        pace(provider, limit, start_pct, start, resets_at),
        pace(provider, limit, pct, end, resets_at),
    ])


def test_threshold_alerts_fire_once_and_respect_projection(tmp_path: Path):
    database = _database(tmp_path)
    near_reset = iso(NOW + timedelta(minutes=10))
    with connect(database) as connection:
        _arm(
            connection, provider="grok", pct=92, resets_at=near_reset, start_pct=88,
            start=NOW - timedelta(minutes=30), end=NOW - timedelta(minutes=1),
            label="Grok Build weekly",
        )
    held = evaluate_alerts(database, timezone="UTC", now=NOW)
    assert held["active"] == []
    assert held["fired"] == {}

    far_reset = iso(NOW + timedelta(days=4))
    with connect(database) as connection:
        _quota(connection, provider="grok", pct=90, resets_at=far_reset, label="Grok Build weekly")
        claude_reset = iso(NOW + timedelta(days=2))
        _quota(connection, provider="claude-code", pct=10, resets_at=claude_reset, label="Claude weekly window")
        connection.execute("DELETE FROM quota_pace_samples")
        for row in (
            pace("grok", "weekly", 80, NOW - timedelta(minutes=30), far_reset),
            pace("grok", "weekly", 90, NOW - timedelta(minutes=1), far_reset),
            pace("claude-code", "weekly", 9.5, NOW - timedelta(minutes=30), claude_reset),
            pace("claude-code", "weekly", 10, NOW - timedelta(minutes=1), claude_reset),
        ):
            connection.execute(
                "INSERT INTO quota_pace_samples(provider_key, limit_key, pct, resets_at, sampled_at) VALUES (?,?,?,?,?)",
                (row["provider_key"], row["limit_key"], row["pct"], row["resets_at"], row["sampled_at"]),
            )
    fired = evaluate_alerts(database, timezone="UTC", now=NOW)
    assert len(fired["active"]) == 1
    alert = fired["active"][0]
    assert alert["tier"] == "primary"
    assert alert["suggestion"] == "Shift heavy work to Claude Code until Friday."
    again = evaluate_alerts(database, timezone="UTC", now=NOW)
    assert len(again["fired"]) == 1
    assert again["fired"][alert["id"]]["at"] == fired["fired"][alert["id"]]["at"]
    assert len(again["active"]) == 1


def test_escalation_is_opt_in_and_stale_samples_do_not_alert(tmp_path: Path):
    database = _database(tmp_path)
    resets = iso(NOW + timedelta(days=4))
    with connect(database) as connection:
        _quota(connection, provider="grok", pct=98, resets_at=resets, label="Grok Build weekly")
        _samples(connection, [
            pace("grok", "weekly", 88, NOW - timedelta(minutes=30), resets),
            pace("grok", "weekly", 98, NOW - timedelta(minutes=1), resets),
        ])
    primary = evaluate_alerts(database, timezone="UTC", now=NOW)
    assert [item["tier"] for item in primary["active"]] == ["primary"]
    _stored_preferences(database, escalate=True)
    both = evaluate_alerts(database, timezone="UTC", now=NOW)
    assert sorted(item["tier"] for item in both["active"]) == ["escalate", "primary"]

    with connect(database) as connection:
        _samples(connection, [
            pace("grok", "weekly", 90, NOW - timedelta(minutes=20), resets),
            pace("grok", "weekly", 98, NOW - timedelta(minutes=11), resets),
        ])
    stale = evaluate_alerts(database, timezone="UTC", now=NOW)
    assert stale["active"] == []


def test_quiet_hours_hold_unless_run_dry_is_within_two_hours(tmp_path: Path):
    database = _database(tmp_path)
    night = datetime(2026, 10, 5, 3, 0, tzinfo=UTC)
    resets = iso(datetime(2026, 10, 9, 3, 0, tzinfo=UTC))
    with connect(database) as connection:
        _quota(connection, provider="grok", pct=90, resets_at=resets, label="Grok Build weekly", polled_at=iso(night))
        _samples(connection, [
            pace("grok", "weekly", 89, night - timedelta(minutes=56), resets),
            pace("grok", "weekly", 90, night - timedelta(minutes=4), resets),
        ])
    held = evaluate_alerts(database, timezone="UTC", now=night)
    assert held["active"] == []
    assert held["pending"]

    morning = datetime(2026, 10, 5, 8, 0, tzinfo=UTC)
    with connect(database) as connection:
        _samples(connection, [
            pace("grok", "weekly", 89, morning - timedelta(minutes=56), resets),
            pace("grok", "weekly", 90, morning - timedelta(minutes=4), resets),
        ])
    delivered = evaluate_alerts(database, timezone="UTC", now=morning)
    assert len(delivered["active"]) == 1
    assert delivered["pending"] == {}

    urgent_path = tmp_path / "urgent.db"
    initialize(urgent_path)
    with connect(urgent_path) as connection:
        _quota(connection, provider="grok", pct=90, resets_at=resets, label="Grok Build weekly", polled_at=iso(night))
        _samples(connection, [
            pace("grok", "weekly", 80, night - timedelta(minutes=30), resets),
            pace("grok", "weekly", 90, night - timedelta(minutes=1), resets),
        ])
    urgent = evaluate_alerts(urgent_path, timezone="UTC", now=night)
    assert len(urgent["active"]) == 1


def test_override_raises_the_threshold_and_dismiss_hides_the_banner(tmp_path: Path):
    database = _database(tmp_path)
    resets = iso(NOW + timedelta(days=4))
    with connect(database) as connection:
        _quota(connection, provider="grok", pct=92, resets_at=resets, label="Grok Build weekly")
        _samples(connection, [
            pace("grok", "weekly", 80, NOW - timedelta(minutes=30), resets),
            pace("grok", "weekly", 92, NOW - timedelta(minutes=1), resets),
        ])
    _stored_preferences(database, overrides={"grok": 95})
    skipped = evaluate_alerts(database, timezone="UTC", now=NOW)
    assert skipped["active"] == []
    _stored_preferences(database)
    fired = evaluate_alerts(database, timezone="UTC", now=NOW)
    assert len(fired["active"]) == 1
    hidden = dismiss_alert(database, fired["active"][0]["id"])
    assert hidden["alerts"] == []


def test_majority_model_is_named_in_the_suggestion(tmp_path: Path):
    database = _database(tmp_path)
    resets = iso(NOW + timedelta(days=4))
    claude_reset = iso(NOW + timedelta(days=2))
    with connect(database) as connection:
        _quota(connection, provider="grok", pct=90, resets_at=resets, label="Grok Build weekly")
        _quota(connection, provider="claude-code", pct=10, resets_at=claude_reset, label="Claude weekly window")
        for row in (
            pace("grok", "weekly", 80, NOW - timedelta(minutes=30), resets),
            pace("grok", "weekly", 90, NOW - timedelta(minutes=1), resets),
            pace("claude-code", "weekly", 9.5, NOW - timedelta(minutes=30), claude_reset),
            pace("claude-code", "weekly", 10, NOW - timedelta(minutes=1), claude_reset),
        ):
            connection.execute(
                "INSERT INTO quota_pace_samples(provider_key, limit_key, pct, resets_at, sampled_at) VALUES (?,?,?,?,?)",
                (row["provider_key"], row["limit_key"], row["pct"], row["resets_at"], row["sampled_at"]),
            )
        for index in range(3):
            upsert_usage_event(connection, UsageEvent(
                source="claude_local",
                tool_key="claude-code",
                model_key="claude-opus-5",
                occurred_at=iso(NOW - timedelta(hours=1)),
                session_id="s",
                project=None,
                input_tokens=10,
                cached_input_tokens=0,
                cache_write_tokens=0,
                cache_write_1h_tokens=0,
                output_tokens=10,
                reasoning_tokens=None,
                cost_usd=None,
                computed_cost_usd=0.01,
                raw_id=f"claude:{index}",
                ingested_at=iso(NOW),
                is_exact=True,
            ))
    state = evaluate_alerts(database, timezone="UTC", now=NOW)
    assert state["active"][0]["suggestion"] == "Shift heavy work to Claude Opus 5 until Friday."


def _model_database(tmp_path: Path, events: list[tuple[str, datetime]]) -> Path:
    database = _database(tmp_path)
    resets = iso(NOW + timedelta(days=4))
    claude_reset = iso(NOW + timedelta(days=2))
    with connect(database) as connection:
        _quota(connection, provider="grok", pct=90, resets_at=resets, label="Grok Build weekly")
        _quota(connection, provider="claude-code", pct=10, resets_at=claude_reset, label="Claude weekly window")
        for row in (
            pace("grok", "weekly", 80, NOW - timedelta(minutes=30), resets),
            pace("grok", "weekly", 90, NOW - timedelta(minutes=1), resets),
            pace("claude-code", "weekly", 9.5, NOW - timedelta(minutes=30), claude_reset),
            pace("claude-code", "weekly", 10, NOW - timedelta(minutes=1), claude_reset),
        ):
            connection.execute(
                "INSERT INTO quota_pace_samples(provider_key, limit_key, pct, resets_at, sampled_at) VALUES (?,?,?,?,?)",
                (row["provider_key"], row["limit_key"], row["pct"], row["resets_at"], row["sampled_at"]),
            )
        for index, (model_key, occurred) in enumerate(events):
            upsert_usage_event(connection, UsageEvent(
                source="claude_local",
                tool_key="claude-code",
                model_key=model_key,
                occurred_at=iso(occurred),
                session_id="s",
                project=None,
                input_tokens=10,
                cached_input_tokens=0,
                cache_write_tokens=0,
                cache_write_1h_tokens=0,
                output_tokens=10,
                reasoning_tokens=None,
                cost_usd=None,
                computed_cost_usd=0.01,
                raw_id=f"claude:{index}",
                ingested_at=iso(NOW),
                is_exact=True,
            ))
    return database


def _suggestion_for_models(tmp_path: Path, events: list[tuple[str, datetime]]) -> str:
    database = _model_database(tmp_path, events)
    return evaluate_alerts(database, timezone="UTC", now=NOW)["active"][0]["suggestion"]


def test_model_lookup_waits_for_a_suggestion_and_runs_once_even_when_empty(tmp_path: Path):
    database = _database(tmp_path)
    resets = iso(NOW + timedelta(days=4))
    other_reset = iso(NOW + timedelta(days=2))
    _stored_preferences(database, escalate=True)
    with patch("spend_app.capacity_forecast.majority_model_names", return_value={}) as lookup:
        assert not evaluate_alerts(database, timezone="UTC", now=NOW)["active"]
        with connect(database) as connection:
            _arm(
                connection, provider="grok", pct=98, resets_at=resets, start_pct=88,
                start=NOW - timedelta(minutes=30), end=NOW, label="Grok weekly",
            )
        alone = evaluate_alerts(database, timezone="UTC", now=NOW)
        assert len(alone["active"]) == 2
        assert all(item["suggestion"].startswith("Ease off") for item in alone["active"])
        lookup.assert_not_called()

        with connect(database) as connection:
            _quota(connection, provider="claude-code", pct=10, resets_at=other_reset)
            _samples(connection, [
                pace("grok", "weekly", 88, NOW - timedelta(minutes=30), resets),
                pace("grok", "weekly", 98, NOW, resets),
                pace("claude-code", "weekly", 10, NOW - timedelta(minutes=30), other_reset),
                pace("claude-code", "weekly", 10, NOW, other_reset),
            ])
        again = evaluate_alerts(database, timezone="UTC", now=NOW)
        lookup.assert_called_once()
        assert again["fired"] == alone["fired"]
        expected = "Shift heavy work to Claude Code until Friday."
        assert [item["suggestion"] for item in again["active"]] == [expected, expected]


def test_deferred_model_lookup_keeps_the_first_pass_cutoff_until_the_minute_changes(tmp_path: Path):
    edge = NOW - timedelta(days=1) + timedelta(seconds=10)
    database = _model_database(tmp_path, [("claude-opus-5", edge)])
    _stored_preferences(database, threshold=95)
    with patch("spend_app.capacity_forecast._compute_majority_model_names") as group:
        assert not evaluate_alerts(database, timezone="UTC", now=NOW)["active"]
        group.assert_not_called()
    _stored_preferences(database)
    fired = evaluate_alerts(database, timezone="UTC", now=NOW + timedelta(seconds=30))
    assert fired["active"][0]["suggestion"] == "Shift heavy work to Claude Opus 5 until Friday."
    refreshed = evaluate_alerts(database, timezone="UTC", now=NOW + timedelta(minutes=1))
    assert refreshed["active"][0]["suggestion"] == "Shift heavy work to Claude Code until Friday."


def test_most_used_model_is_named_without_a_strict_majority(tmp_path: Path):
    recent = NOW - timedelta(hours=1)
    suggestion = _suggestion_for_models(tmp_path, [
        ("claude-opus-5", recent),
        ("claude-opus-5", recent),
        ("claude-opus-5", recent),
        ("claude-sonnet-4", recent),
        ("claude-sonnet-4", recent),
        ("claude-haiku-4", recent),
        ("claude-haiku-4", recent),
    ])
    assert suggestion == "Shift heavy work to Claude Opus 5 until Friday."


def test_tied_models_keep_the_subscription_name(tmp_path: Path):
    recent = NOW - timedelta(hours=1)
    suggestion = _suggestion_for_models(tmp_path, [
        ("claude-opus-5", recent),
        ("claude-opus-5", recent),
        ("claude-sonnet-4", recent),
        ("claude-sonnet-4", recent),
    ])
    assert suggestion == "Shift heavy work to Claude Code until Friday."


def test_model_choice_ignores_events_older_than_a_day(tmp_path: Path):
    suggestion = _suggestion_for_models(tmp_path, [
        ("claude-sonnet-4", NOW - timedelta(hours=30)),
        ("claude-sonnet-4", NOW - timedelta(hours=30)),
        ("claude-sonnet-4", NOW - timedelta(hours=30)),
        ("claude-sonnet-4", NOW - timedelta(hours=30)),
        ("claude-opus-5", NOW - timedelta(hours=1)),
    ])
    assert suggestion == "Shift heavy work to Claude Opus 5 until Friday."


def test_stored_preferences_are_on_the_summary(tmp_path: Path):
    database = tmp_path / "http.db"
    settings = Settings(
        database_path=database,
        pricing_path=ROOT / "pricing",
        anthropic_admin_key=None,
        openai_admin_key=None,
        timezone="UTC",
        cache_hit_threshold=0.75,
        over_routing_token_ceiling=40000,
    )
    initialize(database)
    _stored_preferences(
        database, threshold=85, escalate=True, quietStart="23:00", quietEnd="06:30", overrides={"cursor": 88}
    )
    client = local_client(create_app(settings, enable_scheduler=False), settings.database_path)
    summary = client.get("/api/spend/summary").json()
    assert summary["capacityForecast"]["preferences"]["threshold"] == 85
    assert summary["capacityForecast"]["preferences"]["overrides"]["cursor"] == 88
    assert summary["capacityForecast"]["preferences"]["escalate"] is True
