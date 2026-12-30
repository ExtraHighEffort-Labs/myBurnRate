"""Native usage values events. Only billed-charge reports need the cost history."""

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


def test_replacement_database_can_repeat_usage_revisions(tmp_path, pricing_engine):
    settings = _settings(tmp_path / "current.db")
    replacement = tmp_path / "replacement.db"
    when = NOW - timedelta(minutes=5)
    for path, output in ((settings.database_path, 10), (replacement, 20)):
        db.initialize(path)
        with db.connect(path) as c:
            _insert_priced_row(
                c, raw_id="event", tool_key="codex", model_key="gpt-5.6-sol", output_tokens=output,
                occurred_at=iso_utc(when), occurred_epoch_us=epoch_micros(when),
            )
            _charge(c, output)

    def output_tokens():
        return native_usage.usage_report(settings, pricing_engine, now=NOW)["total"]["output"]

    assert output_tokens() == 10
    db.backup_database(replacement, settings.database_path)
    assert output_tokens() == 20
