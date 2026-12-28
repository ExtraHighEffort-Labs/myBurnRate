"""Bounded inserts must leave exactly the same accounting and sync journal."""

import hashlib
import json
import sqlite3
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from spend_app import db
from spend_app.adapters import common
from spend_app.pricing import PricingEngine

NOW = datetime(2026, 11, 9, 15, tzinfo=UTC)


def test_identity_encoder_matches_existing_ids():
    parts = ("northwind", {"Ω": [True, 4, None], "a": ("x", NOW)}, Decimal("1.250"))
    canonical = json.dumps(parts, sort_keys=True, separators=(",", ":"), default=str)
    expected = "sample:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert common.stable_id("sample", *parts) == expected


def _row(n):
    return common.UsageRow(
        source="codex_local",
        tool_key="codex",
        model_key="gpt-6-astra",
        occurred_at=NOW + timedelta(microseconds=n),
        session_id="northwind",
        project="sample",
        input_tokens=100,
        cached_input_tokens=n,
        cache_write_tokens=12,
        cache_write_1h_tokens=4,
        output_tokens=30,
        reasoning_tokens=10,
        raw_id=f"synthetic-{n}",
        cost_usd=None,
    )


def _persist(path, pricing, rows):
    return common.persist_rows(
        database_path=path, pricing=pricing, source="codex_local", usage_rows=rows
    )


def test_batch_matches_scalar_across_repeats_moves_and_corrections(
    tmp_path, pricing_engine, monkeypatch
):
    monkeypatch.setattr(common, "utc_now", lambda: "2026-11-10T00:00:00Z")
    rows = [_row(n) for n in range(75)]
    rows[40] = replace(rows[40], model_key="northwind-unpriced")
    rows[54] = replace(rows[54], telemetry_complete=False)
    rows[61] = replace(rows[61], tool_key="opencode", source="opencode_local")
    changes = [
        _row(40),
        _row(54),
        replace(rows[55], model_key="northwind-unpriced"),
        _row(80),
        _row(80),
        replace(_row(80), output_tokens=37),
    ]

    def exercise(path):
        first = _persist(path, pricing_engine, rows)
        replay = _persist(path, pricing_engine, rows)
        correction = _persist(path, pricing_engine, changes)
        assert replay["usageRowsChanged"] == 0
        assert correction["usageRowsChanged"] == 4
        with db.connect_readonly(path) as conn:
            snapshots = [
                list(map(tuple, conn.execute(query)))
                for query in (
                    "SELECT * FROM usage_events ORDER BY id",
                    "SELECT * FROM unpriced_usage_events ORDER BY id",
                    "SELECT * FROM usage_changes ORDER BY seq",
                    "SELECT seq,raw_id,legacy FROM usage_change_marks ORDER BY seq",
                    "SELECT * FROM usage_cache_revisions ORDER BY bucket",
                    "SELECT * FROM sqlite_sequence ORDER BY name",
                )
            ]
        assert [r[1] for r in snapshots[2][:75]] == [r.raw_id for r in rows]
        return first, replay, correction, snapshots

    batched = exercise(tmp_path / "batch.db")
    monkeypatch.setattr(common, "USAGE_INSERT_BATCH", 1)
    assert batched == exercise(tmp_path / "scalar.db")


def test_failed_second_batch_rolls_back_rows_journal_and_run(tmp_path, pricing_engine):
    path = tmp_path / "failure.db"
    db.initialize(path)
    with db.connect(path) as conn:
        conn.execute(
            "CREATE TRIGGER reject_sample BEFORE INSERT ON usage_events "
            "WHEN NEW.raw_id='synthetic-35' BEGIN SELECT RAISE(ABORT,'test failure'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="test failure"):
        _persist(path, pricing_engine, [_row(n) for n in range(64)])
    with db.connect_readonly(path) as conn:
        for table in (
            "usage_events",
            "usage_changes",
            "usage_change_marks",
            "ingest_runs",
        ):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_price_bindings_follow_snapshot_and_repair_replaced_rows(
    tmp_path, pricing_engine
):
    path = tmp_path / "prices.db"
    db.initialize(path)
    price = pricing_engine.resolve("gpt-6-astra", NOW)
    engine = PricingEngine([price])
    before = engine.snapshot_engine()
    with db.connect(path) as conn:
        assert db.sync_model_prices(conn, before) == 1
        conn.execute("DELETE FROM model_prices")
        assert db.sync_model_prices(conn, before) == 1
        assert conn.execute("SELECT COUNT(*) FROM model_prices").fetchone()[0] == 1
        engine.replace_with(PricingEngine([replace(price, input_per_mtok=Decimal(47))]))
        db.sync_model_prices(conn, engine.snapshot_engine())
        assert (
            conn.execute("SELECT input_per_mtok FROM model_prices").fetchone()[0] == 47
        )
        db.sync_model_prices(conn, before)
        assert conn.execute("SELECT input_per_mtok FROM model_prices").fetchone()[
            0
        ] == float(price.input_per_mtok)


def test_mutating_a_non_snapshot_price_source_never_reuses_an_old_binding(
    tmp_path, pricing_engine
):
    path = tmp_path / "mutable.db"
    db.initialize(path)
    card = SimpleNamespace(**vars(pricing_engine.resolve("gpt-6-astra", NOW)))
    source = SimpleNamespace(prices=(card,))
    with db.connect(path) as conn:
        db.sync_model_prices(conn, source)
        card.input_per_mtok = Decimal(43)
        db.sync_model_prices(conn, source)
        assert (
            conn.execute("SELECT input_per_mtok FROM model_prices").fetchone()[0] == 43
        )
        source.prices = (
            SimpleNamespace(**(vars(card) | {"input_per_mtok": Decimal(53)})),
        )
        db.sync_model_prices(conn, source)
        assert (
            conn.execute("SELECT input_per_mtok FROM model_prices").fetchone()[0] == 53
        )


def test_scheduled_batches_commit_independently_and_drop_failed_handles(
    tmp_path, pricing_engine, monkeypatch
):
    from spend_app.ingest import scheduled_pass

    path = tmp_path / "separate.db"
    monkeypatch.setattr(db, "_HANDLE_IDLE_SECONDS", 30)
    with scheduled_pass():
        db.initialize(path)
        _persist(path, pricing_engine, [_row(0)])
        with db.connect_readonly(path) as reader:
            assert (
                reader.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0] == 1
            )
        with common.ingest_connection(path) as first:
            assert first.execute("PRAGMA foreign_keys").fetchone()[0] == 1
            assert first.execute("PRAGMA temp_store").fetchone()[0] == 0
            assert first.execute("PRAGMA cache_size").fetchone()[0] == -2000
        with (
            pytest.raises(RuntimeError, match="abort"),
            common.ingest_connection(path) as second,
        ):
            if sqlite3.threadsafety == 3:
                assert first is second
            second.execute("DELETE FROM usage_events")
            raise RuntimeError("abort")
        with common.ingest_connection(path) as third:
            assert third is not second
            assert third.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0] == 1
            third.execute("CREATE TEMP TABLE local_batch(x)")
        with common.ingest_connection(path) as last:
            assert last is not third
            assert not last.execute("SELECT 1 FROM sqlite_temp_master").fetchone()
            assert last.execute("SELECT COUNT(*) FROM usage_changes").fetchone()[0] == 1
    with pytest.raises(sqlite3.ProgrammingError):
        last.execute("SELECT 1")


def test_scheduled_writer_checks_handoff_and_ddl_between_commits(tmp_path):
    from spend_app.ingest import scheduled_pass

    path = tmp_path / "changed.db"
    with scheduled_pass():
        db.initialize(path)
        with common.ingest_connection(path):
            pass
        with db.connect(path) as other:
            other.execute("DROP TRIGGER admin_audit_no_delete")
        with common.ingest_connection(path) as writer:
            assert writer.execute(
                "SELECT 1 FROM sqlite_master WHERE name='admin_audit_no_delete'"
            ).fetchone()
        with db.connect(path) as other:
            other.execute(
                "UPDATE app_meta SET value=? WHERE key='schema_version'",
                (str(db.SCHEMA_VERSION + 1),),
            )
        with (
            pytest.raises(db.schema_handoff.DatabaseUpgradedError),
            common.ingest_connection(path),
        ):
            pytest.fail("newer database must not be written")


def test_scheduled_settings_remain_read_only_and_show_other_commits(
    tmp_path, monkeypatch
):
    from spend_app.ingest import scheduled_pass

    path = tmp_path / "settings.db"
    monkeypatch.setattr(db, "_HANDLE_IDLE_SECONDS", 30)
    with scheduled_pass():
        db.initialize(path)
        with db.settings_reader(path) as first:
            if sqlite3.threadsafety == 3:
                assert first.execute("PRAGMA query_only").fetchone()[0] == 1
            assert not first.execute(
                "SELECT 1 FROM app_meta WHERE key='demo'"
            ).fetchone()
        with db.connect(path) as other:
            other.execute("INSERT INTO app_meta VALUES ('demo', 'new')")
        with db.settings_reader(path) as reader:
            if sqlite3.threadsafety == 3:
                assert first is reader
            assert (
                reader.execute(
                    "SELECT value FROM app_meta WHERE key='demo'"
                ).fetchone()[0]
                == "new"
            )
            with pytest.raises(sqlite3.OperationalError):
                reader.execute("DELETE FROM app_meta WHERE key='demo'")
    with pytest.raises(sqlite3.ProgrammingError):
        reader.execute("SELECT 1")


@pytest.mark.skipif(sqlite3.threadsafety != 3, reason="serialized SQLite required")
def test_idle_expiry_releases_a_windows_restore_and_never_closes_active_batch(
    tmp_path, monkeypatch
):
    from spend_app.ingest import scheduled_pass

    path = tmp_path / "old.db"
    other = tmp_path / "replacement.db"
    db.initialize(other)
    with db.connect(other) as replacement:
        replacement.execute("INSERT INTO app_meta VALUES ('demo', 'replacement')")
    monkeypatch.setattr(db, "_HANDLE_IDLE_SECONDS", 0.1)
    with scheduled_pass():
        db.initialize(path)
        with common.ingest_connection(path) as old:
            old.execute("INSERT INTO app_meta VALUES ('demo', 'original')")
        with db.settings_reader(path):
            pass
        slot = db._pass_handles()
        timer = slot.timer
        if timer is not None:
            timer.join(timeout=3)
            assert not timer.is_alive()
        with pytest.raises(sqlite3.ProgrammingError):
            old.execute("SELECT 1")
        other.replace(path)
        with common.ingest_connection(path) as current:
            assert (
                current.execute(
                    "SELECT value FROM app_meta WHERE key='demo'"
                ).fetchone()[0]
                == "replacement"
            )
        with common.ingest_connection(path):
            pass
        with common.ingest_connection(path) as active:
            timer = slot.timer
            if timer is not None:
                timer.join(timeout=3)
            assert active.execute("SELECT 1").fetchone()[0] == 1


def test_batch_proof_rejects_shared_aliases_and_all_legacy_key_encodings(tmp_path):
    from spend_app import usage_codec
    from spend_app.adapters.event_identity import Observation, _fresh_identities

    path = tmp_path / "owners.db"
    db.initialize(path)
    group = {
        row.raw_id: Observation(row, (), 1, "test") for row in map(_row, range(32))
    }
    with db.connect(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        assert _fresh_identities(conn, group)
        conflict = replace(group["synthetic-0"], aliases=("synthetic-1",))
        assert not _fresh_identities(conn, group | {"synthetic-0": conflict})
        conn.execute(
            "INSERT INTO app_meta VALUES ('usage.alias.v1:codex_local:x', '1')"
        )
        assert not _fresh_identities(conn, group)
        conn.execute("DELETE FROM app_meta WHERE key='usage.alias.v1:codex_local:x'")
        for source in ("codex_local", usage_codec.SOURCE_CODES["codex_local"]):
            conn.execute("INSERT INTO usage_keys VALUES(1, ?, x'00', '1')", (source,))
            assert not _fresh_identities(conn, group)
            conn.execute("DELETE FROM usage_keys")
        db.upsert_unpriced_event(conn, common._unpriced_from_row(_row(2)))
        assert not _fresh_identities(conn, group)


def _snapshot(path):
    with db.connect_readonly(path) as conn:
        return [
            list(map(tuple, conn.execute(query)))
            for query in (
                "SELECT * FROM usage_events ORDER BY id",
                "SELECT * FROM unpriced_usage_events ORDER BY id",
                "SELECT * FROM usage_changes ORDER BY seq",
                "SELECT seq,raw_id,legacy FROM usage_change_marks ORDER BY seq",
                "SELECT * FROM usage_cache_revisions ORDER BY bucket",
                "SELECT * FROM unpriced_pending ORDER BY uid",
                "SELECT * FROM sqlite_sequence ORDER BY name",
            )
        ]


def _add_legacy_twin(path, row):
    """Stage a copy beside the priced row, as an older store could. Upserts cannot."""
    values = vars(common._unpriced_from_row(row)) | {
        "occurred_epoch_us": db._event_epoch(common.iso_utc(row.occurred_at))
    }
    with db.connect(path) as conn:
        conn.execute(
            f"INSERT INTO unpriced_usage_events({','.join(values)}) "
            f"VALUES({','.join('?' for _ in values)})",
            tuple(values.values()),
        )


@pytest.mark.parametrize(
    ("case", "scalar_calls"),
    [("replay", 0), ("append", 0), ("twin", 1), ("correction", 3), ("duplicate", 5)],
)
def test_replay_batch_matches_scalar(
    tmp_path, pricing_engine, monkeypatch, case, scalar_calls
):
    monkeypatch.setattr(common, "utc_now", lambda: "2026-11-10T00:00:00Z")
    stored = [_row(n) for n in range(20)]
    incoming = {
        "replay": stored,
        "append": [_row(60), *stored[:9], _row(50), *stored[9:], _row(70)],
        "twin": stored,
        # New rows on either side of a correction must keep their insert order.
        "correction": [
            _row(60),
            *stored[:5],
            replace(stored[5], output_tokens=37),
            *stored[6:],
            _row(50),
        ],
        "duplicate": [
            stored[3],
            replace(stored[3], output_tokens=37),
            stored[3],
            _row(60),
            _row(60),
        ],
    }[case]
    calls = []
    scalar = db.upsert_usage_event

    def counted(connection, event):
        calls.append(event.raw_id)
        return scalar(connection, event)

    monkeypatch.setattr(db, "upsert_usage_event", counted)

    def exercise(path):
        _persist(path, pricing_engine, stored)
        if case == "twin":
            _add_legacy_twin(path, stored[7])
        calls.clear()
        result = _persist(path, pricing_engine, incoming)
        return result, _snapshot(path)

    batched = exercise(tmp_path / "batch.db")
    assert len(calls) == scalar_calls
    result, tables = batched
    assert not tables[1]
    if case == "replay":
        assert result["eventsWritten"] == result["usageRowsChanged"] == 0
    if case == "twin":
        assert result["eventsWritten"] == 0 and result["usageRowsChanged"] == 1
    if case == "append":
        assert [row[1] for row in tables[2][-3:]] == [
            "synthetic-60",
            "synthetic-50",
            "synthetic-70",
        ]
    monkeypatch.setattr(common, "USAGE_INSERT_BATCH", 1)
    assert batched == exercise(tmp_path / "scalar.db")


@pytest.mark.parametrize("correct", [False, True])
def test_failed_mixed_batch_restores_corrections_twins_and_journal(
    tmp_path, pricing_engine, correct
):
    path = tmp_path / "mixed-failure.db"
    stored = [_row(n) for n in range(20)]
    _persist(path, pricing_engine, stored)
    incoming = [*stored, _row(59), _row(60)]
    if correct:
        _add_legacy_twin(path, stored[7])
        incoming[5] = replace(stored[5], output_tokens=37)
    with db.connect(path) as conn:
        conn.execute(
            "CREATE TRIGGER reject_sample BEFORE INSERT ON usage_events "
            "WHEN NEW.raw_id='synthetic-60' BEGIN SELECT RAISE(ABORT,'test failure'); END"
        )
    before = _snapshot(path)
    with pytest.raises(sqlite3.IntegrityError, match="test failure"):
        _persist(path, pricing_engine, incoming)
    assert _snapshot(path) == before


def test_saved_identity_skips_only_its_own_target_lookup(
    tmp_path, pricing_engine, monkeypatch
):
    from spend_app.adapters import event_identity
    from spend_app.adapters.event_identity import Observation, reconcile

    path = tmp_path / "overlap.db"
    old, late = (replace(_row(1), raw_id=name) for name in ("old-id", "late-copy"))
    foreign = replace(
        _row(1), raw_id="foreign", source="opencode_local", tool_key="opencode"
    )
    _persist(path, pricing_engine, [old, late, foreign])
    row = replace(_row(1), raw_id="canonical")
    looked_up = []
    lookup = event_identity.stored_event

    def counted(connection, raw_id):
        looked_up.append(raw_id)
        return lookup(connection, raw_id)

    monkeypatch.setattr(event_identity, "stored_event", counted)

    def accept(connection, revision, *aliases):
        looked_up.clear()
        rows = reconcile(connection, [Observation(row, aliases, revision, "test")])
        # Every pass keeps the ID stored before canonical IDs existed.
        assert [item.raw_id for item in rows] == ["old-id"]
        return list(looked_up)

    def remaining(connection):
        return [
            r[0]
            for r in connection.execute("SELECT raw_id FROM usage_events ORDER BY id")
        ]

    with db.connect(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        assert accept(conn, 1, "old-id") == ["canonical", "old-id"]
        assert accept(conn, 1, "old-id") == ["canonical"]
        assert remaining(conn) == ["old-id", "late-copy", "foreign"]
        # A later proven overlap is still found and removed. Another source is not.
        assert accept(conn, 2, "old-id", "late-copy", "foreign") == [
            "canonical",
            "late-copy",
            "foreign",
        ]
        assert remaining(conn) == ["old-id", "foreign"]
        # A saved identity still names its target after that row disappears.
        conn.execute("DELETE FROM usage_events WHERE raw_id='old-id'")
        assert accept(conn, 2, "old-id") == ["canonical"]
