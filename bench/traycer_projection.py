"""Synthetic legacy chat.db benchmark. Run from the checkout root with an isolated home.

python -m bench.traycer_projection 64 65 96 512
Repeat with --ingest for full adapter passes or add --trace for separate memory runs.
Each trial reads a fresh store, reads it unchanged, then appends one turn to the last chat.
"""

import argparse
import gc
import hashlib
import json
import sqlite3
import tempfile
import time
import tracemalloc
from contextlib import closing
from pathlib import Path
from statistics import median
from unittest.mock import patch

from spend_app import db
from spend_app.adapters import traycer_local as traycer, unchanged
from spend_app.pricing import PricingEngine


def projection(markers, turns):
    start = 1_788_300_000_000
    events = [
        {"body": {"type": "turn.progress", "timestamp": start + i, "metadata": {"sequence": i}}}
        for i in range(markers)
    ]
    usage = {"inputTokens": 1000, "outputTokens": 100, "cacheReadInputTokens": 600,
             "cacheCreationInputTokens": 0, "totalTokens": 1100}
    for i in range(turns):
        events.append({"body": {"type": "turn.completed", "timestamp": start + markers + i,
                                "metadata": {"usage": usage}}})
    return json.dumps({"settings": {"harnessId": "grok", "model": "grok-4.6"}, "events": events},
                      separators=(",", ":"))


def stored_rows(database):
    with closing(sqlite3.connect(database)) as connection:
        connection.row_factory = sqlite3.Row
        for table in ("usage_events", "unpriced_usage_events"):
            for row in connection.execute(f"SELECT * FROM {table} ORDER BY id"):
                yield table, tuple(row[k] for k in row.keys() if k != "ingested_at")


def trial(root, chats, markers, pricing, trace):
    source = root / "sample" / "epic" / "chat" / "chat.db"
    source.parent.mkdir(parents=True)
    database = root / "spend.db"
    if pricing is not None:
        db.initialize(database)
    traycer.reset_projection_cache()
    unchanged.reset_state()
    original = traycer.parse_projection

    def counted(**kwargs):
        nonlocal calls
        calls += 1
        return original(**kwargs)

    with closing(sqlite3.connect(source)) as conn, patch.object(traycer, "parse_projection", counted):
        conn.execute("CREATE TABLE chat_projection(chat_id TEXT PRIMARY KEY, through_seq INTEGER, "
                     "projection_json TEXT, created_at INTEGER, updated_at INTEGER)")
        initial = projection(markers, 1)
        conn.executemany("INSERT INTO chat_projection VALUES(?, ?, ?, 1, 1)",
                         ((str(i), markers + 1, initial) for i in range(chats)))
        conn.commit()
        timings, parses, body = [], [], hashlib.sha256()
        for phase in ("cold", "steady", "append"):
            if phase == "append":
                conn.execute("UPDATE chat_projection SET through_seq=through_seq+1, projection_json=?, "
                             "updated_at=2 WHERE chat_id=?", (projection(markers, 2), str(chats - 1)))
                conn.commit()
            calls = 0
            gc.collect()
            if trace:
                tracemalloc.start()
            start = time.perf_counter()
            if pricing is None:
                result = traycer.parse_database(source)
            else:
                result = traycer.ingest(database_path=database, pricing=pricing, database_glob=str(source))
            elapsed = (time.perf_counter() - start) * 1000
            if trace:
                timings.append(tracemalloc.get_traced_memory()[1])
                tracemalloc.stop()
            else:
                timings.append(round(elapsed, 3))
            parses.append(calls)
            assert len(traycer._PROJECTION_CACHE) <= 64
            expected = chats + (phase == "append")
            if pricing is not None:
                assert result["eventsSeen"] == expected and not result["issues"]
                assert bool(result.get("unchanged")) == (phase == "steady")
                saved = list(stored_rows(database))
                assert len(saved) == expected
                body.update(repr(saved).encode())
            else:
                assert len(result) == expected
            body.update(repr(result).encode())
            del result
    return timings, parses, body.hexdigest(), len(initial)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("chats", type=int, nargs="+")
    parser.add_argument("--markers", type=int, default=1500)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--ingest", action="store_true")
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    if min(args.chats) < 1 or args.rounds < 1 or args.markers < 0:
        parser.error("use positive chat and round counts and a nonnegative marker count")
    assert Path(traycer.__file__).resolve() == Path("spend_app/adapters/traycer_local.py").resolve()
    pricing = PricingEngine.load(Path("pricing")) if args.ingest else None
    for chats in args.chats:
        samples = []
        previous = None
        for _ in range(1 if args.trace else args.rounds):
            with tempfile.TemporaryDirectory() as tmp:
                times, calls, digest, size = trial(Path(tmp), chats, args.markers, pricing, args.trace)
            if previous is not None:
                assert (calls, digest) == previous
            previous = calls, digest
            samples.append(times)
        print(json.dumps({"mode": "ingest" if args.ingest else "parse_database", "chats": chats,
                          "bytes_per_chat": size, "phases": ["cold", "steady", "append"],
                          "peak_bytes" if args.trace else "median_ms": list(map(median, zip(*samples))),
                          "samples": samples, "parse_calls": calls, "body_sha256": digest}), flush=True)


if __name__ == "__main__":
    main()
