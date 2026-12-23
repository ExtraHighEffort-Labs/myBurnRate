"""Made-up Claude Code and Codex history for the installation checks, with totals worked out here.

usage: made_up_history.py                      writes it into the home folder and prints "<calls> <dollars>"
       made_up_history.py --check "<that>"     waits until the running app shows the same total (macOS and Linux)
"""

from __future__ import annotations

import json
import os
import random
import sys
import time
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

HOME = Path.home()


def write_history() -> dict:
    """Claude Code and Codex files, with the calls and dollars they stand for."""
    rng = random.Random(43)
    stamp = lambda moment: moment.isoformat().replace("+00:00", "Z")
    base = datetime(2026, 12, 5, 9, tzinfo=UTC)
    totals = {"claude": [0, 0.0], "codex": [0, 0.0], "vscode": [0, 0.0]}
    for session in range(20):  # Claude Opus 5.5: $4 in, $0.20 cached, $5 and $8 cache write, $20 out
        sid = str(uuid.UUID(int=rng.getrandbits(128), version=4))
        moment, lines = base + timedelta(hours=9 * session), []
        for call in range(25):
            moment += timedelta(minutes=1)
            fresh, short, long, cached, out = (rng.randint(10, 900) for _ in range(5))
            lines.append(json.dumps({
                "type": "assistant", "timestamp": stamp(moment), "sessionId": sid, "uuid": str(uuid.UUID(int=rng.getrandbits(128), version=4)),
                "requestId": f"req_{session}_{call}", "cwd": "C:\\work\\demo",
                "message": {"id": f"msg_{session}_{call}", "role": "assistant", "model": "claude-opus-5-5", "content": [],
                            "usage": {"input_tokens": fresh, "cache_creation_input_tokens": short + long,
                                      "cache_creation": {"ephemeral_5m_input_tokens": short, "ephemeral_1h_input_tokens": long},
                                      "cache_read_input_tokens": cached, "output_tokens": out}}}))
            totals["claude"][0] += 1
            totals["claude"][1] += (fresh * 4 + short * 5 + long * 8 + cached * 0.2 + out * 20) / 1e6
        path = HOME / ".claude/projects/C--work-demo" / f"{sid}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    for session in range(20):  # GPT-5.6 Sol from 1 December 2026: $5 in, $0.50 cached, $30 out
        kind = "vscode" if session % 2 else "codex"
        origin = ("codex_vscode", "vscode") if session % 2 else ("codex_cli_rs", "cli")
        sid = str(uuid.UUID(int=rng.getrandbits(128), version=4))
        moment, total = base + timedelta(hours=9 * session + 2), [0, 0, 0]
        lines = [
            json.dumps({"timestamp": stamp(moment), "type": "session_meta", "payload": {
                "id": sid, "timestamp": stamp(moment), "originator": origin[0], "source": origin[1], "cwd": "C:\\work\\demo"}}),
            json.dumps({"timestamp": stamp(moment), "type": "turn_context", "payload": {"model": "gpt-5.6-sol"}}),
        ]
        for _ in range(25):
            moment += timedelta(minutes=1)
            call = [rng.randint(2000, 9000), 1000, rng.randint(100, 900)]
            total = [a + b for a, b in zip(total, call, strict=True)]
            usage = [{"input_tokens": v[0], "cached_input_tokens": v[1], "output_tokens": v[2],
                      "reasoning_output_tokens": 0, "total_tokens": v[0] + v[2]} for v in (total, call)]
            lines.append(json.dumps({"timestamp": stamp(moment), "type": "event_msg", "payload": {
                "type": "token_count", "info": {"total_token_usage": usage[0], "last_token_usage": usage[1]}}}))
            totals[kind][0] += 1
            totals[kind][1] += ((call[0] - call[1]) * 5 + call[1] * 0.5 + call[2] * 30) / 1e6
        path = HOME / ".codex/sessions/2026/12/05" / f"rollout-2026-12-05T09-00-{session:02d}-{sid}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return totals


def read_total(data: Path) -> dict:
    """The all-time total from the local service of the app whose data folder this is."""
    from spend_app.local_access import read_local_key

    port = (data / "run/burnrate.port").read_text().strip()
    request = urllib.request.Request(f"http://127.0.0.1:{port}/api/spend/usage?period=all&machine=all",
                                     headers={"Authorization": "Bearer " + (read_local_key(data / "spend.db") or "")})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=15) as response:
        return json.load(response)["total"]


def main() -> int:
    if len(sys.argv) < 3:
        parts = write_history().values()
        print(sum(part[0] for part in parts), f"{sum(part[1] for part in parts):.6f}")
        return 0
    calls, dollars = sys.argv[2].split()
    data = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local/share") / "BURNRATE"
    seen: dict = {}
    end = time.monotonic() + 90
    while time.monotonic() < end:
        try:
            seen = read_total(data)
        except (OSError, ValueError):
            pass
        if seen.get("events") == int(calls) and abs((seen.get("valueUsd") or 0) - float(dollars)) < 0.005:
            print(f"      app: {seen['events']} {seen['valueUsd']:.6f}")
            return 0
        time.sleep(1)
    print("      app:", seen.get("events"), seen.get("valueUsd"))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
