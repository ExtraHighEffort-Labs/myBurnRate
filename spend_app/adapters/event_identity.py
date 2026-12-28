"""Atomic, exact-ID compatibility for repaired event parsers."""
import sqlite3
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, replace

from spend_app import db, session_state
from spend_app.adapters.common import stable_id
from spend_app.adapters.usage_repair import delete_event, read_meta, write_meta


@dataclass(frozen=True)
class Observation:
    row: object
    aliases: tuple
    revision: float
    format: str
    authority: int = 0
    components: tuple = ()
    field_ranks: tuple = ()
    field_conflicts: tuple = ()
    request_envelopes: tuple = ()

    def __getattr__(self, name: str):
        return getattr(self.row, name)


def stored_event(connection, raw_id):
    for table in ("usage_events", "unpriced_usage_events"):
        row = connection.execute(f"SELECT * FROM {table} WHERE raw_id=?", (raw_id,)).fetchone()
        if row:
            return dict(row)
    return None


def _identity_key(source, canonical):
    return "usage.identity.v1:" + stable_id(source, canonical)


def _alias_key(source, alias):
    return "usage.alias.v1:" + stable_id(source, alias)


def _claude_fallback_key(raw_id):
    return _identity_key("claude_local", stable_id("claude-fallback-v2", raw_id))


def _bounded_claude_envelope(evidence):
    """Keep enough observations to recognize incompatible provider or request IDs."""
    by_provider = defaultdict(list)
    for item in sorted(evidence, key=lambda item: (item[0] or "", item[2] or "", item[1])):
        by_provider[item[0]].append(item)
    providers = sorted(provider for provider in by_provider if provider is not None)[:2]
    return [list(item) for provider in (None, *providers)
            for item in by_provider.get(provider, ())[:3]]


def _link_claude_requests(connection, observations, issues):
    """Link a missing request ID only through its observed assistant envelope."""
    source = "claude_local"
    envelopes = defaultdict(set)
    for item in observations:
        for scope, provider, fallback, explicit in item.request_envelopes:
            envelopes[scope].add((provider, fallback, explicit))

    candidates = defaultdict(set)
    fallback_scopes = defaultdict(set)
    blocked = set()
    for scope, current in envelopes.items():
        key = _identity_key(source, scope)
        stored = read_meta(connection, key, [])
        seen = {tuple(item) for item in stored} | current
        providers = {provider for provider, _, _ in seen if provider is not None}
        known_requests = [(provider, explicit) for provider, _, explicit in seen if explicit is not None]
        for provider, fallback, explicit in seen:
            if explicit is not None:
                continue
            fallback_scopes[fallback].add(scope)
            for other_provider, request in known_requests:
                if provider == other_provider or (len(providers) <= 1 and None in (provider, other_provider)):
                    candidates[fallback].add((scope, request))
                elif None in (provider, other_provider):
                    blocked.add(fallback)
        state = _bounded_claude_envelope(seen)
        if state != stored:
            write_meta(connection, key, state)

    redirects = {}
    for fallback, scopes in fallback_scopes.items():
        # The fallback key predates scoped UUIDs. If different envelopes
        # contributed to that same row, one match cannot identify the whole row.
        scope_key = _claude_fallback_key(fallback)
        previous = read_meta(connection, scope_key, {})
        known_scopes = sorted(scopes | set(previous.get("scopes", ())))[:2]
        options = candidates[fallback]
        explicit = next(iter(options))[1] if len(options) == 1 else None
        owner = read_meta(connection, _alias_key(source, fallback), None) if options else None
        ambiguous = (fallback in blocked or previous.get("ambiguous") or len(options) > 1
                     or bool(options) and (len(known_scopes) != 1 or owner not in (None, fallback, explicit)))
        state = {"scopes": known_scopes, "ambiguous": bool(ambiguous)}
        if state != previous:
            write_meta(connection, scope_key, state)
        if ambiguous:
            blocked.add(fallback)
            issues.append("claude_envelope_request_ambiguity")
        elif explicit:
            redirects[fallback] = explicit

    # A formerly proven link is durable. Contrary evidence prevents the same
    # fallback from rewriting either explicit request or reviving a third row.
    normalized, former_ids = [], defaultdict(list)
    for item in observations:
        canonical = item.row.raw_id
        if item.row.source == source:
            explicit = redirects.get(canonical) or read_meta(connection, _alias_key(source, canonical), None)
            if explicit and explicit != canonical:
                if canonical in blocked or read_meta(connection, _claude_fallback_key(canonical), {}).get("ambiguous"):
                    issues.append("claude_envelope_request_ambiguity")
                    continue
                redirects[canonical] = explicit
                item = replace(item, row=replace(item.row, raw_id=explicit))
        normalized.append(item)
    for fallback, explicit in redirects.items():
        if fallback != explicit:
            former_ids[explicit].append(fallback)
    return normalized, former_ids


def _fresh_identities(connection, grouped):
    """Prove a whole group is new under the existing transaction.

    Check both key encodings, the legacy metadata and every candidate raw
    ID in both event tables. Any old state or shared alias takes the normal
    ordered path, including all migrations and ownership decisions.
    """
    if not 32 <= len(grouped) <= 5000 or not isinstance(connection, sqlite3.Connection) or not connection.in_transaction:
        return False
    from spend_app.db import USAGE_KEY_PREFIXES
    from spend_app.usage_codec import SOURCE_CODES

    source = next(iter(grouped.values())).row.source
    code = SOURCE_CODES.get(source)
    if code is None:
        return False
    for prefix, kind in USAGE_KEY_PREFIXES.items():
        if connection.execute(
            "SELECT 1 FROM usage_keys WHERE kind=? AND source IN (?,?) "
            "UNION ALL SELECT 1 FROM app_meta WHERE key GLOB ? LIMIT 1",
            (kind, source, code, f"{prefix}{source}:*"),
        ).fetchone():
            return False
    ids = set()
    for canonical, item in grouped.items():
        if item.row.source != source or item.request_envelopes:
            return False
        for alias in dict.fromkeys((canonical, *item.aliases)):
            if not isinstance(alias, str) or alias in ids or len(ids) >= 10000:
                return False
            ids.add(alias)
    ids = list(ids)
    for start in range(0, len(ids), 400):
        chunk = ids[start:start + 400]
        marks = ",".join("?" for _ in chunk)
        if connection.execute(
            f"SELECT 1 FROM usage_events WHERE raw_id IN ({marks}) "
            f"UNION ALL SELECT 1 FROM unpriced_usage_events WHERE raw_id IN ({marks}) LIMIT 1",
            chunk + chunk,
        ).fetchone():
            return False
    return True


def _new_transcript_keys(connection, grouped):
    """Prove every ID in this append is unused, after envelope linking.

    The empty-store proof is insufficient once a source has any history.
    A single ambiguous group falls back to the ordered scalar path. Only
    disjoint groups can be independent of their predecessors' alias writes.
    """
    if (not 12 <= len(grouped) <= 5000 or not isinstance(connection, sqlite3.Connection)
            or not connection.in_transaction):
        return None
    from spend_app.usage_codec import SOURCE_CODES

    source = next(iter(grouped.values())).row.source
    if source not in ("claude_local", "codex_local") or source not in SOURCE_CODES:
        return None
    digests = {}
    for canonical, item in grouped.items():
        if item.row.source != source:
            return None
        for raw_id in dict.fromkeys((canonical, *item.aliases)):
            if type(raw_id) is not str or raw_id in digests or len(digests) >= 10000:
                return None
            digests[raw_id] = stable_id(source, raw_id)

    # For N IDs there are 5N + 2 parameters. Probe *both* kinds even
    # for aliases, and include the legacy metadata and both event tables.
    ids = tuple(digests)
    for start in range(0, len(ids), 192):
        chunk = ids[start:start + 192]
        names = [digests[k] for k in chunk]
        binary = [bytes.fromhex(name.rsplit(":", 1)[1]) for name in names]
        legacy = [prefix + name for name in names for prefix in ("usage.identity.v1:", "usage.alias.v1:")]
        marks = ",".join("?" for _ in chunk)
        if connection.execute(
            f"SELECT 1 FROM usage_keys WHERE kind IN (0, 1) AND source IN (?,?) AND digest IN ({marks}) "
            f"UNION ALL SELECT 1 FROM app_meta WHERE key IN ({marks},{marks}) "
            f"UNION ALL SELECT 1 FROM usage_events WHERE raw_id IN ({marks}) "
            f"UNION ALL SELECT 1 FROM unpriced_usage_events WHERE raw_id IN ({marks}) LIMIT 1",
            (source, SOURCE_CODES[source], *binary, *legacy, *chunk, *chunk),
        ).fetchone():
            return None
    return digests


def reconcile(connection, observations, issues=None, *, claude_models=None):
    issues = issues if issues is not None else []
    linked = []
    for observation in observations:
        raw_id = observation.row.raw_id
        if observation.row.source == "codex_local" and raw_id.startswith("codex-counter:"):
            owner = read_meta(connection, "usage.alias.v1:" + stable_id("codex_local", raw_id), None)
            if isinstance(owner, str) and owner.startswith("codex-request:"):
                observation = replace(observation, row=replace(observation.row, raw_id=owner),
                    aliases=observation.aliases + (raw_id,),
                    components=observation.components + (("request_equivalent_counter", raw_id),))
        linked.append(observation)
    observations = guard_counter_fragments(connection, linked, issues)
    observations, claude_former_ids = _link_claude_requests(connection, observations, issues)
    grouped = {}
    claude_groups = {}
    for observation in observations:
        canonical = observation.row.raw_id
        if observation.row.source == "claude_local":
            claude_groups.setdefault(canonical, []).append(observation)
            continue
        previous = grouped.get(canonical)
        aliases = tuple(dict.fromkeys((previous.aliases if previous else ()) + observation.aliases))
        rank = (observation.revision, observation.row.telemetry_complete, observation.authority)
        old_rank = (previous.revision, previous.row.telemetry_complete, previous.authority) if previous else None
        if previous and rank == old_rank and replace(observation.row, project=None, session_id=None) != replace(previous.row, project=None, session_id=None):
            issues.append("conflicting_equal_revision_copies")
        if not previous or rank > old_rank or rank == old_rank and observation.row.source == "codex_local" and dict(observation.components).get("request_equivalent_counter"):
            winner = observation
        else:
            winner = previous
        grouped[canonical] = winner if winner.aliases == aliases else replace(winner, aliases=aliases)
    from spend_app.adapters.claude_records import merge_observations
    grouped.update({key: merge_observations(group, issues=issues) for key, group in claude_groups.items()})
    fresh = not claude_former_ids and _fresh_identities(connection, grouped)
    new_keys = None if fresh or claude_former_ids else _new_transcript_keys(connection, grouped)
    fresh = fresh or new_keys is not None
    rows = []
    for canonical, observation in grouped.items():
        source = observation.row.source
        digest = new_keys[canonical] if new_keys is not None else stable_id(source, canonical)
        key = "usage.identity.v1:" + digest
        record = None if fresh else read_meta(connection, key, None)
        target = record["raw_id"] if record else canonical
        found = []
        former_ids = claude_former_ids.get(canonical, [])
        if source == "claude_local":
            existing = None if fresh else stored_event(connection, target)
            saved = [(record, existing)]
            for former_id in former_ids:
                previous_record = read_meta(connection, _identity_key(source, former_id), None)
                previous_target = previous_record["raw_id"] if previous_record else former_id
                previous_event = stored_event(connection, previous_target)
                if previous_event and previous_event["source"] == source:
                    found.append(previous_target)
                    if previous_target != target:
                        saved.append((previous_record, previous_event))
            # A new group has already been reduced above. Empty saved
            # evidence only contributes the legacy (0, 0) revision floor.
            if (record or existing or len(saved) > 1 or not observation.row.telemetry_complete
                    or (observation.revision, observation.authority) < (0, 0)):
                observation = merge_observations([observation], saved=saved, issues=issues)
        rank = [observation.revision, int(observation.row.telemetry_complete), observation.authority]
        if source != "claude_local" and record and rank < record["rank"]:
            issues.append("older_usage_revision_ignored")
            continue
        for alias in dict.fromkeys((canonical, *former_ids, *observation.aliases)):
            if new_keys is not None:
                owner_key = "usage.alias.v1:" + new_keys[alias]
            else:
                owner_key = "usage.alias.v1:" + digest if alias == canonical else _alias_key(source, alias)
            owner = None if fresh else read_meta(connection, owner_key, None)
            if owner is not None and owner != canonical:
                proven_counter = source == "codex_local" and dict(observation.components).get("request_equivalent_counter") == alias
                if not ((proven_counter or alias in former_ids) and owner == alias):
                    if proven_counter:
                        issues.append("codex_counter_request_ownership_conflict")
                    continue
                old_identity = read_meta(connection, _identity_key(source, owner), None)
                if old_identity:
                    old_target = old_identity["raw_id"]
                    old_event = stored_event(connection, old_target)
                    if old_event and old_event["source"] == source:
                        found.append(old_target)
            # With a saved identity, found only selects other rows to delete.
            # The accepted target itself is never one of them.
            existing = None if fresh or (record and alias == target) else stored_event(connection, alias)
            if existing and existing["source"] == source:
                found.append(alias)
            if owner != canonical:
                write_meta(connection, owner_key, canonical)
        if not record and found:
            # Keep a stored 0.3.0 ID instead of minting another accepted row.
            target = found[0]
        for alias in found:
            if alias != target:
                delete_event(connection, alias)
        row = observation.row if target == canonical else replace(observation.row, raw_id=target)
        rows.append(row)
        components = dict(record.get("components", {})) if record else {}
        components.update(dict(observation.components))
        if source == "claude_local":
            components = dict(observation.components)
            if claude_models is not None:
                model_rank = dict(observation.field_ranks).get("model")
                if model_rank is None and row.model_key != "unknown":
                    model_rank = (observation.revision, observation.authority)
                previous = claude_models.get(row.session_id)
                if model_rank is not None and (previous is None or model_rank >= previous[0]):
                    claude_models[row.session_id] = (model_rank, row.model_key)
        new_record = {
            "raw_id": target,
            "rank": rank,
            **({"components": components} if components else {}),
            **(
                {"field_ranks": dict(observation.field_ranks), "field_conflicts": dict(observation.field_conflicts)}
                if source == "claude_local"
                else {}
            ),
        }
        if new_record != record:
            write_meta(connection, key, new_record)
    return rows


_MISSING = object()


class _IntervalIndex:
    """Overlap index for counter intervals, preserving exact linear-scan semantics."""

    def __init__(self, intervals):
        positive = []
        for start, end in intervals:
            if end > start:
                positive.append((start, end))
        unique = sorted(set(positive))
        if all(unique[i - 1][1] <= unique[i][0] for i in range(1, len(unique))):
            self._disjoint = True
            self._starts = [a for a, _ in unique]
            self._ends = [b for _, b in unique]
            self._exact = set(unique)
            self._max_end = self._ends[-1] if self._ends else 0
            self._raw = ()
        else:
            self._disjoint = False
            self._starts = ()
            self._ends = ()
            self._exact = ()
            self._raw = positive
            self._max_end = max((b for _, b in positive), default=0)

    def overlaps(self, start, end) -> bool:
        if start >= end or start >= self._max_end:
            return False
        if not self._disjoint:
            return any(
                max(start, a) < min(end, b) and (start != a or end != b)
                for a, b in self._raw
            )
        if (start, end) in self._exact:
            return False
        idx = bisect_right(self._starts, start)
        if idx > 0 and self._ends[idx - 1] > start:
            return True
        return bool(idx < len(self._starts) and self._starts[idx] < end)

    def add(self, start, end) -> None:
        if start >= end:
            return
        self._max_end = max(self._max_end, end)
        if not self._disjoint:
            self._raw.append((start, end))
            return
        pair = (start, end)
        if pair in self._exact:
            return
        self._exact.add(pair)
        if not self._starts or start >= self._starts[-1]:
            self._starts.append(start)
            self._ends.append(end)
        else:
            idx = bisect_left(self._starts, start)
            self._starts.insert(idx, start)
            self._ends.insert(idx, end)


def _no_legacy_codex_events(connection):
    """True when neither event table holds any 0.3.0 ``codex-local:`` row.

    Both ranges use the unique raw_id index. A hit only means that the
    per-session question has to be asked.
    """
    return connection.execute(
        "SELECT 1 FROM usage_events WHERE raw_id>='codex-local:' AND raw_id<'codex-local;' "
        "UNION ALL SELECT 1 FROM unpriced_usage_events "
        "WHERE raw_id>='codex-local:' AND raw_id<'codex-local;' LIMIT 1"
    ).fetchone() is None


def guard_counter_fragments(connection, observations, issues):
    """Do not layer truncated cumulative prefixes over accepted intervals.

    Complete copied rollouts have identical adjacent intervals. When a fragment
    starts inside another accepted interval, counter identity proves overlap
    but not its historical per-model split. Preserve accepted history and make
    this limitation explicit instead of fabricating a granular allocation.
    """
    observations = list(observations)
    states, dirty, accepted = {}, set(), []
    grouped = {}
    for observation in observations:
        scope = dict(observation.components).get("counter_scope")
        if scope:
            grouped.setdefault("codex.counter-ranges.v1:" + scope, []).append(observation)
    # Every scope has its own key and this step writes them only at its end,
    # so one read under the caller's write lock serves the whole step.
    batching = (db.BATCH_RECONCILIATION and isinstance(connection, sqlite3.Connection)
                and connection.in_transaction)
    stored_states = session_state.read_many(connection, grouped) if batching and len(grouped) > 1 else None
    no_legacy = None if batching else False
    replacements, ignored = {}, set()
    for key, group in grouped.items():
        if key not in states:
            if stored_states is None:
                stored_ranges = read_meta(connection, key, _MISSING)
            elif key in stored_states:
                stored_ranges = session_state.decode(stored_states[key])
            else:
                stored_ranges = _MISSING
            if stored_ranges is _MISSING:
                states[key] = {}
                dirty.add(key)
            else:
                states[key] = stored_ranges
        ranges = states[key]
        # A chain may only continue at its exact previous endpoint. Avoid
        # scanning every incoming record for each interval already on disk.
        by_start = defaultdict(list)
        for item in group:
            details = dict(item.components)
            # Replace the pre-v6 zero-based interval only for the same
            # endpoint with positive evidence of external parent history.
            if (details.get("inherited_tokens") == details["counter_start"] > 0
                    and ranges.get(item.row.raw_id) == [0, details["counter_end"]]):
                ranges[item.row.raw_id] = [details["counter_start"], details["counter_end"]]
                dirty.add(key)
            by_start[details["counter_start"]].append((details["counter_end"], item))
            alias = details.get("request_equivalent_counter")
            if alias in ranges and ranges[alias] == [details["counter_start"], details["counter_end"]]:
                ranges[item.row.raw_id] = ranges.pop(alias)
                dirty.add(key)
        for old_id, span in list(ranges.items()):
            cursor, chain = span[0], []
            while cursor < span[1]:
                choices = {}
                for end, observation in by_start.get(cursor, ()):
                    if end <= cursor or end > span[1] or [cursor, end] == span:
                        continue
                    previous = choices.get(end)
                    if previous is None or observation.revision > previous.revision:
                        choices[end] = observation
                if len(choices) != 1:
                    break
                cursor, observation = next(iter(choices.items()))
                chain.append(observation)
            if cursor != span[1] or len(chain) < 2:
                continue
            identity_key = "usage.identity.v1:" + stable_id("codex_local", old_id)
            record = read_meta(connection, identity_key, None)
            stored = stored_event(connection, record["raw_id"] if record else old_id)
            if stored is None:
                continue
            processed = lambda row: row.input_tokens + row.output_tokens + row.cache_write_tokens + row.unclassified_tokens
            if (sum(processed(item.row) for item in chain) != span[1] - span[0]
                    or any(chain[i].row.occurred_at > chain[i+1].row.occurred_at for i in range(len(chain)-1))
                    or stored.get("telemetry_complete", True) and not all(item.row.telemetry_complete for item in chain)):
                continue
            # The complete chain refines one proven counter interval. Its final
            # endpoint keeps the old canonical/0.3.0 ID; preceding endpoints
            # supply the uncovered pieces, never another baseline on top.
            del ranges[old_id]
            dirty.add(key)
            for item in chain:
                details = dict(item.components)
                ranges[item.row.raw_id] = [details["counter_start"], details["counter_end"]]
                rank = read_meta(connection, "usage.identity.v1:" + stable_id("codex_local", item.row.raw_id), None)
                replacements[id(item)] = replace(item, revision=max(item.revision, rank["rank"][0] if rank else item.revision),
                                                 authority=details["counter_start"])
            for item in group:
                details = dict(item.components)
                if [details["counter_start"], details["counter_end"]] == span:
                    ignored.add(id(item))
    # Index intervals per counter scope so replays and out-of-order checks stay
    # O(log N) inside the SQLite write transaction instead of O(N^2).
    indices = {key: _IntervalIndex(ranges.values()) for key, ranges in states.items()}
    observations = [replacements.get(id(item), item) for item in observations if id(item) not in ignored]
    observations.sort(key=lambda item: (dict(item.components).get("counter_scope", ""), dict(item.components).get("counter_end", 0), -dict(item.components).get("counter_start", 0)))
    for observation in observations:
        components = dict(observation.components)
        scope = components.get("counter_scope")
        if not scope:
            accepted.append(observation)
            continue
        key = "codex.counter-ranges.v1:" + scope
        ranges = states[key]
        start, end = components["counter_start"], components["counter_end"]
        if start == 0 and not ranges and not components.get("counter_reset"):
            from spend_app.adapters.local_common import parse_iso_time
            earlier_legacy = False
            if no_legacy is None:
                # No event is written before this step returns.
                no_legacy = _no_legacy_codex_events(connection)
            for table in () if no_legacy else ("usage_events", "unpriced_usage_events"):
                for old in connection.execute(f"SELECT * FROM {table} WHERE source=? AND session_id=?", ("codex_local", observation.row.session_id)):
                    when = parse_iso_time(old["occurred_at"])
                    if old["raw_id"].startswith("codex-local:") and when and when < observation.row.occurred_at:
                        earlier_legacy = True
            if earlier_legacy:
                issues.append("codex_legacy_fragment_requires_full_replay")
                continue
        interval = [start, end]
        index = indices[key]
        if index.overlaps(start, end):
            issues.append("codex_overlapping_counter_fragment_requires_complete_history")
            continue
        if ranges.get(observation.row.raw_id) != interval:
            ranges[observation.row.raw_id] = interval
            dirty.add(key)
        index.add(start, end)
        accepted.append(observation)
    if stored_states is not None:
        session_state.write_many(
            connection, [(key, states[key], stored_states.get(key)) for key in grouped if key in dirty]
        )
    else:
        for key in dirty:
            write_meta(connection, key, states[key])
    return accepted
