"""Select desktop views from one Cloud response per minute per account and computer scope."""
from __future__ import annotations

import threading
import time
from collections import OrderedDict
from dataclasses import dataclass

SNAPSHOT_PATH = "/api/spend/snapshot"
WINDOWS = ("1d", "1w", "mtd", "all", "15m", "30m", "1h", "3h", "6h", "12h", "1mo", "ytd")
REFRESH_SECONDS = 60


def view_for(path, params):
    if path == "/api/spend/usage":
        return ("usage", params.get("period", "today"))
    if path == "/api/spend/summary" and params.get("tool", "all") == "all":
        window = params.get("window", "1d")
        if window in WINDOWS:
            return ("summaries", window)
    if path == "/api/spend/hud":
        return ("hud",)
    if path == "/api/spend/hud/usage":
        return ("hudUsage",)
    return None


@dataclass
class _Copy:
    payload: dict | None = None
    received: float = 0
    retry_at: float = 0
    pending: threading.Event | None = None
    failed: bool = False
    unsupported: bool = False


class MinuteCopies:
    """A single in-flight read also serves tray polls, range changes and Spend.

    An upload is not a reason to re-download the same minute. Sign-out and
    credential rejection invalidate the whole entry, even during a download.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._copies = OrderedDict()

    def clear(self, credential=None):
        with self._lock:
            for key in list(self._copies):
                if credential is None or key[-1] == credential:
                    self._copies.pop(key)

    def read(self, key, view, fetch, *, background, max_age):
        now = time.monotonic()
        with self._lock:
            item = self._copies.setdefault(key, _Copy())
            self._copies.move_to_end(key)
            while len(self._copies) > 6:
                self._copies.popitem(last=False)
            leader = item.pending is None and now >= item.retry_at
            if leader:
                item.retry_at = now + REFRESH_SECONDS
                item.pending = threading.Event()
            pending = item.pending

        def refresh():
            result = None
            try:
                result = fetch()
            finally:
                with self._lock:
                    if result is NotImplemented:  # Server predates the snapshot route.
                        item.unsupported = True
                        item.retry_at = time.monotonic() + 600
                    elif (isinstance(result, dict) and result.get("version") == 1
                            and result.get("machine") == key[1]
                            and all(isinstance(result.get(k), dict)
                                    for k in ("usage", "summaries", "hud", "hudUsage"))):
                        item.payload = result
                        item.received = time.monotonic()
                        item.failed = item.unsupported = False
                    else:
                        item.failed = True
                    item.pending = None
                    pending.set()

        if leader:
            if background:
                threading.Thread(target=refresh, name="burnrate-cloud-usage", daemon=True).start()
            else:
                refresh()
        elif pending is not None and not background:
            pending.wait(timeout=75)

        with self._lock:
            if self._copies.get(key) is not item:
                return None
            if item.unsupported:
                return NotImplemented
            age = time.monotonic() - item.received
            data = item.payload
            stale = item.failed or (item.pending is not None and not background)
        if not data or ((stale or background) and max_age is not None and age >= max_age):
            return None
        for part in view:
            data = data.get(part)
            if not isinstance(data, dict):
                return None
        if view[0] == "usage" and (data.get("machine") != key[1] or data.get("period") != view[1]):
            return None
        if view[0] == "summaries" and (data.get("selectedMachine") != key[1]
                or not isinstance(data.get("window"), dict) or data["window"].get("key") != view[1]):
            return None
        if view[0] in ("hud", "hudUsage") and isinstance(data.get("lastIngestAgeSeconds"), (int, float)):
            from spend_app.hud_data import DATA_STALE_AFTER_SECONDS

            data = {**data, "lastIngestAgeSeconds": data["lastIngestAgeSeconds"] + int(age)}
            if data["lastIngestAgeSeconds"] > DATA_STALE_AFTER_SECONDS:
                data["stale"] = True
        if stale:
            return {**data, "hubCached": True, "hubCacheAgeSeconds": int(age)}
        return dict(data)
