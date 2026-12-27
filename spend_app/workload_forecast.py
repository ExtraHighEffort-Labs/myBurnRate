"""Deterministic workload scenarios. No provider calls, prompts or model-specific multipliers."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import timedelta
from statistics import median

from spend_app import aggregate
from spend_app.hud_data import _burn_tools, _lane_takes
from spend_app.timeutil import parse_utc
from spend_app.workload_history import (
    ACTIVE_SECONDS,
    EFFORTS,
    annotations,
    opaque,
    tool_label,
)
from spend_app.workload_limits import intervals

KINDS = ("research", "implementation", "debugging", "review", "swarm")
MIN_SAMPLES = 3
MAX_SAMPLES = 60
MIN_FIT_CHECKS = 5
MIN_FIT_COVERAGE = 0.8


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


def historical_band(samples, units, *, quota=False):
    """Quota percentages are often quantized. Prefer comparable amounts of agent time."""
    if quota and units and len(samples) > 8 and all(len(s) >= 5 for s in samples):
        samples = sorted(samples, key=lambda r: (abs(r[4] - units), -r[1]))[
            : max(8, len(samples) // 3)
        ]
    return _range([s[2] for s in samples]), len(samples)


def validate(samples, *, quota=False):
    """Rolling-origin holdouts. A concurrent session must finish before the test session starts."""
    errors, hits = [], 0
    for i, sample in enumerate(samples):
        start, _, actual = sample[:3]
        prior = [
            s for s in samples[:i] if s[1] <= start and (len(s) < 6 or s[5] <= start)
        ]
        band, _ = historical_band(
            prior, sample[4] if len(sample) >= 5 else None, quota=quota
        )
        if band and actual > 0:
            hits += band[0] <= actual <= band[2]
            errors.append(abs(actual - band[1]) / actual * 100)
    return {
        "tested": len(errors),
        "inside": hits,
        "medianErrorPct": median(errors) if errors else None,
    }


def _applies(window, config):
    provider = window["provider"]
    return config["provider"] in (_burn_tools(provider) or (provider,)) and _lane_takes(
        provider, window["limit"]
    )(config["model"])


def profile(connection, rows, lanes, series, now):
    """Session throughput and independent quota observations per active agent-hour."""
    sessions, occupied = defaultdict(dict), defaultdict(lambda: defaultdict(dict))
    choices = {}
    for (stamp, tool, model, _project, sid, _computer), count in rows:
        item = choices.setdefault(
            (tool, model),
            {
                "provider": tool,
                "name": tool_label(tool),
                "model": model,
                "modelName": aggregate.display_model(model),
                "samples": [],
                "rates": {},
                "events": 0,
            },
        )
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
    meta = annotations(connection, {sid for _, _, sid in sessions})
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
            choices[tool, model]["samples"].append(
                [min(bins), end, rate, meta.get(sid, ("", ""))[1], len(bins), available]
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
        eligible = (
            p
            if opaque(provider, limit, p[-1]) == lane["series"]
            else (p[0], None, None, *p[3:])
            for p in points
        )
        rates = defaultdict(list)
        for a, b, delta in intervals(eligible, minimum=900):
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
                rates[models.pop()].append(
                    [
                        a.timestamp(),
                        b.timestamp(),
                        delta * 3600 / (len(active) * ACTIVE_SECONDS),
                        "",
                        len(active),
                        max(b.timestamp(), max(row[4] for row in active)),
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


def estimate(report, config, completed=()):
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
    samples = item["samples"]
    specific = [s for s in samples if s[3] == config["effort"]]
    use_effort = len(specific) >= MIN_SAMPLES and config["effort"] != "any"
    if use_effort:
        samples = specific
    tokens = _scale([row[2] for row in samples], hours)
    results, suggestions = [], []
    now = parse_utc(report["generatedAt"])
    for lane in report["windows"]:
        if not _applies(lane, config):
            continue
        key = lane["limit"]
        known = [
            r
            for r in completed
            if match(r, config)
            and key in r["rates"]
            and now - timedelta(days=28) <= parse_utc(r["end"]) <= now
            and r.get("series", {}).get(key) == lane.get("series")
        ]
        history = item["rates"].get(key, [])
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
        scored = [
            v["inside"]
            for r in known
            for v in r["actuals"]
            if v["limit"] == key and v["inside"] is not None
        ]
        checked = (
            validate(history, quota=True)
            if not tuned
            else {"tested": len(scored), "inside": sum(scored)}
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
            and sum(scored) / len(scored) >= 2 / 3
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
        "effortMatched": use_effort,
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
