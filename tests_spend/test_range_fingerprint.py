"""Native usage values events. Only billed-charge reports need the cost history."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest

from spend_app import aggregate, db, native_usage
from spend_app.timeutil import epoch_micros, iso_utc
from tests_spend.test_enriched_usage_equivalence import _insert_priced_row, _insert_unpriced_row
from tests_spend.test_harness_coverage_0623 import _settings


NOW = datetime(2026, 12, 28, 0, 30, tzinfo=UTC)
SCOPE = "a" * 64


def _charge(connection, amount, prefix=""):
    db.upsert_cost_bucket(connection, db.ProviderCostBucket(
        source="openai_admin", starting_at=iso_utc(NOW - timedelta(minutes=20)), ending_at=iso_utc(NOW),
        project_id=None, line_item="tokens", model_key=None, cost_usd=amount,
        raw_id=f"{prefix}openai-cost:{'b' * 64}:org:{SCOPE}", ingested_at=iso_utc(NOW),
        organization_scope=SCOPE,
    ))


def test_only_summary_reads_charges_and_refreshes_same_tick_conflicts(tmp_path, pricing_engine):
    path = tmp_path / "usage.db"
    db.initialize(path)
    settings = _settings(path)
    when = NOW - timedelta(minutes=5)
    with db.connect(path) as c:
        _insert_priced_row(
            c, raw_id=f"openai-usage:{'c' * 64}:org:{SCOPE}", source="openai_admin",
            tool_key="codex", model_key="gpt-5.6-sol", organization_scope_val=SCOPE,
            occurred_at=iso_utc(when), occurred_epoch_us=epoch_micros(when), is_exact=1,
        )
        _charge(c, 7)
        _charge(c, 12, "m:second:")

    def usage():
        queries = []
        with db.connect_readonly(path) as c, aggregate._report_snapshot(c):
            c.set_trace_callback(queries.append)
            result = native_usage.usage_report(settings, pricing_engine, now=NOW, period="week", _snapshot=c)
        assert not any("provider_cost_buckets" in sql.lower() for sql in queries)
        return result

    def charges():
        totals = aggregate.aggregate_summary_cached(
            database_path=path, pricing=pricing_engine, now=NOW, tool="all",
            window_key="1d", timezone=settings.timezone, cache_threshold=settings.cache_hit_threshold,
        )["totals"]
        return totals["reportedChargesUsd"], totals["reportedChargeConflictBuckets"]

    before = usage()
    assert before["organizationTotal"]["events"] == 1
    assert before["organizationScopeUnknown"] == 0
    assert charges() == (7, 1)
    with db.connect(path) as c:
        _charge(c, 12)
    assert usage() == before
    assert charges() == (12, 0)
    aggregate.reset_memo()
    assert usage() == before

    # This edit keeps every aggregate token and amount sum unchanged.
    with db.connect(path) as c:
        c.execute("UPDATE usage_events SET model_key='gpt-5.6-terra'")
    assert usage()["tools"][0]["models"][0]["key"] == "gpt-5.6-terra"


@pytest.mark.parametrize("missing", ["revisions", "staged_links"])
def test_charge_change_still_invalidates_legacy_reports(tmp_path, pricing_engine, missing):
    path = tmp_path / "legacy.db"
    db.initialize(path)
    settings = _settings(path)
    when = NOW - timedelta(minutes=5)
    with db.connect(path) as c:
        _insert_unpriced_row(
            c, raw_id="event", tool_key="codex", model_key="unknown",
            occurred_at=iso_utc(when), occurred_epoch_us=epoch_micros(when),
        )
        if missing == "revisions":
            c.execute("DELETE FROM app_meta WHERE key='cache.usage-revisions.v1'")
            c.execute("DROP TRIGGER cache_unpriced_usage_events_update")
        else:
            c.execute("DROP TRIGGER cache_staged_insert")

    def read():
        return native_usage.usage_report(settings, pricing_engine, now=NOW)

    original = read()
    assert original["total"]["events"] == 1
    with db.connect(path) as c:
        _charge(c, 7)
        if missing == "revisions":
            # The legacy sums cannot see a model-only change.
            c.execute("UPDATE unpriced_usage_events SET model_key='corrected'")
        else:
            # A priced twin outside Today hides the staged event inside Today.
            earlier = when - timedelta(days=1)
            _insert_priced_row(
                c, raw_id="event", tool_key="codex", model_key="gpt-5.6-sol",
                occurred_at=iso_utc(earlier), occurred_epoch_us=epoch_micros(earlier),
            )
    corrected = read()
    assert corrected != original
    aggregate.reset_memo()
    assert read() == corrected


def _read(settings, pricing, now, shared):
    if not shared:
        return native_usage.usage_report(settings, pricing, now=now)
    with db.connect_readonly(settings.database_path) as c, aggregate._report_snapshot(c):
        return native_usage.usage_report(settings, pricing, now=now, _snapshot=c)


def _history(c, now, output, *, staged=False):
    put = _insert_unpriced_row if staged else _insert_priced_row
    for raw_id, when in (("settled", NOW), ("live", now - timedelta(minutes=5))):
        put(
            c, raw_id=raw_id, tool_key="codex", model_key="gpt-5.6-sol", output_tokens=output,
            occurred_at=iso_utc(when), occurred_epoch_us=epoch_micros(when),
        )
    _charge(c, output)


@pytest.mark.parametrize("shared", [False, True])
@pytest.mark.parametrize("in_place", [False, True])
def test_replacement_database_can_repeat_usage_revisions(tmp_path, pricing_engine, shared, in_place):
    settings = _settings(tmp_path / "current.db")
    replacement = tmp_path / "replacement.db"
    now = NOW + timedelta(hours=4)
    for path, output in ((settings.database_path, 10), (replacement, 20)):
        db.initialize(path)
        with db.connect(path) as c:
            _history(c, now, output)

    def stamp():
        with db.connect_readonly(settings.database_path) as c, aggregate._report_snapshot(c):
            return db.usage_cache_identity(c, settings.database_path), db.usage_cache_revision(c, NOW, now)

    original, revisions = stamp()
    assert _read(settings, pricing_engine, now, shared)["total"]["output"] == 20
    if in_place:
        with closing(sqlite3.connect(replacement)) as src, closing(sqlite3.connect(settings.database_path)) as dst:
            src.backup(dst)
    else:
        db.backup_database(replacement, settings.database_path)
    restored, after = stamp()
    assert revisions == after
    assert original != restored
    if in_place:
        assert original[:2] == restored[:2]  # Only SQLite's schema cookie changed.
    for tick in (now, now + timedelta(minutes=1)):
        assert _read(settings, pricing_engine, tick, shared)["total"]["output"] == 40


def test_each_revision_and_staged_trigger_must_match_the_installer(tmp_path):
    path = tmp_path / "definitions.db"
    db.initialize(path)

    def identity():
        with db.connect_readonly(path) as c, aggregate._report_snapshot(c):
            return db.usage_cache_identity(c, path)

    with db.connect_readonly(path) as c:
        triggers = c.execute("SELECT name, sql FROM sqlite_master WHERE type='trigger' AND name GLOB 'cache_*'").fetchall()
    assert len(triggers) == 9
    for name, sql in triggers:
        assert identity() is not None
        with db.connect(path) as c:
            c.execute(f"DROP TRIGGER {name}")
        assert identity() is None, name
        # Keep the name, action and revision SQL but disable the entire body.
        inert = sql.replace(" WHEN NEW.raw_id != OLD.raw_id ", " ").replace(" BEGIN ", " WHEN 0 BEGIN ")
        with db.connect(path) as c:
            c.execute(inert)
        assert identity() is None, name
        with db.connect(path) as c:
            c.execute(f"DROP TRIGGER {name}")
            c.execute(sql)


@pytest.mark.parametrize("table", ["usage_events", "unpriced_usage_events"])
@pytest.mark.parametrize("damage", ["missing", "narrowed", "inert"])
def test_invalid_update_trigger_bypasses_all_native_caches(tmp_path, pricing_engine, table, damage):
    path = tmp_path / "trigger.db"
    db.initialize(path)
    settings = _settings(path)
    now = NOW + timedelta(hours=4)
    with db.connect(path) as c:
        _history(c, now, 10, staged=table == "unpriced_usage_events")
        name = f"cache_{table}_update"
        sql = c.execute("SELECT sql FROM sqlite_master WHERE name=?", (name,)).fetchone()[0]
        c.execute(f"DROP TRIGGER {name}")
        if damage == "narrowed":
            c.execute(sql.replace("AFTER UPDATE ON", "AFTER UPDATE OF raw_id ON"))
        if damage == "inert":
            c.execute(sql.replace(" BEGIN ", " WHEN 0 BEGIN "))
        assert db.has_usage_cache_revisions(c)
    for shared in (False, True):
        assert _read(settings, pricing_engine, now, shared)["total"]["output"] == 20
    for output in (20, 30):
        with db.connect(path) as c:
            c.execute(f"UPDATE {table} SET output_tokens=?", (output,))
            if output == 20:
                _charge(c, output)
        for shared in (True, False):
            assert _read(settings, pricing_engine, now, shared)["total"]["output"] == 2 * output


def test_fingerprint_and_rows_share_one_read_transaction(tmp_path, pricing_engine, monkeypatch):
    path = tmp_path / "snapshot.db"
    db.initialize(path)
    settings = _settings(path)
    now = NOW + timedelta(hours=4)
    with db.connect(path) as c:
        _history(c, now, 10)
    original = aggregate._range_fingerprint

    def correct_after_fingerprint(c, *args):
        key = original(c, *args)
        with db.connect(path) as writer:
            writer.execute("UPDATE usage_events SET output_tokens=20")
            _charge(writer, 20)
        return key

    with monkeypatch.context() as scoped:
        scoped.setattr(aggregate, "_range_fingerprint", correct_after_fingerprint)
        assert _read(settings, pricing_engine, now, False)["total"]["output"] == 20
    assert _read(settings, pricing_engine, now, False)["total"]["output"] == 40


@pytest.mark.parametrize("damage", ["swapped", "missing_table"])
def test_unverified_shared_snapshot_cannot_publish_cached_data(tmp_path, pricing_engine, monkeypatch, damage):
    path = tmp_path / "unverified.db"
    db.initialize(path)
    now = NOW + timedelta(hours=4)
    with db.connect(path) as c:
        _history(c, now, 10)
        if damage == "missing_table":
            c.execute("DROP TABLE usage_cache_revisions")

    def unexpected_cache(name, *args, **kwargs):
        pytest.fail(f"Used {name} on an unverified snapshot")

    with db.connect_readonly(path) as c, aggregate._report_snapshot(c):
        if damage == "swapped":
            # Simulate replacement after opening, including on Windows where an
            # open handle can block an actual file swap.
            device, inode = db._file_identity(path)
            monkeypatch.setattr(db, "_file_identity", lambda _: (device, inode + 1))
        monkeypatch.setattr(aggregate, "_memo", unexpected_cache)
        result = native_usage.usage_report(_settings(path), pricing_engine, now=now, _snapshot=c)
        assert result["total"]["output"] == 20
