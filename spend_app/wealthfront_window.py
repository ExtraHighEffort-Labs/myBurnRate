"""Frameless Windows 11 WebView2 host for BURNRATE's Wealthfront iOS desktop UI."""

from __future__ import annotations

import importlib
import json
import logging
import math
import queue
import sqlite3
import tempfile
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlencode
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from spend_app import __version__, native_geometry, native_glass, native_hotkey, native_recovery
from spend_app.codex_speed import configured_codex_speed
from spend_app.error_codes import format_error
from spend_app.native_activation import ActivationListener, signal_running_instance
from spend_app.native_alerts import QuotaWatcher
from spend_app.native_autoupdate import UpdateChecker
from spend_app.native_desktop import (
    PERIOD_LABELS,
    DemoClient,
    DesktopError,
    NativeClient,
    SourceMutation,
)
from spend_app.native_links import is_allowed_external_url
from spend_app.native_onboarding import build_onboarding_data, build_setup_scan_data
from spend_app.native_prefs import PreferenceStore, store_for
from spend_app.native_tray import TrayController, run_on_ui
from spend_app.provider_directory import directory
from spend_app.tab_window import (
    PILL_LIMIT_KEY,
    SURFACE_KEY,
    SURFACES,
    SurfaceController,
    TabBridge,
    TabHost,
    TabModel,
    load_tab_html,
    normalize_pill_limit,
)

from spend_app.timeutil import parse_utc

LOGGER = logging.getLogger(__name__)

from spend_app.wealthfront.account_bridge import _AccountBridgeMixin
from spend_app.wealthfront.clipboard import (  # noqa: F401
    _demo_activity,
    _demo_freshness,
    _demo_health,
    _demo_week_share,
    _find_icon,
    _paeth_predictor,
    _png_to_cf_dib,
    _write_win32_clipboard,
)
from spend_app.wealthfront.fade import (  # noqa: F401
    FadeTarget,
    Win32Fade,
    WindowOpacityController,
)
from spend_app.wealthfront.host import (  # noqa: F401
    _DESKTOP_LOG_MARK,
    TAB_WINDOW_TITLE,
    WindowHost,
    _focus_existing_window,
    _pid_is_alive,
    _remove_tree,
    configure_desktop_logging,
    run_webview,
    sweep_stale_webview_sessions,
)
from spend_app.wealthfront.ops_bridge import _OpsBridgeMixin
from spend_app.wealthfront.providers import (  # noqa: F401
    ANALYTICS_WINDOWS,
    EDGE_HITS,
    _clean_window_label,
    _default_provider_rank,
    merge_provider_entries,
    normalize_analytics_window,
    period_for_analytics_window,
)
from spend_app.wealthfront.theme import (  # noqa: F401
    DARK_BACKGROUND,
    DARK_BORDER,
    HOST_PAGE_METHODS,
    LIGHT_BACKGROUND,
    LIGHT_BORDER,
    _apply_win11_chrome,
    _set_theme_chrome,
    _set_window_topmost,
    apply_glass_pref,
    apply_theme_pref,
    background_for,
    embedded_font_css,
    glass_for_first_paint,
    load_ui_html,
    normalize_theme,
    open_in_browser,
    resolve_dark,
    system_prefers_dark,
)

SERVICE_ALERT_RECHECK_SECONDS = 300.0
_RANGE_TTL = 20.0
_DAY_FIELDS = ("total", "rate", "tools", "series", "period", "to", "generatedAt", "timezone")


class _ConnectionScope(NamedTuple):
    role: str
    hub: str | None
    generation: int
    machine: str | None
    session: str | None
    account: str | None

    def same_account(self, current) -> bool:
        return isinstance(current, _ConnectionScope) and (
            self.role, self.hub, self.machine, self.account
        ) == (current.role, current.hub, current.machine, current.account)

    def renewed_by(self, current) -> bool:
        return bool(
            self.role == "spoke" and self.hub and self.machine and self.session and self.account
            and type(self.generation) is int
            and self._replace(generation=self.generation + 1) == current
        )


class _UsageExtras(NamedTuple):
    scope: tuple
    at: float
    today: dict
    week: dict
    hud: dict | None
    hud_usage: dict | None


def _matching_usage(report: dict, machine: str, data: dict | None) -> dict | None:
    """Independent endpoints may fall back to this computer at different times."""
    selection = report.get("scope")
    if not data or data.get("ok") is False or selection == "unavailable":
        return None
    if data.get("scope") != selection and (
        data.get("scope") or selection == "local-fallback"
    ):
        return None
    if (report.get("localMachineId") and data.get("localMachineId")
            and report["localMachineId"] != data["localMachineId"]):
        return None
    machine_id = data.get("machine") or data.get("selectedMachine")
    if machine_id and machine_id != machine and not (
        selection == "local-fallback" and machine_id == "local"
    ):
        return None
    return data


def _plan_keys(value) -> list[str]:
    items = value if isinstance(value, list) else []
    return list(dict.fromkeys(key.strip()[:128] for key in items if isinstance(key, str) and key.strip()))[:200]


def _tool_key(value) -> str:
    return value.strip()[:128] if isinstance(value, str) else ""


# What Plans compares. The rest of a usage report belongs to the main refresh.
_PLAN_REPORT_KEYS = (
    "period", "periodLabel", "scope", "machine", "total", "tools", "plans", "subscriptions", "activeFrom",
    "seriesFrom", "from", "to", "generatedAt", "timezone", "hubCached", "warning", "localMachineId",
)


def _runs_query(query) -> str:
    """Only the filters the runs endpoint knows, in a fixed order."""
    query = query if isinstance(query, dict) else {}
    period = query.get("period")
    params = {
        "period": period if period in PERIOD_LABELS else "today",
        "machine": str(query.get("machine") or "all").strip() or "all",
    }
    # An empty project is a filter of its own: usage recorded without one.
    for name in ("start", "end", "tool", "model", "project", "compare"):
        value = query.get(name)
        if isinstance(value, str) and (value or name == "project"):
            params[name] = value
    if type(query.get("limit")) is int:
        params["limit"] = query["limit"]
    return urlencode(params)


def _changes_query(query) -> str:
    """The comparison the changes endpoint knows. All time has nothing before it."""
    query = query if isinstance(query, dict) else {}
    period = query.get("period")
    if period not in ("today", "week", "month"):
        raise ValueError("Unknown period.")
    params = {"period": period, "machine": str(query.get("machine") or "all").strip() or "all"}
    params.update((name, query[name]) for name in ("end", "tool") if isinstance(query.get(name), str) and query[name])
    return urlencode(params)


class DesktopBridge(_AccountBridgeMixin, _OpsBridgeMixin):
    """In-process Python bridge exposed to the local WebView2 UI."""

    def __init__(
        self,
        client: NativeClient | DemoClient,
        *,
        preferences: Path | None = None,
        demo: bool = False,
        smoke_test: bool = False,
        vault=None,
    ) -> None:
        self._client = client
        self._preferences = preferences
        self._smoke_test = smoke_test
        self._vault = vault
        self._owner_session_lock = threading.RLock()
        self._owner_session: str | None = None
        self._owner_session_expires_at: str | None = None
        self._owner_session_gen: int | None = None
        self._machine_token: str | None = None
        self._machine_token_gen: int | None = None
        self._sync_status: str = "idle"
        self._sync_error_at: str | None = None
        self._sync_error_code: str | None = None
        self._sync_error_message: str | None = None
        self._sync_gen: int = 0
        # (checked_at, owned); None = never checked. A 0.0 timestamp would
        # read as fresh on a machine that booted within the recheck window.
        self._service_alerts: tuple[float, bool] | None = None
        self._notification_lock = threading.Lock()
        self._consent_lock = threading.Lock()
        self._cloud_used = False
        self._sample_lock = threading.Lock()
        self._sample_process = None  # the open sample data window, if any
        self._suggested_plan_requests: dict[tuple, dict] = {}
        self._last_update_info: dict | None = None
        self._health_cache: tuple[float, dict | None] | None = None
        self._prefs: PreferenceStore = store_for(preferences)
        self._demo = demo
        self._window = None
        self._hwnd = 0
        self._service_ready = demo
        self._service_start: Future[None] | None = None
        # Set once the service reports APP-904: stop trying to start it again.
        self._database_upgraded = False
        self._lock = threading.Lock()
        self._mutations: dict[str, SourceMutation] = {}
        self._ui_busy = False
        self._host: WindowHost | None = None
        self._tray_available = False
        self._effective_dark: bool | None = None

        saved = self._read_preferences()
        period = saved.get("period", "today")
        self._period = period if period in PERIOD_LABELS else "today"
        self._topmost = bool(saved.get("topmost", False))
        self._auto_fade = bool(saved.get("autoFade", True))
        self._glass_enabled = bool(saved.get("glassWindow", False))
        # One lock for every change of glass state (bridge threads, the window
        # events and the system-change handler); the controller owns the state.
        self._glass_lock = threading.RLock()
        self._glass_rev = 0
        raw_opacity = saved.get("idleOpacity", 0.38)
        try:
            parsed_opacity = float(raw_opacity)
        except (TypeError, ValueError):
            parsed_opacity = 0.38
        self._idle_opacity = (
            max(0.20, min(0.85, parsed_opacity))
            if math.isfinite(parsed_opacity)
            else 0.38
        )
        raw_order = saved.get("providerOrder")
        self._provider_order: list[str] = (
            list(dict.fromkeys(k.strip() for k in raw_order if isinstance(k, str) and k.strip()))
            if isinstance(raw_order, list)
            else []
        )
        self._dismissed_plans = _plan_keys(saved.get("dismissedPlans"))
        self._primary_tool = _tool_key(saved.get("primaryTool"))
        self._theme = normalize_theme(saved.get("theme"))
        self._close_to_tray = bool(saved.get("closeToTray", True))
        self._close_to_tab = bool(saved.get("closeToTab", True))
        self._hide_from_taskbar = bool(saved.get("hideFromTaskbar", False))
        self._low_quota_alerts = bool(saved.get("lowQuotaAlerts", True))
        self._analytics_window = normalize_analytics_window(saved.get("analyticsWindow") or self._period)
        # Which window was last up. The old in-page mini bar becomes the tab.
        surface = str(saved.get(SURFACE_KEY) or "").strip().lower()
        if surface not in SURFACES:
            surface = "tab" if saved.get("hudMini") else "full"
        self._surface_lock = threading.Lock()
        self._surface = surface
        self._surface_dirty = "hudMini" in saved
        self._flush_surface()
        self._pill_limit = normalize_pill_limit(saved.get(PILL_LIMIT_KEY))
        self._tab_model = TabModel(pill_limit=self._pill_limit)
        self._quota_auth_scope: tuple | None = None
        self._usage_extras = None
        self._quota_capacity: dict[tuple[str, str], list[dict]] = {}
        self._requested_usage_machine: str | None = None
        self._await_usage_selection = False
        self._published_usage_machine: str | None = None
        self._surfaces: SurfaceController | None = None
        self._hotkey: native_hotkey.HotkeyController | None = None
        self._quick_peek_hotkey: str = native_hotkey.normalize_shortcut(
            saved.get(native_hotkey.PREF_KEY)
        )
        # Dashboard and tab reads share one sequence. The tab polls only when idle.
        self._refresh_state = threading.Lock()
        self._bounded_read_lock = threading.Lock()
        self._workload_lock = threading.Lock()
        self._refreshes_running = 0
        self._usage_request = 0
        self._preview_lock = threading.Lock()
        self._view_epoch = 0
        self._refresh_idle = threading.Event()
        self._refresh_idle.set()
        self._page_call_lock = threading.Lock()
        self._page_call_queue: queue.Queue[tuple[str, str] | None] | None = None
        self._page_call_worker: threading.Thread | None = None
        self._page_call_stopped = False
        raw_density = str(saved.get("hudDensity") or "compact").strip().lower()
        self._hud_density = raw_density if raw_density in {"compact", "comfortable"} else "compact"
        if not self._demo:
            self._migrate_legacy_secrets()

    def _attach(self, window, hwnd_getter) -> None:
        self._window = window
        self._hwnd_getter = hwnd_getter

    def _attach_host(self, host: WindowHost) -> None:
        self._host = host

    def _attach_surfaces(self, surfaces: SurfaceController) -> None:
        self._surfaces = surfaces

    def _attach_hotkey(self, controller: native_hotkey.HotkeyController | None) -> None:
        self._hotkey = controller

    @property
    def surface(self) -> str:
        return self._surface

    @property
    def effective_dark(self) -> bool | None:
        return self._effective_dark

    def _remember_surface(self, surface: str) -> None:
        if surface not in SURFACES:
            return
        with self._surface_lock:
            if surface != self._surface:
                self._surface = surface
                self._surface_dirty = True
            self._save_surface_locked()

    def _flush_surface(self) -> None:
        with self._surface_lock:
            self._save_surface_locked()

    def _save_surface_locked(self) -> None:
        # Keep the actual visible surface even if the file is temporarily busy.
        if self._surface_dirty:
            self._surface_dirty = not self._prefs.update({SURFACE_KEY: self._surface, "hudMini": None})

    def opacity_state(self) -> tuple[bool, float, bool]:
        # Pinning controls z-order; fading is an independent preference.
        return (self._auto_fade, self._idle_opacity, self._ui_busy)

    @property
    def theme(self) -> str:
        return self._theme

    @property
    def close_to_tray(self) -> bool:
        return self._close_to_tray

    @property
    def close_to_tab(self) -> bool:
        return self._close_to_tab

    @property
    def hide_from_taskbar(self) -> bool:
        return self._hide_from_taskbar

    @property
    def low_quota_alerts(self) -> bool:
        return self._low_quota_alerts

    @property
    def demo(self) -> bool:
        return self._demo

    def _set_tray_available(self, available: bool) -> None:
        self._tray_available = bool(available)

    def _read_preferences(self) -> dict:
        return self._prefs.read()

    def get_initial_state(self) -> dict:
        return {
            "period": self._period,
            "analyticsWindow": self._analytics_window,
            "topmost": self._topmost,
            "autoFade": self._auto_fade,
            "glass": self.glass_state(),
            "idleOpacity": round(self._idle_opacity, 2),
            "providerOrder": list(self._provider_order),
            "dismissedPlans": list(self._dismissed_plans),
            "primaryTool": self._primary_tool,
            "demo": self._demo,
            "setupOpen": self._setup_open(),
            "theme": self._theme,
            "closeToTray": self._close_to_tray,
            "closeToTab": self._close_to_tab,
            "hideFromTaskbar": self._hide_from_taskbar,
            "lowQuotaAlerts": self._low_quota_alerts,
            "trayAvailable": self._tray_available,
            "version": __version__,
            "update": self.update_summary(),
            "hudMini": False,
            "surface": self._surface,
            PILL_LIMIT_KEY: self._pill_limit,
            "hudDensity": self._hud_density,
            "quickPeekHotkey": self.hotkey_state(),
        }

    def _setup_open(self) -> bool:
        """Whether a new installation still has to finish setup, and with it the question about plan checks."""
        from spend_app.db import connect_readonly
        from spend_app.integration_policy import asks_first
        from spend_app.setup_wizard import read_setup_state

        db_path = self._db_path()
        if self._demo or db_path is None or not asks_first():
            return False
        try:
            with connect_readonly(db_path, busy_timeout_ms=1000) as connection:
                return not read_setup_state(connection).get("completed")
        except (OSError, sqlite3.Error):
            return True  # the service has not made the database yet

    # -- theme -------------------------------------------------------------

    def set_theme(self, theme: str) -> dict:
        preference = normalize_theme(theme)
        if not self._prefs.update({"theme": preference}):
            return {"ok": False, "theme": self._theme, "error": "Could not save the theme."}
        self._theme = preference
        # The page reports the effective result next; until then keep the
        # window chrome in step with what the choice resolves to.
        if self._host is not None:
            self._host.apply_theme(resolve_dark(self._theme))
        return {"ok": True, "theme": self._theme}

    def publish_effective_theme(self, dark: bool) -> dict:
        if not isinstance(dark, bool):
            return {"ok": False}
        return self._report_effective_theme(dark)

    def _report_effective_theme(self, dark: bool) -> dict:
        self._effective_dark = dark
        if self._host is not None:
            self._host.apply_theme(self._effective_dark)
        self._tab_model.refresh()
        return {"ok": True}

    # -- tray / lifecycle --------------------------------------------------

    def set_close_to_tray(self, enabled: bool) -> dict:
        requested = bool(enabled)
        if not self._prefs.update({"closeToTray": requested}):
            return {"ok": False, "closeToTray": self._close_to_tray, "error": "Could not save tray behavior."}
        self._close_to_tray = requested
        return {"ok": True, "closeToTray": self._close_to_tray}

    def set_close_to_tab(self, enabled: bool) -> dict:
        requested = bool(enabled)
        if not self._prefs.update({"closeToTab": requested}):
            return {"ok": False, "closeToTab": self._close_to_tab, "error": "Could not save the floating pill preference."}
        self._close_to_tab = requested
        return {"ok": True, "closeToTab": self._close_to_tab}

    def set_hide_from_taskbar(self, enabled: bool) -> dict:
        requested = bool(enabled)
        if not self._prefs.update({"hideFromTaskbar": requested}):
            return {"ok": False, "hideFromTaskbar": self._hide_from_taskbar, "error": "Could not save taskbar visibility."}
        self._hide_from_taskbar = requested
        if self._host is not None:
            self._host.apply_taskbar_visibility(not self._hide_from_taskbar)
        return {"ok": True, "hideFromTaskbar": self._hide_from_taskbar}

    def set_low_quota_alerts(self, enabled: bool) -> dict:
        requested = bool(enabled)
        with self._notification_lock:
            if not self._prefs.update({"lowQuotaAlerts": requested}):
                return {"ok": False, "lowQuotaAlerts": self._low_quota_alerts, "error": "Could not save low-quota alerts."}
            self._low_quota_alerts = requested
            result = {"ok": True, "lowQuotaAlerts": requested}
            if self._demo:
                return result
            # The local fallback must still work while the service is offline.
            self._service_alerts = None
            try:
                saved = self._client.request(
                    "/api/setup/notifications",
                    {"kinds": {"threshold": requested, "dry": requested}},
                )
                if isinstance(saved.get("kinds"), list):
                    result["kinds"] = saved["kinds"]
                if saved.get("ok") is False:
                    raise ValueError("Notification service declined the change")
            except Exception:
                LOGGER.debug("Service notification update failed", exc_info=True)
                return {
                    **result,
                    "ok": False,
                    "servicePending": True,
                    "error": "Saved on this computer. The notification service could not confirm the change.",
                }
            return result

    def _service_owns_plan_alerts(self) -> bool:
        """Whether the service notifier raises plan-window alerts right now.

        Asked of ``GET /api/setup/notifications`` and cached briefly: it is
        cheap, but the answer can change (service restarted, toasts enabled).
        A failed or unavailable answer means this window alerts as the fallback.
        """
        if self._demo:
            return False
        cached = self._service_alerts
        if (
            cached is not None
            and time.monotonic() - cached[0] < SERVICE_ALERT_RECHECK_SECONDS
        ):
            return cached[1]
        try:
            data = self._client.request("/api/setup/notifications")
            owned = bool(isinstance(data, dict) and data.get("available") is True)
        except Exception:  # noqa: BLE001 -- any failure means fallback
            owned = False
        self._service_alerts = (time.monotonic(), owned)
        return owned

    def open_external(self, url: str) -> dict:
        """Open a pinned-repository https URL in the default browser."""
        if self._smoke_test:
            return {"ok": False, "error": "Links are disabled in the smoke test."}
        if not is_allowed_external_url(url):
            return {"ok": False, "error": "That link is not allowed."}
        try:
            opened = open_in_browser(url)
        except Exception:
            LOGGER.debug("Opening a link failed", exc_info=True)
            return {"ok": False, "error": "Could not open the browser."}
        if not opened:
            return {"ok": False, "error": "Could not open the browser."}
        return {"ok": True}

    def quit_app(self) -> dict:
        if self._host is not None:
            self._host.quit()
        elif self._window is not None:
            self._window.destroy()
        return {"ok": True}

    # -- host -> page ------------------------------------------------------

    _PAGE_CALL_INIT_LOCK = threading.Lock()

    def _page_call_state_lock(self) -> threading.Lock:
        lock = getattr(self, "_page_call_lock", None)
        if lock is not None:
            return lock
        with DesktopBridge._PAGE_CALL_INIT_LOCK:
            lock = getattr(self, "_page_call_lock", None)
            if lock is None:
                lock = threading.Lock()
                self._page_call_lock = lock
                self._page_call_queue = None
                self._page_call_worker = None
                self._page_call_stopped = False
            return lock

    def _stop_page_worker(self) -> None:
        """Stop the serialized host->page worker and drop any queued scripts."""
        lock = self._page_call_state_lock()
        with lock:
            self._page_call_stopped = True
            work = self._page_call_queue
            if work is not None:
                while True:
                    try:
                        work.get_nowait()
                        work.task_done()
                    except queue.Empty:
                        break
                work.put(None)

    def _enqueue_page_call(self, method: str, script: str) -> None:
        lock = self._page_call_state_lock()
        with lock:
            if getattr(self, "_page_call_stopped", False):
                return
            if self._page_call_queue is None:
                self._page_call_queue = queue.Queue()
            work = self._page_call_queue
            work.put((method, script))
            if self._page_call_worker is None or not self._page_call_worker.is_alive():

                def drain() -> None:
                    while True:
                        try:
                            item = work.get(timeout=2.0)
                        except queue.Empty:
                            with lock:
                                if work.empty():
                                    if self._page_call_worker is threading.current_thread():
                                        self._page_call_worker = None
                                    return
                            continue
                        try:
                            if item is None or getattr(self, "_page_call_stopped", False):
                                return
                            call_method, call_script = item
                            win = self._window
                            if win is not None:
                                win.evaluate_js(call_script)
                        except Exception as exc:  # noqa: BLE001 -- the page may be gone already
                            LOGGER.debug("Host call %s skipped: %s", call_method, exc)
                        finally:
                            work.task_done()

                worker = threading.Thread(target=drain, name="burnrate-host-call", daemon=True)
                worker.start()
                self._page_call_worker = worker

    def call_page(self, method: str, *args) -> None:
        """Fire-and-forget ``window.burnrateHost.<method>(...)`` in FIFO order.

        Guarded so a page without the hook (or still loading) is a no-op.
        ``evaluate_js`` must not run on the WinForms UI thread, so this never
        blocks the caller and serializes calls through one worker thread to
        preserve ordering without spawning a thread per chunk.
        """
        if getattr(getattr(self, "_host", None), "unloaded", False):
            return
        if method not in HOST_PAGE_METHODS or self._window is None:
            return
        call = ", ".join(json.dumps(arg) for arg in args)
        script = (
            f"window.burnrateHost && window.burnrateHost.{method} && "
            f"window.burnrateHost.{method}({call})"
        )
        self._enqueue_page_call(method, script)

    # -- updates -----------------------------------------------------------

    @staticmethod
    def _update_module():
        try:
            return importlib.import_module("spend_app.native_update")
        except ImportError:
            return None

    def update_summary(self) -> dict:
        fallback = {"kind": "source", "current": __version__, "canAutoUpdate": False}
        module = self._update_module()
        if module is None or not hasattr(module, "update_status"):
            return fallback
        try:
            status = module.update_status()
        except Exception:
            LOGGER.debug("Update status unavailable", exc_info=True)
            return fallback
        if not isinstance(status, dict):
            return fallback
        kind = status.get("kind")
        return {
            "kind": kind if kind in {"installer", "portable", "source", "wheel"} else "source",
            "current": str(status.get("current") or __version__),
            "canAutoUpdate": bool(status.get("canAutoUpdate")),
            **({"lastError": str(status["lastError"])} if status.get("lastError") else {}),
        }

    def check_for_update(self) -> dict:
        unavailable = {
            "ok": False,
            "error": "Updates are not available in this build.",
            "current": __version__,
            "available": False,
            "version": "",
            "notes": "",
            "pageUrl": "",
            "canInstall": False,
        }
        module = self._update_module()
        if module is None or not hasattr(module, "check_for_update"):
            return unavailable
        try:
            info = module.check_for_update(timeout=10.0)
        except Exception as exc:  # noqa: BLE001 -- shown as text
            return {**unavailable, "error": str(exc) or "Could not check for updates."}
        if not isinstance(info, dict):
            return {**unavailable, "error": "Could not check for updates."}
        result = {
            "ok": info.get("ok", True) is not False,
            "current": str(info.get("current") or __version__),
            "available": bool(info.get("available")),
            "version": str(info.get("version") or ""),
            "notes": str(info.get("notes") or ""),
            "pageUrl": str(info.get("pageUrl") or ""),
            "canInstall": bool(info.get("canInstall")),
        }
        if info.get("error"):
            result["ok"] = False
            result["error"] = str(info["error"])
        self._last_update_info = dict(result)
        return result

    @staticmethod
    def _progress_payload(args: tuple, kwargs: dict) -> dict:
        raw = args[0] if args and isinstance(args[0], dict) else kwargs
        phase = (
            raw.get("phase")
            or raw.get("state")
            or (args[0] if args and isinstance(args[0], str) else "downloading")
        )
        percent = raw.get("percent")
        if percent is None and len(args) > 1:
            percent = args[1]
        if (
            isinstance(percent, bool)
            or not isinstance(percent, (int, float))
            or not math.isfinite(percent)
        ):
            percent = None
        return {"phase": str(phase), "percent": percent}

    def install_update(self) -> dict:
        module = self._update_module()
        if module is None or not hasattr(module, "install_update"):
            return {"ok": False, "error": "Updates are not available in this build."}

        def progress(*args, **kwargs) -> None:
            # setUpdate always receives a check_for_update-shaped dict; progress
            # rides along under its own key.
            base = self._last_update_info or {
                "ok": True,
                "current": __version__,
                "available": True,
                "version": "",
                "notes": "",
                "pageUrl": "",
                "canInstall": True,
            }
            self.call_page(
                "setUpdate",
                {**base, "progress": self._progress_payload(args, kwargs)},
            )

        try:
            outcome = module.install_update(progress=progress)
        except Exception as exc:  # noqa: BLE001 -- shown as text
            return {"ok": False, "error": str(exc) or "Could not install the update."}
        if outcome is False or (
            isinstance(outcome, dict) and outcome.get("ok") is False
        ):
            error = outcome.get("error") if isinstance(outcome, dict) else ""
            return {"ok": False, "error": str(error or "Could not install the update.")}
        # The installer replaces this process: leave once the reply is sent.
        threading.Timer(0.4, self.quit_app).start()
        return {"ok": True, "restarting": True}

    # -- onboarding --------------------------------------------------------

    def get_onboarding_data(self) -> dict:
        try:
            data = build_onboarding_data(self._client, demo=self._demo)
            return self._enrich_account_payload(data, fetch_remote_machines=False)
        except Exception:
            LOGGER.debug("Onboarding data failed", exc_info=True)
            return {
                "ok": False,
                "error": "The background service did not answer.",
                "tools": [],
                "apiSources": [],
                "hubConnected": False,
            }

    # -- alerts ------------------------------------------------------------

    def _fetch_alert_providers(self) -> list[dict] | None:
        """Merged providers for the alert watcher; ``None`` while unavailable.

        Reads only the quota capacity feed: alerts need remaining percentages
        and balances, not token telemetry, and must not start the service.
        """
        if self._demo:
            return None
        try:
            hud = self._client.request(
                "/api/spend/hud?" + urlencode({"machine": "all"})
            )
        except (DesktopError, OSError, RuntimeError, ValueError):
            return None
        return merge_provider_entries({"tools": []}, hud=hud)

    def save_period(self, period: str) -> dict:
        # Older pages save only a period. Keep the restored range in sync.
        if period in PERIOD_LABELS and not self.save_analytics_window(period)["ok"]:
            return {"ok": False, "error": "Could not save the selected period."}
        return {"ok": True}

    def save_dismissed_plans(self, keys: list[str]) -> dict:
        """Plan suggestions this person closed; they stay closed after a restart."""
        cleaned = _plan_keys(keys)
        if not self._prefs.update({"dismissedPlans": cleaned}):
            return {"ok": False, "error": "Could not save this choice."}
        self._dismissed_plans = cleaned
        return {"ok": True, "dismissedPlans": list(cleaned)}

    def save_primary_tool(self, key: str = "") -> dict:
        """The tool Overview leads with. An empty key goes back to choosing one automatically."""
        chosen = _tool_key(key)
        if not self._prefs.update({"primaryTool": chosen}):
            return {"ok": False, "error": "Could not save this choice.", "primaryTool": self._primary_tool}
        self._primary_tool = chosen
        return {"ok": True, "primaryTool": chosen}

    def save_provider_order(self, order: list[str]) -> dict:
        if not isinstance(order, list):
            return {"ok": False, "error": "Invalid provider order."}
        keys = list(dict.fromkeys(k.strip() for k in order if isinstance(k, str) and k.strip()))
        if order and not keys:
            return {"ok": False, "error": "Invalid provider order."}
        with self._lock:
            if keys:
                # A scoped report may omit providers. Keep their slots until explicit reset.
                visible = set(keys)
                remaining = iter(keys)
                merged = [next(remaining) if k in visible else k for k in self._provider_order]
                keys = [*merged, *remaining]
            if not self._prefs.update({"providerOrder": keys}):
                return {
                    "ok": False, "error": "Could not save provider order. Try again.",
                    "providerOrder": list(self._provider_order),
                }
            self._provider_order = keys
            return {"ok": True, "providerOrder": list(keys)}

    def set_topmost(self, enabled: bool) -> dict:
        requested = bool(enabled)
        if self._window is not None:
            try:
                _set_window_topmost(self._window, self._hwnd_getter, requested)
            except (OSError, AttributeError, RuntimeError) as exc:
                LOGGER.debug("Topmost update skipped: %s", exc)
                return {
                    "ok": False,
                    "topmost": self._topmost,
                    "error": "Could not change the window pin.",
                }
        if not self._prefs.update({"topmost": requested}):
            if self._window is not None and requested != self._topmost:
                try:
                    _set_window_topmost(self._window, self._hwnd_getter, self._topmost)
                except (OSError, AttributeError, RuntimeError):
                    LOGGER.warning("Could not restore the previous window pin.")
                    self._topmost = requested
            return {"ok": False, "topmost": self._topmost, "error": "Could not save the window pin."}
        self._topmost = requested
        return {"ok": True, "topmost": self._topmost}

    def set_auto_fade(self, enabled: bool) -> dict:
        requested = bool(enabled)
        if not self._prefs.update({"autoFade": requested}):
            return {"ok": False, "autoFade": self._auto_fade, "error": "Could not save auto-fade."}
        self._auto_fade = requested
        if self._host is not None:
            self._host.opacity.request_tick()
        return {"ok": True, "autoFade": self._auto_fade}

    @property
    def glass_enabled(self) -> bool:
        return self._glass_enabled

    @property
    def glass_lock(self) -> threading.RLock:
        return self._glass_lock

    def _glass_controller(self):
        return getattr(self._host, "glass", None)

    @property
    def glass_active(self) -> bool:
        """Glass is on the main window right now (the fade loop reads this)."""
        controller = self._glass_controller()
        return bool(controller is not None and controller.active)

    def glass_state(self) -> dict:
        """The glass state object: preference, support, what the window shows now.

        ``active`` and the failure flag are the controller's own record, so the
        page, the fade hold and the theme repaint can never disagree.
        """
        # ``rev`` is taken under the lock that serialises glass changes, so a
        # state computed later always has a higher one (the page drops stale ones).
        with self._glass_lock:
            self._glass_rev += 1
            supported, reason = native_glass.check_support()
            controller = self._glass_controller()
            active = bool(supported and controller is not None and controller.active)
            failed = bool(controller is not None and controller.failed)
            pending = bool(controller is not None and controller.pending)
            if supported and self._glass_enabled and not active:
                if failed:
                    reason = native_glass.REASON_APPLY_FAILED
                elif pending:
                    reason = native_glass.REASON_PENDING
            return native_glass.state_dict(
                self._glass_enabled, supported, active, reason, self._glass_rev
            )

    def set_glass_window(self, enabled: bool) -> dict:
        with self._glass_lock:
            requested = bool(enabled)
            if not self._prefs.update({"glassWindow": requested}):
                return {"ok": False, "glass": self.glass_state(), "error": "Could not save the glass setting."}
            self._glass_enabled = requested
            if self._host is not None:
                self._host.set_glass(self._glass_enabled)
            return {"ok": True, "glass": self.glass_state()}

    def set_idle_opacity(self, opacity: float) -> dict:
        try:
            val = float(opacity)
        except (TypeError, ValueError):
            val = 0.38
        if math.isfinite(val):
            requested = round(max(0.20, min(0.85, val)), 2)
            if not self._prefs.update({"idleOpacity": requested}):
                return {"ok": False, "idleOpacity": self._idle_opacity, "error": "Could not save idle opacity."}
            self._idle_opacity = requested
        return {"ok": True, "idleOpacity": round(self._idle_opacity, 2)}

    def set_pill_limit(self, value: str | None = None) -> dict:
        requested = normalize_pill_limit(value)
        if not self._prefs.update({PILL_LIMIT_KEY: requested}):
            return {"ok": False, "pillLimit": self._pill_limit, "error": "Could not save the pill limit."}
        self._pill_limit = requested
        self._tab_model.set_pill_limit(self._pill_limit)
        if self._window is not None:
            self._enqueue_page_call(
                "syncPillLimitFromHost",
                f"window.syncPillLimitFromHost && window.syncPillLimitFromHost({json.dumps(self._pill_limit)})",
            )
        return {"ok": True, "pillLimit": self._pill_limit}

    def share_backups(self, backups: dict | None = None) -> dict:
        """Overview worked out which tool covers a run-out. The corner pill names the same one."""
        self._tab_model.set_backups(backups)
        return {"ok": True}

    def _begin_service_start(self, *, restoring: bool = False) -> None:
        """Overlap the verified service check with a new or restored renderer."""
        if self._demo or self._smoke_test or not isinstance(self._client, NativeClient):
            return
        with self._lock:
            if self._service_start is not None or self._database_upgraded:
                return
            if self._service_ready and not restoring:
                return
            # The local service can still be healthy while its routes are
            # parked. Reuse the single verified startup probe to prepare them.
            self._service_ready = False
            pending = self._service_start = Future()

        def start():
            try:
                self._client.ensure_service()
            except BaseException as exc:  # noqa: BLE001 -- deliver every worker exit to the waiting caller
                pending.set_exception(exc)
            else:
                pending.set_result(None)

        try:
            threading.Thread(target=start, name="burnrate-service-start", daemon=True).start()
        except RuntimeError as exc:
            pending.set_exception(exc)

    def _await_service_start(self) -> None:
        # The first request must see the ordinary startup result (including
        # schema handoff errors). Never wait under the bridge or lifecycle lock.
        with self._lock:
            pending = self._service_start
        if pending is None:
            self._client.ensure_service()
            return
        try:
            pending.result()
        except DesktopError as exc:
            if exc.code == "APP-904":
                with self._lock:
                    self._database_upgraded = True
            raise
        finally:
            with self._lock:
                if self._service_start is pending:
                    self._service_start = None

    def set_ui_busy(self, busy: bool) -> dict:
        self._ui_busy = bool(busy)
        return {"ok": True}

    def _safe_snapshot(self, period: str, machine: str) -> dict | None:
        try:
            return self._client.snapshot(period, machine)
        except (DesktopError, OSError, RuntimeError, ValueError, KeyError, TypeError):
            return None

    def _safe_request(
        self, path: str, body: dict | None = None, *, client=None
    ) -> dict | None:
        target = self._client if client is None else client
        try:
            res = target.request(path, body)
            return res if isinstance(res, dict) else None
        except (DesktopError, OSError, RuntimeError, ValueError, KeyError, TypeError):
            return None

    def fetch_usage(
        self, period: str = "today", machine: str = "all", restart: bool = False, from_switch: bool = False
    ) -> dict:
        return self._refresh_usage(period, machine, restart, from_switch)

    def _refresh_tab(self) -> None:
        self._refresh_usage(self._period, tab_only=True)

    def _refresh_usage(
        self, period: str, machine: str = "all", restart: bool = False, from_switch: bool = False,
        *, tab_only: bool = False,
    ) -> dict:
        with self._refresh_state:
            # Check and claim the idle slot together. A background tick must
            # never supersede a dashboard request that already started.
            if tab_only:
                if self._await_usage_selection or not self._refresh_idle.is_set():
                    return {}
                machine = self._requested_usage_machine or self._published_usage_machine or "all"
            else:
                # A failed switch still leaves the dashboard on the requested
                # computer. Only the published machine owns retained readings.
                self._requested_usage_machine = machine or "all"
                self._await_usage_selection = False
            self._usage_request += 1
            request = self._usage_request
            self._refreshes_running += 1
            self._refresh_idle.clear()
        try:
            return self._fetch_usage(period, machine, restart, request, from_switch, tab_only=tab_only)
        finally:
            with self._refresh_state:
                self._refreshes_running -= 1
                if self._refreshes_running == 0:
                    self._refresh_idle.set()

    def _current_usage_request(self, request: int, epoch: int | None = None) -> bool:
        # A connection mutation can invalidate a reading without starting
        # another refresh. Check its epoch under the same lock as publication.
        with self._refresh_state:
            return request == self._usage_request and (epoch is None or epoch == self._view_epoch)

    def _read_for_account(self, read) -> tuple[dict, dict]:
        """One read and the view it belongs to. Refused when the connected account changed meanwhile."""
        client = self._ensure_ready()
        auth = self._quota_session_scope()
        with self._lock:
            epoch = self._view_epoch
        report = read(client)
        with self._lock:
            current = epoch == self._view_epoch
        if not current or auth != self._quota_session_scope():
            raise DesktopError("Computer connection changed. Refresh to load current usage.")
        on_hub = auth and auth[0] == "spoke" and isinstance(client, NativeClient)
        return report, {"viewEpoch": epoch} if on_hub else {}

    def fetch_plans(self, period: str = "month") -> dict:
        """Plan costs against usage for a period of their own, beside a Spend view on another one.

        Reads one report for every computer. It never reaches the tray or replaces the main refresh.
        """
        if not isinstance(period, str) or period not in PERIOD_LABELS:
            return {"ok": False, "error": "Unknown period."}

        def read(client):
            with self._bounded_read_lock:
                return client.snapshot(period, "all")

        try:
            report, scope = self._read_for_account(read)
            return {"ok": True, "report": {key: report[key] for key in _PLAN_REPORT_KEYS if key in report}, **scope}
        except DesktopError as exc:
            return {"ok": False, "error": str(exc)}
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            return {"ok": False, "error": "Could not load plan costs."}

    def service_start_state(self) -> dict:
        """What the window may say while the tracker is starting (polled by the UI).

        ``updating`` is true only when the desktop has positively identified its own
        service as starting *and* the stored schema is older than this build's, so the
        window never calls an ordinary slow load an update.
        """
        state_fn = getattr(self._client, "start_state", None)
        if not callable(state_fn):
            return {"waiting": False, "updating": False}
        state = state_fn()
        if not isinstance(state, dict):
            return {"waiting": False, "updating": False}
        return {
            "waiting": bool(state.get("waiting")),
            "updating": bool(state.get("updating")),
        }

    def _wait_for_refresh(self, timeout: float) -> bool:
        """Block until no refresh is running (True), or ``timeout`` passes (False)."""
        return self._refresh_idle.wait(timeout)

    def _local_spoke_sync_meta(self, report: dict) -> dict | None:
        """Read lightweight local spoke sync metadata without blocking healthy polls."""
        db_path = self._db_path()
        if self._demo or db_path is None or not db_path.is_file():
            return None
        from spend_app.connection_secrets import MACHINE_TOKEN_VAULT_REF, read_vault_secret
        from spend_app.db import connect_readonly
        from spend_app.hub_origin import hub_origin
        from spend_app.setup_wizard import (
            _safe_resolve_hub_url,
            normalize_spoke_sync_error,
            read_setup_state,
        )
        from spend_app.sync import pending_sync_badge
        from spend_app.sync_backoff import spoke_sync_backoff_status, token_fingerprint

        try:
            with connect_readonly(db_path, busy_timeout_ms=1000) as conn:
                state = read_setup_state(conn)
                role = str(state.get("role") or "local")
                spoke = state.get("spokeConfig") or {}
                if role != "spoke" or not spoke.get("enabled"):
                    return {
                        "role": "local" if role == "spoke" else role,
                        "lastSyncAt": None,
                        "lastError": None,
                        "pendingEvents": 0,
                        "nextRetrySeconds": None,
                        "circuitOpen": False,
                        "failing": False,
                    }
                raw_hub = (
                    str(spoke.get("credentialOrigin") or spoke.get("hubUrl") or "").strip()
                    or _safe_resolve_hub_url()
                )
                resolved_hub = ""
                if raw_hub:
                    try:
                        resolved_hub = hub_origin(raw_hub)
                    except ValueError:
                        resolved_hub = raw_hub.rstrip("/")
                pending = pending_sync_badge(conn, hub_url=resolved_hub or None)
        except (OSError, RuntimeError, ValueError, TypeError, sqlite3.Error):
            return None

        last_error = normalize_spoke_sync_error(spoke.get("lastSyncError"))
        tok = ""
        if spoke.get("enabled") and not spoke.get("requiresHubSignIn"):
            tok = str(spoke.get("token") or "").strip()
            if not tok:
                tok = (
                    read_vault_secret(
                        db_path,
                        MACHINE_TOKEN_VAULT_REF,
                        vault=self._resolve_vault(),
                    )
                    or ""
                ).strip()
        if tok:
            backoff = spoke_sync_backoff_status(
                db_path,
                hub_url=resolved_hub or None,
                token_fingerprint=token_fingerprint(tok),
            )
        else:
            backoff = {
                "consecutiveFailures": 0,
                "circuitOpen": False,
                "nextRetryAt": None,
                "nextRetrySeconds": None,
                "lastError": None,
            }
        if last_error is None and backoff.get("lastError") is not None:
            last_error = normalize_spoke_sync_error(backoff["lastError"])
        circuit_open = bool(backoff.get("circuitOpen"))
        failing = bool(last_error) or circuit_open
        sync_meta: dict = {
            "role": "spoke",
            "lastSyncAt": spoke.get("lastSyncAt"),
            "lastError": last_error,
            **pending,
            "nextRetrySeconds": backoff.get("nextRetrySeconds"),
            "circuitOpen": circuit_open,
            "failing": failing,
        }
        # Only query /api/spend/freshness when sync already looks degraded so healthy
        # 15s usage polls incur zero extra HTTP latency.
        if failing or report.get("scope") == "local-fallback":
            fresh = self._safe_request("/api/spend/freshness")
            live_sync = fresh.get("sync") if isinstance(fresh, dict) else None
            if isinstance(live_sync, dict):
                merged = dict(sync_meta)
                if "pendingEvents" in live_sync:
                    merged.pop("pendingEventsCapped", None)
                for key in (
                    "lastSyncAt",
                    "ageSeconds",
                    "lastError",
                    "pendingEvents",
                    "pendingEventsCapped",
                    "nextRetryAt",
                    "nextRetrySeconds",
                    "circuitOpen",
                    "failing",
                ):
                    if key in live_sync:
                        merged[key] = live_sync[key]
                sync_meta = merged
        return sync_meta

    def _read_tab_usage(self, period: str, machine: str, query: str, *, require_period: bool):
        # The tab draws today's spend and live limits. Weekly burn, window
        # tokens and usage-only cards belong to the dashboard.
        report = self._client.snapshot(period, machine) if require_period and period != "today" else None
        try:
            today = self._client.snapshot("today", machine)
        except (DesktopError, OSError, RuntimeError, ValueError, KeyError, TypeError) as exc:
            # A database handoff stops all reads, even if the service goes
            # away before a second request could report the restart code.
            if period == "today" or (isinstance(exc, DesktopError) and exc.code == "APP-904"):
                raise
            today = None
        if today and today.get("period", "today") != "today":
            today = None
        if period == "today":
            report = today
        elif report is None and (not today or not _matching_usage(today, machine, today)
                                 or today.get("scope") == "local-fallback" or today.get("hubCached")):
            report = self._client.snapshot(period, machine)

        hud = self._safe_request("/api/spend/hud?" + query)
        if hud and hud.get("ok") is False:
            hud = None
        if period != "today" and report is None:
            # Conflicting origins need the selected report as the authority.
            # Older, unlabelled quota cards also take their name from its
            # tools, even on days with no usage.
            cards = (hud or {}).get("capacity")
            if not isinstance(cards, list):
                with self._lock:
                    cards = self._quota_capacity.get((machine, today.get("scope", "")), [])
            if ((hud and not _matching_usage(today, machine, hud))
                    or any(isinstance(c, dict) and not (c.get("title") or c.get("providerName")) for c in cards)):
                report = self._client.snapshot(period, machine)
            else:
                report = today
        if not report or (report.get("scope") != "unavailable" and not _matching_usage(report, machine, report)):
            raise DesktopError("The tracker returned an invalid usage result.")
        # Only the validated Today snapshot may supply spend, never a total
        # left on the fallback report.
        inputs = {k: report[k] for k in ("period", "scope", "localMachineId", "tools") if k in report}
        return inputs, _matching_usage(report, machine, today), None, _matching_usage(report, machine, hud), None

    def _fetch_usage(
        self, period: str, machine: str, restart: bool, request: int, from_switch: bool,
        *, rotated_scope: tuple | None = None, tab_only: bool = False,
    ) -> dict:
        use_period = period if period in PERIOD_LABELS else "today"
        use_machine = machine or "all"
        if self._database_upgraded:
            # A newer BURNRATE version owns the database. Every poll reports the same plain
            # state, without spawning a service that would only exit with the handoff status.
            return {"ok": False, "code": "APP-904", "error": format_error("APP-904")}
        if tab_only:
            with self._lock:
                initial_epoch = self._view_epoch
        auth_scope = self._quota_session_scope()
        with self._lock:
            if tab_only and not self._current_usage_request(request, initial_epoch):
                return {}
            previous = self._quota_auth_scope
            unverified_machine = (
                tab_only and use_machine != "all" and isinstance(previous, _ConnectionScope)
                and not previous.same_account(auth_scope)
            )
            if auth_scope != previous:
                self._view_epoch += 1
                # If the local metadata read was busy, keep the identity to
                # verify on the next poll, but discard the old readings.
                if not unverified_machine or auth_scope is not None:
                    self._quota_auth_scope = auth_scope
                self._usage_extras = None
                self._quota_capacity.clear()
                self._published_usage_machine = None
            if unverified_machine or (rotated_scope is not None and rotated_scope != auth_scope):
                message = "Computer connection changed. Refresh to load current usage."
                if tab_only:
                    with self._refresh_state:
                        if request != self._usage_request:
                            return {}
                        if unverified_machine and auth_scope is not None:
                            # A computer ID belongs to one account. Wait for
                            # the dashboard to choose a scope on the new one.
                            self._requested_usage_machine = None
                            self._await_usage_selection = True
                    self._published_usage_machine = None
                    self._tab_model.publish_error(message, None, retain_providers=False)
                return {"ok": False, "error": message}
            if restart or auth_scope is None:
                self._view_epoch += 1
                self._usage_extras = None
            if tab_only:
                # A subsequent range switch needs fresh, complete readings.
                self._usage_extras = None
                # A spoke can get a different origin for each period, even if
                # Today and the HUD agree. Also confirm a pending machine switch.
                require_period = (
                    not auth_scope or auth_scope[0] not in ("hub", "local", "standalone")
                    or (self._requested_usage_machine is not None and self._published_usage_machine != use_machine)
                )
            epoch = self._view_epoch
            need_ensure = (restart or not self._service_ready) and not self._database_upgraded
        try:
            if need_ensure:
                self._await_service_start()
                refreshed_scope = (
                    self._quota_session_scope() if auth_scope is None else auth_scope
                )
                with self._lock:
                    self._service_ready = True
                    if auth_scope is None:
                        auth_scope = refreshed_scope
                        self._quota_auth_scope = auth_scope
            if restart and not self._demo:
                with self._lock:
                    self._health_cache = None
                self._safe_request("/api/spend/quotas/refresh", {})
            query = urlencode({"machine": use_machine})
            native = isinstance(self._client, NativeClient) and not self._demo

            def read_usage():
                with self._bounded_read_lock:
                    if tab_only:
                        return self._read_tab_usage(use_period, use_machine, query, require_period=require_period)
                    # Always read the selected period for the dashboard. A quick
                    # switch can reuse supporting readings for 20 seconds.
                    report = self._client.snapshot(use_period, use_machine)
                    scope = self._usage_scope(auth_scope, use_machine, report)
                    with self._lock:
                        cached = self._usage_extras if from_switch and not restart else None
                    if (cached and cached.scope == scope and time.monotonic() - cached.at < _RANGE_TTL
                            and cached.hud and cached.hud_usage
                            and not report.get("hubCached") and report.get("ok") is not False):
                        today, week = cached.today, cached.week
                        if use_period == "today":
                            today = {key: report.get(key) for key in _DAY_FIELDS}
                        elif use_period == "week":
                            week = {"tools": report.get("tools")}
                        # Keep the newest reading without renewing the lifetime of
                        # the other period or the quota readings.
                        with self._lock:
                            if self._usage_extras is cached:
                                self._usage_extras = cached._replace(today=today, week=week)
                        return report, today, week, cached.hud, cached.hud_usage

                    def matching(data):
                        return _matching_usage(report, use_machine, data)

                    today = report if use_period == "today" else matching(self._safe_snapshot("today", use_machine))
                    week = report if use_period == "week" else matching(self._safe_snapshot("week", use_machine))
                    hud = matching(self._safe_request("/api/spend/hud?" + query))
                    # Older local services ignore the selector and return the full report.
                    usage_query = query + "&fields=windowTokens" if native else query
                    hud_usage = matching(self._safe_request("/api/spend/hud/usage?" + usage_query))
                    with self._lock:
                        self._usage_extras = None
                        if (auth_scope is not None and auth_scope == self._quota_auth_scope
                                and today and week and report.get("ok") is not False
                                and not any(value.get("hubCached") for value in (report, today, week))
                                and today.get("scope") == week.get("scope") == report.get("scope")
                                and report.get("scope") not in ("local-fallback", "unavailable")):
                            # Keep only the fields used by provider cards and the tray.
                            day_inputs = {key: today.get(key) for key in _DAY_FIELDS}
                            week_inputs = {"tools": week.get("tools")}
                            # Quota reads can still be warming on the first Cloud
                            # poll. Allow previews, but retry missing data on click.
                            self._usage_extras = _UsageExtras(
                                scope, time.monotonic(), day_inputs, week_inputs,
                                hud if hud and isinstance(hud.get("capacity"), list) and not hud.get("hubCached") else None,
                                hud_usage if hud_usage and not hud_usage.get("hubCached") else None,
                            )
                    return report, today, week, hud, hud_usage

            if native:
                from concurrent.futures import ThreadPoolExecutor

                # Overlap connections with the serialized bounded reads.
                with ThreadPoolExecutor(max_workers=1) as pool:
                    fut_conns = pool.submit(self._safe_request, "/api/connections")
                    report, today_report, week_report, hud, hud_usage = read_usage()
                    conns_res = fut_conns.result()
            else:
                report, today_report, week_report, hud, hud_usage = read_usage()
                conns_res = self._safe_request("/api/connections") if not self._demo else None
            connections = (conns_res or {}).get("connections")
            if not isinstance(connections, list):
                connections = None
            current_scope = self._quota_session_scope()
            if auth_scope != current_scope:
                # A scheduled device key renewal can finish mid-read. Drop
                # the entire result and read once with the new credentials,
                # only for the same signed-in computer and owner session.
                if (rotated_scope is None and isinstance(auth_scope, _ConnectionScope)
                        and auth_scope.renewed_by(current_scope)):
                    with self._lock:
                        latest = self._current_usage_request(request, epoch)
                    if latest:
                        return self._fetch_usage(use_period, use_machine, False, request, False,
                                                 rotated_scope=current_scope, tab_only=tab_only)
                raise DesktopError("Computer connection changed. Refresh to load current usage.")
            with self._lock:
                if tab_only and not self._current_usage_request(request, epoch):
                    return {}
                capacity, quota_status = self._resolve_quota_capacity(
                    use_machine, report.get("scope", ""), hud,
                    can_reuse=auth_scope is not None and epoch == self._view_epoch,
                )
                provider_order = list(self._provider_order)
            self._decorate_usage(report, use_machine, today_report, week_report, hud, hud_usage,
                                 connections, capacity, quota_status, provider_order, tab_only=tab_only)
            with self._lock:
                if self._current_usage_request(request, epoch):
                    self._tab_model.publish_report(report, today_report=today_report)
                    self._published_usage_machine = use_machine
            result = {"ok": True, "report": report}
            if auth_scope and auth_scope[0] == "spoke" and isinstance(self._client, NativeClient):
                result["viewEpoch"] = epoch
            return result
        except DesktopError as exc:
            message, code = str(exc), exc.code
            if code == "APP-901":
                with self._lock:
                    self._service_ready = False
            elif code == "APP-904":
                # A newer version owns the database: this window can only ask for a restart.
                # Remember it so every poll reports the same state instead of respawning a
                # service that would exit with the handoff status again.
                with self._lock:
                    self._service_ready = False
                    self._database_upgraded = True
            error = {"ok": False, "error": message, "code": code}
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            message, code = "Could not refresh usage. Retry shortly.", None
            error = {"ok": False, "error": message}
        if self._current_usage_request(request):
            current_scope = self._quota_session_scope()
            with self._lock:
                if not self._current_usage_request(request, epoch):
                    return error
                same_scope = use_machine == self._published_usage_machine and auth_scope == current_scope
                if not same_scope:
                    self._published_usage_machine = None
                self._tab_model.publish_error(message, code, retain_providers=same_scope)
        return error

    @staticmethod
    def _usage_scope(auth_scope, machine, report):
        # A warm read across midnight must not carry yesterday's
        # Today counters into a new local calendar day.
        stamp = parse_utc(report.get("to") or report.get("generatedAt"))
        timezone = report.get("timezone") or "UTC"
        try:
            day = stamp.astimezone(ZoneInfo(timezone)).date() if stamp else None
        except (ZoneInfoNotFoundError, TypeError, ValueError):
            day = stamp.date() if stamp else None
        return (auth_scope, machine, report.get("scope"), report.get("localMachineId"), timezone, day)

    def _decorate_usage(self, report, use_machine, today_report, week_report, hud, hud_usage,
                        connections, capacity, quota_status, provider_order, *, tab_only=False):
        report["quotaStatus"] = quota_status
        report["providers"] = merge_provider_entries(
            report,
            hud={"capacity": capacity},
            hud_usage=hud_usage,
            today_report=today_report,
            week_report=week_report,
            provider_order=provider_order,
            connections=connections,
            local_machine_id=report.get("localMachineId") or "local",
            machine=use_machine,
        )
        report["providersAuthoritative"] = True
        if tab_only:
            return
        if not self._demo and (
            use_machine in ("all", report.get("localMachineId") or "local")
            or report.get("scope") == "local-fallback"
        ):
            codex = next((row for row in report["providers"] if row["key"] == "codex"), None)
            if codex is not None:
                speed = configured_codex_speed(connections)
                if speed is not None:
                    codex["configuredSpeed"] = speed
        activity = (hud or {}).get("activity")
        if not isinstance(activity, list):
            activity = _demo_activity() if self._demo and hud is not None else []
        report["activity"] = activity
        today_total = (today_report or {}).get("total")
        if isinstance(today_total, dict):
            report["todayTotal"] = today_total
            # Overview always shows today, whichever period Spend is on.
            report["today"] = {"total": today_total, "series": today_report.get("series") or []}
        else:
            report.pop("todayTotal", None)
            report.pop("today", None)
        if not self._demo and not isinstance(report.get("sync"), dict):
            sync_meta = self._local_spoke_sync_meta(report)
            if sync_meta is not None:
                report["sync"] = sync_meta

    def preview_range(self, epoch: int, machine: str, period: str, summary: bool = False) -> dict:
        """Warm one visible desktop range without ever publishing it to the tray.

        Only hub-only reads may bypass the foreground lock. Failure, including a
        session change, is a cache miss. Never queue previews behind one another.
        """
        if (self._demo or self._database_upgraded or not isinstance(self._client, NativeClient)
                or not isinstance(period, str) or period not in (ANALYTICS_WINDOWS if summary else PERIOD_LABELS)
                or not self._preview_lock.acquire(blocking=False)):
            return {}
        try:
            auth = self._quota_session_scope()
            with self._lock:
                cached = self._usage_extras
                if (not auth or auth[0] != "spoke" or epoch != self._view_epoch
                        or not cached or cached.scope[:2] != (auth, machine)
                        or cached.scope[2] not in ("all-computers", "computer")
                        or time.monotonic() - cached.at >= _RANGE_TTL):
                    return {}
                order = list(self._provider_order)
                previous_capacity = self._quota_capacity.get((machine, cached.scope[2]))
            if summary:
                key = period
                query = urlencode({"window": key, "tool": "all", "machine": machine, "hub_only": "true"})
                data = self._client.request("/api/spend/summary?" + query)
                if (data.get("ok") is False or data.get("selectedMachine") != machine
                        or not isinstance(data.get("window"), dict) or data["window"].get("key") != key
                        or data.get("scope") in ("unavailable", "local-fallback") or data.get("hubCached")):
                    return {}
                if data.get("generatedAt"):
                    stamp = {"to": data["generatedAt"], "timezone": data.get("displayTimezone")}
                    if self._usage_scope(auth, machine, stamp)[-2:] != cached.scope[-2:]:
                        return {}
                result = {"summary": data}
            else:
                report = self._client.snapshot(period, machine, hub_only=True)
                if (report.get("ok") is False or report.get("period") != period or report.get("machine") != machine
                        or report.get("hubCached") or self._usage_scope(auth, machine, report) != cached.scope):
                    return {}
                connections = (self._safe_request("/api/connections") or {}).get("connections")
                capacity = cached.hud["capacity"] if cached.hud else (previous_capacity or [])
                status = "fresh" if cached.hud else ("stale" if capacity else "unavailable")
                self._decorate_usage(
                    report, machine, report if period == "today" else cached.today,
                    report if period == "week" else cached.week, cached.hud, cached.hud_usage,
                    connections, capacity, status, order,
                )
                result = {"report": report}
            if auth != self._quota_session_scope():
                return {}
            with self._lock:
                remaining = _RANGE_TTL - (time.monotonic() - cached.at)
                if epoch != self._view_epoch or self._usage_extras is not cached or remaining <= 0:
                    return {}
            return {**result, "ttlMs": int(remaining * 1000)}
        except (DesktopError, OSError, RuntimeError, ValueError, KeyError, TypeError):
            return {}
        finally:
            self._preview_lock.release()

    def _quota_session_scope(self) -> tuple | None:
        """Use persisted connection metadata so a changed hub cannot inherit capacity."""
        db_path = self._db_path()
        if self._demo or db_path is None:
            return ("local",)
        if not db_path.is_file():
            return None
        from spend_app.config import resolve_hub_url
        from spend_app.db import connect_readonly
        from spend_app.setup_wizard import read_setup_state

        try:
            with connect_readonly(db_path, busy_timeout_ms=1000) as conn:
                state = read_setup_state(conn)
            spoke = state.get("spokeConfig") or {}
            account = state.get("account") or {}
            hub = (resolve_hub_url() or spoke.get("hubUrl")) if spoke.get("enabled") else None
            return _ConnectionScope(
                state.get("role"),
                hub,
                spoke.get("credentialGeneration"),
                account.get("machineId"),
                spoke.get("ownerSessionRenewAfter") or spoke.get("ownerSessionExpiresAt") or account.get("connectedAt"),
                account.get("username") or account.get("email"),
            )
        except (OSError, RuntimeError, ValueError, TypeError, sqlite3.Error):
            return None

    def _resolve_quota_capacity(
        self, machine: str, scope: str, hud: dict | None, *, can_reuse: bool
    ) -> tuple[list[dict], str]:
        hud = hud or {}
        capacity = hud.get("capacity")
        hud_scope = hud.get("scope")
        if scope == "unavailable":
            return [], "unavailable"
        key = (machine, scope)
        if (
            isinstance(capacity, list)
            and hud.get("ok") is not False
            and (hud_scope == scope or (not hud_scope and scope != "local-fallback"))
        ):
            if hud.get("hubCached"):
                return capacity, "stale"
            if can_reuse:
                self._quota_capacity[key] = capacity
            return capacity, "fresh"
        if can_reuse and self._quota_capacity.get(key):
            return self._quota_capacity[key], "stale"
        return [], "unavailable"

    def _clear_quota_cache(self) -> None:
        with self._lock:
            self._view_epoch += 1
            self._quota_capacity.clear()
            self._usage_extras = None
            self._published_usage_machine = None
            self._tab_model.publish_report({"providers": [], "quotaStatus": "unavailable"})


    # H9 analytics
    # pywebview uses positional parameter names in generated JavaScript.
    # A parameter named "window" shadows window.pywebview before dispatch.
    def save_analytics_window(self, window_key: str) -> dict:
        win = normalize_analytics_window(window_key)
        mapped_period = period_for_analytics_window(win)
        period = mapped_period if mapped_period in PERIOD_LABELS else self._period
        if not self._prefs.update({"analyticsWindow": win, "period": period}):
            return {"ok": False, "error": "Could not save the selected range."}
        self._analytics_window = win
        self._period = period
        return {"ok": True, "analyticsWindow": self._analytics_window, "period": self._period}

    def fetch_analytics_summary(
        self, window_key: str = "1d", tool: str = "all", machine: str = "all",
        include_health: bool = True, *, window: str | None = None,
    ) -> dict:
        use_window = normalize_analytics_window(window_key if window is None else window)
        use_tool = str(tool or "all").strip() or "all"
        use_machine = str(machine or "all").strip() or "all"
        try:
            client = self._ensure_ready()
            query = urlencode(
                {"window": use_window, "tool": use_tool, "machine": use_machine}
            )
            if include_health is False:
                # Spend has its own selected-window coverage. Diagnostics
                # reads historical health separately, when it is opened.
                with self._bounded_read_lock:
                    summary = client.request("/api/spend/summary?" + query)
                health = None
            elif isinstance(client, NativeClient):
                cached_health: dict | None = None
                use_cached_health = False
                now_mono = time.monotonic()
                with self._lock:
                    if self._health_cache is not None and (now_mono - self._health_cache[0]) < 30.0:
                        cached_health = self._health_cache[1]
                        use_cached_health = True
                if use_cached_health:
                    with self._bounded_read_lock:
                        summary = client.request("/api/spend/summary?" + query)
                    health = cached_health
                else:
                    from concurrent.futures import ThreadPoolExecutor

                    # /api/spend/health is unbounded; serialize only /api/spend/summary.
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        fut_health = pool.submit(self._safe_request, "/api/spend/health", client=client)
                        with self._bounded_read_lock:
                            summary = client.request("/api/spend/summary?" + query)
                        health = fut_health.result()
                    if health is not None:
                        with self._lock:
                            self._health_cache = (time.monotonic(), health)
            else:
                with self._bounded_read_lock:
                    summary = client.request("/api/spend/summary?" + query)
                health = self._safe_request("/api/spend/health", client=client)
            return {"ok": True, "summary": summary, "health": health}
        except DesktopError as exc:
            return {"ok": False, "error": str(exc)}
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            return {"ok": False, "error": "Could not load analytics summary."}

    def fetch_entity_detail(
        self, kind: str, key: str, window_key: str = "1d", machine: str = "all", tool: str = "",
        *, window: str | None = None,
    ) -> dict:
        use_kind = str(kind or "").strip().lower()
        use_key = str(key or "").strip()
        if use_kind not in {"model", "tool"} or not use_key:
            return {"ok": False, "error": "Invalid analytics entity."}
        use_window = normalize_analytics_window(window_key if window is None else window)
        use_machine = str(machine or "all").strip() or "all"
        use_tool = str(tool or "").strip() if use_kind == "model" else ""
        if use_tool == "all":
            use_tool = ""
        params = {"kind": use_kind, "key": use_key, "window": use_window, "machine": use_machine}
        if use_tool:
            params["tool"] = use_tool
        try:
            client = self._ensure_ready()
            entity = client.request("/api/spend/entity?" + urlencode(params))
            if use_tool and (not isinstance(entity, dict) or entity.get("selectedTool") != use_tool):
                return {"ok": False, "error": "Detail for this tool profile is unavailable."}
            return {"ok": True, "entity": entity}
        except DesktopError as exc:
            return {"ok": False, "error": str(exc)}
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            return {"ok": False, "error": "Could not load detail view."}

    def fetch_runs(self, query: dict | None = None) -> dict:
        """Recorded runs and projects behind one Spend figure."""
        try:
            path = "/api/spend/runs?" + _runs_query(query)
            report, scope = self._read_for_account(lambda client: client.request(path))
            if not isinstance(report, dict) or not isinstance(report.get("runs"), list):
                return {"ok": False, "error": "Could not load run history."}
            return {"ok": True, "report": report, **scope}
        except DesktopError as exc:
            return {"ok": False, "error": str(exc)}
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            return {"ok": False, "error": "Could not load run history."}

    def fetch_workloads(self, query: dict | None = None) -> dict:
        from spend_app.workload_desktop import desktop_report

        try:
            with self._workload_lock:
                return desktop_report(self, query or {})
        except (DesktopError, OSError, RuntimeError, ValueError, KeyError, TypeError, sqlite3.Error):
            return {"ok": False, "error": "Could not load workload history. Refresh and try again."}

    def fetch_changes(self, query: dict | None = None) -> dict:
        """The period on screen against the same stretch before it."""
        try:
            path = "/api/spend/changes?" + _changes_query(query)
            report, scope = self._read_for_account(lambda client: client.request(path))
            if not isinstance(report, dict) or not isinstance(report.get("change"), dict):
                return {"ok": False, "error": "Could not load what changed."}
            return {"ok": True, "report": report, **scope}
        except DesktopError as exc:
            return {"ok": False, "error": str(exc)}
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            return {"ok": False, "error": "Could not load what changed."}

    def get_settings_data(self) -> dict:
        try:
            client = self._ensure_ready()
            connections = client.request("/api/connections")
            machines = client.request("/api/machines")
            setup = client.request("/api/setup/state")
            payload = {
                "ok": True,
                "connections": connections.get("connections") or [],
                "machines": machines.get("machines") or [],
                "setup": setup.get("setup") or {},
                "hubAvailable": bool(setup.get("hubAvailable", False)),
                "directory": directory(),
            }
            return self._enrich_account_payload(payload, fetch_remote_machines=True)
        except DesktopError as exc:
            out = {"ok": False, "error": str(exc)}
            if getattr(exc, "code", None):
                out["code"] = exc.code
            return out
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            return {"ok": False, "code": "APP-901", "error": format_error("APP-901")}

    def browse_location(self, kind: str = "") -> str:
        if self._window is None:
            return ""
        prev_busy = self._ui_busy
        self._ui_busy = True
        try:
            if getattr(self._window, "is_win32", False) is True:
                from spend_app import win32_webview as webview
            else:
                import webview

            dialog_type = (
                webview.FileDialog.OPEN
                if kind in {"sqlite", "opencode", "zcode"}
                else webview.FileDialog.FOLDER
            )
            selected = self._window.create_file_dialog(dialog_type)
            if selected and len(selected) > 0:
                return str(selected[0])
        except (OSError, AttributeError, RuntimeError) as exc:
            LOGGER.debug("File dialog skipped: %s", exc)
        finally:
            self._ui_busy = prev_busy
        return ""

    def _fresh_profile_revision(self, source: str, profile: str) -> int | None:
        fresh = self._client.request("/api/connections")
        item = next(
            (
                c
                for c in (fresh.get("connections") or [])
                if c.get("source") == source
            ),
            None,
        )
        if item is None:
            return None
        profiles = item.get("profiles")
        if isinstance(profiles, list):
            prof = next(
                (p for p in profiles if isinstance(p, dict) and p.get("key") == profile),
                None,
            )
            if prof is not None:
                return int(prof.get("revision") or 0)
            if profile != "default":
                return None
        return int(item.get("revision") or 0)

    def _run_connection_mutation(
        self,
        source: str,
        mutation_key: str,
        body: dict,
        *,
        profile: str | None = None,
        retry_409: bool = True,
        fallback_error: str = "Could not update connection.",
    ) -> tuple[dict | None, dict | None]:
        if self._demo:
            return None, {
                "ok": False,
                "error": "Settings changes are disabled in demo mode.",
            }
        mutation = self._mutations.setdefault(
            mutation_key, SourceMutation(self._client)
        )
        affects_capacity = body.get("operation") in {"connect", "disable", "add_profile", "remove_profile"}
        try:
            res = mutation.send(body)
            self._mutations.pop(mutation_key, None)
            if affects_capacity:
                self._clear_quota_cache()
            return (res if isinstance(res, dict) else {}), None
        except DesktopError as exc:
            if retry_409 and exc.status_code == 409 and profile is not None:
                try:
                    fresh_rev = self._fresh_profile_revision(source, profile)
                except DesktopError as reload_exc:
                    self._mutations.pop(mutation_key, None)
                    return None, {"ok": False, "error": str(reload_exc)}
                except (
                    OSError,
                    AttributeError,
                    RuntimeError,
                    ValueError,
                    KeyError,
                    TypeError,
                ) as reload_exc:
                    LOGGER.debug("Optional UI call skipped: %s", reload_exc)
                    fresh_rev = None
                if fresh_rev is not None:
                    retry_body = dict(body)
                    retry_body["revision"] = fresh_rev
                    try:
                        res = mutation.send(retry_body)
                        self._mutations.pop(mutation_key, None)
                        if affects_capacity:
                            self._clear_quota_cache()
                        return (res if isinstance(res, dict) else {}), None
                    except DesktopError as retry_exc:
                        if (
                            retry_exc.status_code is not None
                            and 400 <= retry_exc.status_code < 500
                        ):
                            self._mutations.pop(mutation_key, None)
                        return None, {"ok": False, "error": str(retry_exc)}
                    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
                        return None, {"ok": False, "error": fallback_error}
            if exc.status_code is not None and 400 <= exc.status_code < 500:
                self._mutations.pop(mutation_key, None)
            return None, {"ok": False, "error": str(exc)}
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            return None, {"ok": False, "error": fallback_error}

    def _mutate_profile(
        self,
        source: str,
        profile: str,
        operation: str,
        revision: int,
        *,
        extra: dict | None = None,
        fallback_error: str,
    ) -> tuple[dict | None, dict | None]:
        target_profile = str(profile or "default")
        body = {
            "source": source,
            "profile": target_profile,
            "operation": operation,
            "revision": int(revision or 0),
            **(extra or {}),
        }
        return self._run_connection_mutation(
            source,
            f"{source}:{target_profile}",
            body,
            profile=target_profile,
            retry_409=True,
            fallback_error=fallback_error,
        )

    def connect_source(
        self,
        source: str,
        is_api: bool,
        value: str,
        revision: int = 0,
        profile: str = "default",
    ) -> dict:
        _res, err = self._mutate_profile(
            source,
            profile,
            "connect",
            revision,
            extra={
                "mode": "api" if is_api else "manual",
                ("secret" if is_api else "location"): value,
            },
            fallback_error="Could not connect source.",
        )
        return err if err is not None else {"ok": True}

    def disconnect_source(
        self, source: str, revision: int = 0, profile: str = "default"
    ) -> dict:
        _res, err = self._mutate_profile(
            source,
            profile,
            "disable",
            revision,
            fallback_error="Could not disconnect source.",
        )
        return err if err is not None else {"ok": True}

    def add_profile(
        self,
        source: str,
        candidate_id: str = "",
        location: str = "",
        name: str = "",
    ) -> dict:
        body: dict = {"source": source, "operation": "add_profile"}
        clean_cand = str(candidate_id or "").strip()
        if clean_cand:
            body["candidateId"] = clean_cand
        else:
            body["location"] = str(location or "")
        clean_name = str(name or "").strip()
        if clean_name:
            body["name"] = clean_name
        res, err = self._run_connection_mutation(
            source,
            f"{source}:add",
            body,
            profile=None,
            retry_409=False,
            fallback_error="Could not add profile.",
        )
        if err is not None:
            return err
        return {"ok": True, "connection": (res or {}).get("connection") or {}}

    def rename_profile(
        self, source: str, profile: str, name: str, revision: int = 0
    ) -> dict:
        res, err = self._mutate_profile(
            source,
            profile,
            "rename_profile",
            revision,
            extra={"name": str(name or "").strip()},
            fallback_error="Could not rename profile.",
        )
        if err is not None:
            return err
        return {"ok": True, "connection": (res or {}).get("connection") or {}}

    def remove_profile(
        self, source: str, profile: str, revision: int = 0
    ) -> dict:
        res, err = self._mutate_profile(
            source,
            profile,
            "remove_profile",
            revision,
            fallback_error="Could not remove profile.",
        )
        if err is not None:
            return err
        return {
            "ok": True,
            "disabled": bool((res or {}).get("disabled")),
            "removed": bool((res or {}).get("removed")),
        }

    def dismiss_candidate(self, source: str, candidate_id: str) -> dict:
        body = {
            "source": source,
            "operation": "dismiss_candidate",
            "candidateId": str(candidate_id or "").strip(),
        }
        res, err = self._run_connection_mutation(
            source,
            f"{source}:dismiss",
            body,
            profile=None,
            retry_409=False,
            fallback_error="Could not dismiss candidate.",
        )
        if err is not None:
            return err
        return {"ok": True, "dismissed": bool((res or {}).get("dismissed", True))}
