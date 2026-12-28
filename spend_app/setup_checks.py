"""What the setup wizard shows: one honest row per HUD card.

Each row says whether the tool's usage is being read and whether its plan
meter has a current reading, and what to do when it does not. The module also
owns switches for meters that reuse another app's sign-in, the plan
suggestions taken from what the meters already report, and the per-source
progress of the first collection. Everything here reads local state; only
``write_consent`` changes anything (the per-user ``.env`` and the process
environment).
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from spend_app import db
from spend_app.config import demo_mode, new_installation_asks
from spend_app.db import connect
from spend_app.integration_policy import check_state, not_turned_on

# Meters that reuse another application's sign-in, and the command-line tools
# BURNRATE starts. A new installation asks before it uses one of them; one from
# 0.6.42 or earlier keeps what it had (see config.load_user_env and
# integration_policy).
CONSENT_SWITCHES = (
    {
        "key": "zai",
        "policy": "zai_quota_endpoint",
        "env": ("BURNRATE_ENABLE_ZAI_QUOTA",),
        "label": "Read Z.AI credits with your Coding Plan key",
        "detail": "Uses the Z.AI key that OpenCode, ZCode or glm-acp-agent already stores to ask Z.AI for your "
                  "5-hour and weekly credits. Turning ZCode off in Sources does not stop this; this switch does.",
        "lanes": ("opencode",),
    },
    {
        "key": "opencode_go",
        "policy": "opencode_go_quota",
        "env": ("BURNRATE_ENABLE_OPENCODE_GO_QUOTA",),
        "label": "Read OpenCode Go usage with OpenCode's sign-in",
        "detail": "Uses the OpenCode Console key each OpenCode profile stores to ask opencode.ai for its Go usage.",
        "lanes": ("opencode-go", "opencode-go-*"),
    },
    {
        "key": "muse",
        "policy": "muse_quota_endpoint",
        "env": ("BURNRATE_ENABLE_MUSE_QUOTA",),
        "label": "Read Muse quota with Muse Code's sign-in",
        "detail": "Uses the saved Muse Code session to ask Meta for Muse quota readings.",
        "lanes": ("muse",),
    },
    {
        "key": "agy",
        "policy": "antigravity_cli",
        "env": ("BURNRATE_ENABLE_AGY_QUOTA",),
        "label": "Read Antigravity limits with the agy command",
        "detail": "Runs agy usage about every 5 minutes when agy is installed. It uses agy's own Google sign-in, "
                  "which myBurnRate never reads.",
        "lanes": ("antigravity",),
    },
    {
        "key": "traycer",
        "policy": "traycer_profile",
        "env": ("BURNRATE_ENABLE_TRAYCER_CLI",),
        "label": "Read limits and running agents with the Traycer command",
        "detail": "Runs Traycer when it is installed, for Claude and Grok limits and for which agents are running. "
                  "It uses Traycer's own sign-in, which myBurnRate never reads.",
        # Traycer only backs up the Claude and Grok meters, so no meter depends on this switch.
        "lanes": (),
    },
)

# The usage source behind each built-in plan lane.
LANE_USAGE_SOURCES = {
    "claude-code": "claude_local",
    "codex": "codex_local",
    "grok": "grok_local",
    "opencode": "opencode_local",
    "opencode-go": "opencode_local",
    "antigravity": "antigravity_local",
    "muse": "muse_local",
}

# Names as the HUD shows them, in the HUD's usual order.
LANE_NAMES = {
    "claude-code": "Claude",
    "codex": "Codex",
    "antigravity": "Antigravity",
    "grok": "Grok",
    "opencode": "Z.AI",
    "opencode-go": "OpenCode Go",
    "muse": "Muse",
}

# What to do when a limit has no current reading.
FIX_HINTS = {
    "antigravity": "Install or update the Antigravity CLI (agy) and sign in to it.",
    "codex": "Use Codex once. Its limit is read from the session it saves.",
    "grok": "Use Grok Build or Traycer once. The limit is read from what they save.",
    "muse": "Sign in to Muse Code. The limit is read with its saved sign-in.",
    "opencode": "Check the Z.AI Coding Plan key that OpenCode or ZCode uses.",
    "opencode-go": "Sign in to OpenCode with your Console account.",
    "claude-code": "Use Claude Code once so it records a fresh reading.",
}

USAGE_STATES = {
    "healthy": ("ok", "Reading usage"),
    "partial": ("ok", "Reading usage"),
    "stale": ("warn", "Not read recently"),
    "reading": ("ok", "Reading now"),
    "failed": ("bad", "The last read failed"),
    "detected_without_history": ("waiting", "Found · no usage yet"),
    "not_checked": ("waiting", "Found · not read yet"),
    "not_detected": ("missing", "Not installed"),
    "configuration_missing": ("missing", "Not turned on"),
}

# A reading older than this is shown as held (matches freshness.py).
HELD_AFTER_SECONDS = 15 * 60

# Typical monthly prices, used only to prefill a suggestion the user confirms.
PLAN_PRICES = (
    # US monthly prices on the providers' own pages, checked 2026-12-22. A name that stands for
    # several prices is left out, so the person enters theirs: ChatGPT Pro ($100, $200 or $500),
    # Google AI Ultra ($99.99 or $199.99), and Grok, whose tiers were renamed and repriced.
    ("claude ultra", 200.0),
    ("claude max", 100.0),
    ("claude pro", 20.0),
    ("chatgpt plus", 20.0),
    ("google ai pro", 19.99),
    ("opencode go plus", 40.0),
    ("opencode go", 10.0),
    ("z.ai coding plan", 18.0),
)
DEFAULT_PLANS = {
    "codex": "ChatGPT Plus",
    "grok": "SuperGrok",
    "opencode": "Z.AI Coding Plan",
    "opencode-go": "OpenCode Go",
    "antigravity": "Google AI Pro",
    "muse": "Muse Code Power Usage",
}
REASON_SEPARATOR = " — "


def consent_state(environ=None) -> list[dict]:
    env = os.environ if environ is None else environ
    states = [(switch, check_state(switch["policy"], environ=env)) for switch in CONSENT_SWITCHES]
    return [
        {
            "key": switch["key"],
            "label": switch["label"],
            "detail": switch["detail"],
            "enabled": state == "on",
            # Off because nobody has answered yet, not because someone turned it off.
            "waiting": state == "waiting",
            "lanes": list(switch["lanes"]),
        }
        for switch, state in states
    ]


def _tools_here() -> dict[str, bool]:
    """Which tool each switch is about is on this PC: names in PATH and files that exist. Nothing is opened."""
    from spend_app.limits import _opencode_store_exists, agy_installed, traycer_cli_path
    from spend_app.native_onboarding import probe_tools

    def exists(path: Path) -> bool:
        try:
            return path.is_file()
        except OSError:
            return False

    tools, home = probe_tools(), Path.home()
    opencode = tools["opencode_local"] or _opencode_store_exists()
    return {
        "zai": opencode or tools["zcode_local"] or bool(os.environ.get("Z_AI_API_KEY"))
        or exists(home / ".config" / "glm-acp-agent" / "credentials.json"),
        "opencode_go": opencode,
        "muse": tools["muse_local"] or exists(Path(os.environ.get("MUSE_AUTH_PATH") or home / ".config" / "muse" / "auth.json")),
        # Its limits also come from Antigravity itself while that is open.
        "agy": agy_installed() or tools["antigravity_local"],
        "traycer": exists(traycer_cli_path()),
    }


def consent_for_setup() -> list[dict]:
    """The switches, with whether their tool is on this PC. Sample data finds none and asks for none."""
    if demo_mode():
        return [{**item, "waiting": False, "found": False} for item in consent_state()]
    here = _tools_here()
    return [{**item, "found": here[item["key"]]} for item in consent_state()]


def mark_new_installation(database_path: Path | str) -> None:
    """The same mark for a database this installation did not make, such as a backup from before put back here.

    Not for an answer that is only for this run: then it can be an earlier installation's own database.
    """
    if new_installation_asks(certain=True):
        with connect(Path(database_path)) as connection:
            db.mark_new_installation(connection)


def consent_key_for_lane(lane: str) -> str | None:
    for switch in CONSENT_SWITCHES:
        for pattern in switch["lanes"]:
            if lane == pattern or (pattern.endswith("*") and lane.startswith(pattern[:-1])):
                return switch["key"]
    return None


def write_consent(changes: dict, *, env_file: Path | None = None) -> tuple[list[dict], str | None]:
    """Apply switch changes now and keep them in the per-user ``.env``."""
    from dotenv import set_key

    from spend_app.config import settings_file

    known = {switch["key"]: switch for switch in CONSENT_SWITCHES}
    unknown = [key for key in changes if key not in known]
    if unknown:
        raise ValueError("Unknown setting: " + ", ".join(sorted(unknown)))
    if demo_mode():
        # The demo has its own data folder but not its own settings file.
        raise ValueError("Sample data: the plan checks cannot be changed here.")
    path = Path(env_file) if env_file is not None else settings_file()
    warning = None
    for key, enabled in changes.items():
        value = "1" if bool(enabled) else "0"
        for name in known[key]["env"]:
            os.environ[name] = value
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch(exist_ok=True)
                set_key(str(path), name, value, quote_mode="never")
            except OSError:
                warning = "Saved for this session only: the settings file could not be written."
    return consent_state(), warning


def _parse(value) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _ago(seconds: float) -> str:
    minutes = int(seconds // 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    hours = minutes // 60
    if hours < 48:
        return f"{hours} h ago"
    return f"{hours // 24} days ago"


def _limit_text(limit_key: str) -> str:
    names = {"5h": "5-hour window", "weekly": "weekly window", "monthly": "monthly window"}
    scope, _, window = str(limit_key).rpartition("-")
    text = names.get(limit_key) or names.get(window, str(limit_key).replace("-", " "))
    prefix = {"gemini": "Gemini ", "3p": "Claude/GPT "}.get(scope, "")
    return prefix + text


def lane_name(lane: str) -> str:
    from spend_app.aggregate import provider_meta

    meta = provider_meta(lane) or {}
    return LANE_NAMES.get(lane) or meta.get("shortName") or meta.get("providerName") or lane


def _usage(harness: dict | None) -> dict:
    if harness is None:
        return {"state": "missing", "text": "Not installed"}
    state, text = USAGE_STATES.get(harness.get("state"), ("waiting", "Found · not read yet"))
    if state == "missing" and harness.get("detected"):
        state, text = "waiting", "Found · not read yet"
    read_at = _parse(harness.get("lastSuccess"))
    if harness.get("state") in {"stale", "failed", "reading"} and read_at is not None:
        text += " · last read " + _ago((datetime.now(UTC) - read_at).total_seconds())
    return {"state": state, "text": text, "path": harness.get("path") or ""}


# Reasons that mean "nothing to read right now", not a broken meter.
IDLE_REASONS = ("reports usage only for a few hours after you use it",)


def _meter(lane: str, rows: list[dict], now: datetime, consent_on: bool | None, *, waiting: bool = False) -> dict:
    from spend_app.quotas import without_limit

    readings = [
        row for row in rows
        if row["unit"] != "unavailable" and (row["pct"] is not None or row["used"] is not None)
        and (_parse(row["resets_at"]) is None or _parse(row["resets_at"]) > now)
    ]
    # Extra Claude accounts and OpenCode profiles share their default lane's fix.
    base = next((key for key in ("claude-code", "opencode-go") if lane.startswith(key + "-")), lane)
    hint = FIX_HINTS.get(base)
    if consent_on is False:
        hint = "Turn on the switch below to read this limit."
    if readings:
        newest = max((_parse(row["polled_at"]) for row in readings if row["polled_at"]), default=None)
        top = max(readings, key=lambda row: row["pct"] if row["pct"] is not None else -1)
        value = f"{round(top['pct'])}% of the {_limit_text(top['limit_key'])}" if top["pct"] is not None else "Reading"
        age = (now - newest).total_seconds() if newest else None
        if age is not None and age > HELD_AFTER_SECONDS:
            reason = next((str(row["label"]).split(REASON_SEPARATOR, 1)[1] for row in rows
                           if row["unit"] == "unavailable" and REASON_SEPARATOR in str(row["label"])
                           and not without_limit(row)), None)
            return {"state": "held", "text": f"{value} · last reading {_ago(age)}",
                    "detail": reason or "No newer value has arrived, so the last reading is shown.", "fix": hint}
        return {"state": "ok", "text": value, "detail": None, "fix": None}
    if waiting:
        return {"state": "waiting", "text": "Waiting for your OK", "detail": None, "fix": hint}
    if consent_on is False:
        # The person's own answer, so there is nothing to put right.
        return {"state": "off", "text": "Turned off", "detail": None, "fix": None}
    reason = next((str(row["label"]).split(REASON_SEPARATOR, 1)[1] for row in rows
                   if row["unit"] == "unavailable" and REASON_SEPARATOR in str(row["label"])), None)
    if consent_on and any(not_turned_on(row) for row in rows):
        # Turned on since the last check, which wrote this reason.
        return {"state": "reading", "text": "Reading now", "detail": "The first reading takes a moment.", "fix": None}
    if rows and not reason:
        reason = "The window reset; waiting for a new reading."
    if reason and any(phrase in reason for phrase in IDLE_REASONS):
        return {"state": "idle", "text": "Not used recently", "detail": reason, "fix": None}
    return {"state": "unavailable", "text": "No current reading", "detail": reason or "No reading yet.", "fix": hint}


def _latest_local_quotas(connection) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for row in connection.execute(
        """
        SELECT q.provider_key, q.limit_key, q.label, q.unit, q.pct, q.used, q.resets_at, q.polled_at
        FROM quotas q
        JOIN (
            SELECT provider_key, limit_key, MAX(id) AS max_id
            FROM quotas WHERE source NOT LIKE 'sync:%'
            GROUP BY provider_key, limit_key
        ) latest ON q.id = latest.max_id
        """
    ):
        grouped.setdefault(row["provider_key"], []).append(dict(row))
    from spend_app.codex_quota import SESSION, without_session_limit

    for key in without_session_limit(connection, grouped):
        grouped[key] = [row for row in grouped[key] if row["limit_key"] != SESSION]
    return grouped


def lane_rows(settings, harnesses: list[dict], *, now: datetime | None = None) -> dict:
    """One row per plan card on this computer, plus usage-only tools and tools not found."""
    from spend_app.aggregate import provider_meta
    from spend_app.quotas import BALANCE_SOURCES, NO_GO_PLAN, REQUIRED_LIMITS, default_quota_collectors

    moment = now or datetime.now(UTC)
    by_source = {item["source"]: item for item in harnesses}
    consent = {item["key"]: item for item in consent_state()}
    try:
        lanes = [key for key in default_quota_collectors(settings.database_path) if key not in BALANCE_SOURCES]
    except Exception:
        lanes = [key for key in REQUIRED_LIMITS if key not in BALANCE_SOURCES]
    with connect(Path(settings.database_path)) as connection:
        quotas = _latest_local_quotas(connection)
    if all(str(row["label"]).endswith(REASON_SEPARATOR + NO_GO_PLAN) for row in quotas.get("opencode-go", [])):
        quotas.pop("opencode-go", None)  # no Go plan, no row
    order = list(LANE_NAMES)
    lanes = sorted(
        (lane for lane in lanes if lane in quotas or lane in REQUIRED_LIMITS),
        key=lambda lane: (order.index(lane) if lane in order else len(order), lane),
    )
    rows = []
    for lane in lanes:
        meta = provider_meta(lane) or {}
        consent_key = consent_key_for_lane(lane)
        source = LANE_USAGE_SOURCES.get(lane)
        if source:
            usage = _usage(by_source.get(source))
        elif lane.startswith("opencode-go-"):
            usage = {"state": "shared", "text": "Sessions in this profile are not counted yet"}
        else:
            usage = {"state": "shared", "text": "Usage is counted with the default profile"}
        rows.append({
            "key": lane,
            "source": source or next(
                (LANE_USAGE_SOURCES[key] for key in ("opencode-go", "claude-code") if lane.startswith(key + "-")), None
            ),
            "name": lane_name(lane),
            "plan": meta.get("plan"),
            "tool": meta.get("toolKey") or lane,
            "usage": usage,
            "meter": _meter(
                lane, quotas.get(lane, []), moment, consent[consent_key]["enabled"] if consent_key else None,
                waiting=bool(consent_key and consent[consent_key]["waiting"]),
            ),
            "consent": consent_key,
        })
    lane_sources = set(LANE_USAGE_SOURCES.values())
    usage_only = [
        {"key": item["source"], "name": item["name"], "tool": item["tool"], "usage": _usage(item)}
        for item in harnesses if item.get("detected") and item["source"] not in lane_sources
    ]
    not_found = [item["name"] for item in harnesses if not item.get("detected")]
    return {"lanes": rows, "usageOnly": usage_only, "notFound": not_found}


def _plan_tool(lane: str) -> str:
    from spend_app.plan_identity import canonical_tool_key, profile_family_tool_key

    return canonical_tool_key(profile_family_tool_key(lane))


def _price(name: str) -> float | None:
    lowered = name.lower()
    return next((price for prefix, price in PLAN_PRICES if lowered.startswith(prefix)), None)


def _cached_plan(prefix: str) -> str | None:
    """A plan name a recent quota poll already reported (no new I/O)."""
    try:
        from spend_app.limits import _CACHE, _CACHE_LOCK

        with _CACHE_LOCK:
            entries = [value for key, value in _CACHE.items() if key.startswith(prefix)]
    except Exception:
        return None
    for _stamp, payload in entries:
        payload = payload[0] if isinstance(payload, tuple) and payload else payload  # (reading, its source)
        plan = payload.get("plan") if isinstance(payload, dict) else None
        if isinstance(plan, str) and plan and "unknown" not in plan.lower():
            return plan
    return None


def reported_plan(lane: str) -> str | None:
    """The plan a tool's own quota reading named on this computer, or None when it named none."""
    prefix = {"claude-code": "claude_quota_poll", "codex": "codex_quota_poll:codex:", "grok": "grok_quota_poll"}.get(lane)
    name = _cached_plan(prefix) if prefix else None
    return None if name in {"Claude", "ChatGPT", "Grok"} else name


def _claude_tier_plan(lane: str) -> str | None:
    from spend_app import claude_accounts

    if lane == claude_accounts.PRIMARY_KEY:
        path = claude_accounts.primary_state_path(Path.home(), os.environ)
    else:
        account = claude_accounts.account_for_key(lane)
        path = account.state_path if account else None
    account_info = claude_accounts.read_state(path).get("oauthAccount") if path else None
    tier = str((account_info or {}).get("organizationRateLimitTier") or "").lower()
    if "max" in tier or "ultra" in tier:
        # Max 20x became Ultra and Max 5x became Max, at the same prices.
        return "Claude Ultra" if "20x" in tier or "ultra" in tier else "Claude Max"
    if "pro" in tier:
        return "Claude Pro"
    return None


def _profile_label(lane: str) -> str | None:
    from spend_app.aggregate import provider_meta
    from spend_app.plan_identity import profile_family_tool_key

    label = (provider_meta(lane) or {}).get("accountLabel")
    family = profile_family_tool_key(lane)
    if not label and family != lane:
        label = lane.removeprefix(family + "-").replace("-", " ").title()
    return label


def _plan_hint(lane: str) -> tuple[str, float | None, str]:
    tool = _plan_tool(lane)
    name, basis = None, "Typical price · check yours"
    if tool == "claude-code":
        name = _claude_tier_plan(lane)
        basis = "From the account tier Claude Code records" if name else basis
        name = name or "Claude Pro"
    elif tool == "codex":
        name = reported_plan(lane)
        basis = "From Codex's own rate-limit record" if name else basis
    elif tool == "grok":
        name = reported_plan(lane)
        basis = "From Grok's billing snapshot" if name else basis
    if not name and lane != tool:
        name = lane_name(tool)
    name = name or DEFAULT_PLANS.get(tool, lane_name(lane))
    price = _price(name)
    if price is None:
        basis += " · enter your price"
    # A second account's plan is its own row: "Claude Max 20x (Work)".
    label = _profile_label(lane)
    if label:
        name = f"{name} ({label})"
    return name, price, basis


def plan_suggestions(connection, rows: list[dict], timezone_name: str, *, managed=None) -> dict:
    """Plans already tracked, and one suggestion per measured plan card that has no plan yet."""
    from spend_app.plan_identity import plan_usage_key
    from spend_app.plan_service import list_plans

    try:
        zone = ZoneInfo(timezone_name)
    except (KeyError, ValueError, TypeError):
        zone = UTC
        timezone_name = "UTC"
    today = datetime.now(UTC).astimezone(zone).date()
    active = []
    # Reserve one measured lane per existing plan, even when it starts in
    # the future. A scheduled price change is still the same subscription.
    tracked: dict[str, list[dict]] = {}
    ledger = managed if managed is not None else list_plans(connection, today, review=False)
    for plan in ledger["plans"]:
        term = next((t for t in plan["terms"] if t["status"] in ("active", "scheduled")), None)
        if not term or plan.get("excluded"):
            continue
        tracked.setdefault(plan_usage_key(term), []).append(term)
        if term["status"] == "active":
            active.append({"tool_key": term["tool_key"], "name": term["name"], "amount_usd": float(term["amount_usd"]),
                           "cadence": term["cadence"]})
    measured: dict[str, list[str]] = {}
    for row in rows:
        if row["meter"]["state"] in {"ok", "held"}:
            measured.setdefault(_plan_tool(row["key"]), []).append(row["key"])
    suggestions = []
    for tool, lanes in measured.items():
        # A second profile may have been saved first. Reserve labelled lanes before
        # assigning any unlabelled subscriptions to the remaining accounts.
        remaining = list(dict.fromkeys(lanes))
        labels = {
            lane: label.casefold() for lane in remaining if (label := _profile_label(lane))
        }
        anonymous = 0
        for term in tracked.get(tool, []):
            match = next((
                lane for lane, label in labels.items()
                if lane == term["tool_key"] or term["name"].casefold().endswith(f"({label})")
            ), None)
            if match:
                if match in remaining:
                    remaining.remove(match)
            else:
                anonymous += 1
        for lane in remaining[anonymous:]:
            name, price, basis = _plan_hint(lane)
            suggestions.append({"lane": lane, "tool_key": tool, "name": name, "amount_usd": price,
                                "cadence": "monthly", "basis": basis, "timezone": timezone_name})
    return {"active": active, "suggestions": suggestions}


def collection_progress(settings) -> dict:
    """The collection loop's heartbeat and each local source's latest run."""
    from spend_app.freshness import SOURCE_NAMES, heartbeat
    from spend_app.providers import REGISTRY, RETIRED_SOURCES

    local = {spec.key for spec in REGISTRY if spec.kind in {"local", "manual"}}
    with connect(Path(settings.database_path)) as connection:
        latest = connection.execute(
            """
            SELECT r.source, r.status, r.started_at, r.finished_at, r.events_written
            FROM ingest_runs r
            JOIN (SELECT source, MAX(id) AS max_id FROM ingest_runs GROUP BY source) last ON r.id = last.max_id
            """
        ).fetchall()
    sources = [
        {"source": row["source"], "name": SOURCE_NAMES.get(row["source"], row["source"]), "status": row["status"],
         "startedAt": row["started_at"], "finishedAt": row["finished_at"], "events": int(row["events_written"] or 0)}
        for row in latest if row["source"] in local and row["source"] not in RETIRED_SOURCES
    ]
    sources.sort(key=lambda item: item["name"].lower())
    return {"heartbeat": heartbeat(cadence_seconds=settings.local_ingest_interval_seconds), "sources": sources}
