"""Free Official MOLIT Building Ledger API Client (국토교통부 건축물대장정보 서비스 — data.go.kr).

Uses the user's existing free DATA_GO_KR_KEY and 19-digit PNU to fetch:
- 표제부 (getBrTitleInfo): 주용도, 구조, 연면적, 건폐율, 용적률, 층수, 사용승인일, 위반건축물 여부
- Local 7-day JSON cache under data/building_ledger_cache/ for instant repeat opens.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import requests

from backend.config import DATA_DIR

BLDG_CACHE_DIR = DATA_DIR / "building_ledger_cache"
_TITLE_API_URL = "https://apis.data.go.kr/1613000/BldRgstHubService/getBrTitleInfo"
_CACHE_TTL_SEC = 7 * 24 * 3600


def _parse_pnu(pnu: str) -> dict[str, str] | None:
    clean = re.sub(r"\D+", "", str(pnu or ""))
    if len(clean) != 19:
        return None
    # PNU: [0:5] sigunguCd, [5:10] bjdongCd, [10] landType(1=대지->0, 2=산->1), [11:15] bun, [15:19] ji
    plat_gb = "1" if clean[10] == "2" else "0"
    return {
        "sigunguCd": clean[0:5],
        "bjdongCd": clean[5:10],
        "platGbCd": plat_gb,
        "bun": clean[11:15],
        "ji": clean[15:19],
    }


def fetch_building_ledger(
    prop: dict[str, Any],
    *,
    api_key: str = "",
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Fetch official MOLIT Building Ledger (표제부) via free data.go.kr API."""
    key = (api_key or os.getenv("DATA_GO_KR_KEY", "") or os.getenv("ONBID_API_KEY", "")).strip()
    if not key:
        return {"ok": False, "reason": "DATA_GO_KR_KEY 미설정"}

    pnu = str(prop.get("pnu") or "").strip()
    parsed = _parse_pnu(pnu)
    if not parsed:
        return {"ok": False, "reason": "19자리 필지번호(PNU) 미확인 — 상세 조회 후 다시 시도해 주세요."}

    cache_file = BLDG_CACHE_DIR / f"{pnu}.json"
    if not force_refresh and cache_file.exists():
        try:
            if (time.time() - cache_file.stat().st_mtime) < _CACHE_TTL_SEC:
                return json.loads(cache_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    decoded_key = unquote(key)
    try:
        resp = requests.get(
            _TITLE_API_URL,
            params={
                "serviceKey": decoded_key,
                **parsed,
                "numOfRows": "10",
                "pageNo": "1",
                "_type": "json",
            },
            timeout=10,
        )
        if resp.status_code != 200:
            return {
                "ok": False,
                "reason": f"국토부 건축물대장 API 응답 오류 (HTTP {resp.status_code}) — 공공데이터포털에서 '국토교통부_건축물대장정보 서비스' 활용신청 여부를 확인해 주세요.",
            }
        data = resp.json()
        body = ((data.get("response") or {}).get("body") or {})
        raw_items = ((body.get("items") or {}).get("item") or [])
        if isinstance(raw_items, dict):
            raw_items = [raw_items]

        buildings: list[dict[str, Any]] = []
        has_violation = False
        for it in raw_items:
            if not isinstance(it, dict):
                continue
            viol = str(it.get("vlRat") or "")
            is_viol_flag = str(it.get("regstrKindCdNm") or "")
            bld_nm = str(it.get("bldNm") or "").strip()
            dong_nm = str(it.get("dongNm") or "").strip()
            main_purps = str(it.get("mainPurpsCdNm") or "").strip()
            etc_purps = str(it.get("etcPurps") or "").strip()
            strct = str(it.get("strctCdNm") or "").strip()
            tot_area = float(it.get("totArea") or 0)
            plat_area = float(it.get("platArea") or 0)
            bc_rat = float(it.get("bcRat") or 0)
            vl_rat = float(it.get("vlRat") or 0)
            grnd_flr = int(it.get("grndFlrCnt") or 0)
            ugrnd_flr = int(it.get("ugrndFlrCnt") or 0)
            use_apr_day = str(it.get("useAprDay") or "").strip()
            # Check violation markers if present
            if "위반" in str(it.get("etcPurps") or "") or "위반" in is_viol_flag:
                has_violation = True
            buildings.append(
                {
                    "bld_name": bld_nm or dong_nm or "주건축물",
                    "dong_name": dong_nm,
                    "main_purpose": main_purps or etc_purps or "-",
                    "structure": strct or "-",
                    "plat_area_m2": plat_area,
                    "tot_area_m2": tot_area,
                    "bc_rat": bc_rat,
                    "vl_rat": vl_rat,
                    "floors": f"지상 {grnd_flr}층 / 지하 {ugrnd_flr}층",
                    "use_apr_day": use_apr_day,
                }
            )

        result = {
            "ok": True,
            "pnu": pnu,
            "count": len(buildings),
            "has_violation_hint": has_violation,
            "buildings": buildings,
            "message": f"건축물대장 표제부 {len(buildings)}건 조회 완료" if buildings else "해당 필지에 등재된 건축물대장 표제부가 없습니다 (토지·나대지).",
        }
        BLDG_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return result
    except Exception as exc:
        safe_err = re.sub(r"(?i)(serviceKey|key)=[^&\s'\"]+", r"\1=***", str(exc))
        return {"ok": False, "reason": f"건축물대장 조회 중 오류: {safe_err}"}
