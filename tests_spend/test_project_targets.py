"""Monthly usage targets: one notification per level, and no assurance while anything may be missing."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from spend_app import notify, project_targets
from spend_app.api import create_app
from spend_app.db import connect, initialize
from spend_app.native_desktop import DemoClient, DesktopError
from spend_app.project_targets import (
    load_targets,
    month_bounds,
    save_target,
    standing,
    targets_report,
)
from spend_app.spend_runs import runs_report
from spend_app.timeutil import iso_utc
from spend_app.wealthfront_window import DesktopBridge
from tests_spend.local_client_fixture import local_client
from tests_spend.test_api import make_settings
from tests_spend.test_page_math import plain, run_page
from tests_spend.test_spend_runs import NOW, PRICING, record, unpriced

SETUP = {"X-BURNRATE-Request": "1"}
HEALTHY = {"issues": [], "sync": None}
START, END = month_bounds(NOW, "America/New_York")


@pytest.fixture
def settings(tmp_path, monkeypatch):
    made = make_settings(tmp_path / "targets.db")
    initialize(made.database_path)
    project_targets._checked.clear()
    monkeypatch.setattr("spend_app.freshness.report", lambda *_a, **_k: dict(HEALTHY))
    monkeypatch.setattr("spend_app.usage_evidence.evaluate_all", lambda *_a, **_k: [])
    monkeypatch.setattr(notify, "_cards", lambda *_a: [])
    return made


def add(settings, *rows):
    with connect(settings.database_path) as connection:
        for number, (raw_id, hours, extra) in enumerate(rows):
            record(connection, raw_id, hours, **{"session": f"s{number}", "project": "northwind", **extra})


def used(settings, project="northwind") -> float:
    return runs_report(settings, PRICING, now=NOW, period="month", project=project)["total"]["valueUsd"]


def one(settings, now=NOW) -> dict:
    [target] = targets_report(settings, PRICING, now=now)["targets"]
    return target


# ---- saving ----

def test_a_target_is_saved_changed_and_removed(settings):
    assert save_target(settings.database_path, "northwind", 100) == [
        {"project": "northwind", "usd": 100.0, "levels": [80, 100]}]
    save_target(settings.database_path, "a|b", 5.005, [50])
    saved = save_target(settings.database_path, "northwind", 40, [100])
    assert saved == [{"project": "a|b", "usd": 5.0, "levels": [50, 100]}, {"project": "northwind", "usd": 40.0, "levels": [100]}]
    assert [row["project"] for row in save_target(settings.database_path, "northwind", None)] == ["a|b"]


@pytest.mark.parametrize("project, usd, levels", [
    ("", 5, None), (None, 5, None), ("x" * 257, 5, None), ("northwind", 0, None), ("northwind", -1, None),
    ("northwind", True, None), ("northwind", "5", None), ("northwind", float("nan"), None), ("northwind", float("inf"), None),
    ("northwind", 10**400, None), ("northwind", 5, [0]), ("northwind", 5, [101]), ("northwind", 5, [80.5]), ("northwind", 5, "80"),
])
def test_an_unusable_target_is_refused(settings, project, usd, levels):
    with pytest.raises(ValueError):
        save_target(settings.database_path, project, usd, levels)
    with connect(settings.database_path) as connection:
        assert load_targets(connection) == {}


def test_the_number_of_targets_is_bounded_and_damaged_ones_are_skipped(settings):
    for number in range(project_targets.MAX_TARGETS):
        save_target(settings.database_path, f"p{number}", 1)
    with pytest.raises(ValueError):
        save_target(settings.database_path, "one more", 1)
    assert len(save_target(settings.database_path, "p0", 2)) == project_targets.MAX_TARGETS
    with connect(settings.database_path) as connection:
        for text in ("no json", "[]", json.dumps({"targets": {"a": {"usd": "x", "levels": [100]}, "b": 3}})):
            connection.execute("UPDATE app_meta SET value=? WHERE key=?", (text, project_targets.STATE_KEY))
            assert load_targets(connection) == {}


# ---- the month ----

def test_a_month_follows_the_local_calendar():
    # March loses an hour in New York, and December ends in January.
    start, end = month_bounds(datetime(2026, 3, 20, tzinfo=UTC), "America/New_York")
    assert (iso_utc(start), iso_utc(end)) == ("2026-03-01T05:00:00Z", "2026-04-01T04:00:00Z")
    start, end = month_bounds(datetime(2027, 1, 1, 3, tzinfo=UTC), "America/New_York")
    assert (iso_utc(start), iso_utc(end)) == ("2026-12-01T05:00:00Z", "2027-01-01T05:00:00Z")


def test_a_target_counts_this_month_only(settings):
    add(settings, ("1", 3, {}), ("november", 24 * 8, {}))
    save_target(settings.database_path, "northwind", 1000)
    target = one(settings)
    assert target["usedUsd"] == pytest.approx(used(settings)) and target["usedUsd"] > 0
    share = (NOW - START) / (END - START)
    assert target["projectedUsd"] == pytest.approx(target["usedUsd"] / share)
    assert (target["state"], target["gaps"], target["crossed"]) == ("within", [], None)


def at(usd, spent, gaps=(), *, now=NOW, complete=True):
    row = {"tokens": 10, "valueUsd": spent, "complete": complete}
    return standing({"usd": usd, "levels": [80, 100]}, row, list(gaps), now=now, start=START, end=END)


def test_a_target_can_be_passed_or_heading_over_or_within():
    assert at(100, 100)["state"] == "passed" and at(100, 100)["crossed"] == 100
    assert at(100, 60)["state"] == "heading_over" and at(100, 60)["crossed"] is None
    assert at(100, 85)["crossed"] == 80
    assert at(100, 5)["state"] == "within"
    # What is recorded can only be too low, so these stay true while something is missing.
    assert at(100, 100, ["sync"])["state"] == "passed" and at(100, 60, ["sync"])["state"] == "heading_over"
    # 99.97% is not a passed target, and is not shown as one.
    assert at(100, 99.97)["pct"] == 99.9 and at(100, 99.97)["crossed"] == 80


def test_there_is_no_estimate_in_the_first_days():
    young = at(100, 60, now=START + timedelta(days=2, hours=23))
    assert (young["projectedUsd"], young["state"], young["gaps"]) == (None, "unknown", ["early"])
    assert at(100, 100, now=START + timedelta(hours=1))["state"] == "passed"
    assert at(100, 60, now=START + timedelta(days=3))["projectedUsd"] == pytest.approx(60 * 744 / 72)


def test_no_usage_is_zero_and_unpriced_usage_is_unknown(settings):
    save_target(settings.database_path, "northwind", 10)
    assert (one(settings)["usedUsd"], one(settings)["state"]) == (0.0, "within")
    with connect(settings.database_path) as connection:
        unpriced(connection, "u", 2, session="u", project="northwind")
    target = one(settings)
    assert (target["usedUsd"], target["pct"], target["projectedUsd"]) == (None, None, None)
    assert (target["state"], target["gaps"]) == ("unknown", ["unpriced"])


# ---- incomplete data never reads as within ----

@pytest.mark.parametrize("gap", ["unpriced", "unassigned", "organization", "traycer", "collection", "stalled", "lost", "computers"])
def test_a_gap_on_this_computer_is_never_within(settings, monkeypatch, gap):
    add(settings, ("1", 3, {}))
    save_target(settings.database_path, "northwind", 1000)
    assert one(settings)["state"] == "within"
    with connect(settings.database_path) as connection:
        if gap == "unpriced":
            unpriced(connection, "u", 2, session="u", project="northwind")
        elif gap == "unassigned":
            record(connection, "2", 2, session=None, project=None)
        elif gap == "organization":
            record(connection, "org", 2, session=None, project="proj_1", source="openai_admin")
        elif gap == "lost":
            connection.execute("INSERT INTO ingest_runs(source, started_at, status, error) VALUES('codex_local', ?, 'partial', ?)",
                               (iso_utc(NOW), "Unpriced models: x; codex_file_unavailable"))
            gap = "collection"
        elif gap == "traycer":
            record(connection, "2", 2, project="chat 7", source="traycer_local")
    if gap == "collection":
        monkeypatch.setattr("spend_app.freshness.report", lambda *_a, **_k: {**HEALTHY, "issues": [{"kind": "source", "key": "codex_local"}]})
    elif gap == "stalled":
        monkeypatch.setattr("spend_app.usage_evidence.evaluate_all", lambda *_a, **_k: [{"state": "stalled"}])
        gap = "collection"
    elif gap == "computers":
        monkeypatch.setattr("spend_app.sync.list_machines", lambda *_a, **_k: [{"id": "local", "online": True}, {"id": "laptop", "online": False}])
    target = one(settings)
    assert (target["state"], target["gaps"]) == ("unknown", [gap])


class Hub:
    """The answers of a sync server, each of them changeable."""

    def __init__(self, monkeypatch, settings):
        self.asked = []
        self.project = {"project": "northwind", "tokens": 10, "valueUsd": 5.0, "complete": True}
        self.report = {"scope": "all-computers", "from": iso_utc(START), "generatedAt": iso_utc(NOW), "projects": [self.project],
                       "otherProjects": None, "organizationUsage": False, "total": {"tokens": 0, "valueUsd": None, "complete": True}}
        self.machines = [{"id": "pc", "online": False}, {"id": "laptop", "online": True}]
        monkeypatch.setattr("spend_app.sync.fetch_from_configured_hub", self.fetch)
        monkeypatch.setattr(project_targets, "_setup", lambda _settings: {
            "role": "spoke", "spokeConfig": {"enabled": True}, "account": {"machineId": "pc"}})
        monkeypatch.setattr("spend_app.freshness.report", lambda *_a, **_k: {"issues": [], "sync": self.sync})
        self.sync = {"failing": False}

    def fetch(self, _settings, path, params=None, **_options):
        self.asked.append((path, params))
        if path == "/api/machines":
            return None if self.machines is None else {"machines": self.machines}
        return self.report


def test_a_connected_computer_counts_every_computer_through_its_server(settings, monkeypatch):
    save_target(settings.database_path, "northwind", 1000)
    hub = Hub(monkeypatch, settings)
    target = one(settings)
    assert (target["usedUsd"], target["state"], target["gaps"]) == (5.0, "within", [])
    # This computer's month, whatever the server's timezone.
    assert hub.asked[0] == ("/api/spend/runs", {"period": "all", "start": "2026-12-01T05:00:00Z", "machine": "all", "limit": 1})


@pytest.mark.parametrize("change, gap", [
    ({"report": None}, "hub"),
    ({"report": {"runs": []}}, "hub"),
    ({"month": "2026-11-01T00:00:00Z"}, "hub"),
    ({"copy": {"scope": "local-fallback"}}, "hub"),
    ({"copy": {"hubCached": True}}, "old"),
    ({"copy": {"generatedAt": iso_utc(NOW - timedelta(minutes=20))}}, "old"),
    ({"copy": {"generatedAt": None}}, "old"),
    ({"copy": {"organizationUsage": True}}, "organization"),
    ({"copy": {"organizationUsage": None}}, "server"),
    ({"project": {"complete": False}}, "unpriced"),
    ({"project": {"complete": None}}, "unpriced"),
    ({"copy": {"projects": [{"project": None, "tokens": 4, "valueUsd": 1.0, "complete": True}]}}, "unassigned"),
    ({"copy": {"projects": [{"project": "0f8fad5b-d9cb-469f-a165-70867728950e", "tokens": 4, "valueUsd": 1.0, "complete": True}]}}, "traycer"),
    ({"sync": {"failing": True}}, "sync"),
    ({"sync": {"failing": False, "pendingEvents": 3}}, "sync"),
    ({"machines": None}, "computers"),
    ({"machines": [{"id": "laptop", "online": False}]}, "computers"),
    ({"machines": [{"id": "laptop"}]}, "computers"),
])
def test_a_gap_at_the_server_is_never_within(settings, monkeypatch, change, gap):
    save_target(settings.database_path, "northwind", 1000)
    hub = Hub(monkeypatch, settings)
    hub.project.update(change.get("project", {}))
    if "copy" in change:
        hub.report.update(change["copy"])
    if "month" in change:
        hub.report["from"] = change["month"]
    for name in ("report", "sync", "machines"):
        if name in change:
            setattr(hub, name, change[name])
    target = one(settings)
    assert target["state"] == "unknown" and gap in target["gaps"]


def test_without_its_server_a_computer_counts_only_itself(settings, monkeypatch):
    add(settings, ("1", 3, {}), ("m:laptop:2", 3, {"session": "m:laptop:x"}))
    save_target(settings.database_path, "northwind", 1000)
    both = one(settings)["usedUsd"]
    Hub(monkeypatch, settings).report = None
    target = one(settings)
    assert target["usedUsd"] == pytest.approx(both / 2)
    assert "hub" in target["gaps"]


def test_a_computer_that_waits_for_its_server_still_notifies_about_its_own_usage(settings, monkeypatch):
    add(settings, ("1", 3, {"tokens": (4_000_000, 0, 0, 1000)}))
    save_target(settings.database_path, "northwind", 1)
    Hub(monkeypatch, settings).report = None
    [(title, body)] = Watch(settings)()
    assert title == "northwind passed its monthly usage target" and body.startswith("At least $")


def test_a_project_outside_the_listed_ones_is_read_on_its_own(settings):
    add(settings, ("small", 3, {"tokens": (10, 0, 0, 1)}),
        *((f"big{n}", 3, {"project": f"p{n}", "tokens": (90_000 + n, 0, 0, 10)}) for n in range(45)))
    save_target(settings.database_path, "northwind", 1000)
    save_target(settings.database_path, "not used", 1000)
    small, unused = targets_report(settings, PRICING, now=NOW)["targets"]
    assert small["usedUsd"] == pytest.approx(used(settings)) and small["usedUsd"] > 0
    assert (unused["usedUsd"], unused["state"]) == (0.0, "within")


# ---- notifications ----

class Watch:
    def __init__(self, settings, start=NOW):
        self.settings, self.now, self.sent = settings, start, []

    def __call__(self, *, after=timedelta(minutes=6), pricing=PRICING):
        """The service's check, a while later. Returns what it sent."""
        self.now += after
        before = len(self.sent)
        notify.check(self.settings, now=self.now, pricing=pricing, send=lambda title, body, tag: self.sent.append((title, body)))
        return self.sent[before:]


@pytest.fixture
def spend(monkeypatch):
    """Makes the month's usage whatever a test says it is."""
    amount = {"northwind": 0.0}

    def read(_settings, _pricing, _now, projects, *, spoke, wait):
        assert wait is False
        return {"scope": "all-computers"}, {p: {"tokens": 10, "valueUsd": amount.get(p, 0.0), "complete": True} for p in projects}

    monkeypatch.setattr(project_targets, "_read_month", read)
    return amount


def test_passing_a_level_with_real_events_notifies_once(settings):
    work = ("1", 3, {"tokens": (4_000_000, 0, 0, 1000)})
    add(settings, work)
    spent = used(settings)
    target = round(spent / 0.85, 2)
    save_target(settings.database_path, "northwind", target)
    watch = Watch(settings)
    assert watch() == [("northwind passed 80% of its monthly usage target", f"${spent:,.2f} of ${target:,.2f} at API prices")]
    # The same events again, and nothing new, stay silent.
    add(settings, work)
    assert watch() == [] and watch(after=timedelta(days=2)) == []


def test_each_level_notifies_once_and_a_replay_or_a_dip_does_not(settings, spend):
    save_target(settings.database_path, "northwind", 100)
    watch = Watch(settings)
    assert watch() == []
    spend["northwind"] = 82.1
    assert watch() == [("northwind passed 80% of its monthly usage target", "$82.10 of $100.00 at API prices")]
    assert watch() == []
    spend["northwind"] = 60
    assert watch() == []
    spend["northwind"] = 90
    assert watch() == []
    spend["northwind"] = 1100
    assert watch() == [("northwind passed its monthly usage target", "$1,100.00 of $100.00 at API prices")]
    # A restart keeps only what the database holds.
    project_targets._checked.clear()
    assert watch() == []


def test_levels_passed_together_send_one_notification(settings, spend):
    save_target(settings.database_path, "northwind", 100)
    spend["northwind"] = 130
    watch = Watch(settings)
    assert [title for title, _body in watch()] == ["northwind passed its monthly usage target"]
    spend["northwind"] = 85
    assert watch() == []
    # A lower level chosen after the target was passed is no news either.
    spend["northwind"] = 130
    save_target(settings.database_path, "northwind", 100, [90])
    assert watch() == []
    spend["northwind"] = 95
    assert watch() == []


def test_a_new_month_and_a_changed_target_notify_again(settings, spend):
    save_target(settings.database_path, "northwind", 100)
    spend["northwind"] = 120
    watch = Watch(settings)
    assert len(watch()) == 1
    save_target(settings.database_path, "northwind", 110)
    assert len(watch(after=timedelta(seconds=30))) == 1  # a change is checked at once
    save_target(settings.database_path, "northwind", 100)
    assert watch() == []
    assert len(watch(after=timedelta(days=28))) == 1


def test_another_timezone_does_not_repeat_a_notification(settings, spend):
    save_target(settings.database_path, "northwind", 100)
    spend["northwind"] = 120
    watch = Watch(settings)
    assert len(watch()) == 1
    watch.settings = replace(settings, timezone="Asia/Tokyo")
    assert watch() == []


def test_quiet_hours_hold_a_target_until_they_end(settings, spend):
    save_target(settings.database_path, "northwind", 100)
    spend["northwind"] = 120
    watch = Watch(settings, datetime(2026, 12, 8, 4, 0, tzinfo=UTC))  # 23:00 in New York
    assert watch() == []
    assert len(watch(after=timedelta(hours=9))) == 1


def test_a_switched_off_target_stays_silent(settings, spend):
    save_target(settings.database_path, "northwind", 100)
    notify.save_kinds(settings.database_path, {"budget": False})
    spend["northwind"] = 120
    assert Watch(settings)() == []


def test_a_failed_read_leaves_the_other_notifications_working_and_names_no_project(settings, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    save_target(settings.database_path, "northwind", 100)
    monkeypatch.setattr("spend_app.freshness.report", lambda *_a, **_k: {"issues": [
        {"kind": "sync", "key": "hub", "state": "failed", "ageSeconds": 4000}]})

    def broken(*_a, **_k):
        raise RuntimeError("northwind is unreadable")

    monkeypatch.setattr(project_targets, "_read_month", broken)
    assert [title for title, _body in Watch(settings)()] == ["Sync is failing"]
    assert "RuntimeError" in caplog.text and "northwind" not in caplog.text


def test_the_log_names_no_project(settings, spend, caplog):
    caplog.set_level(logging.INFO)
    save_target(settings.database_path, "northwind", 100)
    spend["northwind"] = 85

    def refuse(title, _body, tag):
        raise OSError(title)

    watch = Watch(settings)
    assert len(watch()) == 1
    spend["northwind"] = 120
    watch.now += timedelta(minutes=6)
    assert len(notify.check(settings, now=watch.now, pricing=PRICING, send=refuse)) == 1
    assert "a usage target" in caplog.text and "OSError" in caplog.text and "northwind" not in caplog.text


def test_usage_is_read_only_for_a_target_and_every_few_minutes(settings, monkeypatch):
    reads = []

    def read(_settings, _pricing, now, projects, **_options):
        reads.append(now)
        return {"scope": "all-computers"}, {p: {"tokens": 0, "valueUsd": 0.0, "complete": True} for p in projects}

    monkeypatch.setattr(project_targets, "_read_month", read)
    watch = Watch(settings)
    watch()
    assert targets_report(settings, PRICING, now=NOW)["targets"] == [] and reads == []
    save_target(settings.database_path, "northwind", 100)
    for _minute in range(10):
        watch(after=timedelta(minutes=1))
    assert len(reads) == 2


def test_a_partial_amount_says_so_and_a_long_name_is_cut(settings, monkeypatch):
    save_target(settings.database_path, "n" * 200, 100)
    monkeypatch.setattr(project_targets, "_read_month", lambda _s, _p, _n, projects, **_o: (
        {"scope": "local-fallback"}, {p: {"tokens": 10, "valueUsd": 101.0, "complete": True} for p in projects}))
    [(title, body)] = Watch(settings)()
    assert title == "n" * 59 + "… passed its monthly usage target" and body == "At least $101.00 of $100.00 at API prices"


# ---- the routes and the window's bridge ----

def test_the_routes_save_and_report_targets(settings):
    app = create_app(settings=settings, enable_scheduler=False)
    with local_client(app, settings.database_path, base_url="http://127.0.0.1:17331") as client:
        path = "/api/setup/project-targets"
        assert client.post(path, json={"project": "northwind", "usd": 5}).status_code == 403
        for body in ({"project": "northwind"}, {"usd": 5}, {"project": "northwind", "usd": -5}, {"project": "northwind", "usd": "5"}):
            assert client.post(path, json=body, headers=SETUP).status_code == 422, body
        saved = client.post(path, json={"project": "northwind", "usd": 5, "levels": [70]}, headers=SETUP)
        assert saved.json() == {"targets": [{"project": "northwind", "usd": 5.0, "levels": [70, 100]}]}
        shown = client.get(path).json()
        assert shown["notifications"] == {"available": False, "on": True}  # tests are not the desktop service
        assert shown["targets"][0]["usedUsd"] == 0
        assert client.post(path, json={"project": "northwind", "usd": None}, headers=SETUP).json() == {"targets": []}


def test_notifications_are_not_promised_without_the_job_that_sends_them(settings, monkeypatch):
    monkeypatch.setattr(notify, "enabled", lambda: True)
    monkeypatch.setattr(notify, "toasts_supported", lambda: True)
    assert targets_report(settings, PRICING, now=NOW)["notifications"] == {"available": True, "on": True}
    monkeypatch.setenv("BURNRATE_USAGE_ONLY", "1")
    assert targets_report(settings, PRICING, now=NOW)["notifications"]["available"] is False


def test_the_sample_target_matches_the_sample_usage(tmp_path):
    bridge = DesktopBridge(DemoClient(), demo=True, preferences=tmp_path / "prefs.json")
    answer = bridge.get_project_targets()
    [target] = answer["targets"]
    shown = bridge.fetch_runs({"period": "month"})["report"]["projects"]
    assert answer["ok"] and target["usedUsd"] == next(row["valueUsd"] for row in shown if row["project"] == target["project"])
    assert (target["state"], target["gaps"]) == ("heading_over", ["unassigned"])
    assert bridge.set_project_target("northwind", 5)["ok"] is False


def test_the_bridge_refuses_an_answer_for_another_account(tmp_path, monkeypatch):
    bridge = DesktopBridge(DemoClient(), demo=True, preferences=tmp_path / "prefs.json")
    scopes = iter((("spoke", "https://hub.example.test", 1), ("spoke", "https://hub.example.test", 2)))
    monkeypatch.setattr(bridge, "_quota_session_scope", lambda: next(scopes))
    assert bridge.get_project_targets() == {"ok": False, "error": "Could not read the usage targets."}


def test_the_bridge_sends_what_was_chosen(tmp_path):
    asked = []

    class Client:
        def ensure_service(self):
            pass

        def request(self, path, body=None):
            asked.append((path, body))
            if body["usd"] == 0:
                raise DesktopError("Internal words", 422)
            return {"targets": []}

    bridge = DesktopBridge(Client(), preferences=tmp_path / "prefs.json")
    assert bridge.set_project_target("northwind", 5, [70, 100]) == {"ok": True, "targets": []}
    assert bridge.set_project_target("northwind", None)["ok"]
    assert bridge.set_project_target("northwind", 0)["error"] == "Could not save this target."
    assert [body for _path, body in asked[:2]] == [
        {"project": "northwind", "usd": 5, "levels": [70, 100]}, {"project": "northwind", "usd": None}]


# ---- the page ----

BRIDGE = ("get_project_targets", "set_project_target")
TARGET = {"project": "northwind", "usd": 100, "levels": [80, 100], "usedUsd": 12, "pct": 12, "crossed": None,
          "projectedUsd": 40, "state": "within", "gaps": []}


def block(tmp_path, target, **report):
    answer = {"ok": True, "targets": [target] if target else [], "notifications": {"available": True, "on": True}, **report}
    return plain(run_page(tmp_path, """
      targetBook.report = fixture; targetBook.at = Date.now();
      return targetBlock("northwind");""", fixture=answer, api=BRIDGE))


def test_the_card_gives_assurance_only_without_gaps(tmp_path):
    full = block(tmp_path, TARGET)
    assert "This month so far$12.00 of $100.0012% of target" in full and "about $40.00 by month end, within the target." in full
    # Even an answer that claims "within" is not believed next to a gap, or without its list of gaps.
    for gaps in (["sync"], ["something new"], None):
        text = block(tmp_path, {**TARGET, "gaps": gaps})
        assert "at least $40.00 by month end." in text and "within the target" not in text, gaps
        assert "At least $12.00 recorded." in block(tmp_path, {**TARGET, "gaps": gaps, "projectedUsd": None})
    assert "Some usage may be missing." in block(tmp_path, {**TARGET, "gaps": ["something new"]})


def test_the_card_tells_unknown_zero_and_passed_apart(tmp_path):
    unknown = block(tmp_path, {**TARGET, "usedUsd": None, "pct": None, "projectedUsd": None, "state": "unknown", "gaps": ["unpriced"]})
    assert "Unpriced" in unknown and "$0.00" not in unknown and "month end" not in unknown
    assert "$0.00" in block(tmp_path, {**TARGET, "usedUsd": 0, "pct": 0, "projectedUsd": 0})
    passed = {**TARGET, "usedUsd": 120, "pct": 120, "projectedUsd": 300, "state": "passed", "crossed": 100}
    assert "This project passed its target. At this pace, about $300.00 by month end." in block(tmp_path, passed)
    over = block(tmp_path, {**TARGET, "usedUsd": 85, "pct": 85, "projectedUsd": 300, "state": "heading_over", "crossed": 80})
    assert "about $200.00 over the target by month end." in over and "85% of target" in over and "Early warning at 80%, reached." in over
    early = block(tmp_path, {**TARGET, "projectedUsd": None, "state": "unknown", "gaps": ["early"]})
    assert "too early in the month" in early and "Expected by month end" not in early
    assert "$12.00 recorded so far." in early and "At least" not in early


def test_the_form_says_whether_it_can_notify_and_what_a_target_is(tmp_path):
    def form(target=None, **alerts):
        return plain(run_page(tmp_path, """
          let body = "";
          targetBook.report = fixture; showCard = view => { body = view.title + view.body; };
          openTargetForm("northwind");
          return body;""", fixture={"targets": [target] if target else [], "notifications": {"available": True, "on": True, **alerts}}, api=BRIDGE))

    assert "Set a monthly target" in block(tmp_path, None)
    assert "one notification at the early warning and one at 100%" in form()
    assert "This does not stop or limit usage. It counts every connected computer and is saved on this one." in form()
    assert "Remove" not in form() and "Remove" in form(TARGET)
    assert "cannot show notifications" in form(available=False) and "off in Settings" in form(on=False)


def test_a_saved_warning_level_stays_a_choice(tmp_path):
    out = run_page(tmp_path, """
      const bodies = [];
      showCard = view => bodies.push(view.body);
      for (const levels of fixture) { targetBook.report = { targets: [{ project: "northwind", usd: 5, levels }] }; openTargetForm("northwind"); }
      return bodies;""", fixture=[[65, 100], [100], [80, 100]], api=BRIDGE)
    choices = [[level + ("*" if on else "") for level, on in re.findall(r'name="targetWarn" value="(\d+)"( checked)?>', body)] for body in out]
    assert choices == [["0", "50", "65*", "70", "80", "90"], ["0*", "50", "70", "80", "90"], ["0", "50", "70", "80*", "90"]]


def test_the_meter_keeps_the_target_in_view_when_the_month_goes_past_it(tmp_path):
    out = run_page(tmp_path, """return [targetMeter({ usd: 100, used: 50, projected: 200 }),
      targetMeter({ usd: 100, used: null, projected: null }), targetMeter({ usd: 100, used: 20, projected: 60 })];""")
    parts = [re.findall(r'<(\w)( class="is-over")? style="(?:left:([\d.]+)%;?)?(?:width:([\d.]+)%)?"', markup) for markup in out]
    # Pale up to the target, marked past it, and the parts meet.
    assert parts[0] == [("s", "", "23.6", "23.6"), ("s", ' class="is-over"', "47.2", "47.2"), ("i", "", "", "23.6"), ("u", "", "47.2", "")]
    assert parts[1] == [("i", "", "", "0.0"), ("u", "", "94.3", "")]
    assert [part[:2] for part in parts[2]] == [("s", ""), ("i", ""), ("u", "")]


def test_a_project_name_is_escaped_and_an_old_app_shows_no_target(tmp_path):
    out = run_page(tmp_path, """
      const name = '<img src=x onerror="a">';
      targetBook.report = { targets: [], notifications: {} }; targetBook.at = Date.now();
      const html = targetBlock(name);
      let form = "";
      showCard = view => { form = view.body; };
      openTargetForm(name);
      window.pywebview.api = {};
      return [html, form, targetBlock(name)];""", api=BRIDGE)
    assert "<img" not in out[0] + out[1] and "&lt;img" in out[0] and "&lt;img" in out[1] and out[2] == ""


def test_what_was_typed_is_checked_before_it_is_saved(tmp_path):
    out = run_page(tmp_path, """
      const read = (usd, early, bad) => readTarget({ value: usd, validity: { badInput: !!bad } }, early);
      return [read("120.50", 70), read("9", 0), ...[["", 80], ["0", 80], ["1000001", 80], ["5", 80, true]].map(args => !!read(...args).error)];""")
    assert out == [{"usd": 120.5, "levels": [70, 100]}, {"usd": 9, "levels": [100]}, True, True, True, True]


def test_a_harmless_note_of_the_last_read_is_no_gap(settings):
    add(settings, ("1", 3, {}))
    save_target(settings.database_path, "northwind", 1000)
    with connect(settings.database_path) as connection:
        for note in ("codex_file_unavailable", "Unpriced models: x; codex_unsupported_originator"):
            connection.execute("INSERT INTO ingest_runs(source, started_at, status, error) VALUES('codex_local', ?, 'partial', ?)",
                               (iso_utc(NOW), note))
    assert one(settings)["state"] == "within"


def test_the_month_is_measured_once_for_every_target(settings, monkeypatch):
    from spend_app import spend_runs

    add(settings, *((f"big{n}", 3, {"project": f"p{n}", "tokens": (90_000 + n, 0, 0, 10)}) for n in range(45)))
    for name in ("northwind", "p0", "p1"):
        save_target(settings.database_path, name, 1000)
    asked = []
    measure = spend_runs._measure
    monkeypatch.setattr(spend_runs, "_measure", lambda *a, **k: asked.append(1) or measure(*a, **k))
    amounts = [target["usedUsd"] for target in targets_report(settings, PRICING, now=NOW)["targets"]]
    assert asked == [1] and amounts[0] == 0 and min(amounts[1:]) > 0


def test_a_target_outside_the_list_can_still_be_opened(tmp_path):
    answer = {"ok": True, "targets": [TARGET, {**TARGET, "project": "listed"}], "notifications": {"available": True, "on": True}}
    out = run_page(tmp_path, """
      targetBook.report = fixture; targetBook.at = Date.now();
      const card = targetOnlyView("northwind");
      return [otherTargetsHtml(new Set(["listed", null])), card.title, card.body, targetOnlyView("unknown")];""", fixture=answer, api=BRIDGE)
    assert 'data-do="entity:project::northwind"' in out[0] and "::listed" not in out[0] and "12% of $100.00" in out[0]
    assert out[1] == "northwind" and 'data-do="target-edit:northwind"' in out[2] and out[3] is None


def test_the_form_stays_when_only_the_server_comes_or_goes(tmp_path):
    out = run_page(tmp_path, """
      let closed = 0;
      document.getElementById("sheet").open = true; closeCard = () => { closed++; };
      dropTargets(false);
      const kept = closed;
      dropTargets();
      return [kept, closed];""", api=BRIDGE)
    assert out == [0, 1]


def test_the_last_free_target_is_said_before_saving(tmp_path):
    full = {"ok": True, "targets": [{**TARGET, "project": f"p{n}"} for n in range(project_targets.MAX_TARGETS)]}
    out = run_page(tmp_path, """
      return (async () => {
        const said = [];
        let saved = 0;
        showToast = text => said.push(text);
        window.pywebview.api.set_project_target = async () => { saved++; return { ok: false }; };
        targetBook.report = fixture;
        document.getElementById("targetUsd").value = "5";
        const button = { disabled: false };
        await saveTarget({ dataset: { project: "northwind" }, querySelector: q => q.startsWith("button") ? button : { value: "80" } });
        await saveTarget({ dataset: { project: "p1" }, querySelector: q => q.startsWith("button") ? button : { value: "80" } });
        return [said, saved];
      })();""", fixture=full, api=BRIDGE)
    assert out[0][0] == f"You can set up to {project_targets.MAX_TARGETS} targets. Remove one from its project first."
    assert out[1] == 1


def test_another_accounts_answer_is_never_shown(tmp_path):
    out = run_page(tmp_path, """
      return (async () => {
        const seen = [];
        let answer;
        window.pywebview.api.get_project_targets = () => new Promise(done => { answer = done; });
        usageViewEpoch = 2;
        let reading = loadTargets();
        answer({ ok: true, targets: [fixture], viewEpoch: 1 });
        await reading;
        seen.push([targetBook.report, targetBook.failed]);
        targetBook.at = 0;
        reading = loadTargets();
        dropRuns();                          // the account changes while an answer is on its way
        answer({ ok: true, targets: [fixture], viewEpoch: 2 });
        await reading;
        seen.push([targetBook.report, targetBook.failed]);
        reading = loadTargets();
        answer({ ok: true, targets: [fixture], viewEpoch: 2 });
        await reading;
        seen.push(targetBook.report.targets.length);
        dropRuns();
        seen.push(targetBook.report);
        return seen;
      })();""", fixture=TARGET, api=BRIDGE)
    assert out == [[None, True], [None, False], 1, None]
