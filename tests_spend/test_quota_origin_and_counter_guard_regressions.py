"""Strict regression and fuzz tests for synced quota origins, stale undated rows, and Codex counter guards."""

from __future__ import annotations

import copy
import itertools
import random
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from spend_app import aggregate, codex_quota, hud_data, limits, sync
from spend_app.adapters import codex_append, event_identity
from spend_app.adapters.codex_records import RolloutState
from spend_app.adapters.common import UsageRow, stable_id
from spend_app.adapters.usage_repair import read_meta, write_meta
from spend_app.db import connect, initialize, prune_quotas, upsert_quota

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 15, 14, 35, tzinfo=UTC)
RESET = NOW + timedelta(days=1, hours=2, minutes=25)


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def quota_row(
    *,
    provider_key: str = "claude-code",
    limit_key: str = "weekly",
    label: str = "Claude weekly window",
    unit: str = "pct",
    pct: float | None = 50.0,
    used: float | None = None,
    resets_at: str | None = None,
    source: str = "sync:pc-a:claude_code_cache",
    is_payg: int = 0,
    polled_at: str | None = None,
    observed_at: str | None = None,
) -> dict:
    return {
        "provider_key": provider_key,
        "limit_key": limit_key,
        "label": label,
        "used": used,
        "allowance": None,
        "unit": unit,
        "pct": pct,
        "resets_at": resets_at,
        "source": source,
        "is_payg": is_payg,
        "polled_at": polled_at or iso(NOW),
        "observed_at": observed_at,
    }


def _insert_quota(conn: sqlite3.Connection, item: dict) -> None:
    upsert_quota(
        conn,
        provider_key=item["provider_key"],
        limit_key=item["limit_key"],
        label=item["label"],
        unit=item["unit"],
        source=item["source"],
        polled_at=item["polled_at"],
        used=item.get("used"),
        allowance=item.get("allowance"),
        pct=item.get("pct"),
        resets_at=item.get("resets_at"),
        is_payg=item.get("is_payg"),
        observed_at=item.get("observed_at"),
    )


# ---- 1. Python vs SQL quota_origin parity ----


@pytest.mark.parametrize(
    "source,limit_key,expected",
    [
        ("", "weekly", ""),
        (None, "weekly", ""),
        ("claude_code_cache", "weekly", ""),
        ("claude_desktop_history", "weekly", ""),
        ("openrouter_credits_api", "balance", "openrouter_credits_api"),
        ("sync:shop-computer-3cd4", "weekly", "sync:shop-computer-3cd4"),
        ("sync:shop-computer-3cd4:claude_code_cache", "weekly", "sync:shop-computer-3cd4"),
        ("sync:shop-computer-3cd4:claude_desktop_history", "weekly", "sync:shop-computer-3cd4"),
        ("sync:a:b:c", "weekly", "sync:a"),
        ("sync:a:b", "weekly", "sync:a"),
        ("sync::empty_machine", "weekly", "sync::empty_machine"),
        ("sync:laptop:deepseek_balance_api", "balance", "sync:laptop"),
        ("sync:studio:deepseek_balance_api", "balance", "sync:studio"),
    ],
)
def test_quota_origin_python_and_sql_match_exactly(source, limit_key, expected):
    assert codex_quota.quota_origin(source, limit_key) == expected
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE quotas(source TEXT, limit_key TEXT)")
    conn.execute("INSERT INTO quotas VALUES(?, ?)", (source or "", limit_key))
    (sql_val,) = conn.execute(f"SELECT {codex_quota.QUOTA_ORIGIN_SQL} FROM quotas").fetchone()
    assert sql_val == expected


# ---- 2. Retired collector ghost row on hub (exact production reproduction) ----


@pytest.mark.parametrize("bulk_rows", [0, 250], ids=["small_db_<=200", "large_db_>200"])
def test_retired_claude_desktop_history_row_never_poisons_hub_freshness(tmp_path: Path, bulk_rows: int):
    """Exact reproduction of burnrate_hub.db: Oct 19 claude_desktop_history (resets_at=None, observed_at=None)
    must not disable observed_at ranking or let idle shop_computer beat fresh MyDesktop."""
    hub = tmp_path / "hub.db"
    initialize(hub)

    # Seed the exact scenario seen in production across all three machines.
    scenario = [
        # Retired collectors from 2 months ago on the same machines.
        quota_row(
            pct=78.0,
            resets_at=None,
            source="sync:shop-computer-3cd4:claude_desktop_history",
            polled_at=iso(NOW - timedelta(days=57)),
            observed_at=None,
        ),
        quota_row(
            pct=76.0,
            resets_at=iso(NOW - timedelta(days=55)),
            source="sync:mydesktop-ed05:claude_desktop_history",
            polled_at=iso(NOW - timedelta(days=57)),
            observed_at=None,
        ),
        quota_row(
            pct=45.0,
            resets_at=iso(NOW - timedelta(days=48)),
            source="sync:mydesktop-ed05:traycer_profile",
            polled_at=iso(NOW - timedelta(days=50)),
            observed_at=None,
        ),
        quota_row(
            unit="unavailable",
            pct=None,
            resets_at=None,
            source="sync:shop-computer-3cd4:claude_oauth_usage",
            polled_at=iso(NOW - timedelta(days=47)),
            observed_at=None,
        ),
        # Current live readings: MyDesktop is fresh (61% used), shop_computer is 4d stale (11% used)
        # but polled 76 seconds MORE RECENTLY than MyDesktop.
        quota_row(
            pct=57.0,
            resets_at=iso(RESET),
            source="sync:my-laptop:claude_code_cache",
            polled_at=iso(NOW - timedelta(hours=2)),
            observed_at=iso(NOW - timedelta(hours=14)),
        ),
        quota_row(
            pct=61.0,
            resets_at=iso(RESET),
            source="sync:mydesktop-ed05:claude_code_cache",
            polled_at=iso(NOW - timedelta(minutes=3)),
            observed_at=iso(NOW - timedelta(minutes=7)),
        ),
        quota_row(
            pct=11.0,
            resets_at=iso(RESET),
            source="sync:shop-computer-3cd4:claude_code_cache",
            polled_at=iso(NOW - timedelta(minutes=1)),
            observed_at=iso(NOW - timedelta(days=4)),
        ),
    ]

    with connect(hub) as conn:
        # Optional bulk rows to exercise the SQL ROW_NUMBER() path in latest_raw_rows (> 200 rows).
        for idx in range(bulk_rows):
            _insert_quota(
                conn,
                quota_row(
                    provider_key="grok",
                    limit_key="weekly",
                    label="Grok Build weekly",
                    pct=float(idx % 50),
                    resets_at=iso(RESET),
                    source="sync:mydesktop-ed05:grok_local",
                    polled_at=iso(NOW - timedelta(minutes=10 + idx)),
                ),
            )
        for item in scenario:
            _insert_quota(conn, item)

    # 1. HUD live_snapshot (/api/spend/hud)
    snap = hud_data.live_snapshot(SimpleNamespace(database_path=hub), now=NOW)
    claude_card = next(c for c in snap["capacity"] if c["providerKey"] == "claude-code")
    weekly_hud = next(r for r in claude_card["rows"] if r["limitKey"] == "weekly")
    assert weekly_hud["pct"] == 61.0
    assert weekly_hud["source"] == "sync:mydesktop-ed05:claude_code_cache"
    assert weekly_hud["readingAge"] == {"observedAt": iso(NOW - timedelta(minutes=7)), "state": "fresh"}

    # 2. Direct _capacity_from_rows (/api/spend/summary) across all row permutations
    with connect(hub) as conn:
        loaded = aggregate._load_quota_rows(conn, now=NOW)
    claude_only = [r for r in loaded if r["provider_key"] == "claude-code" and r["limit_key"] == "weekly"]
    for order in itertools.permutations(claude_only):
        cards = aggregate._capacity_from_rows(list(order), now=NOW, month_to_date={}, active={"claude-code"})
        c = next(card for card in cards if card["providerKey"] == "claude-code")
        w = next(row for row in c["rows"] if row["limitKey"] == "weekly")
        assert w["pct"] == 61.0
        assert w["source"] == "sync:mydesktop-ed05:claude_code_cache"
        assert w["readingAge"]["state"] == "fresh"

    # 3. /api/spend/limits snapshot_limits agrees
    lim = limits.snapshot_limits(hub, now=NOW)
    claude_lim = next(p for p in lim["providers"] if p["key"] == "claude-code")
    weekly_lim = next(w for w in claude_lim["windows"] if w["key"] == "weekly")
    assert weekly_lim["usedPct"] == 61.0


def test_offline_decommissioned_machine_undated_row_expires_after_7_days(tmp_path: Path):
    """Even if a DIFFERENT offline machine left an undated claude_desktop_history row >7d ago,
    mask_expired_synced masks it so active machines still rank by observed_at."""
    hub = tmp_path / "hub.db"
    initialize(hub)
    with connect(hub) as conn:
        # Different retired machine whose ONLY row has resets_at=None, observed_at=None, 8 days old.
        _insert_quota(
            conn,
            quota_row(
                pct=78.0,
                resets_at=None,
                source="sync:retired-work-pc:claude_desktop_history",
                polled_at=iso(NOW - timedelta(days=7, seconds=1)),
                observed_at=None,
            ),
        )
        # Active desktop (fresh) vs idle shop PC (4d old, polled later).
        _insert_quota(
            conn,
            quota_row(
                pct=61.0,
                resets_at=iso(RESET),
                source="sync:desktop:claude_code_cache",
                polled_at=iso(NOW - timedelta(minutes=2)),
                observed_at=iso(NOW - timedelta(minutes=5)),
            ),
        )
        _insert_quota(
            conn,
            quota_row(
                pct=11.0,
                resets_at=iso(RESET),
                source="sync:shop:claude_code_cache",
                polled_at=iso(NOW - timedelta(seconds=10)),
                observed_at=iso(NOW - timedelta(days=4)),
            ),
        )
        # Non-Claude undated rows (Antigravity + OpenRouter balance) older than 7d must NOT be masked.
        _insert_quota(
            conn,
            quota_row(
                provider_key="antigravity",
                limit_key="3p-weekly",
                label="Antigravity 3p weekly",
                pct=3.0,
                resets_at=None,
                source="sync:retired-work-pc:antigravity_local_rpc",
                polled_at=iso(NOW - timedelta(days=30)),
            ),
        )
        _insert_quota(
            conn,
            quota_row(
                provider_key="openrouter",
                limit_key="balance",
                label="OpenRouter funds remaining",
                unit="usd",
                pct=None,
                used=42.5,
                resets_at=None,
                source="sync:retired-work-pc:openrouter_credits_api",
                is_payg=1,
                polled_at=iso(NOW - timedelta(days=30)),
            ),
        )

    snap = hud_data.live_snapshot(SimpleNamespace(database_path=hub), now=NOW)
    by_key = {c["providerKey"]: c for c in snap["capacity"]}
    weekly = next(r for r in by_key["claude-code"]["rows"] if r["limitKey"] == "weekly")
    assert weekly["pct"] == 61.0
    assert weekly["source"] == "sync:desktop:claude_code_cache"
    assert weekly["readingAge"]["state"] == "fresh"

    ag = next(r for r in by_key["antigravity"]["rows"] if r["limitKey"] == "3p-weekly")
    assert ag["unit"] == "pct" and ag["pct"] == 3.0

    or_row = next(r for r in by_key["openrouter"]["rows"] if r["limitKey"] == "balance")
    assert or_row["unit"] == "usd" and or_row["used"] == 42.5


def test_undated_claude_row_within_7_days_is_not_masked():
    recent = quota_row(
        pct=40.0,
        resets_at=None,
        source="sync:pc-a:claude_desktop_history",
        polled_at=iso(NOW - timedelta(days=7) + timedelta(seconds=1)),
        observed_at=None,
    )
    stale = quota_row(
        pct=40.0,
        resets_at=None,
        source="sync:pc-b:claude_desktop_history",
        polled_at=iso(NOW - timedelta(days=7, seconds=1)),
        observed_at=None,
    )
    masked = codex_quota.mask_expired_synced([dict(recent), dict(stale)], NOW)
    assert masked[0]["unit"] == "pct" and masked[0]["pct"] == 40.0
    assert masked[1]["unit"] == "unavailable" and masked[1]["pct"] is None


def test_mask_expired_hub_quotas_masks_stale_undated_claude_only():
    payload = {
        "capacity": [
            {
                "providerKey": "claude-code",
                "isPayg": False,
                "rows": [
                    {
                        "limitKey": "weekly",
                        "label": "Claude weekly window",
                        "unit": "pct",
                        "pct": 78.0,
                        "resetsAt": None,
                        "polledAt": iso(NOW - timedelta(days=8)),
                        "readingAge": {"observedAt": None, "state": "unknown"},
                        "isPrimary": True,
                    },
                    {
                        "limitKey": "5h",
                        "label": "Claude 5-hour window",
                        "unit": "pct",
                        "pct": 20.0,
                        "resetsAt": None,
                        "polledAt": iso(NOW - timedelta(minutes=10)),
                        "readingAge": {"observedAt": None, "state": "unknown"},
                        "isPrimary": False,
                    },
                ],
            },
            {
                "providerKey": "antigravity",
                "isPayg": False,
                "rows": [
                    {
                        "limitKey": "3p-weekly",
                        "label": "Antigravity 3p weekly",
                        "unit": "pct",
                        "pct": 0.0,
                        "resetsAt": None,
                        "polledAt": iso(NOW - timedelta(days=30)),
                        "isPrimary": True,
                    }
                ],
            },
        ]
    }
    out = sync._mask_expired_hub_quotas(payload, NOW)
    by_key = {c["providerKey"]: c for c in out["capacity"]}
    cc_rows = {r["limitKey"]: r for r in by_key["claude-code"]["rows"]}
    assert cc_rows["weekly"]["unit"] == "unavailable"
    assert cc_rows["weekly"]["pct"] is None
    assert "readingAge" not in cc_rows["weekly"]
    assert cc_rows["5h"]["unit"] == "pct" and cc_rows["5h"]["pct"] == 20.0
    assert by_key["antigravity"]["rows"][0]["unit"] == "pct"


# ---- 3. export_sync_batch & prune_quotas cleanup of retired collectors ----


def test_export_sync_batch_exports_only_newest_collector_per_non_balance_lane(tmp_path: Path):
    spoke = tmp_path / "spoke.db"
    initialize(spoke)
    with connect(spoke) as conn:
        _insert_quota(
            conn,
            quota_row(
                pct=78.0,
                resets_at=None,
                source="claude_desktop_history",
                polled_at=iso(NOW - timedelta(days=2)),
                observed_at=None,
            ),
        )
        _insert_quota(
            conn,
            quota_row(
                pct=61.0,
                resets_at=iso(RESET),
                source="claude_code_cache",
                polled_at=iso(NOW - timedelta(minutes=1)),
                observed_at=iso(NOW - timedelta(minutes=5)),
            ),
        )
        # Distinct balance sources remain independently exported.
        _insert_quota(
            conn,
            quota_row(
                provider_key="openrouter",
                limit_key="balance",
                label="OpenRouter funds remaining",
                unit="usd",
                pct=None,
                used=25.0,
                resets_at=None,
                source="openrouter_credits_api",
                is_payg=1,
                polled_at=iso(NOW - timedelta(minutes=2)),
            ),
        )

    batch, _ = sync.export_sync_batch(spoke, now=NOW)
    claude_exported = [q for q in batch["quotas"] if q["provider_key"] == "claude-code" and q["limit_key"] == "weekly"]
    assert len(claude_exported) == 1
    assert claude_exported[0]["source"] == "claude_code_cache"
    assert claude_exported[0]["pct"] == 61.0
    assert claude_exported[0]["observed_at"] == iso(NOW - timedelta(minutes=5))
    assert any(q["provider_key"] == "openrouter" and q["limit_key"] == "balance" for q in batch["quotas"])


def test_prune_quotas_drops_retired_synced_collectors_but_keeps_dormant_machines(tmp_path: Path):
    hub = tmp_path / "hub.db"
    initialize(hub)
    with connect(hub) as conn:
        # shop_computer switched collectors from claude_desktop_history -> claude_oauth_usage -> claude_code_cache.
        _insert_quota(
            conn,
            quota_row(
                pct=78.0,
                resets_at=None,
                source="sync:shop:claude_desktop_history",
                polled_at=iso(NOW - timedelta(days=60)),
            ),
        )
        _insert_quota(
            conn,
            quota_row(
                unit="unavailable",
                pct=None,
                resets_at=None,
                source="sync:shop:claude_oauth_usage",
                polled_at=iso(NOW - timedelta(days=50)),
            ),
        )
        _insert_quota(
            conn,
            quota_row(
                pct=11.0,
                resets_at=iso(RESET),
                source="sync:shop:claude_code_cache",
                polled_at=iso(NOW - timedelta(days=1)),
                observed_at=iso(NOW - timedelta(days=4)),
            ),
        )
        # Dormant laptop has only one 60-day-old row: must stay retained.
        _insert_quota(
            conn,
            quota_row(
                pct=33.0,
                resets_at=iso(NOW - timedelta(days=55)),
                source="sync:dormant-laptop:claude_code_cache",
                polled_at=iso(NOW - timedelta(days=60)),
            ),
        )
        removed = prune_quotas(conn, retention_days=14, keep_per_lane=1, now=iso(NOW))
        remaining = {r[0] for r in conn.execute("SELECT source FROM quotas")}

    assert removed == 2
    assert remaining == {"sync:shop:claude_code_cache", "sync:dormant-laptop:claude_code_cache"}


# ---- 4. _overlay_fresher_local_quotas succeeds while a writer holds the SQLite write lock ----


def test_overlay_fresher_local_quotas_does_not_block_on_active_writer(tmp_path: Path):
    local = tmp_path / "local.db"
    initialize(local)
    real = datetime.now(UTC)
    reset = real + timedelta(days=2)
    with connect(local) as conn:
        _insert_quota(
            conn,
            quota_row(
                pct=61.0,
                resets_at=iso(reset),
                source="claude_code_cache",
                polled_at=iso(real - timedelta(seconds=10)),
                observed_at=iso(real - timedelta(seconds=30)),
            ),
        )

    hub_card = [
        {
            "providerKey": "claude-code",
            "providerName": "Claude Code",
            "isPayg": False,
            "rows": [
                {
                    "limitKey": "weekly",
                    "label": "Claude weekly window",
                    "unit": "pct",
                    "pct": 11.0,
                    "resetsAt": iso(reset),
                    "source": "sync:shop:claude_code_cache",
                    "polledAt": iso(real - timedelta(seconds=5)),
                    "readingAge": {"observedAt": iso(real - timedelta(days=4)), "state": "old_in_use"},
                    "order": 1,
                    "isPrimary": False,
                }
            ],
        }
    ]

    # Hold an exclusive write lock on a separate connection (simulating a long ingest write).
    writer = sqlite3.connect(str(local), isolation_level=None, timeout=1.0)
    try:
        writer.execute("BEGIN IMMEDIATE")
        t0 = time.monotonic()
        overlaid = sync._overlay_fresher_local_quotas(local, copy.deepcopy(hub_card))
        elapsed = time.monotonic() - t0
    finally:
        writer.execute("ROLLBACK")
        writer.close()

    assert elapsed < 2.0
    weekly = next(r for r in overlaid[0]["rows"] if r["limitKey"] == "weekly")
    assert weekly["pct"] == 61.0
    assert weekly["source"] == "claude_code_cache"
    assert weekly["readingAge"]["state"] == "fresh"


# ---- 5. guard_counter_fragments: exact fuzz equivalence + O(log N) performance ----


def _reference_guard_overlap_step(ranges: dict[str, list[int]], observations: list[event_identity.Observation]):
    """Exact original O(N^2) overlap step used as oracle for fuzz testing."""
    ranges = {k: list(v) for k, v in ranges.items()}
    bound = max((span[1] for span in ranges.values()), default=0)
    ordered = sorted(
        observations,
        key=lambda item: (
            dict(item.components).get("counter_scope", ""),
            dict(item.components).get("counter_end", 0),
            -dict(item.components).get("counter_start", 0),
        ),
    )
    accepted, issues = [], []
    for obs in ordered:
        comp = dict(obs.components)
        start, end = comp["counter_start"], comp["counter_end"]
        interval = [start, end]
        overlap = start < bound and any(
            max(start, known[0]) < min(end, known[1]) and interval != known
            for known in ranges.values()
        )
        if overlap:
            issues.append("codex_overlapping_counter_fragment_requires_complete_history")
            continue
        ranges[obs.row.raw_id] = interval
        bound = max(bound, end)
        accepted.append(obs.row.raw_id)
    return accepted, issues, ranges


def _obs(scope: str, raw_id: str, start: int, end: int, rev: float = 1.0) -> event_identity.Observation:
    row = UsageRow(
        source="codex_local",
        tool_key="codex",
        model_key="gpt-5",
        occurred_at=NOW,
        session_id="sess-1",
        project="proj",
        input_tokens=max(0, end - start),
        cached_input_tokens=0,
        cache_write_tokens=0,
        cache_write_1h_tokens=0,
        output_tokens=0,
        reasoning_tokens=None,
        cost_usd=None,
        raw_id=raw_id,
    )
    return event_identity.Observation(
        row=row,
        aliases=(),
        revision=rev,
        format="cumulative_delta",
        components=(
            ("counter_scope", scope),
            ("counter_start", start),
            ("counter_end", end),
            ("counter_reset", True),
        ),
    )


def test_guard_counter_fragments_interval_index_matches_naive_oracle_across_300_fuzz_cases():
    """Fuzz both disjoint and pre-overlapping stored ranges, degenerate intervals, exact replays,
    adjacent boundaries, partial overlaps, and out-of-order arrivals."""
    rng = random.Random(20261215)
    scope = stable_id("sess-fuzz", "initial")
    meta_key = "codex.counter-ranges.v1:" + scope

    for trial in range(300):
        # Half disjoint initial ranges, half deliberately pre-overlapping/degenerate initial ranges.
        initial: dict[str, list[int]] = {}
        if trial % 2 == 0:
            pos = 0
            for i in range(rng.randint(0, 15)):
                pos += rng.randint(0, 10)
                length = rng.randint(0, 20)
                initial[f"codex-counter:init-{i}"] = [pos, pos + length]
                pos += length
        else:
            for i in range(rng.randint(1, 12)):
                a = rng.randint(0, 40)
                b = rng.randint(0, 40)
                initial[f"codex-counter:init-{i}"] = [a, b]

        incoming: list[event_identity.Observation] = []
        existing_pairs = list(initial.items())
        for j in range(rng.randint(1, 20)):
            kind = rng.choice(("replay", "random", "adjacent", "degenerate"))
            if kind == "replay" and existing_pairs:
                rid, (a, b) = rng.choice(existing_pairs)
                # Sometimes same id, sometimes new id with identical span.
                use_id = rid if rng.random() < 0.5 else f"codex-counter:dup-{j}"
                incoming.append(_obs(scope, use_id, a, b, rev=float(j)))
            elif kind == "adjacent" and existing_pairs:
                _, (a, b) = rng.choice(existing_pairs)
                incoming.append(_obs(scope, f"codex-counter:adj-{j}", b, b + rng.randint(1, 15), rev=float(j)))
            elif kind == "degenerate":
                a = rng.randint(0, 50)
                b = a - rng.randint(0, 5)
                incoming.append(_obs(scope, f"codex-counter:deg-{j}", a, b, rev=float(j)))
            else:
                a = rng.randint(0, 60)
                b = a + rng.randint(1, 25)
                incoming.append(_obs(scope, f"codex-counter:rnd-{j}", a, b, rev=float(j)))

        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE app_meta(key TEXT PRIMARY KEY, value BLOB);
            CREATE TABLE usage_keys(kind INTEGER, source TEXT, digest TEXT, value BLOB);
            CREATE TABLE usage_events(raw_id TEXT PRIMARY KEY, source TEXT, session_id TEXT, occurred_at TEXT);
            CREATE TABLE unpriced_usage_events(raw_id TEXT PRIMARY KEY, source TEXT, session_id TEXT, occurred_at TEXT);
            """
        )
        if initial:
            write_meta(conn, meta_key, initial)

        actual_issues: list[str] = []
        actual_obs = event_identity.guard_counter_fragments(conn, incoming, actual_issues)
        actual_ids = [o.row.raw_id for o in actual_obs]
        actual_ranges = read_meta(conn, meta_key, {})

        expected_ids, expected_issues, expected_ranges = _reference_guard_overlap_step(initial, incoming)

        assert actual_ids == expected_ids, f"trial={trial} ids mismatch"
        assert actual_issues == expected_issues, f"trial={trial} issues mismatch"
        assert actual_ranges == expected_ranges, f"trial={trial} ranges mismatch"


def test_guard_counter_fragments_scales_linearly_on_20k_replayed_events():
    """20,000 stored counter ranges + 20,000 replayed + 100 new + 10 overlapping fragments must finish fast."""
    scope = stable_id("sess-big", "initial")
    meta_key = "codex.counter-ranges.v1:" + scope
    n = 20_000
    initial = {f"codex-counter:{i:06d}": [i * 10, (i + 1) * 10] for i in range(n)}
    incoming = [_obs(scope, f"codex-counter:{i:06d}", i * 10, (i + 1) * 10, rev=float(i)) for i in range(n)]
    # 100 brand-new contiguous intervals at the end.
    incoming.extend(
        _obs(scope, f"codex-counter:new-{i:04d}", (n + i) * 10, (n + i + 1) * 10, rev=float(n + i))
        for i in range(100)
    )
    # 10 overlapping fragments scattered across the history.
    incoming.extend(
        _obs(scope, f"codex-counter:bad-{i}", i * 1000 + 5, i * 1000 + 15, rev=float(n + 200 + i))
        for i in range(10)
    )

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE app_meta(key TEXT PRIMARY KEY, value BLOB)")
    write_meta(conn, meta_key, initial)

    issues: list[str] = []
    t0 = time.monotonic()
    accepted = event_identity.guard_counter_fragments(conn, incoming, issues)
    elapsed = time.monotonic() - t0

    assert len(accepted) == n + 100
    assert issues == ["codex_overlapping_counter_fragment_requires_complete_history"] * 10
    assert len(read_meta(conn, meta_key, {})) == n + 100
    assert elapsed < 3.0, f"guard_counter_fragments took {elapsed:.2f}s on 20k intervals (expected O(N log N))"


def test_codex_append_accepts_large_active_sessions_above_old_16k_limit():
    """Active long-running Codex sessions past 16,384 events must stay resumable up to _MAX_KEYS."""
    assert codex_append._MAX_KEYS >= 65_536
    state_20k = RolloutState(
        resumable=True,
        seen=frozenset(f"codex-counter:{i}" for i in range(20_000)),
    )
    assert codex_append._bounded(state_20k) is True

    over_limit = RolloutState(
        resumable=True,
        seen=frozenset(f"codex-counter:{i}" for i in range(codex_append._MAX_KEYS + 1)),
    )
    assert codex_append._bounded(over_limit) is False
