"""Single owner of the native window's ``native-window.json`` preferences file.

Every writer (the bridge's toggles, the geometry saver, the alert state) goes
through one :class:`PreferenceStore` per file. ``update`` re-reads the file under
a lock, merges only the keys it was given and replaces the file atomically, so a
writer can never drop another writer's keys, including keys this build does not
know about.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

_STORES: dict[str, PreferenceStore] = {}
_STORES_LOCK = threading.Lock()
_REPLACE_ATTEMPTS = 5
_REPLACE_BACKOFF_SECONDS = 0.01


class PreferenceStore:
    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._lock = threading.Lock()

    def _read_unlocked(self) -> dict | None:
        if self.path is None:
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            return None
        return raw if isinstance(raw, dict) else None

    def read(self) -> dict:
        if self.path is None:
            return {}
        with self._lock:
            return self._read_unlocked() or {}

    def update(self, changes: dict, *, defaults: dict | None = None) -> bool:
        """Fill missing defaults under the lock, then merge changes. None removes a key."""
        if self.path is None:
            return True
        with self._lock:
            data = self._read_unlocked()
            if data is None:
                # Never replace an unreadable file with just the changed keys.
                return False
            if defaults:
                for key, value in defaults.items():
                    data.setdefault(key, value)
            for key, value in changes.items():
                if value is None:
                    data.pop(key, None)
                else:
                    data[key] = value
            tmp: Path | None = None
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_name(
                    f"{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
                )
                tmp.write_text(json.dumps(data), encoding="utf-8")
                for attempt in range(_REPLACE_ATTEMPTS):
                    try:
                        tmp.replace(self.path)
                        tmp = None
                        return True
                    except PermissionError:
                        if attempt + 1 >= _REPLACE_ATTEMPTS:
                            raise
                        time.sleep(_REPLACE_BACKOFF_SECONDS * (attempt + 1))
            except OSError:
                return False
            finally:
                if tmp is not None:
                    try:
                        tmp.unlink(missing_ok=True)
                    except OSError:
                        pass
        return False


def store_for(path: Path | None) -> PreferenceStore:
    """The shared store for ``path`` so every writer in the process uses one lock."""
    if path is None:
        return PreferenceStore(None)
    key = os.path.normcase(os.path.abspath(path))
    with _STORES_LOCK:
        store = _STORES.get(key)
        if store is None:
            store = _STORES[key] = PreferenceStore(Path(path))
        return store
