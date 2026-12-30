from __future__ import annotations

import json
import os
import sqlite3
from datetime import UTC, datetime

from spend_app import limits
from spend_app.adapters import PROVIDERS as ADAPTER_PROVIDERS
from spend_app.adapters import REGISTRY as ADAPTER_REGISTRY
from spend_app.db import connect
from spend_app.limits import (
    _antigravity_active_sessions,
    _codex_active_sessions,
    _claude_active_sessions,
    _zcode_active_sessions,
)
from spend_app.providers import (
    CAPABILITIES,
    EXACTNESS,
    PROVIDERS,
    REGISTRY,
    STABILITIES,
    capability_reports,
)
from spend_app.quotas import agent_run_records, poll_activity


def test_codex_activity_uses_in_progress_turns_and_rejects_stale_or_archived(tmp_path) -> None:
    state_path = tmp_path / "state.sqlite"
    history_path = tmp_path / "history.sqlite"
    now = datetime(2026, 9, 4, 12, tzinfo=UTC)
    current = int(now.timestamp())

    with sqlite3.connect(state_path) as state:
        state.execute(
            "CREATE TABLE threads(id TEXT PRIMARY KEY,name TEXT,title TEXT,model TEXT,updated_at INTEGER,archived INTEGER)"
        )
        state.executemany(
            "INSERT INTO threads VALUES(?,?,?,?,?,?)",
            (
                ("current", "Current Codex task", "fallback", "gpt-5.6-sol", current - 5, 0),
                ("stale", "Stale task", "fallback", "gpt-5.6-terra", current - 7 * 3600, 0),
                ("archived", "Archived task", "fallback", "gpt-5.6-luna", current - 5, 1),
                ("done", "Completed task", "fallback", "gpt-5.6-sol", current - 5, 0),
            ),
        )
    with sqlite3.connect(history_path) as history:
        history.execute(
            "CREATE TABLE thread_turns(thread_id TEXT,status TEXT,started_at INTEGER,completed_at INTEGER)"
        )
        history.executemany(
            "INSERT INTO thread_turns VALUES(?,?,?,?)",
            (
                ("current", "inProgress", current - 60, None),
                ("stale", "inProgress", current - 8 * 3600, None),
                ("archived", "inProgress", current - 60, None),
                ("done", "completed", current - 60, current - 10),
            ),
        )

    sessions = _codex_active_sessions(state_path, history_path, now=now)
    assert sessions == [
        {
            "sessionId": "current",
            "model": "gpt-5.6-sol",
            "startedAt": "2026-09-04T11:59:00Z",
            "lastSeenAt": "2026-09-04T11:59:55Z",
        }
    ]
    records = agent_run_records({"codexSessions": sessions})
    assert [(row.id, row.name, row.model_key, row.state) for row in records] == [
        ("codex:current", "Codex", "gpt-5.6-sol", "live")
    ]


def test_codex_activity_only_normalizes_unfinished_statuses(tmp_path, monkeypatch) -> None:
    now = datetime(2026, 9, 4, 12, tzinfo=UTC)
    current = int(now.timestamp())
    state, history = tmp_path / "state.sqlite", tmp_path / "history.sqlite"
    _write_sqlite(
        state,
        "CREATE TABLE threads(id TEXT PRIMARY KEY,model TEXT,updated_at INTEGER,archived INTEGER)",
        {"threads": [(key, None, current, 0) for key in ("live", "tied", "superseded")]},
    )
    _write_sqlite(
        history,
        "CREATE TABLE thread_turns(thread_id TEXT,status TEXT,started_at INTEGER,completed_at INTEGER);"
        "CREATE INDEX by_thread ON thread_turns(thread_id,started_at)",
        {"thread_turns": [
            ("live", "completed", current - 90, current - 10),
            ("live", "rUnNiNg", current - 60, None),
            ("live", "IN_progress", current - 30, None),
            ("tied", "inProgress", current - 50, None),
            ("tied", "completed", current - 50, current),
            ("superseded", "running", current - 40, None),
            ("superseded", "unknown", current - 20, 0),
        ]},
    )
    normalized = []
    read_only = limits.sqlite_read_only

    def lower(status):
        normalized.append(status)
        return status.lower()

    def count_status_checks(path):
        connection = read_only(path)
        if path == history:
            connection.create_function("lower", 1, lower, deterministic=True)
        return connection

    monkeypatch.setattr(limits, "sqlite_read_only", count_status_checks)
    assert _codex_active_sessions(state, history, now=now) == [
        {
            "sessionId": "live",
            "model": "codex",
            "startedAt": "2026-09-04T11:59:30Z",
            "lastSeenAt": "2026-09-04T12:00:00Z",
        }
    ]
    assert "IN_progress" in normalized
    assert "completed" not in normalized
    assert "unknown" not in normalized


def test_zcode_activity_uses_running_turn_status(tmp_path) -> None:
    path = tmp_path / "zcode.sqlite"
    now = datetime(2026, 9, 4, 12, tzinfo=UTC)
    current_ms = int(now.timestamp() * 1000)
    stale_ms = current_ms - 7 * 3600 * 1000
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE session(id TEXT PRIMARY KEY,title TEXT,time_updated INTEGER,time_archived INTEGER);
            CREATE TABLE turn_usage(session_id TEXT,turn_id TEXT,status TEXT,started_at INTEGER,completed_at INTEGER);
            CREATE TABLE model_usage(session_id TEXT,turn_id TEXT,model_id TEXT,status TEXT,started_at INTEGER);
            """
        )
        connection.executemany(
            "INSERT INTO session VALUES(?,?,?,?)",
            (
                ("session-1", "Live ZCode task", current_ms - 1_000, None),
                ("done", "Completed ZCode task", current_ms - 1_000, None),
                ("stale", "Stale ZCode task", stale_ms, None),
            ),
        )
        connection.executemany(
            "INSERT INTO turn_usage VALUES(?,?,?,?,?)",
            (
                ("session-1", "turn-1", "running", current_ms - 60_000, None),
                ("done", "turn-2", "completed", current_ms - 60_000, current_ms - 10_000),
                ("stale", "turn-3", "running", stale_ms - 60_000, None),
            ),
        )
        connection.executemany(
            "INSERT INTO model_usage VALUES(?,?,?,?,?)",
            (
                ("session-1", "turn-1", "glm-5.3-flash", "running", current_ms - 59_000),
                ("done", "turn-2", "glm-5.3-flash", "completed", current_ms - 59_000),
                ("stale", "turn-3", "glm-5.3-flash", "running", stale_ms),
            ),
        )

    assert _zcode_active_sessions(path, now=now) == [
        {
            "sessionId": "session-1:turn-1",
            "model": "zcode:glm-5.3-flash",
            "startedAt": "2026-09-04T11:59:00Z",
            "lastSeenAt": "2026-09-04T11:59:59Z",
        }
    ]


def test_antigravity_activity_requires_busy_status_and_reads_model(monkeypatch) -> None:
    now = datetime(2026, 9, 4, 12, tzinfo=UTC)

    def rpc(method, payload, **_kwargs):
        if method == "GetAllCascadeTrajectories":
            return {
                "trajectorySummaries": {
                    "busy": {
                        "status": "CASCADE_RUN_STATUS_BUSY",
                        "summary": "Live Antigravity task",
                        "createdTime": "2026-09-04T11:58:00Z",
                        "lastModifiedTime": "2026-09-04T11:59:59Z",
                    },
                    "idle": {
                        "status": "CASCADE_RUN_STATUS_IDLE",
                        "lastModifiedTime": "2026-09-04T11:59:59Z",
                    },
                }
            }
        assert payload["cascadeId"] == "busy"
        return {
            "trajectory": {
                "generatorMetadata": [
                    {"chatModel": {"responseModel": "gemini-3.8-flash"}}
                ]
            }
        }

    monkeypatch.setattr(limits, "_antigravity_rpc_json", rpc)
    assert _antigravity_active_sessions(now=now) == [
        {
            "sessionId": "busy",
            "model": "antigravity:gemini-3.8-flash",
            "startedAt": "2026-09-04T11:58:00Z",
            "lastSeenAt": "2026-09-04T11:59:59Z",
        }
    ]


def test_local_provider_sessions_become_live_agent_records() -> None:
    base = {
        "sessionId": "session",
        "title": "Task",
        "startedAt": "2026-09-04T11:59:00Z",
        "lastSeenAt": "2026-09-04T11:59:59Z",
    }
    records = agent_run_records(
        {
            "claudeSessions": [{**base, "model": "claude-fable-5-1"}],
            "zcodeSessions": [{**base, "model": "zcode:glm-5.3-flash"}],
            "antigravitySessions": [{**base, "model": "antigravity:gemini-3.8-flash"}],
        }
    )
    assert {(row.id, row.model_key, row.state) for row in records} == {
        ("claude:session", "claude-fable-5-1", "live"),
        ("zcode:session", "zcode:glm-5.3-flash", "live"),
        ("antigravity:session", "antigravity:gemini-3.8-flash", "live"),
    }


def test_claude_activity_requires_an_unfinished_recent_turn(tmp_path) -> None:
    now = datetime(2026, 9, 4, 12, tzinfo=UTC)
    project = tmp_path / "project"
    project.mkdir()

    def write_session(name, events, modified_at):
        path = project / f"{name}.jsonl"
        path.write_text("\n".join(json.dumps(event) for event in events) + "\n", encoding="utf-8")
        os.utime(path, (modified_at, modified_at))

    write_session(
        "live-session",
        [
            {"type": "custom-title", "customTitle": "Live Claude task", "sessionId": "live-session"},
            {
                "type": "user",
                "timestamp": "2026-09-04T11:59:00Z",
                "sessionId": "live-session",
                "slug": "fallback-slug",
            },
            {
                "type": "assistant",
                "timestamp": "2026-09-04T11:59:55Z",
                "sessionId": "live-session",
                "message": {"model": "claude-fable-5-1", "stop_reason": "tool_use"},
            },
        ],
        now.timestamp(),
    )
    write_session(
        "complete-session",
        [
            {"type": "user", "timestamp": "2026-09-04T11:59:00Z"},
            {
                "type": "assistant",
                "timestamp": "2026-09-04T11:59:30Z",
                "message": {"model": "claude-opus-5", "stop_reason": "end_turn"},
            },
        ],
        now.timestamp(),
    )
    write_session(
        "idle-editor",
        [{"type": "custom-title", "customTitle": "Idle editor", "sessionId": "idle-editor"}],
        now.timestamp(),
    )
    write_session(
        "stale-session",
        [
            {"type": "user", "timestamp": "2026-09-04T11:48:00Z"},
            {
                "type": "assistant",
                "timestamp": "2026-09-04T11:48:30Z",
                "message": {"model": "claude-opus-5", "stop_reason": "tool_use"},
            },
        ],
        now.timestamp() - 11 * 60,
    )

    assert _claude_active_sessions(tmp_path, now=now) == [
        {
            "sessionId": "live-session",
            "model": "claude-fable-5-1",
            "startedAt": "2026-09-04T11:59:00Z",
            "lastSeenAt": "2026-09-04T11:59:55Z",
        }
    ]


def _write_sqlite(path, script: str, rows: dict[str, list[tuple]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    try:
        connection.executescript(script)
        for table, values in rows.items():
            connection.executemany(f"INSERT INTO {table} VALUES({','.join('?' * len(values[0]))})", values)
        connection.commit()
    finally:
        connection.close()


def test_no_prompt_or_generated_title_reaches_the_database(tmp_path, monkeypatch) -> None:
    """Every field a tool fills from the conversation holds the prompt; SQLite must never see it."""
    prompt = "SYNTHETIC-PROMPT move the invoice table for Example Ltd"
    now = datetime.now(UTC)
    seconds = int(now.timestamp())
    millis = seconds * 1000
    stamp = now.isoformat().replace("+00:00", "Z")
    limits.reset_activity_cache()
    limits._GROK_SESSION_DIRS.clear()

    # Codex: an unnamed thread keeps the prompt in title; Codex saves its start, or a title written from it, as name.
    _write_sqlite(
        tmp_path / "state.sqlite",
        "CREATE TABLE threads(id TEXT PRIMARY KEY,name TEXT,title TEXT,model TEXT,updated_at INTEGER,archived INTEGER)",
        {"threads": [("unnamed", None, prompt, "gpt-5.6-sol", seconds, 0), ("auto", prompt[:59], prompt, "gpt-5.6-sol", seconds, 0)]},
    )
    _write_sqlite(
        tmp_path / "history.sqlite",
        "CREATE TABLE thread_turns(thread_id TEXT,status TEXT,started_at INTEGER,completed_at INTEGER)",
        {"thread_turns": [("unnamed", "inProgress", seconds, None), ("auto", "inProgress", seconds, None)]},
    )
    # ZCode: an imported session's title is marked "custom" too, so the source column does not help.
    _write_sqlite(
        tmp_path / "zcode.sqlite",
        """
        CREATE TABLE session(id TEXT PRIMARY KEY,title TEXT,title_source TEXT,time_updated INTEGER,time_archived INTEGER);
        CREATE TABLE turn_usage(session_id TEXT,turn_id TEXT,status TEXT,started_at INTEGER,completed_at INTEGER);
        CREATE TABLE model_usage(session_id TEXT,turn_id TEXT,model_id TEXT,status TEXT,started_at INTEGER);
        """,
        {"session": [("z1", prompt, "first_input", millis, None), ("z2", prompt, "custom", millis, None)],
         "turn_usage": [("z1", "t", "running", millis, None), ("z2", "t", "running", millis, None)]},
    )
    # Claude: a branch is named after the first prompt, a plan slug after its text.
    (tmp_path / "projects" / "p").mkdir(parents=True)
    (tmp_path / "projects" / "p" / "c1.jsonl").write_text("\n".join(json.dumps(event) for event in (
        {"type": "custom-title", "customTitle": prompt, "sessionId": "c1"},
        {"type": "ai-title", "aiTitle": prompt, "sessionId": "c1"},
        {"type": "summary", "summary": prompt},
        {"type": "user", "timestamp": stamp, "sessionId": "c1", "slug": prompt, "message": {"role": "user", "content": prompt}},
    )) + "\n", encoding="utf-8")
    # Grok: both titles come from the conversation until the person runs /rename.
    grok = tmp_path / "grok" / "project"
    for session_id, extra in (
        ("g1", {"generated_title": prompt}),
        ("g2", {"generated_title": "Invoice work", "title_is_manual": True}),
    ):
        (grok / session_id).mkdir(parents=True)
        (grok / session_id / "summary.json").write_text(json.dumps(
            {"session_summary": prompt, "last_recap": prompt, "current_model_id": "grok-4.6", **extra}), encoding="utf-8")
    active = tmp_path / "active_sessions.json"
    active.write_text(json.dumps([
        {"session_id": session_id, "pid": 1, "cwd": "C:/Dev/example", "opened_at": stamp} for session_id in ("g1", "g2")
    ]), encoding="utf-8")
    # Traycer: the title comes from the first message until the person edits it.
    turn = [{"body": {"type": "turn.started", "timestamp": millis, "metadata": {"text": prompt}}}]
    _write_sqlite(
        tmp_path / ".traycer" / "host" / "epic-state" / "epic" / "chat" / "chat.db",
        "CREATE TABLE chat_projection(chat_id TEXT PRIMARY KEY, through_seq INTEGER, projection_json TEXT, created_at INTEGER, updated_at INTEGER)",
        {"chat_projection": [
            (chat_id, 1, json.dumps({"title": title, "isTitleEditedByUser": edited, "lifecycle": {"state": "active"},
                                     "settings": {"harnessId": "codex", "model": "gpt-5.6"}, "events": turn}), millis, millis)
            for chat_id, title, edited in (("t1", prompt, False), ("t2", "Billing agent", True))
        ]},
    )
    monkeypatch.setattr("spend_app.limits.Path.home", lambda: tmp_path)
    monkeypatch.setattr(limits, "_traycer_active_agent_ids", lambda *_args, **_kwargs: {"t1", "t2"})
    monkeypatch.setattr(limits, "_antigravity_rpc_json", lambda method, _payload, **_kwargs: {
        "trajectorySummaries": {"a1": {"status": "CASCADE_RUN_STATUS_BUSY", "summary": prompt, "lastModifiedTime": stamp}}
    } if method == "GetAllCascadeTrajectories" else {})
    monkeypatch.delenv("BURNRATE_HIDE_LOCAL_TITLES", raising=False)

    def collect() -> dict:
        return {
            **limits._traycer_activity(),
            "grokSessions": limits._grok_active_sessions(active, tmp_path / "grok", alive=lambda _pid: True),
            "codexSessions": _codex_active_sessions(tmp_path / "state.sqlite", tmp_path / "history.sqlite"),
            "claudeSessions": _claude_active_sessions(tmp_path / "projects"),
            "zcodeSessions": _zcode_active_sessions(tmp_path / "zcode.sqlite"),
            "antigravitySessions": _antigravity_active_sessions(),
        }

    def stored(database) -> dict:
        with connect(database) as connection:
            names = dict(connection.execute("SELECT id,name FROM agent_runs"))
            connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        assert prompt[:20].encode() not in database.read_bytes()
        return names

    labels = {
        "codex:unnamed": "Codex", "codex:auto": "Codex", "zcode:z1:t": "ZCode", "zcode:z2:t": "ZCode",
        "claude:c1": "Claude Code", "grok:g1": "Grok Build", "traycer:t1": "Traycer", "antigravity:a1": "Antigravity",
    }
    database = tmp_path / "data" / "spend.db"
    poll_activity(database, collector=collect)
    # Only names the tool itself marks as typed by the person are kept.
    assert stored(database) == {**labels, "grok:g2": "Invoice work", "traycer:t2": "Billing agent"}

    monkeypatch.setenv("BURNRATE_HIDE_LOCAL_TITLES", "1")
    hidden = tmp_path / "hidden" / "spend.db"
    poll_activity(hidden, collector=collect)
    assert stored(hidden) == {**labels, "grok:g1": "Grok Build", "grok:g2": "Grok Build", "traycer:t2": "Traycer"}

    # The rows go as soon as nothing is running.
    poll_activity(database, collector=dict)
    assert stored(database) == {}
    limits.reset_activity_cache()
    limits._GROK_SESSION_DIRS.clear()


def test_provider_capability_vocabulary_is_declared() -> None:
    assert CAPABILITIES == frozenset({"usage", "quota", "activity", "admin"})
    assert STABILITIES == frozenset({"official", "experimental"})
    assert EXACTNESS == frozenset({"exact", "derived", "partial", "unavailable"})
    reports = capability_reports()
    assert reports
    seen_caps: set[str] = set()
    seen_exact: set[str] = set()
    seen_stability: set[str] = set()
    for spec, report in zip(PROVIDERS, reports, strict=True):
        assert report["key"] == spec.key
        seen_stability.add(report["stability"])
        seen_exact.add(report["exactness"])
        assert set(report["capabilities"]) == CAPABILITIES
        for capability, exactness in report["capabilities"].items():
            seen_caps.add(capability)
            assert exactness in EXACTNESS
            if capability not in spec.capabilities:
                assert exactness == "unavailable"
    assert seen_caps == CAPABILITIES
    assert seen_stability == STABILITIES
    assert {"exact", "derived", "partial", "unavailable"} <= seen_exact
    assert ADAPTER_PROVIDERS is PROVIDERS
    assert ADAPTER_REGISTRY is REGISTRY


def test_activity_capable_providers_are_registered() -> None:
    activity = {spec.key for spec in PROVIDERS if "activity" in spec.capabilities}
    assert activity >= {
        "codex_local",
        "claude_local",
        "zcode_local",
        "grok_local",
        "antigravity_local",
        "traycer_local",
    }
    assert REGISTRY.get("xai") is not None
    assert REGISTRY.get("xai").exactness_for("usage") == "unavailable"
    assert REGISTRY.get("xai").exactness_for("activity") == "unavailable"
    assert REGISTRY.get("codex_local").ingest_import == "spend_app.adapters.codex_local:ingest"
    from spend_app.adapters import codex_local

    assert REGISTRY.get("codex_local").ingest is codex_local.ingest
