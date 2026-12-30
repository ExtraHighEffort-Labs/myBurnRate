"""Offline histories and forecasts. Dates, prices, computers and sessions are synthetic."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from time import perf_counter

import pytest

from spend_app import aggregate, sync
from spend_app.api import create_app
from spend_app.db import (
    ProviderCostBucket,
    UnpricedUsageEvent,
    UsageEvent,
    connect,
    initialize,
    upsert_cost_bucket,
    upsert_quota,
    upsert_unpriced_event,
    upsert_usage_event,
)
from spend_app.subscriptions import add_subscription
from spend_app.timeutil import iso_utc
from spend_app.wealthfront_window import DesktopBridge
from spend_app.workload_forecast import estimate, finish, scenario, validate
from spend_app.workload_history import opaque, remember_agent
from spend_app.workload_limits import intervals, month_offset
from spend_app.workload_reports import SECTIONS, workload_report
from tests_spend.local_client_fixture import local_client
from tests_spend.test_api import make_settings
from tests_spend.test_cloud_phase2_api_isolation import (
    HEADERS,
    _make_cloud,
    _register_user,
    _sample_push,
)
from tests_spend.test_spend_changes import OLD, _engine

NOW = datetime(2026, 12, 21, 17, tzinfo=UTC)
RATE = _engine(("flat", 2, OLD, None, {"cached_input_per_mtok": 0.5}))
CONFIG = {
    "provider": "grok",
    "model": "flat",
    "agents": 2,
    "minutes": 30,
    "kind": "swarm",
    "effort": "high",
}


@pytest.fixture
def store(tmp_path):
    settings = make_settings(tmp_path / "sample.db")
    initialize(settings.database_path)
    return settings


def event(at, key="northwind", **changes):
    base = UsageEvent(
        source="grok_local",
        tool_key="grok",
        model_key="flat",
        occurred_at=iso_utc(at),
        session_id="private-session",
        project="Northwind",
        input_tokens=1000,
        cached_input_tokens=600,
        cache_write_tokens=100,
        cache_write_1h_tokens=0,
        output_tokens=100,
        reasoning_tokens=80,
        cost_usd=99,
        computed_cost_usd=25,
        raw_id=key,
        ingested_at=iso_utc(at),
    )
    return replace(base, **changes)


def quota(db, at, pct, limit="weekly", **overrides):
    args = {
        "provider_key": "grok",
        "limit_key": limit,
        "label": "Example",
        "unit": "pct",
        "source": "test",
        "polled_at": iso_utc(at),
        "pct": pct,
        "resets_at": iso_utc(NOW + timedelta(days=1)),
        "is_payg": False,
    }
    upsert_quota(db, **{**args, **overrides})


def report(store, section="planner", now=NOW, **kw):
    return workload_report(store, RATE, now=now, section=section, **kw)


def seed(store):
    with connect(store.database_path) as db:
        for i in range(8):
            start = NOW - timedelta(days=1, hours=3 * (8 - i))
            quota(db, start, 20 + i * 4)
            for j in range(3):
                upsert_usage_event(
                    db,
                    event(
                        start + timedelta(minutes=1 + 5 * j),
                        f"turn-{i}-{j}",
                        session_id=f"private-{i}",
                    ),
                )
            quota(db, start + timedelta(minutes=15), 24 + i * 4)
        quota(db, NOW, 82)
        remember_agent(
            db,
            "grok",
            {
                "session_id": "private-1",
                "agent_parent": "private-0",
                "agent_effort": "high",
            },
        )
        db.commit()


@pytest.mark.parametrize("section", SECTIONS)
def test_empty(store, section):
    r = report(store, section)
    assert r["section"] == section
    if section == "planner":
        assert r["choices"] == r["windows"] == []
    if section in ("week", "efficiency"):
        assert (
            r["current"]["tokens"]
            is r["current"]["usd"]
            is r["current"]["cachePct"]
            is None
        )
    if section == "map":
        assert all(c["tokens"] is c["usd"] is c["quota"] is None for c in r["cells"])


def test_holdouts_and_parallel_scaling(store):
    seed(store)
    r = report(store)
    f = estimate(r, CONFIG)
    assert f["backtest"] == {"tested": 5, "inside": 5, "medianErrorPct": 0}
    assert f["range"] == [14400] * 3
    assert f["windows"][0]["range"] == [16] * 3
    assert f["windows"][0]["backtest"]["inside"] == 5
    assert f["windows"][0]["after"] == [2, 2]
    assert f["risk"] == "lower" and not f["effortMatched"]
    larger = estimate(r, {**CONFIG, "agents": 4})
    assert larger["risk"] == "high" and larger["suggestion"] == {
        "agents": 2,
        "minutes": 15,
    }
    assert larger["windows"][0]["range"] == [32] * 3
    assert estimate(r, {**CONFIG, "minutes": 1440})["risk"] == "unknown"
    assert (
        estimate(report(store, now=NOW + timedelta(hours=3)), CONFIG)["risk"]
        == "unknown"
    )
    assert estimate({**r, "scope": "local-fallback"}, CONFIG)["risk"] == "unknown"
    assert "private-" not in json.dumps(r)


def test_chronological_validation_and_no_lookahead():
    data = [[0, 10, 4], [1, 11, 4], [2, 12, 4], [3, 13, 400], [14, 15, 4]]
    assert validate(data)["tested"] == 1
    assert validate(data)["medianErrorPct"] == 0
    assert validate([[0, 1, 20], [2, 3, 20], [4, 5, 20], [6, 7, 40]]) == {
        "tested": 1,
        "inside": 0,
        "medianErrorPct": 50,
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"minutes": 0},
        {"minutes": 1.1},
        {"agents": True},
        {"agents": 129},
        {"kind": "other"},
        {"effort": "unrecognized"},
    ],
)
def test_rejects_invalid_plans(bad):
    with pytest.raises(ValueError):
        scenario({**CONFIG, **bad})


def test_confirmed_run_calibration_is_configuration_specific(store):
    seed(store)
    r = report(store)
    before = estimate(r, CONFIG)
    pending = {**before, "start": r["generatedAt"]}
    with connect(store.database_path) as db:
        quota(db, NOW + timedelta(minutes=30), 87)
        db.commit()
    after = report(store, now=NOW + timedelta(minutes=30))
    result = finish(pending, after)
    assert result["rates"] == {"weekly": 5}
    assert result["actuals"] == [
        {"limit": "weekly", "actual": 5, "forecast": [16] * 3, "inside": False}
    ]
    assert estimate(after, CONFIG, [result] * 6)["windows"][0]["tuned"] is False
    runs = [{**result, "end": iso_utc(NOW - timedelta(hours=i))} for i in range(3)]
    assert not estimate(after, CONFIG, runs[:2])["windows"][0]["tuned"]
    assert estimate(after, CONFIG, runs)["windows"][0]["range"] == [5] * 3
    for change in ({"kind": "review"}, {"agents": 4}, {"effort": "medium"}):
        assert not estimate(after, {**CONFIG, **change}, runs)["windows"][0]["tuned"]
    after["windows"][0]["reset"] = iso_utc(NOW + timedelta(days=4))
    with pytest.raises(ValueError):
        finish(pending, after)


def test_window_breaks_and_mixed_activity(store):
    reset = NOW + timedelta(days=7)

    def point(n, pct, origin="A", end=reset):
        return (NOW + timedelta(minutes=n), end, pct, origin, "sample")

    assert [
        d
        for _, _, d in intervals(
            [
                point(0, 10),
                point(1, 15),
                point(2, 5),
                point(3, 26, "B"),
                point(4, None),
                point(5, 30),
                point(300, 90),
                point(310, 96, end=reset + timedelta(days=1)),
            ]
        )
    ] == [5]
    seed(store)
    with connect(store.database_path) as db:
        for i in range(8):
            at = NOW - timedelta(days=1, hours=3 * (8 - i))
            upsert_usage_event(
                db, event(at + timedelta(minutes=3), f"mix-{i}", model_key="other")
            )
        quota(db, NOW, 0, limit="payg", is_payg=True)
        quota(db, NOW, 100, limit="5h")
        db.commit()
    r = report(store)
    assert len(r["windows"]) == 2
    assert estimate(r, CONFIG)["risk"] == "exhausted"
    assert not next(c for c in r["choices"] if c["model"] == "flat")["rates"]


def test_efficiency_preserves_input_and_reasoning_and_reprices(store):
    seed(store)
    r = report(store, "efficiency")
    c = r["current"]
    assert (c["input"], c["cached"], c["writes"], c["output"], c["reasoning"]) == (
        9600,
        14400,
        2400,
        2400,
        1920,
    )
    assert c["tokens"] == 28800
    assert c["cachePct"] == pytest.approx(600 / 1100 * 100)
    assert c["savedUsd"] == pytest.approx(14400 * 1.5 / 1e6)
    assert c["usd"] == pytest.approx(24 * 1500 / 1e6)
    assert c["activeHours"] == 2 and c["sessions"] == 8
    assert c["perSession"] == pytest.approx(c["usd"] / 8) and c[
        "perHour"
    ] == pytest.approx(c["usd"] / 2)
    assert len(r["groups"]["agent"]) == 8
    assert r["groups"]["children"][0]["tokens"] == 3600
    assert "private-" not in json.dumps(r)
    with connect(store.database_path) as db:
        db.execute("DELETE FROM usage_events WHERE raw_id=?", ("turn-0-0",))
        db.commit()
    assert report(store, "efficiency")["current"]["tokens"] == c["tokens"] - 1200


def test_unpriced_incomplete_and_no_session_are_not_free(store):
    with connect(store.database_path) as db:
        values = vars(
            event(
                NOW - timedelta(days=2),
                session_id=None,
                model_key="unknown",
                cost_usd=None,
                reasoning_tokens=None,
            )
        ).copy()
        del values["computed_cost_usd"], values["is_exact"]
        upsert_unpriced_event(
            db,
            UnpricedUsageEvent(
                **values, telemetry_complete=False, unclassified_tokens=15
            ),
        )
        db.commit()
    c = report(store, "efficiency")["current"]
    assert c["tokens"] == 1215 and c["partial"] and c["unpriced"] == 1
    assert all(
        c[key] is None
        for key in ("reasoning", "cachePct", "savedUsd", "perSession", "perHour", "usd")
    )
    assert estimate(report(store), {**CONFIG, "model": "unknown"})["range"] is None


@pytest.mark.parametrize(
    "grain,cells", [("hour", 168), ("day", 91), ("week", 52), ("month", 12)]
)
def test_map_reconciles_all_metrics_and_filters(store, grain, cells):
    seed(store)
    r = report(store, "map", grain=grain)
    assert len(r["cells"]) == cells
    assert sum(d["tokens"] or 0 for d in r["cells"]) == 28800
    assert sum(d["quota"] or 0 for d in r["cells"]) == 32
    assert sum(d["usd"] or 0 for d in r["cells"]) == pytest.approx(0.036)
    filters = {k: next(iter(v)) for k, v in r["options"].items()}
    cut = report(store, "map", grain=grain, filters=filters)
    assert sum(d["tokens"] or 0 for d in cut["cells"]) == 3600
    assert not any(d["quota"] is not None for d in cut["cells"])
    assert "private-" not in json.dumps(cut)


def test_computer_selection_and_dst_repeated_hour(store):
    now = datetime(2026, 11, 2, 1, tzinfo=UTC)
    with connect(store.database_path) as db:
        for h in (5, 6):
            upsert_usage_event(
                db, event(datetime(2026, 11, 1, h, 30, tzinfo=UTC), str(h))
            )
        db.commit()
    r = report(store, "map", now, grain="hour", machine="local")
    assert [d["tokens"] for d in r["cells"] if d["key"] == "2026-11-01 01:00"] == [2400]
    assert not any(
        d["tokens"] for d in report(store, "map", now, machine="missing")["cells"]
    )


def test_weekly_actuals_estimates_fees_outlier_and_cache(store):
    with connect(store.database_path) as db:
        for i in range(1, 15):
            upsert_usage_event(
                db,
                event(
                    NOW - timedelta(days=i),
                    str(i),
                    input_tokens=9000 if i == 1 else 1000,
                    cached_input_tokens=80 if i <= 7 else 600,
                ),
            )
        add_subscription(
            db,
            tool_key="custom",
            name="Studio",
            amount_usd=31,
            cadence="monthly",
            start_date="2026-12-01",
            end_date=None,
        )
        upsert_cost_bucket(
            db,
            ProviderCostBucket(
                "openai_admin",
                "2026-12-16T00:00:00Z",
                "2026-12-17T00:00:00Z",
                None,
                None,
                None,
                7,
                "b",
                "2026-12-17T00:00:00Z",
            ),
        )
        quota(db, NOW - timedelta(days=2), 99)
        db.commit()
    r = report(store, "week")
    assert (r["from"], r["through"]) == ("2026-12-14", "2026-12-20")
    assert r["ledger"]["billed"] == 7 and r["ledger"]["fees"] == pytest.approx(7)
    assert r["current"]["usd"] < 1
    assert r["unusual"][0]["date"] == "2026-12-20"
    assert r["utilization"][0]["peak"] == 99
    assert any("Cache reuse" in t for t in r["tips"])
    assert any("No matching" in t for t in r["tips"])
    assert report(store, "week", offset=-1)["current"] == r["previous"]


def test_calendar_terms_and_pace(store):
    assert month_offset(date(2024, 2, 29), 12) == date(2025, 2, 28)
    assert month_offset(date(2026, 1, 31), 2) == date(2026, 3, 31)
    with connect(store.database_path) as db:
        for name, end in (("A", None), ("B", "2027-02-27")):
            add_subscription(
                db,
                tool_key="custom",
                name=name,
                amount_usd=15,
                cadence="monthly",
                start_date="2026-10-31",
                end_date=end,
            )
        quota(
            db,
            NOW - timedelta(days=1),
            100,
            resets_at=iso_utc(NOW - timedelta(hours=12)),
        )
        quota(db, NOW, 90)
        for minute, pct in ((-30, 80), (0, 90)):
            db.execute(
                "INSERT INTO quota_pace_samples(provider_key,limit_key,pct,resets_at,sampled_at) VALUES(?,?,?,?,?)",
                (
                    "grok",
                    "weekly",
                    pct,
                    iso_utc(NOW + timedelta(days=1)),
                    iso_utc(NOW + timedelta(minutes=minute)),
                ),
            )
        db.commit()
    r = report(store, "calendar")
    assert {"renewal", "out", "reset", "pastReset", "estimate"} == {
        e["kind"] for e in r["entries"]
    }
    assert len(r["plans"]) == 2
    feb = report(store, "calendar", offset=2)
    assert [(e["date"], e["name"]) for e in feb["entries"]] == [("2027-02-28", "A")]
    assert not any(
        e["kind"] == "estimate"
        for e in report(store, "calendar", now=NOW + timedelta(hours=2))["entries"]
    )


def test_desktop_preferences_are_local_and_account_scoped(store, tmp_path, monkeypatch):
    seed(store)

    class Client:
        def ensure_service(self):
            pass

        def request(self, path):
            assert (
                "Morning" not in path
                and "swarm" not in path
                and "Northwind" not in path
            )
            return report(store)

    bridge = DesktopBridge(Client(), preferences=tmp_path / "prefs.json")
    saved = bridge.fetch_workloads(
        {"action": "save", "config": CONFIG, "name": "Morning"}
    )
    assert saved["report"]["presets"] == {"Morning": CONFIG}
    assert not bridge.fetch_workloads(
        {"action": "save", "config": CONFIG, "name": "../bad"}
    )["ok"]
    assert bridge.fetch_workloads({"action": "start", "config": CONFIG})["report"][
        "pending"
    ]
    assert not bridge.fetch_workloads({"action": "start", "config": CONFIG})["ok"]
    assert bridge.fetch_workloads({"action": "discard"})["report"]["pending"] is None
    assert not bridge.fetch_workloads({"action": "clear", "viewEpoch": 99})["ok"]
    from spend_app.wealthfront_window import _ConnectionScope

    monkeypatch.setattr(
        bridge,
        "_quota_session_scope",
        lambda: _ConnectionScope("spoke", "example", 1, "other", None, "other"),
    )
    assert not bridge.fetch_workloads({})["report"]["presets"]
    assert "private-" not in (tmp_path / "prefs.json").read_text()


def test_endpoint_and_offline_fallback(store, monkeypatch):
    seed(store)
    api = local_client(
        create_app(store, now=NOW, enable_scheduler=False), store.database_path
    )
    path = "/api/spend/workloads"
    for query in (
        {"section": "bogus"},
        {"offset": 13},
        {"project": "Northwind"},
        {"days": 70},
        {"grain": "year"},
        {"machine": "one"},
    ):
        assert api.get(path, params=query).status_code == 422
    assert api.get(path, params={"section": "week"}).json()["scope"] == "all-computers"
    with connect(store.database_path) as db:
        db.execute(
            "INSERT OR REPLACE INTO app_meta VALUES('app_setup.v1',?)",
            (
                json.dumps(
                    {
                        "role": "spoke",
                        "spokeConfig": {"enabled": True},
                        "account": {"machineId": "first"},
                    }
                ),
            ),
        )
        db.commit()
    monkeypatch.setattr(sync, "fetch_from_configured_hub", lambda *a, **kw: None)
    r = api.get(path).json()
    assert r["scope"] == "local-fallback" and r["windows"] == []
    assert (
        api.get(path, params={"section": "map", "machine": "other"}).json()["scope"]
        == "unavailable"
    )


def test_cloud_scoped_history(tmp_path):
    client, _, _, mailer, _ = _make_cloud(tmp_path)
    accounts = [
        _register_user(
            client, mailer, f"{n}@example.com", f"{n}password1111", n, f"{n}-pc-0001"
        )
        for n in ("ann", "ben")
    ]
    path = "/api/spend/workloads?section=map"
    assert client.get(path).status_code == 401
    for a, tokens in zip(accounts, (1000, 50000)):
        m = {"Authorization": "Bearer " + a["machineToken"]}
        assert (
            client.post(
                "/api/sync/push",
                json=_sample_push(f"northwind-{tokens}", input_tokens=tokens),
                headers={**HEADERS, **m},
            ).status_code
            == 200
        )
        assert client.get(path, headers=m).status_code == 403
    for a, tokens in zip(accounts, (1250, 50250)):
        data = client.get(
            path, headers={"Authorization": "Bearer " + a["sessionToken"]}
        ).json()
        assert sum(d["tokens"] or 0 for d in data["cells"]) == tokens


def test_dense_history_reuses_revisions(store, monkeypatch):
    with connect(store.database_path) as db:
        for i in range(10000):
            upsert_usage_event(
                db,
                event(
                    NOW - timedelta(minutes=1440 + i),
                    str(i),
                    session_id=f"session-{i // 40}",
                ),
            )
        db.commit()
    t = perf_counter()
    first = report(store, "efficiency", days=14)
    cold = perf_counter() - t
    assert first["current"]["tokens"] == 12000000
    monkeypatch.setattr(
        aggregate,
        "_plain_batches",
        lambda *a, **kw: pytest.fail("cold read on unchanged slice"),
    )
    t = perf_counter()
    assert report(store, "efficiency", days=14) == first
    print(
        f"10000 events, cold {cold:.3f}s, warm {perf_counter() - t:.3f}s, response {len(json.dumps(first))} bytes"
    )


@pytest.mark.parametrize(
    "role,kind",
    [
        ("Reviewer", "review"),
        ("debugger", "debugging"),
        ("researcher", "research"),
        ("implementer", "implementation"),
        ("northwind-secret-role", ""),
        (None, ""),
    ],
)
def test_codex_explicit_child_survives_reread_without_changing_tokens(
    store, tmp_path, pricing_engine, role, kind
):
    from spend_app.workload_history import annotations
    from tests_spend.test_release_0628_append import ingest, line, usage

    source = {
        "subagent": {
            "thread_spawn": {"parent_thread_id": "northwind-parent", "agent_role": role}
        }
    }
    raw = line(
        "session_meta",
        {"id": "northwind-child", "source": source, "originator": "codex_cli_rs"},
    )
    raw += line(
        "event_msg",
        {"type": "task_started", "turn_id": "child", "started_at": 1800000000},
    )
    raw += line(
        "turn_context", {"turn_id": "child", "model": "gpt-5.3-codex", "effort": "high"}
    ) + usage(1, cumulative=1)
    (tmp_path / "child.jsonl").write_bytes(raw)
    for _ in range(2):
        ingest(store.database_path, tmp_path, pricing_engine)
        with connect(store.database_path) as db:
            child = opaque("codex", "local", "northwind-child")
            parent = opaque("codex", "local", "northwind-parent")
            assert annotations(db, {child}) == {child: (parent, "high")}
            assert annotations(db, {child}, include_kind=True) == {
                child: (parent, "high", kind)
            }
            assert db.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0] == 1
            assert all(
                "northwind" not in text
                for row in db.execute(
                    "SELECT key,value FROM app_meta WHERE key LIKE 'workload.%'"
                )
                for text in row
            )


def test_scoped_model_and_effort_holdouts(store):
    seed(store)
    with connect(store.database_path) as db:
        for i in (2, 3, 4):
            remember_agent(
                db, "grok", {"session_id": f"private-{i}", "agent_effort": "high"}
            )
        db.commit()
    f = estimate(report(store), CONFIG)
    assert f["effortMatched"] and f["samples"] == 4 and f["backtest"]["tested"] == 1
    assert not estimate(report(store), {**CONFIG, "effort": "medium"})["effortMatched"]


def test_scoped_window_rules_match_the_hud(store):
    seed(store)
    r = report(store)
    r["choices"][0]["provider"] = "claude-code"
    base = {**r["windows"][0], "provider": "claude-code"}
    r["windows"] = [base, {**base, "limit": "weekly-fable", "left": 0}]
    assert estimate(r, {**CONFIG, "provider": "claude-code"})["risk"] == "lower"
    r["choices"][0]["model"] = "fable"
    assert (
        estimate(r, {**CONFIG, "provider": "claude-code", "model": "fable"})["risk"]
        == "exhausted"
    )
    r["choices"][0].update(provider="zcode", model="flat")
    r["windows"] = [{**base, "provider": "opencode"}]
    assert estimate(r, {**CONFIG, "provider": "zcode"})["risk"] == "lower"


def test_checks_only_learn_from_comparable_readings(store):
    seed(store)
    r = report(store)
    pending = {**estimate(r, CONFIG), "start": r["generatedAt"]}
    end = iso_utc(NOW + timedelta(minutes=30))
    window = {**r["windows"][0], "at": end, "left": 0}
    after = {**r, "generatedAt": end, "windows": [window]}
    for left in (0, 18):
        window["left"] = left
        checked = finish(pending, after)
        assert not checked["rates"] and checked["actuals"][0]["inside"] is None
    window["left"] = 2
    good = finish(pending, after)
    runs = [{**good, "end": iso_utc(NOW - timedelta(hours=i))} for i in range(6)]
    trained = estimate(after, CONFIG, runs)["windows"][0]
    assert trained["confidence"] == "low" and trained["backtest"]["tested"] == 0
    calibrated = finish(
        {**pending, "windows": [{**pending["windows"][0], "tuned": True}]}, after
    )
    recent = [{**calibrated, "end": r["end"]} for r in runs[:3]]
    calibrated_window = estimate(after, CONFIG, runs[3:] + recent * 2)["windows"][0]
    assert calibrated_window["confidence"] == "moderate"
    assert calibrated_window["backtest"] == {
        "tested": 3,
        "inside": 3,
        "medianErrorPoints": 0,
    }
    window["series"] = "changed"
    with pytest.raises(ValueError):
        finish(pending, after)
    assert not estimate(after, CONFIG, runs)["windows"][0]["tuned"]


def test_zero_fee_and_unknown_fee_differ(store):
    with connect(store.database_path) as db:
        add_subscription(
            db,
            tool_key="custom",
            name="Free",
            amount_usd=0,
            cadence="monthly",
            start_date="2026-12-14",
            end_date=None,
        )
        db.commit()
    r = report(store, "week")
    assert r["ledger"]["fees"] == 0 and r["previousLedger"]["fees"] is None
    assert not r["tips"]


def test_desktop_demo_supports_every_view_without_writing_preferences(tmp_path):
    from spend_app.native_desktop import DemoClient

    client = DemoClient()
    prefs = tmp_path / "sample.json"
    bridge = DesktopBridge(client, demo=True, preferences=prefs)
    try:
        for section in SECTIONS:
            answer = bridge.fetch_workloads({"section": section})
            assert answer["ok"] and answer["report"]["demo"]
        assert not bridge.fetch_workloads({"action": "save", "name": "example"})["ok"]
        assert not prefs.exists()
    finally:
        if hasattr(client, "_workload_demo"):
            client._workload_demo[0].cleanup()


def test_rolling_calibration_against_variable_runs_and_unseen_misses(store):
    """30 distinct outcomes. The current reading can only affect later predictions."""
    seed(store)
    r = report(store)
    lane = r["windows"][0]
    completed, calibrated, pooled = [], [], []
    for i, actual in enumerate([5, 6, 7, 6, 8, 5, 6, 9, 6, 5] * 3):
        at = NOW + timedelta(hours=i)
        reset = iso_utc(at + timedelta(minutes=55))
        before = {
            **r,
            "generatedAt": iso_utc(at),
            "windows": [{**lane, "reset": reset, "at": iso_utc(at), "left": 95}],
        }
        after_at = iso_utc(at + timedelta(minutes=30))
        after = {
            **before,
            "generatedAt": after_at,
            "windows": [{**lane, "reset": reset, "at": after_at, "left": 95 - actual}],
        }
        prediction = estimate(before, CONFIG, completed)
        checked = finish({**prediction, "start": iso_utc(at)}, after)
        if i >= 3:
            calibrated.append(abs(prediction["windows"][0]["range"][1] - actual))
            pooled.append(
                abs(estimate(before, CONFIG)["windows"][0]["range"][1] - actual)
            )
        completed.append(checked)
    hits = sum(1 for r in completed[3:] if r["actuals"][0]["inside"])
    assert 0 < hits < len(calibrated)
    assert sum(calibrated) < sum(pooled)
    print(
        f"27 held-out synthetic runs, {hits} in range, mean absolute error in points: pooled {sum(pooled) / 27:.2f}, calibrated {sum(calibrated) / 27:.2f}"
    )


def test_recorded_reasoning_can_disagree_without_changing_usage(store):
    with connect(store.database_path) as db:
        upsert_usage_event(db, event(NOW - timedelta(days=2), reasoning_tokens=240))
        upsert_usage_event(
            db, event(NOW - timedelta(days=2), "other", reasoning_tokens=None)
        )
        db.commit()
    current = report(store, "efficiency")["current"]
    assert current["reasoning"] == 240 and current["reasoningConflicts"] == 1
    assert current["output"] == 200 and current["tokens"] == 2400
    assert current["reasoningMissing"] == 1 and current["reasoningPartial"]


def test_credit_only_entries_never_turn_into_free_work(store):
    with connect(store.database_path) as db:
        upsert_usage_event(
            db,
            event(
                NOW - timedelta(days=2),
                input_tokens=0,
                cached_input_tokens=0,
                cache_write_tokens=0,
                output_tokens=0,
                reasoning_tokens=None,
                cost_usd=2,
            ),
        )
        db.commit()
    c = report(store, "efficiency")["current"]
    assert c["valueOnly"] == 1 and c["partial"]
    assert c["tokens"] is c["usd"] is c["savedUsd"] is c["perHour"] is None


def test_drifting_deadlines_do_not_flood_the_calendar(store):
    with connect(store.database_path) as db:
        for minute in range(1200):
            at = NOW - timedelta(days=4, minutes=1200 - minute)
            quota(db, at, 0, "5h", resets_at=iso_utc(at + timedelta(hours=5)))
        db.commit()
    assert not report(store, "calendar")["entries"]


def test_map_prefers_a_measured_lane_and_counts_only_new_highs(store):
    with connect(store.database_path) as db:
        for i, n in enumerate([5, 15, 8, 14, 15, 18]):
            at = NOW - timedelta(minutes=30 - i)
            quota(db, at, n)
            quota(db, at, 0, "5h", resets_at=iso_utc(at + timedelta(hours=5)))
        db.commit()
    r = report(store, "map", metric="quota")
    assert r["lane"] == opaque("lane", "grok", "weekly")
    assert sum(c["quota"] or 0 for c in r["cells"]) == 13
    assert not any(c["events"] for c in r["cells"])
    empty = report(
        store, "map", metric="quota", filters={"lane": opaque("lane", "grok", "5h")}
    )
    assert all(c["quota"] is None for c in empty["cells"])


def test_unavailable_earlier_samples_do_not_train_a_backtest(store):
    seed(store)
    with connect(store.database_path) as db:
        db.execute("update usage_events set ingested_at=?", (iso_utc(NOW),))
        db.commit()
    f = estimate(report(store), CONFIG)
    assert f["samples"] == 8 and f["backtest"]["tested"] == 0
    assert f["windows"][0]["backtest"]["tested"] == 0
    assert report(store, "efficiency")["current"]["lateEvents"] == 24


def test_comparable_exposure_uses_nearby_intervals():
    from spend_app.workload_forecast import historical_band

    samples = [
        [n, n + 1, 16 if n < 9 else 4, "", 3 if n < 9 else 36] for n in range(18)
    ]
    assert historical_band(samples, 2, quota=True) == ([16, 16, 16], 8)
    assert historical_band(samples, 24, quota=True) == ([4, 4, 4], 8)
    assert historical_band(samples, 24)[1] == 18


def test_large_filters_and_session_rankings_have_second_pages(store):
    with connect(store.database_path) as db:
        for i in range(528):
            upsert_usage_event(
                db,
                event(
                    NOW - timedelta(days=2), str(i), session_id=f"s{i}", project=f"p{i}"
                ),
            )
        db.commit()
    first = report(store, "map", metric="tokens")
    second = report(store, "map", agentPage=1, projectPage=1, metric="tokens")
    assert first["cells"] == second["cells"]
    for dim in ("agent", "project"):
        assert second["optionSizes"][dim] == 528
        assert len(second["options"][dim]) == 28
        assert not set(first["options"][dim]).intersection(second["options"][dim])
        selected = next(iter(second["options"][dim]))
        filtered = report(store, "map", metric="tokens", filters={dim: selected})
        assert selected in filtered["options"][dim]
        assert sum(c["tokens"] or 0 for c in filtered["cells"]) == 1200
        assert all(c["usd"] is None for c in filtered["cells"])
    ranked = report(store, "efficiency", listPage=3)
    assert ranked["groupSizes"]["agent"] == 528 and len(ranked["groups"]["agent"]) == 78
    assert ranked["current"]["sessions"] == 528


def test_weekly_driver_requires_two_complete_periods(store):
    with connect(store.database_path) as db:
        upsert_usage_event(db, event(NOW - timedelta(days=12), "old"))
        upsert_usage_event(
            db,
            event(
                NOW - timedelta(days=3),
                "new",
                input_tokens=1200,
                ingested_at=iso_utc(NOW),
            ),
        )
        upsert_usage_event(
            db,
            event(
                NOW - timedelta(days=2),
                "other",
                input_tokens=10000,
                project="new-project",
            ),
        )
        db.commit()
    w = report(store, "week")
    assert w["current"]["lateEvents"] == 1
    assert {d["group"]: d["delta"] for d in w["drivers"]} == {
        "provider": 10400,
        "project": 200,
    }
    assert w["ledger"]["billed"] is None


def test_incomplete_history_never_charges_for_a_bounce(store):
    with connect(store.database_path) as db:
        quota(db, NOW - timedelta(minutes=10), 17)
        quota(db, NOW - timedelta(minutes=5), 17)
        db.commit()
    r = report(store, "map", metric="quota")
    assert [c["quota"] for c in r["cells"] if c["quota"] is not None] == [0]


def test_weak_coverage_cannot_give_a_favorable_verdict(store):
    seed(store)
    r = report(store)
    history = r["choices"][0]["rates"]["weekly"]
    # Five outcomes but only three within range. Keep a numeric range for planning.
    for sample, rate in zip(history, [5, 5, 5, 7, 5, 8, 5, 5], strict=True):
        sample[2] = rate
    result = estimate(r, CONFIG)
    w = result["windows"][0]
    assert result["risk"] == "unknown" and w["fitLimited"] and w["range"] == [5, 5, 8]
    assert w["backtest"]["tested"] == 5 and w["backtest"]["inside"] == 3
    r["windows"][0]["left"] = 3
    assert estimate(r, CONFIG)["risk"] == "high"
    r["windows"][0]["left"] = 99
    del history[5:]
    assert estimate(r, CONFIG)["windows"][0]["fitLimited"]


def test_true_zero_and_scarce_quota_do_not_get_confused(store):
    seed(store)
    with connect(store.database_path) as db:
        quota(db, NOW, 100)
        db.commit()
    assert estimate(report(store), CONFIG)["risk"] == "exhausted"
    assert (
        estimate(report(store, now=NOW + timedelta(days=2)), CONFIG)["risk"]
        == "unknown"
    )


def test_local_labels_correct_tool_roles_and_train_without_upload(store, tmp_path):
    seed(store)
    with connect(store.database_path) as db:
        for i in range(3):
            remember_agent(
                db, "grok", {"session_id": f"private-{i}", "work_kind": "debugging"}
            )
        db.commit()
    base = report(store, "efficiency")

    class Client:
        def ensure_service(self):
            pass

        def request(self, path):
            assert not any(
                term in path
                for term in (
                    "classify",
                    "debugging",
                    "swarm",
                    "private",
                    "sessionKey",
                    "kind",
                    "Northwind",
                )
            )
            return base if "section=efficiency" in path else report(store)

    prefs = tmp_path / "prefs.json"
    bridge = DesktopBridge(Client(), preferences=prefs)

    def read(**query):
        r = bridge.fetch_workloads(dict(section="efficiency", **query))
        assert r["ok"]
        return r["report"]

    def forecast(kind):
        return bridge.fetch_workloads({"config": {**CONFIG, "kind": kind}})["report"][
            "forecast"
        ]

    ids = [opaque("grok", "local", f"private-{i}") for i in range(3)]
    agents = {r["sessionKey"]: r for r in read()["groups"]["agent"]}
    assert (
        agents[ids[0]]["kindSource"] == "reported"
        and agents[ids[0]]["kind"] == "debugging"
    )
    assert forecast("debugging")["samples"] == 3
    assert not forecast("swarm")["kindMatched"]
    for i, sid in enumerate(ids):
        response = read(action="classify", sessionKey=sid, kind="swarm")
        assert response["localLabels"] == i + 1
        f = forecast("swarm")
        assert f["samples"] == (3 if i == 2 else 8)
        assert f["windows"][0]["kindMatched"] == (i == 2)
    assert "kind" not in base["groups"]["agent"][0]
    assert not forecast("debugging")["kindMatched"]
    assert "Northwind" not in prefs.read_text() and "private-" not in prefs.read_text()
    for key, value in (
        ("z" * 20, "review"),
        ("0" * 20, "review"),
        (ids[0], "custom label"),
    ):
        assert not bridge.fetch_workloads(
            {
                "section": "efficiency",
                "action": "classify",
                "sessionKey": key,
                "kind": value,
            }
        )["ok"]
    changed = read(action="classify", sessionKey=ids[0], kind="unknown")
    row = next(a for a in changed["groups"]["agent"] if a["sessionKey"] == ids[0])
    assert not row["kind"] and row["kindSource"] == "user"
    assert not forecast("swarm")["kindMatched"]
    assert read(action="classify", sessionKey=ids[0], kind="")["localLabels"] == 2
    assert read(action="clearLabels")["localLabels"] == 0
    assert forecast("debugging")["kindMatched"]
    assert all("sessionKey" not in a for a in report(store, "week")["groups"]["agent"])


def test_ambiguous_sessions_do_not_lend_intent_to_other_work(store):
    from spend_app.workload_history import Counts, Group

    seed(store)
    t = NOW - timedelta(days=2) + timedelta(minutes=2)
    with connect(store.database_path) as db:
        upsert_usage_event(db, event(t, "other", session_id="secondary"))
        upsert_usage_event(
            db, event(t, "mixed", session_id="private-0", project="Mill")
        )
        db.commit()
    r = report(store)
    first = r["choices"][0]
    assert first["rates"]["weekly"][0][6] == ""
    assert "Northwind" not in json.dumps(r) and "Mill" not in json.dumps(r)
    mixed = next(
        a
        for a in report(store, "efficiency")["groups"]["agent"]
        if a["sessionKey"] == opaque("grok", "local", "private-0")
    )
    assert not mixed["cohort"]
    # An older hub may still supply only the first six fields.
    first["samples"] = [s[:6] for s in first["samples"]]
    first["rates"]["weekly"] = [s[:6] for s in first["rates"]["weekly"]]
    f = estimate(r, CONFIG, labels={opaque("grok", "local", "private-0"): "swarm"})
    assert f["kindMatches"] == 0 and f["samples"] == 8
    for c, pattern in [
        (Counts(cached=90, output=10), "cache"),
        (Counts(output=50, fresh=50), "output"),
        (Counts(fresh=40, writes=10, output=10, cached=40), "input"),
        (Counts(cached=70, output=30), "mixed"),
        (Counts(cached=100, partial=1), "incomplete"),
    ]:
        g = Group()
        for at in (0, 300):
            g.add((at, "a", "b", "c", "s", "local"), c)
        assert g.pattern() == pattern


def test_direct_pricing_matches_request_math_and_avoids_per_event_pricing(
    store, monkeypatch
):
    from spend_app.pricing import PricingEngine
    from spend_app.workload_history import Counts

    at = NOW - timedelta(days=1)
    rates = {
        "cached_input_per_mtok": 0.5,
        "cache_write_1h_per_mtok": 4,
        "peak_hours_utc": [[17, 18]],
        "peak_weekdays": ["sun"],
        "peak_multiplier": 1.5,
        "fast_multiplier": 2,
    }
    price = _engine(
        (
            "edge",
            2,
            OLD,
            None,
            {
                **rates,
                "long_context_threshold": 1100,
                "long_context_inclusive": True,
                "long_context_includes_cache_writes": True,
                "long_input_multiplier": 3,
                "long_output_multiplier": 2,
            },
        ),
        (
            "tier",
            2,
            OLD,
            None,
            {
                **rates,
                "context_tiers": [
                    {
                        "min_prompt_tokens": 1100,
                        "input_per_mtok": 8,
                        "cached_input_per_mtok": 1,
                        "cache_write_per_mtok": 10,
                        "cache_write_1h_per_mtok": 12,
                        "output_per_mtok": 14,
                    }
                ],
            },
        ),
    )
    with connect(store.database_path) as db:
        for machine in ("", "m:north:"):
            for model in ("edge", "edge-fast", "tier", "tier-fast"):
                for i in range(45):
                    time = at + timedelta(seconds=i - 3)
                    upsert_usage_event(
                        db,
                        event(
                            time,
                            f"{machine}{model}-{i}",
                            model_key=model,
                            cache_write_1h_tokens=70,
                            input_tokens=999 + i % 3,
                            reasoning_tokens=None if i % 2 else 101,
                        ),
                    )
        db.commit()
        expected = {}
        for machine in ("all", "local", "north"):
            c = Counts()
            for row in aggregate.usage_projection(
                db, price, at - timedelta(days=1), NOW, machine=machine
            ):
                c.add(row)
            expected[machine] = c.public()
    original = PricingEngine.components_at_tier
    calls = []

    def count(*args):
        calls.append(1)
        return original(*args)

    monkeypatch.setattr(PricingEngine, "components_at_tier", staticmethod(count))
    for machine in ("all", "local", "north"):
        r = workload_report(
            store, price, now=NOW, section="efficiency", machine=machine
        )
        assert {k: r["current"][k] for k in expected[machine]} == expected[machine]
    assert 0 < len(calls) <= 64
    calls.clear()
    workload_report(store, price, now=NOW, section="planner")
    workload_report(store, price, now=NOW, section="map", metric="tokens")
    assert not calls


def test_mid_interval_card_revision_corruption_and_unpriced_fallback(store):
    start = NOW - timedelta(days=2)
    boundary = iso_utc(start + timedelta(seconds=31))
    price = _engine(("flat", 1, OLD, boundary, {}), ("flat", 5, boundary, None, {}))
    with connect(store.database_path) as db:
        for i in (30, 31):
            upsert_usage_event(db, event(start + timedelta(seconds=i), str(i)))
        db.commit()

    def current(p):
        return workload_report(store, p, now=NOW, section="efficiency")["current"]

    assert current(price)["usd"] == pytest.approx(1200 * 6 / 1e6)
    assert current(RATE)["usd"] == pytest.approx(2 * 1500 / 1e6)
    with connect(store.database_path) as db:
        db.execute("UPDATE usage_events SET cost_usd='bad' WHERE raw_id='30'")
        db.commit()
    corrupt = current(RATE)
    assert (
        corrupt["partial"] and corrupt["unpriced"] == 1 and corrupt["savedUsd"] is None
    )
    assert corrupt["usd"] == pytest.approx(1500 / 1e6)
    assert not report(store)["choices"][0]["samples"]
    with connect(store.database_path) as db:
        db.execute("UPDATE usage_events SET cost_usd=NULL,model_key='absent'")
        db.commit()
    missing = current(RATE)
    assert missing["usd"] is missing["savedUsd"] is None
    assert missing["unpriced"] == 2 and not missing["partial"]


def test_label_hint_requires_independent_examples_and_never_trains_itself(store):
    from spend_app.workload_desktop import _classify

    seed(store)
    r = report(store, "efficiency")
    labels = {opaque("grok", "local", f"private-{i}"): "research" for i in range(3)}
    book = {"labels": labels}

    def suggestions():
        rows = _classify(r, {}, book)["groups"]["agent"]
        return [a["suggestedKind"] for a in rows if a["suggestedKind"]]

    assert not suggestions()  # The child is in both lists.
    labels[opaque("grok", "local", "private-3")] = "research"
    assert suggestions() == [{"kind": "research", "count": 4, "total": 4}] * 4
    assert (
        estimate(report(store), {**CONFIG, "kind": "research"}, labels=labels)[
            "samples"
        ]
        == 4
    )
    labels[opaque("grok", "local", "private-4")] = "review"
    assert len(suggestions()) == 3
    labels[opaque("grok", "local", "private-5")] = "debugging"
    assert not suggestions()
    book["labels"] = {k: "swarm" for k in labels}
    assert not suggestions()


def test_quota_training_excludes_recoveries_and_saturation():
    def p(n, used):
        return (
            NOW + timedelta(minutes=n * 15),
            NOW + timedelta(days=1),
            used,
            "provider",
            "meter",
        )

    points = [
        p(i, value) for i, value in enumerate((45, 55, 35, 40, None, 49, 55, 57, 100))
    ]
    assert [d for _, _, d in intervals(points, minimum=900)] == [10, 2]


def test_classification_needs_separate_sessions_even_on_a_long_meter_trace(store):
    seed(store)
    r = report(store)
    history = r["choices"][0]["rates"]["weekly"]
    labels = {s[6]: "swarm" for s in history[:3]}
    for point in history[2:]:
        point[6] = history[0][6]
    w = estimate(r, CONFIG, labels=labels)["windows"][0]
    assert not w["kindMatched"]
    history[2][6] = next(k for k in labels if k not in (history[0][6], history[1][6]))
    w = estimate(r, CONFIG, labels=labels)["windows"][0]
    assert w["kindMatched"] and not w["backtest"]["tested"] and w["risk"] == "unknown"


@pytest.mark.parametrize(
    "section,metric",
    [
        ("map", "tokens"),
        ("map", "usd"),
        ("planner", "all"),
        ("efficiency", "all"),
        ("week", "all"),
    ],
)
def test_scoped_organization_buckets_keep_personal_slices_reusable(
    store, monkeypatch, section, metric
):
    seed(store)
    at = NOW - timedelta(days=2)
    with connect(store.database_path) as db:
        for provider, prefix in (("openai", ""), ("anthropic", "m:east:")):
            scope = "5" * 64
            raw = f"{prefix}{provider}-usage:" + "b" * 64 + ":org:" + scope
            upsert_usage_event(
                db,
                event(
                    at,
                    raw,
                    source=provider + "_admin",
                    organization_scope=scope,
                    admin_request_count=8,
                    input_tokens=9_000_000,
                    project="Billing only",
                ),
            )
        upsert_usage_event(
            db, event(at, "m:east:turn", project="East", session_id="private-1")
        )
        db.commit()

    def read():
        return report(store, section, metric=metric)

    def check():
        with monkeypatch.context() as forced:
            forced.setattr(aggregate, "has_usage_cache_revisions", lambda db: False)
            expected = read()
        with monkeypatch.context() as fast:
            fast.setattr(
                aggregate,
                "usage_projection",
                lambda *a, **kw: pytest.fail("reloaded the whole personal history"),
            )
            assert read() == expected
            assert read() == expected
        return expected

    before = check()
    with connect(store.database_path) as db:
        db.execute(
            "UPDATE usage_events SET input_tokens=2200, cached_input_tokens=900, "
            "project='Corrected' WHERE raw_id='turn-0-0'"
        )
        db.commit()
    assert check() != before


@pytest.mark.parametrize("cost,computed", [("bad", 1), (None, float("inf"))])
def test_scoped_billing_preserves_token_map_validation_across_cached_days(
    store, monkeypatch, cost, computed
):
    with connect(store.database_path) as db:
        upsert_usage_event(db, event(NOW - timedelta(days=4)))
        db.execute(
            "UPDATE usage_events SET cost_usd=?, computed_cost_usd=?", (cost, computed)
        )
        db.commit()

    def read():
        return report(store, "map", metric="tokens")

    original = read()
    with connect(store.database_path) as db:
        upsert_usage_event(
            db,
            event(
                NOW - timedelta(days=1),
                "billing",
                source="openai_admin",
                organization_scope="a" * 64,
            ),
        )
        db.commit()
    with monkeypatch.context() as forced:
        forced.setattr(aggregate, "has_usage_cache_revisions", lambda db: False)
        expected = read()
    assert any(c["partial"] for c in expected["cells"])
    assert read() == expected
    with connect(store.database_path) as db:
        db.execute("DELETE FROM usage_events WHERE raw_id='billing'")
        db.commit()
    assert read() == original


def _scoped_usage(store, output=111):
    at = NOW - timedelta(days=2)
    with connect(store.database_path) as db:
        upsert_usage_event(
            db,
            event(
                at,
                "billing",
                source="openai_admin",
                organization_scope="a" * 64,
            ),
        )
        upsert_usage_event(db, event(at, "first", output_tokens=output))
        upsert_usage_event(db, event(at + timedelta(minutes=5), "second"))


@pytest.mark.parametrize("restore", ["online", "replace"])
def test_scoped_workloads_follow_restore_with_equal_revisions(
    store, tmp_path, monkeypatch, restore
):
    from spend_app.db import usage_cache_revision

    monkeypatch.setattr(sync, "_default_hub_name", lambda: "Northwind")
    other = make_settings(tmp_path / "restored.db")
    initialize(other.database_path)
    _scoped_usage(store)
    _scoped_usage(other, output=222)

    def reads(settings, now=NOW):
        return [
            report(settings, "map", now, metric="tokens"),
            report(settings, "map", now, metric="usd"),
            report(settings, "planner", now),
            report(settings, "efficiency", now),
            report(settings, "week", now),
        ]

    before = reads(store)
    expected = reads(other)
    later = NOW + timedelta(seconds=30)
    expected_later = reads(other, later)
    assert all(x != y for x, y in zip(before, expected, strict=True))
    with connect(other.database_path) as src, connect(store.database_path) as dst:
        start = NOW - timedelta(days=7)
        assert usage_cache_revision(src, start, NOW) == usage_cache_revision(
            dst, start, NOW
        )
        if restore == "online":
            src.backup(dst)
            assert reads(store) == expected
    if restore == "replace":
        other.database_path.replace(store.database_path)
    assert reads(store) == expected
    assert reads(store, later) == expected_later


@pytest.mark.parametrize(
    "trigger,damage",
    [
        ("cache_usage_events_update", "missing"),
        ("cache_unpriced_usage_events_update", "inert"),
        ("cache_staged_rename", "missing"),
        ("cache_usage_events_update", "narrow"),
        ("cache_unpriced_usage_events_update", "narrow"),
    ],
)
def test_scoped_workloads_require_revision_triggers(store, trigger, damage):
    _scoped_usage(store)
    with connect(store.database_path) as db:
        values = vars(event(NOW - timedelta(days=4), "staged")).copy()
        for key in ("computed_cost_usd", "is_exact"):
            values.pop(key)
        upsert_unpriced_event(
            db,
            UnpricedUsageEvent(**values, telemetry_complete=True, unclassified_tokens=0),
        )
        table, sql = db.execute(
            "SELECT tbl_name, sql FROM sqlite_master WHERE type='trigger' AND name=?",
            (trigger,),
        ).fetchone()
        db.execute(f"DROP TRIGGER {trigger}")
        if damage == "inert":
            db.execute(
                f"CREATE TRIGGER {trigger} AFTER UPDATE ON {table} BEGIN SELECT 1; END"
            )
        elif damage == "narrow":
            narrowed = sql.replace("AFTER UPDATE ON ", "AFTER UPDATE OF raw_id ON ")
            assert narrowed != sql
            db.execute(narrowed)
        assert aggregate.has_usage_cache_revisions(db)

    def read():
        return report(store, "efficiency")

    before = read()
    with connect(store.database_path) as db:
        if trigger == "cache_staged_rename":
            db.execute("UPDATE usage_events SET raw_id='staged' WHERE raw_id='first'")
        else:
            db.execute(f"UPDATE {table} SET output_tokens=output_tokens+100")
    warm = read()
    aggregate.evict_database_memo(store.database_path)
    expected = read()
    assert warm == expected
    assert expected != before


def test_shared_cursor_and_organization_rows_use_canonical_projection(
    store, monkeypatch
):
    """A cross-source duplicate can straddle two otherwise independent cached slices."""
    from spend_app.organization import ORGANIZATION_SOURCES
    from spend_app.workload_history import Counts

    first = NOW - timedelta(days=4)
    last = NOW - timedelta(days=2)
    scope = "5" * 64
    with connect(store.database_path) as db:
        upsert_usage_event(
            db,
            event(
                first,
                "cursor-csv:shared",
                source="cursor_csv",
                tool_key="cursor",
                cost_usd=None,
            ),
        )
        upsert_usage_event(
            db,
            event(
                last,
                "cursor-admin:shared",
                source="cursor_admin",
                tool_key="cursor",
                input_tokens=1800,
            ),
        )
        upsert_usage_event(
            db,
            event(
                last,
                "openai-usage:" + "b" * 64 + ":org:" + scope,
                source="openai_admin",
                tool_key="codex",
                admin_request_count=4,
                organization_scope=scope,
            ),
        )
        vals = vars(event(last, "extra", model_key="missing", cost_usd=None)).copy()
        for key in ("computed_cost_usd", "is_exact"):
            vals.pop(key)
        upsert_unpriced_event(
            db,
            UnpricedUsageEvent(
                **vals, telemetry_complete=False, unclassified_tokens=17
            ),
        )
        db.commit()
        expected = Counts()
        for row in aggregate.usage_projection(db, RATE, first - timedelta(days=1), NOW):
            if row["source"] not in ORGANIZATION_SOURCES:
                expected.add(row)
    assert expected.events == 2 and expected.tokens == 3217 and expected.partial
    canonical = aggregate.usage_projection
    calls = []

    def trace(*args, **kwargs):
        calls.append(1)
        return canonical(*args, **kwargs)

    monkeypatch.setattr(aggregate, "usage_projection", trace)
    r = report(store, "efficiency")["current"]
    assert {k: r[k] for k in expected.public()} == expected.public()
    assert (
        sum(
            cell["tokens"] or 0
            for cell in report(store, "map", metric="tokens")["cells"]
        )
        == 3217
    )
    assert sum(c["events"] for c in report(store)["choices"]) == 2
    assert len(calls) == 3


def test_grouped_decimal_value_and_saved_match_even_when_rate_requires_rounding(store):
    from spend_app.db import _file_identity
    from spend_app.workload_history import Counts, cache_generation, history

    rate = _engine(
        (
            "flat",
            "2.123456789123456789123456789",
            OLD,
            None,
            {"cached_input_per_mtok": "0.0123456789123456789123456789"},
        )
    )
    first = NOW - timedelta(days=1)
    file_id = _file_identity(store.database_path)
    with connect(store.database_path) as db:
        for i in range(10):
            upsert_usage_event(
                db,
                event(
                    first + timedelta(seconds=i),
                    f"x{i}",
                    input_tokens=1030 + i,
                    cached_input_tokens=970 - i,
                ),
            )
        db.commit()
        expected = Counts()
        for row in aggregate.usage_projection(db, rate, first, NOW):
            expected.add(row)
        with aggregate._report_snapshot(db):
            generation = cache_generation(db, store.database_path, file_id)
            assert generation is not None
            groups = list(
                history(
                    db, rate.snapshot_engine(), first, NOW, "all", generation=generation
                )
            )
        assert len(groups) == 1
        assert groups[0][1] == expected


def test_repolling_one_observation_does_not_restart_meter_or_inflate_samples():
    end = NOW + timedelta(days=1)

    def point(n, pct):
        return NOW + timedelta(minutes=n), end, pct, "", "meter"

    points = [
        point(0, 10),
        point(5, 11),
        point(5, 11),
        point(15, 12),
        point(15, 12),
        point(30, 13),
    ]
    assert [d for _, _, d in intervals(points, minimum=900)] == [2, 1]
    # Disagreeing readings at the same instant invalidate both sides of it.
    points.insert(4, point(15, 18))
    assert not list(intervals(points, minimum=900))


def test_meter_training_waits_for_poll_that_observed_the_change(store):
    seed(store)
    with connect(store.database_path) as db:
        db.execute(
            "update quotas set observed_at=polled_at,polled_at=? where pct=24 and polled_at=?",
            (
                iso_utc(NOW - timedelta(minutes=7)),
                iso_utc(NOW - timedelta(days=2) + timedelta(minutes=15)),
            ),
        )
        db.commit()
    r = report(store)
    history = r["choices"][0]["rates"]["weekly"]
    assert history[0][5] == (NOW - timedelta(minutes=7)).timestamp()
    assert estimate(r, CONFIG)["windows"][0]["backtest"]["tested"] == 4


def test_unknown_arrival_counts_for_totals_but_cannot_train(store):
    seed(store)
    with connect(store.database_path) as db:
        db.execute(
            "update usage_events set ingested_at='unknown' where raw_id='turn-0-0'"
        )
        db.commit()
    r = report(store)
    assert len(r["choices"][0]["samples"]) == 7
    assert len(r["choices"][0]["rates"]["weekly"]) == 7
    assert report(store, "efficiency")["current"]["events"] == 24
    json.dumps(r, allow_nan=False)


def test_token_bins_match_individual_rows_across_computers_and_credit_only_events(
    store,
):
    when = NOW - timedelta(days=2)
    with connect(store.database_path) as db:
        for i in range(24):
            remote = "m:east:" if i % 2 else ""
            upsert_usage_event(
                db,
                event(
                    when + timedelta(seconds=i),
                    f"{remote}read-{i}",
                    reasoning_tokens=None if i % 3 else 124,
                    project="Northwind" if i % 4 else None,
                ),
            )
        upsert_usage_event(
            db,
            event(
                when,
                "credit",
                input_tokens=0,
                cached_input_tokens=0,
                cache_write_tokens=0,
                output_tokens=0,
                cost_usd=2.5,
                reasoning_tokens=None,
            ),
        )
        db.commit()
    for machine in ("all", "east", "local", "absent"):
        original = report(store, "map", metric="usd", machine=machine)
        fast = report(store, "map", metric="tokens", machine=machine)
        assert fast["options"] == original["options"]
        for a, b in zip(original["cells"], fast["cells"], strict=True):
            for key in (
                "events",
                "tokens",
                "input",
                "cached",
                "writes",
                "output",
                "reasoning",
                "reasoningConflicts",
                "reasoningMissing",
                "valueOnly",
                "partial",
                "cachePct",
            ):
                assert a[key] == b[key]
            assert b["usd"] is b["savedUsd"] is None


def test_heatmap_falls_back_instead_of_overflowing_integer_sum(store):
    with connect(store.database_path) as db:
        for i in range(2):
            upsert_usage_event(
                db, event(NOW - timedelta(days=2), str(i), input_tokens=2**62 + 1024)
            )
        db.commit()
    r = report(store, "map", metric="tokens")
    assert sum(c["tokens"] or 0 for c in r["cells"]) == 2 * (2**62 + 1024 + 200)


def test_short_term_rate_only_uses_completed_samples_and_preserves_bounds():
    from spend_app.workload_forecast import historical_band

    now = 100000
    older = [[i, i + 1, 10, "", 3, i + 900] for i in range(8)]
    recent = [
        [now - 9000 + i, now - 8000 + i, x, "", 3, now - 500]
        for i, x in enumerate((20, 40, 80))
    ]
    assert historical_band(older + recent, 3, at=now)[0] == pytest.approx([10, 40, 80])
    assert historical_band(older + recent, 4, at=now)[0] == [10, 10, 80]
    assert historical_band(older + recent, 3, at=now + 6 * 3600)[0] == [10, 10, 80]
    recent[-1][5] = now + 1
    assert historical_band(older + recent, 3, at=now)[0] == [10, 10, 80]
    report_data = {
        "choices": [
            {
                **CONFIG,
                "samples": older
                + recent[:2]
                + [[now - 9000, now - 8000, 80, "", 3, now - 1]],
            }
        ],
        "generatedAt": iso_utc(datetime.fromtimestamp(now, UTC)),
        "windows": [],
    }
    short = estimate(report_data, {**CONFIG, "agents": 4, "minutes": 15})
    long = estimate(report_data, {**CONFIG, "agents": 1, "minutes": 60})
    assert short["recentSamples"] == 3 and short["range"] == [10, 40, 80]
    assert long["recentSamples"] == 0 and long["range"] == [10, 10, 80]


def test_meter_center_uses_measured_amounts_only_at_comparable_exposure():
    from spend_app.workload_forecast import historical_band

    s = [[n, n + 1, 3, "", 4] for n in range(8)] + [[8, 9, 1.5, "", 8]]
    assert historical_band(s, 6, quota=True)[0] == pytest.approx([1.5, 2, 3])
    assert historical_band(s, 60, quota=True)[0][1] == pytest.approx(3)


def test_single_recent_spike_is_visible_without_shifting_the_center():
    from spend_app.workload_forecast import historical_band

    prior = [[i, i + 10, rate, "", 2, i + 20] for i, rate in enumerate([4, 4, 4, 400])]
    assert historical_band(prior, 2, at=30)[0] == [4, 4, 400]
    prior[-1][2] = 0.04
    assert historical_band(prior, 2, at=30)[0] == [0.04, 4, 4]
    prior[0][2] = 1
    prior[2][2] = 16
    prior[-1][2] = 400
    assert historical_band(prior, 2, at=30)[0] == pytest.approx([1, 8, 400])
