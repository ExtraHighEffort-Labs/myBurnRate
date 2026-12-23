"""Fixed display labels for live sessions, stored here and shared with a paired hub."""

from pathlib import Path

from spend_app.db import connect


ACTIVITY_TOOLS = {
    "antigravity": "Antigravity",
    "claude": "Claude Code",
    "codex": "Codex",
    "grok": "Grok Build",
    "opencode": "OpenCode",
    "traycer": "Traycer",
    "zcode": "ZCode",
}


def synced_activity_name(identifier: str | None) -> str:
    if not identifier:
        return "Coding tool"
    raw_id = identifier.split(":", 2)[-1] if identifier.startswith("m:") else identifier
    return ACTIVITY_TOOLS.get(raw_id.partition(":")[0], "Coding tool")


def scrub_synced_activity_titles(path: Path) -> None:
    """Replace historical imported titles without modifying local activity."""
    marker = "sync.activity_tool_labels.v1"
    with connect(path) as connection:
        if connection.execute("SELECT 1 FROM app_meta WHERE key=?", (marker,)).fetchone():
            return
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute("SELECT 1 FROM app_meta WHERE key=?", (marker,)).fetchone():
            return
        rows = connection.execute("SELECT id, name FROM agent_runs WHERE id GLOB 'm:*'").fetchall()
        connection.executemany(
            "UPDATE agent_runs SET name=? WHERE id=?",
            ((label, row["id"]) for row in rows if (label := synced_activity_name(row["id"])) != row["name"]),
        )
        connection.execute("INSERT INTO app_meta(key,value) VALUES(?, '1')", (marker,))


_NAMES_CLEARED: set[str] = set()


def clear_stored_session_names(path: Path) -> None:
    """Once per database, replace the session names earlier versions stored with tool labels.

    Those names could hold the start of a prompt. The table is emptied and written
    again with ``secure_delete`` on, which also zeroes what deleted rows left behind
    in its pages. The next activity poll puts back the names a person typed.
    """
    resolved = str(Path(path).resolve())
    if resolved in _NAMES_CLEARED:
        return
    marker = "activity.fixed_labels.v1"
    with connect(path) as connection:
        connection.execute("PRAGMA secure_delete = ON")
        connection.execute("BEGIN IMMEDIATE")
        if connection.execute("SELECT 1 FROM app_meta WHERE key=?", (marker,)).fetchone() is None:
            rows = connection.execute(
                "SELECT id, model_key, state, started_at, last_seen_at FROM agent_runs"
            ).fetchall()
            connection.execute("DELETE FROM agent_runs")
            connection.executemany(
                "INSERT INTO agent_runs(id, name, model_key, state, started_at, last_seen_at) VALUES(?, ?, ?, ?, ?, ?)",
                ((row["id"], synced_activity_name(row["id"]), *tuple(row)[1:]) for row in rows),
            )
            connection.execute("INSERT INTO app_meta(key, value) VALUES(?, '1')", (marker,))
    _NAMES_CLEARED.add(resolved)
