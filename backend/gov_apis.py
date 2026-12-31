"""Official Korean Government Open API Connectors (100% Free Public Data).

Supports:
1. 서울열린데이터광장 (data.seoul.go.kr) — 서울시 정비사업(재개발·재건축) 현황 최신화
2. 브이월드 (vworld.kr) — 주소 -> 정확한 위경도 좌표 + 19자리 PNU
3. 공공데이터포털 (data.go.kr) 통합 Decoding 키 1개로 연동:
   - 국토교통부 건축물대장정보 (위반건축물 여부, 연면적, 주용도, 사용승인일)
   - 국토교통부 토지특성정보 (지목, 용도지역 -> 농취증 불요 판별, 도로접면 -> 맹지 판별, 개별공시지가)
   - 국토교통부 실거래가 (아파트/연립다세대/단독다가구/상업업무용/토지)
"""
from __future__ import annotations

import datetime as dt
import xml.etree.ElementTree as ET
from typing import Any

import requests

from backend.pnu_resolver import resolve_pnu

_TIMEOUT = 10
_HEADERS = {"User-Agent": "AuctionSignalLocalApp/1.0"}


def _split_pnu(pnu: str) -> dict[str, str]:
    """Split a 19-digit PNU into sigunguCd(5), bjdongCd(5), platGbCd(1: 0=일반, 1=산), bun(4), ji(4)."""
    if not pnu or len(pnu) != 19 or not pnu.isdigit():
        return {}
    return {
        "sigunguCd": pnu[:5],
        "bjdongCd": pnu[5:10],
        "platGbCd": "1" if pnu[10] == "2" else "0",
        "bun": pnu[11:15],
        "ji": pnu[15:19],
    }


def fetch_vworld_geocode_and_pnu(address: str, api_key: str) -> dict[str, Any]:
    """Resolve exact (lat, lng) and 19-digit PNU via VWorld Address API."""
    if not api_key or not address:
        return {"ok": False, "reason": "VWORLD_API_KEY 또는 주소 없음"}
    for addr_type in ("parcel", "road"):
        try:
            resp = requests.get(
                "https://api.vworld.kr/req/address",
                params={
                    "service": "address",
                    "request": "getcoord",
                    "version": "2.0",
                    "crs": "epsg:4326",
                    "address": address,
                    "refine": "true",
                    "simple": "false",
                    "format": "json",
                    "type": addr_type,
                    "key": api_key,
                },
                headers=_HEADERS,
                timeout=_TIMEOUT,
            )
            data = resp.json()
            status = data.get("response", {}).get("status")
            if status == "OK":
                pt = data["response"]["result"]["point"]
                struct = data["response"].get("refined", {}).get("structure", {})
                pnu = struct.get("level4LC", "")
                if len(pnu) == 10 and struct.get("level5"):
                    # Build 19-digit PNU from refined structure if needed
                    resolved = resolve_pnu(address)
                    pnu = resolved or ""
                return {
                    "ok": True,
                    "lat": float(pt["y"]),
                    "lng": float(pt["x"]),
                    "pnu": pnu if len(pnu) == 19 else resolve_pnu(address),
                    "refined_address": data["response"].get("refined", {}).get("text", address),
                }
        except Exception as exc:
            return {"ok": False, "reason": str(exc)}
    return {"ok": False, "reason": "VWorld 좌표 검색 결과 없음"}


def fetch_building_ledger(pnu: str, api_key: str) -> dict[str, Any]:
    """Query 국토교통부 건축물대장 표제부(getBrTitleInfo) for violation/area/use."""
    parts = _split_pnu(pnu)
    if not api_key or not parts:
        return {"ok": False, "reason": "DATA_GO_KR_KEY 또는 PNU 없음"}
    try:
        resp = requests.get(
            "https://apis.data.go.kr/1613000/BldRgstHubService/getBrTitleInfo",
            params={
                "serviceKey": api_key,
                "sigunguCd": parts["sigunguCd"],
                "bjdongCd": parts["bjdongCd"],
                "platGbCd": parts["platGbCd"],
                "bun": parts["bun"],
                "ji": parts["ji"],
                "numOfRows": 5,
                "pageNo": 1,
                "_type": "json",
            },
            headers=_HEADERS,
            timeout=_TIMEOUT,
        )
        data = resp.json()
        items = data.get("response", {}).get("body", {}).get("items", {}).get("item", [])
        if isinstance(items, dict):
            items = [items]
        if not items:
            return {"ok": False, "reason": "건축물대장 조회 결과 없음 (나대지/토지일 수 있음)"}
        first = items[0]
        is_violation = str(first.get("vlrtBldYn", "")).strip() in ("1", "Y", "유")
        return {
            "ok": True,
            "main_purpose": first.get("mainPurpsCdNm", ""),
            "tot_area_m2": float(first.get("totArea", 0) or 0),
            "use_apr_day": str(first.get("useAprDay", "")),
            "grnd_flr_cnt": first.get("grndFlrCnt", ""),
            "is_violation": is_violation,
            "raw_count": len(items),
        }
    except Exception as exc:
        return {"ok": False, "reason": str(exc)}


def normalize_vworld_pnu(pnu: str, address: str = "") -> list[str]:
    """Return candidate 19-digit NSDI/VWorld PNUs (11th digit: 1=일반, 2=산).

    Onbid sometimes stores 11th digit as 0(일반)/1(산), while NSDI/VWorld uses 1(일반)/2(산).
    """
    raw = (pnu or "").strip()
    if len(raw) != 19 or not raw.isdigit():
        return []
    is_san = bool(address and (" 산" in address or "리산" in address or "동산" in address or "산 " in address))
    prefix, d11, rest = raw[:10], raw[10], raw[11:]
    cands: list[str] = []
    if d11 == "0":
        cands.append(f"{prefix}{'2' if is_san else '1'}{rest}")
        cands.append(f"{prefix}{'1' if is_san else '2'}{rest}")
    elif d11 == "1":
        if is_san:
            cands.append(f"{prefix}2{rest}")
            cands.append(raw)
        else:
            cands.append(raw)
            cands.append(f"{prefix}2{rest}")
    elif d11 == "2":
        cands.append(raw)
        cands.append(f"{prefix}1{rest}")
    else:
        cands.append(f"{prefix}1{rest}")
        cands.append(f"{prefix}2{rest}")
    return list(dict.fromkeys(cands))


def classify_road_side_name(road_side: str) -> str:
    """Map official 국토부 roadSideCodeNm strictly to 4 honest tiers:
    '접도(차량가능)' | '세로(차량불가)' | '맹지' | '정보 미기재'.
    """
    r = (road_side or "").strip()
    if not r or r in ("지정되지않음", "기타", "미상", "-", "없음"):
        return "정보 미기재"
    if "맹지" in r:
        return "맹지"
    if "(불)" in r or "차량불가" in r:
        return "세로(차량불가)"
    # Official NSDI roadSideCodeNm values: 광대한면, 광대소각, 광대세각, 중로한면, 중로각지, 소로한면, 소로각지, 세로한면(가), 세로각지(가)
    if any(k in r for k in ("광대", "중로", "소로", "세로", "도로", "한면", "각지")):
        return "접도(차량가능)"
    return "정보 미기재"


def auto_enrich_land_road(
    address: str,
    pnu: str,
    property_type: str,
    vworld_key: str,
) -> dict[str, Any]:
    """Auto-enrich road_status, road_side_raw, has_road_access, pnu, farmland_cert_required via VWorld for land/forest/farmland."""
    raw_pnu = (pnu or "").strip()
    clean_pnu = raw_pnu if (len(raw_pnu) == 19 and raw_pnu.isdigit()) else ""
    result: dict[str, Any] = {
        "road_status": "정보 미기재",
        "road_side_raw": "",
        "has_road_access": -1,
        "pnu": clean_pnu,
        "farmland_cert_required": -1,
    }
    key = (vworld_key or "").strip()
    if not key or (property_type or "").strip() not in ("임야", "토지", "농지"):
        return result

    if not clean_pnu and address:
        resolved = (resolve_pnu(address) or "").strip()
        if len(resolved) == 19 and resolved.isdigit():
            clean_pnu = resolved
        else:
            vw = fetch_vworld_geocode_and_pnu(address, key)
            if vw.get("ok"):
                vw_pnu = str(vw.get("pnu") or "").strip()
                if len(vw_pnu) == 19 and vw_pnu.isdigit():
                    clean_pnu = vw_pnu

    result["pnu"] = clean_pnu
    if not clean_pnu:
        return result

    lc = fetch_land_characteristics(clean_pnu, key, address=address)
    if not lc.get("ok"):
        return result

    return {
        "road_status": lc.get("road_status") or "정보 미기재",
        "road_side_raw": lc.get("road_side") or "",
        "has_road_access": int(lc.get("has_road_access", -1)),
        "pnu": clean_pnu,
        "farmland_cert_required": int(lc.get("farmland_cert_required", -1)),
    }


def fetch_land_characteristics(pnu: str, api_key: str, address: str = "") -> dict[str, Any]:
    """Query 국토교통부 토지특성정보 via VWorld NED API (free with VWORLD_API_KEY) for 지목, 용도지역, 도로접면, 공시지가."""
    if not api_key or not pnu or len(pnu) != 19:
        return {"ok": False, "reason": "VWORLD_API_KEY 또는 19자리 PNU 없음"}
    candidates = normalize_vworld_pnu(pnu, address=address)
    for cand_pnu in candidates:
        try:
            resp = requests.get(
                "https://api.vworld.kr/ned/data/getLandCharacteristics",
                params={
                    "key": api_key,
                    "pnu": cand_pnu,
                    "format": "json",
                    "numOfRows": 5,
                    "pageNo": 1,
                    "domain": "http://localhost",
                },
                headers=_HEADERS,
                timeout=_TIMEOUT,
            )
            data = resp.json()
            fields = data.get("landCharacteristicss", {}).get("field", [])
            if isinstance(fields, dict):
                fields = [fields]
            if not fields:
                continue
            fields.sort(key=lambda x: str(x.get("stdrYear", "")), reverse=True)
            row = fields[0]
            jimok = str(row.get("lndcgrCodeNm", "") or "").strip()
            zone1 = str(row.get("prposArea1Nm", "") or "").strip()
            road = str(row.get("roadSideCodeNm", "") or "").strip()
            price_m2 = int(float(row.get("pblntfPclnd", 0) or 0))
            area_m2 = float(row.get("lndpclAr", 0) or 0)

            is_farmland = any(k in jimok for k in ("전", "답", "과수원"))
            urban_exempt = any(k in zone1 for k in ("주거지역", "상업지역", "공업지역"))
            farmland_cert_required = -1
            if is_farmland:
                farmland_cert_required = 0 if urban_exempt else 1
            road_status = classify_road_side_name(road)
            if road_status == "맹지":
                has_road_access = 0
            elif road_status in ("접도(차량가능)", "세로(차량불가)"):
                has_road_access = 1
            else:
                has_road_access = -1

            return {
                "ok": True,
                "pnu_used": cand_pnu,
                "stdr_year": row.get("stdrYear", ""),
                "jimok": jimok,
                "prpos_area": zone1,
                "road_side": road,
                "road_status": road_status,
                "official_price_m2": price_m2,
                "land_area_m2": area_m2,
                "farmland_cert_required": farmland_cert_required,
                "has_road_access": has_road_access,
            }
        except Exception as exc:
            return {"ok": False, "reason": str(exc)}
    return {"ok": False, "reason": "토지특성 조회 결과 없음"}


def fetch_molit_real_trades(pnu: str, property_type: str, api_key: str) -> dict[str, Any]:
    """Query 국토교통부 실거래가 (최근 3개월) by LAWD_CD(5-digit sigungu)."""
    parts = _split_pnu(pnu)
    if not api_key or not parts:
        return {"ok": False, "reason": "DATA_GO_KR_KEY 또는 PNU 없음", "trades": []}

    if "아파트" in property_type:
        endpoint = "https://apis.data.go.kr/1613000/RTMSDataSvcAptTrade/getRTMSDataSvcAptTrade"
    elif any(k in property_type for k in ("빌라", "다세대", "연립")):
        endpoint = "https://apis.data.go.kr/1613000/RTMSDataSvcRHTrade/getRTMSDataSvcRHTrade"
    elif "단독" in property_type or "다가구" in property_type:
        endpoint = "https://apis.data.go.kr/1613000/RTMSDataSvcSHTrade/getRTMSDataSvcSHTrade"
    elif any(k in property_type for k in ("상가", "근린", "공장", "창고", "사무실")):
        endpoint = "https://apis.data.go.kr/1613000/RTMSDataSvcNrgTrade/getRTMSDataSvcNrgTrade"
    else:
        endpoint = "https://apis.data.go.kr/1613000/RTMSDataSvcLandTrade/getRTMSDataSvcLandTrade"

    today = dt.date.today()
    deal_ymd = today.strftime("%Y%m")
    try:
        resp = requests.get(
            endpoint,
            params={
                "serviceKey": api_key,
                "LAWD_CD": parts["sigunguCd"],
                "DEAL_YMD": deal_ymd,
                "numOfRows": 10,
                "pageNo": 1,
            },
            headers=_HEADERS,
            timeout=_TIMEOUT,
        )
        root = ET.fromstring(resp.text)
        trades = []
        for item in root.findall(".//item")[:5]:
            amt_raw = (item.findtext("dealAmount") or "").replace(",", "").strip()
            amt_won = int(amt_raw) * 10_000 if amt_raw.isdigit() else 0
            trades.append({
                "date": f"{item.findtext('dealYear') or ''}.{item.findtext('dealMonth') or ''}.{item.findtext('dealDay') or ''}",
                "dong": (item.findtext("umdNm") or "").strip(),
                "name": (item.findtext("aptNm") or item.findtext("mhouseNm") or item.findtext("landUse") or property_type).strip(),
                "area_m2": float(item.findtext("excluUseAr") or item.findtext("dealArea") or 0),
                "price_won": amt_won,
            })
        return {"ok": True, "deal_ymd": deal_ymd, "trades": trades}
    except Exception as exc:
        return {"ok": False, "reason": str(exc), "trades": []}


def sync_seoul_redev_zones(api_key: str, max_rows: int = 30) -> dict[str, Any]:
    """Fetch live Seoul redevelopment/reconstruction zones from 서울열린데이터광장."""
    if not api_key:
        return {"ok": False, "reason": "SEOUL_API_KEY가 설정되지 않았습니다.", "zones": []}

    # Try official Seoul redevelopment service endpoints
    service_candidates = ("CleanupBussinessInfo", "OA-2253")
    last_err = ""
    for svc in service_candidates:
        url = f"http://openapi.seoul.go.kr:8088/{api_key}/json/{svc}/1/{max_rows}/"
        try:
            resp = requests.get(url, headers=_HEADERS, timeout=_TIMEOUT)
            data = resp.json()
            body = data.get(svc)
            if not body:
                res_code = data.get("RESULT", {}).get("CODE", "")
                res_msg = data.get("RESULT", {}).get("MESSAGE", "")
                last_err = f"{res_code}: {res_msg}" if res_msg else "응답 데이터 없음"
                continue
            rows = body.get("row", [])
            parsed = []
            for r in rows:
                parsed.append({
                    "name": r.get("BSNS_PK_NM") or r.get("ZONE_NM") or r.get("CAFE_NM") or "정비구역",
                    "district": r.get("GU_NM") or r.get("SGG_NM") or "",
                    "dong": r.get("BJDONG_NM") or r.get("DONG_NM") or "",
                    "project_type": r.get("BSNS_SE_NM") or r.get("TYPE_NM") or "재개발",
                    "stage": r.get("PROGRS_STTUS_NM") or r.get("STEP_NM") or "진행중",
                })
            return {"ok": True, "service": svc, "count": len(parsed), "zones": parsed}
        except Exception as exc:
            last_err = str(exc)

    return {
        "ok": False,
        "reason": f"서울열린데이터광장 조회 실패 ({last_err or '네트워크 차단 또는 서비스명 확인 필요'})",
        "zones": [],
    }


def enrich_property_from_gov_apis(prop: dict[str, Any], settings: dict[str, str]) -> dict[str, Any]:
    """Run all configured free government APIs for a property and return enrichment summary."""
    address = prop.get("address", "")
    pnu = prop.get("pnu") or resolve_pnu(address)
    vworld_key = settings.get("vworld_api_key", "")
    data_key = settings.get("data_go_kr_key") or settings.get("onbid_api_key", "")

    result: dict[str, Any] = {
        "pnu": pnu,
        "vworld": None,
        "building_ledger": None,
        "land_characteristics": None,
        "real_trades": None,
        "updates": {},
    }

    if vworld_key:
        vw = fetch_vworld_geocode_and_pnu(address, vworld_key)
        result["vworld"] = vw
        if vw.get("ok"):
            result["updates"]["lat"] = vw["lat"]
            result["updates"]["lng"] = vw["lng"]
            if vw.get("pnu"):
                pnu = vw["pnu"]
                result["pnu"] = pnu
                result["updates"]["pnu"] = pnu

    if vworld_key and pnu:
        lc = fetch_land_characteristics(pnu, vworld_key, address=address)
        result["land_characteristics"] = lc
        if lc.get("ok"):
            if lc.get("land_area_m2", 0) > 0:
                result["updates"]["land_area_m2"] = lc["land_area_m2"]
            if lc.get("farmland_cert_required", -1) != -1:
                result["updates"]["farmland_cert_required"] = lc["farmland_cert_required"]
            if lc.get("road_status"):
                result["updates"]["road_status"] = lc["road_status"]
            if lc.get("road_side"):
                result["updates"]["road_side_raw"] = lc["road_side"]
            if lc.get("has_road_access", -1) != -1:
                result["updates"]["has_road_access"] = lc["has_road_access"]

    if data_key and pnu:
        bl = fetch_building_ledger(pnu, data_key)
        result["building_ledger"] = bl
        if bl.get("ok"):
            if bl.get("tot_area_m2", 0) > 0:
                result["updates"]["building_area_m2"] = bl["tot_area_m2"]
            if bl.get("is_violation"):
                rights = list(prop.get("special_rights") or [])
                if "위반건축물" not in rights:
                    rights.append("위반건축물")
                result["updates"]["special_rights"] = rights

        rt = fetch_molit_real_trades(pnu, prop.get("property_type", ""), data_key)
        result["real_trades"] = rt

    return result
