"""Main-pool Codex quota metadata. No credentials, usage accounting or probes."""
import hashlib
import json
import math
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

KEY = "codex.quota-observation.v1"
MAX_AGE_SECONDS = 6 * 60 * 60
WEEKLY_MINUTES = 7 * 24 * 60
# ChatGPT Plus and Business Standard must have room in a five-hour window as well as the
# weekly one. Pro and Business Premium have none, and then Codex does not report one.
# https://learn.chatgpt.com/docs/pricing
SESSION_MINUTES = 5 * 60
SESSION = "5h"
# OpenAI's clock sets the reset and this computer's clock dates the reading, so a window that
# has only just started can look slightly longer than it is.
CLOCK_SLACK_SECONDS = 120


def timestamp(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return result.astimezone(UTC) if result.tzinfo else None
    except (ValueError, TypeError, OverflowError):
        return None


def number(value):
    try:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:
        return False


def _window(limits, minutes, when):
    """The one reported window of this length; None when absent, False when it cannot be trusted."""
    windows = [w for w in (limits.get("primary"), limits.get("secondary"))
               if isinstance(w, dict) and number(w.get("window_minutes")) and w["window_minutes"] == minutes]
    if not windows:
        return None
    w = windows[0]
    if len(windows) != 1 or not number(w.get("used_percent")) or not 0 <= w["used_percent"] <= 100 or not number(w.get("resets_at")):
        return False
    try:
        reset = datetime.fromtimestamp(w["resets_at"], UTC)
    except (ValueError, OverflowError, OSError):
        return False
    if reset <= when or (reset - when).total_seconds() > minutes * 60 + CLOCK_SLACK_SECONDS:
        return False
    # Retain only quota metadata, never transcript fields or credit documents.
    return {key: w[key] for key in ("window_minutes", "used_percent", "resets_at")}


def _session_window(limits, when):
    """The five-hour window, or None when this plan has none or it has not started."""
    found = _window(limits, SESSION_MINUTES, when)
    if found is not False:
        return found
    raw = [w for w in (limits.get("primary"), limits.get("secondary"))
           if isinstance(w, dict) and w.get("window_minutes") == SESSION_MINUTES]
    # Nothing used and nothing said: there is no limit in the way.
    return None if all(not w.get("used_percent") for w in raw) else False


def observation(event, now):
    if not isinstance(event, dict):
        return None
    when = timestamp(event.get("timestamp"))
    payload = event.get("payload")
    limits = payload.get("rate_limits") if isinstance(payload, dict) else None
    if when is None or when > now or not isinstance(limits, dict) or limits.get("limit_id") != "codex":
        return None
    # Credit-only updates and missing-ID legacy records cannot establish this pool.
    weekly, session = _window(limits, WEEKLY_MINUTES, when), _session_window(limits, when)
    # A five-hour limit that is in use but unreadable must not let the weekly one say there is room.
    if not weekly or session is False:
        return None
    return when.timestamp(), {"limit_id": "codex", "plan_type": limits.get("plan_type") if isinstance(limits.get("plan_type"), str) else None,
                              "primary": weekly, **({"secondary": session} if session else {})}


def newest(previous, candidate):
    if candidate is None:
        return previous
    if previous and candidate[0] == previous[0] and candidate[1] != previous[1]:
        return candidate[0], {"ambiguous": True}
    return candidate if previous is None or candidate[0] > previous[0] else previous


def age_reason(observed_at, now):
    observed = timestamp(observed_at)
    if observed is None or observed > now:
        return "Codex quota observation time is unavailable or invalid; wait for fresh main-pool telemetry."
    if (now - observed).total_seconds() > MAX_AGE_SECONDS:
        return "Codex quota snapshot is older than six hours; wait for fresh main-pool telemetry."
    return None


def freshness_reason(observed_at, resets_at, now):
    observed, reset = timestamp(observed_at), timestamp(resets_at)
    if observed is None or reset is None or observed > now:
        return "Codex quota observation time is unavailable or invalid; wait for fresh main-pool telemetry."
    if reset <= now:
        return "Codex quota window expired; wait for a new main-pool snapshot. No new zero was inferred."
    return age_reason(observed_at, now)


def session_reading(used_pct, resets_at, now):
    """(used percent, reset) of a five-hour window at ``now``.

    A window whose reset has passed holds nothing: the next one starts with the next
    message, so it has no reset yet. Claude's five-hour window is read the same way.
    """
    reset = timestamp(resets_at)
    return (0.0, None) if resets_at and reset is not None and reset <= now else (used_pct, resets_at)


def _path_identity_token(path) -> str:
    from spend_app.connection_paths import _extended_path, _long_path_error

    try:
        target = os.fspath(path)
    except (TypeError, ValueError):
        return "invalid"
    try:
        info = os.lstat(target)
    except OSError as exc:
        if _long_path_error(exc, target) and not str(target).startswith("\\\\?\\"):
            try:
                info = os.lstat(_extended_path(target))
            except FileNotFoundError:
                return "missing"
            except OSError:
                return "unreadable"
        elif isinstance(exc, FileNotFoundError):
            return "missing"
        else:
            return "unreadable"
    return f"{info.st_dev}:{info.st_ino}"


def scope(root):
    raw_path = Path(root).expanduser()
    resolved = raw_path.resolve()
    normalized = os.path.normcase(str(resolved)).replace("\\", "/")
    token = f"{normalized}|{_path_identity_token(raw_path)}|{_path_identity_token(resolved)}"
    return hashlib.sha256(token.encode()).hexdigest()


def unresolved_scope(root):
    raw_path = Path(root).expanduser()
    abs_path = os.path.normpath(os.path.abspath(os.fspath(raw_path)))
    normalized = os.path.normcase(abs_path).replace("\\", "/")
    raw_id = _path_identity_token(abs_path)
    token = f"{normalized}|{raw_id}|{raw_id}"
    return hashlib.sha256(token.encode()).hexdigest()


def current_scope():
    from spend_app.providers import default_codex_glob
    return scope(default_codex_glob().replace("\\", "/").removesuffix("/**/*.jsonl"))


def meta_key(provider_key="codex", limit_key="weekly"):
    base = f"{KEY}.{SESSION}" if limit_key == SESSION else KEY
    return base if provider_key == "codex" else f"{base}:{provider_key}"


def _is_codex_sample(sample):
    provider_key = getattr(sample, "provider_key", None)
    if not isinstance(provider_key, str) or not provider_key:
        return False
    return (
        provider_key == "codex"
        or provider_key.startswith("codex-")
        or getattr(sample, "source", None) == "codex_local_telemetry"
        or getattr(sample, "pool_id", None) == "codex"
    )


def _codex_root(location):
    if not isinstance(location, str) or not location.strip():
        return None
    return Path(location.strip().replace("\\", "/").removesuffix("/**/*.jsonl")).expanduser()


def _is_codex_row(row):
    key = row.get("provider_key")
    if not isinstance(key, str) or not key:
        return False
    return (
        key == "codex"
        or key.startswith("codex-")
        or row.get("source") == "codex_local_telemetry"
    )


def _codex_extra_record(connection, provider_key):
    if not provider_key or provider_key == "codex":
        return None
    from spend_app import profile_store

    try:
        rows = dict(
            connection.execute(
                "SELECT key,value FROM app_meta WHERE key IN (?)",
                (profile_store.KEY,),
            )
        )
    except Exception:
        return None
    raw_v2 = rows.get(profile_store.KEY)
    if raw_v2 is None:
        return None
    try:
        conn_data = json.loads(raw_v2)
    except (ValueError, TypeError):
        return None
    if not isinstance(conn_data, dict):
        return None
    codex_map = (conn_data.get("profiles") or {}).get("codex_local")
    if not isinstance(codex_map, dict):
        return None
    for prof_key, record in codex_map.items():
        if prof_key == "default" or not isinstance(record, dict):
            continue
        tool_key = record.get("toolKey") or prof_key
        if tool_key == provider_key:
            return record
    return None


def save_metadata(connection, sample, polled_at):
    if not _is_codex_sample(sample):
        return
    saved_scope = sample.scope
    record = _codex_extra_record(connection, sample.provider_key)
    if record is not None:
        from types import SimpleNamespace
        from spend_app import profile_store
        from spend_app.providers import CONNECTION_SPECS

        root = _codex_root(record.get("location"))
        approved_scope = unresolved_scope(root) if root is not None else None
        unchanged = (
            root is not None
            and bool(record.get("enabled"))
            and profile_store.location_unchanged(
                SimpleNamespace(location=str(root)),
                CONNECTION_SPECS["codex_local"],
            )
        )
        saved_scope = approved_scope if (unchanged and approved_scope is not None and sample.scope == approved_scope) else None
    value = {"poolId": sample.pool_id, "scope": saved_scope,
             "observedAt": sample.observed_at, "polledAt": polled_at,
             "pct": sample.pct, "resetsAt": sample.resets_at}
    connection.execute("INSERT INTO app_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (meta_key(sample.provider_key, sample.limit_key), json.dumps(value)))


UNDATED_TRACKED_MAX_AGE = timedelta(days=7)

# Collapse synced rows to one origin per machine (`sync:<machine_id>`) so a
# machine switching collectors (e.g. claude_desktop_history -> claude_code_cache)
# supersedes its retired collector, matching how local non-balance rows collapse.
SYNC_ORIGIN_SQL = (
    "CASE WHEN source LIKE 'sync:%' THEN "
    "CASE WHEN INSTR(SUBSTR(source, 6), ':') > 1 "
    "THEN SUBSTR(source, 1, 4 + INSTR(SUBSTR(source, 6), ':')) "
    "ELSE source END ELSE '' END"
)
QUOTA_ORIGIN_SQL = (
    "CASE WHEN source LIKE 'sync:%' THEN "
    "CASE WHEN INSTR(SUBSTR(source, 6), ':') > 1 "
    "THEN SUBSTR(source, 1, 4 + INSTR(SUBSTR(source, 6), ':')) "
    "ELSE source END "
    "WHEN limit_key = 'balance' THEN source "
    "ELSE '' END"
)


def quota_origin(source: object, limit_key: object = "") -> str:
    """Origin key for quota deduplication: one per synced machine, per balance source, or local."""
    text = str(source or "")
    if text.startswith("sync:"):
        sep = text.find(":", 5)
        return text[:sep] if sep > 5 else text
    return text if str(limit_key or "") == "balance" else ""


def synced_row_expired(row: dict, now: datetime) -> bool:
    """True when a synced quota row's window has already reset or outlived its max lifetime."""
    reset = timestamp(row.get('resets_at'))
    if reset is not None:
        return reset <= now
    from spend_app import reading_age

    if not reading_age.tracked(row.get('provider_key')):
        return False
    # A tracked Claude reading without a reset timestamp (e.g. legacy
    # claude_desktop_history) cannot outlive a full 7-day quota cycle.
    anchor = reading_age.observed_time(row, now) or timestamp(row.get('polled_at'))
    return anchor is not None and (now - anchor) > UNDATED_TRACKED_MAX_AGE


def mask_expired_synced(rows, now):
    """Mask synced rows whose window already reset.

    A ``sync:`` row is another machine's last reading and local polls never
    overwrite it, so once its reset passes the percentage describes a window
    that no longer exists. No new zero is inferred.
    """
    # Codex's five-hour window is optional: once another computer's last one is over, it says
    # nothing about today, not even that this plan still has such a limit.
    rows[:] = [row for row in rows if not (
        str(row.get('source') or '').startswith('sync:') and row.get('limit_key') == SESSION and _is_codex_row(row)
        and (row.get('unit') == 'unavailable' or synced_row_expired(row, now)))]
    for row in rows:
        if not str(row.get('source') or '').startswith('sync:') or row.get('is_payg') or row.get('unit') == 'unavailable':
            continue
        if not synced_row_expired(row, now):
            continue
        name = str(row.get('label') or row.get('limit_key') or 'Quota window').split(' — ', 1)[0]
        reason = "Synced quota window reset; wait for a fresh reading. No new zero was inferred."
        row.update(pct=None, used=None, allowance=None, resets_at=None, unit='unavailable', label=f"{name} — {reason}")
    return rows


def latest_raw_rows(connection):
    """Fetch only the newest quota row per (provider_key, limit_key, origin).

    For small tables (<= 200 rows) returns all rows directly; for large
    append-only histories avoids materializing tens of thousands of obsolete
    snapshots into Python dicts on every summary request.
    """
    count = connection.execute("SELECT COUNT(*) FROM quotas").fetchone()[0]
    if count <= 200:
        return [dict(row) for row in connection.execute("SELECT * FROM quotas")]
    rows = []
    for row in connection.execute(
        f"""
        SELECT * FROM (
            SELECT *, ROW_NUMBER() OVER (
                PARTITION BY provider_key, limit_key, {QUOTA_ORIGIN_SQL}
                ORDER BY REPLACE(polled_at, '+00:00', 'Z') DESC, id DESC
            ) AS _rn
            FROM quotas
        ) WHERE _rn = 1
        """
    ):
        item = dict(row)
        item.pop("_rn", None)
        rows.append(item)
    return rows


def without_session_limit(connection, provider_keys) -> set[str]:
    """Which of these Codex profiles had no five-hour window in their newest reading.

    The row of the plan before stays in the table (``read_rows`` hides it); nothing should wait for it.
    """
    names = {key: (meta_key(key, SESSION), meta_key(key, "weekly")) for key in provider_keys}
    wanted = [name for pair in names.values() for name in pair]
    if not wanted:
        return set()
    found = {}
    for name, value in connection.execute(
        f"SELECT key,value FROM app_meta WHERE key IN ({','.join('?' for _ in wanted)})", tuple(wanted)
    ):
        try:
            record = json.loads(value)
        except ValueError:
            continue
        found[name] = record.get("observedAt") if isinstance(record, dict) else None
    return {key for key, (session, weekly) in names.items() if found.get(weekly) and found.get(session) != found[weekly]}


def read_rows(connection, *, now=None, rows=None, latest_only=False):
    """Mask unproven/expired Codex rows and expired synced rows at read time, including pre-fix rows."""
    if rows is None:
        rows = latest_raw_rows(connection) if latest_only else [dict(row) for row in connection.execute("SELECT * FROM quotas")]
    else:
        rows = [dict(row) for row in rows]
    now = now or datetime.now(UTC)
    mask_expired_synced(rows, now)
    non_sync_rows = [row for row in rows if not str(row.get('source') or '').startswith('sync:')]
    if not non_sync_rows:
        return rows

    from spend_app import connections, profile_store

    candidate_keys = list(dict.fromkeys(
        row['provider_key']
        for row in non_sync_rows
        if _is_codex_row(row)
    ))
    query_keys = [*dict.fromkeys(meta_key(k, limit) for k in candidate_keys for limit in ("weekly", SESSION)),
                  profile_store.KEY, profile_store.V1_KEY]
    placeholders = ",".join("?" for _ in query_keys)
    records = dict(connection.execute(f"SELECT key,value FROM app_meta WHERE key IN ({placeholders})", tuple(query_keys)))

    has_v2_profiles = False
    extra_profiles = {}
    corrupt_conn = False
    try:
        binding = profile_store.default_binding_from_records(records, "codex_local")
        if binding is not None and not isinstance(binding, dict):
            raise ValueError("Invalid connection metadata")
        raw_v2 = records.get(profile_store.KEY)
        if raw_v2 is not None:
            conn_data = json.loads(raw_v2)
            if not isinstance(conn_data, dict):
                raise ValueError("Invalid connection metadata")
            if "profiles" in conn_data:
                profiles_map = conn_data["profiles"]
                if not isinstance(profiles_map, dict):
                    raise ValueError("Invalid connection metadata")
                has_v2_profiles = True
                codex_map = profiles_map.get("codex_local")
                if codex_map is not None:
                    if not isinstance(codex_map, dict):
                        raise ValueError("Invalid connection metadata")
                    for prof_key, record in codex_map.items():
                        if prof_key == "default" or not isinstance(record, dict):
                            continue
                        tool_key = record.get("toolKey") or prof_key
                        if isinstance(tool_key, str) and tool_key:
                            extra_profiles[tool_key] = record
    except (ValueError, TypeError, AttributeError):
        corrupt_conn = True
        binding = {"enabled": False}
        has_v2_profiles = True
        extra_profiles = {}

    extra_codex_keys = {
        row['provider_key']
        for row in non_sync_rows
        if row['provider_key'] in extra_profiles and row['provider_key'] not in candidate_keys
    }
    if extra_codex_keys:
        missing_meta_keys = tuple(meta_key(k, limit) for k in sorted(extra_codex_keys) for limit in ("weekly", SESSION))
        ph = ",".join("?" for _ in missing_meta_keys)
        records.update(dict(connection.execute(f"SELECT key,value FROM app_meta WHERE key IN ({ph})", missing_meta_keys)))

    all_codex_keys = set(candidate_keys) | extra_codex_keys
    if not all_codex_keys:
        return rows

    meta_by_key = {}
    for lane in ((key, limit) for key in all_codex_keys for limit in ("weekly", SESSION)):
        try:
            parsed = json.loads(records.get(meta_key(*lane), "{}"))
            meta_by_key[lane] = parsed if isinstance(parsed, dict) else {}
        except (ValueError, TypeError):
            meta_by_key[lane] = {}

    suppressed = connections.suppresses_default_profile("codex_local", binding)
    try:
        default_scope = current_scope() if not suppressed else None
    except (OSError, ValueError):
        default_scope = None

    gone = []
    for row in rows:
        key = row['provider_key']
        if key not in all_codex_keys:
            continue
        if str(row.get('source') or '').startswith('sync:'):
            continue
        session = row.get('limit_key') == SESSION
        meta = meta_by_key.get((key, SESSION if session else "weekly"), {})
        if session and (row.get('unit') == 'unavailable' or not meta.get('observedAt')
                        or meta.get('observedAt') != meta_by_key[(key, "weekly")].get('observedAt')):
            gone.append(id(row))  # the newest reading has no five-hour window
            continue
        reason = None
        if key == 'codex':
            if suppressed:
                reason = "Codex connection is disabled." if not binding.get("enabled") else "Managed Codex location grants usage only; local quota permission is not supported. No default profile was read."
            else:
                active_scope = default_scope
                require_scope = True
        else:
            if corrupt_conn:
                reason = "Codex connection is disabled."
                active_scope = None
                require_scope = True
            elif has_v2_profiles:
                profile_rec = extra_profiles.get(key)
                if profile_rec is None:
                    reason = "Codex profile was removed."
                    active_scope = None
                elif not profile_rec.get("enabled"):
                    reason = "Codex connection is disabled."
                    active_scope = None
                else:
                    root = _codex_root(profile_rec.get("location"))
                    if root is None:
                        active_scope = None
                    else:
                        from types import SimpleNamespace
                        from spend_app.providers import CONNECTION_SPECS

                        if profile_store.location_unchanged(
                            SimpleNamespace(location=str(root)),
                            CONNECTION_SPECS["codex_local"],
                        ):
                            active_scope = unresolved_scope(root)
                        else:
                            active_scope = None
                require_scope = True
            else:
                active_scope = meta.get('scope') if isinstance(meta.get('scope'), str) and meta.get('scope') else None
                require_scope = False

        if reason is None and row['pct'] is not None:
            scope_ok = (active_scope is not None and meta.get('scope') == active_scope) if require_scope else bool(meta.get('scope'))
            if (meta.get('poolId') != 'codex' or not scope_ok
                    or meta.get('pct') != row['pct'] or meta.get('resetsAt') != row['resets_at']
                    or meta.get('polledAt') != row['polled_at']):
                reason = "Main Codex quota identity is unverified; awaiting a new quota poll."
            else:
                row['observed_at'] = meta.get('observedAt')
                polled = timestamp(meta.get('polledAt'))
                observed = timestamp(meta.get('observedAt'))
                check_now = max(now, polled) if polled and observed and observed <= polled else now
                if session:
                    row['pct'], row['resets_at'] = session_reading(row['pct'], row['resets_at'], now)
                    reason = age_reason(meta.get('observedAt'), check_now)
                else:
                    reason = freshness_reason(meta.get('observedAt'), row['resets_at'], check_now)
        if reason:
            name = 'Codex 5-hour window' if session else 'Codex weekly window'
            row.update(pct=None, used=None, allowance=None, resets_at=None, unit='unavailable', label=f'{name} — {reason}')
    return [row for row in rows if id(row) not in gone] if gone else rows
