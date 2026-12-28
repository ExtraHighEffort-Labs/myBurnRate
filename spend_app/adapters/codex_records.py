"""Codex rollout reducer. Schema/reset/fork evidence: pinned Tokscale 4.15.1.

Known CLI originator codex_cli_rs also appears in OpenAI codex state/extract.rs
at 6924ce636b2186948f2332ac9460b5871b50aa2f. See NOTICE.
"""
import re
from dataclasses import dataclass, field, replace
from datetime import datetime

from spend_app.adapters.common import UsageRow, stable_id
from spend_app.adapters.event_identity import Observation
from spend_app.adapters.local_common import count, project_name
from spend_app.pricing import served_key
from spend_app.source_health import quarantine
from spend_app.timeutil import parse_utc

PARSER_VERSION = "codex-rollout-8"
# The names OpenAI's own clients write (openai/codex otel/src/metrics/tags.rs and sdk/python client.py
# at 254fb6369c0ee81c68cdcf0c996116e7156410a4), and T3 Code. A client missing here is not counted at all.
ORIGINATORS = frozenset({
    "Codex Desktop", "codex_cli_rs", "codex-cli", "codex-tui", "codex_exec", "codex_vscode",
    "codex_mcp_server", "codex-app-server", "codex-app-server-sdk", "codex_sdk_ts", "codex_python_sdk", "T3 Code",
})
KINDS = frozenset({"cli", "exec", "vscode"})
# service_tier in a thread's settings (openai/codex protocol/src/config_types.rs), and the speed it buys.
SPEEDS = {"priority": "fast", "fast": "fast", "ultrafast": "ultrafast", "flex": "flex"}
# Codex lists these without Fast or Ultrafast and then leaves the speed out of the request, though the
# settings still name it (models-manager/models.json and get_service_tier in core/src/session/mod.rs, 0.143.0 to 0.175.0).
NEVER_FAST = frozenset({"gpt-5.2", "gpt-5.3-codex", "gpt-5.4-mini", "gpt-daybreak-blue-latest", "gpt-daybreak-red-latest"})


def known_source(payload):
    origin = payload.get("originator")
    source = payload.get("source")
    if origin:
        # OpenAI treats every name that starts with "Codex " as its own.
        return isinstance(origin, str) and (origin in ORIGINATORS or origin.startswith("Codex "))
    if isinstance(source, str):
        return source in KINDS
    spawn = source.get("subagent", {}).get("thread_spawn") if isinstance(source, dict) and isinstance(source.get("subagent"), dict) else None
    return isinstance(spawn, dict) and isinstance(spawn.get("parent_thread_id"), str)


def parent_id(payload):
    if isinstance(payload.get("forked_from_id"), str):
        return payload["forked_from_id"]
    source = payload.get("source")
    agent = source.get("subagent") if isinstance(source, dict) else None
    spawn = agent.get("thread_spawn") if isinstance(agent, dict) else None
    return spawn.get("parent_thread_id") if isinstance(spawn, dict) else None


def _turn_id(payload):
    value = payload.get("turn_id")
    return value if isinstance(value, str) else None


def uuid_millis(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-7[0-9a-fA-F]{3}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", value):
        return None
    return int(value.replace("-", "")[:12], 16)


def model_from(payload):
    info = payload.get("model_info")
    for value in (payload.get("model"), payload.get("model_name"), info.get("slug") if isinstance(info, dict) else None):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def speed_from(payload):
    """The speed that these thread settings ask OpenAI for; "" is Standard."""
    settings = payload.get("thread_settings")
    if not isinstance(settings, dict) or settings.get("model_provider_id", "openai") != "openai":
        return ""
    tier = settings.get("service_tier")
    return SPEEDS.get(tier, "") if isinstance(tier, str) else ""


def usage_vector(raw):
    if not isinstance(raw, dict):
        return None
    inp, out = count(raw.get("input_tokens")), count(raw.get("output_tokens"))
    cache = count(raw.get("cached_input_tokens", raw.get("cache_read_input_tokens")))
    write = count(raw.get("cache_write_input_tokens", 0))
    total = count(raw.get("total_tokens"))
    if inp is None and out is None and total is None:
        return None
    if inp is not None and cache is not None and cache > inp:
        return None
    complete = all(value is not None for value in (inp, out, cache, write))
    values = (inp or 0, cache or 0, write or 0, out or 0)
    measured = total if total is not None else (values[0] + values[2] + values[3])
    if measured < values[0] + values[2] + values[3]:
        return {"values": (0, 0, 0, 0), "known": (False, False, False, False), "total": measured,
                "complete": False, "reasoning": None, "conflict": True}
    if measured != values[0] + values[2] + values[3]:
        complete = False
    return {"values": values, "known": tuple(value is not None for value in (inp, cache, write, out)), "total": measured, "complete": complete, "reasoning": count(raw.get("reasoning_output_tokens"))}


def _restarted(last, cumulative):
    """The new totals hold one request only, so the counter began again at zero."""
    return bool(last and last["complete"] and cumulative["complete"]
                and last["values"] == cumulative["values"] and last["total"] == cumulative["total"])


def _continues(previous, cumulative, last):
    """The counter grew by exactly this request: new usage, whatever the computer's clock says."""
    return bool(previous and cumulative and last and last["total"] > 0
                and cumulative["total"] - previous["total"] == last["total"])


class ReplayRequired(Exception):
    """A revision reaches behind the retained tail, so reduce the whole file."""


@dataclass
class RolloutState:
    """Reduction boundary after a complete JSONL line. Never holds input records."""

    session: dict = field(default_factory=dict)
    current_model: str | None = None
    legacy_model: str | None = None
    legacy_session: str | None = None
    turn: str | None = None
    # The speed in the thread's settings (None: the file has not named one yet), and the one the
    # current turn began with. Codex keeps a turn at its speed; a change during it is for the next one.
    speed: str | None = None
    turn_speed: str | None = ""
    began: tuple = (None, None)  # the last turn that started, and the speed set at that moment
    previous: dict | None = None
    accounted: tuple = (0, 0, 0, 0)
    accounted_total: int = 0
    # Last-only records already billed between cumulative snapshots.
    pending_values: tuple = (0, 0, 0, 0)
    pending_total: int = 0
    pending_complete: bool = True
    pending_known: tuple = (True, True, True, True)
    pending_reasoning: int | None = 0
    latest_time: datetime | None = None
    epoch: str = "initial"
    legacy_index: int = 0
    # Usage records no token_count has repeated yet, whether the thread was
    # compacted since, and a counted request whose own record is still to come.
    replies: tuple = ()
    compacted: bool = False
    unrecorded: tuple | None = None
    at_timestamp: dict = field(default_factory=dict)
    tail: Observation | None = None
    seen: frozenset[str] = frozenset()
    resumable: bool = False


def reduce_records(records, health, fallback_session, *, checkpoint=None):
    state = checkpoint if checkpoint is not None else RolloutState()
    session = state.session.copy()
    observations, aliases = {}, {}
    replaying = False  # never checkpoint while still replaying a fork
    own_turns = set()
    current_model, legacy_model = state.current_model, state.legacy_model
    legacy_session, turn = state.legacy_session, state.turn
    speed, turn_speed, began = state.speed, state.turn_speed, state.began
    previous = state.previous
    accounted, accounted_total = state.accounted, state.accounted_total
    pending_values, pending_total = state.pending_values, state.pending_total
    pending_complete, pending_known = state.pending_complete, state.pending_known
    pending_reasoning = state.pending_reasoning
    latest_time, epoch = state.latest_time, state.epoch
    # The session is fixed during replay. Only a counter reset changes this scope.
    counter_scope = None
    legacy_index = state.legacy_index
    replies, compacted, unrecorded = state.replies, state.compacted, state.unrecorded
    at_timestamp = state.at_timestamp.copy()
    previous_key = None
    # A repeated counter can add legacy aliases or complete a coarse tail.
    # Never mutate the committed checkpoint, even on a failed transaction.
    prior_tail = state.tail
    if prior_tail is not None:
        previous_key = prior_tail.row.raw_id
        observations[previous_key] = prior_tail
        aliases[previous_key] = list(prior_tail.aliases)
    prior_count = len(state.seen) - len(observations)

    def count_replies(uncounted):
        """Requests the thread's counter leaves out, such as the one that compacts it."""
        for response, stamp, reply_model, used in uncounted:
            key = stable_id("codex-response", response)
            if key in state.seen:
                raise ReplayRequired
            values = used["values"]
            row = UsageRow(source="codex_local", tool_key="codex", model_key=reply_model, occurred_at=stamp, session_id=session["id"], project=session["project"], input_tokens=values[0], cached_input_tokens=values[1], cache_write_tokens=values[2], cache_write_1h_tokens=0, output_tokens=values[3], reasoning_tokens=used["reasoning"], cost_usd=None, raw_id=key)
            observations[key] = Observation(row, (), stamp.timestamp(), "response")
            health.note_ok()

    def at_turn_speed(name, tid=None):
        # A turn that begins by shortening the thread writes that request before its own context.
        how = began[1] or "" if tid and tid != turn and tid == began[0] else turn_speed
        return served_key(name, "" if name in NEVER_FAST and how != "flex" else how) if name else "unknown"

    for outer in records:
        payload = outer.get("payload")
        if not isinstance(payload, dict):
            continue
        kind = outer.get("type")
        when = parse_utc(str(outer.get("timestamp") or payload.get("timestamp") or ""))
        if kind == "session_meta":
            sid = payload.get("id") or payload.get("session_id") or fallback_session
            if not isinstance(sid, str) or not sid:
                health.note(quarantine("codex_session_identity_missing"))
                continue
            if not session:
                session = {"id": sid, "started_at": when, "project": None, "originator": payload.get("originator"), "supported_origin": known_source(payload), "forked_from_id": parent_id(payload), "thread_source": payload.get("thread_source")}
                cwd = payload.get("cwd")
                if isinstance(cwd, str):
                    session["project"] = project_name(cwd)
                source = payload.get("source")
                child = source.get("subagent") if isinstance(source, dict) else None
                spawn = child.get("thread_spawn") if isinstance(child, dict) else None
                if isinstance(spawn, dict) and isinstance(spawn.get("parent_thread_id"), str):
                    session["agent_parent"] = spawn["parent_thread_id"]
                    # Only named, structured roles. Never retain arbitrary role text or infer from a nickname.
                    role = spawn.get("agent_role")
                    if isinstance(role, str):
                        session["work_kind"] = {
                            "researcher": "research", "implementer": "implementation",
                            "debugger": "debugging", "reviewer": "review", "review": "review",
                        }.get(role.lower())
                elif child == "review":
                    session["work_kind"] = "review"
                replaying = bool(session["forked_from_id"])
                history = payload.get("history_base")
                if (payload.get("history_mode") == "paginated" and payload.get("forked_from_id")
                        and isinstance(history, dict) and history.get("thread_id") == payload["forked_from_id"]):
                    session["external_history"] = True
                current_model = model_from(payload)
            if when is not None:
                legacy_session = sid
            continue
        if not session or not session["supported_origin"]:
            continue
        event = payload.get("type")
        settings_applied = kind == "event_msg" and event == "thread_settings_applied"
        if turn_speed is None and not settings_applied:
            turn_speed = ""  # a later record cannot tell what this turn began with
        if kind == "event_msg" and event == "task_started":
            tid = _turn_id(payload)
            root_ms = uuid_millis(session["id"])
            turn_ms = uuid_millis(tid)
            start = payload.get("started_at")
            valid_start = isinstance(start, (int, float)) and session["started_at"] and start >= session["started_at"].timestamp()
            if not replaying or (root_ms is not None and turn_ms is not None and turn_ms >= root_ms) or valid_start:
                own_turns.add(tid)
            began = (tid, speed)
            continue
        if settings_applied:
            # A fork copies its parent's settings too; each names the thread it belongs to.
            owner = payload.get("thread_id")
            if owner == session["id"] or owner is None and not replaying:
                speed = speed_from(payload)
                if turn_speed is None:
                    turn_speed = speed
            continue
        if kind == "turn_context":
            if payload.get("model"):
                legacy_model = str(payload["model"])
            if _turn_id(payload) != turn or turn is None:
                # Codex 0.163.0 and later can write a new thread's settings right after its first
                # context, so an unknown speed (None) waits for the next record.
                turn_speed = speed if began[1] is None or began[0] != _turn_id(payload) else began[1]
            turn = _turn_id(payload) or turn
            if replaying:
                own = turn in own_turns
                root_ms, turn_ms = uuid_millis(session["id"]), uuid_millis(turn)
                if session.get("thread_source") == "user" and root_ms is not None and turn_ms is not None and turn_ms > root_ms:
                    own = True
                if own:
                    replaying = False
                    current_model = None
            current_model = model_from(payload) or current_model
            if not replaying:
                effort = payload.get("effort", payload.get("reasoning_effort"))
                if effort not in ("minimal", "low", "medium", "high", "xhigh", "max"):
                    effort = "unknown"
                if session.setdefault("agent_effort", effort) != effort:
                    session["agent_effort"] = "mixed"
            continue
        if kind == "token_usage_record":
            # Written once per reply with the reply's own ID, before the token_count that repeats it.
            used, response = usage_vector(payload.get("usage")), payload.get("response_id")
            if (replaying or when is None or payload.get("thread_id") != session["id"]
                    or not isinstance(response, str) or not 0 < len(response) <= 512
                    or not used or not used["complete"] or not used["total"]):
                continue
            if unrecorded != used["values"]:
                # Codex shortens a thread at the turn's own speed (core/src/compact.rs, 0.162.0 and 0.175.0).
                replies = (*replies[-7:], (response, when, at_turn_speed(model_from(payload) or current_model, _turn_id(payload)), used))
            unrecorded = None
            continue
        if kind == "compacted":
            compacted = bool(replies)
            continue
        if kind != "event_msg" or event != "token_count":
            continue
        info = payload.get("info")
        if not isinstance(info, dict) or when is None:
            health.note(quarantine("codex_token_metadata_invalid"))
            continue
        current_model = model_from(payload) or model_from(info) or current_model
        last = usage_vector(info.get("last_token_usage"))
        cumulative = usage_vector(info.get("total_token_usage"))
        if (last and last.get("conflict")) or (cumulative and cumulative.get("conflict")):
            health.note(quarantine("codex_reported_total_component_conflict"))
        request = payload.get("request_id") or info.get("request_id")
        request = request if isinstance(request, str) and request else None
        legacy = None
        from spend_app.adapters.local_common import number as legacy_number
        old_last = info.get("last_token_usage")
        if isinstance(old_last, dict) and legacy_model and legacy_session and legacy_number(old_last.get("cached_input_tokens")) <= legacy_number(old_last.get("input_tokens")):
            # Preserve the index progression of the 0.3.0 parser, including
            # repeated snapshots that the new reducer no longer emits.
            legacy = f"codex-local:{legacy_session}:{outer.get('timestamp')}:{legacy_index}"
            legacy_index += 1
        if replaying:
            previous = cumulative or previous
            session["inherited_skipped"] = session.get("inherited_skipped", 0) + 1
            continue
        if latest_time and when < latest_time and not _continues(previous, cumulative, last):
            health.note(quarantine("codex_stale_snapshot"))
            if legacy and previous_key:
                aliases.setdefault(previous_key, []).append(legacy)
            continue
        if not last and not cumulative:
            health.note(quarantine("codex_usage_components_unavailable"))
            continue
        model = current_model or "unknown"
        if model == "unknown":
            health.note(quarantine("codex_historical_model_unavailable"))
        selected = last
        form = "last"
        inherited = 0
        if cumulative:
            base = previous or {"values": accounted, "known": (True, True, True, True), "total": accounted_total, "complete": True, "reasoning": 0}
            if previous is not None and pending_total:
                base = {
                    **previous,
                    "values": tuple(a + b for a, b in zip(previous["values"], pending_values)),
                    "known": tuple(a and b for a, b in zip(previous["known"], pending_known)),
                    "total": previous["total"] + pending_total,
                    "complete": previous["complete"] and pending_complete,
                    "reasoning": (previous["reasoning"] + pending_reasoning
                                  if previous["reasoning"] is not None and pending_reasoning is not None else None),
                }
            delta_total = cumulative["total"] - base["total"]
            restarted = _restarted(last, cumulative)
            if delta_total < 0 or (delta_total > 0 and restarted and previous is not None and base["total"] > 0):
                # An evidenced hard reset starts with last == the new totals, also
                # when that first request is larger than the old total.
                # Otherwise retain the established counter, never append a guess.
                if restarted:
                    epoch = stable_id(session["id"], turn, outer.get("timestamp"), "reset")
                    counter_scope = None
                    base = {"values": (0, 0, 0, 0), "known": (True, True, True, True), "total": 0, "complete": True, "reasoning": 0}
                    delta_total = cumulative["total"]
                else:
                    health.note(quarantine("codex_counter_regression_ignored"))
                    if legacy and previous_key:
                        aliases.setdefault(previous_key, []).append(legacy)
                    continue
            key = stable_id("codex-counter", session["id"], epoch, cumulative["total"])
            if delta_total == 0:
                if compacted:
                    # The counter did not move, so it holds none of the replies since the last request.
                    count_replies(replies)
                    replies, compacted = (), False
                if legacy and previous_key:
                    aliases.setdefault(previous_key, []).append(legacy)
                # A single coarse total can acquire its component breakdown.
                if key in observations and not observations[key].row.telemetry_complete and cumulative["complete"] and accounted_total == cumulative["total"] and prior_count + len(observations) == 1:
                    row = observations[key].row
                    values = cumulative["values"]
                    observations[key] = replace(observations[key], row=replace(row, input_tokens=values[0], cached_input_tokens=values[1], cache_write_tokens=values[2], output_tokens=values[3], unclassified_tokens=0, telemetry_complete=True))
                previous = cumulative
                pending_values, pending_total = (0, 0, 0, 0), 0
                pending_complete, pending_known, pending_reasoning = True, (True, True, True, True), 0
                continue
            values = tuple(value - prior for value, prior in zip(cumulative["values"], base["values"]))
            complete = cumulative["complete"] and base["complete"] and min(values) >= 0
            if complete:
                reasoning = None if cumulative["reasoning"] is None or base["reasoning"] is None or cumulative["reasoning"] < base["reasoning"] else cumulative["reasoning"]-base["reasoning"]
                selected = {"values": values, "total": delta_total, "complete": True, "reasoning": reasoning}
            elif last and last["total"] == delta_total:
                selected = last
            else:
                known = cumulative["known"]
                prior_known = base.get("known", (True, True, True, True))
                partial = tuple(value if known[i] and prior_known[i] and value >= 0 else 0 for i, value in enumerate(values))
                selected = {"values": partial, "total": delta_total, "complete": False, "reasoning": None}
            # Paginated forks reference the parent instead of replaying its
            # counters. Keep the full endpoint for subsequent child deltas.
            if previous is None and session.get("external_history") and delta_total > 0:
                if not last or last.get("conflict") or not 0 < last["total"] <= delta_total:
                    health.note(quarantine("codex_fork_baseline_unknown"))
                    previous = cumulative
                    continue
                inherited = delta_total - last["total"]
                if inherited:
                    base = {**base, "total": cumulative["total"] - last["total"]}
                    selected = last
            previous = cumulative
            pending_values, pending_total = (0, 0, 0, 0), 0
            pending_complete, pending_known, pending_reasoning = True, (True, True, True, True), 0
            form = "cumulative_delta"
        else:
            stamp = when.isoformat()
            index = at_timestamp.get((turn, stamp), 0)
            at_timestamp[(turn, stamp)] = index + 1
            key = stable_id("codex-request", session["id"], request or turn, None if request else stamp, None if request else index)
        counter_alias = None
        if request and form == "cumulative_delta" and last:
            if selected["total"] == last["total"] and selected["values"] == last["values"]:
                # An explicit request plus its matching per-request counter
                # delta proves the representation transition, not amounts alone.
                counter_alias = key
                key = stable_id("codex-request", session["id"], request, None, None)
                aliases.setdefault(key, []).append(counter_alias)
            elif base["total"] == 0:
                health.note(quarantine("codex_request_counter_interval_ambiguous"))
                selected, form = last, "last"
                key = stable_id("codex-request", session["id"], request, None, None)
        values = selected["values"]
        if values[1] > values[0]:
            values = (values[0], 0, values[2], values[3])
            selected = {**selected, "complete": False}
        unknown = max(0, selected["total"]-values[0]-values[2]-values[3]) if not selected["complete"] else 0
        row = UsageRow(source="codex_local", tool_key="codex", model_key=at_turn_speed(model), occurred_at=when, session_id=session["id"], project=session["project"], input_tokens=values[0], cached_input_tokens=values[1], cache_write_tokens=values[2], cache_write_1h_tokens=0, output_tokens=values[3], reasoning_tokens=selected["reasoning"], cost_usd=None, raw_id=key, telemetry_complete=selected["complete"], unclassified_tokens=unknown)
        if counter_scope is None and (form == "cumulative_delta" or (cumulative is None and previous is not None)):
            counter_scope = stable_id(session["id"], epoch)
        components = (("counter_scope", counter_scope), ("counter_start", base["total"]), ("counter_end", cumulative["total"]), ("counter_reset", epoch != "initial")) if form == "cumulative_delta" else ()
        if counter_alias:
            components += (("request_equivalent_counter", counter_alias),)
        if key in state.seen:
            # Corrections can affect old observations and their counter chain.
            # Replay the original order instead of guessing an earlier revision.
            raise ReplayRequired
        earlier = observations.get(key)
        old_values = (earlier.row.input_tokens, earlier.row.cached_input_tokens, earlier.row.cache_write_tokens, earlier.row.output_tokens) if earlier else (0, 0, 0, 0)
        old_total = earlier.row.input_tokens + earlier.row.cache_write_tokens + earlier.row.output_tokens + earlier.row.unclassified_tokens if earlier else 0
        if cumulative is None and previous is not None:
            if earlier and dict(earlier.components).get("counter_scope"):
                components = earlier.components
            elif not earlier and selected["total"]:
                # This last-only request occupies the next known interval.
                # Retaining it in the counter ledger also lets a full replay
                # refine an older, inflated interval when upgrading parsers.
                start = previous["total"] + pending_total
                components = (("counter_scope", counter_scope),
                              ("counter_start", start), ("counter_end", start + selected["total"]),
                              ("counter_reset", epoch != "initial"))
        if earlier and old_values == values and old_total == selected["total"]:
            components = tuple({**dict(earlier.components), **dict(components)}.items())
        if inherited:
            components += (("inherited_tokens", inherited),)
        observations[key] = Observation(row, (), when.timestamp(), form, authority=inherited, components=components)
        repeated = next((reply for reply in reversed(replies) if last and reply[3]["values"] == last["values"]), None)
        if repeated is None:
            unrecorded = last["values"] if last else None
        elif selected["total"] == last["total"]:
            # The counter grew by this reply alone, so an earlier one is not in it.
            count_replies(reply for reply in replies if reply is not repeated)
        replies, compacted = (), False
        if legacy:
            aliases.setdefault(key, []).append(legacy)
        accounted = tuple(a+b-old for a,b,old in zip(accounted, values, old_values))
        accounted_total += selected["total"] - old_total
        if cumulative is None and previous is not None:
            pending_values = tuple(a + b - old for a, b, old in zip(pending_values, values, old_values))
            pending_total += selected["total"] - old_total
            pending_complete = pending_complete and selected["complete"]
            pending_known = tuple(a and b for a, b in zip(pending_known, selected["known"]))
            old_reasoning = earlier.row.reasoning_tokens if earlier else 0
            pending_reasoning = (pending_reasoning + selected["reasoning"] - old_reasoning
                                 if pending_reasoning is not None and selected["reasoning"] is not None
                                 and old_reasoning is not None else None)
        latest_time = when
        previous_key = key
        session["started_at"] = session["started_at"] or when
        health.note_ok()
    result = [replace(value, aliases=tuple(aliases.get(key, ()))) for key, value in observations.items()]
    if checkpoint is not None:
        state.resumable = bool(session.get("supported_origin") and not replaying)
        state.session = session.copy()
        state.current_model, state.legacy_model = current_model, legacy_model
        state.legacy_session, state.turn = legacy_session, turn
        state.speed, state.turn_speed, state.began = speed, turn_speed, began
        state.previous = previous
        state.accounted, state.accounted_total = accounted, accounted_total
        state.pending_values, state.pending_total = pending_values, pending_total
        state.pending_complete, state.pending_known = pending_complete, pending_known
        state.pending_reasoning = pending_reasoning
        state.latest_time, state.epoch = latest_time, epoch
        state.legacy_index = legacy_index
        state.replies, state.compacted, state.unrecorded = replies, compacted, unrecorded
        # Earlier timestamps cannot acquire new ordinals (stale guard above).
        stamp = latest_time.isoformat() if latest_time else None
        state.at_timestamp = {k: n for k, n in at_timestamp.items() if k[1] == stamp}
        state.seen = state.seen.union(observations)
        if previous_key:
            state.tail = replace(observations[previous_key], aliases=tuple(aliases.get(previous_key, ())))
        if prior_tail is not None and result[0] == prior_tail:
            result.pop(0)
    return session, result
