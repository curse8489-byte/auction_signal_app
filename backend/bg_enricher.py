"""Background Auto-Enricher Worker for Court Auction Site Photos & Official 3-Docs.

Safely enriches top active court auction properties missing real site photos in priority order
(lowest IDs / top sorted active court auctions first):
- Configurable batch size (default 40 per run)
- Polite delay between court requests (default 3.0s)
- Immediate stop on CAPTCHA detection OR 2 consecutive errors
- Calls sync_court_docs_for_property(prop_id) to pull real site photos (csPicLst),
  매각물건명세서, 현황조사서, is_share, csNm, 말소기준권리 into SQLite
- Immediately invalidates satellite fallback thumb (data/thumbs/prop_{id}.jpg) so UI upgrades
  to the real site photo without waiting for cache expiration.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.courtauction_docs import sync_court_docs_for_property
from backend.database import _REAL_ESTATE_ONLY_SQL, _active_status_sql, _connect, get_property, upsert_property
from backend.signal_engine import analyze_property_text
from backend.thumb_renderer import invalidate_property_thumb

logger = logging.getLogger(__name__)

_MAX_RECENT = 20
_CONSECUTIVE_ERROR_LIMIT = 4
_COVERAGE_CACHE_TTL_SEC = 20.0


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class _BackgroundEnricher:
    """Thread-safe singleton background worker for polite court auction photo/doc enrichment."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._state: dict[str, Any] = self._empty_state()
        self._coverage_cache: dict[str, Any] = {}
        self._coverage_cache_ts: float = 0.0
        self._coverage_cache_key: str = ""

    @staticmethod
    def _empty_state() -> dict[str, Any]:
        return {
            "running": False,
            "started_at": "",
            "finished_at": "",
            "batch_size": 40,
            "delay_sec": 3.0,
            "region": "",
            "total_candidates": 0,
            "processed": 0,
            "enriched": 0,
            "photos_added": 0,
            "docs_added": 0,
            "skipped": 0,
            "errors": 0,
            "consecutive_errors": 0,
            "stopped_reason": "",
            "current_prop_id": None,
            "current_case_number": "",
            "recent_items": [],
        }

    def _compute_coverage(self, db_path: Path | None = None, region: str = "") -> dict[str, Any]:
        norm_region = (region or "").strip()
        cache_key = f"{db_path or ''}|{norm_region}"
        now = time.monotonic()
        if (
            self._coverage_cache
            and self._coverage_cache_key == cache_key
            and (now - self._coverage_cache_ts) < _COVERAGE_CACHE_TTL_SEC
        ):
            return dict(self._coverage_cache)

        a_sql, a_params = _active_status_sql()
        region_sql = " AND region = ?" if norm_region else ""
        params = (*a_params, norm_region) if norm_region else tuple(a_params)
        conn = _connect(db_path)
        try:
            row = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS active_total,
                    SUM(CASE WHEN court_docs_synced_at IS NOT NULL AND TRIM(court_docs_synced_at) != '' THEN 1 ELSE 0 END) AS synced_total,
                    SUM(CASE WHEN documents IS NOT NULL AND TRIM(documents) NOT IN ('', '[]') THEN 1 ELSE 0 END) AS with_docs_total,
                    SUM(CASE WHEN COALESCE(is_favorite, 0) = 1
                              AND (court_docs_synced_at IS NULL OR TRIM(court_docs_synced_at) = '')
                             THEN 1 ELSE 0 END) AS favorites_pending
                  FROM properties
                 WHERE (source = '대법원경매' OR case_number LIKE '%타경%')
                   AND ({_REAL_ESTATE_ONLY_SQL})
                   AND {a_sql}
                   {region_sql}
                """,
                params,
            ).fetchone()
            active_total = int((row["active_total"] if row else 0) or 0)
            synced_total = int((row["synced_total"] if row else 0) or 0)
            with_docs_total = int((row["with_docs_total"] if row else 0) or 0)
            favorites_pending = int((row["favorites_pending"] if row else 0) or 0)
            remaining_total = max(0, active_total - synced_total)
            coverage_pct = round((synced_total / active_total) * 100.0, 1) if active_total > 0 else 0.0
            cov = {
                "region": norm_region,
                "active_total": active_total,
                "synced_total": synced_total,
                "with_docs_total": with_docs_total,
                "remaining_total": remaining_total,
                "favorites_pending": favorites_pending,
                "coverage_pct": coverage_pct,
            }
            self._coverage_cache = cov
            self._coverage_cache_ts = now
            self._coverage_cache_key = cache_key
            return dict(cov)
        except Exception:
            return {
                "region": norm_region,
                "active_total": 0,
                "synced_total": 0,
                "with_docs_total": 0,
                "remaining_total": 0,
                "favorites_pending": 0,
                "coverage_pct": 0.0,
            }
        finally:
            conn.close()

    def _select_candidates(self, batch_size: int, db_path: Path | None, region: str = "") -> list[tuple[int, str]]:
        a_sql, a_params = _active_status_sql()
        norm_region = (region or "").strip()
        region_order_sql = "CASE WHEN region = ? THEN 0 ELSE 1 END ASC," if norm_region else ""
        params = (*a_params, norm_region, int(batch_size)) if norm_region else (*a_params, int(batch_size))
        conn = _connect(db_path)
        try:
            rows = conn.execute(
                f"""
                SELECT id, case_number
                  FROM properties
                 WHERE (source = '대법원경매' OR case_number LIKE '%타경%')
                   AND ({_REAL_ESTATE_ONLY_SQL})
                   AND {a_sql}
                   AND (
                        court_docs_synced_at IS NULL
                        OR TRIM(court_docs_synced_at) = ''
                        OR photos IS NULL OR TRIM(photos) = '' OR TRIM(photos) = '[]'
                        OR COALESCE(documents, '') NOT LIKE '%매각물건명세서%'
                   )
                 ORDER BY
                   CASE WHEN COALESCE(is_favorite, 0) = 1 THEN 0 ELSE 1 END ASC,
                   {region_order_sql}
                   CASE WHEN court_docs_synced_at IS NULL OR TRIM(court_docs_synced_at) = '' THEN 0 ELSE 1 END ASC,
                   CASE WHEN sale_date IS NOT NULL AND sale_date != '' AND sale_date != '2999-12-30' THEN sale_date ELSE '9999-99-99' END ASC,
                   id ASC
                 LIMIT ?
                """,
                params,
            ).fetchall()
            return [(int(r["id"]), str(r["case_number"] or "")) for r in rows]
        finally:
            conn.close()

    def start(
        self,
        *,
        batch_size: int = 40,
        delay_sec: float = 3.5,
        continuous: bool = True,
        rest_between_batches_sec: float = 45.0,
        region: str = "",
        busy_check_fn: Any = None,
        db_path: Path | None = None,
    ) -> dict[str, Any]:
        cap = max(1, min(200, int(batch_size or 40)))
        delay = max(1.5, float(delay_sec if delay_sec is not None else 3.5))
        norm_region = (region or "").strip()

        with self._lock:
            if self._state["running"] and self._thread is not None and self._thread.is_alive():
                return {
                    "ok": True,
                    "already_running": True,
                    "message": "백그라운드 현장사진·서류 자동 보강이 이미 실행 중입니다.",
                    "status": self._snapshot_unlocked(),
                }
            self._stop_event.clear()
            self._state = self._empty_state()
            self._state.update(
                {
                    "running": True,
                    "continuous": bool(continuous),
                    "started_at": _now_iso(),
                    "batch_size": cap,
                    "delay_sec": delay,
                    "region": norm_region,
                }
            )
            self._thread = threading.Thread(
                target=self._run_worker,
                args=(cap, delay, bool(continuous), max(15.0, float(rest_between_batches_sec)), norm_region, busy_check_fn, db_path),
                name="bg-court-photo-enricher",
                daemon=True,
            )
            self._thread.start()
            region_hint = f"[{norm_region} 우선] " if norm_region else ""
            return {
                "ok": True,
                "already_running": False,
                "message": f"{region_hint}관심물건·매각임박순 현장사진·3종서류 자동 보강을 시작했습니다 ({'연속 자동모드' if continuous else f'최대 {cap}건'}).",
                "status": self._snapshot_unlocked(),
            }

    def stop(self, timeout: float = 5.0) -> dict[str, Any]:
        self._stop_event.set()
        with self._lock:
            t = self._thread
            if self._state["running"] and not self._state["stopped_reason"]:
                self._state["stopped_reason"] = "사용자 요청으로 중지됨"
        if t is not None and t.is_alive():
            t.join(timeout=timeout)
        with self._lock:
            self._state["running"] = False
            if not self._state["finished_at"]:
                self._state["finished_at"] = _now_iso()
            self._state["current_prop_id"] = None
            self._state["current_case_number"] = ""
            snap = self._snapshot_unlocked()
        return {"ok": True, "message": "백그라운드 자동 보강 워커를 중지했습니다.", "status": snap}

    def _snapshot_unlocked(self) -> dict[str, Any]:
        alive = bool(self._thread is not None and self._thread.is_alive())
        snap = dict(self._state)
        snap["running"] = bool(snap["running"] and alive)
        snap["recent_items"] = [dict(x) for x in self._state["recent_items"]]
        return snap

    def get_status(self, db_path: Path | None = None) -> dict[str, Any]:
        with self._lock:
            snap = self._snapshot_unlocked()
            active_region = str(snap.get("region") or "")
        snap["coverage"] = self._compute_coverage(db_path=db_path, region=active_region)
        return snap

    def _push_recent_unlocked(self, item: dict[str, Any]) -> None:
        self._state["recent_items"].insert(0, item)
        if len(self._state["recent_items"]) > _MAX_RECENT:
            del self._state["recent_items"][_MAX_RECENT:]

    def _run_worker(
        self,
        batch_size: int,
        delay_sec: float,
        continuous: bool,
        rest_between_batches_sec: float,
        region: str,
        busy_check_fn: Any,
        db_path: Path | None,
    ) -> None:
        try:
            consecutive_errors = 0
            while not self._stop_event.is_set():
                # Yield politely while foreground/continuous court list sync is actively fetching
                if callable(busy_check_fn):
                    try:
                        if busy_check_fn():
                            if self._stop_event.wait(10.0):
                                break
                            continue
                    except Exception:
                        pass

                candidates = self._select_candidates(batch_size, db_path, region=region)
                with self._lock:
                    self._state["total_candidates"] = len(candidates)

                if not candidates:
                    if not continuous:
                        with self._lock:
                            self._state["stopped_reason"] = "미보강 진행 경매물건이 모두 완료되었습니다."
                        break
                    # In continuous mode, sleep 5 min then check for newly synced or D-7 items
                    if self._stop_event.wait(300.0):
                        break
                    continue

                stopped_for_safety = False
                for idx, (prop_id, case_no) in enumerate(candidates):
                    if self._stop_event.is_set():
                        with self._lock:
                            if not self._state["stopped_reason"]:
                                self._state["stopped_reason"] = "사용자 요청으로 중지됨"
                        stopped_for_safety = True
                        break

                    if callable(busy_check_fn):
                        try:
                            if busy_check_fn():
                                break
                        except Exception:
                            pass

                    with self._lock:
                        self._state["current_prop_id"] = prop_id
                        self._state["current_case_number"] = case_no

                    try:
                        res = sync_court_docs_for_property(prop_id, force=False, skip_kapanet=True, db_path=db_path)
                    except Exception as exc:
                        logger.warning("bg_enricher unexpected error on prop_id=%s: %s", prop_id, exc)
                        res = {"ok": False, "error": str(exc)}

                    if res.get("blocked"):
                        with self._lock:
                            self._state["processed"] += 1
                            self._state["errors"] += 1
                            self._state["consecutive_errors"] = consecutive_errors + 1
                            self._state["stopped_reason"] = "대법원 보안문자(CAPTCHA) 감지 — 안전을 위해 즉시 중단"
                            self._push_recent_unlocked(
                                {
                                    "prop_id": prop_id,
                                    "case_number": case_no,
                                    "ok": False,
                                    "blocked": True,
                                    "error": res.get("error", "CAPTCHA 감지"),
                                    "timestamp": _now_iso(),
                                }
                            )
                        stopped_for_safety = True
                        break

                    if res.get("ok"):
                        consecutive_errors = 0
                        photos_saved = int(res.get("photos_saved") or 0)
                        docs_dict = res.get("docs") or {}
                        docs_saved = sum(1 for v in docs_dict.values() if isinstance(v, dict) and v.get("saved"))
                        if photos_saved > 0 or (res.get("property") or {}).get("photos"):
                            invalidate_property_thumb(prop_id)

                        # Auto-upgrade legal rights analysis with free Gemini key right after docs are enriched
                        try:
                            gm_keys_raw = os.getenv("GEMINI_API_KEYS", "") or os.getenv("GEMINI_API_KEY", "")
                            gm_first = next((k.strip() for k in gm_keys_raw.split(",") if k.strip()), "")
                            refreshed_prop = get_property(prop_id, db_path=db_path)
                            if (
                                gm_first
                                and refreshed_prop
                                and str(refreshed_prop.get("analysis_engine") or "") != "gemini"
                                and len(str(refreshed_prop.get("raw_text") or "")) >= 250
                            ):
                                ai_an = analyze_property_text(
                                    str(refreshed_prop.get("raw_text") or ""),
                                    metadata=refreshed_prop,
                                    use_gemini=True,
                                    gemini_api_key=gm_first,
                                    rate_limit_seconds=4.0,
                                )
                                if ai_an:
                                    upsert_property({**refreshed_prop, **ai_an}, db_path=db_path)
                        except Exception as ai_exc:
                            logger.debug("bg_enricher auto AI upgrade skipped on prop_id=%s: %s", prop_id, ai_exc)

                        with self._lock:
                            self._state["processed"] += 1
                            self._state["consecutive_errors"] = 0
                            if photos_saved > 0 or docs_saved > 0 or not res.get("cached"):
                                self._state["enriched"] += 1
                            else:
                                self._state["skipped"] += 1
                            self._state["photos_added"] += photos_saved
                            self._state["docs_added"] += docs_saved
                            self._push_recent_unlocked(
                                {
                                    "prop_id": prop_id,
                                    "case_number": case_no,
                                    "ok": True,
                                    "cached": bool(res.get("cached")),
                                    "photos_saved": photos_saved,
                                    "docs_saved": docs_saved,
                                    "timestamp": _now_iso(),
                                }
                            )
                    elif res.get("skipped"):
                        with self._lock:
                            self._state["processed"] += 1
                            self._state["skipped"] += 1
                    else:
                        consecutive_errors += 1
                        err_msg = str(res.get("error") or "대법원 서류 조회 실패")
                        with self._lock:
                            self._state["processed"] += 1
                            self._state["errors"] += 1
                            self._state["consecutive_errors"] = consecutive_errors
                            self._push_recent_unlocked(
                                {
                                    "prop_id": prop_id,
                                    "case_number": case_no,
                                    "ok": False,
                                    "error": err_msg,
                                    "timestamp": _now_iso(),
                                }
                            )
                        if consecutive_errors >= _CONSECUTIVE_ERROR_LIMIT:
                            with self._lock:
                                self._state["stopped_reason"] = (
                                    f"연속 {_CONSECUTIVE_ERROR_LIMIT}회 오류 발생 — 안전을 위해 자동 중단 ({err_msg})"
                                )
                            stopped_for_safety = True
                            break

                    if idx + 1 < len(candidates) and not res.get("cached"):
                        if self._stop_event.wait(delay_sec):
                            with self._lock:
                                if not self._state["stopped_reason"]:
                                    self._state["stopped_reason"] = "사용자 요청으로 중지됨"
                            stopped_for_safety = True
                            break

                if stopped_for_safety or not continuous:
                    break
                # Safe cool-down between continuous batches
                if self._stop_event.wait(rest_between_batches_sec):
                    break

            with self._lock:
                if not self._state["stopped_reason"]:
                    self._state["stopped_reason"] = (
                        f"배치 완료 ({self._state['enriched']}건 보강 · 사진 {self._state['photos_added']}장 · 서류 {self._state['docs_added']}건)"
                    )
        except Exception as exc:
            logger.exception("bg_enricher fatal error")
            with self._lock:
                self._state["stopped_reason"] = f"예기치 못한 오류로 중단: {exc}"
        finally:
            with self._lock:
                self._state["running"] = False
                self._state["finished_at"] = _now_iso()
                self._state["current_prop_id"] = None
                self._state["current_case_number"] = ""


_ENRICHER = _BackgroundEnricher()


def start_bg_enricher(
    batch_size: int = 40,
    delay_sec: float = 3.5,
    continuous: bool = True,
    rest_between_batches_sec: float = 45.0,
    region: str = "",
    busy_check_fn: Any = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Start background auto-enricher for top active court auction properties missing docs/photos."""
    return _ENRICHER.start(
        batch_size=batch_size,
        delay_sec=delay_sec,
        continuous=continuous,
        rest_between_batches_sec=rest_between_batches_sec,
        region=region,
        busy_check_fn=busy_check_fn,
        db_path=db_path,
    )


def stop_bg_enricher(timeout: float = 5.0) -> dict[str, Any]:
    """Stop the background auto-enricher cleanly."""
    return _ENRICHER.stop(timeout=timeout)


def get_bg_enricher_status() -> dict[str, Any]:
    """Return live progress and statistics of the background auto-enricher."""
    return _ENRICHER.get_status()
