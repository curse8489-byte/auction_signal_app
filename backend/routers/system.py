"""System Observability, Error Log Summary & Database Data-Integrity Router."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from backend.core.db_adapter import get_db_status
from backend.core.logging_config import LOGS_DIR
from backend.database import _REAL_ESTATE_ONLY_SQL, _active_status_sql, _connect

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/integrity")
def api_system_integrity() -> dict[str, Any]:
    """Commercial-grade database integrity & error-log health check."""
    a_sql, a_params = _active_status_sql()
    conn = _connect()
    try:
        total = int(conn.execute("SELECT COUNT(*) FROM properties").fetchone()[0] or 0)
        active_re = int(
            conn.execute(
                f"SELECT COUNT(*) FROM properties WHERE ({_REAL_ESTATE_ONLY_SQL}) AND {a_sql}",
                a_params,
            ).fetchone()[0]
            or 0
        )
        missing_coords = int(
            conn.execute(
                f"""
                SELECT COUNT(*) FROM properties
                 WHERE ({_REAL_ESTATE_ONLY_SQL}) AND {a_sql}
                   AND (lat IS NULL OR lng IS NULL OR lat < 33 OR lat > 39 OR lng < 124 OR lng > 132)
                """,
                a_params,
            ).fetchone()[0]
            or 0
        )
        zero_price_re = int(
            conn.execute(
                f"""
                SELECT COUNT(*) FROM properties
                 WHERE ({_REAL_ESTATE_ONLY_SQL}) AND {a_sql}
                   AND source != '파산재산'
                   AND (appraisal_price IS NULL OR appraisal_price <= 0 OR min_price IS NULL OR min_price <= 0)
                """,
                a_params,
            ).fetchone()[0]
            or 0
        )
        with_docs = int(
            conn.execute(
                f"""
                SELECT COUNT(*) FROM properties
                 WHERE ({_REAL_ESTATE_ONLY_SQL}) AND {a_sql}
                   AND documents IS NOT NULL AND TRIM(documents) NOT IN ('', '[]')
                """,
                a_params,
            ).fetchone()[0]
            or 0
        )
        grade_rows = conn.execute(
            f"SELECT signal_grade, COUNT(*) FROM properties WHERE ({_REAL_ESTATE_ONLY_SQL}) AND {a_sql} GROUP BY signal_grade",
            a_params,
        ).fetchall()
        grades = {str(r[0] or "미분석"): int(r[1] or 0) for r in grade_rows}
    finally:
        conn.close()

    err_log_path = LOGS_DIR / "error.log"
    recent_error_lines = 0
    if err_log_path.exists():
        try:
            recent_error_lines = sum(1 for _ in err_log_path.open("r", encoding="utf-8", errors="ignore"))
        except Exception:
            recent_error_lines = 0

    coord_coverage_pct = round(((active_re - missing_coords) / active_re) * 100.0, 2) if active_re > 0 else 100.0
    healthy = (zero_price_re == 0) and (coord_coverage_pct >= 98.0)

    return {
        "status": "healthy" if healthy else "degraded",
        "total_properties": total,
        "active_real_estate": active_re,
        "coord_coverage_pct": coord_coverage_pct,
        "missing_coords": missing_coords,
        "zero_price_anomalies": zero_price_re,
        "active_with_docs": with_docs,
        "grades": grades,
        "database": get_db_status(),
        "logging": {
            "logs_dir": str(LOGS_DIR),
            "error_log_exists": err_log_path.exists(),
            "error_log_lines": recent_error_lines,
        },
    }
