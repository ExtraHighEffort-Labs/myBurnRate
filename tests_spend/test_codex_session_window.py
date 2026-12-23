"""Codex's five-hour window: optional, but a full one means Codex is not available.

ChatGPT Plus and Business Standard need room in both windows; Pro has only the weekly one.
"""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from spend_app import aggregate, codex_quota as cq, limits, quotas as q
from spend_app.db import connect, initialize

NOW = datetime(2026, 12, 22, 18, 0, tzinfo=UTC)
WEEK_RESET = NOW + timedelta(days=5)
SESSION_RESET = NOW + timedelta(hours=2)


def reading(*, weekly=30.0, session: dict | None = None, at=NOW, swap=False) -> dict:
    windows = [{"used_percent": weekly, "window_minutes": 10080, "resets_at": WEEK_RESET.timestamp()}]
    if session is not None:
        windows.insert(0, {"used_percent": 100.0, "window_minutes": 300,
                           "resets_at": SESSION_RESET.timestamp(), **session})
    if swap:
        windows.reverse()
    names = ("primary", "secondary")
    return {"timestamp": at.isoformat(), "payload": {"type": "token_count", "rate_limits": {
        "limit_id": "codex", "plan_type": "plus", **dict(zip(names, windows))}}}


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A real sessions folder and a real database, with a clock the test moves."""
    home = tmp_path / "codex"
    (home / "sessions").mkdir(parents=True)
    monkeypatch.setenv("CODEX_HOME", str(home))
    clock = [NOW]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    for module in (limits, q, cq):
        monkeypatch.setattr(module, "datetime", Clock)
    db = tmp_path / "spend.sqlite3"
    initialize(db)

    class World:
        path = db

        def write(self, *events, name="session"):
            (home / "sessions" / f"{name}.jsonl").write_text(
                "\n".join(json.dumps(event) for event in events), encoding="utf-8")

        def poll(self, at=None):
            clock[0] = at or clock[0]
            q.poll_quotas(db, collectors={"codex": lambda: q.codex_quota_samples(
                limits._codex_limits(), source="codex_local_telemetry", now=clock[0])},
                now=lambda: clock[0].isoformat())

        def rows(self, at=None):
            clock[0] = at or clock[0]
            with connect(db) as connection:
                return {row["limit_key"]: row for row in cq.read_rows(connection, now=clock[0])
                        if row["provider_key"] == "codex"}

    return World()


@pytest.mark.parametrize("swap", [False, True])
def test_both_windows_are_read_whichever_comes_first(swap):
    _, seen = cq.observation(reading(session={"used_percent": 100}, swap=swap), NOW)
    assert (seen["primary"]["window_minutes"], seen["primary"]["used_percent"]) == (10080, 30)
    assert (seen["secondary"]["window_minutes"], seen["secondary"]["used_percent"]) == (300, 100)


def test_a_weekly_only_plan_is_unchanged(world):
    world.write(reading(weekly=30))
    world.poll()
    assert list(world.rows()) == ["weekly"]
    assert world.rows()["weekly"]["pct"] == 30


def test_a_full_five_hour_window_is_stored_next_to_the_weekly_one(world):
    world.write(reading(weekly=30, session={"used_percent": 100}))
    world.poll()
    rows = world.rows()
    assert rows["weekly"]["pct"] == 30
    assert rows["5h"]["pct"] == 100
    assert rows["5h"]["label"] == "Codex 5-hour window"
    assert cq.timestamp(rows["5h"]["resets_at"]) == SESSION_RESET
    shown = next(p for p in limits.snapshot_limits(world.path)["providers"] if p["key"] == "codex")
    assert {w["key"]: w["usedPct"] for w in shown["windows"]} == {"weekly": 30, "5h": 100}


@pytest.mark.parametrize("session", [
    {"used_percent": None},                   # listed, but it says nothing
    {"used_percent": 0, "resets_at": None},   # not started
    {"used_percent": 0, "resets_at": (NOW - timedelta(minutes=1)).timestamp()},
])
def test_an_idle_five_hour_window_is_no_limit(session):
    _, seen = cq.observation(reading(session=session), NOW)
    assert "secondary" not in seen and seen["primary"]["used_percent"] == 30


@pytest.mark.parametrize("session", [
    {"used_percent": 80, "resets_at": None},
    {"used_percent": 101},
    {"used_percent": 80, "resets_at": (NOW + timedelta(hours=9)).timestamp()},
])
def test_a_used_but_unreadable_five_hour_window_leaves_codex_unknown(session):
    """Better "unknown" than telling someone Codex has room when it may be blocked."""
    assert cq.observation(reading(session=session), NOW) is None


def test_a_window_that_has_just_started_allows_for_clock_differences():
    started = {"used_percent": 1, "resets_at": (NOW + timedelta(hours=5, seconds=40)).timestamp()}
    _, seen = cq.observation(reading(session=started), NOW)
    assert seen["secondary"]["used_percent"] == 1


def test_a_finished_five_hour_window_has_everything_left_again(world):
    world.write(reading(weekly=30, session={"used_percent": 100}))
    world.poll()
    after = world.rows(at=SESSION_RESET + timedelta(minutes=1))
    assert (after["5h"]["pct"], after["5h"]["resets_at"], after["5h"]["unit"]) == (0, None, "pct")
    # The next poll of the same reading says the same, not 100% again.
    world.poll()
    assert (world.rows()["5h"]["pct"], world.rows()["weekly"]["pct"]) == (0, 30)
    # Past six hours the weekly reading is too old to trust, and so is this one.
    old = world.rows(at=NOW + timedelta(hours=7))
    assert old["weekly"]["unit"] == old["5h"]["unit"] == "unavailable"


def test_changing_to_a_plan_without_the_window_removes_it(world):
    world.write(reading(weekly=30, session={"used_percent": 100}))
    world.poll()
    later = NOW + timedelta(minutes=10)
    world.write(reading(weekly=8, at=later), name="after-upgrade")
    world.poll(at=later)
    assert {key: row["pct"] for key, row in world.rows().items()} == {"weekly": 8}
    # And it comes back with the plan.
    again = later + timedelta(minutes=10)
    world.write(reading(weekly=9, session={"used_percent": 4, "resets_at": (again + timedelta(hours=5)).timestamp()},
                        at=again), name="after-downgrade")
    world.poll(at=again)
    assert {key: row["pct"] for key, row in world.rows().items()} == {"weekly": 9, "5h": 4}


def test_nothing_waits_for_the_window_the_plan_no_longer_has(world):
    """Settings and the health view once reported its last reading as stuck for as long as the row existed."""
    from spend_app import freshness, setup_checks

    # A finished window has no reset time any more, so nothing else would drop the old row.
    world.write(reading(weekly=30, session={"used_percent": 97}))
    world.poll()
    world.poll(at=NOW + timedelta(hours=3))
    moved = NOW + timedelta(hours=4)
    world.write(reading(weekly=8, at=moved), name="after-upgrade")
    world.poll(at=moved)
    later = NOW + timedelta(days=2)
    world.write(reading(weekly=10, at=later), name="later")
    world.poll(at=later)
    with connect(world.path) as connection:
        assert {row[0] for row in connection.execute("SELECT DISTINCT limit_key FROM quotas WHERE provider_key='codex'")} == {"weekly", "5h"}
        assert [item for item in freshness._lane_issues(connection, later) if item["key"].startswith("codex")] == []
        assert [row["limit_key"] for row in setup_checks._latest_local_quotas(connection)["codex"]] == ["weekly"]
        # Claude has a five-hour limit of its own and no Codex record.
        assert cq.without_session_limit(connection, ["codex", "claude-code"]) == {"codex"}


def test_a_changed_five_hour_row_is_not_trusted(world):
    world.write(reading(weekly=30, session={"used_percent": 100}))
    world.poll()
    with connect(world.path) as connection:
        connection.execute("UPDATE quotas SET pct = 3 WHERE provider_key = 'codex' AND limit_key = '5h'")
    row = world.rows()["5h"]
    assert (row["pct"], row["unit"]) == (None, "unavailable")
    assert row["label"].startswith("Codex 5-hour window — ")


def test_a_reading_that_goes_missing_does_not_leave_a_stale_five_hour_row(world):
    world.write(reading(weekly=30, session={"used_percent": 20}))
    world.poll()
    for path in (Path(world.path).parent / "codex" / "sessions").glob("*.jsonl"):
        path.write_text("", encoding="utf-8")
    world.poll(at=NOW + timedelta(minutes=5))
    rows = world.rows()
    assert rows["weekly"]["unit"] == "unavailable"
    assert "5h" not in rows or rows["5h"]["unit"] == "pct"


def test_an_extra_codex_account_has_its_own_five_hour_reading():
    payload = {"status": "exact", "poolId": "codex", "observedAt": NOW.isoformat(), "scope": "second",
               "windows": [{"key": "weekly", "windowMinutes": 10080, "usedPct": 12, "resetAt": WEEK_RESET.isoformat()},
                           {"key": "5h", "windowMinutes": 300, "usedPct": 90, "resetAt": SESSION_RESET.isoformat()}]}
    samples = q.codex_quota_samples(payload, source="codex_local_telemetry", now=NOW, provider_key="codex-2")
    assert [(s.provider_key, s.limit_key, s.pct, s.pool_id, s.scope) for s in samples] == [
        ("codex-2", "weekly", 12, "codex", "second"), ("codex-2", "5h", 90, "codex", "second")]
    keys = {cq.meta_key(provider, limit) for provider in ("codex", "codex-2") for limit in ("weekly", "5h")}
    assert len(keys) == 4 and cq.KEY in keys  # the stored weekly key has not moved
    assert all(asdict(s)["observed_at"] == NOW.isoformat() for s in samples)


def _synced(limit, pct, reset, unit="pct"):
    return {"provider_key": "codex", "limit_key": limit, "source": "sync:laptop", "unit": unit, "pct": pct, "used": None,
            "allowance": None, "resets_at": reset and reset.isoformat(), "polled_at": NOW.isoformat(), "label": limit}


def test_another_computers_finished_five_hour_window_is_dropped():
    rows = [_synced("weekly", 30, WEEK_RESET), _synced("5h", 100, SESSION_RESET), ]
    cq.mask_expired_synced(rows, NOW)
    assert {row["limit_key"]: row["pct"] for row in rows} == {"weekly": 30, "5h": 100}
    cq.mask_expired_synced(rows, SESSION_RESET + timedelta(seconds=1))
    assert {row["limit_key"]: row["pct"] for row in rows} == {"weekly": 30}


def test_a_hubs_finished_five_hour_window_is_dropped():
    from spend_app.sync import _mask_expired_hub_quotas

    def row(key, pct, reset, unit="pct"):
        return {"limitKey": key, "label": key, "pct": pct, "unit": unit, "resetsAt": reset, "isPrimary": key == "weekly"}

    week = row("weekly", 30, WEEK_RESET.isoformat())
    card = {"providerKey": "codex", "primaryPct": 30, "rows": [week, row("5h", 100, SESSION_RESET.isoformat())]}
    second = {"providerKey": "codex-2", "primaryPct": 30, "rows": [week, row("5h", None, None, "unavailable")]}
    before = _mask_expired_hub_quotas({"capacity": [card, second]}, NOW)["capacity"]
    assert [[r["limitKey"] for r in c["rows"]] for c in before] == [["weekly", "5h"], ["weekly"]]
    after = _mask_expired_hub_quotas({"capacity": [card, second]}, SESSION_RESET + timedelta(seconds=1))["capacity"]
    assert [[r["limitKey"] for r in c["rows"]] for c in after] == [["weekly"], ["weekly"]]
    assert after[0]["primaryPct"] == 30 and len(card["rows"]) == 2


def test_the_weekly_window_stays_codexs_main_one():
    for key in ("codex", "codex-2"):
        assert aggregate._capacity_limit_rank(key, "weekly") < aggregate._capacity_limit_rank(key, "5h")
