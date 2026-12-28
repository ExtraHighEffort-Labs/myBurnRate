"""Compact storage for the per-session dedup state kept in ``app_meta``.

Two families of ``app_meta`` values are accounting-critical dedup state that the
local collectors keep, one value per session:

- ``opencode.granular.v1:<session>:<digest>`` holds an OpenCode session's
  message ranks, start times and coarse-token allocations;
- ``codex.counter-ranges.v1:<session>:<digest>`` holds the counter intervals a
  Codex session has already had counted.

A collector rewrites the whole value whenever it reconciles that session, and
the largest is close to 1 MB of JSON. Since schema 14 a value is stored as a
zlib-compressed BLOB of canonical JSON (sorted keys, compact separators) under
the same key: about a third of the bytes and a quarter of the pages per
rewrite. Nothing here drops or reinterprets an entry. The decoded object is
exactly what ``json.loads`` returned from the text form.

Reads accept both forms: a BLOB is the compact form, text is what earlier
versions stored. Writes always store the compact form and do nothing when the
stored value already equals the new one. :func:`migrate_step` re-encodes the
values an earlier version left as text, a bounded amount per call.
"""

from __future__ import annotations

import json
import sqlite3
import zlib
from pathlib import Path

from spend_app.db import _table_exists, collection_reader, connect, utc_now

FAMILIES = ("opencode.granular.v1:", "codex.counter-ranges.v1:")
MARKER = "session_state.migrated.v1"
# JSON text re-encoded by one migration step: about 0.1-0.2 s with the write
# lock held (measured on a 26 MB snapshot: eight steps, 0.85 s in total).
STEP_BYTES = 4_000_000
_SCAN_ROWS = 512

_UPSERT = (
    "INSERT INTO app_meta(key,value) VALUES(?,?) "
    "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
)


def is_state_key(key) -> bool:
    """True for a key of either family."""
    return isinstance(key, str) and key.startswith(FAMILIES)


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def encode(text: str) -> bytes:
    return zlib.compress(text.encode("utf-8"), 6)


def stored_text(stored) -> str:
    """The JSON text a stored value holds, in either form."""
    if isinstance(stored, (bytes, bytearray)):
        return zlib.decompress(bytes(stored)).decode("utf-8")
    return stored


def decode(stored):
    """The object a stored value holds, in either form."""
    return json.loads(stored_text(stored))


def read(connection: sqlite3.Connection, key: str, default):
    row = connection.execute(
        "SELECT value FROM app_meta WHERE key=?", (key,)
    ).fetchone()
    return decode(row[0]) if row is not None else default


def write(connection: sqlite3.Connection, key: str, value) -> bool:
    """Store ``value`` in the compact form. False when the stored value already equals it."""
    text = canonical(value)
    row = connection.execute(
        "SELECT value FROM app_meta WHERE key=?", (key,)
    ).fetchone()
    if row is not None and _holds(row[0], text):
        return False
    connection.execute(_UPSERT, (key, encode(text)))
    return True


def read_many(connection: sqlite3.Connection, keys) -> dict:
    """The stored (still encoded) value of every key that exists."""
    keys = list(keys)
    width = min(500, connection.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER))
    found = {}
    for start in range(0, len(keys), width):
        chunk = keys[start : start + width]
        marks = ",".join("?" for _ in chunk)
        for key, stored in connection.execute(
            f"SELECT key, value FROM app_meta WHERE key IN ({marks})", chunk
        ):
            found[key] = stored
    return found


def write_many(connection: sqlite3.Connection, entries) -> int:
    """:func:`write` for distinct ``(key, value, stored)`` entries.

    ``stored`` is what :func:`read_many` returned for the key (None when absent)
    in this same write transaction, with no write to the key since.
    """
    rows = []
    for key, value, stored in entries:
        text = canonical(value)
        if stored is None or not _holds(stored, text):
            rows.append((key, encode(text)))
    if rows:
        connection.executemany(_UPSERT, rows)
    return len(rows)


def _holds(stored, text: str) -> bool:
    try:
        return stored_text(stored) == text
    except (ValueError, zlib.error):
        # Cannot be decoded: replaced, as every write replaced the old value.
        return False


def migrate_step(path, *, budget: int = STEP_BYTES) -> int:
    """Re-encode up to about ``budget`` bytes of still-text values in one transaction.

    Returns how many values were converted; 0 once nothing is left (then the
    done marker is written and later calls only look it up). Each value is
    replaced by a single UPDATE inside one ``BEGIN IMMEDIATE`` transaction, so a
    reader sees the whole old or the whole new value, and a run stopped at any
    point resumes at the values that are still text. A text value that is not
    JSON is left as it was: reading it fails exactly as before, and it must not
    make every later pass retry it.
    """
    path = Path(path)
    if not path.exists():
        return 0
    # Keep the migration and its marker transactional. A completed migration
    # needs only a fresh read, never a per-process assumption about the file.
    with collection_reader(path, fallback=None) as reader:
        if reader is not None and _table_exists(reader, "app_meta") and reader.execute(
            "SELECT 1 FROM app_meta WHERE key=?", (MARKER,)
        ).fetchone():
            return 0
    with connect(path) as connection:
        if not _table_exists(connection, "app_meta"):
            return 0  # not initialized yet
        if connection.execute(
            "SELECT 1 FROM app_meta WHERE key=?", (MARKER,)
        ).fetchone():
            return 0
        connection.execute("BEGIN IMMEDIATE")
        pending = []
        for prefix in FAMILIES:
            # A key range (not LIKE) so the primary-key index is used.
            pending += connection.execute(
                "SELECT key, length(value) FROM app_meta "
                "WHERE key >= ? AND key < ? AND typeof(value)='text' ORDER BY key LIMIT ?",
                (prefix, prefix[:-1] + chr(ord(prefix[-1]) + 1), _SCAN_ROWS),
            ).fetchall()
        chosen, size = [], 0
        for key, length in pending:
            if chosen and size + length > budget:
                break
            chosen.append(key)
            size += length
        converted = 0
        for key in chosen:
            row = connection.execute(
                "SELECT value FROM app_meta WHERE key=?", (key,)
            ).fetchone()
            try:
                blob = encode(canonical(json.loads(row[0])))
            except (TypeError, ValueError):
                continue  # not JSON: left as it is
            connection.execute("UPDATE app_meta SET value=? WHERE key=?", (blob, key))
            converted += 1
        if not chosen or not converted:
            left = sum(
                connection.execute(
                    "SELECT COUNT(*) FROM app_meta WHERE key >= ? AND key < ? AND typeof(value)='text'",
                    (prefix, prefix[:-1] + chr(ord(prefix[-1]) + 1)),
                ).fetchone()[0]
                for prefix in FAMILIES
            )
            connection.execute(
                "INSERT INTO app_meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO NOTHING",
                (MARKER, json.dumps({"at": utc_now(), "left": left})),
            )
        return converted
