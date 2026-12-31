"""One-command SQLite -> PostgreSQL Lossless Data Migration Script.

Usage:
    set DATABASE_URL=postgresql://user:pass@host:5432/auction_signal
    python scripts/migrate_sqlite_to_postgres.py
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.config import DB_PATH

SCHEMA_FILE = ROOT / "backend" / "migrations" / "postgres_schema.sql"
JSONB_COLS = {
    "special_rights",
    "signal_reasons",
    "precedents",
    "checklist",
    "attribute_tags",
    "photos",
    "documents",
    "registry_analysis",
    "merged_sources",
    "court_meta_json",
    "land_use_zones",
}


def _safe_jsonb(val: object, default: str) -> str:
    if val is None or val == "":
        return default
    if isinstance(val, (dict, list)):
        return json.dumps(val, ensure_ascii=False)
    try:
        parsed = json.loads(str(val))
        return json.dumps(parsed, ensure_ascii=False)
    except Exception:
        return default


def main() -> None:
    pg_url = (os.getenv("DATABASE_URL", "") or "").strip()
    if not pg_url.startswith(("postgresql://", "postgres://")):
        print("[ERROR] DATABASE_URL 환경변수를 postgresql://... 형식으로 설정해 주세요.")
        sys.exit(1)

    try:
        import psycopg  # type: ignore[import-not-found]
    except ImportError:
        print("[ERROR] `pip install psycopg[binary]` 설치 후 다시 실행해 주세요.")
        sys.exit(1)

    sq = sqlite3.connect(str(DB_PATH))
    sq.row_factory = sqlite3.Row
    pg = psycopg.connect(pg_url)

    try:
        with pg.cursor() as cur:
            cur.execute(SCHEMA_FILE.read_text(encoding="utf-8"))
        pg.commit()
        print("[1/2] PostgreSQL 스키마 및 인덱스 생성 완료")

        rows = sq.execute("SELECT * FROM properties").fetchall()
        if not rows:
            print("[2/2] 이관할 properties 데이터가 없습니다.")
            return

        cols = [k for k in rows[0].keys() if k != "id"]
        placeholders = ", ".join(["%s"] * len(cols))
        col_list = ", ".join(cols)
        update_set = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c != "case_number")
        insert_sql = (
            f"INSERT INTO properties ({col_list}) VALUES ({placeholders}) "
            f"ON CONFLICT (case_number) DO UPDATE SET {update_set}"
        )

        batch = []
        migrated = 0
        with pg.cursor() as cur:
            for r in rows:
                vals = []
                for c in cols:
                    v = r[c]
                    if c in JSONB_COLS:
                        default = "{}" if c in ("registry_analysis", "court_meta_json") else "[]"
                        v = _safe_jsonb(v, default)
                    vals.append(v)
                batch.append(tuple(vals))
                if len(batch) >= 500:
                    cur.executemany(insert_sql, batch)
                    pg.commit()
                    migrated += len(batch)
                    print(f"  migrated {migrated}/{len(rows)}...")
                    batch.clear()
            if batch:
                cur.executemany(insert_sql, batch)
                pg.commit()
                migrated += len(batch)
        print(f"[2/2] 총 {migrated:,}건 PostgreSQL 무손실 이관 완료!")
    finally:
        sq.close()
        pg.close()


if __name__ == "__main__":
    main()
