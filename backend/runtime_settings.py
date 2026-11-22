"""User-adjustable settings: env defaults, overridden by values saved in PostgreSQL."""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields

from config.settings import HARD_MAX_UPLOAD_MB, LANGUAGES, get_settings


@dataclass
class RuntimeSettings:
    default_language: str = "Hindi"
    max_upload_mb: int = 25
    max_audio_seconds: float = 300.0
    min_audio_seconds: float = 0.5
    keep_audio_files: bool = True      # master switch: permanent audio storage (per-test consent still needed)
    store_transcripts: bool = True
    audio_retention_days: int = 0      # delete stored audio files older than this (0 = never)
    record_retention_days: int = 0     # delete whole records older than this (0 = keep forever)
    rows_per_page: int = 25
    show_raw_json: bool = False


def _coerce(name: str, raw, default):
    try:
        if isinstance(default, bool):
            return str(raw).strip().lower() in {"1", "true", "yes", "on"}
        if isinstance(default, int):
            return int(float(raw))
        if isinstance(default, float):
            return float(raw)
        return str(raw)
    except (TypeError, ValueError):
        return default


def sanitize(s: RuntimeSettings) -> RuntimeSettings:
    s.max_upload_mb = max(1, min(int(s.max_upload_mb), HARD_MAX_UPLOAD_MB))
    s.max_audio_seconds = max(1.0, min(float(s.max_audio_seconds), 3600.0))
    s.min_audio_seconds = max(0.1, min(float(s.min_audio_seconds), s.max_audio_seconds))
    s.audio_retention_days = max(0, int(s.audio_retention_days))
    s.record_retention_days = max(0, int(s.record_retention_days))
    s.rows_per_page = s.rows_per_page if s.rows_per_page in (10, 25, 50, 100) else 25
    if s.default_language not in LANGUAGES:
        s.default_language = "Hindi"
    return s


def env_defaults() -> RuntimeSettings:
    e = get_settings()
    return sanitize(RuntimeSettings(
        max_upload_mb=e.max_upload_mb, max_audio_seconds=e.max_audio_seconds,
        min_audio_seconds=e.min_audio_seconds, keep_audio_files=e.keep_audio_files))


def load() -> tuple[RuntimeSettings, str | None]:
    """Return (settings, db_error). Falls back to env defaults if the DB is unreachable."""
    base = env_defaults()
    try:
        from database import repository

        saved = repository.get_app_settings()
    except Exception as exc:  # noqa: BLE001
        return base, str(exc).splitlines()[0][:200]
    for f in fields(RuntimeSettings):
        if f.name in saved:
            setattr(base, f.name, _coerce(f.name, saved[f.name], getattr(base, f.name)))
    return sanitize(base), None


def save(s: RuntimeSettings) -> RuntimeSettings:
    from database import repository

    s = sanitize(s)
    repository.set_app_settings(asdict(s))
    return s
