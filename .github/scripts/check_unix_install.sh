#!/usr/bin/env bash
# Follow docs/install.md for macOS and Linux on a throwaway GitHub computer: install the wheel, open the
# sample data, open the app on made-up history, stop it and remove everything.
# usage: check_unix_install.sh <wheel> [uv]
set -u
[ "${GITHUB_ACTIONS:-}" = true ] && [ "${RUNNER_ENVIRONMENT:-}" = github-hosted ] || { echo "This runs only on a GitHub-hosted runner."; exit 2; }
wheel=$(cd "$(dirname "$1")" && pwd)/$(basename "$1"); here=$(cd "$(dirname "$0")" && pwd)
pictures=$PWD/install-check; mkdir -p "$pictures"; data=${XDG_DATA_HOME:-$HOME/.local/share}/BURNRATE; failed=0
check() { if [ "$2" = 0 ]; then echo "ok    $1${3:+  [$3]}"; else echo "FAIL  $1${3:+  [$3]}"; failed=$((failed+1)); fi; }
shot() { if [ "$(uname)" = Darwin ]; then screencapture -x "$pictures/$1.png"; else import -window root "$pictures/$1.png"; fi 2>&1 | head -2; }
[ -e "$data" ] && { echo "myBurnRate is already here."; exit 2; }

if [ "${2:-}" = uv ]; then
  uv tool install --quiet --python 3.12 "$wheel"; check "the wheel installs with uv" $?
  python=$(uv tool dir)/burnrate/bin/python; export PATH="$(uv tool dir --bin):$PATH"
else
  python3.12 -c "import tkinter" ; check "Python 3.12 has Tk" $?
  python3.12 -m venv ~/.venvs/myburnrate && . ~/.venvs/myburnrate/bin/activate; check "the environment is created" $?
  python -m pip install --quiet --disable-pip-version-check "$wheel"; check "the wheel installs" $?
  python=$(command -v python)
fi
command=$(command -v burnrate)
burnrate --version

burnrate desktop --demo & demo=$!; sleep 8
kill -0 $demo 2>/dev/null; check "the sample data window stays open" $?; shot 1-sample-data
[ ! -e "$data/spend.db" ]; check "sample data records nothing" $?
kill $demo 2>/dev/null; wait $demo 2>/dev/null

expected=$("$python" "$here/made_up_history.py"); echo "      by hand: $expected"
burnrate desktop > window.log 2>&1 & app=$!
"$python" "$here/made_up_history.py" --check "$expected"; check "every call is counted, to the cent" $?
sleep 4; kill -0 $app 2>/dev/null; check "the window stays open" $? "$(tail -1 window.log)"; shot 2-app
grep -qx "BURNRATE_PLAN_CHECKS=ask" "$data/.env"; check "a new installation asks before the plan checks" $? "$(grep PLAN_CHECKS "$data/.env" 2>&1)"
modes=$("$python" - "$data" <<'P'
import os, sys
root = sys.argv[1]; print(oct(os.stat(root).st_mode & 0o777), oct(os.stat(root + "/spend.db").st_mode & 0o777))
P
); case $modes in "0o700 "*) check "only this user can read the data" 0 "$modes";; *) check "only this user can read the data" 1 "$modes";; esac

kill $app; wait $app 2>/dev/null; sleep 1
pid=$(cat "$data/run/burnrate.pid"); kill -0 "$pid"; check "the background service keeps recording" $?
kill "$(cat "$data/run/burnrate.pid")"; for _ in $(seq 40); do kill -0 "$pid" 2>/dev/null || break; sleep .25; done
! kill -0 "$pid" 2>/dev/null; check "the documented command stops it" $?
burnrate wipe --credentials --data --yes; check "wipe ends well" $?
[ ! -e "$data/spend.db" ]; check "the history is deleted" $? "$(find "$data" -type f 2>/dev/null | sed "s|$HOME|~|" | tr '\n' ' ')"
if [ "${2:-}" = uv ]; then uv tool uninstall --quiet burnrate; else python -m pip uninstall --quiet -y burnrate; fi; [ ! -e "$command" ]; check "the package is removed" $?
echo; [ $failed = 0 ] && echo READY || echo "NOT READY: $failed failed"; exit $((failed > 0))
