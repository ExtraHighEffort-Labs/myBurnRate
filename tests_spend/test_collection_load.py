"""A pass reads what is new, and nothing else.

Every sub-agent writes its own Claude transcript, so a busy day has dozens of active files. The
collector remembered its place in 12 large ones and read the others from the first byte every 15
seconds. It also listed every session folder from scratch on every pass: a listing cache existed,
but the service always runs with an approved root, and the cache was only used without one.

Everything here is made up, under ``tmp_path``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from spend_app import connection_paths as paths
from spend_app import db, redact
from spend_app.adapters import claude_local, codex_append
from spend_app.connection_paths import SampleLimit, approved, listed_files, source_file_entries
from spend_app.pricing import PricingEngine

ROOT = Path(__file__).resolve().parents[1]
START = datetime(2026, 12, 22, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _fresh_listings():
    paths.clear_listings()
    yield
    paths.clear_listings()


def _reply(session: str, number: int, padding: int = 0) -> str:
    return json.dumps({
        "type": "assistant", "sessionId": session, "uuid": f"{session}-{number}", "requestId": f"r-{session}-{number}",
        "timestamp": (START + timedelta(seconds=number)).isoformat(), "cwd": "C:/made-up",
        "message": {
            "id": f"m-{session}-{number}", "role": "assistant", "model": "claude-opus-5-6", "stop_reason": "end_turn",
            "usage": {"input_tokens": 10, "output_tokens": 20, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 0},
            "content": [{"type": "text", "text": "x" * padding}],
        },
    }) + "\n"


def _write(path: Path, text: str, mode: str = "w") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open(mode, encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _output_tokens(database: Path) -> tuple[int, int]:
    with db.connect(database) as connection:
        return tuple(connection.execute("SELECT COUNT(*), COALESCE(SUM(output_tokens), 0) FROM usage_events").fetchone())


def test_forty_busy_transcripts_are_each_continued_where_the_last_pass_stopped(tmp_path: Path, monkeypatch) -> None:
    claude_local.clear_cache()
    root, database = tmp_path / "projects", tmp_path / "spend.db"
    busy = [root / f"app-{n}" / f"session-{n}.jsonl" for n in range(40)]
    for path in busy:
        _write(path, "".join(_reply(path.stem, i, 100_000) for i in range(3)))
        assert path.stat().st_size >= claude_local._TAIL_MIN_BYTES
    pricing = PricingEngine.load(ROOT / "pricing")

    def one_pass() -> dict:
        with approved(str(root)):
            return claude_local.ingest(
                database_path=database, pricing=pricing, session_glob=str(root / "**" / "*.jsonl"))

    first = one_pass()
    assert first["status"] == "success", first
    assert _output_tokens(database) == (120, 2400)

    read = {"continued": 0, "from the start": 0, "bytes": 0}
    original = claude_local._stream_jsonl_into

    def counted(handle, stem, health, tail=None):
        result = original(handle, stem, health, tail)
        read["continued" if tail is not None else "from the start"] += 1
        read["bytes"] += result.offset - (tail["offset"] if tail is not None else 0)
        return result

    monkeypatch.setattr(claude_local, "_stream_jsonl_into", counted)
    for round_ in range(2):
        for path in busy:
            _write(path, _reply(path.stem, 100 + round_), "a")
        assert one_pass()["status"] == "success"
    assert read["from the start"] == 0
    assert read["continued"] == 80
    assert read["bytes"] < 80 * 1024
    assert _output_tokens(database) == (200, 4000)


def test_reply_repeated_long_after_it_was_forgotten_is_saved_as_in_a_full_read(tmp_path: Path) -> None:
    """Only the latest replies of each file are kept in memory. Older ones are merged with the saved row."""
    pricing = PricingEngine.load(ROOT / "pricing")

    def reply(number: int, *, at: int, output: int) -> str:
        record = json.loads(_reply("long", number, 3000))
        record["timestamp"] = (START + timedelta(seconds=at)).isoformat()
        record["message"]["usage"]["output_tokens"] = output
        return json.dumps(record) + "\n"

    def rows(database: Path) -> list[tuple]:
        with db.connect(database) as connection:
            return [tuple(row) for row in connection.execute(
                "SELECT raw_id, model_key, occurred_at, session_id, project, input_tokens, cached_input_tokens, "
                "cache_write_tokens, output_tokens, computed_cost_usd FROM usage_events ORDER BY raw_id")]

    def read(name: str, chunks: list[str]) -> list[tuple]:
        claude_local.clear_cache()
        root, database = tmp_path / name / "projects", tmp_path / f"{name}.db"
        for chunk in chunks:
            _write(root / "app" / "long.jsonl", chunk, "a")
            with approved(str(root)):
                claude_local.ingest(database_path=database, pricing=pricing, session_glob=str(root / "**" / "*.jsonl"))
        return rows(database)

    count = claude_local._TAIL_MAX_OBS_PER_FILE * 3
    history = "".join(reply(n, at=100 + n, output=20) for n in range(count))
    later = [
        reply(1, at=1, output=99),  # an older copy of a forgotten reply changes nothing
        reply(2, at=9000, output=77),  # a later correction of one replaces it
        reply(count, at=9001, output=5),
    ]
    stepwise = read("stepwise", [history, *later])
    # The time of a reply is its earliest one, so the older copy moves it in both.
    assert stepwise == read("at-once", [history + "".join(later)])
    assert len(stepwise) == count + 1
    assert sum(row[8] for row in stepwise) == 20 * (count - 1) + 77 + 5


def test_remembering_more_transcripts_does_not_hold_more_replies_than_before() -> None:
    assert claude_local._TAIL_MAX_ENTRIES * claude_local._TAIL_MAX_OBS_PER_FILE <= 12 * 512
    assert codex_append._MAX_ACTIVE >= 24


def _tree(root: Path) -> None:
    for project in range(6):
        for folder in ("", "sub/agents", "memory"):
            _write(root / f"app-{project}" / folder / f"log-{project}.jsonl", "{}\n")
        _write(root / f"app-{project}" / "notes.txt", "no")


def _names(root: Path, **options) -> list[str]:
    return sorted(listed_files(root, "**/*.jsonl", **options))


def _count_listings(monkeypatch) -> list[str]:
    listed: list[str] = []
    original = paths._open_scandir

    def counted(directory):
        listed.append(str(directory))
        return original(directory)

    monkeypatch.setattr(paths, "_open_scandir", counted)
    return listed


def test_kept_listing_finds_the_same_files_as_a_full_scan(tmp_path: Path) -> None:
    root = tmp_path / "projects"
    _tree(root)
    for options in ({}, {"skip_dirs": frozenset({"memory"})}):
        expected = sorted(str(path) for path, _ in source_file_entries(root, "**/*.jsonl", **options))
        assert len(expected) == (18 if not options else 12)
        assert _names(root, **options) == expected
        assert _names(root, **options) == expected
    assert sorted(listed_files(root, ["app-1/*.jsonl", "app-2/**/*.jsonl"])) == sorted(
        str(path) for path, _ in source_file_entries(root, ["app-1/*.jsonl", "app-2/**/*.jsonl"]))


def test_unchanged_folders_are_not_listed_again(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "projects"
    _tree(root)
    monkeypatch.setattr(paths, "LISTING_HOT_NS", 0)
    first = _names(root)
    listed = _count_listings(monkeypatch)
    assert _names(root) == first
    assert listed == []

    _write(root / "app-3" / "sub" / "agents" / "new.jsonl", "{}\n")
    _write(root / "app-9" / "deep" / "er" / "other.jsonl", "{}\n")
    (root / "app-1" / "log-1.jsonl").unlink()
    (root / "app-5" / "log-5.jsonl").rename(root / "app-5" / "renamed.jsonl")
    after = _names(root)
    # Only the folders that changed, the root that gained one, and the new ones.
    assert sorted(Path(name).name for name in listed) == ["agents", "app-1", "app-5", "app-9", "deep", "er", "projects"]
    assert after == sorted(str(path) for path, _ in source_file_entries(root, "**/*.jsonl"))
    assert len(after) == len(first) + 1
    assert _names(root) == after


def test_kept_listing_is_renewed_after_a_few_minutes(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "projects"
    _tree(root)
    monkeypatch.setattr(paths, "LISTING_HOT_NS", 0)
    _names(root)
    listed = _count_listings(monkeypatch)
    monkeypatch.setattr(paths, "LISTING_SECONDS", 0.0)
    _names(root)
    assert str(root) in listed


def _link(link: Path, target: Path) -> None:
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)


def test_folder_replaced_by_a_link_is_not_read_from_its_kept_listing(tmp_path: Path, monkeypatch) -> None:
    root, outside = tmp_path / "projects", tmp_path / "outside"
    _tree(root)
    _write(outside / "secret.jsonl", "{}\n")
    monkeypatch.setattr(paths, "LISTING_HOT_NS", 0)
    assert any("app-2" in name for name in _names(root))
    moved = tmp_path / "moved"
    (root / "app-2").rename(moved)
    _link(root / "app-2", outside)
    found = _names(root)
    assert not any("app-2" in name or "secret" in name for name in found)
    assert found == sorted(str(path) for path, _ in source_file_entries(root, "**/*.jsonl"))


def test_folder_that_cannot_be_listed_is_reported_on_every_pass(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "projects"
    _tree(root)
    original = paths._open_scandir

    def denied(directory):
        if str(directory).endswith("app-4"):
            raise PermissionError(13, "Permission denied")
        return original(directory)

    monkeypatch.setattr(paths, "_open_scandir", denied)
    for _ in range(3):
        problems: list[str] = []
        assert not any("app-4" in name for name in _names(root, unreadable=problems))
        assert problems == ["permission_denied"]
    with pytest.raises(PermissionError):
        _names(root)


def test_kept_listing_still_stops_at_the_inspection_limit(tmp_path: Path) -> None:
    root = tmp_path / "projects"
    _tree(root)
    for _ in range(2):
        with pytest.raises(SampleLimit):
            _names(root, budget=10)
    assert len(_names(root)) == 18
    with pytest.raises(SampleLimit):
        _names(root, budget=10)


def test_scheduled_jobs_share_one_start_up_check_until_the_database_changes(tmp_path: Path, monkeypatch) -> None:
    database = tmp_path / "spend.db"
    db.initialize(database)
    monkeypatch.setattr(db, "_JOB_SCHEMAS", {})
    monkeypatch.setattr(db, "_job_schemas_since", float("-inf"))
    full: list[str] = []
    original = db._initialize_steps
    monkeypatch.setattr(db, "_initialize_steps", lambda path: (full.append(str(path)), original(path)))

    def job() -> None:
        with db.job_schemas():
            db.initialize(database)
            with db.collection_schemas():
                db.initialize(database)

    for _ in range(3):
        job()
    assert len(full) == 1
    with db.connect(database) as connection:
        connection.execute("CREATE TABLE made_up(x)")
    for _ in range(2):
        job()
    assert len(full) == 2
    monkeypatch.setattr(db, "JOB_SCHEMA_SECONDS", 0.0)
    job()
    assert len(full) == 3
    # Any other caller still gets the full check.
    db.initialize(database)
    assert len(full) == 4


def test_redaction_looks_for_the_build_address_on_disk_once(monkeypatch) -> None:
    monkeypatch.setattr(redact, "_build_config_missing", False)
    monkeypatch.delitem(sys.modules, "spend_app._build_config", raising=False)
    looked: list[str] = []

    def missing(name):
        looked.append(name)
        raise ImportError(name)

    monkeypatch.setattr(redact.importlib, "import_module", missing)
    monkeypatch.delenv("BURNRATE_HUB_URL", raising=False)
    for _ in range(5):
        assert redact.configured_hub_terms() == []
    assert looked == ["spend_app._build_config"]

    class Built:
        BUILTIN_HUB_URL = "https://hub.made-up.example"

    monkeypatch.setitem(sys.modules, "spend_app._build_config", Built)
    assert "made-up.example" not in redact.redact("could not reach https://hub.made-up.example/api")


def test_file_rewritten_in_place_is_read_from_the_start(tmp_path: Path) -> None:
    """Same first bytes, same file, larger: only the bytes just before the kept place tell them apart."""
    claude_local.clear_cache()
    root, database = tmp_path / "projects", tmp_path / "spend.db"
    path = root / "app" / "long.jsonl"
    pricing = PricingEngine.load(ROOT / "pricing")

    def one_pass() -> None:
        with approved(str(root)):
            assert claude_local.ingest(
                database_path=database, pricing=pricing, session_glob=str(root / "**" / "*.jsonl"),
            )["status"] == "success"

    _write(path, "".join(_reply("long", i, 100_000) for i in range(3)))
    one_pass()
    assert _output_tokens(database) == (3, 60)
    # The first reply is unchanged and longer than the bytes checked at the start of the file.
    with path.open("r+", encoding="utf-8", newline="\n") as handle:
        handle.write("".join(_reply("long", i, 100_000) for i in (0, 11, 12, 13)))
    one_pass()
    assert _output_tokens(database) == (6, 120)


@pytest.mark.skipif(os.name != "nt", reason="cloud placeholders are a Windows folder attribute")
@pytest.mark.parametrize(("tag", "accepted"), [(0x9000001A, True), (0x9000601A, True), (0xA0000003, False)])
def test_saved_folder_inside_a_cloud_folder_is_still_listed(tmp_path: Path, monkeypatch, tag, accepted) -> None:
    root = tmp_path / "projects"
    _write(root / "app" / "one.jsonl", "{}\n")
    real = os.lstat

    class Placeholder:
        def __init__(self, info):
            self._info = info
            self.st_file_attributes = info.st_file_attributes | 0x400
            self.st_reparse_tag = tag

        def __getattr__(self, name):
            return getattr(self._info, name)

    monkeypatch.setattr(os, "lstat", lambda path, *args, **kwargs: (
        Placeholder(real(path, *args, **kwargs)) if os.fspath(path) == str(root) else real(path, *args, **kwargs)))
    if accepted:
        assert listed_files(root, "**/*.jsonl") == [str(path) for path, _ in source_file_entries(root, "**/*.jsonl")]
        assert len(listed_files(root, "**/*.jsonl")) == 1
    else:
        with pytest.raises(paths.LocationError):
            listed_files(root, "**/*.jsonl")


@pytest.mark.parametrize("continuing", [False, True])
def test_reply_finished_while_the_file_is_being_read_is_not_lost(tmp_path: Path, monkeypatch, continuing) -> None:
    """The first half of a line is read, the tool writes the rest, and the rest is read as a line of its own."""
    claude_local.clear_cache()
    root, database = tmp_path / "projects", tmp_path / "spend.db"
    path = root / "app" / "long.jsonl"
    pricing = PricingEngine.load(ROOT / "pricing")

    def one_pass() -> None:
        with approved(str(root)):
            claude_local.ingest(database_path=database, pricing=pricing, session_glob=str(root / "**" / "*.jsonl"))

    _write(path, "".join(_reply("long", i, 100_000) for i in range(3)))
    if continuing:
        one_pass()
        assert _output_tokens(database) == (3, 60)
    late = _reply("long", 3, 100)
    _write(path, late[:90], "a")

    finished = []

    def racing_lines(handle):
        while line := handle.readline():
            yield line
            if not line.endswith(b"\n") and not finished:
                finished.append(True)
                _write(path, late[90:], "a")

    # The initial pass reuses the descriptor opened for fingerprinting.
    # Interleave the write at the same read boundary for both kinds of pass.
    real = claude_local._stream_jsonl_into
    passes = []

    def racing_stream(handle, stem, health, tail=None):
        passes.append(tail is not None)
        return real(racing_lines(handle), stem, health, tail)

    with monkeypatch.context() as patch:
        patch.setattr(claude_local, "_stream_jsonl_into", racing_stream)
        one_pass()
    assert passes[0] is continuing
    assert finished
    _write(path, _reply("long", 4), "a")
    one_pass()
    assert _output_tokens(database) == (5, 100)
