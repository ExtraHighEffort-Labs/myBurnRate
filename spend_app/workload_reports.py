"""Local reports from a single database snapshot. No ingestion or network access."""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

from spend_app import aggregate
from spend_app.db import _file_identity, connect_readonly
from spend_app.plan_service import effective_terms
from spend_app.pricing import snapshot_pricing
from spend_app.sync import list_machines
from spend_app.timeutil import from_epoch_micros, iso_utc, local_day
from spend_app.workload_forecast import profile
from spend_app.workload_history import (
    Counts,
    Group,
    annotations,
    cache_generation,
    history,
    opaque,
    tool_label,
)
from spend_app.workload_limits import (
    calendar_report,
    month_offset,
    observations,
    quota_changes,
    utilization,
    windows,
)
from spend_app.workload_live import activity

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
    metric = query.get("metric", "all")
    pages = {k: int(query.get(k, 0)) for k in ("agentPage", "projectPage", "listPage")}
    if (
        section not in SECTIONS
        or grain not in GRIDS
        or days not in (7, 14, 28)
        or not -12 <= offset <= 12
        or metric not in ("all", "tokens", "quota", "usd")
        or any(not 0 <= v <= 10000 for v in pages.values())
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
        "metric": metric,
        **pages,
    }
    for key in FILTERS:
        value = query.get(key)
        if value:
            if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{20}", value):
                raise ValueError("Unknown filter.")
            options[key] = value
    if "since" in query or "monitor" in query:
        since = int(query.get("since", 0))
        monitor = int(query.get("monitor", 0))
        if (
            section != "planner"
            or not 0 < since < 253402300800000000
            or monitor not in (0, 1)
        ):
            raise ValueError("Unknown tracking interval.")
        options.update(since=since, monitor=monitor)
    return options


def from_query(settings, pricing, now, options):
    options = dict(options)
    filters = {key: options.pop(key) for key in FILTERS if key in options}
    return workload_report(settings, pricing, now=now, filters=filters, **options)


def _session_fields(key, group, tags, contexts):
    context = contexts.get(key)
    pattern = group.pattern()
    comparable = context and context[2] and pattern not in ("incomplete", "brief")
    return {
        "sessionKey": key,
        "reportedKind": tags.get(key, ("", "", ""))[2],
        "pattern": pattern,
        "firstBin": iso_utc(datetime.fromtimestamp(min(group.bins)[0], UTC)),
        "lastBin": iso_utc(datetime.fromtimestamp(max(group.bins)[0], UTC)),
        "cohort": opaque(*context, pattern) if comparable else "",
    }


def _ranking(groups, previous, labels, limit=LIMIT, page=0, *, sessions=None):
    rows = []
    for key, group in sorted(
        groups.items(),
        key=lambda r: (
            r[1].counts.missing == r[1].counts.events,
            -r[1].counts.value,
            -r[1].counts.tokens,
            r[0],
        ),
    )[page * limit : (page + 1) * limit]:
        old = previous.get(key)
        rows.append(
            {
                "name": labels[key],
                **(_session_fields(key, group, *sessions) if sessions else {}),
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
                tools.setdefault(aggregate.plan_usage_key(term), 0)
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


def _summary(connection, rows, zone, start, middle, end, weekly, machine, page=0):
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
    contexts = {}
    tags = annotations(connection, sessions, include_kind=True)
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
        if tool not in labels["provider"]:
            labels["provider"][tool] = tool_label(tool)
        if (tool, model) not in labels["model"]:
            labels["model"][tool, model] = f"{aggregate.display_model(model)} · {tool}"
        labels["project"][project] = project or "Unassigned"
        part["provider"][tool].add(key, counts)
        part["model"][tool, model].add(key, counts)
        part["project"][project].add(key, counts)
        if sid:
            if side and not weekly:
                context = (tool, model, project)
                if contexts.setdefault(sid, context) != context:
                    contexts[sid] = None
            name = f"{aggregate.tool_name(tool)} · {sid[:8]}"
            if project:
                name += f" · {project}"
            if sid in labels["agent"] and labels["agent"][sid] != name:
                name = f"{aggregate.tool_name(tool)} · {sid[:8]} · Multiple projects"
            labels["agent"][sid] = name
            part["agent"][sid].add(key, counts)
            parent, _, _ = tags.get(sid, ("", "", ""))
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
            k: _ranking(
                v,
                groups[0][k],
                labels[k],
                5 if weekly else LIMIT,
                0 if weekly or k not in ("agent", "children") else page,
                sessions=(tags, contexts)
                if not weekly and k in ("agent", "children")
                else None,
            )
            for k, v in groups[1].items()
        },
        "truncated": [k for k, v in groups[1].items() if len(v) > LIMIT],
        "groupSizes": {k: len(v) for k, v in groups[1].items()},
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
            if d["tokens"] and not d["partial"] and d["tokens"] >= 2 * median(baseline):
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
    drivers = []
    for dim in ("provider", "project"):
        changes = []
        for k in groups[1][dim].keys() & groups[0][dim].keys():
            older, newer = (side[dim][k].counts for side in groups)
            if not k or older.partial or newer.partial:
                continue
            diff = newer.tokens - older.tokens
            if diff:
                changes.append((abs(diff), labels[dim][k], diff))
        if changes:
            _, name, diff = max(changes)
            drivers.append({"group": dim, "name": name, "delta": diff})
    if current["valueOnly"]:
        tips.append(
            "Credit-only records lack a token breakdown. Open the source’s credit history to check them."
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
    result.update(
        unusual=unusual, tips=tips, drivers=drivers, baselineDays=len(baseline)
    )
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


def _map(
    connection, pricing, now, zone, machine, grain, filters, metric, pages, generation
):
    start, keys = _grid(zone, now.astimezone(zone).date(), grain)
    names = {item["id"]: item["name"] for item in list_machines(connection, now=now)}
    cells = defaultdict(Counts)
    options = {k: {} for k in FILTERS}
    matches = {}
    # Send only opaque selections in a URL, never a project, session id or computer name.
    records = (
        ()
        if metric == "quota"
        else history(
            connection,
            pricing,
            start,
            now,
            machine,
            generation=generation,
            seconds=900,
            tokens_only=metric == "tokens",
        )
    )
    for (stamp, tool, model, project, sid, computer), counts in records:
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
            dims = {}
            for dim, value, label in zip(FILTERS, identity, labels):
                token = opaque(dim, value)
                dims[dim] = token, label
            mismatched = {
                d
                for d, (value, _) in dims.items()
                if filters.get(d) and filters[d] != value
            }
            for dim, (token, label) in dims.items():
                if (
                    not mismatched - {dim}
                    or dim == "provider"
                    or filters.get(dim) == token
                ):
                    options[dim][token] = label
            matches[identity] = not mismatched
        if matches[identity]:
            cells[_bucket(datetime.fromtimestamp(stamp, UTC), zone, grain)].merge(
                counts
            )
    changes = defaultdict(float)
    lane_id = filters.get("lane")
    selected = filters.get("provider")
    best = (-1, -1)
    if machine == "all" and metric in ("all", "quota"):
        for (tool, limit), points in sorted(observations(connection, now).items()):
            token = opaque("provider", tool)
            options["provider"][token] = tool_label(tool)
            if selected and selected != token:
                continue
            lane = opaque("lane", tool, limit)
            options["lane"][lane] = f"{aggregate.tool_name(tool)} · {limit}"
            if (not filters.get("lane") or filters["lane"] == lane) and not any(
                filters.get(d) for d in ("agent", "model", "computer", "project")
            ):
                candidate = defaultdict(float)
                for a, b, delta in quota_changes(points):
                    if a >= start:
                        candidate[_bucket(b, zone, grain)] += delta
                quality = (sum(v > 0 for v in candidate.values()), len(candidate))
                if quality > best:
                    best, lane_id, changes = quality, lane, candidate

    def options_for(k, values):
        first = pages.get(k, 0) * 500
        selected = dict(
            sorted(values.items(), key=lambda p: p[1].casefold())[first : first + 500]
        )
        if filters.get(k) in values:
            selected[filters[k]] = values[filters[k]]
        return selected

    return {
        "grain": grain,
        "lane": lane_id,
        "options": {k: options_for(k, v) for k, v in options.items()},
        "optionSizes": {k: len(v) for k, v in options.items()},
        "limited": [k for k, v in options.items() if len(v) > 500],
        "cells": [
            {
                "key": k,
                "quota": changes.get(k),
                **cells[k].public(),
                **({"usd": None, "unpriced": None} if metric == "tokens" else {}),
            }
            for k in keys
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
    metric="all",
    agentPage=0,
    projectPage=0,
    listPage=0,
    since=None,
    monitor=0,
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
    path = Path(settings.database_path)
    reads_usage = section != "calendar" and not (section == "map" and metric == "quota")
    file_id = _file_identity(path) if reads_usage else None
    with (
        connect_readonly(path) as connection,
        aggregate._report_snapshot(connection),
    ):
        generation = cache_generation(connection, path, file_id)
        if section == "calendar":
            data = (
                calendar_report(connection, now, zone, offset)
                if machine == "all"
                else {"entries": [], "plans": []}
            )
        elif section == "map":
            data = _map(
                connection,
                pricing,
                now,
                zone,
                machine,
                grain,
                filters or {},
                metric,
                {"agent": agentPage, "project": projectPage},
                generation,
            )
        elif section == "planner":
            if since is not None and machine == "all":
                report["activity"] = activity(
                    connection,
                    pricing,
                    from_epoch_micros(since),
                    now,
                    generation=generation,
                )
            if monitor:
                return {
                    **report,
                    "windows": list(windows(connection, now).values())
                    if machine == "all"
                    else [],
                }
            arrivals = {}
            rows = history(
                connection,
                pricing,
                now - timedelta(days=28),
                now,
                machine,
                generation=generation,
                forecast_only=True,
            )
            data = profile(
                connection,
                rows,
                windows(connection, now) if machine == "all" else {},
                observations(connection, now, arrivals=arrivals)
                if machine == "all"
                else {},
                now,
                arrivals=arrivals,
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
            rows = list(
                history(connection, pricing, start, end, machine, generation=generation)
            )
            data = _summary(
                connection, rows, zone, start, middle, end, weekly, machine, listPage
            )
    return {**report, **data}
