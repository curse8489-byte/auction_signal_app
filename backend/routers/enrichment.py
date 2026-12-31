"""Background Court Auction Photo/Docs Auto-Enricher Control Router."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import APIRouter, Query

from backend.bg_enricher import get_bg_enricher_status, start_bg_enricher, stop_bg_enricher
from backend.database import set_setting

router = APIRouter(prefix="/api/enricher", tags=["enrichment"])

_BUSY_CHECK_CALLBACK: Callable[[], bool] | None = None


def set_sync_busy_checker(fn: Callable[[], bool]) -> None:
    global _BUSY_CHECK_CALLBACK
    _BUSY_CHECK_CALLBACK = fn


@router.get("/status")
def api_enricher_status() -> dict[str, Any]:
    return get_bg_enricher_status()


@router.post("/start")
def api_enricher_start(
    batch_size: int = Query(default=40, ge=1, le=500),
    delay_sec: float = Query(default=3.5, ge=1.5, le=15.0),
    region: str = Query(default=""),
) -> dict[str, Any]:
    try:
        set_setting("auto_enrich_enabled", "1")
    except Exception:
        pass
    return start_bg_enricher(
        batch_size=batch_size,
        delay_sec=delay_sec,
        continuous=True,
        region=region,
        busy_check_fn=_BUSY_CHECK_CALLBACK,
    )


@router.post("/stop")
def api_enricher_stop() -> dict[str, Any]:
    try:
        set_setting("auto_enrich_enabled", "0")
    except Exception:
        pass
    return stop_bg_enricher()
