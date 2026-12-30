"""Small deterministic, retrospective challengers for a single user's model or meter.

Only prior observations enter a fit. Refit from the bounded history on demand.
The scorer never receives the target's realized token mix or throughput.
"""

from __future__ import annotations

import math
from statistics import median
from typing import NamedTuple

MIN_SAMPLES = 3
MIN_TRAIN = 10
MIN_CHECKS = 10
BASE = "history"


def details(row):
    return row[8] if len(row) > 8 and isinstance(row[8], dict) else {}


def interpolate(points, units):
    """Interpolate cumulative demand, never a decreasing amount between adjacent knots."""
    left = None
    for exposure, amount in points:
        if units <= exposure:
            if not left:
                return [y * units / exposure for y in amount]
            x, previous = left
            ratio = (units - x) / (exposure - x)
            return sorted(
                max(a, b * units / exposure)
                if b * x <= a * exposure
                else a + (b - a) * ratio
                for a, b in zip(previous, amount, strict=True)
            )
        left = exposure, amount
    return [v * units / left[0] for v in left[1]]


def monotone(points):
    """Cumulative upper envelope. Never lower an observed high estimate to obtain a fit."""
    previous = None
    for units, raw in points:
        if previous:
            raw = [max(a, b) for a, b in zip(raw, previous, strict=True)]
        yield units, raw
        previous = raw


def _weighted(rows):
    ranked = sorted((row[2], i + 1) for i, row in enumerate(rows))
    half = len(rows) * (len(rows) + 1) / 4
    for value, weight in ranked:
        half -= weight
        if half <= 0:
            return value


def _quantile_line(xs, ys):
    # Median regression on log duration vs log throughput. For each slope,
    # the optimal intercept for absolute loss is the median of the residuals.
    best = None
    for slope in (0, -0.25, 0.25, -0.5, 0.5, -0.75, 0.75, -1, 1):
        r = [y - slope * x for x, y in zip(xs, ys, strict=True)]
        b = median(r)
        loss = sum(abs(v - b) for v in r)
        if best is None or loss < best[0]:
            best = loss, slope, b
    _, slope, b = best
    return lambda x: math.exp(b + slope * x)


def _boost(xs, ys):
    """Squared-error gradient boosting on log rates with shallow regression stumps."""
    order = sorted(range(len(xs)), key=xs.__getitem__)
    start = sum(ys) / len(ys)
    residuals = [ys[i] - start for i in order]
    splits = [i for i in range(3, len(xs) - 2) if xs[order[i - 1]] < xs[order[i]]]
    trees = []
    for _ in range(6):
        if not splits:
            break
        total = sum(residuals)
        prefix = [0.0]
        for v in residuals:
            prefix.append(prefix[-1] + v)
        i = max(
            splits,
            key=lambda i: prefix[i] ** 2 / i + (total - prefix[i]) ** 2 / (len(xs) - i),
        )
        a = 0.25 * prefix[i] / i
        b = 0.25 * (total - prefix[i]) / (len(xs) - i)
        trees.append(((xs[order[i - 1]] + xs[order[i]]) / 2, a, b))
        residuals = [v - (a if j < i else b) for j, v in enumerate(residuals)]
    return lambda x: math.exp(
        start + sum(a if x <= split else b for split, a, b in trees)
    )


def mix_model(rows, *, coefficients=False):
    """Nonnegative, regularized fit for one provider, source, window and model.

    Components are fresh, read, write, visible output and reasoning per
    agent-hour. Combine output if a provider does not separate reasoning.
    Coefficients are not prices or published quota weights.
    """
    pairs = [(details(r).get("mix"), r[2]) for r in rows if details(r).get("mix")]
    if len(pairs) < MIN_TRAIN:
        return None
    split = all(v[4] is not None for v, _ in pairs)

    def vector(v):
        return v if split else [*v[:3], v[3] + (v[4] or 0)]

    raw = [vector(v) for v, _ in pairs]
    scale = [max(1, sum(col) / len(col)) for col in zip(*raw, strict=True)]
    x = [[1.0, *(min(10, a / b) for a, b in zip(v, scale, strict=True))] for v in raw]
    # Coordinate descent with a small penalty on non-intercept coefficients.
    weights = [0.0] * (len(scale) + 1)
    errors = [v for _, v in pairs]
    # The feature columns and their squared norms are fixed across all five passes.
    columns = [
        (values, sum(v * v for v in values) + (1 if col else 0))
        for col, values in enumerate(zip(*x, strict=True))
    ]
    for _ in range(5):
        for col, (values, denominator) in enumerate(columns):
            prev = weights[col]
            numerator = sum(
                (err + prev * v) * v for v, err in zip(values, errors, strict=True)
            )
            weights[col] = max(0.0, numerator / denominator)
            errors = [
                err + (prev - weights[col]) * v
                for v, err in zip(values, errors, strict=True)
            ]
    fit = {
        "weights": weights,
        "scale": scale,
        "typical": [median(col) for col in zip(*raw, strict=True)],
    }
    if coefficients:
        return fit
    return lambda mix=None: mix_rate(fit, mix)


def mix_rate(fit, mix):
    weights, scale = fit["weights"], fit["scale"]
    if not mix or (len(scale) == 5 and mix[4] is None):
        mix = fit["typical"]
    elif len(scale) == 4:
        mix = [*mix[:3], mix[3] + (mix[4] or 0)]
    return weights[0] + sum(
        w * min(10, a / b) for w, a, b in zip(weights[1:], mix, scale, strict=True)
    )


def meter_fit(samples, *, classified=False):
    """Retrospective meter conversion checks with a known mix, distinct from predicting that mix."""
    usable = [s for s in samples if details(s).get("mix")]
    errors, baseline = [], []
    for i in range(max(MIN_TRAIN, len(usable) - 12), len(usable)):
        target = usable[i]
        before = [
            s
            for s in usable[:i]
            if s[1] <= target[0]
            and s[5] <= target[0]
            and not (classified and s[6] == target[6])
        ]
        fit = mix_model(before, coefficients=True)
        if not fit:
            continue
        observed = details(target)["mix"]
        if len(fit["scale"]) == 5 and observed[4] is None:
            continue
        errors.append(abs(target[2] - mix_rate(fit, observed)) * target[4] / 12)
        baseline.append(abs(target[2] - median(s[2] for s in before)) * target[4] / 12)
    enabled = (
        len(errors) >= MIN_CHECKS
        and sum(errors) < 0.95 * sum(baseline)
        and median(errors) <= median(baseline)
    )
    return {
        "tested": len(errors),
        "active": enabled,
        "fit": mix_model(usable, coefficients=True) if enabled else None,
    }


def _curves(rows, quota):
    """Fit once. Only planned duration is known before a run."""
    xs = [math.log(s[4]) for s in rows]
    ys = [math.log(s[2]) for s in rows]
    line = _quantile_line(xs, ys)
    trees = _boost(xs, ys)
    weighted = _weighted(rows)
    sizes = sorted({s[4] for s in rows})
    closest = max(5, int(math.sqrt(len(rows))))
    mix = mix_model(rows) if quota else None
    typical = mix() if mix else None
    newest = range(len(rows) - 1, -1, -1)
    curves = {}
    for size in sizes:
        x = math.log(size)
        # A stable sort leaves equally distant observations in newest-first order.
        neighbors = sorted(newest, key=lambda i: abs(xs[i] - x))[:closest]
        rates = {
            "weighted": weighted,
            "neighbors": median(rows[i][2] for i in neighbors),
            "quantile": line(x),
            "boosted": trees(x),
        }
        if typical is not None:
            rates["mix"] = typical
        for name, rate in rates.items():
            curves.setdefault(name, []).append((size, [size * rate]))
    return {k: list(monotone(v)) for k, v in curves.items()}


def _predict(curves, units, band):
    return {
        key: min(band[2], max(band[0], interpolate(curve, units)[0] / units))
        for key, curve in curves.items()
    }


def _combine(options, loss):
    eligible = [
        (v, loss[k]) for k, v in options.items() if k in loss and len(loss[k]) >= 3
    ]
    if not eligible:
        return median(options.values())
    weights = [1 / max(1.0e-9, sum(errors) / len(errors)) for _, errors in eligible]
    return sum(v * w for (v, _), w in zip(eligible, weights, strict=True)) / sum(
        weights
    )


def holdouts(samples, historical_band, *, quota, classified, minimum=0):
    """Use the same completed, available rows for validation and challenger selection."""
    for i in range(minimum, len(samples)):
        target = samples[i]
        start = target[0]
        prior = [
            s for s in samples[:i] if s[1] <= start and (len(s) < 6 or s[5] <= start)
        ]
        if classified and quota:
            # Several meter changes from one task are not independent labeled workloads.
            prior = [s for s in prior if s[6] != target[6]]
            if len({s[6] for s in prior}) < MIN_SAMPLES:
                continue
        if len(prior) < minimum:
            continue
        band, _ = historical_band(
            prior, target[4] if len(target) >= 5 else None, quota=quota, at=start
        )
        yield target, prior, band


class Fit(NamedTuple):
    model: dict
    curves: dict | None = None
    losses: dict | None = None


def fit(samples, folds, *, quota=False):
    """Compare chronological predictions, reserving the latest third for acceptance.

    All candidates share the empirical endpoints. Select using earlier checks
    only, then require lower mean and no worse median absolute error on later
    cases. The ensemble's weights always precede the target it is scored on.
    """
    result = {"method": BASE, "checks": 0, "candidates": []}
    if (
        len(samples) < MIN_TRAIN + MIN_CHECKS
        or any(len(s) < 6 or s[2] <= 0 or s[4] <= 0 for s in samples)
    ):
        return Fit(result)
    losses = {}
    for target, before, band in folds:
        if len(before) < MIN_TRAIN:
            continue
        size = target[4]
        guesses = _predict(_curves(before, quota), size, band)
        guesses[BASE] = band[1]
        guesses["ensemble"] = _combine(guesses, losses)
        for k, v in guesses.items():
            losses.setdefault(k, []).append(abs(v - target[2]) * size / 12)
    n = len(losses.get(BASE, []))
    result["checks"] = n
    if n < MIN_CHECKS:
        return Fit(result)
    # Coarse, correlated meter changes can make a few lucky guesses look
    # decisive. Reserve at least ten later checks on those series, with
    # at least six earlier checks to choose the candidate.
    hold = max(10 if quota else 4, n // 3)
    if n - hold < 6:
        return Fit(result)
    eligible = {k: v for k, v in losses.items() if len(v) == n}
    result["candidates"] = list(eligible)
    winner = min(eligible, key=lambda k: sum(eligible[k][:-hold]))
    prev = eligible[BASE][-hold:]
    new = eligible[winner][-hold:]
    result.update(
        candidate=winner,
        holdout=hold,
        baselineMae=sum(prev) / hold,
        candidateMae=sum(new) / hold,
    )
    if winner == BASE or sum(new) >= 0.95 * sum(prev) or median(new) > median(prev):
        return Fit(result)
    result["method"] = winner
    curves = _curves(samples, quota)
    if winner == "ensemble":
        return Fit(result, curves, losses)
    return Fit(result, {winner: curves[winner]})


def predict(trained, units, base):
    """Apply the historical winner to this plan's units and current endpoints."""
    model = {**trained.model, "candidates": list(trained.model["candidates"])}
    if not trained.curves:
        return base, model
    guesses = _predict(trained.curves, units, base)
    if model["method"] == "ensemble":
        guesses[BASE] = base[1]
        guesses["ensemble"] = _combine(guesses, trained.losses)
    center = min(base[2], max(base[0], guesses[model["method"]]))
    return [base[0], center, base[2]], model


def learn(samples, units, base, historical_band, *, quota=False, classified=False):
    """Fit and score a single case without retaining any replay inputs."""
    if not base:
        return base, {"method": BASE, "checks": 0, "candidates": []}
    folds = holdouts(
        samples, historical_band, quota=quota, classified=classified, minimum=MIN_TRAIN
    )
    return predict(fit(samples, folds, quota=quota), units, base)
