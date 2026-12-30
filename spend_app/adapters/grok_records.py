"""Observed Grok unified-log metadata, with process-generation model scope."""

from spend_app.adapters.common import UsageRow, stable_id
from spend_app.adapters.local_common import parse_iso_time, project_name
from spend_app.adapters.local_common import count


def _scope(pid, generation, sid):
    return stable_id("grok-process-session", pid, generation, sid)


def row_labels(rows, sid, model):
    """Share repeated immutable labels without keeping a cache of session IDs."""
    key = "supergrok:" + model.lower()
    if rows:
        last = rows[-1]
        if isinstance(sid, str) and sid == last.session_id:
            sid = last.session_id
        if key == last.model_key:
            key = last.model_key
    return sid, key


def reduce_records(records, state=None):
    state = state or {}
    models = dict(state.get("models", {}))
    cwds = dict(state.get("cwds", {}))
    generations = dict(state.get("generations", {}))
    rows, issues = [], []
    for record in records:
        if not isinstance(record, dict):
            issues.append("malformed_grok_metadata")
            continue
        message = record.get("msg")
        ctx = record.get("ctx") if isinstance(record.get("ctx"), dict) else {}
        pid, sid = str(record.get("pid", "")), str(record.get("sid") or "")
        if message == "AuthManager::new":
            generations[pid] = str(record.get("ts"))
        generation = generations.get(pid, "unknown")
        if message in {"model changed", "model catalog: notifying clients", "backend_search:model switch"}:
            model = ctx.get("model") or ctx.get("new_model") or ctx.get("current_model_id")
            if sid and isinstance(model, str) and model.strip():
                models[_scope(pid, generation, sid)] = model.strip()
        child = ctx.get("subagent_id")
        child_model = ctx.get("effective_model") or ctx.get("effective_model_raw")
        if child and isinstance(child_model, str):
            models[_scope(pid, generation, str(child))] = child_model
        if message == "session created" and sid and isinstance(ctx.get("cwd"), str):
            cwds[_scope(pid, generation, sid)] = ctx["cwd"]
        if message != "shell.turn.inference_done" or not sid:
            continue
        stamp = parse_iso_time(record.get("ts"))
        values = [count(ctx.get(key)) for key in ("prompt_tokens", "completion_tokens", "cached_prompt_tokens")]
        if stamp is None or None in values or values[2] > values[0]:
            issues.append("invalid_grok_usage_metadata")
            continue
        prompt, output, cached = values
        if prompt + output == 0:
            continue
        scope = _scope(pid, generation, sid)
        model = models.get(scope)
        if not model:
            issues.append("historical_model_unavailable")
        reasoning = count(ctx.get("reasoning_tokens"))
        if reasoning is not None and reasoning > output:
            reasoning = None
            issues.append("invalid_reasoning_detail")
        sid, model_key = row_labels(rows, sid, model or "unknown")
        rows.append(UsageRow(
            source="grok_local", tool_key="grok", model_key=model_key,
            occurred_at=stamp, session_id=sid, project=project_name(cwds[scope]) if scope in cwds else None,
            input_tokens=prompt, cached_input_tokens=cached, cache_write_tokens=0,
            cache_write_1h_tokens=0, output_tokens=output, reasoning_tokens=reasoning, cost_usd=None,
            raw_id=stable_id("grok-local", sid, record.get("ts"), ctx.get("loop_index"))))
    return rows, {"models": models, "cwds": cwds, "generations": generations}, issues
