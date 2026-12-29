"""Cold Grok JSONL parses using only temporary synthetic logs.

Run `python -m bench.grok_logs --lines 20000 --every 40` from the checkout.
Use --every 2 for dense logs. Compare rows_sha256 across checkouts with the
same Python version. Peak and retained bytes are Python allocations measured
in a separate parse after the untraced latency samples.
"""

import argparse
import gc
import hashlib
import json
import statistics
import tempfile
import time
import tracemalloc
from datetime import UTC, datetime, timedelta
from pathlib import Path

from spend_app.adapters import grok_local, grok_native


def write_log(path, lines, every):
    start = datetime(2026, 10, 20, tzinfo=UTC)
    start_ms = int(start.timestamp() * 1000)
    with path.open("w", encoding="utf-8") as stream:
        for i in range(lines):
            usage = (i + 1) % every == 0
            if path.name == "updates.jsonl":
                update = {"sessionUpdate": "progress", "_meta": {"modelId": "grok-4.6"}}
                if usage:
                    update = {"sessionUpdate": "turn_completed", "elapsed_ms": 1000, "usage": {
                        "inputTokens": 1000, "cachedReadTokens": 800, "cachedWriteTokens": 0,
                        "outputTokens": 20, "reasoningTokens": 5, "modelUsage": {"grok-4.6": {}},
                    }}
                record = {"params": {"sessionId": "northwind", "update": update,
                                     "_meta": {"agentTimestampMs": start_ms + i * 1000, "eventId": str(i)}}}
            else:
                msg = "model changed" if i == 0 else "shell.turn.progress"
                ctx = {"model": "grok-4.6"} if i == 0 else {"loop_index": i, "model_elapsed_ms": 12}
                if usage:
                    msg = "shell.turn.inference_done"
                    ctx = {"loop_index": i, "prompt_tokens": 1000, "cached_prompt_tokens": 800,
                           "completion_tokens": 20, "reasoning_tokens": 5}
                record = {"msg": msg, "pid": 2116, "sid": "northwind", "ts": (start + timedelta(seconds=i)).isoformat(),
                          "ctx": ctx, "src": "shell", "lvl": "info"}
            stream.write(json.dumps(record, separators=(",", ":")) + "\n")


def measure(path, lines, every, reps):
    write_log(path, lines, every)
    samples, hashes = [], set()
    for i in range(reps + 2):
        grok_local.reset_state()
        gc.collect()
        trace = i == reps + 1
        if trace:
            tracemalloc.start()
        start = time.perf_counter()
        if path.name == "updates.jsonl":
            rows, issues, found, models = grok_native.read_source(path.parent, listed=[path])
            assert found == 1 and models == {"northwind": frozenset({"supergrok:grok-4.6"})}
        else:
            rows, state = grok_local.parse_log(path)
            assert state["offset"] == path.stat().st_size
            issues = state["issues"]
        elapsed = (time.perf_counter() - start) * 1000
        if trace:
            retained, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
        elif i:  # Discard the first pass to warm imports and the OS file cache.
            samples.append(round(elapsed, 2))
        assert not issues and len(rows) == lines // every
        assert all((row.model_key, row.input_tokens, row.cached_input_tokens, row.output_tokens, row.reasoning_tokens)
                   == ("supergrok:grok-4.6", 1000, 800, 20, 5) for row in rows)
        hashes.add(hashlib.sha256(repr(rows).encode()).hexdigest())
        del rows
    assert len(hashes) == 1
    print(json.dumps({"file": path.name, "lines": lines, "every": every, "rows": lines // every,
                      "source_bytes": path.stat().st_size, "timings_ms": samples, "median_ms": statistics.median(samples),
                      "peak_bytes": peak, "retained_bytes": retained, "rows_sha256": hashes.pop()}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lines", type=int, default=20_000)
    parser.add_argument("--every", type=int, default=40, help="One usage row per N records (first record sets the model)")
    parser.add_argument("--reps", type=int, default=3)
    parser.add_argument("--file", choices=("updates.jsonl", "unified.jsonl"))
    args = parser.parse_args()
    if not 2 <= args.every <= args.lines or args.reps < 1:
        parser.error("require 2 <= every <= lines and at least one rep")
    with tempfile.TemporaryDirectory() as root:
        for name in [args.file] if args.file else ["updates.jsonl", "unified.jsonl"]:
            measure(Path(root) / name, args.lines, args.every, args.reps)
