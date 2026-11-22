"""Database engine, transactions and health checks (SQLAlchemy 2 + psycopg 3)."""
from __future__ import annotations

import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from backend.utils import short_error  # noqa: F401  (re-exported)
from config.settings import get_settings

SCHEMA_FILE = Path(__file__).resolve().parent / "schema.sql"
MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
TABLES = ("audio_files", "analysis_results", "app_settings", "prediction_history", "model_evaluations",
          "users", "auth_sessions")


class DatabaseError(RuntimeError):
    """Raised with a short, user-presentable message (never contains passwords)."""


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    return create_engine(
        get_settings().database_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        connect_args={"connect_timeout": 5},
    )


def reset_engine() -> None:
    """Dispose the cached engine (used by tests and after config changes)."""
    if get_engine.cache_info().currsize:
        get_engine().dispose()
    get_engine.cache_clear()


@contextmanager
def transaction():
    """Yield a connection inside a transaction (commit on success, rollback on error)."""
    with get_engine().begin() as conn:
        yield conn


def check_connection() -> dict:
    """Real connectivity probe. Never raises."""
    started = time.perf_counter()
    try:
        with get_engine().connect() as conn:
            row = conn.execute(
                text("SELECT version(), current_database(), current_user, "
                     "pg_database_size(current_database())")
            ).one()
            tables = {
                t: conn.execute(
                    text("SELECT to_regclass(:name) IS NOT NULL"), {"name": f"public.{t}"}
                ).scalar_one()
                for t in TABLES
            }
        return {
            "ok": True,
            "server_version": row[0].split(",")[0],
            "database": row[1],
            "user": row[2],
            "size_bytes": int(row[3]),
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "tables_present": tables,
            "schema_ready": all(tables.values()),
            "error": None,
        }
    except Exception as exc:  # noqa: BLE001 - surfaced to the UI as a real error
        return {"ok": False, "error": short_error(exc), "schema_ready": False,
                "tables_present": {}, "latency_ms": None}
