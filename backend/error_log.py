"""File-based event log for failures that cannot be written to PostgreSQL itself.

When the database is down, a failed *save* cannot be recorded in the database - so it is appended
to ``logs/error_events.jsonl`` instead. The Error Analysis page reads this file so that
"Database errors" is a real count, not a guess. No audio or transcript content is written here.
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path

from config.settings import get_settings

log = logging.getLogger("vishguard.error_log")
_lock = threading.Lock()
MAX_READ = 5000


def _path() -> Path:
    return get_settings().logs_dir / "error_events.jsonl"


def record(category: str, message: str, test_id: str | None = None, **extra) -> None:
    """Append one event. Never raises."""
    event = {"timestamp": datetime.now(timezone.utc).isoformat(), "category": category,
             "test_id": test_id, "message": (message or "")[:500], **extra}
    try:
        with _lock, open(_path(), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001
        log.error("Could not write error event: %s", exc)


def read_events(limit: int = MAX_READ) -> list[dict]:
    p = _path()
    if not p.is_file():
        return []
    events: list[dict] = []
    try:
        with open(p, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError as exc:
        log.error("Could not read error events: %s", exc)
    return events[-limit:]


def counts_by_category() -> dict[str, int]:
    out: dict[str, int] = {}
    for e in read_events():
        c = e.get("category", "other")
        out[c] = out.get(c, 0) + 1
    return out
