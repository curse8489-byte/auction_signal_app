from __future__ import annotations

import logging
import os
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import requests

from backend.config import DEFAULT_RATE_LIMIT_SECONDS, DOCS_DIR, ensure_directories
from backend.database import (
    _connect,
    add_property_document,
    add_property_photos,
    get_property,
    get_setting,
    lightweight_update_listing,
    save_registry_analysis,
    sweep_unseen_onbid_listings,
    upsert_property,
)
from backend.gov_apis import auto_enrich_land_road
from backend.ingest_dropbox import REGION_PATTERNS
from backend.registry_analyzer import analyze_registry_text
from backend.signal_engine import analyze_property_text

logger = logging.getLogger(__name__)

ONBID_DETAIL_URL = "https://apis.data.go.kr/B010003/OnbidRlstDtlSrvc2/getRlstDtlInf2"

ONBID_ENDPOINTS: list[tuple[str, dict[str, str]]] = [
    (
        "https://apis.data.go.kr/B010003/OnbidRlstListSrvc2/getRlstCltrList2",
        {"pageNo": "1", "numOfRows": "100", "resultType": "json", "prptDivCd": "0007,0005,0008,0003,0002,0010", "pvctTrgtYn": "N"},
    ),
    (
        "https://apis.data.go.kr/B010003/OnbidRlstListSrvc2/getRlstCltrList2",
        {"pageNo": "1", "numOfRows": "100", "resultType": "json", "prptDivCd": "0007", "pvctTrgtYn": "N"},
    ),
]
ONBID_KAMCO_LIST_URL = ONBID_ENDPOINTS[0][0]

DEMO_ONBID_CASES: list[dict[str, Any]] = [
    {
        "case_number": "온비드-2026-88102",
        "source": "온비드공매",
        "title": "경기도 평택시 비전동 근린상가 1층 (온비드 공매)",
        "region": "경기",
        "address": "경기도 평택시 비전동 1094-3 1층 104호",
        "property_type": "근린상가",
        "appraisal_price": 340_000_000,
        "min_price": 170_000_000,
        "fail_count": 3,
        "raw_text": (
            "[온비드 캠코 압류재산 공매 공고 발췌]\n"
            "물건관리번호: 온비드-2026-88102\n"
            "소재지: 경기도 평택시 비전동 1094-3 1층 104호 (근린생활시설)\n"
            "감정평가액: 3억 4,000만원 / 최저입찰가: 1억 7,000만원 (유찰 3회, 최저가율 50%)\n"
            "특이사항 및 권리분석 메모:\n"
            "- 국세 체납 압류등기 이후 인테리어 업자가 공사대금 8,500만원 유치권을 주장하며 안내문을 부착함.\n"
            "- 현장 확인 결과 폐문부재 상태이며 내부 집기류 철거 후 완전 공실 상태로 점유 흔적 없음.\n"
            "- 공사계약서 및 세금계산서 미제출, 관리비 및 임대차 보증금 정산 분쟁 이력 존재.\n"
            "- 공매 매수인은 명도책임 부담 조건이나 서류상 유치권 성립요건(압류 전 적법 점유) 결여 정황 뚜렷함."
        ),
        "source_file": "onbid_demo_sync",
    },
    {
        "case_number": "온비드-2026-88219",
        "source": "온비드공매",
        "title": "충남 천안시 서북구 성정동 단독주택 공유지분 1/2 (온비드 공매)",
        "region": "충남",
        "address": "충청남도 천안시 서북구 성정동 682-15 (지분 1/2)",
        "property_type": "단독/다가구",
        "appraisal_price": 220_000_000,
        "min_price": 132_000_000,
        "fail_count": 2,
        "raw_text": (
            "[온비드 캠코 압류재산 공매 공고 발췌]\n"
            "물건관리번호: 온비드-2026-88219\n"
            "소재지: 충청남도 천안시 서북구 성정동 682-15\n"
            "감정평가액: 2억 2,000만원 / 최저입찰가: 1억 3,200만원 (유찰 2회, 최저가율 60%)\n"
            "특이사항 및 권리분석 메모:\n"
            "- 토지 및 건물 중 채무자 소유 공유지분 1/2 매각 사건.\n"
            "- 지상 제시외 건물 존재하여 법정지상권 성립여부 불명 기재됨.\n"
            "- 공유자 우선매수신고 가능성 및 공유물분할 청구·협의 매도 여지 검토 필요.\n"
            "- 감정가 대비 40% 할인된 구간으로 현장 임장 및 등기부등본 정밀 열람 가치 높음."
        ),
        "source_file": "onbid_demo_sync",
    },
]


def _extract_region_from_address(address: str) -> str:
    import re

    for region_name, pat in REGION_PATTERNS:
        if re.search(pat, address):
            return region_name
    return "기타"


def _infer_property_type(category_text: str, title_text: str) -> str:
    cat = (category_text or "").strip()
    combined = f"{cat} {title_text}"
    # Check category_text first so address substrings like "전남"/"장전리" never trigger 농지("전")
    if "임야" in cat:
        return "임야"
    if any(k in cat for k in ("전", "답", "과수원", "농지", "목장")):
        return "농지"
    mapping = [
        ("아파트", ["아파트", "주상복합"]),
        ("오피스텔", ["오피스텔"]),
        ("근린상가", ["근린", "상가", "점포", "업무시설"]),
        ("다세대/빌라", ["다세대", "연립", "빌라"]),
        ("단독/다가구", ["단독", "다가구", "주택"]),
        ("공장/창고", ["공장", "창고"]),
        ("임야", ["임야"]),
        ("농지", ["농지", "과수원"]),
        ("토지", ["토지", "대지", "잡종지", "도로"]),
    ]
    for ptype, keywords in mapping:
        if any(kw in combined for kw in keywords):
            return ptype
    return "부동산"


def _safe_int(val: str | None, default: int = 0) -> int:
    if not val:
        return default
    digits = "".join(ch for ch in str(val) if ch.isdigit())
    return int(digits) if digits else default


def _resolve_rate_limit(db_path: Path | None = None) -> float:
    raw = get_setting("rate_limit_seconds", str(DEFAULT_RATE_LIMIT_SECONDS), db_path=db_path)
    try:
        return max(1.0, float(raw))
    except (TypeError, ValueError):
        return float(DEFAULT_RATE_LIMIT_SECONDS)


def _import_demo_cases(
    db_path: Path | None,
    use_gemini: bool,
    gemini_api_key: str,
    reason_message: str,
) -> dict[str, Any]:
    rate_limit = _resolve_rate_limit(db_path=db_path)
    saved_items: list[dict[str, Any]] = []

    for demo in DEMO_ONBID_CASES:
        metadata = {k: v for k, v in demo.items() if k not in ("raw_text", "source_file")}
        analysis = analyze_property_text(
            raw_text=demo["raw_text"],
            metadata=metadata,
            use_gemini=use_gemini,
            gemini_api_key=gemini_api_key,
            rate_limit_seconds=rate_limit,
        )
        record = {
            **metadata,
            **analysis,
            "raw_text": demo["raw_text"],
            "source_file": demo["source_file"],
        }
        upserted = upsert_property(record, db_path=db_path)
        if isinstance(upserted, int):
            fetched = get_property(upserted, db_path=db_path)
            saved_items.append(fetched or {**record, "id": upserted})
        elif isinstance(upserted, dict):
            saved_items.append(upserted)
        else:
            saved_items.append(record)

    return {
        "mode": "demo",
        "imported": len(saved_items),
        "items": [
            {
                "id": it.get("id"),
                "case_number": it.get("case_number"),
                "title": it.get("title"),
                "signal_grade": it.get("signal_grade"),
                "signal_score": it.get("signal_score"),
            }
            for it in saved_items
        ],
        "message": reason_message,
    }


def sync_onbid(
    api_key: str = "",
    max_items: int = 20000,
    db_path: Path | None = None,
    use_gemini: bool = False,
    gemini_api_key: str = "",
) -> dict[str, Any]:
    """Fetch Onbid Kamco public auction listings or import realistic demo cases if no key/network."""
    cleaned_key = (api_key or "").strip()
    if not cleaned_key:
        return _import_demo_cases(
            db_path=db_path,
            use_gemini=use_gemini,
            gemini_api_key=gemini_api_key,
            reason_message=(
                "공공데이터포털(data.go.kr) 온비드 API 키가 설정되지 않아 데모 공매 물건 2건을 불러왔습니다. "
                "상단 [무료 API 설정]에서 data.go.kr 무료 인증키(캠코 공매물건 조회서비스)를 입력하면 "
                "실시간 온비드 공매 물건을 바로 수집할 수 있습니다."
            ),
        )

    # Decode if user pasted an already URL-encoded key from data.go.kr
    decoded_key = unquote(cleaned_key)
    per_page = 100
    max_pages = max(1, min(100, (int(max_items) + per_page - 1) // per_page + 60))

    def _parse_response_items(resp: requests.Response) -> list[dict[str, str]]:
        ct = (resp.headers.get("content-type") or "").lower()
        body_text = resp.text.strip()
        if "json" in ct or body_text.startswith("{"):
            data = resp.json()
            header = (data.get("response") or data).get("header") or {}
            rc = str(header.get("resultCode") or "").strip()
            rm = str(header.get("resultMsg") or "").strip()
            if rc and rc not in ("00", "0", "0000"):
                raise RuntimeError(f"온비드 API 응답 오류 ({rc}): {rm}")
            body = (data.get("response") or data).get("body") or {}
            raw_items = body.get("items") or {}
            if isinstance(raw_items, dict):
                raw_items = raw_items.get("item") or []
            if isinstance(raw_items, dict):
                raw_items = [raw_items]
            return [{str(k): str(v or "") for k, v in it.items()} for it in raw_items if isinstance(it, dict)]

        root = ET.fromstring(resp.content)
        rc = (root.findtext(".//resultCode") or "").strip()
        rm = (root.findtext(".//resultMsg") or "").strip()
        if rc and rc not in ("00", "0", "0000"):
            raise RuntimeError(f"온비드 API 응답 오류 ({rc}): {rm}")
        parsed: list[dict[str, str]] = []
        for node in root.findall(".//item"):
            parsed.append({child.tag: (child.text or "").strip() for child in node})
        return parsed

    def _pick(d: dict[str, str], *keys: str) -> str:
        for k in keys:
            val = d.get(k) or d.get(k.lower()) or d.get(k.upper())
            if val and str(val).strip():
                return str(val).strip()
        return ""

    last_exc: Exception | None = None
    parsed_items: list[dict[str, str]] = []
    used_url = ""

    try:
        from concurrent.futures import ThreadPoolExecutor, as_completed

        for endpoint_url, base_params in ONBID_ENDPOINTS:
            collected_ep: list[dict[str, str]] = []
            # Fetch page 1 first to discover totalCount
            p1_params = {**base_params, "serviceKey": decoded_key, "numOfRows": str(per_page), "pageNo": "1"}
            try:
                r1 = requests.get(endpoint_url, params=p1_params, timeout=15)
                r1.raise_for_status()
                p1_items = _parse_response_items(r1)
                used_url = endpoint_url
                if not p1_items:
                    continue
                collected_ep.extend(p1_items)
                # Discover totalCount from JSON if available
                total_available = 0
                try:
                    j1 = r1.json()
                    total_available = int(((j1.get("response") or j1).get("body") or {}).get("totalCount") or 0)
                except Exception:
                    total_available = 0
                needed_pages = min(
                    max_pages,
                    (total_available + per_page - 1) // per_page if total_available > 0 else max_pages,
                )
            except Exception as ep_exc:
                last_exc = ep_exc
                logger.warning("Onbid endpoint %s page 1 failed: %s", endpoint_url, ep_exc)
                continue

            had_page_error = False
            all_pages_fetched = False
            if needed_pages > 1:
                def _fetch_page(pno: int) -> list[dict[str, str]]:
                    p = {**base_params, "serviceKey": decoded_key, "numOfRows": str(per_page), "pageNo": str(pno)}
                    last_err: Exception | None = None
                    for attempt in range(2):
                        try:
                            resp = requests.get(endpoint_url, params=p, timeout=12)
                            resp.raise_for_status()
                            return _parse_response_items(resp)
                        except Exception as exc:
                            last_err = exc
                            time.sleep(0.4)
                    raise last_err or RuntimeError(f"Onbid page {pno} failed")

                with ThreadPoolExecutor(max_workers=4) as pool:
                    futs = {pool.submit(_fetch_page, pno): pno for pno in range(2, needed_pages + 1)}
                    page_results: dict[int, list[dict[str, str]]] = {}
                    for fut in as_completed(futs):
                        pno = futs[fut]
                        try:
                            page_results[pno] = fut.result()
                        except Exception as p_exc:
                            had_page_error = True
                            logger.warning("Onbid page %d failed: %s", pno, p_exc)
                    for pno in sorted(page_results.keys()):
                        collected_ep.extend(page_results[pno])
                all_pages_fetched = (not had_page_error) and (
                    total_available == 0 or needed_pages * per_page >= total_available
                )
            else:
                all_pages_fetched = True

            if collected_ep:
                parsed_items = collected_ep
                break

        if not parsed_items and last_exc is not None and not used_url:
            raise last_exc

        if not parsed_items:
            return {
                "mode": "live",
                "imported": 0,
                "items": [],
                "message": "온비드 API 연동에 성공했으나 현재 조건에 해당하는 공매 물건이 없습니다.",
            }

        rate_limit = _resolve_rate_limit(db_path=db_path)
        vworld_key = (get_setting("vworld_api_key", "", db_path=db_path) or os.getenv("VWORLD_API_KEY", "") or "").strip()
        sweep_started_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        now_local_ymdh = datetime.now().strftime("%Y-%m-%d %H:%M")
        imported_items: list[dict[str, Any]] = []
        closed_onbid_keywords = ("낙찰", "매각", "개찰완료", "공매취소", "취소", "중지", "수의계약완료", "종료", "종결", "입찰마감")
        terminal_win_keywords = ("낙찰", "매각", "개찰완료", "공매취소", "취소", "중지", "수의계약완료")

        # Group all rounds by cltrMngNo first so a far-future round never overwrites the earliest active round,
        # and any won/cancelled round in the same notice immediately closes the property.
        grouped_rounds: dict[str, list[dict[str, str]]] = {}
        for node in parsed_items:
            dsps_nm = _pick(node, "dspsMthodNm", "DPSL_MTD_NM")
            if dsps_nm and "임대" in dsps_nm and "매각" not in dsps_nm:
                continue
            cltr_mnmt_no = _pick(
                node,
                "cltrMngNo", "CLTR_MNMT_NO", "onbidCltrno", "CLTR_NO", "cltrNo", "pbctNo", "PBCT_NO",
            )
            if not cltr_mnmt_no:
                continue
            grouped_rounds.setdefault(f"온비드-{cltr_mnmt_no}", []).append(node)

        def _extract_bid_close_at(nd: dict[str, str]) -> tuple[str, str]:
            c = _pick(nd, "cltrBidEndDt", "PBCT_CLS_DTM", "pbctClsDtm")
            if len(c) >= 8 and c[:8].isdigit():
                sd = f"{c[:4]}-{c[4:6]}-{c[6:8]}"
                bc = f"{sd} {c[8:10]}:{c[10:12]}" if len(c) >= 12 and c[:12].isdigit() else f"{sd} 23:59"
                return sd, bc
            return "", ""

        def _pick_best_round(rounds: list[dict[str, str]]) -> tuple[dict[str, str], bool]:
            """Return (representative_node, force_closed).

            - If ANY round of the latest notice has a terminal won/cancelled status, force_closed=True.
            - Otherwise pick the earliest upcoming round (bid_close_at >= now_local_ymdh).
            - If all rounds are in the past, pick the latest past round with force_closed=True.
            """
            # Determine latest onbidPbancNo if available
            pbanc_nos = [str(_pick(nd, "onbidPbancNo", "PLNM_NO") or "") for nd in rounds]
            latest_pbanc = max((p for p in pbanc_nos if p), default="")
            same_notice_rounds = (
                [nd for nd in rounds if str(_pick(nd, "onbidPbancNo", "PLNM_NO") or "") == latest_pbanc]
                if latest_pbanc
                else rounds
            )
            for nd in same_notice_rounds:
                st = _pick(nd, "PBCT_CLTR_STAT_NM", "pbctStatNm", "pbancPbctCltrStatNm")
                if any(k in st for k in terminal_win_keywords):
                    return nd, True

            upcoming: list[tuple[str, str, dict[str, str]]] = []
            past: list[tuple[str, dict[str, str]]] = []
            for nd in same_notice_rounds:
                st = _pick(nd, "PBCT_CLTR_STAT_NM", "pbctStatNm", "pbancPbctCltrStatNm")
                _, bc = _extract_bid_close_at(nd)
                nsq = _pick(nd, "pbctNsq", "PBCT_SEQ") or "999"
                is_closed_st = any(k in st for k in closed_onbid_keywords) or ("유찰" in st)
                if not is_closed_st and (not bc or bc >= now_local_ymdh):
                    upcoming.append((bc or "9999-99-99 99:99", nsq.zfill(4), nd))
                else:
                    past.append((bc or "0000-00-00 00:00", nd))
            if upcoming:
                upcoming.sort(key=lambda x: (x[0], x[1]))
                return upcoming[0][2], False
            past.sort(key=lambda x: x[0], reverse=True)
            return (past[0][1] if past else rounds[0]), True

        with _connect(db_path) as _ec_conn:
            existing_cases = {
                str(r[0]) for r in _ec_conn.execute("SELECT case_number FROM properties WHERE case_number LIKE '온비드-%'").fetchall()
            }
        updated_existing = 0

        for case_number, rounds in grouped_rounds.items():
            if len(imported_items) >= max_items:
                break
            node, force_closed = _pick_best_round(rounds)
            cltr_nm = _pick(node, "onbidCltrNm", "CLTR_NM", "cltrNm", "GOODS_NM", "goodsNm")
            sido = _pick(node, "lctnSdnm")
            sgg = _pick(node, "lctnSggnm")
            emd = _pick(node, "lctnEmdNm")
            address = (
                _pick(node, "onbidCltrNm", "LDNM_ADRS", "ldnmAdrs", "NMRD_ADRS", "nmrdAdrs", "CLTR_NM", "cltrNm")
                or f"{sido} {sgg} {emd}".strip()
                or "소재지 미상"
            )
            mcls = _pick(node, "cltrUsgMclsCtgrNm")
            scls = _pick(node, "cltrUsgSclsCtgrNm")
            ctgr = _pick(node, "CTGR_FULL_NM", "ctgrFullNm") or f"{mcls} {scls}".strip()
            prpt_div_nm = _pick(node, "prptDivNm", "PRPT_DIV_NM")
            rqst_org = _pick(node, "rqstOrgNm", "orgNm") or "온비드(캠코)"
            evc_note = _pick(node, "evcRsbyTrgtCont") or "매수인 책임"
            pbct_stat = _pick(node, "PBCT_CLTR_STAT_NM", "pbctStatNm") or "진행중"

            appraisal_price = _safe_int(_pick(node, "apslEvlAmt", "APSL_ASES_AVG_AMT", "apslAsesAvgAmt", "APSL_ASES_AMT"), 0)
            min_price = _safe_int(_pick(node, "lowstBidPrcIndctCont", "MIN_BID_PRC", "minBidPrc"), appraisal_price)
            if appraisal_price == 0 and min_price > 0:
                appraisal_price = min_price
            fail_count = _safe_int(_pick(node, "usbdNft", "USCBD_CNT", "uscbdCnt"), 0)
            begn_dtm = _pick(node, "cltrBidBgngDt", "PBCT_BEGN_DTM", "pbctBegnDtm")
            cls_dtm = _pick(node, "cltrBidEndDt", "PBCT_CLS_DTM", "pbctClsDtm")
            sale_date = ""
            bid_close_at = ""
            if len(cls_dtm) >= 8 and cls_dtm[:8].isdigit():
                sale_date = f"{cls_dtm[:4]}-{cls_dtm[4:6]}-{cls_dtm[6:8]}"
                if len(cls_dtm) >= 12 and cls_dtm[:12].isdigit():
                    bid_close_at = f"{sale_date} {cls_dtm[8:10]}:{cls_dtm[10:12]}"
                else:
                    bid_close_at = f"{sale_date} 23:59"

            is_closed_onbid = force_closed or any(k in pbct_stat for k in closed_onbid_keywords) or (
                bool(bid_close_at) and bid_close_at < now_local_ymdh
            )
            if is_closed_onbid:
                status = "낙찰/종결" if any(k in pbct_stat for k in terminal_win_keywords) else "입찰마감/종결"
            elif "준비" in pbct_stat:
                status = "준비중"
            elif fail_count == 0:
                status = "신건"
            else:
                status = "진행중"

            # Fast zero-extra-HTTP lightweight UPSERT for existing Onbid properties (preserves local PDFs/notes/share tags!)
            if case_number in existing_cases:
                lightweight_update_listing(
                    case_number,
                    min_price=min_price,
                    appraisal_price=appraisal_price,
                    fail_count=fail_count,
                    sale_date=sale_date,
                    bid_close_at=bid_close_at,
                    status=status,
                    last_seen_at=datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
                    db_path=db_path,
                )
                updated_existing += 1
                imported_items.append({"case_number": case_number, "updated_existing": True})
                continue

            try:
                land_area_m2 = float(_pick(node, "landSqms") or 0)
            except ValueError:
                land_area_m2 = 0.0
            try:
                building_area_m2 = float(_pick(node, "bldSqms") or 0)
            except ValueError:
                building_area_m2 = 0.0

            from backend.pnu_resolver import normalize_pnu
            pnu = normalize_pnu(_pick(node, "ltnoPnu", "rdnmPnu"), address, "온비드공매")
            thnl_url = _pick(node, "thnlImgUrlAdr")
            photos = [thnl_url] if thnl_url.startswith("http") else []

            region = _extract_region_from_address(f"{sido} {address}")
            property_type = _infer_property_type(ctgr, cltr_nm)
            title = f"{cltr_nm} ({prpt_div_nm or '온비드 공매'})" if cltr_nm else f"{region} {property_type} ({case_number})"

            is_farmland = property_type == "농지" or scls in ("전", "답", "과수원")
            farmland_cert_required = 1 if is_farmland else -1
            # Skip per-row VWorld HTTP calls during massive bulk imports (>200 new items) so full sync finishes in seconds
            if len(grouped_rounds) > 200 and len(imported_items) - updated_existing >= 40:
                road_info = {"pnu": pnu, "road_status": "정보 미기재", "road_side_raw": "", "has_road_access": -1, "farmland_cert_required": -1}
            else:
                road_info = auto_enrich_land_road(address, pnu, property_type, vworld_key)
            if road_info["pnu"] and not pnu:
                pnu = road_info["pnu"]
            road_status = road_info["road_status"]
            road_side_raw = road_info["road_side_raw"]
            has_road_access = road_info["has_road_access"]
            if farmland_cert_required == -1 and road_info["farmland_cert_required"] != -1:
                farmland_cert_required = road_info["farmland_cert_required"]
            is_share = 1 if ("지분" in cltr_nm or "공유" in cltr_nm) else 0
            is_bankruptcy = any(k in f"{cltr_nm} {prpt_div_nm} {rqst_org}" for k in ("파산", "관재인", "회생", "환가"))
            item_source = "파산자재산" if is_bankruptcy else "온비드공매"

            raw_text = (
                f"[온비드 {prpt_div_nm or '공매'} 실데이터]\n"
                f"물건관리번호: {case_number} / 공매번호: {_pick(node, 'pbctNo')}\n"
                f"소재지: {address}\n"
                f"용도/지목: {ctgr} / 재산구분: {prpt_div_nm}\n"
                f"면적: 토지 {land_area_m2}㎡ / 건물 {building_area_m2}㎡\n"
                f"감정가: {appraisal_price:,}원 / 최저입찰가: {min_price:,}원 / 유찰: {fail_count}회\n"
                f"입찰기간: {begn_dtm} ~ {cls_dtm} ({pbct_stat})\n"
                f"집행기관: {rqst_org} / 명도책임: {evc_note}\n"
                f"배분요구종기: {_pick(node, 'dtbtRqrEdtmCont') or '-'}"
            )

            metadata = {
                "case_number": case_number,
                "source": item_source,
                "title": title[:120],
                "region": region,
                "address": address,
                "property_type": property_type,
                "appraisal_price": appraisal_price,
                "min_price": min_price,
                "fail_count": fail_count,
                "court_name": rqst_org[:24],
                "sale_date": sale_date,
                "bid_close_at": bid_close_at,
                "last_seen_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
                "land_area_m2": land_area_m2,
                "building_area_m2": building_area_m2,
                "status": status,
                "farmland_cert_required": farmland_cert_required,
                "is_share": is_share,
                "occupancy_note": f"{evc_note} (온비드 공매)",
                "pnu": pnu,
                "road_status": road_status,
                "road_side_raw": road_side_raw,
                "has_road_access": has_road_access,
                "photos": photos,
            }

            analysis = analyze_property_text(
                raw_text=raw_text,
                metadata=metadata,
                use_gemini=use_gemini,
                gemini_api_key=gemini_api_key,
                rate_limit_seconds=rate_limit,
            )

            record = {
                **metadata,
                **analysis,
                "raw_text": raw_text,
                "source_file": "onbid_live_api",
            }
            upserted = upsert_property(record, db_path=db_path)
            if isinstance(upserted, int):
                fetched = get_property(upserted, db_path=db_path)
                item_obj = fetched or {**record, "id": upserted}
            elif isinstance(upserted, dict):
                item_obj = upserted
            else:
                item_obj = record

            imported_items.append(
                {
                    "id": item_obj.get("id"),
                    "case_number": item_obj.get("case_number"),
                    "title": item_obj.get("title"),
                    "signal_grade": item_obj.get("signal_grade"),
                    "signal_score": item_obj.get("signal_score"),
                }
            )

        # Safe Sweep: ONLY when full Onbid sync finished cleanly without page errors or unique-item cap truncation
        swept_closed = 0
        if all_pages_fetched and not had_page_error and len(imported_items) > 100 and len(grouped_rounds) <= max_items:
            try:
                swept_closed = sweep_unseen_onbid_listings(sweep_started_at, db_path=db_path)
            except Exception as sw_exc:
                logger.warning("Onbid safe sweep failed: %s", sw_exc)

        # Track B: Auto-classify any Onbid bankruptcy/rehab listings into source='파산재산'
        try:
            from backend.ingest_bankruptcy import sync_bankruptcy_track_b_onbid
            sync_bankruptcy_track_b_onbid(db_path=db_path)
        except Exception:
            pass

        # Live Onbid bid-result sweep: immediately isolate recently awarded/cancelled listings
        awarded_closed = 0
        try:
            from backend.onbid_docs import sync_onbid_awarded_results
            aw_res = sync_onbid_awarded_results(days=14, include_cancelled=False, db_path=db_path)
            awarded_closed = int(aw_res.get("newly_closed") or 0)
        except Exception as aw_exc:
            logger.warning("Onbid awarded-results sweep skipped: %s", aw_exc)

        return {
            "mode": "live",
            "imported": len(imported_items) - updated_existing,
            "updated_existing": updated_existing,
            "swept_closed": swept_closed + awarded_closed,
            "awarded_closed": awarded_closed,
            "items": imported_items[:50],
            "message": f"온비드 실시간 공매 최신화 완료: 신규 {len(imported_items) - updated_existing}건 · 기존 {updated_existing}건 다회차 교정"
            + (f" · 낙찰·취소 {awarded_closed}건 격리" if awarded_closed else "")
            + (f" · 미출현 {swept_closed}건 종결" if swept_closed else ""),
        }

    except Exception as exc:
        logger.warning("Onbid live sync failed, falling back to demo mode: %s", exc)
        return _import_demo_cases(
            db_path=db_path,
            use_gemini=use_gemini,
            gemini_api_key=gemini_api_key,
            reason_message=(
                f"온비드 실시간 API 연결에 실패하여({exc}) 데모 공매 물건 2건으로 대체 불러왔습니다. "
                "네트워크 연결 및 공공데이터포털 인증키(Encoding/Decoding 키)를 확인해 주세요."
            ),
        )


def fetch_onbid_detail_and_attach(
    prop: dict[str, Any],
    api_key: str,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Hydrate a live Onbid property on-demand via OnbidRlstDtlSrvc2/getRlstDtlInf2.

    Automatically fetches:
    - All real photos (`potoUrlList`)
    - Real appraisal report PDFs (`apslEvlClgList` -> downloaded locally to DOCS_DIR for inline viewing!)
    - Real registry rights (`rgstPrmrInfList` -> analyzed by registry_analyzer)
    - Real location, utilization, farmland qualification, and occupancy notes
    """
    import re
    from datetime import datetime, timezone

    cleaned_key = (api_key or "").strip()
    case_number = str(prop.get("case_number") or "")
    if not cleaned_key or not case_number.startswith("온비드-"):
        return prop
    # Skip demo cases
    if prop.get("source_file") == "onbid_demo_sync" or "88102" in case_number or "88219" in case_number or "91204" in case_number:
        return prop
    # Already hydrated ONLY if we have both detailed text AND documents
    existing_docs = prop.get("documents") or []
    existing_raw = str(prop.get("raw_text") or "")
    if existing_docs and "[온비드 상세정보 자동연동]" in existing_raw:
        return prop

    cltr_mng_no = case_number.replace("온비드-", "", 1).strip()
    if not cltr_mng_no:
        return prop

    decoded_key = unquote(cleaned_key)
    try:
        resp = requests.get(
            ONBID_DETAIL_URL,
            params={"serviceKey": decoded_key, "resultType": "json", "cltrMngNo": cltr_mng_no},
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
        body = (data.get("response") or data).get("body") or {}
        raw_items = (body.get("items") or {}).get("item") or []
        if isinstance(raw_items, dict):
            raw_items = [raw_items]
        if not raw_items:
            return prop
        detail = raw_items[0]
    except Exception as exc:
        safe_err = re.sub(r"(?i)(serviceKey|apiKey|key|token)=[^&\s'\"]+", r"\1=***", str(exc))
        logger.warning("Onbid detail fetch failed for %s: %s", case_number, safe_err)
        return prop

    prop_id = prop.get("id")
    if not prop_id:
        return prop

    # 1. All photos from potoUrlList (prefer full-resolution original over small THNL_NM thumbnail)
    photo_urls: list[str] = []
    for p_entry in (detail.get("potoUrlList") or []):
        u = str((p_entry or {}).get("urlAdr") or "").strip()
        u_full = re.sub(r"[&?]downloadImageKind=THNL_NM", "", u, flags=re.IGNORECASE)
        if u_full.startswith("http") and u_full not in photo_urls:
            photo_urls.append(u_full)
    if photo_urls:
        add_property_photos(prop_id, photo_urls, db_path=db_path)

    # 2. Download actual 감정평가서 PDFs from apslEvlClgList into DOCS_DIR for inline viewing!
    ensure_directories()
    safe_case = re.sub(r"[^0-9A-Za-z가-힣_-]+", "_", case_number).strip("._")[:80] or f"prop_{prop_id}"
    doc_dir = DOCS_DIR / safe_case
    apsl_list = detail.get("apslEvlClgList") or []
    seen_pdf_urls: set[str] = set()
    appraisal_lines: list[str] = []
    appraisal_date = ""
    for idx, ap in enumerate(apsl_list[:3], start=1):
        if not isinstance(ap, dict):
            continue
        org = str(ap.get("apslEvlOrgNm") or "감정평가법인").strip()
        ymd = str(ap.get("apslEvlYmd") or "").strip()
        if ymd and not appraisal_date and len(ymd) == 8:
            appraisal_date = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"
        amt = _safe_int(str(ap.get("apslEvlAmt") or ""), 0)
        appraisal_lines.append(f"- {org} ({ymd or '-'}) 평가액: {amt:,}원")
        pdf_url = str(ap.get("urlAdr") or "").strip()
        if pdf_url.startswith("http") and pdf_url not in seen_pdf_urls:
            seen_pdf_urls.add(pdf_url)
            try:
                pdf_resp = requests.get(pdf_url, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
                if pdf_resp.status_code == 200 and len(pdf_resp.content) > 500:
                    doc_dir.mkdir(parents=True, exist_ok=True)
                    fname = f"감정평가서_{idx}_{ymd or 'onbid'}.pdf"
                    (doc_dir / fname).write_bytes(pdf_resp.content)
                    add_property_document(
                        prop_id,
                        {
                            "doc_type": "감정평가서",
                            "filename": fname,
                            "url": f"/media/docs/{safe_case}/{fname}",
                            "uploaded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        },
                        db_path=db_path,
                    )
            except Exception as pdf_exc:
                logger.warning("Onbid appraisal PDF download failed for %s: %s", case_number, pdf_exc)

    # 3. Parse real registry entries from rgstPrmrInfList
    rgst_list = detail.get("rgstPrmrInfList") or []
    rgst_lines: list[str] = []
    for r in rgst_list:
        if not isinstance(r, dict):
            continue
        ymd = str(r.get("rgstYmd") or "").strip()
        if len(ymd) == 8:
            ymd = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"
        div = str(r.get("irstDivNm") or "압류").strip()
        holder = str(r.get("cltrInprNm") or "-").strip()
        amt = _safe_int(str(r.get("inprStngAmt") or ""), 0)
        rgst_lines.append(f"{ymd} {div} 권리자: {holder}" + (f" 채권액: {amt:,}원" if amt else ""))
    if rgst_lines:
        reg_text = "갑구\n" + "\n".join(rgst_lines)
        reg_analysis = analyze_registry_text(reg_text, prop)
        save_registry_analysis(prop_id, reg_analysis, db_path=db_path)

    # 4. Enrich raw_text with real Onbid detail sections & re-score
    loc_txt = str(detail.get("locVntyPscdCont") or "").strip()
    utlz_txt = str(detail.get("utlzPscdCont") or "").strip()
    qual_txt = str(detail.get("purrQlfcCont") or "").strip()
    note_txt = str(detail.get("pytnMtrsCont") or "").strip()
    etc_txt = str(detail.get("cltrEtcCont") or "").strip()
    leas_cnt = len(detail.get("leasInfList") or [])
    ocpy_cnt = len(detail.get("ocpyRelList") or [])

    extra_block = (
        "\n\n[온비드 상세정보 자동연동]\n"
        f"[위치 및 부근현황]\n{loc_txt or '-'}\n"
        f"[이용현황]\n{utlz_txt or '-'}\n"
        f"[매수자격·농취증]\n{qual_txt or '-'}\n"
        f"[유의사항]\n{note_txt or '-'}\n"
        f"[기타/임대·점유]\n임대차 {leas_cnt}건 / 점유관계 {ocpy_cnt}건 {etc_txt}\n"
        f"[감정평가 내역]\n" + ("\n".join(appraisal_lines) if appraisal_lines else "-")
    )
    new_raw_text = existing_raw + extra_block

    updated_prop = get_property(prop_id, db_path=db_path) or prop
    merged_meta = dict(updated_prop)
    merged_meta["raw_text"] = new_raw_text
    if appraisal_date:
        merged_meta["appraisal_date"] = appraisal_date
    # Re-check farmland cert requirement from real purrQlfcCont
    if "농지취득자격증명" in qual_txt and "불필요" not in qual_txt[:80]:
        merged_meta["farmland_cert_required"] = 1
    elif "농지취득자격증명" in qual_txt and "제출 불요" in qual_txt:
        merged_meta["farmland_cert_required"] = 0

    analysis = analyze_property_text(raw_text=new_raw_text, metadata=merged_meta)
    merged_meta.update(analysis)
    res = upsert_property(merged_meta, db_path=db_path)
    return res if isinstance(res, dict) else (get_property(prop_id, db_path=db_path) or updated_prop)
