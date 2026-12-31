from __future__ import annotations

import asyncio
import os
import re
import tempfile
import threading
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from email.parser import BytesParser
from email.policy import default as email_default_policy
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.config import (
    APP_ROOT,
    DB_PATH,
    DEFAULT_RATE_LIMIT_SECONDS,
    DOCS_DIR,
    DROPBOX_DIR,
    FRONTEND_DIR,
    OPEN_LAW_MCP_URL,
    PHOTOS_DIR,
    ensure_directories,
)
from backend.database import (
    add_property_document,
    add_property_photos,
    compute_search_funnel,
    delete_property,
    get_calendar_summary,
    get_property,
    get_redev_summary,
    get_setting,
    get_stats,
    increment_view_count,
    init_db,
    refresh_expired_statuses,
    save_registry_analysis,
    search_properties,
    set_setting,
    toggle_favorite,
    update_checklist,
    upsert_property,
)
from backend.ai_analyst import generate_ai_report
from backend.signal_engine import analyze_property_text
from backend.vworld_search import is_poi_or_station_token, resolve_location_via_vworld
from backend.auto_watcher import auto_watcher, fetch_pdf_from_url
from backend.gov_apis import enrich_property_from_gov_apis, sync_seoul_redev_zones
from backend.redev_api import fetch_redev_polygons
from backend.zone_boundary_loader import query_ud602_zones_list
from backend.registry_analyzer import analyze_registry_text
from backend.ingest_dropbox import (
    SUPPORTED_EXTENSIONS,
    detect_doc_type,
    extract_images_from_pdf,
    extract_text_from_file,
    extract_text_with_meta,
    ingest_single_file,
    scan_dropbox,
)
from backend.courtauction_docs import (
    COURT_DOCS_DIR,
    sync_court_docs_for_property,
    verify_court_property_live,
)
from backend.ingest_bankruptcy import sync_all_bankruptcy
from backend.ingest_courtauction import (
    repair_misclassified_property_types,
    sync_courtauction_continuous,
    sync_courtauction_playwright,
)
from backend.ingest_madangs import (
    MISSING_KEY_GUIDE as MADANGS_MISSING_KEY_GUIDE,
    get_effective_madangs_key,
    sync_madangs_auctions,
    test_madangs_connection,
)
from backend.ingest_onbid import fetch_onbid_detail_and_attach, sync_onbid
from backend.nl_search import parse_nl_query
from backend.onbid_docs import ONBID_DOCS_DIR, sync_onbid_property_docs
from backend.permit_advisor import filter_and_score_for_permit


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_directories()
    COURT_DOCS_DIR.mkdir(parents=True, exist_ok=True)
    init_db()
    try:
        refresh_expired_statuses()
        repair_misclassified_property_types()
    except Exception:
        pass
    watch_dl_raw = (get_setting("watch_downloads", "1") or "1").strip().lower()
    watch_dl_enabled = watch_dl_raw in {"1", "true", "yes", "on"}
    auto_watcher.set_watch_downloads(watch_dl_enabled)
    auto_watcher.start()

    # v38: Auto-start polite background doc/photo enricher + periodic nationwide court/bankruptcy sync
    # so users never need to manually re-click start buttons on every launch!
    _boot_stop = threading.Event()

    def _boot_auto_workers() -> None:
        if _boot_stop.wait(6.0):
            return
        try:
            auto_enrich = (get_setting("auto_enrich_enabled", "1") or "1").strip().lower() in {"1", "true", "yes", "on"}
            if auto_enrich:
                from backend.bg_enricher import start_bg_enricher

                start_bg_enricher(
                    batch_size=25,
                    delay_sec=4.0,
                    continuous=True,
                    rest_between_batches_sec=45.0,
                    busy_check_fn=lambda: bool(_SYNC_STATE.get("running")),
                )
        except Exception:
            pass

        # Periodic polite incremental court + bankruptcy sync loop (runs 1 safe batch, then yields 12 min to bg_enricher)
        while not _boot_stop.is_set():
            try:
                auto_sync = (get_setting("auto_court_sync_enabled", "1") or "1").strip().lower() in {"1", "true", "yes", "on"}
                if auto_sync and not _SYNC_STATE.get("running"):
                    reg = (get_setting("courtauction_regions", "전국") or "전국").strip() or "전국"
                    try:
                        cap = max(40, min(200, int(get_setting("courtauction_max_items", "120") or "120")))
                    except ValueError:
                        cap = 120
                    api_sync_court_bankruptcy(
                        CourtBankruptcySyncRequest(
                            max_notices=15,
                            court_regions=reg,
                            court_max_items=cap,
                            auto_fill_all=False,
                            batch_rest_sec=35,
                            use_gemini=False,
                        )
                    )
            except Exception:
                pass
            if _boot_stop.wait(720.0):
                break

    threading.Thread(target=_boot_auto_workers, name="v38-auto-workers-boot", daemon=True).start()
    try:
        yield
    finally:
        _boot_stop.set()
        _SYNC_STOP_EVENT.set()
        try:
            from backend.bg_enricher import stop_bg_enricher

            stop_bg_enricher(timeout=2.0)
        except Exception:
            pass
        auto_watcher.stop()


ensure_directories()
FRONTEND_DIR.mkdir(parents=True, exist_ok=True)
PHOTOS_DIR.mkdir(parents=True, exist_ok=True)
DOCS_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(
    title="부동산 경매·공매 권리분석 시그널 앱 (0원 로컬 퍼스트)",
    version="1.0.0",
    lifespan=lifespan,
)

_raw_origins = os.getenv("ALLOWED_ORIGINS", "").strip()
_allowed_origins = (
    [o.strip() for o in _raw_origins.split(",") if o.strip()]
    if _raw_origins
    else [
        "http://127.0.0.1:8765",
        "http://localhost:8765",
        "http://127.0.0.1:8781",
        "http://localhost:8781",
        "http://127.0.0.1:8000",
        "http://localhost:8000",
    ]
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-Admin-Token"],
)

_HEAVY_RATE_BUCKETS: dict[str, list[float]] = defaultdict(list)
_HEAVY_RATE_LOCK = threading.Lock()
_HEAVY_ENDPOINTS = (
    "/ai-report",
    "/sync-court-docs",
    "/sync-onbid-docs",
    "/verify-live",
    "/api/search/parse",
    "/api/onbid/sync",
    "/api/sync/court-bankruptcy",
)
_ADMIN_PROTECTED_PREFIXES = (
    "/api/settings",
    "/api/onbid/sync",
    "/api/sync/court-bankruptcy",
    "/api/sync/pause",
    "/api/dropbox/",
    "/api/watcher/config",
)


@app.middleware("http")
async def security_and_rate_limit_middleware(request: Request, call_next):
    path = request.url.path
    method = request.method.upper()

    # 1. Optional Admin Token Guard when ADMIN_API_TOKEN is configured (for cloud/public SaaS deployment)
    admin_token = os.getenv("ADMIN_API_TOKEN", "").strip()
    if admin_token and method in ("POST", "PUT", "DELETE"):
        is_admin_route = any(path.startswith(p) for p in _ADMIN_PROTECTED_PREFIXES) or (
            method == "DELETE" and path.startswith("/api/properties/")
        )
        if is_admin_route:
            provided = (request.headers.get("X-Admin-Token") or "").strip()
            if provided != admin_token:
                return JSONResponse(
                    status_code=401,
                    content={"detail": "관리자 인증 토큰(X-Admin-Token)이 필요합니다."},
                )

    # 2. Lightweight per-IP rate limiting on heavy AI / external-fetch endpoints (30 req/min)
    if method == "POST" and any(ep in path for ep in _HEAVY_ENDPOINTS):
        client_ip = (request.client.host if request.client else "unknown") or "unknown"
        now_ts = time.time()
        with _HEAVY_RATE_LOCK:
            bucket = [t for t in _HEAVY_RATE_BUCKETS[client_ip] if now_ts - t < 60.0]
            if len(bucket) >= 30:
                _HEAVY_RATE_BUCKETS[client_ip] = bucket
                return JSONResponse(
                    status_code=429,
                    content={"detail": "요청이 너무 빠릅니다. 1분 후 다시 시도해 주세요."},
                )
            bucket.append(now_ts)
            _HEAVY_RATE_BUCKETS[client_ip] = bucket

    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response

app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")
app.mount("/media/photos", StaticFiles(directory=str(PHOTOS_DIR)), name="media_photos")
app.mount("/media/docs", StaticFiles(directory=str(DOCS_DIR)), name="media_docs")
ONBID_DOCS_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/media/onbid_docs", StaticFiles(directory=str(ONBID_DOCS_DIR)), name="media_onbid_docs")
COURT_DOCS_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/court-docs", StaticFiles(directory=str(COURT_DOCS_DIR)), name="court_docs")


class ChecklistUpdate(BaseModel):
    checklist: list[dict[str, Any]] = Field(default_factory=list)


class NaturalSearchRequest(BaseModel):
    query: str = ""


class SettingsUpdate(BaseModel):
    gemini_api_key: str | None = None
    onbid_api_key: str | None = None
    data_go_kr_key: str | None = None
    vworld_api_key: str | None = None
    seoul_api_key: str | None = None
    kakao_map_js_key: str | None = None
    madangs_api_key: str | None = None
    madangs_regions: str | None = None
    madangs_max_items: int | None = None
    rate_limit_seconds: float | None = None
    clear_gemini_key: bool = False
    clear_onbid_key: bool = False
    clear_vworld_key: bool = False
    clear_seoul_key: bool = False
    clear_kakao_key: bool = False
    clear_madangs_key: bool = False


class MadangsTestRequest(BaseModel):
    api_key: str = ""


class CourtBankruptcySyncRequest(BaseModel):
    max_notices: int = 20
    court_regions: str = "서울"
    court_max_items: int = 200
    auto_fill_all: bool = False
    batch_rest_sec: int = 35
    madangs_max_items: int | None = None
    use_gemini: bool = True


class WatcherConfigRequest(BaseModel):
    watch_downloads: bool


class FetchPdfUrlRequest(BaseModel):
    url: str
    doc_type: str = ""
    prop_id: int | None = None


class BookmarkletIngestRequest(BaseModel):
    url: str = ""
    title: str = ""
    text: str = ""
    pdf_urls: list[str] = Field(default_factory=list)


def _mask_secret(value: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 8:
        return "*" * len(cleaned)
    return f"{cleaned[:4]}{'*' * min(12, len(cleaned) - 8)}{cleaned[-4:]}"


def _get_effective_key(setting_key: str, env_key: str) -> str:
    saved = (get_setting(setting_key, "") or "").strip()
    if saved:
        return saved
    return (os.getenv(env_key, "") or "").strip()


def _build_settings_response() -> dict[str, Any]:
    gemini_key = _get_effective_key("gemini_api_key", "GEMINI_API_KEY")
    onbid_key = _get_effective_key("onbid_api_key", "ONBID_API_KEY") or _get_effective_key("data_go_kr_key", "DATA_GO_KR_KEY")
    vworld_key = _get_effective_key("vworld_api_key", "VWORLD_API_KEY")
    seoul_key = _get_effective_key("seoul_api_key", "SEOUL_API_KEY")
    kakao_key = (
        _get_effective_key("kakao_map_key", "KAKAO_MAP_JS_KEY")
        or _get_effective_key("kakao_map_key", "KAKAO_MAP_KEY")
    )
    madangs_key = get_effective_madangs_key()
    madangs_regions = (get_setting("madangs_regions", "") or "").strip()
    try:
        madangs_max_items = max(10, min(200, int(get_setting("madangs_max_items", "50") or "50")))
    except ValueError:
        madangs_max_items = 50
    raw_rate = get_setting("rate_limit_seconds", str(DEFAULT_RATE_LIMIT_SECONDS))
    try:
        rate_limit = max(1.0, float(raw_rate))
    except (TypeError, ValueError):
        rate_limit = float(DEFAULT_RATE_LIMIT_SECONDS)

    return {
        "gemini_api_key_masked": _mask_secret(gemini_key),
        "onbid_api_key_masked": _mask_secret(onbid_key),
        "data_go_kr_key_masked": _mask_secret(onbid_key),
        "vworld_api_key_masked": _mask_secret(vworld_key),
        "seoul_api_key_masked": _mask_secret(seoul_key),
        "kakao_map_key_masked": _mask_secret(kakao_key),
        "madangs_api_key_masked": _mask_secret(madangs_key),
        "has_gemini_key": bool(gemini_key),
        "has_onbid_key": bool(onbid_key),
        "has_vworld_key": bool(vworld_key),
        "has_seoul_key": bool(seoul_key),
        "has_kakao_key": bool(kakao_key),
        "has_madangs_key": bool(madangs_key),
        "madangs_regions": madangs_regions,
        "madangs_max_items": madangs_max_items,
        "madangs_guide": MADANGS_MISSING_KEY_GUIDE,
        "rate_limit_seconds": rate_limit,
        "open_law_mcp_url": OPEN_LAW_MCP_URL,
        "dropbox_dir": str(DROPBOX_DIR),
    }


def _sanitize_filename(name: str) -> str:
    base = Path(name or "upload.txt").name
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", Path(base).stem).strip(" .")
    suffix = Path(base).suffix.lower()
    if not stem:
        stem = f"auction_{int(time.time())}"
    return f"{stem}{suffix}"


@app.get("/")
def serve_index():
    index_path = FRONTEND_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="frontend/index.html 파일이 아직 준비되지 않았습니다.")
    return FileResponse(str(index_path))


@app.get("/api/health")
def health_check() -> dict[str, Any]:
    return {
        "status": "ok",
        "app": "auction_signal_app",
        "app_root": str(APP_ROOT),
        "db_path": str(DB_PATH),
        "dropbox_dir": str(DROPBOX_DIR),
    }


_FALLBACK_SPECIAL_RIGHTS: list[str] = [
    "유치권",
    "법정지상권",
    "지분",
    "선순위임차인",
    "선순위가등기",
    "선순위가처분",
    "대지권미등기·별도등기",
    "위반건축물",
    "농취증·맹지",
    "분묘기지권·제시외",
    "당해세·공매특수",
    "재매각·명도리스크",
]

_FALLBACK_SPECIAL_RIGHT_META: dict[str, dict[str, str]] = {
    "유치권": {
        "group": "권리분석",
        "label": "유치권",
        "summary": "공사대금 등 채권 담보를 위한 점유 권리 (압류 후 점유·점유 부재·견련성 결여 시 배척 가능)",
    },
    "법정지상권": {
        "group": "권리분석",
        "label": "법정지상권",
        "summary": "토지·건물 소유자 분리 시 건물 철거 제한 (저당권 설정 당시 건물 유무 및 지료 청구 검토)",
    },
    "지분": {
        "group": "권리분석",
        "label": "지분",
        "summary": "공유지분 일부 매각 (공유자 우선매수, 부당이득반환·공유물분할청구 협상 전략)",
    },
    "선순위임차인": {
        "group": "권리분석",
        "label": "선순위임차인",
        "summary": "말소기준권리 이전 전입 임차인의 대항력·보증금 인수 위험 (가장임차인 여부 점검)",
    },
    "선순위가등기": {
        "group": "권리분석",
        "label": "선순위가등기",
        "summary": "말소기준권리 이전 가등기 (보전가등기 인수 위험 vs 담보가등기 말소 여부 판별)",
    },
    "선순위가처분": {
        "group": "권리분석",
        "label": "선순위가처분",
        "summary": "말소기준권리 이전 처분금지가처분 (본안소송 패소 시 매수인 소유권 상실 고위험)",
    },
    "대지권미등기·별도등기": {
        "group": "물건·인허가",
        "label": "대지권미등기·별도등기",
        "summary": "집합건물 대지권 미등기 또는 토지별도등기 존재 (분양대금 완납·토지 근저당 인수 여부 확인)",
    },
    "위반건축물": {
        "group": "물건·인허가",
        "label": "위반건축물",
        "summary": "건축물대장상 불법증축·용도변경 등재 (이행강제금 반복 부과 및 대출 제한 점검)",
    },
    "농취증·맹지": {
        "group": "물건·인허가",
        "label": "농취증·맹지",
        "summary": "농지취득자격증명 미제출 시 보증금 몰수 위험 및 도로 미접면 맹지 통행권 검토",
    },
    "분묘기지권·제시외": {
        "group": "물건·인허가",
        "label": "분묘기지권·제시외",
        "summary": "지상 분묘의 기지권 성립 여부 및 매각제외·제시외 건물·수목 처리 리스크",
    },
    "당해세·공매특수": {
        "group": "공매·절차",
        "label": "당해세·공매특수",
        "summary": "온비드 압류재산 공매 특유의 당해세 배분 순위·체납처분 압류 및 인도명령 부재 리스크",
    },
    "재매각·명도리스크": {
        "group": "공매·절차",
        "label": "재매각·명도리스크",
        "summary": "전 매수인 잔금미납 재매각(보증금 20~30%) 및 점유자 비협조·명도소송 비용 리스크",
    },
}


@app.get("/api/meta/rights")
def api_meta_rights() -> dict[str, Any]:
    from backend import legal_kb

    rights = getattr(legal_kb, "ALL_SPECIAL_RIGHTS", None) or _FALLBACK_SPECIAL_RIGHTS
    meta = getattr(legal_kb, "SPECIAL_RIGHT_META", None) or _FALLBACK_SPECIAL_RIGHT_META
    return {
        "rights": list(rights),
        "meta": dict(meta),
    }


_STATS_CACHE: tuple[float, dict[str, Any]] | None = None
_STATS_CACHE_TTL = 15.0


@app.get("/api/stats")
def api_stats() -> dict[str, Any]:
    global _STATS_CACHE
    now = time.monotonic()
    if _STATS_CACHE is not None and (now - _STATS_CACHE[0]) < _STATS_CACHE_TTL:
        return _STATS_CACHE[1]
    res = get_stats()
    _STATS_CACHE = (now, res)
    return res


def _parse_optional_bool(value: str | bool | int | None) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        if value == 1:
            return True
        if value == 0:
            return False
        return None
    cleaned = str(value).strip().lower()
    if not cleaned or cleaned in {"all", "전체", "none", "null"}:
        return None
    if cleaned in {"true", "1", "yes", "y", "필요", "on"}:
        return True
    if cleaned in {"false", "0", "no", "n", "불요", "off"}:
        return False
    return None


def _parse_csv(value: str | None) -> list[str] | None:
    if not value:
        return None
    items = [part.strip() for part in value.split(",") if part.strip()]
    return items or None


def _clean_filter_str(value: str | None, ignore_values: set[str] | None = None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if ignore_values and cleaned in ignore_values:
        return None
    return cleaned


@app.post("/api/search/parse")
def api_parse_nl_search(payload: NaturalSearchRequest) -> dict[str, Any]:
    return parse_nl_query(payload.query or "")


@app.get("/api/calendar")
def api_calendar(
    year: int = Query(default=2026, ge=2000, le=2100),
    month: int = Query(default=12, ge=1, le=12),
) -> dict[str, Any]:
    return get_calendar_summary(year=year, month=month)


_REDEV_ZONES_CACHE: dict[tuple, tuple[float, dict[str, Any]]] = {}
_REDEV_ZONES_CACHE_TTL = 60.0


@app.get("/api/redev/zones")
def api_redev_zones(
    region: str | None = Query(default=None),
    sigungu: str | None = Query(default=None),
    emd: str | None = Query(default=None),
    source: str | None = Query(default=None),
    project_type: str | None = Query(default=None),
    stage: str | None = Query(default=None),
    only_with_items: bool = Query(default=False),
) -> dict[str, Any]:
    eff_source = _clean_filter_str(source, {"전체", "all"})
    if eff_source == "경매":
        eff_source = "대법원경매"
    elif eff_source == "공매":
        eff_source = "온비드공매"
    eff_region = _clean_filter_str(region, {"전체", "all"}) or ""
    eff_ptype = _clean_filter_str(project_type, {"전체", "all"}) or ""
    eff_stage = _clean_filter_str(stage, {"전체", "all"}) or ""

    cache_key = (eff_region, sigungu or "", emd or "", eff_source or "", eff_ptype, eff_stage, bool(only_with_items))
    now = time.monotonic()
    hit = _REDEV_ZONES_CACHE.get(cache_key)
    if hit and (now - hit[0]) < _REDEV_ZONES_CACHE_TTL:
        return hit[1]

    live_props = search_properties(source=eff_source, sort_by="grade_price")
    result = query_ud602_zones_list(
        region=eff_region,
        source=eff_source or "",
        project_type=eff_ptype,
        only_with_items=only_with_items,
        properties=live_props,
        stage=eff_stage,
    )
    if len(_REDEV_ZONES_CACHE) > 40:
        _REDEV_ZONES_CACHE.clear()
    _REDEV_ZONES_CACHE[cache_key] = (now, result)
    return result


_PROXIMITY_PREFIX_RE = re.compile(
    r"(?:인근|부근|인접|건너편|맞은편|주변|근처|옆|앞|뒤|남측|북측|동측|서측|인근에|방면)\s*$"
)


def _rank_and_filter_keyword_items(
    items: list[dict[str, Any]],
    keywords_or: list[str],
) -> list[dict[str, Any]]:
    """Filter proximity-only false positives, attach match_evidence & display_type_hint,
    and rank direct subject matches (Tier 1) above remark-only matches (Tier 2)."""
    if not keywords_or:
        return items

    kw_escaped = [re.escape(k) for k in keywords_or if k]
    if not kw_escaped:
        return items
    kw_re = re.compile("|".join(kw_escaped), re.IGNORECASE)

    is_gas_search = any("주유소" in k or "충전소" in k for k in keywords_or)
    scored: list[tuple[int, int, dict[str, Any]]] = []

    for orig_idx, item in enumerate(items):
        title = str(item.get("title") or "")
        addr = str(item.get("address") or "")
        ptype = str(item.get("property_type") or "")
        raw_t = re.sub(r"<!--.*?-->", "", str(item.get("raw_text") or ""), flags=re.DOTALL)

        header_lines: list[str] = [title, addr, ptype]
        for ln in raw_t.splitlines():
            s_ln = ln.strip()
            if s_ln.startswith(("내역:", "용도/지목:", "물건종류:", "소재지:")):
                header_lines.append(s_ln)
        header_blob = " ".join(header_lines)

        m_hdr = kw_re.search(header_blob)
        if m_hdr:
            matched_kw = m_hdr.group(0)
            if f"지목: {matched_kw}" in raw_t or "주유소용지" in header_blob:
                ev = f"지목 {matched_kw}"
            else:
                ev = f"내역 {matched_kw}"
            enriched = dict(item)
            enriched["match_evidence"] = ev
            enriched["match_tier"] = 1
            if is_gas_search:
                enriched["display_type_hint"] = "주유소" if "주유" in matched_kw else "충전소"
            scored.append((1, orig_idx, enriched))
            continue

        valid_match = None
        for m in kw_re.finditer(raw_t):
            prefix = raw_t[max(0, m.start() - 18) : m.start()]
            if _PROXIMITY_PREFIX_RE.search(prefix):
                continue
            valid_match = m
            break

        if valid_match is None:
            continue

        s_start = max(0, valid_match.start() - 12)
        s_end = min(len(raw_t), valid_match.end() + 18)
        snippet = re.sub(r"\s+", " ", raw_t[s_start:s_end]).strip(" .,:;")
        enriched = dict(item)
        enriched["match_evidence"] = f"비고 '{snippet}'"
        enriched["match_tier"] = 2
        if is_gas_search:
            enriched["display_type_hint"] = "주유소" if "주유" in valid_match.group(0) else "충전소"
        scored.append((2, orig_idx, enriched))

    scored.sort(key=lambda x: (x[0], x[1]))
    return [x[2] for x in scored]


@app.get("/api/properties")
def api_list_properties(
    nl_query: str | None = Query(default=None, description="Natural-language smart search query"),
    q: str | None = Query(default=None, description="Alias for nl_query"),
    grades: str | None = Query(default=None, description="Comma-separated grades e.g. A,B"),
    max_price: int | None = Query(default=None, ge=0),
    min_price: int | None = Query(default=None, ge=0),
    min_appraisal: int | None = Query(default=None, ge=0),
    max_appraisal: int | None = Query(default=None, ge=0),
    min_land_m2: float | None = Query(default=None, ge=0),
    max_land_m2: float | None = Query(default=None, ge=0),
    min_building_m2: float | None = Query(default=None, ge=0),
    max_building_m2: float | None = Query(default=None, ge=0),
    region: str | None = Query(default=None),
    sigungu: str | None = Query(default=None),
    emd: str | None = Query(default=None),
    source: str | None = Query(default=None),
    special_right: str | None = Query(default=None),
    exclude_rights: str | None = Query(default=None, description="Comma-separated rights to exclude"),
    include_zones: str | None = Query(default=None, description="Comma-separated land-use zones to include (e.g. 계획관리지역,자연녹지지역)"),
    exclude_zones: str | None = Query(default=None, description="Comma-separated land-use zones to exclude (e.g. 가축사육제한구역,개발제한구역,보전산지)"),
    topo_height: str | None = Query(default=None, description="평지, 완경사, 평지·완경사, exclude_steep, 급경사, 고지"),
    topo_shape: str | None = Query(default=None, description="good_shape, exclude_flag, 정방형, 사다리형, 자루형 등"),
    max_slope_deg: float | None = Query(default=None, ge=0, le=60),
    property_type: str | None = Query(default=None),
    usage_group: str | None = Query(default=None, description="주거용건물, 상업용건물, 토지, 농지, 기타"),
    farmland_cert_required: str | None = Query(default=None, description="'true', 'false', or ''"),
    require_road_access: str | None = Query(default=None, description="'true', 'false', or ''"),
    road_status: str | None = Query(default=None, description="'접도(차량가능)', '세로(차량불가)', '접도 전체', '맹지', '정보 미기재', 'exclude_blind', or ''"),
    share_filter: str | None = Query(default=None, description="'all', 'share_only', or 'exclude_share'"),
    min_fail_count: int | None = Query(default=None, ge=0),
    exact_fail_count: int | None = Query(default=None, ge=0),
    sale_date: str | None = Query(default=None, description="YYYY-MM-DD"),
    court_name: str | None = Query(default=None),
    status: str | None = Query(default=None),
    only_favorites: bool = Query(default=False),
    only_real_estate: bool = Query(default=True),
    only_active: bool = Query(default=True),
    only_closed: bool = Query(default=False),
    redev_zone_id: str | None = Query(default=None),
    redev_only: bool = Query(default=False),
    redev_project_type: str | None = Query(default=None),
    redev_stage: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
    safety_mode: str | None = Query(default=None),
    sort_by: str = Query(default="grade_price"),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=200),
) -> dict[str, Any]:
    t0 = time.perf_counter()

    parsed_query: dict[str, Any] | None = None
    cleaned_nl = (nl_query or q or "").strip()
    if cleaned_nl:
        parsed_query = parse_nl_query(cleaned_nl)

    # 1. Grades
    grade_list: list[str] | None = None
    if grades:
        parsed_grades = [g.strip().upper() for g in grades.split(",") if g.strip()]
        if parsed_grades:
            grade_list = parsed_grades
    if parsed_query:
        nl_grades = [
            str(g).strip().upper()
            for g in (parsed_query.get("grades") or [])
            if str(g).strip()
        ]
        if nl_grades and (grade_list is None or set(grade_list) == {"A", "B"}):
            grade_list = nl_grades

    # 2. Price bounds (explicit UI takes precedence)
    eff_max_price = max_price if max_price is not None else (
        parsed_query.get("max_price") if parsed_query else None
    )
    eff_min_price = min_price if min_price is not None else (
        parsed_query.get("min_price") if parsed_query else None
    )

    # 3. Region (supports multi-region e.g. ["서울", "경기"])
    eff_region: str | list[str] | None = _clean_filter_str(region, {"전체", "all"})
    if eff_region is None and parsed_query:
        nl_regions = parsed_query.get("regions") or []
        if isinstance(nl_regions, list) and nl_regions:
            cleaned_regs = [str(r).strip() for r in nl_regions if str(r).strip()]
            eff_region = cleaned_regs if len(cleaned_regs) > 1 else (cleaned_regs[0] if cleaned_regs else None)
        elif isinstance(nl_regions, str) and nl_regions.strip():
            eff_region = nl_regions.strip()

    # 4. Source
    eff_source = _clean_filter_str(source, {"전체", "all"})
    if eff_source is None and parsed_query:
        eff_source = _clean_filter_str(parsed_query.get("source"), {"전체", "all"})

    # 5. Special right (include) & exclude rights
    eff_special_right = _clean_filter_str(special_right, {"전체", "all"})
    if eff_special_right is None and parsed_query:
        nl_inc = parsed_query.get("include_rights") or []
        if isinstance(nl_inc, list) and nl_inc:
            eff_special_right = str(nl_inc[0]).strip() or None
        elif isinstance(nl_inc, str) and nl_inc.strip():
            eff_special_right = nl_inc.strip()

    eff_safety_mode = _clean_filter_str(safety_mode, {"전체"})
    if eff_safety_mode is None and parsed_query:
        eff_safety_mode = _clean_filter_str(parsed_query.get("safety_mode"))
    eff_safety_mode = (eff_safety_mode or "all").lower()

    eff_exclude_rights: list[str] = _parse_csv(exclude_rights) or []
    if parsed_query:
        for right in parsed_query.get("exclude_rights") or []:
            r_str = str(right).strip()
            if eff_safety_mode == "all" and parsed_query.get("safety_mode") == "safe" and r_str != "지분":
                continue
            if r_str and r_str not in eff_exclude_rights:
                eff_exclude_rights.append(r_str)

    # 6. Property type(s)
    eff_property_type = _clean_filter_str(property_type, {"전체", "all"})
    eff_property_types: list[str] | None = None
    if eff_property_type is None and parsed_query:
        nl_ptypes = [
            str(p).strip()
            for p in (parsed_query.get("property_types") or [])
            if str(p).strip()
        ]
        if nl_ptypes:
            eff_property_types = nl_ptypes

    # 7. Farmland cert / Road access / Share / Fail count / Status
    eff_farmland = _parse_optional_bool(farmland_cert_required)
    if eff_farmland is None and parsed_query and parsed_query.get("farmland_cert_required") is not None:
        eff_farmland = _parse_optional_bool(parsed_query.get("farmland_cert_required"))

    eff_road_status = _clean_filter_str(road_status, {"전체", "all"})
    eff_road = _parse_optional_bool(require_road_access)
    if eff_road_status is None:
        if eff_road is True:
            eff_road_status = "접도(차량가능)"
        elif eff_road is False:
            eff_road_status = "맹지"
        elif parsed_query and parsed_query.get("road_status"):
            eff_road_status = str(parsed_query["road_status"]).strip()
        elif parsed_query and parsed_query.get("require_road_access") is True:
            eff_road_status = "접도(차량가능)"
        elif parsed_query and parsed_query.get("require_road_access") is False:
            eff_road_status = "맹지"

    eff_share = _clean_filter_str(share_filter, {"전체", "all"})
    if eff_share is None and parsed_query:
        eff_share = _clean_filter_str(parsed_query.get("share_filter"), {"전체", "all"})

    eff_min_fail = min_fail_count if min_fail_count is not None else (
        parsed_query.get("min_fail_count") if parsed_query else None
    )

    eff_sale_date = _clean_filter_str(sale_date)
    eff_court_name = _clean_filter_str(court_name, {"전체", "all"})

    eff_status = _clean_filter_str(status, {"전체", "all"})
    if eff_status is None and parsed_query:
        eff_status = _clean_filter_str(parsed_query.get("status"), {"전체", "all"})

    # 8. Keyword (explicit keyword takes precedence; otherwise remaining NL keywords)
    eff_keyword = _clean_filter_str(keyword)
    if eff_keyword is None and parsed_query:
        rem = parsed_query.get("remaining_keywords")
        if isinstance(rem, list):
            rem_text = " ".join(str(x).strip() for x in rem if str(x).strip()).strip()
        else:
            rem_text = str(rem).strip() if rem else ""
        if rem_text:
            eff_keyword = rem_text

    eff_location_keywords: list[str] | None = None
    if parsed_query and isinstance(parsed_query.get("location_keywords"), list):
        loc_list = [str(x).strip() for x in parsed_query["location_keywords"] if str(x).strip()]
        if loc_list:
            eff_location_keywords = loc_list

    eff_keywords_or: list[str] | None = None
    if parsed_query and isinstance(parsed_query.get("keywords_or"), list):
        kw_list = [str(k).strip() for k in parsed_query["keywords_or"] if str(k).strip()]
        if kw_list:
            eff_keywords_or = kw_list

    eff_include_zones: list[str] = []
    if include_zones:
        eff_include_zones.extend(z.strip() for z in include_zones.split(",") if z.strip())
    if parsed_query and isinstance(parsed_query.get("include_zones"), list):
        for z in parsed_query["include_zones"]:
            zs = str(z or "").strip()
            if zs and zs not in eff_include_zones:
                eff_include_zones.append(zs)

    eff_exclude_zones: list[str] = []
    if exclude_zones:
        eff_exclude_zones.extend(z.strip() for z in exclude_zones.split(",") if z.strip())
    if parsed_query and isinstance(parsed_query.get("exclude_zones"), list):
        for z in parsed_query["exclude_zones"]:
            zs = str(z or "").strip()
            if zs and zs not in eff_exclude_zones:
                eff_exclude_zones.append(zs)

    eff_usage_group = _clean_filter_str(usage_group, {"전체", "all"})
    eff_topo_height = _clean_filter_str(topo_height, {"전체", "all"})
    if eff_topo_height is None and parsed_query:
        eff_topo_height = _clean_filter_str(parsed_query.get("topo_height"), {"전체", "all"})
    eff_topo_shape = _clean_filter_str(topo_shape, {"전체", "all"})
    if eff_topo_shape is None and parsed_query:
        eff_topo_shape = _clean_filter_str(parsed_query.get("topo_shape"), {"전체", "all"})
    eff_max_slope_deg = max_slope_deg if max_slope_deg is not None else (
        parsed_query.get("max_slope_deg") if parsed_query else None
    )
    eff_redev_zone_id = _clean_filter_str(redev_zone_id, {"전체", "all"})
    eff_redev_project_type = _clean_filter_str(redev_project_type, {"전체", "all"})
    eff_redev_stage = _clean_filter_str(redev_stage, {"전체", "all"})

    permit_blueprint: dict[str, Any] | None = (
        parsed_query.get("permit_blueprint")
        if (parsed_query and isinstance(parsed_query.get("permit_blueprint"), dict))
        else None
    )
    law_aliases_resolved: list[dict[str, Any]] = (
        list(parsed_query.get("law_aliases_resolved") or [])
        if parsed_query
        else []
    )
    use_lean = not bool(eff_keywords_or or permit_blueprint)

    # 9. Check if user searched a subway station/POI (e.g. '강남역', '판교역') OR exact location yielded 0 rows -> VWorld Search API!
    vworld_geo_info: dict[str, Any] | None = None
    vworld_key_search = _get_effective_key("vworld_api_key", "VWORLD_API_KEY")
    has_poi_token = bool(eff_location_keywords) and any(
        is_poi_or_station_token(t) for t in eff_location_keywords
    )

    items: list[dict[str, Any]] = []
    if has_poi_token and vworld_key_search:
        reg_hints = eff_region if isinstance(eff_region, list) else ([eff_region] if eff_region else [])
        geo_q = " ".join(reg_hints + (eff_location_keywords or []))
        geo = resolve_location_via_vworld(geo_q, vworld_key_search, region_hints=reg_hints)
        if geo.get("ok"):
            items = search_properties(
                grades=grade_list,
                max_price=eff_max_price,
                min_price=eff_min_price,
                min_appraisal=min_appraisal,
                max_appraisal=max_appraisal,
                min_land_m2=min_land_m2,
                max_land_m2=max_land_m2,
                min_building_m2=min_building_m2,
                max_building_m2=max_building_m2,
                region=eff_region,
                sigungu=sigungu,
                emd=emd,
                source=eff_source,
                special_right=eff_special_right,
                exclude_rights=eff_exclude_rights or None,
                include_zones=eff_include_zones or None,
                exclude_zones=eff_exclude_zones or None,
                topo_height=eff_topo_height,
                topo_shape=eff_topo_shape,
                max_slope_deg=eff_max_slope_deg,
                property_type=eff_property_type,
                property_types=eff_property_types,
                usage_group=eff_usage_group,
                farmland_cert_required=eff_farmland,
                require_road_access=eff_road,
                road_status=eff_road_status,
                share_filter=eff_share,
                min_fail_count=eff_min_fail,
                exact_fail_count=exact_fail_count,
                sale_date=eff_sale_date,
                court_name=eff_court_name,
                status=eff_status,
                only_favorites=only_favorites,
                only_real_estate=only_real_estate,
                only_active=False if only_closed else only_active,
                only_closed=only_closed,
                redev_zone_id=eff_redev_zone_id,
                redev_only=redev_only,
                redev_project_type=eff_redev_project_type,
                redev_stage=eff_redev_stage,
                keyword=eff_keyword,
                keywords_or=eff_keywords_or,
                near_lat=geo["lat"],
                near_lng=geo["lng"],
                near_radius_km=2.5,
                safety_mode=eff_safety_mode,
                sort_by=sort_by,
                lean=use_lean,
            )
            vworld_geo_info = {
                "mode": "poi_radius",
                "query": geo_q,
                "title": geo.get("title") or geo_q,
                "address": geo.get("address") or "",
                "lat": geo["lat"],
                "lng": geo["lng"],
                "radius_km": 2.5,
                "exact_count": 0,
                "nearby_count": len(items),
            }

    if vworld_geo_info is None:
        items = search_properties(
            grades=grade_list,
            max_price=eff_max_price,
            min_price=eff_min_price,
            min_appraisal=min_appraisal,
            max_appraisal=max_appraisal,
            min_land_m2=min_land_m2,
            max_land_m2=max_land_m2,
            min_building_m2=min_building_m2,
            max_building_m2=max_building_m2,
            region=eff_region,
            sigungu=sigungu,
            emd=emd,
            source=eff_source,
            special_right=eff_special_right,
            exclude_rights=eff_exclude_rights or None,
            include_zones=eff_include_zones or None,
            exclude_zones=eff_exclude_zones or None,
            topo_height=eff_topo_height,
            topo_shape=eff_topo_shape,
            max_slope_deg=eff_max_slope_deg,
            property_type=eff_property_type,
            property_types=eff_property_types,
            usage_group=eff_usage_group,
            farmland_cert_required=eff_farmland,
            require_road_access=eff_road,
            road_status=eff_road_status,
            share_filter=eff_share,
            min_fail_count=eff_min_fail,
            exact_fail_count=exact_fail_count,
            sale_date=eff_sale_date,
            court_name=eff_court_name,
            status=eff_status,
            only_favorites=only_favorites,
            only_real_estate=only_real_estate,
            only_active=False if only_closed else only_active,
            only_closed=only_closed,
            redev_zone_id=eff_redev_zone_id,
            redev_only=redev_only,
            redev_project_type=eff_redev_project_type,
            redev_stage=eff_redev_stage,
            location_keywords=eff_location_keywords,
            keyword=eff_keyword,
            keywords_or=eff_keywords_or,
            safety_mode=eff_safety_mode,
            sort_by=sort_by,
            lean=use_lean,
        )
        # If exact sub-region/dong search found 0 items, call VWorld Search API to resolve coordinates & show honest nearby fallback!
        if len(items) == 0 and eff_location_keywords and vworld_key_search:
            reg_hints = eff_region if isinstance(eff_region, list) else ([eff_region] if eff_region else [])
            geo_q = " ".join(reg_hints + eff_location_keywords)
            geo = resolve_location_via_vworld(geo_q, vworld_key_search, region_hints=reg_hints)
            if geo.get("ok"):
                nearby_items = search_properties(
                    grades=grade_list,
                    max_price=eff_max_price,
                    min_price=eff_min_price,
                    min_appraisal=min_appraisal,
                    max_appraisal=max_appraisal,
                    min_land_m2=min_land_m2,
                    max_land_m2=max_land_m2,
                    min_building_m2=min_building_m2,
                    max_building_m2=max_building_m2,
                    region=eff_region,
                    sigungu=sigungu,
                    emd=emd,
                    source=eff_source,
                    special_right=eff_special_right,
                    exclude_rights=eff_exclude_rights or None,
                    include_zones=eff_include_zones or None,
                    exclude_zones=eff_exclude_zones or None,
                    topo_height=eff_topo_height,
                    topo_shape=eff_topo_shape,
                    max_slope_deg=eff_max_slope_deg,
                    property_type=eff_property_type,
                    property_types=eff_property_types,
                    usage_group=eff_usage_group,
                    farmland_cert_required=eff_farmland,
                    require_road_access=eff_road,
                    road_status=eff_road_status,
                    share_filter=eff_share,
                    min_fail_count=eff_min_fail,
                    exact_fail_count=exact_fail_count,
                    sale_date=eff_sale_date,
                    court_name=eff_court_name,
                    status=eff_status,
                    only_favorites=only_favorites,
                    only_real_estate=only_real_estate,
                    only_active=False if only_closed else only_active,
                    only_closed=only_closed,
                    redev_zone_id=eff_redev_zone_id,
                    redev_only=redev_only,
                    redev_project_type=eff_redev_project_type,
                    redev_stage=eff_redev_stage,
                    keyword=eff_keyword,
                    keywords_or=eff_keywords_or,
                    near_lat=geo["lat"],
                    near_lng=geo["lng"],
                    near_radius_km=2.5,
                    safety_mode=eff_safety_mode,
                    sort_by=sort_by,
                    lean=use_lean,
                )
                vworld_geo_info = {
                    "mode": "zero_exact_nearby",
                    "query": geo_q,
                    "title": geo.get("title") or geo_q,
                    "address": geo.get("address") or "",
                    "lat": geo["lat"],
                    "lng": geo["lng"],
                    "radius_km": 2.5,
                    "exact_count": 0,
                    "nearby_count": len(nearby_items),
                }
                items = nearby_items
    if eff_keywords_or:
        items = _rank_and_filter_keyword_items(items, eff_keywords_or)

    # 4-Gate Legal Permit Reverse Filtering & 3-Tier Ranking (v35)
    permit_stats: dict[str, Any] | None = None
    if permit_blueprint:
        items, permit_stats = filter_and_score_for_permit(items, permit_blueprint)
        if isinstance(permit_stats, dict):
            permit_stats["optimal_count"] = int(permit_stats.get("tier1_count") or 0)
            permit_stats["conditional_count"] = int(permit_stats.get("tier2_count") or 0)
            permit_stats["check_count"] = int(permit_stats.get("tier3_count") or 0)
            permit_stats["excluded_count"] = int(permit_stats.get("rejected_count") or 0)

    # Zero-dead-end smart relaxation when natural-language query returns 0 strict matches
    # Never relax away an explicit user share_filter (e.g. '지분 제외') or direct case-number lookup!
    relaxed = False
    relaxed_note = ""
    if (
        not items
        and parsed_query
        and cleaned_nl
        and not permit_blueprint
        and not share_filter
        and not parsed_query.get("is_case_number")
    ):
        try:
            from backend.nl_search import execute_smart_search_with_relaxation, make_db_search_fn

            relax_res = execute_smart_search_with_relaxation(
                parsed_query,
                make_db_search_fn(
                    only_real_estate=only_real_estate,
                    only_active=False if only_closed else only_active,
                    sort_by=sort_by,
                ),
            )
            if relax_res.get("items"):
                items = relax_res["items"]
                relaxed = bool(relax_res.get("relaxed"))
                relaxed_note = str(relax_res.get("relaxed_note") or "")
        except Exception:
            pass

    total_count = len(items)
    need_funnel = (
        total_count < 10
        or bool(eff_road_status)
        or (eff_safety_mode == "safe")
    )
    funnel: dict[str, Any] = {}
    if need_funnel:
        funnel = compute_search_funnel(
            grades=grade_list,
            max_price=eff_max_price,
            min_price=eff_min_price,
            region=eff_region,
            sigungu=sigungu,
            emd=emd,
            source=eff_source,
            special_right=eff_special_right,
            exclude_rights=eff_exclude_rights or None,
            include_zones=eff_include_zones or None,
            exclude_zones=eff_exclude_zones or None,
            topo_height=eff_topo_height,
            topo_shape=eff_topo_shape,
            max_slope_deg=eff_max_slope_deg,
            property_type=eff_property_type,
            property_types=eff_property_types,
            farmland_cert_required=eff_farmland,
            road_status=eff_road_status,
            share_filter=eff_share,
            min_fail_count=eff_min_fail,
            exact_fail_count=exact_fail_count,
            status=eff_status,
            only_favorites=only_favorites,
            only_real_estate=only_real_estate,
            only_active=False if only_closed else only_active,
            only_closed=only_closed,
            location_keywords=eff_location_keywords,
            keyword=eff_keyword,
            keywords_or=eff_keywords_or,
            safety_mode=eff_safety_mode,
        )
        if eff_keywords_or and eff_safety_mode == "safe":
            all_subj_items = search_properties(
                grades=grade_list,
                max_price=eff_max_price,
                min_price=eff_min_price,
                region=eff_region,
                sigungu=sigungu,
                emd=emd,
                source=eff_source,
                property_type=eff_property_type,
                property_types=eff_property_types,
                only_favorites=only_favorites,
                only_real_estate=only_real_estate,
                only_active=False if only_closed else only_active,
                only_closed=only_closed,
                keyword=eff_keyword,
                keywords_or=eff_keywords_or,
                safety_mode="all",
                sort_by=sort_by,
            )
            all_subj_items = _rank_and_filter_keyword_items(all_subj_items, eff_keywords_or)
            funnel["pre_safety_count"] = len(all_subj_items)
            if funnel.get("steps"):
                funnel["steps"][-1]["count"] = total_count
                if len(funnel["steps"]) >= 2:
                    funnel["steps"][-2]["count"] = len(all_subj_items)

    # Server-side pagination when requested + lean payload (never ship megabytes of raw_text to list view)
    eff_page = page or 1
    eff_page_size = page_size or total_count or 1
    total_pages = max(1, (total_count + eff_page_size - 1) // eff_page_size) if page_size else 1
    if page is not None and page_size is not None:
        eff_page = min(eff_page, total_pages)
        start_i = (eff_page - 1) * page_size
        out_items = items[start_i : start_i + page_size]
    else:
        out_items = items

    # Enrich lightweight portal_links + detailed_type/jimok ONLY for paged slice (e.g. <= 200 rows), then strip heavy blobs
    from backend.pnu_resolver import build_portal_links as _build_pl
    from backend.detail_spec_resolver import resolve_property_spec as _resolve_spec

    do_spec = len(out_items) <= 200
    for it in out_items:
        if do_spec:
            try:
                spec = _resolve_spec(it)
                it["detailed_type"] = spec.get("detailed_type") or it.get("property_type") or ""
                it["jimok"] = spec.get("jimok") or ""
                it["building_subtype"] = spec.get("building_subtype") or ""
            except Exception:
                pass
        it.pop("raw_text", None)
        it.pop("precedents", None)
        it.pop("checklist", None)
        it.pop("documents", None)
        it.pop("signal_reasons", None)
        if page_size is not None and "portal_links" not in it:
            it["portal_links"] = _build_pl(
                address=str(it.get("address") or ""),
                lat=float(it.get("lat") or 0.0),
                lng=float(it.get("lng") or 0.0),
                case_number=str(it.get("case_number") or ""),
                pnu=str(it.get("pnu") or ""),
                prop_id=it.get("id"),
                source=str(it.get("source") or ""),
            )

    # Transparent MOLIT land-use coverage note when filtering by zoning/regulatory districts
    if (eff_include_zones or eff_exclude_zones) and not relaxed_note and not permit_blueprint:
        try:
            from backend.database import _connect as _db_conn, _REAL_ESTATE_ONLY_SQL as _RE_SQL
            _c = _db_conn()
            checked_cnt = _c.execute(
                f"SELECT COUNT(*) FROM properties WHERE ({_RE_SQL}) AND land_use_checked = 1 "
                "AND status NOT IN ('낙찰','낙찰/종결','매각','입찰마감','입찰마감/종결','종결','취소','취하','기각','목록제외','목록제외(낙찰·취하·기일변경)')"
            ).fetchone()[0]
            _c.close()
            if eff_exclude_zones:
                z_lbl = ", ".join(eff_exclude_zones)
                relaxed_note = (
                    f"국토부 VWorld 공식 토지이용계획이 실조회된 {checked_cnt:,}건 중 "
                    f"[{z_lbl}]이 지정되지 않은 {total_count:,}건만 정직하게 표시합니다 "
                    f"(가축사육제한구역 등 규제가 지정된 필지 {max(0, checked_cnt - total_count):,}건 제외)."
                )
            elif eff_include_zones:
                z_lbl = ", ".join(eff_include_zones)
                relaxed_note = (
                    f"국토부 VWorld 공식 토지이용계획 실조회 {checked_cnt:,}건 중 [{z_lbl}] 해당 매물 {total_count:,}건입니다."
                )
        except Exception:
            pass

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "items": out_items,
        "count": total_count,
        "total_count": total_count,
        "page": eff_page,
        "page_size": page_size or total_count,
        "total_pages": total_pages,
        "elapsed_ms": elapsed_ms,
        "parsed_query": parsed_query,
        "permit_blueprint": permit_blueprint,
        "law_aliases_resolved": law_aliases_resolved,
        "permit_stats": permit_stats,
        "relaxed": bool(relaxed or ((eff_include_zones or eff_exclude_zones) and relaxed_note)),
        "relaxed_note": relaxed_note,
        "vworld_geo": vworld_geo_info,
        "funnel": funnel,
        "effective_filters": {
            "grades": ",".join(grade_list) if grade_list else "",
            "max_price": eff_max_price,
            "min_price": eff_min_price,
            "region": ",".join(eff_region) if isinstance(eff_region, list) else (eff_region or ""),
            "source": eff_source or "",
            "special_right": eff_special_right or "",
            "property_type": eff_property_type or (eff_property_types[0] if eff_property_types else ""),
            "farmland_cert_required": "" if eff_farmland is None else ("true" if eff_farmland else "false"),
            "road_status": eff_road_status or "",
            "share_filter": eff_share or "all",
        },
    }


@app.post("/api/properties/{prop_id}/favorite")
def api_toggle_favorite(prop_id: int) -> dict[str, Any]:
    updated = toggle_favorite(prop_id)
    if not updated:
        raise HTTPException(status_code=404, detail=f"물건(ID={prop_id})을 찾을 수 없습니다.")
    return updated


@app.post("/api/properties/{prop_id}/view")
def api_increment_view(prop_id: int) -> dict[str, Any]:
    new_count = increment_view_count(prop_id)
    if new_count is None:
        raise HTTPException(status_code=404, detail=f"물건(ID={prop_id})을 찾을 수 없습니다.")
    return {"id": prop_id, "view_count": new_count}


_PHOTO_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}


@app.post("/api/properties/{prop_id}/photos")
async def api_upload_property_photos(prop_id: int, request: Request) -> dict[str, Any]:
    existing = get_property(prop_id)
    if not existing:
        raise HTTPException(status_code=404, detail=f"물건(ID={prop_id})을 찾을 수 없습니다.")

    content_type = request.headers.get("content-type", "")
    body = await request.body()
    orig_name, content = _parse_multipart_file(content_type, body)
    if not content:
        raise HTTPException(status_code=400, detail="빈 파일은 업로드할 수 없습니다.")

    ext = Path(orig_name).suffix.lower()
    if ext not in _PHOTO_IMAGE_EXTENSIONS and ext != ".pdf":
        raise HTTPException(
            status_code=400,
            detail="이미지(.jpg, .jpeg, .png, .webp) 또는 PDF(.pdf) 파일만 업로드할 수 있습니다.",
        )

    ensure_directories()
    case_number = str(existing.get("case_number") or f"prop_{prop_id}")
    safe_dir = re.sub(r"[^0-9A-Za-z가-힣_-]+", "_", case_number.strip()).strip("._")[:80] or f"prop_{prop_id}"

    if ext == ".pdf":
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp_file:
                tmp_file.write(content)
                tmp_path = Path(tmp_file.name)
            urls = extract_images_from_pdf(tmp_path, case_number)
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
        updated = add_property_photos(prop_id, urls) or existing
        return {
            "property": updated,
            "added": len(urls),
            "photos": urls,
        }

    target_dir = PHOTOS_DIR / safe_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    ts = int(time.time() * 1000)
    safe_name = _sanitize_filename(orig_name)
    dest_name = f"upload_{ts}_{safe_name}"
    (target_dir / dest_name).write_bytes(content)
    url = f"/media/photos/{safe_dir}/{dest_name}"
    updated = add_property_photos(prop_id, [url]) or existing
    return {
        "property": updated,
        "added": 1,
        "photos": [url],
    }


@app.post("/api/properties/{prop_id}/documents")
async def api_upload_property_document(
    prop_id: int,
    request: Request,
    doc_type: str = Query(default=""),
) -> dict[str, Any]:
    existing = get_property(prop_id)
    if not existing:
        raise HTTPException(status_code=404, detail=f"물건(ID={prop_id})을 찾을 수 없습니다.")

    content_type = request.headers.get("content-type", "")
    body = await request.body()
    orig_name, content = _parse_multipart_file(content_type, body)
    if not content:
        raise HTTPException(status_code=400, detail="빈 파일은 업로드할 수 없습니다.")

    ext = Path(orig_name).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="PDF(.pdf) 또는 텍스트(.txt) 문서 파일만 업로드할 수 있습니다.",
        )

    ensure_directories()
    case_number = str(existing.get("case_number") or f"prop_{prop_id}")
    safe_case = re.sub(r"[^0-9A-Za-z가-힣_-]+", "_", case_number.strip()).strip("._")[:80] or f"prop_{prop_id}"
    safe_filename = _sanitize_filename(orig_name)

    target_dir = DOCS_DIR / safe_case
    target_dir.mkdir(parents=True, exist_ok=True)
    dest_path = target_dir / safe_filename
    dest_path.write_bytes(content)

    resolved_doc_type = (doc_type or "").strip()
    extract_meta: dict[str, Any] = {}
    extracted_text = ""
    try:
        extract_meta = await asyncio.to_thread(extract_text_with_meta, dest_path)
        extracted_text = str(extract_meta.get("text") or "")
    except Exception:
        extracted_text = ""
    if not resolved_doc_type:
        resolved_doc_type = detect_doc_type(safe_filename, extracted_text)

    if resolved_doc_type == "등기부등본" and extracted_text.strip():
        reg_result = analyze_registry_text(extracted_text, existing)
        save_registry_analysis(prop_id, reg_result)

    photo_urls: list[str] = []
    if ext == ".pdf":
        try:
            photo_urls = extract_images_from_pdf(dest_path, case_number)
            if photo_urls:
                add_property_photos(prop_id, photo_urls)
        except Exception:
            photo_urls = []

    encoded_url = f"/media/docs/{quote(safe_case)}/{quote(safe_filename)}"
    doc_entry = {
        "doc_type": resolved_doc_type,
        "filename": safe_filename,
        "url": encoded_url,
        "uploaded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    updated = add_property_document(prop_id, doc_entry) or existing

    # Re-analyze property with newly uploaded document text so legal rights & grade update immediately!
    if extracted_text.strip():
        try:
            cur_raw = str(updated.get("raw_text") or "")
            marker = f"[업로드 문서: {resolved_doc_type} · {safe_filename}]"
            if marker not in cur_raw:
                merged_raw = (cur_raw + f"\n\n{marker}\n" + extracted_text[:12000]).strip()
            else:
                merged_raw = cur_raw
            re_analysis = analyze_property_text(merged_raw, metadata=updated, use_gemini=False)
            if resolved_doc_type == "등기부등본":
                reg_saved = (get_property(prop_id) or {}).get("registry_analysis") or {}
                for ent in (reg_saved.get("entries") or []):
                    if ent.get("status") == "인수위험":
                        r_nm = str(ent.get("right") or "")
                        sp = list(re_analysis.get("special_rights") or [])
                        if "가등기" in r_nm and "선순위가등기" not in sp:
                            sp.append("선순위가등기")
                        elif "가처분" in r_nm and "선순위가처분" not in sp:
                            sp.append("선순위가처분")
                        elif "전세권" in r_nm and "선순위전세권" not in sp:
                            sp.append("선순위전세권")
                        elif "임차권" in r_nm and "선순위임차인" not in sp:
                            sp.append("선순위임차인")
                        re_analysis["special_rights"] = sp
            upsert_property({**updated, **re_analysis, "raw_text": merged_raw})
            updated = get_property(prop_id) or updated
        except Exception:
            pass

    return {
        "property": updated,
        "document": doc_entry,
        "extracted_photos": len(photo_urls),
        "meta": {
            "doc_type": resolved_doc_type,
            "char_count": int(extract_meta.get("char_count") or len(extracted_text)),
            "page_count": int(extract_meta.get("page_count") or 0),
            "is_scanned": bool(extract_meta.get("is_scanned")),
            "used_ocr": bool(extract_meta.get("used_ocr")),
            "ocr_error": str(extract_meta.get("ocr_error") or ""),
            "extracted_photos": len(photo_urls),
        },
    }


@app.get("/api/properties/{prop_id}/photos-analyzed")
def api_get_analyzed_photos(
    prop_id: int,
    refresh: bool = Query(default=False),
) -> dict[str, Any]:
    """Return visually deduplicated (dHash) & appraisal-PDF extracted photo gallery."""
    item = get_property(prop_id)
    if not item:
        raise HTTPException(status_code=404, detail=f"물건(ID={prop_id})을 찾을 수 없습니다.")
    if str(item.get("case_number") or "").startswith("온비드-"):
        onbid_key = _get_effective_key("onbid_api_key", "ONBID_API_KEY") or _get_effective_key("data_go_kr_key", "DATA_GO_KR_KEY")
        has_appraisal = any(
            isinstance(d, dict) and ("감정평가" in str(d.get("doc_type") or "") or "감정평가" in str(d.get("filename") or ""))
            for d in (item.get("documents") or [])
        )
        if onbid_key and not has_appraisal:
            item = fetch_onbid_detail_and_attach(item, onbid_key)
    from backend.photo_extractor import build_analyzed_gallery
    return build_analyzed_gallery(item, force_refresh=refresh)


@app.get("/api/properties/{prop_id}")
def api_get_property(prop_id: int) -> dict[str, Any]:
    item = get_property(prop_id)
    if not item:
        raise HTTPException(status_code=404, detail=f"물건(ID={prop_id})을 찾을 수 없습니다.")
    # Auto-hydrate live Onbid properties (fetches real photos, appraisal PDF, and registry!)
    if str(item.get("case_number") or "").startswith("온비드-"):
        onbid_key = _get_effective_key("onbid_api_key", "ONBID_API_KEY") or _get_effective_key("data_go_kr_key", "DATA_GO_KR_KEY")
        if onbid_key:
            item = fetch_onbid_detail_and_attach(item, onbid_key)
    # Auto-resolve exact parcel coordinates via VWorld cadastral polygon (by PNU) or clean-address Geocode
    vworld_key = _get_effective_key("vworld_api_key", "VWORLD_API_KEY")
    cur_lat = float(item.get("lat") or 0.0)
    cur_lng = float(item.get("lng") or 0.0)
    has_ok_coord = (32.0 < cur_lat < 39.5 and 124.0 < cur_lng < 132.5) and int(item.get("coord_verified") or 0) != 0
    if vworld_key and not has_ok_coord and (item.get("pnu") or item.get("address")):
        try:
            import sqlite3 as _sq_geo
            from backend.parcel_intel import _resolve_pnu_and_coords
            from backend.pnu_resolver import build_portal_links as _rebuild_pl, clean_map_search_address

            clean_probe_item = dict(item)
            clean_probe_item["address"] = clean_map_search_address(str(item.get("address") or "")) or str(item.get("address") or "")
            res_pnu, res_lat, res_lng = _resolve_pnu_and_coords(clean_probe_item, vworld_key)
            if 32.0 < res_lat < 39.5 and 124.0 < res_lng < 132.5:
                item["lat"] = res_lat
                item["lng"] = res_lng
                item["coord_verified"] = 1
                if res_pnu and not item.get("pnu"):
                    item["pnu"] = res_pnu
                _gc = _sq_geo.connect(str(DB_PATH), timeout=10)
                _gc.execute(
                    "UPDATE properties SET lat = ?, lng = ?, coord_verified = 1, pnu = CASE WHEN COALESCE(pnu,'')='' THEN ? ELSE pnu END WHERE id = ?",
                    (res_lat, res_lng, res_pnu or "", int(prop_id)),
                )
                _gc.commit()
                _gc.close()
                item["portal_links"] = _rebuild_pl(
                    address=str(item.get("address") or ""),
                    lat=res_lat,
                    lng=res_lng,
                    case_number=str(item.get("case_number") or ""),
                    pnu=str(item.get("pnu") or ""),
                    prop_id=item.get("id"),
                    source=str(item.get("source") or ""),
                )
        except Exception:
            pass
    try:
        from backend.detail_spec_resolver import resolve_property_spec as _resolve_spec

        spec = _resolve_spec(item)
        item["detailed_type"] = spec.get("detailed_type") or item.get("property_type") or ""
        item["jimok"] = spec.get("jimok") or ""
        item["building_subtype"] = spec.get("building_subtype") or ""
    except Exception:
        pass
    # Auto-enrich physical terrain/slope/elevation & attach 8-factor development permit feasibility!
    try:
        from backend.terrain_permit import evaluate_development_feasibility, measure_dem_elevation_slope
        from backend.parcel_intel import _fetch_land_characteristics
        import sqlite3 as _sq_ter

        _is_land_like = str(item.get("property_type") or "") in (
            "임야", "토지", "농지", "대지", "단독주택", "단독/다가구", "근린상가", "공장/창고", "숙박시설", "기타"
        )
        if _is_land_like and int(item.get("terrain_checked") or 0) == 0 and vworld_key and len(str(item.get("pnu") or "")) == 19:
            _lc = _fetch_land_characteristics(str(item["pnu"]), vworld_key)
            _la, _ln = float(item.get("lat") or 0.0), float(item.get("lng") or 0.0)
            _dm = measure_dem_elevation_slope(_la, _ln, timeout=3.5) if (32.0 < _la < 39.5 and 124.0 < _ln < 132.5) else {}
            item["topo_height"] = str(_lc.get("topography_height") or "").strip()
            item["topo_shape"] = str(_lc.get("topography_shape") or "").strip()
            item["land_use_sittn"] = str(_lc.get("land_use_status") or "").strip()
            item["slope_deg"] = _dm.get("avg_slope_deg") if _dm.get("ok") else None
            item["elevation_m"] = _dm.get("elevation_m") if _dm.get("ok") else None
            item["terrain_checked"] = 1
            _tc = _sq_ter.connect(str(DB_PATH), timeout=10)
            _tc.execute(
                "UPDATE properties SET topo_height=?, topo_shape=?, land_use_sittn=?, slope_deg=?, elevation_m=?, terrain_checked=1 WHERE id=?",
                (item["topo_height"], item["topo_shape"], item["land_use_sittn"], item["slope_deg"], item["elevation_m"], int(prop_id)),
            )
            _tc.commit()
            _tc.close()
        if _is_land_like:
            item["development_feasibility"] = evaluate_development_feasibility(item)
    except Exception:
        pass
    try:
        from backend.galmaegi_kb import query_galmaegi_playbook

        item["galmaegi_playbook"] = query_galmaegi_playbook(item, limit=3)
    except Exception:
        item["galmaegi_playbook"] = {"available": False, "categories": [], "cases": []}
    return item


@app.patch("/api/properties/{prop_id}/checklist")
def api_update_checklist(prop_id: int, payload: ChecklistUpdate) -> dict[str, Any]:
    existing = get_property(prop_id)
    if not existing:
        raise HTTPException(status_code=404, detail=f"물건(ID={prop_id})을 찾을 수 없습니다.")
    updated = update_checklist(prop_id, payload.checklist)
    if isinstance(updated, dict):
        return updated
    refreshed = get_property(prop_id)
    return refreshed or {**existing, "checklist": payload.checklist}


@app.delete("/api/properties/{prop_id}")
def api_delete_property(prop_id: int) -> dict[str, Any]:
    deleted = delete_property(prop_id)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"물건(ID={prop_id})을 찾을 수 없습니다.")
    return {"deleted": True, "id": prop_id}


@app.post("/api/dropbox/scan")
def api_dropbox_scan(use_gemini: bool = Query(default=False)) -> dict[str, Any]:
    gemini_key = _get_effective_key("gemini_api_key", "GEMINI_API_KEY") if use_gemini else ""
    result = scan_dropbox(
        dropbox_dir=DROPBOX_DIR,
        use_gemini=use_gemini and bool(gemini_key),
        gemini_api_key=gemini_key,
    )
    return result


def _parse_multipart_file(content_type: str, body: bytes) -> tuple[str, bytes]:
    """Bulletproof raw-bytes multipart/form-data parser supporting Korean UTF-8 & RFC 5987 filenames."""
    ct = content_type or ""
    if "multipart/form-data" not in ct.lower():
        raise HTTPException(status_code=400, detail="multipart/form-data 형식으로 파일을 업로드해 주세요.")

    # Extract boundary directly from Content-Type header
    bm = re.search(r'boundary=(?:"([^"]+)"|([^\s;]+))', ct, flags=re.IGNORECASE)
    if bm:
        boundary = (bm.group(1) or bm.group(2) or "").encode("utf-8", errors="ignore")
        delim = b"--" + boundary
        parts = body.split(delim)
        for raw_part in parts[1:]:
            if raw_part.startswith(b"--"):
                break
            if raw_part.startswith(b"\r\n"):
                raw_part = raw_part[2:]
            elif raw_part.startswith(b"\n"):
                raw_part = raw_part[1:]
            sep_idx = raw_part.find(b"\r\n\r\n")
            sep_len = 4
            if sep_idx < 0:
                sep_idx = raw_part.find(b"\n\n")
                sep_len = 2
            if sep_idx < 0:
                continue
            hdr_text = raw_part[:sep_idx].decode("utf-8", errors="replace")
            payload = raw_part[sep_idx + sep_len :]
            if payload.endswith(b"\r\n"):
                payload = payload[:-2]
            elif payload.endswith(b"\n"):
                payload = payload[:-1]

            # Match RFC 5987 filename*=UTF-8''... first, then filename="..."
            fn_star = re.search(r"filename\*\s*=\s*(?:UTF-8''|utf-8'')([^\r\n;]+)", hdr_text)
            fn_plain = re.search(r'filename\s*=\s*"([^"]*)"', hdr_text)
            field_m = re.search(r'name\s*=\s*"([^"]*)"', hdr_text)
            fname = ""
            if fn_star:
                fname = unquote(fn_star.group(1).strip().strip('"'))
            elif fn_plain:
                fname = unquote(fn_plain.group(1).strip())
            if fname or (field_m and field_m.group(1) == "file"):
                clean_name = Path(fname or "upload.pdf").name
                return clean_name, payload

    # Fallback to stdlib email parser
    header_bytes = f"Content-Type: {ct}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8", errors="replace")
    policy = email_default_policy.clone(utf8=True)
    msg = BytesParser(policy=policy).parsebytes(header_bytes + body)
    if msg.is_multipart():
        for part in msg.iter_parts():
            filename = part.get_filename()
            field_name = part.get_param("name", header="content-disposition")
            if filename or field_name == "file":
                payload = part.get_payload(decode=True)
                if payload is None:
                    text_payload = part.get_payload()
                    payload = text_payload.encode("utf-8") if isinstance(text_payload, str) else b""
                clean_name = Path(unquote(filename) if filename else "upload.pdf").name
                return clean_name, payload

    raise HTTPException(status_code=400, detail="업로드된 파일(file 필드)을 찾을 수 없습니다.")


@app.post("/api/dropbox/upload")
async def api_dropbox_upload(
    request: Request,
    use_gemini: bool = Query(default=False),
) -> dict[str, Any]:
    content_type = request.headers.get("content-type", "")
    body = await request.body()
    orig_name, content = _parse_multipart_file(content_type, body)

    ext = Path(orig_name).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="PDF(.pdf) 또는 텍스트(.txt) 파일만 업로드할 수 있습니다.",
        )

    ensure_directories()
    safe_name = _sanitize_filename(orig_name)
    dest_path = DROPBOX_DIR / safe_name

    if not content:
        raise HTTPException(status_code=400, detail="빈 파일은 업로드할 수 없습니다.")
    dest_path.write_bytes(content)
    auto_watcher.mark_seen_dropbox(dest_path)

    gemini_key = _get_effective_key("gemini_api_key", "GEMINI_API_KEY") if use_gemini else ""
    try:
        item = await asyncio.to_thread(
            ingest_single_file,
            file_path=dest_path,
            use_gemini=use_gemini and bool(gemini_key),
            gemini_api_key=gemini_key,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"파일 분석 중 오류가 발생했습니다: {exc}") from exc

    upload_meta: dict[str, Any] = {}
    if isinstance(item, dict) and "_upload_meta" in item:
        item = dict(item)
        upload_meta = item.pop("_upload_meta") or {}

    return {
        "status": "ok",
        "filename": safe_name,
        "item": item,
        "meta": upload_meta,
    }


@app.get("/api/watcher/status")
def api_watcher_status() -> dict[str, Any]:
    return auto_watcher.get_status()


@app.post("/api/watcher/config")
def api_watcher_config(payload: WatcherConfigRequest) -> dict[str, Any]:
    enabled = bool(payload.watch_downloads)
    set_setting("watch_downloads", "1" if enabled else "0")
    auto_watcher.set_watch_downloads(enabled)
    return auto_watcher.get_status()


@app.post("/api/dropbox/fetch-url")
def api_dropbox_fetch_url(payload: FetchPdfUrlRequest) -> dict[str, Any]:
    try:
        return fetch_pdf_from_url(
            url=payload.url,
            doc_type=payload.doc_type,
            prop_id=payload.prop_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"PDF URL 가져오기 중 오류가 발생했습니다: {exc}") from exc


@app.post("/api/ingest/bookmarklet")
def api_ingest_bookmarklet(payload: BookmarkletIngestRequest) -> dict[str, Any]:
    """Receive 1-click court auction or bankruptcy estate page data from user's browser bookmarklet."""
    raw_text = (payload.text or "").strip()
    if len(raw_text) < 15:
        raise HTTPException(status_code=400, detail="전송된 페이지 텍스트가 너무 짧습니다.")

    from backend.ingest_dropbox import parse_auction_metadata
    from backend.signal_engine import analyze_property_text

    title_hint = (payload.title or "대법원경매").strip()
    meta = parse_auction_metadata(raw_text, title_hint)
    combined_for_type = f"{title_hint} {payload.url} {raw_text[:800]}"
    is_bankruptcy = any(k in combined_for_type for k in ("파산", "파산관재인", "회생", "환가", "도산"))
    if is_bankruptcy:
        meta["source"] = "파산재산"
    elif "onbid.co.kr" in (payload.url or "").lower():
        meta["source"] = "온비드공매"
    else:
        meta["source"] = "대법원경매"

    analysis = analyze_property_text(raw_text=raw_text, metadata=meta)
    rights = list(analysis.get("special_rights") or [])
    tags = list(meta.get("attribute_tags") or [])
    if is_bankruptcy:
        if "파산자재산" not in rights:
            rights.append("파산자재산")
        if "파산자재산" not in tags:
            tags.append("파산자재산")
    analysis["special_rights"] = rights

    # Auto-enrich exact lat/lng/PNU via VWorld if key is configured
    vworld_key = _get_effective_key("vworld_api_key", "VWORLD_API_KEY")
    if vworld_key and meta.get("address"):
        from backend.gov_apis import fetch_vworld_geocode_and_pnu
        vw = fetch_vworld_geocode_and_pnu(meta["address"], vworld_key)
        if vw.get("ok"):
            meta["lat"] = vw["lat"]
            meta["lng"] = vw["lng"]
            if vw.get("pnu"):
                meta["pnu"] = vw["pnu"]

    record = {
        **meta,
        **analysis,
        "attribute_tags": tags,
        "raw_text": f"[1클릭 연동 출처: {payload.url or '브라우저'}]\n{raw_text[:15000]}",
        "source_file": "bookmarklet_ingest",
    }
    from backend.database import upsert_property
    saved = upsert_property(record)
    return {
        "status": "ok",
        "id": saved.get("id") if isinstance(saved, dict) else saved,
        "case_number": saved.get("case_number") if isinstance(saved, dict) else meta.get("case_number"),
        "source": meta["source"],
        "signal_grade": analysis.get("signal_grade"),
        "message": f"[{meta['source']}] {meta.get('case_number')} 자동 분석 및 등록 완료!",
    }


@app.get("/api/properties/{prop_id}/road-audit")
def api_get_property_road_audit(prop_id: int, refresh: bool = Query(default=False)) -> dict[str, Any]:
    """Run (or return cached) VWorld adjacent-parcel ownership & legal road audit for 1 property."""
    prop = get_property(prop_id)
    if not prop:
        raise HTTPException(status_code=404, detail=f"물건(ID={prop_id})을 찾을 수 없습니다.")
    vworld_key = _get_effective_key("vworld_api_key", "VWORLD_API_KEY")
    if not vworld_key:
        return {"ok": False, "reason": "VWORLD_API_KEY 미설정", "audit": None, "property": prop}

    from backend.land_road_verifier import audit_land_road_legality

    audit = audit_land_road_legality(prop, vworld_key, force_refresh=refresh)
    updated_prop = prop
    if audit.get("ok"):
        rec_road = str(audit.get("recommended_road_status") or "").strip()
        need_update = False
        merged = dict(prop)
        if audit.get("pnu") and not merged.get("pnu"):
            merged["pnu"] = audit["pnu"]
            need_update = True
        if rec_road and rec_road != merged.get("road_status"):
            merged["road_status"] = rec_road
            need_update = True
        if audit.get("verdict") in ("DE_FACTO_BLIND_LAND", "PRIVATE_ROAD_WARNING", "BLIND_LAND_CONFIRMED"):
            merged["has_road_access"] = 0 if audit.get("verdict") == "BLIND_LAND_CONFIRMED" else 1
            re_meta = {**merged, "road_legal_audit": audit}
            re_an = analyze_property_text(str(merged.get("raw_text") or ""), metadata=re_meta, use_gemini=False)
            if (
                re_an.get("signal_grade") != merged.get("signal_grade")
                or re_an.get("special_rights") != merged.get("special_rights")
                or need_update
            ):
                merged.update(re_an)
                need_update = True
        if need_update:
            updated_prop = upsert_property(merged) or merged
    return {"ok": bool(audit.get("ok")), "audit": audit, "property": updated_prop}


@app.post("/api/properties/{prop_id}/ai-report")
def api_generate_ai_report(prop_id: int) -> dict[str, Any]:
    prop = get_property(prop_id)
    if not prop:
        raise HTTPException(status_code=404, detail=f"물건(ID={prop_id})을 찾을 수 없습니다.")
    if str(prop.get("case_number") or "").startswith("온비드-"):
        onbid_key = _get_effective_key("onbid_api_key", "ONBID_API_KEY") or _get_effective_key("data_go_kr_key", "DATA_GO_KR_KEY")
        if onbid_key:
            prop = fetch_onbid_detail_and_attach(prop, onbid_key)

    vworld_key = _get_effective_key("vworld_api_key", "VWORLD_API_KEY")
    road_audit: dict[str, Any] | None = None
    if vworld_key and str(prop.get("property_type") or "") in ("임야", "토지", "농지"):
        try:
            from backend.land_road_verifier import audit_land_road_legality

            road_audit = audit_land_road_legality(prop, vworld_key)
            if road_audit.get("ok") and road_audit.get("verdict") in ("DE_FACTO_BLIND_LAND", "PRIVATE_ROAD_WARNING"):
                merged = dict(prop)
                merged["road_status"] = str(road_audit.get("recommended_road_status") or "현황도로(사유지 주의)")
                re_an = analyze_property_text(
                    str(merged.get("raw_text") or ""),
                    metadata={**merged, "road_legal_audit": road_audit},
                    use_gemini=False,
                )
                merged.update(re_an)
                prop = upsert_property(merged) or merged
        except Exception:
            road_audit = None

    res = generate_ai_report(prop, vworld_key=vworld_key, road_audit=road_audit)
    res["property"] = prop
    return res


@app.post("/api/onbid/sync")
def api_onbid_sync(
    use_gemini: bool = Query(default=False),
    max_items: int = Query(default=20000, ge=1, le=30000),
) -> dict[str, Any]:
    onbid_key = _get_effective_key("onbid_api_key", "ONBID_API_KEY") or _get_effective_key("data_go_kr_key", "DATA_GO_KR_KEY")
    gemini_key = _get_effective_key("gemini_api_key", "GEMINI_API_KEY") if use_gemini else ""
    return sync_onbid(
        api_key=onbid_key,
        max_items=max_items,
        use_gemini=use_gemini and bool(gemini_key),
        gemini_api_key=gemini_key,
    )


@app.get("/api/map/config")
def api_map_config() -> dict[str, Any]:
    vworld_key = _get_effective_key("vworld_api_key", "VWORLD_API_KEY")
    kakao_key = (
        _get_effective_key("kakao_map_key", "KAKAO_MAP_JS_KEY")
        or _get_effective_key("kakao_map_key", "KAKAO_MAP_KEY")
    )
    return {
        "vworld_key": vworld_key,
        "kakao_map_key": kakao_key,
        "has_vworld": bool(vworld_key),
        "has_kakao": bool(kakao_key),
    }


def _resolve_redev_polygons(
    min_lat: float,
    min_lng: float,
    max_lat: float,
    max_lng: float,
    source: str | None = None,
    zoom: int | None = None,
) -> dict[str, Any]:
    vworld_key = _get_effective_key("vworld_api_key", "VWORLD_API_KEY")
    eff_source = _clean_filter_str(source, {"전체", "all"})
    if eff_source == "경매":
        eff_source = "대법원경매"
    elif eff_source == "공매":
        eff_source = "온비드공매"
    all_props = search_properties(source=eff_source, sort_by="grade_price")
    return fetch_redev_polygons(
        min_lat=min_lat,
        min_lng=min_lng,
        max_lat=max_lat,
        max_lng=max_lng,
        vworld_key=vworld_key,
        properties=all_props,
        simplify=(zoom is not None and zoom <= 13),
    )


@app.get("/api/redev/parcels")
def api_redev_parcels(ids: str = Query(default="")) -> dict[str, Any]:
    """Return official VWorld continuous cadastral parcel polygons (LP_PA_CBND_BUBUN) for given property IDs."""
    vworld_key = _get_effective_key("vworld_api_key", "VWORLD_API_KEY")
    id_list: list[int] = []
    for tok in (ids or "").split(","):
        tok = tok.strip()
        if tok.isdigit():
            id_list.append(int(tok))
    items: list[dict[str, Any]] = []
    for pid in id_list[:10]:
        p = get_property(pid)
        if p:
            items.append(p)
    from backend.redev_api import fetch_parcel_polygons
    return fetch_parcel_polygons(items, vworld_key)


_FILTER_META_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}


@app.get("/api/filters/meta")
def api_get_filter_meta() -> dict[str, Any]:
    """Cached real 3-level region tree (시도->시군구->읍면동) and court list for Madang-style precision filter."""
    now_t = time.time()
    if _FILTER_META_CACHE["data"] is not None and (now_t - _FILTER_META_CACHE["ts"]) < 60.0:
        return _FILTER_META_CACHE["data"]
    from backend.database import get_filter_metadata

    data = get_filter_metadata()
    _FILTER_META_CACHE["ts"] = now_t
    _FILTER_META_CACHE["data"] = data
    return data


@app.get("/api/properties/{prop_id}/disco-redirect")
def api_disco_redirect(prop_id: int):
    """Resolve exact DISCO (www.disco.re/{uuid}) parcel deep-link via normalized PNU + coordinates and redirect."""
    from fastapi.responses import RedirectResponse
    import requests as _req
    import sqlite3 as _sq
    from backend.config import DB_PATH as _DB_PATH
    from backend.gov_apis import fetch_vworld_geocode_and_pnu
    from backend.pnu_resolver import clean_map_search_address, normalize_pnu

    prop = get_property(prop_id)
    if not prop:
        return RedirectResponse(url="https://www.disco.re/", status_code=302)

    raw_addr = str(prop.get("address") or "").strip()
    addr = clean_map_search_address(raw_addr) or raw_addr
    source = str(prop.get("source") or "")
    pnu = normalize_pnu(str(prop.get("pnu") or ""), addr, source)
    lat = float(prop.get("lat") or 0.0)
    lng = float(prop.get("lng") or 0.0)
    coord_ok = 32.0 < lat < 39.5 and 124.0 < lng < 132.5
    if not coord_ok:
        try:
            from backend.parcel_intel import _resolve_pnu_and_coords
            _vk = _get_effective_key("vworld_api_key", "VWORLD_API_KEY")
            if _vk:
                rp, rla, rln = _resolve_pnu_and_coords({**prop, "address": addr, "pnu": pnu}, _vk)
                if 32.0 < rla < 39.5 and 124.0 < rln < 132.5:
                    lat, lng, coord_ok = rla, rln, True
                    if rp and not pnu:
                        pnu = rp
        except Exception:
            pass

    sess = _req.Session()
    sess.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
        "Referer": "https://www.disco.re/",
    })

    # 1. Fill missing PNU or coords via VWorld (free) if needed
    vworld_key = _get_effective_key("vworld_api_key", "VWORLD_API_KEY")
    if (not pnu or not coord_ok) and addr and vworld_key:
        try:
            geo = fetch_vworld_geocode_and_pnu(addr, vworld_key)
            if geo.get("ok"):
                if not pnu and geo.get("pnu"):
                    pnu = normalize_pnu(str(geo["pnu"]), addr, source)
                if not coord_ok and geo.get("lat") and geo.get("lng"):
                    lat = float(geo["lat"])
                    lng = float(geo["lng"])
                    coord_ok = 32.0 < lat < 39.5 and 124.0 < lng < 132.5
        except Exception:
            pass

    # 2. If PNU exists but coordinates still missing, ask DISCO's own PNU->lat/lng helper
    def _candidate_pnus(base_pnu: str) -> list[str]:
        if len(base_pnu) != 19:
            return []
        cands = [base_pnu]
        prefix_alts = {
            "12": ["46", "29"],
            "46": ["12"],
            "29": ["12"],
            "51": ["42"],
            "42": ["51"],
            "52": ["45"],
            "45": ["52"],
        }
        for alt in prefix_alts.get(base_pnu[:2], []):
            cands.append(alt + base_pnu[2:])
        return cands

    cand_pnus = _candidate_pnus(pnu)
    if cand_pnus and not coord_ok:
        for cp in cand_pnus:
            try:
                rl = sess.get(
                    "https://www.disco.re/home/get_latlng_data_by_pnu/",
                    params={"pnu": cp},
                    timeout=5,
                )
                if rl.status_code == 200:
                    jl = rl.json() or {}
                    c_lat = float(jl.get("lat") or jl.get("y") or 0.0)
                    c_lng = float(jl.get("lng") or jl.get("x") or 0.0)
                    if 32.0 < c_lat < 39.5 and 124.0 < c_lng < 132.5:
                        lat, lng, coord_ok = c_lat, c_lng, True
                        pnu = cp
                        break
            except Exception:
                pass

    # Persist resolved PNU/coordinates back to SQLite so mini-map and future clicks are instant!
    if pnu or coord_ok:
        try:
            conn = _sq.connect(_DB_PATH)
            if coord_ok and pnu:
                conn.execute(
                    "UPDATE properties SET pnu = ?, lat = ?, lng = ?, coord_verified = 1 WHERE id = ?",
                    (pnu, lat, lng, prop_id),
                )
            elif pnu:
                conn.execute("UPDATE properties SET pnu = ? WHERE id = ?", (pnu, prop_id))
            conn.commit()
            conn.close()
        except Exception:
            pass

    # 3. Resolve exact DISCO parcel UUID -> https://www.disco.re/{u}
    for cp in cand_pnus:
        try:
            params = {"pnu": cp}
            if coord_ok:
                params["lat"] = f"{lat:.7f}"
                params["lng"] = f"{lng:.7f}"
            rc = sess.get("https://www.disco.re/home/check_uuid_by_pnu/", params=params, timeout=6)
            if rc.status_code == 200:
                jc = rc.json() or {}
                u_code = str(jc.get("u") or "").strip()
                if u_code and re.fullmatch(r"[A-Za-z0-9_-]{4,24}", u_code):
                    return RedirectResponse(url=f"https://www.disco.re/{u_code}", status_code=302)
        except Exception:
            pass

    return RedirectResponse(url="https://www.disco.re/", status_code=302)



_LAND_USE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


@app.get("/api/properties/{prop_id}/land-use")
def api_property_land_use(prop_id: int) -> dict[str, Any]:
    """24/7 Official MOLIT VWorld NED Land Characteristics + Land-Use Plan viewer (works even during eum.go.kr KRAS code:-1 outages)."""
    import sqlite3 as _sq
    import requests as _req
    from backend.config import DB_PATH as _DB_PATH
    from backend.gov_apis import fetch_vworld_geocode_and_pnu
    from backend.pnu_resolver import normalize_pnu

    prop = get_property(prop_id)
    if not prop:
        raise HTTPException(status_code=404, detail="물건을 찾을 수 없습니다.")

    addr = str(prop.get("address") or "").strip()
    source = str(prop.get("source") or "")
    pnu = normalize_pnu(str(prop.get("pnu") or ""), addr, source)
    vworld_key = _get_effective_key("vworld_api_key", "VWORLD_API_KEY")

    if (not pnu or len(pnu) != 19) and addr and vworld_key:
        try:
            geo = fetch_vworld_geocode_and_pnu(addr, vworld_key)
            if geo.get("ok") and geo.get("pnu"):
                pnu = normalize_pnu(str(geo["pnu"]), addr, source)
                if pnu and len(pnu) == 19:
                    conn = _sq.connect(_DB_PATH)
                    conn.execute("UPDATE properties SET pnu = ? WHERE id = ?", (pnu, prop_id))
                    conn.commit()
                    conn.close()
        except Exception:
            pass

    eum_url = (
        f"https://www.eum.go.kr/web/ar/lu/luLandDet.jsp?pnu={pnu}"
        if pnu and len(pnu) == 19
        else "https://www.eum.go.kr/web/ar/lu/luLandDet.jsp"
    )
    disco_url = f"/api/properties/{prop_id}/disco-redirect"

    if not pnu or len(pnu) != 19:
        return {
            "ok": False,
            "prop_id": prop_id,
            "address": addr,
            "pnu": pnu or "",
            "eum_url": eum_url,
            "disco_url": disco_url,
            "error": "이 물건의 19자리 필지고유번호(PNU)를 확인할 수 없습니다.",
        }

    now_ts = time.time()
    cached = _LAND_USE_CACHE.get(pnu)
    if cached and (now_ts - cached[0]) < 600:
        out = dict(cached[1])
        out["prop_id"] = prop_id
        out["disco_url"] = disco_url
        return out

    if not vworld_key:
        return {
            "ok": False,
            "prop_id": prop_id,
            "address": addr,
            "pnu": pnu,
            "eum_url": eum_url,
            "disco_url": disco_url,
            "error": "브이월드(VWorld) API 키가 등록되어 있지 않습니다. 상단 [수집·설정 → 무료 API 설정]에서 키를 등록해 주세요.",
        }

    char_latest: dict[str, Any] = {}
    zones: list[dict[str, str]] = []
    seen_zones: set[tuple[str, str]] = set()

    cand_pnus = [pnu]
    alt_flag = "2" if pnu[10] == "1" else ("1" if pnu[10] == "2" else "")
    if alt_flag:
        cand_pnus.append(pnu[:10] + alt_flag + pnu[11:])

    resolved_pnu = pnu
    for cp in cand_pnus:
        try:
            r1 = _req.get(
                "https://api.vworld.kr/ned/data/getLandCharacteristics",
                params={"pnu": cp, "format": "json", "numOfRows": "30", "pageNo": "1", "key": vworld_key, "domain": "localhost"},
                timeout=8,
            )
            if r1.status_code == 200:
                fields = ((r1.json() or {}).get("landCharacteristicss") or {}).get("field") or []
                if isinstance(fields, dict):
                    fields = [fields]
                if fields:
                    fields_sorted = sorted(fields, key=lambda x: str(x.get("stdrYear") or "0000"), reverse=True)
                    char_latest = fields_sorted[0]
                    resolved_pnu = cp
        except Exception:
            pass

        try:
            r2 = _req.get(
                "https://api.vworld.kr/ned/data/getLandUseAttr",
                params={"pnu": cp, "format": "json", "numOfRows": "50", "pageNo": "1", "key": vworld_key, "domain": "localhost"},
                timeout=8,
            )
            if r2.status_code == 200:
                ufields = ((r2.json() or {}).get("landUses") or {}).get("field") or []
                if isinstance(ufields, dict):
                    ufields = [ufields]
                for uf in ufields:
                    nm = str(uf.get("prposAreaDstrcCodeNm") or "").strip()
                    st = str(uf.get("cnflcAtNm") or "포함").strip()
                    if not nm or (nm, st) in seen_zones:
                        continue
                    seen_zones.add((nm, st))
                    zones.append({
                        "name": nm,
                        "status": st,
                        "code": str(uf.get("prposAreaDstrcCode") or ""),
                        "updated_at": str(uf.get("lastUpdtDt") or ""),
                    })
                if zones:
                    resolved_pnu = cp
        except Exception:
            pass

        if char_latest or zones:
            break

    road_raw = str(char_latest.get("roadSideCodeNm") or "").strip()
    if road_raw and str(prop.get("road_status") or "정보 미기재") in ("", "정보 미기재"):
        try:
            if "맹지" in road_raw:
                rs_norm, has_r = "맹지", 0
            elif "(불)" in road_raw:
                rs_norm, has_r = "세로(차량불가)", 0
            elif any(k in road_raw for k in ("광대", "중로", "소로", "세로한면(가)", "세로각지(가)")):
                rs_norm, has_r = "접도(차량가능)", 1
            else:
                rs_norm, has_r = "", -1
            if rs_norm:
                conn = _sq.connect(_DB_PATH)
                conn.execute(
                    "UPDATE properties SET road_status = ?, road_side_raw = ?, has_road_access = ?, pnu = ? WHERE id = ?",
                    (rs_norm, road_raw, has_r, resolved_pnu, prop_id),
                )
                conn.commit()
                conn.close()
        except Exception:
            pass

    area_val = char_latest.get("lndpclAr") or prop.get("land_area_m2") or 0
    try:
        area_m2 = float(area_val)
    except (TypeError, ValueError):
        area_m2 = float(prop.get("land_area_m2") or 0)

    price_m2 = 0
    try:
        price_m2 = int(float(char_latest.get("pblntfPclnd") or 0))
    except (TypeError, ValueError):
        price_m2 = 0

    result = {
        "ok": bool(char_latest or zones),
        "prop_id": prop_id,
        "address": f"{char_latest.get('ldCodeNm', '')} {char_latest.get('mnnmSlno', '')}".strip() or addr,
        "pnu": resolved_pnu,
        "jimok": str(char_latest.get("lndcgrCodeNm") or "").strip(),
        "area_m2": area_m2,
        "prpos_area_1": str(char_latest.get("prposArea1Nm") or "").strip(),
        "prpos_area_2": str(char_latest.get("prposArea2Nm") or "").strip(),
        "land_use_sitn": str(char_latest.get("ladUseSittnNm") or "").strip(),
        "road_side": road_raw,
        "topography_height": str(char_latest.get("tpgrphHgCodeNm") or "").strip(),
        "topography_form": str(char_latest.get("tpgrphFrmCodeNm") or "").strip(),
        "official_price_m2": price_m2,
        "official_price_year": str(char_latest.get("stdrYear") or "").strip(),
        "zones": zones,
        "eum_url": f"https://www.eum.go.kr/web/ar/lu/luLandDet.jsp?pnu={resolved_pnu}",
        "disco_url": disco_url,
        "source_label": "국토교통부 VWorld 공식 토지특성·토지이용계획 API (24시간 실시간)",
    }
    if not result["ok"]:
        result["error"] = "국토부 VWorld에서 해당 필지(PNU)의 토지이용계획 데이터를 찾지 못했습니다. 토지이음 원문 사이트나 디스코에서 지번을 확인해 주세요."
    else:
        _LAND_USE_CACHE[pnu] = (now_ts, result)
    return result

@app.post("/api/sync/onbid-closed")
def api_sync_onbid_closed(
    days: int = Query(default=14, ge=1, le=90),
    include_cancelled: bool = Query(default=False),
) -> dict[str, Any]:
    """Fast nationwide Onbid awarded result sweep with live active-round cross-verification."""
    from backend.onbid_docs import sync_onbid_awarded_results

    return sync_onbid_awarded_results(days=days, include_cancelled=include_cancelled)


@app.get("/api/redev/polygons")
def api_redev_polygons(
    minLat: float | None = Query(default=None),
    minLng: float | None = Query(default=None),
    maxLat: float | None = Query(default=None),
    maxLng: float | None = Query(default=None),
    min_lat: float | None = Query(default=None),
    min_lng: float | None = Query(default=None),
    max_lat: float | None = Query(default=None),
    max_lng: float | None = Query(default=None),
    source: str | None = Query(default=None),
    zoom: int | None = Query(default=None),
) -> dict[str, Any]:
    """Official UD602 GeoJSON polygons + exact Point-in-Polygon count."""
    lo_lat = minLat if minLat is not None else min_lat
    lo_lng = minLng if minLng is not None else min_lng
    hi_lat = maxLat if maxLat is not None else max_lat
    hi_lng = maxLng if maxLng is not None else max_lng
    if None in (lo_lat, lo_lng, hi_lat, hi_lng):
        raise HTTPException(
            status_code=422,
            detail="minLat/minLng/maxLat/maxLng (또는 min_lat/min_lng/max_lat/max_lng) 파라미터가 필요합니다.",
        )
    return _resolve_redev_polygons(
        min_lat=float(lo_lat),
        min_lng=float(lo_lng),
        max_lat=float(hi_lat),
        max_lng=float(hi_lng),
        source=source,
        zoom=zoom,
    )


@app.get("/api/map/redev-geojson")
def api_map_redev_geojson(
    minLat: float = Query(...),
    minLng: float = Query(...),
    maxLat: float = Query(...),
    maxLng: float = Query(...),
    source: str | None = Query(default=None),
    zoom: int | None = Query(default=None),
) -> dict[str, Any]:
    """Official UD602 GeoJSON redevelopment polygons + Point-in-Polygon count."""
    return _resolve_redev_polygons(
        min_lat=minLat,
        min_lng=minLng,
        max_lat=maxLat,
        max_lng=maxLng,
        source=source,
        zoom=zoom,
    )


@app.get("/api/map/zone-info")
def api_map_zone_info(
    lat: float = Query(...),
    lng: float = Query(...),
) -> dict[str, Any]:
    """Identify the exact urban development / zoning plan at a clicked map point via VWorld
    and return all local auction/Onbid properties in that dong/area."""
    import requests as _req

    vworld_key = _get_effective_key("vworld_api_key", "VWORLD_API_KEY")
    area_label = ""
    dong_name = ""
    sgg_name = ""
    sido_name = ""
    zone_plans: list[dict[str, Any]] = []

    if vworld_key:
        from concurrent.futures import ThreadPoolExecutor

        pt_filter = f"POINT({lng} {lat})"

        def _rev_geo() -> dict[str, Any]:
            try:
                return _req.get(
                    "https://api.vworld.kr/req/address",
                    params={
                        "service": "address",
                        "request": "getaddress",
                        "version": "2.0",
                        "crs": "epsg:4326",
                        "point": f"{lng},{lat}",
                        "format": "json",
                        "type": "parcel",
                        "key": vworld_key,
                    },
                    timeout=3.5,
                ).json()
            except Exception:
                return {}

        def _query_layer(layer_pair: tuple[str, str]) -> list[dict[str, Any]]:
            layer, label_prefix = layer_pair
            out: list[dict[str, Any]] = []
            try:
                rj = _req.get(
                    "https://api.vworld.kr/req/data",
                    params={
                        "service": "data",
                        "request": "GetFeature",
                        "data": layer,
                        "key": vworld_key,
                        "format": "json",
                        "size": "2",
                        "geomFilter": pt_filter,
                    },
                    timeout=3.5,
                ).json()
                feats = (
                    rj.get("response", {})
                    .get("result", {})
                    .get("featureCollection", {})
                    .get("features")
                    or []
                )
                for f in feats:
                    props = f.get("properties") or {}
                    name = (
                        props.get("dgm_nm")
                        or props.get("uname")
                        or props.get("atr_nam")
                        or props.get("lcl_nam")
                        or label_prefix
                    )
                    area_m2 = props.get("dgm_ar") or ""
                    out.append({"category": label_prefix, "name": str(name), "area_m2": str(area_m2)})
            except Exception:
                pass
            return out

        layers = [
            ("LT_C_UPISUQ171", "정비구역"),
            ("LT_C_UPISUQ161", "지구단위계획"),
            ("LT_C_UQ111", "용도지역"),
            ("LT_C_UD801", "개발제한구역"),
        ]
        with ThreadPoolExecutor(max_workers=5) as pool:
            f_addr = pool.submit(_rev_geo)
            f_layers = [pool.submit(_query_layer, lp) for lp in layers]
            r_addr = f_addr.result()
            if r_addr.get("response", {}).get("status") == "OK":
                res0 = (r_addr["response"].get("result") or [{}])[0]
                area_label = res0.get("text", "")
                st = res0.get("structure") or {}
                sido_name = st.get("level1", "")
                sgg_name = st.get("level2", "")
                dong_name = st.get("level4L", "") or st.get("level4A", "")
            for fl in f_layers:
                for entry in fl.result():
                    if entry not in zone_plans:
                        zone_plans.append(entry)

    # 3. Find matching local auction/Onbid properties in that dong (or nearby 1.5km)
    matched_items: list[dict[str, Any]] = []
    if dong_name:
        matched_items = search_properties(keyword=dong_name, sort_by="grade_price")
    if not matched_items and sgg_name:
        sgg_tok = sgg_name.split()[-1]
        matched_items = search_properties(keyword=sgg_tok, sort_by="grade_price")[:30]

    return {
        "lat": lat,
        "lng": lng,
        "address": area_label or f"{lat:.4f}, {lng:.4f}",
        "sido": sido_name,
        "sigungu": sgg_name,
        "dong": dong_name,
        "zone_plans": zone_plans,
        "items": matched_items[:60],
        "count": len(matched_items),
    }


@app.get("/api/settings")
def api_get_settings() -> dict[str, Any]:
    return _build_settings_response()


def _upsert_env_var(env_path: Path, key: str, value: str) -> None:
    """Persist or update `KEY=VALUE` in `.env` and update `os.environ`."""
    lines: list[str] = []
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()
    prefix = f"{key}="
    new_line = f"{key}={value}"
    replaced = False
    out_lines: list[str] = []
    for line in lines:
        if line.startswith(prefix):
            out_lines.append(new_line)
            replaced = True
        else:
            out_lines.append(line)
    if not replaced:
        out_lines.append(new_line)
    env_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    os.environ[key] = value


@app.post("/api/settings")
def api_save_settings(payload: SettingsUpdate) -> dict[str, Any]:
    if payload.clear_gemini_key:
        set_setting("gemini_api_key", "")
    elif payload.gemini_api_key is not None and payload.gemini_api_key.strip() != "":
        set_setting("gemini_api_key", payload.gemini_api_key.strip())

    if payload.clear_onbid_key:
        set_setting("onbid_api_key", "")
        set_setting("data_go_kr_key", "")
    else:
        gov_key = (payload.data_go_kr_key or payload.onbid_api_key or "").strip()
        if gov_key:
            set_setting("onbid_api_key", gov_key)
            set_setting("data_go_kr_key", gov_key)

    if payload.clear_vworld_key:
        set_setting("vworld_api_key", "")
    elif payload.vworld_api_key is not None and payload.vworld_api_key.strip() != "":
        set_setting("vworld_api_key", payload.vworld_api_key.strip())

    if payload.clear_seoul_key:
        set_setting("seoul_api_key", "")
    elif payload.seoul_api_key is not None and payload.seoul_api_key.strip() != "":
        set_setting("seoul_api_key", payload.seoul_api_key.strip())

    env_path = APP_ROOT / ".env"
    if payload.clear_kakao_key:
        set_setting("kakao_map_key", "")
        _upsert_env_var(env_path, "KAKAO_MAP_JS_KEY", "")
        if "KAKAO_MAP_KEY" in os.environ:
            os.environ["KAKAO_MAP_KEY"] = ""
    elif payload.kakao_map_js_key is not None:
        cleaned_kakao = payload.kakao_map_js_key.strip()
        set_setting("kakao_map_key", cleaned_kakao)
        _upsert_env_var(env_path, "KAKAO_MAP_JS_KEY", cleaned_kakao)
        if not cleaned_kakao and "KAKAO_MAP_KEY" in os.environ:
            os.environ["KAKAO_MAP_KEY"] = ""

    if payload.clear_madangs_key:
        set_setting("madangs_api_key", "")
    elif payload.madangs_api_key is not None and payload.madangs_api_key.strip() != "":
        set_setting("madangs_api_key", payload.madangs_api_key.strip())

    if payload.madangs_regions is not None:
        set_setting("madangs_regions", payload.madangs_regions.strip())

    if payload.madangs_max_items is not None:
        clamped_m = max(10, min(200, int(payload.madangs_max_items)))
        set_setting("madangs_max_items", str(clamped_m))

    if payload.rate_limit_seconds is not None:
        clamped = max(1.0, min(120.0, float(payload.rate_limit_seconds)))
        set_setting("rate_limit_seconds", str(clamped))

    return _build_settings_response()


_SYNC_LOCK = threading.Lock()
_SYNC_STATE: dict[str, Any] = {
    "running": False,
    "progress": "",
    "started_at": "",
    "finished_at": "",
    "last_result": None,
}


_SYNC_STOP_EVENT = threading.Event()


def _set_sync_progress(msg: str) -> None:
    with _SYNC_LOCK:
        _SYNC_STATE["progress"] = msg


@app.post("/api/sync/pause")
def api_sync_pause() -> dict[str, Any]:
    """Request safe pause of an active continuous court auction sync (persists paused state)."""
    _SYNC_STOP_EVENT.set()
    try:
        set_setting("auto_court_sync_enabled", "0")
    except Exception:
        pass
    with _SYNC_LOCK:
        _SYNC_STATE["pause_requested"] = True
        if _SYNC_STATE.get("running"):
            _SYNC_STATE["progress"] = "일시정지 요청됨 — 현재 페이지를 안전하게 마무리한 뒤 중단합니다..."
        return {"ok": True, "status": dict(_SYNC_STATE)}


@app.post("/api/sync/madangs/test")
def api_test_madangs(payload: MadangsTestRequest) -> dict[str, Any]:
    key = (payload.api_key or "").strip() or get_effective_madangs_key()
    return test_madangs_connection(key)


@app.get("/api/sync/status")
def api_sync_status() -> dict[str, Any]:
    with _SYNC_LOCK:
        return dict(_SYNC_STATE)


@app.post("/api/sync/court-bankruptcy")
def api_sync_court_bankruptcy(payload: CourtBankruptcySyncRequest) -> dict[str, Any]:
    """Start live incremental sync for Court Auction (Madangs API) + 2-Track Bankruptcy."""
    with _SYNC_LOCK:
        if _SYNC_STATE["running"]:
            return {"started": False, "already_running": True, "status": dict(_SYNC_STATE)}
        _SYNC_STOP_EVENT.clear()
        _SYNC_STATE["running"] = True
        _SYNC_STATE["pause_requested"] = False
        _SYNC_STATE["auto_fill_all"] = bool(payload.auto_fill_all)
        _SYNC_STATE["batch_num"] = 1
        _SYNC_STATE["region_total_est"] = 0
        _SYNC_STATE["batch_imported"] = 0
        _SYNC_STATE["progress"] = (
            "대법원 선택 지역 전체 끝까지 자동 채우기 준비 중..."
            if payload.auto_fill_all
            else "대법원 경매 및 파산재산 증분 수집 준비 중..."
        )
        _SYNC_STATE["started_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        _SYNC_STATE["finished_at"] = ""
        _SYNC_STATE["last_result"] = None

    def _update_sync_metrics(metrics: dict[str, Any]) -> None:
        with _SYNC_LOCK:
            _SYNC_STATE.update(metrics)

    def _run_job() -> None:
        try:
            # Save user's chosen court auction region & cap for scheduled auto-sync
            chosen_regions = (payload.court_regions or "서울").strip() or "서울"
            chosen_cap = max(5, min(500, int(payload.court_max_items or 200)))
            try:
                set_setting("courtauction_regions", chosen_regions)
                set_setting("courtauction_max_items", str(chosen_cap))
                set_setting("auto_court_sync_enabled", "1")
            except Exception:
                pass

            # 1. Local 0-won Court Auction (single batch or continuous 100% fill)
            if payload.auto_fill_all:
                ca_res = sync_courtauction_continuous(
                    regions=chosen_regions,
                    batch_size=chosen_cap,
                    rest_seconds=max(5, min(60, int(payload.batch_rest_sec or 35))),
                    stop_event=_SYNC_STOP_EVENT,
                    progress_cb=_set_sync_progress,
                    status_cb=_update_sync_metrics,
                )
            else:
                ca_res = sync_courtauction_playwright(
                    regions=chosen_regions,
                    max_items=chosen_cap,
                    is_scheduled=False,
                    stop_event=_SYNC_STOP_EVENT,
                    progress_cb=_set_sync_progress,
                )

            # 2. Track A + Track B Bankruptcy
            bk_res = sync_all_bankruptcy(
                max_notices=max(5, min(40, int(payload.max_notices or 20))),
                use_gemini=bool(payload.use_gemini),
                progress_cb=_set_sync_progress,
            )

            # 3. Optional Madangs API (ONLY if user explicitly configured a paid key)
            md_res: dict[str, Any] | None = None
            if get_effective_madangs_key():
                raw_regs = (get_setting("madangs_regions", "") or "").strip()
                reg_list = [r.strip() for r in raw_regs.split(",") if r.strip()] if raw_regs else []
                cap = payload.madangs_max_items
                if cap is None:
                    try:
                        cap = int(get_setting("madangs_max_items", "50") or "50")
                    except ValueError:
                        cap = 50
                md_res = sync_madangs_auctions(
                    regions=reg_list,
                    max_items=cap,
                    progress_cb=_set_sync_progress,
                )

            parts = [ca_res.get("message", ""), bk_res.get("message", "")]
            if md_res and md_res.get("message"):
                parts.append(md_res["message"])
            summary = " | ".join(p for p in parts if p)
            with _SYNC_LOCK:
                _SYNC_STATE["progress"] = summary
                _SYNC_STATE["last_result"] = {
                    "ok": True,
                    "courtauction": ca_res,
                    "bankruptcy": bk_res,
                    "madangs": md_res,
                    "summary": summary,
                }
        except Exception as exc:
            with _SYNC_LOCK:
                _SYNC_STATE["progress"] = f"수집 중 오류 발생: {exc}"
                _SYNC_STATE["last_result"] = {"ok": False, "error": str(exc)}
        finally:
            with _SYNC_LOCK:
                _SYNC_STATE["running"] = False
                _SYNC_STATE["finished_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    t = threading.Thread(target=_run_job, name="court-bankruptcy-sync", daemon=True)
    t.start()
    return {"started": True, "already_running": False, "status": dict(_SYNC_STATE)}


@app.post("/api/properties/{prop_id}/sync-court-docs")
def api_sync_court_docs(prop_id: int, force: bool = Query(default=False)) -> dict[str, Any]:
    """On-demand fetch of official Court Auction 3 docs + site photos for 1 property."""
    return sync_court_docs_for_property(prop_id, force=force)


@app.post("/api/properties/{prop_id}/verify-live")
def api_verify_court_property_live(prop_id: int, force: bool = Query(default=False)) -> dict[str, Any]:
    """Live survival check for a Court Auction property (6-hour throttle)."""
    return verify_court_property_live(prop_id, force=force)


@app.post("/api/properties/{prop_id}/sync-onbid-docs")
def api_sync_onbid_docs(prop_id: int, force: bool = Query(default=False)) -> dict[str, Any]:
    """Live onbid.co.kr status check + 공매재산명세서.pdf auto-extract + share cross-scan."""
    return sync_onbid_property_docs(prop_id, force=force)


@app.post("/api/gov/enrich/{prop_id}")
def api_gov_enrich_property(prop_id: int) -> dict[str, Any]:
    prop = get_property(prop_id)
    if not prop:
        raise HTTPException(status_code=404, detail=f"물건(ID={prop_id})을 찾을 수 없습니다.")
    keys = {
        "data_go_kr_key": _get_effective_key("data_go_kr_key", "DATA_GO_KR_KEY") or _get_effective_key("onbid_api_key", "ONBID_API_KEY"),
        "vworld_api_key": _get_effective_key("vworld_api_key", "VWORLD_API_KEY"),
        "seoul_api_key": _get_effective_key("seoul_api_key", "SEOUL_API_KEY"),
    }
    if not keys["data_go_kr_key"] and not keys["vworld_api_key"]:
        return {
            "ok": False,
            "message": "무료 API 설정에서 공공데이터포털(data.go.kr) 또는 브이월드(vworld.kr) 키를 먼저 입력해 주세요.",
            "property": prop,
        }
    enriched = enrich_property_from_gov_apis(prop, keys)
    updates = dict(enriched.get("updates") or {})
    road_audit: dict[str, Any] | None = None
    if keys["vworld_api_key"] and str(prop.get("property_type") or "") in ("임야", "토지", "농지"):
        try:
            from backend.land_road_verifier import audit_land_road_legality

            probe_prop = {**prop, **updates}
            road_audit = audit_land_road_legality(probe_prop, keys["vworld_api_key"], force_refresh=True)
            enriched["road_legal_audit"] = road_audit
            if road_audit.get("ok") and road_audit.get("recommended_road_status"):
                updates["road_status"] = road_audit["recommended_road_status"]
        except Exception:
            road_audit = None

    if updates or (road_audit and road_audit.get("ok")):
        merged = dict(prop)
        merged.update(updates)
        re_meta = {**merged, "road_legal_audit": road_audit} if road_audit else merged
        re_an = analyze_property_text(str(merged.get("raw_text") or ""), metadata=re_meta, use_gemini=False)
        merged.update(re_an)
        prop = upsert_property(merged) or merged
    return {
        "ok": True,
        "message": "공공데이터(인접필지 도로 소유구분·건축물대장·토지특성·실거래가·좌표) 조회를 완료했습니다.",
        "enrichment": enriched,
        "property": prop,
    }


@app.post("/api/redev/sync-seoul")
def api_sync_seoul_redev() -> dict[str, Any]:
    seoul_key = _get_effective_key("seoul_api_key", "SEOUL_API_KEY")
    return sync_seoul_redev_zones(seoul_key)


class SajuLandMatchRequest(BaseModel):
    birth_input: str = Field(default="", max_length=200)
    calendar: str | None = Field(default=None, description="'solar' | 'lunar' | 'lunar_leap'")
    gender: str | None = Field(default=None, description="'남' | '여' | 'M' | 'F'")
    birth_date: str | None = Field(default=None, max_length=30)
    birth_time: str | None = Field(default=None, max_length=20)
    unknown_time: bool = Field(default=False)
    max_price: int | None = Field(default=None, ge=0)
    region: str | None = Field(default=None)
    property_type: str | None = Field(default=None)
    safety_lock: bool = Field(default=False)
    limit: int | None = Field(default=None, ge=1)


class SajuCalendarRequest(BaseModel):
    birth_input: str = Field(default="", max_length=200)
    calendar: str | None = Field(default=None)
    gender: str | None = Field(default=None)
    birth_date: str | None = Field(default=None, max_length=30)
    birth_time: str | None = Field(default=None, max_length=20)
    unknown_time: bool = Field(default=False)
    year: int = Field(default=2027, ge=2020, le=2035)
    month: int = Field(default=1, ge=1, le=12)
    region: str | None = Field(default=None)
    max_price: int | None = Field(default=None, ge=0)


class SajuAiSummaryRequest(BaseModel):
    match_result: dict[str, Any]


@app.post("/api/saju/match-lands")
def api_saju_match_lands(payload: SajuLandMatchRequest) -> dict[str, Any]:
    """Match user's precision Manseryeok chart to BOTH all Saju-Good lands AND all Saju+Rights Danger lands."""
    from backend.saju_land_matcher import match_saju_to_lands

    return match_saju_to_lands(
        birth_input=payload.birth_input,
        calendar=payload.calendar,
        gender=payload.gender,
        birth_date=payload.birth_date,
        birth_time=payload.birth_time,
        unknown_time=payload.unknown_time,
        max_price=payload.max_price,
        region=payload.region,
        property_type=payload.property_type,
        safety_lock=payload.safety_lock,
        limit=payload.limit,
    )


@app.post("/api/saju/auction-calendar")
def api_saju_auction_calendar(payload: SajuCalendarRequest) -> dict[str, Any]:
    """Compute monthly daily Saju GanZhi luck (입찰대길/계약·이전길일/주의일) overlaid with real DB auction/public-sale trial dates."""
    from backend.saju_land_matcher import build_saju_auction_calendar

    return build_saju_auction_calendar(
        birth_input=payload.birth_input,
        calendar=payload.calendar,
        gender=payload.gender,
        birth_date=payload.birth_date,
        birth_time=payload.birth_time,
        unknown_time=payload.unknown_time,
        year=payload.year,
        month=payload.month,
        region=payload.region,
        max_price=payload.max_price,
    )


@app.post("/api/saju/ai-summary")
def api_saju_ai_summary(payload: SajuAiSummaryRequest) -> dict[str, Any]:
    """Generate personalized Saju x Real Estate consulting report via live Gemini 3 Flash."""
    from backend.saju_land_matcher import generate_saju_land_ai_summary

    return generate_saju_land_ai_summary(payload.match_result)


# ==================== v33: Universal Thumbs, Deep Parcel Intel, Missgo Map & Auto Enricher ====================

@app.get("/api/properties/{prop_id}/thumb-image")
def api_property_thumb_image(prop_id: int):
    """Return real local site photo if available, else cached VWorld Satellite+Cadastral thumbnail (never 404)."""
    from fastapi.responses import Response
    from backend.thumb_renderer import get_or_render_property_thumb

    prop = get_property(prop_id)
    if not prop:
        raise HTTPException(status_code=404, detail="물건을 찾을 수 없습니다.")
    vworld_key = _get_effective_key("vworld_api_key", "VWORLD_API_KEY")
    img_bytes, mime = get_or_render_property_thumb(prop, vworld_key=vworld_key)
    return Response(
        content=img_bytes,
        media_type=mime,
        headers={"Cache-Control": "public, max-age=300"},
    )


@app.get("/api/properties/{prop_id}/deep-parcel-intel")
def api_property_deep_parcel_intel(prop_id: int, refresh: bool = Query(default=False)) -> dict[str, Any]:
    """Run VWorld ownership (국유지/공유지/사유지·공유인수) + adjacent road ownership + urban planned roads + applicable Korean laws."""
    from backend.parcel_intel import analyze_parcel_intel, compute_usage_permit_matrix
    from backend.detail_spec_resolver import resolve_property_spec
    from backend.legal_kb import get_precedents_for_signals
    from backend.galmaegi_kb import query_galmaegi_playbook

    prop = get_property(prop_id)
    if not prop:
        raise HTTPException(status_code=404, detail="물건을 찾을 수 없습니다.")
    vworld_key = _get_effective_key("vworld_api_key", "VWORLD_API_KEY")
    intel = analyze_parcel_intel(prop, vworld_key=vworld_key, force_refresh=refresh)
    spec = resolve_property_spec(prop)
    intel["detailed_type"] = spec.get("detailed_type") or prop.get("property_type") or ""
    intel["jimok"] = intel.get("lndcgrCodeNm") or spec.get("jimok") or ""
    intel["building_subtype"] = spec.get("building_subtype") or ""
    intel["usage_matrix"] = compute_usage_permit_matrix(prop, intel)

    # Sync VWorld findings (공유 N명, 공도/사도, 도시계획도로 저촉) back into rights analysis + precedents + 갈매기 playbook
    if intel.get("ok"):
        synced = dict(prop)
        rights = list(synced.get("special_rights") or [])
        reasons = list(synced.get("signal_reasons") or [])
        changed = False

        co_owners = int(intel.get("cnrsPsnCo") or 0)
        ptype = str(synced.get("property_type") or "")
        is_condo = any(k in ptype for k in ("아파트", "오피스텔", "다세대", "빌라", "연립"))
        if intel.get("is_co_owned") and co_owners >= 2:
            if not any("공유지분" in str(r) or "지분" in str(r) for r in rights):
                if not is_condo:
                    rights.append(f"공유지분(소유자 {co_owners}명)")
                    changed = True
            co_msg = f"VWorld 실조회: 공유 필지 포착 (공유인수 {co_owners}명) — 공유지분 권리관계·공유물분할 및 우선매수신고 확인 필수"
            if not any("공유인수" in str(r) or "공유 필지" in str(r) for r in reasons):
                reasons.insert(0, co_msg)
                changed = True

        if intel.get("urban_road_overlaps"):
            ur_msg = "VWorld 실조회: 도시계획도로 본건 저촉 포착 — 향후 도로 수용·건축선 후퇴·보상 조건 확인 필수"
            if not any("도시계획도로" in str(r) for r in reasons):
                reasons.insert(0, ur_msg)
                changed = True

        r_verdict = str(intel.get("road_ownership_verdict") or "")
        if r_verdict == "public_road":
            if not synced.get("road_status") or synced.get("road_status") == "정보 미기재":
                synced["road_status"] = "접도(차량가능)"
                changed = True
            pub_msg = "VWorld 실조회: 인접 국·공유지 법정도로(공도) 확인 — 통행·접도 양호"
            if not any("국·공유지 법정도로" in str(r) for r in reasons):
                reasons.append(pub_msg)
                changed = True
        elif r_verdict in ("private_road", "private_nonroad_trap"):
            if "농취증·맹지" not in rights and ptype in ("임야", "토지", "농지", "대지"):
                rights.append("농취증·맹지")
                changed = True
            priv_msg = "VWorld 실조회: 타인 사유지 도로/현황도로 통과 위험 — 사용승낙·도로매입·맹지 리스크 확인 필수"
            if not any("사유지 도로" in str(r) for r in reasons):
                reasons.insert(0, priv_msg)
                changed = True

        if changed:
            synced["special_rights"] = rights
            synced["signal_reasons"] = reasons
            if not (synced.get("precedents") or []) and rights:
                synced["precedents"] = get_precedents_for_signals(rights, [])
            if str(synced.get("signal_grade") or "") == "미분석" and (
                (intel.get("is_co_owned") and co_owners >= 2)
                or intel.get("urban_road_overlaps")
                or r_verdict in ("private_road", "private_nonroad_trap", "public_road")
            ):
                synced["signal_grade"] = "B"
                synced["signal_score"] = 60 if r_verdict == "public_road" and not intel.get("urban_road_overlaps") else 56
                r_lbl = ", ".join(rights) if rights else "VWorld 현장·지적 포착"
                synced["signal_summary"] = f"[B등급 VWorld·실전분석] {r_lbl} — 실조회 근거 반영 (등기부·명세서 최종 확인 권장, 점수 {synced['signal_score']})"
        synced["galmaegi_playbook"] = query_galmaegi_playbook(synced, limit=4)
        intel["property"] = synced

    return intel


@app.post("/api/properties/{prop_id}/deep-ai-report")
def api_property_deep_ai_report(prop_id: int) -> dict[str, Any]:
    """Generate multidimensional AI legal+road+land-use+ownership+permit+profit report using live free AI keys."""
    from backend.parcel_intel import analyze_parcel_intel, compute_usage_permit_matrix, generate_multidimensional_ai_report

    prop = get_property(prop_id)
    if not prop:
        raise HTTPException(status_code=404, detail="물건을 찾을 수 없습니다.")
    vworld_key = _get_effective_key("vworld_api_key", "VWORLD_API_KEY")
    intel = analyze_parcel_intel(prop, vworld_key=vworld_key)
    intel["usage_matrix"] = compute_usage_permit_matrix(prop, intel)
    report_res = generate_multidimensional_ai_report(prop, intel, vworld_key=vworld_key)
    report_res["parcel_intel"] = intel
    return report_res


class PropertyAskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=600)
    history: list[dict[str, str]] = Field(default_factory=list)


@app.post("/api/properties/{prop_id}/ask-ai")
async def api_property_ask_ai(prop_id: int, payload: PropertyAskRequest) -> dict[str, Any]:
    """Interactive contextual Q&A about a specific property (permits, max profit, traps, bidding)."""
    from backend.parcel_intel import answer_property_question

    prop = get_property(prop_id)
    if not prop:
        raise HTTPException(status_code=404, detail="물건을 찾을 수 없습니다.")
    vworld_key = _get_effective_key("vworld_api_key", "VWORLD_API_KEY")
    return await asyncio.to_thread(
        answer_property_question,
        prop,
        payload.question,
        None,
        payload.history,
        vworld_key=vworld_key,
    )


@app.get("/api/map/cadastral-ownership")
def api_map_cadastral_ownership(
    lat: float = Query(...),
    lng: float = Query(...),
    pnu: str = Query(default=""),
    refresh: bool = Query(default=False),
) -> dict[str, Any]:
    """Missgo-style map overlay: cadastral parcels tagged with state/public/private road ownership + urban planned roads."""
    from backend.parcel_intel import get_cadastral_ownership_geojson

    vworld_key = _get_effective_key("vworld_api_key", "VWORLD_API_KEY")
    return get_cadastral_ownership_geojson(lat, lng, subject_pnu=pnu, vworld_key=vworld_key, force_refresh=refresh)


@app.get("/api/enricher/status")
def api_enricher_status() -> dict[str, Any]:
    from backend.bg_enricher import get_bg_enricher_status

    return get_bg_enricher_status()


@app.post("/api/enricher/start")
def api_enricher_start(
    batch_size: int = Query(default=40, ge=1, le=500),
    delay_sec: float = Query(default=3.5, ge=1.5, le=15.0),
    region: str = Query(default=""),
) -> dict[str, Any]:
    from backend.bg_enricher import start_bg_enricher

    try:
        set_setting("auto_enrich_enabled", "1")
    except Exception:
        pass
    return start_bg_enricher(
        batch_size=batch_size,
        delay_sec=delay_sec,
        continuous=True,
        region=region,
        busy_check_fn=lambda: bool(_SYNC_STATE.get("running")),
    )


@app.post("/api/enricher/stop")
def api_enricher_stop() -> dict[str, Any]:
    from backend.bg_enricher import stop_bg_enricher

    try:
        set_setting("auto_enrich_enabled", "0")
    except Exception:
        pass
    return stop_bg_enricher()


if __name__ == "__main__":
    uvicorn.run("backend.main:app", host="127.0.0.1", port=8765, reload=False)
