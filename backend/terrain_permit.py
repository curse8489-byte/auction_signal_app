"""부동산 개발행위허가 · 산지전용허가 8대 물리·법적 요건 종합 판별 엔진 (v42, 0원).

국토교통부 VWorld 공식 토지특성정보(getLandCharacteristics: 지형고저·지형형상·도로접면·토지이용상황) +
VWorld 토지이용계획(getLandUseAttr: 보전/준보전산지·생태·상수원·문화재·재해) +
Copernicus 무료 DEM 9점 표고/고저차/경사도 실측 +
전국 주요 시·군·구 도시계획조례 실제 평균경사도 허가 상한 기준을 통합 평가합니다.

※ 절대 가짜 수치 생성 금지: DEM 90m 격자 경사도는 참고치로 명확히 표기하며,
   인허가 최종 판정은 관할 지자체 5m 격자 정밀 경사도 측량·입목축적조사서 확인을 안내합니다.
"""
from __future__ import annotations

import logging
import math
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any
from urllib.parse import quote

import requests

from backend.config import DB_PATH

logger = logging.getLogger(__name__)

# 전국 주요 시·군·구 도시계획조례 개발행위허가 평균경사도 상한 기준 (도, °)
# ※ 산지관리법 시행령 별표4 전국 법정 상한은 25°이나, 지자체 도시계획조례가 더 엄격하면 조례 기준 우선 적용!
SLOPE_ORDINANCE_LIMITS: dict[str, tuple[float, str]] = {
    # 경기 수도권 (조례가 매우 엄격함: 15° ~ 20°)
    "용인시": (17.5, "용인시 도시계획 조례 (처인구 20°, 기흥·수지구 17.5° — 보수적 17.5° 적용)"),
    "화성시": (15.0, "화성시 도시계획 조례 (평균경사도 15° 이하)"),
    "김포시": (15.0, "김포시 도시계획 조례 (평균경사도 15° 이하)"),
    "평택시": (15.0, "평택시 도시계획 조례 (평균경사도 15° 이하)"),
    "시흥시": (15.0, "시흥시 도시계획 조례 (평균경사도 15° 이하)"),
    "파주시": (15.0, "파주시 도시계획 조례 (도시지역 15°, 비도시 18° 이하)"),
    "고양시": (15.0, "고양시 도시계획 조례 (평균경사도 15° 이하)"),
    "성남시": (15.0, "성남시 도시계획 조례 (평균경사도 15° 이하)"),
    "수원시": (15.0, "수원시 도시계획 조례 (평균경사도 15° 이하)"),
    "안산시": (15.0, "안산시 도시계획 조례 (평균경사도 15° 이하)"),
    "광주시": (15.0, "경기도 광주시 도시계획 조례 (평균경사도 15° 이하 — 단, 20° 완화 특례 확인)"),
    "남양주시": (18.0, "남양주시 도시계획 조례 (평균경사도 18° 이하)"),
    "양평군": (20.0, "양평군 도시계획 조례 (평균경사도 20° 이하 — 주거·상업·관리 등 확인)"),
    "가평군": (20.0, "가평군 도시계획 조례 (평균경사도 20° 이하)"),
    "포천시": (20.0, "포천시 도시계획 조례 (평균경사도 20° 이하)"),
    "여주시": (20.0, "여주시 도시계획 조례 (평균경사도 20° 이하)"),
    "이천시": (20.0, "이천시 도시계획 조례 (평균경사도 20° 이하)"),
    "안성시": (20.0, "안성시 도시계획 조례 (평균경사도 20° 이하)"),
    "양주시": (18.0, "양주시 도시계획 조례 (평균경사도 18° 이하)"),
    "연천군": (20.0, "연천군 도시계획 조례 (평균경사도 20° 이하)"),
    "하남시": (15.0, "하남시 도시계획 조례 (평균경사도 15° 이하)"),
    "오산시": (15.0, "오산시 도시계획 조례 (평균경사도 15° 이하)"),
    "안양시": (15.0, "안양시 도시계획 조례 (평균경사도 15° 이하)"),
    "의왕시": (15.0, "의왕시 도시계획 조례 (평균경사도 15° 이하)"),
    # 특·광역시
    "서울": (15.0, "서울특별시 도시계획 조례 (비오톱 1등급·경사도 엄격 제한)"),
    "인천": (18.0, "인천광역시 도시계획 조례 (강화·옹진군 20° 등 구·군별 확인)"),
    "부산": (18.0, "부산광역시 도시계획 조례 (평균경사도 18°~20° 이하)"),
    "대구": (20.0, "대구광역시 도시계획 조례 (평균경사도 20° 이하)"),
    "대전": (20.0, "대전광역시 도시계획 조례 (평균경사도 20° 이하)"),
    "울산": (20.0, "울산광역시 도시계획 조례 (평균경사도 20° 이하)"),
    "세종": (18.0, "세종특별자치시 도시계획 조례 (평균경사도 18° 이하)"),
    # 충청·강원·영남·호남·제주 주요 지자체
    "천안시": (20.0, "천안시 도시계획 조례 (평균경사도 20° 이하)"),
    "아산시": (20.0, "아산시 도시계획 조례 (평균경사도 20° 이하)"),
    "청주시": (20.0, "청주시 도시계획 조례 (평균경사도 20° 이하)"),
    "충주시": (20.0, "충주시 도시계획 조례 (평균경사도 20° 이하)"),
    "원주시": (20.0, "원주시 도시계획 조례 (평균경사도 20° 이하)"),
    "춘천시": (20.0, "춘천시 도시계획 조례 (평균경사도 20° 이하)"),
    "강릉시": (20.0, "강릉시 도시계획 조례 (평균경사도 20° 이하)"),
    "홍천군": (25.0, "홍천군 도시계획 조례 · 산지관리법 (평균경사도 25° 이하)"),
    "평창군": (25.0, "평창군 도시계획 조례 · 산지관리법 (평균경사도 25° 이하)"),
    "포항시": (20.0, "포항시 도시계획 조례 (평균경사도 20° 이하)"),
    "경주시": (20.0, "경주시 도시계획 조례 (평균경사도 20° 이하)"),
    "창원시": (20.0, "창원시 도시계획 조례 (평균경사도 20° 이하)"),
    "김해시": (18.0, "김해시 도시계획 조례 (평균경사도 18° 이하)"),
    "양산시": (20.0, "양산시 도시계획 조례 (평균경사도 20° 이하)"),
    "제주": (18.0, "제주특별자치도 도시계획 조례 (곶자왈·오름·경사도 및 지하수보전등급 엄격)"),
}


def get_municipality_slope_limit(address: str, region: str = "") -> dict[str, Any]:
    """Return applicable municipal urban-planning ordinance slope limit (degrees) + law.go.kr link."""
    addr = str(address or "").strip()
    reg = str(region or "").strip()

    # Handle 경기 광주시 vs 광주광역시 cleanly
    if "경기도 광주시" in addr or "경기 광주시" in addr:
        lim, note = SLOPE_ORDINANCE_LIMITS["광주시"]
        muni = "경기도 광주시"
    elif "광주광역시" in addr or reg == "광주":
        lim, note = (20.0, "광주광역시 도시계획 조례 (평균경사도 20° 이하)")
        muni = "광주광역시"
    else:
        lim, note, muni = 25.0, "산지관리법 시행령 별표4 (법정 상한 25° 이하 · 관할 시·군 도시계획조례 15~22° 확인 필수)", ""
        # First match exact 시/군 in address
        m_sgg = re.search(r"([가-힣]{2,5}(?:시|군))", addr)
        sgg_hit = m_sgg.group(1) if m_sgg else ""
        if sgg_hit and sgg_hit in SLOPE_ORDINANCE_LIMITS:
            lim, note = SLOPE_ORDINANCE_LIMITS[sgg_hit]
            muni = sgg_hit
        else:
            for k, (v_lim, v_note) in SLOPE_ORDINANCE_LIMITS.items():
                if k in addr or (reg and k == reg):
                    lim, note = v_lim, v_note
                    muni = sgg_hit or k
                    break
            if not muni:
                muni = sgg_hit or reg or "관할 지자체"

    ord_url = f"https://www.law.go.kr/ordinSc.do?menuId=3&subMenuId=27&tabMenuId=139&query={quote(f'{muni} 도시계획 조례')}"
    return {
        "municipality": muni,
        "max_slope_deg": lim,
        "statutory_forest_limit": 25.0,
        "basis": note,
        "ordinance_url": ord_url,
    }


def measure_dem_elevation_slope(
    lat: float,
    lng: float,
    bounds: tuple[float, float, float, float] | None = None,
    timeout: float = 4.5,
) -> dict[str, Any]:
    """Measure parcel elevation (m), relief (m), and 9-point DEM slope (degrees) via free Open-Meteo Copernicus DEM.

    Note: 90m DEM resolution smooths sharp micro-cliffs, so this is always paired with official
    VWorld getLandCharacteristics `tpgrphHgCodeNm` (평지/완경사/급경사/고지) and labeled transparently.
    """
    if not (32.0 < float(lat or 0) < 39.5 and 124.0 < float(lng or 0) < 132.5):
        return {"ok": False}

    lat0, lng0 = float(lat), float(lng)
    if bounds and len(bounds) == 4:
        minx, miny, maxx, maxy = bounds
        dx = max((maxx - minx) / 2.0, 0.00038)
        dy = max((maxy - miny) / 2.0, 0.00030)
    else:
        dx, dy = 0.00038, 0.00030  # ~33m radius

    pts = [
        (lat0, lng0),
        (lat0 + dy, lng0), (lat0 - dy, lng0),
        (lat0, lng0 + dx), (lat0, lng0 - dx),
        (lat0 + dy, lng0 + dx), (lat0 + dy, lng0 - dx),
        (lat0 - dy, lng0 + dx), (lat0 - dy, lng0 - dx),
    ]
    try:
        r = requests.get(
            "https://api.open-meteo.com/v1/elevation",
            params={
                "latitude": ",".join(f"{p[0]:.6f}" for p in pts),
                "longitude": ",".join(f"{p[1]:.6f}" for p in pts),
            },
            timeout=timeout,
        )
        if r.status_code != 200:
            return {"ok": False}
        elevs = r.json().get("elevation") or []
        if len(elevs) != 9:
            return {"ok": False}
        vals = [float(z) for z in elevs]
        c, n, so, e, w = vals[0], vals[1], vals[2], vals[3], vals[4]
        dy_m = dy * 111320.0
        dx_m = dx * 111320.0 * math.cos(math.radians(lat0))
        diag_m = math.hypot(dx_m, dy_m)
        dz_dy = (n - so) / (2.0 * dy_m)
        dz_dx = (e - w) / (2.0 * dx_m)
        center_deg = math.degrees(math.atan(math.hypot(dz_dx, dz_dy)))
        dists = [dy_m, dy_m, dx_m, dx_m, diag_m, diag_m, diag_m, diag_m]
        neigh_slopes = [math.degrees(math.atan(abs(z - c) / dm)) for z, dm in zip(vals[1:], dists)]
        avg_deg = round((center_deg + sum(neigh_slopes) / len(neigh_slopes)) / 2.0, 1)
        max_deg = round(max([center_deg] + neigh_slopes), 1)
        min_m = round(min(vals), 1)
        max_m = round(max(vals), 1)
        return {
            "ok": True,
            "elevation_m": round(c, 1),
            "min_elevation_m": min_m,
            "max_elevation_m": max_m,
            "relief_m": round(max_m - min_m, 1),
            "avg_slope_deg": avg_deg,
            "max_slope_deg": max_deg,
            "source": "Copernicus DEM 9점 표고 실측 (광역 격자 참고치 · 정밀 5m 측량 별도)",
        }
    except Exception:
        return {"ok": False}


def evaluate_development_feasibility(
    prop: dict[str, Any],
    land_char: dict[str, Any] | None = None,
    land_use_zones: list[str] | str | None = None,
    dem_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate all 8 physical & legal development-permit factors for a land/forest/building parcel."""
    lc = land_char or {}
    addr = str(prop.get("address") or "")
    reg = str(prop.get("region") or "")
    ptype = str(prop.get("property_type") or "")
    jimok = str(lc.get("lndcgrCodeNm") or prop.get("jimok") or "")
    topo_h = str(lc.get("topography_height") or prop.get("topo_height") or "").strip()
    topo_f = str(lc.get("topography_shape") or prop.get("topo_shape") or "").strip()
    use_sittn = str(lc.get("land_use_status") or prop.get("land_use_sittn") or "").strip()
    road_status = str(prop.get("road_status") or lc.get("road_status") or "정보 미기재").strip()
    prpos = str(prop.get("prpos_area") or lc.get("prpos_area_1") or "").strip()

    if isinstance(land_use_zones, list):
        zones_list = [str(z).strip() for z in land_use_zones if str(z).strip()]
    else:
        raw_z = str(land_use_zones or prop.get("land_use_zones") or "")
        zones_list = [z.strip() for z in re.split(r"[|,;\n]+", raw_z) if z.strip()]
    zones_blob = " | ".join([prpos] + zones_list)

    muni_ord = get_municipality_slope_limit(addr, reg)
    lim_deg = float(muni_ord["max_slope_deg"])

    dem = dem_data or {}
    slope_deg = dem.get("avg_slope_deg") if dem.get("ok") else (
        float(prop.get("slope_deg")) if prop.get("slope_deg") is not None and float(prop.get("slope_deg") or -1) >= 0 else None
    )
    max_slope_deg = dem.get("max_slope_deg") if dem.get("ok") else None
    elev_m = dem.get("elevation_m") if dem.get("ok") else (
        float(prop.get("elevation_m")) if prop.get("elevation_m") is not None and float(prop.get("elevation_m") or -999) > -500 else None
    )
    relief_m = dem.get("relief_m") if dem.get("ok") else None

    is_forest = ("임야" in ptype) or (jimok == "임야") or ("자연림" in use_sittn) or ("조림" in use_sittn)
    is_farmland = ("농지" in ptype) or (jimok in ("전", "답", "과수원"))

    checks: list[dict[str, str]] = []
    red_flags = 0
    warn_flags = 0

    # 1. 경사도 (Slope — 공적 지형고저 + DEM 실측 vs 지자체 조례 상한)
    if topo_h in ("급경사", "고지") or (slope_deg is not None and slope_deg >= lim_deg):
        red_flags += 1
        s_level = "danger"
        s_txt = (
            f"🔴 급경사·고지 허가제한 위험 — VWorld 공적 지형고저 [{topo_h or '미기재'}]"
            f"{f' · DEM 실측 평균 {slope_deg}°(최대 {max_slope_deg}°)' if slope_deg is not None else ''}. "
            f"{muni_ord['municipality']} 조례 상한({lim_deg}°) 초과 가능성 매우 높음 → 입찰 전 5m 정밀 경사도 측량 필수!"
        )
    elif topo_h == "완경사" or (slope_deg is not None and slope_deg >= max(8.0, lim_deg - 6.0)):
        warn_flags += 1
        s_level = "warn"
        s_txt = (
            f"⚠️ 완경사·토목비 확인 — VWorld 공적 [{topo_h or '미기재'}]"
            f"{f' · DEM 실측 평균 {slope_deg}°' if slope_deg is not None else ''} "
            f"(관할 {muni_ord['municipality']} 조례 상한 {lim_deg}° 이하 기준). 절·성토·옹벽 비용 및 정밀 경사도 확인 필요."
        )
    elif topo_h == "평지" or (slope_deg is not None and slope_deg < 8.0):
        s_level = "ok"
        s_txt = (
            f"✅ 경사도 유리 — VWorld 공적 [{topo_h or '평탄 추정'}]"
            f"{f' · DEM 실측 평균 {slope_deg}°' if slope_deg is not None else ''} "
            f"({muni_ord['municipality']} 조례 상한 {lim_deg}° 대비 여유)."
        )
    elif topo_h == "저지":
        warn_flags += 1
        s_level = "warn"
        s_txt = "⚠️ 저지대 — 침수 이력·성토 비용 및 우수 배수 계획 확인 필요."
    else:
        s_level = "info"
        s_txt = f"ℹ️ 지형고저 정보 미기재 — {muni_ord['municipality']} 조례 상한({lim_deg}°) 기준 현장·지형도 확인 필요."
    checks.append({"key": "slope", "icon": "⛰️", "title": f"경사도 (조례 상한 {lim_deg}°)", "level": s_level, "detail": s_txt})

    # 2. 표고(해발고도) · 고저차 (산지관리법 표고 50% 이하 기준)
    if elev_m is not None:
        if elev_m >= 250 or (relief_m is not None and relief_m >= 35):
            warn_flags += 1
            e_lvl = "warn"
            e_txt = f"⚠️ 고지대·고저차 큼 (해발 {elev_m}m{f', 필지 고저차 {relief_m}m' if relief_m is not None else ''}) — 산지관리법상 산자락 하단부~정상부 표고 50/100 미만 기준 및 상수도 가압·도로 개설비 주의."
        else:
            e_lvl = "ok"
            e_txt = f"✅ 표고 양호 (해발 {elev_m}m{f', 필지 고저차 {relief_m}m' if relief_m is not None else ''}) — 표고 제한 부담 낮음."
        checks.append({"key": "elevation", "icon": "📏", "title": "해발표고 · 고저차", "level": e_lvl, "detail": e_txt})

    # 3. 지형형상 (건축배치·건폐율 효율)
    if topo_f in ("자루형", "삼각형", "역삼각형"):
        warn_flags += 1
        f_lvl = "warn"
        f_txt = f"⚠️ [{topo_f}] 불리한 토지 형상 — 건축선 후퇴·주차장 배치·진입로 폭(자루형 목 부분 폭 4m 이상) 확보 여부 확인 필수."
    elif topo_f == "부정형":
        warn_flags += 1
        f_lvl = "warn"
        f_txt = f"⚠️ [부정형] — 경계 굴곡으로 유효 건축면적 감소 및 옹벽·토목비 증가 가능성 확인."
    elif topo_f in ("정방형", "가로장방", "세로장방", "사다리형"):
        f_lvl = "ok"
        f_txt = f"✅ [{topo_f}] 건축 배치 및 건폐율 활용 유리한 정형 필지."
    else:
        f_lvl = "info"
        f_txt = "ℹ️ 지형형상 미기재 — 연속지적도에서 필지 모양 직접 확인."
    checks.append({"key": "shape", "icon": "📐", "title": "토지 형상 (건축효율)", "level": f_lvl, "detail": f_txt})

    # 4. 산지구분 · 입목축적 · 전용부담금
    has_bojeon_sanji = "보전산지" in zones_blob.replace("준보전산지", "")
    has_junbojeon = "준보전산지" in zones_blob
    has_jinhung_farm = "농업진흥구역" in zones_blob or "농업보호구역" in zones_blob
    if has_bojeon_sanji:
        red_flags += 1
        checks.append({
            "key": "forest",
            "icon": "🌲",
            "title": "산지구분 · 입목축적",
            "level": "danger",
            "detail": "🔴 보전산지(임업용·공익용산지) — 산지관리법상 일반 건축·개발행위 원칙 불가(임업인 특례 외 제한). 입목축적(시군 평균 150% 이하) 및 보전산지 해제 여부 필수 확인.",
        })
    elif is_forest or has_junbojeon:
        warn_flags += 1
        checks.append({
            "key": "forest",
            "icon": "🌲",
            "title": "산지구분 · 입목축적 · 전용비",
            "level": "warn",
            "detail": f"⚠️ {'준보전산지 확인(개발 검토 가능)' if has_junbojeon else '임야(산지구분 확인 필요)'} — 산지전용허가 시 ① 관할 시·군 평균 입목축적의 150% 이하(입목축적조사서), ② 대체산림자원조성비 + 산지복구비 예치 필수.",
        })
    elif has_jinhung_farm:
        red_flags += 1
        checks.append({
            "key": "farm",
            "icon": "🌾",
            "title": "농지구분 · 전용부담금",
            "level": "danger",
            "detail": "🔴 농업진흥구역(절대농지) — 농지법상 일반 건축·근생·창고 전용 원칙 불가.",
        })
    elif is_farmland:
        warn_flags += 1
        checks.append({
            "key": "farm",
            "icon": "🌾",
            "title": "농지전용 · 보전부담금",
            "level": "warn",
            "detail": "⚠️ 비진흥 농지 — 농취증 제출 및 개발 시 농지전용허가·농지보전부담금(개별공시지가 30%, ㎡당 5만원 상한) 반영 필수.",
        })

    # 5. 진입도로 (폭 4m · 공도/사도)
    if "맹지" in road_status or "사유지 주의" in road_status:
        red_flags += 1
        r_lvl = "danger"
        r_txt = f"🔴 {road_status} — 건축법 제44조(폭 4m 이상 도로 2m 접도) 미충족 시 개발행위·건축허가 절대 불가. 토지사용승낙서·도로 매입 가능성 필수 확인."
    elif "차량불가" in road_status:
        warn_flags += 1
        r_lvl = "warn"
        r_txt = f"⚠️ {road_status} — 현황 폭 4m 미만 가능성 높음. 건축선 후퇴(도로 중심선 2m) 및 소방차 진입 요건 확인 필수."
    elif "접도" in road_status:
        r_lvl = "ok"
        r_txt = f"✅ {road_status} — 인접 도로 필지의 국유지·공유지(공도) 여부 및 실제 폭 4m(대규모 개발 시 6m) 현장 확인."
    else:
        r_lvl = "info"
        r_txt = "ℹ️ 도로접면 미기재 — 상단 [국유지·도로 소유주체] 지도 및 토지이음으로 공도 접면 여부 확인."
    checks.append({"key": "road", "icon": "🛣️", "title": "진입도로 (건축법 제44조)", "level": r_lvl, "detail": r_txt})

    # 6. 배수 · 상하수도 · 오수처리
    water_hits = [z for z in ("상수원보호구역", "수변구역", "수질보전특별대책지역", "배출시설설치제한지역", "하천구역") if z in zones_blob]
    if water_hits:
        red_flags += 1 if any(k in water_hits for k in ("상수원보호구역", "수변구역", "하천구역")) else 0
        warn_flags += 1
        w_lvl = "danger" if any(k in water_hits for k in ("상수원보호구역", "수변구역")) else "warn"
        w_txt = f"{'🔴' if w_lvl == 'danger' else '⚠️'} 수질·배수 규제 탐지 ({', '.join(water_hits)}) — 오수처리시설 방류수질 강화(BOD 10ppm 이하)·배출시설 제한 및 우수 배수(구거·하천 점용허가) 필수 검토."
    else:
        w_lvl = "ok"
        w_txt = "✅ 상수원·수변구역 미탐지 — 단, 비도시지역은 상수도 인입·지하수 관정·정화조 방류구(구거·도로측구) 연결 동의 현장 확인."
    checks.append({"key": "water", "icon": "💧", "title": "배수 · 상하수도 · 오수처리", "level": w_lvl, "detail": w_txt})

    # 7. 생태자연도 · 문화재 · 군사 · 재해 · 그린벨트
    env_hits = [z for z in ("개발제한구역", "생태자연도", "문화재보호구역", "군사기지", "군사시설보호", "비행안전", "산사태", "자연재해위험", "자연공원", "국립공원", "도립공원", "국가지정문화재") if z in zones_blob]
    if env_hits:
        if any(k in env_hits for k in ("개발제한구역", "자연공원", "국립공원", "생태자연도")):
            red_flags += 1
            env_lvl = "danger"
        else:
            warn_flags += 1
            env_lvl = "warn"
        env_txt = f"{'🔴' if env_lvl == 'danger' else '⚠️'} 타법령 중첩 규제 ({', '.join(env_hits)}) — 환경영향평가·문화재 현상변경(500m 앙각)·군사작전성 협의 필수."
    else:
        env_lvl = "ok"
        env_txt = "✅ 그린벨트·문화재·군사보호구역 특이 규제 미탐지 (임야는 환경공간정보 생태자연도 1등급·산사태위험 1~2등급 추가 확인 권장)."
    checks.append({"key": "env", "icon": "🛡️", "title": "생태 · 문화재 · 군사 · 재해", "level": env_lvl, "detail": env_txt})

    # 8. 지자체 조례 & 연접개발·개발부담금
    checks.append({
        "key": "ordinance",
        "icon": "🏛️",
        "title": f"관할 조례 ({muni_ord['municipality']})",
        "level": "info",
        "detail": f"{muni_ord['basis']} · 연접개발 면적 제한 및 기반시설(전기·통신·진입로) 비용 반영 필수.",
    })

    if red_flags > 0:
        grade = "고위험(허가제한 주의)"
        level = "danger"
    elif warn_flags >= 2:
        grade = "조건부(측량·전용·토목 확인)"
        level = "warn"
    else:
        grade = "개발·인허가 양호"
        level = "ok"

    return {
        "grade": grade,
        "level": level,
        "red_flags": red_flags,
        "warn_flags": warn_flags,
        "topo_height": topo_h,
        "topo_shape": topo_f,
        "land_use_status": use_sittn,
        "slope_deg": slope_deg,
        "max_slope_deg": max_slope_deg,
        "elevation_m": elev_m,
        "relief_m": relief_m,
        "municipality_slope_limit": muni_ord,
        "checks": checks,
    }


def backfill_terrain_data(
    db_path: str | None = None,
    max_items: int = 2200,
    workers: int = 10,
    with_dem_for_forest_land: bool = True,
) -> dict[str, Any]:
    """Concurrently index VWorld getLandCharacteristics (topo_height, topo_shape, land_use_sittn)
    and free Copernicus DEM (slope_deg, elevation_m) for active land/forest/farm/detached/commercial parcels."""
    from backend.parcel_intel import _fetch_land_characteristics, _resolve_vworld_key

    vkey = _resolve_vworld_key("")
    if not vkey:
        return {"ok": False, "error": "VWORLD_API_KEY 없음"}

    target_db = str(db_path or DB_PATH)
    conn = sqlite3.connect(target_db, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.row_factory = sqlite3.Row
    cols = {r[1] for r in conn.execute("PRAGMA table_info(properties)")}
    for col_name, col_def in (
        ("topo_height", "TEXT NOT NULL DEFAULT ''"),
        ("topo_shape", "TEXT NOT NULL DEFAULT ''"),
        ("land_use_sittn", "TEXT NOT NULL DEFAULT ''"),
        ("slope_deg", "REAL"),
        ("elevation_m", "REAL"),
        ("terrain_checked", "INTEGER NOT NULL DEFAULT 0"),
    ):
        if col_name not in cols:
            conn.execute(f"ALTER TABLE properties ADD COLUMN {col_name} {col_def}")
    conn.commit()

    rows = [dict(r) for r in conn.execute(
        """
        SELECT id, property_type, pnu, lat, lng
          FROM properties
         WHERE terrain_checked = 0
           AND length(pnu) = 19
           AND status NOT IN ('낙찰','낙찰/종결','매각','입찰마감','입찰마감/종결','종결','취소','취하','기각','목록제외','목록제외(낙찰·취하·기일변경)','목록제외(종결·취소)')
           AND property_type IN ('임야','토지','농지','대지','단독주택','단독/다가구','근린상가','공장/창고','숙박시설')
         ORDER BY
           CASE property_type WHEN '임야' THEN 0 WHEN '토지' THEN 1 WHEN '농지' THEN 2 WHEN '대지' THEN 3 ELSE 4 END ASC,
           land_use_checked DESC,
           id ASC
         LIMIT ?
        """,
        (int(max_items),),
    ).fetchall()]
    conn.close()

    stats = {"candidates": len(rows), "indexed": 0, "with_topo": 0, "with_dem": 0, "steep_count": 0, "flat_gentle_count": 0}
    if not rows:
        return stats

    def _flush_batch(batch: list[tuple[str, str, str, Any, Any, int]]) -> None:
        if not batch:
            return
        wconn = sqlite3.connect(target_db, timeout=30)
        try:
            wconn.execute("PRAGMA busy_timeout=30000")
            wconn.executemany(
                "UPDATE properties SET topo_height=?, topo_shape=?, land_use_sittn=?, slope_deg=?, elevation_m=?, terrain_checked=1 WHERE id=?",
                batch,
            )
            wconn.commit()
        finally:
            wconn.close()

    def _work(r: dict[str, Any]) -> tuple[int, dict[str, Any], dict[str, Any]]:
        lc = _fetch_land_characteristics(str(r["pnu"]), vkey)
        dem: dict[str, Any] = {}
        la = float(r.get("lat") or 0.0)
        ln = float(r.get("lng") or 0.0)
        if with_dem_for_forest_land and r["property_type"] in ("임야", "토지", "농지", "대지") and 32.0 < la < 39.5 and 124.0 < ln < 132.5:
            dem = measure_dem_elevation_slope(la, ln, timeout=3.5)
        return int(r["id"]), lc, dem

    pending_batch: list[tuple[str, str, str, Any, Any, int]] = []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        futs = [pool.submit(_work, r) for r in rows]
        for fut in as_completed(futs):
            try:
                pid, lc, dem = fut.result()
            except Exception:
                continue
            th = str(lc.get("topography_height") or "").strip()
            tf = str(lc.get("topography_shape") or "").strip()
            lu = str(lc.get("land_use_status") or "").strip()
            s_deg = dem.get("avg_slope_deg") if dem.get("ok") else None
            e_m = dem.get("elevation_m") if dem.get("ok") else None
            pending_batch.append((th, tf, lu, s_deg, e_m, pid))
            stats["indexed"] += 1
            if th or tf:
                stats["with_topo"] += 1
            if s_deg is not None:
                stats["with_dem"] += 1
            if th in ("급경사", "고지"):
                stats["steep_count"] += 1
            elif th in ("평지", "완경사"):
                stats["flat_gentle_count"] += 1
            if len(pending_batch) >= 25:
                _flush_batch(pending_batch)
                pending_batch.clear()
    if pending_batch:
        _flush_batch(pending_batch)
    return stats
