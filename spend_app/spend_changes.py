"""What changed on Spend: a period so far against the same elapsed stretch before it.

Both sides use today's price list at the time of each request, so a refreshed price moves both
and never shows as a change. Only a price that began or ended between the two does.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from spend_app import aggregate, late_uploads
from spend_app.native_usage import PERIODS, period_start
from spend_app.organization import ORGANIZATION_SOURCES
from spend_app.pricing import (
    PricingEngine,
    UnpricedModelError,
    card_key,
    pricing_digest,
    snapshot_pricing,
)
from spend_app.spend_runs import Tally, _measure, _whole_usage
from spend_app.sync import _read_state, list_machines, machine_registered_at
from spend_app.timeutil import EPOCH, elapsed_baseline, epoch_micros, iso_utc, parse_utc

COMPARED = ("today", "week", "month")
MAX_ROWS = 12
# A computer that synced within the last hour is not called behind.
_BEHIND = timedelta(hours=1)
_ZERO = Decimal(0)


def changes_report(
    settings, pricing, *, now: datetime, period: str = "today", end: datetime | None = None,
    machine: str = "all", tool: str | None = None,
) -> dict:
    """``end`` is the ``to`` of the report on screen, so both show the same total."""
    if period not in COMPARED:
        raise ValueError("Only today, week and month have a period before them.")
    pricing = snapshot_pricing(pricing)
    now = now.astimezone(UTC)
    until = min(now, end.astimezone(UTC)) if end is not None else now
    since = period_start(period, until, settings.timezone)
    before = elapsed_baseline(period, since, until, ZoneInfo(settings.timezone))
    with aggregate._usage_slice_report(settings.database_path) as (connection, generation):
        current, baseline = (
            {key: tally for key, tally in _measure(connection, pricing, a, b, machine, generation=generation, runs=False).items()
             if not tool or key[1] == tool}
            if b > a else {}
            for a, b in ((since, until), before)
        )
        machines = [row for row in list_machines(connection, now=now) if machine in ("all", row["id"])]
        names = {row["id"]: row["name"] for row in machines}
        joined = {key: machine_registered_at(row) for key, row in _read_state(connection)["machines"].items()}
        used = {key[1] for key in current} - {key[1] for key in baseline}
        extra = {
            "reaches_back": _used_before(connection, before[0] + timedelta(microseconds=1), machine, tool),
            "new_tools": {key for key in used if not _used_before(connection, since, machine, key)},
            "new_computers": [
                {"id": key, "name": name, "addedAt": iso_utc(joined[key])}
                for key, name in names.items() if joined.get(key) and since <= joined[key] < until
            ],
            # The record is per computer and day, not per tool.
            "delayed": None if tool else _delayed(connection, machine, names, (since, until), before),
            "behind": [
                {"id": row["id"], "name": row["name"], "lastSeenAt": row["lastSeenAt"]}
                for row in machines
                if not row["isLocal"] and (seen := parse_utc(row["lastSeenAt"])) and before[0] <= seen < until - _BEHIND
            ],
        }
        effects = _price_effects(connection, pricing, current, baseline, since, until, before, machine, generation)
    return {
        "period": period,
        "periodLabel": PERIODS[period],
        "from": iso_utc(since),
        "to": iso_utc(until),
        "timezone": settings.timezone,
        "generatedAt": iso_utc(now),
        "machine": machine,
        "tool": tool,
        "scope": "all-computers" if machine == "all" else "computer",
        **compare(current, baseline, start=before[0], end=before[1], capped=before[1] - before[0] < until - since,
                  effects=effects, **extra),
    }


def _used_before(connection, moment: datetime, machine: str, tool: str | None) -> bool:
    """Whether any usage in scope was recorded before ``moment``."""
    # The plus keeps SQLite off the time index, which would read all older history to find that a
    # new tool or computer has none. Their own index holds only their rows.
    narrow = "+" if tool or machine not in ("all", "local") else ""
    where, params = f"{narrow}occurred_epoch_us < ?", [epoch_micros(moment)]
    if tool:
        where += " AND tool_key = ?"
        params.append(tool)
    if machine == "local":
        where += " AND NOT (raw_id >= 'm:' AND raw_id < 'm;')"
    elif machine != "all":
        where += " AND raw_id >= ? AND raw_id < ?"
        params += [f"m:{machine}:", f"m:{machine};"]
    sources = sorted(ORGANIZATION_SOURCES)
    where += f" AND source NOT IN ({','.join('?' for _ in sources)})"
    return any(
        connection.execute(f"SELECT EXISTS(SELECT 1 FROM {table} WHERE {where})", (*params, *sources)).fetchone()[0]
        for table in ("usage_events", "unpriced_usage_events")
    )


def _delayed(connection, machine: str, names: dict[str, str], current: tuple, baseline: tuple) -> list[dict]:
    found = []
    for key, days in sorted(late_uploads.read(connection, None if machine == "all" else machine).items()):
        sides = {"current": late_uploads.within(days, *current), "baseline": late_uploads.within(days, *baseline)}
        if any(sides.values()):
            found.append({"id": key, "name": names.get(key), **sides})
    return found


def _card(pricing, key: str, when: datetime):
    try:
        return pricing.resolve(key, when)
    except UnpricedModelError:
        return None


def _price_effects(connection, pricing, current, baseline, since, until, before, machine, generation) -> tuple[Decimal, Decimal]:
    """(what a changed price did, value without an older price) for the current usage."""
    index = pricing._index
    moved = {
        (tool, key)
        for tool, model in {(tool, model) for _run, tool, _project, model in current}
        for key in aggregate.reporting_model_keys(model)
        if any(before[0] < edge < until for price in index.get(card_key(index, key), ())
               for edge in (price.effective_from, price.effective_to) if edge)
    }
    if not moved:
        return _ZERO, _ZERO
    shift = since - before[0]
    # A shorter month before has no such day; its last price stands in.
    last = since - timedelta(microseconds=1) if until - since > before[1] - before[0] else None
    engines: dict = {}

    def at_price(event, card) -> Decimal:
        # At the same hour, so busy hours are not mistaken for a new price.
        engine = engines.get(id(card))
        if engine is None:
            engine = engines[id(card)] = PricingEngine([replace(card, effective_from=EPOCH, effective_to=None, aliases=())])
        return engine.compute(
            model_key=card.model_key, occurred_at=event["when"], input_tokens=event["input_tokens"],
            cached_input_tokens=event["cached_input_tokens"], cache_write_tokens=event["cache_write_tokens"],
            cache_write_1h_tokens=event["cache_write_1h_tokens"], output_tokens=event["output_tokens"],
        )

    def reprice(events, into) -> None:
        for event in events:
            pair = event["tool_key"], event["model_key"]
            if (pair not in moved or event["spend"] is None or event["source"] in ORGANIZATION_SOURCES
                    or aggregate._uses_reported(event, event["computed_total"])):
                continue
            when = event["when"]
            card = _card(pricing, pair[1], when)
            older = _card(pricing, pair[1], min(when - shift, last) if last else when - shift)
            if card is None or card is older:
                continue
            rate, new, newer = into.get(pair, (_ZERO, _ZERO, _ZERO))
            if older is None:
                # The model came out in between. Its first price is the only one it can have changed from.
                first = min(index[card_key(index, pair[1])], key=lambda price: price.effective_from)
                into[pair] = rate, new + event["spend"], newer + event["spend"] - at_price(event, first)
            else:
                into[pair] = rate + event["spend"] - at_price(event, older), new, newer

    def one_slice(start, end, _key):
        tables = []
        try:
            for staged in (False, True):
                effects: dict = {}
                for batch in aggregate._plain_batches(
                    connection, pricing, start, end, machine, staged=staged, projection="detail", personal_only=True
                ):
                    reprice(batch, effects)
                tables.append(effects or None)
        except aggregate._SharedIdentity:
            return None
        return tables

    slices = None if generation is None else aggregate._cached_slices(
        connection, since, until, name="price_slice", compute=one_slice,
        scope=(pricing_digest(pricing), machine, generation, shift, last, frozenset(moved)),
        weight=lambda tables: 1 if tables is None else 1 + sum(len(table) for table in tables if table),
    )
    if slices is None:
        whole: dict = {}
        reprice(_whole_usage(connection, pricing, since, until, machine), whole)
        slices = [(since, whole)]
    # Nothing can be compared with usage that had no price, or an amount of its own, the period before.
    unknown = {(tool, model) for (_run, tool, _project, model), tally in baseline.items() if tally.missing or tally.reported}
    rate = unmatched = _ZERO
    for _begin, table in slices:
        for (tool, key), (changed, new, newer) in table.items():
            rate += changed
            if (tool, aggregate.reporting_model_key(key)) in unknown:
                unmatched += new
            else:
                rate += newer
    return rate, unmatched


def _sum(tallies) -> Tally:
    total = Tally()
    for tally in tallies:
        if tally.events:
            total.merge(tally)
    return total


def _known(tally: Tally) -> bool:
    """No usage is a measured zero. Usage without any price is not."""
    return not tally.events or tally.missing < tally.events


def _amount(tally: Tally) -> dict:
    return {
        "tokens": tally.total(),
        "events": tally.events,
        "valueUsd": float(tally.value) if _known(tally) else None,
        "complete": tally.missing == 0,
    }


def _ranking(current: dict, baseline: dict, group, label) -> dict:
    """The largest changes first. The rows and the rest add up to the whole change."""
    sides: dict = defaultdict(lambda: (Tally(), Tally()))
    for side, rows in enumerate((current, baseline)):
        for key, tally in rows.items():
            sides[group(key)][side].merge(tally)
    ranked = sorted(
        sides.items(), key=lambda item: (-abs(item[1][0].value - item[1][1].value), -abs(item[1][0].total() - item[1][1].total()))
    )

    def change(now: Tally, was: Tally) -> dict:
        nothing_priced = now.events + was.events > 0 and now.missing + was.missing == now.events + was.events
        return {
            "changeUsd": None if nothing_priced else float(now.value - was.value),
            "changeTokens": now.total() - was.total(),
            "complete": now.missing + was.missing == 0,
        }

    rest = ranked[MAX_ROWS:]
    return {
        "rows": [
            {**label(key), "current": _amount(now), "baseline": _amount(was), **change(now, was)}
            for key, (now, was) in ranked[:MAX_ROWS]
        ],
        "rest": {
            "count": len(rest), **change(_sum(now for _key, (now, _was) in rest), _sum(was for _key, (_now, was) in rest)),
        } if rest else None,
    }


def compare(
    current: dict[tuple, Tally], baseline: dict[tuple, Tally], *, start: datetime, end: datetime, capped: bool = False,
    effects: tuple[Decimal, Decimal] = (_ZERO, _ZERO), reaches_back: bool = True, new_tools=(), new_computers=(),
    delayed: list | None = None, behind=(),
) -> dict:
    """Two sets of ``(session, tool, project, model)`` tallies side by side."""
    now, was = _sum(current.values()), _sum(baseline.values())
    # Nothing recorded yet back then is unknown. Only a recorded past can hold a measured zero.
    missing = not reaches_back and not was.events
    known = not missing and _known(now) and _known(was)
    complete = now.missing + was.missing == 0
    difference = now.value - was.value
    reason = (
        "no-history" if not reaches_back
        else "unpriced" if not known
        else "partial" if not complete
        else "zero-baseline" if was.value <= 0
        else None
    )
    split = None
    if known:
        rate, unmatched = effects
        unsplit = unmatched + now.reported - was.reported
        split = {
            "usageUsd": float(difference - rate - unsplit), "rateUsd": float(rate), "unsplitUsd": float(unsplit),
        }
    rankings = {
        "projects": (lambda key: key[2], lambda name: {"project": name}),
        "tools": (lambda key: key[1], lambda tool: {"key": tool, "name": aggregate.tool_name(tool)}),
        "models": (lambda key: (key[1], key[3]),
                   lambda key: {"tool": key[0], "key": key[1], "name": aggregate.display_model(key[1])}),
    }
    return {
        "current": _amount(now),
        "baseline": None if missing else {"from": iso_utc(start), "to": iso_utc(end), "capped": capped, **_amount(was)},
        "change": {
            "valueUsd": float(difference) if known else None,
            "tokens": None if missing else now.total() - was.total(),
            "complete": complete and reaches_back,
            "pct": float(difference / was.value * 100) if reason is None else None,
            "pctReason": reason,
            "split": split,
        },
        "historyFrom": iso_utc(was.first) if was.events and not reaches_back else None,
        **{name: {"rows": [], "rest": None} if missing else _ranking(current, baseline, *how) for name, how in rankings.items()},
        "newTools": [
            {"key": key, "name": aggregate.tool_name(key), **_amount(_sum(t for k, t in current.items() if k[1] == key))}
            for key in sorted(new_tools)
        ],
        "newComputers": list(new_computers),
        "delayed": delayed,
        "behind": list(behind),
    }
