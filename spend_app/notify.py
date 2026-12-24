"""Desktop notifications from the running service.

Six kinds, each sent once per episode:

- ``threshold``: a plan window passes its alert level (90% unless set
  otherwise in the forecast preferences),
- ``dry``: a window's forecast runs out before the window resets,
- ``held``: a meter stuck on an old reading for over an hour,
- ``sync``: hub sync failing for over 15 minutes,
- ``source``: a tool is used but BURNRATE records nothing from it, or its
  data folder disappears,
- ``budget``: a project passes a warning level of its monthly usage target
  (``spend_app.project_targets``).

A window's episode lasts until it resets; a held meter's or a failing sync's
lasts until it recovers, so the next stretch notifies again. A target's level
notifies once a month. Quiet hours (the
forecast preferences) hold back everything except a run-out due within two
hours; a held-back notification is sent when they end if it still applies.

The service shows them as Windows toasts with the app's own name and logo,
so they arrive with no dashboard open. The desktop service turns them on
(``BURNRATE_DESKTOP_NOTIFICATIONS=1``); the CLI and tests leave them off.
Setup's Check step has a switch per kind. Each one is a title and one short
line, so that it stays small; the app has the details.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from spend_app.timeutil import parse_utc

ENV = "BURNRATE_DESKTOP_NOTIFICATIONS"
STATE_KEY = "desktop_notifications.v1"
HELD_AFTER_SECONDS = 3600
SYNC_FAILING_AFTER_SECONDS = 15 * 60
DRY_MIN_PCT = 50
URGENT_HOURS = 2
# Windows shows a notification under the name and icon registered for this id. The installer registers it
# (packaging/burnrate-native.nsi), and so does _register(), because the Python package has no installer.
APP_ID = "ExtraHighEffort.myBurnRate"
# Windows PowerShell's own id, only for a computer that refuses the registration.
FALLBACK_APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
# Meters that stop updating for an ordinary reason say so; they are not stuck.
QUIET_REASONS = ("isn't running", "reports usage only for a few hours after you use it")

KINDS = (
    ("threshold", "A plan passes its alert level"),
    ("dry", "A plan will run out before it resets"),
    ("held", "A limit stops updating for over an hour"),
    ("sync", "Sync between computers keeps failing"),
    ("source", "A tool stops being recorded"),
    ("budget", "A project passes its usage target"),
)

WINDOW_WORDS = {"5h": "5-hour window", "weekly": "weekly window", "monthly": "monthly window"}

log = logging.getLogger(__name__)


def enabled() -> bool:
    return (os.getenv(ENV, "").strip().lower() in {"1", "true", "yes"}
            and os.getenv("BURNRATE_CENTRAL_SERVER", "").strip().lower() not in {"1", "true", "yes"})


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _span(seconds: float) -> str:
    hours = seconds / 3600
    if hours < 1:
        return f"{max(1, int(round(seconds / 60)))} min"
    if hours < 48:
        return f"{int(round(hours))} h"
    return f"{int(round(hours / 24))} days"


def _pct(value) -> str:
    return f"{int(round(float(value)))}%"


# ---------- state ----------

def _blank() -> dict:
    return {"kinds": {key: True for key, _label in KINDS}, "fired": {}}


def load_state(connection) -> dict:
    state = _blank()
    row = connection.execute("SELECT value FROM app_meta WHERE key=?", (STATE_KEY,)).fetchone()
    try:
        saved = json.loads(row[0]) if row else {}
    except (TypeError, ValueError):
        saved = {}
    if isinstance(saved, dict):
        kinds = saved.get("kinds")
        if isinstance(kinds, dict):
            state["kinds"].update({key: bool(kinds[key]) for key, _label in KINDS if key in kinds})
        if isinstance(saved.get("fired"), dict):
            state["fired"] = {str(k): str(v) for k, v in saved["fired"].items()}
    return state


def save_state(connection, state: dict) -> None:
    connection.execute(
        "INSERT INTO app_meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (STATE_KEY, json.dumps(state, sort_keys=True, separators=(",", ":"))),
    )


def public_settings(database_path) -> dict:
    from spend_app.db import connect, initialize

    initialize(database_path)
    with connect(database_path) as connection:
        state = load_state(connection)
    return {"available": enabled() and toasts_supported(),
            "kinds": [{"key": key, "label": label, "on": state["kinds"][key]} for key, label in KINDS]}


def save_kinds(database_path, changes: dict) -> dict:
    from spend_app.db import connect, initialize

    known = {key for key, _label in KINDS}
    unknown = set(changes) - known
    if unknown:
        raise ValueError(f"Unknown notification: {sorted(unknown)[0]}")
    initialize(database_path)
    with connect(database_path) as connection:
        state = load_state(connection)
        state["kinds"].update({key: bool(value) for key, value in changes.items()})
        save_state(connection, state)
    return public_settings(database_path)


# ---------- conditions ----------

def _window_text(card: dict, row: dict) -> str:
    limit = str(row.get("limitKey") or "")
    if limit in WINDOW_WORDS:
        return WINDOW_WORDS[limit]
    label = str(row.get("label") or limit).split(" — ", 1)[0].replace(" remaining", "")
    provider = str(card.get("providerName") or "")
    return label[len(provider):].strip() if provider and label.startswith(provider + " ") else label


def plan_conditions(cards: list[dict], preferences: dict, now: datetime) -> list[dict]:
    """One condition per window that has passed its level or will run out."""
    conditions = []
    overrides = preferences.get("overrides") or {}
    for card in cards:
        if card.get("isPayg"):
            continue
        provider = str(card.get("providerKey") or "")
        name = card.get("shortName") or card.get("providerName") or provider
        level = int(overrides.get(provider, preferences.get("threshold", 90)))
        for row in card.get("rows") or []:
            reset = parse_utc(row.get("resetsAt"))
            if row.get("pct") is None or row.get("isPayg") or reset is None or reset <= now:
                continue
            pct = float(row["pct"])
            forecast = row.get("forecast") if isinstance(row.get("forecast"), dict) else {}
            projected = parse_utc(forecast.get("projectedRunDry"))
            runs_dry = (forecast.get("state") in {"tight", "dry"} and projected is not None
                        and projected < reset and pct >= DRY_MIN_PCT)
            over = pct >= level
            if not (over or runs_dry):
                continue
            episode = f"{provider}|{row.get('limitKey')}|{_iso(reset)}"
            window = _window_text(card, row)
            # A limit for one model or model group stops only that model, so the title has to name it.
            whole = str(row.get("limitKey") or "") in WINDOW_WORDS
            until_reset = _span((reset - now).total_seconds())
            left = _span(max(0.0, (projected - now).total_seconds())) if runs_dry else ""
            conditions.append({
                "kinds": [kind for kind, on in (("threshold", over), ("dry", runs_dry)) if on],
                "keys": [f"{kind}|{episode}" for kind, on in (("threshold", over), ("dry", runs_dry)) if on],
                "titles": {"threshold": f"{name}: {window} at {_pct(pct)}",
                           "dry": f"{name} runs out in {left}" if whole else f"{name}: {window} runs out in {left}"},
                "bodies": {"threshold": f"Resets in {until_reset}",
                           "dry": (f"{window[:1].upper()}{window[1:]} at {_pct(pct)}" if whole else f"{_pct(pct)} used")
                                  + f", resets in {until_reset}"},
                "urgent": runs_dry and projected is not None and (projected - now) <= timedelta(hours=URGENT_HOURS),
                "until": _iso(reset),
            })
    return conditions


def health_conditions(freshness: dict) -> list[dict]:
    conditions = []
    for issue in freshness.get("issues") or []:
        age = issue.get("ageSeconds")
        detail = str(issue.get("detail") or "")
        if issue.get("kind") == "lane" and age is not None and age > HELD_AFTER_SECONDS:
            if any(reason in detail for reason in QUIET_REASONS):
                continue
            conditions.append({"kinds": ["held"], "keys": [f"held|{issue.get('key')}"],
                               "titles": {"held": f"{issue.get('short') or issue.get('name')}: no update for {_span(age)}"},
                               "bodies": {"held": "Open myBurnRate to see the fix"}, "urgent": False})
        elif issue.get("kind") == "sync" and issue.get("state") == "failed" and (age is None or age > SYNC_FAILING_AFTER_SECONDS):
            since = f"Last sync {_span(age)} ago" if age is not None else "This computer has not synced yet"
            conditions.append({"kinds": ["sync"], "keys": ["sync|hub"], "titles": {"sync": "Sync is failing"},
                               "bodies": {"sync": since}, "urgent": False})
    return conditions


def _clock(moment: datetime) -> str:
    return moment.strftime("%I:%M %p").lstrip("0")


def _when(moment: datetime, now: datetime) -> str:
    if moment.date() == now.date():
        return _clock(moment)
    if (now.date() - moment.date()).days == 1:
        return f"{_clock(moment)} yesterday"
    return f"{moment.strftime('%b')} {moment.day} at {_clock(moment)}"


def source_conditions(evaluations: list[dict], now: datetime, timezone_name: str = "UTC") -> list[dict]:
    """Toast conditions from the shared usage-evidence evaluator."""
    try:
        from zoneinfo import ZoneInfo

        zone = ZoneInfo(timezone_name)
    except Exception:  # noqa: BLE001 -- an unknown timezone falls back to UTC
        zone = UTC
    local_now = now.astimezone(zone)
    conditions = []
    for evaluation in evaluations:
        label = evaluation.get("label") or evaluation.get("source") or "A tool"
        if evaluation.get("state") == "stalled":
            newest = evaluation.get("newest_input_at")
            last = evaluation.get("last_recorded_at")
            if newest is None or last is None:
                continue
            conditions.append({
                "kinds": ["source"], "keys": [f"source|{evaluation.get('source')}|{_iso(last)}"],
                "titles": {"source": f"{label} isn't being recorded"},
                "bodies": {"source": f"Last recorded {_when(last.astimezone(zone), local_now)}"},
                "urgent": False})
        elif evaluation.get("state") == "store_gone":
            gone = evaluation.get("gone_since") or evaluation.get("last_attempt_at")
            if gone is None:
                continue
            conditions.append({
                "kinds": ["source"], "keys": [f"source|{evaluation.get('source')}|{_iso(gone)}"],
                "titles": {"source": f"{label}'s data folder is gone"},
                "bodies": {"source": f"Not recorded since {_when(gone.astimezone(zone), local_now)}"},
                "urgent": False})
    return conditions


# ---------- engine ----------

def _prune(fired: dict, current: set[str], now: datetime) -> dict:
    kept = {}
    for key, at in fired.items():
        kind, _, rest = key.partition("|")
        if kind in {"held", "sync", "source"}:
            if key in current:  # the episode ends when the meter or sync recovers
                kept[key] = at
            continue
        reset = parse_utc(rest.rsplit("|", 1)[-1])
        if reset is not None and now - reset < timedelta(days=1):
            kept[key] = at
    return kept


def decide(conditions: list[dict], state: dict, *, now: datetime, quiet: bool) -> list[dict]:
    """The notifications to send now; marks them fired in ``state``."""
    fired = _prune(state["fired"], {key for c in conditions for key in c["keys"]}, now)
    due = []
    for condition in conditions:
        fresh = [(kind, key) for kind, key in zip(condition["kinds"], condition["keys"])
                 if key not in fired and state["kinds"].get(kind, True)]
        if fresh and fresh[0][0] == "budget" and condition["keys"][0] in fired:
            for _kind, key in fresh:  # a lower level added after a higher one was announced is no news, now or after a dip
                fired[key] = _iso(now)
            continue
        if not fresh or (quiet and not condition.get("urgent")):
            continue
        # A run-out is the stronger news when both arrive together.
        lead = "dry" if any(kind == "dry" for kind, _key in fresh) else fresh[0][0]
        due.append({"kind": lead, "title": condition["titles"][lead], "body": condition["bodies"][lead],
                    "tag": hashlib.sha1(fresh[0][1].encode()).hexdigest()[:16]})
        for _kind, key in fresh:
            fired[key] = _iso(now)
    state["fired"] = fired
    return due


def _cards(settings, now: datetime) -> list[dict]:
    from spend_app.hud_data import live_snapshot
    from spend_app.sync import fetch_from_configured_hub

    # This computer's own meters carry their forecasts; plans read only on
    # another computer come from the hub's copy.
    local = live_snapshot(settings, now=now)["capacity"]
    have = {card.get("providerKey") for card in local if any(r.get("pct") is not None for r in card.get("rows") or [])}
    hub = fetch_from_configured_hub(settings, "/api/spend/hud", {"machine": "all"}, stale_seconds=300) or {}
    return [*local, *(card for card in hub.get("capacity") or [] if isinstance(card, dict) and card.get("providerKey") not in have)]


def check(settings, *, now: datetime | None = None, send=None, pricing=None) -> list[dict]:
    from spend_app.capacity_forecast import in_quiet_hours, load_state as forecast_state
    from spend_app.db import connect, initialize
    from spend_app.freshness import report

    now = now or datetime.now(UTC)
    initialize(settings.database_path)
    with connect(settings.database_path) as connection:
        preferences = forecast_state(connection)["preferences"]
        from spend_app.usage_evidence import evaluate_all

        evaluations = evaluate_all(connection, now=now, timezone_name=settings.timezone)
    conditions = plan_conditions(_cards(settings, now), preferences, now)
    conditions += health_conditions(report(settings, now, include_history=False))
    conditions += source_conditions(evaluations, now, settings.timezone)
    if pricing is not None:
        from spend_app.project_targets import due_conditions

        try:
            conditions += due_conditions(settings, pricing, now)
        except Exception as error:  # noqa: BLE001 -- a target never holds back the other kinds
            log.warning("usage targets were not checked: %s", type(error).__name__)
    quiet = in_quiet_hours(now, settings.timezone, preferences["quietStart"], preferences["quietEnd"])
    with connect(settings.database_path) as connection:
        state = load_state(connection)
        due = decide(conditions, state, now=now, quiet=quiet)
        save_state(connection, state)
    for note in due:
        private = note["kind"] == "budget"  # its text names a project, and the log goes into diagnostics
        try:
            (send or show_toast)(note["title"], note["body"], tag=note["tag"])
            log.info("notified: %s", "a usage target" if private else note["title"])
        except Exception as error:  # a toast that fails never stops the check
            log.warning("notification failed: %s", type(error).__name__ if private else error)
    return due


def notify_job(settings, pricing=None) -> None:
    if enabled():
        check(settings, pricing=pricing)


def register(scheduler, settings, pricing=None) -> None:
    scheduler.add_job(notify_job, "interval", seconds=60, kwargs={"settings": settings, "pricing": pricing},
                      id="desktop-notifications", coalesce=True, max_instances=1)


# ---------- delivery ----------

_TOAST_SCRIPT = """
$ErrorActionPreference = 'Stop'
[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
[void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
function Esc([string]$text) { [Security.SecurityElement]::Escape($text) }
$logo = ''
if ($env:BURNRATE_TOAST_LOGO) {
  $logo = '<image placement="appLogoOverride" src="' + (Esc ([Uri]$env:BURNRATE_TOAST_LOGO).AbsoluteUri) + '"/>'
}
$xml = '<toast><visual><binding template="ToastGeneric">' + $logo + '<text>' + (Esc $env:BURNRATE_TOAST_TITLE) +
  '</text><text>' + (Esc $env:BURNRATE_TOAST_BODY) + '</text></binding></visual></toast>'
$doc = New-Object Windows.Data.Xml.Dom.XmlDocument
$doc.LoadXml($xml)
$toast = New-Object Windows.UI.Notifications.ToastNotification $doc
$toast.Tag = $env:BURNRATE_TOAST_TAG
$toast.Group = 'burnrate'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:BURNRATE_TOAST_APP).Show($toast)
"""


def _picture(name: str) -> str:
    """A logo file: beside the packaged app, in the Python package or in a checkout."""
    root = Path(__file__).resolve().parent.parent
    for folder in (root, root / "burnrate-assets", root / "assets" / "icons"):
        if (folder / name).is_file():
            return str(folder / name)
    return ""


def _registry_key() -> str:
    return rf"Software\Classes\AppUserModelId\{APP_ID}"


def _register() -> bool:
    """Give Windows the app's name and icon for its notifications, unless they are there already."""
    try:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _registry_key()) as key:
            def saved(name: str) -> str:
                try:
                    return str(winreg.QueryValueEx(key, name)[0])
                except OSError:
                    return ""

            if not saved("DisplayName"):
                winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "myBurnRate")
            icon = _picture("32x32.png")
            if icon and not Path(saved("IconUri") or "missing").is_file():
                winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, icon)
        return True
    except (ImportError, OSError):
        return False


def unregister() -> bool:
    """Remove that name and icon again, for ``burnrate wipe --data``. A copy that still runs puts them back."""
    try:
        import winreg

        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, _registry_key())
        return True
    except (ImportError, OSError):
        return False


def toasts_supported() -> bool:
    """Windows toasts, macOS Notification Center (osascript), or a Linux notification daemon (notify-send)."""
    if os.name == "nt":
        return True
    return shutil.which("osascript" if sys.platform == "darwin" else "notify-send") is not None


def _show_posix(title: str, body: str, run) -> None:
    # The text travels as arguments, never inside a script.
    if sys.platform == "darwin":
        command = ["osascript", "-e", "on run argv", "-e",
                   "display notification (item 2 of argv) with title (item 1 of argv)", "-e", "end run",
                   title[:200], body[:600]]
    else:
        notifier = shutil.which("notify-send")
        if not notifier:
            raise OSError("Desktop notifications need notify-send (libnotify)")
        command = [notifier, "--app-name=myBurnRate", title[:200], body[:600]]
    completed = run(command, capture_output=True, text=True, timeout=30)
    if completed.returncode != 0:
        raise OSError((completed.stderr or completed.stdout or "notification failed").strip()[-300:])


def show_toast(title: str, body: str, *, tag: str = "burnrate", run=subprocess.run) -> None:
    """Show a desktop notification; on Windows the text travels in environment variables, never in the script."""
    if os.name != "nt":
        _show_posix(title, body, run)
        return
    shell = Path(os.getenv("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    env = {**os.environ, "BURNRATE_TOAST_TITLE": title[:200], "BURNRATE_TOAST_BODY": body[:600],
           "BURNRATE_TOAST_TAG": tag[:16], "BURNRATE_TOAST_APP": APP_ID if _register() else FALLBACK_APP_ID,
           "BURNRATE_TOAST_LOGO": _picture("128x128.png")}
    encoded = base64.b64encode(_TOAST_SCRIPT.encode("utf-16-le")).decode("ascii")
    completed = run([str(shell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
                    env=env, capture_output=True, text=True, timeout=30,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if completed.returncode != 0:
        raise OSError((completed.stderr or completed.stdout or "toast failed").strip()[-300:])
