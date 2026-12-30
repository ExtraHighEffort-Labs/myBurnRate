"""Bounded usage projections shared by the planner, efficiency, calendar and digest."""

from __future__ import annotations

import hashlib
import math
import sqlite3
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, Inexact, localcontext
from functools import lru_cache
from sys import float_info

from spend_app import aggregate
from spend_app.db import _file_identity
from spend_app.organization import ORGANIZATION_SOURCES
from spend_app.pricing import Price, PricingEngine, UnpricedModelError, pricing_digest
from spend_app.provider_directory import TOOLS
from spend_app.sync import row_machine_id
from spend_app.timeutil import epoch_micros, from_epoch_micros, parse_utc
from spend_app.usage_rollup import CacheReadings

ACTIVE_SECONDS = 300
AGENT_KEY = "workload.agent.v1."
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max")
KINDS = ("research", "implementation", "debugging", "review", "swarm")
EXPERIMENTAL = {t.key for t in TOOLS if t.experimental}


def tool_label(tool):
    name = aggregate.tool_name(tool)
    if aggregate.profile_family_tool_key(tool) in EXPERIMENTAL:
        return name + " · Experimental"
    return name


def opaque(*parts):
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:20]


def remember_agent(connection, tool, session):
    """An explicit spawn is a child. An ordinary fork, a shared project or parallel usage is not."""
    parent = session.get("agent_parent")
    effort = session.get("agent_effort")
    key = AGENT_KEY + opaque(tool, "local", session["session_id"])
    value = (
        (opaque(tool, "local", parent) if parent else "")
        + "/"
        + (effort if effort in EFFORTS else "")
    )
    if session.get("work_kind") in KINDS:
        value += "/" + session["work_kind"]
    if value == "/":
        connection.execute("DELETE FROM app_meta WHERE key=?", (key,))
    else:
        connection.execute(
            "INSERT OR REPLACE INTO app_meta(key,value) VALUES(?,?)", (key, value)
        )


def annotations(connection, sessions, *, include_kind=False):
    result = {}
    ids = list(sessions)
    for offset in range(0, len(ids), 400):
        keys = [AGENT_KEY + item for item in ids[offset : offset + 400] if item]
        if keys:
            clause = ",".join("?" for _ in keys)
            for key, value in connection.execute(
                f"SELECT key,value FROM app_meta WHERE key IN ({clause})", keys
            ):
                parent, _, rest = value.partition("/")
                effort, _, kind = rest.partition("/")
                fields = parent, effort if effort in EFFORTS else ""
                result[key[len(AGENT_KEY) :]] = (
                    (*fields, kind if kind in KINDS else "") if include_kind else fields
                )
    return result


@dataclass(slots=True)
class Counts:
    events: int = 0
    fresh: int = 0
    cached: int = 0
    writes: int = 0
    output: int = 0
    unknown: int = 0
    reasoning: int = 0
    reasoning_known: int = 0
    conflicts: int = 0
    value_only: int = 0
    delayed: int = 0
    available: float = 0
    missing: int = 0
    partial: int = 0
    value: Decimal = Decimal(0)
    savings: Decimal | None = Decimal(0)

    def record(self, fresh, cached, writes, output, reason, value_only, complete):
        self.events += 1
        self.fresh += fresh
        self.cached += cached
        self.writes += writes
        self.output += output
        if reason is not None and reason >= 0:
            self.reasoning_known += 1
            self.reasoning += reason
            self.conflicts += reason > output
        self.value_only += value_only
        self.partial += value_only or not complete

    def add(self, row, *, tokens_only=False):
        fresh = aggregate._fresh(row)
        # A recorded credit charge can have placeholder zeroes for every token class.
        value_only = bool(row.get("cost_usd")) and not aggregate._measured(row)
        self.record(
            fresh,
            row["cached_input_tokens"],
            row["cache_write_tokens"],
            row["output_tokens"],
            row.get("reasoning_tokens"),
            value_only,
            row.get("telemetry_complete", True),
        )
        self.unknown += row.get("unclassified_tokens") or 0
        if tokens_only:
            self.savings = None
            return
        arrival = parse_utc(row.get("ingested_at"))
        if arrival is not None:
            self.available = max(self.available, arrival.timestamp())
            self.delayed += (arrival - row["when"]).total_seconds() > 86400
        else:
            # An unknown ingest time cannot establish when this sample became usable.
            self.available = math.inf
        # Only dated rate-card math belongs in the API-equivalent column.
        if row["computed_total"] is None or value_only:
            self.missing += 1
        else:
            self.value += row["computed_total"]
        if value_only:
            self.savings = None
        if self.savings is not None:
            reading = CacheReadings()
            reading.add(row, fresh)
            self.savings = (
                None if reading.saved is None else self.savings + reading.saved
            )

    def merge(self, other):
        self.events += other.events
        self.fresh += other.fresh
        self.cached += other.cached
        self.writes += other.writes
        self.output += other.output
        self.unknown += other.unknown
        self.reasoning += other.reasoning
        self.reasoning_known += other.reasoning_known
        self.conflicts += other.conflicts
        self.value_only += other.value_only
        self.delayed += other.delayed
        self.missing += other.missing
        self.partial += other.partial
        self.value += other.value
        self.savings = (
            None
            if self.savings is None or other.savings is None
            else self.savings + other.savings
        )

    @property
    def tokens(self):
        return self.fresh + self.cached + self.writes + self.output + self.unknown

    def public(self):
        return {
            "events": self.events,
            "tokens": self.tokens
            if self.events and (self.tokens or not self.partial)
            else None,
            "input": self.fresh,
            "cached": self.cached,
            "writes": self.writes,
            "output": self.output,
            "unclassified": self.unknown,
            "reasoning": self.reasoning if self.reasoning_known else None,
            "reasoningPartial": self.reasoning_known < self.events,
            "reasoningConflicts": self.conflicts,
            "reasoningMissing": self.events - self.reasoning_known,
            "valueOnly": self.value_only,
            "lateEvents": self.delayed,
            "partial": bool(self.partial),
            "unpriced": self.missing,
            "usd": float(self.value) if self.events > self.missing else None,
            "cachePct": aggregate._cache_hit_pct(
                self.cached, self.fresh, self.writes, complete=not self.partial
            ),
            "savedUsd": float(self.savings)
            if self.events and self.savings is not None
            else None,
        }


class _IndividualPricing(Exception):
    """A nonstandard row requires the canonical per-request path for this slice."""


@dataclass(slots=True)
class _TokenSlice:
    """Keep validation state with each revision, including billing-only hours."""

    rows: dict
    scoped_admin: bool
    needs_validation: bool


def _token_slice(connection, start, end, machine, seconds, session_code):
    """Reduce token-only heatmaps in SQLite. Keep remote identifiers distinct until decoded."""
    rows = defaultdict(Counts)
    scoped_admin = needs_validation = False
    with closing(connection.cursor()) as cursor:
        cursor.row_factory = None
        cursor.execute(
            """SELECT occurred_epoch_us / :unit, tool_key, model_key, project, session_id, source,
                      CASE WHEN raw_id GLOB 'm:*' THEN raw_id END, max(organization_scope),
                      count(*), sum(max(0,input_tokens-cached_input_tokens)),
                      sum(cached_input_tokens), sum(cache_write_tokens), sum(output_tokens),
                      sum(reasoning_tokens), count(reasoning_tokens), sum(reasoning_tokens>output_tokens),
                      count(CASE WHEN cost_usd <> 0 AND input_tokens=0 AND cached_input_tokens=0
                          AND cache_write_tokens=0 AND output_tokens=0 THEN 1 END),
                      max(cost_usd NOT BETWEEN -:limit_usd AND :limit_usd
                          OR computed_cost_usd NOT BETWEEN -:limit_usd AND :limit_usd
                          OR typeof(input_tokens) <> 'integer' OR typeof(cached_input_tokens) <> 'integer')
               FROM usage_events WHERE occurred_epoch_us >= :start AND occurred_epoch_us < :end
               GROUP BY 1,2,3,4,5,6,7 ORDER BY min(occurred_epoch_us), min(id)""",
            {
                "unit": seconds * 1_000_000,
                "limit_usd": float_info.max,
                "start": epoch_micros(start),
                "end": epoch_micros(end),
            },
        )
        for (
            bucket,
            tool,
            model,
            project,
            sid,
            source,
            raw,
            scope,
            events,
            fresh,
            cached,
            writes,
            output,
            reason,
            known,
            conflicts,
            credits,
            nonstandard,
        ) in cursor:
            computer = row_machine_id(raw)
            if machine != "all" and computer != machine:
                continue
            if source in ORGANIZATION_SOURCES:
                scoped_admin |= bool(scope)
                continue
            if scope or source in aggregate._CURSOR_EVENT_SOURCE_SET:
                raise aggregate._SharedIdentity
            needs_validation |= bool(nonstandard)
            identity = session_code(tool, computer, sid) if sid else ""
            c = rows[bucket * seconds, tool, model, project or "", identity, computer]
            c.events += events
            c.fresh += fresh
            c.cached += cached
            c.writes += writes
            c.output += output
            c.reasoning += reason or 0
            c.reasoning_known += known
            c.conflicts += conflicts or 0
            c.value_only += credits
            c.partial += credits
            c.savings = None
            c.missing += events
    if rows or scoped_admin:
        return _TokenSlice(dict(rows), scoped_admin, needs_validation)
    return None


@dataclass(slots=True)
class _Tier:
    counts: Counts
    price: Price
    long: bool
    when: datetime
    inputs: int = 0
    cached: int = 0
    writes: int = 0
    hour_writes: int = 0
    outputs: int = 0

    def apply(self):
        price, parts, multiplier = PricingEngine.components_at_tier(
            self.price,
            self.long,
            self.when,
            self.inputs,
            self.cached,
            self.writes,
            self.hour_writes,
            self.outputs,
        )
        value = sum(parts.values())
        if not value.is_finite():
            raise _IndividualPricing
        self.counts.value += value
        if self.counts.savings is not None and self.cached:
            reading = CacheReadings()
            reading.add(
                {
                    "price": price,
                    "_input_multiplier": multiplier,
                    "computed_total": value,
                    "telemetry_complete": True,
                    "cached_input_tokens": self.cached,
                    "cache_write_tokens": self.writes,
                },
                self.inputs - self.cached,
            )
            self.counts.savings += reading.saved


def _direct_slice(
    connection, start, end, machine, seconds, session_code, resolve, tokens_only
):
    """Stream ordinary requests. Group only after resolving date, peak hour and exact request tier."""
    rows, tiers = defaultdict(Counts), {}

    @lru_cache(maxsize=128)
    def ingested(value):
        when = parse_utc(value)
        return when.timestamp() if when is not None else None

    unit = seconds * 1_000_000
    with closing(connection.cursor()) as cursor:
        cursor.row_factory = None
        cursor.execute(
            """SELECT occurred_epoch_us, source, tool_key, model_key, project, session_id,
                      CASE WHEN raw_id GLOB 'm:*' THEN raw_id END, organization_scope,
                      input_tokens, cached_input_tokens, cache_write_tokens, cache_write_1h_tokens,
                      output_tokens, reasoning_tokens, cost_usd, computed_cost_usd, ingested_at
               FROM usage_events WHERE occurred_epoch_us >= ? AND occurred_epoch_us < ?
               ORDER BY occurred_epoch_us""",
            (epoch_micros(start), epoch_micros(end)),
        )
        for (
            at,
            source,
            tool,
            model,
            project,
            sid,
            raw,
            scope,
            inp,
            cached,
            writes,
            w1,
            out,
            reason,
            cost,
            computed,
            arrival,
        ) in cursor:
            computer = row_machine_id(raw)
            if machine != "all" and computer != machine:
                continue
            # Only a failed or ineligible SQL token reduction reaches this
            # stream in tokens-only mode. Preserve its original fallback.
            if tokens_only and scope:
                raise aggregate._SharedIdentity
            if source in ORGANIZATION_SOURCES:
                continue
            if scope or source in aggregate._CURSOR_EVENT_SOURCE_SET:
                raise aggregate._SharedIdentity
            if (
                type(inp) is not int
                or type(cached) is not int
                or type(writes) is not int
                or type(w1) is not int
                or type(out) is not int
                or not 0 <= cached <= inp
                or not 0 <= w1 <= writes
                or out < 0
                or (
                    cost is not None
                    and (type(cost) is not float or not math.isfinite(cost))
                )
                or type(computed) is not float
                or not math.isfinite(computed)
            ):
                raise _IndividualPricing
            identity = session_code(tool, computer, sid) if sid else ""
            stamp = at // unit * seconds
            c = rows[stamp, tool, model, project or "", identity, computer]
            value_only = bool(cost) and not (inp or writes or out)
            c.record(inp - cached, cached, writes, out, reason, value_only, True)
            if not tokens_only:
                seen = ingested(arrival)
                if seen is not None:
                    c.available = max(c.available, seen)
                    c.delayed += seen > (at + 86_400_000_000) / 1_000_000
                else:
                    c.available = math.inf
            if resolve is None or value_only:
                c.savings = None
                c.missing += 1
                continue
            hour = at // 3_600_000_000
            price, when = resolve(model, hour)
            if price is None:
                c.missing += 1
                if cached:
                    c.savings = None
                continue
            card, long = PricingEngine.request_tier(price, inp, writes)
            key = (id(c), hour, id(card), long)
            group = tiers.get(key)
            if group is None:
                group = tiers[key] = _Tier(c, card, long, when)
            group.inputs += inp
            group.cached += cached
            group.writes += writes
            group.hour_writes += w1
            group.outputs += out
    if tiers:
        # Preserve event-level Decimal arithmetic for unusually precise cards or very large counts.
        with localcontext() as ctx:
            ctx.traps[Inexact] = True
            for group in tiers.values():
                group.apply()
    return dict(rows) or None


# A migration marker can survive a partial restore. Both tables need all
# three mutation triggers, plus the priced IDs that hide staged copies.
# Only the staged rename link can limit updates to changes of raw_id.
_REVISION_TRIGGERS = {
    (table, f"cache_{table}_{action}")
    for table in ("usage_events", "unpriced_usage_events")
    for action in ("insert", "update", "delete")
} | {
    ("usage_events", f"cache_staged_{action}")
    for action in ("insert", "delete", "rename")
}


def cache_generation(connection, path, file_id):
    """Identify this file and schema in the same snapshot as its revisions."""
    if not file_id or not file_id[1]:
        return None
    try:
        triggers = connection.execute(
            """SELECT tbl_name, name FROM main.sqlite_master
               WHERE type='trigger' AND name GLOB 'cache_*'
                 AND (name NOT GLOB '*_update'
                      OR instr(sql, ' AFTER UPDATE ON ' || tbl_name || ' BEGIN ') > 0)
                 AND instr(sql, 'INSERT INTO usage_cache_revisions') > 0
                 AND instr(sql, 'DO UPDATE SET revision=usage_cache_revisions.revision+1') > 0
                 AND EXISTS (SELECT 1 FROM main.sqlite_master
                             WHERE type='table' AND name='usage_cache_revisions')"""
        )
        if not _REVISION_TRIGGERS.issubset(map(tuple, triggers)):
            return None
        # _cached_slices already prefixes the resolved path. A SQLite backup
        # into that same file advances its schema cookie, even in WAL mode.
        cookie = connection.execute("PRAGMA main.schema_version").fetchone()
        if not cookie or _file_identity(path) != file_id:
            return None
    except (OSError, sqlite3.Error):
        return None
    return (*file_id, cookie[0])


def history(
    connection,
    pricing,
    start,
    end,
    machine,
    *,
    generation=None,
    seconds=ACTIVE_SECONDS,
    tokens_only=False,
    forecast_only=False,
):
    """Keep one counter per occupied interval and identity, never cache individual requests."""

    # Busy sessions repeat thousands of times. Do not retain their raw keys beyond this read.
    session_code = lru_cache(maxsize=1024)(opaque)
    priced = not (tokens_only or forecast_only)
    direct = type(pricing) is PricingEngine
    # Peak schedules switch on UTC hours. A revision inside an hour is valued request by request.
    split_hours = {
        epoch_micros(t) // 3_600_000_000
        for card in (pricing.prices if direct and priced else ())
        for t in (card.effective_from, card.effective_to)
        if t and epoch_micros(t) % 3_600_000_000
    }

    @lru_cache(maxsize=256)
    def resolve(model, hour):
        if hour in split_hours:
            raise _IndividualPricing
        when = from_epoch_micros(hour * 3_600_000_000)
        try:
            return pricing.resolve(model, when), when
        except UnpricedModelError:
            return None, when

    def fold(events, rows):
        for event in events:
            if event["source"] in ORGANIZATION_SOURCES:
                continue
            tool = event["tool_key"]
            computer = row_machine_id(event["raw_id"])
            session = event.get("session_id")
            identity = session_code(tool, computer, session) if session else ""
            stamp = event["occurred_epoch_us"] // (seconds * 1_000_000) * seconds
            key = (
                stamp,
                tool,
                event["model_key"],
                event.get("project") or "",
                identity,
                computer,
            )
            rows[key].add(event, tokens_only=tokens_only)

    def unvalued(a, b, staged):
        for event in aggregate._iter_usage_table(
            connection,
            a,
            b,
            "all",
            machine,
            staged=staged,
            projection="workload",
        ):
            if aggregate._shared_candidate(event):
                raise aggregate._SharedIdentity
            yield event

    def collect(a, b, _key):
        tables = []
        try:
            for staged in (False, True):
                if not staged and tokens_only and epoch_micros(a) >= 0:
                    try:
                        tables.append(
                            _token_slice(
                                connection, a, b, machine, seconds, session_code
                            )
                        )
                        continue
                    except sqlite3.OperationalError as error:
                        # SUM can overflow on imported 64-bit counts. Python integers do not.
                        if "integer overflow" not in str(error).lower():
                            raise
                if direct and not staged:
                    try:
                        tables.append(
                            _direct_slice(
                                connection,
                                a,
                                b,
                                machine,
                                seconds,
                                session_code,
                                resolve if priced else None,
                                tokens_only,
                            )
                        )
                        continue
                    except (_IndividualPricing, ArithmeticError):
                        pass
                rows = defaultdict(Counts)
                if tokens_only:
                    fold(unvalued(a, b, staged), rows)
                    if not staged and rows:
                        tables.append(_TokenSlice(dict(rows), False, True))
                    else:
                        tables.append(dict(rows) or None)
                    continue
                for batch in aggregate._plain_batches(
                    connection,
                    pricing,
                    a,
                    b,
                    machine,
                    staged=staged,
                    projection="workload",
                ):
                    fold(batch, rows)
                tables.append(dict(rows) or None)
        except aggregate._SharedIdentity:
            return None
        return tables

    def groups(table):
        return table.rows if isinstance(table, _TokenSlice) else table

    if generation is None:
        # Even short live windows must bypass usage_projection's hourly
        # cache when the file or revision tracking cannot be verified.
        rows = defaultdict(Counts)
        with aggregate._report_snapshot(connection):
            for events in aggregate._load_enriched(
                connection, pricing, start, end, "all", machine
            ):
                fold(events, rows)
        yield from rows.items()
        return

    slices = aggregate._cached_slices(
        connection,
        start,
        end,
        name="workload_slice",
        scope=(
            generation,
            pricing_digest(pricing) if priced else None,
            machine,
            seconds,
            tokens_only,
            forecast_only,
        ),
        compute=collect,
        weight=lambda tables: (
            1 if tables is None else 1 + sum(len(groups(t)) for t in tables if t)
        ),
    )
    if tokens_only and slices:
        # The old whole-range read also validated stored costs, marking bad
        # personal telemetry partial. The billing and bad rows can be days apart.
        grouped = [t for _, t in slices if isinstance(t, _TokenSlice)]
        if any(t.needs_validation for t in grouped) and any(
            t.scoped_admin for t in grouped
        ):
            slices = None
    if slices is None:
        rows = defaultdict(Counts)
        fold(
            aggregate.usage_projection(
                connection, pricing, start, end, machine=machine
            ),
            rows,
        )
        yield from rows.items()
    else:
        for _, table in slices:
            yield from groups(table).items()


class Group:
    def __init__(self):
        self.counts = Counts()
        self.sessions = set()
        self.bins = set()
        self.unassigned = False

    def add(self, key, counts):
        self.counts.merge(counts)
        stamp, _, _, _, session, _ = key
        if session:
            self.sessions.add(session)
            self.bins.add((stamp, session))
        else:
            self.unassigned = True

    def public(self):
        out = self.counts.public()
        price = out["usd"] if not self.unassigned and not out["unpriced"] else None
        hours = len(self.bins) * ACTIVE_SECONDS / 3600
        return {
            **out,
            "sessions": len(self.sessions),
            "unassigned": self.unassigned,
            "activeHours": hours if self.bins else None,
            "perSession": price / len(self.sessions)
            if self.sessions and price is not None
            else None,
            "perHour": price / hours if hours and price is not None else None,
        }

    def pattern(self):
        """Describe observable activity only. These facts cannot identify the user's task."""
        c = self.counts
        if c.partial or not c.tokens:
            return "incomplete"
        if len(self.bins) < 2:
            return "brief"
        if c.cached >= 0.8 * c.tokens:
            return "cache"
        if c.output >= 0.5 * c.tokens:
            return "output"
        if c.fresh + c.writes >= 0.5 * c.tokens:
            return "input"
        return "mixed"
