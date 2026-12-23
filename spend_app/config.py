from __future__ import annotations

import importlib
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from dotenv import dotenv_values, load_dotenv


ROOT = Path(__file__).resolve().parents[1]
APP_DIR_NAME = "BURNRATE"
BUILTIN_HUB_MODULE = "spend_app._build_config"
HUB_URL_ENV = "BURNRATE_HUB_URL"
CLOUD_URL_ENV = "BURNRATE_CLOUD_URL"
DEFAULT_CLOUD_URL = "https://api.myburnrate.io"
_SECURITY_ENV = {
    HUB_URL_ENV, CLOUD_URL_ENV, "BURNRATE_ALLOWED_HOSTS", "BURNRATE_ALLOWED_ORIGINS",
    "BURNRATE_ALLOW_ADMIN_BEARER", "BURNRATE_TRUSTED_PROXIES", "SPEND_DATABASE_PATH",
    "BURNRATE_REQUIRE_SIGNED_NATIVE", "BURNRATE_ACCESS_TOKEN", "BURNRATE_SETUP_TOKEN",
    "BURNRATE_NATIVE_THUMBPRINTS",
    "BURNRATE_CENTRAL_SERVER", "BURNRATE_CLOUD_SERVER", "BURNRATE_CLOUD_DATA_ROOT",
    "BURNRATE_RESEND_API_KEY", "BURNRATE_DATA_ROOT", "BURNRATE_TEST_HOSTS",
    "BURNRATE_TRUSTED_MACHINE_IDS",
}

LOCAL_INGEST_INTERVAL_SECONDS = 15
ADMIN_INGEST_INTERVAL_MINUTES = 15
# Quota job tick. Each lane decides whether it is due on a tick (see
# spend_app.quotas.LANE_CADENCE); external endpoints are never called on
# every tick.
QUOTA_POLL_SECONDS = 15
ACTIVITY_POLL_SECONDS = 4


def local_timezone_name() -> str:
    """IANA name of this computer's timezone, or "UTC" when undetectable.

    Every "today" surface counts since local midnight, so an unset
    SPEND_TIMEZONE must resolve to the machine's own zone. Defaulting to
    UTC instead shifted the day boundary by the user's offset: an evening
    in New York showed only the usage after 00:00Z (20:00 local).
    """
    try:
        from tzlocal import get_localzone_name

        name = get_localzone_name()
    except (ImportError, KeyError, OSError, RuntimeError, ValueError):
        return "UTC"
    if not isinstance(name, str) or not name:
        return "UTC"
    try:
        ZoneInfo(name)
    except (KeyError, ValueError):
        return "UTC"
    return name


def default_timezone() -> str:
    """Configured IANA timezone: SPEND_TIMEZONE when set, else this machine's."""
    configured = os.getenv("SPEND_TIMEZONE", "").strip()
    return configured if configured else local_timezone_name()


def dashboard_enabled() -> bool:
    """Report the legacy display preference without exposing any browser UI."""
    return os.getenv("BURNRATE_ENABLE_DASHBOARD", "").strip().lower() in {"1", "true", "yes"}


def demo_mode() -> bool:
    """``burnrate demo``: made-up data, and nothing on this computer is read or moved."""
    return os.getenv("BURNRATE_DEMO") == "1"


def local_app_data() -> Path:
    configured = os.getenv("LOCALAPPDATA")
    if configured:
        return Path(configured)
    if os.name == "nt":
        return Path.home() / "AppData" / "Local"
    xdg = os.getenv("XDG_DATA_HOME")
    if xdg:
        return Path(xdg)
    return Path.home() / ".local" / "share"


def default_app_dir() -> Path:
    """Where this computer's database, settings and logs live (BURNRATE_DATA_ROOT overrides)."""
    override = os.getenv("BURNRATE_DATA_ROOT", "").strip()
    return Path(override) if override else local_app_data() / APP_DIR_NAME


def default_database_path() -> Path:
    override = os.getenv("SPEND_DATABASE_PATH")
    if override:
        return Path(override)
    if os.getenv("BURNRATE_DEV") == "1":
        return ROOT / "data" / "spend" / "spend.db"
    return default_app_dir() / "spend.db"


def default_logs_path() -> Path:
    if os.getenv("BURNRATE_DEV") == "1":
        return ROOT / "logs"
    return default_app_dir() / "logs"


@dataclass(frozen=True)
class Settings:
    database_path: Path
    pricing_path: Path
    anthropic_admin_key: str | None
    openai_admin_key: str | None
    timezone: str
    cache_hit_threshold: float
    over_routing_token_ceiling: int
    local_ingest_interval_seconds: int = LOCAL_INGEST_INTERVAL_SECONDS
    admin_ingest_interval_minutes: int = ADMIN_INGEST_INTERVAL_MINUTES
    quota_poll_seconds: int = QUOTA_POLL_SECONDS
    activity_poll_seconds: int = ACTIVITY_POLL_SECONDS
    logs_path: Path = field(default_factory=default_logs_path)


# The plan checks: everything Settings -> Sources can turn on and off (setup_checks.CONSENT_SWITCHES).
SOURCE_SWITCHES = (
    "BURNRATE_ENABLE_ZAI_QUOTA", "BURNRATE_ENABLE_OPENCODE_GO_QUOTA", "BURNRATE_ENABLE_MUSE_QUOTA",
    "BURNRATE_ENABLE_AGY_QUOTA", "BURNRATE_ENABLE_TRAYCER_CLI",
)
# What a plan check without a value of its own does. "ask": a new installation, so it waits until the
# person turns it on. "on": an installation from 0.6.42 or earlier, where it was on and stays on.
# load_user_env finds out once and keeps the answer in the settings file. A database made by a new
# installation says so under the same name in app_meta, for the day the settings file is gone.
PLAN_CHECKS_ENV = "BURNRATE_PLAN_CHECKS"
PLAN_CHECKS_KEY = "plan_checks"
# The desktop app tells its service which settings file it uses. With SPEND_DATABASE_PATH set, or with
# BURNRATE_DATA_ROOT inside the file, the service would otherwise save its switches in another one.
SETTINGS_FILE_ENV = "BURNRATE_SETTINGS_FILE"
# The files load_user_env read, the one that counts first.
_SETTINGS_FILES: list[Path] = []
# Names whose value came from a settings file, not from the environment the person set.
_FROM_SETTINGS_FILE: set[str] = set()


def settings_file() -> Path:
    """The file the settings are read from and saved in."""
    return _SETTINGS_FILES[0] if _SETTINGS_FILES else default_app_dir() / ".env"


def _saved_settings() -> dict[str, str]:
    saved: dict[str, str] = {}
    for path in reversed(_SETTINGS_FILES or [settings_file()]):
        saved.update({name: value for name, value in dotenv_values(path).items() if value is not None})
    return saved


def _database_says(path: Path) -> tuple[str, bool]:
    """"ask" for a database a new installation made, "on" for an earlier one, and whether that is certain."""
    try:
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=2)) as database:
            if database.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='app_meta'").fetchone() is None:
                return "ask", False
            keys = {key for key, in database.execute(
                "SELECT key FROM app_meta WHERE key IN (?, 'schema_version')", (PLAN_CHECKS_KEY,))}
            # Without a version it is still being made, and says which kind it is when that is done.
            return ("on", True) if keys == {"schema_version"} else ("ask", PLAN_CHECKS_KEY in keys)
    except (OSError, ValueError, sqlite3.Error):
        # A damaged database is not a new installation: losing limits without a word is the worse mistake.
        return "on", False


def _find_plan_checks() -> tuple[str, bool]:
    """What PLAN_CHECKS_ENV should say here, and whether that is certain enough to keep."""
    def has_data(path: Path) -> bool:
        try:
            return path.stat().st_size > 0
        except OSError:
            return False

    places = (default_database_path(), default_app_dir() / "spend.db", settings_file().parent / "spend.db")
    earlier = next((path for path in places if has_data(path)), None)
    if earlier is not None:
        # The app and its service can both be on their first start. Each keeps the answer before it
        # makes a database, so with a database there the file is worth a second look.
        kept = _saved_settings().get(PLAN_CHECKS_ENV)
        return (kept, True) if kept else _database_says(earlier)
    # A database kept somewhere else can be on a drive that is not connected now, and it can be an earlier
    # installation's. So the answer is only for this run. A new database says itself that it is new.
    return "ask", default_database_path().parent == settings_file().parent


def new_installation_asks(*, certain: bool = False) -> bool:
    """Whether this is a new installation, which asks first. ``certain``: not only for this run, the file says so too."""
    def says_ask(settings) -> bool:
        return settings.get(PLAN_CHECKS_ENV, "").strip().lower() == "ask"

    return not demo_mode() and says_ask(os.environ) and (not certain or says_ask(_saved_settings()))


def _keep_line(name: str, value: str) -> bool:
    """Add one line at the end of the settings file. Appended, so two first starts cannot cut each other's file."""
    try:
        settings_file().parent.mkdir(parents=True, exist_ok=True)
        with settings_file().open("ab+") as file:
            if file.seek(0, os.SEEK_END):
                file.seek(-1, os.SEEK_END)
                if file.read(1) not in (b"\n", b"\r"):
                    file.write(b"\n")
            file.write(f"{name}={value}\n".encode())
        return True
    except OSError:
        return False


def load_user_env() -> None:
    """Load per-user settings from the data root; called by the service and CLI entrypoints."""
    if "PYTEST_CURRENT_TEST" in os.environ:
        return
    first = not _SETTINGS_FILES
    if first:
        _SETTINGS_FILES.append(Path(os.getenv(SETTINGS_FILE_ENV, "").strip() or default_app_dir() / ".env"))
    env_file = settings_file()
    given = dict(os.environ)
    load_dotenv(env_file, override=False)
    # Up to 0.6.42 the service kept its own file next to the database.
    beside_data = default_app_dir() / ".env"
    if first and beside_data != env_file and beside_data.is_file():
        _SETTINGS_FILES.append(beside_data)
        load_dotenv(beside_data, override=False)
    if not os.environ.get(PLAN_CHECKS_ENV, "").strip():
        found, certain = _find_plan_checks()
        os.environ[PLAN_CHECKS_ENV] = found
        # Without certainty a program this one starts is not told, so it looks for itself.
        if certain and PLAN_CHECKS_ENV not in _saved_settings() and not _keep_line(PLAN_CHECKS_ENV, found):
            given[PLAN_CHECKS_ENV] = found  # it cannot read this in the file, so it has to be told
    if os.name != "nt":
        try:
            os.chmod(env_file.parent, 0o700)
            os.chmod(env_file, 0o600)
        except OSError:
            pass
    saved = _saved_settings()
    if first:
        # A source stays off when it is off in either place. An update hands the new app the
        # environment of the old one, which can still say 1 for a source switched off since.
        for key in SOURCE_SWITCHES:
            if saved.get(key, "").strip().lower() in {"0", "false", "no", "off"}:
                os.environ[key] = saved[key]
    # An app that started this one hands on the settings it read, so the same value counts as saved too.
    _FROM_SETTINGS_FILE.update(
        name for name, value in os.environ.items() if name not in given or saved.get(name) == value
    )


def saved_environment() -> dict[str, str]:
    """This process's environment for a program it starts, with the settings file as it is now.

    The service saves a switch in the file. An inherited value wins over the file, so handing on
    the one read at start would turn a source back on that was switched off since.
    """
    environment = {name: value for name, value in os.environ.items() if name not in _FROM_SETTINGS_FILE}
    if _FROM_SETTINGS_FILE:
        environment.update({
            name: value for name, value in _saved_settings().items() if name in _FROM_SETTINGS_FILE
        })
    return environment


def builtin_hub_url() -> str:
    """Return the build-time hub origin from ``spend_app._build_config``, or ``""``."""
    try:
        mod = importlib.import_module(BUILTIN_HUB_MODULE)
    except ImportError:
        return ""
    raw = str(getattr(mod, "BUILTIN_HUB_URL", "") or "").strip()
    if not raw:
        return ""
    parsed = urlsplit(raw)
    try:
        port = parsed.port
    except ValueError:
        raise ValueError("Built-in hub address must be an https:// origin.") from None
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or "@" in parsed.netloc
        or parsed.netloc.endswith(":")
        or port == 0
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Built-in hub address must be an https:// origin.")
    return f"https://{parsed.netloc.lower()}"


def cloud_hub_url() -> str:
    """Return the hosted myBurnRate Cloud API origin (overridable via BURNRATE_CLOUD_URL)."""
    override = os.getenv(CLOUD_URL_ENV, "").strip()
    if override:
        from spend_app.hub_origin import hub_origin

        return hub_origin(override)
    return DEFAULT_CLOUD_URL


def cloud_offered() -> bool:
    """Whether signing in to myBurnRate Cloud may be offered to someone who has no account.

    The built-in address is not in service, so Cloud shows up only where its
    address was set on purpose.
    """
    return bool(os.getenv(CLOUD_URL_ENV, "").strip())


def resolve_hub_url() -> str:
    """Return the configured hub origin: ``BURNRATE_HUB_URL`` override, then built-in."""
    load_user_env()
    override = os.getenv(HUB_URL_ENV, "").strip()
    if override:
        from spend_app.hub_origin import hub_origin

        return hub_origin(override)
    return builtin_hub_url()


def load_settings(env_path: Path | None = None) -> Settings:
    load_user_env()
    for key, value in dotenv_values(env_path or ROOT / ".env").items():
        if value is not None and key.upper() not in _SECURITY_ENV:
            os.environ.setdefault(key, value)
    return Settings(
        database_path=default_database_path(),
        pricing_path=Path(os.getenv("SPEND_PRICING_PATH", ROOT / "pricing")),
        anthropic_admin_key=os.getenv("ANTHROPIC_ADMIN_KEY") or None,
        openai_admin_key=os.getenv("OPENAI_ADMIN_KEY") or None,
        timezone=default_timezone(),
        cache_hit_threshold=float(os.getenv("CACHE_HIT_THRESHOLD", "0.75")),
        over_routing_token_ceiling=int(os.getenv("OVER_ROUTING_TOKEN_CEILING", "40000")),
        local_ingest_interval_seconds=int(
            os.getenv(
                "SPEND_LOCAL_INGEST_INTERVAL_SECONDS",
                str(LOCAL_INGEST_INTERVAL_SECONDS),
            )
        ),
        admin_ingest_interval_minutes=int(
            os.getenv(
                "SPEND_ADMIN_INGEST_INTERVAL_MINUTES",
                os.getenv(
                    "SPEND_INGEST_INTERVAL_MINUTES",
                    str(ADMIN_INGEST_INTERVAL_MINUTES),
                ),
            )
        ),
        quota_poll_seconds=int(os.getenv("SPEND_QUOTA_POLL_SECONDS", str(QUOTA_POLL_SECONDS))),
        activity_poll_seconds=int(
            os.getenv("SPEND_ACTIVITY_POLL_SECONDS", str(ACTIVITY_POLL_SECONDS))
        ),
        logs_path=default_logs_path(),
    )
