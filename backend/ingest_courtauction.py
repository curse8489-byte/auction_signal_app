"""Local 0-Won Court Auction (대법원 법원경매정보) Safe Full-Coverage Auto-Collector via Playwright.

Non-Developer Safety Rules:
- ZERO fake/dummy/sample court auction data under any circumstance.
- ZERO CAPTCHA solving or bypass: if CAPTCHA or block is detected, immediately stops
  and reports the exact cause honestly.
- 5 Anti-Block Safety Brakes + Checkpoint Resume (이어받기):
  1. Region/court selector (default: 서울, supports 전국(권역 순차))
  2. Page size maximized to 40 items/page; per-run cap default 200 (hard max 500)
  3. Checkpoint saved per region (court_idx, court_name, page_no) so next run resumes seamlessly
  4. Human-speed random delay (2.5~4.0s between pages/courts) + incremental skip
  5. 6-hour cooldown on scheduled auto-sync + immediate abort on CAPTCHA or 2 consecutive errors
"""

from __future__ import annotations

import json
import logging
import os
import random
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from backend.database import (
    get_setting,
    has_case_number,
    lightweight_update_listing,
    set_setting,
    sweep_unseen_court_listings,
    upsert_property,
)
from backend.gov_apis import auto_enrich_land_road, fetch_vworld_geocode_and_pnu
from backend.ingest_dropbox import REGION_PATTERNS
from backend.pnu_resolver import resolve_pnu
from backend.signal_engine import analyze_property_text

logger = logging.getLogger(__name__)

COURTAUCTION_SEARCH_URL = (
    "https://www.courtauction.go.kr/pgj/index.on?w2xPath=/pgj/ui/pgj100/PGJ151F00.xml"
)
CHROME_PATHS: tuple[str, ...] = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
)
AUTO_SYNC_COOLDOWN_SECONDS = 6 * 3600  # 6 hours
MAX_ITEMS_HARD_CAP = 500
DEFAULT_MAX_ITEMS = 200
PAGE_SIZE_MAX = 40
MIN_HUMAN_DELAY_SEC = 2.5
MAX_HUMAN_DELAY_SEC = 4.0

REGION_TO_COURTS: dict[str, list[str]] = {
    "서울": [
        "서울중앙지방법원",
        "서울동부지방법원",
        "서울서부지방법원",
        "서울남부지방법원",
        "서울북부지방법원",
    ],
    "경기": [
        "수원지방법원",
        "성남지원",
        "의정부지방법원",
        "고양지원",
        "안산지원",
        "안양지원",
        "평택지원",
        "남양주지원",
        "여주지원",
    ],
    "인천": ["인천지방법원", "부천지원"],
    "부산": ["부산지방법원", "부산동부지원", "부산서부지원"],
    "대구": ["대구지방법원", "대구서부지원"],
    "대전": ["대전지방법원"],
    "강원": ["춘천지방법원", "강릉지원", "원주지원"],
    "광주": ["광주지방법원"],
    "울산": ["울산지방법원"],
    "세종": ["대전지방법원"],
    "충북": ["청주지방법원"],
    "충남": ["천안지원", "대전지방법원"],
    "전북": ["전주지방법원"],
    "전남": ["순천지원", "광주지방법원"],
    "경북": ["포항지원", "대구지방법원"],
    "경남": ["창원지방법원"],
    "제주": ["제주지방법원"],
}

_CAPTCHA_RE = re.compile(
    r"보안문자|자동입력방지|captcha|비정상적인\s*접근|접근이\s*차단|일시적으로\s*차단",
    re.IGNORECASE,
)

_GEOCODE_CACHE: dict[str, tuple[float, float, str]] = {}


def _find_chrome_executable() -> str | None:
    for p in CHROME_PATHS:
        if os.path.exists(p):
            return p
    return None


def _safe_int(val: Any) -> int:
    if val is None:
        return 0
    if isinstance(val, (int, float)):
        return int(val)
    digits = "".join(ch for ch in str(val) if ch.isdigit())
    return int(digits) if digits else 0


def _safe_float(val: Any) -> float:
    if val is None:
        return 0.0
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)", str(val).replace(",", ""))
    return float(m.group(1)) if m else 0.0


def _format_date(raw: Any) -> str:
    s = re.sub(r"\D", "", str(raw or ""))
    if len(s) >= 8:
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return ""


def _short_court_name(court_name: str) -> str:
    c = (court_name or "").strip()
    for suffix in ("지방법원", "지원"):
        if c.endswith(suffix) and len(c) > len(suffix):
            c = c[: -len(suffix)]
            break
    return c or "법원"


def _build_composite_case_key(court_name: str, srn_sa_no: str, mul_no: str) -> str:
    short_c = _short_court_name(court_name)
    m = (mul_no or "1").strip() or "1"
    return f"{short_c} {srn_sa_no}({m})"


def _extract_region(address: str, fallback: str = "기타") -> str:
    for reg, pat in REGION_PATTERNS:
        if re.search(pat, address or ""):
            return reg
    return fallback or "기타"


def _normalize_property_type(use_name: str, conv_addr: str, title: str) -> str:
    """Prioritize official court usage name & commercial markers over '아파트' in street/building names."""
    u_use = (use_name or "").strip()
    u_all = f"{u_use} {conv_addr or ''} {title or ''}"

    # 1. Explicit official usage name first (prevents '에스케이아파트 상가동 (상가,오피스텔,근린시설)' -> 아파트!)
    if "임야" in u_use or "임야" in u_all:
        return "임야"
    if any(k in u_use for k in ("전", "답", "과수원", "농지")):
        return "농지"
    if any(k in u_use for k in ("상가", "근린", "점포", "판매시설", "업무시설", "사무실", "근린생활")):
        return "근린상가"
    if "오피스텔" in u_use:
        return "오피스텔"
    if any(k in u_use for k in ("공장", "창고", "지식산업")):
        return "공장/창고"
    if any(k in u_use for k in ("다세대", "연립", "빌라", "도시형생활주택")):
        return "다세대/빌라"
    if any(k in u_use for k in ("단독", "다가구", "근린주택", "주택")):
        return "단독/다가구"
    if any(k in u_use for k in ("아파트", "주상복합")):
        # Even if use_name says 아파트, check if title explicitly says 상가동/근린상가
        if any(k in (title or "") for k in ("상가동", "근린상가", "근린생활시설", "점포")):
            return "근린상가"
        return "아파트"
    if any(k in u_use for k in ("토지", "대지", "잡종지", "도로", "주차장")):
        return "토지"

    # 2. Fallback scan on combined text: commercial/officetel/villa BEFORE 아파트
    if any(k in u_all for k in ("상가동", "근린상가", "근린시설", "근린생활시설", "상가", "점포", "사무실")):
        return "근린상가"
    if "오피스텔" in u_all:
        return "오피스텔"
    for ptype, kws in (
        ("공장/창고", ("공장", "창고", "지식산업")),
        ("다세대/빌라", ("다세대", "연립", "빌라", "도시형생활주택")),
        ("단독/다가구", ("단독", "다가구", "근린주택", "주택")),
        ("아파트", ("아파트", "주상복합")),
        ("토지", ("토지", "대지", "잡종지", "도로", "주차장")),
    ):
        if any(k in u_all for k in kws):
            return ptype
    return u_use or "부동산"


def repair_misclassified_property_types(db_path: Path | None = None) -> int:
    """One-time/safe DB repair for commercial units inside apartment complexes misclassified as 아파트."""
    from backend.database import _connect

    conn = _connect(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, title, address, property_type
              FROM properties
             WHERE property_type = '아파트'
               AND (
                   title LIKE '%상가%' OR title LIKE '%근린%' OR title LIKE '%점포%'
                   OR title LIKE '%사무실%' OR address LIKE '%상가동%'
                   OR title LIKE '%(오피스텔)%'
               )
            """
        ).fetchall()
        fixed = 0
        for r in rows:
            t = str(r["title"] or "")
            a = str(r["address"] or "")
            new_type = "근린상가"
            if "(오피스텔)" in t and not any(k in f"{t} {a}" for k in ("상가", "근린", "점포")):
                new_type = "오피스텔"
            conn.execute("UPDATE properties SET property_type = ? WHERE id = ?", (new_type, r["id"]))
            fixed += 1
        conn.commit()
        return fixed
    finally:
        conn.close()


def _parse_areas(conv_addr: str, area_list: str, min_area: Any) -> tuple[float, float]:
    """Extract (land_m2, building_m2) from courtauction convAddr / areaList."""
    land_m2 = 0.0
    bldg_m2 = 0.0
    text = f"{conv_addr or ''} {area_list or ''}"
    m_land = re.search(
        r"(?:토지|대지권|대\s*|임야\s*|전\s*|답\s*)[^0-9]{0,12}([0-9,]+(?:\.[0-9]+)?)\s*㎡",
        text,
    )
    if m_land:
        land_m2 = _safe_float(m_land.group(1))
    m_bldg = re.search(
        r"(?:건물|전유|전용|철근콘크리트|시멘트벽돌|조적조)[^0-9]{0,20}([0-9,]+(?:\.[0-9]+)?)\s*㎡",
        text,
    )
    if m_bldg:
        bldg_m2 = _safe_float(m_bldg.group(1))
    if land_m2 == 0.0 and bldg_m2 == 0.0:
        fallback = _safe_float(area_list) or _safe_float(min_area)
        if any(k in text for k in ("건물", "아파트", "다세대", "오피스텔", "상가", "주택")):
            bldg_m2 = fallback
        else:
            land_m2 = fallback
    return land_m2, bldg_m2


def _parse_regions_arg(regions: list[str] | str | None) -> list[str]:
    if regions is None:
        return ["서울"]
    if isinstance(regions, str):
        parts = [r.strip() for r in regions.split(",") if r.strip()]
        return parts or ["서울"]
    cleaned = [str(r).strip() for r in regions if str(r).strip()]
    return cleaned or ["서울"]


def _resolve_courts(region_list: list[str]) -> list[str]:
    courts: list[str] = []
    if any(r in ("전국", "전국(권역 순차)", "전체") for r in region_list):
        for reg_courts in REGION_TO_COURTS.values():
            for c in reg_courts:
                if c not in courts:
                    courts.append(c)
        return courts
    for reg in region_list:
        if reg in REGION_TO_COURTS:
            for c in REGION_TO_COURTS[reg]:
                if c not in courts:
                    courts.append(c)
        elif "법원" in reg or "지원" in reg:
            if reg not in courts:
                courts.append(reg)
    return courts or list(REGION_TO_COURTS["서울"])


def _checkpoint_key(region_list: list[str]) -> str:
    norm = ",".join(region_list)
    return f"courtauction_cp_{norm}"


def get_checkpoint(regions: list[str] | str | None, db_path: Path | None = None) -> dict[str, Any]:
    region_list = _parse_regions_arg(regions)
    raw = (get_setting(_checkpoint_key(region_list), "", db_path=db_path) or "").strip()
    if raw:
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    return {"court_idx": 0, "court_name": "", "page_no": 1, "total_cnt": 0}


def save_checkpoint(
    regions: list[str] | str | None,
    *,
    court_idx: int,
    court_name: str,
    page_no: int,
    total_cnt: int = 0,
    db_path: Path | None = None,
) -> dict[str, Any]:
    region_list = _parse_regions_arg(regions)
    cp = {
        "court_idx": int(court_idx),
        "court_name": str(court_name or ""),
        "page_no": max(1, int(page_no)),
        "total_cnt": int(total_cnt or 0),
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    set_setting(_checkpoint_key(region_list), json.dumps(cp, ensure_ascii=False), db_path=db_path)
    return cp


def can_run_auto_sync(db_path: Path | None = None) -> tuple[bool, int]:
    """Return (allowed, remaining_seconds) for 6-hour auto-sync cooldown."""
    raw = (get_setting("courtauction_last_auto_sync_ts", "", db_path=db_path) or "").strip()
    if not raw:
        return True, 0
    try:
        last_ts = float(raw)
    except ValueError:
        return True, 0
    elapsed = time.time() - last_ts
    if elapsed >= AUTO_SYNC_COOLDOWN_SECONDS:
        return True, 0
    return False, int(AUTO_SYNC_COOLDOWN_SECONDS - elapsed)


def _navigate_to_page(page: Any, target_page: int) -> bool:
    """Click through WebSquare pagination to reach target_page (>= 2)."""
    if target_page <= 1:
        return True
    for _ in range(15):
        state = page.evaluate(
            """(tp) => {
                const pi = window.mf_wfm_mainFrame_dma_pageInfo ? window.mf_wfm_mainFrame_dma_pageInfo.getJSON() : {};
                const cur = Number(pi.pageNo || 1);
                if (cur === tp) return {arrived: true, cur};
                const links = Array.from(document.querySelectorAll('.w2pageList a, [id*="pgl_"] a, .w2pageList_label'));
                const exact = links.find(a => (a.innerText || '').trim() === String(tp));
                if (exact) {
                    exact.click();
                    return {arrived: false, clicked: 'exact', cur};
                }
                const nextBtn = document.querySelector('[id*="pgl_"][id*="next_btn"], .w2pageList_next_btn, a[title*="다음"]');
                if (nextBtn && !nextBtn.classList.contains('w2pageList_disabled')) {
                    nextBtn.click();
                    return {arrived: false, clicked: 'next', cur};
                }
                return {arrived: false, clicked: null, cur};
            }""",
            target_page,
        )
        if state.get("arrived"):
            return True
        if not state.get("clicked"):
            return False
        time.sleep(random.uniform(MIN_HUMAN_DELAY_SEC, MAX_HUMAN_DELAY_SEC))
        # Confirm pageNo changed
        cur_after = page.evaluate(
            "() => Number((window.mf_wfm_mainFrame_dma_pageInfo && window.mf_wfm_mainFrame_dma_pageInfo.getJSON().pageNo) || 1)"
        )
        if cur_after == target_page:
            return True
    return False


def sync_courtauction_playwright(
    regions: list[str] | str | None = None,
    max_items: int = DEFAULT_MAX_ITEMS,
    is_scheduled: bool = False,
    reset_checkpoint: bool = False,
    stop_event: Any | None = None,
    db_path: Path | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Safely collect real ongoing court auction items with 40/page + checkpoint resume.

    Strictly ZERO fake/dummy data. Enforces 5 anti-block safety brakes.
    """
    t_start = time.time()

    if is_scheduled:
        allowed, rem_sec = can_run_auto_sync(db_path=db_path)
        if not allowed:
            rem_min = max(1, rem_sec // 60)
            msg = f"대법원 자동수집 쿨다운 대기 중 (다음 실행까지 약 {rem_min}분 남음, 6시간 안전 간격)."
            return {
                "ok": True,
                "skipped_cooldown": True,
                "imported": 0,
                "skipped": 0,
                "blocked": False,
                "errors": [],
                "samples": [],
                "message": msg,
            }

    region_list = _parse_regions_arg(regions)
    courts = _resolve_courts(region_list)
    cap = max(5, min(MAX_ITEMS_HARD_CAP, int(max_items or DEFAULT_MAX_ITEMS)))
    vworld_key = (
        get_setting("vworld_api_key", "", db_path=db_path)
        or os.getenv("VWORLD_API_KEY", "")
        or ""
    ).strip()

    cp = (
        {"court_idx": 0, "court_name": "", "page_no": 1, "total_cnt": 0}
        if reset_checkpoint
        else get_checkpoint(region_list, db_path=db_path)
    )
    start_court_idx = int(cp.get("court_idx") or 0)
    if start_court_idx < 0 or start_court_idx >= len(courts):
        start_court_idx = 0
        start_page_no = 1
    else:
        start_page_no = max(1, int(cp.get("page_no") or 1))

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        msg = f"Playwright 패키지가 설치되어 있지 않아 대법원 자동 수집을 실행할 수 없습니다: {exc}"
        return {
            "ok": False,
            "imported": 0,
            "skipped": 0,
            "blocked": False,
            "errors": [msg],
            "samples": [],
            "message": msg,
        }

    chrome_exe = _find_chrome_executable()
    imported = 0
    skipped = 0
    updated_existing = 0
    swept_closed = 0
    full_swept_courts: list[str] = []
    road_enriched = 0
    errors: list[str] = []
    samples: list[dict[str, Any]] = []
    consecutive_errors = 0
    blocked = False
    block_reason = ""
    last_court_name = courts[start_court_idx]
    last_page_no = start_page_no
    saved_cp: dict[str, Any] = dict(cp)

    if progress_cb:
        progress_cb(
            f"대법원 안전 전수수집 시작: {', '.join(region_list)} / 최대 {cap}건 "
            f"(이어받기: {courts[start_court_idx]} {start_page_no}페이지부터)"
        )

    try:
        with sync_playwright() as p:
            launch_kwargs: dict[str, Any] = {
                "headless": True,
                "args": ["--no-sandbox", "--disable-gpu"],
            }
            if chrome_exe:
                launch_kwargs["executable_path"] = chrome_exe
            browser = p.chromium.launch(**launch_kwargs)
            ctx = browser.new_context(
                viewport={"width": 1440, "height": 900},
                locale="ko-KR",
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                ),
            )

            reached_cap = False
            paused_by_user = False
            region_completed = False
            court_totals: dict[str, int] = {}
            for idx_court in range(start_court_idx, len(courts)):
                if stop_event is not None and stop_event.is_set():
                    paused_by_user = True
                    break
                if imported >= cap or blocked:
                    reached_cap = imported >= cap
                    break

                court_name = courts[idx_court]
                last_court_name = court_name
                cur_page_start = start_page_no if idx_court == start_court_idx else 1
                court_sweep_started_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                court_seen_count = 0
                court_had_error = False

                if idx_court > start_court_idx:
                    delay = random.uniform(MIN_HUMAN_DELAY_SEC, MAX_HUMAN_DELAY_SEC)
                    if progress_cb:
                        progress_cb(
                            f"대법원 안전 대기({delay:.1f}초) 후 [{court_name}] 이동... (신규 {imported}건 / 기존 {skipped}건)"
                        )
                    time.sleep(delay)

                page = ctx.new_page()
                page.on("dialog", lambda d: d.accept())
                try:
                    if progress_cb:
                        progress_cb(f"대법원 [{court_name}] {cur_page_start}페이지 조회 중...")

                    resp = page.goto(
                        COURTAUCTION_SEARCH_URL,
                        wait_until="networkidle",
                        timeout=30000,
                    )
                    status_code = resp.status if resp else 0
                    if status_code in (403, 429, 503):
                        consecutive_errors += 1
                        errors.append(f"[{court_name}] HTTP {status_code} 응답 제한 감지")
                        if status_code in (403, 429) or consecutive_errors >= 2:
                            blocked = True
                            block_reason = f"대법원 서버 접근 제한(HTTP {status_code}) 감지 — 안전 중단"
                            break
                        continue

                    body_text = page.evaluate("() => (document.body && document.body.innerText) || ''")
                    if _CAPTCHA_RE.search(body_text):
                        blocked = True
                        block_reason = "대법원 보안문자(CAPTCHA) 또는 접근 제한 감지 — 즉시 중단"
                        errors.append(block_reason)
                        break

                    try:
                        page.wait_for_function(
                            """() => {
                                const sel = document.querySelector('#mf_wfm_mainFrame_sbx_rletCortOfc');
                                return Boolean(sel && sel.options && sel.options.length > 5);
                            }""",
                            timeout=15000,
                        )
                    except Exception:
                        pass

                    has_opt = page.evaluate(
                        """(cn) => {
                            const sel = document.querySelector('#mf_wfm_mainFrame_sbx_rletCortOfc');
                            if (!sel) return false;
                            return Array.from(sel.options).some(o => (o.text || '').trim() === cn || (o.value || '').trim() === cn);
                        }""",
                        court_name,
                    )
                    if not has_opt:
                        errors.append(f"[{court_name}] 법원 항목 미발견 — 건너뜀")
                        continue

                    page.select_option("#mf_wfm_mainFrame_sbx_rletCortOfc", label=court_name)
                    time.sleep(random.uniform(0.6, 1.1))
                    page.locator("#mf_wfm_mainFrame_btn_gdsDtlSrch").click()

                    try:
                        page.wait_for_function(
                            """() => {
                                const dl = window.mf_wfm_mainFrame_dlt_srchResult;
                                if (dl && typeof dl.getAllJSON === 'function' && dl.getAllJSON().length > 0) return true;
                                const txt = (document.body && document.body.innerText) || '';
                                return txt.includes('총 물건수0건') || txt.includes('총 물건수 0건');
                            }""",
                            timeout=18000,
                        )
                    except Exception:
                        consecutive_errors += 1
                        errors.append(f"[{court_name}] 검색 결과 응답 시간 초과")
                        if consecutive_errors >= 2:
                            blocked = True
                            block_reason = "대법원 검색 응답 오류가 2회 연속 발생하여 즉시 중단했습니다."
                            break
                        continue

                    # Maximize page size to 40 items/page!
                    try:
                        if page.locator("#mf_wfm_mainFrame_sbx_pageSize").count() > 0:
                            page.select_option("#mf_wfm_mainFrame_sbx_pageSize", str(PAGE_SIZE_MAX))
                            time.sleep(random.uniform(2.2, 3.0))
                    except Exception:
                        pass

                    page_info = page.evaluate(
                        "() => window.mf_wfm_mainFrame_dma_pageInfo ? window.mf_wfm_mainFrame_dma_pageInfo.getJSON() : {}"
                    )
                    total_cnt = _safe_int(page_info.get("totalCnt")) or _safe_int(
                        page_info.get("groupTotalCount")
                    )
                    if total_cnt > 0:
                        court_totals[court_name] = total_cnt
                    total_pages = max(1, (total_cnt + PAGE_SIZE_MAX - 1) // PAGE_SIZE_MAX) if total_cnt > 0 else 1

                    if cur_page_start > total_pages:
                        # This court is already done; advance to next court
                        next_idx = idx_court + 1 if idx_court + 1 < len(courts) else 0
                        saved_cp = save_checkpoint(
                            region_list,
                            court_idx=next_idx,
                            court_name=courts[next_idx],
                            page_no=1,
                            total_cnt=total_cnt,
                            db_path=db_path,
                        )
                        continue

                    if cur_page_start > 1:
                        if not _navigate_to_page(page, cur_page_start):
                            next_idx = idx_court + 1 if idx_court + 1 < len(courts) else 0
                            saved_cp = save_checkpoint(
                                region_list,
                                court_idx=next_idx,
                                court_name=courts[next_idx],
                                page_no=1,
                                total_cnt=total_cnt,
                                db_path=db_path,
                            )
                            continue

                    court_finished = True
                    for page_num in range(cur_page_start, total_pages + 1):
                        if stop_event is not None and stop_event.is_set():
                            paused_by_user = True
                            court_finished = False
                            break
                        if imported >= cap or blocked:
                            court_finished = False
                            break

                        last_page_no = page_num
                        if page_num > cur_page_start:
                            if not _navigate_to_page(page, page_num):
                                break

                        post_text = page.evaluate(
                            "() => (document.body && document.body.innerText) || ''"
                        )
                        if _CAPTCHA_RE.search(post_text):
                            blocked = True
                            block_reason = "대법원 결과 페이지에서 보안문자(CAPTCHA) 감지 — 즉시 중단"
                            errors.append(block_reason)
                            court_finished = False
                            break

                        raw_rows: list[dict[str, Any]] = page.evaluate(
                            """() => {
                                const dl = window.mf_wfm_mainFrame_dlt_srchResult;
                                if (!dl || typeof dl.getAllJSON !== 'function') return [];
                                return dl.getAllJSON() || [];
                            }"""
                        )
                        if not raw_rows:
                            break

                        consecutive_errors = 0
                        seen_in_page: set[str] = set()

                        for row in raw_rows:
                            if imported >= cap:
                                court_finished = False
                                break
                            if not isinstance(row, dict):
                                continue

                            srn_sa_no = str(row.get("srnSaNo") or "").strip()
                            if not srn_sa_no:
                                m_cs = re.search(r"(\d{4}타경\d+)", str(row.get("printCsNo") or ""))
                                srn_sa_no = m_cs.group(1) if m_cs else ""
                            if not srn_sa_no:
                                continue

                            # Skip non-real-estate movables (자동차, 중기, 선박, 항공기, 사용본거지, 선적항, 동력선 등)
                            from backend.database import is_non_real_estate as _is_non_re
                            _usg_chk = str(row.get("usgNm") or row.get("dspslUsgNm") or "").strip()
                            _addr_chk = str(row.get("printSt") or "").strip()
                            _conv_chk = f"{_addr_chk} {row.get('convAddr') or ''} {row.get('buldNm') or ''}".strip()
                            if _is_non_re(_usg_chk, _addr_chk, _conv_chk):
                                continue

                            jiwon = str(row.get("jiwonNm") or court_name).strip()
                            mul_no = str(row.get("maemulSer") or "1").strip() or "1"
                            composite_key = _build_composite_case_key(jiwon, srn_sa_no, mul_no)
                            if composite_key in seen_in_page:
                                continue
                            seen_in_page.add(composite_key)

                            legacy_key = (
                                f"{srn_sa_no}({mul_no})"
                                if mul_no != "1" and f"({mul_no})" not in srn_sa_no
                                else srn_sa_no
                            )

                            # Parse latest status, prices, fail_count, sale_date from list JSON (0 extra network calls!)
                            appraisal = _safe_int(row.get("gamevalAmt"))
                            min_price = _safe_int(row.get("notifyMinmaePrice1")) or _safe_int(
                                row.get("minmaePrice")
                            )
                            fail_cnt = _safe_int(row.get("yuchalCnt"))
                            sale_date = _format_date(row.get("maeGiil"))
                            mul_stat_raw = f"{row.get('mulStatcd') or ''} {row.get('jinstatCd') or ''} {row.get('auctnDxdyRsltNm') or ''} {row.get('mulBigo') or ''}"
                            is_closed_row = bool(
                                re.search(r"낙찰|매각허가|대금납부|취하|기각|취소|종결|정지|001|003|005|006|007", str(row.get("auctnDxdyRsltNm") or ""))
                                or str(row.get("mulStatcd") or "") in ("02", "03", "04", "05", "06", "07")
                            )
                            latest_status = "낙찰/종결" if is_closed_row else ("신건" if fail_cnt == 0 else "진행중")
                            now_seen_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                            court_seen_count += 1

                            # Lightweight UPSERT for already-stored listings (NO Skip! Updates price/date/status/last_seen_at with 0 extra HTTP requests)
                            matched_existing_key = (
                                composite_key
                                if has_case_number(composite_key, db_path=db_path)
                                else (legacy_key if has_case_number(legacy_key, db_path=db_path) else "")
                            )
                            if matched_existing_key:
                                lightweight_update_listing(
                                    matched_existing_key,
                                    min_price=min_price,
                                    appraisal_price=appraisal,
                                    fail_count=fail_cnt,
                                    sale_date=sale_date,
                                    status=latest_status,
                                    last_seen_at=now_seen_iso,
                                    db_path=db_path,
                                )
                                updated_existing += 1
                                skipped += 1
                                continue

                            jp_dept = str(row.get("jpDeptNm") or "").strip()
                            address = re.sub(r"\s+", " ", str(row.get("printSt") or "").strip())
                            if not address:
                                parts = [
                                    str(row.get("hjguSido") or "").strip(),
                                    str(row.get("hjguSigu") or "").strip(),
                                    str(row.get("hjguDong") or "").strip(),
                                    str(row.get("daepyoLotno") or "").strip(),
                                ]
                                address = " ".join(x for x in parts if x)
                            if not address:
                                continue

                            conv_addr = str(row.get("convAddr") or "").strip()
                            use_name = str(row.get("dspslUsgNm") or "").strip()
                            bigo = re.sub(r"<!--.*?-->", "", str(row.get("mulBigo") or ""), flags=re.DOTALL).strip()
                            buld_nm = str(row.get("buldNm") or "").strip()
                            jimok = str(row.get("jimokList") or "").strip()
                            land_m2, bldg_m2 = _parse_areas(
                                conv_addr,
                                str(row.get("areaList") or ""),
                                row.get("minArea"),
                            )

                            title_parts = [address]
                            if buld_nm and buld_nm not in address:
                                title_parts.append(buld_nm)
                            if use_name:
                                title_parts.append(f"({use_name})")
                            title = " ".join(title_parts).strip()

                            ptype = _normalize_property_type(use_name, conv_addr, title)
                            region = _extract_region(
                                address, fallback=region_list[0] if region_list else "기타"
                            )

                            # Fast cached VWorld geocode (zero fake City Hall fallback!)
                            lat, lng, pnu, coord_verified = 0.0, 0.0, "", 0
                            if vworld_key:
                                cached_geo = _GEOCODE_CACHE.get(address)
                                if cached_geo is not None:
                                    lat, lng, pnu = cached_geo
                                    coord_verified = 1 if (lat > 30.0 and lng > 120.0) else 0
                                else:
                                    geo = fetch_vworld_geocode_and_pnu(address, vworld_key)
                                    if geo.get("ok"):
                                        lat = float(geo.get("lat") or 0.0)
                                        lng = float(geo.get("lng") or 0.0)
                                        pnu = str(geo.get("pnu") or "")
                                        coord_verified = 1 if (lat > 30.0 and lng > 120.0) else 0
                                    _GEOCODE_CACHE[address] = (lat, lng, pnu)

                            # Fast 2-stage: ONLY query VWorld road access for land/imya/farmland
                            if ptype in ("임야", "토지", "농지") and vworld_key:
                                road_info = auto_enrich_land_road(address, pnu, ptype, vworld_key)
                                pnu = road_info["pnu"] or pnu or resolve_pnu(address)
                                road_status = road_info["road_status"]
                                road_side_raw = road_info["road_side_raw"]
                                has_road = road_info["has_road_access"]
                                farmland_cert = road_info["farmland_cert_required"]
                                if road_status and road_status != "정보 미기재":
                                    road_enriched += 1
                            else:
                                pnu = pnu or resolve_pnu(address)
                                road_status = "정보 미기재"
                                road_side_raw = ""
                                has_road = -1
                                farmland_cert = -1

                            court_meta = {
                                "boCd": str(row.get("boCd") or ""),
                                "jiwonNm": jiwon,
                                "saNo": str(row.get("saNo") or ""),
                                "srnSaNo": srn_sa_no,
                                "maemulSer": mul_no,
                                "docid": str(row.get("docid") or ""),
                                "jpDeptNm": jp_dept,
                                "maePlace": str(row.get("maePlace") or ""),
                                "convAddr": conv_addr,
                            }

                            maejibun = str(row.get("MAEJIBUN") or "").strip()
                            jibun_line = f"\n매각지분: {maejibun} (지분매각)" if maejibun else ""
                            raw_text = (
                                f"[대법원 법원경매 실데이터 (courtauction.go.kr 로컬 안전수집)]\n"
                                f"관할법원: {jiwon} {jp_dept}\n"
                                f"사건번호: {srn_sa_no} (물건번호 {mul_no})\n"
                                f"소재지: {address}\n"
                                f"내역: {conv_addr or use_name} / 지목: {jimok or '기재없음'}{jibun_line}\n"
                                f"물건종류: {use_name or ptype}\n"
                                f"면적: 토지 {land_m2}㎡ / 건물 {bldg_m2}㎡\n"
                                f"감정가: {appraisal:,}원 / 최저가: {min_price:,}원 / 유찰: {fail_cnt}회 / 매각기일: {sale_date}\n"
                                f"비고/특수권리: {bigo or '기재 없음'}"
                            )

                            meta = {
                                "title": title,
                                "region": region,
                                "property_type": ptype,
                                "appraisal_price": appraisal,
                                "min_price": min_price,
                                "fail_count": fail_cnt,
                                "road_status": road_status,
                            }
                            analysis = analyze_property_text(raw_text, metadata=meta, use_gemini=False)
                            is_share = (
                                1
                                if (
                                    bool(maejibun)
                                    or "지분" in title
                                    or "지분" in bigo
                                    or "지분" in conv_addr
                                    or any("지분" in str(r) for r in (analysis.get("special_rights") or []))
                                )
                                else 0
                            )

                            record = {
                                "case_number": composite_key,
                                "source": "대법원경매",
                                "title": title,
                                "region": region,
                                "address": address,
                                "property_type": ptype,
                                "appraisal_price": appraisal,
                                "min_price": min_price,
                                "fail_count": fail_cnt,
                                "court_name": f"{jiwon} {jp_dept}".strip(),
                                "sale_date": sale_date,
                                "land_area_m2": land_m2,
                                "building_area_m2": bldg_m2,
                                "status": latest_status,
                                "last_seen_at": now_seen_iso,
                                "is_share": is_share,
                                "lat": lat,
                                "lng": lng,
                                "coord_verified": coord_verified,
                                "pnu": pnu,
                                "road_status": road_status,
                                "road_side_raw": road_side_raw,
                                "has_road_access": has_road,
                                "farmland_cert_required": farmland_cert,
                                "asset_category": "부동산",
                                "court_meta_json": court_meta,
                                "raw_text": raw_text,
                                "source_file": "courtauction_playwright",
                                **analysis,
                            }
                            upsert_property(record, db_path=db_path)
                            imported += 1
                            if len(samples) < 5:
                                samples.append(
                                    {
                                        "court_name": jiwon,
                                        "case_number": composite_key,
                                        "address": address,
                                        "property_type": ptype,
                                        "appraisal_price": appraisal,
                                        "min_price": min_price,
                                        "sale_date": sale_date,
                                        "road_status": road_status,
                                    }
                                )

                        # Save checkpoint after every completed page
                        if imported >= cap:
                            next_p = page_num + 1 if page_num < total_pages else 1
                            next_ci = idx_court if page_num < total_pages else (
                                idx_court + 1 if idx_court + 1 < len(courts) else 0
                            )
                            saved_cp = save_checkpoint(
                                region_list,
                                court_idx=next_ci,
                                court_name=courts[next_ci],
                                page_no=next_p,
                                total_cnt=total_cnt,
                                db_path=db_path,
                            )
                            reached_cap = True
                            break
                        else:
                            saved_cp = save_checkpoint(
                                region_list,
                                court_idx=idx_court,
                                court_name=court_name,
                                page_no=page_num + 1,
                                total_cnt=total_cnt,
                                db_path=db_path,
                            )

                        if progress_cb:
                            progress_cb(
                                f"대법원 [{court_name}] {page_num}/{total_pages}p 완료 — 신규 {imported}건 / 기존 {skipped}건"
                            )

                    # Safe Sweep Lock: ONLY sweep unseen rows when this single court completed
                    # 100% from page 1..last with 0 errors, no CAPTCHA, no user pause, no cap break!
                    court_full_sweep_ok = (
                        cur_page_start == 1
                        and court_finished
                        and not blocked
                        and not reached_cap
                        and not paused_by_user
                        and not court_had_error
                        and court_seen_count > 0
                    )
                    if court_full_sweep_ok:
                        swept_n = sweep_unseen_court_listings(
                            court_name,
                            court_sweep_started_at,
                            db_path=db_path,
                        )
                        swept_closed += swept_n
                        full_swept_courts.append(court_name)
                        if progress_cb:
                            progress_cb(
                                f"대법원 [{court_name}] 100% 완주 Safe Sweep 완료: 목록제외(낙찰·취하·기일변경) {swept_n}건 정리"
                            )

                    if court_finished and not blocked and not reached_cap and not paused_by_user:
                        is_last_court = (idx_court + 1 >= len(courts))
                        if is_last_court:
                            region_completed = True
                        next_ci = 0 if is_last_court else idx_court + 1
                        saved_cp = save_checkpoint(
                            region_list,
                            court_idx=next_ci,
                            court_name=courts[next_ci],
                            page_no=1,
                            total_cnt=total_cnt,
                            db_path=db_path,
                        )

                except Exception as exc:
                    court_had_error = True
                    consecutive_errors += 1
                    err_str = f"[{court_name}] 수집 오류: {exc}"
                    logger.warning(err_str)
                    errors.append(err_str)
                    if consecutive_errors >= 2:
                        blocked = True
                        block_reason = f"대법원 수집 오류 2회 연속 발생 — 즉시 중단: {exc}"
                        break
                finally:
                    try:
                        page.close()
                    except Exception:
                        pass

            browser.close()
    except Exception as exc:
        err_msg = f"Playwright 브라우저 실행 오류: {exc}"
        logger.exception(err_msg)
        errors.append(err_msg)
        return {
            "ok": False,
            "imported": imported,
            "skipped": skipped,
            "road_enriched": road_enriched,
            "blocked": blocked,
            "block_reason": block_reason or err_msg,
            "checkpoint": saved_cp,
            "elapsed_sec": round(time.time() - t_start, 1),
            "errors": errors,
            "samples": samples,
            "message": err_msg,
        }

    if is_scheduled or imported > 0:
        try:
            set_setting("courtauction_last_auto_sync_ts", str(time.time()), db_path=db_path)
        except Exception:
            pass

    elapsed_sec = round(time.time() - t_start, 1)
    next_resume_txt = f"다음 이어받기: {saved_cp.get('court_name', '')} {saved_cp.get('page_no', 1)}p"
    if blocked:
        msg = f"대법원 안전 중단({block_reason}) — 신규 {imported}건 / 기존 {updated_existing}건 최신화 ({next_resume_txt})"
    else:
        sweep_txt = f" · 미출현 {swept_closed}건 자동 종결" if swept_closed else ""
        msg = (
            f"대법원 안전 전수수집 완료({elapsed_sec}초): "
            f"신규 {imported}건 등록, 기존 {updated_existing}건 최신화{sweep_txt} (도로보강 {road_enriched}건 · {next_resume_txt})"
        )

    return {
        "ok": not blocked or imported > 0 or updated_existing > 0,
        "imported": imported,
        "updated_existing": updated_existing,
        "skipped": skipped,
        "swept_closed": swept_closed,
        "full_swept_courts": full_swept_courts,
        "road_enriched": road_enriched,
        "blocked": blocked,
        "paused": paused_by_user,
        "region_completed": region_completed,
        "block_reason": block_reason,
        "regions": region_list,
        "court_totals": court_totals,
        "last_court": last_court_name,
        "last_page": last_page_no,
        "checkpoint": saved_cp,
        "elapsed_sec": elapsed_sec,
        "errors": errors,
        "samples": samples,
        "message": msg,
    }


def sync_courtauction_continuous(
    regions: list[str] | str | None = None,
    batch_size: int = DEFAULT_MAX_ITEMS,
    rest_seconds: int = 35,
    max_batches: int = 25,
    stop_event: Any | None = None,
    db_path: Path | None = None,
    progress_cb: Callable[[str], None] | None = None,
    status_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Continuously run safe checkpoint batches with 30~60s rest until 100% of region/nation completes."""
    t0 = time.time()
    region_list = _parse_regions_arg(regions)
    region_label = ",".join(region_list)
    total_imported = 0
    total_skipped = 0
    batches_run = 0
    known_court_totals: dict[str, int] = {}
    last_res: dict[str, Any] = {}
    stopped_reason = ""

    for batch_num in range(1, max(1, int(max_batches)) + 1):
        if stop_event is not None and stop_event.is_set():
            stopped_reason = "사용자 일시정지"
            break

        batches_run = batch_num
        if progress_cb:
            progress_cb(
                f"[{region_label} 전체 자동 채우기] 배치 #{batch_num} 실행 중... (누적 신규 {total_imported}건)"
            )

        def _inner_cb(msg: str) -> None:
            if progress_cb:
                est_total = sum(known_court_totals.values())
                prefix = (
                    f"[{region_label} 배치 #{batch_num} · 예상 {est_total:,}건 중 누적 +{total_imported}건] "
                    if est_total > 0
                    else f"[{region_label} 배치 #{batch_num} · 누적 +{total_imported}건] "
                )
                progress_cb(prefix + msg)

        res = sync_courtauction_playwright(
            regions=region_list,
            max_items=batch_size,
            is_scheduled=False,
            reset_checkpoint=False,
            stop_event=stop_event,
            db_path=db_path,
            progress_cb=_inner_cb,
        )
        last_res = res
        total_imported += int(res.get("imported") or 0)
        total_skipped += int(res.get("skipped") or 0)
        for cn, tc in (res.get("court_totals") or {}).items():
            if tc > 0:
                known_court_totals[cn] = tc

        est_total = sum(known_court_totals.values())
        if status_cb:
            status_cb(
                {
                    "batch_num": batch_num,
                    "region_label": region_label,
                    "region_total_est": est_total,
                    "batch_imported": total_imported,
                    "batch_skipped": total_skipped,
                    "checkpoint": res.get("checkpoint") or {},
                }
            )

        if res.get("blocked"):
            stopped_reason = res.get("block_reason") or "보안문자/연속오류 안전 중단"
            break
        if res.get("paused") or (stop_event is not None and stop_event.is_set()):
            stopped_reason = "사용자 일시정지"
            break
        if res.get("region_completed"):
            stopped_reason = "선택 지역 전체 100% 완주"
            break
        if batch_num >= max_batches:
            stopped_reason = f"최대 연속 배치({max_batches}회) 도달"
            break

        # Safe rest between batches (30~60s), interruptible every 0.5s by stop_event
        safe_rest = max(5, min(60, int(rest_seconds)))
        for rem in range(safe_rest, 0, -1):
            if stop_event is not None and stop_event.is_set():
                stopped_reason = "사용자 일시정지"
                break
            if progress_cb and (rem == safe_rest or rem % 5 == 0):
                est_txt = f"예상 {est_total:,}건 중 " if est_total > 0 else ""
                progress_cb(
                    f"[{region_label} 전체 자동 채우기] 배치 #{batch_num} 완료 ({est_txt}누적 신규 {total_imported}건) · "
                    f"IP 보호 휴식 {rem}초 후 배치 #{batch_num + 1} 자동 이어받기..."
                )
            time.sleep(1.0)
        if stopped_reason == "사용자 일시정지":
            break

    elapsed = round(time.time() - t0, 1)
    est_total = sum(known_court_totals.values())
    cp = last_res.get("checkpoint") or {}
    msg = (
        f"[{region_label} 연속 자동 채우기 종료: {stopped_reason}] "
        f"총 {batches_run}배치 · 누적 신규 {total_imported}건 · 기존 {total_skipped}건 · {elapsed}초 "
        f"(다음 이어받기: {cp.get('court_name', '')} {cp.get('page_no', 1)}p)"
    )
    return {
        "ok": not last_res.get("blocked") or total_imported > 0,
        "continuous": True,
        "batches_run": batches_run,
        "imported": total_imported,
        "skipped": total_skipped,
        "region_total_est": est_total,
        "court_totals": known_court_totals,
        "stopped_reason": stopped_reason,
        "blocked": bool(last_res.get("blocked")),
        "paused": stopped_reason == "사용자 일시정지",
        "region_completed": stopped_reason == "선택 지역 전체 100% 완주",
        "checkpoint": cp,
        "elapsed_sec": elapsed,
        "message": msg,
    }
