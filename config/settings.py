"""Central configuration. Values come from environment variables / `.env`."""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from urllib.parse import quote_plus

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

APP_NAME = "vishD-AI"
APP_VERSION = "1.0.0"
ALLOWED_EXTENSIONS = (".wav", ".mp3", ".flac", ".ogg")
HARD_MAX_UPLOAD_MB = 200  # absolute ceiling regardless of Settings page values
MAX_TRANSCRIPT_CHARS = 20000
LANGUAGES = ["Hindi", "English", "Other"]

# Analytics dashboard
ERROR_CATEGORIES = ("invalid_audio", "missing_audio", "asr_failure", "model_failure",
                    "api_failure", "database_error", "other")
EXECUTION_STATUSES = ("success", "partial", "failed")
VOICE_LABELS = ("human", "AI-generated")
PHISHING_LABELS = ("legitimate_like", "phishing_like")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_num(name: str, default: float, cast=float):
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return cast(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    database_url: str
    upload_dir: Path
    audio_storage_dir: Path
    logs_dir: Path
    results_dir: Path
    models_dir: Path
    max_upload_mb: int
    max_audio_seconds: float
    min_audio_seconds: float
    keep_audio_files: bool
    demo_mode: bool
    timezone: str
    log_level: str
    asr_enabled: bool
    asr_model_size: str
    asr_device: str
    asr_compute_type: str


def _database_url() -> str:
    explicit = os.environ.get("DATABASE_URL", "").strip()
    if explicit:
        return explicit
    user = quote_plus(os.environ.get("DB_USER", "vishguard_user"))
    pwd = quote_plus(os.environ.get("DB_PASSWORD", ""))
    host = os.environ.get("DB_HOST", "localhost")
    port = int(_env_num("DB_PORT", 5432, int))
    name = os.environ.get("DB_NAME", "vishguard")
    return f"postgresql+psycopg://{user}:{pwd}@{host}:{port}/{name}"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    s = Settings(
        database_url=_database_url(),
        upload_dir=Path(os.environ.get("UPLOAD_DIR", BASE_DIR / "uploads")),
        audio_storage_dir=Path(os.environ.get("AUDIO_STORAGE_DIR", BASE_DIR / "audio_storage")),
        logs_dir=Path(os.environ.get("LOGS_DIR", BASE_DIR / "logs")),
        results_dir=Path(os.environ.get("RESULTS_DIR", BASE_DIR / "results")),
        models_dir=Path(os.environ.get("MODELS_DIR", BASE_DIR / "models")),
        max_upload_mb=min(int(_env_num("MAX_UPLOAD_MB", 25, int)), HARD_MAX_UPLOAD_MB),
        max_audio_seconds=_env_num("MAX_AUDIO_SECONDS", 300.0),
        min_audio_seconds=_env_num("MIN_AUDIO_SECONDS", 0.5),
        keep_audio_files=_env_bool("KEEP_AUDIO_FILES", True),
        demo_mode=_env_bool("DEMO_MODE", False),
        timezone=os.environ.get("APP_TIMEZONE", "Asia/Kolkata"),
        log_level=os.environ.get("LOG_LEVEL", "INFO"),
        asr_enabled=_env_bool("ASR_ENABLED", True),
        asr_model_size=os.environ.get("ASR_MODEL_SIZE", "small").strip() or "small",
        asr_device=os.environ.get("ASR_DEVICE", "cpu").strip() or "cpu",
        asr_compute_type=os.environ.get("ASR_COMPUTE_TYPE", "int8").strip() or "int8",
    )
    s.upload_dir.mkdir(parents=True, exist_ok=True)
    s.audio_storage_dir.mkdir(parents=True, exist_ok=True)
    s.logs_dir.mkdir(parents=True, exist_ok=True)
    s.results_dir.mkdir(parents=True, exist_ok=True)
    return s


def team_info() -> dict:
    """Optional About-page team details from .env (nothing is invented if unset)."""
    return {
        "Project team": os.environ.get("PROJECT_TEAM", "").strip(),
        "Guide / mentor": os.environ.get("PROJECT_GUIDE", "").strip(),
        "Institution": os.environ.get("PROJECT_INSTITUTION", "").strip(),
        "Programme": os.environ.get("PROJECT_PROGRAMME", "B.Tech").strip(),
    }


def dashboard_passwords() -> tuple[str, str]:
    """(viewer_password, admin_password) for the Streamlit login. Both empty = open local mode."""
    return (os.environ.get("DASHBOARD_PASSWORD", "").strip(),
            os.environ.get("DASHBOARD_ADMIN_PASSWORD", "").strip())


@dataclass(frozen=True)
class AuthSettings:
    """Account / login policy. All values are optional environment variables with safe defaults."""
    max_failed_attempts: int
    lockout_minutes: int
    remember_days: int
    min_password_length: int
    cookie_secure: bool


def auth_settings() -> AuthSettings:
    return AuthSettings(
        max_failed_attempts=max(3, int(_env_num("AUTH_MAX_FAILED_ATTEMPTS", 5, int))),
        lockout_minutes=max(1, int(_env_num("AUTH_LOCKOUT_MINUTES", 15, int))),
        remember_days=max(1, min(90, int(_env_num("AUTH_REMEMBER_DAYS", 30, int)))),
        min_password_length=max(8, int(_env_num("AUTH_MIN_PASSWORD_LENGTH", 10, int))),
        cookie_secure=_env_bool("AUTH_COOKIE_SECURE", False),  # set true when served over HTTPS
    )
