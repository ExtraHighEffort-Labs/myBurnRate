"""Synthetic, local-only tests for workload intelligence. No provider files or live accounts."""

import json
import math
import random
from collections.abc import Mapping
from copy import deepcopy
from datetime import timedelta
from urllib.parse import parse_qsl, urlsplit

import pytest

from spend_app import workload_forecast as forecast
from spend_app.db import connect, initialize, upsert_usage_event
from spend_app.timeutil import epoch_micros, iso_utc
from spend_app.wealthfront_window import DesktopBridge
from spend_app.workload_desktop import _planner
from spend_app.workload_forecast import estimate, finish, historical_band, scenario
from spend_app.workload_history import remember_agent
from spend_app.workload_learning import learn, mix_model
from spend_app.workload_live import live_tokens, observe, project
from spend_app.workload_replay import score_series, summarize
from spend_app.workload_reports import from_query, query_options
from tests_spend.test_api import make_settings
from tests_spend.test_workloads import CONFIG, NOW, RATE, event, quota, report, seed


@pytest.fixture
def store(tmp_path):
    settings = make_settings(tmp_path / "synthetic.db")
    initialize(settings.database_path)
    seed(settings)
    return settings


def test_more_work_cannot_turn_a_shortage_into_a_favorable_verdict(store):
    r = report(store)
    r["windows"][0]["left"] = 3
    r["choices"][0]["rates"]["weekly"] = [
        [
            i * 3600,
            i * 3600 + 900,
            16 if i < 8 else 4,
            "",
            3 if i < 8 else 6,
            i * 3600 + 1900,
            "",
            "",
        ]
        for i in range(16)
    ]
    for n, d in ((1, 15), (1, 30), (2, 15), (4, 15), (1, 60)):
        f = estimate(r, {**CONFIG, "agents": n, "minutes": d})
        assert f["windows"][0]["range"][-1] >= 4 and f["risk"] in ("high", "possible")


def test_quota_demand_curve_never_decreases_for_longer_or_more_parallel_plans():
    rng = random.Random(129)
    for n in (3, 8, 9, 17, 42, 60):
        rows = [
            [i, i + 1, rng.uniform(0.1, 70), "", rng.randint(2, 40), i + 1]
            for i in range(n)
        ]
        previous = [0.0, 0.0, 0.0]
        for units in (
            0.2,
            1,
            2,
            3,
            3.5,
            5,
            7,
            9,
            10,
            11,
            16,
            18.5,
            20,
            25,
            27,
            30,
            36,
            39,
            47,
            64,
            122,
            200,
        ):
            band = historical_band(rows, units, quota=True)[0]
            demand = [v * units / 12 for v in band]
            assert demand == sorted(demand)
            assert all(a <= b + 1e-9 for a, b in zip(previous, demand, strict=True))
            previous = demand


@pytest.mark.parametrize(
    "change",
    [
        {"context": "nickname"},
        {"layout": "coordinator-only"},
        {"workerPct": 75},
        {"layout": "coordinated", "workerPct": 0},
        {"layout": "coordinated", "workerPct": True},
    ],
)
def test_reject_invalid_assumptions(change):
    with pytest.raises(ValueError):
        scenario({**CONFIG, **change})


def test_context_cache_and_explicit_worker_rates(store):
    with connect(store.database_path) as db:
        for i in range(8):
            at = NOW - timedelta(days=1, hours=3 * (8 - i))
            if i % 2:
                remember_agent(
                    db,
                    "grok",
                    {"session_id": f"private-{i}", "agent_parent": f"private-{i - 1}"},
                )
            for j in range(3, 7):
                upsert_usage_event(
                    db,
                    event(
                        at + timedelta(minutes=5 * j + 1),
                        f"late-{i}-{j}",
                        session_id=f"private-{i}",
                        input_tokens=5000 if i % 2 else 2500,
                        cached_input_tokens=2200,
                    ),
                )
        db.commit()
    r = report(store)
    fresh = estimate(r, {**CONFIG, "minutes": 10, "context": "fresh"})
    cont = estimate(r, {**CONFIG, "minutes": 10, "context": "continuing"})
    assert fresh["basis"]["phaseMatched"] and cont["range"][1] > fresh["range"][1]
    assert cont["basis"]["cachePct"] != fresh["basis"]["cachePct"]
    plan = {**CONFIG, "agents": 4, "layout": "coordinated", "workerPct": 50}
    f = estimate(r, plan)
    assert f["basis"]["roleMatched"] and f["basis"]["agentHours"] == 1.25
    assert f["range"][1] != estimate(r, {**plan, "workerPct": 100})["range"][1]
    assert f["windows"][0]["range"] == [20] * 3
    r["choices"][0]["activeContexts"] = 1
    assert estimate(r, {**CONFIG, "minutes": 10})["range"] == cont["range"]
    r["choices"][0]["activeContexts"] = 2
    assert estimate(r, CONFIG)["basis"]["context"] == "pooled"
    assert scenario(CONFIG) == CONFIG


def _events(store, minutes=10, overlap=False):
    with connect(store.database_path) as db:
        for t in range(1, minutes, 5):
            upsert_usage_event(
                db,
                event(
                    NOW + timedelta(minutes=t),
                    f"live{t}",
                    session_id="private-running",
                    input_tokens=14000,
                    output_tokens=800,
                    cached_input_tokens=9000,
                ),
            )
        if overlap:
            upsert_usage_event(
                db,
                event(
                    NOW + timedelta(minutes=1),
                    "other",
                    session_id="another",
                    model_key="mixed",
                ),
            )
        quota(db, NOW + timedelta(minutes=minutes), 92)
        db.commit()


def test_live_account_scope_start_finish_learning_and_privacy(store, tmp_path):
    class Client:
        now = NOW

        def __init__(self):
            self.paths = []

        def ensure_service(self):
            pass

        def request(self, path):
            self.paths.append(path)
            assert not any(
                x in path
                for x in (
                    "flat",
                    "grok",
                    "swarm",
                    "private-",
                    "continuing",
                    "coordinated",
                    "secret",
                    "workerPct",
                )
            )
            return from_query(
                store,
                RATE,
                self.now,
                query_options(dict(parse_qsl(urlsplit(path).query))),
            )

    client = Client()
    preferences = tmp_path / "native.json"
    bridge = DesktopBridge(client, preferences=preferences)

    def call(**q):
        out = bridge.fetch_workloads(q)
        assert out["ok"], out
        return out["report"]

    assert call(action="monitor")["tracking"] is None and not client.paths
    plan = {**CONFIG, "layout": "coordinated", "workerPct": 50, "agents": 2}
    r = call(action="start", config=plan)
    frozen = r["pending"]["range"]
    before = preferences.read_bytes()
    assert "paths" not in r["pending"] and frozen == r["forecast"]["range"]
    _events(store)
    client.now += timedelta(minutes=10)
    live = call(action="monitor", since=123)["live"]
    assert preferences.read_bytes() == before
    assert str(epoch_micros(NOW)) in client.paths[-1]
    assert live["actual"]["tokens"] == 29800 and live["actual"]["reasoning"] == 160
    assert live["actual"]["recentTokens"] == 14900
    assert live["forecast"] == frozen and live["projected"][1] > frozen[1]
    assert live["windows"][0]["reported"] == 10 and live["warning"]
    assert live["windows"][0]["exhaustion"]
    assert not bridge.fetch_workloads({"action": "finish", "viewEpoch": 19})["ok"]
    _events(store, 30)
    client.now = NOW + timedelta(minutes=30)
    finished = call(action="finish", config=plan)
    result = finished["completed"][0]
    assert not finished["pending"] and result["tokens"]["tokens"] == 89400
    assert (
        result["tokens"]["inside"] is False and result["tokens"]["forecast"] == frozen
    )
    assert result["rates"]["weekly"] == pytest.approx(10 / 0.75)
    assert result["tokens"]["sessions"] == result["tokens"]["peak"] == 1
    assert (
        result["updates"][0]["minute"] == 10
        and result["updates"][0]["forecast"] == live["projected"]
    )
    assert (
        "private-running" not in preferences.read_text()
        and "paths" not in preferences.read_text()
    )
    copies = [{**result, "end": iso_utc(NOW - timedelta(hours=i))} for i in range(3)]
    f = estimate(report(store, now=client.now), plan, copies)
    assert f["basis"]["basis"] == "tracked" and f["range"][1] == pytest.approx(89400)
    assert (
        estimate(report(store), {**plan, "context": "fresh"}, copies)["basis"][
            "tracked"
        ]
        == 0
    )
    assert call(action="clear")["totalCompleted"] == 0


def test_live_missing_overlapping_reset_flat_and_partial(store):
    book = {"presets": {}, "completed": []}
    _planner(report(store), {"action": "start", "config": CONFIG}, book)
    pending = book["pending"]
    _events(store, overlap=True)
    r = report(
        store, now=NOW + timedelta(minutes=10), since=epoch_micros(NOW), monitor=1
    )
    w = observe(pending, r)["windows"][0]
    assert w["other"] and w["projected"] is None
    mixed = finish(pending, r)
    assert not mixed["rates"] and not mixed["actuals"]
    assert observe(pending, {**r, "scope": "local-fallback"})["actual"] is None
    assert observe(pending, {**r, "hubCached": True})["actual"] is None
    r["activity"]["groups"] = [
        a for a in r["activity"]["groups"] if a["model"] == "flat"
    ]
    for change in (
        {"fresh": False},
        {"series": "other"},
        {"left": 18},
        {"left": 21},
        {"reset": iso_utc(NOW + timedelta(days=10))},
    ):
        changed = {**r, "windows": [{**r["windows"][0], **change}]}
        assert not finish(pending, changed)["rates"]
        assert observe(pending, changed)["windows"][0]["projected"] is None
    row = r["activity"]["groups"][0]
    row["peak"] = 10
    assert observe(pending, r)["reason"]
    with pytest.raises(ValueError):
        finish(pending, r)
    row["peak"] = 1
    row["partial"] = True
    with pytest.raises(ValueError):
        finish(pending, r)
    assert observe(pending, {**r, "activity": None})["reason"]
    assert not project([1, 2, 3], 1, 4, 30)
    assert not project([1, 2, 3], 1, 30, 30)


def test_trajectory_conditional_remaining_and_idle_paths():
    paths = [[[100 * (i + 1), i + 1, 75] for i in range(12)] for _ in range(10)]
    a = {"tokens": 120, "cachePct": 75, "events": 1}
    band, n = live_tokens([10, 500, 5000], a, 5, 30, paths)
    assert n == 10 and band == [620] * 3
    burst = {**a, "recentTokens": 120}
    assert live_tokens([10, 500, 5000], burst, 10, 30, paths)[0] == [520, 520, 600]
    assert live_tokens([10, 500, 5000], a, 5, 90, paths)[1] == 0
    assert live_tokens([10, 500, 5000], a, 4, 30, paths) == (None, 0)


def test_learning_challengers_and_unseen_targets_are_chronological():
    rows = [
        [
            i * 86400,
            i * 86400 + 50,
            12 / (2 + i % 5),
            "",
            2 + i % 5,
            i * 86400 + 100,
            f"sid{i}",
            "",
            {"mix": [i + 1, 40, 3, 10, None]},
        ]
        for i in range(45)
    ]
    base = historical_band(rows, 5)[0]
    chosen, evidence = learn(rows, 5, base, historical_band)
    assert set(evidence["candidates"]) == {
        "history",
        "weighted",
        "neighbors",
        "quantile",
        "boosted",
        "ensemble",
    }
    assert (
        evidence["method"] != "history"
        and evidence["candidateMae"] < evidence["baselineMae"]
    )
    assert chosen[0] == base[0] and chosen[2] == base[2]
    assert "mix" in learn(rows, 5, base, historical_band, quota=True)[1]["candidates"]
    assert mix_model(rows)([1, 8, 4, 3, 1]) >= 0
    assert mix_model(rows[:5]) is None
    old = list(score_series(rows, rows[-1][0], rows[-1][1], quota=True))
    rows[-1][2] *= 100
    later = list(score_series(rows, rows[-1][0], rows[-1][1], quota=True))
    assert old[0]["forecast"] == later[0]["forecast"]
    assert old[0]["actual"] != later[0]["actual"]
    assert set(summarize(later)["budgets"]) == {1, 2, 5, 10, 20}
    for row in rows:
        row[5] = 10**12
    assert learn(rows, 5, base, historical_band)[1]["method"] == "history"
    assert list(score_series(rows, rows[-1][0], rows[-1][1])) == [{"sparse": True}]


def test_monitor_requires_bounded_all_machine_filters(store):
    for invalid in (
        {"since": -1},
        {"since": 10**40},
        {"monitor": 1},
        {"section": "map", "since": 100},
        {"since": 1, "monitor": 2},
    ):
        with pytest.raises(ValueError):
            query_options(invalid)
    assert (
        report(store, since=epoch_micros(NOW - timedelta(days=8)), monitor=1)[
            "activity"
        ]
        is None
    )
    json.dumps(report(store), allow_nan=False)


def test_meter_fit_requires_historical_support_and_handles_output_overlap():
    from spend_app.workload_learning import meter_fit, mix_rate

    rows = []
    for i in range(40):
        fresh = (1 + i % 5) * 1000
        rows.append(
            [
                i * 10,
                i * 10 + 1,
                fresh / 1000,
                "",
                4,
                i * 10 + 2,
                str(i),
                "",
                {"mix": [fresh, 100, 0, 81, 19]},
            ]
        )
    assert not meter_fit(rows[:12])["active"]
    learned = meter_fit(rows)
    assert learned["active"] and learned["tested"] == 12
    assert mix_rate(learned["fit"], [5000, 100, 0, 81, 19]) > mix_rate(
        learned["fit"], [1000, 100, 0, 81, 19]
    )
    rows[-1][8]["mix"] = [5000, 100, 0, 100, None]
    folded = mix_model(rows, coefficients=True)
    assert len(folded["weights"]) == 5
    assert mix_rate(folded, [2000, 100, 0, 81, 19]) == mix_rate(
        folded, [2000, 100, 0, 100, None]
    )


def test_autodetection_and_confirmed_worker_duty_are_evidence_based(store):
    _events(store)
    r = report(store, now=NOW + timedelta(minutes=10))
    plan = {**CONFIG, "layout": "coordinated", "workerPct": 90, "agents": 3}
    initial = estimate(r, plan)
    assert (
        initial["basis"]["context"] == "continuing"
        and not initial["basis"]["phaseMatched"]
    )
    assert initial["basis"]["observedWorkerPct"] is None
    runs = [
        {
            **plan,
            "elapsed": 30,
            "end": iso_utc(NOW - timedelta(hours=i)),
            "rates": {},
            "tokens": {"children": 2, "childMinutes": v, "inside": None},
        }
        for i, v in enumerate([15, 30, 55])
    ]
    assert estimate(r, plan, runs)["basis"]["observedWorkerPct"] == 50
    assert estimate(r, plan, runs[:1] * 5)["basis"]["observedWorkerPct"] is None
    assert (
        estimate(r, {**plan, "kind": "review"}, runs)["basis"]["observedWorkerPct"]
        is None
    )


@pytest.mark.parametrize("fault", ["correction", "source", "reset", "gap", "missing"])
def test_incompatible_meter_history_cannot_teach_a_rate(store, fault):
    minutes = 130 if fault == "gap" else 10
    book = {"presets": {}, "completed": []}
    _planner(
        report(store),
        {"action": "start", "config": {**CONFIG, "minutes": minutes}},
        book,
    )
    pending = book["pending"]
    _events(store, minutes)
    with connect(store.database_path) as db:
        if fault == "correction":
            quota(db, NOW + timedelta(minutes=3), 90)
            quota(db, NOW + timedelta(minutes=5), 84)
        if fault == "source":
            quota(db, NOW + timedelta(minutes=4), 84, source="other")
        if fault == "reset":
            quota(
                db,
                NOW + timedelta(minutes=4),
                84,
                resets_at=iso_utc(NOW + timedelta(days=3)),
            )
        db.commit()
    r = report(
        store, now=NOW + timedelta(minutes=minutes), since=epoch_micros(NOW), monitor=1
    )
    if fault == "missing":
        r["activity"].pop("meters")
    assert r["windows"][0]["fresh"] and r["windows"][0]["left"] == 8
    window = observe(pending, r)["windows"][0]
    assert window["broken"] and window["reported"] is window["projected"] is None
    result = finish(pending, r)
    assert not result["rates"] and not result["actuals"]
    assert result["tokens"]["tokens"] > 0


def test_short_sessions_keep_an_idle_tail_without_saving_duplicate_points(store):
    from spend_app.workload_live import _point

    sample = report(store)["choices"][0]["samples"][0]
    path = sample[8]["path"]
    assert len(path) == sample[4] == 3
    assert _point(path, 12.5)[0] < path[-1][0]
    assert _point(path, 15) == _point(path, 55) == path[-1]


def test_each_session_phase_must_earn_its_own_adjustment():
    from spend_app.workload_forecast import _phase

    # Openings are predictable. The continuation shifts after three examples,
    # leaving too few later checks to replace the pooled rate.
    rows = [
        [
            i * 100,
            i * 100 + 1,
            100,
            "",
            5,
            i * 100 + 1,
            str(i),
            "",
            {"opening": 50, **({"continued": 175} if i >= 6 else {})},
        ]
        for i in range(10)
    ]
    rates, _, ok = _phase(rows, "fresh", 6, [80, 100, 120])
    assert ok and rates == [65, 87.5, 97.5]
    assert not _phase(rows, "continuing", 6, [80, 100, 120])[-1]


def test_coarse_allowance_needs_room_for_rounding_in_replay_and_desktop(store):
    r = report(store)
    r["windows"][0]["left"] = 16.5
    f = estimate(r, CONFIG)
    assert f["risk"] == "unknown" and f["windows"][0]["marginLimited"]
    r["windows"][0]["left"] = 17
    assert estimate(r, CONFIG)["risk"] == "lower"
    samples = [[i * 100, i * 100 + 1, 3, "", 4, i * 100 + 1] for i in range(9)]
    samples[-1][4] = 3
    one = next(score_series(samples, 800, 900, quota=True))
    assert one["budgets"][1] == "unknown" and one["budgets"][2] == "fits"
    samples[0][2] = 2.5
    assert next(score_series(samples, 800, 900, quota=True))["budgets"][1] == "fits"


def test_exhausted_reading_still_warns_when_attribution_breaks(store):
    book = {"presets": {}, "completed": []}
    _planner(report(store), {"action": "start", "config": CONFIG}, book)
    _events(store)
    with connect(store.database_path) as db:
        quota(db, NOW + timedelta(minutes=11), 100, source="different")
        db.commit()
    r = report(
        store, now=NOW + timedelta(minutes=11), since=epoch_micros(NOW), monitor=1
    )
    live = observe(book["pending"], r)
    w = live["windows"][0]
    assert live["warning"] and w["risk"] == "exhausted"
    assert w["broken"] and w["reported"] is None
    assert finish(book["pending"], r)["rates"] == {}


def test_late_imports_are_not_counted_as_continuing_activity():
    rows = [
        [
            i * 100,
            i * 100 + 1,
            150,
            "",
            4,
            i * 100 + 1,
            str(i),
            "",
            {"path": [[20, 1, None], [40, 2, None], [50, 3, None]]},
        ]
        for i in range(6)
    ]
    observations = [(5, {"tokens": 20}), (10, {"tokens": 30}), (15, {"tokens": 35})]
    cases = list(score_series(rows, 500, 600, prefixes={"5": (30, 50, observations)}))
    assert cases[0]["continued"] == [5, 10]
    summary = summarize(cases)
    assert summary[10]["laterActivity"]["updated"]["count"] == 1
    assert "laterActivity" not in summary[15]


def test_early_stops_cannot_collapse_the_upper_estimate():
    stopped = [[[100, 1, 90]]] * 12
    continuing = [
        [[110, 1, 90], [110, 1, 90], [110 + (i + 1) * 100, 2, 90]] for i in range(8)
    ]
    inputs = {"tokens": 100, "events": 1, "cachePct": 90}
    paths = stopped + continuing
    assert live_tokens([1, 2, 3], inputs, 5, 30, paths)[0] == [100, 100, 900]
    assert live_tokens([1, 2, 3], inputs, 10, 30, paths)[0] == [100, 100, 800]
    assert live_tokens([1, 2, 3], inputs, 10, 30, stopped)[0] == [100] * 3


def test_quota_challenger_has_ten_checks_after_selection():
    rows = [
        [i * 100, i * 100 + 1, 12 / (2 + i % 5), "", 2 + i % 5, i * 100 + 1]
        for i in range(26)
    ]
    for size in (25, 26):
        prior = rows[:size]
        base = historical_band(prior, 4, quota=True)[0]
        _, model = learn(prior, 4, base, historical_band, quota=True)
        if size == 25:
            assert model["method"] == "history" and "holdout" not in model
        else:
            assert model["holdout"] == 10 and model["checks"] == 16


def _plan_history():
    tokens, rates = [], []
    for i in range(35):
        start = NOW.timestamp() - (35 - i) * 43200
        sid = f"session-{i}"
        units, rate = 2 + i % 5, 1 + i % 5
        end = start + units * 300
        tokens.append([start, end, 12000 / units, "high", units, end + 900, sid, ""])
        mix = [rate * 1000, 100, 0, 81, 19]
        rates.append([start, end, rate, "", 4, end + 900, sid, "", {"mix": mix}])
    return {
        "generatedAt": iso_utc(NOW),
        "scope": "all-computers",
        "choices": [
            {
                "provider": "grok",
                "model": "flat",
                "samples": tokens,
                "rates": {"weekly": rates},
            }
        ],
        "windows": [
            {
                "provider": "grok",
                "limit": "weekly",
                "left": 80,
                "fresh": True,
                "series": "meter",
                "reset": iso_utc(NOW + timedelta(days=1)),
            }
        ],
    }


def test_changed_plans_reuse_only_training_and_return_independent_results(monkeypatch):
    report = _plan_history()
    cache = forecast._cached_training
    cache.cache_clear()
    first = estimate(report, CONFIG)
    window = first["windows"][0]
    assert first["basis"]["model"]["method"] != "history" and window["mix"]["active"]
    original = deepcopy(first)
    first["basis"]["model"]["candidates"].clear()
    first["backtest"].clear()
    window["backtest"].clear()
    window["modelFit"]["candidates"].clear()
    window["mix"]["fit"]["weights"].clear()
    assert estimate(report, CONFIG) == original
    revised = {**CONFIG, "minutes": 15, "agents": 3}
    with monkeypatch.context() as m:
        m.setattr(forecast, "_meter_curve", lambda _: pytest.fail("refitted meter"))
        edited = estimate(deepcopy(report), revised)
    assert edited["range"] != original["range"]
    assert edited["windows"][0]["range"] != original["windows"][0]["range"]
    assert cache.cache_info().misses == 2 and cache.cache_info().hits == 4
    cache.cache_clear()
    assert estimate(report, revised) == edited
    report["generatedAt"] = iso_utc(NOW - timedelta(hours=11))
    report["choices"][0]["activeContexts"] = 1
    recent = estimate(report, revised)
    assert recent["recentSamples"] == 1 and edited["recentSamples"] == 0
    assert recent["basis"]["context"] == "continuing"
    assert cache.cache_info().misses == 2


def test_cached_fits_share_no_mutable_state_even_between_internal_callers():
    item = _plan_history()["choices"][0]

    def read():
        return (
            forecast._training(item["samples"]),
            forecast._training(item["rates"]["weekly"], quota=True),
        )

    def mutable_ids(value):
        if isinstance(value, (dict, list)):
            yield id(value)
        if isinstance(value, (Mapping, tuple, list)):
            for child in value.values() if isinstance(value, Mapping) else value:
                yield from mutable_ids(child)

    first, second = read(), read()
    assert first[0][0].curves and first[1][2]["active"] and first[1][3]
    assert set(mutable_ids(first)).isdisjoint(mutable_ids(second))


def test_training_uses_exact_ordered_evidence_and_anonymous_session_groups(monkeypatch):
    report = _plan_history()
    item = report["choices"][0]
    rows = item["rates"]["weekly"]
    cache = forecast._cached_training
    cache.cache_clear()

    def check(expected_misses, labels=None):
        result = estimate(report, CONFIG, labels=labels)
        assert cache.cache_info().misses == expected_misses
        # Compare to fresh training directly on the original, unprojected rows.
        with monkeypatch.context() as m:
            m.setattr(forecast, "_training", forecast._train)
            assert estimate(report, CONFIG, labels=labels) == result
        return result

    check(2)
    rows[2][2] = math.nextafter(rows[2][2], math.inf)
    check(3)
    rows[5][5] = NOW.timestamp()
    check(4)
    rows[4][8]["mix"][4] = None
    check(5)
    rows[4], rows[5] = rows[5], rows[4]
    check(6)
    labels = {r[6]: "swarm" for r in rows}
    assert check(7, labels)["windows"][0]["kindMatched"]
    rows[-1][6] = rows[-2][6]
    check(8, labels)
    for row in rows:
        row[6] = "renamed-" + row[6]
        labels[row[6]] = "swarm"
    check(8, labels)
    labels[rows[0][6]] = "review"
    check(9, labels)
    item["samples"][0][3] = "medium"
    check(10, labels)
    # Distinguish integer zero, floating zero and its sign in the exact key.
    rows[1][8]["mix"][2] = 0.0
    check(11, labels)
    rows[1][8]["mix"][2] = -0.0
    check(12, labels)
    assert cache.cache_info().currsize <= 8


def test_warm_history_rescores_live_limits_suggestions_and_tracked_runs():
    report = _plan_history()
    lane = report["windows"][0]
    pooled = estimate(report, CONFIG)
    assert pooled["risk"] == "lower"
    lane["left"] = 3
    warning = estimate(report, CONFIG)
    assert warning["risk"] == "high" and warning["suggestion"]
    for change in ({"left": None}, {"fresh": False}, {"reset": iso_utc(NOW)}):
        result = estimate({**report, "windows": [{**lane, **change}]}, CONFIG)
        assert result["risk"] == "unknown" and result["suggestion"] is None
    assert estimate({**report, "hubCached": True}, CONFIG)["risk"] == "unknown"
    lane["left"] = 80
    runs = [
        {
            **CONFIG,
            "end": iso_utc(NOW - timedelta(hours=i)),
            "rates": {"weekly": 7},
            "series": {"weekly": "meter"},
            "actuals": [],
        }
        for i in range(3)
    ]
    tuned = estimate(report, CONFIG, runs)["windows"][0]
    assert tuned["tuned"] and tuned["range"] == [7, 7, 7]
    assert tuned["backtest"]["tested"] == 0
    runs[0]["rates"]["weekly"] = 9
    assert estimate(report, CONFIG, runs)["windows"][0]["range"] == [7, 7, 9]
    assert estimate(report, CONFIG) == pooled
