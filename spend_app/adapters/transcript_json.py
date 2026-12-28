"""Optional Rust JSONL decoder. All accounting and diagnostics stay in Python."""

from __future__ import annotations

import json
import os
import sys
from functools import cache


@cache
def _native():
    # Already shipped with FastAPI. Standalone readers need no new dependency.
    try:
        from pydantic_core import from_json
    except (ImportError, OSError):
        return None
    return from_json


def python_loads(raw: bytes | str):
    # json.loads(bytes) would also accept UTF-16/32 and a BOM. The readers
    # have always treated malformed UTF-8 as replacement characters.
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    return json.loads(text)


def rust_loads(raw: bytes | str):
    """Decode one complete line. Python owns large integers and every error."""
    # Keep the interpreter's integer conversion limit, including custom limits.
    # Larger records also go through the normal bounded reader without an
    # additional Unicode-to-UTF-8 copy in the extension.
    if len(raw) < sys.int_info.str_digits_check_threshold or len(raw) <= min(
        sys.get_int_max_str_digits() or 65536, 65536
    ):
        native = _native()
        if native is not None:
            try:
                # Never cache strings derived from provider files across lines.
                return native(
                    raw, cache_strings=False, allow_partial=False, allow_inf_nan=False
                )
            except (ValueError, TypeError, OverflowError, RecursionError):
                pass
    return python_loads(raw)


loads = rust_loads if os.environ.get("BURNRATE_RUST_SCAN") == "1" else python_loads
