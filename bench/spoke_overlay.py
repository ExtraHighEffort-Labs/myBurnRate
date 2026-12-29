"""Time synthetic spoke reads from the checkout with python -m bench.spoke_overlay."""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx


def measure(path, count, mode):
    from spend_app import db, sync
    from spend_app.setup_wizard import write_setup_state

    providers = ("claude-code", "grok", "zai", "antigravity")
    limits = ("5h", "weekly")
    lanes = [(p, k) for p in providers for k in limits]
    cards = [{"providerKey": p, "rows": [
        {"limitKey": k, "unit": "pct", "pct": 4, "polledAt": "2000-01-01T00:00:00Z",
         "resetsAt": "2099-01-01T00:00:00Z"} for k in limits
    ]} for p in providers]
    now = datetime.now(UTC).replace(microsecond=0)

    def rows():
        for i in range(count):
            age = (count - 1 - i) // len(lanes)
            remote = mode == "sync" or (mode == "mixed" and age % 2 == 0)
            yield (*lanes[i % len(lanes)], "sync:pc:remote" if remote else "local",
                   (now - timedelta(seconds=120 * age)).isoformat())

    url = os.environ["BURNRATE_HUB_URL"]
    db.initialize(path)
    with db.connect(path) as conn:
        write_setup_state(conn, {"role": "spoke", "spokeConfig": {
            "enabled": True, "hubUrl": url, "ownerSession": "synthetic",
        }})
        conn.executemany(
            """INSERT INTO quotas(provider_key, limit_key, label, pct, unit, source, polled_at)
               VALUES(?, ?, 'Quota', 37, 'pct', ?, ?)""", rows(),
        )

    settings = SimpleNamespace(database_path=path)
    hub = Mock()
    hub.get.return_value = httpx.Response(200, json={"capacity": cards})
    sync.clear_hub_proxy_cache()

    def cached():
        return sync.fetch_from_configured_hub(settings, "/api/spend/summary", ttl_seconds=60)["capacity"]

    def overlay():
        return sync._overlay_fresher_local_quotas(path, cards)

    with patch.dict(sync._HUB_TEST_CLIENTS, {url: hub}):
        expected = cached()
        assert expected[0]["rows"][0]["pct"] == (4 if mode == "sync" else 37)
        for read in (overlay, cached):
            samples = []
            for _ in range(9):
                start = perf_counter()
                result = read()
                samples.append(round((perf_counter() - start) * 1000, 3))
                assert result == expected
            print(count, mode, read.__name__, "median ms", median(samples), samples)
        assert hub.get.call_count == 1


if __name__ == "__main__":
    with TemporaryDirectory() as temp, patch.object(httpx.Client, "send", side_effect=AssertionError("no network")):
        for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "BURNRATE_DATA_ROOT"):
            os.environ[name] = temp
        os.environ["SPEND_DATABASE_PATH"] = str(Path(temp) / "empty.db")
        os.environ["BURNRATE_HUB_URL"] = "https://northwind.invalid"
        os.environ["BURNRATE_NO_PRICE_FEED"] = "1"
        from spend_app import connection_secrets

        connection_secrets.set_vault_factory(lambda path: SimpleNamespace(get=lambda ref: None))
        for count, mode in ((8, "local"), (100_000, "local"), (100_000, "mixed"), (100_000, "sync")):
            measure(Path(temp) / f"{mode}-{count}.db", count, mode)
