"""A new installation asks before it uses another tool's sign-in or command. An updated one keeps what it had.

The five plan checks are Z.AI, OpenCode Go, Muse, agy and Traycer. Up to 0.6.42 they started seconds
after the first start. Every start here is a real process with its own home folder and made-up sign-ins.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from spend_app import integration_policy as policy
from spend_app import limits, quotas, setup_checks
from spend_app.api import create_app
from spend_app.config import PLAN_CHECKS_ENV, SOURCE_SWITCHES, Settings
from spend_app.db import connect, initialize, upsert_quota
from tests_spend.local_client_fixture import local_client

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ("zai", "opencode_go", "muse", "agy", "traycer")
LINES_OF_0642 = "BURNRATE_ENABLE_ZAI_QUOTA=1\nBURNRATE_ENABLE_OPENCODE_GO_QUOTA=1\nBURNRATE_ENABLE_MUSE_QUOTA=1\n"
SETUP = {"X-BURNRATE-Request": "1", "Origin": "http://testserver"}
WAITING = "Waiting for your OK. Turn it on in Settings → Sources."


# ---------------------------------------------------------------- which kind of installation this is

START = """
import json, os, sys
from pathlib import Path
from spend_app import config
from spend_app.db import initialize
config.load_user_env()
settings = config.load_settings()
if "makes a database" in sys.argv:  # what the service does
    from spend_app.setup_checks import mark_new_installation
    initialize(settings.database_path)
    mark_new_installation(settings.database_path)
if "burnrate init" in sys.argv:
    initialize(settings.database_path)
from spend_app.setup_checks import consent_state, write_consent
if "says yes to Muse" in sys.argv:
    write_consent({"muse": True})
if "says no to Muse" in sys.argv:
    write_consent({"muse": False})
print(json.dumps({
    "checks": {item["key"]: "on" if item["enabled"] else "waiting" if item["waiting"] else "off" for item in consent_state()},
    "hands on": dict(config.saved_environment(), **{config.SETTINGS_FILE_ENV: str(config.settings_file())}),
}))
"""


def every(answer: str, **but: str) -> dict:
    return {**dict.fromkeys(CHECKS, answer), **but}


class Computer:
    """One person's PC: its own home, and the folder myBurnRate keeps its data in."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.data = home / "BURNRATE"
        self.settings = self.data / ".env"
        self.database = self.data / "spend.db"
        self.env = {name: value for name, value in os.environ.items()
                    if not name.startswith(("BURNRATE_", "SPEND_", "PYTEST_", "XDG_", "OPENCODE", "Z_AI", "MUSE", "OPENAI_", "ANTHROPIC_"))}
        self.env |= dict.fromkeys(("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"), str(home))
        self.env |= {"PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8", "SPEND_TIMEZONE": "UTC"}
        # The commands of the computer that runs the tests are not this person's.
        self.env["PATH"] = os.pathsep.join(folder for folder in os.environ["PATH"].split(os.pathsep)
                                           if not any(shutil.which(tool, path=folder) for tool in ("agy", "traycer")))

    def start(self, *what: str, env: dict | None = None, **given: str) -> dict:
        done = subprocess.run([sys.executable, "-c", START, *what], env=(env or self.env) | given, capture_output=True,
                              text=True, encoding="utf-8", timeout=120, cwd=self.home)
        assert done.returncode == 0, done.stderr[-3000:]
        return json.loads(done.stdout.splitlines()[-1])

    def used_0642(self, settings: str | None = LINES_OF_0642, database: bool = True) -> None:
        self.data.mkdir(exist_ok=True)
        if settings is not None:
            self.settings.write_text(settings, encoding="utf-8")
        if database:
            initialize(self.database)

    def lines(self) -> list[str]:
        return self.settings.read_text(encoding="utf-8").splitlines()


@pytest.fixture
def pc(tmp_path) -> Computer:
    return Computer(tmp_path)


def test_a_new_installation_waits_and_says_so_in_its_settings_file(pc):
    assert pc.start()["checks"] == every("waiting")
    assert pc.lines() == ["BURNRATE_PLAN_CHECKS=ask"]
    # The next start finds the line. It is not written again and nothing else is added.
    assert pc.start("makes a database")["checks"] == every("waiting")
    assert pc.start()["checks"] == every("waiting")
    assert pc.lines() == ["BURNRATE_PLAN_CHECKS=ask"]


@pytest.mark.parametrize("first", ["the app", "the service"])
def test_who_starts_first_does_not_matter(pc, first):
    # Only the service makes the database. The app hands its environment on to the service it starts.
    order = [(), ("makes a database",)] if first == "the app" else [("makes a database",), ()]
    given = None
    for what in order:
        started = pc.start(*what, env=given)
        assert started["checks"] == every("waiting")
        given = started["hands on"] if first == "the app" else None
    assert pc.start("says yes to Muse")["checks"] == every("waiting", muse="on")
    assert pc.start()["checks"] == every("waiting", muse="on")


def test_a_service_that_makes_its_database_during_the_apps_first_look_is_not_an_earlier_installation(pc, monkeypatch):
    """Both on their first start: the app has read the settings file, then the service writes it and makes a database."""
    from spend_app import config

    monkeypatch.setattr(config, "_SETTINGS_FILES", [pc.settings])
    monkeypatch.setattr(config, "default_app_dir", lambda: pc.data)
    monkeypatch.setenv("SPEND_DATABASE_PATH", str(pc.database))
    pc.used_0642(settings="BURNRATE_PLAN_CHECKS=ask\n")
    assert config._find_plan_checks() == ("ask", True)


@pytest.mark.parametrize(("settings", "database", "expected"), [
    pytest.param(LINES_OF_0642, True, every("on"), id="as 0.6.42 left it"),
    pytest.param(LINES_OF_0642.replace("ZAI_QUOTA=1", "ZAI_QUOTA=0") + "BURNRATE_ENABLE_AGY_QUOTA=0\n", True,
                 every("on", zai="off", agy="off"), id="two turned off"),
    pytest.param(None, True, every("on"), id="settings file deleted"),
    pytest.param("BURNRATE_NO_UPDATE_CHECK=1\n" + LINES_OF_0642 + "BURNRATE_ENABLE_TRAYCER_CLI=0", True,
                 every("on", traycer="off"), id="own lines, no last line break"),
    pytest.param("BURNRATE_ENABLE_ZAI_QUOTA=1\nBURNRATE_ENABLE_OPENCODE_GO_QUOTA=1\n", True, every("on"), id="as 0.6.10 left it"),
    pytest.param("BURNRATE_NO_UPDATE_CHECK=1\r\n", True, every("on"), id="own settings file only"),
])
def test_an_installation_from_before_keeps_what_it_had(pc, settings, database, expected):
    pc.used_0642(settings, database)
    before = pc.lines() if settings else []
    assert pc.start("makes a database")["checks"] == expected
    assert pc.lines() == [*before, "BURNRATE_PLAN_CHECKS=on"]
    assert pc.start()["checks"] == expected
    # Settings still turns one off, and the next start keeps that.
    assert pc.start("says no to Muse")["checks"] == expected | {"muse": "off"}
    assert pc.start()["checks"] == expected | {"muse": "off"}


@pytest.mark.parametrize(("answer", "says"), [("0", "off"), ("1", "on")])
def test_a_settings_file_alone_is_not_an_earlier_installation(pc, answer, says):
    """privacy.md tells a careful person to write this file before the first start, and lists the names in this order."""
    pc.used_0642(LINES_OF_0642.replace("=1", f"={answer}"), database=False)
    answered = every("waiting", zai=says, opencode_go=says, muse=says)
    assert pc.start("makes a database")["checks"] == answered
    assert pc.start()["checks"] == answered
    assert pc.lines()[-1] == "BURNRATE_PLAN_CHECKS=ask"


def test_a_moved_database_is_found(pc, tmp_path):
    other = tmp_path / "other drive"
    other.mkdir()
    initialize(other / "spend.db")
    assert pc.start(SPEND_DATABASE_PATH=str(other / "spend.db"))["checks"] == every("on")


@pytest.mark.parametrize("named_in", ["the environment", "the settings file"])
@pytest.mark.parametrize("settings", ["BURNRATE_NO_UPDATE_CHECK=1\n", "BURNRATE_ENABLE_ZAI_QUOTA=1\nBURNRATE_ENABLE_OPENCODE_GO_QUOTA=1\n", LINES_OF_0642],
                         ids=["own lines only", "as 0.6.10 left it", "as 0.6.42 left it"])
def test_a_drive_that_is_not_connected_at_the_first_start_after_the_update_costs_nothing(pc, tmp_path, settings, named_in):
    drive = tmp_path / "other drive"
    moved = {"SPEND_DATABASE_PATH": str(drive / "spend.db")} if named_in == "the environment" else {}
    if not moved:
        settings += f"BURNRATE_DATA_ROOT={drive.as_posix()}\n"
    pc.used_0642(settings, database=False)
    before = pc.lines()
    app = pc.start(**moved)
    assert app["checks"]["agy"] == app["checks"]["traycer"] == "waiting"  # nothing says yet that it was on
    assert pc.lines() == before  # and nothing is kept that is not certain
    drive.mkdir()
    initialize(drive / "spend.db")
    # The app is still open and starts its service again: the service looks for itself.
    assert pc.start("makes a database", env=app["hands on"])["checks"] == every("on")
    assert pc.start(**moved)["checks"] == every("on")
    assert pc.lines() == [*before, "BURNRATE_PLAN_CHECKS=on"]
    with sqlite3.connect(drive / "spend.db") as database:
        assert database.execute("SELECT 1 FROM app_meta WHERE key='plan_checks'").fetchone() is None


@pytest.mark.parametrize("first", ["makes a database", "burnrate init"])
def test_a_new_installation_with_its_database_somewhere_else_asks_all_the_same(pc, tmp_path, first):
    moved = {"SPEND_DATABASE_PATH": str(tmp_path / "other drive" / "spend.db")}
    app = pc.start(**moved)
    assert app["checks"] == every("waiting") and not pc.settings.exists()
    assert pc.start(first, env=app["hands on"])["checks"] == every("waiting")
    assert pc.start(**moved)["checks"] == every("waiting")
    assert pc.lines() == ["BURNRATE_PLAN_CHECKS=ask"]
    pc.settings.unlink()
    assert pc.start(**moved)["checks"] == every("waiting")


def test_a_database_that_is_still_being_made_is_not_an_earlier_installation(pc, tmp_path):
    """Another process can look at any moment. The version is saved last, together with what kind it is."""
    moved = tmp_path / "other drive" / "spend.db"
    moved.parent.mkdir()
    for step in ("PRAGMA journal_mode=WAL", "CREATE TABLE usage_events(id)", "CREATE TABLE app_meta(key TEXT PRIMARY KEY, value TEXT)"):
        with sqlite3.connect(moved) as database:
            database.execute(step)
        database.close()
        assert pc.start(SPEND_DATABASE_PATH=str(moved))["checks"] == every("waiting")
        assert not pc.settings.exists()


def test_a_damaged_database_is_not_a_new_installation(pc):
    pc.data.mkdir()
    pc.database.write_bytes(b"not a database" * 500)
    assert pc.start()["checks"] == every("on")
    assert not pc.settings.exists()  # not certain, so nothing is kept


def test_a_new_installation_still_asks_when_its_settings_file_is_gone(pc):
    pc.start("makes a database")
    pc.start("says no to Muse")
    pc.settings.unlink()
    assert pc.start()["checks"] == every("waiting")
    # A backup put back on another PC brings the database only.
    another = Computer(pc.home / "another")
    another.data.mkdir(parents=True)
    shutil.copy(pc.database, another.database)
    assert another.start()["checks"] == every("waiting")


def test_a_backup_from_before_brings_no_yes_to_a_new_installation(pc, tmp_path):
    pc.start("makes a database")
    pc.database.unlink()
    initialize(pc.database)
    assert pc.start()["checks"] == every("waiting")


@pytest.mark.parametrize("where", ["environment", "settings file"])
def test_a_value_the_person_set_wins_both_ways(pc, where):
    yes, no = {"BURNRATE_ENABLE_ZAI_QUOTA": "1"}, {"BURNRATE_ENABLE_MUSE_QUOTA": "0"}
    if where == "environment":
        assert pc.start(**yes, **no)["checks"] == every("waiting", zai="on", muse="off")
        assert pc.start()["checks"] == every("waiting")  # it was never saved
        old = Computer(pc.home / "old")
        old.data.parent.mkdir()
        old.used_0642(settings=None)
        assert old.start(**no)["checks"] == every("on", muse="off")
        return
    pc.data.mkdir()
    pc.settings.write_text("".join(f"{name}={value}\n" for name, value in (yes | no).items()), encoding="utf-8")
    assert pc.start()["checks"] == every("waiting", zai="on", muse="off")
    # Off in either place stays off.
    assert pc.start(BURNRATE_ENABLE_MUSE_QUOTA="1")["checks"]["muse"] == "off"


def test_all_five_can_be_turned_on_without_a_window(pc):
    """macOS, Linux and a server have no setup. A variable is the answer there."""
    assert pc.start(**dict.fromkeys(SOURCE_SWITCHES, "1"))["checks"] == every("on")
    assert pc.start(BURNRATE_PLAN_CHECKS="on")["checks"] == every("on")
    assert pc.start()["checks"] == every("waiting")


def test_a_settings_file_made_from_the_example_is_not_an_earlier_installation(pc):
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    pc.data.mkdir()
    pc.settings.write_text(example.replace("# BURNRATE_ENABLE_", "BURNRATE_ENABLE_").replace("AGY_QUOTA=1", "AGY_QUOTA=").replace(
        "BURNRATE_ENABLE_TRAYCER_CLI=1", ""), encoding="utf-8")
    assert pc.start()["checks"] == every("on", agy="waiting", traycer="waiting")


def test_a_settings_file_that_cannot_be_written_still_asks(pc):
    (pc.home / "file").write_text("", encoding="utf-8")
    nowhere = str(pc.home / "file" / "folder" / ".env")
    started = pc.start("makes a database", BURNRATE_SETTINGS_FILE=nowhere)
    assert started["checks"] == every("waiting")
    assert pc.start(env=started["hands on"])["checks"] == every("waiting")
    assert pc.start(BURNRATE_SETTINGS_FILE=nowhere)["checks"] == every("waiting")  # the database says it
    # With the database beside it the app is certain, and tells the service because the file cannot.
    another = Computer(pc.home / "another")
    another.settings.mkdir(parents=True)
    started = another.start()
    assert started["checks"] == every("waiting") and started["hands on"][PLAN_CHECKS_ENV] == "ask"
    assert another.start("makes a database", env=started["hands on"])["checks"] == every("waiting")
    assert another.start()["checks"] == every("waiting")


# ---------------------------------------------------------------- the first start of the real service

SERVICE = """
import json, os, sqlite3, sys
seen_file = open(os.environ.pop("SEEN"), "a", buffering=1, encoding="utf-8")
sign_ins = json.loads(os.environ.pop("SIGN_INS"))

def seen(kind, what):
    seen_file.write(json.dumps([kind, what]) + "\\n")

def opencode_keys(action, table, *_rest):
    if action == sqlite3.SQLITE_READ and table == "credential":
        seen("sign-in", "opencode.db")
    return sqlite3.SQLITE_OK

connect = sqlite3.connect

def watched_connect(*args, **options):
    connection = connect(*args, **options)
    connection.set_authorizer(opencode_keys)
    return connection

sqlite3.connect = watched_connect

def watch(event, args):
    if event == "open" and isinstance(args[0], (str, os.PathLike)):
        name = sign_ins.get(os.path.normcase(os.path.abspath(args[0])))
        if name:
            seen("sign-in", name)
    elif event == "subprocess.Popen":
        command = args[1] if isinstance(args[1], str) else " ".join(map(str, args[1]))
        for tool in ("agy", "traycer"):
            if tool in command.lower():
                seen("command", tool)
                raise FileNotFoundError("Nothing is started in a test.")
    elif event in ("socket.getaddrinfo", "socket.connect"):
        host = args[0] if event == "socket.getaddrinfo" else args[1][0] if isinstance(args[1], tuple) else ""
        host = host.decode() if isinstance(host, bytes) else str(host or "")
        if host not in ("", "localhost", "::1", "0.0.0.0", "::") and not host.startswith("127."):
            seen("host", host)
            raise OSError("Nothing leaves this PC in a test.")

sys.addaudithook(watch)
from spend_app.cli import main
sys.argv = ["burnrate", "serve", "--port", os.environ["PORT"]]
sys.exit(main())
"""
# What each check does once it may: the proof that this test would see it happen.
USED = {
    ("sign-in", "auth.json of OpenCode"), ("sign-in", "opencode.db"), ("sign-in", "config.json of ZCode"),
    ("sign-in", "auth.json of Muse"), ("command", "agy"), ("command", "traycer"),
    ("host", "api.z.ai"), ("host", "opencode.ai"), ("host", "api.meta.ai"),
}


def install_every_tool(pc: Computer) -> dict[str, str]:
    """All five tools with made-up sign-ins, and Claude Code and Codex with limits in their own files."""
    now = datetime.now(UTC)
    home, share = pc.home, pc.home / ".local" / "share"
    files = {
        share / "opencode" / "auth.json": {"zai-coding-plan": {"type": "api", "key": "made-up-zai"}},
        home / ".zcode" / "v2" / "config.json": {"provider": {"builtin:zai-coding-plan": {"options": {"apiKey": "made-up-zcode"}}}},
        home / ".config" / "muse" / "auth.json": {"providers": {"meta": {"access_token": "made-up-muse"}}},
        home / ".claude.json": {
            "oauthAccount": {"accountUuid": "made-up-account", "organizationRateLimitTier": "default_claude_max_5x"},
            "cachedUsageUtilization": {
                "accountUuid": "made-up-account", "fetchedAtMs": int(now.timestamp() * 1000),
                "utilization": {"five_hour": {"utilization": 41.0, "resets_at": (now + timedelta(hours=2)).isoformat()},
                                "seven_day": {"utilization": 12.0, "resets_at": (now + timedelta(days=4)).isoformat()}},
            },
        },
    }
    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(content), encoding="utf-8")
    (home / ".claude" / "projects").mkdir(parents=True)
    with sqlite3.connect(share / "opencode" / "opencode.db") as store:
        store.execute("CREATE TABLE credential (id TEXT, integration_id TEXT, label TEXT, value TEXT, connector_id TEXT, "
                      "method_id TEXT, active INTEGER, time_created INTEGER, time_updated INTEGER)")
        store.execute("INSERT INTO credential(id, integration_id, value, active, time_created) VALUES('a', 'opencode', ?, 1, 1)",
                      (json.dumps({"type": "key", "key": "made-up-console"}),))
    exe = ".exe" if os.name == "nt" else ""
    for program in (home / ".gemini" / "bin" / f"agy{exe}", home / ".traycer" / "cli" / "bin" / f"traycer{exe}"):
        program.parent.mkdir(parents=True)
        program.write_bytes(b"MZ made up")
        program.chmod(0o755)
    chat = home / ".traycer" / "host" / "epic-state" / "epic" / "chat" / "chat.db"
    chat.parent.mkdir(parents=True)
    with sqlite3.connect(chat) as store:
        store.execute("CREATE TABLE chat_projection (chat_id TEXT, updated_at INTEGER, projection_json TEXT)")
        store.execute("INSERT INTO chat_projection VALUES('agent', 1, '{}')")
    sessions = home / ".codex" / "sessions" / f"{now:%Y}" / f"{now:%m}" / f"{now:%d}"
    sessions.mkdir(parents=True)
    (sessions / "rollout-made-up.jsonl").write_text(json.dumps({
        "timestamp": now.isoformat().replace("+00:00", "Z"), "type": "event_msg",
        "payload": {"type": "token_count", "rate_limits": {"plan_type": "plus", "limit_id": "codex", "primary": {
            "used_percent": 23, "window_minutes": 10080, "resets_at": int((now + timedelta(days=3)).timestamp())}}},
    }) + "\n", encoding="utf-8")
    return {os.path.normcase(os.path.abspath(path)): name for path, name in {
        share / "opencode" / "auth.json": "auth.json of OpenCode",
        home / ".zcode" / "v2" / "config.json": "config.json of ZCode",
        home / ".config" / "muse" / "auth.json": "auth.json of Muse",
    }.items()}


class Service:
    """The service as the app starts it, with every sign-in read, command and request counted."""

    def __init__(self, pc: Computer) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.pc, self.log, self.out = pc, pc.home / "seen.jsonl", pc.home / "service.txt"
        env = pc.env | {"SEEN": str(self.log), "SIGN_INS": json.dumps(install_every_tool(pc)), "PORT": str(self.port),
                        "SPEND_QUOTA_POLL_SECONDS": "1", "BURNRATE_NO_PRICE_FEED": "1"}  # the price list is another connection
        with self.out.open("wb") as out:
            self.process = subprocess.Popen([sys.executable, "-c", SERVICE], env=env, cwd=ROOT, stdout=out, stderr=out,
                                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def __enter__(self) -> Service:
        return self

    def __exit__(self, *_exc) -> None:
        self.process.kill()
        self.process.wait(timeout=30)

    def seen(self) -> set[tuple[str, str]]:
        return {tuple(json.loads(line)) for line in self.log.read_text(encoding="utf-8").splitlines()} if self.log.exists() else set()

    def until(self, what, seconds: float = 90):
        deadline = time.monotonic() + seconds
        while True:
            try:
                found = what()
            except (OSError, sqlite3.Error):
                found = None
            if found:
                return found
            if self.process.poll() is not None or time.monotonic() > deadline:
                pytest.fail(f"The service did not get there.\n{sorted(self.seen())}\n{self.out.read_text(errors='replace')[-3000:]}")
            time.sleep(0.1)

    def limits(self, reason: str = "") -> dict:
        """The newest row of each tool, once every plan check has been polled and says ``reason``."""
        with sqlite3.connect(self.pc.database.as_uri() + "?mode=ro", uri=True) as db:
            rows = {tool: (label, pct) for tool, label, pct in db.execute("SELECT provider_key, label, pct FROM quotas ORDER BY id")}
        asked = ("opencode", "opencode-go", "muse", "antigravity")
        ready = {"codex", "claude-code", "grok", *asked} <= rows.keys() and all(reason in rows[tool][0] for tool in asked)
        return rows if ready else {}

    def request(self, path: str, body: dict | None = None) -> dict:
        from spend_app.local_access import read_local_key

        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", None if body is None else json.dumps(body).encode(),
            {"Authorization": f"Bearer {read_local_key(self.pc.database)}", "X-BURNRATE-Request": "1", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)


def test_the_first_start_uses_no_sign_in_command_or_host_until_the_person_says_yes(pc):
    with Service(pc) as service:
        rows = service.until(lambda: service.limits(WAITING))
        # Limits in local files need no question.
        assert rows["claude-code"][1] == 12.0 and rows["codex"][1] == 23.0
        # Everything the window asks for while setup is on screen.
        setup = service.request("/api/setup/check")
        for path in ("/api/setup/state", "/api/connections", "/api/onboarding", "/api/spend/summary", "/api/spend/limits", "/api/spend/health"):
            service.request(path)
        assert {item["key"]: (item["enabled"], item["waiting"], item["found"]) for item in setup["consent"]} == every((False, True, True))
        time.sleep(3)  # three more polls
        assert service.seen() == set()

        # A no is not a yes either.
        answered = service.request("/api/setup/consent", {"switches": dict.fromkeys(CHECKS, False)})
        assert not any(item["enabled"] or item["waiting"] for item in answered["consent"])
        service.until(lambda: service.limits("urned off"))
        time.sleep(2)
        assert service.seen() == set()

        # Yes to one is yes to that one.
        service.request("/api/setup/consent", {"switches": {"muse": True}})
        service.until(lambda: ("host", "api.meta.ai") in service.seen())
        time.sleep(2)
        assert service.seen() == {("sign-in", "auth.json of Muse"), ("host", "api.meta.ai")}

        service.request("/api/setup/consent", {"switches": dict.fromkeys(CHECKS, True)})
        service.until(lambda: USED <= service.seen())
        assert service.seen() == USED
    assert pc.lines()[0] == "BURNRATE_PLAN_CHECKS=ask"


def test_three_noes_written_before_the_first_start_do_not_turn_on_the_other_two(pc):
    pc.used_0642(LINES_OF_0642.replace("=1", "=0"), database=False)
    with Service(pc) as service:
        service.until(lambda: service.request("/api/setup/check"))
        service.until(lambda: service.limits())
        time.sleep(3)  # three more polls
        assert service.seen() == set()
        checks = {item["key"]: (item["enabled"], item["waiting"]) for item in service.request("/api/setup/check")["consent"]}
        assert checks == every((False, False), agy=(False, True), traycer=(False, True))


def test_an_update_from_0642_goes_on_reading_without_a_question(pc):
    pc.used_0642()
    with Service(pc) as service:
        service.until(lambda: USED <= service.seen())
        assert service.seen() == USED
        checks = service.until(lambda: service.request("/api/setup/check"))["consent"]
        assert all(item["enabled"] and not item["waiting"] for item in checks)
    assert pc.lines() == [*LINES_OF_0642.splitlines(), "BURNRATE_PLAN_CHECKS=on"]


# ---------------------------------------------------------------- what a waiting check says

@pytest.fixture
def new_installation(monkeypatch, tmp_path):
    monkeypatch.setenv(PLAN_CHECKS_ENV, "ask")
    for name in SOURCE_SWITCHES:
        monkeypatch.setenv(name, "")  # so a value a test saves is undone
        monkeypatch.delenv(name)
    monkeypatch.setattr("spend_app.config.default_app_dir", lambda: tmp_path / "app")
    monkeypatch.setattr("spend_app.claude_accounts.extra_accounts", lambda: ())
    limits._CACHE.clear()
    limits._reset_antigravity_quota_state()
    yield
    limits._CACHE.clear()
    limits._reset_antigravity_quota_state()


@pytest.fixture
def settings(tmp_path) -> Settings:
    value = Settings(database_path=tmp_path / "spend.db", pricing_path=ROOT / "pricing", anthropic_admin_key=None,
                     openai_admin_key=None, timezone="UTC", cache_hit_threshold=0.75, over_routing_token_ceiling=40000)
    initialize(value.database_path)
    return value


def poll(settings: Settings, *lanes: str) -> None:
    collectors = quotas.default_quota_collectors(settings.database_path)
    quotas.poll_quotas(settings.database_path, collectors={lane: collectors[lane] for lane in lanes})


def test_a_missing_value_is_never_a_yes():
    for lane in policy.LANES.values():
        if not lane.plan_check:
            continue
        assert policy.authorize(lane.key, environ={}) == (False, WAITING)
        assert policy.authorize(lane.key, environ={PLAN_CHECKS_ENV: "anything"}) == (False, WAITING)
        assert policy.authorize(lane.key, environ={PLAN_CHECKS_ENV: "on"}) == (True, None)
        for answer, allowed in (("1", True), ("on", True), ("0", False), ("OFF", False)):
            for kind in ("ask", "on"):
                environ = {PLAN_CHECKS_ENV: kind, lane.consent_env: answer}
                assert policy.authorize(lane.key, environ=environ)[0] is allowed
                assert policy.hands_off(lane.key, environ=environ) is (kind == "ask" and not allowed)
    assert {lane.consent_env for lane in policy.LANES.values() if lane.plan_check} == set(SOURCE_SWITCHES)


def test_a_value_0642_did_not_know_means_what_it_meant():
    for lane in (lane for lane in policy.LANES.values() if lane.plan_check):
        for odd in ("", "maybe"):
            environ = {PLAN_CHECKS_ENV: "on", lane.consent_env: odd}
            assert policy.authorize(lane.key, environ=environ)[0] is (lane.lane is policy.Lane.LOCAL)
            assert policy.check_state(lane.key, environ=environ | {PLAN_CHECKS_ENV: "ask"}) == "waiting"


def test_an_open_antigravity_is_left_alone_until_the_yes(new_installation, monkeypatch):
    """Its limits can also come from the app itself, with a token out of its log. That waits for the yes too."""
    asked = []
    monkeypatch.setattr(limits, "_antigravity_rpc_json", lambda *args, **_kwargs: asked.append(args) or {})
    for answer in (None, "0"):
        if answer:
            monkeypatch.setenv("BURNRATE_ENABLE_AGY_QUOTA", answer)
        assert limits._antigravity_limits_uncached()["status"] == "unavailable" and asked == []


def test_limits_settings_and_diagnostics_say_that_a_check_is_waiting(new_installation, settings, monkeypatch, tmp_path):
    from spend_app.diagnostics import integration_reports
    from spend_app.support_report import build_report

    store = tmp_path / "opencode" / "opencode.db"
    store.parent.mkdir()
    store.touch()
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    poll(settings, "opencode", "opencode-go", "muse", "antigravity")
    client = local_client(create_app(settings, enable_scheduler=False), settings.database_path)
    lanes = {row["key"]: row["meter"] for row in client.get("/api/setup/check").json()["lanes"]}
    for lane in ("opencode", "opencode-go", "muse", "antigravity"):
        assert lanes[lane] == {"state": "waiting", "text": "Waiting for your OK", "detail": None,
                               "fix": "Turn on the switch below to read this limit."}
    health = {row["providerKey"]: row["reason"] for row in client.get("/api/spend/health").json()["quotas"]}
    assert all(health[lane] == WAITING for lane in ("opencode", "opencode-go", "muse", "antigravity"))

    report = build_report(settings, log_dir=tmp_path)
    assert "- opencode 5h: waiting for your OK, not read yet" in report
    assert "- Read Muse quota with Muse Code's sign-in: waiting for your OK (turn it on in Settings → Sources, or set BURNRATE_ENABLE_MUSE_QUOTA=1)" in report
    assert ": off" not in report.split("## Sign-in reuse switches")[1].split("##")[0]
    for wrong in ("sign in to", "Sign in to", "failed (", "rejected"):
        assert wrong not in json.dumps([lanes, health])
    assert [row["configured"] for row in integration_reports(settings) if row["setting"] == "BURNRATE_ENABLE_ZAI_QUOTA"] == [False]

    # The same words on the Overview card, for a tool that was used here.
    with connect(settings.database_path) as connection:
        connection.execute("UPDATE quotas SET polled_at=?", (datetime.now(UTC).isoformat(),))
    from spend_app.wealthfront.providers import _clean_window_label

    with connect(settings.database_path) as connection:
        labels = [row[0] for row in connection.execute("SELECT label FROM quotas")]
    assert labels and all(_clean_window_label(label, "5h")[1] == WAITING for label in labels)


def test_after_the_yes_the_old_answer_is_gone_at_once(new_installation, settings, monkeypatch, tmp_path):
    client = local_client(create_app(settings, enable_scheduler=False), settings.database_path)
    monkeypatch.setattr("spend_app.setup_checks._tools_here", lambda: dict.fromkeys(CHECKS, True))
    poll(settings, "muse")
    answered = client.post("/api/setup/consent", json={"switches": {"muse": True}}, headers=SETUP).json()["consent"]
    muse = next(item for item in answered if item["key"] == "muse")
    assert (muse["enabled"], muse["waiting"], muse["found"]) == (True, False, True)
    lanes = {row["key"]: row["meter"] for row in client.get("/api/setup/check").json()["lanes"]}
    assert (lanes["muse"]["state"], lanes["muse"]["text"]) == ("reading", "Reading now")
    monkeypatch.setattr(limits, "_fetch_provider_json", lambda *_args, **_kwargs: pytest.fail("there is no sign-in to send"))
    monkeypatch.setenv("MUSE_AUTH_PATH", str(tmp_path / "none.json"))
    limits._CACHE.clear()
    poll(settings, "muse")
    lanes = {row["key"]: row["meter"] for row in client.get("/api/setup/check").json()["lanes"]}
    assert lanes["muse"]["detail"] == "No Muse Code Meta access token was found."
    assert lanes["opencode"]["state"] == "waiting"


def test_opencode_go_waits_only_where_opencode_is_and_goes_away_without_a_plan(new_installation, settings, monkeypatch, tmp_path):
    def go() -> list[str]:
        limits._CACHE.clear()
        poll(settings, "opencode-go")
        with connect(settings.database_path) as connection:
            return [row[0].split(" — ")[1] for row in connection.execute(
                "SELECT label FROM quotas WHERE provider_key='opencode-go' AND id IN "
                "(SELECT MAX(id) FROM quotas GROUP BY provider_key, limit_key)")]

    def rows() -> set[str]:
        return {row["key"] for row in setup_checks.lane_rows(settings, [])["lanes"]}

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert go() == [] and "opencode-go" not in rows()  # no OpenCode here
    (tmp_path / "opencode").mkdir()
    (tmp_path / "opencode" / "opencode.db").touch()
    assert go() == [WAITING] * 3 and "opencode-go" in rows()
    monkeypatch.setenv("BURNRATE_ENABLE_OPENCODE_GO_QUOTA", "0")
    assert go() == ["Turned off. Switch it on in Settings → Sources."] * 3
    monkeypatch.setenv("BURNRATE_ENABLE_OPENCODE_GO_QUOTA", "1")
    monkeypatch.setattr(limits, "_opencode_go_keys", lambda *_args: [])
    assert go() == [quotas.NO_GO_PLAN] * 3 and "opencode-go" not in rows()


def test_an_updated_installation_has_no_go_card_when_go_is_off(settings, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    (tmp_path / "opencode").mkdir()
    (tmp_path / "opencode" / "opencode.db").touch()
    monkeypatch.setenv("BURNRATE_ENABLE_OPENCODE_GO_QUOTA", "0")
    limits._CACHE.clear()
    poll(settings, "opencode-go")
    with connect(settings.database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM quotas").fetchone()[0] == 0


def test_a_no_is_an_answer_and_not_a_fault(new_installation, settings, monkeypatch, tmp_path):
    lanes = ("opencode", "opencode-go", "muse", "antigravity")
    (tmp_path / "opencode").mkdir()
    (tmp_path / "opencode" / "opencode.db").touch()
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    for name in SOURCE_SWITCHES:
        monkeypatch.setenv(name, "0")
    poll(settings, *lanes)

    def meters() -> list[dict]:
        return [row["meter"] for row in setup_checks.lane_rows(settings, [])["lanes"] if row["key"] in lanes]

    assert meters() == [{"state": "off", "text": "Turned off", "detail": None, "fix": None}] * 4
    # Turned on again, the old answer does not stay until the next check.
    for name in SOURCE_SWITCHES:
        monkeypatch.setenv(name, "1")
    assert [meter["state"] for meter in meters()] == ["reading"] * 4


# ---------------------------------------------------------------- several computers

READ_BY_A = {"opencode": "5h", "opencode-go": "weekly", "muse": "5h", "antigravity": "gemini-5h"}


@pytest.mark.parametrize("answer", [None, "0"], ids=["no answer yet", "said no"])
@pytest.mark.parametrize("new_pc", ["another computer", "the hub itself"])
def test_a_computer_without_a_yes_does_not_hide_what_another_one_reads(new_installation, settings, monkeypatch, tmp_path, answer, new_pc):
    from types import SimpleNamespace

    from spend_app import hud_data, sync
    from spend_app.pricing import PricingEngine

    pricing, hub, a = PricingEngine.load(ROOT / "pricing"), tmp_path / "hub.db", tmp_path / "a.db"
    now = datetime.now(UTC)
    for path in (hub, a):
        initialize(path)

    def store(path, pct, polled_at):
        with connect(path) as connection:
            for lane, limit in READ_BY_A.items():
                upsert_quota(connection, provider_key=lane, limit_key=limit, label=f"{lane} {limit}", used=None, allowance=None, unit="pct",
                             pct=pct, resets_at=(now + timedelta(hours=3)).isoformat(), source="made_up", polled_at=polled_at.isoformat(), is_payg=False)

    def push(name, path):
        batch, _cursor = sync.export_sync_batch(path, pricing=pricing)
        sync.apply_sync_push(hub, pricing, machine_id=name, body={"quotas": batch["quotas"]})

    def shown() -> dict:
        cards = hud_data.live_snapshot(SimpleNamespace(database_path=hub), now=datetime.now(UTC))["capacity"]
        found = {(card["providerKey"], row["limitKey"]): row["pct"] for card in cards for row in card["rows"]}
        read = {item["key"]: [window["usedPct"] for window in item["windows"]] for item in limits.snapshot_limits(hub)["providers"]}
        assert read == {lane: [found[lane, limit]] for lane, limit in READ_BY_A.items()}  # both answers agree
        return {lane: found[lane, limit] for lane, limit in READ_BY_A.items()}

    store(a, 40.0, now - timedelta(minutes=1))
    push("pc-a", a)
    assert shown() == dict.fromkeys(READ_BY_A, 40.0)

    # The new computer has the same tools and polls and pushes later.
    (tmp_path / "opencode").mkdir()
    (tmp_path / "opencode" / "opencode.db").touch()
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    if answer:
        for name in SOURCE_SWITCHES:
            monkeypatch.setenv(name, answer)
    poll(settings, *READ_BY_A)
    if new_pc == "another computer":
        push("pc-b", settings.database_path)
    else:
        with connect(settings.database_path) as own, connect(hub) as connection:
            for row in own.execute("SELECT * FROM quotas"):
                upsert_quota(connection, **{name: row[name] for name in row.keys() if name != "id"})
    assert shown() == dict.fromkeys(READ_BY_A, 40.0)

    # Two computers that read are ranked as before: the later poll wins.
    store(settings.database_path, 55.0, datetime.now(UTC))
    push("pc-b", settings.database_path)
    assert shown() == dict.fromkeys(READ_BY_A, 55.0)


def test_a_reading_from_before_says_what_to_do_when_the_answer_is_missing(new_installation, settings):
    """The settings file was deleted, the database kept: the last reading stays, with the way to turn it on again."""
    now = datetime.now(UTC)
    with connect(settings.database_path) as connection:
        upsert_quota(connection, provider_key="muse", limit_key="5h", label="Muse Code 5-hour window", used=None, allowance=None,
                     unit="pct", pct=30.0, resets_at=(now + timedelta(hours=2)).isoformat(), source="muse_quota_endpoint",
                     polled_at=(now - timedelta(hours=1)).isoformat(), is_payg=False)
    meter = next(row["meter"] for row in setup_checks.lane_rows(settings, [])["lanes"] if row["key"] == "muse")
    assert meter["state"] == "held" and meter["fix"] == "Turn on the switch below to read this limit."


# ---------------------------------------------------------------- which tools are here, and sample data

@pytest.mark.parametrize(("tool", "asks_about"), [
    (None, set()),
    (".local/share/opencode/opencode.db", {"zai", "opencode_go"}),
    (".zcode/v2/config.json", {"zai"}),
    (".config/glm-acp-agent/credentials.json", {"zai"}),
    (".config/muse/auth.json", {"muse"}),
    (".gemini/bin/agy", {"agy"}),
    (".traycer/cli/bin/traycer", {"traycer"}),
    (".claude/projects/x.jsonl", set()),
    (".codex/sessions/x.jsonl", set()),
])
def test_setup_asks_only_about_tools_that_are_here(new_installation, monkeypatch, tmp_path, tool, asks_about):
    home = tmp_path / "home"
    for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(name, str(home))
    for name in ("XDG_DATA_HOME", "Z_AI_API_KEY", "MUSE_AUTH_PATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(shutil, "which", lambda *_args, **_kwargs: None)
    monkeypatch.setattr("spend_app.native_onboarding.probe_tools.__kwdefaults__", {"which": lambda _name: None, "env": None, "home": None})
    if tool:
        path = home / (tool + ".exe" if os.name == "nt" and "/bin/" in tool else tool)
        path.parent.mkdir(parents=True)
        path.write_bytes(b"made up")
        path.chmod(0o755)
    monkeypatch.setattr(Path, "read_text", lambda *_args, **_kwargs: pytest.fail("a file was opened to look for a tool"))
    assert {item["key"] for item in setup_checks.consent_for_setup() if item["found"]} == asks_about


def test_sample_data_asks_for_nothing_and_changes_nothing(new_installation, settings, monkeypatch, tmp_path):
    from spend_app.native_onboarding import demo_setup_scan_data

    monkeypatch.setenv("BURNRATE_DEMO", "1")
    settings = replace(settings, database_path=tmp_path / "sample.db")
    monkeypatch.setattr("spend_app.setup_checks._tools_here", lambda: pytest.fail("this PC was looked at"))
    client = local_client(create_app(settings, enable_scheduler=False), settings.database_path)
    assert not any(item["waiting"] or item["found"] for item in client.get("/api/setup/check").json()["consent"])
    refused = client.post("/api/setup/consent", json={"switches": {"zai": True}}, headers=SETUP)
    assert refused.status_code == 422 and "Sample data" in refused.json()["error"]
    assert not (tmp_path / "app" / ".env").exists() and "BURNRATE_ENABLE_ZAI_QUOTA" not in os.environ
    assert not any(item.get("waiting") for item in demo_setup_scan_data()["consent"])
    with connect(settings.database_path) as connection:
        assert connection.execute("SELECT 1 FROM app_meta WHERE key='plan_checks'").fetchone() is None


def test_several_answers_are_saved_together(tmp_path):
    from tests_spend.test_h11_desktop_settings import _bridge, _FakeBridgeClient

    client = _FakeBridgeClient({"/api/setup/consent": {"consent": [{"key": "zai", "enabled": True}], "warning": None}})
    bridge = _bridge(tmp_path, client)
    assert bridge.set_setup_consents({"zai": True, "muse": True})["ok"] is True
    assert client.calls == [("/api/setup/consent", {"switches": {"zai": True, "muse": True}})]
    for nothing in ({}, None, {"": True}):
        assert bridge.set_setup_consents(nothing) == {"ok": False, "error": "Choose a setting to change."}
    assert _bridge(tmp_path, demo=True).set_setup_consents({"zai": True})["ok"] is False


def test_the_window_knows_when_setup_still_has_its_question(new_installation, settings, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from spend_app.wealthfront_window import DesktopBridge

    def open_setup(demo: bool = False) -> bool:
        return DesktopBridge(SimpleNamespace(settings=settings), demo=demo, preferences=tmp_path / "prefs.json").get_initial_state()["setupOpen"]

    assert open_setup() is True and open_setup(demo=True) is False
    client = local_client(create_app(settings, enable_scheduler=False), settings.database_path)
    assert client.post("/api/setup/complete", json={"role": "standalone"}, headers=SETUP).status_code == 200
    assert open_setup() is False
    with connect(settings.database_path) as connection:
        connection.execute("DELETE FROM app_meta WHERE key LIKE '%setup%'")
    assert open_setup() is True
    monkeypatch.setenv(PLAN_CHECKS_ENV, "on")
    assert open_setup() is False
