"""Maintenance prunes stay off the first pass of a service session, and still happen across restarts."""

from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from spend_app import db, scheduler
from spend_app.db import connect, initialize


def _journal_rows(path: Path) -> int:
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute("SELECT count(*) FROM usage_changes").fetchone()[0]


def _add_superseded_changes(path: Path, raw_id: str, times: int) -> None:
    with connect(path) as connection:
        connection.executemany("INSERT INTO usage_changes(raw_id) VALUES(?)", [(raw_id,)] * times)


def test_the_first_pass_of_a_session_never_prunes(tmp_path):
    path = tmp_path / "spend.db"
    initialize(path)
    _add_superseded_changes(path, "a", 50)
    clock = scheduler.PruneClock()
    assert clock.after_pass(path, 0.0, now_wall=1_000.0) is False
    assert _journal_rows(path) == 50
    assert clock.after_pass(path, 15.0, now_wall=1_015.0) is True  # overdue: nothing stored yet
    assert _journal_rows(path) == 1


def test_a_service_restarted_every_minute_still_prunes_on_the_interval(tmp_path):
    """Thirty three-pass sessions, a minute apart: the journal never grows without bound."""
    path = tmp_path / "spend.db"
    initialize(path)
    wall = 10_000.0
    prunes = 0
    largest = 0
    for session in range(30):
        clock = scheduler.PruneClock()
        _add_superseded_changes(path, f"raw-{session % 3}", 40)
        largest = max(largest, _journal_rows(path))
        for n in range(3):
            prunes += clock.after_pass(path, now_mono=n * 15.0, now_wall=wall + n * 15.0)
        wall += 60.0  # the next start comes a minute later: well under the 300 s interval
    # 30 minutes of sessions at one prune per 300 s is six prunes (the first at once), not thirty and not zero.
    assert 5 <= prunes <= 7
    assert largest <= 40 * 6 + 3  # at most about one interval of churn waits for the next prune
    assert _journal_rows(path) <= 40 * 6 + 3


def test_a_session_that_pruned_recently_waits_out_the_rest_of_the_interval(tmp_path):
    path = tmp_path / "spend.db"
    initialize(path)
    scheduler.run_maintenance_prunes(path, now=5_000.0)
    assert scheduler.prune_wait_seconds(path, now=5_100.0) == scheduler.PRUNE_INTERVAL_SECONDS - 100.0
    clock = scheduler.PruneClock()
    clock.after_pass(path, 0.0, now_wall=5_100.0)
    assert clock.after_pass(path, 15.0, now_wall=5_115.0) is False
    # Later in the same session, once the interval has passed, it runs.
    assert clock.after_pass(path, 15.0 + 190.0, now_wall=5_305.0) is True


def test_missing_unreadable_or_future_stored_times_count_as_overdue(tmp_path):
    path = tmp_path / "spend.db"
    initialize(path)
    assert scheduler.prune_wait_seconds(path, now=9_000.0) == 0.0  # nothing stored
    for value in ("not a number", "99999999999999"):
        with connect(path) as connection:
            connection.execute(
                "INSERT INTO app_meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (scheduler.PRUNE_KEY, value),
            )
        assert scheduler.prune_wait_seconds(path, now=9_000.0) == 0.0
    assert scheduler.prune_wait_seconds(tmp_path / "missing.db", now=9_000.0) == 0.0


def _start_clock(path, *keys):
    initialize(path)
    with connect(path) as conn:
        conn.executemany("INSERT INTO usage_changes(raw_id) VALUES(?)", ((key,) for key in keys))
    clock = scheduler.PruneClock()
    assert not clock.after_pass(path, 0, now_wall=0)
    assert clock.after_pass(path, 301, now_wall=301)
    return clock


def _dump(path):
    with closing(sqlite3.connect(path)) as conn:
        return list(conn.iterdump())


def test_scheduled_prunes_match_full_prunes_including_acknowledgments_and_retention(tmp_path, monkeypatch):
    path, reference = tmp_path / "spend.db", tmp_path / "reference.db"
    clock = _start_clock(path, "a", "a", "b", "c", "d", "e")
    monkeypatch.setattr(db, "USAGE_MARKS_RETAINED", 2)
    for i, (tail, cursor) in enumerate([
        (("new", "b", "b", "new", "c"), "bad"),
        ((), '{"change_seq": 5}'),
        (("b", "a", "a", "again"), '{"change_seq": 8}'),
        (("e", "next"), '{"change_seq": 15}'),
        (("b",) * 4100, '{"change_seq": 16}'),
    ], start=2):
        with connect(path) as conn:
            conn.executemany("INSERT INTO usage_changes(raw_id) VALUES(?)", ((key,) for key in tail))
            conn.executemany("INSERT OR REPLACE INTO app_meta(key,value) VALUES(?,?)", [
                ("sync.cursor.v1:one", cursor), ("sync.cursor.v1:two", '{"change_seq": 12}'),
            ])
            conn.execute("INSERT OR REPLACE INTO sync_usage_receipts VALUES('machine', x'01', 1)")
            conn.execute("INSERT OR REPLACE INTO sync_usage_conflicts VALUES('machine', x'02', 'a', '{}', 1)")
        # Clone after the random marks have been assigned. Compare all rows,
        # including the retained checkpoints and the maintenance timestamp.
        with closing(sqlite3.connect(path)) as src, closing(sqlite3.connect(reference)) as dst:
            src.backup(dst)
        scheduler.run_maintenance_prunes(reference, now=i * 301)
        assert clock.after_pass(path, i * 301, now_wall=i * 301)
        assert _dump(path) == _dump(reference)


def test_idle_and_small_appends_do_bounded_work_even_with_stale_statistics(tmp_path, monkeypatch):
    path = tmp_path / "spend.db"
    initialize(path)
    with connect(path) as conn:
        conn.execute("INSERT INTO usage_changes(raw_id) VALUES('a')")
        conn.execute("ANALYZE idx_usage_change_marks_raw")
    clock = _start_clock(path, *(str(i) for i in range(10_000)))

    @contextmanager
    def bounded_writer(database):
        with connect(database) as conn:
            # A single scan of the old rows would exceed this budget.
            conn.set_progress_handler(lambda: 1, 20_000)
            yield conn

    monkeypatch.setattr(scheduler, "connect", bounded_writer)
    assert clock.after_pass(path, 602, now_wall=602)
    _add_superseded_changes(path, "new", 1)
    assert clock.after_pass(path, 903, now_wall=903)
    _add_superseded_changes(path, "a", 3)
    assert clock.after_pass(path, 1204, now_wall=1204)
    assert _journal_rows(path) == 10_002
    with connect(path) as conn:
        assert [r[0] for r in conn.execute("SELECT seq FROM usage_changes WHERE raw_id='a'")] == [10_005]


def test_restore_before_compaction_with_the_same_final_mark(tmp_path):
    path = tmp_path / "spend.db"
    clock = _start_clock(path, "a", "b")
    _add_superseded_changes(path, "a", 2)
    before = path.read_bytes()  # all connections closed, including the last WAL writer
    assert clock.after_pass(path, 602, now_wall=602)
    assert _journal_rows(path) == 2
    path.write_bytes(before)  # same file, schema and final mark, with duplicates
    assert _journal_rows(path) == 4
    assert clock.after_pass(path, 903, now_wall=903)
    assert _journal_rows(path) == 2


def test_in_place_restore_after_clock_rewind_cannot_reuse_a_pre_compaction_stamp(tmp_path):
    path = tmp_path / "spend.db"
    clock = _start_clock(path, "a", "b")
    _add_superseded_changes(path, "a", 1)
    before = path.read_bytes()
    assert clock.after_pass(path, 602, now_wall=602)
    assert clock.after_pass(path, 903, now_wall=301)
    path.write_bytes(before)
    assert clock.after_pass(path, 1204, now_wall=1204)
    assert _journal_rows(path) == 2


@pytest.mark.parametrize("initial,later,reused,key", [
    (301.0, 602.0, 301.0, "a"),         # a new clock rewinds to an earlier prune
    (301.0, 602.0, 301.000001, "a"),    # near but distinct
    (602.0, 301.0, 602.0, "b"),         # forward reuse, with the same first and last rows
])
def test_in_place_restore_across_clocks(tmp_path, initial, later, reused, key):
    path = tmp_path / "spend.db"
    initialize(path)
    with connect(path) as conn:
        conn.execute("INSERT INTO usage_changes(raw_id) VALUES('a'),('b')")
    first = scheduler.PruneClock()
    assert not first.after_pass(path, 0, now_wall=0)
    assert first.after_pass(path, 301, now_wall=initial)
    _add_superseded_changes(path, key, 2)
    saved = path.read_bytes()
    assert first.after_pass(path, 602, now_wall=later)

    second = scheduler.PruneClock()
    assert not second.after_pass(path, 0, now_wall=0)
    assert second.after_pass(path, 301, now_wall=reused)
    path.write_bytes(saved)
    assert not second.after_pass(path, 302, now_wall=903)
    assert _journal_rows(path) == 4
    assert second.after_pass(path, 602, now_wall=903)
    assert _journal_rows(path) == 2
    _add_superseded_changes(path, key, 1)
    assert second.after_pass(path, 903, now_wall=1204)
    assert second.after_pass(path, 1204, now_wall=1505)
    with connect(path) as conn:
        assert dict(conn.execute("SELECT seq,raw_id FROM usage_changes")) == (
            {2: "b", 5: "a"} if key == "a" else {1: "a", 5: "b"}
        )


def test_clock_rolls_back_between_due_check_and_first_commit(tmp_path, monkeypatch):
    path = tmp_path / "spend.db"
    _start_clock(path, "a", "b")
    _add_superseded_changes(path, "b", 2)
    before = path.read_bytes()
    clock = scheduler.PruneClock()
    assert not clock.after_pass(path, 1)
    monkeypatch.setattr(scheduler, "time", SimpleNamespace(time=iter([602, 301]).__next__))
    assert clock.after_pass(path, 602)
    assert _journal_rows(path) == 2
    path.write_bytes(before)
    assert clock.after_pass(path, 903, now_wall=903)
    assert _journal_rows(path) == 2


def test_restart_with_a_gap_accepts_acknowledgements_but_checks_new_gaps(tmp_path):
    path = tmp_path / "spend.db"
    first = _start_clock(path, "a", "b", "c")
    assert first.after_pass(path, 602, now_wall=602)
    _add_superseded_changes(path, "c", 1)
    saved = path.read_bytes()
    assert first.after_pass(path, 903, now_wall=1)
    second = scheduler.PruneClock()
    assert not second.after_pass(path, 0, now_wall=0)
    assert second.after_pass(path, 301, now_wall=301)
    positions = second._compaction[1].positions
    with connect(path) as conn:
        conn.execute("INSERT INTO app_meta VALUES('sync.cursor.v1:hub', '{\"change_seq\":1}')")
    assert second.after_pass(path, 602, now_wall=602)
    assert second._compaction[1].positions is positions
    # A missing new position offsets the restored duplicate in the total.
    path.write_bytes(saved)
    with connect(path) as conn:
        conn.execute("INSERT INTO usage_changes(seq,raw_id) VALUES(6,'d')")
    assert second.after_pass(path, 903, now_wall=903)
    assert _journal_rows(path) == 4


def test_reused_positions_on_a_restored_branch_require_a_full_prune(tmp_path):
    path = tmp_path / "spend.db"
    clock = _start_clock(path, "a", "b")
    branch = path.read_bytes()
    _add_superseded_changes(path, "c", 2)
    assert clock.after_pass(path, 602, now_wall=602)
    path.write_bytes(branch)
    _add_superseded_changes(path, "b", 2)
    with connect(path) as conn:
        conn.execute("UPDATE app_meta SET value='602' WHERE key=?", (scheduler.PRUNE_KEY,))
    assert clock.after_pass(path, 903, now_wall=903)
    assert _journal_rows(path) == 2


@pytest.mark.parametrize("damage", [
    "DROP INDEX idx_usage_change_marks_raw",
    "DROP TRIGGER journal_usage_changes_checkpoint",
    "DELETE FROM usage_change_marks WHERE seq=2",
    "DELETE FROM usage_change_marks WHERE seq=3",
])
def test_incomplete_change_tracking_falls_back_to_the_journal(tmp_path, damage):
    path = tmp_path / "spend.db"
    clock = _start_clock(path, "a", "b")
    _add_superseded_changes(path, "a", 2)
    with connect(path) as conn:
        conn.execute(damage)
    assert clock.after_pass(path, 602, now_wall=602)
    with connect(path) as conn:
        assert dict(conn.execute("SELECT seq,raw_id FROM usage_changes")) == {2: "b", 4: "a"}


def test_a_stale_mark_cannot_delete_an_unrelated_journal_row(tmp_path):
    path = tmp_path / "spend.db"
    clock = _start_clock(path, "a", "b", "c")
    with connect(path) as conn:
        conn.execute("UPDATE usage_change_marks SET raw_id='a' WHERE seq=2")
    _add_superseded_changes(path, "a", 1)
    assert clock.after_pass(path, 602, now_wall=602)
    with connect(path) as conn:
        assert dict(conn.execute("SELECT seq,raw_id FROM usage_changes")) == {2: "b", 3: "c", 4: "a"}


@pytest.mark.parametrize("damage", [
    "DELETE FROM usage_change_marks WHERE seq=1",
    "UPDATE usage_change_marks SET raw_id='b' WHERE seq=1",
    "ALTER TABLE usage_change_marks RENAME COLUMN mark TO old_mark",
    "DROP INDEX idx_usage_change_marks_raw; CREATE INDEX idx_usage_change_marks_raw "
    "ON usage_change_marks(raw_id,seq) WHERE legacy=0",
])
def test_older_mark_damage_never_decides_which_changes_survive(tmp_path, damage):
    path = tmp_path / "spend.db"
    clock = _start_clock(path, "a", "b")
    with connect(path) as conn:
        conn.executescript(damage)
    for tick, key in enumerate(("a", "b", "a"), start=2):
        _add_superseded_changes(path, key, 1)
        assert clock.after_pass(path, tick * 301, now_wall=tick * 301)
        with connect(path) as conn:
            assert dict(conn.execute("SELECT seq,raw_id FROM usage_changes")) == {
                tick: "b" if key == "a" else "a", tick + 1: key,
            }


def test_colliding_candidates_cannot_remove_a_different_id(tmp_path, monkeypatch):
    path = tmp_path / "spend.db"
    monkeypatch.setattr(db, "hash", lambda _: 0, raising=False)
    clock = _start_clock(path, "a")
    _add_superseded_changes(path, "b", 2)
    _add_superseded_changes(path, "c", 1)
    assert clock.after_pass(path, 602, now_wall=602)
    with connect(path) as conn:
        assert dict(conn.execute("SELECT seq,raw_id FROM usage_changes")) == {1: "a", 3: "b", 4: "c"}


def test_probes_wrap_and_wide_sequences_fall_back_to_sql(tmp_path, monkeypatch):
    path = tmp_path / "spend.db"
    # Three different fingerprints start in the last slot.
    monkeypatch.setattr(db, "hash", lambda key: (key[0] << 32) | 31, raising=False)
    clock = _start_clock(path, "a", "b", "c")
    _add_superseded_changes(path, "b", 2)
    assert clock.after_pass(path, 602, now_wall=602)
    with connect(path) as conn:
        assert dict(conn.execute("SELECT seq,raw_id FROM usage_changes")) == {1: "a", 3: "c", 5: "b"}
        conn.execute("INSERT INTO usage_changes(seq,raw_id) VALUES(4294967295,'a'),(4294967296,'c')")
    assert clock.after_pass(path, 903, now_wall=903)
    with connect(path) as conn:
        assert dict(conn.execute("SELECT seq,raw_id FROM usage_changes")) == {4294967295: "a", 5: "b", 4294967296: "c"}


@pytest.mark.parametrize("limit", [0, 3])
def test_oversized_journals_still_compact_and_resume_after_acknowledgement(tmp_path, monkeypatch, limit):
    path = tmp_path / "spend.db"
    monkeypatch.setattr(db, "_MAX_USAGE_POSITIONS", limit)
    clock = _start_clock(path, "a", "b", "c", "d")
    _add_superseded_changes(path, "a", 3)
    assert clock.after_pass(path, 602, now_wall=602)
    assert _journal_rows(path) == 4
    with connect(path) as conn:
        conn.execute("INSERT INTO app_meta VALUES('sync.cursor.v1:first', '{\"change_seq\":4}')")
    _add_superseded_changes(path, "b", 1)
    assert clock.after_pass(path, 903, now_wall=903)
    _add_superseded_changes(path, "a", 1)
    assert clock.after_pass(path, 1204, now_wall=1204)
    with connect(path) as conn:
        assert dict(conn.execute("SELECT seq,raw_id FROM usage_changes")) == {8: "b", 9: "a"}


@pytest.mark.parametrize("failure", ["rollback", "disconnect"])
def test_failed_maintenance_never_advances_the_checkpoint(tmp_path, monkeypatch, failure):
    path = tmp_path / "spend.db"
    clock = _start_clock(path, "a", "b")
    _add_superseded_changes(path, "a", 2)
    before = _dump(path)

    @contextmanager
    def fail_before_commit(database):
        with connect(database) as conn:
            yield conn
            if failure == "disconnect":
                conn.close()
            else:
                raise RuntimeError("simulated rollback")

    with monkeypatch.context() as patch:
        patch.setattr(scheduler, "connect", fail_before_commit)
        with pytest.raises(sqlite3.ProgrammingError if failure == "disconnect" else RuntimeError):
            clock.after_pass(path, 602, now_wall=602)
    assert _dump(path) == before
    assert clock.after_pass(path, 903, now_wall=903)
    assert _journal_rows(path) == 2
