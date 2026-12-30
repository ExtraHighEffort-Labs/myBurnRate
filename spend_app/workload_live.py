"""Measure tracked work without storing requests, session identifiers or a second usage log."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta
from itertools import islice
from math import log1p
from statistics import median

from spend_app.hud_data import _burn_tools, _lane_takes
from spend_app.timeutil import iso_utc, parse_utc
from spend_app.workload_history import (
    ACTIVE_SECONDS,
    Counts,
    annotations,
    history,
    opaque,
)
from spend_app.workload_learning import mix_rate
from spend_app.workload_limits import observations


def _meter_trace(connection, start, now):
    """Catch a change and recovery between apparently compatible endpoints."""
    traces = []
    for (provider, limit), points in observations(connection, now, since=start).items():
        last_at, reset, first, _, source = points[0]
        broken = first is None or last_at - start > timedelta(hours=2)
        previous = first
        for at, deadline, value, _, origin in points[1:]:
            if (
                broken
                or value is None
                or origin != source
                or deadline != reset
                or value < previous
                or (at == last_at and value != previous)
                or at - last_at > timedelta(hours=2)
            ):
                broken = True
                break
            previous = value
            last_at = at
        traces.append(
            {
                "provider": provider,
                "limit": limit,
                "broken": broken,
                "series": opaque(provider, limit, source),
                "first": first,
                "reset": iso_utc(reset) if reset else None,
            }
        )
    return traces


def activity(connection, pricing, start, now, *, generation=None):
    """Only bounded per-model counters leave the owner endpoint. Filter by plan on the desktop."""
    if start > now or now - start > timedelta(days=7):
        return None
    groups = defaultdict(Counts)
    bins = defaultdict(set)
    missing = set()
    for (stamp, tool, model, _, sid, _), count in history(
        connection, pricing, start, now, "all", generation=generation, forecast_only=True
    ):
        key = tool, model
        groups[key].merge(count)
        if sid:
            bins[key].add((stamp, sid))
        if not sid or count.available > now.timestamp():
            missing.add(key)
    if len(groups) > 500:
        return None
    # Request an exact trailing slice. A run can start between clock-aligned
    # bins, so its most recent five minutes can straddle two of them.
    recent = Counter()
    if now - start >= timedelta(minutes=5):
        for (_, tool, model, _, _, _), count in history(
            connection,
            pricing,
            now - timedelta(minutes=5),
            now,
            "all",
            generation=generation,
            forecast_only=True,
        ):
            recent[tool, model] += count.tokens
    meta = annotations(connection, {sid for rows in bins.values() for _, sid in rows})
    items = []
    for key, c in groups.items():
        occupied = bins[key]
        sessions = {sid for _, sid in occupied}
        concurrent = Counter(stamp for stamp, _ in occupied)
        child = {sid for sid in sessions if meta.get(sid, ("",))[0]}
        partial = c.partial or key in missing
        info = c.public()
        items.append(
            {
                "provider": key[0],
                "model": key[1],
                "tokens": info["tokens"],
                "events": c.events,
                "recentTokens": recent[key],
                "input": c.fresh,
                "output": c.output,
                "cached": c.cached,
                "writes": c.writes,
                "reasoning": info["reasoning"]
                if not info["reasoningPartial"] and not c.conflicts
                else None,
                "cachePct": info["cachePct"],
                "partial": bool(partial),
                "sessions": len(sessions),
                "peak": max(concurrent.values(), default=0),
                "intervals": len(concurrent),
                "agentMinutes": len(occupied) * ACTIVE_SECONDS / 60,
                "lastBin": max(concurrent, default=None),
                "children": len(child),
                "childMinutes": sum(sid in child for _, sid in occupied)
                * ACTIVE_SECONDS
                / 60,
            }
        )
    return {
        "from": iso_utc(start),
        "groups": items,
        "meters": _meter_trace(connection, start, now),
    }


def trajectory(bins):
    """First hour of recorded activity, without any identifiers or timestamps."""
    first = min(bins)
    total = Counts()
    path = []
    # The lookup holds the final cumulative value after the session ends.
    # Do not send or save repeated values for the rest of the hour.
    stop = min(first + 3600, max(bins) + ACTIVE_SECONDS)
    for stamp in range(first, stop, ACTIVE_SECONDS):
        if stamp in bins:
            total.merge(bins[stamp])
        inputs = total.fresh + total.cached + total.writes
        path.append(
            [
                total.tokens,
                total.events,
                round(100 * total.cached / inputs) if inputs else None,
            ]
        )
    return path


def templates(samples, at, minutes):
    if minutes > 60:
        return []
    return [
        s[8]["path"]
        for s in samples
        if len(s) > 8 and s[8].get("path") and s[5] <= at and s[0] + minutes * 60 <= at
    ]


def _point(path, minutes):
    index = min(len(path) - 1, int(minutes // 5))
    if index == len(path) - 1 and minutes >= len(path) * 5:
        return path[-1]
    a = path[index - 1] if index else (0, 0, None)
    b = path[index]
    fraction = minutes / 5 - index
    return [a[i] + fraction * (b[i] - a[i]) for i in range(2)] + [
        a[2] if fraction < 0.5 else b[2]
    ]


def live_tokens(band, actual, elapsed, planned, paths, agents=1):
    used = actual["tokens"]
    fallback = project(band, used, elapsed, planned)
    if fallback is None or len(paths) < 8 or planned > 60:
        return fallback, 0
    # Match prefixes on past sessions only. Duration is wall time. Include
    # sessions with no later events so short-lived tasks can end early.
    neighbors = []
    recent = actual.get("recentTokens")
    for path in paths:
        tokens, events, cache = _point(path, elapsed)
        distance = abs(log1p(tokens) - log1p(used / agents))
        distance += 0.5 * abs(log1p(events) - log1p(actual["events"] / agents))
        if cache is not None and actual.get("cachePct") is not None:
            distance += abs(cache - actual["cachePct"]) / 100
        if recent is not None and elapsed > 5:
            last = max(0, tokens - _point(path, elapsed - 5)[0])
            distance += abs(log1p(last) - log1p(recent / agents))
        neighbors.append((distance, max(0, _point(path, planned)[0] - tokens) * agents))
    neighbors.sort(key=lambda v: v[0])
    remaining = sorted(y for _, y in neighbors[: max(10, len(neighbors) // 3)])
    high = remaining[-1] if len(remaining) < 16 else remaining[-2]
    # Quiet starts can dominate the nearest group. Protect the high side
    # with the nearest examples that went on to do more work. Keep early
    # stops in the midpoint and never inspect this run's future activity.
    continued = sorted(islice((y for _, y in neighbors if y > 0), 8))
    if len(continued) == 8:
        high = max(high, continued[-1 if elapsed < 10 else -2])
    if recent is not None:
        # Do not hide a burst already underway behind a quiet historical cohort.
        high = max(high, recent * (planned - elapsed) / 5)
    return [used + remaining[0], used + median(remaining), used + high], len(remaining)


def project(band, used, elapsed, planned):
    """Frozen prior plus observed pace, applied only to the unobserved portion."""
    if used is None or used < 0 or elapsed < 5 or planned <= elapsed or not band:
        return None
    share = elapsed / (elapsed + 5)
    pace = used / elapsed
    left = planned - elapsed
    return [
        used + left * min(band[0] / planned, pace),
        used + left * ((1 - share) * band[1] / planned + share * pace),
        used + left * max(band[-1] / planned, pace),
    ]


def _same_meter(row, after, start):
    return bool(
        after
        and after["fresh"]
        and row["fresh"]
        and after["reset"] == row["reset"]
        and after.get("series")
        and row.get("series") == after["series"]
        and parse_utc(after["at"]) > max(start, parse_utc(row["at"]))
        and after["left"] <= row["left"]
    )


def observe(pending, report):
    """Progress is advisory. Never overwrite the original or auto-confirm attribution."""
    config = pending["config"]
    start = parse_utc(pending["start"])
    now = parse_utc(report["generatedAt"])
    elapsed = (now - start).total_seconds() / 60
    planned = config["minutes"]
    out = {
        "elapsed": round(elapsed, 2),
        "planned": planned,
        "at": report["generatedAt"],
        "forecast": pending.get("range"),
        "projected": None,
        "actual": None,
        "windows": [],
        "warning": False,
        "reason": None,
    }
    if report.get("scope") != "all-computers" or report.get("hubCached"):
        out["reason"] = "Reconnect to check all computers."
        return out
    data = report.get("activity")
    if elapsed < 0 or not data or parse_utc(data["from"]) != start:
        out["reason"] = (
            "Run history unavailable. Check the connection or discard an expired run."
        )
        return out
    pair = config["provider"], config["model"]
    rows = data["groups"]
    actual = next((r for r in rows if (r["provider"], r["model"]) == pair), None)
    out["actual"] = actual
    if not actual:
        out["reason"] = "Waiting for matching usage."
    elif actual["partial"]:
        out["reason"] = "Incomplete usage or missing session IDs. Learning is paused."
    elif actual["peak"] > config["agents"]:
        out["reason"] = "More active sessions than planned. Check overlapping work."
    elif actual["tokens"] is None or actual["tokens"] <= 0:
        out["reason"] = "No positive token measurement yet."
    else:
        out["idle"] = now.timestamp() - actual["lastBin"] > 900
        if not out["idle"]:
            out["projected"], out["neighbors"] = live_tokens(
                pending.get("range"),
                actual,
                elapsed,
                planned,
                pending.get("paths", []),
                pending.get("effectiveAgents", config["agents"]),
            )
        out["perMinute"] = actual["tokens"] / elapsed if elapsed > 0 else None
        out["requestsPerMinute"] = actual["events"] / elapsed if elapsed > 0 else None
        if pending.get("range"):
            predicted = out["projected"]
            out["warning"] = (
                max(actual["tokens"], predicted[1] if predicted else 0)
                > pending["range"][2]
            )
    for before in pending["windows"]:
        key = before["limit"]
        provider = before.get("provider", config["provider"])
        after = next(
            (
                w
                for w in report["windows"]
                if w["limit"] == key and w["provider"] == provider
            ),
            None,
        )
        other = any(
            (r["provider"], r["model"]) != pair
            and r["provider"] in (_burn_tools(provider) or (provider,))
            and _lane_takes(provider, key)(r["model"])
            for r in rows
        )
        trace = next(
            (
                m
                for m in data.get("meters", [])
                if m["provider"] == provider and m["limit"] == key
            ),
            None,
        )
        broken = bool(
            (not trace and _same_meter(before, after, start))
            or (
                trace
                and (
                    trace["broken"]
                    or trace["series"] != before.get("series")
                    or trace["reset"] != before["reset"]
                    or trace["first"] + 1e-9 < 100 - before["left"]
                )
            )
        )
        w = {
            "limit": key,
            "other": other,
            "broken": broken,
            "reported": None,
            "projected": None,
            "after": None,
            "risk": "unknown",
            "exhaustion": None,
        }
        out["windows"].append(w)
        # Even if a corrected reading or reset breaks attribution, the
        # latest fresh reading can still identify an empty allowance.
        if after and after["fresh"] and after["left"] == 0:
            w["risk"] = "exhausted"
            out["warning"] = True
        if broken or not _same_meter(before, after, start):
            continue
        delta = before["left"] - after["left"]
        w.update(reported=delta, left=after["left"], at=after["at"])
        if w["risk"] == "exhausted":
            continue
        age = (now - parse_utc(after["at"])).total_seconds() / 60
        before_age = (start - parse_utc(before["at"])).total_seconds() / 60
        observed = elapsed - age
        reset = parse_utc(after["reset"])
        if (
            other
            or out["reason"]
            or out.get("idle")
            or delta <= 0
            or observed < 5
            or elapsed >= planned
            or max(age, before_age) > elapsed * 0.1
            or reset <= start + timedelta(minutes=planned)
        ):
            continue
        revised = project(before["range"], delta, observed, planned)
        if not revised:
            continue
        fit = before.get("mix", {}).get("fit")
        # A validated conversion can refine a measured pace once the mix is
        # visible. It can never create a reading or remove a shortage warning.
        if (
            fit
            and actual["agentMinutes"]
            and (len(fit["scale"]) != 5 or actual["reasoning"] is not None)
        ):
            minutes = min(actual["agentMinutes"], elapsed * actual["peak"])
            parts = [
                actual["input"],
                actual["cached"],
                actual["writes"],
                actual["output"] - (actual["reasoning"] or 0),
                actual["reasoning"],
            ]
            rate = mix_rate(
                fit, [v * 60 / minutes if v is not None else None for v in parts]
            )
            via_mix = delta + rate * minutes / elapsed * (planned - observed) / 60
            w["mixEstimate"] = via_mix
            revised = [
                min(revised[0], via_mix),
                (revised[1] + via_mix) / 2,
                max(revised[2], via_mix),
            ]
        w["projected"] = revised
        w["after"] = [max(0, before["left"] - v) for v in (revised[2], revised[0])]
        if revised[2] >= before["left"]:
            w["risk"] = "high" if revised[1] >= before["left"] else "possible"
            out["warning"] = True
            rate = (revised[1] - delta) / (planned - observed)
            if rate > 0 and w["risk"] == "high":
                w["exhaustion"] = iso_utc(
                    parse_utc(after["at"]) + timedelta(minutes=after["left"] / rate)
                )
        elif before.get("risk") == "lower":
            w["risk"] = "lower"
    return out


def token_outcome(live):
    actual = live.get("actual")
    if not actual or live["reason"]:
        return None
    band = live["forecast"]
    comparable = abs(live["elapsed"] - live["planned"]) <= 0.1 * live["planned"]
    # Explicit allowlist. Never put a server response or raw session identifiers into preferences.
    return {
        **{
            k: actual[k]
            for k in (
                "tokens",
                "input",
                "cached",
                "writes",
                "output",
                "reasoning",
                "events",
                "cachePct",
                "agentMinutes",
                "sessions",
                "peak",
                "children",
                "childMinutes",
            )
        },
        "forecast": band,
        "inside": band[0] <= actual["tokens"] <= band[2]
        if band and comparable
        else None,
        "errorPct": abs(band[1] - actual["tokens"]) * 100 / actual["tokens"]
        if band and comparable
        else None,
    }
