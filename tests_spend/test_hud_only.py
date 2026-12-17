"""The HUD API endpoints and spoke/hub caching behavior."""

from __future__ import annotations

import json
import secrets
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

from spend_app import auth_model, sync as sync_module
from spend_app.api import HUD_HUB_STALE_SECONDS, create_app
from spend_app.config import Settings
from spend_app.db import connect, initialize
from spend_app.setup_wizard import write_setup_state
from tests_spend.local_client_fixture import local_client

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 10, 22, 16, tzinfo=UTC)


def _spoke(tmp_path: Path, monkeypatch, hub, *, owner_session: str = "synthetic-owner-session",
           db_name: str = "hud.db") -> Settings:
    settings = Settings(database_path=tmp_path / db_name, pricing_path=ROOT / "pricing",
                        anthropic_admin_key=None, openai_admin_key=None, timezone="UTC",
                        cache_hit_threshold=0.75, over_routing_token_ceiling=40000)
    initialize(settings.database_path)
    from spend_app.connection_secrets import publish_spoke_credentials
    def _apply(_conn, st):
        st["role"] = "spoke"
        st["spokeConfig"] = {**st.get("spokeConfig", {}), "enabled": True, "hubUrl": "https://hub.test"}
    publish_spoke_credentials(
        settings.database_path,
        machine_token="spoke-token",
        owner_session=owner_session,
        apply_state=_apply,
    )
    monkeypatch.setitem(sync_module._HUB_TEST_CLIENTS, "https://hub.test", hub)
    sync_module.clear_hub_proxy_cache()
    return settings


class FakeResponse:
    def __init__(self, body: dict, status_code: int = 200) -> None:
        self._body = body
        self.status_code = status_code

    def json(self) -> dict:
        return json.loads(json.dumps(self._body))


def _wait_for_hub_renewal(deadline_s: float = 5) -> None:
    deadline = time.monotonic() + deadline_s
    while sync_module._HUB_PROXY_RENEWING and time.monotonic() < deadline:
        time.sleep(0.01)


def test_cloud_usage_all_ranges_and_tray_share_one_download_per_minute(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace
    from spend_app import cloud_views
    from spend_app.setup_wizard import read_setup_state

    clock = [200.0]
    monkeypatch.setattr(cloud_views, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    calls = []
    periods = ("today", "week", "month", "all")

    class Cloud:
        def get(self, path, params=None, headers=None):
            calls.append((path, params))
            if len(calls) == 3:
                return FakeResponse({}, 503)
            if len(calls) == 4:
                return FakeResponse({}, 401)
            scope = params["machine"]
            common = {"selectedMachine": scope, "read": len(calls)}
            return FakeResponse({
                "version": 1, "machine": scope, "hud": common, "hudUsage": common,
                "usage": {p: dict(common, machine=scope, period=p) for p in periods},
                "summaries": {w: dict(common, window={"key": w}) for w in cloud_views.WINDOWS},
            })

    settings = _spoke(tmp_path, monkeypatch, Cloud(), owner_session=secrets.token_hex(32))
    with connect(settings.database_path) as db:
        state = read_setup_state(db)
        state["spokeConfig"]["hubMode"] = "cloud"
        write_setup_state(db, state)

    def fetch(period):
        return sync_module.fetch_from_configured_hub(
            settings, "/api/spend/usage", {"period": period}, ttl_seconds=10, max_fallback_seconds=300)

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert [r["period"] for r in pool.map(fetch, periods)] == list(periods)
    for delta in (1, 15, 30, 45, 59.99):
        clock[0] = 200 + delta
        sync_module.expire_hub_proxy_cache()  # collector just pushed a new event
        for route in ("/api/spend/hud", "/api/spend/hud/usage"):
            assert sync_module.fetch_from_configured_hub(settings, route, stale_seconds=300)["read"] == 1
        for window in cloud_views.WINDOWS:
            data = sync_module.fetch_from_configured_hub(settings, "/api/spend/summary",
                                                        {"window": window, "tool": "all"})
            assert data["window"]["key"] == window and data["read"] == 1
    assert calls == [(cloud_views.SNAPSHOT_PATH, {"machine": "all"})]
    clock[0] = 260
    assert fetch("month")["read"] == 2
    clock[0] = 320
    assert fetch("all")["hubCached"]
    assert fetch("today")["hubCacheAgeSeconds"] == 60
    assert len(calls) == 3
    clock[0] = 380
    assert fetch("week") is None
    assert fetch("today") is None
    assert len(calls) == 4


def test_cloud_tracker_and_server_use_one_authenticated_report_for_standard_views(tmp_path, monkeypatch):
    from spend_app.cloud_views import SNAPSHOT_PATH, WINDOWS
    from spend_app.setup_wizard import read_setup_state
    from tests_spend.test_cloud_phase2_api_isolation import HEADERS, _make_cloud, _register_user, _sample_push

    server, _, _, mailer, _ = _make_cloud(tmp_path)
    calls = []
    with server:
        account = _register_user(server, mailer, "test@example.com", "examplepassword1111", "PC", "user-pc-0001")
        assert server.post("/api/sync/push", json=_sample_push("new-1"),
                           headers={**HEADERS, "Authorization": f"Bearer {account['machineToken']}"}).is_success
        server.event_hooks["request"].append(lambda request: calls.append(request.url.path))
        settings = _spoke(tmp_path, monkeypatch, server, owner_session=account["sessionToken"])
        with connect(settings.database_path) as db:
            state = read_setup_state(db)
            state["spokeConfig"]["hubMode"] = "cloud"
            write_setup_state(db, state)
        app = create_app(settings, enable_scheduler=False)
        with local_client(app, settings.database_path) as tracker:
            for period in ("today", "week", "month", "all"):
                data = tracker.get("/api/spend/usage", params={"period": period}).json()
                assert data["period"] == period and data["total"]["tokens"] == 1250
                assert data["scope"] == "all-computers"
            for win in WINDOWS:
                data = tracker.get("/api/spend/summary", params={"window": win, "hub_only": "true"}).json()
                assert data["window"]["key"] == win and data["selectedMachine"] == "all"
            assert tracker.get("/api/spend/hud").json()["scope"] == "all-computers"
            assert tracker.get("/api/spend/hud/usage").json()["navigation"]["todayTokens"] == 1250
    assert calls == [SNAPSHOT_PATH]


@pytest.mark.parametrize("status", [404, 405, 413])
def test_older_cloud_uses_individual_reads_without_reprobing_every_range(tmp_path, monkeypatch, status):
    from spend_app import cloud_views
    from spend_app.setup_wizard import read_setup_state

    calls = []

    class OlderCloud:
        def get(self, path, params=None, headers=None):
            calls.append(path)
            if path == cloud_views.SNAPSHOT_PATH:
                return FakeResponse({}, status)
            return FakeResponse({"period": params["period"]})

    settings = _spoke(tmp_path, monkeypatch, OlderCloud(), owner_session=secrets.token_hex(32))
    with connect(settings.database_path) as db:
        state = read_setup_state(db)
        state["spokeConfig"]["hubMode"] = "cloud"
        write_setup_state(db, state)
    path = "/api/spend/usage"
    for period in ("today", "all"):
        result = sync_module.fetch_from_configured_hub(settings, path, {"period": period})
        assert result["period"] == period
    assert calls == [cloud_views.SNAPSHOT_PATH, path, path]


@pytest.mark.parametrize("path", ["/api/spend/usage", "/api/spend/summary"])
def test_range_preview_and_click_share_a_read_until_expired(tmp_path, monkeypatch, path):
    from concurrent.futures import Future, ThreadPoolExecutor

    entered = threading.Event()
    joined = threading.Event()
    release = threading.Event()
    calls = []

    class Read(Future):
        def result(self, timeout=None):
            joined.set()
            return super().result(timeout)

    class SlowHub:
        def get(self, path, params=None, headers=None):
            calls.append(path)
            number = len(calls)
            if number == 1:
                entered.set()
                release.wait(5)
            return FakeResponse({"read": number})

    settings = _spoke(tmp_path, monkeypatch, SlowHub())
    monkeypatch.setattr(sync_module, "Future", Read)

    def fetch():
        return sync_module.fetch_from_configured_hub(settings, path, ttl_seconds=60)

    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            preview = pool.submit(fetch)
            assert entered.wait(5)
            click = pool.submit(fetch)
            assert joined.wait(5)
            assert calls == [path]
            sync_module.expire_hub_proxy_cache()
            assert fetch() == {"read": 2}
        finally:
            release.set()
        assert preview.result() == click.result() == {"read": 1}
    assert fetch() == {"read": 2}
    assert calls == [path, path]
    assert not sync_module._HUB_RANGE_READS


def test_spoke_hud_serves_the_last_hub_copy_while_renewing_it(tmp_path, monkeypatch):
    calls = []
    release = threading.Event()

    class SlowHub:
        def get(self, path, params=None, headers=None):
            calls.append(path)
            if len(calls) > 1:
                release.wait(5)
            return FakeResponse({"capacity": [], "read": len(calls)})

    settings = _spoke(tmp_path, monkeypatch, SlowHub())
    fetch = sync_module.fetch_from_configured_hub
    # A cold HUD read does not wait on the Hub. The copy fills in the background.
    started = time.monotonic()
    assert fetch(settings, "/api/spend/hud", stale_seconds=300) is None
    assert time.monotonic() - started < 1
    _wait_for_hub_renewal()
    assert fetch(settings, "/api/spend/hud", stale_seconds=300)["read"] == 1
    started = time.monotonic()
    # The copy is past its TTL: it is served at once while the Hub is slow.
    assert fetch(settings, "/api/spend/hud", ttl_seconds=0, stale_seconds=300)["read"] == 1
    assert fetch(settings, "/api/spend/hud", ttl_seconds=0, stale_seconds=300)["read"] == 1
    assert time.monotonic() - started < 1
    release.set()
    _wait_for_hub_renewal()
    assert len(calls) == 2, "one background read renews the copy"
    assert fetch(settings, "/api/spend/hud", ttl_seconds=60, stale_seconds=300)["read"] == 2


def test_failed_background_quota_read_marks_only_the_retained_copy_until_recovery(tmp_path, monkeypatch):
    from spend_app.wealthfront_window import DesktopBridge
    from tests_spend.test_wealthfront_host import ProfileRecordingClient

    replies = iter([
        FakeResponse({"capacity": [], "read": 1, "lastIngestAgeSeconds": 50}),
        FakeResponse({}, 503),
        FakeResponse({"capacity": [], "read": 2}),
    ])

    class Hub:
        def get(self, path, params=None, headers=None):
            return next(replies)

    config = _spoke(tmp_path, monkeypatch, Hub())
    fetch = sync_module.fetch_from_configured_hub
    original = fetch(config, "/api/spend/hud")
    fetch(config, "/api/spend/hud", ttl_seconds=0, stale_seconds=300)
    _wait_for_hub_renewal()
    client = ProfileRecordingClient()
    bridge = DesktopBridge(client)
    client.hud = fetch(config, "/api/spend/hud", stale_seconds=300)
    _wait_for_hub_renewal()
    assert not original.get("hubCached")
    assert client.hud["read"] == 1 and client.hud["hubCached"]
    assert client.hud["lastIngestAgeSeconds"] == 50 + client.hud["hubCacheAgeSeconds"]
    assert bridge.fetch_usage("today", "all")["report"]["quotaStatus"] == "stale"
    client.hud = fetch(config, "/api/spend/hud", stale_seconds=300)
    assert client.hud["read"] == 2 and not client.hud.get("hubCached")
    assert bridge.fetch_usage("month", "all", from_switch=True)["report"]["quotaStatus"] == "fresh"


def test_a_hung_hub_does_not_block_a_hud_fetch(tmp_path, monkeypatch):
    started_read = threading.Event()
    release = threading.Event()

    class HungHub:
        def get(self, path, params=None, headers=None):
            started_read.set()
            release.wait(5)
            return FakeResponse({"capacity": [], "read": 1})

    settings = _spoke(tmp_path, monkeypatch, HungHub())
    fetch = sync_module.fetch_from_configured_hub
    started = time.monotonic()
    assert fetch(settings, "/api/spend/hud/usage", stale_seconds=300) is None
    assert time.monotonic() - started < 1
    assert started_read.wait(5)
    release.set()
    _wait_for_hub_renewal()
    assert fetch(settings, "/api/spend/hud/usage", stale_seconds=300)["read"] == 1


def test_spoke_sync_keeps_the_last_hub_copy(tmp_path, monkeypatch):
    release = threading.Event()
    primed = False

    class Hub:
        def get(self, path, params=None, headers=None):
            nonlocal primed
            if primed:
                release.wait(5)
                return FakeResponse({}, status_code=503)
            primed = True
            return FakeResponse({"capacity": [], "read": 1})

        def post(self, path, json=None, headers=None):
            return FakeResponse({"ok": True, "eventsWritten": 0})

    settings = _spoke(tmp_path, monkeypatch, Hub())
    fetch = sync_module.fetch_from_configured_hub
    assert fetch(settings, "/api/spend/hud/usage")["read"] == 1
    from spend_app.pricing import PricingEngine
    from spend_app.setup_wizard import maybe_run_configured_spoke_sync

    result = maybe_run_configured_spoke_sync(settings, PricingEngine.load(settings.pricing_path))
    assert result is not None and result.get("ok") is True
    started = time.monotonic()
    body = fetch(settings, "/api/spend/hud/usage", stale_seconds=300)
    assert time.monotonic() - started < 1
    assert body["read"] == 1
    release.set()
    _wait_for_hub_renewal()


def test_expired_hub_copy_still_covers_a_failed_hub_read(tmp_path, monkeypatch):
    responses = [FakeResponse({"capacity": [], "read": 1}), FakeResponse({}, status_code=503)]

    class FlakyHub:
        def get(self, path, params=None, headers=None):
            return responses.pop(0)

    settings = _spoke(tmp_path, monkeypatch, FlakyHub())
    fetch = sync_module.fetch_from_configured_hub
    assert fetch(settings, "/api/spend/hud")["read"] == 1
    # New local data expires the copy; the next read goes to the Hub, and a
    # failed read falls back to the last copy instead of a local-only view.
    sync_module.expire_hub_proxy_cache()
    assert fetch(settings, "/api/spend/hud")["read"] == 1
    assert not responses


def test_stale_hub_copy_past_stale_seconds_is_not_served_on_recovery_or_failure(tmp_path, monkeypatch):
    responses = [
        FakeResponse({"capacity": [], "providers": [], "agents": [], "machines": [], "read": 1}),
        FakeResponse({"capacity": [], "providers": [], "agents": [], "machines": [], "read": 2}),
        FakeResponse({}, status_code=503),
        FakeResponse({}, status_code=503),
    ]
    calls = []

    class Hub:
        def get(self, path, params=None, headers=None):
            calls.append(path)
            return responses.pop(0)

    session = f"synthetic-stale-{secrets.token_hex(8)}"
    settings = _spoke(tmp_path, monkeypatch, Hub(), owner_session=session)
    try:
        fetch = sync_module.fetch_from_configured_hub
        # Prime the cache synchronously.
        first = fetch(settings, "/api/spend/hud", {"machine": "all"}, ttl_seconds=60)
        assert first is not None and first["read"] == 1
        assert fetch(settings, "/api/spend/hud", {"machine": "all"},
                     ttl_seconds=HUD_HUB_STALE_SECONDS * 2, stale_seconds=HUD_HUB_STALE_SECONDS)["read"] == 1

        def age_cache_past_stale_limit():
            with sync_module._HUB_PROXY_LOCK:
                for key, (fetched_at, payload, fresh) in list(sync_module._HUB_PROXY_CACHE.items()):
                    sync_module._HUB_PROXY_CACHE[key] = (
                        fetched_at - HUD_HUB_STALE_SECONDS - 1,
                        payload,
                        fresh,
                    )

        # Past stale_seconds, even a large ttl_seconds does not serve the stale copy;
        # the hub is queried synchronously and the fresh copy is returned.
        age_cache_past_stale_limit()
        second = fetch(settings, "/api/spend/hud", {"machine": "all"},
                       ttl_seconds=HUD_HUB_STALE_SECONDS * 2, stale_seconds=HUD_HUB_STALE_SECONDS)
        assert second is not None and second["read"] == 2
        assert len(calls) == 2

        # Past stale_seconds, if the hub fails with 503, the stale copy is never served.
        age_cache_past_stale_limit()
        failed = fetch(settings, "/api/spend/hud", {"machine": "all"},
                       ttl_seconds=60, stale_seconds=HUD_HUB_STALE_SECONDS)
        assert failed is None
        assert len(calls) == 3

        # Through the /api/spend/hud endpoint, an aged-out copy + 503 falls back to local-only.
        app = create_app(settings, enable_scheduler=False, now=NOW)
        with local_client(app, settings.database_path) as client:
            hud_res = client.get("/api/spend/hud", params={"machine": "all"})
            assert hud_res.status_code == 200
            assert hud_res.json()["scope"] == "local-fallback"
            assert not responses
    finally:
        sync_module.clear_hub_proxy_cache()


@pytest.mark.parametrize("status_code", [401, 403])
def test_hub_auth_rejection_empties_only_that_credentials_proxy_cache(tmp_path, monkeypatch, status_code):
    victim_token = f"synthetic-victim-{status_code}-{secrets.token_hex(8)}"
    other_token = f"synthetic-other-{status_code}-{secrets.token_hex(8)}"
    victim_digest = auth_model.digest(victim_token)
    other_digest = auth_model.digest(other_token)
    reject_next = {"flag": False}
    hub_calls = []

    class Hub:
        def get(self, path, params=None, headers=None):
            auth = (headers or {}).get("Authorization", "")
            hub_calls.append((path, auth))
            if reject_next["flag"] and auth == f"Bearer {victim_token}":
                return FakeResponse({}, status_code=status_code)
            return FakeResponse({"capacity": [], "path": path, "auth": auth})

    hub = Hub()
    victim_settings = _spoke(tmp_path, monkeypatch, hub, owner_session=victim_token, db_name="victim.db")
    # Configure second spoke with a different credential without clearing cache.
    other_settings = Settings(database_path=tmp_path / "other.db", pricing_path=ROOT / "pricing",
                              anthropic_admin_key=None, openai_admin_key=None, timezone="UTC",
                              cache_hit_threshold=0.75, over_routing_token_ceiling=40000)
    initialize(other_settings.database_path)
    from spend_app.connection_secrets import publish_spoke_credentials
    def _apply_other(_conn, st):
        st["role"] = "spoke"
        st["spokeConfig"] = {**st.get("spokeConfig", {}), "enabled": True, "hubUrl": "https://hub.test"}
    publish_spoke_credentials(
        other_settings.database_path,
        machine_token="spoke-token",
        owner_session=other_token,
        apply_state=_apply_other,
    )

    try:
        fetch = sync_module.fetch_from_configured_hub
        assert fetch(victim_settings, "/api/spend/hud", ttl_seconds=60)["path"] == "/api/spend/hud"
        assert fetch(victim_settings, "/api/spend/hud/usage", ttl_seconds=60)["path"] == "/api/spend/hud/usage"
        assert fetch(other_settings, "/api/spend/hud", ttl_seconds=60)["path"] == "/api/spend/hud"

        with sync_module._HUB_PROXY_LOCK:
            victim_keys = [k for k in sync_module._HUB_PROXY_CACHE if len(k) > 3 and k[3] == victim_digest]
            other_keys = [k for k in sync_module._HUB_PROXY_CACHE if len(k) > 3 and k[3] == other_digest]
            assert len(victim_keys) == 2
            assert len(other_keys) == 1

        # Trigger 401/403 on one endpoint for victim_token; ALL cached entries for victim_token
        # must be dropped immediately, while other_token's cache stays intact.
        reject_next["flag"] = True
        assert fetch(victim_settings, "/api/spend/hud/usage", ttl_seconds=0) is None

        with sync_module._HUB_PROXY_LOCK:
            assert victim_digest in sync_module._HUB_REJECTED_CREDENTIALS
            assert other_digest not in sync_module._HUB_REJECTED_CREDENTIALS
            assert not [k for k in sync_module._HUB_PROXY_CACHE if len(k) > 3 and k[3] == victim_digest]
            assert len([k for k in sync_module._HUB_PROXY_CACHE if len(k) > 3 and k[3] == other_digest]) == 1

        # Subsequent reads for the rejected credential on another previously-cached path
        # return None immediately without contacting the hub.
        calls_before = len(hub_calls)
        assert fetch(victim_settings, "/api/spend/hud", stale_seconds=300) is None
        assert len(hub_calls) == calls_before

        # The other credential's cached copy is still served.
        assert fetch(other_settings, "/api/spend/hud", ttl_seconds=60)["path"] == "/api/spend/hud"
    finally:
        sync_module.clear_hub_proxy_cache()


@pytest.mark.parametrize("status_code", [401, 403])
def test_inflight_200_does_not_refill_cache_after_rejection(tmp_path, monkeypatch, status_code):
    token = f"synthetic-inflight-{status_code}-{secrets.token_hex(8)}"
    token_digest = auth_model.digest(token)
    entered_first = threading.Event()
    release_first = threading.Event()

    class RacingHub:
        def get(self, path, params=None, headers=None):
            if path == "/api/spend/hud":
                entered_first.set()
                assert release_first.wait(5), "Timed out waiting for concurrent rejection"
                return FakeResponse({"capacity": [], "providers": [], "read": "stale-inflight"})
            return FakeResponse({}, status_code=status_code)

    settings = _spoke(tmp_path, monkeypatch, RacingHub(), owner_session=token)
    fetch = sync_module.fetch_from_configured_hub
    try:
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=1) as pool:
            first_future = pool.submit(fetch, settings, "/api/spend/hud", ttl_seconds=0)
            assert entered_first.wait(5)
            # Second concurrent request gets 401/403 and purges/rejects the credential.
            assert fetch(settings, "/api/spend/hud/usage", ttl_seconds=0) is None
            release_first.set()
            assert first_future.result(timeout=5) is None

        with sync_module._HUB_PROXY_LOCK:
            assert token_digest in sync_module._HUB_REJECTED_CREDENTIALS
            assert not [k for k in sync_module._HUB_PROXY_CACHE if len(k) > 3 and k[3] == token_digest]
        assert fetch(settings, "/api/spend/hud", ttl_seconds=60, stale_seconds=300) is None
    finally:
        sync_module.clear_hub_proxy_cache()


@pytest.mark.parametrize("status_code", [401, 403])
def test_stale_cache_return_is_fenced_when_background_refresh_rejects(tmp_path, monkeypatch, status_code):
    token = f"synthetic-stale-fence-{status_code}-{secrets.token_hex(8)}"
    token_digest = auth_model.digest(token)
    reject_next = {"flag": False}

    class Hub:
        def get(self, path, params=None, headers=None):
            if reject_next["flag"]:
                return FakeResponse({}, status_code=status_code)
            return FakeResponse({"capacity": [], "providers": [], "read": "initial"})

    settings = _spoke(tmp_path, monkeypatch, Hub(), owner_session=token)
    fetch = sync_module.fetch_from_configured_hub
    try:
        primed = fetch(settings, "/api/spend/hud", ttl_seconds=60)
        assert primed is not None and primed["read"] == "initial"

        # Force the stale-serving branch's background renewal to complete (with 401/403)
        # before fetch_from_configured_hub can return the cached payload.
        bg_finished = threading.Event()
        orig_renew = sync_module._renew_hub_copy_in_background

        def sync_background_renew(cache_key, read):
            def wrapped_read():
                try:
                    return read()
                finally:
                    bg_finished.set()

            orig_renew(cache_key, wrapped_read)
            assert bg_finished.wait(5), "Background refresh did not finish in time"

        monkeypatch.setattr(sync_module, "_renew_hub_copy_in_background", sync_background_renew)
        reject_next["flag"] = True

        result = fetch(settings, "/api/spend/hud", ttl_seconds=0, stale_seconds=300)
        assert result is None
        with sync_module._HUB_PROXY_LOCK:
            assert token_digest in sync_module._HUB_REJECTED_CREDENTIALS
            assert not [k for k in sync_module._HUB_PROXY_CACHE if len(k) > 3 and k[3] == token_digest]
    finally:
        sync_module.clear_hub_proxy_cache()


def test_usage_and_hud_fallback_align_past_stale_seconds_and_avoid_stale_limits_clash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx
    from spend_app.wealthfront_window import DesktopBridge
    from tests_spend.test_wealthfront_host import DemoClient

    clock = [1000.0]
    hub_online = {"flag": True}
    monkeypatch.setattr(sync_module.time, "monotonic", lambda: clock[0])

    class _SwitchingHub:
        def get(self, path, params=None, headers=None):
            del params, headers
            if not hub_online["flag"]:
                raise httpx.ConnectError("tailscale route down")
            if path == "/api/spend/share/week":
                return FakeResponse({"usd": 19.5, "tokens": 391, "planUsd": 7.5})
            if path == "/api/spend/entity":
                return FakeResponse({"scope": "all-computers", "name": "Codex", "tokens": 391})
            if path == "/api/spend/usage":
                return FakeResponse({
                    "period": "today",
                    "machine": "all",
                    "total": {"costUsd": 12.5, "tokens": 1000},
                    "tools": [],
                    "machines": [{"id": "hub-1", "name": "Hub"}],
                })
            if path == "/api/spend/hud":
                return FakeResponse({
                    "capacity": [{"providerKey": "claude-code", "rows": []}],
                    "activity": [],
                })
            if path == "/api/spend/summary":
                return FakeResponse({
                    "window": {"key": "1d", "from": "2026-10-22T00:00:00Z", "to": "2026-10-22T16:00:00Z", "buckets": 1},
                    "totals": {"costUsd": 12.5},
                    "series": [],
                    "scope": "all-computers",
                })
            return FakeResponse({}, status_code=404)

    settings = _spoke(tmp_path, monkeypatch, _SwitchingHub())
    app = create_app(settings, enable_scheduler=False)
    bridge = DesktopBridge(DemoClient(), demo=True)
    try:
        with local_client(app, settings.database_path) as client:
            # Prime /api/spend/usage, /api/spend/hud (cold SWR + bg fill), and /api/spend/summary while online.
            r_usage = client.get("/api/spend/usage?period=today&machine=all")
            assert r_usage.status_code == 200
            assert r_usage.json()["scope"] == "all-computers"

            assert client.get("/api/spend/hud?machine=all").status_code == 200
            _wait_for_hub_renewal()
            r_hud = client.get("/api/spend/hud?machine=all")
            assert r_hud.status_code == 200
            assert r_hud.json()["scope"] == "all-computers"

            r_sum = client.get("/api/spend/summary?window=1d&machine=all")
            assert r_sum.status_code == 200
            assert r_sum.json()["scope"] == "all-computers"

            _, status_online = bridge._resolve_quota_capacity(
                "all", r_usage.json()["scope"], r_hud.json(), can_reuse=True
            )
            assert status_online == "fresh"

            weekly = "/api/spend/share/week?machine=all"
            detail = "/api/spend/entity?kind=tool&key=codex&window=1d&machine=all"
            assert client.get(weekly).json()["usd"] == 19.5
            assert client.get(detail).json()["tokens"] == 391

            # Hub goes offline; within HUD_HUB_STALE_SECONDS (+120s), both stay on cached all-computers.
            hub_online["flag"] = False
            clock[0] += 120.0
            r_usage_grace = client.get("/api/spend/usage?period=today&machine=all")
            r_hud_grace = client.get("/api/spend/hud?machine=all")
            _wait_for_hub_renewal()
            r_sum_grace = client.get("/api/spend/summary?window=1d&machine=all")
            assert r_usage_grace.json()["scope"] == "all-computers"
            assert r_usage_grace.json()["hubCached"] is True
            assert r_usage_grace.json()["hubCacheAgeSeconds"] == 120
            assert client.get(detail).json()["hubCached"] is True
            assert client.get(weekly).json()["scope"] == "local-fallback"
            assert r_hud_grace.json()["scope"] == "all-computers"
            assert r_sum_grace.json()["scope"] == "all-computers"
            _, status_grace = bridge._resolve_quota_capacity(
                "all", r_usage_grace.json()["scope"], r_hud_grace.json(), can_reuse=True
            )
            assert status_grace == "fresh"

            # Past HUD_HUB_STALE_SECONDS (+305s total), BOTH /api/spend/usage and /api/spend/hud
            # (and /api/spend/summary) fall back cleanly to local-fallback together — no fake
            # green Live + "Could not refresh limits" scope mismatch!
            clock[0] += HUD_HUB_STALE_SECONDS - 115.0
            r_usage_stale = client.get("/api/spend/usage?period=today&machine=all")
            r_hud_stale = client.get("/api/spend/hud?machine=all")
            r_sum_stale = client.get("/api/spend/summary?window=1d&machine=all")
            assert r_usage_stale.json()["scope"] == "local-fallback"
            assert r_hud_stale.json()["scope"] == "local-fallback"
            assert r_sum_stale.json()["scope"] == "local-fallback"
            assert client.get(detail).json()["scope"] == "local-fallback"
            assert client.get(weekly).json()["planUsd"] is None
            _, status_fallback = bridge._resolve_quota_capacity(
                "all", r_usage_stale.json()["scope"], r_hud_stale.json(), can_reuse=True
            )
            assert status_fallback == "fresh"

            # Hub returns online -> all endpoints immediately recover to all-computers.
            hub_online["flag"] = True
            clock[0] += 5.0
            r_usage_back = client.get("/api/spend/usage?period=today&machine=all")
            r_hud_back = client.get("/api/spend/hud?machine=all")
            r_sum_back = client.get("/api/spend/summary?window=1d&machine=all")
            assert r_usage_back.json()["scope"] == "all-computers"
            assert r_hud_back.json()["scope"] == "all-computers"
            assert r_sum_back.json()["scope"] == "all-computers"
            _, status_recovered = bridge._resolve_quota_capacity(
                "all", r_usage_back.json()["scope"], r_hud_back.json(), can_reuse=True
            )
            assert status_recovered == "fresh"
    finally:
        sync_module.clear_hub_proxy_cache()
