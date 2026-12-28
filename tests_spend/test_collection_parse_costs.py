"""Synthetic checks for collection batching, parser parity and short-lived readers."""

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from spend_app import db, usage_codec
from spend_app.adapters import event_identity as identity
from spend_app.adapters import opencode_schema, zcode_transcript
from spend_app.adapters.common import UsageRow, _unpriced_from_row
from spend_app.ingest import scheduled_pass


def _observation(index, session, source="codex_local"):
    row = UsageRow(
        source=source,
        tool_key="codex",
        model_key="northwind",
        session_id=session,
        occurred_at=datetime(2026, 12, 1, tzinfo=UTC),
        project=None,
        raw_id=f"new-{index}",
        input_tokens=14,
        cached_input_tokens=3,
        cache_write_tokens=2,
        cache_write_1h_tokens=1,
        output_tokens=7,
        reasoning_tokens=2,
        cost_usd=None,
    )
    return identity.Observation(row, (f"alias-{index}",), 1, "test")


@pytest.mark.parametrize("source", ["codex_local", "claude_local"])
def test_append_requires_disjoint_ids_and_absence_in_every_store(tmp_path, source):
    path = tmp_path / "local.db"
    db.initialize(path)
    group = {f"new-{n}": _observation(n, "local", source) for n in range(101)}
    with db.connect(path) as conn:
        assert identity._new_transcript_keys(conn, group) is None
        conn.execute("BEGIN IMMEDIATE")
        keys = identity._new_transcript_keys(conn, group)
        assert len(keys) == 202
        shared = replace(group["new-0"], aliases=("new-100",))
        assert identity._new_transcript_keys(conn, group | {"new-0": shared}) is None
        for target in ("new-100", "alias-100"):
            # A target may predate identity metadata or belong to another
            # source. Either representation requires ordered reconciliation.
            sample = replace(group["new-100"].row, raw_id=target)
            conn.execute("SAVEPOINT twin")
            db.upsert_unpriced_event(conn, _unpriced_from_row(sample))
            assert identity._new_transcript_keys(conn, group) is None
            conn.execute("ROLLBACK TO twin")
            conn.execute("RELEASE twin")
            for prefix, kind in db.USAGE_KEY_PREFIXES.items():
                key = prefix + keys[target]
                _, _, digest = db.split_usage_key(key)
                for encoding in (source, usage_codec.SOURCE_CODES[source]):
                    conn.execute("SAVEPOINT legacy")
                    conn.execute(
                        "INSERT INTO usage_keys VALUES(?,?,?,?)",
                        (kind, encoding, digest, "1"),
                    )
                    assert identity._new_transcript_keys(conn, group) is None
                    conn.execute("ROLLBACK TO legacy")
                    conn.execute("RELEASE legacy")
                conn.execute("INSERT INTO app_meta VALUES(?,?)", (key, "1"))
                assert identity._new_transcript_keys(conn, group) is None
                conn.execute("DELETE FROM app_meta WHERE key=?", (key,))
        assert identity._new_transcript_keys(conn, group) == keys
        identity.reconcile(conn, list(group.values()))
        assert identity._new_transcript_keys(conn, group) is None
        conn.rollback()
        conn.execute("BEGIN IMMEDIATE")
        assert identity._new_transcript_keys(conn, group) == keys


def test_zcode_preserves_session_order_and_sqlite_affinity(monkeypatch):
    items = [_observation(i, str(i % 503), "zcode_local") for i in range(1006)]
    for sid in (None, "", 782):
        items.append(_observation(len(items), sid, "zcode_local"))
    # A native database ID blocks a new observation from the transcript
    # family and vice versa. A NULL session never matches an SQL equality.
    order = {item.row.session_id for item in items}
    expected = [
        x
        for sid in order
        for x in items
        if x.row.session_id == sid and sid not in ("1", "", 782)
    ]
    seen = []
    monkeypatch.setattr(identity, "reconcile", lambda _, rows, issues: rows)
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        for table in ("usage_events", "unpriced_usage_events"):
            conn.execute(
                f"CREATE TABLE {table}(source TEXT, session_id TEXT, raw_id TEXT)"
            )
        conn.executemany(
            "INSERT INTO usage_events VALUES (?, ?, ?)",
            [
                (s, i, "zcode-transcript:conflict")
                for s, i in [("other", "3"), ("zcode_local", ""), ("zcode_local", None)]
            ],
        )
        conn.executemany(
            "INSERT INTO unpriced_usage_events VALUES ('zcode_local', ?, 'zcode-transcript:conflict')",
            [("1",), ("782",)],
        )
        conn.set_trace_callback(lambda sql: seen.append("session_id IN" in sql))
        issues = []
        assert zcode_transcript.reconcile(conn, items, issues) == expected
        assert len(issues) == 4
        assert sum(seen) == 4


@pytest.mark.parametrize("role", ["type", "role", None])
def test_opencode_projection_keeps_cost_conversion_and_malformed_rows(role):
    with closing(sqlite3.connect(":memory:")) as conn:
        table = "session_message" if role else "message"
        extra = f", {role} TEXT COLLATE NOCASE" if role else ""
        conn.execute(
            f"CREATE TABLE {table}(id TEXT, session_id TEXT, data TEXT{extra})"
        )
        fields = (
            "id",
            "sessionID",
            "role",
            "modelID",
            "providerID",
            "model",
            "tokens",
            "time",
            "cost",
            "path",
        )
        reference = (
            "json_object("
            + ",".join(f"'{f}',json_extract(?1,'$.{f}')" for f in fields)
            + ")"
        )
        expected = []

        def add(identity, payload, selected):
            params = (
                (identity, "local", payload, selected)
                if role
                else (identity, "local", payload)
            )
            conn.execute(
                f"INSERT INTO {table} VALUES ({','.join('?' for _ in params)})", params
            )

        add("bad", "{", "user")
        add("missing", None, "assistant")
        add("nonassistant", '{"role":"user","tokens":{}}', "ASSISTANT")
        for i, cost in enumerate(
            (None, True, False, 0.12345678912345678, 0, 17, "0.003")
        ):
            data = {
                "id": f"m{i}",
                "role": "assistant",
                "sessionID": "local",
                "providerID": "opencode-go",
                "modelID": "sample",
                "tokens": {"input": 4, "output": 8, "cache": {"read": 1, "write": 0}},
                "time": {"created": 1796083200000},
                "cost": cost,
            }
            payload = json.dumps(data)
            add(data["id"], payload, "assistant")
            old = conn.execute("SELECT " + reference, (payload,)).fetchone()[0]
            expected.append(
                opencode_schema.parse_message(
                    old, role="assistant", format="v2" if role else "v1"
                )
            )
        columns = opencode_schema.schema_columns(conn)
        assert opencode_schema.read_messages(conn, columns, limit=3) == ([], 2)
        assert opencode_schema.read_messages(conn, columns, session_ids=["local"]) == (
            expected,
            2,
        )


@pytest.mark.skipif(sqlite3.threadsafety != 3, reason="serialized SQLite required")
def test_pass_reader_uses_new_snapshot_and_discards_unfinished_work(
    tmp_path, monkeypatch
):
    path = tmp_path / "local.db"
    monkeypatch.setattr(db, "_HANDLE_IDLE_SECONDS", 30)
    with scheduled_pass():
        db.initialize(path)
        with db.settings_reader(path) as first:
            assert not first.in_transaction
        with db.connect(path) as writer:
            writer.execute("INSERT INTO app_meta VALUES ('sample','fresh')")
        with db.collection_reader(path, fallback=None) as reader:
            assert reader is first
            assert (
                reader.execute(
                    "SELECT value FROM app_meta WHERE key='sample'"
                ).fetchone()["value"]
                == "fresh"
            )
            with pytest.raises(sqlite3.OperationalError):
                reader.execute("DELETE FROM app_meta WHERE key='sample'")
            # sqlite3 can auto-BEGIN before rejecting the forbidden DML.
            # Finish that intentional failure before testing normal reuse.
            reader.rollback()
        db.initialize(path)
        with db.settings_reader(path) as check:
            assert (
                check is first
                and not check.in_transaction
                and check.row_factory is None
            )
        with db.collection_reader(path, fallback=None) as borrowed:
            borrowed.execute("BEGIN")
        with pytest.raises(sqlite3.ProgrammingError):
            first.execute("SELECT 1")
        with db.collection_reader(path, fallback=None) as miss:
            assert miss is None
