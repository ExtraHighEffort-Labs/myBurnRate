from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

import pytest

from spend_app import aggregate, db, plan_service
from spend_app.timeutil import epoch_micros, iso_utc


NOW = datetime(2026, 12, 28, 20, 30, tzinfo=UTC)
CUTOFF = NOW - timedelta(days=30)


def add(connection, table, tool, when, *, source="test", model="fixture", count=1):
    cost = ", computed_cost_usd" if table == "usage_events" else ""
    value = ", 0" if cost else ""
    connection.execute(
        f"""
        WITH RECURSIVE numbers(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM numbers WHERE i < ?)
        INSERT INTO {table}(tool_key, source, model_key, occurred_at, occurred_epoch_us, raw_id, ingested_at,
                            input_tokens, cached_input_tokens, cache_write_tokens, output_tokens{cost})
        SELECT ?, ?, ?, ?, ?, ? || '-' || i, ?, 1, 0, 0, 1{value} FROM numbers
        """,
        (count, tool, source, model, iso_utc(when or NOW), epoch_micros(when) if when else None,
         f"fixture-{connection.total_changes}", iso_utc(NOW)),
    )


@pytest.mark.parametrize("table", ["usage_events", "unpriced_usage_events"])
def test_presence_finds_rare_usage_behind_newer_rows_and_expires_it(tmp_path, table):
    path = tmp_path / "presence.db"
    db.initialize(path)
    with db.connect(path) as connection:
        add(connection, table, "codex", NOW, count=256)
        add(connection, table, "zcode", CUTOFF)
        add(connection, table, "cursor", CUTOFF)
        add(connection, table, "antigravity", CUTOFF - timedelta(microseconds=1))
        add(connection, table, "muse", None)
        add(connection, table, "openrouter", NOW + timedelta(hours=1))
        add(connection, table, "claude-code", NOW, source="anthropic_admin", count=256)
        add(connection, table, "muse", NOW, source="openai_admin")
        assert aggregate.providers_in_use(connection, NOW) == {"codex", "opencode", "grok", "openrouter"}
        assert aggregate.providers_in_use(connection, NOW + timedelta(minutes=1)) == {"codex", "openrouter"}


@pytest.mark.parametrize("table", ["usage_events", "unpriced_usage_events"])
def test_grok_route_requires_both_source_and_model_anywhere_in_window(tmp_path, table):
    path = tmp_path / "routes.db"
    db.initialize(path)
    with db.connect(path) as connection:
        tool = "opencode-provider:xai"
        add(connection, table, tool, NOW, model="opencode:grok-4")
        add(connection, table, tool, NOW, source="opencode_local", model="opencode-go:grok-4")
        add(connection, table, "codex", NOW, count=256)
        assert aggregate.providers_in_use(connection, NOW) == {"codex"}
        add(connection, table, tool, CUTOFF, source="opencode_local", model="OpenCode:GroK-4")
        assert aggregate.providers_in_use(connection, NOW) == {"codex", "grok"}
        assert aggregate.providers_in_use(connection, NOW + timedelta(minutes=1)) == {"codex"}


def test_many_models_do_not_hide_late_imports_or_in_place_corrections(tmp_path):
    path = tmp_path / "models.db"
    db.initialize(path)
    with db.connect(path) as connection:
        for index in range(aggregate._PRESENCE_MODEL_LIMIT + 1):
            add(connection, "usage_events", "codex", NOW, model=f"model-{index}")
        assert aggregate.providers_in_use(connection, NOW) == {"codex"}
        add(connection, "usage_events", "zcode", CUTOFF, source="opencode_local", model="opencode:grok-4")
        assert aggregate.providers_in_use(connection, NOW) == {"codex", "opencode", "grok"}
        connection.execute("UPDATE usage_events SET source='openai_admin' WHERE tool_key='zcode'")
        assert aggregate.providers_in_use(connection, NOW) == {"codex"}


def test_presence_preserves_quota_candidates_and_plan_end_dates(tmp_path):
    path = tmp_path / "plans.db"
    db.initialize(path)
    with db.connect(path) as connection:
        for provider, unit in (("codex-work", "unavailable"), ("muse", "unavailable"), ("custom-meter", "pct")):
            db.upsert_quota(connection, provider_key=provider, limit_key="weekly", label="Test",
                            unit=unit, polled_at=iso_utc(CUTOFF), source="test")
        plan_service.create_plan(connection, dict(name="Example", tool_key="claude-code", amount_usd=10,
                                                  cadence="monthly", start_date="2026-09-01", end_date="2026-12-28"))
        add(connection, "usage_events", "codex-work", NOW)
        add(connection, "unpriced_usage_events", "codex-other", NOW)
        assert aggregate.providers_in_use(connection, NOW) == {"custom-meter", "codex-work", "claude-code"}
        assert aggregate.providers_in_use(connection, NOW + timedelta(days=1)) == {"custom-meter", "codex-work"}


def test_one_tool_does_not_scan_its_history_or_the_window_for_each_missing_provider(tmp_path):
    path = tmp_path / "long.db"
    db.initialize(path)
    with db.connect(path) as connection:
        add(connection, "usage_events", "codex", CUTOFF - timedelta(days=1), count=6000)
        add(connection, "usage_events", "codex", NOW, count=6000)
        for analyzed in (False, True):
            if analyzed:
                connection.execute("ANALYZE")
            for when, expected in ((NOW, {"codex"}), (NOW + timedelta(days=31), set())):
                # Interrupt a history or window scan without relying on wall-clock timing.
                connection.set_progress_handler(lambda: 1, 20_000)
                try:
                    assert aggregate._compute_providers_in_use(connection, when) == expected
                finally:
                    connection.set_progress_handler(None, 0)


def test_old_tool_with_one_recent_event_past_both_samples(tmp_path):
    path = tmp_path / "switched.db"
    db.initialize(path)
    with db.connect(path) as connection:
        add(connection, "usage_events", "claude-code", CUTOFF - timedelta(days=60), count=6000)
        add(connection, "usage_events", "claude-code", CUTOFF)
        add(connection, "usage_events", "codex", NOW, count=128)
        connection.set_progress_handler(lambda: 1, 20_000)
        try:
            assert aggregate.providers_in_use(connection, NOW) == {"codex", "claude-code"}
            assert aggregate.providers_in_use(connection, NOW + timedelta(minutes=1)) == {"codex"}
        finally:
            connection.set_progress_handler(None, 0)


def test_small_inactive_tool_does_not_trigger_a_dense_window_scan(tmp_path):
    path = tmp_path / "busy.db"
    db.initialize(path)
    with db.connect(path) as connection:
        db.upsert_quota(connection, provider_key="grok", limit_key="weekly", label="Test",
                        unit="pct", polled_at=iso_utc(NOW), source="test")
        add(connection, "usage_events", "claude-code", CUTOFF - timedelta(days=1), count=50)
        add(connection, "usage_events", "codex", NOW, count=6000)
        connection.set_progress_handler(lambda: 1, 20_000)
        try:
            assert aggregate.providers_in_use(connection, NOW) == {"codex", "grok"}
        finally:
            connection.set_progress_handler(None, 0)


def test_unpriced_history_stops_when_the_last_missing_card_is_found(tmp_path):
    path = tmp_path / "unpriced.db"
    db.initialize(path)
    with db.connect(path) as connection:
        for provider in ("openrouter", "antigravity"):
            db.upsert_quota(connection, provider_key=provider, limit_key="weekly", label="Test",
                            unit="pct", polled_at=iso_utc(NOW), source="test")
        # The two direct tools and both aliases have the same timestamp.
        # The remaining rows add no evidence after Codex has been found.
        for tool in ("muse", "claude-code", "zcode", "cursor"):
            add(connection, "unpriced_usage_events", tool, CUTOFF)
        add(connection, "unpriced_usage_events", "codex", NOW, count=6000)
        connection.set_progress_handler(lambda: 1, 20_000)
        try:
            assert aggregate.providers_in_use(connection, NOW) == set(aggregate.SUMMARY_CAPACITY_PROVIDERS)
        finally:
            connection.set_progress_handler(None, 0)


@pytest.mark.parametrize("existing_snapshot", [False, True])
@pytest.mark.parametrize("original, corrected, before", [
    ("claude-code-work", "claude-code", "SELECT COUNT(*), MAX(id), MAX(end_date) FROM subscriptions"),
    ("claude-code-work", "claude-code", "WITH RECURSIVE models("),
    ("opencode", "zcode", "SELECT 1 FROM usage_events WHERE tool_key="),
])
def test_presence_sees_one_snapshot_during_a_correction(tmp_path, existing_snapshot, original, corrected, before):
    path = tmp_path / "correction.db"
    db.initialize(path)
    with db.connect(path) as writer, db.connect_readonly(path) as reader:
        add(writer, "usage_events", "codex", NOW - timedelta(hours=1), count=32)
        when = NOW - (timedelta(days=2) if original == "opencode" else timedelta(minutes=10))
        add(writer, "usage_events", original, when)
        if original == "claude-code-work":
            db.upsert_quota(writer, provider_key=original, limit_key="weekly", label="Test",
                            unit="unavailable", polled_at=iso_utc(NOW), source="test")
        writer.commit()
        committed = False

        def correct(sql):
            nonlocal committed
            if not committed and sql.lstrip().startswith(before):
                writer.execute("UPDATE usage_events SET tool_key=? WHERE tool_key=?", (corrected, original))
                writer.commit()
                committed = True

        reader.set_trace_callback(correct)
        with aggregate._report_snapshot(reader) if existing_snapshot else nullcontext():
            observed = aggregate.providers_in_use(reader, NOW)
            assert reader.in_transaction == existing_snapshot
        reader.set_trace_callback(None)
        assert committed
        assert observed == {"codex", original}
        assert aggregate.providers_in_use(reader, NOW) == {"codex", "opencode" if corrected == "zcode" else corrected}


def test_presence_does_not_publish_a_rolled_back_write(tmp_path):
    path = tmp_path / "rollback.db"
    db.initialize(path)
    with db.connect(path) as writer:
        writer.execute("BEGIN")
        add(writer, "usage_events", "codex", NOW)
        assert writer.in_transaction
        assert aggregate.providers_in_use(writer, NOW) == {"codex"}
        assert writer.in_transaction
        writer.rollback()
        # This commit has the same usage revision and clock as the abandoned write.
        add(writer, "usage_events", "muse", NOW)
        writer.commit()
        assert aggregate.providers_in_use(writer, NOW) == {"muse"}
