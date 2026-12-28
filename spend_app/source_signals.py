"""Local change hints for the existing scheduler. No scan, worker or new ingest path.

The Windows directory signal is a single bit. We never request changed file
names. A specific file stays file-only. The regular pass still resolves and
validates the selected location before opening anything.
"""

from __future__ import annotations

import os
import stat
import threading
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

MAX_TARGETS = 64


class _DirectorySignal:
    """Windows change notification polled without waiting on the cadence tick."""

    def __init__(self, path: Path):
        import ctypes
        from ctypes import wintypes

        api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api = api
        self.handle = None
        api.FindFirstChangeNotificationW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.BOOL,
            wintypes.DWORD,
        ]
        api.FindFirstChangeNotificationW.restype = wintypes.HANDLE
        api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        api.WaitForSingleObject.restype = wintypes.DWORD
        api.FindNextChangeNotification.argtypes = [wintypes.HANDLE]
        api.FindNextChangeNotification.restype = wintypes.BOOL
        api.FindCloseChangeNotification.argtypes = [wintypes.HANDLE]
        api.FindCloseChangeNotification.restype = wintypes.BOOL
        # File and directory names, file size, last write. Exclude reads,
        # access time and unrelated attribute updates.
        handle = api.FindFirstChangeNotificationW(
            str(path), True, 0x01 | 0x02 | 0x08 | 0x10
        )
        if handle in (None, wintypes.HANDLE(-1).value):
            raise OSError("Change notifications unavailable")
        self.handle = handle

    def take(self):
        # Windows can signal again immediately on rearm after several
        # writes. Drain the burst without ever waiting for another write.
        for n in range(16):
            status = self.api.WaitForSingleObject(self.handle, 0)
            if status == 0x102:  # WAIT_TIMEOUT
                return n > 0
            if status != 0 or not self.api.FindNextChangeNotification(self.handle):
                raise OSError("Change notification ended")
        return True

    def close(self):
        if self.handle is not None:
            self.api.FindCloseChangeNotification(self.handle)
            self.handle = None

    def __del__(self):
        if getattr(self, "handle", None) is not None:
            self.close()


@dataclass(frozen=True, slots=True)
class Target:
    key: str
    path: Path
    directory: bool
    identity: tuple
    stamp: tuple
    revision: int = 0
    sampled: bool = False


def _target(key, path, *, revision=0, sample=False):
    from spend_app.connection_paths import is_name_surrogate, signed_stream

    info = path.stat(follow_symlinks=False)
    is_dir = stat.S_ISDIR(info.st_mode)
    if not is_dir and not stat.S_ISREG(info.st_mode):
        return None
    if is_name_surrogate(path):
        return None
    # A DB or its WAL may be rewritten while the writer keeps the handle
    # open. Include the existing bounded head/tail digest, never the bytes.
    sampled = bool(sample and not is_dir and info.st_ino)
    if sampled:
        with signed_stream(path, info) as (stamp, _):
            pass
    else:
        stamp = (info.st_size, info.st_mtime_ns)
    return Target(key, path, is_dir, (info.st_dev, info.st_ino), stamp, revision, sampled)


def _locations(source, root, *, default):
    from spend_app.connection_paths import transcript_patterns

    if root.is_file():
        yield root
        if root.suffix.lower() in {".db", ".sqlite"}:
            yield root.with_name(root.name + "-wal")
        return
    if source in ("codex_local", "claude_local"):
        if default:
            yield root
            return
        prefixes = {p.split("/", 1)[0] for p in transcript_patterns(source, root)}
        for prefix in sorted(prefixes):
            yield root if prefix == "**" else root / prefix
    elif source == "grok_local":
        if root.name == ".grok" or (root / "logs").is_dir():
            yield root / "logs"
            yield root / "sessions"
        else:
            # A selected native history can have updates anywhere below it.
            yield root
    elif source in (
        "muse_local", "copilot_local", "qoder_local", "opencode_local",
        "zcode_local", "traycer_local", "antigravity_local",
    ):
        yield root


def configured_targets(settings, profiles, state=None):
    """Observe automatic sources and approved, enabled local profiles only."""
    from spend_app import connections, profile_store
    from spend_app.adapters.profiles_local import lane_key
    from spend_app.connection_paths import _resolve, identity, normalize
    from spend_app.providers import REGISTRY

    if state is None:
        state = connections.Store(settings.database_path).read()
    candidates = []
    for spec in REGISTRY:
        meta = spec.connection
        if spec.kind != "local" or not meta or meta.shape == "api":
            continue
        binding = state.get("bindings", {}).get(spec.key)
        # No automatic discovery, RPC or producer access for manual imports.
        if meta.manual_only and not (binding and spec.key == "antigravity_local"):
            continue
        if binding:
            if not binding.get("enabled"):
                continue
            raw = binding.get("location")
        elif connections.eligible(spec, state) or connections.external(spec, settings):
            raw = (
                str(meta.default())
                if meta.shape == "sqlite"
                else connections.default_location(spec, settings)
            )
        else:
            continue
        candidates.append((spec.key, spec, raw, not binding, (binding or {}).get("revision", 0)))
        if spec.key == "codex_local" and not binding:
            # Either folder can be missing on a new profile.
            candidates.append(
                (spec.key, spec, str(Path(raw).parent / "archived_sessions"), True, 0)
            )
    for profile in profiles:
        spec = REGISTRY.get(profile.provider)
        if (
            spec
            and spec.kind == "local"
            and spec.connection
            and (not spec.connection.manual_only or spec.key == "antigravity_local")
        ):
            candidates.append((lane_key(profile), spec, profile.location, False, profile.revision))
    for key, spec, raw, default, revision in candidates:
        try:
            if not default and not profile_store.location_unchanged(
                raw, spec.connection
            ):
                continue
            normalized = normalize(raw, spec.connection)
            if default and identity(normalized) != identity(Path(raw).expanduser()):
                continue
            if (
                key == spec.key
                and not default
                and connections.location_conflict(spec, normalized)
            ):
                continue
            root = Path(normalized)
            targets = []
            database = root.suffix.lower() in {".db", ".sqlite"} and root.is_file()
            for path in _locations(spec.key, root, default=default):
                try:
                    if path != root and str(_resolve(path, strict=True)) != str(path):
                        raise ValueError("Source location changed")
                    target = _target(key, path, revision=revision, sample=database)
                    if target is None:
                        raise ValueError("Source location unavailable")
                    targets.append(target)
                except FileNotFoundError:
                    # A WAL or optional transcript folder may not exist yet.
                    # Its appearance or disappearance changes the target set.
                    if path == root:
                        raise
            yield from targets
        except (OSError, ValueError):
            continue


class SourceSignals:
    """At most one hint per lane per pass. Missing hints never defer a periodic read."""

    def __init__(self):
        self._lock = threading.Lock()
        self._targets = {}
        self._signals = {}
        # A missing directory handle never counts as quiet. Only exact
        # database files can qualify through a bounded content sample.
        self.quiet = frozenset()
        self._armed = False
        self._closed = False

    def _drop(self, key):
        signal = self._signals.pop(key, None)
        if signal is not None:
            with suppress(OSError):
                signal.close()

    def close(self):
        with self._lock:
            self._closed = True
            for key in list(self._signals):
                self._drop(key)
            self._targets.clear()
            self.quiet = frozenset()

    def poll(self, targets, *, include_lost=False):
        from itertools import islice

        items = list(islice(targets, MAX_TARGETS + 1))
        current = {(t.key, t.path): t for t in items[:MAX_TARGETS]}
        changed = set()
        with self._lock:
            if self._closed:
                return changed
            quiet = {t.key for t in current.values()} if len(items) <= MAX_TARGETS else set()
            for key in self._targets.keys() - current.keys():
                if include_lost:
                    changed.add(key[0])
                quiet.discard(key[0])
                self._drop(key)
            for key, target in current.items():
                previous = self._targets.get(key)
                if previous != target and self._armed:
                    changed.add(target.key)
                if previous is None or previous.identity != target.identity:
                    self._drop(key)
                if not target.directory:
                    if not target.sampled or previous != target:
                        quiet.discard(target.key)
                    continue
                if os.name != "nt":
                    quiet.discard(target.key)
                    continue
                try:
                    if key not in self._signals:
                        quiet.discard(target.key)
                        self._signals[key] = _DirectorySignal(target.path)
                    elif self._signals[key].take():
                        changed.add(target.key)
                except OSError:
                    if include_lost and key in self._signals:
                        changed.add(target.key)
                    quiet.discard(target.key)
                    self._drop(key)
            self.quiet = frozenset(quiet - changed)
            self._targets = current
            self._armed = True
        return changed

    def take_changes(self, settings, profiles, state=None):
        try:
            # A removed WAL, moved root or lost watcher needs a real check.
            changed = self.poll(configured_targets(settings, profiles, state), include_lost=True)
            # Native sessions can invalidate a previously independent Traycer result.
            native = {"claude_local", "codex_local", "opencode_local", "grok_local"}
            if any(key.partition(":")[0] in native for key in changed):
                changed.update(k for k in self.quiet if k.partition(":")[0] == "traycer_local")
            return changed
        except Exception:  # noqa: BLE001 -- optional hints must never stop the scheduled pass
            # Discard stale locations immediately on unreadable configuration.
            self.poll(())
            return set()
