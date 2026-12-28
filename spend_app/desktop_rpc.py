"""Messages between the two bundled WebView2 documents and their own bridges."""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

LOGGER = logging.getLogger(__name__)
# Never expose the bridge object, a generic script executor or Python attributes.
DASHBOARD = frozenset(
    (
        "get_initial_state",
        "set_theme",
        "publish_effective_theme",
        "set_close_to_tray",
        "set_close_to_tab",
        "set_hide_from_taskbar",
        "set_low_quota_alerts",
        "open_external",
        "quit_app",
        "check_for_update",
        "install_update",
        "get_onboarding_data",
        "save_period",
        "save_dismissed_plans",
        "save_primary_tool",
        "save_provider_order",
        "set_topmost",
        "set_auto_fade",
        "set_glass_window",
        "set_idle_opacity",
        "set_pill_limit",
        "share_backups",
        "set_ui_busy",
        "fetch_usage",
        "fetch_plans",
        "service_start_state",
        "preview_range",
        "save_analytics_window",
        "fetch_analytics_summary",
        "fetch_entity_detail",
        "fetch_runs",
        "fetch_workloads",
        "fetch_changes",
        "get_settings_data",
        "browse_location",
        "connect_source",
        "disconnect_source",
        "add_profile",
        "rename_profile",
        "remove_profile",
        "dismiss_candidate",
        "minimize_window",
        "show_tab",
        "close_window",
        "begin_resize",
        "get_setup_scan",
        "run_setup_scan",
        "get_setup_progress",
        "set_setup_consent",
        "set_setup_consents",
        "complete_onboarding",
        "defer_onboarding",
        "open_sample_data",
        "open_logs_folder",
        "get_recovery_notice",
        "dismiss_recovery_notice",
        "show_recovery_file",
        "get_notification_settings",
        "set_notification_kind",
        "get_project_targets",
        "set_project_target",
        "send_test_notification",
        "get_diagnostics_report",
        "trigger_sync",
        "set_hud_mini",
        "set_hud_density",
        "copy_image_to_clipboard",
        "get_usage_coverage",
        "get_diagnostics_data",
        "get_week_share_data",
        "get_setup_check",
        "get_plan_settings",
        "change_plan",
        "confirm_suggested_plan",
        "restart_service",
        "hotkey_state",
        "set_quick_peek_hotkey",
        "run_diagnostics_health",
        "run_diagnostics_repair",
        "export_support_bundle",
        "save_runs",
        "connect_all_detected",
        "get_comparison_rates",
        "refresh_pricing",
        "set_account_email",
        "dismiss_email_prompt",
        "sign_in",
        "create_account",
        "sign_out",
        "change_password",
        "cloud_register_start",
        "cloud_register_verify",
        "cloud_login",
        "cloud_create_pairing_code",
        "cloud_redeem_pairing_code",
        "cloud_password_reset_request",
        "cloud_password_reset_confirm",
        "cloud_email_change_request",
        "cloud_email_change_confirm",
        "cloud_delete_account",
        "list_computers",
        "remove_computer",
    )
)
TAB = frozenset(
    (
        "get_state",
        "open_full",
        "refresh_now",
        "set_pill_limit",
        "begin_drag",
        "press",
        "set_focus",
        "expand",
        "collapse",
    )
)
MAX_MESSAGE = 16 * 1024 * 1024


def document(source: str, *, tab: bool) -> str:
    """Add the compatibility API before any page code, after the document CSP."""
    head, sep, tail = source.partition("<script>")
    if not sep or "Content-Security-Policy" not in head:
        raise ValueError("Expected a bundled myBurnRate document")
    methods = sorted(TAB if tab else DASHBOARD)
    script = Path(__file__).with_name("desktop_rpc.js").read_text(encoding="utf-8")
    if "</script" in script.lower():
        raise ValueError("Unexpected script delimiter")
    return (
        head
        + sep
        + script.replace("/*METHODS*/[]", json.dumps(methods))
        + "</script>"
        + sep
        + tail
    )


class Dispatcher:
    """Accept only messages from the active view, with increasing request IDs.

    Validate and reserve on the UI thread. Data access never runs in a COM
    callback. Results go to the original controller even if a page was rebuilt.
    """

    def __init__(self, bridge, *, tab: bool, reply, drag):
        self._bridge = bridge
        self._tab = tab
        self._methods = TAB if tab else DASHBOARD
        self._reply = reply
        self._drag = drag
        self.view = self._last = 0
        self._slots = threading.BoundedSemaphore(48)

    def bind(self, view: int):
        self.view = view
        self._last = 0

    def accept(self, view: int, data: bytes):
        if not view or view != self.view or len(data) > MAX_MESSAGE:
            return
        try:
            value = json.loads(data)
        except (ValueError, RecursionError):
            return
        if not isinstance(value, dict):
            return
        if not self._tab and value == {"action": "drag"}:
            self._drag()
            return
        message, op, args = value.get("id"), value.get("method"), value.get("args")
        if (
            type(message) is not int
            or not self._last < message < 2**53
            or not isinstance(op, str)
            or op not in self._methods
            or not isinstance(args, list)
            or len(args) > 20
        ):
            return
        self._last = message
        if not self._slots.acquire(blocking=False):
            self._reply(view, json.dumps({"id": message, "ok": False}))
            return

        def invoke():
            try:
                if view != self.view:
                    return
                try:
                    result = getattr(self._bridge, op)(*args)
                    body = json.dumps(
                        {"id": message, "ok": True, "result": result},
                        allow_nan=False,
                        separators=(",", ":"),
                    )
                except Exception as error:  # noqa: BLE001 -- do not log arguments, form data, or answers
                    LOGGER.warning(
                        "Desktop call %s failed (%s)", op, type(error).__name__
                    )
                    body = json.dumps({"id": message, "ok": False})
                self._reply(view, body)
            finally:
                self._slots.release()

        try:
            threading.Thread(target=invoke, daemon=True, name="myBurnRate-view").start()
        except RuntimeError:
            self._slots.release()
            self._reply(view, json.dumps({"id": message, "ok": False}))
