"""Read measured windows without polling, blending accounts or manufacturing resets."""

from __future__ import annotations

import calendar
import math
from collections import defaultdict
from datetime import date, timedelta
from functools import lru_cache
from itertools import groupby

from spend_app import aggregate, capacity_forecast, reading_age
from spend_app.codex_quota import quota_origin
from spend_app.plan_service import effective_terms
from spend_app.quotas import without_limit
from spend_app.timeutil import iso_utc, parse_utc
from spend_app.workload_history import opaque, tool_label


def _reading(row, now, *, polled=None, parse=parse_utc):
    if row["is_payg"] or row["unit"] == "unavailable" or row["limit_key"] == "balance":
        return None
    used = row["pct"]
    if (
        used is None
        and row["allowance"]
        and row["allowance"] > 0
        and row["used"] is not None
    ):
        used = row["used"] / row["allowance"] * 100
    if (
        not isinstance(used, (float, int))
        or not math.isfinite(used)
        or not 0 <= used <= 100
    ):
        return None
    at = polled or parse(row["polled_at"])
    observed = row["observed_at"]
    if observed or reading_age.tracked(row["provider_key"]):
        at = reading_age.believable(observed, row["polled_at"], now)
    reset = parse(row["resets_at"])
    if not at or at > now or not reset or reset <= at:
        return None
    return at, reset, used


def windows(connection, now):
    """Keep the same latest-origin rule as Overview and the same age checks as the pace forecast."""
    sources = defaultdict(list)
    for row in aggregate._load_quota_rows(connection, now=now):
        if (
            not row["is_payg"]
            and row["limit_key"] != "balance"
            and row["provider_key"] not in capacity_forecast.BALANCE_PROVIDERS
        ):
            sources[row["provider_key"], row["limit_key"]].append(row)
    out = {}
    pending = {}
    for key, options in sources.items():
        row = reading_age.newest(options, now)
        if without_limit(row):
            continue
        reading = _reading(row, now)
        provider, limit = key
        stale = capacity_forecast.stale_after_seconds(provider, active=True)
        item = {
            "provider": provider,
            "limit": limit,
            "left": None,
            "at": None,
            "reset": None,
            "fresh": False,
            "exhaustion": None,
        }
        if reading:
            at, reset, pct = reading
            fresh = (now - at).total_seconds() <= stale and reset > now
            item.update(
                left=100 - pct,
                reset=iso_utc(reset),
                at=iso_utc(at),
                fresh=fresh,
                series=opaque(provider, limit, row["source"]),
            )
            if fresh and pct < 100:
                pending[key] = (pct, stale)
        out[key] = item
    lanes = ((*key, out[key]["reset"]) for key in pending)
    samples = defaultdict(list)
    for sample in capacity_forecast.window_pace_samples(connection, now, lanes):
        samples[sample["provider_key"], sample["limit_key"]].append(sample)
    for key, (pct, stale) in pending.items():
        pace = capacity_forecast.project_pace(
            samples[key], now=now, resets_at=out[key]["reset"], pct=pct, stale_after=stale,
        )
        if pace and pace.get("hoursBeforeReset") is not None:
            out[key]["exhaustion"] = pace["projectedRunDry"]
    return out


def observations(connection, now, *, arrivals=None, since=None):
    """One observation series per lane. A change of source breaks the chain, even inside a reset."""
    series = defaultdict(list)
    cutoff = since if since is not None else now - timedelta(days=31)
    # Several windows can share a poll and thousands of readings can share a
    # reset. Cache only parsed timestamps, scoped to this read.
    parse = lru_cache(maxsize=256)(parse_utc)
    for row in connection.execute(
        "SELECT provider_key,limit_key,source,polled_at,observed_at,pct,resets_at,used,allowance,unit,is_payg "
        "FROM quotas WHERE polled_at>=? AND limit_key!='balance' AND COALESCE(is_payg,0)=0 ORDER BY polled_at,id",
        (iso_utc(cutoff - timedelta(days=1)),),
    ):
        key = row["provider_key"], row["limit_key"]
        polled = parse(row["polled_at"])
        if not polled or polled > now:
            continue
        reading = _reading(row, now, polled=polled, parse=parse)
        at = reading[0] if reading else polled
        if not at or not cutoff <= at <= now:
            continue
        source = row["source"]
        if arrivals is not None and reading:
            stamp = (*key, source, at)
            arrivals[stamp] = min(polled, arrivals.get(stamp, polled))
        series[key].append(
            (
                at,
                reading[1] if reading else None,
                reading[2] if reading else None,
                quota_origin(source, key[1]),
                source,
            )
        )
    return {key: sorted(points, key=lambda p: p[0]) for key, points in series.items()}


def intervals(points, *, minimum=0):
    """Keep uncensored movement. A correction must recover before a new interval can start."""
    first = previous = None
    peaks = {}
    for _, repeated in groupby(points, key=lambda point: point[0]):
        # Polling the same cached measurement again neither consumes quota nor
        # restarts an interval. Conflicting observations at one instant break it.
        distinct = set(repeated)
        if len(distinct) != 1:
            first = previous = None
            continue
        point = distinct.pop()
        at, reset, used, origin, source = point
        series = reset, origin, source
        if used is None or reset is None:
            first = previous = None
            continue
        high = peaks.get(series, used)
        peaks[series] = max(high, used)
        if used < high or used >= 100:
            first = previous = None
            continue
        if (
            not previous
            or previous[1] != reset
            or previous[3:] != (origin, source)
            or at <= previous[0]
            or (at - previous[0]).total_seconds() > 7200
        ):
            first = point
        previous = point
        span = (at - first[0]).total_seconds()
        if span > 7200:
            first = point
        elif span >= minimum and span > 0 and (not minimum or used > first[2]):
            yield first[0], at, used - first[2]
            first = point


def quota_changes(points):
    """Count only new highs in a window. A bounce after a correction is not extra usage."""
    peaks = {}
    previous = None
    for point in points:
        at, reset, used, origin, source = point
        if used is None or reset is None:
            previous = None
            continue
        peak = peaks.get(reset, used)
        if (
            previous
            and previous[1] == reset
            and previous[3:] == (origin, source)
            and 0 < (at - previous[0]).total_seconds() <= 7200
            and (used > peak or used == peak == previous[2])
        ):
            yield previous[0], at, used - peak
        peaks[reset] = max(peak, used)
        previous = point


def confirmed_resets(points):
    """A new window with lower usage after the old deadline corroborates a reset."""
    previous = None
    for point in points:
        at, reset, used, origin, source = point
        if used is None or reset is None:
            previous = None
            continue
        if (
            previous
            and previous[3:] == (origin, source)
            and previous[1] <= at < reset
            and used < previous[2]
        ):
            yield previous[1]
        previous = point


def utilization(series, start, end):
    rows = []
    for (provider, limit), points in sorted(series.items()):
        seen = [
            pct for at, _, pct, *_ in points if start <= at < end and pct is not None
        ]
        if seen:
            rows.append(
                {
                    "provider": provider,
                    "label": tool_label(provider),
                    "limit": limit,
                    "peak": max(seen),
                    "readings": len(seen),
                }
            )
    return rows


def month_offset(day, step):
    year, month = divmod(day.year * 12 + day.month - 1 + step, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def calendar_report(connection, now, zone, offset):
    today = now.astimezone(zone).date()
    start = month_offset(today.replace(day=1), offset)
    stop = month_offset(start, 1)
    entries = []
    plans = []

    def add(when, kind, name, **extra):
        local = when.astimezone(zone)
        if start <= local.date() < stop:
            entries.append(
                {
                    "date": local.date().isoformat(),
                    "time": local.strftime("%H:%M %Z"),
                    "kind": kind,
                    "name": name,
                    **extra,
                }
            )

    for term in effective_terms(connection):
        anchor = date.fromisoformat(term["start_date"])
        last = date.fromisoformat(term["end_date"]) if term["end_date"] else date.max
        if last < start or anchor >= stop:
            continue
        months = (start.year - anchor.year) * 12 + start.month - anchor.month
        step = {"monthly": 1, "quarterly": 3, "annual": 12}[term["cadence"]]
        plans.append(
            {
                "name": term["name"],
                "from": max(start, anchor).day,
                "through": min(stop - timedelta(days=1), last).day,
            }
        )
        if months % step == 0:
            day = month_offset(anchor, months)
            if day <= last:
                entries.append(
                    {
                        "date": day.isoformat(),
                        "kind": "renewal" if months else "starts",
                        "name": term["name"],
                        "amount": term["amount_usd"],
                    }
                )
    seen = set()
    for (provider, limit), points in observations(connection, now).items():
        name = f"{tool_label(provider)} · {limit}"
        for reset in confirmed_resets(points):
            add(reset, "pastReset", name)
        for at, reset, pct, *_ in points:
            if pct == 100 and (provider, limit, reset) not in seen:
                add(
                    at,
                    "out",
                    name,
                    until=reset.astimezone(zone).strftime("%b %d, %H:%M"),
                )
                seen.add((provider, limit, reset))
    for item in windows(connection, now).values():
        name = f"{tool_label(item['provider'])} · {item['limit']}"
        if item["reset"] and parse_utc(item["reset"]) > now:
            add(parse_utc(item["reset"]), "reset", name, stale=not item["fresh"])
        if item["exhaustion"]:
            add(parse_utc(item["exhaustion"]), "estimate", name)
    return {
        "month": start.isoformat(),
        "today": today.isoformat(),
        "plans": plans,
        "entries": sorted(
            entries, key=lambda e: (e["date"], e.get("time", ""), e["name"])
        ),
    }
