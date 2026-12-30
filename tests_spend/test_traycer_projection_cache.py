import json
import os
import shutil
import sqlite3
from collections import OrderedDict
from contextlib import closing

import pytest

from spend_app import connection_paths
from spend_app.adapters import traycer_local as traycer, unchanged


@pytest.fixture
def parsed(monkeypatch):
    calls = []
    original = traycer.parse_projection

    def count(**kwargs):
        calls.append(kwargs["chat_id"])
        return original(**kwargs)

    monkeypatch.setattr(traycer, "_PROJECTION_CACHE", OrderedDict())
    monkeypatch.setattr(traycer, "parse_projection", count)
    return calls


def projection(*outputs):
    return json.dumps({
        "settings": {"harnessId": "grok", "model": "grok-4.6"},
        "events": [
            {"body": {"timestamp": 1_788_300_000_000 + i, "metadata": {
                "usage": {"inputTokens": 10, "outputTokens": n, "totalTokens": 10 + n}
            }}}
            for i, n in enumerate(outputs)
        ],
    })


def write_chats(path, count, offset=0):
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE chat_projection("
                           "chat_id TEXT PRIMARY KEY, through_seq INTEGER, projection_json TEXT)")
        connection.executemany("INSERT INTO chat_projection VALUES(?, 1, ?)",
                               ((str(i), projection(i + offset + 1)) for i in range(count)))
        connection.commit()


@pytest.mark.parametrize("count", [63, 64, 65, 96, 512])
def test_sequential_scans_keep_every_available_hit_in_original_order(tmp_path, parsed, count):
    path = tmp_path / "chat.db"
    write_chats(path, count)
    expected = {str(i): [i + 1] for i in range(count)}
    cold = traycer.parse_database(path, observations=True)
    assert parsed == list(expected)
    assert len(traycer._PROJECTION_CACHE) == min(count, 64)
    overflow = max(0, count - 64)
    parsed.clear()
    assert traycer.parse_database(path) == [item.row for item in cold]
    assert len(parsed) == overflow

    for position in (count - 1, count - 1, 0, count // 2):
        chat = str(position)
        expected[chat].append(7)
        with closing(sqlite3.connect(path)) as connection:
            connection.execute("UPDATE chat_projection SET through_seq=through_seq+1, "
                               "projection_json=? WHERE chat_id=?", (projection(*expected[chat]), chat))
            connection.commit()
        parsed.clear()
        resident = {key[1] for key in traycer._PROJECTION_CACHE}
        rows = traycer.parse_database(path, observations=True)
        assert parsed == [key for key in expected if key == chat or key not in resident]
        assert len(traycer._PROJECTION_CACHE) == min(count, 64)
        assert [(o.row.session_id, o.row.output_tokens) for o in rows] == [
            (f"traycer:{key}", value) for key, outputs in expected.items() for value in outputs
        ]


def test_shared_capacity_isolates_stores_and_forgets_deleted_chats(tmp_path, parsed):
    first, second = tmp_path / "a.db", tmp_path / "b.db"
    write_chats(first, 40)
    write_chats(second, 40, offset=100)
    a = traycer.parse_database(first)
    b = traycer.parse_database(second)
    assert (a[-1].output_tokens, b[-1].output_tokens) == (40, 140)
    for _ in range(2):
        parsed.clear()
        assert traycer.parse_database(first) == a
        assert traycer.parse_database(second) == b
        assert len(parsed) == 16
        assert len(traycer._PROJECTION_CACHE) == 64

    with closing(sqlite3.connect(first)) as connection:
        connection.execute("DELETE FROM chat_projection WHERE chat_id='39'")
        connection.commit()
        assert traycer.parse_database(first) == a[:-1]
        connection.execute("INSERT INTO chat_projection VALUES('39', 1, ?)", (projection(999),))
        connection.commit()
    assert traycer.parse_database(first)[-1].output_tokens == 999
    assert traycer.parse_database(second) == b


@pytest.mark.parametrize("wal", [False, True])
def test_same_sequence_correction_alongside_an_append(tmp_path, parsed, wal):
    path = tmp_path / "chat.db"
    write_chats(path, 65)
    with closing(sqlite3.connect(path)) as connection:
        if wal:
            assert connection.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        before = traycer.parse_database(path, observations=True)
        # Change a resident chat without advancing its sequence or changing the body length.
        connection.execute("UPDATE chat_projection SET projection_json=? WHERE chat_id='32'", (projection(77),))
        connection.execute("UPDATE chat_projection SET through_seq=2, projection_json=? WHERE chat_id='64'",
                           (projection(65, 7),))
        connection.commit()
        parsed.clear()
        after = traycer.parse_database(path, observations=True)
        assert after[32].row.output_tokens == 77
        assert after[32].row.raw_id == before[32].row.raw_id
        assert after[32].aliases == before[32].aliases
        assert after[-1].row.output_tokens == 7
        assert "32" in parsed and "64" in parsed and len(parsed) <= 3
        connection.execute("UPDATE chat_projection SET projection_json='{' WHERE chat_id='32'")
        connection.commit()
        issues = []
        rows = traycer.parse_database(path, issues=issues)
        assert issues == ["invalid_traycer_projection"]
        assert all(row.session_id != "traycer:32" for row in rows)


def test_forced_ingest_detects_in_place_restore_with_matching_signature(tmp_path, pricing_engine, parsed, monkeypatch):
    source, archive, dest = tmp_path / "chat.db", tmp_path / "archive.db", tmp_path / "spend.db"
    for path, output in ((source, 10), (archive, 99)):
        with closing(sqlite3.connect(path)) as connection:
            connection.execute("CREATE TABLE chat_projection("
                               "chat_id TEXT PRIMARY KEY, through_seq INTEGER, projection_json TEXT)")
            connection.executemany("INSERT INTO chat_projection VALUES (?, 5, ?)", (
                (str(i), projection(output if i == 32 else 10).ljust(600)) for i in range(65)
            ))
            connection.commit()
            assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)

    def ingest():
        return traycer.ingest(database_path=dest, pricing=pricing_engine, database_glob=str(source))

    assert ingest()["eventsSeen"] == 65
    signature = connection_paths.file_signature(source)
    stat = source.stat()
    os.utime(archive, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    shutil.copy2(archive, source)
    restored = connection_paths.file_signature(source)
    assert signature[:3] == restored[:3] and signature[4:] == restored[4:]
    if signature != restored:
        # POSIX can change ctime on copy. Reproduce the equal Windows fingerprint.
        monkeypatch.setattr(connection_paths, "file_signature", lambda path, stat=None: signature)

    monkeypatch.setattr(unchanged, "FORCE_SECONDS", 0)
    parsed.clear()
    result = ingest()
    assert not result.get("unchanged") and result["usageRowsChanged"] == 1
    assert "32" in parsed and len(parsed) <= 2
    with closing(sqlite3.connect(dest.as_uri() + "?mode=ro", uri=True)) as connection:
        assert connection.execute("SELECT count(*), sum(output_tokens) FROM usage_events").fetchone() == (65, 739)


def test_duplicate_id_and_invalid_marker_do_not_hide_a_replacement(tmp_path, parsed):
    path = tmp_path / "chat.db"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE chat_projection(chat_id TEXT, through_seq INTEGER, projection_json TEXT)")
        connection.executemany("INSERT INTO chat_projection VALUES ('a', 1, ?)", [(projection(1),), (projection(2),)])
        connection.commit()
        # Preserve the original first-match lookup for each index entry.
        assert [row.output_tokens for row in traycer.parse_database(path)] == [1, 1]
        connection.execute("DELETE FROM chat_projection WHERE rowid=1")
        connection.commit()
        assert traycer.parse_database(path)[0].output_tokens == 2
        for marker in ("invalid", -1, 1.5):
            connection.execute("UPDATE chat_projection SET through_seq=?", (marker,))
            connection.commit()
            parsed.clear()
            assert traycer.parse_database(path) == traycer.parse_database(path)
            assert parsed == ["a", "a"]


def test_cache_is_scoped_to_destination_and_never_writes_the_source(tmp_path, parsed):
    source = tmp_path / "chat.db"
    write_chats(source, 1)
    before = source.read_bytes(), source.stat().st_mtime_ns
    first, second = tmp_path / "first.db", tmp_path / "second.db"
    rows = traycer.parse_database(source, database_path=first)
    assert traycer.parse_database(source, database_path=second) == rows
    observations = traycer.parse_database(source, database_path=first, observations=True)
    assert [observation.row for observation in observations] == rows
    assert parsed == ["0", "0"]
    assert (source.read_bytes(), source.stat().st_mtime_ns) == before
    replacement = tmp_path / "replacement.db"
    write_chats(replacement, 1, offset=10)
    replacement.replace(source)
    assert traycer.parse_database(source, database_path=first)[0].output_tokens == 11


def test_missing_markers_and_invalid_projections_retry_without_losing_neighbors(tmp_path, parsed):
    path = tmp_path / "chat.db"
    write_chats(path, 4)
    assert len(traycer.parse_database(path)) == 4
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("UPDATE chat_projection SET through_seq=NULL WHERE chat_id='0'")
        connection.execute("UPDATE chat_projection SET through_seq=2, projection_json='{' WHERE chat_id='1'")
        connection.execute("UPDATE chat_projection SET through_seq=2, projection_json=NULL WHERE chat_id='2'")
        connection.commit()
        for _ in range(2):
            parsed.clear()
            issues = []
            rows = traycer.parse_database(path, issues=issues)
            assert parsed == ["0", "1"]
            assert issues == ["invalid_traycer_projection"]
            assert [row.output_tokens for row in rows] == [1, 4]
        # An unavailable or malformed revision must not resurrect the previous body on rollback.
        connection.execute("UPDATE chat_projection SET through_seq=1, projection_json=? WHERE chat_id!='3'",
                           (projection(7),))
        connection.commit()
    issues = []
    assert [row.output_tokens for row in traycer.parse_database(path, issues=issues)] == [7, 7, 7, 4]
    assert not issues


@pytest.mark.parametrize("version_column", ["updated_at INTEGER,", ""])
def test_older_projection_schemas(tmp_path, parsed, version_column):
    path = tmp_path / "chat.db"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(f"CREATE TABLE chat_projection(chat_id TEXT, {version_column} projection_json TEXT)")
        connection.execute("INSERT INTO chat_projection(chat_id, projection_json) VALUES('a', ?)", (projection(1),))
        if version_column:
            connection.execute("UPDATE chat_projection SET updated_at=1")
        connection.commit()
        first = traycer.parse_database(path)
        assert traycer.parse_database(path) == first
        assert len(parsed) == (1 if version_column else 2)
        connection.execute("UPDATE chat_projection SET projection_json=?", (projection(2),))
        if version_column:
            connection.execute("UPDATE chat_projection SET updated_at=2")
        connection.commit()
    assert traycer.parse_database(path)[0].output_tokens == 2
