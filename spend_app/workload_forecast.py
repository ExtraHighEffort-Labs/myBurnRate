"""Deterministic workload scenarios. No provider calls, prompts or model-specific multipliers."""

from __future__ import annotations

import marshal
import math
from collections import defaultdict
from datetime import timedelta
from functools import lru_cache
from itertools import chain, pairwise
from statistics import geometric_mean, median

from spend_app import aggregate, workload_learning
from spend_app.hud_data import _burn_tools, _lane_takes
from spend_app.timeutil import parse_utc
from spend_app.workload_history import (
    ACTIVE_SECONDS,
    EFFORTS,
    KINDS,
    Counts,
    annotations,
    opaque,
    tool_label,
)
from spend_app.workload_limits import intervals
from spend_app.workload_live import observe, token_outcome, trajectory

MIN_SAMPLES = workload_learning.MIN_SAMPLES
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
    context = values.get("context", "auto")
    layout = values.get("layout", "independent")
    duty = values.get("workerPct", 100)
    if context not in ("auto", "fresh", "continuing") or layout not in (
        "independent",
        "coordinated",
    ):
        raise ValueError("Choose a starting context and agent layout.")
    if (
        type(duty) is not int
        or not 1 <= duty <= 100
        or (layout == "independent" and duty != 100)
    ):
        raise ValueError("Choose 1–100% active time per coordinated worker.")
    return {
        "provider": provider,
        "model": model,
        "minutes": minutes,
        "agents": agents,
        "effort": effort,
        "kind": kind,
        **({"context": context} if context != "auto" else {}),
        **({"layout": layout, "workerPct": duty} if layout == "coordinated" else {}),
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


def _meter_curve(samples):
    size = max(8, len(samples) // 3)
    knots = sorted({s[4] for s in samples})
    # Include cohort boundaries. A short run that consumed more than a
    # longer one is uncertainty, not a reason to narrow either interval.
    boundaries = [(a + b) / 2 for a, b in pairwise(knots)]
    # Break distance ties by latest end time once, preserving input order on ties.
    latest = sorted(samples, key=lambda s: s[1], reverse=True)
    points = []
    for i, units in enumerate(sorted(knots + boundaries)):
        nearest = sorted(latest, key=lambda s: abs(s[4] - units))[:size]
        low, mid, high = _range([s[2] for s in nearest])
        # Odd points get their center by interpolation below.
        if i % 2 == 0 and units / 2 <= median(s[4] for s in nearest) <= units * 2:
            mid = min(high, max(low, median(s[2] * s[4] for s in nearest) / units))
        points.append((units, [v * units for v in (low, mid, high)]))
    # Only observed exposures vote on the center. A boundary is useful for
    # the safety envelope, but it is not an additional observation. Pool
    # decreasing blocks by median to minimize absolute error on coarse meters.
    blocks = []
    for _, band in points[::2]:
        blocks.append([band[1]])
        while len(blocks) >= 2 and median(blocks[-2]) > median(blocks[-1]):
            tail = blocks.pop()
            blocks[-1].extend(tail)
    centers = [value for block in blocks for value in [median(block)] * len(block)]
    for i, value in enumerate(centers):
        points[2 * i][1][1] = value
        if i:
            x, y = knots[i - 1], knots[i]
            left = centers[i - 1]
            points[2 * i - 1][1][1] = workload_learning.interpolate(
                [(x, [left]), (y, [value])], (x + y) / 2
            )[0]
    floor = math.inf
    for _, amount in reversed(points):
        floor = min(floor, amount[0])
        amount[0] = floor
    ceiling = 0
    for _, amount in points:
        ceiling = max(ceiling, amount[2])
        amount[2] = ceiling
        amount[1] = min(ceiling, max(amount[0], amount[1]))
    return points


def _can_fit_meter(samples):
    return len(samples) > 8 and all(len(s) >= 5 and s[4] > 0 for s in samples)


def historical_band(samples, units, *, quota=False, at=None, curve=None):
    """Choose rates on a common demand curve for every plan using this history."""
    if quota and units and _can_fit_meter(samples):
        curve = curve or _meter_curve(samples)
        totals = workload_learning.interpolate(curve, units)
        # Outside measured agent time, resume the rate of the nearest pool.
        # Do not extrapolate a single rounded change over an entire day.
        if units > curve[-1][0] or units < curve[0][0]:
            nearest = sorted(samples, key=lambda r: (abs(r[4] - units), -r[1]))[
                : max(8, len(samples) // 3)
            ]
            rate = median(s[2] for s in nearest)
            if units > curve[-1][0]:
                center = max(curve[-1][1][1], rate * units)
            else:
                center = min(curve[0][1][1], rate * units)
            totals[1] = min(totals[-1], max(totals[0], center))
        return [v / units for v in totals], max(8, len(samples) // 3)
    center = None
    if not quota and at is not None:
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
    folds = workload_learning.holdouts(
        samples, historical_band, quota=quota, classified=classified
    )
    return _validation(folds, quota)


def _validation(folds, quota):
    errors, points, hits = [], [], 0
    for sample, _, band in folds:
        actual = sample[2]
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


def _train(samples, quota=False, classified=False, tuned=False):
    mix = workload_learning.meter_fit(samples, classified=classified) if quota else None
    if tuned:
        return None, None, mix, None
    folds = workload_learning.holdouts(
        samples, historical_band, quota=quota, classified=classified
    )
    # Build each rolling band once. Keep oversized inputs streaming.
    if len(samples) <= MAX_SAMPLES:
        folds = list(folds)
        checked = _validation(folds, quota)
    else:
        checked = validate(samples, quota=quota, classified=classified)
    curve = _meter_curve(samples) if quota and _can_fit_meter(samples) else None
    return workload_learning.fit(samples, folds, quota=quota), checked, mix, curve


@lru_cache(maxsize=8)
def _cached_training(evidence, quota, classified, tuned):
    # Both byte strings are produced here in memory from checked primitives.
    # Never unmarshal files, network data or bytes supplied by a caller.
    samples = [
        [start, end, rate, None, units, available, group, None, {"mix": mix}]
        for start, end, rate, units, available, group, *mix in marshal.loads(evidence)
    ]
    fit, checked, mix, curve = _train(samples, quota, classified, tuned)
    return marshal.dumps((tuple(fit) if fit else None, checked, mix, curve), 2)


def _training(samples, *, quota=False, classified=False, tuned=False):
    """Key on the exact, ordered inputs *after* local label and effort selection.

    Retain no report, session IDs or annotations. Only equality between sessions
    matters for classified meters. Marshal v2 preserves numeric types and signed
    zero without encoding object identity. The cache holds only immutable bytes.
    """
    if not 9 <= len(samples) <= MAX_SAMPLES:
        return _train(samples, quota, classified, tuned)
    groups, rows = {}, []
    for s in samples:
        mix = workload_learning.details(s).get("mix") if quota else None
        if len(s) < 6 or (
            mix is not None and (not isinstance(mix, (list, tuple)) or len(mix) != 5)
        ):
            return _train(samples, quota, classified, tuned)
        group = groups.setdefault(s[6], len(groups)) if classified else None
        rows.append((s[0], s[1], s[2], s[4], s[5], group, *(mix or ())))
    if not set(map(type, chain.from_iterable(rows))) <= {int, float, type(None)}:
        return _train(samples, quota, classified, tuned)
    snapshot = _cached_training(marshal.dumps(rows, 2), quota, classified, tuned)
    fields, checked, mix, curve = marshal.loads(snapshot)
    trained = workload_learning.Fit(*fields) if fields else None
    return trained, checked, mix, curve


def _applies(window, config):
    provider = window["provider"]
    return config["provider"] in (_burn_tools(provider) or (provider,)) and _lane_takes(
        provider, window["limit"]
    )(config["model"])


def reaches(demand, left):
    """Roundoff at an allowance boundary must not create a favorable verdict."""
    return demand >= left or math.isclose(demand, left, rel_tol=1e-12, abs_tol=1e-12)


def coarse_margin(changes, high, left):
    """Require a full point of room when all measured changes are whole points."""
    return (
        not reaches(left - high, 1)
        and len(changes) >= MIN_SAMPLES
        and all(v > 0 and math.isclose(v, round(v), abs_tol=1e-9) for v in changes)
    )


def _mix(counts, units):
    # Reasoning can be missing, contradictory, or a subset of output.
    # Never add a second copy of it to total output.
    reasoning = (
        counts.reasoning
        if counts.reasoning_known == counts.events and not counts.conflicts
        else None
    )
    return [
        n * 12 / units if n is not None else None
        for n in (
            counts.fresh,
            counts.cached,
            counts.writes,
            counts.output - (reasoning or 0),
            reasoning,
        )
    ]


def _summary(counts):
    total = Counts()
    for count in counts:
        total.merge(count)
    return total


def _session_details(bins, role):
    ordered = [bins[t] for t in sorted(bins)]
    # Token-component regression uses matched meter intervals only. A session
    # needs just its phase statistics and role for the desktop.
    info = {"role": role}
    if len(ordered) >= 2:
        info["opening"] = sum(c.tokens for c in ordered[:3]) * 12 / min(3, len(ordered))
        info["openingCache"] = _summary(ordered[:3]).public()["cachePct"]
    if len(ordered) >= 5:
        info["continued"] = sum(c.tokens for c in ordered[3:]) * 12 / (len(ordered) - 3)
        info["continuedCache"] = _summary(ordered[3:]).public()["cachePct"]
    return info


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
        if (model, sid) not in slot:
            slot[model, sid] = Counts()
        entry = slot[model, sid]
        entry.merge(count)
        entry.available = max(entry.available, count.available)
        if sid:
            sessions[tool, model, sid][stamp] = entry
    meta = annotations(connection, {sid for _, _, sid in sessions}, include_kind=True)
    parents = {v[0] for v in meta.values() if v[0]}
    t = now.timestamp()
    for (tool, model, sid), bins in sessions.items():
        end = max(bins) + ACTIVE_SECONDS
        if (
            len(bins) >= 2
            and end > t - 900
            and all(not c.partial and c.available <= t for c in bins.values())
        ):
            item = choices[tool, model]
            item["activeContexts"] = item.get("activeContexts", 0) + 1
        if len(bins) < 2 or end > t - 900 or any(c.partial for c in bins.values()):
            continue
        tokens = sum(c.tokens for c in bins.values())
        available = max(end + 900, max(c.available for c in bins.values()))
        if available > now.timestamp():
            continue
        if tokens:
            rate = tokens * 3600 / (len(bins) * ACTIVE_SECONDS)
            parent, effort, kind = meta.get(sid, ("", "", ""))
            role = "child" if parent else "parent" if sid in parents else ""
            # Keep the original six numeric/effort fields readable by older desktops.
            # Only a scoped session hash and explicit role are needed to apply local corrections.
            choices[tool, model]["samples"].append(
                [
                    min(bins),
                    end,
                    rate,
                    effort,
                    len(bins),
                    available,
                    sid,
                    kind,
                    {"role": role},
                ]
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
                (tool, model, sid, count, stamp)
                for tool in tools
                for stamp in range(first, last, ACTIVE_SECONDS)
                for (model, sid), count in occupied[tool].get(stamp, {}).items()
                if takes(model)
            ]
            if len(active) < 2 or any(
                not sid or count.partial or count.available > t
                for _, _, sid, count, _ in active
            ):
                continue
            models = {(tool, model) for tool, model, *_ in active}
            if len(models) == 1:
                ids = {row[2] for row in active}
                sid = ids.pop() if len(ids) == 1 else ""
                load = defaultdict(int)
                for entry in active:
                    load[entry[4]] += 1
                info = {
                    "peak": max(load.values()),
                    "mix": _mix(_summary(row[3] for row in active), len(active)),
                }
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
                            max(row[3].available for row in active),
                        ),
                        sid,
                        meta.get(sid, ("", "", ""))[2],
                        info,
                    ]
                )
        for pair, history in rates.items():
            choices[pair]["rates"][limit] = history[-MAX_SAMPLES:]
    selected = sorted(choices.values(), key=lambda x: -x["events"])[:200]
    for item in selected:
        item["samples"] = sorted(item["samples"], key=lambda row: row[1])[-MAX_SAMPLES:]
        for row in item["samples"]:
            bins = sessions[item["provider"], item["model"], row[6]]
            row[8] = _session_details(bins, row[8]["role"])
            row[8]["path"] = trajectory(bins)
    return {
        "choices": selected,
        "limited": len(choices) > 200,
        "windows": list(lanes.values()),
    }


def match(record, config):
    return all(
        record.get(k, default) == config.get(k, default)
        for k, default in (
            ("context", "auto"),
            ("layout", "independent"),
            ("workerPct", 100),
        )
    ) and all(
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


def agent_hours(config, agents=None):
    agents = agents or config["agents"]
    return (
        (1 + (agents - 1) * config.get("workerPct", 100) / 100) * config["minutes"] / 60
    )


def _phase_supported(samples, key):
    # Only use a narrower session phase when it has earned its place
    # against forecasts made from the same history.
    errors = []
    for i, target in enumerate(samples):
        actual = workload_learning.details(target).get(key)
        if not actual:
            continue
        prior = [s for s in samples[:i] if s[1] <= target[0] and s[5] <= target[0]]
        rates = [workload_learning.details(s).get(key) for s in prior]
        band = _range([v for v in rates if v])
        if not band:
            continue
        size = min(3, target[4]) if key == "opening" else target[4] - 3
        base = historical_band(prior, size, at=target[0])[0]
        errors.append((abs(band[1] - actual), abs(base[1] - actual), size, actual))
    return (
        len(errors) >= MIN_FIT_CHECKS
        and sum(x * n for x, _, n, _ in errors) < sum(y * n for _, y, n, _ in errors)
        and median(x / v for x, _, _, v in errors)
        < median(y / v for _, y, _, v in errors)
    )


def _phase(samples, context, units, fallback):
    fields = [workload_learning.details(s) for s in samples]
    key = "continued" if context == "continuing" else "opening"
    rates = _range([f[key] for f in fields if f.get(key)])
    cache = [f[key + "Cache"] for f in fields if f.get(key + "Cache") is not None]
    if not rates:
        return fallback, None, False
    if not _phase_supported(samples, key):
        return fallback, median(cache) if len(cache) >= MIN_SAMPLES else None, False
    if context == "fresh":
        # Opening bins can be partial. Retain the broader history as an
        # equal vote and never narrow the range to the blended midpoint.
        center = (rates[1] + fallback[1]) / 2
        rates = [min(rates[0], center), center, max(rates[2], center)]
    if context == "fresh" and units > 3:
        later = _range([f["continued"] for f in fields if f.get("continued")])
        rest = later if later and _phase_supported(samples, "continued") else fallback
        rates = [
            (a * 3 + b * (units - 3)) / units for a, b in zip(rates, rest, strict=True)
        ]
    return rates, median(cache) if len(cache) >= MIN_SAMPLES else None, True


def _token_plan(item, samples, config, known, now):
    units = config["minutes"] * 60 / ACTIVE_SECONDS
    hours = agent_hours(config)
    band, _ = historical_band(samples, units, at=now)
    trained, checked, _, _ = _training(samples)
    band, model = workload_learning.predict(trained, units, band)
    requested = config.get("context", "auto")
    context = (
        ("continuing" if item.get("activeContexts") == 1 else "pooled")
        if requested == "auto"
        else requested
    )
    cache = None
    phase = False
    if band and context != "pooled":
        band, cache, phase = _phase(samples, context, units, band)
    tokens = [v * hours for v in band] if band else None
    workers = config["agents"] - 1
    roles = False
    if band and workers and config.get("layout") == "coordinated":

        def role_band(role):
            rows = [
                s for s in samples if workload_learning.details(s).get("role") == role
            ]
            base = _range([s[2] for s in rows])
            if base and phase:
                return _phase(rows, context, units, base)[0]
            return base

        parent, child = role_band("parent"), role_band("child")
        roles = bool(parent or child)
        active = workers * config["workerPct"] / 100
        tokens = [
            (a + active * b) * units / 12
            for a, b in zip(parent or band, child or band, strict=True)
        ]
    rates = [r["tokenRate"] for r in known if r.get("tokenRate")]
    if len(rates) >= MIN_SAMPLES:
        tokens = _scale(rates, hours)
    occupancy = []
    if workers and config.get("layout") == "coordinated":
        for run in known:
            actual = run.get("tokens", {})
            if actual.get("children") and run.get("elapsed"):
                occupancy.append(
                    min(100, 100 * actual["childMinutes"] / (workers * run["elapsed"]))
                )
    basis = (
        "tracked"
        if len(rates) >= MIN_SAMPLES
        else "roles"
        if roles
        else "phase"
        if phase
        else model["method"]
    )
    checks = [
        r["tokens"]["inside"]
        for r in known
        if r.get("tokens", {}).get("inside") is not None
    ]
    return tokens, {
        "basis": basis,
        "context": context,
        "phaseMatched": phase,
        "cachePct": cache,
        "activeContexts": item.get("activeContexts", 0),
        "roleMatched": roles,
        "tracked": len(rates),
        "checked": len(checks),
        "inside": sum(checks),
        "agentHours": hours,
        "model": model,
        "observedWorkerPct": max(1, round(median(occupancy)))
        if len(occupancy) >= MIN_SAMPLES
        else None,
    }, checked


def _prior_runs(completed, config, now):
    by_end = {}
    for record in completed:
        end = parse_utc(record.get("end"))
        if (
            end
            and now - timedelta(days=28) <= end <= now
            and match(record, {**config, "agents": record["agents"]})
        ):
            by_end.setdefault(end, record)
    return list(by_end.values())


def training_samples(item, config, labels):
    samples, kind_count = _cohort(item["samples"], config["kind"], labels)
    specific = [s for s in samples if s[3] == config["effort"]]
    use_effort = len(specific) >= MIN_SAMPLES and config["effort"] != "any"
    return specific if use_effort else samples, kind_count, use_effort


def estimate(report, config, completed=(), *, labels=None, _alternatives=True):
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
    hours = agent_hours(config)
    labels = labels or {}
    samples, kind_count, use_effort = training_samples(item, config, labels)
    results, suggestions = [], []
    now = parse_utc(report["generatedAt"])
    per_agent = minutes * 60 / ACTIVE_SECONDS
    runs = _prior_runs(completed, config, now)
    matched = [r for r in runs if r["agents"] == agents]
    tokens, basis, backtest = _token_plan(item, samples, config, matched, now.timestamp())
    for lane in report["windows"]:
        if not _applies(lane, config):
            continue
        key = lane["limit"]
        # The desktop tracks one run at a time. A repeated outcome must not
        # count toward either the training threshold or validation confidence.
        same = defaultdict(list)
        for r in runs:
            if (
                key in r["rates"]
                and lane.get("series")
                and r.get("series", {}).get(key) == lane["series"]
            ):
                same[r["agents"]].append(r)
        known = same[agents]
        history, kind_intervals = _cohort(
            item["rates"].get(key, []), config["kind"], labels
        )
        tuned = len(known) >= MIN_SAMPLES
        trained, checked, mix, curve = _training(
            history, quota=True, classified=kind_intervals >= MIN_SAMPLES, tuned=tuned
        )
        model = {"method": "tracked", "checks": 0, "candidates": []}
        if tuned:
            band = _scale([r["rates"][key] for r in known], hours)
            count = len(known)
        else:
            rates, count = historical_band(
                history, hours * 3600 / ACTIVE_SECONDS, quota=True, curve=curve
            )
            rates, model = workload_learning.predict(trained, hours * 12, rates)
            band = [v * hours for v in rates] if rates else None
        # A different calibrated agent count can have very different throughput.
        # Preserve its point estimate, and carry smaller plans' caution forward.
        guard = list(band) if band else None
        if guard:
            for n, records in same.items():
                if n < agents and len(records) >= MIN_SAMPLES:
                    smaller = _scale(
                        [r["rates"][key] for r in records], agent_hours(config, n)
                    )
                    guard = [max(a, b) for a, b in zip(guard, smaller, strict=True)]
            if tuned and agents > 1:
                smaller_hours = agent_hours(config, agents - 1)
                pooled, _ = historical_band(history, smaller_hours * 12, quota=True)
                if pooled:
                    guard = [
                        max(a, b * smaller_hours)
                        for a, b in zip(guard, pooled, strict=True)
                    ]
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
                remaining = [max(0, left - guard[2]), max(0, left - band[0])]
                risk = (
                    "high"
                    if reaches(guard[1], left)
                    else "possible"
                    if reaches(guard[2], left)
                    else "lower"
                )
                if guard[2] > 0:
                    suggestions.append(left * 0.9 / guard[2])
        # Early pooled predictions can train the personalized rate, but cannot validate that rate.
        scored = [
            v
            for r in known
            for v in r["actuals"]
            if v["limit"] == key and v.get("calibrated") and v["inside"] is not None
        ]
        hits = sum(v["inside"] for v in scored)
        if tuned:
            checked = {
                "tested": len(scored),
                "inside": hits,
                "medianErrorPoints": median(
                    abs(v["actual"] - v["forecast"][1]) for v in scored
                )
                if scored
                else None,
            }
        # A range can fit on paper while repeatedly missing actual workload demand.
        # Preserve the numbers and any shortage warning, but withhold a favorable verdict.
        limited = risk == "lower" and (
            checked["tested"] < MIN_FIT_CHECKS
            or checked["inside"] < MIN_FIT_COVERAGE * checked["tested"]
        )
        margin_limited = False
        if risk == "lower" and not limited:
            changes = (
                [v["actual"] for r in known for v in r["actuals"] if v["limit"] == key]
                if tuned
                else [s[2] * s[4] / 12 for s in history if len(s) >= 5]
            )
            margin_limited = coarse_margin(changes, guard[2], left)
        if limited or margin_limited:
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
                "marginLimited": margin_limited,
                "range": band,
                "decisionRange": guard,
                "modelFit": model,
                "mix": mix,
                "parallelIntervals": sum(
                    workload_learning.details(s).get("peak", 0) > 1 for s in history
                ),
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
        _alternatives
        and suggestions
        and "unknown" not in states
        and "exhausted" not in states
        and min(suggestions) < 1
    ):
        factor = min(suggestions)
        suggestion = {"agents": int(agents * factor), "minutes": int(minutes * factor)}
        # Check each proposed change with the same meter, including a change
        # from personalized to pooled rates and any non-linear exposure curve.
        for field, value in suggestion.items():
            if not value:
                continue
            revised = estimate(
                report,
                {**config, field: value},
                completed,
                labels=labels,
                _alternatives=False,
            )
            if revised["risk"] != "lower" or any(
                w["decisionRange"][2] > w["left"] * 0.9 for w in revised["windows"]
            ):
                suggestion[field] = 0
        if not any(suggestion.values()):
            suggestion = None
    return {
        "config": config,
        "basis": basis,
        "range": tokens,
        "samples": len(samples),
        "recentSamples": len(_recent_rates(samples, now.timestamp(), per_agent)),
        "effortMatched": use_effort,
        "kindMatches": kind_count,
        "kindMatched": kind_count >= MIN_SAMPLES,
        "backtest": backtest,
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
    live = observe(pending, report) if pending.get("version") == 2 else None
    if live and live["reason"]:
        raise ValueError(live["reason"])
    totals = token_outcome(live) if live else None
    rates, actuals, series = {}, [], {}
    for before in pending["windows"]:
        if live and any(
            w["limit"] == before["limit"] and (w["other"] or w["broken"])
            for w in live["windows"]
        ):
            continue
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
            rates[before["limit"]] = delta / agent_hours({**config, "minutes": elapsed})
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
    if not actuals and not totals:
        raise ValueError(
            "No comparable fresh readings. Refresh after the next poll or discard this run."
        )
    return {
        **config,
        **(
            {
                "tokens": totals,
                "tokenRate": totals["tokens"]
                / agent_hours({**config, "minutes": elapsed}),
                "basis": pending.get("basis"),
                "contextUsed": pending.get("context"),
            }
            if totals
            else {}
        ),
        "rates": rates,
        "actuals": actuals,
        "series": series,
        "elapsed": round(elapsed, 1),
        "end": report["generatedAt"],
    }
