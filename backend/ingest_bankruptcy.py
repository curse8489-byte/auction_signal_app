"""2-Track Bankruptcy & Rehabilitation Asset Collector (파산재산) + DB Repair Engine.

Track A: 대한민국 법원 회생·파산 자산매각 공고게시판
         (https://www.scourt.go.kr/portal/notice/realestate/RealNoticeList.work)
         - Polite 2.1s delay between requests, incremental skip of seen seq_id.
         - Strict non-real-estate rejection (비품, 재고자산, 지적재산권, 프로그램, 저작물, 채권, 주식, 차량, 기계, 유체동산, 노트북 등).
         - Downloads ALL attached PDFs/HWPs (매각공고문, 등기부등본, 감정평가서) into data/bankruptcy_docs/{notice_id}/
           and mirrors into data/docs/bankruptcy_{notice_id}/ for static serving at /media/docs/bankruptcy_{notice_id}/.
         - Extracts text via PyMuPDF (fitz) for PDFs and pure-Python UTF-16LE PrvText parser for HWPs.
         - Parses REAL property address (strictly excluding 파산관재인/변호사/법무사/회생법원 관할/법률사무소 lines!),
           real price (inline + round table), real area (㎡), and real property type.
         - NEVER assigns fake city-hall/court coordinates when a genuine parcel address isn't verified
           (leaves lat=0, lng=0, coord_verified=0 unless geocoded from a verified property address).

Track B: Auto-classifies existing Onbid listings mentioning 파산/파산관재인/파산재단/회생법원/회생채무자
         into source='파산재산' with '온비드 파산공매' tag.

Repair: repair_existing_bankruptcy_records() re-parses and repairs all existing bankruptcy rows in SQLite.
"""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

import requests

from backend.config import DATA_DIR, DB_PATH, DOCS_DIR, ensure_directories
from backend.database import (
    get_setting,
    has_case_number,
    upsert_or_merge_bankruptcy_property,
)
from backend.gov_apis import auto_enrich_land_road, fetch_vworld_geocode_and_pnu
from backend.ingest_dropbox import REGION_PATTERNS
from backend.pnu_resolver import resolve_pnu
from backend.signal_engine import analyze_property_text

SCOURT_LIST_URL = "https://www.scourt.go.kr/portal/notice/realestate/RealNoticeList.work"
SCOURT_VIEW_URL = "https://www.scourt.go.kr/portal/notice/realestate/RealNoticeView.work"
SCOURT_DOWNLOAD_URL = "https://file.scourt.go.kr/AttachDownload"

BANKRUPTCY_DOCS_DIR: Path = DATA_DIR / "bankruptcy_docs"

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "ko-KR,ko;q=0.9",
}
_POLITE_DELAY_SEC = 2.1
_GEMINI_MIN_INTERVAL_SEC = 12.5
_LAST_GEMINI_TS = 0.0
_GEMINI_LOCK = threading.Lock()

BANKRUPTCY_KEYWORDS = ("파산", "파산관재인", "파산재단", "회생법원", "회생채무자")

# Strict non-real-estate rejection keywords
_NON_REAL_ESTATE_KWS = (
    "비품",
    "재고자산",
    "재고",
    "지적재산권",
    "지식재산권",
    "특허권",
    "상표권",
    "디자인권",
    "저작권",
    "저작물",
    "프로그램",
    "소프트웨어",
    "소스코드",
    "게임",
    "도메인",
    "채권",
    "외상매출금",
    "매출채권",
    "대여금",
    "지급명령",
    "주식",
    "비상장주식",
    "출자증권",
    "유가증권",
    "차량",
    "자동차",
    "지게차",
    "선박",
    "항공기",
    "기계",
    "기계기구",
    "유체동산",
    "동산",
    "회원권",
    "영업권",
    "노트북",
    "컴퓨터",
    "집기",
    "신발",
    "의류",
    "포기안내서",
    "환가포기",
    "환가 포기",
)

_STRONG_REAL_ESTATE_TITLE_KWS = (
    "부동산",
    "토지",
    "임야",
    "농지",
    "대지",
    "아파트",
    "오피스텔",
    "상가",
    "근린생활",
    "빌라",
    "다세대",
    "다가구",
    "단독주택",
    "공장",
    "창고",
    "건물",
    "호실",
    "필지",
    "지식산업센터",
    "전원주택",
    "펜션",
    "모텔",
    "숙박",
)

# Lines containing any of these keywords are trustee/lawyer/court offices — NEVER property addresses!
_EXCLUDED_ADDRESS_LINE_KWS = (
    "파산관재인",
    "변호사",
    "법무사",
    "회생법원 관할",
    "지방법원 관할",
    "법률사무소",
    "법무법인",
    "관재인사무실",
    "관재인 사무실",
    "입찰장소",
    "입찰 장소",
    "개찰장소",
    "개찰 장소",
    "접수장소",
    "접수 장소",
    "계약 체결",
    "계약체결",
    "법조빌딩",
    "보관 중인",
    "물류 창고",
    "사업자등록번호",
    "채무자 회사 소유 제품",
)

_ADDRESS_PREFIX_RE = re.compile(
    r"((?:전남광주통합특별시|서울특별시|서울시|서울|부산광역시|부산시|대구광역시|대구시|인천광역시|인천시|"
    r"광주광역시|대전광역시|대전시|울산광역시|세종특별자치시|경기도|경기|강원특별자치도|강원도|"
    r"충청북도|충청남도|전북특별자치도|전라북도|전라남도|경상북도|경상남도|제주특별자치도)"
    r"\s+[가-힣0-9\s\-·(),.]{6,95})"
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _strip_html(raw: str) -> str:
    txt = re.sub(r"<br\s*/?>", "\n", raw or "", flags=re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = html.unescape(txt)
    return re.sub(r"[ \t]+", " ", txt).strip()


def _extract_region(text: str) -> str:
    clean = (text or "").replace("전남광주통합특별시", "전라남도")
    for reg, pat in REGION_PATTERNS:
        if re.search(pat, clean):
            return reg
    return "기타"


def _detect_bankruptcy_doc_type(filename: str, text: str = "") -> str:
    fn = (filename or "").strip()
    head = (text or "")[:1500]
    if "등기" in fn or ("등기사항전부증명" in head and ("갑구" in head or "을구" in head or "표제부" in head)):
        return "등기부등본"
    if "감정평가" in fn or "감정평가서" in head[:400]:
        return "감정평가서"
    if "현황조사" in fn or "현황조사서" in head[:400]:
        return "현황조사서"
    if "매각물건명세" in fn or "재산명세" in fn:
        return "매각물건명세서"
    return "공고문&첨부파일"


def _extract_pdf_text(path: Path) -> str:
    try:
        try:
            import pymupdf as fitz  # type: ignore[import-not-found]
        except ImportError:
            import fitz  # type: ignore[import-not-found]
        doc = fitz.open(str(path))
        texts = [page.get_text("text") or "" for page in doc[:15]]
        doc.close()
        return "\n".join(texts).strip()
    except Exception:
        return ""


def _extract_hwp_text(path: Path) -> str:
    """Pure-Python text extractor for HWP 5.0 (OLE2 PrvText / UTF-16LE Korean text chunks)."""
    try:
        raw = path.read_bytes()
    except OSError:
        return ""

    # 1. Try olefile if installed (reads PrvText stream cleanly)
    try:
        import olefile  # type: ignore[import-not-found]

        ole = olefile.OleFileIO(str(path))
        try:
            if ole.exists("PrvText"):
                txt = ole.openstream("PrvText").read().decode("utf-16le", errors="ignore")
                txt = re.sub(r"\x00+", "", txt).strip()
                if len(txt) >= 15:
                    return txt
        finally:
            ole.close()
    except Exception:
        pass

    # 2. Pure-Python UTF-16LE PrvText stream heuristic (PrvText is stored uncompressed in HWP 5.0!)
    try:
        decoded = raw.decode("utf-16le", errors="ignore")
        chunks = re.findall(r"[가-힣0-9a-zA-Z\s.,\-()/㎡:~·\[\]<>%원]{18,}", decoded)
        cleaned: list[str] = []
        for ch in chunks:
            s = re.sub(r"[ \t]+", " ", ch).strip()
            # Filter out OLE header noise like HwpSummaryInformation / Root Entry
            if any(noise in s for noise in ("HwpSummaryInformation", "Root Entry", "FileHeader", "DocInfo", "BodyText", "BinData")):
                continue
            if re.search(r"[가-힣]{2,}", s):
                cleaned.append(s)
        return "\n".join(cleaned).strip()
    except Exception:
        return ""


def _extract_attachment_text(path: Path) -> str:
    suffix = path.suffix.lower()
    try:
        head = path.read_bytes()[:8]
    except OSError:
        return ""
    if suffix == ".pdf" or head.startswith(b"%PDF"):
        return _extract_pdf_text(path)
    if suffix == ".hwp":
        return _extract_hwp_text(path)
    if suffix in (".txt", ".csv"):
        try:
            return path.read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            return ""
    return ""


def _classify_asset_category(title: str, body: str, doc_filenames: list[str] | None = None) -> str:
    """Strictly classify '부동산' vs '비부동산' — never let movables/IP/receivables slip into '부동산'."""
    t = (title or "").strip()
    fn_joined = " ".join(doc_filenames or [])
    head_body = (body or "")[:2000]

    # 1. Explicit non-real-estate keywords in title ALWAYS win unless title explicitly states 부동산
    has_non_re_in_title = any(k in t for k in _NON_REAL_ESTATE_KWS)
    has_re_in_title = any(k in t for k in _STRONG_REAL_ESTATE_TITLE_KWS)
    if has_non_re_in_title and not has_re_in_title:
        return "비부동산"

    # 2. Explicit non-real-estate keywords in attached filenames (e.g., '재고자산(신발 등)', '매각공고(비품)', '비상장주식')
    has_non_re_in_fn = any(k in fn_joined for k in _NON_REAL_ESTATE_KWS)
    has_re_in_fn = any(k in fn_joined for k in _STRONG_REAL_ESTATE_TITLE_KWS)
    if has_non_re_in_fn and not has_re_in_fn and not has_re_in_title:
        return "비부동산"

    # 3. Explicit real-estate title (e.g. '부동산 매각공고', '임야 매각')
    if has_re_in_title and not has_non_re_in_title:
        return "부동산"

    # 4. Generic title (e.g. '자산 매각 공고', '공매 공고') -> inspect body/PDF text carefully
    # Strip boilerplate header lines we generated ourselves
    body_clean = re.sub(r"^\[법원 회생·파산.*?특수유의사항:[^\n]*\n?", "", head_body, flags=re.S)
    non_re_body_hits = sum(1 for k in _NON_REAL_ESTATE_KWS if k in body_clean)
    re_body_hits = sum(
        1
        for k in ("매각대상부동산", "매각 대상 부동산", "지목", "대지권", "㎡", "임야", "아파트", "다세대", "오피스텔", "필지", "토지")
        if k in body_clean
    )
    if non_re_body_hits > 0 and re_body_hits < 2:
        return "비부동산"
    if re_body_hits >= 2:
        return "부동산"
    if "보관 중인" in body_clean and ("제품" in body_clean or "상품" in body_clean or "재고" in body_clean):
        return "비부동산"
    # Generic '자산 매각 공고' with zero real-estate indicators defaults to 비부동산 (avoid polluting real estate list!)
    if not has_re_in_title and not has_re_in_fn:
        return "비부동산"
    return "부동산"


def _strip_excluded_office_lines(text: str) -> str:
    """Remove trustee/lawyer/court office lines before inferring property type or parsing property address."""
    lines = (text or "").splitlines()
    kept: list[str] = []
    skip_next = False
    for idx, raw_ln in enumerate(lines):
        ln = raw_ln.strip()
        if not ln:
            skip_next = False
            continue
        if skip_next:
            skip_next = False
            if any(k in ln for k in _EXCLUDED_ADDRESS_LINE_KWS):
                continue
        if any(k in ln for k in _EXCLUDED_ADDRESS_LINE_KWS):
            # Also drop the previous line if it was just a naked address right above '파산관재인'
            if kept and re.search(r"(?:나\.\s*장소|장소\s*[:：]|사무실)", kept[-1]):
                kept.pop()
            continue
        if re.search(r"(?:나\.\s*장소|입찰\s*장소|개찰\s*장소|접수\s*장소)\s*[:：]", ln):
            skip_next = True
            continue
        # Peek ahead 1 line: if next line is '채무자 ... 파산관재인 ...', skip current line too
        if idx + 1 < len(lines):
            nxt = lines[idx + 1].strip()
            if any(k in nxt for k in ("파산관재인", "법률사무소", "법무법인", "관재인사무실", "변호사", "법무사")):
                if re.search(r"(?:장소|호\(|빌딩|타워|프라자|오퓨런스)", ln):
                    continue
        kept.append(ln)
    return "\n".join(kept)


def _clean_extracted_address(raw_addr: str) -> str:
    s = re.sub(r"\s+", " ", (raw_addr or "")).strip()
    # Cut off trailing non-address descriptors (area, jimok, building structure, price)
    s = re.split(
        r"[\n\r|]|(?:\s+(?:면적|감정|최저|매각|지목|용도|건물|철근콘크리트|목조|블럭|소유자|해당\s*부동산|에서\s*보관))",
        s,
    )[0]
    # Trim trailing jimok + area like " 대 350㎡" or " 전" or " 답" or " 임야"
    s = re.sub(r"\s+(?:대|전|답|임야|과수원|잡종지|도로|창고용지|공장용지)(?:\s+\d[\d,.]*(?:\s*㎡)?)?$", "", s)
    s = s.strip(" ,.:;·")
    # Balance unmatched trailing ')'
    if s.endswith(")") and s.count("(") < s.count(")"):
        s = s[:-1].strip()
    return s


def _is_valid_property_address(addr: str) -> bool:
    if not addr or len(addr) < 8:
        return False
    if any(bad in addr for bad in _EXCLUDED_ADDRESS_LINE_KWS):
        return False
    if "관할" in addr or "공고문 참조" in addr or "압류(" in addr:
        return False
    # Must contain at least a digit (lot or road number)
    if not any(ch.isdigit() for ch in addr):
        return False
    return True


def _extract_real_property_address(body: str, pdf_text: str) -> str:
    """Extract REAL property address while strictly rejecting trustee/lawyer/court office lines."""
    source_text = f"{pdf_text}\n{body}"
    lines = source_text.splitlines()
    candidates: list[tuple[int, str]] = []

    for idx, raw_ln in enumerate(lines):
        ln = raw_ln.strip()
        if not ln:
            continue
        # Reject if this line itself mentions trustee/lawyer/court/office/place
        if any(bad in ln for bad in _EXCLUDED_ADDRESS_LINE_KWS):
            continue
        if re.search(r"(?:나\.\s*장소|입찰\s*장소|개찰\s*장소|접수\s*장소|계약\s*장소)\s*[:：]", ln):
            continue
        # Reject if next 1~2 lines explicitly identify this address as trustee/lawyer office
        next_ctx = " ".join(lines[idx + 1 : idx + 3])
        prev_ctx = " ".join(lines[max(0, idx - 2) : idx])
        if any(
            k in next_ctx
            for k in ("파산관재인", "법률사무소", "법무법인", "관재인사무실", "관재인 사무실")
        ) and not any(k in next_ctx for k in ("지분", "소유자", "일괄매각", "철근콘크리트", "임야", "대지권")):
            continue
        if re.search(r"(?:장소|사무실|접수장소|개찰\s*장소)\s*[:：]?\s*$", prev_ctx):
            continue

        for m in _ADDRESS_PREFIX_RE.finditer(ln):
            cand = _clean_extracted_address(m.group(1))
            if not _is_valid_property_address(cand):
                continue
            score = 10
            # Boost genuine real-estate indicators on same or neighboring line
            local_window = f"{prev_ctx} {ln} {next_ctx}"
            if any(k in local_window for k in ("매각대상", "매각 대상", "부동산의 표시", "[토지]", "[건물]", "지번", "대지권", "철근콘크리트", "목조", "㎡")):
                score += 20
            if re.search(r"(?:리|동|가)\s*산?\d+(?:-\d+)?", cand):
                score += 12
            if re.search(r"\s(?:대|전|답|임야|과수원)(?:\s|$|\d)", ln):
                score += 15
            if "관재인" in local_window or "우편" in local_window or "제출" in local_window:
                score -= 10
            candidates.append((score, cand))

    if not candidates:
        return ""
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def _infer_ptype(subject_text: str, title: str = "") -> str:
    """Infer Korean real-estate property type strictly from cleaned property text (zero false '농지' matches!)."""
    text = f"{title}\n{subject_text}"
    if any(k in text for k in ("아파트", "주상복합")):
        return "아파트"
    if "오피스텔" in text:
        return "오피스텔"
    if any(k in text for k in ("다세대", "연립", "빌라", "도시형생활주택")):
        return "다세대/빌라"
    if any(k in text for k in ("단독주택", "다가구", "전원주택", "근린주택", "단층주택")):
        return "단독/다가구"
    if any(k in text for k in ("근린생활", "근린상가", "점포", "업무시설", "상가건물")):
        return "근린상가"
    if any(k in text for k in ("공장", "창고", "지식산업센터")):
        return "공장/창고"
    if any(k in text for k in ("임야", "산지")) or re.search(r"(?:리|동)\s*산\s*\d+", text):
        return "임야"
    # Strict farmland check: NEVER match "전 " inside "이전 " / "입찰 전 " / "완납 전 "!
    if (
        any(k in text for k in ("농지", "과수원"))
        or re.search(r"(?:리|동|가)\s*\d+(?:-\d+)?\s*(?:전|답)(?:\s|$|\d|㎡)", text)
        or re.search(r"지목\s*[:：]?\s*(?:전|답|과수원)", text)
    ):
        return "농지"
    # Multi-unit condo / building unit with 대지권비율 + 호 (like 의정부동 밀레니움 3층 303호 43.39㎡ 대지권비율)
    if ("대지권" in text and re.search(r"\d+호", text)) or ("철근콘크리트" in text and re.search(r"\d+층\s*\d+호", text)):
        return "다세대/빌라"
    if (
        any(k in text for k in ("[토지]", "토지", "대지", "잡종지"))
        or re.search(r"(?:리|동|가)\s*\d+(?:-\d+)?\s*대(?:\s|$|\d|㎡)", text)
    ):
        return "토지"
    return "부동산"


def _parse_korean_won(text: str) -> int:
    """Extract first plausible KRW amount (>= 100만원) from a snippet."""
    if not text:
        return 0
    m_num = re.search(r"(\d{1,3}(?:,\d{3}){2,})\s*원?", text)
    if m_num:
        val = int(m_num.group(1).replace(",", ""))
        if 1_000_000 <= val <= 500_000_000_000:
            return val
    m_eok = re.search(r"(\d+(?:\.\d+)?)\s*억(?:\s*(\d{1,4})\s*만)?", text)
    if m_eok:
        total = float(m_eok.group(1)) * 100_000_000
        if m_eok.group(2):
            total += int(m_eok.group(2)) * 10_000
        return int(round(total))
    m_man = re.search(r"(\d{1,3}(?:,\d{3})*)\s*만\s*원", text)
    if m_man:
        val = int(m_man.group(1).replace(",", "")) * 10_000
        if val >= 1_000_000:
            return val
    return 0


def _extract_prices_and_date(full_text: str) -> tuple[int, int, str]:
    """Extract (appraisal_price, min_price, sale_date) from both inline snippets and multi-round bid tables."""
    appraisal = 0
    min_price = 0
    sale_date = ""

    # 1. Explicit inline 감정가 / 최저매각가
    m_app = re.search(r"(?:감정가|감정평가액|평가액|감정금액)[^\n]{0,40}", full_text)
    if m_app:
        appraisal = _parse_korean_won(m_app.group(0))

    m_min = re.search(r"(?:최저매각가|최저입찰가|최저입찰가격|최저입찰금|매각예정가|최저가)[^\n]{0,40}", full_text)
    if m_min:
        min_price = _parse_korean_won(m_min.group(0))

    # 2. Multi-round table parser (handles tables where header and values span multiple lines!)
    # Matches patterns like:
    #   "1차 ... 2026. 12. 30. ... 160,000,000"
    #   "1 | 2026. 12. 28. 17:00 | 20,000,000원"
    #   "1 \n 2027. 01. 04. 10:00 ~ 2027. 01. 06. 16:00 \n 80,000,000"
    rounds: list[tuple[str, int]] = []
    tbl_anchor = re.search(r"(?:최저\s*입찰\s*(?:가|가격|금)|최저\s*매각\s*가)", full_text)
    if tbl_anchor:
        # Look around the table anchor (tables in PDFs can appear slightly before or up to 1200 chars after header)
        start_pos = max(0, tbl_anchor.start() - 200)
        window = full_text[start_pos : tbl_anchor.end() + 1400]
        # Find (date, amount) pairs inside the round table
        round_pat = re.compile(
            r"(?:제?\s*\d\s*회?차?|(?:^|\n)\s*\d\s*(?:\n|\|))"
            r"[\s\S]{0,90}?"
            r"(20\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})"
            r"[\s\S]{0,90}?"
            r"(\d{1,3}(?:,\d{3}){2,})\s*원?",
            re.M,
        )
        for rm in round_pat.finditer(window):
            dt_str = f"{rm.group(1)}-{int(rm.group(2)):02d}-{int(rm.group(3)):02d}"
            amt = int(rm.group(4).replace(",", ""))
            if 1_000_000 <= amt <= 500_000_000_000:
                rounds.append((dt_str, amt))

    if rounds:
        today_iso = datetime.now().strftime("%Y-%m-%d")
        first_price = rounds[0][1]
        if not appraisal:
            appraisal = first_price
        # Pick earliest upcoming round >= today, otherwise latest round
        upcoming = [(d, p) for d, p in rounds if d >= today_iso]
        chosen_dt, chosen_p = upcoming[0] if upcoming else rounds[-1]
        if not min_price:
            min_price = chosen_p
        if not sale_date:
            sale_date = chosen_dt

    if not min_price and appraisal:
        min_price = appraisal
    if not appraisal and min_price:
        appraisal = min_price

    if not sale_date:
        m_dt = re.search(
            r"(?:입찰\s*마감|매각\s*기일|입찰\s*기일|마감일|개찰일시)[^\n]{0,30}?(20\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})",
            full_text,
        )
        if m_dt:
            sale_date = f"{m_dt.group(1)}-{int(m_dt.group(2)):02d}-{int(m_dt.group(3)):02d}"

    return appraisal, min_price, sale_date


def _extract_areas(subject_text: str) -> tuple[float, float]:
    """Extract (land_area_m2, building_area_m2) from inline units, PDF tables, and HWP <cell> tables."""
    land_m2 = 0.0
    bldg_m2 = 0.0

    # Cut off duplicate '(별지 1)' appendix copy when extracting areas so same parcel isn't double-counted
    main_part = re.split(r"\(별지\s*1\)|■\s*매각대상물", subject_text, maxsplit=1)[0] or subject_text

    # 1. HWP angle-bracket parcel rows: <... 전><641> / <... 답><264> / <... 대><286>
    hwp_lands = re.findall(
        r"(?:리|동|가)\s*산?\d+(?:-\d+)?\s*(?:임야|전|답|대|과수원|잡종지)>\s*<(\d{1,6}(?:,\d{3})*(?:\.\d+)?)>",
        main_part,
    )
    if hwp_lands:
        vals = [float(v.replace(",", "")) for v in hwp_lands if 1.0 <= float(v.replace(",", "")) <= 10_000_000.0]
        if vals:
            land_m2 = round(sum(vals), 2)

    # 2. PDF parcel table rows (e.g. '임야\n43,041' repeated across multiple parcels in bulk sale)
    if land_m2 <= 0 and ("면적" in main_part or "㎡" in main_part):
        table_lands = re.findall(
            r"(?:^|[\s\n|])(?:임야|전|답|대|과수원|잡종지)\s*[\n\r\t ]+(\d{1,6}(?:,\d{3})*(?:\.\d+)?)(?=\s*(?:㎡|\n|\r|$|해당|소유))",
            main_part,
        )
        if table_lands:
            vals = []
            for raw_v in table_lands:
                v = float(raw_v.replace(",", ""))
                if 1.0 <= v <= 10_000_000.0:
                    vals.append(v)
            if vals:
                land_m2 = round(sum(vals), 2)

    # 3. Inline land area with explicit ㎡ unit (avoid matching "오전 11")
    if land_m2 <= 0:
        for m in re.finditer(
            r"(?:^|[\s,(\[])(?:토지|대지|임야|전|답|대)\s*[:：]?\s*(\d{1,6}(?:,\d{3})*(?:\.\d+)?)\s*(?:㎡|m2|제곱미터)",
            main_part,
            re.I,
        ):
            v = float(m.group(1).replace(",", ""))
            if 1.0 <= v <= 10_000_000.0:
                land_m2 = round(v, 2)
                break

    # 4. Inline building area (건물, 전용, 연면적, 철근콘크리트구조, 단층주택, 생산시설)
    bldg_vals: list[float] = []
    for m in re.finditer(
        r"(?:건물|전용(?:면적)?|연면적|철근콘크리트(?:구조)?|단층주택|생산시설|주택)\s*[:：]?\s*(\d{1,5}(?:,\d{3})*(?:\.\d+)?)\s*(?:㎡|m2|제곱미터)",
        main_part,
        re.I,
    ):
        v = float(m.group(1).replace(",", ""))
        if 1.0 <= v <= 500_000.0:
            bldg_vals.append(v)
    if bldg_vals:
        bldg_m2 = round(sum(bldg_vals), 2)

    # Fallback: single ㎡ mention in main_part if both still 0
    if land_m2 == 0 and bldg_m2 == 0:
        m_any = re.search(r"(\d{1,6}(?:,\d{3})*(?:\.\d+)?)\s*(?:㎡|m2|제곱미터)", main_part, re.I)
        if m_any:
            v = float(m_any.group(1).replace(",", ""))
            if 1.0 <= v <= 10_000_000.0:
                if any(k in main_part for k in ("호", "층", "건물", "아파트", "오피스텔", "주택")):
                    bldg_m2 = round(v, 2)
                else:
                    land_m2 = round(v, 2)

    return land_m2, bldg_m2


def _rule_extract_notice_fields(
    title: str,
    body: str,
    pdf_text: str,
    doc_filenames: list[str] | None = None,
) -> dict[str, Any]:
    """Deterministic Korean parser for bankruptcy notice + PDF/HWP text."""
    full = f"{title}\n{body}\n{pdf_text}"
    asset_cat = _classify_asset_category(title, f"{body}\n{pdf_text}", doc_filenames=doc_filenames)

    # Sale method
    sale_method = "자체 입찰"
    if "온비드" in full or "onbid" in full.lower():
        sale_method = "온비드 입찰"
    elif "수의계약" in full:
        sale_method = "수의계약"

    # Onbid management number if mentioned
    onbid_ref = ""
    m_onb = re.search(r"(20\d{2}-\d{4,5}-\d{3})", full)
    if m_onb:
        onbid_ref = m_onb.group(1)

    appraisal, min_price, sale_date = _extract_prices_and_date(full)

    if asset_cat != "부동산":
        return {
            "asset_category": "비부동산",
            "address": "",
            "property_type": "비부동산(채권·동산)",
            "land_area_m2": 0.0,
            "building_area_m2": 0.0,
            "appraisal_price": appraisal,
            "min_price": min_price,
            "sale_date": sale_date,
            "sale_method": sale_method,
            "onbid_ref_no": onbid_ref,
            "special_notes": "",
        }

    # For real estate: strip trustee/lawyer office lines before extracting address, area & property type
    addr = _extract_real_property_address(body, pdf_text)
    cleaned_subject = _strip_excluded_office_lines(f"{body}\n{pdf_text}")
    land_m2, bldg_m2 = _extract_areas(cleaned_subject)
    ptype = _infer_ptype(cleaned_subject, title=title)

    return {
        "asset_category": "부동산",
        "address": addr,
        "property_type": ptype,
        "land_area_m2": land_m2,
        "building_area_m2": bldg_m2,
        "appraisal_price": appraisal,
        "min_price": min_price,
        "sale_date": sale_date,
        "sale_method": sale_method,
        "onbid_ref_no": onbid_ref,
        "special_notes": "",
    }


def _gemini_extract_notice_json(title: str, pdf_text: str, gemini_key: str) -> dict[str, Any] | None:
    """Rate-limited (<= 5 RPM) Gemini Free API extraction for real-estate bankruptcy PDFs."""
    global _LAST_GEMINI_TS
    if not gemini_key or not pdf_text or len(pdf_text.strip()) < 40:
        return None
    with _GEMINI_LOCK:
        now = time.monotonic()
        wait_s = _GEMINI_MIN_INTERVAL_SEC - (now - _LAST_GEMINI_TS)
        if _LAST_GEMINI_TS > 0 and wait_s > 0:
            time.sleep(wait_s)
        _LAST_GEMINI_TS = time.monotonic()

    prompt = (
        "대한민국 법원 회생·파산 자산매각 공고문(PDF 추출 텍스트)에서 아래 JSON만 정확히 추출하세요.\n"
        "주의: 파산관재인/변호사/법무사 사무실 주소나 입찰장소 주소는 절대 소재지(address)로 넣지 마세요!\n"
        "텍스트에 없는 항목은 절대 추측하지 말고 빈 문자열이나 0으로 두세요.\n"
        '{"asset_category": "부동산"|"비부동산", "address": "실제 매각대상 부동산 소재지 주소", '
        '"property_type": "임야"|"농지"|"토지"|"아파트"|"다세대/빌라"|"단독/다가구"|"근린상가"|"오피스텔"|"공장/창고"|"비부동산(채권·동산)", '
        '"land_area_m2": 숫자, "building_area_m2": 숫자, "appraisal_price": 정수(원), "min_price": 정수(원), '
        '"sale_date": "YYYY-MM-DD", "sale_method": "온비드 입찰"|"수의계약"|"자체 입찰", '
        '"special_notes": "유치권·지분·맹지·임차권등기 등 특수유의사항 요약"}\n\n'
        f"공고제목: {title}\n본문:\n{pdf_text[:3500]}"
    )
    try:
        resp = requests.post(
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent",
            params={"key": gemini_key},
            json={
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.0, "responseMimeType": "application/json"},
            },
            timeout=15,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        txt = (
            (data.get("candidates") or [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
            .strip()
        )
        if txt.startswith("```"):
            txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.DOTALL).strip()
        parsed = json.loads(txt)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _safe_filename(filename: str, fallback: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", filename or fallback).strip(" .") or fallback


def _download_scourt_attachment(file_param: str, filename: str, seq_id: str) -> tuple[Path | None, str, str]:
    """Download attachment from file.scourt.go.kr into data/bankruptcy_docs/{seq_id}/
    (and mirror to data/docs/bankruptcy_{seq_id}/ so /media/docs serves it cleanly).

    Returns (canonical_path, extracted_text, public_url).
    """
    ensure_directories()
    bk_dir = BANKRUPTCY_DOCS_DIR / str(seq_id)
    bk_dir.mkdir(parents=True, exist_ok=True)
    serve_dir = DOCS_DIR / f"bankruptcy_{seq_id}"
    serve_dir.mkdir(parents=True, exist_ok=True)

    safe_name = _safe_filename(filename, f"scourt_{seq_id}.bin")
    canonical_path = bk_dir / safe_name
    serve_path = serve_dir / safe_name
    public_url = f"/media/docs/bankruptcy_{seq_id}/{quote(safe_name)}"

    try:
        if not (canonical_path.is_file() and canonical_path.stat().st_size >= 200):
            resp = requests.post(
                SCOURT_DOWNLOAD_URL,
                data={"file": file_param, "path": "011", "downFile": filename},
                headers=_HEADERS,
                timeout=20,
            )
            if resp.status_code != 200 or len(resp.content) < 200:
                return (None, "", "")
            canonical_path.write_bytes(resp.content)
        if not serve_path.exists() or serve_path.stat().st_size != canonical_path.stat().st_size:
            shutil.copy2(canonical_path, serve_path)
        extracted_txt = _extract_attachment_text(canonical_path)
        return (canonical_path, extracted_txt, public_url)
    except Exception:
        return (None, "", "")


def _geocode_verified_property(address: str, vworld_key: str) -> tuple[float, float, int, str]:
    """Geocode ONLY a verified property address; NEVER fabricate fallback city-hall/court coordinates."""
    if not address or not _is_valid_property_address(address) or not vworld_key:
        return (0.0, 0.0, 0, "")
    # Normalize regional alias (e.g. 전남광주통합특별시 -> 전라남도) for VWorld geocoding
    query_addr = address.replace("전남광주통합특별시", "전라남도").strip()
    geo = fetch_vworld_geocode_and_pnu(query_addr, vworld_key)
    if geo.get("ok"):
        try:
            lat = float(geo.get("lat") or 0.0)
            lng = float(geo.get("lng") or 0.0)
            if 32.0 < lat < 39.5 and 124.0 < lng < 132.5:
                return (lat, lng, 1, str(geo.get("pnu") or ""))
        except (TypeError, ValueError):
            pass
    # Retry with base address (strip trailing unit/building parentheticals like ", 3층 303호(의정부동, 밀레니움)")
    base_addr = re.sub(r"\([^)]*\)", "", query_addr)
    base_addr = re.split(r",|\s+\d+층|\s+\d+호", base_addr)[0].strip()
    if base_addr and base_addr != query_addr and len(base_addr) >= 8:
        geo2 = fetch_vworld_geocode_and_pnu(base_addr, vworld_key)
        if geo2.get("ok"):
            try:
                lat = float(geo2.get("lat") or 0.0)
                lng = float(geo2.get("lng") or 0.0)
                if 32.0 < lat < 39.5 and 124.0 < lng < 132.5:
                    return (lat, lng, 1, str(geo2.get("pnu") or ""))
            except (TypeError, ValueError):
                pass
    return (0.0, 0.0, 0, "")


def sync_bankruptcy_track_b_onbid(db_path: Path | None = None) -> dict[str, Any]:
    """Track B: Auto-classify existing Onbid rows mentioning bankruptcy/rehab into source='파산재산'."""
    target = str(db_path or DB_PATH)
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    reclassified = 0
    try:
        rows = conn.execute(
            """
            SELECT id, source, title, raw_text, attribute_tags
            FROM properties
            WHERE source = '온비드공매'
              AND (
                title LIKE '%파산%' OR raw_text LIKE '%파산%'
                OR title LIKE '%회생법원%' OR raw_text LIKE '%회생법원%'
                OR raw_text LIKE '%회생채무자%' OR raw_text LIKE '%파산관재인%'
                OR raw_text LIKE '%파산재단%'
              )
            """
        ).fetchall()
        for r in rows:
            try:
                tags = json.loads(r["attribute_tags"] or "[]")
                if not isinstance(tags, list):
                    tags = []
            except Exception:
                tags = []
            if "온비드 파산공매" not in tags:
                tags.append("온비드 파산공매")
            conn.execute(
                "UPDATE properties SET source = '파산재산', attribute_tags = ? WHERE id = ?",
                (json.dumps(tags, ensure_ascii=False), r["id"]),
            )
            reclassified += 1
        conn.commit()
    finally:
        conn.close()
    return {"reclassified": reclassified}


def sync_bankruptcy_track_a_scourt(
    max_notices: int = 20,
    use_gemini: bool = True,
    db_path: Path | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Track A: Polite incremental sync from scourt.go.kr bankruptcy/rehab asset sale board."""
    cap = max(1, min(40, int(max_notices or 20)))
    gemini_key = (
        get_setting("gemini_api_key", "", db_path=db_path)
        or os.getenv("GEMINI_API_KEY", "")
        or (os.getenv("GEMINI_API_KEYS", "").split(",")[0] if os.getenv("GEMINI_API_KEYS") else "")
    ).strip()
    vworld_key = (get_setting("vworld_api_key", "", db_path=db_path) or os.getenv("VWORLD_API_KEY", "") or "").strip()

    # 1. Collect notice rows from pages 1..4
    notices: list[dict[str, str]] = []
    max_pages = max(1, (cap + 9) // 10)
    for page in range(1, max_pages + 1):
        if progress_cb:
            progress_cb(f"법원 회생·파산 공고게시판 {page}/{max_pages}페이지 목록 확인 중...")
        try:
            r = requests.get(
                SCOURT_LIST_URL,
                params={"pageIndex": page},
                headers=_HEADERS,
                timeout=15,
            )
            r.raise_for_status()
            html_text = r.content.decode(r.apparent_encoding or "euc-kr", errors="replace")
        except Exception as exc:
            if page == 1:
                return {
                    "ok": False,
                    "checked": 0,
                    "imported_real_estate": 0,
                    "imported_non_real_estate": 0,
                    "merged_onbid": 0,
                    "skipped": 0,
                    "message": f"법원 회생·파산 공고게시판 접속 실패: {exc}",
                }
            break

        m_tbody = re.search(r"<tbody[^>]*>(.*?)</tbody>", html_text, re.S | re.I)
        if not m_tbody:
            break
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", m_tbody.group(1), re.S | re.I):
            m_seq = re.search(r"seq_id=(\d+)", tr)
            if not m_seq:
                continue
            seq_id = m_seq.group(1)
            tds = [_strip_html(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)]
            if len(tds) < 4:
                continue
            notices.append(
                {
                    "seq_id": seq_id,
                    "court_name": tds[1] if len(tds) > 1 else "",
                    "trustee": tds[2] if len(tds) > 2 else "",
                    "title": tds[3] if len(tds) > 3 else f"법원 파산공고 #{seq_id}",
                }
            )
            if len(notices) >= cap:
                break
        if len(notices) >= cap:
            break
        if page < max_pages:
            time.sleep(_POLITE_DELAY_SEC)

    checked = 0
    imported_re = 0
    imported_non_re = 0
    merged_onbid = 0
    skipped = 0
    gemini_used = 0

    for idx, n in enumerate(notices, 1):
        seq_id = n["seq_id"]
        case_no = f"법원파산-{seq_id}"
        checked += 1
        if has_case_number(case_no, db_path=db_path):
            skipped += 1
            continue

        if progress_cb:
            progress_cb(
                f"법원 파산공고 {idx}/{len(notices)}건 확인 중 → 부동산 {imported_re}건 · 비부동산 {imported_non_re}건 추출"
            )

        time.sleep(_POLITE_DELAY_SEC)
        view_url = f"{SCOURT_VIEW_URL}?seq_id={seq_id}"
        try:
            rv = requests.get(view_url, headers=_HEADERS, timeout=15)
            rv.raise_for_status()
            vhtml = rv.content.decode(rv.apparent_encoding or "euc-kr", errors="replace")
        except Exception:
            continue

        fields: dict[str, str] = {}
        for m in re.finditer(r"<th[^>]*>(.*?)</th>\s*<td[^>]*>(.*?)</td>", vhtml, re.S | re.I):
            k = _strip_html(m.group(1))
            v = _strip_html(m.group(2))
            if k:
                fields[k] = v

        body_text = ""
        m_body = re.search(
            r'<td[^>]*class=["\'][^"\']*(?:cont|txt|view)[^"\']*["\'][^>]*>(.*?)</td>',
            vhtml,
            re.S | re.I,
        )
        if m_body:
            body_text = _strip_html(m_body.group(1))

        # Download ALL attachments (up to 6: 매각공고문, 등기부등본, 감정평가서 등) into data/bankruptcy_docs/{seq_id}/
        attach_calls = re.findall(r"download\(\s*'([^']+)'\s*,\s*'([^']+)'\s*\)", vhtml, re.I)
        pdf_text_parts: list[str] = []
        docs_list: list[dict[str, str]] = []
        doc_filenames: list[str] = []
        needs_manual_attach = False

        for file_param, orig_name in attach_calls[:6]:
            doc_filenames.append(orig_name)
            local_p, extracted_txt, public_url = _download_scourt_attachment(file_param, orig_name, seq_id)
            if local_p:
                doc_type = _detect_bankruptcy_doc_type(orig_name, extracted_txt)
                docs_list.append(
                    {
                        "doc_type": doc_type,
                        "filename": orig_name,
                        "url": public_url,
                    }
                )
                if extracted_txt:
                    pdf_text_parts.append(extracted_txt)
                else:
                    needs_manual_attach = True
            else:
                needs_manual_attach = True

        pdf_text = "\n\n".join(pdf_text_parts).strip()
        title = fields.get("제목") or n["title"]
        court_name = fields.get("관할법원") or n["court_name"]
        trustee = fields.get("매각기관") or n["trustee"]
        post_date = (fields.get("작성일") or "").replace(".", "-")
        exp_date = (fields.get("공고만료일") or "").replace(".", "-")
        phone = fields.get("전화번호") or ""

        extracted = _rule_extract_notice_fields(title, body_text, pdf_text, doc_filenames=doc_filenames)

        # Optional Gemini refinement ONLY for real-estate notices missing address/price
        if (
            use_gemini
            and gemini_key
            and pdf_text.strip()
            and gemini_used < 4
            and extracted["asset_category"] == "부동산"
            and (not extracted["address"] or not extracted["min_price"])
        ):
            gem = _gemini_extract_notice_json(title, pdf_text, gemini_key)
            if gem:
                gemini_used += 1
                if gem.get("asset_category") == "비부동산":
                    extracted["asset_category"] = "비부동산"
                    extracted["property_type"] = "비부동산(채권·동산)"
                    extracted["address"] = ""
                elif extracted["asset_category"] == "부동산":
                    cand_addr = _clean_extracted_address(str(gem.get("address") or ""))
                    if _is_valid_property_address(cand_addr) and not extracted["address"]:
                        extracted["address"] = cand_addr
                    if gem.get("property_type") and extracted["property_type"] == "부동산":
                        extracted["property_type"] = str(gem["property_type"]).strip()
                    if gem.get("appraisal_price") and not extracted["appraisal_price"]:
                        extracted["appraisal_price"] = int(gem["appraisal_price"] or 0)
                    if gem.get("min_price") and not extracted["min_price"]:
                        extracted["min_price"] = int(gem["min_price"] or 0)
                    if gem.get("land_area_m2") and not extracted["land_area_m2"]:
                        extracted["land_area_m2"] = float(gem["land_area_m2"] or 0)
                    if gem.get("building_area_m2") and not extracted["building_area_m2"]:
                        extracted["building_area_m2"] = float(gem["building_area_m2"] or 0)
                    if gem.get("sale_date") and not extracted["sale_date"]:
                        extracted["sale_date"] = str(gem["sale_date"]).strip()
                    if gem.get("sale_method"):
                        extracted["sale_method"] = str(gem["sale_method"]).strip()
                    if gem.get("special_notes"):
                        extracted["special_notes"] = str(gem["special_notes"]).strip()

        verified_addr = extracted["address"] if (extracted["asset_category"] == "부동산" and _is_valid_property_address(extracted["address"])) else ""
        display_address = verified_addr or f"{court_name} 관할 ({trustee[:30]})"
        region = _extract_region(verified_addr or court_name)

        # NEVER assign fake city-hall/court coordinates! Geocode ONLY verified parcel/road addresses.
        lat_val, lng_val, coord_verified, geo_pnu = _geocode_verified_property(verified_addr, vworld_key)

        road_status = "정보 미기재"
        road_side_raw = ""
        has_road = -1
        farmland_cert = -1
        pnu = geo_pnu or (resolve_pnu(verified_addr) if verified_addr else "")

        if extracted["asset_category"] == "부동산" and verified_addr:
            road_info = auto_enrich_land_road(
                verified_addr.replace("전남광주통합특별시", "전라남도"),
                pnu,
                extracted["property_type"],
                vworld_key,
            )
            pnu = road_info["pnu"] or pnu
            road_status = road_info["road_status"]
            road_side_raw = road_info["road_side_raw"]
            has_road = road_info["has_road_access"]
            farmland_cert = road_info["farmland_cert_required"]

        attr_tags = ["법원 파산공고", extracted["sale_method"]]
        if needs_manual_attach:
            attr_tags.append("첨부파일 직접 확인 필요")

        raw_text = (
            f"[법원 회생·파산 자산매각 공고]\n"
            f"공고번호: {case_no} / 관할법원: {court_name}\n"
            f"매각기관(파산관재인): {trustee}\n"
            f"공고제목: {title}\n"
            f"작성일: {post_date} / 공고만료일: {exp_date} / 연락처: {phone}\n"
            f"자산분류: {extracted['asset_category']} / 매각방식: {extracted['sale_method']}\n"
            f"소재지: {display_address}\n"
            f"원문링크: {view_url}\n"
            f"특수유의사항: {extracted['special_notes'] or '공고문 참조'}\n"
            f"{(pdf_text[:3500] or body_text[:1500]).strip()}"
        )

        meta = {
            "title": title,
            "region": region,
            "property_type": extracted["property_type"],
            "appraisal_price": extracted["appraisal_price"],
            "min_price": extracted["min_price"],
            "fail_count": 0,
            "documents": docs_list,
            "road_status": road_status,
        }
        analysis = analyze_property_text(raw_text, metadata=meta, use_gemini=False)
        prop_record = {
            "case_number": case_no,
            "source": "파산재산",
            "title": f"[{court_name}] {title}",
            "region": region,
            "address": display_address,
            "property_type": extracted["property_type"],
            "appraisal_price": extracted["appraisal_price"],
            "min_price": extracted["min_price"],
            "fail_count": 0,
            "court_name": court_name,
            "sale_date": extracted["sale_date"] or exp_date,
            "land_area_m2": extracted["land_area_m2"],
            "building_area_m2": extracted["building_area_m2"],
            "status": "진행중",
            "is_share": 1 if "지분" in raw_text else 0,
            "lat": lat_val,
            "lng": lng_val,
            "coord_verified": coord_verified,
            "pnu": pnu,
            "road_status": road_status,
            "road_side_raw": road_side_raw,
            "has_road_access": has_road,
            "farmland_cert_required": farmland_cert,
            "asset_category": extracted["asset_category"],
            "notice_url": view_url,
            "attribute_tags": attr_tags,
            "documents": docs_list,
            "raw_text": raw_text,
            "source_file": f"scourt_{seq_id}",
            **analysis,
        }

        res = upsert_or_merge_bankruptcy_property(
            prop_record,
            onbid_ref_no=extracted.get("onbid_ref_no", ""),
            db_path=db_path,
        )
        if res["action"] == "merged":
            merged_onbid += 1
        elif extracted["asset_category"] == "부동산":
            imported_re += 1
        else:
            imported_non_re += 1

    return {
        "ok": True,
        "checked": checked,
        "imported_real_estate": imported_re,
        "imported_non_real_estate": imported_non_re,
        "merged_onbid": merged_onbid,
        "skipped": skipped,
        "gemini_used": gemini_used,
        "message": (
            f"법원 파산공고 {checked}건 확인 완료 → 부동산 {imported_re}건 · "
            f"비부동산 {imported_non_re}건 신규 등록, 온비드 중복병합 {merged_onbid}건, 기존 건너뜀 {skipped}건"
        ),
    }


def _collect_local_attachments_for_seq(seq_id: str, existing_docs: list[dict[str, Any]]) -> list[tuple[Path, str, str]]:
    """Gather all local files for seq_id from data/bankruptcy_docs/{seq_id}/ and data/docs/scourt_{seq_id}_*,
    copying canonical copies into data/bankruptcy_docs/{seq_id}/ and serving copies into data/docs/bankruptcy_{seq_id}/.
    """
    ensure_directories()
    bk_dir = BANKRUPTCY_DOCS_DIR / seq_id
    bk_dir.mkdir(parents=True, exist_ok=True)
    serve_dir = DOCS_DIR / f"bankruptcy_{seq_id}"
    serve_dir.mkdir(parents=True, exist_ok=True)

    found: dict[str, tuple[Path, str, str]] = {}

    # 1. Existing files in data/docs/scourt_{seq_id}_*
    for legacy_file in sorted(DOCS_DIR.glob(f"scourt_{seq_id}_*")):
        if not legacy_file.is_file() or legacy_file.stat().st_size < 100:
            continue
        orig_name = legacy_file.name[len(f"scourt_{seq_id}_") :]
        safe_name = _safe_filename(orig_name, legacy_file.name)
        canon = bk_dir / safe_name
        if not canon.exists() or canon.stat().st_size != legacy_file.stat().st_size:
            shutil.copy2(legacy_file, canon)
        srv = serve_dir / safe_name
        if not srv.exists() or srv.stat().st_size != canon.stat().st_size:
            shutil.copy2(canon, srv)
        url = f"/media/docs/bankruptcy_{seq_id}/{quote(safe_name)}"
        found[safe_name] = (canon, orig_name, url)

    # 2. Any files already inside data/bankruptcy_docs/{seq_id}/
    for p in sorted(bk_dir.iterdir()):
        if not p.is_file() or p.stat().st_size < 100:
            continue
        safe_name = p.name
        srv = serve_dir / safe_name
        if not srv.exists() or srv.stat().st_size != p.stat().st_size:
            shutil.copy2(p, srv)
        url = f"/media/docs/bankruptcy_{seq_id}/{quote(safe_name)}"
        if safe_name not in found:
            found[safe_name] = (p, safe_name, url)

    return list(found.values())


def _refetch_missing_scourt_attachments(seq_id: str, existing_names: set[str]) -> list[tuple[Path, str, str]]:
    """Fetch notice page from scourt.go.kr and download any attachments not yet present locally."""
    view_url = f"{SCOURT_VIEW_URL}?seq_id={seq_id}"
    try:
        rv = requests.get(view_url, headers=_HEADERS, timeout=12)
        if rv.status_code != 200:
            return []
        vhtml = rv.content.decode(rv.apparent_encoding or "euc-kr", errors="replace")
    except Exception:
        return []

    attach_calls = re.findall(r"download\(\s*'([^']+)'\s*,\s*'([^']+)'\s*\)", vhtml, re.I)
    added: list[tuple[Path, str, str]] = []
    for file_param, orig_name in attach_calls[:6]:
        safe_name = _safe_filename(orig_name, f"scourt_{seq_id}.bin")
        if safe_name in existing_names or orig_name in existing_names:
            continue
        canon, _, public_url = _download_scourt_attachment(file_param, orig_name, seq_id)
        if canon is not None:
            added.append((canon, orig_name, public_url))
            existing_names.add(safe_name)
    return added


def repair_existing_bankruptcy_records(
    db_path: Path | None = None,
    *,
    refetch_attachments: bool = True,
    use_vworld: bool = True,
) -> dict[str, Any]:
    """Repair ALL existing bankruptcy rows in SQLite:
    1. Strictly re-classify 비품/재고자산/지적재산권/프로그램/저작물/채권/주식/차량/기계/유체동산/노트북 -> 비부동산.
    2. Mirror & download missing attachments into data/bankruptcy_docs/{notice_id}/, extract PDF + HWP text,
       and tag 등기부등본 / 감정평가서 / 현황조사서 / 공고문&첨부파일.
    3. Re-parse REAL property address (excluding trustee/lawyer/court lines), real price, area, property_type.
    4. Geocode ONLY verified real-estate parcel addresses via VWorld; clear fake city-hall/court coordinates
       to (lat=0, lng=0, coord_verified=0) for all unverified or non-real-estate rows.
    """
    target = str(db_path or DB_PATH)
    vworld_key = (
        (get_setting("vworld_api_key", "", db_path=db_path) or os.getenv("VWORLD_API_KEY", "") or "").strip()
        if use_vworld
        else ""
    )

    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT * FROM properties
             WHERE source IN ('파산재산', '파산자재산')
                OR case_number LIKE '법원파산%'
             ORDER BY id ASC
            """
        ).fetchall()
    finally:
        conn.close()

    repaired_re = 0
    reclassified_non_re = 0
    coords_verified_cnt = 0
    coords_cleared_cnt = 0
    attachments_registered = 0
    details: list[dict[str, Any]] = []

    try:
        from backend.thumb_renderer import invalidate_property_thumb
    except Exception:
        invalidate_property_thumb = None  # type: ignore[assignment]

    now_iso = _now_iso()

    for r in rows:
        row = dict(r)
        prop_id = int(row["id"])
        case_no = str(row.get("case_number") or "")
        title = str(row.get("title") or "")
        court_name = str(row.get("court_name") or "")
        raw_text_old = str(row.get("raw_text") or "")

        try:
            existing_docs = json.loads(row.get("documents") or "[]")
            if not isinstance(existing_docs, list):
                existing_docs = []
        except Exception:
            existing_docs = []

        m_seq = re.match(r"법원파산-(\d+)", case_no)
        seq_id = m_seq.group(1) if m_seq else ""

        # Gather local attachments + optionally fetch any missed attachments from scourt.go.kr
        file_entries: list[tuple[Path, str, str]] = []
        if seq_id:
            file_entries = _collect_local_attachments_for_seq(seq_id, existing_docs)
            if refetch_attachments:
                existing_names = {p.name for p, _, _ in file_entries} | {orig for _, orig, _ in file_entries}
                # Only hit scourt.go.kr for real-estate candidates or rows with 0 local attachments (polite & fast)
                if len(file_entries) == 0 or any(k in title for k in _STRONG_REAL_ESTATE_TITLE_KWS):
                    extra = _refetch_missing_scourt_attachments(seq_id, existing_names)
                    if extra:
                        file_entries.extend(extra)
                        time.sleep(0.5)

        extracted_texts: list[str] = []
        new_docs: list[dict[str, str]] = []
        doc_filenames: list[str] = []
        seen_urls: set[str] = set()

        for path_obj, orig_name, public_url in file_entries:
            txt = _extract_attachment_text(path_obj)
            if txt:
                extracted_texts.append(txt)
            doc_type = _detect_bankruptcy_doc_type(orig_name, txt)
            doc_filenames.append(orig_name)
            if public_url not in seen_urls:
                new_docs.append(
                    {
                        "doc_type": doc_type,
                        "filename": orig_name,
                        "url": public_url,
                        "uploaded_at": now_iso,
                    }
                )
                seen_urls.add(public_url)
                attachments_registered += 1

        # Preserve any non-scourt docs if present (e.g. merged Onbid docs)
        for d in existing_docs:
            if not isinstance(d, dict):
                continue
            u = str(d.get("url") or "")
            fn = str(d.get("filename") or "")
            if fn and fn not in doc_filenames:
                doc_filenames.append(fn)
            if u and not u.startswith(f"/media/docs/scourt_{seq_id}_") and u not in seen_urls:
                new_docs.append(d)
                seen_urls.add(u)

        combined_attach_text = "\n\n".join(extracted_texts).strip()
        # Extract original notice header (without our old flawed '소재지:' line affecting address extraction)
        body_without_header = re.sub(
            r"^\[법원 회생·파산.*?특수유의사항:[^\n]*\n?",
            "",
            raw_text_old,
            flags=re.S,
        ).strip()
        effective_doc_text = combined_attach_text or body_without_header

        # Strip bracketed court prefix from title when re-parsing
        clean_title = re.sub(r"^\[[^\]]+\]\s*", "", title).strip()
        parsed = _rule_extract_notice_fields(
            clean_title,
            "",
            effective_doc_text,
            doc_filenames=doc_filenames,
        )

        # Preserve trustee info from old header
        m_trustee = re.search(r"매각기관\(파산관재인\):\s*([^\n]+)", raw_text_old)
        trustee = m_trustee.group(1).strip() if m_trustee else ""
        m_dates = re.search(r"작성일:\s*([^\n]+)", raw_text_old)
        dates_line = m_dates.group(1).strip() if m_dates else ""
        view_url = str(row.get("notice_url") or (f"{SCOURT_VIEW_URL}?seq_id={seq_id}" if seq_id else ""))

        new_cat = parsed["asset_category"]
        new_ptype = parsed["property_type"]
        verified_addr = (
            parsed["address"]
            if (new_cat == "부동산" and _is_valid_property_address(parsed["address"]))
            else ""
        )

        if new_cat == "비부동산":
            reclassified_non_re += 1
            new_addr = f"{court_name} 관할 ({trustee[:30]})" if trustee else (court_name or str(row.get("address") or ""))
            new_region = _extract_region(court_name or new_addr)
            new_lat, new_lng, new_coord_ver, new_pnu = 0.0, 0.0, 0, ""
            road_status, road_side_raw, has_road, farmland_cert = "정보 미기재", "", -1, -1
            coords_cleared_cnt += 1
        else:
            repaired_re += 1
            new_addr = verified_addr or (f"{court_name} 관할 ({trustee[:30]})" if trustee else f"{court_name} 관할 (공고문 직접 확인)")
            new_region = _extract_region(verified_addr or court_name)
            new_lat, new_lng, new_coord_ver, geo_pnu = _geocode_verified_property(verified_addr, vworld_key)
            # If VWorld is offline/unreachable but existing row ALREADY holds high-precision coords for the same verified address, preserve them
            if new_coord_ver == 0 and verified_addr:
                old_addr_clean = _clean_extracted_address(str(row.get("address") or ""))
                old_lat = float(row.get("lat") or 0.0)
                old_lng = float(row.get("lng") or 0.0)
                if (
                    old_addr_clean
                    and (old_addr_clean == verified_addr or old_addr_clean.startswith(verified_addr))
                    and 32.0 < old_lat < 39.5
                    and 124.0 < old_lng < 132.5
                    and int(row.get("coord_verified") or 0) == 1
                ):
                    new_lat, new_lng, new_coord_ver = old_lat, old_lng, 1
            if new_coord_ver == 1:
                coords_verified_cnt += 1
            else:
                coords_cleared_cnt += 1

            new_pnu = geo_pnu or (resolve_pnu(verified_addr) if verified_addr else "")
            road_status = "정보 미기재"
            road_side_raw = ""
            has_road = -1
            farmland_cert = -1
            if verified_addr and vworld_key:
                ri = auto_enrich_land_road(
                    verified_addr.replace("전남광주통합특별시", "전라남도"),
                    new_pnu,
                    new_ptype,
                    vworld_key,
                )
                new_pnu = ri["pnu"] or new_pnu
                road_status = ri["road_status"]
                road_side_raw = ri["road_side_raw"]
                has_road = ri["has_road_access"]
                farmland_cert = ri["farmland_cert_required"]

        new_raw_text = (
            f"[법원 회생·파산 자산매각 공고]\n"
            f"공고번호: {case_no} / 관할법원: {court_name}\n"
            f"매각기관(파산관재인): {trustee}\n"
            f"공고제목: {clean_title}\n"
            f"작성일: {dates_line}\n"
            f"자산분류: {new_cat} / 매각방식: {parsed['sale_method']}\n"
            f"소재지: {new_addr}\n"
            f"원문링크: {view_url}\n"
            f"특수유의사항: {parsed['special_notes'] or '공고문 참조'}\n"
            f"{effective_doc_text[:4000]}"
        )

        new_sale_date = parsed["sale_date"] or str(row.get("sale_date") or "")
        new_appraisal = parsed["appraisal_price"] or int(row.get("appraisal_price") or 0)
        new_min_price = parsed["min_price"] or int(row.get("min_price") or 0)
        new_land_m2 = parsed["land_area_m2"] if new_cat == "부동산" else 0.0
        new_bldg_m2 = parsed["building_area_m2"] if new_cat == "부동산" else 0.0
        is_share = 1 if (new_cat == "부동산" and ("지분" in effective_doc_text or "상속지분" in effective_doc_text)) else 0

        meta = {
            "title": clean_title,
            "region": new_region,
            "property_type": new_ptype,
            "appraisal_price": new_appraisal,
            "min_price": new_min_price,
            "fail_count": int(row.get("fail_count") or 0),
            "documents": new_docs,
            "road_status": road_status,
        }
        analysis = analyze_property_text(new_raw_text, metadata=meta, use_gemini=False)

        uconn = sqlite3.connect(target)
        try:
            uconn.execute(
                """
                UPDATE properties
                   SET source = '파산재산',
                       asset_category = ?,
                       property_type = ?,
                       region = ?,
                       address = ?,
                       appraisal_price = ?,
                       min_price = ?,
                       sale_date = ?,
                       land_area_m2 = ?,
                       building_area_m2 = ?,
                       is_share = ?,
                       lat = ?,
                       lng = ?,
                       coord_verified = ?,
                       pnu = ?,
                       road_status = ?,
                       road_side_raw = ?,
                       has_road_access = ?,
                       farmland_cert_required = ?,
                       documents = ?,
                       raw_text = ?,
                       special_rights = ?,
                       signal_grade = ?,
                       signal_score = ?,
                       signal_summary = ?,
                       signal_reasons = ?,
                       precedents = ?,
                       checklist = ?,
                       updated_at = ?
                 WHERE id = ?
                """,
                (
                    new_cat,
                    new_ptype,
                    new_region,
                    new_addr,
                    int(new_appraisal),
                    int(new_min_price),
                    new_sale_date,
                    float(new_land_m2),
                    float(new_bldg_m2),
                    int(is_share),
                    float(new_lat),
                    float(new_lng),
                    int(new_coord_ver),
                    new_pnu,
                    road_status,
                    road_side_raw,
                    int(has_road),
                    int(farmland_cert),
                    json.dumps(new_docs, ensure_ascii=False),
                    new_raw_text,
                    json.dumps(analysis.get("special_rights") or [], ensure_ascii=False),
                    str(analysis.get("signal_grade") or "미분석"),
                    int(analysis.get("signal_score") or 0),
                    str(analysis.get("signal_summary") or ""),
                    json.dumps(analysis.get("signal_reasons") or [], ensure_ascii=False),
                    json.dumps(analysis.get("precedents") or [], ensure_ascii=False),
                    json.dumps(analysis.get("checklist") or [], ensure_ascii=False),
                    now_iso,
                    prop_id,
                ),
            )
            uconn.commit()
        finally:
            uconn.close()

        if invalidate_property_thumb is not None:
            invalidate_property_thumb(prop_id)

        details.append(
            {
                "id": prop_id,
                "case_number": case_no,
                "asset_category": new_cat,
                "property_type": new_ptype,
                "address": new_addr,
                "min_price": new_min_price,
                "land_area_m2": new_land_m2,
                "building_area_m2": new_bldg_m2,
                "coord_verified": new_coord_ver,
                "lat": round(new_lat, 6),
                "lng": round(new_lng, 6),
                "docs_count": len(new_docs),
                "doc_types": [d.get("doc_type") for d in new_docs],
            }
        )

    return {
        "ok": True,
        "total_checked": len(rows),
        "repaired_real_estate": repaired_re,
        "reclassified_non_real_estate": reclassified_non_re,
        "coords_verified": coords_verified_cnt,
        "coords_cleared": coords_cleared_cnt,
        "attachments_registered": attachments_registered,
        "details": details,
    }


def sync_all_bankruptcy(
    max_notices: int = 20,
    use_gemini: bool = True,
    db_path: Path | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run both Track B (Onbid auto-tag) and Track A (scourt.go.kr board)."""
    if progress_cb:
        progress_cb("트랙 B: 온비드 공매 중 파산재단·회생 물건 자동 분류 중...")
    track_b = sync_bankruptcy_track_b_onbid(db_path=db_path)
    track_a = sync_bankruptcy_track_a_scourt(
        max_notices=max_notices,
        use_gemini=use_gemini,
        db_path=db_path,
        progress_cb=progress_cb,
    )
    return {
        "ok": track_a.get("ok", False),
        "track_a": track_a,
        "track_b": track_b,
        "message": f"{track_a.get('message', '')} / 온비드 파산 자동분류 {track_b['reclassified']}건",
    }
