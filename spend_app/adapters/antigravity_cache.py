"""User-selected Tokscale Antigravity sync artifacts; never invokes a producer."""
import hashlib
import json
from pathlib import Path

from spend_app.adapters.common import UsageRow, stable_id, persist_rows
from spend_app.adapters.local_common import parse_millis
from spend_app.adapters.local_common import count
from spend_app.connection_paths import confined


def reduce_records(records):
    models, rows, issues = {}, {}, []
    for record in records:
        if not isinstance(record, dict):
            issues.append("invalid_antigravity_cache_metadata")
            continue
        sid = record.get("sessionId")
        if record.get("type") == "session_meta" and sid and record.get("modelId"):
            models[sid] = record["modelId"]
        if record.get("type") != "usage":
            continue
        stamp = parse_millis(record.get("timestamp"))
        response = record.get("responseId")
        if not sid or not stamp or not isinstance(response, str) or not response:
            # The producer can emit retries without response IDs. Neither a
            # position nor matching counts proves their identity against RPC.
            issues.append("antigravity_response_identity_or_time_unavailable")
            continue
        values = [count(record.get(key)) for key in ("input", "output", "cacheRead", "cacheWrite")]
        if any(value is None for value in values):
            issues.append("invalid_antigravity_token_metadata")
            continue
        inp, out, cached, writes = values
        reason = count(record.get("reasoning"))
        if reason is not None and reason > out:
            issues.append("invalid_antigravity_reasoning_detail")
            reason = None
        from spend_app.adapters.antigravity_local import canonical_model
        raw_id = stable_id("antigravity-local", response)
        row = UsageRow("antigravity_local", "antigravity", canonical_model(record.get("modelId") or models.get(sid)),
                       stamp, sid, None, inp + cached, cached, writes, 0, out, reason, None, raw_id)
        previous = rows.get(raw_id)
        if previous and previous != row:
            issues.append("conflicting_antigravity_response_copies")
            continue
        rows[raw_id] = row
    return list(rows.values()), issues


def files(root, budget=100000):
    from spend_app.connection_paths import source_files
    root = Path(root)
    broader = root.name == "antigravity-cache" or (root.is_dir() and (root / "sessions").is_dir())
    return source_files(root, ("sessions/*.jsonl",) if broader else ("*.jsonl",), budget)


def read_file(path, *, limit=None, digest=None):
    records, issues = [], []
    with confined(path).open("rb") as stream:
        index, remaining = 0, 131072
        while limit is None or index < limit:
            size = 131073 if limit is None else min(131073, remaining)
            if size <= 0:
                break
            line = stream.readline(size)
            if not line:
                break
            if digest is not None:
                digest.update(line)
            index += 1
            remaining -= len(line)
            if len(line) > 131072 or not line.endswith(b"\n") and limit is not None and remaining <= 0:
                issues.append("oversized_antigravity_metadata")
                break
            try:
                records.append(json.loads(line))
            except ValueError:
                issues.append("invalid_antigravity_cache_metadata")
    rows, parsed_issues = reduce_records(records)
    return rows, issues + parsed_issues


def _fingerprints(paths):
    # Producer files can be edited in place. Check the middle too, even
    # when the file size, timestamps, head and tail all match.
    for file in paths:
        with confined(file).open("rb") as stream:
            yield str(file), hashlib.file_digest(stream, "sha256").digest()


def ingest(*, database_path, pricing, import_path):
    from spend_app.adapters import unchanged
    from spend_app.adapters.event_identity import Observation, reconcile
    from spend_app.db import PRESERVE_EXISTING_TOOL_KEYS
    from spend_app.pricing import snapshot_pricing

    source = "antigravity_local"
    paths = list(files(import_path))
    if not paths:
        raise ValueError("Antigravity cache is not populated. Its separate producer must create supported history first.")

    pricing = snapshot_pricing(pricing)
    cache_key = unchanged.key(database_path, import_path, source)
    context = (unchanged.signature([], pricing), PRESERVE_EXISTING_TOOL_KEYS.get())
    try:
        info = Path(database_path).stat()
    except OSError:
        info = None
    if info and info.st_ino:
        context += (info.st_dev, info.st_ino)
        try:
            replayed = unchanged.replay(
                database_path, source, cache_key, lambda: (context, tuple(_fingerprints(paths)))
            )
        except OSError:
            # Read failures belong to the ordinary partial pass below.
            replayed = None
        if replayed is not None:
            return replayed

    rows, issues, fingerprints = [], [], []
    for file in paths:
        try:
            digest = hashlib.sha256()
            parsed, errors = read_file(file, digest=digest)
            fingerprints.append((str(file), digest.digest()))
            rows.extend(parsed)
            issues.extend(errors)
        except OSError:
            issues.append("antigravity_cache_unreadable")
    observations = [Observation(row, (), row.occurred_at.timestamp(), "antigravity-cache") for row in rows]
    journal = None

    def checkpoint(connection):
        nonlocal journal
        journal = ("antigravity-local:", unchanged.journal_position(connection))

    result = persist_rows(
        database_path=database_path, pricing=pricing, source=source, usage_rows=rows,
        prepare=lambda connection, _: reconcile(connection, observations, issues),
        finalize=checkpoint, issues=issues,
    )
    output = {**result, "files": len(paths), "issues": sorted(set(issues))}
    if info and info.st_ino and not issues and not result["quarantined"]:
        unchanged.remember(
            database_path, source, cache_key, (context, tuple(fingerprints)), output, journal=journal
        )
    return output
