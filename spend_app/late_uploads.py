"""Usage a sync server received more than a day after it was used.

One small app_meta record per computer, counted per usage day (UTC). It only explains a
changed total: the usage itself is stored and counted at the time it was used.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterable
from datetime import datetime, timedelta

from spend_app.organization import ORGANIZATION_SOURCES
from spend_app.timeutil import epoch_micros, from_epoch_micros, iso_utc, parse_utc

META_KEY = "late_uploads.v1:"
LATE_AFTER = timedelta(hours=24)
KEEP = timedelta(days=70)  # last month and this one


def new_late_rows(connection, moment: datetime, rows: Iterable[tuple[str, dict]]) -> set[str]:
    """Row ids of a push that are late and not stored yet. Ask before the push is written.

    The upsert's own answer is not enough: it also reports a row that only gained or lost its price.
    """
    late = set()
    for raw_id, item in rows:
        when = parse_utc(item.get("occurred_at"))
        if when is None or not LATE_AFTER < moment - when < KEEP or item.get("source") in ORGANIZATION_SOURCES:
            continue
        if not connection.execute(
            "SELECT EXISTS(SELECT 1 FROM usage_events WHERE raw_id=?1)"
            " OR EXISTS(SELECT 1 FROM unpriced_usage_events WHERE raw_id=?1)", (raw_id,),
        ).fetchone()[0]:
            late.add(raw_id)
    return late


def _row(connection, raw_id: str) -> tuple | None:
    """When a stored row was used, and its token counts."""
    fields = "occurred_epoch_us, input_tokens, cached_input_tokens, cache_write_tokens, output_tokens"
    row = connection.execute(
        f"SELECT {fields}, 0 FROM usage_events WHERE raw_id=?1"
        f" UNION ALL SELECT {fields}, unclassified_tokens FROM unpriced_usage_events WHERE raw_id=?1", (raw_id,),
    ).fetchone()
    return tuple(row) if row else None


def stored(connection, raw_ids: Iterable[str]) -> Counter:
    """The rows a push is about to delete. The same usage can come back in it under another tool's ID."""
    return Counter(filter(None, (_row(connection, raw_id) for raw_id in raw_ids)))


def record(connection, machine_id: str, raw_ids: set[str], *, registered: datetime | None, moment: datetime,
           replaced: Counter | None = None) -> None:
    """Count the late rows that were kept, in the push's own transaction.

    Usage from before the computer joined is its history, not a delay. A row in ``replaced`` was here before.
    """
    replaced = Counter(replaced)
    days = read(connection, machine_id).get(machine_id, {})
    oldest = (moment - KEEP).date().isoformat()
    days = {day: entry for day, entry in days.items() if day >= oldest}
    for raw_id in raw_ids:
        row = _row(connection, raw_id)
        if row is None or (registered and row[0] < epoch_micros(registered)):
            continue
        if replaced[row]:
            replaced[row] -= 1
            continue
        _when, prompt, cached, *others = row
        used = iso_utc(from_epoch_micros(row[0]))
        entry = days.setdefault(used[:10], {"events": 0, "tokens": 0, "from": used, "to": used})
        entry["events"] += 1
        entry["tokens"] += max(prompt, cached) + sum(others)
        entry["from"] = min(entry["from"], used, key=parse_utc)
        entry["to"] = max(entry["to"], used, key=parse_utc)
        entry["receivedAt"] = iso_utc(moment)
    if days:
        connection.execute(
            "INSERT INTO app_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (META_KEY + machine_id, json.dumps(days, sort_keys=True)),
        )


def read(connection, machine_id: str | None = None) -> dict[str, dict[str, dict]]:
    """Every computer's days, or one computer's."""
    found = connection.execute(
        "SELECT key, value FROM app_meta WHERE key >= ? AND key < ?", (META_KEY, META_KEY[:-1] + ";")
    ) if machine_id is None else connection.execute(
        "SELECT key, value FROM app_meta WHERE key=?", (META_KEY + machine_id,)
    )
    return {key[len(META_KEY):]: json.loads(value) for key, value in found}


def within(days: dict[str, dict], start: datetime, end: datetime) -> dict | None:
    """The late usage of ``start``..``end``. ``partial`` when a day is only partly inside it."""
    total = None
    for _day, entry in sorted(days.items()):
        first, last = parse_utc(entry["from"]), parse_utc(entry["to"])
        if last < start or first >= end:
            continue
        if total is None:
            total = {"events": 0, "tokens": 0, "from": entry["from"], "to": entry["to"], "receivedAt": "", "partial": False}
        total["events"] += entry["events"]
        total["tokens"] += entry["tokens"]
        total["to"] = entry["to"]
        total["receivedAt"] = max(total["receivedAt"], entry["receivedAt"])
        total["partial"] |= first < start or last >= end
    return total
