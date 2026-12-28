"""An independent lifetime for the local dashboard behind the service boundary."""

from __future__ import annotations

import asyncio
import gc
import logging
import threading
from collections.abc import Awaitable, Callable

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from spend_app.platform_paths import trim_windows_working_set

LOGGER = logging.getLogger("burnrate.service")
IDLE_SECONDS = 30.0


class OnDemandAPI:
    """Only the ASGI event loop changes ownership of the current application.

    The collector, auth middleware, pricing snapshot and read pool belong to
    the enclosing service. A dashboard owns only routes. A request leases it
    until the final ASGI send (including streams and background responses).
    """

    def __init__(
        self,
        factory: Callable[[], ASGIApp],
        resident: Callable[[Request], Awaitable[Response | None]],
        *,
        discard_cache: Callable[[], None] | None = None,
        idle_seconds: float = IDLE_SECONDS,
    ):
        self.ready = threading.Event()
        self._discard_cache = discard_cache
        self._reclaiming: asyncio.Future | None = None
        self._factory = factory
        self._resident = resident
        self._idle_seconds = idle_seconds
        self._app: ASGIApp | None = None
        self._loading: asyncio.Task | None = None
        self._idle: asyncio.TimerHandle | None = None
        self._active = 0
        self._closed = False

    @property
    def loaded(self) -> bool:
        return self._app is not None

    def _cancel_idle(self) -> None:
        if self._idle is not None:
            self._idle.cancel()
            self._idle = None

    def _arm(self) -> None:
        self._cancel_idle()
        if not self._active and self.loaded and not self._closed:
            self._idle = asyncio.get_running_loop().call_later(
                self._idle_seconds, self._release
            )

    def _release(self) -> None:
        self._idle = None
        if self._active or self._closed or not self.loaded:
            return
        self.ready.clear()
        self._app = None
        # FastAPI route closures form cycles. Drop only dashboard data, never
        # remove imported modules or invalidate the collector's source caches.
        self._reclaiming = asyncio.get_running_loop().run_in_executor(
            None, self._reclaim
        )

    def _reclaim(self) -> None:
        if self._discard_cache is not None:
            try:
                self._discard_cache()
            except (OSError, RuntimeError, ValueError):
                LOGGER.warning("Could not release the idle dashboard cache")
        gc.collect()
        trim_windows_working_set()

    async def _build(self) -> None:
        try:
            # A reopen racing the idle timer must not drop a new view's data.
            if self._reclaiming is not None:
                await asyncio.shield(self._reclaiming)
                self._reclaiming = None
            if self._closed:
                return
            app = await asyncio.to_thread(self._factory)
            if not self._closed:
                self._app = app
                self.ready.set()
        except Exception as exc:  # noqa: BLE001 -- a later request can retry a failed cold start
            LOGGER.warning("Dashboard startup failed (%s)", type(exc).__name__)
        finally:
            self._loading = None
            self._arm()

    def prepare(self) -> None:
        """Start at most one construction, even if the first client disconnects."""
        if self._closed:
            return
        if self.loaded:
            self._arm()
        elif self._loading is None:
            self._loading = asyncio.create_task(self._build())

    async def close(self) -> None:
        self._closed = True
        self._cancel_idle()
        self.ready.clear()
        self._app = None
        # A factory runs only Python route construction. A slow import must
        # not block scheduler or read-pool shutdown indefinitely.
        pending = [
            task for task in (self._loading, self._reclaiming) if task is not None
        ]
        if pending:
            await asyncio.wait(pending, timeout=2.0)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1000})
            return
        if scope["method"] == "GET" and not self._closed:
            response = await self._resident(Request(scope, receive))
            if response is not None:
                await response(scope, receive, send)
                return

        self._active += 1
        self._cancel_idle()
        try:
            self.prepare()
            if self._loading is not None:
                await asyncio.shield(self._loading)
            app = self._app
            if app is None:
                failure = JSONResponse(
                    {"detail": "Dashboard unavailable. Please retry."},
                    status_code=503,
                    headers={"Retry-After": "1"},
                )
                await failure(scope, receive, send)
                return
            await app(scope, receive, send)
        finally:
            self._active -= 1
            self._arm()
