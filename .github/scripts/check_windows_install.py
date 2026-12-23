"""Install, use, upgrade and remove myBurnRate for real, on a throwaway GitHub computer.

usage: check_windows_install.py <new setup.exe> [--upgrade-from <older setup.exe> | --without-webview2 | --standard-user]
       check_windows_install.py <released setup.exe> --update-in-app <version it should find>

It writes made-up Claude Code and Codex history into the runner's own profile, so it refuses to run
anywhere else. Totals are worked out here, not read from the app. Pictures go to install-check/.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
import urllib.request
import winreg
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from made_up_history import write_history

HOME = Path(os.environ["USERPROFILE"])
LOCAL = Path(os.environ["LOCALAPPDATA"])
PROGRAM = LOCAL / "Programs" / "BURNRATE"
DATA = LOCAL / "BURNRATE"
START = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\BURNRATENative"
PICTURES = Path("install-check")
WM_COMMAND, BM_CLICK, BM_GETCHECK = 0x111, 0xF5, 0xF0
user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.SendMessageW.restype = ctypes.c_ssize_t
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
user32.PostMessageW.argtypes = user32.SendMessageW.argtypes
user32.GetDlgItem.restype = wintypes.HWND
user32.GetDlgItem.argtypes = [wintypes.HWND, ctypes.c_int]
failures: list[str] = []


def check(name: str, ok, detail="") -> None:
    print(("ok    " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail != "" else ""), flush=True)
    if not ok:
        failures.append(name)


def until(read, seconds: float, step: float = 0.25):
    """The first true value of read(), or its last value when the time is up."""
    end = time.monotonic() + seconds
    while True:
        value = read()
        if value or time.monotonic() > end:
            return value
        time.sleep(step)


# --- the running app -------------------------------------------------------------------------


def api(path: str, body: dict | None = None) -> dict:
    from spend_app.local_access import read_local_key

    port = (DATA / "run/burnrate.port").read_text().strip()
    origin = f"http://127.0.0.1:{port}"
    request = urllib.request.Request(origin + path, data=None if body is None else json.dumps(body).encode(), headers={
        "Authorization": "Bearer " + (read_local_key(DATA / "spend.db") or ""), "Origin": origin,
        "Content-Type": "application/json", "X-BurnRate-Request": "1"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=15) as response:
        return json.load(response)


def quiet_api(path: str, body: dict | None = None) -> dict | None:
    try:
        return api(path, body)
    except (OSError, ValueError):
        return None


def service_pid() -> int | None:
    answer = quiet_api("/healthz?supervisor=1")
    return answer and answer.get("pid")


def usage_is(calls: int, dollars: float, seconds: float = 90) -> tuple[bool, str]:
    seen = {}

    def read():
        nonlocal seen
        seen = (quiet_api("/api/spend/usage?period=all&machine=all") or {}).get("total") or seen
        return seen.get("events") == calls and abs((seen.get("valueUsd") or 0) - dollars) < 0.005

    ok = until(read, seconds, 1)
    return ok, f"{seen.get('events')} calls, ${seen.get('valueUsd') or 0:.4f}; by hand {calls} calls, ${dollars:.4f}"


def app_processes() -> list[int]:
    listing = subprocess.run(["tasklist", "/FI", "IMAGENAME eq BURNRATE.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True, check=True).stdout
    return [int(line.split('","')[1]) for line in listing.splitlines() if line.startswith('"BURNRATE.exe"')]


# --- windows ---------------------------------------------------------------------------------


def text_of(handle) -> str:
    buffer = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(wintypes.HWND(handle), buffer, 512)
    return buffer.value


def kind_of(handle) -> str:
    buffer = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(wintypes.HWND(handle), buffer, 64)
    return buffer.value


def children(parent=None) -> list[int]:
    found: list[int] = []
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(lambda handle, _: found.append(handle) or True)
    if parent is None:
        user32.EnumWindows(callback, 0)
    else:
        user32.EnumChildWindows(wintypes.HWND(parent), callback, 0)
    return found


def window(title_part: str, seconds: float = 30):
    return until(lambda: next((h for h in children() if user32.IsWindowVisible(wintypes.HWND(h)) and title_part.lower() in text_of(h).lower()), None), seconds)


def visible_titles() -> list[str]:
    return sorted({text_of(h) for h in children() if user32.IsWindowVisible(wintypes.HWND(h)) and text_of(h)})


def button(parent, words: str, seconds: float = 90):
    def find():
        for handle in children(parent):
            # The text beside a button can start with the same word: "Uninstalling removes …".
            if kind_of(handle) == "Button" and text_of(handle).replace("&", "").lower().startswith(words.lower()) and user32.IsWindowVisible(wintypes.HWND(handle)) \
                    and user32.IsWindowEnabled(wintypes.HWND(handle)):
                return handle
        return None
    return until(find, seconds)


def click(handle) -> None:
    user32.PostMessageW(handle, BM_CLICK, 0, 0)


def press(dialog, handle) -> None:
    """A button of the installer. BM_CLICK does nothing while another window is in front."""
    user32.PostMessageW(dialog, WM_COMMAND, user32.GetDlgCtrlID(wintypes.HWND(handle)), handle or 0)


def fits_the_screen(handle) -> tuple[bool, str]:
    place, free = wintypes.RECT(), wintypes.RECT()
    user32.GetWindowRect(wintypes.HWND(handle), ctypes.byref(place))
    user32.SystemParametersInfoW(0x30, 0, ctypes.byref(free), 0)  # SPI_GETWORKAREA
    ok = place.left >= free.left and place.top >= free.top and place.right <= free.right and place.bottom <= free.bottom
    return ok, f"window {place.left},{place.top} to {place.right},{place.bottom}; free area to {free.right},{free.bottom}"


def picture(name: str) -> None:
    PICTURES.mkdir(exist_ok=True)
    command = ("Add-Type -AssemblyName System.Windows.Forms,System.Drawing; $b=[Windows.Forms.SystemInformation]::VirtualScreen;"
               "$i=New-Object Drawing.Bitmap $b.Width,$b.Height; $g=[Drawing.Graphics]::FromImage($i);"
               "$g.CopyFromScreen($b.Location,[Drawing.Point]::Empty,$b.Size); $i.Save($env:PICTURE)")
    result = subprocess.run(["powershell", "-NoProfile", "-Command", command], env={**os.environ, "PICTURE": str((PICTURES / f"{name}.png").resolve())},
                            capture_output=True, text=True, check=False)
    if result.returncode or result.stderr:
        print("      no picture:", result.stderr.strip()[:200])


# --- installer -------------------------------------------------------------------------------


def registered_version() -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
            return winreg.QueryValueEx(key, "DisplayVersion")[0]
    except FileNotFoundError:
        return None


def shortcut_target(path: Path) -> str:
    command = "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK); $s.TargetPath + '|' + $s.Arguments"
    return subprocess.run(["powershell", "-NoProfile", "-Command", command], env={**os.environ, "LNK": str(path)}, capture_output=True, text=True, check=True).stdout.strip()


def version_of(setup: Path) -> str:
    return setup.name.split("_")[1]


def silent(setup: Path, *more: str) -> None:
    started = time.monotonic()
    code = subprocess.run([str(setup), "/S", *more], timeout=180, check=False).returncode
    check(f"{version_of(setup)} installs without a window {' '.join(more)}".rstrip(), code == 0 and registered_version() == version_of(setup),
          f"exit {code}, {time.monotonic() - started:.0f} s, registered {registered_version()}")


def by_hand(setup: Path) -> None:
    """Click through the installer the way a person does, and let it start the app."""
    process = subprocess.Popen([str(setup)])
    dialog = window("myBurnRate", 40)
    check("the installer window opens", dialog, text_of(dialog) if dialog else visible_titles())
    picture("1-installer")
    press(dialog, button(dialog, "Install"))
    finish = button(dialog, "Finish")
    picture("2-installer-finished")
    start = button(dialog, "Start myBurnRate", 10)
    check("the last page offers to start the app", start and user32.SendMessageW(start, BM_GETCHECK, 0, 0) == 1, [(kind_of(h), text_of(h)) for h in children(dialog)] if not start else "")
    press(dialog, finish)
    check("the installer ends by itself", process.wait(60) == 0)


def installed_files(version: str) -> None:
    marker = json.loads((PROGRAM / "BURNRATE.installed").read_text())
    check("program files are in place", (PROGRAM / "BURNRATE.exe").is_file() and marker["version"] == version, marker)
    check("licences are included", (PROGRAM / "LICENSE").is_file() and (PROGRAM / "THIRD_PARTY_LICENSES.txt").is_file())
    for name, arguments in (("myBurnRate", ""), ("myBurnRate (sample data)", "--demo")):
        target = shortcut_target(START / f"{name}.lnk") if (START / f"{name}.lnk").is_file() else "missing"
        check(f"Start menu: {name}", target.lower() == f"{PROGRAM / 'BURNRATE.exe'}|{arguments}".lower(), target)


def open_from_start_menu() -> None:
    os.startfile(START / "myBurnRate.lnk")


def plan_checks() -> dict:
    """What the settings file says about the checks that use another tool's sign-in or command."""
    lines = (DATA / ".env").read_text(encoding="utf-8").splitlines() if (DATA / ".env").is_file() else []
    values = dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))
    return {name: values.get(name) for name in ("BURNRATE_PLAN_CHECKS", "BURNRATE_ENABLE_ZAI_QUOTA")}


def number(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def counted_by(version: str, history: dict) -> tuple[int, float]:
    """The calls and dollars this version finds: 0.6.42 and older skip Codex work from VS Code."""
    parts = [part for name, part in history.items() if name != "vscode" or number(version) >= (0, 6, 43)]
    return sum(part[0] for part in parts), sum(part[1] for part in parts)


def put_claude_files(away: bool) -> None:
    """Claude Code deletes old session files, so saved history must not depend on them."""
    here, there = HOME / ".claude/projects", HOME / "claude-files-away"
    source, target = (here, there) if away else (there, here)

    def move() -> bool:
        try:
            source.rename(target)
        except OSError:
            return False  # the app is reading them
        here.mkdir(exist_ok=True)
        return True

    if not away and here.exists():
        here.rmdir()
    check("Claude Code's files are deleted" if away else "Claude Code's files are put back", until(move, 30))


def uninstall_in_use() -> None:
    """While another program holds a file, the app stays whole, so that it can be uninstalled later."""
    version, files = registered_version(), sum(1 for _ in PROGRAM.rglob("*"))
    with next((PROGRAM / "_internal").glob("*.dll")).open("rb"):
        code = subprocess.run([str(PROGRAM / "uninstall.exe"), "/S", f"_?={PROGRAM}"], timeout=90, check=False).returncode  # "_?=": wait for it
    left = sum(1 for _ in PROGRAM.rglob("*"))
    check("an uninstall that cannot finish removes nothing", code == 2 and left == files and registered_version() == version,
          f"exit {code}, {left} of {files} files, registered {registered_version()}")


def uninstall_quietly() -> None:
    subprocess.run([str(PROGRAM / "uninstall.exe"), "/S"], timeout=60, check=False)
    until(lambda: not PROGRAM.exists() and registered_version() is None, 60)
    until(lambda: not app_processes(), 10)
    check("uninstall removes the program", not PROGRAM.exists() and registered_version() is None, list(PROGRAM.glob("*"))[:5] if PROGRAM.exists() else "")
    check("uninstall removes the shortcuts", not list(START.glob("myBurnRate*.lnk")))
    check("uninstall stops the background service", not app_processes(), app_processes())
    check("uninstall keeps the history", (DATA / "spend.db").is_file())


def uninstall_everything() -> None:
    """The uninstaller by hand, with "Also delete my data" ticked."""
    subprocess.Popen([str(PROGRAM / "uninstall.exe")])
    dialog = window("Uninstall", 40)
    check("the uninstaller window opens", dialog, text_of(dialog) if dialog else visible_titles())
    press(dialog, button(dialog, "Next", 20))
    box = button(dialog, "Also delete my myBurnRate data", 20)
    check("deleting the data is a choice, and it is off", box and user32.SendMessageW(box, BM_GETCHECK, 0, 0) == 0)
    click(box)
    until(lambda: user32.SendMessageW(box, BM_GETCHECK, 0, 0) == 1, 5)
    picture("6-uninstaller")
    press(dialog, button(dialog, "Uninstall"))
    done = button(dialog, "Close")
    picture("7-uninstalled")
    press(dialog, done)
    until(lambda: not PROGRAM.exists(), 30)
    check("everything is gone: program", not PROGRAM.exists() and registered_version() is None)
    check("everything is gone: data", not DATA.exists(), [str(p.relative_to(DATA)) for p in DATA.rglob("*")][:12] if DATA.exists() else "")


# --- a person without administrator rights ---------------------------------------------------


def run_as(user: str, password: str, *command: str) -> tuple[int, int]:
    """Start a program as another person, with that person's own profile and environment. Returns handle and pid."""

    class StartupInfo(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("reserved", wintypes.LPWSTR), ("desktop", wintypes.LPWSTR), ("title", wintypes.LPWSTR),
                    ("numbers", wintypes.DWORD * 8), ("show", wintypes.WORD), ("cb2", wintypes.WORD), ("reserved2", ctypes.c_void_p),
                    ("handles", wintypes.HANDLE * 3)]

    class ProcessInfo(ctypes.Structure):
        _fields_ = [("process", wintypes.HANDLE), ("thread", wintypes.HANDLE), ("pid", wintypes.DWORD), ("tid", wintypes.DWORD)]

    startup, process = StartupInfo(), ProcessInfo()
    startup.cb = ctypes.sizeof(startup)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
    if not advapi.CreateProcessWithLogonW(wintypes.LPCWSTR(user), wintypes.LPCWSTR("."), wintypes.LPCWSTR(password), 1, None, line, 0x08000000, None,
                                          wintypes.LPCWSTR("C:\\Users\\Public"), ctypes.byref(startup), ctypes.byref(process)):
        raise ctypes.WinError(ctypes.get_last_error())
    return process.process, process.pid


def wait_for(handle: int, seconds: float) -> int | None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    code = wintypes.DWORD()
    if kernel32.WaitForSingleObject(wintypes.HANDLE(handle), int(seconds * 1000)):
        return None
    kernel32.GetExitCodeProcess(wintypes.HANDLE(handle), ctypes.byref(code))
    return code.value


def standard_user(new: Path) -> int:
    user = "Zoë de Test"
    phrase = "A1!" + secrets.token_hex(5)  # longer than 14 characters and "net user" asks a question
    made = subprocess.run(["net", "user", user, phrase, "/add"], capture_output=True, text=True, check=False)
    check("a second Windows account without administrator rights", made.returncode == 0, made.stderr.strip()[:200])
    shared = Path("C:/Users/Public") / new.name
    shutil.copy(new, shared)
    handle, _ = run_as(user, phrase, str(shared), "/S")
    code = wait_for(handle, 180)
    program = Path("C:/Users") / user / "AppData/Local/Programs/BURNRATE"
    check("it installs without administrator rights", code == 0 and (program / "BURNRATE.exe").is_file(), f"exit {code}, {program}")

    handle, _ = run_as(user, phrase, str(program / "BURNRATE.exe"), "--service", "--port", "17441")

    def answers():
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open("http://127.0.0.1:17441/healthz", timeout=5) as response:
                return json.load(response).get("status") == "ok"
        except (OSError, ValueError):
            return False

    check("its background service starts", until(answers, 90, 1), f"exit {wait_for(handle, 0)}")
    database = Path("C:/Users") / user / "AppData/Local/BURNRATE/spend.db"
    check("its history is in that person's own folder", database.is_file(), database)
    handle, _ = run_as(user, phrase, str(program / "uninstall.exe"), "/S")
    wait_for(handle, 60)
    check("it uninstalls without administrator rights", until(lambda: not program.exists(), 60) and database.is_file())
    return report()


# --- the update inside the app ---------------------------------------------------------------


def press_in_app(*names: str, seconds: int = 60) -> bool:
    """Press buttons in the app's window by their names, as a screen reader would."""
    title = until(lambda: next((title for title in visible_titles() if title in {"myBurnRate", "BURNRATE"}), None), 30) or "myBurnRate"
    result = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(Path(__file__).with_name("press_in_app.ps1")),
                             "-Window", title, "-Names", " > ".join(names), "-Seconds", str(seconds)],
                            capture_output=True, encoding="utf-8", errors="replace", timeout=seconds * len(names) + 60, check=False)
    print("      " + (result.stdout + result.stderr).strip().replace("\n", "\n      ")[:3000], flush=True)
    return result.returncode == 0


def update_in_app(released: Path, expected: str, history: dict) -> int:
    """The published update, found, downloaded, verified and installed by a released app."""
    silent(released)
    open_from_start_menu()
    check("the released version starts", until(service_pid, 90), visible_titles())
    ok, detail = usage_is(*counted_by(version_of(released), history))
    check("it counts the history, to the cent", ok, detail)
    put_claude_files(away=True)
    checked = press_in_app("More", "Settings", "General", "Check for updates")
    check("Settings can check for updates", checked)
    before = service_pid()
    offered = checked and press_in_app("Install & restart", seconds=90)
    check("the app offers the update", offered)
    picture("offered")
    if not offered:
        return report()
    check(f"the app installs {expected} by itself", until(lambda: registered_version() == expected, 240, 1), registered_version())
    check("and starts again", until(lambda: (service_pid() or before) != before, 90, 1), (before, service_pid()))
    check("a myBurnRate window is open", window("myBurnRate", 60) or window("BURNRATE", 1), visible_titles())
    ok, detail = usage_is(*counted_by(expected, history))
    check("the history is still there, to the cent", ok, detail)
    picture("updated")
    return report()


# --- the walk --------------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("new", type=Path)
    parser.add_argument("--upgrade-from", type=Path)
    parser.add_argument("--without-webview2", action="store_true")
    parser.add_argument("--standard-user", action="store_true")
    parser.add_argument("--update-in-app", metavar="VERSION")
    options = parser.parse_args()
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        print("This removes and replaces myBurnRate and its data. It runs only on a GitHub-hosted runner.", file=sys.stderr)
        return 2
    if DATA.exists() or PROGRAM.exists():
        print("myBurnRate is already here. This needs a clean computer.", file=sys.stderr)
        return 2
    for name in ("BURNRATE_NO_PRICE_FEED", "BURNRATE_NO_UPDATE_CHECK"):
        os.environ.pop(name, None)
    new, old = options.new.resolve(), options.upgrade_from and options.upgrade_from.resolve()
    if options.standard_user:
        return standard_user(new)
    history = write_history()
    if options.update_in_app:
        return update_in_app(new, options.update_in_app.removeprefix("v"), history)
    calls = sum(part[0] for part in history.values())
    dollars = sum(part[1] for part in history.values())

    if options.without_webview2:
        silent(new)
        open_from_start_menu()
        message = window("myBurnRate", 40)
        until(lambda: False, 2)
        picture("webview2-missing")
        words = " ".join(text_of(h) for h in children(message)) if message else ""
        check("a missing WebView2 is explained", message, (visible_titles(), words[:200]))
        basic = button(message, "Open the basic window", 5) if message else None
        check("the message offers the basic window", basic)
        if basic:
            click(basic)
        tk = until(lambda: next((h for h in children() if kind_of(h) == "TkTopLevel" and user32.IsWindowVisible(wintypes.HWND(h))), None), 60)
        check("the basic window opens", tk, text_of(tk) if tk else visible_titles())
        if tk:
            check("the whole window is on the screen", *fits_the_screen(tk))
        ok, detail = usage_is(calls, dollars)
        check("every call is counted, to the cent", ok, detail)
        picture("basic-window")
        return report()

    if old:
        silent(old)
        open_from_start_menu()
        check("the old version starts", until(service_pid, 90), visible_titles())
        ok, detail = usage_is(*counted_by(version_of(old), history))
        check("the old version counts the history", ok, detail)
        turned_off = until(lambda: quiet_api("/api/setup/consent", {"switches": {"zai": False}}), 20, 1)
        check("the old version turns a plan check off", turned_off and plan_checks()["BURNRATE_ENABLE_ZAI_QUOTA"] == "0", plan_checks())
        put_claude_files(away=True)
        before = service_pid()
        silent(new, "/UPDATE")
        check("the update starts the app again", until(lambda: (service_pid() or before) != before, 90), (before, service_pid()))
        kept = until(lambda: plan_checks() if plan_checks()["BURNRATE_PLAN_CHECKS"] else None, 30) or plan_checks()
        check("the update keeps the plan checks that were on, and the one that was off",
              kept == {"BURNRATE_PLAN_CHECKS": "ask" if number(version_of(old)) >= (0, 6, 43) else "on", "BURNRATE_ENABLE_ZAI_QUOTA": "0"}, kept)
    else:
        by_hand(new)
        installed_files(version_of(new))
        check("the app starts from the installer", until(service_pid, 90), visible_titles())
        check("a new installation asks before the plan checks", plan_checks()["BURNRATE_PLAN_CHECKS"] == "ask", plan_checks())
    opened = window("myBurnRate", 40)
    check("a myBurnRate window is open", opened, visible_titles())
    if opened:
        time.sleep(2)
        check("the whole window is on the screen", *fits_the_screen(opened))
    ok, detail = usage_is(calls, dollars)
    check("every call is counted, to the cent", ok, detail)
    time.sleep(3)
    picture("3-app")

    from spend_app.connection_secrets import Vault

    vault = Vault(DATA / "spend.db")
    references = [vault.put(f"made-up-key-{number}") for number in (1, 2)]
    if not old:
        uninstall_in_use()
    uninstall_quietly()
    if not old:
        put_claude_files(away=True)
    silent(new)
    open_from_start_menu()
    check("a new installation finds the old history", until(service_pid, 90))
    ok, detail = usage_is(calls, dollars)
    check("the totals are the same after installing again", ok, detail)
    picture("5-app-again")
    uninstall_everything()
    put_claude_files(away=False)
    left = [reference for reference in references if vault.backend().get_password(vault.service, reference) is not None]
    check("everything is gone: saved keys", not left, f"{len(left)} of {len(references)} left")
    check("the tools' own files are untouched", len(list((HOME / ".claude/projects").rglob("*.jsonl"))) == 20 and len(list((HOME / ".codex/sessions").rglob("*.jsonl"))) == 20)
    return report()


def report() -> int:
    print(f"\n{'READY' if not failures else 'NOT READY'}: {len(failures)} failed" + "".join("\n  - " + name for name in failures))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
