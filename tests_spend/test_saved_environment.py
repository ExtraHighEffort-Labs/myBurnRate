"""A switch turned off in Settings stays off when the desktop app starts the service again.

The service saves the switch in the settings file. The desktop app read that file when it started,
and an inherited value wins over the file, so passing its own environment on turned the source back on.
"""
from __future__ import annotations

import json
import os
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
                   "START": start, "PORT": str(port), "NAMES": json.dumps([*SWITCHES, "PATH", "BURNRATE_DATA_ROOT"]), **given}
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
    child = started_with(tmp_path, "service", "", BURNRATE_ENABLE_ZAI_QUOTA="1")
    assert child["BURNRATE_ENABLE_ZAI_QUOTA"] == "1"
