"""VWorld Free Adjacent-Parcel Legal Road & Land Deep Audit Engine.

Uses 100% FREE VWorld APIs (requires only existing VWORLD_API_KEY):
1. LP_PA_CBND_BUBUN (연속지적도): Subject parcel polygon + all directly touching neighbor polygons.
2. getPossessionAttr (토지소유정보): Ownership type (개인/법인 vs 국유지/공유지), 지목, 공유인수, 공시지가.
3. getLandCharacteristics (토지특성정보): Current + historical roadSideCodeNm (detects past 맹지 history!),
   용도지역, 지형고저, 형상, 토지이용상황.
4. getLandUseAttr (토지이용계획): 성장관리계획구역, 보전산지, 도로구역, 가축사육제한구역 등.

Zero fake/dummy data: strictly reports only real VWorld API records & geometric facts.
"""

from __future__ import annotations

import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import requests
from shapely.geometry import shape

from backend.config import DATA_DIR
from backend.gov_apis import (
    classify_road_side_name,
    fetch_vworld_geocode_and_pnu,
    normalize_vworld_pnu,
)
from backend.pnu_resolver import resolve_pnu

_TIMEOUT = 10
_HEADERS = {"User-Agent": "AuctionSignalLocalApp/1.0"}
_CACHE_DIR = DATA_DIR / "road_audit_cache"
_CACHE_TTL_SECONDS = 7 * 86400  # 7 days

_PUBLIC_OWNER_KEYWORDS = (
    "국유지",
    "국(국토",
    "국(기획",
    "국(농림",
    "국(산림",
    "시유지",
    "군유지",
    "구유지",
    "도유지",
    "공유지",
    "시·도유지",
    "시군구유지",
    "국가",
    "지방자치단체",
)


def _is_public_owner(owner_nm: str) -> bool:
    o = (owner_nm or "").strip()
    if not o:
        return False
    if o in ("국", "시", "군", "구", "도"):
        return True
    return any(k in o for k in _PUBLIC_OWNER_KEYWORDS)


def _is_road_jimok(jimok: str, jibun: str = "") -> bool:
    jm = (jimok or "").strip()
    jb = (jibun or "").strip()
    if jm == "도로" or "도로" in jm:
        return True
    if jb.endswith("도") and not jb.endswith("수도"):
        return True
    return False


def _geometry_metrics_m(geom: Any, ref_lat: float) -> dict[str, float]:
    """Compute approximate area (m2), length (m), width (m), and elongation ratio in meters."""
    if geom is None or geom.is_empty:
        return {"area_m2": 0.0, "length_m": 0.0, "width_m": 0.0, "elongation": 1.0}
    lat_scale = 111320.0
    lng_scale = 111320.0 * math.cos(math.radians(ref_lat or 37.5))
    try:
        mrr = geom.minimum_rotated_rectangle
        coords = list(mrr.exterior.coords) if mrr.geom_type == "Polygon" else []
        if len(coords) >= 4:
            e1 = math.hypot((coords[1][0] - coords[0][0]) * lng_scale, (coords[1][1] - coords[0][1]) * lat_scale)
            e2 = math.hypot((coords[2][0] - coords[1][0]) * lng_scale, (coords[2][1] - coords[1][1]) * lat_scale)
            long_side = max(e1, e2)
            short_side = min(e1, e2)
        else:
            minx, miny, maxx, maxy = geom.bounds
            e1 = (maxx - minx) * lng_scale
            e2 = (maxy - miny) * lat_scale
            long_side = max(e1, e2)
            short_side = min(e1, e2)
        area_m2 = float(geom.area) * lat_scale * lng_scale
        elongation = (long_side / short_side) if short_side > 0.5 else 1.0
        return {
            "area_m2": round(area_m2, 1),
            "length_m": round(long_side, 1),
            "width_m": round(short_side, 1),
            "elongation": round(elongation, 2),
        }
    except Exception:
        return {"area_m2": 0.0, "length_m": 0.0, "width_m": 0.0, "elongation": 1.0}


def _approx_distance_m(g1: Any, g2: Any, ref_lat: float) -> float:
    try:
        d_deg = float(g1.distance(g2))
        return d_deg * 111320.0 * math.cos(math.radians(ref_lat or 37.5))
    except Exception:
        return 9999.0


def _fetch_possession(pnu: str, vworld_key: str) -> dict[str, Any]:
    try:
        r = requests.get(
            "https://api.vworld.kr/ned/data/getPossessionAttr",
            params={
                "key": vworld_key,
                "pnu": pnu,
                "format": "json",
                "numOfRows": 5,
                "pageNo": 1,
                "domain": "http://localhost",
            },
            headers=_HEADERS,
            timeout=_TIMEOUT,
        )
        if r.status_code != 200:
            return {}
        fields = r.json().get("possessions", {}).get("field", [])
        if isinstance(fields, dict):
            fields = [fields]
        if not fields:
            return {}
        row = fields[0]
        return {
            "owner_type": str(row.get("posesnSeCodeNm") or "").strip(),
            "jimok": str(row.get("lndcgrCodeNm") or "").strip(),
            "co_owners": int(str(row.get("cnrsPsnCo") or "0").strip() or 0),
            "owner_residence": str(row.get("resdncSeCodeNm") or "").strip(),
            "change_cause": str(row.get("ownshipChgCauseCodeNm") or "").strip(),
            "official_price_m2": int(float(row.get("pblntfPclnd") or 0)),
            "updated_at": str(row.get("lastUpdtDt") or "").strip(),
        }
    except Exception:
        return {}


def _fetch_land_char_history(pnu: str, vworld_key: str) -> dict[str, Any]:
    try:
        r = requests.get(
            "https://api.vworld.kr/ned/data/getLandCharacteristics",
            params={
                "key": vworld_key,
                "pnu": pnu,
                "format": "json",
                "numOfRows": 30,
                "pageNo": 1,
                "domain": "http://localhost",
            },
            headers=_HEADERS,
            timeout=_TIMEOUT,
        )
        if r.status_code != 200:
            return {}
        fields = r.json().get("landCharacteristicss", {}).get("field", [])
        if isinstance(fields, dict):
            fields = [fields]
        if not fields:
            return {}
        fields.sort(key=lambda x: str(x.get("stdrYear") or ""), reverse=True)
        latest = fields[0]
        past_blind_years = sorted(
            {
                str(x.get("stdrYear") or "").strip()
                for x in fields
                if "맹지" in str(x.get("roadSideCodeNm") or "")
            }
        )
        road_history: list[str] = []
        seen_yr: set[str] = set()
        for x in fields:
            yr = str(x.get("stdrYear") or "").strip()
            rs = str(x.get("roadSideCodeNm") or "").strip()
            if yr and rs and yr not in seen_yr:
                seen_yr.add(yr)
                road_history.append(f"{yr}년:{rs}")
        return {
            "stdr_year": str(latest.get("stdrYear") or "").strip(),
            "jimok": str(latest.get("lndcgrCodeNm") or "").strip(),
            "prpos_area": str(latest.get("prposArea1Nm") or "").strip(),
            "road_side": str(latest.get("roadSideCodeNm") or "").strip(),
            "road_status": classify_road_side_name(str(latest.get("roadSideCodeNm") or "")),
            "terrain_height": str(latest.get("tpgrphHgCodeNm") or "").strip(),
            "terrain_shape": str(latest.get("tpgrphFrmCodeNm") or "").strip(),
            "land_use_status": str(latest.get("ladUseSittnNm") or "").strip(),
            "official_price_m2": int(float(latest.get("pblntfPclnd") or 0)),
            "land_area_m2": float(latest.get("lndpclAr") or 0),
            "past_blind_years": past_blind_years,
            "road_history": road_history[:6],
        }
    except Exception:
        return {}


def _fetch_land_use_zones(pnu: str, vworld_key: str) -> list[str]:
    try:
        r = requests.get(
            "https://api.vworld.kr/ned/data/getLandUseAttr",
            params={
                "key": vworld_key,
                "pnu": pnu,
                "format": "json",
                "numOfRows": 30,
                "pageNo": 1,
                "domain": "http://localhost",
            },
            headers=_HEADERS,
            timeout=_TIMEOUT,
        )
        if r.status_code != 200:
            return []
        fields = r.json().get("landUses", {}).get("field", [])
        if isinstance(fields, dict):
            fields = [fields]
        zones: list[str] = []
        for row in fields:
            nm = str(row.get("prposAreaDstrcCodeNm") or "").strip()
            if nm and nm not in zones:
                zones.append(nm)
        return zones[:12]
    except Exception:
        return []


def _fetch_subject_and_neighbors(pnu: str, vworld_key: str) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Fetch subject parcel GeoJSON and directly touching neighbor parcels via LP_PA_CBND_BUBUN."""
    r_sub = requests.get(
        "https://api.vworld.kr/req/data",
        params={
            "service": "data",
            "request": "GetFeature",
            "data": "LP_PA_CBND_BUBUN",
            "key": vworld_key,
            "format": "json",
            "crs": "EPSG:4326",
            "size": "5",
            "attrFilter": f"pnu:=:{pnu}",
        },
        headers=_HEADERS,
        timeout=_TIMEOUT,
    )
    if r_sub.status_code != 200:
        return None, []
    sub_feats = (
        r_sub.json()
        .get("response", {})
        .get("result", {})
        .get("featureCollection", {})
        .get("features")
        or []
    )
    if not sub_feats:
        return None, []
    subj_feat = sub_feats[0]
    subj_geom = shape(subj_feat["geometry"])
    minx, miny, maxx, maxy = subj_geom.bounds
    ref_lat = (miny + maxy) / 2.0

    pad = 0.00025  # ~25m buffer around subject parcel polygon
    r_adj = requests.get(
        "https://api.vworld.kr/req/data",
        params={
            "service": "data",
            "request": "GetFeature",
            "data": "LP_PA_CBND_BUBUN",
            "key": vworld_key,
            "format": "json",
            "crs": "EPSG:4326",
            "size": "100",
            "geomFilter": f"BOX({minx - pad:.6f},{miny - pad:.6f},{maxx + pad:.6f},{maxy + pad:.6f})",
        },
        headers=_HEADERS,
        timeout=_TIMEOUT,
    )
    if r_adj.status_code != 200:
        return subj_feat, []
    adj_feats = (
        r_adj.json()
        .get("response", {})
        .get("result", {})
        .get("featureCollection", {})
        .get("features")
        or []
    )

    touching: list[dict[str, Any]] = []
    for ft in adj_feats:
        props = ft.get("properties") or {}
        apnu = str(props.get("pnu") or "").strip()
        if not apnu or apnu == pnu:
            continue
        try:
            ageom = shape(ft["geometry"])
        except Exception:
            continue
        dist_m = _approx_distance_m(subj_geom, ageom, ref_lat)
        # Keep directly touching / immediately abutting parcels (<= 10m)
        if dist_m > 10.0:
            continue
        metrics = _geometry_metrics_m(ageom, ref_lat)
        touching.append(
            {
                "pnu": apnu,
                "jibun": str(props.get("jibun") or "").strip(),
                "addr": str(props.get("addr") or "").strip(),
                "distance_m": round(dist_m, 1),
                "metrics": metrics,
            }
        )

    # Sort closest first, then road-like / same parent lot first
    parent_prefix = pnu[:15]
    touching.sort(
        key=lambda x: (
            0 if _is_road_jimok("", x["jibun"]) else 1,
            0 if x["distance_m"] <= 1.5 else 1,
            0 if x["metrics"]["elongation"] >= 3.0 else 1,
            0 if x["pnu"].startswith(parent_prefix) else 1,
            x["distance_m"],
        )
    )
    return subj_feat, touching


def _build_cache_path(pnu: str) -> Path:
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return _CACHE_DIR / f"{pnu}.json"


def _load_cached_audit(pnu: str) -> dict[str, Any] | None:
    p = _build_cache_path(pnu)
    if not p.exists():
        return None
    try:
        if (time.time() - p.stat().st_mtime) > _CACHE_TTL_SECONDS:
            return None
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _save_cached_audit(pnu: str, payload: dict[str, Any]) -> None:
    try:
        _build_cache_path(pnu).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass


def audit_land_road_legality(
    prop: dict[str, Any],
    vworld_key: str,
    *,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Perform a 100% real VWorld adjacent-parcel ownership & legal road audit for a property."""
    key = (vworld_key or "").strip()
    if not key:
        return {
            "ok": False,
            "verdict": "UNVERIFIED",
            "verdict_label": "VWorld 키 미설정 — 인접 필지 도로 실조회 불가",
            "reason": "VWORLD_API_KEY가 필요합니다.",
        }

    address = str(prop.get("address") or "").strip()
    raw_pnu = str(prop.get("pnu") or "").strip()
    if not (len(raw_pnu) == 19 and raw_pnu.isdigit()):
        raw_pnu = (resolve_pnu(address) or "").strip()
    if not (len(raw_pnu) == 19 and raw_pnu.isdigit()) and address:
        vw = fetch_vworld_geocode_and_pnu(address, key)
        if vw.get("ok") and len(str(vw.get("pnu") or "")) == 19:
            raw_pnu = str(vw["pnu"])

    if not (len(raw_pnu) == 19 and raw_pnu.isdigit()):
        return {
            "ok": False,
            "verdict": "UNVERIFIED",
            "verdict_label": "지번 PNU 미확정 — 인접 필지 실조회 불가",
            "reason": "19자리 PNU를 확정할 수 없어 연속지적도 조회를 건너뛰었습니다.",
        }

    candidates = normalize_vworld_pnu(raw_pnu, address=address) or [raw_pnu]
    raw_text = str(prop.get("raw_text") or "")

    # Check cache first (keyed on canonical PNU; re-attach raw_text cross-check live!)
    base_data: dict[str, Any] | None = None
    pnu_used = candidates[0]
    if not force_refresh:
        for cp in candidates:
            cached = _load_cached_audit(cp)
            if cached and cached.get("ok"):
                base_data = cached
                pnu_used = cp
                break

    if base_data is None:
        subj_feat = None
        touching: list[dict[str, Any]] = []
        for cp in candidates:
            subj_feat, touching = _fetch_subject_and_neighbors(cp, key)
            if subj_feat is not None:
                pnu_used = cp
                break

        if subj_feat is None:
            return {
                "ok": False,
                "pnu": pnu_used,
                "verdict": "UNVERIFIED",
                "verdict_label": "연속지적도 필지 미조회",
                "reason": f"VWorld 연속지적도에서 PNU({pnu_used}) 필지를 찾지 못했습니다.",
            }

        # Parallel fetch of subject info + up to 14 directly touching neighbor ownership records
        target_neighbors = touching[:14]
        with ThreadPoolExecutor(max_workers=6) as pool:
            f_pos = pool.submit(_fetch_possession, pnu_used, key)
            f_lc = pool.submit(_fetch_land_char_history, pnu_used, key)
            f_lu = pool.submit(_fetch_land_use_zones, pnu_used, key)
            f_nb = [pool.submit(_fetch_possession, nb["pnu"], key) for nb in target_neighbors]

            subj_pos = f_pos.result()
            subj_lc = f_lc.result()
            subj_lu = f_lu.result()

            enriched_neighbors: list[dict[str, Any]] = []
            for nb, fut in zip(target_neighbors, f_nb):
                npos = fut.result()
                jimok = npos.get("jimok") or (
                    "도로" if _is_road_jimok("", nb["jibun"]) else ""
                )
                owner_type = npos.get("owner_type") or "미확인"
                is_road = _is_road_jimok(jimok, nb["jibun"])
                is_pub = _is_public_owner(owner_type)
                m = nb["metrics"]
                # Narrow elongated non-road strip touching the parcel -> classic 사유지 현황도로!
                is_road_strip_candidate = (
                    (not is_road)
                    and (not is_pub)
                    and (m["elongation"] >= 2.8 or (m["width_m"] > 0 and m["width_m"] <= 14.0 and m["length_m"] >= 20.0))
                )
                enriched_neighbors.append(
                    {
                        "pnu": nb["pnu"],
                        "jibun": nb["jibun"],
                        "addr": nb["addr"],
                        "distance_m": nb["distance_m"],
                        "jimok": jimok or "미확인",
                        "owner_type": owner_type,
                        "is_road_jimok": is_road,
                        "is_public_owner": is_pub,
                        "is_road_strip_candidate": is_road_strip_candidate,
                        "co_owners": npos.get("co_owners", 0),
                        "official_price_m2": npos.get("official_price_m2", 0),
                        "area_m2": m["area_m2"],
                        "width_m": m["width_m"],
                        "length_m": m["length_m"],
                        "elongation": m["elongation"],
                    }
                )

        base_data = {
            "ok": True,
            "pnu": pnu_used,
            "subject_jibun": str((subj_feat.get("properties") or {}).get("jibun") or "").strip(),
            "subject_addr": str((subj_feat.get("properties") or {}).get("addr") or address).strip(),
            "subject_possession": subj_pos,
            "subject_land_char": subj_lc,
            "subject_land_use": subj_lu,
            "adjacent_parcels": enriched_neighbors,
            "audited_at": time.strftime("%Y-%m-%d %H:%M"),
        }
        _save_cached_audit(pnu_used, base_data)

    # Evaluate legal road verdict freshly using base VWorld data + current raw_text
    subj_lc = base_data.get("subject_land_char") or {}
    neighbors = base_data.get("adjacent_parcels") or []
    road_side_raw = str(subj_lc.get("road_side") or prop.get("road_side_raw") or "").strip()
    past_blind_years = subj_lc.get("past_blind_years") or []

    public_roads = [n for n in neighbors if n["is_road_jimok"] and n["is_public_owner"]]
    private_roads = [n for n in neighbors if n["is_road_jimok"] and not n["is_public_owner"]]
    strip_candidates = [n for n in neighbors if n["is_road_strip_candidate"]]
    all_private_nonroad = [n for n in neighbors if not n["is_road_jimok"] and not n["is_public_owner"]]

    raw_mentions_private_road = bool(
        re.search(
            r"공부상.{0,12}(?:임야|전|답|대).{0,18}현황.{0,10}도로|현황\s*도로.{0,15}(?:사유지|임야|타인)|사도\s*통과",
            raw_text,
        )
    )
    raw_mentions_bulk_sale = bool(re.search(r"일괄\s*매각", raw_text))

    warnings: list[str] = []
    recommended_road_status = subj_lc.get("road_status") or str(prop.get("road_status") or "정보 미기재")

    if public_roads:
        verdict = "PUBLIC_ROAD_OK"
        verdict_level = "safe"
        verdict_label = f"공도(국·공유지 도로) 직접 접면 확인 ({len(public_roads)}필지)"
        pr_names = ", ".join(f"{n['jibun']}({n['owner_type']})" for n in public_roads[:3])
        summary = (
            f"인접 연속지적도 및 토지소유정보 실조회 결과, 국·공유지 법정도로({pr_names})에 직접 접면해 있습니다. "
            f"(토지특성: {road_side_raw or '미기재'})"
        )
        if raw_mentions_private_road:
            warnings.append("공고 비고에 '공부상 임야·현황 도로' 문구가 있으므로 일괄매각 세부 필지별 접도 구간을 교차 확인하세요.")
    elif private_roads:
        verdict = "PRIVATE_ROAD_WARNING"
        verdict_level = "warn"
        verdict_label = f"사유지 도로 접면 주의 (지목 '도로'이나 개인·법인 소유 {len(private_roads)}필지)"
        pr_names = ", ".join(f"{n['jibun']}({n['owner_type']})" for n in private_roads[:3])
        recommended_road_status = "현황도로(사유지 주의)"
        summary = (
            f"인접 도로 필지({pr_names})의 지목은 '도로'이나 소유구분이 국·공유지가 아닌 사유지({private_roads[0]['owner_type']})입니다. "
            "도로 지분이 본건 매각에 포함되지 않았다면 도로 소유자의 토지사용승낙서·지료 협의 또는 도로 매입 없이는 건축허가가 제한될 수 있습니다."
        )
        warnings.append(f"인접 도로 필지 사유지 확인: {pr_names}")
    elif road_side_raw == "맹지":
        verdict = "BLIND_LAND_CONFIRMED"
        verdict_level = "danger"
        verdict_label = "공부상 맹지 확인 (인접 도로 필지 0건)"
        recommended_road_status = "맹지"
        summary = "국토교통부 토지특성정보상 '맹지'이며 인접 연속지적도에서도 국·공유지 도로 필지가 0건입니다."
        warnings.append("공부상 맹지 + 인접 법정도로 0건 — 건축허가 불가 및 주위토지통행권 분쟁 고위험")
    elif (road_side_raw and road_side_raw not in ("지정되지않음", "기타", "미상", "-", "없음")) or raw_mentions_private_road:
        # THE EXACT HONGCHEON 산97 TRAP: LandChar says 세로한면(가), YET zero touching 지목='도로' & zero public land!
        verdict = "DE_FACTO_BLIND_LAND"
        verdict_level = "danger"
        verdict_label = "사실상 맹지 고위험 — 인접 법정도로 0건 · 타인 사유지 현황도로 의심"
        recommended_road_status = "현황도로(사유지 주의)"
        strip_txt = ", ".join(
            f"{n['jibun']}(지목:{n['jimok']}, 소유:{n['owner_type']})"
            for n in (strip_candidates[:4] or all_private_nonroad[:4])
        )
        summary = (
            f"토지특성표에는 '{road_side_raw or '현황도로'}'로 표시되나, VWorld 연속지적도·토지소유정보 실조회 결과 "
            f"본건에 직접 맞닿은 {len(neighbors)}개 인접 필지 중 지목 '도로' 및 국·공유지 필지가 0건입니다. "
            f"진입로 의심 필지({strip_txt})는 모두 지목이 도로가 아닌 사유지({(strip_candidates or all_private_nonroad)[0]['jimok'] if (strip_candidates or all_private_nonroad) else '임야'}·개인 소유)이므로, "
            "본건 일괄매각에 진입도로 필지가 포함되지 않았다면 도로 소유자에게 도로를 매수하거나 토지사용승낙서·사용료를 지급해야만 이용·건축이 가능한 사실상 맹지 위험 토지입니다."
        )
        warnings.append(f"인접 법정도로(지목 '도로' · 국공유지) 0건 — 사유지 현황도로 통과 필수 구조")
        if strip_candidates:
            warnings.append(
                "세장형(도로 형태) 사유지 비도로 필지 포착: "
                + ", ".join(f"{n['jibun']}({n['jimok']}·{n['owner_type']}, 폭 약 {n['width_m']}m)" for n in strip_candidates[:4])
            )
        if past_blind_years:
            warnings.append(
                f"과거 토지특성표({', '.join(past_blind_years[:3])}년)에서 '맹지'로 분류된 이력 확인 — 추후 사유지 현황도로 개설 정황"
            )
        if raw_mentions_bulk_sale and raw_mentions_private_road:
            warnings.append(
                "법원 비고에 '일괄매각 + 공부상 임야이나 현황 도로' 기재 — 매각목록(등기부·매각물건명세서)에서 진입로 필지가 본건에 포함되는지, 타인 소유 사유지 구간이 남는지 반드시 확인 필요"
            )
    else:
        verdict = "UNVERIFIED"
        verdict_level = "info"
        verdict_label = f"인접 필지 {len(neighbors)}건 조회 완료 (도로접면 원천 미기재)"
        summary = f"본건 인접 필지 {len(neighbors)}건을 조회했으나 지목 '도로' 필지는 확인되지 않았습니다."

    return {
        **base_data,
        "verdict": verdict,
        "verdict_level": verdict_level,
        "verdict_label": verdict_label,
        "summary": summary,
        "warnings": warnings,
        "recommended_road_status": recommended_road_status,
        "public_road_count": len(public_roads),
        "private_road_count": len(private_roads),
        "strip_candidate_count": len(strip_candidates),
        "touching_count": len(neighbors),
        "raw_mentions_private_road": raw_mentions_private_road,
        "raw_mentions_bulk_sale": raw_mentions_bulk_sale,
    }
