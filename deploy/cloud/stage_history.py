"""Build a new, offline tenant database from a trusted single-owner hub.

Run on the hub host. Never open an existing output or write the source.
The private device map is for matching verified Cloud enrollments at cutover.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3


HISTORY = {
    "usage_events", "unpriced_usage_events", "sessions", "subscriptions",
    "subscription_plans", "subscription_daily_costs", "model_prices", "balance_samples",
    "pricing_gaps", "pricing_gap_events", "coverage_gap_events", "agent_runs", "quotas",
    "usage_cache_revisions", "unpriced_pending", "pricing_gap_dirty", "provider_cost_buckets",
    "provider_cost_changes", "quota_pace_samples", "subscription_transfer_links", "subscription_exclusions",
}
META = {
    "schema_version", "subscription_store.v1", "subscription_seed_version",
    "cache.usage-revisions.v1", "quotas.observed_at.v1", "quotas.origin_uniqueness.v1",
    "provider_cost_changes.initialized.v1", "usage_changes.initialized.v1",
    "usage_keys.compact.v2", "usage_keys.compact.v3", "sync.safe_storage.v1",
    "sync.activity_tool_labels.v1", "profiles.migrated.v1",
}


def stage(source: Path, directory: Path):
    directory.mkdir(mode=0o700)
    target = directory / "spend.db"
    db = sqlite3.connect(target, uri=True)
    try:
        db.execute("ATTACH DATABASE ? AS old", (source.resolve(strict=True).as_uri() + "?mode=ro",))
        db.execute("BEGIN")
        meta = dict(db.execute("SELECT key,value FROM old.app_meta"))
        machines = json.loads(meta["machines.v1"])["machines"]
        if len(json.loads(meta["accounts.v1"])["users"]) != 1:
            raise ValueError("Expected a single owner")
        devices = {}
        mirror = {}
        mapping = {}
        for mid, item in machines.items():
            device = item.get("device_id", "")
            if item.get("revoked") or not re.fullmatch(r"[A-Za-z0-9._-]{8,128}", device):
                raise ValueError("Review revoked or unbound computers before migration")
            new = hashlib.sha256(("burnrate-cloud-v1:" + device).encode()).hexdigest()[:16]
            if new in devices:
                raise ValueError("Duplicate computer")
            devices[new] = device
            mapping[mid] = new
            mirror[new] = {key: item.get(key) for key in (
                "name", "reported_name", "os", "created_at", "last_seen_at", "events_pushed"
            )}
            # Explicitly mark this as display-only. The legacy hub upgrade
            # otherwise asks each imported computer to rotate on every push.
            mirror[new].update(id=new, owner_name=item["name"], token_hash="", revoked=False, rotation_required=False)

        def translate(value):
            if not isinstance(value, str) or not value.startswith(("m:", "sync:")):
                return value
            prefix, mid, *rest = value.split(":", 2)
            return ":".join([prefix, mapping[mid], *rest])

        db.create_function("remap", 1, translate)
        schema = db.execute(
            "SELECT type,name,sql FROM old.sqlite_master WHERE sql IS NOT NULL "
            "AND name NOT LIKE 'sqlite_%' ORDER BY type='table' DESC, type='trigger'"
        ).fetchall()
        for kind, name, sql in schema:
            if kind == "table":
                db.execute(sql)
        counts = {}
        for table in sorted(HISTORY):
            columns = [r[1] for r in db.execute(f"PRAGMA main.table_info({table})")]
            if not columns:
                # Both tables are created only on first use.
                if table in {"subscription_transfer_links", "subscription_exclusions"}:
                    continue
                raise ValueError(f"Missing history table {table}")
            fields = ",".join(
                f'remap("{c}")' if c in {"raw_id", "sample_raw_id", "session_id"}
                or (table, c) in {("agent_runs", "id"), ("quotas", "source"), ("balance_samples", "source")}
                else f'"{c}"' for c in columns
            )
            db.execute(f"INSERT INTO main.{table} SELECT {fields} FROM old.{table}")
            counts[table] = db.execute(f"SELECT count(*) FROM main.{table}").fetchone()[0]
            if counts[table] != db.execute(f"SELECT count(*) FROM old.{table}").fetchone()[0]:
                raise ValueError(f"Row mismatch in {table}")
        clean = {k: v for k, v in meta.items() if k in META}
        clean["machines.v1"] = json.dumps({"version": 1, "machines": mirror})
        db.executemany("INSERT INTO main.app_meta(key,value) VALUES(?,?)", clean.items())
        for kind, name, sql in schema:
            if kind != "table":
                db.execute(sql)
        for table in ("usage_events", "unpriced_usage_events"):
            if db.execute(
                f"SELECT 1 FROM old.{table} a LEFT JOIN main.{table} b ON a.id=b.id "
                "WHERE b.id IS NULL OR b.raw_id IS NOT remap(a.raw_id) OR b.cost_usd IS NOT a.cost_usd "
                "OR b.input_tokens IS NOT a.input_tokens OR b.output_tokens IS NOT a.output_tokens LIMIT 1"
            ).fetchone():
                raise ValueError(f"History mismatch in {table}")
        if db.execute("PRAGMA main.foreign_key_check").fetchone():
            raise ValueError("Invalid history references")
        if db.execute("PRAGMA main.integrity_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite integrity check failed")
        db.commit()
        (directory / "devices.json").write_text(json.dumps(devices), encoding="utf-8")
        return {"computers": len(devices), "rows": counts, "bytes": target.stat().st_size}
    finally:
        db.close()


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    print(json.dumps(stage(args.source, args.directory)))
