"""Recorded runs and projects for Spend: who did the work, on which computer, at API list prices.

A run is one recorded session. Usage without a session id still counts in the project totals.
Organization billing imports carry neither a session nor a project, so they are left out.
"""

from __future__ import annotations

import csv
import io
from bisect import bisect_right
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from itertools import chain
from zoneinfo import ZoneInfo

from spend_app import aggregate
from spend_app.comparison_rates import comparison_change, comparison_rates
from spend_app.native_usage import PERIODS, period_start, series_bucket_count
from spend_app.organization import ORGANIZATION_SOURCES
from spend_app.pricing import Price, pricing_digest, snapshot_pricing
from spend_app.sync import list_machines, row_machine_id, strip_machine_prefix
from spend_app.timeutil import epoch_micros, iso_utc, parse_utc

MAX_RUNS = 200
MAX_EXPORT = 5000
MAX_PROJECTS = 40
_TOKENS = ("input", "cached", "writes", "output", "unclassified")


class _Comparison:
    """One requested target. Keep interval changes by source model, never individual requests."""

    def __init__(self, price: Price, connection, period, start, end, timezone, tool, project):
        self.price = price
        self.project = project
        zone = ZoneInfo(timezone)
        if tool and period != "today":
            # Filtering a tool switches the chart to the analytics summary.
            window = aggregate.resolve_window({"week": "1w", "month": "mtd", "all": "all"}[period],
                                              now=end, timezone=timezone)
            window = aggregate._actualize_all_window(connection, window, timezone)
            self.cuts = [b[0] for b in aggregate._bucket_plan(window, zone)][1:]
        else:
            count = series_bucket_count(period, start, end, zone)
            step = (end - start) / count if count else timedelta(0)
            self.cuts = [start + (step * i if tool else (end - start) * i / count) for i in range(1, count)]
        self.changes = defaultdict(lambda: [Decimal(0)] * (len(self.cuts) + 1))

    def record(self, when, key, delta):
        if delta and (self.project is None or (key[2] or "") == self.project):
            self.changes[key[1], key[3]][bisect_right(self.cuts, when)] += delta


class Tally:
    """Token split and value of any set of events."""

    __slots__ = ("delta", "events", "first", "last", "missing", "reported", "tokens", "value")

    def __init__(self):
        self.tokens = [0] * len(_TOKENS)
        self.value = Decimal(0)
        self.delta = Decimal(0)
        self.reported = Decimal(0)  # the part of the value that came with the usage, not from a price
        self.events = self.missing = 0
        self.first = self.last = None

    def add(self, event) -> None:
        split = self.tokens
        split[0] += aggregate._fresh(event)
        split[1] += int(event.get("cached_input_tokens") or 0)
        split[2] += int(event.get("cache_write_tokens") or 0)
        split[3] += int(event.get("output_tokens") or 0)
        split[4] += int(event.get("unclassified_tokens") or 0)
        self.events += 1
        if event["spend"] is None:
            self.missing += 1
        else:
            self.value += event["spend"]
            if aggregate._uses_reported(event, event["computed_total"]):
                self.reported += event["spend"]
        self._span(event["when"], event["when"])

    def _span(self, first, last) -> None:
        self.first = first if self.first is None else min(self.first, first)
        self.last = last if self.last is None else max(self.last, last)

    def merge(self, other: Tally) -> None:
        self.tokens = [a + b for a, b in zip(self.tokens, other.tokens)]
        self.value += other.value
        if other.delta is None:
            self.delta = None
        elif other.delta and self.delta is not None:
            self.delta += other.delta
        self.reported += other.reported
        self.events += other.events
        self.missing += other.missing
        self._span(other.first, other.last)

    def total(self) -> int:
        return sum(self.tokens)

    def public(self) -> dict:
        return {
            **dict(zip(_TOKENS, self.tokens)),
            "tokens": self.total(),
            # Nothing priced stays unknown instead of becoming a measured zero.
            "valueUsd": float(self.value) if self.missing < self.events else None,
            "complete": self.missing == 0,
        }


def _tally(events, into, runs: bool, price=None, timeline=None) -> None:
    for event in events:
        if event.get("source") in ORGANIZATION_SOURCES:
            continue
        key = (
            (event.get("session_id") or None) if runs else None,
            event["tool_key"],
            event.get("project") or None,
            # A replay joins to native usage, which keeps each source's raw model key.
            event["model_key"] if price else aggregate.reporting_model_key(event["model_key"]),
        )
        tally = into[key]
        tally.add(event)
        if price and tally.delta is not None:
            delta = comparison_change(event, price)
            tally.delta = tally.delta + delta if delta is not None else None
            if timeline:
                timeline.record(event["when"], key, delta)


def _slice(connection, pricing, start, end, machine, runs, price=None):
    tables = []
    try:
        for staged in (False, True):
            rows = defaultdict(Tally)
            for batch in aggregate._plain_batches(
                connection, pricing, start, end, machine, staged=staged, projection="detail", personal_only=True
            ):
                _tally(batch, rows, runs, price)
            tables.append(dict(rows) or None)
    except aggregate._SharedIdentity:
        return None
    return tables


def _whole_usage(connection, pricing, start, end, machine):
    # Reconcile both tables together. If the revision machinery is missing,
    # even the short-range hourly cache in usage_projection cannot be trusted.
    return chain(*aggregate._load_enriched(connection, pricing, start, end, "all", machine))


def _measure(connection, pricing, start, end, machine, *, generation, runs: bool = True, comparison=None) -> dict[tuple, Tally]:
    """Usage by run, tool, project and model. Without ``runs`` the first is always None, which stays small over months."""
    rows: dict[tuple, Tally] = defaultdict(Tally)
    price = comparison.price if comparison else None
    scope = (pricing_digest(pricing), machine, generation)
    if price:
        scope += (price.model_key, price.effective_from)
    slices = None if generation is None else aggregate._cached_slices(
        connection, start, end, name="runs_slice" if runs else "project_slice", scope=scope,
        cuts=comparison.cuts if comparison else (),
        weight=lambda tables: 1 if tables is None else 1 + sum(2 * len(table) for table in tables if table),
        compute=lambda a, b, key: _slice(connection, pricing, a, b, machine, runs, price),
    )
    if slices is None:
        _tally(_whole_usage(connection, pricing, start, end, machine), rows, runs, price, comparison)
        return rows
    for begin, table in slices:
        for key, tally in table.items():
            rows[key].merge(tally)
            if comparison:
                # No cached slice crosses a chart boundary.
                comparison.record(begin, key, tally.delta)
    return rows


def _organization_usage(connection, start, end, machine) -> bool | None:
    if machine not in ("all", "local"):
        return None  # not looked at for one other computer
    sources = sorted(ORGANIZATION_SOURCES)
    own = " AND NOT (raw_id >= 'm:' AND raw_id < 'm;')" if machine == "local" else ""
    return any(
        connection.execute(
            f"SELECT EXISTS(SELECT 1 FROM {table} WHERE occurred_epoch_us >= ? AND occurred_epoch_us < ?"
            f" AND source IN ({','.join('?' for _ in sources)}){own})", (epoch_micros(start), epoch_micros(end), *sources),
        ).fetchone()[0]
        for table in ("usage_events", "unpriced_usage_events")
    )


def _by_value(entry):
    tally = entry[1]
    return -tally.value, -tally.total()


def _model_rows(tallies: dict[tuple, Tally], runs: dict | None = None, comparison=None) -> list[dict]:
    return [
        {
            "tool": tool,
            "key": model,
            "name": aggregate.display_model(model),
            **tally.public(),
            **({"runs": len(runs[(tool, model)])} if runs is not None else {}),
            **({"changeUsd": float(tally.delta) if tally.delta is not None else None} if comparison else {}),
            **({"intervalChanges": [float(v) for v in comparison.changes[tool, model]]}
               if comparison and runs is not None and tally.delta is not None else {}),
        }
        for (tool, model), tally in sorted(tallies.items(), key=_by_value)
    ]


def _run_rows(sessions: dict[str, dict[tuple, Tally]], names: dict[str, str], limit: int) -> list[dict]:
    totals = {}
    for session, parts in sessions.items():
        total = Tally()
        for part in parts.values():
            total.merge(part)
        totals[session] = total
    out = []
    for session, total in sorted(totals.items(), key=lambda item: item[1].last, reverse=True)[:limit]:
        # One session can switch model or folder. Its row names the ones that did most of the work.
        weight: tuple[dict, dict, dict] = (defaultdict(int), defaultdict(int), defaultdict(int))
        for (tool, project, model), part in sessions[session].items():
            for counter, name in zip(weight, (tool, project, model)):
                counter[name] += part.total() + 1
        tool, project, model = (max(counter, key=counter.get) for counter in weight)
        computer = row_machine_id(session)
        out.append(
            {
                "id": strip_machine_prefix(session),
                "tool": tool,
                "toolName": aggregate.tool_name(tool),
                "model": model,
                "modelName": aggregate.display_model(model),
                "otherModels": len(weight[2]) - 1,
                "project": project,
                "computer": names.get(computer),
                "startedAt": iso_utc(total.first),
                "endedAt": iso_utc(total.last),
                **total.public(),
            }
        )
    return out


def runs_report(
    settings, pricing, *, now: datetime, period: str = "today", start: datetime | None = None,
    end: datetime | None = None, machine: str = "all", tool: str | None = None, model: str | None = None,
    project: str | None = None, limit: int = MAX_RUNS, named=(), compare: str | None = None,
) -> dict:
    """Runs and projects of a period, or of ``start``..``end`` inside it.

    ``project`` is a recorded project name; an empty string asks for usage without one.
    ``named`` adds the totals of these projects, also of those too small for the list.
    ``compare`` adds the change at one current model's rates, pinned to the
    usage report's end time even if the live clock has since advanced.
    """
    pricing = snapshot_pricing(pricing)
    now = now.astimezone(UTC)
    until = min(now, end.astimezone(UTC)) if end is not None else now
    since = period_start(period, until if compare else now, settings.timezone)
    if start is not None:
        since = max(since, start.astimezone(UTC))
    comparison = None
    if compare and not any(r["key"] == compare for r in comparison_rates(pricing, now)):
        return {"runs": [], "comparisonUnavailable": True}
    with aggregate._usage_slice_report(settings.database_path) as (connection, generation):
        if compare:
            comparison = _Comparison(pricing.resolve(compare, now), connection, period, since, until,
                                     settings.timezone, tool, project)
        rows = _measure(connection, pricing, since, until, machine,
                        generation=generation, comparison=comparison) if until > since else {}
        names = {row["id"]: row["name"] for row in list_machines(connection, now=now)}
        organization = _organization_usage(connection, since, until, machine)
    totals = {name: Tally() for name in named}
    for (_session, _tool, name, _model), tally in rows.items():
        if name in totals:
            totals[name].merge(tally)
    return {
        "period": period,
        "periodLabel": PERIODS[period],
        "from": iso_utc(since),
        "to": iso_utc(until),
        "timezone": settings.timezone,
        "generatedAt": iso_utc(now),
        "machine": machine,
        "scope": "all-computers" if machine == "all" else "computer",
        # Left out below, so that a caller can say so.
        "organizationUsage": organization,
        **({"named": {name: tally.public() for name, tally in totals.items()}} if named else {}),
        **summarize(rows, names, tool=tool, model=model, project=project, limit=limit, comparison=comparison),
    }


def summarize(
    rows: dict[tuple, Tally], names: dict[str, str], *, tool: str | None = None, model: str | None = None,
    project: str | None = None, limit: int = MAX_RUNS, comparison=None,
) -> dict:
    """Totals, projects, models and the latest runs of ``(session, tool, project, model)`` tallies."""
    projects: dict[str | None, dict[tuple, Tally]] = defaultdict(lambda: defaultdict(Tally))
    models: dict[tuple, Tally] = defaultdict(Tally)
    sessions: dict[str, dict[tuple, Tally]] = defaultdict(lambda: defaultdict(Tally))
    project_runs, model_runs, tool_runs = defaultdict(set), defaultdict(set), defaultdict(set)
    total = Tally()
    for (session, tool_key, name, model_key), tally in rows.items():
        if (tool and tool_key != tool) or (model and model_key != model):
            continue
        if project is not None and (name or "") != project:
            continue
        total.merge(tally)
        models[(tool_key, model_key)].merge(tally)
        projects[name][(tool_key, model_key)].merge(tally)
        if session:
            sessions[session][(tool_key, name, model_key)].merge(tally)
            project_runs[name].add(session)
            model_runs[(tool_key, model_key)].add(session)
            tool_runs[tool_key].add(session)
    folders = {}
    for name, parts in projects.items():
        folders[name] = Tally()
        for part in parts.values():
            folders[name].merge(part)
    ranked = sorted(folders.items(), key=_by_value)
    rest = Tally()
    rest_models = defaultdict(Tally)
    for _name, tally in ranked[MAX_PROJECTS:]:
        rest.merge(tally)
        if comparison:
            for key, part in projects[_name].items():
                rest_models[key].merge(part)
    return {
        **({"comparison": comparison.price.model_key} if comparison else {}),
        "total": total.public(),
        "runCount": len(sessions),
        "runs": _run_rows(sessions, names, max(1, min(limit, MAX_EXPORT))),
        "models": _model_rows(models, model_runs, comparison),
        "tools": [{"key": key, "runs": len(ids)} for key, ids in sorted(tool_runs.items())],
        "projects": [
            {
                "project": name,
                "runs": len(project_runs[name]),
                **tally.public(),
                "models": _model_rows(projects[name], comparison=comparison),
            }
            for name, tally in ranked[:MAX_PROJECTS]
        ],
        "otherProjects": {
            "count": len(ranked) - MAX_PROJECTS, **rest.public(),
            **({"models": _model_rows(rest_models, comparison=comparison)} if comparison else {}),
        } if len(ranked) > MAX_PROJECTS else None,
    }


def parse_bounds(start: str | None, end: str | None) -> tuple[datetime | None, datetime | None]:
    """ISO times from a request. Raises ``ValueError`` when they are not a usable range."""
    first, last = (parse_utc(value) if value else None for value in (start, end))
    if (start and first is None) or (end and last is None):
        raise ValueError("The range needs ISO dates.")
    if first and last and last - first < timedelta(seconds=1):
        raise ValueError("The range must end after it starts.")
    return first, last


_CSV_COLUMNS = (
    ("Started", "startedAt"), ("Ended", "endedAt"), ("Tool", "toolName"), ("Model", "modelName"),
    ("Project", "project"), ("Computer", "computer"), ("Input tokens", "input"), ("Cached tokens", "cached"),
    ("Cache write tokens", "writes"), ("Output tokens", "output"), ("Total tokens", "tokens"),
    ("Value at API list prices (USD)", "valueUsd"), ("All usage priced", "complete"),
)


def runs_csv(runs: list[dict]) -> str:
    """Spreadsheet text. Names that would run as a formula are kept as plain text."""

    def cell(value):
        if value is None:
            return ""
        if isinstance(value, bool):
            return "yes" if value else "no"
        if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
            return "'" + value
        return value

    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow([label for label, _key in _CSV_COLUMNS])
    writer.writerows([cell(run.get(key)) for _label, key in _CSV_COLUMNS] for run in runs)
    return out.getvalue()
