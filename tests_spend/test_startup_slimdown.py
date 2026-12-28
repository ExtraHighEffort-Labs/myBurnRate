"""Startup dependencies and effective-dated pricing must stay deterministic."""

import shutil
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from spend_app.child_environment import child_environment
from spend_app.pricing import PricingEngine, pricing_digest

ROOT = Path(__file__).resolve().parents[1]


def test_collectors_are_lazy_and_legacy_aliases_still_dispatch(tmp_path):
    # A fresh interpreter avoids modules already imported by pytest collection.
    script = """
import sys
sys.path.insert(0, sys.argv[1])
from spend_app import cli
assert not set(sys.modules).intersection({
    'httpx', 'fastapi', 'uvicorn', 'yaml', 'spend_app.db', 'spend_app.scheduler',
})
assert not any(name.startswith("spend_app.adapters.") for name in sys.modules)
from spend_app import wealthfront_window
assert 'spend_app.providers' not in sys.modules
from spend_app import scheduler
from spend_app import limits
assert limits._openrouter_credits_uncached()["status"] == "unavailable"
assert limits._deepseek_balance_uncached()["status"] == "absent"
assert "httpx" not in sys.modules
from spend_app import api, connection_api, local_collector, setup_wizard, sync
assert "fastapi" not in sys.modules and "pydantic" not in sys.modules
assert 'spend_app.adapters.anthropic_admin' not in sys.modules
assert 'spend_app.adapters.openai_admin' not in sys.modules
spec = scheduler.REGISTRY.get('anthropic_admin')
assert cli.ingest_anthropic_admin is scheduler.ingest_anthropic_admin is spec.ingest
assert 'spend_app.adapters.openai_admin' not in sys.modules
override = lambda: None
scheduler.ingest_anthropic_admin = override
assert scheduler._ingest_callable(spec) is override
"""
    subprocess.run(
        [sys.executable, "-I", "-B", "-c", script, str(ROOT)],
        cwd=tmp_path,
        env=child_environment(
            HOME=str(tmp_path),
            USERPROFILE=str(tmp_path),
            APPDATA=str(tmp_path),
            LOCALAPPDATA=str(tmp_path),
            BURNRATE_DATA_ROOT=str(tmp_path),
            SPEND_DATABASE_PATH=str(tmp_path / "spend.db"),
        ),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=True,
        timeout=30,
    )


def test_safe_loaders_agree_on_every_shipped_card(monkeypatch, tmp_path):
    # The repo path itself has a session-scoped snapshot in conftest.
    cards = shutil.copytree(ROOT / "pricing", tmp_path / "cards")
    accelerated = PricingEngine.load(cards)
    monkeypatch.delattr(yaml, "CSafeLoader", raising=False)
    fallback = PricingEngine.load(cards)
    assert accelerated.prices == fallback.prices
    assert pricing_digest(accelerated) == pricing_digest(fallback)


@pytest.mark.parametrize("fallback", [False, True])
def test_reload_rejects_malformed_cards_and_preserves_live_snapshot(
    monkeypatch, tmp_path, fallback
):
    if fallback:
        monkeypatch.delattr(yaml, "CSafeLoader", raising=False)
    card = tmp_path / "example.yaml"
    valid = """provider: openai
exactness: derived
prices:
  - model_key: example
    input_per_mtok: 1
    cached_input_per_mtok: 0.1
    cache_write_per_mtok: 1.25
    output_per_mtok: 2
    effective_from: 2026-01-01T00:00:00Z
    source_url: https://developers.openai.com/api/docs/models/example
"""
    card.write_text(valid, encoding="utf-8")
    active = PricingEngine.load(tmp_path)
    pinned = active.snapshot_engine()
    for invalid in ("prices: [", "prices: !unsupported []"):
        card.write_text(invalid, encoding="utf-8")
        with pytest.raises(yaml.YAMLError):
            active.replace_with(PricingEngine.load(tmp_path))
        assert active.prices == pinned.prices
    card.write_text(
        valid.replace("output_per_mtok: 2", "output_per_mtok: 3"), encoding="utf-8"
    )
    active.replace_with(PricingEngine.load(tmp_path))
    assert active.prices[0].output_per_mtok == 3
    assert pinned.prices[0].output_per_mtok == 2


def startup_bridge(tmp_path, check, **kwargs):
    from spend_app.native_desktop import NativeClient
    from spend_app.wealthfront_window import DesktopBridge

    client = NativeClient(SimpleNamespace(database_path=tmp_path / "spend.db"))
    client.ensure_service = check
    return DesktopBridge(client, vault=object(), **kwargs)


def test_service_check_runs_once_without_blocking_window_creation(tmp_path):
    started, release = threading.Event(), threading.Event()
    checks = []

    def check():
        checks.append(threading.current_thread())
        started.set()
        assert release.wait(5)

    bridge = startup_bridge(tmp_path, check)
    try:
        bridge._begin_service_start()
        assert started.wait(5)
        assert not bridge._service_ready
        bridge._begin_service_start()
        assert checks != [threading.current_thread()]
    finally:
        release.set()
    assert bridge._ensure_ready() is bridge._client
    assert bridge._service_ready and bridge._service_start is None
    assert bridge._ensure_ready() is bridge._client
    assert len(checks) == 1
    bridge._await_service_start()
    assert len(checks) == 2
    bridge._begin_service_start()
    assert bridge._service_start is None  # A warm show needs no probe.
    bridge._begin_service_start(restoring=True)
    bridge._begin_service_start(restoring=True)
    assert not bridge._service_ready
    assert bridge._ensure_ready() is bridge._client
    assert len(checks) == 3


@pytest.mark.parametrize("mode", ["demo", "smoke_test"])
def test_sample_and_smoke_runs_never_start_a_service(tmp_path, mode):
    bridge = startup_bridge(tmp_path, lambda: pytest.fail("started"), **{mode: True})
    bridge._begin_service_start()
    assert bridge._service_start is None


def test_startup_transient_failure_is_delivered_and_can_retry(tmp_path):
    from spend_app.native_desktop import DesktopError

    attempts = []

    def check():
        attempts.append(1)
        if len(attempts) == 1:
            raise DesktopError("offline", code="APP-901")

    bridge = startup_bridge(tmp_path, check)
    bridge._begin_service_start()
    with pytest.raises(DesktopError, match="offline"):
        bridge._ensure_ready()
    assert not bridge._service_ready and bridge._service_start is None
    assert bridge._ensure_ready() is bridge._client
    assert len(attempts) == 2


def test_startup_schema_handoff_never_respawns_on_refresh(tmp_path):
    from spend_app.native_desktop import DesktopError

    attempts = []

    def check():
        attempts.append(1)
        raise DesktopError("upgraded", code="APP-904")

    bridge = startup_bridge(tmp_path, check)
    bridge._begin_service_start()
    for _ in range(2):
        assert bridge.fetch_usage("today", "all")["code"] == "APP-904"
        with pytest.raises(DesktopError) as error:
            bridge._ensure_ready()
        assert error.value.code == "APP-904"
    bridge._begin_service_start(restoring=True)
    assert bridge._service_start is None
    assert len(attempts) == 1 and not bridge._service_ready
