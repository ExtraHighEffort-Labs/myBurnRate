"""A switch turned off in Settings stays off when the desktop app starts the service again.

The service saves the switch in the settings file. The desktop app read that file when it started,
and an inherited value wins over the file, so passing its own environment on turned the source back on.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SWITCHES = ("BURNRATE_ENABLE_ZAI_QUOTA", "BURNRATE_ENABLE_AGY_QUOTA", "BURNRATE_ENABLE_TRAYCER_CLI")

PROGRAM = """
import json, os, subprocess
from pathlib import Path
from spend_app.config import default_app_dir, load_settings, load_user_env

load_user_env()  # what the desktop app does first
file = default_app_dir() / ".env"
file.write_text("BURNRATE_ENABLE_ZAI_QUOTA=0\\nBURNRATE_ENABLE_AGY_QUOTA=0\\nBURNRATE_ENABLE_TRAYCER_CLI=0\\n")

started = {}
class Started(Exception):
    pass
def popen(command, **options):
    started["env"] = options.get("env")
    raise Started
subprocess.Popen = popen

from spend_app import native_desktop, native_update
if os.environ["START"] == "service":
    client = native_desktop.NativeClient(load_settings(), port=int(os.environ["PORT"]))
    start = client.ensure_service
else:
    start = lambda: native_update._launch_detached(Path("BURNRATE.exe"), [])
try:
    start()
except Started:
    pass
print(json.dumps({name: started["env"].get(name) for name in json.loads(os.environ["NAMES"])}))
"""


def started_with(tmp_path: Path, start: str, saved: str, **given: str) -> dict:
    import socket

    data = tmp_path / "data"
    data.mkdir()
    (data / ".env").write_text(saved, encoding="utf-8")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    home = {name: str(tmp_path) for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA")}
    env = {name: value for name, value in os.environ.items()
           if not name.startswith(("BURNRATE_", "SPEND_", "PYTEST_"))}
    env |= home | {"BURNRATE_DATA_ROOT": str(data), "SPEND_DATABASE_PATH": str(data / "spend.db"), "PYTHONPATH": str(ROOT),
                   "START": start, "PORT": str(port), "NAMES": json.dumps([*SWITCHES, "PATH", "BURNRATE_DATA_ROOT", "BURNRATE_NO_UPDATE_CHECK"]), **given}
    done = subprocess.run([sys.executable, "-c", PROGRAM], env=env, capture_output=True, text=True, timeout=120, cwd=tmp_path)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.splitlines()[-1])


@pytest.mark.parametrize("start", ["service", "update"])
@pytest.mark.parametrize("saved", ["", "".join(f"{name}=1\n" for name in SWITCHES)], ids=["defaults", "turned on before"])
def test_a_switch_turned_off_stays_off(tmp_path, start, saved):
    child = started_with(tmp_path, start, saved)
    # Off in the file, and not passed on as on: the service reads the file again.
    assert all(child[name] in ("0", None) for name in SWITCHES), child
    assert child["PATH"] and child["BURNRATE_DATA_ROOT"] == str(tmp_path / "data")


def test_a_variable_the_person_set_themselves_still_wins(tmp_path):
    child = started_with(tmp_path, "service", "BURNRATE_NO_UPDATE_CHECK=0\n", BURNRATE_NO_UPDATE_CHECK="1")
    assert child["BURNRATE_NO_UPDATE_CHECK"] == "1"


APP = """
import json, os
from spend_app import config
config.load_user_env()
exec(os.environ.pop("DO", ""))
print(json.dumps(dict(config.saved_environment(), BURNRATE_DATA_ROOT=str(config.load_settings().database_path.parent),
                      SPEND_DATABASE_PATH=str(config.load_settings().database_path), **{config.SETTINGS_FILE_ENV: str(config.settings_file())})))
"""
SERVICE = """
import json, os
from spend_app import config
config.load_user_env()
from spend_app.setup_checks import consent_state, write_consent
write_consent(json.loads(os.environ.pop("SWITCH", "{}")))
print(json.dumps({item["key"]: item["enabled"] for item in consent_state()}))
"""
SWITCH_OFF = "f = config.settings_file(); f.write_text(f.read_text().replace('ZAI_QUOTA=1', 'ZAI_QUOTA=0') + 'BURNRATE_ENABLE_AGY_QUOTA=0\\n')"


def run(program: str, env: dict, **more: str) -> dict:
    done = subprocess.run([sys.executable, "-c", program], env=env | more, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.splitlines()[-1])


LINES_OF_0642 = "BURNRATE_ENABLE_ZAI_QUOTA=1\nBURNRATE_ENABLE_OPENCODE_GO_QUOTA=1\nBURNRATE_ENABLE_MUSE_QUOTA=1\n"


@pytest.fixture
def computer(tmp_path):
    """A computer that has used 0.6.42. A new installation is in test_ask_first.py."""
    (tmp_path / "BURNRATE").mkdir()
    (tmp_path / "BURNRATE" / ".env").write_text(LINES_OF_0642, encoding="utf-8")
    env = {name: value for name, value in os.environ.items() if not name.startswith(("BURNRATE_", "SPEND_", "PYTEST_", "XDG_"))}
    # LOCALAPPDATA decides on every system, so the app's own folder is the same everywhere.
    return env | {name: str(tmp_path) for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA")} | {"PYTHONPATH": str(ROOT)}


def test_a_switch_turned_off_after_an_update_stays_off(computer):
    before = run(APP, computer)
    updated = {name: value for name, value in before.items() if name not in ("BURNRATE_DATA_ROOT", "SPEND_DATABASE_PATH")}
    service = run(SERVICE, run(APP, updated, DO=SWITCH_OFF))
    assert service["zai"] is service["agy"] is False and service["muse"] is True


def test_an_update_from_0642_does_not_turn_a_source_back_on(computer, tmp_path):
    # It handed on what it had read at its start, before the switch was turned off.
    run(APP, computer, DO=SWITCH_OFF)
    old = {"BURNRATE_ENABLE_ZAI_QUOTA": "1", "BURNRATE_ENABLE_MUSE_QUOTA": "1", "BURNRATE_ENABLE_AGY_QUOTA": "1"}
    handed_on = run(APP, computer | old)
    assert handed_on["BURNRATE_ENABLE_ZAI_QUOTA"] == handed_on["BURNRATE_ENABLE_AGY_QUOTA"] == "0"
    assert run(SERVICE, handed_on, SWITCH='{"zai": true}')["zai"] is True
    assert run(SERVICE, run(APP, computer | old))["zai"] is True  # turned on again on purpose


def test_the_app_and_its_service_share_one_settings_file(computer, tmp_path):
    elsewhere = computer | {"SPEND_DATABASE_PATH": str(tmp_path / "other drive" / "spend.db")}
    (tmp_path / "other drive").mkdir()
    assert run(SERVICE, run(APP, elsewhere), SWITCH='{"zai": false}')["zai"] is False
    assert run(SERVICE, run(APP, elsewhere))["zai"] is False
    assert not (tmp_path / "other drive" / ".env").exists()


def test_a_data_folder_named_in_the_settings_file_keeps_the_other_settings(computer, tmp_path):
    own = tmp_path / "BURNRATE" / ".env"
    moved = tmp_path / "moved"
    moved.mkdir()
    sqlite3.connect(moved / "spend.db").execute("CREATE TABLE app_meta(key TEXT PRIMARY KEY, value TEXT)").connection.close()
    # 0.6.42's service saved a switch here.
    (moved / ".env").write_text("BURNRATE_ENABLE_MUSE_QUOTA=0\n", encoding="utf-8")
    own.write_text(f"BURNRATE_DATA_ROOT={moved.as_posix()}\nBURNRATE_NO_UPDATE_CHECK=1\nBURNRATE_ENABLE_ZAI_QUOTA=0\n", encoding="utf-8")
    handed_on = run(APP, computer)
    assert Path(handed_on["BURNRATE_DATA_ROOT"]) == moved and handed_on["BURNRATE_NO_UPDATE_CHECK"] == "1"
    service = run(SERVICE, handed_on)
    assert service["zai"] is service["muse"] is False and service["opencode_go"] is True


def test_every_switch_in_settings_is_a_source_switch():
    from spend_app.config import SOURCE_SWITCHES
    from spend_app.setup_checks import CONSENT_SWITCHES

    assert {name for switch in CONSENT_SWITCHES for name in switch["env"]} == set(SOURCE_SWITCHES)
