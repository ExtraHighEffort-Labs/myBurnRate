"""Monthly usage targets per project: an API value chosen by the user, and how this month compares.

Targets stay in this computer's database. A month is this computer's calendar month and counts usage
from every connected computer, through the sync server when there is one. A recorded amount can only
be too low, so passing a target is certain. "Within" is not, and is said only when nothing known is
missing.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from spend_app.timeutil import (
    epoch_micros,
    iso_utc,
    month_start,
    next_month_start,
    parse_utc,
)

STATE_KEY = "project_targets.v1"
DEFAULT_LEVELS = (80, 100)
MAX_TARGETS = 40
MAX_USD = 1_000_000
NO_ESTIMATE_BEFORE = timedelta(days=3)
CHECK_EVERY = timedelta(minutes=5)
OLD_COPY_AFTER = timedelta(minutes=15)

# A read that ended with one of these left usage out. Other notes, such as a missing price, did not.
_LOST = re.compile(r"quarantined malformed rows|_folder_|_(file|source|database)_unavailable|_file_malformed", re.IGNORECASE)
# Traycer records a chat's ID where other tools record a folder.
_CHAT_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)
_checked: dict[str, datetime] = {}


# ---------- saved targets ----------

def _clean(project, usd, levels=None) -> dict:
    if not isinstance(project, str) or not project.strip() or len(project) > 256:
        raise ValueError("Choose a project.")
    if isinstance(usd, bool) or not isinstance(usd, (int, float)) or not 0.01 <= usd <= MAX_USD:
        raise ValueError(f"Enter an amount from $0.01 to ${MAX_USD:,}.")
    levels = list(DEFAULT_LEVELS) if levels is None else levels
    if (not isinstance(levels, list) or len(levels) > 3
            or any(type(level) is not int or not 1 <= level <= 100 for level in levels)):
        raise ValueError("Warning levels are whole numbers from 1 to 100.")
    return {"usd": round(float(usd), 2), "levels": sorted({*levels, 100})}


def load_targets(connection) -> dict[str, dict]:
    row = connection.execute("SELECT value FROM app_meta WHERE key=?", (STATE_KEY,)).fetchone()
    try:
        saved = json.loads(row[0])["targets"] if row else {}
        entries = list(saved.items())
    except (AttributeError, KeyError, TypeError, ValueError):
        return {}
    targets = {}
    for project, entry in entries:
        try:
            targets[project] = _clean(project, entry["usd"], entry["levels"])
        except (KeyError, TypeError, ValueError):
            continue
    return targets


def _public(targets: dict[str, dict]) -> list[dict]:
    return [{"project": project, **target} for project, target in sorted(targets.items())]


def save_target(database_path, project, usd, levels=None) -> list[dict]:
    """Set one project's target, or remove it when ``usd`` is None. Returns every saved target."""
    from spend_app.db import connect, initialize

    target = _clean(project, 1 if usd is None else usd, levels)
    initialize(database_path)
    with connect(database_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        targets = load_targets(connection)
        if usd is None:
            targets.pop(project, None)
        elif project not in targets and len(targets) >= MAX_TARGETS:
            raise ValueError(f"You can set up to {MAX_TARGETS} targets.")
        else:
            targets[project] = target
        connection.execute(
            "INSERT INTO app_meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (STATE_KEY, json.dumps({"version": 1, "targets": targets}, sort_keys=True, separators=(",", ":"))),
        )
    _checked.pop(str(database_path), None)
    return _public(targets)


# ---------- this month's usage ----------

def month_bounds(now: datetime, timezone: str) -> tuple[datetime, datetime]:
    zone = ZoneInfo(timezone)
    return month_start(now, zone), next_month_start(now, zone)


def _setup(settings) -> dict:
    from spend_app.db import connect_readonly
    from spend_app.setup_wizard import read_setup_state

    with connect_readonly(settings.database_path) as connection:
        return read_setup_state(connection)


def _is_spoke(setup: dict) -> bool:
    return setup.get("role") == "spoke" and bool((setup.get("spokeConfig") or {}).get("enabled"))


def _read_month(settings, pricing, now: datetime, projects, *, spoke: bool, wait: bool) -> tuple[dict, dict]:
    """This month's report, and the usage row of each project in ``projects``.

    ``wait`` asks the sync server and waits for it. Without it, a recent copy will do.
    """
    from spend_app.spend_runs import runs_report
    from spend_app.sync import fetch_from_configured_hub

    start, _end = month_bounds(now, settings.timezone)
    age = {"ttl_seconds": 60, "max_fallback_seconds": 3600} if wait else {"ttl_seconds": 300, "stale_seconds": 900}

    def read(project: str | None = None, *, hub: bool) -> dict:
        # The server's month can start in another timezone, so the start is always sent.
        query = {"period": "all", "start": iso_utc(start), "machine": "all", "limit": 1}
        if project is not None:
            query["project"] = project
        if hub:
            copy = fetch_from_configured_hub(settings, "/api/spend/runs", query, read_timeout=25.0, **age)
            if (copy and isinstance(copy.get("projects"), list) and isinstance(copy.get("total"), dict)
                    and parse_utc(copy.get("from")) == start):
                return copy
        own = runs_report(settings, pricing, now=now, period="all", start=start,
                          machine="local" if spoke else "all", limit=1, named=projects)
        return {**own, "scope": "local-fallback"} if spoke else own

    report = read(hub=spoke)
    hub = spoke and report.get("scope") != "local-fallback"
    rows = {row.get("project"): row for row in report["projects"]} | (report.get("named") or {})
    found = {}
    for project in projects:
        row = rows.get(project)
        # The report folds small projects together, so a project it does not name can still have usage.
        if row is None and report.get("otherProjects", True) is not None:
            part = read(project or "", hub=hub)
            row = {**part["total"], "scope": part.get("scope")}
        found[project] = row or {"tokens": 0, "valueUsd": 0.0, "complete": True}
    return report, found


def _used(row: dict) -> float | None:
    value = row.get("valueUsd")
    # A total over no usage at all has no value either. That one is a measured zero.
    return 0.0 if value is None and row.get("tokens") == 0 and row.get("complete") is True else value


# ---------- what is missing ----------

def _report_gaps(report: dict, unassigned: dict, now: datetime) -> list[str]:
    gaps = []
    if report.get("scope") != "all-computers":
        gaps.append("hub")
    generated = parse_utc(report.get("generatedAt"))
    if report.get("hubCached") or generated is None or now - generated > OLD_COPY_AFTER:
        gaps.append("old")
    if unassigned.get("tokens") != 0:
        gaps.append("unassigned")
    # An older server does not say. That is not the same as none.
    if report.get("organizationUsage") is not False:
        gaps.append("organization" if report.get("organizationUsage") else "server")
    if any(_CHAT_ID.fullmatch(str(row.get("project") or "")) for row in report["projects"]):
        gaps.append("traycer")
    return gaps


def _computer_gaps(settings, now: datetime, setup: dict) -> list[str]:
    """Usage that has not been read here, not been sent, or is still on another computer."""
    from spend_app.db import connect_readonly
    from spend_app.freshness import report as freshness
    from spend_app.sync import fetch_from_configured_hub, list_machines
    from spend_app.usage_evidence import evaluate_all

    gaps = []
    health = freshness(settings, now)
    start = epoch_micros(month_bounds(now, settings.timezone)[0])
    with connect_readonly(settings.database_path) as connection:
        sources = evaluate_all(connection, now=now, timezone_name=settings.timezone)
        traycer = any(connection.execute(
            f"SELECT 1 FROM {table} WHERE occurred_epoch_us>=? AND source='traycer_local' LIMIT 1", (start,)
        ).fetchone() for table in ("usage_events", "unpriced_usage_events"))
        machines = list_machines(connection, now=now)
        lost = any(_LOST.search(row[0] or "") for row in connection.execute(
            "SELECT error FROM ingest_runs WHERE status='partial' AND id IN"
            " (SELECT MAX(id) FROM ingest_runs WHERE source NOT LIKE 'sync:%' GROUP BY source)"))
    issues = health["issues"]
    if lost or any(issue["kind"] in {"ingest", "source"} for issue in issues) or any(source["state"] for source in sources):
        gaps.append("collection")
    if traycer:
        gaps.append("traycer")
    if _is_spoke(setup):
        sync = health.get("sync") or {}
        if (sync.get("failing") or sync.get("pendingEvents")
                or any(issue["kind"] == "sync" and str(issue["key"]).startswith("hub") for issue in issues)):
            gaps.append("sync")
        copy = fetch_from_configured_hub(settings, "/api/machines", ttl_seconds=60)
        machines = copy.get("machines") if copy else None
    own = str((setup.get("account") or {}).get("machineId") or "")
    if not isinstance(machines, list) or any(
        row.get("online") is not True for row in machines if not own or row.get("id") != own
    ):
        gaps.append("computers")
    return gaps


# ---------- how a target stands ----------

def standing(target: dict, row: dict, gaps: list[str], *, now: datetime, start: datetime, end: datetime) -> dict:
    """One target against its usage. ``gaps`` names what may be missing from that usage."""
    usd, used = target["usd"], _used(row)
    gaps = [*gaps]
    if row.get("complete") is not True:
        gaps.insert(0, "unpriced")
    if row.get("scope", "all-computers") != "all-computers" and "hub" not in gaps:
        gaps.append("hub")
    projected = None
    if now - start < NO_ESTIMATE_BEFORE:
        gaps.append("early")
    elif used is not None:
        projected = used / ((now - start) / (end - start))
    if used is not None and used >= usd:
        state = "passed"
    elif projected is not None and projected > usd:
        state = "heading_over"
    else:
        state = "unknown" if gaps else "within"
    return {
        **target,
        "usedUsd": used,
        # Rounded down, so 99.97% never reads as 100%.
        "pct": None if used is None else math.floor(used * 1000 / usd) / 10,
        "crossed": max((level for level in target["levels"] if _reached(used, usd, level)), default=None),
        "projectedUsd": projected,
        "state": state,
        "gaps": gaps,
    }


def _reached(used: float | None, usd: float, level: int) -> bool:
    return used is not None and used * 100 >= level * usd


def _notifications(database_path) -> dict:
    from spend_app.notify import public_settings

    shown = public_settings(database_path)
    return {"available": shown["available"] and os.getenv("BURNRATE_USAGE_ONLY") != "1",
            "on": any(kind["key"] == "budget" and kind["on"] for kind in shown["kinds"])}


def targets_report(settings, pricing, *, now: datetime | None = None) -> dict:
    """Every target and how it stands. Reads no usage when there are none."""
    from spend_app.db import connect_readonly, initialize

    now = (now or datetime.now(UTC)).astimezone(UTC)
    start, end = month_bounds(now, settings.timezone)
    initialize(settings.database_path)
    with connect_readonly(settings.database_path) as connection:
        targets = load_targets(connection)
    rows = []
    if targets:
        setup = _setup(settings)
        report, usage = _read_month(settings, pricing, now, [*targets, None], spoke=_is_spoke(setup), wait=True)
        gaps = [*dict.fromkeys(_report_gaps(report, usage[None], now) + _computer_gaps(settings, now, setup))]
        rows = [{**saved, **standing(targets[saved["project"]], usage[saved["project"]], gaps, now=now, start=start, end=end)}
                for saved in _public(targets)]
    return {
        "timezone": settings.timezone,
        "from": iso_utc(start),
        "to": iso_utc(end),
        "generatedAt": iso_utc(now),
        "notifications": _notifications(settings.database_path),
        "targets": rows,
    }


# ---------- notifications ----------

def _money(value: float) -> str:
    return f"${value:,.2f}"


def due_conditions(settings, pricing, now: datetime) -> list[dict]:
    """Notification conditions for the levels passed this month, checked every few minutes."""
    from spend_app.db import connect_readonly

    with connect_readonly(settings.database_path) as connection:
        targets = load_targets(connection)
    last = _checked.get(str(settings.database_path))
    if not targets or (last is not None and timedelta(0) <= now - last < CHECK_EVERY):
        return []
    _checked[str(settings.database_path)] = now
    report, usage = _read_month(settings, pricing, now, targets, spoke=_is_spoke(_setup(settings)), wait=False)
    # The month's date, not its first instant, so that a new timezone does not repeat a notification.
    ends = month_bounds(now, settings.timezone)[1].astimezone(ZoneInfo(settings.timezone)).date()
    conditions = []
    for project, target in targets.items():
        row, usd = usage[project], target["usd"]
        used = _used(row)
        passed = [level for level in reversed(target["levels"]) if _reached(used, usd, level)]
        if not passed:
            continue
        # A digest, because a project's name can hold the separator.
        digest = hashlib.sha256(project.encode("utf-8", "surrogatepass")).hexdigest()[:16]
        name = project if len(project) <= 60 else project[:59] + "…"
        partial = row.get("complete") is not True or row.get("scope", report.get("scope")) != "all-computers"
        conditions.append({
            "kinds": ["budget"] * len(passed),
            "keys": [f"budget|{digest}|{round(usd * 100)}|{level}|{ends}T00:00:00Z" for level in passed],
            "titles": {"budget": f"{name} passed {'' if passed[0] == 100 else f'{passed[0]}% of '}its monthly usage target"},
            "bodies": {"budget": f"{'At least ' if partial else ''}{_money(used)} of {_money(usd)} at API prices"},
            "urgent": False,
        })
    return conditions
