"""Free Official MOLIT Building Ledger API Client (국토교통부 건축물대장정보 서비스 — data.go.kr).

Fetches full official Building Ledger data using the user's free DATA_GO_KR_KEY and 19-digit PNU:
1. 총괄표제부 (getBrRecapTitleInfo) — multi-building site total land/floor area, 건폐율, 용적률
2. 표제부 (getBrTitleInfo) — 대장구분, 주용도, 구조, 지붕, 층수, 허가일/착공일/사용승인일, 주차대수, 승강기
3. 층별개요 (getBrFlrOulnInfo) — floor-by-floor structure, detailed usage, and area (㎡)
Cached locally for 7 days under data/building_ledger_cache/ (v2 format).
"""

from __future__ import annotations

import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import requests

from backend.config import DATA_DIR

BLDG_CACHE_DIR = DATA_DIR / "building_ledger_cache"
_BASE_URL = "https://apis.data.go.kr/1613000/BldRgstHubService"
_CACHE_TTL_SEC = 7 * 24 * 3600


def _parse_pnu(pnu: str) -> dict[str, str] | None:
    clean = re.sub(r"\D+", "", str(pnu or ""))
    if len(clean) != 19:
        return None
    plat_gb = "1" if clean[10] == "2" else "0"
    return {
        "sigunguCd": clean[0:5],
        "bjdongCd": clean[5:10],
        "platGbCd": plat_gb,
        "bun": clean[11:15],
        "ji": clean[15:19],
    }


def _fmt_ymd(raw: Any) -> str:
    s = re.sub(r"\D+", "", str(raw or ""))
    if len(s) == 8:
        return f"{s[0:4]}-{s[4:6]}-{s[6:8]}"
    return str(raw or "-").strip() or "-"


def _call_molit(endpoint: str, decoded_key: str, parsed: dict[str, str], rows: int = 20) -> list[dict[str, Any]]:
    try:
        resp = requests.get(
            f"{_BASE_URL}/{endpoint}",
            params={
                "serviceKey": decoded_key,
                **parsed,
                "numOfRows": str(rows),
                "pageNo": "1",
                "_type": "json",
            },
            timeout=10,
        )
        if resp.status_code != 200:
            return []
        body = ((resp.json().get("response") or {}).get("body") or {})
        items = ((body.get("items") or {}).get("item") or [])
        if isinstance(items, dict):
            return [items]
        return [x for x in items if isinstance(x, dict)]
    except Exception:
        return []


def fetch_building_ledger(
    prop: dict[str, Any],
    *,
    api_key: str = "",
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Fetch official MOLIT Building Ledger (총괄표제부 + 표제부 + 층별개요) via free data.go.kr API."""
    key = (api_key or os.getenv("DATA_GO_KR_KEY", "") or os.getenv("ONBID_API_KEY", "")).strip()
    if not key:
        return {"ok": False, "reason": "DATA_GO_KR_KEY 미설정"}

    pnu = str(prop.get("pnu") or "").strip()
    parsed = _parse_pnu(pnu)
    if not parsed:
        return {"ok": False, "reason": "19자리 필지번호(PNU) 미확인 — 상세 조회 후 다시 시도해 주세요."}

    cache_file = BLDG_CACHE_DIR / f"{pnu}_v2.json"
    if not force_refresh and cache_file.exists():
        try:
            if (time.time() - cache_file.stat().st_mtime) < _CACHE_TTL_SEC:
                return json.loads(cache_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    decoded_key = unquote(key)
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            f_recap = pool.submit(_call_molit, "getBrRecapTitleInfo", decoded_key, parsed, 5)
            f_title = pool.submit(_call_molit, "getBrTitleInfo", decoded_key, parsed, 15)
            f_flr = pool.submit(_call_molit, "getBrFlrOulnInfo", decoded_key, parsed, 40)
            recap_items = f_recap.result()
            title_items = f_title.result()
            flr_items = f_flr.result()

        recap_summary: dict[str, Any] | None = None
        if recap_items:
            rc = recap_items[0]
            recap_summary = {
                "regstr_kind": str(rc.get("regstrKindCdNm") or "총괄표제부").strip(),
                "main_purpose": str(rc.get("mainPurpsCdNm") or rc.get("etcPurps") or "-").strip(),
                "plat_area_m2": float(rc.get("platArea") or 0),
                "arch_area_m2": float(rc.get("archArea") or 0),
                "tot_area_m2": float(rc.get("totArea") or 0),
                "bc_rat": float(rc.get("bcRat") or 0),
                "vl_rat": float(rc.get("vlRat") or 0),
                "main_bld_cnt": int(rc.get("mainBldCnt") or 0),
                "tot_pkng_cnt": int(rc.get("totPkngCnt") or 0),
                "use_apr_day": _fmt_ymd(rc.get("useAprDay")),
            }

        buildings: list[dict[str, Any]] = []
        has_violation = False
        for it in title_items:
            is_viol_flag = str(it.get("regstrKindCdNm") or "")
            bld_nm = str(it.get("bldNm") or "").strip()
            dong_nm = str(it.get("dongNm") or "").strip()
            main_purps = str(it.get("mainPurpsCdNm") or "").strip()
            etc_purps = str(it.get("etcPurps") or "").strip()
            strct = str(it.get("strctCdNm") or "").strip()
            roof = str(it.get("roofCdNm") or "").strip()
            regstr_gb = str(it.get("regstrGbCdNm") or "").strip()
            plat_area = float(it.get("platArea") or 0)
            arch_area = float(it.get("archArea") or 0)
            tot_area = float(it.get("totArea") or 0)
            bc_rat = float(it.get("bcRat") or 0)
            vl_rat = float(it.get("vlRat") or 0)
            grnd_flr = int(it.get("grndFlrCnt") or 0)
            ugrnd_flr = int(it.get("ugrndFlrCnt") or 0)
            pk_in = int(it.get("indrAutoUtcnt") or 0) + int(it.get("indrMechUtcnt") or 0)
            pk_out = int(it.get("oudrAutoUtcnt") or 0) + int(it.get("oudrMechUtcnt") or 0)
            elvt = int(it.get("rideUseElvtCnt") or 0) + int(it.get("emgenUseElvtCnt") or 0)

            if "위반" in etc_purps or "위반" in is_viol_flag:
                has_violation = True
            buildings.append(
                {
                    "bld_name": bld_nm or dong_nm or "주건축물",
                    "dong_name": dong_nm,
                    "regstr_type": f"{regstr_gb} {is_viol_flag}".strip() or "표제부",
                    "main_purpose": main_purps or etc_purps or "-",
                    "etc_purpose": etc_purps,
                    "structure": strct or "-",
                    "roof": roof or "-",
                    "plat_area_m2": plat_area,
                    "arch_area_m2": arch_area,
                    "tot_area_m2": tot_area,
                    "bc_rat": bc_rat,
                    "vl_rat": vl_rat,
                    "floors": f"지상 {grnd_flr}층 / 지하 {ugrnd_flr}층",
                    "parking": f"옥내 {pk_in}대 / 옥외 {pk_out}대",
                    "elevators": elvt,
                    "pms_day": _fmt_ymd(it.get("pmsDay")),
                    "stcns_day": _fmt_ymd(it.get("stcnsDay")),
                    "use_apr_day": _fmt_ymd(it.get("useAprDay")),
                }
            )

        floors_list: list[dict[str, Any]] = []
        for f in flr_items:
            floors_list.append(
                {
                    "dong": str(f.get("dongNm") or f.get("bldNm") or "").strip(),
                    "floor": str(f.get("flrNoNm") or f.get("flrNo") or "-").strip(),
                    "structure": str(f.get("strctCdNm") or "-").strip(),
                    "purpose": str(f.get("etcPurps") or f.get("mainPurpsCdNm") or "-").strip(),
                    "area_m2": float(f.get("area") or 0),
                }
            )

        result = {
            "ok": True,
            "pnu": pnu,
            "count": len(buildings),
            "has_violation_hint": has_violation,
            "recap": recap_summary,
            "buildings": buildings,
            "floors": floors_list,
            "message": (
                f"건축물대장 총괄·표제부 {len(buildings)}동 / 층별개요 {len(floors_list)}건 조회 완료"
                if (buildings or recap_summary)
                else "해당 필지에 등재된 건축물대장이 없습니다 (토지·나대지)."
            ),
        }
        BLDG_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return result
    except Exception as exc:
        safe_err = re.sub(r"(?i)(serviceKey|key)=[^&\s'\"]+", r"\1=***", str(exc))
        return {"ok": False, "reason": f"건축물대장 조회 중 오류: {safe_err}"}
