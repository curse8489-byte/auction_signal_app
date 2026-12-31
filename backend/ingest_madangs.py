"""Madangs Court Auction JSON REST API Connector (https://api.madangs.com).

Non-Developer Safety Rules:
- NEVER inserts fake/dummy court auction data when API key is missing or rejected.
- Enforces polite rate limiting (>= 1.2s between requests), max_items cap (default 50),
  and incremental skipping of already-stored case_numbers.
"""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any, Callable

import requests

from backend.database import get_setting, has_case_number, upsert_property
from backend.gov_apis import auto_enrich_land_road
from backend.ingest_dropbox import REGION_PATTERNS
from backend.pnu_resolver import resolve_pnu
from backend.signal_engine import analyze_property_text

MADANGS_BASE_URL = "https://api.madangs.com"
_HEADERS = {"User-Agent": "AuctionSignalLocalApp/1.0"}
_POLITE_DELAY_SEC = 1.2

SIDO_NAME_TO_CODE: dict[str, str] = {
    "서울": "11",
    "부산": "26",
    "대구": "27",
    "인천": "28",
    "광주": "29",
    "대전": "30",
    "울산": "31",
    "세종": "36",
    "경기": "41",
    "강원": "51",
    "충북": "43",
    "충남": "44",
    "전북": "52",
    "전남": "46",
    "경북": "47",
    "경남": "48",
    "제주": "50",
}

MISSING_KEY_GUIDE = {
    "title": "경매마당 무료 API 키가 아직 입력되지 않았습니다",
    "site_url": "https://api.madangs.com",
    "steps": [
        "1. https://api.madangs.com (경매마당 데이터 API) 사이트에서 API 키를 발급받으세요.",
        "2. 상단 [무료 API 설정] 버튼을 열고 '경매마당 API 키' 입력칸에 붙여넣으세요.",
        "3. [연결 테스트]로 정상 연결을 확인한 뒤 저장하고 다시 [대법원·파산 연동]을 누르세요.",
        "※ API 키가 없어도 상단 [경매_투입함 스캔]에 대법원 PDF(매각물건명세서·현황조사서)를 끌어다 놓으면 바로 등록됩니다.",
    ],
}


def get_effective_madangs_key(db_path: Path | None = None) -> str:
    saved = (get_setting("madangs_api_key", "", db_path=db_path) or "").strip()
    if saved:
        return saved
    return (os.getenv("MADANGS_API_KEY", "") or "").strip()


def test_madangs_connection(api_key: str) -> dict[str, Any]:
    """Verify Madangs API key against /ca/getCourtCodeList."""
    key = (api_key or "").strip()
    if not key:
        return {
            "ok": False,
            "needs_key": True,
            "message": "경매마당 API 키가 비어 있습니다. 키를 입력한 뒤 테스트해 주세요.",
            "guide": MISSING_KEY_GUIDE,
        }
    try:
        resp = requests.get(
            f"{MADANGS_BASE_URL}/ca/getCourtCodeList",
            params={"ServiceKey": key},
            headers=_HEADERS,
            timeout=12,
        )
        if resp.status_code == 200:
            data = resp.json()
            # Accept list or dict response with court entries
            items = data if isinstance(data, list) else (
                data.get("items") or data.get("data") or data.get("body", {}).get("items") or []
            )
            return {
                "ok": True,
                "status_code": 200,
                "court_count": len(items) if isinstance(items, list) else 1,
                "message": "경매마당 API 연결 성공! 대법원 경매 물건 자동 수집이 가능합니다.",
            }
        if resp.status_code in (401, 403):
            return {
                "ok": False,
                "status_code": resp.status_code,
                "message": "경매마당 API 키가 올바르지 않거나 만료되었습니다. 발급받은 키 원문을 다시 확인해 주세요.",
            }
        return {
            "ok": False,
            "status_code": resp.status_code,
            "message": f"경매마당 API 응답 오류 (HTTP {resp.status_code}): {resp.text[:160]}",
        }
    except Exception as exc:
        return {
            "ok": False,
            "message": f"경매마당 API 서버 연결 실패: {exc}",
        }


def _extract_region(address: str) -> str:
    for reg, pat in REGION_PATTERNS:
        if re.search(pat, address or ""):
            return reg
    return "기타"


def _normalize_property_type(use_name: str, title: str) -> str:
    u = f"{use_name or ''} {title or ''}"
    if "임야" in u:
        return "임야"
    if any(k in u for k in ("농지", "전", "답", "과수원")):
        if any(k in (use_name or "") for k in ("전", "답", "과수원", "농지")):
            return "농지"
    for ptype, kws in (
        ("아파트", ("아파트", "주상복합")),
        ("오피스텔", ("오피스텔",)),
        ("다세대/빌라", ("다세대", "연립", "빌라")),
        ("단독/다가구", ("단독", "다가구", "근린주택", "주택")),
        ("근린상가", ("근린", "상가", "점포", "업무시설")),
        ("공장/창고", ("공장", "창고", "지식산업")),
        ("토지", ("토지", "대지", "잡종지")),
    ):
        if any(k in u for k in kws):
            return ptype
    return (use_name or "부동산").strip() or "부동산"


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
    try:
        return float(str(val).replace(",", "").strip())
    except ValueError:
        return 0.0


def _format_date(raw: Any) -> str:
    s = re.sub(r"\D", "", str(raw or ""))
    if len(s) >= 8:
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return ""


def _pick(d: dict[str, Any], *keys: str) -> Any:
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return ""


def sync_madangs_auctions(
    api_key: str = "",
    regions: list[str] | None = None,
    max_items: int = 50,
    db_path: Path | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Incrementally collect court auction listings from https://api.madangs.com.

    Strictly ZERO dummy data if key is missing or invalid.
    """
    key = (api_key or "").strip() or get_effective_madangs_key(db_path=db_path)
    if not key:
        return {
            "ok": False,
            "needs_key": True,
            "imported": 0,
            "skipped": 0,
            "message": "경매마당 API 키가 없어 대법원 경매 자동 수집을 건너뛰었습니다. [무료 API 설정]에서 키를 입력해 주세요.",
            "guide": MISSING_KEY_GUIDE,
        }

    cap = max(1, min(200, int(max_items or 50)))
    addr_codes = [SIDO_NAME_TO_CODE[r] for r in (regions or []) if r in SIDO_NAME_TO_CODE]
    vworld_key = (get_setting("vworld_api_key", "", db_path=db_path) or os.getenv("VWORLD_API_KEY", "") or "").strip()

    imported = 0
    skipped = 0
    errors: list[str] = []
    page_no = 1
    per_page = min(50, cap)

    while imported + skipped < cap:
        if progress_cb:
            progress_cb(f"경매마당 대법원 경매 {page_no}페이지 조회 중... (신규 {imported}건 / 건너뜀 {skipped}건)")
        params: dict[str, Any] = {
            "ServiceKey": key,
            "pageNo": page_no,
            "numOfRows": per_page,
            "stateCode": "10",
        }
        if addr_codes:
            params["addr"] = ",".join(addr_codes)

        try:
            resp = requests.get(
                f"{MADANGS_BASE_URL}/ca/getcamulList",
                params=params,
                headers=_HEADERS,
                timeout=15,
            )
            if resp.status_code in (401, 403):
                return {
                    "ok": False,
                    "needs_key": True,
                    "imported": imported,
                    "skipped": skipped,
                    "message": "경매마당 API 인증 실패(401/403). API 키를 다시 확인해 주세요.",
                    "guide": MISSING_KEY_GUIDE,
                }
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            errors.append(f"{page_no}페이지 오류: {exc}")
            break

        raw_items = (
            payload if isinstance(payload, list)
            else (
                payload.get("items")
                or payload.get("data")
                or payload.get("body", {}).get("items")
                or payload.get("response", {}).get("body", {}).get("items")
                or []
            )
        )
        if isinstance(raw_items, dict):
            raw_items = raw_items.get("item") or [raw_items]
        if not isinstance(raw_items, list) or not raw_items:
            break

        for it in raw_items:
            if imported + skipped >= cap:
                break
            if not isinstance(it, dict):
                continue

            case_no = str(_pick(it, "case_no", "caseNo", "sa_no", "saNo", "caNo", "product_id")).strip()
            mul_no = str(_pick(it, "mul_no", "mulNo", "itemNo")).strip()
            if case_no and mul_no and mul_no != "1" and f"({mul_no})" not in case_no:
                case_no = f"{case_no}({mul_no})"
            if not case_no:
                continue

            if has_case_number(case_no, db_path=db_path):
                skipped += 1
                continue

            court_name = str(_pick(it, "court_name", "courtName", "jiwonNm", "court")).strip()
            address = str(_pick(it, "address", "addr", "juso", "road_addr", "lot_addr")).strip()
            use_name = str(_pick(it, "use_name", "useName", "useType", "mul_type", "category")).strip()
            title = str(_pick(it, "title", "mul_name")).strip() or f"{address} ({use_name or '경매'})".strip()
            appraisal = _safe_int(_pick(it, "eval_price", "evalPrice", "appraisal_price", "gamjeongPrice"))
            min_price = _safe_int(_pick(it, "low_price", "lowPrice", "min_price", "minPrice"))
            fail_cnt = _safe_int(_pick(it, "uchal_cnt", "uchalCnt", "fail_count", "failCount"))
            sale_date = _format_date(_pick(it, "bid_date", "bidDate", "sale_date", "maeDate"))
            land_m2 = _safe_float(_pick(it, "land_area", "landArea", "land_m2"))
            bldg_m2 = _safe_float(_pick(it, "build_area", "buildArea", "building_m2"))
            lat = _safe_float(_pick(it, "lat", "y", "latitude"))
            lng = _safe_float(_pick(it, "lng", "x", "longitude"))
            special_note = str(_pick(it, "special_note", "specialRights", "bigo", "remark", "tenant_summary")).strip()
            reg_summary = str(_pick(it, "registry_summary", "deunggi_summary")).strip()

            ptype = _normalize_property_type(use_name, title)
            region = _extract_region(address)
            raw_pnu = str(_pick(it, "pnu")).strip()
            road_info = auto_enrich_land_road(address, raw_pnu, ptype, vworld_key)
            pnu = road_info["pnu"] or raw_pnu or resolve_pnu(address)
            road_status = road_info["road_status"]
            road_side_raw = road_info["road_side_raw"]
            has_road = road_info["has_road_access"]
            farmland_cert = road_info["farmland_cert_required"]

            raw_text = (
                f"[대법원 경매 실데이터 (경매마당 API)]\n"
                f"사건번호: {case_no} / 관할법원: {court_name}\n"
                f"소재지: {address}\n"
                f"물건종류: {use_name or ptype}\n"
                f"면적: 토지 {land_m2}㎡ / 건물 {bldg_m2}㎡\n"
                f"감정가: {appraisal:,}원 / 최저가: {min_price:,}원 / 유찰: {fail_cnt}회 / 매각기일: {sale_date}\n"
                f"특수권리/유의사항: {special_note or '기재 없음'}\n"
                f"등기/임차 요약: {reg_summary or '기재 없음'}"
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
            is_share = 1 if ("지분" in title or "지분" in special_note or "지분" in analysis.get("special_rights", [])) else 0

            record = {
                "case_number": case_no,
                "source": "대법원경매",
                "title": title,
                "region": region,
                "address": address,
                "property_type": ptype,
                "appraisal_price": appraisal,
                "min_price": min_price,
                "fail_count": fail_cnt,
                "court_name": court_name,
                "sale_date": sale_date,
                "land_area_m2": land_m2,
                "building_area_m2": bldg_m2,
                "status": "신건" if fail_cnt == 0 else "진행중",
                "is_share": is_share,
                "lat": lat if lat > 30 else 0.0,
                "lng": lng if lng > 120 else 0.0,
                "pnu": pnu,
                "road_status": road_status,
                "road_side_raw": road_side_raw,
                "has_road_access": has_road,
                "farmland_cert_required": farmland_cert,
                "asset_category": "부동산",
                "raw_text": raw_text,
                "source_file": "madangs_api",
                **analysis,
            }
            upsert_property(record, db_path=db_path)
            imported += 1

        if len(raw_items) < per_page:
            break
        page_no += 1
        time.sleep(_POLITE_DELAY_SEC)

    return {
        "ok": True,
        "needs_key": False,
        "imported": imported,
        "skipped": skipped,
        "errors": errors,
        "message": f"대법원 경매(경매마당 API) 수집 완료: 신규 {imported}건 등록, 기존 {skipped}건 건너뜀.",
    }
