"""Desktop-only presets and validation. A hub receives report filters, never a user's plans."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.parse import urlencode

from spend_app.workload_forecast import estimate, finish
from spend_app.workload_history import KINDS, opaque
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


def _planner(report, query, book):
    action = query.get("action", "estimate")
    choices = report["choices"]
    pending = book.get("pending")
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
            or not any(w["fresh"] and w["left"] > 0 for w in forecast["windows"])
        ):
            raise ValueError("A fresh allowance reading is required to track a run.")
        book["pending"] = {
            "config": forecast["config"],
            "start": report["generatedAt"],
            "windows": [
                {
                    k: w[k]
                    for k in (
                        "limit",
                        "reset",
                        "at",
                        "left",
                        "fresh",
                        "range",
                        "series",
                        "tuned",
                    )
                }
                for w in forecast["windows"]
                if w["fresh"]
            ],
        }
    return {
        **report,
        "choices": [
            {k: row[k] for k in ("provider", "model", "name", "modelName")}
            for row in choices
        ],
        "forecast": forecast,
        "presets": book["presets"],
        "pending": book.get("pending"),
        "completed": book["completed"][:8],
        "totalCompleted": len(book["completed"]),
    }


def desktop_report(bridge, query):
    if not isinstance(query, dict):
        raise TypeError("Invalid options.")
    options = query_options(query)
    auth = bridge._quota_session_scope()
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
        write = query.get("action", "estimate") != "estimate"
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
            transform = _planner if report["section"] == "planner" else _classify
            report = transform(report, query, book)
        except ValueError as error:
            return {"ok": False, "error": str(error)}
        if write and (
            auth != bridge._quota_session_scope()
            or not bridge._prefs.update({key: book})
        ):
            return {"ok": False, "error": "Could not save this change locally."}
    return {"ok": True, "report": report, **scope}
