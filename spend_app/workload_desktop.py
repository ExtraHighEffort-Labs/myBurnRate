"""Desktop-only presets and validation. A hub receives report filters, never a user's plans."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.parse import urlencode

from spend_app.timeutil import epoch_micros, parse_utc
from spend_app.workload_forecast import estimate, finish, training_samples
from spend_app.workload_history import KINDS, opaque
from spend_app.workload_live import observe, templates
from spend_app.workload_reports import from_query, query_options


def demo_workloads(client, query):
    from spend_app.config import ROOT
    from spend_app.demo import seed
    from spend_app.pricing import PricingEngine

    if not hasattr(client, "_workload_demo"):
        temp = TemporaryDirectory(prefix="br-demo-")
        settings = SimpleNamespace(
            database_path=Path(temp.name) / "demo.db", timezone="UTC"
        )
        now = datetime.now(UTC)
        seed(settings.database_path, now=now)
        client._workload_demo = (
            temp,
            settings,
            PricingEngine.load(ROOT / "pricing"),
            now,
        )
    _, settings, pricing, now = client._workload_demo
    return {**from_query(settings, pricing, now, query_options(query)), "demo": True}


def _book_key(auth):
    return "workloads.v1." + opaque(
        *(
            str(getattr(auth, key, "") or "")
            for key in ("role", "hub", "account", "machine")
        )
    )


def _classify(report, query, book):
    """Overlay local corrections without changing a cached report or sending labels to a hub."""
    action = query.get("action")
    labels = book.get("labels", {})
    groups = report["groups"].copy()
    if action == "classify":
        sid, kind = query.get("sessionKey"), query.get("kind")
        if (
            not isinstance(sid, str)
            or not re.fullmatch("[a-f0-9]{20}", sid)
            or kind not in ("", "unknown", *KINDS)
            or not any(
                row.get("sessionKey") == sid
                for k in ("agent", "children")
                for row in groups[k]
            )
        ):
            raise ValueError("Reopen the session and choose a workload type.")
        if kind:
            labels[sid] = kind
        else:
            labels.pop(sid, None)
        book["labels"] = labels
    elif action == "clearLabels":
        labels = book["labels"] = {}
    elif action:
        raise ValueError("Unknown efficiency action.")

    # Each user-labeled session votes once. Do not feed suggestions back into the vote or forecast.
    votes = defaultdict(Counter)
    distinct = {
        r.get("sessionKey"): r for k in ("agent", "children") for r in groups[k]
    }
    for sid, row in distinct.items():
        if row.get("cohort") and labels.get(sid) in KINDS:
            votes[row["cohort"]][labels[sid]] += 1

    def overlay(row):
        override = labels.get(row.get("sessionKey"), "")
        reported = row.get("reportedKind", "")
        suggestion = None
        counts = votes.get(row.get("cohort"))
        if not override and not reported and counts:
            kind, count = counts.most_common(1)[0]
            if kind != "swarm" and count >= 4 and count >= counts.total() * 0.8:
                suggestion = {"kind": kind, "count": count, "total": counts.total()}
        return {
            **row,
            "suggestedKind": suggestion,
            "kind": "" if override == "unknown" else override or reported,
            "kindSource": "user" if override else "reported" if reported else "",
        }

    for key in ("agent", "children"):
        groups[key] = [overlay(row) for row in groups[key]]
    return {**report, "groups": groups, "localLabels": len(labels)}


def _planner(report, query, book, checkpoints=()):
    action = query.get("action", "estimate")
    pending = book.get("pending")
    if action == "monitor":
        return {
            k: report[k]
            for k in ("section", "machine", "timezone", "generatedAt", "scope")
        } | {
            "tracking": pending["start"] if pending else None,
            "live": observe(pending, report) if pending else None,
        }
    choices = report["choices"]
    config = query.get("config")
    if config is None and choices:
        config = {
            "provider": choices[0]["provider"],
            "model": choices[0]["model"],
            "kind": "implementation",
            "effort": "any",
            "agents": 1,
            "minutes": 60,
        }
    if action == "finish":
        if not pending or report["scope"] != "all-computers":
            raise ValueError("Reconnect before comparing a run.")
        result = finish(pending, report)
        if result.get("tokens", {}).get("inside") is not None:
            total = result["tokens"]["tokens"]
            result["updates"] = [
                {
                    "minute": minute,
                    "forecast": band,
                    "errorPct": abs(band[1] - total) * 100 / total,
                    "inside": band[0] <= total <= band[2],
                }
                for minute, band in checkpoints
                if minute < result["elapsed"]
            ]
        book["completed"] = [result, *book["completed"]][:60]
        book.pop("pending")
    elif action == "discard":
        book.pop("pending", None)
    elif action == "clear":
        book["completed"] = []
    elif action == "remove":
        book["presets"].pop(query.get("name"), None)
    elif action not in ("estimate", "save", "start"):
        raise ValueError("Unknown planner action.")
    forecast = (
        estimate(report, config, book["completed"], labels=book.get("labels"))
        if config and choices
        else None
    )
    if action == "save":
        name = query.get("name", "").strip()
        if not re.fullmatch(r"[\w -]{1,32}", name):
            raise ValueError(
                "Use up to 32 letters, numbers, spaces, hyphens or underscores."
            )
        if not forecast:
            raise ValueError("Choose a model with recorded usage.")
        if len(book["presets"]) >= 24 and name not in book["presets"]:
            raise ValueError("Remove a preset before adding another.")
        book["presets"][name] = forecast["config"]
    if action == "start":
        if pending:
            raise ValueError("Finish or discard the current run first.")
        if (
            not forecast
            or report["scope"] != "all-computers"
            or not (
                forecast["range"]
                or any(w["fresh"] and w["left"] > 0 for w in forecast["windows"])
            )
        ):
            raise ValueError(
                "Tracking requires a token estimate or a fresh allowance reading."
            )
        plan = forecast["config"]
        item = next(
            c
            for c in choices
            if c["provider"] == plan["provider"] and c["model"] == plan["model"]
        )
        samples, _, _ = training_samples(item, plan, book.get("labels", {}))
        book["pending"] = {
            "version": 2,
            "paths": templates(
                samples, parse_utc(report["generatedAt"]).timestamp(), plan["minutes"]
            )
            if forecast["basis"]["context"] != "continuing"
            else [],
            "effectiveAgents": forecast["basis"]["agentHours"] * 60 / plan["minutes"],
            "config": forecast["config"],
            "start": report["generatedAt"],
            "range": forecast["range"],
            "basis": forecast["basis"]["basis"],
            "context": forecast["basis"]["context"],
            "windows": [
                {
                    k: w[k]
                    for k in (
                        "provider",
                        "limit",
                        "reset",
                        "at",
                        "left",
                        "fresh",
                        "range",
                        "series",
                        "tuned",
                        "risk",
                        "mix",
                    )
                }
                for w in forecast["windows"]
                if w["fresh"]
            ],
        }
    pending = book.get("pending")
    return {
        **report,
        "choices": [
            {k: row[k] for k in ("provider", "model", "name", "modelName")}
            for row in choices
        ],
        "forecast": forecast,
        "presets": book["presets"],
        "pending": {k: v for k, v in pending.items() if k != "paths"}
        if pending
        else None,
        "live": observe(pending, report) if pending and action != "start" else None,
        "completed": book["completed"][:8],
        "totalCompleted": len(book["completed"]),
    }


def desktop_report(bridge, query):
    if not isinstance(query, dict):
        raise TypeError("Invalid options.")
    options = query_options(query)
    auth = bridge._quota_session_scope()
    # The client cannot choose a tracking boundary. Send only the time filter
    # from this connection's book, never the user's configuration or labels.
    options.pop("since", None)
    options.pop("monitor", None)
    monitoring = options["section"] == "planner" and query.get("action") == "monitor"
    if options["section"] == "planner":
        saved = (
            bridge._prefs.read().get(_book_key(auth), {})
            if auth and not bridge._demo
            else {}
        )
        pending = saved.get("pending")
        if monitoring and not pending:
            _, scope = bridge._read_for_account(lambda _: None)
            return {
                "ok": True,
                "report": {"section": "planner", "machine": "all", "tracking": None},
                **scope,
            }
        if pending and query.get("action") != "discard":
            options["since"] = epoch_micros(parse_utc(pending["start"]))
            options["monitor"] = int(monitoring)
    path = "/api/spend/workloads?" + urlencode(options)
    with bridge._bounded_read_lock:
        report, scope = bridge._read_for_account(lambda client: client.request(path))
    if (
        not isinstance(report, dict)
        or report.get("section") != options["section"]
        or report.get("machine") != options["machine"]
        or report.get("scope") == "unavailable"
        or report.get("hubCached")
    ):
        return {"ok": False, "error": "History is unavailable for this selection."}
    if report["section"] in ("planner", "efficiency"):
        if not auth or auth != bridge._quota_session_scope():
            return {"ok": False, "error": "Connection changed. Reopen the report."}
        key = _book_key(auth)
        write = query.get("action", "estimate") not in ("estimate", "monitor")
        if write and (bridge._demo or query.get("viewEpoch") != scope.get("viewEpoch")):
            return {
                "ok": False,
                "error": "Saving requires a current account outside demo mode.",
            }
        book = (
            bridge._prefs.read().get(key, {"presets": {}, "completed": []})
            if not bridge._demo
            else {"presets": {}, "completed": []}
        )
        try:
            if report["section"] == "planner":
                # Never write during a poll. Freeze at most three estimates
                # in memory and commit only with a confirmed isolated run.
                owner = (
                    key,
                    scope.get("viewEpoch"),
                    (book.get("pending") or {}).get("start"),
                )
                prior, trail = getattr(bridge, "_workload_checkpoints", (None, {}))
                if prior != owner:
                    trail = {}
                report = _planner(report, query, book, trail.values())
                live = report.get("live")
                if live and live.get("projected") and 5 <= live["elapsed"] < 20:
                    trail.setdefault(
                        int(live["elapsed"] // 5), (live["elapsed"], live["projected"])
                    )
                bridge._workload_checkpoints = owner, trail
            else:
                report = _classify(report, query, book)
        except ValueError as error:
            return {"ok": False, "error": str(error)}
        if write and (
            auth != bridge._quota_session_scope()
            or not bridge._prefs.update({key: book})
        ):
            return {"ok": False, "error": "Could not save this change locally."}
    report.pop("activity", None)
    return {"ok": True, "report": report, **scope}
