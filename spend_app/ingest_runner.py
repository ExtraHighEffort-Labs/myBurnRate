"""Lightweight ingest spec execution without web/scheduler imports.

Shared by the windowless ``CollectorWorker`` subprocess and the main
``scheduler`` module so the local collector process never loads FastAPI,
Pydantic, Starlette, or APScheduler into memory.
"""

from __future__ import annotations

import logging
import sys
import time
from collections.abc import Callable

LOGGER = logging.getLogger(__name__)


def usage_writes(result: dict) -> int:
    """Count local usage changes, with a fallback for older collectors."""
    if "usageRowsChanged" in result:
        return result["usageRowsChanged"]
    return sum(result.get(key) or 0 for key in (
        "eventsWritten", "unpricedEventsWritten", "coverageGapsWritten"
    ))


def usage_summary(result: dict) -> dict:
    """Carry explicit input evidence to the scheduler, preserving the health status."""
    summary = {"written": usage_writes(result), "status": result.get("status")}
    # An unpriced row can be fully read. A malformed, incomplete or
    # inaccessible input, a repair or a failed pass cannot certify a skip.
    replayed = result.get("unchanged") is True
    cached_files = result.get("filesSkippedUnchanged") and result.get("files") == 0
    blocked = any(result.get(key) for key in (
        "issues", "quarantined", "coverageGapsWritten", "unclassifiedEvents",
        "historicalRepairPending", "repricedEvents", "reason",
    ))
    priced_or_missing_rate = summary["status"] == "success" or (
        summary["status"] == "partial" and replayed and result.get("unpricedModels")
    )
    if blocked:
        summary["inputsUnchanged"] = False
    elif not summary["written"] and (replayed or cached_files) and priced_or_missing_rate:
        summary["inputsUnchanged"] = True
    return summary


def _default_resolve_ingest(spec):
    """Resolve a provider's ingest callable, honoring already-loaded scheduler aliases."""
    alias = getattr(spec, "scheduler_alias", None)
    if alias:
        scheduler_mod = sys.modules.get("spend_app.scheduler")
        if scheduler_mod is not None:
            fn = getattr(scheduler_mod, alias, None)
            if fn is not None:
                return fn
    return spec.ingest


def run_ingest_specs(
    jobs: list[tuple[object, dict]],
    settings=None,
    pricing=None,
    window=None,
    timings=None,
    results: dict | None = None,
    side_effects: bool = True,
    *,
    resolve_ingest: Callable[[object], object] | None = None,
    on_source_written: Callable[[str, object, object], None] | None = None,
) -> None:
    """Run collectors in order. ``results`` receives each source's written counts.

    ``side_effects=False`` (the collector worker) leaves the follow-ups that
    touch web-process memory to the caller, which applies them from ``results``.
    """
    resolver = resolve_ingest or _default_resolve_ingest
    errors: list[BaseException] = []
    for spec, kwargs in jobs:
        ingest = resolver(spec)
        if ingest is None:
            continue
        began = time.perf_counter()
        try:
            if settings is None:
                result = ingest(**kwargs)
            else:
                from spend_app.connections import execute

                result = execute(settings, pricing, spec, ingest, window)
                summary = usage_summary(result) if isinstance(result, dict) else None
                written = summary["written"] if summary else 0
                if results is not None and summary:
                    results[spec.key] = summary
                if side_effects and written > 0 and on_source_written is not None:
                    try:
                        on_source_written(spec.key, settings, pricing)
                    except Exception:
                        LOGGER.debug("Post-ingest hook failed for %s", spec.key, exc_info=True)
            if (
                isinstance(result, dict)
                and result.get("status") == "failed"
                and spec.stability != "experimental"
            ):
                errors.append(RuntimeError(f"{spec.key} reported failed collection"))
        except Exception as exc:  # noqa: BLE001 -- isolate individual adapter failures
            from spend_app.adapters.common import failed_result, public_error

            failed_result(
                database_path=settings.database_path
                if settings
                else kwargs["database_path"],
                source=spec.key,
                reason=public_error(exc),
            )
            if spec.stability == "experimental":
                continue
            errors.append(exc)
        finally:
            if timings is not None:
                timings[spec.key] = time.perf_counter() - began
    if errors:
        raise RuntimeError(f"{len(errors)} ingest job(s) failed") from errors[0]
