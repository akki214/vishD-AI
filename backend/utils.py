from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from config.settings import get_settings


def local_tz() -> ZoneInfo:
    try:
        return ZoneInfo(get_settings().timezone)
    except Exception:  # noqa: BLE001
        return ZoneInfo("UTC")


def fmt_dt(dt: datetime | None, with_seconds: bool = True) -> str:
    if dt is None:
        return "—"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(local_tz()).strftime("%d %b %Y, %H:%M:%S" if with_seconds else "%d %b %Y, %H:%M")


def fmt_bytes(n: int | float | None) -> str:
    if n is None:
        return "—"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def pct(p: float | None, digits: int = 1) -> str:
    return "—" if p is None else f"{p * 100:.{digits}f}%"


def short_error(exc: BaseException) -> str:
    """First line of an exception message; safe to show in the UI."""
    msg = str(getattr(exc, "orig", None) or exc).strip().splitlines()
    return (msg[0] if msg else exc.__class__.__name__)[:300]
