"""Live rate cards: the packaged cards, kept current between releases.

``scripts/build_price_feed.py`` reads the providers' official price pages in CI and
publishes one JSON file on this repository's ``price-feed`` branch. A running app asks
for it every 15 minutes, keeps the last good copy beside its database and prices with
it. The request carries no usage, model names or account data.

The feed is data, never trusted on its own: it must pass the rules every packaged card
passes (official source hosts, no overlaps, finite prices), must still cover the cards
this app shipped with, and is ignored when it was built for an older release. Whenever
a check fails, or the feed is switched off, the packaged cards apply as before.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from spend_app.native_update import ORG_REPO, REPO
from spend_app.pricing import _OFFICIAL_SOURCE_PREFIXES, PricingEngine, pricing_digest

LOGGER = logging.getLogger("burnrate.price_feed")
FEED_URL = f"https://raw.githubusercontent.com/{ORG_REPO}/price-feed/price-feed.json"
BRIDGE_FEED_URL = f"https://raw.githubusercontent.com/{REPO}/price-feed/price-feed.json"
OPT_OUT_ENV = "BURNRATE_NO_PRICE_FEED"
FILE_NAME = "price-feed.json"
SCHEMA = 1
INTERVAL_MINUTES = 15
MAX_FEED_BYTES = 8 * 1024 * 1024
MAX_PRICES = 50_000
MIN_COVERAGE = 0.9
TIMEOUT_SECONDS = 8.0

_lock = threading.Lock()


class FeedRejected(ValueError):
    """The feed must not be used; the packaged cards stay in force."""


@dataclass(frozen=True)
class Fetched:
    status: int
    etag: str = ""
    body: bytes = b""


Fetcher = Callable[[str, str], Fetched]  # (url, etag) -> response


def enabled(settings) -> bool:
    """Off by request, in demo mode, and when this installation brings its own cards."""
    from spend_app.config import ROOT, demo_mode

    if os.getenv(OPT_OUT_ENV, "").strip().lower() in {"1", "true", "yes", "on"} or demo_mode():
        return False
    return Path(settings.pricing_path) == ROOT / "pricing"


def feed_path(settings) -> Path:
    return Path(settings.database_path).parent / FILE_NAME


def parse(document: object, packaged: PricingEngine) -> PricingEngine:
    """The feed's rate cards, or ``FeedRejected`` with the reason."""
    from spend_app import __version__
    from spend_app.native_update import parse_version

    if not isinstance(document, dict) or document.get("schema") != SCHEMA:
        raise FeedRejected("the feed has an unknown format")
    documents = document.get("documents")
    if not isinstance(documents, list) or not all(
        isinstance(item, dict) and isinstance(item.get("prices"), list)
        and isinstance(item.get("tieredPrices", []), list) for item in documents
    ):
        raise FeedRejected("the feed has no rate cards")
    if sum(len(item["prices"]) + len(item.get("tieredPrices", [])) for item in documents) > MAX_PRICES:
        raise FeedRejected("the feed is too long")
    try:
        if parse_version(str(document.get("catalogVersion"))) < parse_version(__version__):
            raise FeedRejected("the feed was built for an older release")
        engine = PricingEngine.from_documents(
            (Path(str(item.get("file"))), _citable(_with_tiers(item))) for item in documents)
    except FeedRejected:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError) as exc:
        raise FeedRejected(f"a rate card is not valid ({exc})") from exc
    known = {price.model_key for price in packaged.prices}
    if len(known & {price.model_key for price in engine.prices}) < MIN_COVERAGE * len(known):
        raise FeedRejected("the feed is missing rate cards that this app has")
    return engine


def _with_tiers(document: dict) -> dict:
    """The document with its ``tieredPrices`` in place of the simpler rows older apps read."""
    tiered = document.get("tieredPrices")
    if not tiered:
        return document
    exact = {(row["model_key"], row["effective_from"]) for row in tiered}
    kept = [row for row in document["prices"] if (row["model_key"], row["effective_from"]) not in exact]
    return {**document, "prices": kept + tiered}


def _citable(document: dict) -> dict:
    """The document without models priced from a host this release does not know yet."""
    if document.get("source_policy") == "owner-asserted":
        return document
    unknown = {row["model_key"] for row in document["prices"]
               if not str(row.get("source_url")).startswith(_OFFICIAL_SOURCE_PREFIXES)}
    return {**document, "prices": [row for row in document["prices"] if row["model_key"] not in unknown]}


def _saved(settings) -> dict | None:
    try:
        saved = json.loads(feed_path(settings).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        LOGGER.warning("The saved price feed could not be read; using the packaged rate cards")
        return None
    return saved if isinstance(saved, dict) else None


def load_pricing(settings) -> PricingEngine:
    """The rate cards in force: the last good feed, or the packaged cards."""
    packaged = PricingEngine.load(settings.pricing_path)
    if not enabled(settings):
        return packaged
    saved = _saved(settings)
    if saved is None:
        return packaged
    try:
        return parse(saved.get("feed"), packaged)
    except FeedRejected as exc:
        LOGGER.info("Using the packaged rate cards: %s", exc)
        return packaged


def _fetch(url: str, etag: str) -> Fetched:
    import ssl

    import certifi
    import httpx

    from spend_app import __version__

    headers = {"User-Agent": f"BURNRATE/{__version__}", "Accept": "application/json"}
    if etag:
        headers["If-None-Match"] = etag
    with (
        httpx.Client(
            verify=ssl.create_default_context(cafile=certifi.where()),
            timeout=TIMEOUT_SECONDS,
            trust_env=False,
            follow_redirects=False,
            headers=headers,
        ) as client,
        client.stream("GET", url) as response,
    ):
        body = bytearray()
        if response.status_code == 200:
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > MAX_FEED_BYTES:
                    raise FeedRejected("the feed is too large")
        return Fetched(response.status_code, response.headers.get("etag", ""), bytes(body))


def refresh(settings, *, fetch: Fetcher | None = None, now: datetime | None = None) -> str:
    """Ask for a newer feed and save it. Never raises.

    Returns ``off``, ``current`` (nothing newer), ``updated``, ``rejected`` or ``unreachable``.
    """
    if not enabled(settings):
        return "off"
    with _lock:
        saved = _saved(settings) or {}
        packaged = PricingEngine.load(settings.pricing_path)
        try:
            # A saved copy this app no longer accepts must be fetched again in full.
            parse(saved.get("feed"), packaged)
            etag = str(saved.get("etag") or "")
        except FeedRejected:
            etag = ""
        try:
            # A validator belongs to one URL. Existing caches predate the organization.
            source = saved.get("source", BRIDGE_FEED_URL)
            for url in (FEED_URL, BRIDGE_FEED_URL):
                validator = etag if source == url else ""
                response = (fetch or _fetch)(url, validator)
                if response.status != 404:
                    break
            if response.status == 304 and validator:
                os.utime(feed_path(settings))  # when the prices were last confirmed
                return "current"
            if response.status != 200:
                LOGGER.info("The price feed answered with HTTP %s", response.status)
                return "unreachable"
            feed = json.loads(response.body)
            parse(feed, packaged)
        except (FeedRejected, ValueError) as exc:
            LOGGER.warning("The price feed was not used: %s", exc)
            return "rejected"
        except Exception as exc:  # noqa: BLE001 -- offline is normal; the saved cards stay
            LOGGER.info("The price feed could not be reached (%s)", type(exc).__name__)
            return "unreachable"
        path = feed_path(settings)
        pending = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        try:
            pending.write_text(
                json.dumps({"source": url, "etag": response.etag, "feed": feed}, separators=(",", ":")), encoding="utf-8"
            )
            os.replace(pending, path)
        except OSError as exc:
            LOGGER.warning("The price feed could not be saved (%s)", type(exc).__name__)
            pending.unlink(missing_ok=True)
            return "unreachable"
        return "updated"


_status: dict[str, tuple] = {}  # one entry per saved feed: (file stamp, answer)


def status(settings) -> dict:
    """Which cards are in force and when they were last confirmed, for the screens."""
    packaged = {"source": "packaged", "enabled": enabled(settings), "confirmedAt": None, "recent": []}
    if not packaged["enabled"]:
        return packaged
    path = feed_path(settings)
    try:
        details = path.stat()
    except OSError:
        return packaged
    stamp = (details.st_mtime_ns, details.st_size)
    known = _status.get(str(path))
    if known is None or known[0] != stamp:
        known = _status[str(path)] = (stamp, _describe(settings, packaged, details.st_mtime))
    return known[1]


def _describe(settings, packaged: dict, confirmed: float) -> dict:
    feed = (_saved(settings) or {}).get("feed")
    try:
        parse(feed, PricingEngine.load(settings.pricing_path))
    except FeedRejected:
        return packaged
    return {
        "source": "feed",
        "enabled": True,
        "confirmedAt": datetime.fromtimestamp(confirmed, UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "recent": [
            {key: item.get(key) for key in ("modelKey", "provider", "kind", "effectiveFrom")}
            for item in (feed.get("automatic") or [])[:8]
            if isinstance(item, dict)
        ],
    }


_apply_lock = threading.Lock()


def apply_pricing(settings, pricing: PricingEngine, fresh: PricingEngine, *, collector_worker=None) -> int:
    """Put ``fresh`` in force everywhere; returns how many unpriced events it priced."""
    from spend_app import aggregate
    from spend_app.adapters.common import promote_priced_unpriced_events, resolve_pricing_gaps
    from spend_app.db import connect, sync_model_prices
    from spend_app.plans_value_store import clear_plans_value_cache
    from spend_app.setup_wizard import maybe_run_configured_spoke_sync
    from spend_app.sync import STREAM_BROKER, expire_hub_proxy_cache

    with _apply_lock:
        with connect(settings.database_path) as connection:
            connection.execute("BEGIN IMMEDIATE")
            sync_model_prices(connection, fresh)
            repriced = promote_priced_unpriced_events(connection, fresh)
            resolve_pricing_gaps(connection, fresh)
        pricing.replace_with(fresh)
        if collector_worker is not None and hasattr(collector_worker, "reload_pricing"):
            try:
                collector_worker.reload_pricing()
            except Exception:
                LOGGER.warning("Collector worker pricing reload failed", exc_info=True)
        aggregate.reset_memo()
        if hasattr(aggregate, "_enrich_one") and hasattr(aggregate._enrich_one, "cache_clear"):
            aggregate._enrich_one.cache_clear()
        clear_plans_value_cache()
        if repriced > 0:
            try:
                maybe_run_configured_spoke_sync(settings, pricing)
            except Exception:
                LOGGER.warning("Post-pricing-refresh spoke sync failed", exc_info=True)
        expire_hub_proxy_cache()
    stamp = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    STREAM_BROKER.publish({"type": "pricing_refresh", "at": stamp})
    return int(repriced)


def keep_current(settings, pricing: PricingEngine, *, collector_worker=None) -> bool:
    """The scheduled job: fetch, and apply only when a price really changed."""
    refresh(settings)
    fresh = load_pricing(settings)
    if pricing_digest(fresh) == pricing_digest(pricing):
        return False
    repriced = apply_pricing(settings, pricing, fresh, collector_worker=collector_worker)
    LOGGER.info("Rate cards updated: %s prices, %s events priced", len(fresh.prices), repriced)
    return True
