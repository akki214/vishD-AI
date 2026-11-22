"""Create the schema (idempotent, non-destructive).

Usage:  python -m database.init_db
"""
from __future__ import annotations

import sys

from sqlalchemy import text

from database.connection import MIGRATIONS_DIR, SCHEMA_FILE, TABLES, DatabaseError, get_engine, short_error


def _statements(sql: str) -> list[str]:
    lines = [ln for ln in sql.splitlines() if not ln.strip().startswith("--")]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


def init_schema() -> list[str]:
    """Apply schema.sql, then every database/migrations/*.sql in name order (all idempotent:
    CREATE ... IF NOT EXISTS / ADD COLUMN IF NOT EXISTS only). Returns table names."""
    try:
        files = [SCHEMA_FILE, *sorted(MIGRATIONS_DIR.glob("*.sql"))]
        with get_engine().begin() as conn:  # one transaction: all or nothing
            for f in files:
                for stmt in _statements(f.read_text(encoding="utf-8")):
                    conn.execute(text(stmt))
        return list(TABLES)
    except Exception as exc:  # noqa: BLE001
        raise DatabaseError(f"Could not initialise schema: {short_error(exc)}") from exc


def main() -> int:
    try:
        tables = init_schema()
    except DatabaseError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    print("[OK] Schema + migrations applied. Tables: " + ", ".join(tables))
    print("     Existing rows were not modified or deleted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
