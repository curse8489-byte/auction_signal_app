"""VWorld Parcel Intelligence, Missgo-style Adjacent Road Ownership Check,
Cadastral Ownership GeoJSON, Applicable Korean Laws, and Multi-Dimensional AI Report.

Uses 100% FREE VWorld APIs (VWORLD_API_KEY from .env or SQLite app_settings)
and free AI providers via backend/ai_analyst.py (Gemini -> SiliconFlow -> Cohere -> rule fallback).
"""

from __future__ import annotations

import math
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import quote

import requests
from shapely.geometry import Point, box as shapely_box, shape

from backend.ai_analyst import (
    _call_cohere,
    _call_gemini,
    _call_siliconflow,
    _clean_occupancy_note,
    _get_keys,
)
from backend.database import get_setting
from backend.gov_apis import (
    classify_road_side_name,
    fetch_vworld_geocode_and_pnu,
    normalize_vworld_pnu,
)
from backend.legal_kb import get_precedents_for_signals
from backend.pnu_resolver import normalize_pnu, resolve_pnu

_TIMEOUT = 10
_HEADERS = {"User-Agent": "AuctionSignalLocalApp/1.0"}
_LAW_SEARCH_BASE = "https://www.law.go.kr/lsSc.do?menuId=1&subMenuId=15&tabMenuId=81&query="

_CACHE_TTL_SEC = 600.0  # 10 minutes in-memory TTL per PNU
_CACHE_LOCK = threading.Lock()
_INTEL_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_GEOJSON_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}

_PUBLIC_OWNER_KEYWORDS = (
    "국유지",
    "국(국토",
    "국(기획",
    "국(농림",
    "국(산림",
    "국(건설",
    "국(재무",
    "국(환경",
    "시유지",
    "도유지",
    "군유지",
    "구유지",
    "시도유지",
    "시·도유지",
    "시군구유지",
    "공유지",
    "국가",
    "지방자치단체",
    "지자체",
    "공공기관",
)


def _law_url(query: str) -> str:
    return f"{_LAW_SEARCH_BASE}{quote(query)}"


def _resolve_vworld_key(vworld_key: str = "") -> str:
    k = (vworld_key or "").strip()
    if k:
        return k
    env_k = (os.getenv("VWORLD_API_KEY", "") or "").strip()
    if env_k:
        return env_k
    try:
        return (get_setting("vworld_api_key", "") or "").strip()
    except Exception:
        return ""


def _is_public_owner(owner_nm: str) -> bool:
    o = (owner_nm or "").strip()
    if not o:
        return False
    if o in ("국", "시", "군", "구", "도"):
        return True
    return any(kw in o for kw in _PUBLIC_OWNER_KEYWORDS)


def _is_road_jibun(jibun: str) -> bool:
    jb = (jibun or "").strip()
    if not jb:
        return False
    return jb.endswith("도") and not jb.endswith("수도")


def _is_ditch_or_stream_jibun(jibun: str) -> bool:
    jb = (jibun or "").strip()
    if not jb:
        return False
    return jb.endswith(("구", "천"))


def _is_road_jimok(jimok: str, jibun: str = "") -> bool:
    jm = (jimok or "").strip()
    if jm == "도로" or "도로" in jm:
        return True
    return _is_road_jibun(jibun)


def _is_valid_korea_coord(lat: float, lng: float) -> bool:
    return 32.0 < lat < 39.5 and 124.0 < lng < 132.5


def _approx_dist_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    dlat = (lat2 - lat1) * 111320.0
    dlng = (lng2 - lng1) * 111320.0 * math.cos(math.radians(lat1 or 37.5))
    return round(math.hypot(dlat, dlng), 1)


def _fetch_possession_attr(pnu: str, vworld_key: str) -> dict[str, Any]:
    """Query VWorld NED getPossessionAttr for ownership, co-owner count, jimok, and change cause."""
    if not pnu or len(pnu) != 19 or not vworld_key:
        return {}
    try:
        resp = requests.get(
            "https://api.vworld.kr/ned/data/getPossessionAttr",
            params={
                "pnu": pnu,
                "format": "json",
                "numOfRows": 20,
                "pageNo": 1,
                "key": vworld_key,
                "domain": "localhost",
            },
            headers=_HEADERS,
            timeout=_TIMEOUT,
        )
        if resp.status_code != 200:
            return {}
        fields = resp.json().get("possessions", {}).get("field", [])
        if isinstance(fields, dict):
            fields = [fields]
        if not fields:
            return {}
        # Pick latest snapshot month (stdrYm) so historical rows don't inflate co-owner count
        latest_ym = max((str(f.get("stdrYm") or "") for f in fields), default="")
        cur_fields = [f for f in fields if str(f.get("stdrYm") or "") == latest_ym] if latest_ym else list(fields)
        cur_fields.sort(
            key=lambda r: (
                str(r.get("ownshipChgDe") or ""),
                str(r.get("lastUpdtDt") or ""),
            ),
            reverse=True,
        )
        row = cur_fields[0]
        raw_cnrs = 0
        for f in cur_fields:
            s_co = str(f.get("cnrsPsnCo") or "0").strip()
            try:
                raw_cnrs = max(raw_cnrs, int(float(s_co)) if s_co else 0)
            except ValueError:
                pass
        distinct_sn = {str(f.get("cnrsPsnSn") or "").strip() for f in cur_fields if str(f.get("cnrsPsnSn") or "").strip()}
        # MOLIT 토지·임야대장(getPossessionAttr) 규칙:
        # cnrsPsnCo = "대표소유자 외 공유인수" (0 = 단독소유 1명, 1 = 2명 공유, 4 = 5명 공유)
        if raw_cnrs >= 1 or len(distinct_sn) >= 2 or len(cur_fields) >= 2:
            co_owners = max(raw_cnrs + 1, len(distinct_sn), len(cur_fields))
        else:
            co_owners = 1
        return {
            "pnu": pnu,
            "posesnSeCodeNm": str(row.get("posesnSeCodeNm") or "").strip(),
            "cnrsPsnCo": co_owners,
            "cnrsPsnCo_raw": raw_cnrs,
            "is_co_owned": co_owners >= 2,
            "lndcgrCodeNm": str(row.get("lndcgrCodeNm") or "").strip(),
            "ownshipChgCauseCodeNm": str(row.get("ownshipChgCauseCodeNm") or "").strip(),
            "ownshipChgDe": str(row.get("ownshipChgDe") or "").strip(),
            "resdncSeCodeNm": str(row.get("resdncSeCodeNm") or "").strip(),
            "pblntfPclnd": int(float(row.get("pblntfPclnd") or 0)),
            "lastUpdtDt": str(row.get("lastUpdtDt") or "").strip(),
            "row_count": len(cur_fields),
        }
    except Exception:
        return {}


def _fetch_land_characteristics(pnu: str, vworld_key: str) -> dict[str, Any]:
    """Query VWorld NED getLandCharacteristics and pick the latest stdrYear."""
    if not pnu or len(pnu) != 19 or not vworld_key:
        return {}
    try:
        resp = requests.get(
            "https://api.vworld.kr/ned/data/getLandCharacteristics",
            params={
                "pnu": pnu,
                "format": "json",
                "numOfRows": 20,
                "pageNo": 1,
                "key": vworld_key,
                "domain": "localhost",
            },
            headers=_HEADERS,
            timeout=_TIMEOUT,
        )
        if resp.status_code != 200:
            return {}
        fields = resp.json().get("landCharacteristicss", {}).get("field", [])
        if isinstance(fields, dict):
            fields = [fields]
        if not fields:
            return {}
        fields.sort(key=lambda r: str(r.get("stdrYear") or ""), reverse=True)
        row = fields[0]
        road_side = str(row.get("roadSideCodeNm") or "").strip()
        past_blind_years = sorted(
            {
                str(r.get("stdrYear") or "").strip()
                for r in fields
                if "맹지" in str(r.get("roadSideCodeNm") or "")
            }
        )
        return {
            "stdr_year": str(row.get("stdrYear") or "").strip(),
            "lndcgrCodeNm": str(row.get("lndcgrCodeNm") or "").strip(),
            "prpos_area_1": str(row.get("prposArea1Nm") or "").strip(),
            "prpos_area_2": str(row.get("prposArea2Nm") or "").strip(),
            "road_side": road_side,
            "road_status": classify_road_side_name(road_side),
            "topography_height": str(row.get("tpgrphHgCodeNm") or "").strip(),
            "topography_shape": str(row.get("tpgrphFrmCodeNm") or "").strip(),
            "land_use_status": str(row.get("ladUseSittnNm") or "").strip(),
            "official_price_m2": int(float(row.get("pblntfPclnd") or 0)),
            "land_area_m2": float(row.get("lndpclAr") or 0),
            "past_blind_years": past_blind_years,
        }
    except Exception:
        return {}


def _fetch_land_use_attr(pnu: str, vworld_key: str) -> list[str]:
    """Query VWorld NED getLandUseAttr to collect zoning / restriction names."""
    if not pnu or len(pnu) != 19 or not vworld_key:
        return []
    try:
        resp = requests.get(
            "https://api.vworld.kr/ned/data/getLandUseAttr",
            params={
                "pnu": pnu,
                "format": "json",
                "numOfRows": 30,
                "pageNo": 1,
                "key": vworld_key,
                "domain": "localhost",
            },
            headers=_HEADERS,
            timeout=_TIMEOUT,
        )
        if resp.status_code != 200:
            return []
        fields = resp.json().get("landUses", {}).get("field", [])
        if isinstance(fields, dict):
            fields = [fields]
        zones: list[str] = []
        for row in fields:
            nm = str(row.get("prposAreaDstrcCodeNm") or "").strip()
            if nm and nm not in zones:
                zones.append(nm)
        return zones[:15]
    except Exception:
        return []


def _fetch_vworld_data_features(
    layer: str,
    vworld_key: str,
    *,
    geom_filter: str = "",
    attr_filter: str = "",
    size: int = 25,
) -> list[dict[str, Any]]:
    """Query VWorld Data API GetFeature for cadastral (LP_PA_CBND_BUBUN) or urban roads (LT_C_UPISUQ151)."""
    if not vworld_key:
        return []
    params: dict[str, Any] = {
        "service": "data",
        "request": "GetFeature",
        "data": layer,
        "key": vworld_key,
        "format": "json",
        "crs": "EPSG:4326",
        "size": str(size),
        "domain": "localhost",
    }
    if geom_filter:
        params["geomFilter"] = geom_filter
    if attr_filter:
        params["attrFilter"] = attr_filter
    try:
        resp = requests.get(
            "https://api.vworld.kr/req/data",
            params=params,
            headers=_HEADERS,
            timeout=_TIMEOUT,
        )
        if resp.status_code != 200:
            return []
        return (
            resp.json()
            .get("response", {})
            .get("result", {})
            .get("featureCollection", {})
            .get("features")
            or []
        )
    except Exception:
        return []


def _resolve_pnu_and_coords(prop: dict[str, Any], vworld_key: str) -> tuple[str, float, float]:
    """Resolve normalized 19-digit PNU and (lat, lng) using property fields, VWorld geocode, and cadastral point lookup."""
    address = str(prop.get("address") or "").strip()
    source = str(prop.get("source") or "").strip()
    try:
        lat = float(prop.get("lat") or 0.0)
        lng = float(prop.get("lng") or 0.0)
    except (TypeError, ValueError):
        lat, lng = 0.0, 0.0

    raw_pnu = str(prop.get("pnu") or "").strip()
    pnu = normalize_pnu(raw_pnu, address, source) if raw_pnu else resolve_pnu(address)

    if (not pnu or not _is_valid_korea_coord(lat, lng)) and address and vworld_key:
        geo = fetch_vworld_geocode_and_pnu(address, vworld_key)
        if geo.get("ok"):
            if not _is_valid_korea_coord(lat, lng):
                try:
                    lat = float(geo.get("lat") or 0.0)
                    lng = float(geo.get("lng") or 0.0)
                except (TypeError, ValueError):
                    pass
            if not pnu and geo.get("pnu"):
                pnu = normalize_pnu(str(geo["pnu"]), address, source)

    # If we have valid coordinates but still no 19-digit PNU, query cadastral polygon at POINT(lng lat)
    if not pnu and _is_valid_korea_coord(lat, lng) and vworld_key:
        pt_feats = _fetch_vworld_data_features(
            "LP_PA_CBND_BUBUN",
            vworld_key,
            geom_filter=f"POINT({lng:.6f} {lat:.6f})",
            size=3,
        )
        if pt_feats:
            cand = str((pt_feats[0].get("properties") or {}).get("pnu") or "").strip()
            if len(cand) == 19 and cand.isdigit():
                pnu = normalize_pnu(cand, address, source) or cand

    # If we have PNU but still no coordinates, fetch subject polygon centroid
    if pnu and not _is_valid_korea_coord(lat, lng) and vworld_key:
        for cp in normalize_vworld_pnu(pnu, address=address) or [pnu]:
            s_feats = _fetch_vworld_data_features(
                "LP_PA_CBND_BUBUN",
                vworld_key,
                attr_filter=f"pnu:=:{cp}",
                size=1,
            )
            if s_feats:
                try:
                    c_pt = shape(s_feats[0]["geometry"]).centroid
                    lat, lng = float(c_pt.y), float(c_pt.x)
                    pnu = cp
                    break
                except Exception:
                    pass

    return pnu, lat, lng


def _match_applicable_laws(
    prop: dict[str, Any],
    intel_core: dict[str, Any],
) -> list[dict[str, str]]:
    """Match applicable Korean statutes & articles based on real detected parcel & auction traits."""
    laws: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    def _add(law: str, article: str, reason: str) -> None:
        key = (law, article)
        if key in seen:
            return
        seen.add(key)
        laws.append(
            {
                "law": law,
                "article": article,
                "reason": reason,
                "law_url": _law_url(f"{law} {article}"),
            }
        )

    ptype = str(prop.get("property_type") or "")
    source = str(prop.get("source") or "")
    title = str(prop.get("title") or "")
    case_no = str(prop.get("case_number") or "")
    raw_text = str(prop.get("raw_text") or "")
    special_rights = [str(r) for r in (prop.get("special_rights") or [])]
    rights_joined = " ".join(special_rights)
    combined = f"{title} {ptype} {rights_joined} {raw_text}"

    jimok = str(intel_core.get("lndcgrCodeNm") or "").strip()
    zones = intel_core.get("zones") or []
    zones_joined = " ".join(str(z) for z in zones)
    co_owners = int(intel_core.get("cnrsPsnCo") or 0)
    road_verdict = str(intel_core.get("road_ownership_verdict") or "")
    road_side = str(intel_core.get("road_side") or "")

    # 1. 농지 (Farmland)
    is_farmland = (
        ptype == "농지"
        or jimok in ("전", "답", "과수원")
        or any(k in jimok for k in ("전", "답", "과수원"))
        or int(prop.get("farmland_cert_required") or -1) == 1
        or "농취증" in rights_joined
    )
    if is_farmland:
        _add(
            "농지법",
            "제8조",
            f"지목 '{jimok or '농지'}' 취득 시 농지취득자격증명 발급 필수(미제출 시 매각불허가·입찰보증금 몰수 위험; 도시지역 주거·상업·공업지역은 예외).",
        )

    # 2. 임야 / 산지 (Forest / Mountain)
    is_forest = (
        ptype == "임야"
        or "임야" in jimok
        or "산지" in zones_joined
        or "산지전용" in combined
    )
    if is_forest:
        _add(
            "산지관리법",
            "제14조",
            f"지목 '{jimok or '임야'}' 개발·건축 시 산지전용허가(경사도·입목축적·진입도로 요건) 및 보전산지 행위제한·산지복구의무 확인 필수.",
        )

    # 3. 사유지도로 / 맹지 (Private road / Landlocked parcel)
    is_road_risk = (
        road_verdict in ("private_risk", "no_road_parcel")
        or "맹지" in road_side
        or "맹지" in str(prop.get("road_status") or "")
        or "사유지" in str(prop.get("road_status") or "")
        or "맹지" in rights_joined
        or "사도" in rights_joined
    )
    if is_road_risk:
        _add(
            "민법",
            "제219조",
            "인접도로가 타인 사유지이거나 법정도로 미접면(맹지) 상태인 경우 주위토지통행권은 최소 통행 범위로 제한되며 손해보상·도로사용승낙·매입 협의가 필요함.",
        )
        _add(
            "건축법",
            "제44조",
            "건축물 대지는 법정도로에 2m 이상 접면해야 하며, 타인 소유 사도·현황도로만 접한 경우 사용승낙서 없이 건축허가가 반려될 수 있음.",
        )

    # 4. 공유지분 / 공유인수 >= 2 (Co-ownership)
    is_co_owned = (
        co_owners >= 2
        or int(prop.get("is_share") or 0) == 1
        or "지분" in rights_joined
        or "공유물분할" in combined
    )
    if is_co_owned:
        is_formal_partition = "공유물분할" in combined or "형식적경매" in combined
        _add(
            "민법",
            "제268조",
            f"공유 필지(VWorld 공유인수 {co_owners}명{', 공유물분할 형식적경매' if is_formal_partition else ''})로 타 공유자와 협의 불발 시 공유물분할청구(현물분할 또는 대금분할 경매) 절차 검토 필요.",
        )
        _add(
            "민사집행법",
            "제140조",
            (
                "일반 지분경매에서는 타 공유자의 공유자 우선매수신고 변수가 존재하나, 공유물분할을 위한 형식적 경매에서는 원칙적으로 공유자 우선매수권이 제한됨(대법원 91마239) — 법원 매각조건 확인 필수."
                if is_formal_partition
                else f"공유지분 경매(공유인수 {co_owners}명) 시 매각기일까지 타 공유자가 최고매수신고가격과 동일 가격으로 우선매수신고 가능."
            ),
        )

    # 5. 유치권 (Lien)
    if "유치권" in combined:
        _add(
            "민법",
            "제320조",
            "유치권 성립을 위해서는 목적물 관련 피담보채권(견련성), 변제기 도래, 압류(경매개시결정 기입등기) 이전부터의 적법·계속 점유가 필수이며 허위·압류후점유 시 배척 가능.",
        )

    # 6. 법정지상권 (Statutory Superficies)
    if "법정지상권" in combined:
        _add(
            "민법",
            "제366조",
            "저당권 설정 당시 토지와 건물이 동일인 소유였는지 여부에 따라 법정지상권 성립이 갈리며, 성립 시 토지소유자는 법원 감정 지료 청구(2년 연체 시 소멸청구) 가능.",
        )

    # 7. 임차권 / 임차인 (Leasehold)
    if any(k in combined for k in ("선순위임차인", "임차권", "임차인", "전입세대", "대항력")):
        _add(
            "주택임대차보호법",
            "제3조",
            "말소기준권리보다 선순위로 점유 및 전입신고를 마친 대항력 임차인의 미배당 보증금은 매수인이 인수하므로 배당요구 종기·확정일자·가장임차인 여부 교차 확인 필수.",
        )

    # 8. 파산재산 (Bankruptcy Estate)
    if source in ("파산재산", "파산자재산") or "파산" in f"{title} {case_no}":
        _add(
            "채무자 회생 및 파산에 관한 법률",
            "제492조",
            "파산재산 부동산 매각은 파산관재인이 법원의 허가를 받아 진행하며, 일반 민사집행 경매와 달리 말소·인수 권리 및 별제권 처리 조건을 공고문·매매계약서에서 직접 확인해야 함.",
        )

    # 9. 분묘기지권 (exclude negative statements like "분묘는 없는 것으로 조사됨")
    if "분묘" in rights_joined or re.search(
        r"분묘(?!\s*(?:는|가|이|도|등은)?\s*(?:없|미발견|부존재|확인되지))",
        combined,
    ):
        _add(
            "장사 등에 관한 법률",
            "제27조",
            "2001년 1월 13일 이후 토지소유자 승낙 없이 설치된 분묘는 분묘기지권 시효취득이 부정되어 굴이·철거 청구가 가능하나, 이전 설치 분묘는 기지권 성립 위험 존재.",
        )

    # 10. 위반건축물
    if "위반건축물" in combined:
        _add(
            "건축법",
            "제80조",
            "위반건축물 시정명령 미이행 시 현 소유자에게 이행강제금이 반복 부과되며 시중은행 담보대출 제한 가능성이 높음.",
        )

    # Fallback baseline statute for court auctions so list is never empty on valid parcels
    if not laws and ("대법원" in source or "타경" in case_no):
        _add(
            "민사집행법",
            "제91조",
            "매각부동산 위의 모든 저당권·압류 등은 말소기준권리를 기준으로 소멸하며, 선순위 지상권·지역권·전세권·유치권 및 대항력 임차권의 인수 여부를 등기부·매각물건명세서로 확인해야 함.",
        )

    return laws


def analyze_parcel_intel(
    prop: dict[str, Any],
    vworld_key: str = "",
    *,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Run full VWorld parcel ownership, land characteristics, adjacent road ownership,
    urban planning road check, and Korean law matching for a property.

    Results are cached in-memory for 10 minutes per normalized PNU.
    """
    key = _resolve_vworld_key(vworld_key)
    if not key:
        return {
            "ok": False,
            "reason": "VWORLD_API_KEY가 설정되지 않았습니다.",
            "pnu": str(prop.get("pnu") or ""),
            "road_ownership_verdict": "unknown",
            "road_ownership_summary": "VWorld API 키 미설정으로 인접도로 소유구분을 조회할 수 없습니다.",
            "applicable_laws": _match_applicable_laws(prop, {}),
        }

    pnu, lat, lng = _resolve_pnu_and_coords(prop, key)
    if not pnu and not _is_valid_korea_coord(lat, lng):
        return {
            "ok": False,
            "reason": "19자리 PNU 및 유효 좌표(lat/lng)를 확인할 수 없습니다.",
            "pnu": "",
            "lat": lat,
            "lng": lng,
            "road_ownership_verdict": "unknown",
            "road_ownership_summary": "지번 PNU 및 좌표 미확정으로 연속지적도·소유정보 실조회를 건너뛰었습니다.",
            "applicable_laws": _match_applicable_laws(prop, {}),
        }

    cache_key = pnu or f"{lat:.5f},{lng:.5f}"
    now_ts = time.time()
    cached_core: dict[str, Any] | None = None
    if not force_refresh:
        with _CACHE_LOCK:
            entry = _INTEL_CACHE.get(cache_key)
            if entry and (now_ts - entry[0]) < _CACHE_TTL_SEC:
                cached_core = dict(entry[1])

    if cached_core is None:
        address = str(prop.get("address") or "").strip()
        cand_pnus = normalize_vworld_pnu(pnu, address=address) if pnu else []
        if not cand_pnus and pnu:
            cand_pnus = [pnu]

        # 1. Fetch subject possession, land characteristics, land use, surrounding cadastral parcels & urban roads in parallel
        bbox_str = (
            f"BOX({lng - 0.0008:.6f},{lat - 0.0007:.6f},{lng + 0.0008:.6f},{lat + 0.0007:.6f})"
            if _is_valid_korea_coord(lat, lng)
            else ""
        )

        def _fetch_subj_pos() -> tuple[str, dict[str, Any]]:
            for cp in cand_pnus:
                res = _fetch_possession_attr(cp, key)
                if res:
                    return cp, res
            return (cand_pnus[0] if cand_pnus else ""), {}

        def _fetch_subj_lc() -> dict[str, Any]:
            for cp in cand_pnus:
                res = _fetch_land_characteristics(cp, key)
                if res:
                    return res
            return {}

        def _fetch_subj_lu() -> list[str]:
            for cp in cand_pnus:
                res = _fetch_land_use_attr(cp, key)
                if res:
                    return res
            return []

        with ThreadPoolExecutor(max_workers=5) as pool:
            f_pos = pool.submit(_fetch_subj_pos)
            f_lc = pool.submit(_fetch_subj_lc)
            f_lu = pool.submit(_fetch_subj_lu)
            f_parcels = (
                pool.submit(
                    _fetch_vworld_data_features,
                    "LP_PA_CBND_BUBUN",
                    key,
                    geom_filter=bbox_str,
                    size=25,
                )
                if bbox_str
                else None
            )
            f_uroads = (
                pool.submit(
                    _fetch_vworld_data_features,
                    "LT_C_UPISUQ151",
                    key,
                    geom_filter=bbox_str,
                    size=10,
                )
                if bbox_str
                else None
            )

            pnu_used, subj_pos = f_pos.result()
            subj_lc = f_lc.result()
            zones = f_lu.result()
            nearby_features = f_parcels.result() if f_parcels else []
            urban_road_features = f_uroads.result() if f_uroads else []

        if pnu_used:
            pnu = pnu_used

        # 2. Identify subject geometry/bbox and select up to 6 priority adjacent parcels
        subj_geom = None
        subj_bbox_geom = None
        pt_geom = Point(lng, lat) if _is_valid_korea_coord(lat, lng) else None

        parsed_feats: list[tuple[dict[str, Any], Any]] = []
        for ft in nearby_features:
            try:
                g = shape(ft["geometry"])
            except Exception:
                continue
            parsed_feats.append((ft, g))
            fpnu = str((ft.get("properties") or {}).get("pnu") or "").strip()
            if pnu and fpnu == pnu:
                subj_geom = g

        # Fallback: find parcel containing (lng, lat) if exact PNU wasn't matched
        if subj_geom is None and pt_geom is not None:
            for ft, g in parsed_feats:
                if g.contains(pt_geom):
                    subj_geom = g
                    if not pnu:
                        fpnu = str((ft.get("properties") or {}).get("pnu") or "").strip()
                        if len(fpnu) == 19:
                            pnu = fpnu
                    break

        if subj_geom is not None:
            minx, miny, maxx, maxy = subj_geom.bounds
            pad = 0.00005  # ~5m tolerance for cadastral seam gaps
            subj_bbox_geom = shapely_box(minx - pad, miny - pad, maxx + pad, maxy + pad)

        adj_candidates: list[dict[str, Any]] = []
        for ft, g in parsed_feats:
            fprops = ft.get("properties") or {}
            apnu = str(fprops.get("pnu") or "").strip()
            if not apnu or apnu == pnu:
                continue
            jibun = str(fprops.get("jibun") or "").strip()
            addr = str(fprops.get("addr") or "").strip()
            is_road_jb = _is_road_jibun(jibun)
            is_water_jb = _is_ditch_or_stream_jibun(jibun)

            touches_bbox = False
            dist_m = 999.0
            if subj_geom is not None:
                try:
                    d_deg = float(subj_geom.distance(g))
                    dist_m = round(d_deg * 111320.0 * math.cos(math.radians(lat or 37.5)), 1)
                    touches_bbox = bool(subj_bbox_geom is not None and subj_bbox_geom.intersects(g)) and dist_m <= 15.0
                except Exception:
                    touches_bbox = False
            elif pt_geom is not None:
                c = g.centroid
                dist_m = _approx_dist_m(lat, lng, float(c.y), float(c.x))
                touches_bbox = dist_m <= 25.0

            # Priority: road (도) touching > road (도) nearby > ditch/stream (구/천) touching > any directly touching parcel
            if not (is_road_jb or is_water_jb or touches_bbox):
                continue

            priority = (
                0 if (is_road_jb and touches_bbox) else
                1 if is_road_jb else
                2 if (is_water_jb and touches_bbox) else
                3 if touches_bbox else
                4
            )
            adj_candidates.append(
                {
                    "pnu": apnu,
                    "jibun": jibun,
                    "addr": addr,
                    "is_road_jibun": is_road_jb,
                    "is_ditch_or_stream": is_water_jb,
                    "touches_subject": touches_bbox,
                    "distance_m": dist_m,
                    "_priority": priority,
                }
            )

        adj_candidates.sort(key=lambda x: (x["_priority"], x["distance_m"]))
        # Deduplicate by PNU and cap at 6 parcels
        selected_adj: list[dict[str, Any]] = []
        seen_apnu: set[str] = set()
        for item in adj_candidates:
            if item["pnu"] in seen_apnu:
                continue
            seen_apnu.add(item["pnu"])
            selected_adj.append(item)
            if len(selected_adj) >= 6:
                break

        # 3. Call getPossessionAttr on selected adjacent parcels in parallel
        adjacent_roads: list[dict[str, Any]] = []
        if selected_adj:
            with ThreadPoolExecutor(max_workers=6) as pool:
                futs = [pool.submit(_fetch_possession_attr, item["pnu"], key) for item in selected_adj]
                for item, fut in zip(selected_adj, futs):
                    pos = fut.result() or {}
                    owner_nm = pos.get("posesnSeCodeNm") or "미확인"
                    jimok_adj = pos.get("lndcgrCodeNm") or ("도로" if item["is_road_jibun"] else "")
                    is_pub = _is_public_owner(owner_nm)
                    is_rd = _is_road_jimok(jimok_adj, item["jibun"])
                    if is_pub:
                        road_class = "public_road"
                        owner_label = f"국가·지자체 소유({owner_nm})"
                        note = "국·공유지 공도(통행·접도 안전)" if is_rd else f"국·공유지({jimok_adj or '인접필지'})"
                    else:
                        road_class = "private_road"
                        owner_label = f"사유지({owner_nm})"
                        note = "타인 소유 사도/임야 — 통행료·사용승낙·도로매입 리스크!"

                    adjacent_roads.append(
                        {
                            "pnu": item["pnu"],
                            "jibun": item["jibun"],
                            "addr": item["addr"],
                            "jimok": jimok_adj or "미확인",
                            "posesnSeCodeNm": owner_nm,
                            "owner_label": owner_label,
                            "cnrsPsnCo": pos.get("cnrsPsnCo", 0),
                            "road_class": road_class,
                            "is_public": is_pub,
                            "is_road_jimok": is_rd,
                            "touches_subject": item["touches_subject"],
                            "distance_m": item["distance_m"],
                            "note": note,
                        }
                    )

        # 4. Summarize urban planning roads (LT_C_UPISUQ151)
        urban_roads_summary: list[dict[str, Any]] = []
        urban_road_overlaps = False
        for uf in urban_road_features:
            uprops = uf.get("properties") or {}
            uname = (
                str(uprops.get("dgm_nm") or uprops.get("label") or uprops.get("road_nm") or uprops.get("mnum") or "도시계획도로")
                .strip()
            )
            overlaps = False
            if subj_geom is not None:
                try:
                    ug = shape(uf["geometry"])
                    overlaps = bool(subj_geom.intersects(ug))
                    if overlaps:
                        urban_road_overlaps = True
                except Exception:
                    pass
            urban_roads_summary.append(
                {
                    "name": uname,
                    "overlaps_subject": overlaps,
                    "dgm_ar": uprops.get("dgm_ar"),
                    "wkt_type": (uf.get("geometry") or {}).get("type", ""),
                }
            )

        # 5. Compute road_ownership_verdict & Korean summary
        public_road_parcels = [r for r in adjacent_roads if r["is_road_jimok"] and r["is_public"]]
        private_road_parcels = [r for r in adjacent_roads if r["is_road_jimok"] and not r["is_public"]]
        touching_private_nonroad = [
            r for r in adjacent_roads if (not r["is_road_jimok"]) and (not r["is_public"]) and r["touches_subject"]
        ]
        road_side = str(subj_lc.get("road_side") or prop.get("road_side_raw") or "").strip()

        if public_road_parcels:
            verdict = "public_ok"
            names = ", ".join(f"{r['jibun']}({r['posesnSeCodeNm']})" for r in public_road_parcels[:3])
            summary = f"인접 국·공유지 법정도로 확인({names}) — 공도 통행·접도 양호."
            if private_road_parcels:
                pnames = ", ".join(f"{r['jibun']}({r['posesnSeCodeNm']})" for r in private_road_parcels[:2])
                summary += f" 단, 인근 사유지 도로({pnames}) 구간 혼재 여부 현장 확인 권장."
        elif private_road_parcels:
            verdict = "private_risk"
            pnames = ", ".join(f"{r['jibun']}({r['posesnSeCodeNm']})" for r in private_road_parcels[:3])
            summary = (
                f"인접 도로 필지({pnames})가 개인·법인 사유지입니다 — "
                "타인 소유 사도/임야 통행료·사용승낙·도로매입 리스크!"
            )
        elif "맹지" in road_side:
            verdict = "no_road_parcel"
            summary = "토지특성표 '맹지'이며 인접 필지에 지목 '도로'가 확인되지 않습니다 — 건축허가 불가·통행권 분쟁 고위험."
        elif touching_private_nonroad and road_side and road_side not in ("지정되지않음", "기타", "미상", "-", "없음"):
            verdict = "private_risk"
            pnames = ", ".join(f"{r['jibun']}({r['jimok']}·{r['posesnSeCodeNm']})" for r in touching_private_nonroad[:3])
            summary = (
                f"토지특성은 '{road_side}'이나 인접 법정도로(지목 '도로')가 없고 맞닿은 필지({pnames})가 사유지입니다 — "
                "타인 소유 사도/임야 현황도로 통과·사용승낙 리스크 확인 필수!"
            )
        elif adjacent_roads:
            verdict = "no_road_parcel"
            summary = (
                f"반경 내 인접 필지 {len(adjacent_roads)}건을 확인했으나 지목 '도로' 필지가 없습니다 "
                f"(토지특성: {road_side or '미기재'})."
            )
        else:
            verdict = "unknown"
            summary = "연속지적도 인접 필지 조회 결과가 부족합니다 (토지이음·현장 직접 확인 필요)."

        if urban_roads_summary:
            if urban_road_overlaps:
                summary += f" [도시계획도로 {len(urban_roads_summary)}건 중 본건 저촉 구간 포착]"
            else:
                summary += f" [인근 도시계획도로 {len(urban_roads_summary)}건 확인]"

        co_owners = int(subj_pos.get("cnrsPsnCo") or 0)
        is_co_owned = co_owners >= 2
        jimok = subj_pos.get("lndcgrCodeNm") or subj_lc.get("lndcgrCodeNm") or ""
        official_price_m2 = subj_lc.get("official_price_m2") or subj_pos.get("pblntfPclnd") or 0

        # Measure free Copernicus DEM elevation & slope + 8-factor development permit feasibility
        from backend.terrain_permit import evaluate_development_feasibility, measure_dem_elevation_slope

        dem_bounds = subj_geom.bounds if subj_geom is not None else None
        dem_data = measure_dem_elevation_slope(lat, lng, bounds=dem_bounds, timeout=4.0)
        dev_feasibility = evaluate_development_feasibility(
            prop={**prop, "road_status": subj_lc.get("road_status") or prop.get("road_status") or "", "prpos_area": subj_lc.get("prpos_area_1") or prop.get("prpos_area") or ""},
            land_char=subj_lc,
            land_use_zones=zones,
            dem_data=dem_data,
        )

        cached_core = {
            "ok": True,
            "pnu": pnu,
            "lat": lat,
            "lng": lng,
            # Subject ownership (getPossessionAttr)
            "posesnSeCodeNm": subj_pos.get("posesnSeCodeNm") or "미확인",
            "cnrsPsnCo": co_owners,
            "is_co_owned": is_co_owned,
            "co_ownership_warning": (
                f"공유 필지 확인 (공유인수 {co_owners}명) — 공유지분 권리관계·공유물분할 및 우선매수신고 확인 필수!"
                if is_co_owned
                else ""
            ),
            "lndcgrCodeNm": jimok,
            "ownshipChgCauseCodeNm": subj_pos.get("ownshipChgCauseCodeNm") or "",
            "ownshipChgDe": subj_pos.get("ownshipChgDe") or "",
            # Land characteristics & land use
            "stdr_year": subj_lc.get("stdr_year") or "",
            "prpos_area_1": subj_lc.get("prpos_area_1") or "",
            "road_side": road_side,
            "road_status": subj_lc.get("road_status") or classify_road_side_name(road_side),
            "topography_height": subj_lc.get("topography_height") or "",
            "topography_shape": subj_lc.get("topography_shape") or "",
            "land_use_status": subj_lc.get("land_use_status") or "",
            "dem_elevation": dem_data,
            "development_feasibility": dev_feasibility,
            "official_price_m2": int(official_price_m2),
            "land_area_m2": float(subj_lc.get("land_area_m2") or 0),
            "past_blind_years": subj_lc.get("past_blind_years") or [],
            "zones": zones,
            # Missgo-style adjacent road ownership check
            "adjacent_roads": adjacent_roads,
            "public_road_count": len(public_road_parcels),
            "private_road_count": len(private_road_parcels),
            "urban_plan_roads": urban_roads_summary,
            "urban_road_overlaps": urban_road_overlaps,
            "road_ownership_verdict": verdict,
            "road_ownership_summary": summary,
            "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        with _CACHE_LOCK:
            _INTEL_CACHE[cache_key] = (now_ts, dict(cached_core))

    applicable_laws = _match_applicable_laws(prop, cached_core)
    return {
        **cached_core,
        "applicable_laws": applicable_laws,
    }


def get_cadastral_ownership_geojson(
    lat: float,
    lng: float,
    subject_pnu: str = "",
    vworld_key: str = "",
    *,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Fetch LP_PA_CBND_BUBUN parcels (BOX ±0.0012 deg, up to 35) + LT_C_UPISUQ151 urban roads (up to 15),
    and tag key parcels (subject + road parcels + nearest neighbors, up to 8) with live ownership_cat.
    """
    key = _resolve_vworld_key(vworld_key)
    try:
        lat_f = float(lat)
        lng_f = float(lng)
    except (TypeError, ValueError):
        return {"ok": False, "error": "유효하지 않은 좌표입니다."}

    if not _is_valid_korea_coord(lat_f, lng_f):
        return {"ok": False, "error": "대한민국 범위 좌표가 아닙니다."}
    if not key:
        return {"ok": False, "error": "VWORLD_API_KEY가 설정되지 않았습니다."}

    norm_subject_pnu = normalize_pnu(subject_pnu) if subject_pnu else ""
    cache_key = f"{lat_f:.5f},{lng_f:.5f}:{norm_subject_pnu}"
    now_ts = time.time()
    if not force_refresh:
        with _CACHE_LOCK:
            entry = _GEOJSON_CACHE.get(cache_key)
            if entry and (now_ts - entry[0]) < _CACHE_TTL_SEC:
                return entry[1]

    bbox_str = f"BOX({lng_f - 0.0012:.6f},{lat_f - 0.0012:.6f},{lng_f + 0.0012:.6f},{lat_f + 0.0012:.6f})"
    with ThreadPoolExecutor(max_workers=2) as pool:
        f_parcels = pool.submit(
            _fetch_vworld_data_features,
            "LP_PA_CBND_BUBUN",
            key,
            geom_filter=bbox_str,
            size=35,
        )
        f_uroads = pool.submit(
            _fetch_vworld_data_features,
            "LT_C_UPISUQ151",
            key,
            geom_filter=bbox_str,
            size=15,
        )
        raw_parcels = f_parcels.result()
        raw_uroads = f_uroads.result()

    pt_geom = Point(lng_f, lat_f)
    subject_candidates = set(normalize_vworld_pnu(norm_subject_pnu)) if norm_subject_pnu else set()
    if norm_subject_pnu:
        subject_candidates.add(norm_subject_pnu)

    enriched_entries: list[dict[str, Any]] = []
    found_subject_pnu = norm_subject_pnu
    for ft in raw_parcels:
        props = dict(ft.get("properties") or {})
        fpnu = str(props.get("pnu") or "").strip()
        jibun = str(props.get("jibun") or "").strip()
        is_road_jb = _is_road_jibun(jibun)
        try:
            geom = shape(ft["geometry"])
            c = geom.centroid
            dist_m = _approx_dist_m(lat_f, lng_f, float(c.y), float(c.x))
            contains_pt = bool(geom.contains(pt_geom))
        except Exception:
            dist_m = 999.0
            contains_pt = False

        is_subj = (fpnu in subject_candidates) if subject_candidates else contains_pt
        if is_subj and not found_subject_pnu and fpnu:
            found_subject_pnu = fpnu

        enriched_entries.append(
            {
                "feature": ft,
                "pnu": fpnu,
                "jibun": jibun,
                "is_subject": is_subj,
                "is_road_jimok": is_road_jb,
                "dist_m": dist_m,
            }
        )

    # If subject_pnu didn't match exact string (e.g. mountain flag diff), fallback to parcel containing point
    if not any(e["is_subject"] for e in enriched_entries):
        for e in enriched_entries:
            try:
                if shape(e["feature"]["geometry"]).contains(pt_geom):
                    e["is_subject"] = True
                    found_subject_pnu = e["pnu"]
                    break
            except Exception:
                continue

    # Select up to 8 key parcels for live getPossessionAttr lookup: subject -> road parcels -> nearest neighbors
    ranked_for_pos = sorted(
        [e for e in enriched_entries if len(e["pnu"]) == 19],
        key=lambda e: (
            0 if e["is_subject"] else 1,
            0 if e["is_road_jimok"] else 1,
            e["dist_m"],
        ),
    )
    key_pnus: list[str] = []
    for e in ranked_for_pos:
        if e["pnu"] not in key_pnus:
            key_pnus.append(e["pnu"])
        if len(key_pnus) >= 8:
            break

    pos_map: dict[str, dict[str, Any]] = {}
    if key_pnus:
        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = {p: pool.submit(_fetch_possession_attr, p, key) for p in key_pnus}
            for p, fut in futs.items():
                pos_map[p] = fut.result() or {}

    counts = {
        "subject": 0,
        "road_public": 0,
        "road_private": 0,
        "state_public": 0,
        "private": 0,
    }
    out_parcel_features: list[dict[str, Any]] = []
    for e in enriched_entries:
        ft = e["feature"]
        props = dict(ft.get("properties") or {})
        fpnu = e["pnu"]
        pos = pos_map.get(fpnu) or {}
        owner_nm = pos.get("posesnSeCodeNm") or ""
        jimok = pos.get("lndcgrCodeNm") or ("도로" if e["is_road_jimok"] else "")
        is_rd = _is_road_jimok(jimok, e["jibun"])
        is_pub = _is_public_owner(owner_nm)

        if e["is_subject"]:
            cat = "subject"
        elif is_rd and is_pub:
            cat = "road_public"
        elif is_rd:
            cat = "road_private"
        elif is_pub:
            cat = "state_public"
        else:
            cat = "private"

        counts[cat] += 1
        props.update(
            {
                "pnu": fpnu,
                "jibun": e["jibun"],
                "is_subject": e["is_subject"],
                "is_road_jimok": is_rd,
                "ownership_cat": cat,
                "posesnSeCodeNm": owner_nm or "미조회",
                "cnrsPsnCo": pos.get("cnrsPsnCo", 0),
                "lndcgrCodeNm": jimok,
                "ownership_checked": fpnu in pos_map and bool(owner_nm),
            }
        )
        out_parcel_features.append(
            {
                "type": "Feature",
                "geometry": ft.get("geometry"),
                "properties": props,
            }
        )

    out_uroad_features: list[dict[str, Any]] = []
    for uf in raw_uroads:
        uprops = dict(uf.get("properties") or {})
        out_uroad_features.append(
            {
                "type": "Feature",
                "geometry": uf.get("geometry"),
                "properties": uprops,
            }
        )

    payload = {
        "ok": True,
        "parcels": {"type": "FeatureCollection", "features": out_parcel_features},
        "urban_roads": {"type": "FeatureCollection", "features": out_uroad_features},
        "summary": {
            "subject_pnu": found_subject_pnu,
            "total_parcels": len(out_parcel_features),
            "checked_ownership": sum(1 for p in key_pnus if pos_map.get(p)),
            "road_public_count": counts["road_public"],
            "road_private_count": counts["road_private"],
            "state_public_count": counts["state_public"],
            "private_count": counts["private"],
            "urban_road_count": len(out_uroad_features),
        },
    }
    with _CACHE_LOCK:
        _GEOJSON_CACHE[cache_key] = (now_ts, payload)
    return payload


def _build_multidimensional_prompt(prop: dict[str, Any], intel: dict[str, Any]) -> str:
    docs = prop.get("documents") or []
    doc_types = sorted({str(d.get("doc_type") or "") for d in docs if isinstance(d, dict) and d.get("doc_type")})
    doc_status = ", ".join(doc_types) if doc_types else "확보된 공식 서류 없음 (원문 요약 기반)"

    appraisal = int(prop.get("appraisal_price") or 0)
    min_p = int(prop.get("min_price") or 0)
    ratio = round((min_p / appraisal) * 100.0, 1) if appraisal > 0 else 0.0
    occ_note = _clean_occupancy_note(str(prop.get("occupancy_note") or ""))
    clean_raw = re.sub(r"<!--.*?-->", "", str(prop.get("raw_text") or ""), flags=re.DOTALL).strip()

    adj_lines = []
    for nb in (intel.get("adjacent_roads") or [])[:6]:
        adj_lines.append(
            f"  * {nb.get('jibun')} | 지목:{nb.get('jimok')} | 소유:{nb.get('posesnSeCodeNm')} "
            f"| 구분:{nb.get('road_class')} | 거리:{nb.get('distance_m')}m | 판정:{nb.get('note')}"
        )
    adj_block = "\n".join(adj_lines) if adj_lines else "  * 조회된 인접 도로/경계 필지 없음"

    law_lines = []
    for lw in intel.get("applicable_laws") or []:
        law_lines.append(f"  * {lw.get('law')} {lw.get('article')}: {lw.get('reason')}")
    law_block = "\n".join(law_lines) if law_lines else "  * 특이 적용 법령 없음"

    return (
        "당신은 대한민국 최상위 부동산 경매·공매 권리분석사 겸 토지개발 실무 변호사입니다.\n"
        "오직 아래 제공된 [법원·공매 원문], [VWorld 필지·소유·인접도로 실조회], [적용 법령] 데이터만 근거로 분석하세요.\n"
        "데이터에 없는 권리·사실은 절대 지어내지 말고, 미확보 서류로 확인 불가한 사항은 명확히 분리하세요.\n\n"
        f"[1. 물건 기본 및 확보 서류]\n"
        f"- 사건번호: {prop.get('case_number')} / 출처: {prop.get('source')} / 법원: {prop.get('court_name') or '-'}\n"
        f"- 물건종류: {prop.get('property_type')} / 주소: {prop.get('address')} (PNU: {intel.get('pnu') or prop.get('pnu') or '-'})\n"
        f"- 감정가: {appraisal:,}원 / 최저가: {min_p:,}원 (최저가율 {ratio}%) / 유찰: {prop.get('fail_count', 0)}회 / 매각기일: {prop.get('sale_date') or '-'}\n"
        f"- 면적: 토지 {prop.get('land_area_m2', 0)}㎡ / 건물 {prop.get('building_area_m2', 0)}㎡\n"
        f"- 특수권리: {', '.join(prop.get('special_rights') or []) or '없음'} / 공유지분여부: {bool(prop.get('is_share')) or bool(intel.get('is_co_owned'))}\n"
        f"- 확보 서류: {doc_status}\n"
        f"- 점유/명도 현황: {occ_note}\n\n"
        f"[2. VWorld 필지 인텔리전스 실조회]\n"
        f"- 본건 소유구분: {intel.get('posesnSeCodeNm') or '-'} / 공유인수: {intel.get('cnrsPsnCo', 0)}명"
        f" / 변동원인: {intel.get('ownshipChgCauseCodeNm') or '-'} ({intel.get('ownshipChgDe') or '-'})\n"
        f"- 지목: {intel.get('lndcgrCodeNm') or '-'} / 용도지역: {intel.get('prpos_area_1') or '-'}\n"
        f"- 도로접면(토지특성): {intel.get('road_side') or '-'} / 지형고저·형상: {intel.get('topography_height') or '-'}·{intel.get('topography_shape') or '-'}\n"
        f"- 개별공시지가: {int(intel.get('official_price_m2') or 0):,}원/㎡ ({intel.get('stdr_year') or '-'}년)\n"
        f"- 토지이용계획 구역: {', '.join(intel.get('zones') or []) or '미조회'}\n"
        f"- 인접도로 소유 판정: [{intel.get('road_ownership_verdict')}] {intel.get('road_ownership_summary')}\n"
        f"- 도시계획도로: {len(intel.get('urban_plan_roads') or [])}건 (저촉여부: {'저촉' if intel.get('urban_road_overlaps') else '미저촉'})\n"
        f"- 인접 필지 소유 실조회:\n{adj_block}\n\n"
        f"[3. 자동 매칭 적용 법령]\n{law_block}\n\n"
        f"{_format_extra_permit_and_galmaegi_block(prop, intel)}\n\n"
        f"[4. 법원·공매 원문 및 서류 텍스트]\n{clean_raw[:3500]}\n\n"
        "아래 6개 섹션 번호와 제목을 정확히 지켜 날카롭고 실전적인 한국어 입찰·수익 분석 리포트를 작성하세요 (허가 불가 사유와 가능 조건을 명확히 구분, 뻔한 원론 금지):\n"
        "1. [물건 실체·지목·용도지역 정밀 분석]\n"
        "2. [인접도로 국·사유지 & 맹지/통행권 판정]\n"
        "3. [권리·등기·지분 리스크와 적용 법률·해결 전략]\n"
        "4. [허가 가능 업종 · 핵심 허가조건 (건축/개발행위/전용/조례 기준)]\n"
        "5. [최고 수익 활용 시나리오 Top 3 & 수익 극대화 전략]\n"
        "6. [적정 입찰 전략 및 임장 필수 체크리스트]\n"
    )


def compute_usage_permit_matrix(prop: dict[str, Any], intel: dict[str, Any] | None = None) -> list[dict[str, str]]:
    """Evaluate 6 high-demand Korean real-estate revenue usages (가능/조건부/불가) from VWorld zoning, road, jimok & slope."""
    it = intel or {}
    prpos = str(it.get("prpos_area_1") or prop.get("prpos_area") or "").strip()
    zones = [str(z) for z in (it.get("zones") or prop.get("land_use_zones") or []) if str(z).strip()]
    zones_blob = " ".join(zones)
    jimok = str(it.get("lndcgrCodeNm") or it.get("jimok") or prop.get("jimok") or "").strip()
    road_side = str(it.get("road_side") or prop.get("road_side_raw") or "").strip()
    road_status = str(prop.get("road_status") or "").strip()
    road_verdict = str(it.get("road_ownership_verdict") or "").strip()
    raw_t = str(prop.get("raw_text") or "")

    is_river = ("하천" in jimok) or ("하천구역" in zones_blob)
    is_greenbelt = "개발제한구역" in zones_blob
    is_water_prot = "상수원보호구역" in zones_blob
    is_livestock_ban = "가축사육제한" in zones_blob
    is_preserv_forest = "보전산지" in zones_blob or "자연환경보전" in prpos
    is_agri_promo = "농업진흥구역" in zones_blob or "농림지역" in prpos
    is_blind = (
        "맹지" in road_side
        or "맹지" in road_status
        or "맹지" in raw_t
        or road_verdict in ("private_nonroad_trap", "no_road_parcel")
    )
    is_plan_mgmt = "계획관리" in prpos
    is_urban_comm = any(k in prpos for k in ("상업지역", "준주거", "준공업", "일반주거"))
    slope_val = prop.get("slope_deg")
    if slope_val is None:
        slope_val = ((it.get("dev_feasibility") or {}).get("slope_deg"))
    high_slope = isinstance(slope_val, (int, float)) and float(slope_val) >= 20.0

    def _item(name: str, status: str, reason: str, cond: str) -> dict[str, str]:
        return {"name": name, "status": status, "reason": reason, "key_condition": cond}

    out: list[dict[str, str]] = []

    # 1. 단독·전원주택
    if is_river or is_greenbelt:
        out.append(_item("단독·전원주택", "불가", f"{'하천구역' if is_river else '개발제한구역'}으로 신규 주택 건축 원칙 제한", "행위제한 예외·점용허가 여부 관청 확인"))
    elif is_blind or high_slope:
        out.append(_item("단독·전원주택", "조건부", f"{'지적도상 맹지' if is_blind else f'경사도 {slope_val}° 주의'} — 건축법상 도로 확보 시 가능", "폭 4m 도로지정/사용승낙서 + 개발행위허가"))
    elif is_plan_mgmt or is_urban_comm or "생산관리" in prpos or "자연녹지" in prpos:
        out.append(_item("단독·전원주택", "가능", f"{prpos or '해당 용도지역'} + 접도 양호로 주택 건축 유리", "건폐율·용적률 조례 및 농지/산지전용비 산정"))
    else:
        out.append(_item("단독·전원주택", "조건부", f"{prpos or '용도지역 확인 필요'} 기준 농어업인 주택 등 제한적 허용", "시·군 도시계획조례 허용 건축물 확인"))

    # 2. 근린상가·카페
    if is_river or is_greenbelt or is_agri_promo or is_preserv_forest:
        out.append(_item("근린상가·카페", "불가", "공법상 보전·제한 구역으로 근린생활시설 신축 제한", "기존 합법 건축물 용도변경 외 신규 불가"))
    elif is_blind:
        out.append(_item("근린상가·카페", "조건부", "맹지 상태에서는 영업용 건축허가 불가", "건축법상 진입도로 확보 + 주차대수 충족"))
    elif is_urban_comm or is_plan_mgmt:
        out.append(_item("근린상가·카페", "가능", f"{prpos}에서 1·2종 근린생활시설(카페·음식점) 입점 유리", "정화조 용량·배출시설 제한·주차 기준 확인"))
    else:
        out.append(_item("근린상가·카페", "조건부", f"{prpos or '비도시지역'} 내 규모 제한(예: 1종 근생 소규모)", "지자체 도시계획조례 허용 면적 확인"))

    # 3. 물류·근린창고
    if is_river or is_greenbelt or is_water_prot:
        out.append(_item("물류·근린창고", "불가", "하천·상수원·개발제한구역 내 창고 신축 제한", "야적·가설건축물도 관청 허가 여부 사전 확인"))
    elif is_blind:
        out.append(_item("물류·근린창고", "조건부", "화물차 진입도로 미확보 시 창고 허가·임대 곤란", "폭 4~6m 진입로 확보 및 도로점용허가"))
    elif is_plan_mgmt or "공업" in prpos or "생산관리" in prpos:
        out.append(_item("물류·근린창고", "가능", f"{prpos} 내 창고·소형 물류 임대 수익화 적합", "대형차 회전반경·소음/민원·건폐율 40% 검토"))
    else:
        out.append(_item("물류·근린창고", "조건부", "농업용 창고 위주 제한 허용 가능성", "농업경영체 등록 또는 용도지역별 조례 확인"))

    # 4. 야영장·글램핑
    if is_river or is_water_prot:
        out.append(_item("야영장·글램핑", "불가", "하천구역·상수원보호구역 내 숙박·야영시설 엄격 제한", "침수 위험 및 수질오염 총량 규제 확인"))
    elif is_plan_mgmt or "보전관리" in prpos or "자연녹지" in prpos:
        st = "조건부" if (is_blind or high_slope) else "가능"
        out.append(_item("야영장·글램핑", st, "관광진흥법상 야영장업 등록 가능 권역 (경사·진입로 관건)", "진입도로·소방안전기준·오수처리시설 확보"))
    else:
        out.append(_item("야영장·글램핑", "조건부", f"{prpos or '해당 지역'} 지자체 야영장 입지 기준 개별 심의 필요", "관광과·건축과 사전 협의 필수"))

    # 5. 애견운동장·호텔
    if is_river or is_greenbelt or is_livestock_ban:
        why = "가축사육제한구역 지정(동물위탁관리업 제한 주의)" if is_livestock_ban else "하천·개발제한구역 건축 제한"
        out.append(_item("애견운동장·호텔", "불가" if (is_river or is_greenbelt) else "조건부", why, "지자체 가축사육제한조례·동물보호법 거리제한 확인"))
    elif is_blind:
        out.append(_item("애견운동장·호텔", "조건부", "방문자 차량 진입로·주차장 확보 시 수익성 높음", "진입도로 확보 + 소음 민원 이격거리 점검"))
    elif is_plan_mgmt or is_urban_comm:
        out.append(_item("애견운동장·호텔", "가능", f"{prpos} + 가축제한 미지정으로 애견카페·운동장 유리", "동물위탁관리업 등록·주차장·펜스 설치"))
    else:
        out.append(_item("애견운동장·호텔", "조건부", "용도지역별 동물관련시설 허용 여부 조례 확인 필요", "시·군청 축산과·건축과 입지 가능 확인"))

    # 6. 농막·주말농장·태양광
    if is_river:
        out.append(_item("농막·주말농장", "조건부", "현황 농지 경작·주말농장 활용 가능(고정 공작물·농막 설치는 하천점용 협의)", "하천과 점용허가 + 농취증 발급 여부 필수 확인"))
    elif any(k in jimok for k in ("전", "답", "과수원")) or "농지" in str(prop.get("property_type") or ""):
        out.append(_item("농막·체류형쉼터", "가능", "농지 현황 유지 시 농막(20㎡)·농촌체류형쉼터(33㎡) 설치 유리", "농지법상 농취증·가설건축물 축조신고"))
    else:
        out.append(_item("농막·태양광·임대", "조건부", "나대지 야적장·주차장 또는 소규모 태양광(이격거리 조례 확인) 검토", "지자체 태양광 이격거리 조례·한전 계통연계 확인"))

    return out


def _format_extra_permit_and_galmaegi_block(prop: dict[str, Any], intel: dict[str, Any]) -> str:
    matrix = intel.get("usage_matrix") or compute_usage_permit_matrix(prop, intel)
    lines = ["[3-B. 업종별 허가 가능 신호등 & 시·군·구 조례]"]
    for m in matrix:
        lines.append(f"- {m['name']}: [{m['status']}] {m['reason']} (핵심조건: {m['key_condition']})")
    try:
        from backend.legal_kb import build_ordinance_link

        oq, ou = build_ordinance_link(
            str(prop.get("region") or ""),
            str(prop.get("property_type") or ""),
            address=str(prop.get("address") or ""),
        )
        lines.append(f"- 관할 시·군·구 조례: {oq} ({ou})")
    except Exception:
        pass
    try:
        from backend.galmaegi_kb import format_galmaegi_prompt_block

        g_block, _ = format_galmaegi_prompt_block(prop, limit=4)
        if g_block:
            lines.append("\n[3-C. 실전 권리 공략 · 해결 전략 & 주의 기준]")
            lines.append(g_block)
    except Exception:
        pass
    return "\n".join(lines)


def _rule_multidimensional_report(prop: dict[str, Any], intel: dict[str, Any]) -> str:
    """Rich, deterministic multi-dimensional Korean report when all external AI APIs are unavailable/rate-limited."""
    appraisal = int(prop.get("appraisal_price") or 0)
    min_p = int(prop.get("min_price") or 0)
    ratio = round((min_p / appraisal) * 100.0, 1) if appraisal > 0 else 0.0
    land_m2 = float(prop.get("land_area_m2") or intel.get("land_area_m2") or 0.0)
    bldg_m2 = float(prop.get("building_area_m2") or 0.0)
    official_m2 = int(intel.get("official_price_m2") or 0)
    est_official_total = int(round(official_m2 * land_m2)) if (official_m2 > 0 and land_m2 > 0) else 0

    docs = prop.get("documents") or []
    doc_names = [str(d.get("doc_type") or "") for d in docs if isinstance(d, dict) and d.get("doc_type")]
    missing_docs = [d for d in ("등기부등본", "매각물건명세서", "현황조사서", "감정평가서") if d not in doc_names]

    adj_lines = []
    for nb in (intel.get("adjacent_roads") or [])[:5]:
        adj_lines.append(
            f"  - {nb.get('jibun')} (지목: {nb.get('jimok')}, 소유: {nb.get('posesnSeCodeNm')}, 거리 {nb.get('distance_m')}m) → {nb.get('note')}"
        )
    if not adj_lines:
        adj_lines.append("  - 인접 도로 필지 미확인 (지적도 및 현장 현황도로 직접 확인 필요)")

    law_lines = [
        f"  - {lw['law']} {lw['article']}: {lw['reason']}"
        for lw in (intel.get("applicable_laws") or [])[:6]
    ]
    if not law_lines:
        law_lines.append("  - 민사집행법 제91조: 말소기준권리 대비 인수·소멸 권리 기본 검토 필요")

    special_rights = prop.get("special_rights") or []
    co_owners = int(intel.get("cnrsPsnCo") or 0)
    co_txt = (
        f"공유 필지(공유인수 {co_owners}명)로 확인됨"
        if co_owners >= 2
        else (f"소유구분 '{intel.get('posesnSeCodeNm') or '미확인'}' (공유인수 {co_owners}명)")
    )

    checklist: list[str] = []
    if intel.get("road_ownership_verdict") in ("private_risk", "no_road_parcel"):
        checklist.append("진입도로 필지 등기부 발급 및 소유자 토지사용승낙서·도로 매입 가능성 사전 타진")
    if co_owners >= 2 or prop.get("is_share"):
        checklist.append("전체 공유자 지분 구성·현장 점유 공유자 확인 및 형식적경매/일반지분경매 우선매수 조건 점검")
    if any(k in str(intel.get("lndcgrCodeNm") or "") for k in ("임야", "전", "답", "과수원")):
        checklist.append("관할 시·군·구청 산림과/농지과에 산지전용·농취증 발급 요건 및 복구의무 유무 확인")
    if missing_docs:
        checklist.append(f"미확보 공식 서류({', '.join(missing_docs)}) 열람 후 숨은 인수권리 최종 검증")
    checklist.append("현장 임장으로 경계·분묘·무단점유·제시외 건물 유무 및 인근 실거래 급매가 확인")

    zones_txt = ", ".join((intel.get("zones") or [])[:6]) or "별도 공법구역 미조회"
    sec1 = (
        "1. [물건 실체·지목·용도지역 정밀 분석]\n"
        f"- 소재지/물건: {prop.get('address') or '-'} ({prop.get('property_type') or '-'}, 지목: {intel.get('lndcgrCodeNm') or '-'})\n"
        f"- 용도지역/지형: {intel.get('prpos_area_1') or '미기재'} / 지형고저 {intel.get('topography_height') or '-'} · 형상 {intel.get('topography_shape') or '-'}\n"
        f"- 면적/공시지가: 토지 {land_m2:,.1f}㎡, 건물 {bldg_m2:,.1f}㎡ / 개별공시지가 {official_m2:,}원/㎡"
        + (f" (토지 공시지가 환산 약 {est_official_total:,}원)" if est_official_total > 0 else "")
        + f"\n- 공법상 용도지구·구역: {zones_txt}"
    )
    sec2 = (
        "2. [인접도로 국·사유지 & 맹지/통행권 판정]\n"
        f"- 최종 접도 판정: [{intel.get('road_ownership_verdict') or 'unknown'}] {intel.get('road_ownership_summary') or '-'}\n"
        f"- 토지특성 도로접면: {intel.get('road_side') or '미기재'} / 도시계획도로: {len(intel.get('urban_plan_roads') or [])}건"
        + (" (본건 저촉)" if intel.get("urban_road_overlaps") else "")
        + "\n- 인접 필지 소유 실조회:\n"
        + "\n".join(adj_lines)
    )
    sec3 = (
        "3. [권리·등기·지분 리스크와 적용 법률]\n"
        f"- 소유·공유 현황: {co_txt} / 특수권리 태그: {', '.join(special_rights) or '특이태그 없음'}\n"
        f"- 확보 서류: {', '.join(doc_names) or '없음'} / 미확보 서류: {', '.join(missing_docs) or '없음'}\n"
        f"- 점유/명도 메모: {_clean_occupancy_note(str(prop.get('occupancy_note') or ''))}\n"
        "- 핵심 적용 법률:\n"
        + "\n".join(law_lines)
    )
    sec4 = (
        "4. [적정 입찰 전략 및 임장 필수 체크리스트]\n"
        f"- 가격 구조: 감정가 {appraisal:,}원 대비 최저가 {min_p:,}원 (최저가율 {ratio}%, 유찰 {prop.get('fail_count', 0)}회).\n"
        f"- 입찰 전략: 최저가 {min_p:,}원 기준으로 취득세·명도/분할소송비·도로 확보비용(해당 시)을 보수적으로 차감한 순마진 상한선 내에서 응찰하세요.\n"
        "- 임장 필수 체크리스트:\n"
        + "\n".join(f"  {i}. {c}" for i, c in enumerate(checklist[:5], 1))
    )
    return f"{sec1}\n\n{sec2}\n\n{sec3}\n\n{sec4}"


def generate_multidimensional_ai_report(
    prop: dict[str, Any],
    parcel_intel: dict[str, Any] | None = None,
    *,
    vworld_key: str = "",
) -> dict[str, Any]:
    """Generate a deep 4-section multidimensional bidding report combining property docs,
    VWorld parcel/road ownership intelligence, and matched Korean statutes.

    AI provider priority: Gemini -> SiliconFlow -> Cohere -> deterministic multidimensional fallback.
    """
    intel = parcel_intel if isinstance(parcel_intel, dict) and parcel_intel else analyze_parcel_intel(prop, vworld_key)
    applicable_laws = intel.get("applicable_laws") or _match_applicable_laws(prop, intel)
    precedents = get_precedents_for_signals(
        list(prop.get("special_rights") or []),
        [],
    )

    prompt = _build_multidimensional_prompt(prop, {**intel, "applicable_laws": applicable_laws})

    # Provider chain: Gemini -> SiliconFlow -> Cohere -> Rule fallback
    gm_keys = _get_keys("GEMINI_API_KEYS", "GEMINI_API_KEY")
    if gm_keys:
        res = _call_gemini(prompt, gm_keys)
        if res:
            return {
                "ok": True,
                "live_ai": True,
                "provider": res[1],
                "report": res[0],
                "parcel_intel": intel,
                "applicable_laws": applicable_laws,
                "precedents": precedents,
            }

    sf_keys = _get_keys("SILICONFLOW_API_KEYS", "SILICONFLOW_API_KEY")
    if sf_keys:
        res = _call_siliconflow(prompt, sf_keys)
        if res:
            return {
                "ok": True,
                "live_ai": True,
                "provider": res[1],
                "report": res[0],
                "parcel_intel": intel,
                "applicable_laws": applicable_laws,
                "precedents": precedents,
            }

    co_keys = _get_keys("COHERE_API_KEYS", "COHERE_API_KEY")
    if co_keys:
        res = _call_cohere(prompt, co_keys)
        if res:
            return {
                "ok": True,
                "live_ai": True,
                "provider": res[1],
                "report": res[0],
                "parcel_intel": intel,
                "applicable_laws": applicable_laws,
                "precedents": precedents,
            }

    return {
        "ok": True,
        "live_ai": False,
        "provider": "다차원 정밀 규칙 분석 엔진 (AI 폴백)",
        "report": _rule_multidimensional_report(prop, {**intel, "applicable_laws": applicable_laws}),
        "parcel_intel": intel,
        "applicable_laws": applicable_laws,
        "precedents": precedents,
    }


def answer_property_question(
    prop: dict[str, Any],
    question: str,
    parcel_intel: dict[str, Any] | None = None,
    history: list[dict[str, str]] | None = None,
    *,
    vworld_key: str = "",
) -> dict[str, Any]:
    """Contextual Q&A assistant for a single property using VWorld intel, usage permit matrix,
    municipal ordinances, Supreme Court precedents, and distilled Galmaegi 2,102-case KB."""
    q = (question or "").strip()
    if not q:
        return {"ok": False, "answer": "질문 내용을 입력해 주세요.", "provider": "-"}

    intel = parcel_intel if isinstance(parcel_intel, dict) and parcel_intel else analyze_parcel_intel(prop, vworld_key)
    usage_matrix = intel.get("usage_matrix") or compute_usage_permit_matrix(prop, intel)
    extra_block = _format_extra_permit_and_galmaegi_block(prop, {**intel, "usage_matrix": usage_matrix})

    appraisal = int(prop.get("appraisal_price") or 0)
    min_p = int(prop.get("min_price") or 0)
    ratio = round((min_p / appraisal) * 100.0, 1) if appraisal > 0 else 0.0
    clean_raw = re.sub(r"<!--.*?-->", "", str(prop.get("raw_text") or ""), flags=re.DOTALL).strip()

    hist_lines: list[str] = []
    for turn in (history or [])[-4:]:
        role = "사용자" if turn.get("role") == "user" else "AI"
        txt = str(turn.get("content") or "").strip()[:300]
        if txt:
            hist_lines.append(f"{role}: {txt}")
    hist_block = ("\n[이전 대화]\n" + "\n".join(hist_lines) + "\n") if hist_lines else ""

    prompt = (
        "당신은 대한민국 부동산 경·공매 권리분석·인허가·수익화 전문 컨설턴트입니다.\n"
        "[답변 원칙]\n"
        "1. 아래 실제 물건 데이터, VWorld 공법/도로 실조회, 업종별 허가 매트릭스, 실전 경공매 해결 전략과 주의 기준만 근거로 정확하게 답하세요.\n"
        "2. 허가 가능/조건부/불가를 단정 지어 말할 때는 반드시 근거(지목·용도지역·하천/가축제한구역·맹지·조례)와 필요한 허가조건(도로확보·농취증·점용허가 등)을 구체적으로 제시하세요.\n"
        "3. 수익 활용 질문에는 이 땅에서 현실적으로 돈이 되는 Top 2~3 시나리오와 피해야 할 함정을 숫자와 함께 제시하세요.\n"
        "4. 불필요한 서론 없이 핵심 결론 → 구체적 근거 → 실행 체크리스트 순으로 간결하게 답하세요.\n\n"
        f"[현재 물건 핵심 데이터]\n"
        f"- 사건번호: {prop.get('case_number')} / 출처: {prop.get('source')} / 물건종류: {prop.get('property_type')}\n"
        f"- 주소: {prop.get('address')} / 지목: {intel.get('lndcgrCodeNm') or '-'} / 용도지역: {intel.get('prpos_area_1') or '-'}\n"
        f"- 감정가: {appraisal:,}원 / 최저가: {min_p:,}원 (최저가율 {ratio}%, 유찰 {prop.get('fail_count', 0)}회)\n"
        f"- 면적: 토지 {prop.get('land_area_m2', 0)}㎡ / 건물 {prop.get('building_area_m2', 0)}㎡\n"
        f"- 특수권리: {', '.join(prop.get('special_rights') or []) or '없음'} / 공유인수: {intel.get('cnrsPsnCo', 0)}명\n"
        f"- 토지이용계획 구역: {', '.join(intel.get('zones') or []) or '미조회'}\n"
        f"- 도로접면: {intel.get('road_side') or prop.get('road_status') or '-'} / 인접도로 판정: {intel.get('road_ownership_summary') or '-'}\n\n"
        f"{extra_block}\n\n"
        f"[법원/공매 원문 비고 발췌]\n{clean_raw[:2400]}\n"
        f"{hist_block}\n"
        f"[사용자 질문]\n{q}\n"
    )

    for fn, keys in (
        (_call_gemini, _get_keys("GEMINI_API_KEYS", "GEMINI_API_KEY")),
        (_call_siliconflow, _get_keys("SILICONFLOW_API_KEYS", "SILICONFLOW_API_KEY")),
        (_call_cohere, _get_keys("COHERE_API_KEYS", "COHERE_API_KEY")),
    ):
        if keys:
            res = fn(prompt, keys)
            if res:
                return {
                    "ok": True,
                    "live_ai": True,
                    "provider": res[1],
                    "answer": res[0],
                    "usage_matrix": usage_matrix,
                }

    # Offline deterministic fallback
    ok_usages = [f"{m['name']}({m['status']}: {m['reason']})" for m in usage_matrix]
    fallback_ans = (
        f"현재 무료 AI 응답이 일시 지연되어 이 물건의 공식 데이터 기준으로 핵심만 답변드립니다.\n\n"
        f"**[질문]** {q}\n\n"
        f"**1. 물건 기본·공법 현황**\n"
        f"- 용도지역: {intel.get('prpos_area_1') or '미기재'} / 지목: {intel.get('lndcgrCodeNm') or '-'} / 도로: {intel.get('road_side') or prop.get('road_status') or '-'}\n"
        f"- 규제구역: {', '.join(intel.get('zones') or []) or '별도 제한구역 미조회'}\n\n"
        f"**2. 주요 업종별 허가 가능성**\n"
        + "\n".join(f"- {u}" for u in ok_usages)
    )
    return {
        "ok": True,
        "live_ai": False,
        "provider": "로컬 공법·허가 규칙 엔진 (AI 오프라인 폴백)",
        "answer": fallback_ans,
        "usage_matrix": usage_matrix,
    }
