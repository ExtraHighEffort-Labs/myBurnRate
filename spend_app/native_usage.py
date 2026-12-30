"""Compact usage projection for the native desktop client.

Use the same source-specific valuation as Spend for metered calls and tool
estimates. Account costs, subscription payments and balances stay separate.
"""

from __future__ import annotations

import math
from array import array
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from spend_app import aggregate
from spend_app.db import (
    _file_identity,
    connect_readonly,
    has_usage_cache_revisions,
    usage_cache_links_ready,
    usage_cache_revision,
)
from spend_app.organization import ORGANIZATION_SOURCES, admin_row_pricing_args, verified_bucket_id
from spend_app.plans_value_groups import canonical_tool_key, profile_family_tool_key
from spend_app.pricing import PricingEngine, UnpricedModelError, pricing_digest, snapshot_pricing
from spend_app.sync import list_machines
from spend_app.timeutil import EPOCH, epoch_micros, from_epoch_micros, iso_utc, month_start, parse_utc

PERIODS = {
    "today": "Today",
    "week": "Last 7 days",
    "month": "This month",
    "all": "All time",
}
def period_start(period: str, now: datetime, timezone: str) -> datetime:
    zone = ZoneInfo(timezone)
    local = now.astimezone(zone)
    if period == "today":
        return datetime.combine(local.date(), time.min, zone).astimezone(UTC)
    if period == "week":
        return now - timedelta(days=7)
    if period == "month":
        return month_start(now, zone)
    if period == "all":
        return EPOCH
    raise ValueError("Choose today, week, month, or all")


def _empty() -> dict:
    return {
        "tokens": 0,
        "input": 0,
        "cached": 0,
        "writes": 0,
        "output": 0,
        "unclassified": 0,
        "events": 0,
        "pricedEvents": 0,
        "unpricedEvents": 0,
        # Two separate gaps: complete counts with no price, and incomplete
        # counts. A tool's own amount can still price an incomplete event.
        "pendingRateEvents": 0,
        "incompleteEvents": 0,
        "reasoning": 0,
        "reasoningEvents": 0,
        "knownValue": Decimal(0),
        "telemetryComplete": True,
    }


def _add(target: dict, parts: dict, value: Decimal | None) -> None:
    for key in ("tokens", "input", "cached", "writes", "output", "unclassified"):
        target[key] += parts[key]
    target["events"] += 1
    if not parts["telemetryComplete"]:
        target["telemetryComplete"] = False
        target["incompleteEvents"] += 1
    if "creditEvents" in parts:
        _merge_credits(target, parts)
    if parts.get("reasoning") is not None:
        target["reasoning"] += parts["reasoning"]
        target["reasoningEvents"] += 1
    if value is None:
        target["unpricedEvents"] += 1
        if parts["telemetryComplete"]:
            target["pendingRateEvents"] += 1
    else:
        target["pricedEvents"] += 1
        target["knownValue"] += value


def _merge_credits(target, src):
    for key in ("credits", "knownBilledCredits", "creditEvents", "unknownBilledCreditEvents"):
        target[key] = target.get(key, 0) + src[key]


def _public(parts: dict) -> dict:
    value = parts["knownValue"]
    out = {key: val for key, val in parts.items() if key != "knownValue"} | {
        "valueUsd": float(value) if parts["pricedEvents"] else None,
        "cacheReusePct": aggregate._cache_hit_pct(
            parts["cached"], parts["input"], parts["writes"], complete=parts["telemetryComplete"]
        ),
        "complete": parts["unpricedEvents"] == 0,
        "reasoning": parts["reasoning"] if parts["reasoningEvents"] else None,
        "reasoningComplete": parts["reasoningEvents"] == parts["events"],
    }
    if parts.get("creditEvents"):
        out["credits"] = float(parts["credits"])
        out["knownBilledCredits"] = float(parts["knownBilledCredits"])
        out["billedCredits"] = None if parts["unknownBilledCreditEvents"] else out["knownBilledCredits"]
    return out


def _rows(connection, start: datetime, end: datetime, machine: str, *, staged=None, projection="native_credits") -> Iterable[dict]:
    # A single-table stream may be folded independently only while it
    # contains no candidates for cross-source reconciliation.
    if staged is not None:
        for row in aggregate._iter_usage_table(
            connection, start, end, "all", machine, staged=staged, projection=projection
        ):
            if aggregate._shared_candidate(row):
                raise aggregate._SharedIdentity
            yield row
        return
    priced, unpriced = aggregate._load_usage_events(connection, start, end, "all", machine)
    yield from priced
    yield from unpriced


def _merge_parts(target: dict, src: dict) -> None:
    for key in (
        "tokens",
        "input",
        "cached",
        "writes",
        "output",
        "unclassified",
        "events",
        "pricedEvents",
        "unpricedEvents",
        "pendingRateEvents",
        "incompleteEvents",
        "reasoning",
        "reasoningEvents",
    ):
        target[key] += src[key]
    target["knownValue"] += src["knownValue"]
    target["telemetryComplete"] &= src["telemetryComplete"]
    if "creditEvents" in src:
        _merge_credits(target, src)


def _accumulate_rows(
    rows: Iterable[dict],
    pricing: PricingEngine,
    zone: ZoneInfo | None,
) -> tuple[dict, dict, int, dict, dict, array, array, array, float | None, dict]:
    total, organizations = _empty(), _empty()
    organization_scope_unknown = 0
    tools: dict[str, dict] = {}
    models: dict[str, dict[str, dict]] = defaultdict(dict)
    sample_ts = array("d")
    sample_usd = array("d")
    sample_tok = array("q")
    earliest_ts: float | None = None
    references: dict[tuple[str, date], aggregate.PlanReference] = defaultdict(aggregate.PlanReference)
    compute_price = pricing.compute
    event_when = aggregate._event_when
    for row in rows:
        cached_raw = row.get("cached_input_tokens") or 0
        inp_raw = row.get("input_tokens") or 0
        writes_raw = row.get("cache_write_tokens") or 0
        output_raw = row.get("output_tokens") or 0
        unknown_raw = row.get("unclassified_tokens") or 0
        cached = cached_raw if cached_raw > 0 else 0
        inp = inp_raw if inp_raw > 0 else 0
        writes = writes_raw if writes_raw > 0 else 0
        output = output_raw if output_raw > 0 else 0
        unknown = unknown_raw if unknown_raw > 0 else 0
        fresh = inp - cached
        if fresh < 0:
            fresh = 0
        # Some partial records only have the cached input count. Keep the
        # measured lower bound consistent with Spend and local coverage.
        tokens = fresh + cached + writes + output + unknown
        parts = {
            "input": fresh,
            "cached": cached,
            "writes": writes,
            "output": output,
            "unclassified": unknown,
            "tokens": tokens,
            "reasoning": row.get("reasoning_tokens"),
            "telemetryComplete": bool(row.get("telemetry_complete", True)) and not unknown,
        }
        when: datetime | None = None
        try:
            when = event_when(row)
        except Exception:
            when = parse_utc(row.get("occurred_at"))
        value = None
        if parts["telemetryComplete"] and when is not None:
            try:
                value = compute_price(
                    model_key=row["model_key"],
                    occurred_at=when,
                    input_tokens=inp,
                    cached_input_tokens=cached,
                    cache_write_tokens=writes,
                    cache_write_1h_tokens=int(row.get("cache_write_1h_tokens") or 0),
                    output_tokens=output,
                    **admin_row_pricing_args(row),
                )
            except (UnpricedModelError, ValueError):
                pass
        src = row.get("source")
        # Terms start and end on local calendar days. Retain token reference
        # prices before applying metered charges or promotional credit values.
        if (zone is not None and when is not None and tokens and src not in ORGANIZATION_SOURCES
                and row["tool_key"] != "cursor"):
            references[row["tool_key"], when.astimezone(zone).date()].add(value)
        # Metered adapters provide call-level amounts. Repricing a Grok turn
        # after merging its calls can cross a context tier. OpenCode's estimate
        # is only a fallback, subject to Spend's telemetry and rate-card rules.
        if src in {"grok_local", "traycer_local", "copilot_local", "minimax_local", "opencode_local"}:
            value = aggregate._reported_value(row, value)
        elif src == "qoder_local":
            from spend_app.credit_usage import decode_credit, QODER_USD_PER_CREDIT

            credit = decode_credit(row.get("credit_usage"))
            listed = credit.list_credits if credit else None
            billed = credit.billed_credits if credit else None
            if tokens == 0:
                stored = aggregate._stored_cost(row.get("cost_usd"))
                if stored is not None:
                    value = stored
                    if listed is None and stored > 0:
                        # Pre-upgrade credit-only rows have list value only.
                        listed = stored / QODER_USD_PER_CREDIT
            if listed is not None:
                parts.update(credits=listed, knownBilledCredits=billed or Decimal(0),
                             creditEvents=1, unknownBilledCreditEvents=int(billed is None))
        org = row.get("source") in ORGANIZATION_SOURCES
        if org and verified_bucket_id(row) is None:
            organization_scope_unknown += 1
        tool = ("api:" + row["source"]) if org else row["tool_key"]
        model = row["model_key"]
        group = tools.get(tool)
        if group is None:
            group = _empty()
            tools[tool] = group
        tool_models = models[tool]
        detail = tool_models.get(model)
        if detail is None:
            detail = _empty()
            tool_models[model] = detail
        _add(group, parts, value)
        _add(detail, parts, value)
        _add(organizations if org else total, parts, value)
        if not org and when is not None:
            ts = when.timestamp()
            sample_ts.append(ts)
            # NaN is internal to the packed array. A real zero stays measured.
            sample_usd.append(float(value) if value is not None else math.nan)
            sample_tok.append(tokens)
            if earliest_ts is None or ts < earliest_ts:
                earliest_ts = ts
    return (
        total,
        organizations,
        organization_scope_unknown,
        tools,
        {tk: dict(m) for tk, m in models.items()},
        sample_ts,
        sample_usd,
        sample_tok,
        earliest_ts,
        dict(references),
    )


def _native_slice(connection, start, end, machine, pricing, projection, zone):
    """Stream ordinary sources in table order. Cross-feed candidates need a full pass."""
    result = []
    try:
        for staged in (False, True):
            acc = _accumulate_rows(
                _rows(connection, start, end, machine, staged=staged, projection=projection), pricing, zone
            )
            result.append(acc if acc[3] else None)
    except aggregate._SharedIdentity:
        return None
    return result


def _native_weight(tables):
    # Each trace point is three eight-byte array entries. Also charge
    # fixed overhead for each distinct model/tool counter in the slice.
    if tables is None:
        return 1
    return sum(len(a[5]) + 24 * (len(a[3]) + sum(map(len, a[4].values()))) + 12 * len(a[9])
               for a in tables if a)


def _desktop_cache_identity(connection, path, file_id):
    """Check the file and revision machinery in this report's read snapshot."""
    if not file_id or not file_id[1] or file_id != _file_identity(path):
        return None
    if not has_usage_cache_revisions(connection) or not usage_cache_links_ready(connection):
        return None
    # The installation marker can survive a missing trigger. Neither
    # table may reuse its rows without all three revision updates.
    tracked = connection.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type='trigger' "
        "AND tbl_name IN ('usage_events','unpriced_usage_events') "
        "AND name IN ('cache_'||tbl_name||'_insert','cache_'||tbl_name||'_update','cache_'||tbl_name||'_delete') "
        "AND instr(sql, 'INSERT INTO usage_cache_revisions')"
    ).fetchone()[0]
    if tracked != 6:
        return None
    # SQLite backup into an existing database advances the destination's
    # schema cookie even when the inode and all hour revisions repeat.
    return (*file_id, connection.execute("PRAGMA schema_version").fetchone()[0])


def _edge_rows(connection, start, end):
    """Identify the rows selected by moving bounds within the same hour revisions.

    The first and last timestamps pin every included time tie in both tables.
    Also count index entries: SQLite REPLACE can displace an interior raw_id
    from another hour without firing its DELETE trigger. Separate MIN/MAX
    queries let SQLite seek directly to either end of each timestamp index.
    """
    bounds = epoch_micros(start), epoch_micros(end)

    def stamp(table):
        return tuple(
            connection.execute(
                f"SELECT {field} FROM {table} WHERE occurred_epoch_us>=? AND occurred_epoch_us<?",
                bounds,
            ).fetchone()[0]
            for field in ("MIN(occurred_epoch_us)", "MAX(occurred_epoch_us)", "COUNT(*)")
        )

    priced, staged = stamp("usage_events"), stamp("unpriced_usage_events")
    # A priced copy anywhere hides its staged twin. Link triggers record
    # appearances, but a rowid conflict can silently remove a priced copy.
    hidden = 0
    if staged[2]:
        hidden = connection.execute(
            "SELECT COUNT(*) FROM unpriced_usage_events AS event "
            "WHERE occurred_epoch_us>=? AND occurred_epoch_us<? "
            "AND EXISTS (SELECT 1 FROM usage_events AS priced WHERE priced.raw_id=event.raw_id)",
            bounds,
        ).fetchone()[0]
    return priced, staged, hidden


@dataclass(frozen=True)
class _LiveHour:
    revision: int
    rows: int
    through: int
    included: int
    chunks: tuple


def _minute_chunks(connection, scope, start, end, compute):
    """Extend the previous Cloud minute if its rows are still an unchanged prefix.

    Every insertion, edit, move and deletion touches the hour's revision.
    It can grow by exactly the increase in the hour's row count only when
    rows were added. Check the old prefix separately for late arrivals.
    Both counts use the timestamp indexes, including future-dated rows in
    the full-hour count so the clock alone cannot masquerade as an insert.
    """
    stamps = usage_cache_revision(connection, start, end)
    revision = stamps[0][1] if stamps else 0
    lo = epoch_micros(start)
    hi = lo + 3_600_000_000
    tables = ("usage_events", "unpriced_usage_events")

    def count_from(lower):
        return sum(connection.execute(
            f"SELECT COUNT(*) FROM {table} WHERE occurred_epoch_us>=? AND occurred_epoch_us<?",
            (lower, hi),
        ).fetchone()[0] for table in tables)

    def build():
        prev_key = (*scope, start, end - timedelta(minutes=1))
        prev = aggregate._memo_snapshot("cloud_live_hour", (prev_key,)).get(prev_key)
        unchanged = prev is not None and revision == prev.revision
        if unchanged and prev.included == prev.rows:
            return prev  # No mutations and no future-dated rows to check.
        rows = prev.rows if unchanged else count_from(lo)
        chunks, after, included = (), lo, 0
        if unchanged or (prev and revision > prev.revision and revision - prev.revision == rows - prev.rows
                         and rows - count_from(prev.through) == prev.included):
            chunks, after, included = prev.chunks, prev.through, prev.included
        latest = max(connection.execute(
            f"SELECT COALESCE(MAX(occurred_epoch_us), ?) FROM {table} "
            "WHERE occurred_epoch_us>=? AND occurred_epoch_us<?",
            (after - 1, after, epoch_micros(end)),
        ).fetchone()[0] for table in tables)
        if latest >= after:
            delta = compute(from_epoch_micros(after), end)
            if delta is None:
                return None  # cross-source identity requires whole-range reconciliation
            chunks = (*chunks, delta)
            included = rows - count_from(latest + 1)
        return _LiveHour(revision, rows, latest + 1, included, chunks)

    entry = aggregate._memo(
        "cloud_live_hour", (*scope, start, end), build,
        weight=lambda item: sum(map(_native_weight, item.chunks)) if item else 1,
    )
    if entry and entry.revision != revision:
        entry = build()
    return entry.chunks if entry else None


def series_bucket_count(period: str, span_start: datetime, now: datetime, zone: ZoneInfo) -> int:
    """The usage chart and the model comparison must use identical intervals."""
    total_seconds = (now - span_start).total_seconds()
    if total_seconds <= 0:
        return 0
    if period == "today":
        hours = max(4, int(total_seconds // 3600) + 1)
        return min(24, hours)
    if period == "week":
        return 14
    if period == "month":
        days = max(
            2,
            (now.astimezone(zone).date() - span_start.astimezone(zone).date()).days + 1,
        )
        return min(31, max(7, days))
    return 20


def _build_series_from_arrays(
    chunks: list[tuple[array, array, array]],
    *,
    earliest_ts: float | None,
    period: str,
    start: datetime,
    now: datetime,
    timezone: str,
    sorted_chunks: bool = False,
) -> list[dict]:
    zone = ZoneInfo(timezone)
    if period == "all":
        earliest = (
            datetime.fromtimestamp(earliest_ts, tz=UTC)
            if earliest_ts is not None
            else now - timedelta(days=14)
        )
        span_start = min(earliest, now - timedelta(days=1))
    else:
        span_start = start

    bucket_count = series_bucket_count(period, span_start, now, zone)
    if not bucket_count:
        return []
    step = (now - span_start).total_seconds() / bucket_count
    span_start_ts = span_start.timestamp()
    bucket_usd = [0.0] * bucket_count
    bucket_tok = [0] * bucket_count
    priced = [0] * bucket_count
    missing = [0] * bucket_count
    last_bucket = bucket_count - 1
    for ts_arr, usd_arr, tok_arr in chunks:
        # Most ordered hours or days fit entirely into one chart bucket.
        # Never assume ordering across tables or on the reconciled path.
        # Preserve the original left-to-right addition of reported amounts.
        if sorted_chunks and ts_arr:
            first = int((ts_arr[0] - span_start_ts) / step)
            last = int((ts_arr[-1] - span_start_ts) / step)
            if first == last:
                idx = min(last_bucket, max(0, first))
                value = bucket_usd[idx]
                unknown = 0
                for amount in usd_arr:
                    if math.isnan(amount):
                        unknown += 1
                    else:
                        value += amount
                missing[idx] += unknown
                priced[idx] += len(usd_arr) - unknown
                bucket_usd[idx] = value
                bucket_tok[idx] += sum(tok_arr)
                continue
        for i in range(len(ts_arr)):
            idx = int((ts_arr[i] - span_start_ts) / step)
            if idx < 0:
                idx = 0
            elif idx > last_bucket:
                idx = last_bucket
            if math.isnan(usd_arr[i]):
                missing[idx] += 1
            else:
                priced[idx] += 1
                bucket_usd[idx] += usd_arr[i]
            bucket_tok[idx] += tok_arr[i]

    points: list[dict] = []
    running_usd = 0.0
    running_tok = 0
    priced_so_far = missing_so_far = 0
    for idx in range(bucket_count):
        point_end = span_start + timedelta(seconds=step * (idx + 1))
        local_end = point_end.astimezone(zone)
        label = ""
        if period != "today":
            label = local_end.strftime("%b %d, %Y" if period == "all" else "%b %d").replace(" 0", " ")
        if step < 86400:
            fmt = "%I:%M %p" if step >= 60 else "%I:%M:%S %p" if step >= 1 else "%I:%M:%S.%f %p"
            label = (label + " " + local_end.strftime(fmt).lstrip("0")).strip()
            if local_end.replace(fold=0).utcoffset() != local_end.replace(fold=1).utcoffset():
                label += local_end.strftime(" %Z")
        running_usd += bucket_usd[idx]
        running_tok += bucket_tok[idx]
        priced_so_far += priced[idx]
        missing_so_far += missing[idx]
        points.append(
            {
                "label": label,
                "bucketUsd": bucket_usd[idx] if priced[idx] or not missing[idx] else None,
                "bucketUsdComplete": not missing[idx],
                "cumulativeUsd": running_usd if priced_so_far or not missing_so_far else None,
                "cumulativeUsdComplete": not missing_so_far,
                "tokens": bucket_tok[idx],
                "cumulativeTokens": running_tok,
            }
        )
    return points


def usage_report(
    settings,
    pricing: PricingEngine,
    *,
    now: datetime,
    period: str = "today",
    machine: str = "all",
    _snapshot=None,
) -> dict:
    pricing = snapshot_pricing(pricing)
    now = now.astimezone(UTC)
    start = period_start(period, now, settings.timezone)
    db_resolved = str(settings.database_path.resolve())
    p_digest = pricing_digest(pricing)
    zone = ZoneInfo(settings.timezone)
    reference_zone = zone if machine == "all" else None

    settled_end = now.replace(minute=0, second=0, microsecond=0)
    settled_start = start.replace(minute=0, second=0, microsecond=0)
    if settled_start < start:
        settled_start += timedelta(hours=1)
    if _snapshot is None and settled_start >= settled_end:
        # Before the first full UTC hour, keep one [local midnight, now)
        # edge, even when midnight falls partway through a UTC hour.
        settled_start = settled_end = start

    def compute(connection, edges=None):
        total, organizations = _empty(), _empty()
        organization_scope_unknown = 0
        tools: dict[str, dict] = {}
        models: dict[str, dict[str, dict]] = defaultdict(dict)
        sample_chunks: list[tuple[array, array, array]] = []
        references: dict[str, dict[date, aggregate.PlanReference]] = defaultdict(lambda: defaultdict(aggregate.PlanReference))
        earliest_ts: float | None = None

        def merge_slice(acc) -> None:
            nonlocal organization_scope_unknown, earliest_ts
            s_tot, s_org, s_unk, s_tools, s_models, s_ts, s_usd, s_tok, s_early, daily = acc
            for (tool, day), ref in daily.items():
                references[canonical_tool_key(profile_family_tool_key(tool))][day].merge(ref)
            _merge_parts(total, s_tot)
            _merge_parts(organizations, s_org)
            organization_scope_unknown += s_unk
            for tk, parts in s_tools.items():
                dst = tools.get(tk)
                if dst is None:
                    dst = _empty()
                    tools[tk] = dst
                _merge_parts(dst, parts)
            for tk, m_map in s_models.items():
                dst_models = models[tk]
                for mk, parts in m_map.items():
                    dst = dst_models.get(mk)
                    if dst is None:
                        dst = _empty()
                        dst_models[mk] = dst
                    _merge_parts(dst, parts)
            if len(s_ts):
                sample_chunks.append((s_ts, s_usd, s_tok))
            if s_early is not None and (earliest_ts is None or s_early < earliest_ts):
                earliest_ts = s_early

        slices = None
        if edges is not None and (settled_end > settled_start or start == settled_end < now):
            # A read-only report on a pre-upgrade database must work
            # without creating credit columns or inferring a billed amount.
            credits = all(
                any(row[1] == "credit_usage" for row in connection.execute(f"PRAGMA table_info({table})"))
                for table in ("usage_events", "unpriced_usage_events")
            )
            projection = "native_credits" if credits else "native"
            if _snapshot is None and not credits and start == settled_end:
                # This short period previously read each table's actual
                # columns. Keep credits even if only one table has upgraded.
                projection = None
            scope = (p_digest, machine, projection, settings.timezone)
            if _snapshot is None:
                scope += (identity,)
            slices = aggregate._cached_slices(
                connection, settled_start, settled_end, name="native_slice", weight=_native_weight,
                scope=scope,
                compute=lambda a, b, key: _native_slice(connection, a, b, machine, pricing, projection, reference_zone),
            )
            if slices is not None:
                for (a, b), bounds in edges.items():
                    if _snapshot is not None and a == settled_end and not b.second and not b.microsecond:
                        chunks = _minute_chunks(
                            connection, (db_resolved, p_digest, machine, projection, settings.timezone), a, b,
                            lambda left, right: _native_slice(
                                connection, left, right, machine, pricing, projection, reference_zone
                            ),
                        )
                        if chunks is None:
                            slices = None
                            break
                        # Keep the original table and time order for chart sums.
                        slices.extend((a, chunk[i]) for i in (0, 1) for chunk in chunks if chunk[i])
                        continue
                    revisions = usage_cache_revision(connection, a, b)
                    if not revisions:
                        continue
                    edge = aggregate._memo(
                        "native_edge",
                        (db_resolved, *scope, *bounds, revisions),
                        lambda a=a, b=b: _native_slice(
                            connection, a, b, machine, pricing, projection, reference_zone
                        ),
                        weight=_native_weight,
                    )
                    if edge is None:
                        slices = None
                        break
                    slices.extend((a, acc) for acc in edge if acc)
        elif settled_end > settled_start and has_usage_cache_revisions(connection):
            # A damaged trigger set cannot certify any cached range. Read
            # directly, retaining the settled/leading/live order of chart sums.
            slices = []
            for a, b in ((settled_start, settled_end), (start, settled_start), (settled_end, now)):
                if a < b:
                    tables = _native_slice(connection, a, b, machine, pricing, None, reference_zone)
                    if tables is None:
                        slices = None
                        break
                    slices.extend((a, acc) for acc in tables if acc)
        if slices is None:
            # A pair can straddle the hour boundary. Reconcile every
            # provenance copy in the same read transaction.
            merge_slice(_accumulate_rows(_rows(connection, start, now, machine), pricing, reference_zone))
        else:
            for _, acc in slices:
                merge_slice(acc)

        result = []
        for tool, parts in tools.items():
            org = tool.startswith("api:")
            name = {
                "api:openai_admin": "OpenAI organization API",
                "api:anthropic_admin": "Anthropic organization API",
            }.get(tool) or aggregate.tool_name(tool)
            result.append(
                {
                    "key": tool,
                    "usageKey": canonical_tool_key(profile_family_tool_key(tool)),
                    "name": name,
                    "organization": org,
                    **_public(parts),
                    "models": sorted(
                        [
                            {
                                "key": model,
                                "name": aggregate.display_model(model),
                                **_public(p),
                            }
                            for model, p in models[tool].items()
                        ],
                        key=lambda item: (-(item["valueUsd"] or 0), item["name"]),
                    ),
                }
            )
        result.sort(
            key=lambda item: (
                item["organization"],
                -(item["valueUsd"] or 0),
                item["name"],
            )
        )
        series = _build_series_from_arrays(
            sample_chunks,
            earliest_ts=earliest_ts,
            period=period,
            start=start,
            now=now,
            timezone=settings.timezone,
            sorted_chunks=slices is not None,
        )
        earliest = datetime.fromtimestamp(earliest_ts, tz=UTC) if earliest_ts is not None else None
        active_from = earliest if period == "all" else start
        return {
            "period": period,
            "periodLabel": PERIODS[period],
            "timezone": settings.timezone,
            "from": iso_utc(start),
            "to": iso_utc(now),
            "generatedAt": iso_utc(now),
            "machine": machine,
            "scope": "all-computers" if machine == "all" else "computer",
            "total": _public(total),
            "organizationTotal": _public(organizations),
            "organizationScopeUnknown": organization_scope_unknown,
            "organizationWarning": (
                "Some organization usage has no verified account identity and may overlap."
                if organization_scope_unknown and machine == "all" else None
            ),
            "tools": result,
            "series": series,
            "activeFrom": iso_utc(active_from) if active_from is not None else None,
            "seriesFrom": iso_utc(min(earliest or now - timedelta(days=14), now - timedelta(days=1))
                                   if period == "all" else start),
            "rate": _burn_rate(total, active_from, now),
        }, references

    # Pin the report fingerprint, edge membership, revisions and priced rows
    # to one read transaction. A replacement file may repeat old revisions.
    file_id = _file_identity(settings.database_path) if _snapshot is None else None
    source = (
        connect_readonly(settings.database_path) if _snapshot is None
        else aggregate._shared_report_connection(settings.database_path, _snapshot)
    )
    with source as connection, aggregate._report_snapshot(connection):
        machines = list_machines(connection, now=now)
        terms = aggregate.effective_terms(connection, include_plan_end=True) if machine == "all" else []
        identity = _desktop_cache_identity(connection, settings.database_path, file_id) if _snapshot is None else None
        if _snapshot is not None or identity is not None:
            fingerprint = aggregate._range_fingerprint(connection, start, now, "all")
            edges = {
                (a, b): (a, b) if _snapshot is not None else _edge_rows(connection, a, b)
                for a, b in ((start, settled_start), (settled_end, now)) if a < b
            }
            if _snapshot is None:
                fingerprint += (identity, tuple(edges.values()))
            key = (
                db_resolved, p_digest, period, machine, settings.timezone, iso_utc(start), iso_utc(now), fingerprint,
            )
            report, references = aggregate._memo("native_usage", key, lambda: compute(connection, edges))
        else:
            report, references = compute(connection)
    plans, subscriptions = aggregate.compare_plan_terms(
        terms, references, parse_utc(report["activeFrom"]) if machine == "all" else None, now, zone
    )
    return {**report, "machines": machines, "plans": plans, "subscriptions": subscriptions}


def _burn_rate(total: dict, active_from: datetime | None, now: datetime) -> dict:
    """Average reference value per hour and per day across the shown span.

    The span is the period itself (or first recorded use for All time), with a
    one-hour floor so an early-morning Today does not explode the rate. No
    priced usage stays unknown rather than becoming a measured zero rate.
    """
    complete = total["unpricedEvents"] == 0
    if active_from is None or not total["pricedEvents"]:
        rate_known = complete and total["events"] == 0 and active_from is not None
        zero = 0.0 if rate_known else None
        return {"perHourUsd": zero, "perDayUsd": zero, "spanHours": None, "complete": complete}
    seconds = max(3600.0, (now - active_from).total_seconds())
    value = total["knownValue"]
    hours = Decimal(str(seconds)) / Decimal(3600)
    return {
        "perHourUsd": float(value / hours),
        "perDayUsd": float(value / hours * 24),
        "spanHours": float(hours),
        "complete": complete,
    }
