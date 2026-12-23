"""What the app says about a plan: its name, its price, and which limits it has.

A new user's cards once read "Claude Max", "ChatGPT Pro" and "SuperGrok Heavy" whatever they
paid for, and a plan without a five-hour limit counted as one whose limit could not be read.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from spend_app import aggregate, limits, setup_checks, sync
from spend_app import quotas as q
from spend_app.db import connect, initialize
from spend_app.subscriptions import add_subscription

NOW = datetime(2026, 12, 22, 18, 0, tzinfo=UTC)
WEEK_RESET = NOW + timedelta(days=3)


@pytest.fixture(autouse=True)
def no_cached_readings():
    with limits._CACHE_LOCK:
        limits._CACHE.clear()
    yield
    with limits._CACHE_LOCK:
        limits._CACHE.clear()


def claude_profile(folder: Path, *, five_hour="absent", tier="default_claude_max_20x", extra_limits=()) -> Path:
    usage = {"seven_day": {"utilization": 41, "resets_at": WEEK_RESET.isoformat()},
             "limits": [{"kind": "weekly_scoped", "group": "weekly", "percent": 12, "resets_at": WEEK_RESET.isoformat(),
                         "scope": {"model": {"display_name": "Fable"}}}, *extra_limits]}
    if five_hour != "absent":
        usage["five_hour"] = five_hour
    path = folder / ".claude.json"
    path.write_text(json.dumps({
        "oauthAccount": {"accountUuid": "account-1", "organizationRateLimitTier": tier},
        "cachedUsageUtilization": {"fetchedAtMs": int(NOW.timestamp() * 1000), "accountUuid": "account-1", "utilization": usage},
    }), encoding="utf-8")
    return path


def claude_samples(path: Path) -> dict:
    reading = limits.claude_cached_usage(path, key="claude-code", now=NOW)
    return {s.limit_key: s for s in q.claude_quota_samples(reading, source="claude_code_cache")}


def claude_card(db: Path, at=NOW) -> dict:
    with connect(db) as connection:
        rows = aggregate._load_quota_rows(connection, now=at)
    return next(c for c in aggregate._capacity_from_rows(rows, now=at, month_to_date={}) if c["providerKey"] == "claude-code")


def store(db: Path, samples: dict, at: datetime) -> None:
    q.poll_quotas(db, collectors={"claude-code": lambda: list(samples.values())}, now=lambda: at.isoformat())


# ---- a plan without a five-hour limit ----

@pytest.mark.parametrize("five_hour", ["absent", None])
def test_claude_ultra_without_a_five_hour_limit_shows_its_weekly_limits_only(tmp_path, five_hour):
    samples = claude_samples(claude_profile(tmp_path, five_hour=five_hour))
    assert samples["5h"].reason == q.NO_SESSION_LIMIT
    db = tmp_path / "spend.sqlite3"
    initialize(db)
    store(db, samples, NOW)
    card = claude_card(db)
    assert [(row["limitKey"], row["pct"], row["isPrimary"]) for row in card["rows"]] == [
        ("weekly", 41, True), ("weekly-fable", 12, False)]
    assert card["primaryPct"] == 41
    assert not any(row["unit"] == "unavailable" for row in card["rows"])  # nothing left to call the forecast unknown
    shown = next(p for p in limits.snapshot_limits(db, now=NOW)["providers"] if p["key"] == "claude-code")
    assert {window["key"] for window in shown["windows"]} == {"weekly", "weekly-fable"}


@pytest.mark.parametrize("five_hour, listed", [
    ({"resets_at": NOW.isoformat()}, ()),                 # there, but without a number
    ("absent", ({"kind": "session", "percent": None},)),
])
def test_an_unreadable_five_hour_limit_is_still_reported_as_missing(tmp_path, five_hour, listed):
    samples = claude_samples(claude_profile(tmp_path, five_hour=five_hour, extra_limits=listed))
    assert samples["5h"].unit == "unavailable" and samples["5h"].reason != q.NO_SESSION_LIMIT
    db = tmp_path / "spend.sqlite3"
    initialize(db)
    store(db, samples, NOW)
    assert [row["limitKey"] for row in claude_card(db)["rows"] if row["unit"] == "unavailable"] == ["5h"]


def test_a_max_reading_does_not_outlive_the_move_to_ultra(tmp_path):
    db = tmp_path / "spend.sqlite3"
    initialize(db)
    reset = NOW + timedelta(hours=4)
    store(db, claude_samples(claude_profile(tmp_path, five_hour={"utilization": 97, "resets_at": reset.isoformat()})), NOW)
    assert claude_card(db)["primaryPct"] == 97
    later = NOW + timedelta(minutes=5)
    store(db, claude_samples(claude_profile(tmp_path)), later)
    assert [row["limitKey"] for row in claude_card(db, later)["rows"]] == ["weekly", "weekly-fable"]


def test_the_collectors_own_guard_lets_the_missing_limit_through(tmp_path, monkeypatch):
    """The app's own poll keeps a reading whose window is still open when a check fails. This is no failure."""
    db = tmp_path / "spend.sqlite3"
    initialize(db)
    current = {}
    monkeypatch.setattr(q, "default_quota_collectors", lambda *_a, **_k: {"claude-code": lambda: list(current["samples"].values())})

    def poll(at):
        with limits._CACHE_LOCK:
            limits._CACHE.clear()
        q.poll_quotas(db, now=lambda: at.isoformat(), lanes=q.QuotaLaneScheduler())

    reset = NOW + timedelta(hours=4)
    current["samples"] = claude_samples(claude_profile(tmp_path, five_hour={"utilization": 97, "resets_at": reset.isoformat()}))
    poll(NOW)
    assert claude_card(db)["primaryPct"] == 97
    later = NOW + timedelta(minutes=5)
    # A check that failed keeps the reading ...
    failed = {**current["samples"], "5h": q._unavailable("claude-code", "5h", "Claude 5-hour window", "x", "No answer.")}
    current["samples"] = failed
    poll(later)
    assert claude_card(db, later)["primaryPct"] == 97
    # ... and a plan without the limit ends it.
    current["samples"] = claude_samples(claude_profile(tmp_path))
    poll(later + timedelta(minutes=5))
    assert [row["limitKey"] for row in claude_card(db, later + timedelta(minutes=5))["rows"]] == ["weekly", "weekly-fable"]


def test_claude_desktops_history_without_a_five_hour_value_is_the_same(tmp_path):
    path = tmp_path / "plan-usage-history.json"
    path.write_text(json.dumps({"samples": [{"t": int(NOW.timestamp() * 1000), "u": {"fh": None, "sd": 20}}]}), encoding="utf-8")
    reading = limits._claude_desktop_limits_uncached(path, now=NOW)
    assert reading["noSessionLimit"] is True and "plan" not in reading
    path.write_text(json.dumps({"samples": [{"t": int(NOW.timestamp() * 1000), "u": {"fh": 0, "sd": 20}}]}), encoding="utf-8")
    assert "noSessionLimit" not in limits._claude_desktop_limits_uncached(path, now=NOW)


def test_an_older_hubs_row_for_the_missing_limit_is_left_out_and_the_weekly_one_leads():
    week = {"limitKey": "weekly", "label": "Claude weekly window", "pct": 41.0, "unit": "pct",
            "resetsAt": WEEK_RESET.isoformat(), "isPrimary": False}
    none = {"limitKey": "5h", "label": f"Claude 5-hour window — {q.NO_SESSION_LIMIT}", "pct": None, "unit": "unavailable",
            "resetsAt": None, "isPrimary": True}
    hub = {"capacity": [{"providerKey": "claude-code", "isPayg": False, "primaryPct": None, "peakPct": None, "rows": [none, week]}]}
    card = sync._mask_expired_hub_quotas(hub, NOW)["capacity"][0]
    assert [row["limitKey"] for row in card["rows"]] == ["weekly"]
    assert card["primaryPct"] == card["peakPct"] == 41.0 and card["rows"][0]["isPrimary"]
    assert hub["capacity"][0]["rows"] == [none, week] and week["isPrimary"] is False  # the cached copy is untouched


# ---- the plan's name ----

def cards(db: Path) -> dict:
    with connect(db) as connection:
        rows = aggregate._load_quota_rows(connection, now=NOW)
        found = aggregate._capacity_from_rows(rows, now=NOW, month_to_date={})
        aggregate._name_plans(found, connection, NOW)
    return {card["providerKey"]: card["plan"] for card in found}


def test_a_new_users_cards_claim_no_plan(tmp_path):
    db = tmp_path / "spend.sqlite3"
    initialize(db)
    named = cards(db)
    assert {named[key] for key in ("claude-code", "codex", "grok", "opencode", "muse", "antigravity")} == {None}
    assert named["openrouter"] == "Pay as you go"


def test_a_card_takes_the_recorded_plan_then_the_reported_one(tmp_path, monkeypatch):
    db = tmp_path / "spend.sqlite3"
    initialize(db)
    limits._cached("claude_quota_poll", 10, lambda: ({"plan": "Claude Pro"}, "claude_code_cache"))
    limits._cached("codex_quota_poll:codex-work:db:scope", 10, lambda: {"plan": "ChatGPT Business"})
    limits._cached("codex_quota_poll:codex:db:scope", 10, lambda: {"plan": "ChatGPT Plus"})
    limits._cached("grok_quota_poll", 10, lambda: {"plan": "Grok"})
    assert {key: cards(db)[key] for key in ("claude-code", "codex", "grok")} == {
        "claude-code": "Claude Pro", "codex": "ChatGPT Plus", "grok": None}
    with connect(db) as connection:
        for name, start, end in (("My ChatGPT", "2026-12-01", None), ("Last year's", "2025-01-01", "2025-12-31")):
            add_subscription(connection, tool_key="codex", name=name, amount_usd=20.0, cadence="monthly", start_date=start, end_date=end)
        for name in ("Personal", "Work"):
            add_subscription(connection, tool_key="claude-code", name=name, amount_usd=20.0, cadence="monthly",
                             start_date="2026-12-01", end_date=None)
    # Two recorded Claude plans: nothing says which one this card is, so the tool's own word stands.
    assert (cards(db)["codex"], cards(db)["claude-code"]) == ("My ChatGPT", "Claude Pro")


@pytest.mark.parametrize("tier, name, price", [
    ("default_claude_max_20x", "Claude Ultra", 200.0),
    ("default_claude_max_5x", "Claude Max", 100.0),
    ("default_claude_pro", "Claude Pro", 20.0),
])
def test_claude_plans_use_todays_names_and_prices(tmp_path, monkeypatch, tier, name, price):
    from spend_app import claude_accounts

    claude_profile(tmp_path, tier=tier)
    monkeypatch.setattr(setup_checks.Path, "home", lambda: tmp_path)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    assert claude_accounts.plan_name({"oauthAccount": {"organizationRateLimitTier": tier}}) == name
    assert setup_checks._plan_hint("claude-code") == (name, price, "From the account tier Claude Code records")


def test_a_plan_sold_at_several_prices_is_suggested_without_one():
    limits._cached("codex_quota_poll:codex:db:scope", 10, lambda: {"plan": "ChatGPT Pro"})
    name, price, basis = setup_checks._plan_hint("codex")
    assert (name, price) == ("ChatGPT Pro", None) and basis.endswith("enter your price")
    limits._CACHE.clear()
    limits._cached("codex_quota_poll:codex:db:scope", 10, lambda: {"plan": "ChatGPT Plus"})
    assert setup_checks._plan_hint("codex")[:2] == ("ChatGPT Plus", 20.0)


def test_preset_keys_other_computers_send_still_resolve():
    from spend_app.setup_wizard import SUBSCRIPTION_PRESETS

    presets = {item["key"]: (item["name"], item["amount_usd"]) for item in SUBSCRIPTION_PRESETS}
    assert len(presets) == len(SUBSCRIPTION_PRESETS)
    assert {"claude_max_20x", "claude_max", "claude_pro", "codex_pro", "codex_plus", "grok_heavy", "grok_super",
            "zai_coding", "opencode_go", "opencode_go_plus", "google_ai_ultra", "google_ai_pro", "muse_power"} <= presets.keys()
    assert presets["claude_max_20x"] == ("Claude Ultra", 200.0) and presets["claude_max"] == ("Claude Max", 100.0)
