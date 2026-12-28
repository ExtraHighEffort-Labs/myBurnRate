"""Batched counter state and price checks must equal the ordered scalar path."""

import json
import random
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from spend_app import db, session_state
from spend_app.adapters import common
from spend_app.adapters import event_identity as identity

NOW = datetime(2026, 12, 1, tzinfo=UTC)
FAMILY = "codex.counter-ranges.v1:"


def item(scope, raw_id, start, end, *, at=0, reset=False, model="northwind-unpriced"):
    row = common.UsageRow(
        source="codex_local",
        tool_key="codex",
        model_key=model,
        occurred_at=NOW + timedelta(seconds=at),
        session_id=f"session-{scope}",
        project="sample",
        input_tokens=end - start,
        cached_input_tokens=0,
        cache_write_tokens=0,
        cache_write_1h_tokens=0,
        output_tokens=0,
        reasoning_tokens=None,
        cost_usd=None,
        raw_id=raw_id,
    )
    return identity.Observation(
        row,
        (),
        1.0,
        "cumulative_delta",
        components=(
            ("counter_scope", scope),
            ("counter_start", start),
            ("counter_end", end),
            ("counter_reset", reset),
        ),
    )


def batches(monkeypatch, enabled):
    monkeypatch.setattr(db, "BATCH_RECONCILIATION", enabled)


def state(connection):
    return [
        tuple(row)
        for row in connection.execute(
            "SELECT key, typeof(value), value FROM app_meta WHERE key GLOB ? ORDER BY key",
            (FAMILY + "*",),
        )
    ]


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "northwind.db"
    db.initialize(path)
    with db.connect(path) as connection:
        yield connection
        connection.rollback()


def both(connection, monkeypatch, observations, setup=lambda _connection: None):
    """Run each path from the same uncommitted state and return the shared outcome."""
    outcomes = []
    for enabled in (False, True):
        batches(monkeypatch, enabled)
        connection.execute("BEGIN IMMEDIATE")
        setup(connection)
        issues = []
        accepted = identity.guard_counter_fragments(connection, observations, issues)
        outcomes.append((accepted, issues, state(connection)))
        connection.rollback()
    assert outcomes[0] == outcomes[1]
    return outcomes[1]


def seed(connection, scope, ranges, *, text=False):
    value = (
        json.dumps(ranges)
        if text
        else session_state.encode(session_state.canonical(ranges))
    )
    connection.execute(
        "INSERT INTO app_meta(key,value) VALUES(?,?)", (FAMILY + scope, value)
    )


def legacy(connection, table, scope, at, raw_id="codex-local:old"):
    values = {
        "source": "codex_local",
        "tool_key": "codex",
        "model_key": "northwind-unpriced",
        "occurred_at": (NOW + timedelta(seconds=at)).isoformat(),
        "session_id": f"session-{scope}",
        "input_tokens": 1,
        "cached_input_tokens": 0,
        "cache_write_tokens": 0,
        "output_tokens": 0,
        "raw_id": raw_id,
        "ingested_at": NOW.isoformat(),
    }
    if table == "usage_events":
        values["computed_cost_usd"] = 0
    connection.execute(
        f"INSERT INTO {table}({','.join(values)}) VALUES({','.join('?' for _ in values)})",
        tuple(values.values()),
    )


def test_new_scopes_use_a_constant_number_of_reads(store, monkeypatch):
    observations = [
        item(f"s{n}", f"r{n}-{k}", k * 10, k * 10 + 10, at=k)
        for n in range(40)
        for k in range(2)
    ]
    accepted, issues, saved = both(store, monkeypatch, observations)
    assert len(accepted) == 80 and not issues and len(saved) == 40

    def reads(enabled):
        batches(monkeypatch, enabled)
        store.execute("BEGIN IMMEDIATE")
        seen = []
        store.set_trace_callback(seen.append)
        identity.guard_counter_fragments(store, observations, [])
        store.set_trace_callback(None)
        store.rollback()
        return sum(sql.lstrip().upper().startswith("SELECT") for sql in seen)

    assert reads(True) == 2
    assert reads(False) == 160


def test_stored_text_and_compact_state_keep_overlap_and_no_write_rules(
    store, monkeypatch
):
    def setup(connection):
        seed(connection, "text", {"t0": [0, 10]}, text=True)
        seed(connection, "same", {"s0": [0, 10]})
        seed(connection, "same-text", {"u0": [0, 10]}, text=True)
        seed(connection, "clash", {"c0": [0, 50]})

    observations = [
        item("text", "t1", 10, 20),
        item("same", "s0", 0, 10),
        item("same-text", "u0", 0, 10),
        item("clash", "c1", 20, 30),
        item("new", "n0", 0, 5),
        item("new", "n0", 0, 5),
    ]
    accepted, issues, saved = both(store, monkeypatch, observations, setup)
    assert issues == ["codex_overlapping_counter_fragment_requires_complete_history"]
    assert "c1" not in {row.row.raw_id for row in accepted}
    kinds = {key.removeprefix(FAMILY): kind for key, kind, _value in saved}
    assert kinds == {
        "text": "blob",
        "same": "blob",
        "same-text": "text",
        "clash": "blob",
        "new": "blob",
    }


@pytest.mark.parametrize("table", ["usage_events", "unpriced_usage_events"])
def test_legacy_history_blocks_only_its_own_later_session(store, monkeypatch, table):
    observations = [
        item("old", "o", 0, 10),
        item("other", "p", 0, 10),
        item("old2", "q", 0, 10, reset=True),
    ]

    def setup(connection):
        legacy(connection, table, "old", -60)
        legacy(connection, table, "old2", -60, "codex-local:older")
        legacy(connection, table, "other", 60, "codex-local:later")

    accepted, issues, saved = both(store, monkeypatch, observations, setup)
    assert {row.row.raw_id for row in accepted} == {"p", "q"}
    assert issues == ["codex_legacy_fragment_requires_full_replay"]
    assert len(saved) == 3  # the blocked scope still records its empty state


def test_random_scopes_match(store, monkeypatch):
    rng = random.Random(75)
    for _case in range(60):
        plan = tuple((n, rng.randrange(0, 40), rng.random() < 0.5) for n in range(4))

        def setup(connection, plan=plan):
            for n, start, text in plan:
                seed(connection, f"s{n}", {f"old{n}": [start, start + 20]}, text=text)

        observations = []
        for n in range(rng.randrange(2, 25)):
            start = rng.randrange(0, 60, 5)
            observations.append(
                item(
                    f"s{rng.randrange(7)}",
                    f"r{rng.randrange(18)}",
                    start,
                    start + rng.choice((5, 10, 20)),
                    at=n,
                    reset=rng.random() < 0.3,
                )
            )
        both(store, monkeypatch, observations, setup)


def test_low_variable_limit_and_corrupt_state(store, monkeypatch):
    observations = [item(f"s{n}", f"r{n}", 0, 10) for n in range(20)]
    store.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 7)
    assert len(both(store, monkeypatch, observations)[2]) == 20
    for enabled in (False, True):
        batches(monkeypatch, enabled)
        store.execute("BEGIN IMMEDIATE")
        store.execute("INSERT INTO app_meta(key,value) VALUES(?,'{')", (FAMILY + "s3",))
        with pytest.raises(ValueError):
            identity.guard_counter_fragments(store, observations, [])
        store.rollback()


def ledger(path):
    skip = {"id", "ingested_at", "started_at", "finished_at"}
    with db.connect(path) as connection:
        tables = {
            table: [
                {key: val for key, val in dict(row).items() if key not in skip}
                for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid")
            ]
            for table in (
                "usage_events",
                "unpriced_usage_events",
                "pricing_gap_events",
                "pricing_gaps",
                "coverage_gap_events",
                "usage_changes",
                "ingest_runs",
                "model_prices",
            )
        }
        keys = [
            tuple(row)
            for row in connection.execute(
                "SELECT kind, source, digest, value FROM usage_keys ORDER BY kind, source, digest"
            )
        ]
        return tables, keys, state(connection)


def test_whole_pass_correction_replay_and_failure_match(
    tmp_path, monkeypatch, pricing_engine
):
    model = next(
        card.model_key
        for card in pricing_engine.prices
        if card.model_key.startswith("gpt-")
        and card.effective_from < NOW
        and card.effective_to is None
    )
    first = [
        item(
            f"s{n}",
            f"r{n}-{k}",
            k * 10,
            k * 10 + 10,
            at=k,
            model=model if n % 3 else "northwind-unpriced",
        )
        for n in range(20)
        for k in range(2)
    ]
    fixed = [
        replace(row, revision=2.0, row=replace(row.row, output_tokens=7))
        if n % 5 == 0
        else row
        for n, row in enumerate(first)
    ]
    moved = [
        replace(row, revision=3.0, row=replace(row.row, model_key=model))
        for row in fixed
    ]
    results = []
    for enabled in (False, True):
        batches(monkeypatch, enabled)
        path = tmp_path / f"{enabled}.db"
        db.initialize(path)

        def run(observations, finalize=None, path=path):
            issues = []
            return common.persist_rows(
                database_path=path,
                pricing=pricing_engine,
                source="codex_local",
                usage_rows=[row.row for row in observations],
                issues=issues,
                finalize=finalize,
                prepare=lambda connection, _rows: identity.reconcile(
                    connection, observations, issues
                ),
            )

        def fail(_connection):
            raise RuntimeError("synthetic failure")

        empty = ledger(path)
        with pytest.raises(RuntimeError, match="synthetic failure"):
            run(first, fail)
        assert ledger(path) == empty
        outcome = [run(first), run(first), run(fixed), run([*moved, *moved[:3]])]
        results.append((outcome, ledger(path)))
    assert results[0] == results[1]
    assert not results[1][1][0]["unpriced_usage_events"]  # table moves completed


def test_price_check_repairs_any_difference_under_the_write_lock(
    tmp_path, monkeypatch, pricing_engine
):
    batches(monkeypatch, True)
    path = tmp_path / "prices.db"
    db.initialize(path)
    prices = pricing_engine.snapshot_engine()
    with db.connect(path) as connection:
        count = db.sync_model_prices(connection, prices)
        connection.commit()
        expected = [
            tuple(row)
            for row in connection.execute(
                "SELECT * FROM model_prices ORDER BY 1, effective_from"
            )
        ]
        # An older catalog's extra card is retained, as before.
        connection.execute(
            "INSERT INTO model_prices SELECT 'northwind-retired', input_per_mtok, cached_input_per_mtok, "
            "cache_write_per_mtok, cache_write_1h_per_mtok, output_per_mtok, long_context_threshold, "
            "long_input_multiplier, long_output_multiplier, effective_from, effective_to, source_url "
            "FROM model_prices LIMIT 1"
        )
        connection.commit()
        before = connection.total_changes
        assert db.sync_model_prices(connection, prices) == count
        assert connection.in_transaction and connection.total_changes == before
        with (
            sqlite3.connect(path, timeout=0) as other,
            pytest.raises(sqlite3.OperationalError),
        ):
            other.execute("DELETE FROM model_prices")
        other.close()
        for damage in (
            "UPDATE model_prices SET output_per_mtok=output_per_mtok+1 WHERE rowid=(SELECT MIN(rowid) FROM model_prices)",
            "UPDATE model_prices SET source_url='https://northwind.invalid' WHERE model_key<>'northwind-retired'",
            "DELETE FROM model_prices WHERE model_key<>'northwind-retired'",
        ):
            connection.execute(damage)
            db.sync_model_prices(connection, prices)
            assert expected == [
                tuple(row)
                for row in connection.execute(
                    "SELECT * FROM model_prices WHERE model_key<>'northwind-retired' ORDER BY 1, effective_from"
                )
            ]


def test_price_check_leaves_autocommit_connections_alone(
    tmp_path, monkeypatch, pricing_engine
):
    batches(monkeypatch, True)
    path = tmp_path / "prices.db"
    db.initialize(path)
    connection = sqlite3.connect(path, isolation_level=None)
    try:
        db.sync_model_prices(connection, pricing_engine.snapshot_engine())
        assert not connection.in_transaction
    finally:
        connection.close()


def test_sweep_token_still_rejects_an_edited_or_missing_trigger(store):
    token = db._sweep_tracking_token(store)
    assert token
    sql = store.execute(
        "SELECT sql FROM sqlite_master WHERE name='unpriced_pending_delete'"
    ).fetchone()[0]
    store.execute("DROP TRIGGER unpriced_pending_delete")
    assert db._sweep_tracking_token(store) is None
    store.execute(sql.replace("OLD.id", "OLD.id + 1"))
    assert db._sweep_tracking_token(store) is None
    store.execute("DROP TRIGGER unpriced_pending_delete")
    store.execute(sql.replace("CREATE TRIGGER", "create   trigger"))
    assert db._sweep_tracking_token(store) not in (None, token)


@pytest.mark.parametrize("prefix", ["m:", "M:", "grok-local:", "m;", "local:"])
def test_coverage_includes_relayed_unpriced_events(tmp_path, monkeypatch, prefix):
    from spend_app.adapters.grok_local import coverage_start

    ledger = tmp_path / "laboratory.db"
    source = tmp_path / "unified.jsonl"
    source.write_text('{"ts":"2026-12-10T00:00:00Z"}', encoding="utf8")
    with sqlite3.connect(ledger) as conn:
        for table in ("usage_events", "unpriced_usage_events"):
            conn.execute(
                f"CREATE TABLE {table}(raw_id TEXT NOT NULL UNIQUE,source TEXT,occurred_at TEXT,ingested_at TEXT)"
            )
        db.ensure_local_usage_history_indexes(conn)
        conn.execute(
            "INSERT INTO usage_events VALUES('other','codex_local','2026-01-01T00:00:00Z',NULL)"
        )
        conn.execute(
            "INSERT INTO unpriced_usage_events VALUES(?,'grok_local','2026-12-01T00:00:00Z',NULL)",
            (prefix + "test",),
        )
    conn.close()
    for flag in (False, True):
        batches(monkeypatch, flag)
        assert coverage_start(source, ledger) == NOW
