"""Deterministic workload scenarios. No provider calls, prompts or model-specific multipliers."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import timedelta
from statistics import geometric_mean, median

from spend_app import aggregate
from spend_app.hud_data import _burn_tools, _lane_takes
from spend_app.timeutil import parse_utc
from spend_app.workload_history import (
    ACTIVE_SECONDS,
    EFFORTS,
    KINDS,
    annotations,
    opaque,
    tool_label,
)
from spend_app.workload_limits import intervals

MIN_SAMPLES = 3
MAX_SAMPLES = 60
MIN_FIT_CHECKS = 5
MIN_FIT_COVERAGE = 0.8
RECENT_SECONDS = 6 * 3600


def scenario(values):
    """Small, provider-independent input contract a future Swarm launcher can also use."""
    if not isinstance(values, dict):
        raise TypeError("Choose a workload.")
    provider, model = values.get("provider"), values.get("model")
    minutes, agents = values.get("minutes"), values.get("agents")
    effort, kind = values.get("effort"), values.get("kind")
    if not all(isinstance(s, str) and 0 < len(s) <= 240 for s in (provider, model)):
        raise ValueError("Choose a provider and model.")
    if (
        type(minutes) is not int
        or not 1 <= minutes <= 10080
        or type(agents) is not int
        or not 1 <= agents <= 128
    ):
        raise ValueError("Choose 1–128 agents and 1–10,080 minutes.")
    if kind not in KINDS or effort not in ("any", *EFFORTS):
        raise ValueError("Choose a workload and effort.")
    return {
        "provider": provider,
        "model": model,
        "minutes": minutes,
        "agents": agents,
        "effort": effort,
        "kind": kind,
    }


def _range(values):
    """Conservative order statistics for the next observation, bounded by observed rates."""
    ordered = sorted(values)
    if len(ordered) < MIN_SAMPLES:
        return None
    tail = max(0, math.floor((len(ordered) + 1) * 0.08) - 1)
    return [ordered[tail], median(ordered), ordered[-1 - tail]]


def _recent_rates(samples, at, units):
    recent = [
        s
        for s in samples
        if len(s) >= 6 and s[5] <= at and 0 <= at - s[1] < RECENT_SECONDS and s[2] > 0
    ]
    # Do not extrapolate a burst of short tasks to a longer session. Compare
    # duration per agent here. Only quota windows pool parallel agent time.
    if not units or not any(s[4] >= units for s in recent):
        return []
    return [s[2] for s in recent]


def historical_band(samples, units, *, quota=False, at=None):
    """Choose a center without changing the empirical endpoints of the range."""
    center = None
    if quota and units and len(samples) > 8 and all(len(s) >= 5 for s in samples):
        samples = sorted(samples, key=lambda r: (abs(r[4] - units), -r[1]))[
            : max(8, len(samples) // 3)
        ]
        # A meter tick is coarse. Compare actual changes across similar agent
        # times, falling back to proportional rates for extrapolation.
        typical = median(s[4] for s in samples)
        if units / 2 <= typical <= units * 2:
            center = median(s[2] * s[4] for s in samples) / units
    elif not quota and at is not None:
        recent = _recent_rates(samples, at, units)
        if len(recent) >= MIN_SAMPLES:
            # Keep outliers in the interval. A single spike or unusually quiet
            # task should not dominate the point estimate for an entire group.
            middle = sorted(recent)[1:-1]
            center = middle[0] if middle[0] == middle[-1] else geometric_mean(middle)
    band = _range([s[2] for s in samples])
    if band and center is not None:
        band[1] = min(band[2], max(band[0], center))
    return band, len(samples)


def validate(samples, *, quota=False, classified=False):
    """Rolling-origin holdouts. A concurrent session must finish before the test session starts."""
    errors, points, hits = [], [], 0
    for i, sample in enumerate(samples):
        start, _, actual = sample[:3]
        prior = [
            s for s in samples[:i] if s[1] <= start and (len(s) < 6 or s[5] <= start)
        ]
        if classified and quota:
            # Several meter changes from one long task are not independent labeled workloads.
            prior = [s for s in prior if s[6] != sample[6]]
            if len({s[6] for s in prior}) < MIN_SAMPLES:
                continue
        band, _ = historical_band(
            prior, sample[4] if len(sample) >= 5 else None, quota=quota, at=start
        )
        if band and actual > 0:
            hits += band[0] <= actual <= band[2]
            errors.append(abs(actual - band[1]) / actual * 100)
            if quota and len(sample) >= 5:
                points.append(abs(actual - band[1]) * sample[4] * ACTIVE_SECONDS / 3600)
    return {
        "tested": len(errors),
        "inside": hits,
        "medianErrorPct": median(errors) if errors else None,
        **({"medianErrorPoints": median(points) if points else None} if quota else {}),
    }


def _applies(window, config):
    provider = window["provider"]
    return config["provider"] in (_burn_tools(provider) or (provider,)) and _lane_takes(
        provider, window["limit"]
    )(config["model"])


def profile(connection, rows, lanes, series, now, *, arrivals=None):
    """Session throughput and independent quota observations per active agent-hour."""
    sessions, occupied = defaultdict(dict), defaultdict(lambda: defaultdict(dict))
    cutoff = (now - timedelta(days=28)).timestamp()
    choices = {}
    for (stamp, tool, model, _project, sid, _computer), count in rows:
        item = choices.get((tool, model))
        if item is None:
            item = choices[tool, model] = {
                "provider": tool,
                "name": tool_label(tool),
                "model": model,
                "modelName": aggregate.display_model(model),
                "samples": [],
                "rates": {},
                "events": 0,
            }
        item["events"] += count.events
        slot = occupied[tool][stamp]
        bad, seen = slot.get((model, sid), (False, 0))
        slot[model, sid] = (bad or bool(count.partial), max(seen, count.available))
        if sid:
            group = sessions[tool, model, sid]
            tokens, partial, seen = group.get(stamp, (0, False, 0))
            group[stamp] = (
                tokens + count.tokens,
                partial or bool(count.partial),
                max(seen, count.available),
            )
    meta = annotations(connection, {sid for _, _, sid in sessions}, include_kind=True)
    for (tool, model, sid), bins in sessions.items():
        end = max(bins) + ACTIVE_SECONDS
        if (
            len(bins) < 2
            or end > now.timestamp() - 900
            or any(bad for _, bad, _ in bins.values())
        ):
            continue
        tokens = sum(n for n, _, _ in bins.values())
        available = max(end + 900, max(t for _, _, t in bins.values()))
        if available > now.timestamp():
            continue
        if tokens:
            rate = tokens * 3600 / (len(bins) * ACTIVE_SECONDS)
            _, effort, kind = meta.get(sid, ("", "", ""))
            # Keep the original six numeric/effort fields readable by older desktops.
            # Only a scoped session hash and explicit role are needed to apply local corrections.
            choices[tool, model]["samples"].append(
                [min(bins), end, rate, effort, len(bins), available, sid, kind]
            )
    for (provider, limit), points in series.items():
        lane = lanes.get((provider, limit))
        tools = [
            tool for tool in _burn_tools(provider) or (provider,) if tool in occupied
        ]
        if not lane or not lane.get("series") or not tools:
            continue
        takes = _lane_takes(provider, limit)
        # A different source breaks the observation chain even if both meters round to the same value.
        eligible, polled = [], {}
        sources = {}
        for point in points:
            at, _, _, _, source = point
            if source not in sources:
                sources[source] = opaque(provider, limit, source) == lane["series"]
            if not sources[source]:
                eligible.append((at, None, None, *point[3:]))
                continue
            eligible.append(point)
            if arrivals and point[2] is not None:
                polled[at] = arrivals[provider, limit, source, at]
        rates = defaultdict(list)
        for a, b, delta in intervals(eligible, minimum=900):
            if a.timestamp() < cutoff:
                continue
            first = math.ceil(a.timestamp() / ACTIVE_SECONDS) * ACTIVE_SECONDS
            last = int(b.timestamp()) // ACTIVE_SECONDS * ACTIVE_SECONDS
            active = [
                (tool, model, sid, bad, seen)
                for tool in tools
                for stamp in range(first, last, ACTIVE_SECONDS)
                for (model, sid), (bad, seen) in occupied[tool].get(stamp, {}).items()
                if takes(model)
            ]
            if len(active) < 2 or any(
                not sid or bad or seen > now.timestamp()
                for _, _, sid, bad, seen in active
            ):
                continue
            models = {(tool, model) for tool, model, *_ in active}
            if len(models) == 1:
                ids = {row[2] for row in active}
                sid = ids.pop() if len(ids) == 1 else ""
                rates[models.pop()].append(
                    [
                        a.timestamp(),
                        b.timestamp(),
                        delta * 3600 / (len(active) * ACTIVE_SECONDS),
                        "",
                        len(active),
                        max(
                            b.timestamp(),
                            polled.get(a, a).timestamp(),
                            polled.get(b, b).timestamp(),
                            max(row[4] for row in active),
                        ),
                        sid,
                        meta.get(sid, ("", "", ""))[2],
                    ]
                )
        for pair, history in rates.items():
            choices[pair]["rates"][limit] = history[-MAX_SAMPLES:]
    for item in choices.values():
        item["samples"] = sorted(item["samples"], key=lambda row: row[1])[-MAX_SAMPLES:]
    return {
        "choices": sorted(choices.values(), key=lambda x: -x["events"])[:200],
        "limited": len(choices) > 200,
        "windows": list(lanes.values()),
    }


def match(record, config):
    return all(
        record.get(k) == config[k]
        for k in ("provider", "model", "effort", "kind", "agents")
    )


def _scale(rates, hours):
    band = _range(rates)
    return [n * hours for n in band] if band else None


def _cohort(samples, kind, labels):
    """Only explicit task evidence can narrow the pool. Single-session meters only."""
    matching = [
        s for s in samples if len(s) >= 8 and s[6] and labels.get(s[6], s[7]) == kind
    ]
    distinct = len({s[6] for s in matching})
    if distinct >= MIN_SAMPLES:
        return matching, distinct
    return samples, distinct


def estimate(report, config, completed=(), *, labels=None):
    """Estimate every limiting window separately. Never add parallel quota windows together."""
    config = scenario(config)
    item = next(
        (
            c
            for c in report["choices"]
            if c["provider"] == config["provider"] and c["model"] == config["model"]
        ),
        None,
    )
    if item is None:
        raise ValueError("No history for this model.")
    agents, minutes = config["agents"], config["minutes"]
    hours = agents * minutes / 60
    labels = labels or {}
    samples, kind_count = _cohort(item["samples"], config["kind"], labels)
    specific = [s for s in samples if s[3] == config["effort"]]
    use_effort = len(specific) >= MIN_SAMPLES and config["effort"] != "any"
    if use_effort:
        samples = specific
    results, suggestions = [], []
    now = parse_utc(report["generatedAt"])
    per_agent = minutes * 60 / ACTIVE_SECONDS
    token_band, _ = historical_band(samples, per_agent, at=now.timestamp())
    tokens = [v * hours for v in token_band] if token_band else None
    for lane in report["windows"]:
        if not _applies(lane, config):
            continue
        key = lane["limit"]
        # The desktop tracks one run at a time. A repeated outcome must not
        # count toward either the training threshold or validation confidence.
        by_end = {}
        for record in completed:
            end = parse_utc(record.get("end"))
            if (
                end
                and now - timedelta(days=28) <= end <= now
                and match(record, config)
                and key in record["rates"]
                and lane.get("series")
                and record.get("series", {}).get(key) == lane["series"]
            ):
                by_end.setdefault(end, record)
        known = list(by_end.values())
        history, kind_intervals = _cohort(
            item["rates"].get(key, []), config["kind"], labels
        )
        tuned = len(known) >= MIN_SAMPLES
        if tuned:
            band = _scale([r["rates"][key] for r in known], hours)
            count = len(known)
        else:
            rates, count = historical_band(
                history, hours * 3600 / ACTIVE_SECONDS, quota=True
            )
            band = [v * hours for v in rates] if rates else None
        reset = parse_utc(lane["reset"])
        spans = bool(reset and (reset - now).total_seconds() <= minutes * 60)
        left = lane["left"]
        risk, remaining = "unknown", None
        fresh = (
            lane["fresh"]
            and report["scope"] == "all-computers"
            and not report.get("hubCached")
        )
        if fresh and left is not None:
            if left <= 0:
                risk = "exhausted"
            elif band and not spans:
                remaining = [max(0, left - band[2]), max(0, left - band[0])]
                risk = (
                    "high"
                    if band[1] >= left
                    else "possible"
                    if band[2] >= left
                    else "lower"
                )
                if band[2] > 0:
                    suggestions.append(left * 0.9 / band[2])
        # Early pooled predictions can train the personalized rate, but cannot validate that rate.
        scored = [
            v
            for r in known
            for v in r["actuals"]
            if v["limit"] == key and v.get("calibrated") and v["inside"] is not None
        ]
        hits = sum(v["inside"] for v in scored)
        checked = (
            validate(history, quota=True, classified=kind_intervals >= MIN_SAMPLES)
            if not tuned
            else {
                "tested": len(scored),
                "inside": hits,
                "medianErrorPoints": median(
                    abs(v["actual"] - v["forecast"][1]) for v in scored
                )
                if scored
                else None,
            }
        )
        # A range can fit on paper while repeatedly missing actual workload demand.
        # Preserve the numbers and any shortage warning, but withhold a favorable verdict.
        limited = risk == "lower" and (
            checked["tested"] < MIN_FIT_CHECKS
            or checked["inside"] < MIN_FIT_COVERAGE * checked["tested"]
        )
        if limited:
            risk = "unknown"
        reliable = (
            tuned
            and len(known) >= 6
            and band
            and band[2] <= 2 * band[0]
            and len(scored) >= 3
            and hits / len(scored) >= 2 / 3
        )
        results.append(
            {
                **lane,
                "risk": risk,
                "fitLimited": limited,
                "range": band,
                "after": remaining,
                "spansReset": spans,
                "samples": count,
                "matched": len(known),
                "kindMatched": not tuned and kind_intervals >= MIN_SAMPLES,
                "tuned": tuned,
                "confidence": "unavailable"
                if not band or risk == "unknown"
                else "moderate"
                if reliable
                else "low",
                "backtest": checked,
            }
        )
    states = {r["risk"] for r in results}
    risk = next(
        (
            s
            for s in ("exhausted", "high", "possible", "unknown", "lower")
            if s in states
        ),
        "unknown",
    )
    suggestion = None
    if (
        suggestions
        and "unknown" not in states
        and "exhausted" not in states
        and min(suggestions) < 1
    ):
        factor = min(suggestions)
        suggestion = {"agents": int(agents * factor), "minutes": int(minutes * factor)}
    return {
        "config": config,
        "range": tokens,
        "samples": len(samples),
        "recentSamples": len(_recent_rates(samples, now.timestamp(), per_agent)),
        "effortMatched": use_effort,
        "kindMatches": kind_count,
        "kindMatched": kind_count >= MIN_SAMPLES,
        "backtest": validate(samples),
        "windows": results,
        "risk": risk,
        "suggestion": suggestion,
    }


def finish(pending, report):
    """Only confirm runs the user identifies as isolated. Compare with the original frozen forecast."""
    now, start = parse_utc(report["generatedAt"]), parse_utc(pending["start"])
    elapsed = (now - start).total_seconds() / 60
    if not 5 <= elapsed <= 10080:
        raise ValueError("A confirmed run needs 5 minutes to 7 days between readings.")
    config = pending["config"]
    rates, actuals, series = {}, [], {}
    for before in pending["windows"]:
        after = next(
            (
                w
                for w in report["windows"]
                if _applies(w, config) and w["limit"] == before["limit"]
            ),
            None,
        )
        if (
            not after
            or not after["fresh"]
            or not before["fresh"]
            or after["reset"] != before["reset"]
            or before.get("series") != after.get("series")
        ):
            continue
        if parse_utc(after["at"]) <= start or parse_utc(after["at"]) <= parse_utc(
            before["at"]
        ):
            continue
        delta = before["left"] - after["left"]
        if delta < 0:
            continue
        band = before["range"]
        # A flat rounded reading and an exhausted allowance both censor the true demand.
        close = (
            max(
                (start - parse_utc(before["at"])).total_seconds(),
                (now - parse_utc(after["at"])).total_seconds(),
            )
            <= elapsed * 6
        )
        uncensored = delta > 0 and after["left"] > 0 and close
        if uncensored:
            rates[before["limit"]] = delta * 60 / (config["agents"] * elapsed)
            series[before["limit"]] = before.get("series")
        comparable = (
            uncensored and abs(elapsed - config["minutes"]) <= config["minutes"] * 0.1
        )
        actuals.append(
            {
                "limit": before["limit"],
                "actual": delta,
                "forecast": band,
                "inside": band[0] <= delta <= band[2] if band and comparable else None,
                **({"calibrated": True} if before.get("tuned") else {}),
            }
        )
    if not actuals:
        raise ValueError(
            "No comparable fresh readings. Refresh after the next poll or discard this run."
        )
    return {
        **config,
        "rates": rates,
        "actuals": actuals,
        "series": series,
        "elapsed": round(elapsed, 1),
        "end": report["generatedAt"],
    }
