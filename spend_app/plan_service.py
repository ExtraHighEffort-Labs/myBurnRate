"""Configured-cost terms. Calendar proration; end_date is last active day."""

import hashlib
import json
import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from itertools import pairwise

from spend_app.plan_identity import (
    canonical_tool_key,
    duplicate_candidates,
    named_tool,
    plan_usage_key,
)

TOOLS = (
    "codex",
    "claude-code",
    "grok",
    "opencode",
    "opencode-go",
    "zcode",
    "openrouter",
    "xai",
    "antigravity",
    "muse",
    "copilot",
    "custom",
)
CADENCES = ("monthly", "quarterly", "annual")
TERM_FIELDS = ("name", "tool_key", "amount_usd", "cadence", "start_date", "end_date")
FIELDS = set(TERM_FIELDS)
_MONTHLY_DIVISORS = {
    "monthly": Decimal(1),
    "quarterly": Decimal(3),
    "annual": Decimal(12),
}


def monthly_equivalent(amount: Decimal, cadence: str) -> Decimal:
    return amount / _MONTHLY_DIVISORS.get(cadence, Decimal(1))


class PlanError(ValueError):
    pass


class PlanConflict(PlanError):
    pass


def plan_authority(setup):
    """Identify the saved plan account across an editor's read and write."""
    spoke = setup.get("spokeConfig") or {}
    if setup.get("role") != "spoke" or not spoke.get("enabled"):
        return "local"
    from spend_app.config import resolve_hub_url

    account = setup.get("account") or {}
    pairing = [
        resolve_hub_url() or spoke.get("hubUrl"),
        account.get("machineId"),
        account.get("connectedAt"),
        spoke.get("credentialGeneration"),
    ]
    return "hub-" + hashlib.sha256(json.dumps(pairing).encode()).hexdigest()


def iso_date(value, optional=False):
    if optional and value is None:
        return None
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value or not 1900 <= parsed.year <= 2200:
            raise ValueError()
        return parsed
    except (ValueError, TypeError):
        raise PlanError(
            "Use a real ISO date (YYYY-MM-DD), between 1900 and 2200"
        ) from None


def validate_term(values):
    if not isinstance(values, dict) or set(values) != FIELDS:
        raise PlanError("Unknown or missing plan fields")
    name = values["name"]
    if (
        not isinstance(name, str)
        or not 1 <= len(name.strip()) <= 80
        or any(ord(c) < 32 for c in name)
    ):
        raise PlanError("Plan name must contain 1–80 printable characters")
    if values["cadence"] not in CADENCES:
        raise PlanError("unsupported subscription cadence")
    tool_key = canonical_tool_key(values["tool_key"])
    if tool_key not in TOOLS:
        raise PlanError("Unsupported tool association")
    raw = values["amount_usd"]
    try:
        if isinstance(raw, bool) or not isinstance(raw, (str, int, float, Decimal)):
            raise InvalidOperation()
        amount = Decimal(str(raw))
        if (
            not amount.is_finite()
            or not 0 <= amount <= 1000000
            or amount != amount.quantize(Decimal(".01"))
        ):
            raise InvalidOperation()
    except (InvalidOperation, ValueError):
        raise PlanError(
            "USD amount must be finite, between 0 and 1000000, with at most two decimal places"
        ) from None
    start, end = iso_date(values["start_date"]), iso_date(values["end_date"], True)
    if end and end < start:
        raise PlanError("Last active date cannot precede the start date")
    return {
        **values,
        "name": name.strip(),
        "tool_key": tool_key,
        "amount_usd": float(amount),
    }


def create_plan(connection, values):
    term = validate_term(values)
    plan_id = connection.execute(
        "INSERT INTO subscription_plans(end_date) VALUES(?)", (term["end_date"],)
    ).lastrowid
    connection.execute(
        "INSERT INTO subscriptions(plan_id,name,tool_key,amount_usd,cadence,start_date,end_date) VALUES(?,?,?,?,?,?,?)",
        (plan_id, *(term[key] for key in TERM_FIELDS)),
    )
    return plan_id


def plan_has_ended(last_active_day: str | None, today: date) -> bool:
    """Current plan lists close on the last active day, which still accrues cost."""
    return bool(last_active_day and last_active_day <= today.isoformat())


def _exclusions(connection):
    # Like transfer links, this table is created only by an explicit write.
    if not connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='subscription_exclusions'"
    ).fetchone():
        return {}
    return {
        row[0]: (row[1], row[2], row[3])
        for row in connection.execute(
            "SELECT plan_id,first_day,last_day,saved_end FROM subscription_exclusions"
        )
    }


def exclusion_cutoff(first_day):
    """An empty effective interval, including on versions without exclusions."""
    return (iso_date(first_day) - timedelta(days=1)).isoformat()


def set_excluded(connection, plan_id, excluded, *, from_history=False):
    """Preserve the dated terms, original end and range of any derived daily rows."""
    if excluded:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS subscription_exclusions ("
            "plan_id INTEGER PRIMARY KEY REFERENCES subscription_plans(id) ON DELETE CASCADE,"
            "first_day TEXT, last_day TEXT, saved_end TEXT)"
        )
        # Older readers already intersect each term with the plan's inclusive
        # end. Keep the real end alongside the exclusion so a rollback or an
        # older computer cannot count the fee again. Never edit the terms.
        first, end = connection.execute(
            "SELECT MIN(s.start_date),p.end_date FROM subscription_plans p "
            "JOIN subscriptions s ON s.plan_id=p.id WHERE p.id=? GROUP BY p.id",
            (plan_id,),
        ).fetchone()
        cutoff = exclusion_cutoff(first)
        connection.execute(
            "INSERT OR IGNORE INTO subscription_exclusions SELECT ?,MIN(date),MAX(date),? "
            "FROM subscription_daily_costs WHERE subscription_id IN "
            "(SELECT id FROM subscriptions WHERE plan_id=?)",
            (plan_id, end, plan_id),
        )
        if from_history:
            connection.execute(
                "UPDATE subscription_exclusions SET saved_end=? WHERE plan_id=?",
                (end, plan_id),
            )
        connection.execute(
            "UPDATE subscription_plans SET end_date=? WHERE id=?", (cutoff, plan_id)
        )
        connection.execute(
            "DELETE FROM subscription_daily_costs WHERE subscription_id IN "
            "(SELECT id FROM subscriptions WHERE plan_id=?)",
            (plan_id,),
        )
    else:
        bounds = _exclusions(connection).get(plan_id)
        if bounds is None:
            return
        if not from_history:
            connection.execute(
                "UPDATE subscription_plans SET end_date=? WHERE id=?",
                (bounds[2], plan_id),
            )
        connection.execute(
            "DELETE FROM subscription_exclusions WHERE plan_id=?", (plan_id,)
        )
        if bounds[0]:
            from spend_app.subscriptions import materialize_subscription_days

            materialize_subscription_days(
                connection,
                start=iso_date(bounds[0]),
                end=iso_date(bounds[1]),
                plan_id=plan_id,
            )


def list_plans(connection, today, *, review=True):
    plans = []
    excluded = _exclusions(connection)
    imported = set()
    if (
        review
        and connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='subscription_transfer_links'"
        ).fetchone()
    ):
        imported = {
            row[0]
            for row in connection.execute(
                "SELECT plan_id FROM subscription_transfer_links WHERE origin != "
                "(SELECT value FROM app_meta WHERE key='subscription_store.v1')"
            )
        }
    for plan in connection.execute(
        "SELECT id,version,end_date FROM subscription_plans ORDER BY id"
    ):
        if plan["id"] in excluded:
            plan = {**dict(plan), "end_date": excluded[plan["id"]][2]}
        terms = [
            dict(row)
            for row in connection.execute(
                "SELECT * FROM subscriptions WHERE plan_id=? ORDER BY start_date",
                (plan["id"],),
            )
        ]
        if not terms:
            continue
        for term in terms:
            term["amount_usd"] = str(Decimal(str(term["amount_usd"])))
            term["usage_key"] = plan_usage_key(term)
            hint = named_tool(term["name"])
            if hint and hint != term["usage_key"]:
                term["suggested_key"] = hint
            effective_end = (
                min(v for v in (term["end_date"], plan["end_date"]) if v)
                if term["end_date"] or plan["end_date"]
                else None
            )
            term["status"] = (
                "excluded"
                if plan["id"] in excluded
                else "ended"
                if plan_has_ended(plan["end_date"], today)
                or (
                    effective_end
                    and (
                        effective_end < today.isoformat()
                        or effective_end < term["start_date"]
                    )
                )
                else "scheduled"
                if term["start_date"] > today.isoformat()
                else "active"
            )
            term["monthly_equivalent"] = str(
                monthly_equivalent(Decimal(term["amount_usd"]), term["cadence"])
            )
        plans.append(
            {
                "id": plan["id"],
                "version": plan["version"],
                "excluded": plan["id"] in excluded,
                "imported": plan["id"] in imported,
                "end_date": plan["end_date"],
                "terms": terms,
            }
        )
    if review:
        duplicate_candidates(plans)
    return {
        "plans": plans,
        "maintenance": True,
        "tools": TOOLS,
        "cadences": CADENCES,
        "today": today.isoformat(),
        "semantics": "Calendar-based configured costs, not verified payments. Last active dates are inclusive. Ending a plan here does not cancel its provider subscription.",
    }


def _validate_overlap(terms):
    terms.sort(key=lambda t: t["start_date"])
    for term in terms:
        if term["end_date"] and term["end_date"] < term["start_date"]:
            raise PlanError("A term cannot end before it starts")
    for first, second in pairwise(terms):
        if first["end_date"] is None or first["end_date"] >= second["start_date"]:
            raise PlanError("Effective terms cannot overlap")


def effective_terms(connection, *, include_plan_end=False):
    """Keep the existing term shape for aggregation/materialization callers."""
    rows = []
    excluded = _exclusions(connection)
    for row in connection.execute(
        "SELECT s.*, p.end_date AS plan_end FROM subscriptions s LEFT JOIN subscription_plans p ON p.id=s.plan_id"
    ):
        item = dict(row)
        if item["plan_id"] in excluded:
            continue
        plan_end = item.pop("plan_end")
        ends = [v for v in (item["end_date"], plan_end) if v]
        item["end_date"] = min(ends) if ends else None
        if include_plan_end:
            item["plan_end"] = plan_end
        if not item["end_date"] or item["start_date"] <= item["end_date"]:
            rows.append(item)
    return rows


def _sum(terms, start, end, plan_end=None):
    from spend_app.subscriptions import daily_cost

    total = Decimal(0)
    for term in terms:
        day = max(start, iso_date(term["start_date"]))
        stop = min(end, iso_date(term["end_date"], True) or end, plan_end or end)
        while day <= stop:
            total += daily_cost(term["amount_usd"], term["cadence"], day)
            day += timedelta(days=1)
    return total


def _bulk_change(connection, body, today):
    """Validate the whole selection before changing any row in the caller's transaction."""
    change, targets = body.get("change"), body.get("targets")
    if (
        change not in ("end", "exclude", "restore")
        or not isinstance(targets, list)
        or not 1 <= len(targets) <= 100
    ):
        raise PlanError("Choose an action and 1–100 plans")
    ending = iso_date(body.get("end_date")) if change == "end" else None
    if ending is None and "end_date" in body:
        raise PlanError("Only ending a plan takes a last active day")

    ledger = {p["id"]: p for p in list_plans(connection, today, review=False)["plans"]}
    chosen = {}
    before = after = Decimal(0)
    first = today
    through = max(today, ending or today)
    for target in targets:
        if (
            not isinstance(target, dict)
            or set(target) != {"plan_id", "expected_version"}
            or any(type(v) is not int for v in target.values())
        ):
            raise PlanError("Each selected plan needs an id and version")
        pid = target["plan_id"]
        if pid in chosen:
            raise PlanError("Select each plan only once")
        plan = ledger.get(pid)
        if not plan or plan["version"] != target["expected_version"]:
            raise PlanConflict("These plans changed. Reload plans before saving.")
        if plan["excluded"] != (change == "restore"):
            raise PlanError(
                "Only excluded plans can be restored. Restore them before editing."
            )
        terms = plan["terms"]
        start = iso_date(terms[0]["start_date"])
        old_end = iso_date(plan["end_date"], True)
        if ending and (ending < start or (old_end and ending > old_end)):
            raise PlanError("Use a date within every selected plan's active dates")
        first = min(first, start)
        if not plan["excluded"]:
            before += _sum(terms, start, through, old_end)
        if change != "exclude":
            after += _sum(terms, start, through, ending or old_end)
        chosen[pid] = plan

    impact = {
        "from": first.isoformat(),
        "through": through.isoformat(),
        "before_usd": str(before),
        "after_usd": str(after),
        "count": len(chosen),
    }
    token = hashlib.sha256(
        json.dumps(
            [change, targets, body.get("end_date"), impact], sort_keys=True
        ).encode()
    ).hexdigest()
    if body.get("preview"):
        return {**impact, "preview_token": token}
    if not body.get("confirmed") or body.get("preview_token") != token:
        raise PlanError("Preview and confirm the selected plans first")

    changed = []
    for pid, plan in chosen.items():
        if ending:
            connection.execute(
                "UPDATE subscription_plans SET end_date=? WHERE id=?",
                (ending.isoformat(), pid),
            )
            connection.execute(
                "DELETE FROM subscription_daily_costs WHERE date>? AND subscription_id IN "
                "(SELECT id FROM subscriptions WHERE plan_id=?)",
                (ending.isoformat(), pid),
            )
        else:
            set_excluded(connection, pid, change == "exclude")
        connection.execute(
            "UPDATE subscription_plans SET version=version+1 WHERE id=?", (pid,)
        )
        changed.append({"id": pid, "version": plan["version"] + 1})
    return {"changed": changed}


def apply_mutation(connection, body, today):
    if not isinstance(body, dict):
        raise PlanError("Unknown request fields")
    op = body.get("operation")
    common = {"operation", "request_id"}
    operation_fields = {
        "add": {"values"},
        "schedule": {
            "plan_id",
            "expected_version",
            "term_id",
            "values",
            "effective_date",
        },
        "end": {"plan_id", "expected_version", "end_date"},
        "bulk": {
            "change",
            "targets",
            "end_date",
            "preview",
            "confirmed",
            "preview_token",
        },
        "correct": {
            "plan_id",
            "expected_version",
            "term_id",
            "values",
            "preview",
            "confirmed",
            "preview_token",
        },
    }
    if not isinstance(op, str) or op not in operation_fields:
        raise PlanError("Unsupported plan operation")
    if set(body) - common - operation_fields[op]:
        raise PlanError("Fields do not match the selected operation")
    request_id = body.get("request_id", "")
    if not isinstance(request_id, str) or not re.fullmatch(
        r"[A-Za-z0-9_-]{8,100}", request_id
    ):
        raise PlanError("A valid request_id is required")
    digest = hashlib.sha256(
        json.dumps(body, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()
    previous = connection.execute(
        "SELECT digest,response FROM subscription_mutations WHERE request_id=?",
        (request_id,),
    ).fetchone()
    if previous:
        if previous["digest"] != digest:
            raise PlanConflict(
                "This request_id was already used for a different change"
            )
        return json.loads(previous["response"])
    preview = body.get("preview", False)
    if type(preview) is not bool or type(body.get("confirmed", False)) is not bool:
        raise PlanError("Preview and confirmation must be boolean")
    if op == "bulk":
        result = _bulk_change(connection, body, today)
        if preview:
            return result
    elif op == "add":
        term = validate_term(body.get("values") or {})
        plan_id = create_plan(connection, term)
        result = {"id": plan_id, "version": 1}
    else:
        plan_id = body.get("plan_id")
        if type(plan_id) is not int or type(body.get("expected_version")) is not int:
            raise PlanError("Plan identity and expected version are required")
        plan = connection.execute(
            "SELECT version,end_date FROM subscription_plans WHERE id=?", (plan_id,)
        ).fetchone()
        if plan is None:
            raise PlanError("Plan does not exist")
        if plan_id in _exclusions(connection):
            raise PlanError("Restore an excluded plan before editing it")
        if plan[0] != body["expected_version"]:
            raise PlanConflict(
                "This plan changed since you opened it. Reload its history before saving."
            )
        old = [
            dict(row)
            for row in connection.execute(
                "SELECT * FROM subscriptions WHERE plan_id=? ORDER BY start_date",
                (plan_id,),
            )
        ]
        terms = [dict(row) for row in old]
        if op == "schedule":
            start = iso_date(body.get("effective_date"))
            if start < today:
                raise PlanError("Use historical correction for a date before today")
            if plan["end_date"] and start.isoformat() > plan["end_date"]:
                raise PlanError("Scheduled change is after the plan's last active date")
            current = next(
                (
                    t
                    for t in terms
                    if t["start_date"] <= start.isoformat()
                    and (not t["end_date"] or t["end_date"] >= start.isoformat())
                ),
                None,
            )
            if (
                current is None
                or current["start_date"] == start.isoformat()
                or (
                    "term_id" in body
                    and (
                        type(body["term_id"]) is not int
                        or current["id"] != body["term_id"]
                    )
                )
            ):
                raise PlanError(
                    "A term already starts on this date, or the plan is inactive; use correction"
                )
            values = body.get("values") or {}
            if not isinstance(values, dict) or set(values) not in (
                {"amount_usd", "cadence"},
                {"name", "amount_usd", "cadence"},
            ):
                raise PlanError(
                    "Provide an amount and cadence, with an optional new name"
                )
            new = validate_term(
                {
                    **{k: current[k] for k in FIELDS},
                    **values,
                    "start_date": start.isoformat(),
                }
            )
            current["end_date"] = (start - timedelta(days=1)).isoformat()
            terms.append({**new, "id": None, "plan_id": plan_id})
        elif op == "end":
            ending = iso_date(body.get("end_date"), True)
            if ending is not None and ending < iso_date(terms[0]["start_date"]):
                raise PlanError("Last active date cannot precede the first term")
            connection.execute(
                "UPDATE subscription_plans SET end_date=? WHERE id=?",
                (ending.isoformat() if ending else None, plan_id),
            )
            terms[-1]["end_date"] = None
        else:
            term = next((t for t in terms if t["id"] == body.get("term_id")), None)
            if term is None or type(body["term_id"]) is not int:
                raise PlanError("Term does not exist")
            stored_end = term["end_date"]
            term.update(validate_term(body.get("values") or {}))
        _validate_overlap(terms)
        if op == "correct":
            # The subscription end lives on the plan, and "End plan" leaves the
            # last term's own date empty. A correction moves that end only when
            # it changes the date stored on the last term: a form that showed
            # the empty date sends it back untouched, and the plan stays ended.
            last = terms[-1].get("id") == body.get("term_id")
            plan_end = (
                term["end_date"]
                if last and term["end_date"] != stored_end
                else plan["end_date"]
            )
            start = min(iso_date(t["start_date"]) for t in old + terms)
            latest = max(
                [today]
                + [iso_date(t["end_date"]) for t in old + terms if t["end_date"]]
            )
            old_end = iso_date(plan["end_date"], True)

            def impact_of(new_end, *outcome):
                end = latest
                if old_end and new_end and new_end <= old_end:
                    end = min(end, old_end)
                return {
                    "from": start.isoformat(),
                    "through": end.isoformat(),
                    "before_usd": str(_sum(old, start, end, old_end)),
                    "after_usd": str(_sum(terms, start, end, new_end)),
                    "note": "Preview covers these calendar dates only; open-ended future days are not included.",
                    "preview_token": hashlib.sha256(
                        json.dumps(
                            [plan_id, plan[0], terms, end.isoformat(), *outcome],
                            sort_keys=True,
                        ).encode()
                    ).hexdigest(),
                }

            impact = impact_of(iso_date(plan_end, True))
            if last and plan_end and term["end_date"] is None:
                # Emptying a date the form had filled in from the plan is this
                # same request, so reopening is a second preview with its own
                # token. Confirming with that token is what clears the end.
                impact["reopen"] = impact_of(None, "reopen")
            if preview:
                return impact
            token = body.get("preview_token")
            reopens = "reopen" in impact and token == impact["reopen"]["preview_token"]
            if not body.get("confirmed") or not (
                reopens or token == impact["preview_token"]
            ):
                raise PlanError(
                    "Preview and explicitly confirm the historical correction first"
                )
            if reopens:
                plan_end = None
        elif preview:
            raise PlanError("Preview is supported for historical correction only")
        for term in terms:
            if term["id"] is None:
                connection.execute(
                    "INSERT INTO subscriptions(plan_id,name,tool_key,amount_usd,cadence,start_date,end_date) VALUES(?,?,?,?,?,?,?)",
                    (plan_id, *(term[k] for k in TERM_FIELDS)),
                )
            else:
                connection.execute(
                    "UPDATE subscriptions SET name=?,tool_key=?,amount_usd=?,cadence=?,start_date=?,end_date=? WHERE id=?",
                    (*(term[k] for k in TERM_FIELDS), term["id"]),
                )
        if op == "correct" and last:
            # Clearing a date the last term had, or confirming the reopen
            # preview, makes the plan active again.
            connection.execute(
                "UPDATE subscription_plans SET end_date=? WHERE id=?",
                (plan_end, plan_id),
            )
        connection.execute(
            "UPDATE subscription_plans SET version=version+1 WHERE id=?", (plan_id,)
        )
        result = {"id": plan_id, "version": plan[0] + 1}
        # Reconcile every previously materialized date for this logical plan,
        # including deleting obsolete daily rows after an end-date correction.
        bounds = connection.execute(
            "SELECT MIN(date),MAX(date) FROM subscription_daily_costs WHERE subscription_id IN (SELECT id FROM subscriptions WHERE plan_id=?)",
            (plan_id,),
        ).fetchone()
        if bounds[0]:
            from spend_app.subscriptions import materialize_subscription_days

            covered_until = iso_date(bounds[1])
            if op == "end":
                extends = ending is None or ending > covered_until
            elif op == "correct" and last:
                revised = iso_date(plan_end, True)
                extends = revised is None or revised > covered_until
            else:
                extends = False
            if extends and covered_until < today:
                covered_until = today
            covered_from = iso_date(bounds[0])
            if op == "correct" and terms[0]["start_date"] < old[0]["start_date"]:
                covered_from = min(covered_from, iso_date(terms[0]["start_date"]))
            materialize_subscription_days(
                connection, start=covered_from, end=covered_until, plan_id=plan_id
            )
    connection.execute(
        "INSERT INTO subscription_mutations VALUES(?,?,?)",
        (request_id, digest, json.dumps(result)),
    )
    return result
