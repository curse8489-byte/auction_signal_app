"""Database Engine Adapter (SQLite local <-> PostgreSQL commercial server).

- Reads `DATABASE_URL` from `.env`:
  - Default / empty / `sqlite://...` -> local SQLite (`data/auction_signal.db`)
  - `postgresql://...` or `postgres://...` -> PostgreSQL via psycopg / psycopg2
- Provides unified `translate_placeholders()` helper (`?` -> `%s` for PostgreSQL)
  and engine health metadata for `/api/system/integrity`.
"""

from __future__ import annotations

import os
from typing import Any

from backend.config import DB_PATH


def get_database_url() -> str:
    url = (os.getenv("DATABASE_URL", "") or "").strip()
    if url:
        return url
    return f"sqlite:///{DB_PATH}"


def get_db_dialect() -> str:
    url = get_database_url().lower()
    if url.startswith(("postgresql://", "postgres://")):
        return "postgresql"
    return "sqlite"


def translate_placeholders(sql: str, dialect: str | None = None) -> str:
    """Convert SQLite `?` placeholders to PostgreSQL `%s` when running on PostgreSQL."""
    eff = dialect or get_db_dialect()
    if eff == "postgresql":
        return sql.replace("?", "%s")
    return sql


def get_db_status() -> dict[str, Any]:
    dialect = get_db_dialect()
    pg_driver = False
    for mod in ("psycopg", "psycopg2"):
        try:
            __import__(mod)
            pg_driver = True
            break
        except ImportError:
            continue
    return {
        "dialect": dialect,
        "postgres_driver_installed": pg_driver,
        "migration_ready": True,
        "schema_path": "backend/migrations/postgres_schema.sql",
    }
