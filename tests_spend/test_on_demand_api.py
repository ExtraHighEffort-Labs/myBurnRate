"""Synthetic local collection continues without the dashboard object."""

import asyncio
import threading
import weakref
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from starlette.responses import JSONResponse

from spend_app import api, local_access, schema_handoff, service
from spend_app.on_demand import OnDemandAPI
from tests_spend.test_runtime_lifecycle import settings_for


@pytest.fixture
def local(tmp_path, isolated_home, monkeypatch):
    for name in ("CENTRAL_SERVER", "CLOUD_SERVER", "ON_DEMAND_API", "DEMO"):
        monkeypatch.delenv(f"BURNRATE_{name}", raising=False)
    monkeypatch.setenv("BURNRATE_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(isolated_home))
    monkeypatch.setenv("LOCALAPPDATA", str(isolated_home))
    monkeypatch.setattr(local_access, "ensure_local_key", lambda db: "synthetic-owner")
    monkeypatch.setattr("spend_app.on_demand.trim_windows_working_set", lambda: None)
    return settings_for(tmp_path)


AUTH = {"Authorization": "Bearer synthetic-owner"}
HINT = {**AUTH, "X-BURNRATE-View": "dashboard"}


def test_only_windows_desktop_default_service_uses_lazy_routes(local, monkeypatch):
    monkeypatch.setattr(service, "sys", SimpleNamespace(platform="win32"))
    assert service._on_demand_enabled("127.0.0.1", service.DEFAULT_APP)
    assert not service._on_demand_enabled("0.0.0.0", service.DEFAULT_APP)
    assert not service._on_demand_enabled("localhost", "custom:app")
    for var, value in (
        ("CLOUD_SERVER", "true"),
        ("CENTRAL_SERVER", "1"),
        ("ON_DEMAND_API", "0"),
    ):
        with monkeypatch.context() as m:
            m.setenv("BURNRATE_" + var, value)
            assert not service._on_demand_enabled("127.0.0.1", service.DEFAULT_APP)
    monkeypatch.setattr(service, "sys", SimpleNamespace(platform="linux"))
    assert not service._on_demand_enabled("127.0.0.1", service.DEFAULT_APP)
    assert isinstance(api.create_app(local, enable_scheduler=False), FastAPI)
    monkeypatch.setenv("BURNRATE_CENTRAL_SERVER", "true")
    assert isinstance(
        api.create_app(local, enable_scheduler=False, on_demand=True), FastAPI
    )


def test_resident_endpoints_use_the_same_boundary_and_leave_dashboard_cold(local):
    async def run():
        service_app = api.create_app(local, enable_scheduler=False, on_demand=True)
        dashboard = service_app.state.dashboard
        async with (
            service_app.router.lifespan_context(service_app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=service_app),
                base_url="http://127.0.0.1",
            ) as c,
        ):
            assert (await c.get("/healthz")).json() == {"status": "ok"}
            info = await c.get("/api/hub/info")
            assert info.headers["x-burnrate-protocol"] == str(api.HUB_PROTOCOL_VERSION)
            assert info.headers["x-frame-options"] == "DENY"
            probe = "/healthz?supervisor=1"
            denied = await c.get(probe, headers={"X-BURNRATE-View": "dashboard"})
            assert denied.status_code == 401 and "pid" not in denied.json()
            assert (await c.get(probe, headers=AUTH)).json()[
                "collectorEnabled"
            ] is False
            assert (await c.get("/api/spend/usage")).status_code == 401
            assert (
                await c.get("/healthz", headers={"Host": "foreign.invalid"})
            ).status_code == 403
            for path in ("/api/spend/hud?machine=all", "/api/setup/notifications"):
                assert (await c.get(path)).status_code == 401
                result = await c.get(path, headers=AUTH)
                assert result.status_code == 200
                assert result.headers["cache-control"] == "no-store"
            assert not dashboard.loaded and dashboard._loading is None
            assert (await c.get("/healthz?supervisor=oops")).status_code == 422
            assert dashboard.loaded

    asyncio.run(run())


def test_one_collector_survives_repeated_dashboard_generations(local, monkeypatch):
    calls = []
    scheduler = SimpleNamespace(
        start=lambda: calls.append("start"),
        shutdown=lambda **kw: calls.append("stop"),
        modify_job=lambda job_id, **kw: calls.append(job_id),
        cadence=SimpleNamespace(request_refresh=lambda: calls.append("force")),
    )
    engines = []
    evictions = []
    monkeypatch.setattr("spend_app.aggregate.evict_database_memo", evictions.append)
    monkeypatch.setattr(
        "spend_app.plans_value_store.evict_plans_value_cache", evictions.append
    )

    def create(_settings, pricing, **kw):
        engines.append(pricing)
        return scheduler

    monkeypatch.setattr(api, "create_scheduler", create)

    async def run():
        app = api.create_app(local, on_demand=True)
        demand = app.state.dashboard
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
            ) as c,
        ):
            result = await c.get("/healthz?supervisor=1", headers=HINT)
            assert result.json()["collectorEnabled"]
            assert demand._loading is not None or demand.loaded
            first = await c.get("/api/spend/usage?period=today", headers=AUTH)
            assert first.status_code == 200 and "total" in first.json()
            assert demand.loaded
            old = weakref.ref(demand._app)
            assert demand._app.state.collector is app.state.collector
            demand._cancel_idle()
            demand._release()
            assert not demand.loaded and not scheduler.dashboard_ready.is_set()
            await demand._reclaiming
            assert evictions == [local.database_path] * 2
            assert old() is None
            # An ordinary tray poll must not restart the routes.
            assert (
                await c.get("/api/spend/hud?machine=all", headers=AUTH)
            ).status_code == 200
            assert not demand.loaded
            app.state.collector.collect_now()
            assert calls[-3:] == ["force", "local-ingest", "quota-poll"]
            again = await c.get("/api/spend/usage?period=today", headers=AUTH)
            assert again.json()["total"] == first.json()["total"]
            assert demand.loaded and demand._app is not old()
            assert demand._app.state.collector.pricing is engines[0]
            assert app.state.scheduler is scheduler
            assert len(engines) == calls.count("start") == 1
        assert calls.count("stop") == 1
        assert not demand.loaded and demand._idle is None

    asyncio.run(run())


def test_cold_schema_handoff_precedes_route_construction(local, monkeypatch):
    app = api.create_app(local, on_demand=True, enable_scheduler=False)
    monkeypatch.setattr(schema_handoff, "is_upgraded", lambda *_args: True)

    async def run():
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
            ) as c,
        ):
            for path in ("/api/spend/usage", "/api/spend/hud", "/api/hub/info"):
                result = await c.get(path, headers=AUTH)
                assert (
                    result.status_code == 503
                    and result.json()["error"]["code"] == "APP-904"
                )
            assert (await c.get("/healthz")).status_code == 200
            assert not app.state.dashboard.loaded

    asyncio.run(run())


async def no_resident(_request):
    return None


async def ignore(*_args):
    return None


SCOPE = {"type": "http", "method": "GET", "path": "/synthetic", "headers": []}


def test_cancelled_cold_waiter_and_stream_do_not_duplicate_or_evict_routes(monkeypatch):
    started, ready = threading.Event(), threading.Event()
    builds = []
    monkeypatch.setattr(OnDemandAPI, "_reclaim", lambda _demand: None)

    async def run():
        entered, resume = asyncio.Event(), asyncio.Event()

        async def streaming(scope, receive, send):
            entered.set()
            await resume.wait()

        def build():
            started.set()
            builds.append(1)
            assert ready.wait(5)
            return streaming

        demand = OnDemandAPI(build, no_resident, idle_seconds=0)
        first = asyncio.create_task(demand(SCOPE, ignore, ignore))
        try:
            assert await asyncio.to_thread(started.wait, 5)
            second = asyncio.create_task(demand(SCOPE, ignore, ignore))
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
        finally:
            ready.set()
        await asyncio.wait_for(entered.wait(), 5)
        demand._release()
        assert demand.loaded and demand._idle is None and builds == [1]
        resume.set()
        await second
        for _ in range(3):
            await asyncio.sleep(0)
        assert not demand.loaded
        await demand.close()

    asyncio.run(run())


def test_route_failure_is_retryable_without_replaying_the_request():
    attempts, sends = [], []

    def build():
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("synthetic failure")
        return JSONResponse({"ok": True})

    async def send(event):
        if event["type"] == "http.response.start":
            sends.append(event["status"])

    async def run():
        demand = OnDemandAPI(build, no_resident)
        await demand(SCOPE, ignore, send)
        await demand(SCOPE, ignore, send)
        await demand.close()
        await demand(SCOPE, ignore, send)
        assert sends == [503, 200, 503] and len(attempts) == 2

    asyncio.run(run())


def test_idle_disables_only_prewarming_and_keeps_sync_and_collection(
    local, monkeypatch
):
    from spend_app import freshness, scheduler
    from tests_spend.test_cadence import _quiet_scheduler_parts, _recording_sources

    _quiet_scheduler_parts(monkeypatch)
    passes = _recording_sources(monkeypatch)
    syncs, warms = [], []
    monkeypatch.delenv("BURNRATE_COLLECTOR_PROCESS", raising=False)
    monkeypatch.delenv("BURNRATE_USAGE_ONLY", raising=False)
    monkeypatch.setenv("BURNRATE_SUMMARY_PREWARM", "1")
    monkeypatch.setattr("spend_app.collector._trim_process_memory", lambda: None)
    monkeypatch.setattr(
        "spend_app.setup_wizard.maybe_run_configured_spoke_sync",
        lambda settings, pricing: syncs.append(pricing),
    )
    monkeypatch.setattr(
        scheduler, "recently_requested_summaries", lambda: [("1d", "all")]
    )
    monkeypatch.setattr(
        scheduler, "aggregate_summary_cached", lambda **kw: warms.append(kw)
    )
    monkeypatch.setattr(
        "spend_app.source_signals.SourceSignals.take_changes", lambda *_a: set()
    )

    app = api.create_app(local, on_demand=True)
    control = app.state.collector
    jobs = control.scheduler
    try:
        tick = jobs.get_job("local-ingest").func
        tick()
        assert len(passes) == 1 and passes[0]
        assert jobs.get_job("summary-prewarm") is None
        jobs.dashboard_ready.set()
        tick()
        pending = jobs.get_job("summary-prewarm")
        assert pending is not None
        jobs.dashboard_ready.clear()
        pending.func()
        assert not warms
        tick()
        assert syncs == [control.pricing] * 3 and len(passes) == 3
        assert not app.state.dashboard.loaded
    finally:
        jobs.shutdown(wait=False)
        freshness.reset_state()


def test_shutdown_during_route_creation_discards_unpublished_application(monkeypatch):
    started, finish = threading.Event(), threading.Event()

    def build():
        started.set()
        assert finish.wait(5)
        return JSONResponse({"ok": True})

    async def run():
        dashboard = OnDemandAPI(build, no_resident)
        dashboard.prepare()
        try:
            assert await asyncio.to_thread(started.wait, 5)
            closing = asyncio.create_task(dashboard.close())
            await asyncio.sleep(0)
        finally:
            finish.set()
        await closing
        assert not dashboard.loaded and not dashboard.ready.is_set()
        dashboard.prepare()
        assert dashboard._loading is None

    asyncio.run(run())
