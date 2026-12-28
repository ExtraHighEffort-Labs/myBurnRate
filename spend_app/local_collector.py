"""Persistent local collection and refresh controls, independent of dashboard routes."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from spend_app.config import Settings
from spend_app.db import initialize
from spend_app.price_feed import load_pricing


class LocalCollector:
    """One source of scheduler, history demand and pricing per service lifetime."""

    def __init__(self, settings: Settings, history_demand, scheduler_factory):
        self.settings = settings
        self.history_demand = history_demand
        initialize(settings.database_path)
        from spend_app.setup_checks import mark_new_installation
        from spend_app.sync import migrate_legacy_spoke_secrets

        mark_new_installation(settings.database_path)

        migrate_legacy_spoke_secrets(settings.database_path)
        from spend_app.setup_wizard import deprecated_account_env_warnings

        for warning in deprecated_account_env_warnings():
            logging.getLogger("burnrate.setup").warning(warning)
        self.pricing = load_pricing(settings)
        self.scheduler = (
            scheduler_factory(
                settings, self.pricing, history_active=history_demand.active
            )
            if scheduler_factory is not None
            else None
        )
        from spend_app.connections import Store

        Store(settings.database_path).bootstrap()

    def _nudge(self, *job_ids: str) -> None:
        for job_id in job_ids:
            try:
                self.scheduler.modify_job(job_id, next_run_time=datetime.now(UTC))
            except Exception:  # noqa: BLE001 -- handoff or shutdown can remove a job
                logging.getLogger("burnrate.scheduler").debug(
                    "Skipping refresh of unavailable job %s", job_id
                )

    def request_collection(self) -> None:
        scheduler = self.scheduler
        if self.history_demand.touch() and scheduler:
            from spend_app.freshness import collection_resumed

            collection_resumed()
            self._nudge("local-ingest", "provider-admin")

    def force_collection(self) -> None:
        """A user asked for a refresh: every source runs on the next pass, which starts now."""
        scheduler = self.scheduler
        if scheduler is None:
            return
        cadence = getattr(scheduler, "cadence", None)
        if cadence is not None:
            cadence.request_refresh()
        self._nudge("local-ingest")

    def collect_now(self) -> None:
        # The setup wizard's "check again": run the next collection pass and
        # quota poll now instead of waiting for their interval.
        scheduler = self.scheduler
        if scheduler is None:
            return
        from spend_app.freshness import collection_resumed

        cadence = getattr(scheduler, "cadence", None)
        if cadence is not None:
            cadence.request_refresh()  # a check again reads every source, however idle
        self.history_demand.touch()
        collection_resumed()
        self._nudge("local-ingest", "quota-poll")
