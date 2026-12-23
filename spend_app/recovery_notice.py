"""What to tell a person after their damaged usage database was replaced.

``db.initialize`` keeps a receipt of the last automatic recovery in ``app_meta``.
This turns it into one notice for the window and one line for Diagnostics. It
only reads: the receipt stays as it was written.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from spend_app.timeutil import parse_utc

RECEIPT_KEY = "db_recovery.last"
#: Preference holding the receipt time of the notice this person closed.
DISMISSED_KEY = "dismissedRecovery"
#: An older recovery is history: Diagnostics keeps it, the window does not bring it up.
NOTICE_DAYS = 30
_BACKUP_STAMP = re.compile(r"(\d{8})T(\d{6})")


def read_receipt(database_path: Path) -> dict | None:
    """The saved receipt, or ``None``. Never creates or changes a database."""
    from spend_app.db import connect_readonly

    try:
        with connect_readonly(Path(database_path), busy_timeout_ms=2000) as connection:
            row = connection.execute(
                "SELECT value FROM app_meta WHERE key=?", (RECEIPT_KEY,)
            ).fetchone()
        receipt = json.loads(row[0]) if row and row[0] else None
    except (sqlite3.Error, OSError, ValueError, TypeError):
        return None
    return receipt if isinstance(receipt, dict) else None


def restored(receipt: dict) -> bool:
    return str(receipt.get("action") or "") == "restored_backup"


def backup_time(receipt: dict) -> datetime | None:
    """When the restored backup was made, read from its own file name."""
    match = _BACKUP_STAMP.search(str(receipt.get("restoredFrom") or ""))
    if match is None:
        return None
    try:
        return datetime.strptime("".join(match.groups()), "%Y%m%d%H%M%S").replace(tzinfo=UTC)
    except ValueError:
        return None


def kept_folder(database_path: Path, receipt: dict) -> Path | None:
    """The folder with the damaged file, only when it is the one recovery makes."""
    name = Path(str(receipt.get("quarantineDir") or "")).name
    if not name.startswith("corrupt-"):
        return None
    folder = Path(database_path).parent / "backups" / name
    try:
        return folder if folder.is_dir() else None
    except OSError:
        return None


def build_notice(
    database_path: Path, *, dismissed: object = None, now: datetime | None = None
) -> dict | None:
    """The notice for the window, or ``None`` when there is nothing left to say."""
    receipt = read_receipt(database_path)
    happened = parse_utc(str(receipt.get("at") or "")) if receipt else None
    if receipt is None or happened is None or str(dismissed or "") == str(receipt["at"]):
        return None
    if (now or datetime.now(UTC)) - happened > timedelta(days=NOTICE_DAYS):
        return None
    made = backup_time(receipt)
    return {
        "id": str(receipt["at"]),
        "kind": "restored" if restored(receipt) else "fresh",
        "backupAt": made.isoformat() if made else None,
        "hasFile": kept_folder(database_path, receipt) is not None,
    }


def _day(moment: datetime | None) -> str:
    if moment is None:
        return "an unknown date"
    local = moment.astimezone()
    return f"{local:%b} {local.day}, {local.year}"


def health_detail(receipt: dict | None, size: str) -> str:
    """The Diagnostics line for a database that passes its check."""
    if not receipt:
        return f"Healthy ({size})."
    when = _day(parse_utc(str(receipt.get("at") or "")))
    if restored(receipt):
        return f"Healthy ({size}). Restored from a backup on {when}."
    return f"Healthy ({size}). Started new on {when} because the old file was damaged."
