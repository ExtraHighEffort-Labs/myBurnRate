"""Integration access policy (Release A contract 4.4, task A01).

Every credential-bearing or network lane is classified BEFORE any credential
is read or any request is transmitted:

- ``local`` — passive local files/stores and provider-emitted snapshots, and
  the two command-line tools BURNRATE starts (``agy`` and Traycer). Files are
  permitted; the two tools need their switch. They contact their own servers
  with their own sign-ins, which BURNRATE never reads.
- ``configured`` — a dedicated API credential the user explicitly configured
  for this application (admin keys in the BURNRATE environment). Permitted
  when the credential exists; documented interface only.
- ``opt-in-native`` — quota reads using credentials stored by another tool.
  Setup asks for them and Settings persists changes in the per-user ``.env``.
  These requests identify as BURNRATE. Claude's sign-in is never reused.

The three native lanes, ``agy`` and Traycer are the plan checks. On a new
installation a plan check waits: without a yes nothing of the tool's sign-in is
read, nothing is started and nothing is sent. An installation from 0.6.42 or
earlier keeps them on unless they were turned off. ``config.load_user_env``
tells the two apart for the service, the CLI and the desktop app.

Policy is checked by :func:`authorize` before collectors touch credentials;
a denied lane returns an actionable reason and never performs I/O.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from enum import Enum

from spend_app.config import PLAN_CHECKS_ENV

APP_IDENTITY = "burnrate"


class Lane(str, Enum):
    LOCAL = "local"
    CONFIGURED = "configured"
    OPT_IN_NATIVE = "opt-in-native"


@dataclass(frozen=True)
class LanePolicy:
    key: str
    lane: Lane
    description: str
    allowed_hosts: tuple[str, ...] = ()
    consent_env: str | None = None
    # A plan check: it borrows another tool's sign-in or command, so a new installation asks first.
    plan_check: bool = False


# Shipped lane registry. Hosts are exact suffix allowlists; a lane must never
# contact a host outside its list.
LANES: dict[str, LanePolicy] = {
    "claude_statusline_snapshot": LanePolicy(
        "claude_statusline_snapshot", Lane.LOCAL,
        "Reads an explicitly enabled BURNRATE-owned Claude status-line quota snapshot.",
        consent_env="BURNRATE_ENABLE_CLAUDE_STATUSLINE",
    ),
    "codex_local_telemetry": LanePolicy(
        "codex_local_telemetry",
        Lane.LOCAL,
        "Reads rate-limit snapshots from local Codex session logs.",
    ),
    "grok_local_billing": LanePolicy(
        "grok_local_billing",
        Lane.LOCAL,
        "Reads the billing snapshot the Grok CLI writes to its local log.",
    ),
    "traycer_profile": LanePolicy(
        "traycer_profile",
        Lane.LOCAL,
        "Invokes the locally installed Traycer CLI for provider quota snapshots.",
        consent_env="BURNRATE_ENABLE_TRAYCER_CLI",
        plan_check=True,
    ),
    "antigravity_cli": LanePolicy(
        "antigravity_cli",
        Lane.LOCAL,
        "Runs `agy usage --json` for the Antigravity quota windows. agy contacts "
        "Google with its own sign-in.",
        consent_env="BURNRATE_ENABLE_AGY_QUOTA",
        plan_check=True,
    ),
    "antigravity_quota_rpc": LanePolicy(
        "antigravity_quota_rpc",
        Lane.LOCAL,
        "Reads the quota summary from the local Antigravity language server on "
        "127.0.0.1 using its ephemeral CSRF token; never an external host.",
        allowed_hosts=("127.0.0.1",),
    ),
    "muse_quota_endpoint": LanePolicy(
        "muse_quota_endpoint",
        Lane.OPT_IN_NATIVE,
        "Queries the Muse Code key/usage endpoint using the locally stored "
        "Muse Code session token.",
        allowed_hosts=("api.meta.ai",),
        consent_env="BURNRATE_ENABLE_MUSE_QUOTA",
        plan_check=True,
    ),
    "openrouter_credits": LanePolicy(
        "openrouter_credits",
        Lane.CONFIGURED,
        "Official OpenRouter credits endpoint with the dedicated "
        "OPENROUTER_MANAGEMENT_KEY (never an inference key).",
        allowed_hosts=("openrouter.ai",),
    ),
    "deepseek_balance": LanePolicy(
        "deepseek_balance",
        Lane.CONFIGURED,
        "Official DeepSeek balance endpoint with the key connected for it in "
        "myBurnRate or DEEPSEEK_BALANCE_KEY (never a key another tool stores).",
        allowed_hosts=("api.deepseek.com",),
    ),
    "openai_admin": LanePolicy(
        "openai_admin",
        Lane.CONFIGURED,
        "Official OpenAI usage/cost APIs with the configured OPENAI_ADMIN_KEY.",
        allowed_hosts=("api.openai.com",),
    ),
    "anthropic_admin": LanePolicy(
        "anthropic_admin",
        Lane.CONFIGURED,
        "Official Anthropic usage/cost APIs with the configured ANTHROPIC_ADMIN_KEY.",
        allowed_hosts=("api.anthropic.com",),
    ),
    "zai_quota_endpoint": LanePolicy(
        "zai_quota_endpoint",
        Lane.OPT_IN_NATIVE,
        "Z.AI quota endpoint reusing the Coding Plan key stored by OpenCode, ZCode or glm-acp-agent.",
        allowed_hosts=("api.z.ai",),
        consent_env="BURNRATE_ENABLE_ZAI_QUOTA",
        plan_check=True,
    ),
    "opencode_go_quota": LanePolicy(
        "opencode_go_quota",
        Lane.OPT_IN_NATIVE,
        "OpenCode Go usage endpoint reusing the OpenCode Console key stored by OpenCode.",
        allowed_hosts=("opencode.ai",),
        consent_env="BURNRATE_ENABLE_OPENCODE_GO_QUOTA",
        plan_check=True,
    ),
}

# Every opt-in lane has its switch there (setup_checks.CONSENT_SWITCHES).
OFF_REASON = "Turned off. Switch it on in Settings → Sources."
WAITING_REASON = "Waiting for your OK. Turn it on in Settings → Sources."
_YES, _NO = {"1", "true", "yes", "on"}, {"0", "false", "no", "off"}


def not_turned_on(row: dict) -> bool:
    """True for a limit row that only says its check is not turned on, on the computer that stored it."""
    if row.get("unit") != "unavailable":
        return False
    reason = str(row.get("label") or "").partition(" \u2014 ")[2]
    return reason.startswith((WAITING_REASON, "Turned off"))


class PolicyDenied(PermissionError):
    """Raised before any credential read or network transmission."""


def asks_first(environ: dict[str, str] | None = None) -> bool:
    """Whether a plan check without a value of its own waits here for the person's yes.

    Only an installation that is known to be from 0.6.42 or earlier does not ask.
    """
    source = environ if environ is not None else os.environ
    return source.get(PLAN_CHECKS_ENV, "").strip().lower() != "on"


def check_state(lane_key: str, *, environ: dict[str, str] | None = None) -> str:
    """A plan check is "on", "off", or "waiting" when nobody has answered yet."""
    policy = LANES[lane_key]
    source = environ if environ is not None else os.environ
    value = source.get(policy.consent_env or "")
    answer = (value or "").strip().lower()
    if answer in _YES:
        return "on"
    if answer in _NO:
        return "off"
    if asks_first(source):
        return "waiting"
    # Up to 0.6.42 a value that is neither left agy and Traycer on and turned the other three off.
    return "on" if value is None or policy.lane is Lane.LOCAL else "off"


def hands_off(lane_key: str, *, environ: dict[str, str] | None = None) -> bool:
    """No yes on an installation that asks first, so not even what stays on this PC is looked at."""
    return asks_first(environ) and check_state(lane_key, environ=environ) != "on"


def authorize(lane_key: str, *, environ: dict[str, str] | None = None) -> tuple[bool, str | None]:
    """Check a lane against policy WITHOUT performing any I/O.

    Returns ``(allowed, reason)``. ``reason`` is None when allowed and an
    actionable user-facing message otherwise (never an exception class name).
    """
    policy = LANES.get(lane_key)
    if policy is None:
        return False, f"unknown integration lane: {lane_key}"
    if policy.plan_check:
        state = check_state(lane_key, environ=environ)
        if state == "on":
            return True, None
        if state == "waiting":
            return False, WAITING_REASON
        if policy.lane is Lane.LOCAL:
            return False, "Turned off in Settings → Sources (" + str(policy.consent_env) + "=0)."
        return False, OFF_REASON
    if policy.lane is Lane.LOCAL and policy.consent_env:
        source = environ if environ is not None else os.environ
        enabled = source.get(policy.consent_env, "").strip().lower() in _YES
        return enabled, None if enabled else "Optional status-line snapshot is disabled. Enable " + policy.consent_env + " explicitly to use it."
    if policy.lane is Lane.LOCAL:
        return True, None
    if policy.lane is Lane.CONFIGURED:
        return True, None
    return False, "no consent path is defined for this lane"


def require(lane_key: str, *, environ: dict[str, str] | None = None) -> None:
    allowed, reason = authorize(lane_key, environ=environ)
    if not allowed:
        raise PolicyDenied(reason or f"integration lane {lane_key} is not permitted")


def assert_allowed_host(lane_key: str, host: str) -> None:
    """Guard the wire: a lane may only talk to its allowlisted hosts."""
    policy = LANES.get(lane_key)
    if policy is None:
        raise PolicyDenied(f"unknown integration lane: {lane_key}")
    if host not in policy.allowed_hosts:
        raise PolicyDenied(
            f"integration lane {lane_key} is restricted to {', '.join(policy.allowed_hosts) or 'no hosts'}"
        )


def identity_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Headers that identify BURNRATE on every permitted outbound call."""
    return {"User-Agent": f"{APP_IDENTITY}/quota", **(extra or {})}
