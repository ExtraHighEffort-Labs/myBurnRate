"""Counter omissions must not bill an already-recorded request twice."""
import copy
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from spend_app.adapters.codex_records import RolloutState, reduce_records
from spend_app.adapters.event_identity import reconcile
from spend_app.pricing import PricingEngine
from spend_app.source_health import SourceHealth
from test_provider_compat_unit import FakeEventDB
from test_provider_review_fixes_unit import save


def counts(value):
    return dict(input_tokens=value, cached_input_tokens=0, output_tokens=0,
                total_tokens=value, reasoning_output_tokens=0)


def event(second, *, cumulative=None, last=None, request=None):
    return {
        "type": "event_msg", "timestamp": f"2026-11-09T00:00:{second:02}Z",
        "payload": {"type": "token_count", "info": {
            "total_token_usage": counts(cumulative) if cumulative is not None else None,
            "last_token_usage": counts(last) if last is not None else None,
            "request_id": request,
        }},
    }


def reduce(events):
    health = SourceHealth()
    _, observations = reduce_records([
        {"type": "session_meta", "timestamp": "2026-11-09T00:00:00Z",
         "payload": {"id": "synthetic-session", "originator": "codex_cli_rs"}},
        {"type": "turn_context", "payload": {"model": "gpt-6-astra"}},
        *events,
    ], health, "fallback")
    return observations, health


@pytest.mark.parametrize("requests", [False, True])
def test_cumulative_resumes_after_last_only_without_rebilling(requests):
    events = [
        event(1, cumulative=100_000, last=100_000, request="r1" if requests else None),
        event(2, last=10_000, request="r2" if requests else None),
        event(3, cumulative=120_000, last=10_000, request="r3" if requests else None),
    ]
    observations, health = reduce(events)
    assert [o.row.input_tokens for o in observations] == [100_000, 10_000, 10_000]
    assert not health.partial
    engine = PricingEngine.load(Path(__file__).resolve().parents[1] / "pricing")
    assert sum(engine.compute(
        model_key=o.row.model_key, occurred_at=o.row.occurred_at,
        input_tokens=o.row.input_tokens, cached_input_tokens=o.row.cached_input_tokens,
        cache_write_tokens=o.row.cache_write_tokens, output_tokens=o.row.output_tokens,
    ) for o in observations) == Decimal("1.2")
    # Repeated reads and a fresh process's identity ledger keep the same total.
    db = FakeEventDB()
    save(db, reconcile(db, reduce(events[:2])[0]))
    db = copy.deepcopy(db)
    save(db, reconcile(db, observations))
    save(db, reconcile(db, observations))
    assert sum(row["input_tokens"] for row in db.events.values()) == 120_000


def test_equal_cumulative_snapshot_consumes_pending_last_only_baseline():
    observations, _ = reduce([
        event(1, cumulative=100, last=100), event(2, last=10),
        event(3, cumulative=110, last=10), event(4, cumulative=120, last=10),
    ])
    assert [o.row.input_tokens for o in observations] == [100, 10, 10]


def test_repeated_explicit_last_only_request_advances_baseline_once():
    observations, _ = reduce([
        event(1, cumulative=100, last=100, request="r1"),
        event(2, last=10, request="r2"), event(3, last=10, request="r2"),
        event(4, cumulative=120, last=10, request="r3"),
    ])
    assert [o.row.input_tokens for o in observations] == [100, 10, 10]


@pytest.mark.parametrize("requests", [False, True])
def test_full_replay_repairs_the_old_inflated_counter_interval(requests):
    observations, _ = reduce([
        event(1, cumulative=100_000, last=100_000, request="r1" if requests else None),
        event(2, last=10_000, request="r2" if requests else None),
        event(3, cumulative=120_000, last=10_000, request="r3" if requests else None),
    ])
    # Version 4 persisted the middle request without a counter interval and
    # the last request as 100k..120k, double-counting that middle request.
    old_id = dict(observations[2].components).get("request_equivalent_counter", observations[2].row.raw_id)
    legacy = [observations[0], replace(observations[1], components=()),
              replace(observations[2], row=replace(observations[2].row, input_tokens=20_000, raw_id=old_id),
                      components=tuple((k, 100_000 if k == "counter_start" else v)
                                       for k, v in observations[2].components
                                       if k != "request_equivalent_counter"))]
    db = FakeEventDB()
    save(db, reconcile(db, legacy))
    assert sum(row["input_tokens"] for row in db.events.values()) == 130_000
    db = copy.deepcopy(db)
    issues = []
    save(db, reconcile(db, observations, issues))
    assert sum(row["input_tokens"] for row in db.events.values()) == 120_000
    assert not issues


def reply(second, value, response, *, thread="synthetic-session", output=0):
    used = {**counts(value), "output_tokens": output, "total_tokens": value + output}
    return {"type": "token_usage_record", "timestamp": f"2026-11-09T00:00:{second:02}Z",
            "payload": {"response_id": response, "thread_id": thread, "turn_id": "turn-1", "usage": used}}


COMPACTED = {"type": "compacted", "timestamp": "2026-11-09T00:00:09Z", "payload": {"message": ""}}


def compacted_thread():
    """Codex writes the running total again after it compacts a thread, without that request in it."""
    return [
        reply(1, 100, "r1"), event(1, cumulative=100, last=100),
        reply(5, 90, "r2", output=7), COMPACTED, event(9, cumulative=100, last=100),
        reply(12, 20, "r3"), event(12, cumulative=120, last=20),
    ]


def test_the_request_that_compacts_a_thread_is_counted_once():
    observations, health = reduce(compacted_thread())
    assert [(o.row.input_tokens, o.row.output_tokens, o.row.model_key) for o in observations] == [
        (100, 0, "gpt-6-astra"), (90, 7, "gpt-6-astra"), (20, 0, "gpt-6-astra")]
    assert not health.partial
    db = FakeEventDB()
    save(db, reconcile(db, observations))
    save(db, reconcile(db, reduce(compacted_thread())[0]))
    assert sorted(row["input_tokens"] for row in db.events.values()) == [20, 90, 100]


def test_a_thread_is_compacted_at_the_speed_of_its_turn():
    def tier(name):
        return {"type": "event_msg", "timestamp": "2026-11-09T00:00:00Z", "payload": {
            "type": "thread_settings_applied", "thread_id": "synthetic-session", "thread_settings": {"service_tier": name}}}

    turn = {"type": "turn_context", "payload": {"model": "gpt-6-astra", "turn_id": "turn-2"}}
    thread = compacted_thread()
    # Fast is picked while the thread is being compacted at Standard, and the other way round.
    observations, _ = reduce([tier("priority"), turn, *thread[:3], tier("default"), *thread[3:]])
    assert [o.row.model_key for o in observations] == ["gpt-6-astra-fast"] * 3
    observations, _ = reduce([tier("default"), turn, *thread[:3], tier("priority"), *thread[3:]])
    assert [o.row.model_key for o in observations] == ["gpt-6-astra"] * 3


@pytest.mark.parametrize("cut", range(1, 12))
@pytest.mark.parametrize(("before", "after", "during", "names"), [
    ("priority", "default", None, ["gpt-6-astra-fast", "gpt-6-astra"]),
    ("default", "priority", None, ["gpt-6-astra", "gpt-6-astra-fast"]),
    # Changed again while the thread is being shortened: that is for the turn after this one.
    ("default", "priority", "default", ["gpt-6-astra", "gpt-6-astra-fast"]),
])
def test_a_turn_that_begins_by_compacting_uses_its_own_speed(before, after, during, names, cut):
    def tier(name):
        return {"type": "event_msg", "timestamp": "2026-11-09T00:00:00Z", "payload": {
            "type": "thread_settings_applied", "thread_id": "synthetic-session", "thread_settings": {"service_tier": name}}}

    def turn(tid):
        return {"type": "turn_context", "payload": {"model": "gpt-6-astra", "turn_id": tid}}

    def started(tid):
        return {"type": "event_msg", "payload": {"type": "task_started", "turn_id": tid}}

    shorten = reply(2, 90, "r2")
    shorten["payload"]["turn_id"] = "turn-2"
    records = [
        {"type": "session_meta", "timestamp": "2026-11-09T00:00:00Z", "payload": {"id": "synthetic-session", "originator": "codex_cli_rs"}},
        tier(before), started("turn-1"), turn("turn-1"), reply(1, 100, "r1"), event(1, cumulative=100, last=100),
        tier(after), started("turn-2"), *([tier(during)] if during else []), shorten, COMPACTED, turn("turn-2"),
        event(3, cumulative=100, last=5), reply(4, 20, "r3"), event(4, cumulative=120, last=20),
    ]
    state, seen = RolloutState(), {}
    for part in (records[:cut], records[cut:]):
        state = replace(state)
        for item in reduce_records(part, SourceHealth(), "fallback", checkpoint=state)[1]:
            seen[item.row.raw_id] = (item.row.input_tokens, item.row.model_key)
    assert sorted(seen.values(), reverse=True) == [(100, names[0]), (90, names[1]), (20, names[1])]


@pytest.mark.parametrize("cut", range(1, 7))
def test_a_compaction_is_counted_once_when_the_file_is_read_in_two_parts(cut):
    start = [
        {"type": "session_meta", "timestamp": "2026-11-09T00:00:00Z",
         "payload": {"id": "synthetic-session", "originator": "codex_cli_rs"}},
        {"type": "turn_context", "payload": {"model": "gpt-6-astra"}},
    ]
    state, seen = RolloutState(), {}
    for part in (start + compacted_thread()[:cut], compacted_thread()[cut:]):
        state = replace(state)
        for item in reduce_records(part, SourceHealth(), "fallback", checkpoint=state)[1]:
            seen[item.row.raw_id] = item.row.input_tokens
    assert sorted(seen.values()) == [20, 90, 100]


def test_a_reply_the_counter_already_holds_is_not_counted_again():
    # The limits are written again before the reply's own count, or the count comes before its record.
    observations, _ = reduce([
        reply(1, 100, "r1"), event(1, cumulative=100, last=100),
        reply(2, 10, "r2"), event(2, cumulative=100, last=100), event(3, cumulative=110, last=10),
        event(4, cumulative=115, last=5), reply(4, 5, "r3"), COMPACTED, event(9, cumulative=115, last=5),
    ])
    assert [o.row.input_tokens for o in observations] == [100, 10, 5]
    # A total that grew by two replies holds them both.
    observations, _ = reduce([
        reply(1, 100, "r1"), event(1, cumulative=100, last=100),
        reply(2, 10, "r2"), reply(3, 20, "r3"), event(3, cumulative=130, last=20),
    ])
    assert sum(o.row.input_tokens for o in observations) == 130


def test_a_reply_without_a_count_and_a_copied_record():
    observations, _ = reduce([
        reply(1, 50, "p1", thread="parent-session"),
        reply(2, 100, "r1"), event(2, cumulative=100, last=100),
        reply(3, 10, "r2"), reply(4, 20, "r3"), event(4, cumulative=120, last=20),
    ])
    assert sorted(o.row.input_tokens for o in observations) == [10, 20, 100]
