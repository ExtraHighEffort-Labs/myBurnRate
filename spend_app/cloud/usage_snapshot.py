"""One immutable, tenant-scoped dashboard response for the current minute."""
from __future__ import annotations

import json
from datetime import UTC
from functools import cache

from spend_app import aggregate
from spend_app.cloud_views import WINDOWS
from spend_app.db import connect_readonly
from spend_app.hud_data import live_snapshot, recorded_usage
from spend_app.native_usage import PERIODS, usage_report
from spend_app.pricing import pricing_digest, snapshot_pricing
from spend_app.timeutil import iso_utc


def minute_snapshot(settings, pricing, now, machine="all") -> bytes:
    """Share generation and serialization across devices, including concurrent reads.

    Ordinary pushes become visible at the next minute. The existing revision
    counters invalidate affected history slices, including late corrections
    and deletions. All ranges see the same SQLite snapshot even during a push.
    """
    now = now.astimezone(UTC).replace(second=0, microsecond=0)
    pricing = snapshot_pricing(pricing)
    path = settings.database_path.resolve()
    key = (str(path), path.stat().st_ino, pricing_digest(pricing), machine, now,
           settings.timezone, settings.cache_hit_threshold, settings.local_ingest_interval_seconds)

    def build():
        with connect_readonly(path) as db, aggregate._report_snapshot(db):
            reports = {
                period: usage_report(settings, pricing, now=now, period=period, machine=machine, _snapshot=db)
                for period in PERIODS
            }
            # Reuse only read-only inputs from this transaction and pinned price table.
            # Scope checks, plan hints and machine heartbeats can change outside SQLite.
            read = cache(aggregate._summary_read)
            try:
                summaries = {
                    window: aggregate.aggregate_summary(
                        database_path=path, pricing=pricing, window_key=window, tool="all",
                        timezone=settings.timezone, cache_threshold=settings.cache_hit_threshold,
                        cadence_seconds=settings.local_ingest_interval_seconds, now=now, machine=machine,
                        include_plan_comparison=window not in {"1d", "1w", "mtd", "all"},
                        _snapshot=db, _read=read,
                    )
                    for window in WINDOWS
                }
            finally:
                read.cache_clear()
            payload = {
                "version": 1, "generatedAt": iso_utc(now), "machine": machine,
                "usage": reports, "summaries": summaries,
                "hud": live_snapshot(settings, now=now, machine=machine, _snapshot=db),
                "hudUsage": recorded_usage(settings, pricing, now=now, machine=machine, _snapshot=db),
            }
        return json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()

    return aggregate._memo("cloud_snapshot", key, build, weight=len)
