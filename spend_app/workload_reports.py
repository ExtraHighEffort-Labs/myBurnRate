"""Local reports from a single database snapshot. No ingestion or network access."""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from statistics import median
from zoneinfo import ZoneInfo

from spend_app import aggregate
from spend_app.db import connect_readonly
from spend_app.plan_service import effective_terms
from spend_app.pricing import snapshot_pricing
from spend_app.sync import list_machines
from spend_app.timeutil import iso_utc, local_day
from spend_app.workload_forecast import profile
from spend_app.workload_history import (
    Counts,
    Group,
    annotations,
    history,
    opaque,
    tool_label,
)
from spend_app.workload_limits import (
    calendar_report,
    intervals,
    month_offset,
    observations,
    utilization,
    windows,
)

SECTIONS = ("planner", "efficiency", "map", "week", "calendar")
GRIDS = ("hour", "day", "week", "month")
FILTERS = ("provider", "model", "project", "agent", "computer", "lane")
LIMIT = 150


def query_options(query):
    """An identical, bounded filter vocabulary on the client, local service and hub."""
    section = query.get("section", "planner")
    grain = query.get("grain", "day")
    days, offset = int(query.get("days", 7)), int(query.get("offset", 0))
    machine = query.get("machine", "all")
    if (
        section not in SECTIONS
        or grain not in GRIDS
        or days not in (7, 14, 28)
        or not -12 <= offset <= 12
    ):
        raise ValueError("Unknown workload selection.")
    if not isinstance(machine, str) or not re.fullmatch(
        r"[A-Za-z0-9_-]{1,128}", machine
    ):
        raise ValueError("Unknown computer.")
    if section in ("planner", "calendar") and machine != "all":
        raise ValueError("Allowances apply across computers.")
    options = {
        "section": section,
        "machine": machine,
        "grain": grain,
        "days": days,
        "offset": offset,
    }
    for key in FILTERS:
        value = query.get(key)
        if value:
            if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{20}", value):
                raise ValueError("Unknown filter.")
            options[key] = value
    return options


def from_query(settings, pricing, now, options):
    options = dict(options)
    filters = {key: options.pop(key) for key in FILTERS if key in options}
    return workload_report(settings, pricing, now=now, filters=filters, **options)


def _ranking(groups, previous, labels, limit=LIMIT):
    rows = []
    for key, group in sorted(
        groups.items(),
        key=lambda r: (
            r[1].counts.missing == r[1].counts.events,
            -r[1].counts.value,
            -r[1].counts.tokens,
            r[0],
        ),
    )[:limit]:
        old = previous.get(key)
        rows.append(
            {
                "name": labels[key],
                **group.public(),
                "previous": old.public() if old else None,
            }
        )
    return rows


def _ledger(connection, start, end, zone, machine):
    fees, tools = (
        aggregate._subscription_cost(connection, start, end, zone)
        if machine == "all"
        else (None, {})
    )
    if machine == "all":
        first = start.astimezone(ZoneInfo(zone)).date().isoformat()
        stop = end.astimezone(ZoneInfo(zone)).date().isoformat()
        for term in effective_terms(connection):
            if (
                term["amount_usd"] == 0
                and term["start_date"] < stop
                and (not term["end_date"] or first <= term["end_date"])
            ):
                tools[aggregate._subscription_tool_key(term["tool_key"])] = 0
    amounts = []
    partial = False
    for row in aggregate._load_cost_buckets(connection, start, end, machine):
        if (
            row.get("conflicting")
            or aggregate._parse(row["starting_at"]) < start
            or aggregate._parse(row["ending_at"]) > end
        ):
            partial = True
        else:
            amounts.append(float(row["cost_usd"]))
    return {
        "fees": float(fees) if tools else None,
        "billed": sum(amounts) if amounts else None,
        "partial": partial,
        "plans": [k for k, v in tools.items() if v > 0],
    }


def _summary(connection, rows, zone, start, middle, end, weekly, machine):
    groups = [
        {
            key: defaultdict(Group)
            for key in ("provider", "model", "project", "agent", "children")
        }
        for _ in range(2)
    ]
    totals = [Group(), Group()]
    days = defaultdict(Group)
    labels = defaultdict(dict)
    sessions = {key[4] for key, _ in rows if key[4]}
    tags = annotations(connection, sessions)
    provider_keys = set()
    daily_tools = defaultdict(lambda: defaultdict(Counts))
    for key, counts in rows:
        stamp, tool, model, project, sid, _ = key
        when = datetime.fromtimestamp(stamp, UTC)
        day = when.astimezone(zone).date().isoformat()
        side = int(when >= middle)
        if side:
            provider_keys.add(tool)
        totals[side].add(key, counts)
        days[day].add(key, counts)
        daily_tools[day][tool].merge(counts)
        part = groups[side]
        labels["provider"][tool] = tool_label(tool)
        labels["model"][tool, model] = f"{aggregate.display_model(model)} · {tool}"
        labels["project"][project] = project or "Unassigned"
        part["provider"][tool].add(key, counts)
        part["model"][tool, model].add(key, counts)
        part["project"][project].add(key, counts)
        if sid:
            name = f"{aggregate.tool_name(tool)} · {sid[:8]}"
            if project:
                name += f" · {project}"
            labels["agent"][sid] = name
            part["agent"][sid].add(key, counts)
            parent, _ = tags.get(sid, ("", ""))
            if parent:
                labels["children"][sid] = f"{name} → {parent[:8]}"
                part["children"][sid].add(key, counts)
    result = {
        "from": middle.astimezone(zone).date().isoformat(),
        "through": (end - timedelta(microseconds=1))
        .astimezone(zone)
        .date()
        .isoformat(),
        "current": totals[1].public(),
        "previous": totals[0].public(),
        "groups": {
            k: _ranking(v, groups[0][k], labels[k], 5 if weekly else LIMIT)
            for k, v in groups[1].items()
        },
        "truncated": [k for k, v in groups[1].items() if len(v) > LIMIT],
        "days": [],
    }
    day = start.astimezone(zone).date()
    while day <= (end - timedelta(microseconds=1)).astimezone(zone).date():
        label = day.isoformat()
        result["days"].append({"date": label, **days[label].public()})
        day += timedelta(days=1)
    if not weekly:
        return result
    ledger = _ledger(connection, middle, end, zone.key, machine)
    prior = _ledger(connection, start, middle, zone.key, machine)
    result.update(
        ledger=ledger,
        previousLedger=prior,
        utilization=utilization(observations(connection, end), middle, end)
        if machine == "all"
        else [],
    )
    previous, current = result["previous"], result["current"]
    tips, unusual = [], []
    baseline = [
        d["tokens"]
        for d in result["days"][:7]
        if d["tokens"] is not None and not d["partial"]
    ]
    if len(baseline) >= 4 and median(baseline) > 0:
        for d in result["days"][7:]:
            if d["tokens"] and d["tokens"] >= 2 * median(baseline):
                tools = daily_tools[d["date"]]
                leader = max(tools, key=lambda t: tools[t].tokens)
                unusual.append(
                    {
                        "date": d["date"],
                        "factor": d["tokens"] / median(baseline),
                        "tool": aggregate.tool_name(leader),
                        "share": 100 * tools[leader].tokens / d["tokens"],
                    }
                )
    if current["partial"] or current["unpriced"]:
        tips.append(
            "Review incomplete events and missing prices before comparing costs."
        )
    if (
        current["cachePct"] is not None
        and previous["cachePct"] is not None
        and previous["cachePct"] - current["cachePct"] >= 5
    ):
        tips.append(
            "Cache reuse fell by at least 5 points. Check repeated context and fresh sessions in Efficiency."
        )
    if any(w["peak"] >= 90 for w in result["utilization"]):
        tips.append(
            "A limit reached 90% or more. Check the next reset before running parallel agents."
        )
    if unusual:
        tips.append(
            "Inspect the busiest days on the heatmap before repeating that workload."
        )
    observed = {aggregate._subscription_tool_key(k) for k in provider_keys}
    unobserved = (
        set(ledger["plans"])
        - observed
        - {aggregate.profile_family_tool_key(k) for k in observed}
    )
    if unobserved:
        tips.append(
            "No matching activity recorded for "
            + ", ".join(sorted(aggregate.tool_name(k) for k in unobserved))
            + ". Check shared use and collection gaps before treating a fee as unused."
        )
    if not tips and current["events"]:
        tips.append(
            "Use the highest-value session as a starting point for a workload estimate."
            if result["groups"]["agent"]
            else "Review the busiest tool and its recorded models in Efficiency."
        )
    result.update(unusual=unusual, tips=tips)
    return result


def _grid(zone, today, grain):
    monday = today - timedelta(days=today.weekday())
    if grain == "hour":
        start = today - timedelta(days=6)
        keys = [
            f"{start + timedelta(days=i)} {h:02}:00"
            for i in range(7)
            for h in range(24)
        ]
    elif grain == "day":
        start = monday - timedelta(weeks=12)
        keys = [str(start + timedelta(days=i)) for i in range(91)]
    elif grain == "week":
        start = monday - timedelta(weeks=51)
        keys = [str(start + timedelta(weeks=i)) for i in range(52)]
    else:
        start = month_offset(today.replace(day=1), -11)
        keys = [str(month_offset(start, i))[:7] for i in range(12)]
    return local_day(start, zone).start, keys


def _bucket(when, zone, grain):
    local = when.astimezone(zone)
    if grain == "hour":
        return local.strftime("%Y-%m-%d %H:00")
    if grain == "week":
        return str(local.date() - timedelta(days=local.weekday()))
    return str(local.date())[: 7 if grain == "month" else 10]


def _map(connection, pricing, now, zone, machine, grain, filters):
    start, keys = _grid(zone, now.astimezone(zone).date(), grain)
    names = {item["id"]: item["name"] for item in list_machines(connection, now=now)}
    cells = defaultdict(Counts)
    options = {k: {} for k in FILTERS}
    matches = {}
    # Send only opaque selections in a URL, never a project, session id or computer name.
    for (stamp, tool, model, project, sid, computer), counts in history(
        connection, pricing, start, now, machine, seconds=900
    ):
        identity = (tool, model, project, sid, computer)
        if identity not in matches:
            labels = (
                tool_label(tool),
                aggregate.display_model(model),
                project or "Unassigned",
                f"{aggregate.tool_name(tool)} · {sid[:8]}" if sid else "No session",
                names.get(computer)
                or ("This computer" if computer == "local" else "Other computer"),
            )
            ok = True
            for dim, value, label in zip(FILTERS, identity, labels):
                token = opaque(dim, value)
                options[dim][token] = label
                if filters.get(dim) and filters[dim] != token:
                    ok = False
            matches[identity] = ok
        if matches[identity]:
            cells[_bucket(datetime.fromtimestamp(stamp, UTC), zone, grain)].merge(
                counts
            )
    changes = defaultdict(float)
    lane_id = filters.get("lane")
    selected = filters.get("provider")
    if machine == "all":
        for (tool, limit), points in sorted(observations(connection, now).items()):
            token = opaque("provider", tool)
            options["provider"][token] = tool_label(tool)
            if selected and selected != token:
                continue
            lane = opaque("lane", tool, limit)
            options["lane"][lane] = f"{aggregate.tool_name(tool)} · {limit}"
            if not lane_id:
                lane_id = lane
            if lane_id == lane and not any(
                filters.get(d) for d in ("agent", "model", "computer", "project")
            ):
                for a, b, delta in intervals(points):
                    if a >= start:
                        changes[_bucket(b, zone, grain)] += delta
    return {
        "grain": grain,
        "lane": lane_id,
        "options": {
            k: dict(
                sorted(v.items(), key=lambda p: p[1].casefold())[:500]
                + ([(filters[k], v[filters[k]])] if filters.get(k) in v else [])
            )
            for k, v in options.items()
        },
        "limited": [k for k, v in options.items() if len(v) > 500],
        "cells": [
            {"key": k, "quota": changes.get(k), **cells[k].public()} for k in keys
        ],
    }


def workload_report(
    settings,
    pricing,
    *,
    now,
    section="planner",
    machine="all",
    grain="day",
    offset=0,
    days=7,
    filters=None,
):
    if (
        section not in SECTIONS
        or grain not in GRIDS
        or days not in (7, 14, 28)
        or not -12 <= offset <= 12
    ):
        raise ValueError("Unknown report option.")
    zone = ZoneInfo(settings.timezone)
    now = now.astimezone(UTC)
    today = now.astimezone(zone).date()
    pricing = snapshot_pricing(pricing)
    report = {
        "section": section,
        "scope": "all-computers" if machine == "all" else "computer",
        "machine": machine,
        "timezone": settings.timezone,
        "generatedAt": iso_utc(now),
    }
    if machine == "_unavailable":
        return {**report, "scope": "unavailable"}
    with (
        connect_readonly(settings.database_path) as connection,
        aggregate._report_snapshot(connection),
    ):
        if section == "calendar":
            data = (
                calendar_report(connection, now, zone, offset)
                if machine == "all"
                else {"entries": [], "plans": []}
            )
        elif section == "map":
            data = _map(connection, pricing, now, zone, machine, grain, filters or {})
        elif section == "planner":
            rows = history(connection, pricing, now - timedelta(days=28), now, machine)
            data = profile(
                connection,
                rows,
                windows(connection, now) if machine == "all" else {},
                observations(connection, now) if machine == "all" else {},
                now,
            )
        else:
            weekly = section == "week"
            if weekly:
                days = 7
                today -= timedelta(days=today.weekday()) - timedelta(
                    weeks=min(offset, 0)
                )
            start, middle, end = (
                local_day(today - timedelta(days=n), zone).start
                for n in (2 * days, days, 0)
            )
            rows = list(history(connection, pricing, start, end, machine))
            data = _summary(connection, rows, zone, start, middle, end, weekly, machine)
    return {**report, **data}
