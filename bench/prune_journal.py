"""Time scheduled maintenance on a synthetic journal. Run python -m bench.prune_journal 100000 5."""

import argparse
import tempfile
from pathlib import Path
from statistics import median
from time import perf_counter_ns
from unittest.mock import patch

from spend_app import db, scheduler


def measure(path: Path, rows: int, repeats: int) -> None:
    db.initialize(path)
    with db.connect(path) as conn:
        conn.execute(
            """WITH RECURSIVE ids(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM ids WHERE i<?)
               INSERT INTO usage_changes(raw_id) SELECT printf('northwind:%016x',i) FROM ids""",
            (rows,),
        )
    clock = scheduler.PruneClock()
    assert not clock.after_pass(path, 0, now_wall=1_000_000.0)
    elapsed = 0

    def start_timing(conn):
        # The first DELETE acquires the writer lock. Time the rest of the
        # transaction up to COMMIT, excluding commit and connection teardown.
        db.prune_ingest_runs(conn)
        assert conn.in_transaction
        started = perf_counter_ns()

        def trace(sql):
            if sql.startswith("COMMIT"):
                transactions.append((perf_counter_ns() - started) / 1e6)

        conn.set_trace_callback(trace)

    for case in ("first", "idle", "append", "duplicate"):
        totals, transactions = [], []
        for i in range(1 if case == "first" else repeats):
            if case in ("append", "duplicate"):
                key = rows + i + 1 if case == "append" else i + 1
                with db.connect(path) as conn:
                    conn.execute("INSERT INTO usage_changes(raw_id) VALUES(printf('northwind:%016x',?))", (key,))
            elapsed += scheduler.PRUNE_INTERVAL_SECONDS + 1
            with patch.object(scheduler, "prune_ingest_runs", start_timing):
                start = perf_counter_ns()
                ran = clock.after_pass(path, elapsed, now_wall=1_000_000.0 + elapsed)
                totals.append((perf_counter_ns() - start) / 1e6)
                assert ran
        with db.connect(path) as conn:
            count, low, high = conn.execute("SELECT COUNT(*),MIN(seq),MAX(seq) FROM usage_changes").fetchone()
            marks = conn.execute("SELECT COUNT(*) FROM usage_change_marks").fetchone()[0]
        assert count == (rows if case in ("first", "idle") else rows + repeats)
        assert low == (repeats + 1 if case == "duplicate" else 1)
        assert high == marks == count + low - 1
        assert len(transactions) == len(totals)
        print(f"{case:10} n={len(totals)} median ms {median(totals):.3f} "
              f"writer interval ms {median(transactions):.3f} rows={count} marks={marks}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rows", type=int)
    parser.add_argument("repeats", type=int)
    args = parser.parse_args()
    if not 1 <= args.repeats <= args.rows:
        parser.error("expected rows >= repeats >= 1")
    with tempfile.TemporaryDirectory() as root:
        measure(Path(root) / "synthetic.db", args.rows, args.repeats)
