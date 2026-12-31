"""Master database of major Korean redevelopment/reconstruction/MoaTown zones and address/coordinate matcher."""

from __future__ import annotations

import math
from typing import Any

REDEV_ZONES: list[dict[str, Any]] = [
    {
        "id": "hwagok_359_moa",
        "name": "서울 강서 화곡동 359 모아타운",
        "region": "서울",
        "district": "강서구",
        "dong": "화곡동",
        "project_type": "모아타운",
        "stage": "관리계획승인",
        "stage_step": 3,
        "lat": 37.5415,
        "lng": 126.8405,
        "radius_km": 1.2,
        "summary": "강서구 화곡동 359번지 일대 모아타운 관리계획 승인 구역. 소규모주택정비·가로주택 결합 추진으로 저층 빌라 지분 가치 부각.",
    },
    {
        "id": "bongcheon_635_moa",
        "name": "서울 관악 봉천동 635-2 모아타운",
        "region": "서울",
        "district": "관악구",
        "dong": "봉천동",
        "project_type": "모아타운",
        "stage": "조합설립추진",
        "stage_step": 3,
        "lat": 37.4828,
        "lng": 126.9425,
        "radius_km": 1.2,
        "summary": "관악구 봉천동 635-2 일대 노후 저층주거지 모아타운 추진 구역. 2호선 봉천·서울대입구 생활권 연계 정비 기대.",
    },
    {
        "id": "sillim_10_redev",
        "name": "서울 관악 신림10구역 재개발",
        "region": "서울",
        "district": "관악구",
        "dong": "신림동",
        "project_type": "재개발",
        "stage": "신속통합기획",
        "stage_step": 2,
        "lat": 37.4742,
        "lng": 126.9295,
        "radius_km": 1.3,
        "summary": "관악구 신림동 일대 신림뉴타운·신속통합기획 연계 재개발 구역. 단독·다가구 대지지분 매물 관심 집중.",
    },
    {
        "id": "seongsu_1_redev",
        "name": "서울 성동 성수전략정비구역 1지구 재개발",
        "region": "서울",
        "district": "성동구",
        "dong": "성수동",
        "project_type": "재개발",
        "stage": "사업시행인가",
        "stage_step": 5,
        "lat": 37.5418,
        "lng": 127.0445,
        "radius_km": 1.2,
        "summary": "한강변 초고층 정비계획이 확정된 성수전략정비구역 1지구. 서울 동부권 핵심 랜드마크 재개발 사업지.",
    },
    {
        "id": "jamsil_5_recon",
        "name": "서울 송파 잠실주공5단지 재건축",
        "region": "서울",
        "district": "송파구",
        "dong": "잠실동",
        "project_type": "재건축",
        "stage": "사업시행인가",
        "stage_step": 5,
        "lat": 37.5152,
        "lng": 127.0998,
        "radius_km": 1.0,
        "summary": "송파구 잠실역 초역세권 대단지 재건축 핵심 사업지. 최고 70층 정비계획 변경 통과로 사업 가속화.",
    },
    {
        "id": "gaebong_49_redev",
        "name": "서울 구로 개봉동 49 정비사업",
        "region": "서울",
        "district": "구로구",
        "dong": "개봉동",
        "project_type": "재개발",
        "stage": "구역지정",
        "stage_step": 2,
        "lat": 37.4952,
        "lng": 126.8548,
        "radius_km": 1.2,
        "summary": "구로구 개봉동 49번지 일대 노후 주거지 정비사업 구역. 1호선 개봉역 인접 및 소액 다세대 투자 수요 유입.",
    },
    {
        "id": "sinwol1_229_sinto",
        "name": "서울 양천 신월1동 229 신속통합기획 후보지",
        "region": "서울",
        "district": "양천구",
        "dong": "신월동",
        "project_type": "신속통합기획",
        "stage": "후보지선정",
        "stage_step": 1,
        "lat": 37.5292,
        "lng": 126.8328,
        "radius_km": 1.2,
        "summary": "양천구 신월동 229번지 일대 서울시 신속통합기획 재개발 후보지. 고도제한 완화 논의와 함께 초기 진입 매력.",
    },
    {
        "id": "ahyeon_moa",
        "name": "서울 마포 아현동 모아타운",
        "region": "서울",
        "district": "마포구",
        "dong": "아현동",
        "project_type": "모아타운",
        "stage": "관리계획수립",
        "stage_step": 2,
        "lat": 37.5565,
        "lng": 126.9562,
        "radius_km": 1.0,
        "summary": "마포구 아현동 일대 도심 직주근접 모아타운 추진 구역. 아현뉴타운 배후 주거지 정비 수요 우수.",
    },
    {
        "id": "seongnam_sujin1_redev",
        "name": "경기 성남 수진1구역 재개발",
        "region": "경기",
        "district": "성남시 수정구",
        "dong": "수진동",
        "project_type": "재개발",
        "stage": "사업시행인가",
        "stage_step": 5,
        "lat": 37.4375,
        "lng": 127.1398,
        "radius_km": 1.2,
        "summary": "성남시 수정구 수진1구역 공공참여 대규모 재개발(5,000여 세대). 8호선 수진·신흥역 역세권 핵심 정비지.",
    },
    {
        "id": "incheon_guwol_moa",
        "name": "인천 남동구 구월동 모아타운",
        "region": "인천",
        "district": "남동구",
        "dong": "구월동",
        "project_type": "모아타운",
        "stage": "관리계획수립",
        "stage_step": 2,
        "lat": 37.4508,
        "lng": 126.7052,
        "radius_km": 1.2,
        "summary": "인천 남동구 구월동 원도심 노후 주거·근린권역 소규모주택정비(모아타운) 관리지역 추진 구역.",
    },
    {
        "id": "busan_udong3_redev",
        "name": "부산 해운대 우동3구역 재개발",
        "region": "부산",
        "district": "해운대구",
        "dong": "우동",
        "project_type": "재개발",
        "stage": "관리처분인가",
        "stage_step": 6,
        "lat": 35.1665,
        "lng": 129.1588,
        "radius_km": 1.2,
        "summary": "부산 해운대구 우동3구역 하이엔드 대단지 재개발 사업지. 해운대역·센텀 생활권 인접 핵심 정비구역.",
    },
    {
        "id": "gwangmyeong_11_redev",
        "name": "경기 광명11구역 재개발",
        "region": "경기",
        "district": "광명시",
        "dong": "광명동",
        "project_type": "재개발",
        "stage": "착공·일반분양",
        "stage_step": 8,
        "lat": 37.4795,
        "lng": 126.8545,
        "radius_km": 1.2,
        "summary": "광명뉴타운 최대 규모(4,200여 세대) 광명11R구역 재개발. 7호선 광명사거리역 초역세권 대장주.",
    },
    {
        "id": "siheung_4_redev",
        "name": "시흥4구역",
        "region": "서울",
        "district": "금천구",
        "dong": "시흥동",
        "project_type": "재개발",
        "stage": "지정 공람",
        "stage_step": 2,
        "lat": 37.4562,
        "lng": 126.9068,
        "radius_km": 0.7,
        "summary": "금천구 시흥4구역 신속통합기획 주택정비형 재개발(지정 공람 단계). 신안산선 시흥사거리역 생활권.",
    },
    {
        "id": "doksan_1_redev",
        "name": "독산1구역 주택정비형 재개발사업",
        "region": "서울",
        "district": "금천구",
        "dong": "독산동",
        "project_type": "재개발",
        "stage": "시행자 확정",
        "stage_step": 5,
        "lat": 37.4665,
        "lng": 126.9012,
        "radius_km": 0.7,
        "summary": "금천구 독산1구역 주택정비형 재개발사업(시행자 확정 단계). 가산디지털단지 직주근접.",
    },
    {
        "id": "incheon_juan_redev",
        "name": "인천 주안·도화 재정비촉진지구",
        "region": "인천",
        "district": "미추홀구",
        "dong": "주안동",
        "project_type": "재개발",
        "stage": "사업시행인가",
        "stage_step": 6,
        "lat": 37.4648,
        "lng": 126.6802,
        "radius_km": 1.2,
        "summary": "인천 미추홀구 주안·도화동 일대 대규모 재정비촉진지구(주안역·시민공원역 더블역세권).",
    },
    {
        "id": "siheung_1_redev",
        "name": "시흥1구역",
        "region": "서울",
        "district": "금천구",
        "dong": "시흥동",
        "project_type": "재개발",
        "stage": "구역지정",
        "stage_step": 3,
        "lat": 37.4525,
        "lng": 126.9065,
        "radius_km": 0.5,
        "summary": "금천구 시흥1구역 주택재개발 정비구역지정 완료 구역.",
    },
    {
        "id": "doksan_2_redev",
        "name": "독산2구역 주택정비형 재개발사업",
        "region": "서울",
        "district": "금천구",
        "dong": "독산동",
        "project_type": "재개발",
        "stage": "시행자 확정",
        "stage_step": 5,
        "lat": 37.4632,
        "lng": 126.9018,
        "radius_km": 0.5,
        "summary": "금천구 독산2구역 주택정비형 재개발사업(시행자 확정 단계).",
    },
    {
        "id": "doksan_siheung_redev",
        "name": "독산시흥구역",
        "region": "서울",
        "district": "금천구",
        "dong": "독산동",
        "project_type": "재개발",
        "stage": "시행자 확정",
        "stage_step": 5,
        "lat": 37.4568,
        "lng": 126.9005,
        "radius_km": 0.5,
        "summary": "금천구 독산시흥구역 재개발(시행자 확정 단계).",
    },
    {
        "id": "sillim_4_redev",
        "name": "(가칭)신림4재정비촉진구역 재개발정비사업",
        "region": "서울",
        "district": "관악구",
        "dong": "신림동",
        "project_type": "재개발",
        "stage": "후보지",
        "stage_step": 1,
        "lat": 37.4695,
        "lng": 126.9318,
        "radius_km": 0.5,
        "summary": "관악구 신림4재정비촉진구역 재개발정비사업 후보지(미림여고·서울대벤처타운역 인접).",
    },
    {
        "id": "sillim_8_redev",
        "name": "신림8구역 재개발정비사업",
        "region": "서울",
        "district": "관악구",
        "dong": "신림동",
        "project_type": "재개발",
        "stage": "시행자 확정",
        "stage_step": 5,
        "lat": 37.4735,
        "lng": 126.9175,
        "radius_km": 0.5,
        "summary": "관악구 신림8구역 재개발정비사업(난곡동·시행자 확정 단계).",
    },
    {
        "id": "sillim_7_redev",
        "name": "신림7구역 재개발정비사업",
        "region": "서울",
        "district": "관악구",
        "dong": "신림동",
        "project_type": "재개발",
        "stage": "시행자 확정",
        "stage_step": 5,
        "lat": 37.4670,
        "lng": 126.9122,
        "radius_km": 0.5,
        "summary": "관악구 신림7구역 재개발정비사업(난향동·시행자 확정 단계).",
    },
    {
        "id": "incheon_ganseok_redev",
        "name": "인천 간석동 재개발·지구단위구역",
        "region": "인천",
        "district": "남동구",
        "dong": "간석동",
        "project_type": "재개발",
        "stage": "구역지정",
        "stage_step": 3,
        "lat": 37.4642,
        "lng": 126.7082,
        "radius_km": 1.0,
        "summary": "인천 남동구 간석동·인천시청역 GTX-B 환승권 인접 노후주거지 정비사업.",
    },
]

_DEFAULT_SEOUL_LAT = 37.5665
_DEFAULT_SEOUL_LNG = 126.9780


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    d_lat = math.radians(lat2 - lat1)
    d_lng = math.radians(lng2 - lng1)
    a = (
        math.sin(d_lat / 2.0) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(d_lng / 2.0) ** 2
    )
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


_MAX_ZONE_MATCH_KM = 0.65


def match_redev_zone(
    address: str,
    lat: float = 0.0,
    lng: float = 0.0,
) -> dict[str, Any] | None:
    """Strictly match a property to a known Korean redevelopment/MoaTown zone.

    Requires BOTH:
    1. Exact dong/admin-dong + region/district match, AND
    2. Coordinate `(lat, lng)` within `0.65 km` (Haversine) of the zone center.
    Prevents unrelated properties in a large dong (e.g. 화곡동) from being lumped into one zone.
    """
    addr = (address or "").strip()
    if not addr:
        return None

    try:
        lat_val = float(lat or 0.0)
        lng_val = float(lng or 0.0)
    except (TypeError, ValueError):
        return None
    if lat_val == 0.0 or lng_val == 0.0:
        return None

    best_zone: dict[str, Any] | None = None
    best_dist = float("inf")

    for zone in REDEV_ZONES:
        dong = zone["dong"]
        dong_stem = dong[:-1] if dong.endswith("동") else dong
        district_tokens = zone["district"].split()
        region = zone["region"]

        # Must match the exact dong (or admin dong like 화곡1동~화곡8동, 신월1동~신월7동, 성수동1가)
        has_dong = dong in addr
        if not has_dong and dong.endswith("동") and len(dong_stem) >= 2:
            if any(f"{dong_stem}{n}동" in addr for n in range(1, 10)) or f"{dong}1가" in addr or f"{dong}2가" in addr:
                has_dong = True
        if not has_dong:
            continue

        # Must ALSO match region AND at least one district token (prevents cross-city/island false matches)
        region_ok = region in addr
        district_ok = any(tok in addr for tok in district_tokens)
        if not (region_ok and district_ok):
            continue

        dist_km = _haversine_km(lat_val, lng_val, float(zone["lat"]), float(zone["lng"]))
        if dist_km <= _MAX_ZONE_MATCH_KM and dist_km < best_dist:
            best_dist = dist_km
            best_zone = zone

    return dict(best_zone) if best_zone is not None else None
