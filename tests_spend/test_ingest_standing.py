"""Standing source facts: counts, first-seen time and clearing."""

from datetime import UTC, datetime

from spend_app import ingest_standing
from spend_app.db import connect, initialize


def test_note_keeps_first_seen_and_clears_at_zero(tmp_path):
    database = tmp_path / "spend.db"
    initialize(database)
    first = datetime(2026, 11, 2, 9, 30, tzinfo=UTC)
    later = datetime(2026, 12, 10, 18, 5, tzinfo=UTC)
    with connect(database) as connection:
        ingest_standing.note(
            connection,
            "claude_local",
            ingest_standing.QUARANTINED_LINES,
            14,
            files=3,
            now=first,
        )
        # A later pass with the same standing facts rewrites nothing.
        before = connection.execute(
            "SELECT value FROM app_meta WHERE key='ingest.standing.v1:claude_local'"
        ).fetchone()[0]
        ingest_standing.note(
            connection,
            "claude_local",
            ingest_standing.QUARANTINED_LINES,
            14,
            files=3,
            now=later,
        )
        after = connection.execute(
            "SELECT value FROM app_meta WHERE key='ingest.standing.v1:claude_local'"
        ).fetchone()[0]
        assert before == after
        items = ingest_standing.read(connection, "claude_local")
        assert items == [
            {
                "kind": "quarantined_lines",
                "count": 14,
                "files": 3,
                "firstSeenAt": "2026-11-02T09:30:00Z",
            }
        ]
        assert ingest_standing.describe(items[0]) == (
            "14 lines in 3 files could not be read since 2026-11-02."
        )

        # More of the same fact keeps the original first-seen time.
        ingest_standing.note(
            connection,
            "claude_local",
            ingest_standing.QUARANTINED_LINES,
            17,
            files=4,
            now=later,
        )
        assert ingest_standing.read(connection, "claude_local")[0]["firstSeenAt"] == (
            "2026-11-02T09:30:00Z"
        )
        assert ingest_standing.read(connection, "claude_local")[0]["count"] == 17

        # Zero clears the fact and the row.
        ingest_standing.note(
            connection,
            "claude_local",
            ingest_standing.QUARANTINED_LINES,
            0,
            files=0,
            now=later,
        )
        assert ingest_standing.read(connection, "claude_local") == []
        assert connection.execute(
            "SELECT 1 FROM app_meta WHERE key='ingest.standing.v1:claude_local'"
        ).fetchone() is None


def test_read_all_groups_by_source_and_survives_a_missing_table(tmp_path):
    database = tmp_path / "spend.db"
    initialize(database)
    with connect(database) as connection:
        ingest_standing.note(
            connection, "claude_local", ingest_standing.QUARANTINED_LINES, 2, files=1
        )
        ingest_standing.note(
            connection, "opencode_local", ingest_standing.AMBIGUOUS_SESSIONS, 3
        )
        found = ingest_standing.read_all(connection)
    assert sorted(found) == ["claude_local", "opencode_local"]
    assert found["opencode_local"][0]["count"] == 3


def test_unknown_kind_still_renders():
    item = {"kind": "something_new", "count": 2, "firstSeenAt": "2026-11-02T09:30:00Z"}
    assert ingest_standing.describe(item) == "2 standing issue(s) since 2026-11-02."


def test_left_out_sessions_say_how_many_and_why():
    def text(kind, count):
        return ingest_standing.describe({"kind": kind, "count": count, "firstSeenAt": "2026-11-02T09:30:00Z"})

    # When these were first seen says nothing about them, so no date is added.
    assert text(ingest_standing.TRAYCER_SESSIONS, 101) == (
        "101 sessions started by Traycer are left out. "
        "They count only from Traycer's own records, if they are on this computer."
    )
    assert text(ingest_standing.TRAYCER_SESSIONS, 1).startswith("1 session started by Traycer is left out. It counts")
    assert text(ingest_standing.OTHER_APP_SESSIONS, 1) == (
        "1 session is left out, because myBurnRate does not know the app that started it."
    )
    assert text(ingest_standing.OTHER_APP_SESSIONS, 2) == (
        "2 sessions are left out, because myBurnRate does not know the app that started them."
    )
