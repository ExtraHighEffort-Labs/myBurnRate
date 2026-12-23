"""spend_app/price_feed.py: the running app picks up live rate cards safely."""

from __future__ import annotations

import copy
import json
import threading
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

from spend_app import __version__, price_feed
from spend_app.db import UnpricedUsageEvent, connect, initialize, upsert_unpriced_event
from spend_app.plans_value import resolve_event_reference_usd
from spend_app.price_feed import Fetched, FeedRejected
from spend_app.pricing import PricingEngine, UnpricedModelError
from spend_app.pricing_refresh import card_expiries
from tests_spend.test_api import make_settings

ROOT = Path(__file__).resolve().parents[1]
NEW_MODEL = "claude-test-9"


@pytest.fixture(scope="module")
def packaged_documents() -> list[dict]:
    loaded = []
    for path in sorted((ROOT / "pricing").glob("*.yaml")):
        document = yaml.load(path.read_text(encoding="utf-8"), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
        loaded.append(json.loads(json.dumps({"file": path.name, **document}, default=str)))
    return loaded


@pytest.fixture
def documents(packaged_documents) -> list[dict]:
    return copy.deepcopy(packaged_documents)


@pytest.fixture
def settings(tmp_path, monkeypatch):
    monkeypatch.delenv(price_feed.OPT_OUT_ENV)
    monkeypatch.delenv("BURNRATE_DEMO", raising=False)
    return make_settings(tmp_path / "spend.db")


def new_card(**changes) -> dict:
    return {"model_key": NEW_MODEL, "input_per_mtok": "2", "cached_input_per_mtok": "0.2", "cache_write_per_mtok": "2.5",
            "cache_write_1h_per_mtok": "4", "output_per_mtok": "10", "effective_from": "2026-12-01T00:00:00Z",
            "source_url": "https://platform.claude.com/docs/en/about-claude/pricing", **changes}


def feed_of(documents: list[dict], *cards: dict, version: str = __version__) -> dict:
    anthropic = next(item for item in documents if item["file"] == "anthropic.yaml")
    anthropic["prices"].extend(cards)
    automatic = [{"modelKey": card["model_key"], "provider": "anthropic", "kind": "new",
                  "effectiveFrom": card["effective_from"]} for card in cards]
    return {"schema": 1, "catalogVersion": version, "documents": documents, "automatic": automatic}


def answer(feed: object, etag: str = '"one"'):
    return lambda _url, _etag: Fetched(200, etag, json.dumps(feed).encode())


def rate(engine: PricingEngine, model: str = NEW_MODEL):
    try:
        return engine.resolve(model, datetime(2026, 12, 20, tzinfo=UTC))
    except UnpricedModelError:
        return None


def test_a_new_model_is_priced_from_the_feed(settings, documents) -> None:
    assert price_feed.refresh(settings, fetch=answer(feed_of(documents, new_card()))) == "updated"
    assert rate(price_feed.load_pricing(settings)).output_per_mtok == 10
    shown = price_feed.status(settings)
    assert (shown["source"], shown["recent"][0]["modelKey"]) == ("feed", NEW_MODEL)
    assert shown["confirmedAt"].endswith("Z")


def test_the_packaged_cards_apply_until_a_feed_arrives(settings) -> None:
    assert price_feed.load_pricing(settings).prices == PricingEngine.load(settings.pricing_path).prices
    assert price_feed.status(settings) == {"source": "packaged", "enabled": True, "confirmedAt": None, "recent": []}


@pytest.mark.parametrize(
    ("spoil", "reason"),
    [
        (lambda feed: feed.update(schema=2), "unknown format"),
        (lambda feed: feed.update(documents="none"), "no rate cards"),
        (lambda feed: feed.update(catalogVersion="0.1.0"), "older release"),
        (lambda feed: feed.update(catalogVersion=None), "not valid"),
        (lambda feed: feed.update(documents=feed["documents"][:1]), "missing rate cards"),
        (lambda feed: feed["documents"][0]["prices"][0].update(input_per_mtok="-1"), "not valid"),
        (lambda feed: feed["documents"][0]["prices"][0].update(input_per_mtok="NaN"), "not valid"),
        (lambda feed: feed["documents"][0]["prices"].append(dict(feed["documents"][0]["prices"][0])), "not valid"),
    ],
)
def test_a_bad_feed_is_refused_and_the_last_good_one_stays(settings, documents, spoil, reason) -> None:
    good = feed_of(documents, new_card())
    assert price_feed.refresh(settings, fetch=answer(good)) == "updated"
    before = price_feed.feed_path(settings).read_bytes()
    bad = copy.deepcopy(good)
    spoil(bad)
    with pytest.raises(FeedRejected, match=reason):
        price_feed.parse(bad, PricingEngine.load(settings.pricing_path))
    assert price_feed.refresh(settings, fetch=answer(bad, '"two"')) == "rejected"
    assert price_feed.feed_path(settings).read_bytes() == before
    assert rate(price_feed.load_pricing(settings)) is not None


@pytest.mark.parametrize("body", [b"", b"<html>", b"[]", b"\xff\xfe"])
def test_a_body_that_is_not_a_feed_is_refused(settings, body) -> None:
    assert price_feed.refresh(settings, fetch=lambda *_: Fetched(200, "", body)) == "rejected"
    assert not price_feed.feed_path(settings).exists()


def test_a_model_from_a_host_this_release_does_not_know_is_left_out(settings, documents) -> None:
    feed = feed_of(documents, new_card(source_url="https://prices.example/new"), new_card(model_key="claude-test-10"))
    assert price_feed.refresh(settings, fetch=answer(feed)) == "updated"
    engine = price_feed.load_pricing(settings)
    assert rate(engine) is None
    assert rate(engine, "claude-test-10") is not None


def test_offline_keeps_the_saved_cards(settings, documents) -> None:
    def offline(_url, _etag):
        raise OSError("no network")

    assert price_feed.refresh(settings, fetch=offline) == "unreachable"
    price_feed.refresh(settings, fetch=answer(feed_of(documents, new_card())))
    assert price_feed.refresh(settings, fetch=offline) == "unreachable"
    assert price_feed.refresh(settings, fetch=lambda *_: Fetched(500)) == "unreachable"
    assert rate(price_feed.load_pricing(settings)) is not None


def test_a_feed_saved_before_an_update_is_dropped_and_fetched_again_in_full(settings, documents, monkeypatch) -> None:
    price_feed.refresh(settings, fetch=answer(feed_of(documents, new_card())))
    monkeypatch.setattr("spend_app.__version__", "99.0.0")
    assert rate(price_feed.load_pricing(settings)) is None  # the packaged cards are newer
    asked = []
    price_feed.refresh(settings, fetch=lambda _url, etag: asked.append(etag) or Fetched(500))
    assert asked == [""]


def test_a_damaged_saved_file_falls_back_to_the_packaged_cards(settings) -> None:
    price_feed.feed_path(settings).write_text("{", encoding="utf-8")
    assert price_feed.load_pricing(settings).prices
    assert price_feed.status(settings)["source"] == "packaged"


@pytest.mark.parametrize("reason", ["opt-out", "demo", "own cards"])
def test_no_request_when_the_feed_is_off(settings, monkeypatch, tmp_path, reason) -> None:
    if reason == "opt-out":
        monkeypatch.setenv(price_feed.OPT_OUT_ENV, "1")
    elif reason == "demo":
        monkeypatch.setattr("spend_app.config.demo_mode", lambda: True)
    else:
        settings = replace(settings, pricing_path=tmp_path)

    def never(*_):
        raise AssertionError("a request was made")

    assert price_feed.refresh(settings, fetch=never) == "off"
    assert price_feed.status(settings)["enabled"] is False


def test_a_real_request_sends_the_etag_and_nothing_about_this_computer(settings, documents, monkeypatch) -> None:
    body = json.dumps(feed_of(documents, new_card())).encode()
    seen = []

    class Server(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append(dict(self.headers))
            fresh = self.headers.get("If-None-Match") != '"v1"'
            self.send_response(200 if fresh else 304)
            self.send_header("ETag", '"v1"')
            self.send_header("Content-Length", str(len(body) if fresh else 0))
            self.end_headers()
            if fresh:
                self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(price_feed, "FEED_URL", f"http://127.0.0.1:{server.server_port}/price-feed.json")
        assert [price_feed.refresh(settings) for _ in range(2)] == ["updated", "current"]
        monkeypatch.setattr(price_feed, "MAX_FEED_BYTES", 1000)
        price_feed.feed_path(settings).unlink()
        assert price_feed.refresh(settings) == "rejected"  # longer than allowed
    finally:
        server.shutdown()
        server.server_close()
    names = {name.lower() for name in seen[0]}
    assert names <= {"host", "user-agent", "accept", "accept-encoding", "connection"}
    assert seen[0]["User-Agent"] == f"BURNRATE/{__version__}"


def test_the_job_prices_waiting_usage_once(settings, documents, monkeypatch) -> None:
    initialize(settings.database_path)
    with connect(settings.database_path) as connection:
        upsert_unpriced_event(
            connection,
            UnpricedUsageEvent(
                source="claude_code_local", tool_key="claude_code", model_key=NEW_MODEL,
                occurred_at="2026-12-20T10:00:00Z", session_id="s", project="p", input_tokens=1_000_000,
                cached_input_tokens=0, cache_write_tokens=0, cache_write_1h_tokens=0,
                output_tokens=100_000, reasoning_tokens=0, cost_usd=None, ingested_at="2026-12-20T10:00:01Z",
                unclassified_tokens=0, telemetry_complete=True, raw_id="waiting",
            ),
        )
    pricing = price_feed.load_pricing(settings)
    monkeypatch.setattr(price_feed, "_fetch", answer(feed_of(documents, new_card())))
    assert price_feed.keep_current(settings, pricing) is True
    assert rate(pricing) is not None  # the engine every screen already holds
    with connect(settings.database_path) as connection:
        assert connection.execute("SELECT computed_cost_usd FROM usage_events WHERE raw_id='waiting'").fetchone()[0] == 3.0
        assert connection.execute("SELECT COUNT(*) FROM unpriced_usage_events").fetchone()[0] == 0
    assert price_feed.keep_current(settings, pricing) is False


@pytest.mark.parametrize("off", [False, True])
def test_the_scheduler_checks_every_15_minutes(settings, monkeypatch, off) -> None:
    from spend_app import scheduler as scheduling
    from tests_spend.test_cadence import _quiet_scheduler_parts

    _quiet_scheduler_parts(monkeypatch)
    if off:
        monkeypatch.setenv(price_feed.OPT_OUT_ENV, "1")
    initialize(settings.database_path)
    job = scheduling.create_scheduler(settings, PricingEngine.load(settings.pricing_path)).get_job("price-feed")
    assert (job is None) if off else job.trigger.interval == timedelta(minutes=15)


def test_plans_and_value_follows_a_corrected_card(documents) -> None:
    event = {"source": "claude_code_local", "model_key": NEW_MODEL, "occurred_at": "2026-12-20T10:00:00Z",
             "input_tokens": 1_000_000, "cached_input_tokens": 0, "cache_write_tokens": 0, "output_tokens": 0,
             "computed_cost_usd": 9.0}
    engine = price_feed.parse(feed_of(documents, new_card()), PricingEngine.load(ROOT / "pricing"))
    assert resolve_event_reference_usd(event, engine) == 2
    assert resolve_event_reference_usd({**event, "model_key": "retired-model"}, engine) == 9


def test_only_a_card_without_a_successor_counts_as_ending(documents) -> None:
    first = new_card(effective_to="2026-12-31T00:00:00Z")
    after = new_card(effective_from="2026-12-31T00:00:00Z", input_per_mtok="3")
    alone = new_card(model_key="claude-test-10", effective_to="2026-12-31T00:00:00Z")
    gone = new_card(model_key="claude-test-11", effective_to="2026-12-31T00:00:00Z", retired=True)
    engine = price_feed.parse(feed_of(documents, first, after, alone, gone), PricingEngine.load(ROOT / "pricing"))
    ending = {item["model_key"] for item in card_expiries(engine.prices)}
    assert "claude-test-10" in ending
    assert NEW_MODEL not in ending
    assert not ending & {"claude-test-11", "inception:mercury-3"}  # no longer offered, so nothing is missing


def test_price_feed_moves_without_reusing_other_repository_etag(settings, documents):
    org = "https://raw.githubusercontent.com/ExtraHighEffort-Labs/myBurnRate/price-feed/price-feed.json"
    personal = "https://raw.githubusercontent.com/ExtraHighEffort/myBurnRate/price-feed/price-feed.json"
    calls = []
    responses = iter([
        Fetched(404), answer(feed_of(documents), '"personal"')("", ""),
        Fetched(404), Fetched(304),
        answer(feed_of(documents, new_card()), '"org"')("", ""),
        Fetched(304),
    ])

    def fetch(url, etag):
        calls.append((url, etag))
        return next(responses)

    assert price_feed.refresh(settings, fetch=fetch) == "updated"
    # Existing clients stored the feed and ETag without its URL.
    path = price_feed.feed_path(settings)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved.pop("source") == personal
    path.write_text(json.dumps(saved), encoding="utf-8")
    assert price_feed.refresh(settings, fetch=fetch) == "current"
    assert price_feed.refresh(settings, fetch=fetch) == "updated"
    assert price_feed.refresh(settings, fetch=fetch) == "current"
    assert calls == [
        (org, ""), (personal, ""), (org, ""), (personal, '"personal"'),
        (org, ""), (org, '"org"'),
    ]
    assert rate(price_feed.load_pricing(settings)).output_per_mtok == 10


@pytest.mark.parametrize("status", [200, 302, 304, 403, 429, 500])
def test_invalid_organization_prices_do_not_switch_or_discard_good_data(settings, documents, status):
    def personal(url, etag):
        if url == price_feed.FEED_URL:
            return Fetched(404)
        return answer(feed_of(documents, new_card()))(url, etag)

    assert price_feed.refresh(settings, fetch=personal) == "updated"
    path = price_feed.feed_path(settings)
    prior = path.read_bytes()
    calls = []

    def invalid(url, etag):
        calls.append((url, etag))
        return Fetched(status, body=b"bad prices")

    assert price_feed.refresh(settings, fetch=invalid) == ("rejected" if status == 200 else "unreachable")
    assert calls == [(price_feed.FEED_URL, "")]
    assert path.read_bytes() == prior
