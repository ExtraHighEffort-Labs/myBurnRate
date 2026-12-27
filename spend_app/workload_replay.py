"""Walk-forward evaluation. No storage, provider calls or labels inferred from content."""

from __future__ import annotations

from collections import Counter
from statistics import median

from spend_app.workload_forecast import (
    MAX_SAMPLES,
    MIN_FIT_CHECKS,
    MIN_FIT_COVERAGE,
    MIN_SAMPLES,
    coarse_margin,
    historical_band,
    reaches,
    validate,
)
from spend_app.workload_learning import details, learn
from spend_app.workload_live import live_tokens, templates

HEADROOM = (1, 2, 5, 10, 20)
CHECKPOINTS = (5, 10, 15)


def earlier(samples, start):
    """A later import, a concurrent session or a future observation cannot train this case."""
    return sorted(
        (
            s
            for s in samples
            if s[0] >= start - 28 * 86400 and s[1] <= start and s[5] <= start
        ),
        key=lambda s: s[1],
    )[-MAX_SAMPLES:]


def score_series(
    samples, since, until, *, quota=False, baseline=historical_band, prefixes=None
):
    """Yield anonymous paired results for one provider/model (and one meter source).

    Optional prefixes map each session key to (elapsed minutes, visible counters)
    pairs, plus the final measured total at the fixed horizon. Each initial
    forecast is frozen before reading a prefix. No fit uses the current outcome.
    """
    rows = sorted(samples, key=lambda s: s[1])
    for target in rows:
        start, end, rate, _, units = target[:5]
        if not since <= start < end <= until:
            continue
        prior = earlier(rows, start)
        if len(prior) < MIN_SAMPLES:
            yield {"sparse": True}
            continue
        before = baseline(prior, units, quota=quota, at=start)[0]
        base = historical_band(prior, units, quota=quota, at=start)[0]
        after, fit = learn(prior, units, base, historical_band, quota=quota)
        result = {
            "actual": rate * units / 12,
            "baseline": [x * units / 12 for x in before],
            "forecast": [x * units / 12 for x in after],
            "method": fit["method"],
            "local": base[1] * units / 12,
            "checks": fit["checks"],
        }
        if quota:
            checks = validate(prior, quota=True)
            enough = (
                checks["tested"] >= MIN_FIT_CHECKS
                and checks["inside"] >= MIN_FIT_COVERAGE * checks["tested"]
            )
            changes = [s[2] * s[4] / 12 for s in prior]
            result["budgets"] = {
                h: (
                    "short"
                    if reaches(result["forecast"][2], h)
                    else "fits"
                    if enough and not coarse_margin(changes, result["forecast"][2], h)
                    else "unknown"
                )
                for h in HEADROOM
            }
        elif prefixes and target[6] in prefixes:
            planned, actual, observations = prefixes[target[6]]
            size = planned / 5
            frozen = historical_band(prior, size, at=start)[0]
            frozen, _ = learn(prior, size, frozen, historical_band)
            frozen = [n * size / 12 for n in frozen]
            paths = templates(prior, start, planned)
            result["live"] = {
                elapsed: (
                    actual,
                    frozen,
                    live_tokens(frozen, seen, elapsed, planned, paths)[0],
                )
                for elapsed, seen in observations
                if seen["tokens"] > 0 and 5 <= elapsed < planned
            }
            # Evaluation only. A run with no later activity can have zero
            # residual error. Report the harder group separately. Do not
            # mistake an import delay for activity after the checkpoint.
            path = details(target).get("path")
            if path and planned <= 60 and planned % 5 == 0:
                result["continued"] = [
                    m
                    for m in result["live"]
                    if m in CHECKPOINTS
                    and path[min(len(path), int(planned / 5)) - 1][0]
                    > path[min(len(path), int(m / 5)) - 1][0]
                ]
        yield result


def summarize(cases):
    """Report errors and width together. Simulated budgets are correlated checks per case."""
    rows = [c for c in cases if not c.get("sparse")]
    result = {
        "scored": len(rows),
        "sparse": len(cases) - len(rows),
        "models": dict(Counter(c["method"] for c in rows)),
    }

    def metrics(pairs):
        if not pairs:
            return None
        errors = [abs(y - band[1]) for y, band in pairs]
        relative = [abs(y - band[1]) / y * 100 for y, band in pairs if y > 0]
        return {
            "count": len(pairs),
            "medianPct": median(relative) if relative else None,
            "median": median(errors),
            "mean": sum(errors) / len(errors),
            "inside": sum(b[0] <= y <= b[2] for y, b in pairs),
            "above": sum(y > b[2] for y, b in pairs),
            "meanWidth": sum(b[2] - b[0] for _, b in pairs) / len(pairs),
        }

    for k in ("baseline", "forecast"):
        result[k] = metrics([(c["actual"], c[k]) for c in rows])
    result["withoutModel"] = metrics(
        [(c["actual"], [c["forecast"][0], c["local"], c["forecast"][2]]) for c in rows]
    )
    if any("budgets" in c for c in rows):
        result["budgets"] = {}
        for h in HEADROOM:
            counts = Counter(c["budgets"][h] for c in rows)
            counts["falseFits"] = sum(
                c["actual"] >= h and c["budgets"][h] == "fits" for c in rows
            )
            counts["falseAlarms"] = sum(
                c["actual"] < h and c["budgets"][h] == "short" for c in rows
            )
            result["budgets"][h] = dict(counts)
    for minute in CHECKPOINTS:
        sample = [c["live"][minute] for c in rows if minute in c.get("live", {})]
        if sample:
            result[minute] = {
                "launch": metrics([(y, b) for y, b, _ in sample]),
                "updated": metrics([(y, b) for y, _, b in sample]),
            }
            continuing = [
                c["live"][minute] for c in rows if minute in c.get("continued", ())
            ]
            if continuing:
                result[minute]["laterActivity"] = {
                    "launch": metrics([(y, b) for y, b, _ in continuing]),
                    "updated": metrics([(y, b) for y, _, b in continuing]),
                }
    return result
