"""Bounded usage projections shared by the planner, efficiency, calendar and digest."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from spend_app import aggregate
from spend_app.organization import ORGANIZATION_SOURCES
from spend_app.pricing import pricing_digest
from spend_app.provider_directory import TOOLS
from spend_app.sync import row_machine_id
from spend_app.usage_rollup import CacheReadings

ACTIVE_SECONDS = 300
AGENT_KEY = "workload.agent.v1."
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max")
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
    if value == "/":
        connection.execute("DELETE FROM app_meta WHERE key=?", (key,))
    else:
        connection.execute(
            "INSERT OR REPLACE INTO app_meta(key,value) VALUES(?,?)", (key, value)
        )


def annotations(connection, sessions):
    result = {}
    ids = list(sessions)
    for offset in range(0, len(ids), 400):
        keys = [AGENT_KEY + item for item in ids[offset : offset + 400] if item]
        if keys:
            clause = ",".join("?" for _ in keys)
            for key, value in connection.execute(
                f"SELECT key,value FROM app_meta WHERE key IN ({clause})", keys
            ):
                parent, _, effort = value.partition("/")
                result[key[len(AGENT_KEY) :]] = (
                    parent,
                    effort if effort in EFFORTS else "",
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
    missing: int = 0
    partial: int = 0
    value: Decimal = Decimal(0)
    savings: Decimal | None = Decimal(0)

    def add(self, row):
        fresh = aggregate._fresh(row)
        self.events += 1
        self.fresh += fresh
        self.cached += row["cached_input_tokens"]
        self.writes += row["cache_write_tokens"]
        self.output += row["output_tokens"]
        self.unknown += row.get("unclassified_tokens") or 0
        reason = row.get("reasoning_tokens")
        if reason is not None and 0 <= reason <= row["output_tokens"]:
            self.reasoning_known += 1
            self.reasoning += reason
        self.partial += not row["telemetry_complete"]
        # Only dated rate-card math belongs in the API-equivalent column.
        if row["computed_total"] is None:
            self.missing += 1
        else:
            self.value += row["computed_total"]
        if self.savings is not None:
            reading = CacheReadings()
            reading.add(row, fresh)
            self.savings = (
                None if reading.saved is None else self.savings + reading.saved
            )

    def merge(self, other):
        for name in (
            "events",
            "fresh",
            "cached",
            "writes",
            "output",
            "unknown",
            "reasoning",
            "reasoning_known",
            "missing",
            "partial",
            "value",
        ):
            setattr(self, name, getattr(self, name) + getattr(other, name))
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


def history(connection, pricing, start, end, machine, *, seconds=ACTIVE_SECONDS):
    """Keep one counter per occupied interval and identity, never cache individual requests."""

    def fold(events, rows):
        for event in events:
            if event["source"] in ORGANIZATION_SOURCES:
                continue
            tool = event["tool_key"]
            computer = row_machine_id(event["raw_id"])
            session = event.get("session_id")
            identity = opaque(tool, computer, session) if session else ""
            stamp = int(event["when"].timestamp()) // seconds * seconds
            key = (
                stamp,
                tool,
                event["model_key"],
                event.get("project") or "",
                identity,
                computer,
            )
            rows[key].add(event)

    def collect(a, b, _key):
        tables = []
        try:
            for staged in (False, True):
                rows = defaultdict(Counts)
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

    slices = aggregate._cached_slices(
        connection,
        start,
        end,
        name="workload_slice",
        scope=(pricing_digest(pricing), machine, seconds),
        compute=collect,
        weight=lambda tables: (
            1 if tables is None else 1 + sum(len(t) for t in tables if t)
        ),
    )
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
            yield from table.items()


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
