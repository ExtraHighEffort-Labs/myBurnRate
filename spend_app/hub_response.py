"""Read a hub response under a fixed memory budget."""
from __future__ import annotations

import atexit
import threading
import zlib

import httpx

MAX_HUB_RESPONSE_BYTES = 8 * 1024 * 1024


class ReadTransport(httpx.BaseTransport):
    """Share only sockets, never a client's cookies, headers, auth or timeouts.

    HTTPX pools by origin. Each short-lived client closes this non-owning
    wrapper (BaseTransport.close is a no-op). The process owns the pool.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._pool = None

    def handle_request(self, request):
        with self._lock:
            if self._pool is None:
                self._pool = httpx.HTTPTransport(
                    trust_env=False,
                    limits=httpx.Limits(max_connections=16, max_keepalive_connections=6, keepalive_expiry=30),
                )
                atexit.register(self._pool.close)
            pool = self._pool
        return pool.handle_request(request)


hub_reads = ReadTransport()
local_reads = ReadTransport()


def bounded_request(client: httpx.Client, method: str, url: str, *, headers=None, allow_gzip=False, **kwargs):
    headers = httpx.Headers(headers)
    headers["Accept-Encoding"] = "gzip" if allow_gzip else "identity"
    with client.stream(method, url, headers=headers, follow_redirects=False, **kwargs) as response:
        encoding = response.headers.get("Content-Encoding", "identity").strip().lower()
        length = response.headers.get("Content-Length")
        compressed = allow_gzip and encoding == "gzip"
        if (encoding != "identity" and not compressed) or (length is not None and (
            not length.isdecimal() or len(length) > 12 or int(length) > MAX_HUB_RESPONSE_BYTES
        )):
            raise ValueError("The hub response exceeded the supported format or size.")
        body = bytearray()
        # Cap both wire and decoded bytes. HTTPX has already decoded a
        # materialized mock response but never a raw streamed response.
        materialized = response.is_stream_consumed
        chunks = (response.content,) if materialized else response.iter_raw(64 * 1024)
        for chunk in chunks:
            if len(body) + len(chunk) > MAX_HUB_RESPONSE_BYTES:
                raise ValueError("The hub response exceeded the supported size.")
            body.extend(chunk)
        response_headers = httpx.Headers(response.headers)
        if compressed:
            if not materialized:
                decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
                try:
                    body = decoder.decompress(body, MAX_HUB_RESPONSE_BYTES + 1)
                except zlib.error as exc:
                    raise ValueError("Invalid compressed hub response.") from exc
                if len(body) > MAX_HUB_RESPONSE_BYTES or not decoder.eof or decoder.unused_data:
                    raise ValueError("The hub response exceeded the supported format or size.")
            del response_headers["Content-Encoding"]
            response_headers["Content-Length"] = str(len(body))
        return httpx.Response(response.status_code, headers=response_headers, content=bytes(body),
                              request=response.request)
