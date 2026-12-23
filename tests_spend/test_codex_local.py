import json
from datetime import UTC, datetime
from pathlib import Path

from spend_app.adapters import codex_local, file_cache
from spend_app.adapters.codex_local import ingest, parse_file, reset_file_cache
from spend_app.db import TOOL_KEY_OVERRIDES, connect
from spend_app.pricing import PricingEngine


ROOT = Path(__file__).resolve().parents[1]
EXPECTED_SESSION_IDS = ('codex-request:da12a37120e6df3f1a202b5d37dd71eb644959e7a3299c3aa6798f57a3c059a6', 'codex-request:cda368ec2248e3b7688b839efeb394d044473a0557d82921f6a1f6aed40dbd1c')


def write_session(path: Path, model: str = "gpt-5.6-sol") -> None:
    rows = [
        {
            "timestamp": "2026-08-30T20:00:00Z",
            "type": "session_meta",
            "payload": {
                "id": "session-fixture",
                "timestamp": "2026-08-30T20:00:00Z",
                "cwd": r"C:\Dev\ExampleProject",
                "originator": "Codex Desktop",
            },
        },
        {
            "timestamp": "2026-08-30T20:00:01Z",
            "type": "turn_context",
            "payload": {"model": model, "turn_id": "turn-1"},
        },
        {
            "timestamp": "2026-08-30T20:00:01.5Z",
            "type": "event_msg",
            "payload": {
                "type": "agent_message",
                "message": "SECRET_PROMPT_DO_NOT_STORE implement OPT-001",
            },
        },
        {
            "timestamp": "2026-08-30T20:00:02Z",
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {
                    "last_token_usage": {
                        "input_tokens": 1000,
                        "cached_input_tokens": 400,
                        "cache_write_input_tokens": 100,
                        "output_tokens": 200,
                        "reasoning_output_tokens": 50,
                        "total_tokens": 1300,  # explicit separate-write fixture: 1000 + 100 + 200
                    }
                },
            },
        },
        {
            "timestamp": "2026-08-30T20:00:03Z",
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {
                    "last_token_usage": {
                        "input_tokens": 500,
                        "cached_input_tokens": 250,
                        "cache_write_input_tokens": 0,
                        "output_tokens": 100,
                        "reasoning_output_tokens": 20,
                        "total_tokens": 600,
                    }
                },
            },
        },
    ]
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")


def test_parser_extracts_only_structured_usage(tmp_path: Path) -> None:
    session_file = tmp_path / "rollout.jsonl"
    write_session(session_file)
    session, events = parse_file(session_file)
    assert session["id"] == "session-fixture"
    assert session["project"] == "ExampleProject"
    assert len(events) == 2
    assert events[0].cached_input_tokens == 400
    assert events[0].cache_write_tokens == 100
    assert events[0].reasoning_tokens == 50
    assert events[0].raw_id == "codex-request:da12a37120e6df3f1a202b5d37dd71eb644959e7a3299c3aa6798f57a3c059a6"


def test_backfill_is_idempotent_end_to_end(tmp_path: Path) -> None:
    session_file = tmp_path / "rollout.jsonl"
    database = tmp_path / "spend.db"
    write_session(session_file)
    pricing = PricingEngine.load(ROOT / "pricing")

    first = ingest(database_path=database, pricing=pricing, session_glob=str(session_file))
    second = ingest(database_path=database, pricing=pricing, session_glob=str(session_file))

    assert first["status"] == "success"
    assert first["eventsWritten"] == 2
    assert second["eventsWritten"] == 0
    assert second["filesSkippedUnchanged"] == 1
    with connect(database) as connection:
        event_count = connection.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0]
        session_count = connection.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        row = connection.execute(
            """
            SELECT computed_cost_usd, is_exact, project, session_id, cache_write_tokens
            FROM usage_events ORDER BY occurred_at LIMIT 1
            """
        ).fetchone()
    assert event_count == 2
    assert session_count == 1
    assert round(row[0], 6) == 0.00706
    assert tuple(row[1:]) == (1, "ExampleProject", "session-fixture", 100)


def test_unpriced_model_is_recorded_and_run_fails_loudly(tmp_path: Path) -> None:
    session_file = tmp_path / "rollout.jsonl"
    database = tmp_path / "spend.db"
    write_session(session_file, model="unpriced-model")
    result = ingest(
        database_path=database,
        pricing=PricingEngine.load(ROOT / "pricing"),
        session_glob=str(session_file),
    )
    assert result["status"] == "partial"
    assert result["eventsWritten"] == 0
    assert result["unpricedModels"] == ["unpriced-model"]
    with connect(database) as connection:
        gap = connection.execute("SELECT model_key, occurrences FROM pricing_gaps").fetchone()
        unpriced = connection.execute("SELECT COUNT(*) FROM unpriced_usage_events").fetchone()[0]
        run_status = connection.execute(
            "SELECT status FROM ingest_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()[0]
    assert tuple(gap) == ("unpriced-model", 2)
    assert unpriced == 2
    assert run_status == "partial"


def _stored_text(database: Path) -> str:
    chunks: list[str] = []
    with connect(database) as connection:
        tables = [
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        ]
        for table in tables:
            for row in connection.execute(f"SELECT * FROM {table}"):
                chunks.extend(str(value) for value in row if value is not None)
    return "\n".join(chunks)


def test_replay_skips_duplicate_raw_ids_when_file_cache_misses(tmp_path: Path) -> None:
    session_file = tmp_path / "rollout.jsonl"
    database = tmp_path / "spend.db"
    write_session(session_file)
    pricing = PricingEngine.load(ROOT / "pricing")
    reset_file_cache()
    first = ingest(database_path=database, pricing=pricing, session_glob=str(session_file))
    reset_file_cache()
    second = ingest(database_path=database, pricing=pricing, session_glob=str(session_file))
    assert first["eventsWritten"] == 2
    assert second["eventsWritten"] == 0
    with connect(database) as connection:
        count = connection.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0]
        raw_ids = [
            row[0] for row in connection.execute("SELECT raw_id FROM usage_events")
        ]
    assert count == 2
    assert len(raw_ids) == len(set(raw_ids))


def test_omitted_reasoning_stays_null(tmp_path: Path) -> None:
    session_file = tmp_path / "rollout.jsonl"
    write_session(session_file)
    payload = json.loads(session_file.read_text(encoding="utf-8").splitlines()[-1])
    usage = payload["payload"]["info"]["last_token_usage"]
    del usage["reasoning_output_tokens"]
    lines = session_file.read_text(encoding="utf-8").splitlines()
    lines[-1] = json.dumps(payload)
    session_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _session, events = parse_file(session_file)
    assert events[0].reasoning_tokens == 50
    assert events[1].reasoning_tokens is None


def test_prompt_text_is_not_persisted(tmp_path: Path) -> None:
    session_file = tmp_path / "rollout.jsonl"
    database = tmp_path / "spend.db"
    write_session(session_file)
    reset_file_cache()
    ingest(
        database_path=database,
        pricing=PricingEngine.load(ROOT / "pricing"),
        session_glob=str(session_file),
    )
    assert "SECRET_PROMPT_DO_NOT_STORE" in session_file.read_text(encoding="utf-8")
    assert "SECRET_PROMPT_DO_NOT_STORE" not in _stored_text(database)
    assert "C:\\Dev\\ExampleProject" not in _stored_text(database)


def test_left_out_sessions_stay_counted_in_settings_after_the_first_read(tmp_path: Path) -> None:
    from spend_app.diagnostics import source_reports

    sessions = tmp_path / "sessions"
    sessions.mkdir()
    write_session(sessions / "own.jsonl")
    text = (sessions / "own.jsonl").read_text(encoding="utf-8")
    for name, app in (("a", "traycer-agents"), ("b", "traycer-agents"), ("c", "some-new-app")):
        (sessions / f"{name}.jsonl").write_text(text.replace("Codex Desktop", app), encoding="utf-8")
    database = tmp_path / "spend.db"
    pricing = PricingEngine.load(ROOT / "pricing")
    reset_file_cache()

    def read(folder=sessions):
        return ingest(database_path=database, pricing=pricing, session_glob=str(folder / "*.jsonl"))

    def shown():
        with connect(database) as connection:
            row = next(r for r in source_reports(connection, datetime.now(UTC)) if r["source"] == "codex_local")
            return [item["summary"] for item in row.get("standing", [])]

    other = "1 session is left out, because myBurnRate does not know the app that started it."
    traycer = (
        "2 sessions started by Traycer are left out. "
        "They count only from Traycer's own records, if they are on this computer."
    )
    assert read()["leftOut"] == [traycer, other]
    assert shown() == [other, traycer]
    # A pass that opens none of those files still knows them, and has no problem to report.
    again = read()
    assert (again["leftOut"], again["issues"], again["filesSkippedOriginator"]) == ([traycer, other], [], 0)
    # So does the first pass after a restart.
    file_cache.clear_cache(database)
    codex_local.clear_cache()
    assert read()["leftOut"] == [traycer, other]
    assert shown() == [other, traycer]
    # An extra profile reads another folder under the same source and leaves this count alone.
    second = tmp_path / "second"
    second.mkdir()
    token = TOOL_KEY_OVERRIDES.set({"codex": "codex-work"})
    try:
        assert read(second)["leftOut"] == []
    finally:
        TOOL_KEY_OVERRIDES.reset(token)
    assert shown() == [other, traycer]
    # Files that are gone are no longer counted.
    for name in "ab":
        (sessions / f"{name}.jsonl").unlink()
    read()
    assert shown() == [other]
    reset_file_cache()
