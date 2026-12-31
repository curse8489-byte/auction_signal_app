"""SQLite persistence layer, cross-filtering search, calendar summary, favorites, and realistic Korean seed data."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import DB_PATH, ensure_directories
from .pnu_resolver import build_portal_links, normalize_pnu, resolve_pnu
from .registry_analyzer import analyze_registry_text
from .redev_zones import REDEV_ZONES, match_redev_zone
from .signal_engine import analyze_property_text

_JSON_FIELDS = ("special_rights", "signal_reasons", "precedents", "checklist", "attribute_tags", "photos", "documents")

VALID_DOC_TYPES: tuple[str, ...] = (
    "매각물건명세서",
    "재산명세서",
    "감정평가서",
    "현황조사서",
    "공매공고문",
    "공고문&첨부파일",
    "등기부등본",
    "건축물대장",
    "기타문서",
)

_NEW_COLUMNS: list[tuple[str, str]] = [
    ("court_name", "TEXT NOT NULL DEFAULT ''"),
    ("sale_date", "TEXT NOT NULL DEFAULT ''"),
    ("land_area_m2", "REAL NOT NULL DEFAULT 0"),
    ("building_area_m2", "REAL NOT NULL DEFAULT 0"),
    ("status", "TEXT NOT NULL DEFAULT '진행중'"),
    ("farmland_cert_required", "INTEGER NOT NULL DEFAULT -1"),
    ("has_road_access", "INTEGER NOT NULL DEFAULT 1"),
    ("is_share", "INTEGER NOT NULL DEFAULT 0"),
    ("is_favorite", "INTEGER NOT NULL DEFAULT 0"),
    ("view_count", "INTEGER NOT NULL DEFAULT 150"),
    ("attribute_tags", "TEXT NOT NULL DEFAULT '[]'"),
    ("lat", "REAL NOT NULL DEFAULT 37.5665"),
    ("lng", "REAL NOT NULL DEFAULT 126.9780"),
    ("appraisal_date", "TEXT NOT NULL DEFAULT ''"),
    ("deposit_rate", "INTEGER NOT NULL DEFAULT 10"),
    ("occupancy_note", "TEXT NOT NULL DEFAULT '매수인 책임 (인도명령/명도 협의)'"),
    ("photos", "TEXT NOT NULL DEFAULT '[]'"),
    ("documents", "TEXT NOT NULL DEFAULT '[]'"),
    ("pnu", "TEXT NOT NULL DEFAULT ''"),
    ("redev_zone_id", "TEXT NOT NULL DEFAULT ''"),
    ("redev_zone_name", "TEXT NOT NULL DEFAULT ''"),
    ("redev_project_type", "TEXT NOT NULL DEFAULT ''"),
    ("redev_stage", "TEXT NOT NULL DEFAULT ''"),
    ("registry_analysis", "TEXT NOT NULL DEFAULT '{}'"),
    ("road_status", "TEXT NOT NULL DEFAULT '정보 미기재'"),
    ("road_side_raw", "TEXT NOT NULL DEFAULT ''"),
    ("asset_category", "TEXT NOT NULL DEFAULT '부동산'"),
    ("notice_url", "TEXT NOT NULL DEFAULT ''"),
    ("merged_sources", "TEXT NOT NULL DEFAULT ''"),
    ("court_meta_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("coord_verified", "INTEGER NOT NULL DEFAULT 1"),
    ("court_docs_synced_at", "TEXT NOT NULL DEFAULT ''"),
    ("prpos_area", "TEXT NOT NULL DEFAULT ''"),
    ("land_use_zones", "TEXT NOT NULL DEFAULT ''"),
    ("land_use_checked", "INTEGER NOT NULL DEFAULT 0"),
    ("share_checked", "INTEGER NOT NULL DEFAULT 0"),
    ("share_evidence", "TEXT NOT NULL DEFAULT ''"),
    ("topo_height", "TEXT NOT NULL DEFAULT ''"),
    ("topo_shape", "TEXT NOT NULL DEFAULT ''"),
    ("land_use_sittn", "TEXT NOT NULL DEFAULT ''"),
    ("slope_deg", "REAL"),
    ("elevation_m", "REAL"),
    ("terrain_checked", "INTEGER NOT NULL DEFAULT 0"),
    ("last_seen_at", "TEXT NOT NULL DEFAULT ''"),
    ("bid_close_at", "TEXT NOT NULL DEFAULT ''"),
    ("live_verified_at", "TEXT NOT NULL DEFAULT ''"),
    ("winning_bid_price", "INTEGER NOT NULL DEFAULT 0"),
    ("winning_bid_rate", "REAL NOT NULL DEFAULT 0"),
    ("bidder_count", "INTEGER NOT NULL DEFAULT 0"),
    ("closed_date", "TEXT NOT NULL DEFAULT ''"),
    ("closed_reason", "TEXT NOT NULL DEFAULT ''"),
]

_DEFAULT_LAT = 37.5665
_DEFAULT_LNG = 126.9780
_DEFAULT_OCCUPANCY_NOTE = "매수인 책임 (인도명령/명도 협의)"

_NON_REAL_ESTATE_TYPES: set[str] = {
    "자동차", "자동차,중기", "중기", "선박", "항공기", "건설기계",
    "비부동산(채권·동산)", "유체동산", "동산", "회원권", "골프회원권", "콘도회원권",
    "주식", "채권", "출자증권", "유가증권", "광업권", "어업권", "양식업권",
    "지식재산권", "특허권", "차량",
}

_REAL_ESTATE_ONLY_SQL: str = (
    "(asset_category IS NULL OR asset_category = '' OR asset_category = '부동산') "
    "AND property_type NOT IN ('자동차', '자동차,중기', '중기', '선박', '항공기', '건설기계', "
    "'비부동산(채권·동산)', '유체동산', '동산', '회원권', '골프회원권', '콘도회원권', "
    "'주식', '채권', '출자증권', '유가증권', '광업권', '어업권', '양식업권', '지식재산권', '특허권', '차량') "
    "AND address NOT LIKE '사용본거지%' "
    "AND address NOT LIKE '선적항%' "
    "AND address NOT LIKE '정계장%'"
)

_ACTIVE_STATUS_SQL_TMPL: str = (
    "(status NOT LIKE '%낙찰%' AND status NOT LIKE '%종결%' AND status NOT LIKE '%취하%' "
    "AND status NOT LIKE '%마감%' AND status NOT LIKE '%목록제외%' AND status NOT LIKE '%기일경과%' "
    "AND status NOT LIKE '%취소%' AND status NOT LIKE '%정지%' AND status NOT LIKE '%종료%' "
    "AND status NOT LIKE '%개찰%' AND status NOT LIKE '%매각%' "
    "AND (sale_date = '' OR sale_date IS NULL OR sale_date >= ?) "
    "AND (bid_close_at = '' OR bid_close_at IS NULL OR SUBSTR(bid_close_at, 1, 16) >= ?))"
)


def _active_status_sql() -> tuple[str, list[str]]:
    today_iso = datetime.now().strftime("%Y-%m-%d")
    now_ymdh = datetime.now().strftime("%Y-%m-%d %H:%M")
    return _ACTIVE_STATUS_SQL_TMPL, [today_iso, now_ymdh]


def _closed_status_sql() -> tuple[str, list[str]]:
    today_iso = datetime.now().strftime("%Y-%m-%d")
    now_ymdh = datetime.now().strftime("%Y-%m-%d %H:%M")
    return f"(NOT {_ACTIVE_STATUS_SQL_TMPL})", [today_iso, now_ymdh]


def is_non_real_estate(
    property_type: str = "",
    address: str = "",
    title: str = "",
    asset_category: str = "",
) -> bool:
    """Strictly detect movables (cars, heavy machinery, ships, receivables, rights) without false-filtering real buildings."""
    ac = str(asset_category or "").strip()
    if ac and ac != "부동산":
        return True
    pt = str(property_type or "").strip()
    # Guard real buildings such as '자동차관련시설' (parking/dealership/repair buildings)
    is_real_building_type = any(b in pt for b in ("관련시설", "매매장", "주차장", "정비공장", "주유소", "세차장"))
    if not is_real_building_type and (
        pt in _NON_REAL_ESTATE_TYPES
        or any(
            k in pt
            for k in (
                "자동차", "중기", "선박", "항공기", "건설기계", "채권", "유체동산",
                "회원권", "출자증권", "유가증권", "광업권", "어업권", "양식업권", "지식재산권", "특허권",
            )
        )
    ):
        return True
    addr = str(address or "").strip()
    if addr.startswith(("사용본거지", "선적항", "정계장")):
        return True
    ttl = str(title or "").strip()
    if ttl.startswith(("사용본거지", "선적항", "정계장")) or re.search(
        r"자산\([^)]*채권\)|(?:동력선|어선|화물선|예인선)\s+[가-힣0-9]+호", ttl
    ):
        return True
    return False

# Region-scoped districts first to prevent name collisions (e.g., 강서구/서구/중구/광주)
_SCOPED_DISTRICT_COORDS: list[tuple[str, str, tuple[float, float]]] = [
    ("부산", "강서", (35.2122, 128.9806)),
    ("부산", "남구", (35.1366, 129.0843)),
    ("부산", "북구", (35.1972, 128.9903)),
    ("부산", "서구", (35.0979, 129.0242)),
    ("부산", "중구", (35.1066, 129.0323)),
    ("인천", "서구", (37.5454, 126.6760)),
    ("인천", "중구", (37.4738, 126.6217)),
    ("인천", "동구", (37.4738, 126.6432)),
    ("경기", "광주", (37.4292, 127.2551)),
    ("서울", "중구", (37.5641, 126.9979)),
]

_DISTRICT_COORDS: list[tuple[str, tuple[float, float]]] = [
    # 서울
    ("강남", (37.5172, 127.0473)),
    ("송파", (37.5145, 127.1059)),
    ("서초", (37.4837, 127.0324)),
    ("성동", (37.5634, 127.0369)),
    ("성수", (37.5446, 127.0436)),
    ("마포", (37.5663, 126.9019)),
    ("강서", (37.5509, 126.8495)),
    ("구로", (37.4954, 126.8874)),
    ("영등포", (37.5264, 126.8962)),
    ("용산", (37.5326, 126.9905)),
    ("노원", (37.6542, 127.0568)),
    ("강북", (37.6396, 127.0257)),
    ("은평", (37.6027, 126.9291)),
    ("종로", (37.5730, 126.9794)),
    ("관악", (37.4784, 126.9516)),
    ("동작", (37.5124, 126.9393)),
    ("강동", (37.5301, 127.1238)),
    ("광진", (37.5385, 127.0823)),
    ("동대문", (37.5744, 127.0396)),
    ("중랑", (37.6063, 127.0926)),
    ("성북", (37.5894, 127.0167)),
    ("도봉", (37.6688, 127.0471)),
    ("서대문", (37.5791, 126.9368)),
    ("양천", (37.5169, 126.8664)),
    ("금천", (37.4569, 126.8955)),
    # 경기
    ("성남", (37.4200, 127.1265)),
    ("분당", (37.3827, 127.1189)),
    ("수원", (37.2636, 127.0286)),
    ("화성", (37.1995, 126.8313)),
    ("양평", (37.4917, 127.4876)),
    ("용인", (37.2411, 127.1776)),
    ("고양", (37.6584, 126.8320)),
    ("일산", (37.6752, 126.7749)),
    ("부천", (37.5034, 126.7660)),
    ("의정부", (37.7381, 127.0337)),
    ("평택", (36.9921, 127.1129)),
    ("안산", (37.3219, 126.8309)),
    ("안양", (37.3943, 126.9568)),
    ("남양주", (37.6360, 127.2165)),
    ("파주", (37.7599, 126.7802)),
    ("김포", (37.6152, 126.7156)),
    ("시흥", (37.3800, 126.8029)),
    ("광명", (37.4786, 126.8644)),
    ("하남", (37.5393, 127.2148)),
    ("구리", (37.5943, 127.1296)),
    ("이천", (37.2720, 127.4350)),
    ("오산", (37.1498, 127.0772)),
    ("군포", (37.3617, 126.9352)),
    ("의왕", (37.3449, 126.9683)),
    ("양주", (37.7853, 127.0458)),
    ("포천", (37.8949, 127.2003)),
    # 인천
    ("연수", (37.4102, 126.6783)),
    ("송도", (37.3914, 126.6396)),
    ("부평", (37.5074, 126.7218)),
    ("남동", (37.4473, 126.7315)),
    ("미추홀", (37.4636, 126.6503)),
    ("계양", (37.5374, 126.7377)),
    ("강화", (37.7465, 126.4880)),
    # 부산
    ("해운대", (35.1631, 129.1636)),
    ("수영", (35.1456, 129.1131)),
    ("부산진", (35.1628, 129.0531)),
    ("사하", (35.1045, 128.9748)),
    ("동래", (35.2049, 129.0837)),
    ("금정", (35.2429, 129.0921)),
    ("연제", (35.1762, 129.0798)),
    ("기장", (35.2446, 129.2223)),
    # 충남
    ("천안", (36.8151, 127.1139)),
    ("당진", (36.8936, 126.6290)),
    ("아산", (36.7898, 127.0018)),
    ("서산", (36.7845, 126.4503)),
    ("공주", (36.4465, 127.1190)),
    ("논산", (36.1872, 127.0987)),
    ("보령", (36.3335, 126.6129)),
    # 강원
    ("춘천", (37.8813, 127.7298)),
    ("원주", (37.3422, 127.9202)),
    ("강릉", (37.7519, 128.8761)),
    ("속초", (38.2070, 128.5918)),
    ("동해", (37.5247, 129.1143)),
    # 제주
    ("서귀포", (33.2541, 126.5601)),
    ("애월", (33.4628, 126.3289)),
    ("제주시", (33.4996, 126.5312)),
    # 기타 주요 시
    ("청주", (36.6424, 127.4890)),
    ("전주", (35.8242, 127.1480)),
    ("여수", (34.7604, 127.6622)),
    ("순천", (34.9507, 127.4872)),
    ("목포", (34.8118, 126.3922)),
    ("포항", (36.0190, 129.3435)),
    ("구미", (36.1195, 128.3446)),
    ("경주", (35.8562, 129.2247)),
    ("창원", (35.2280, 128.6811)),
    ("김해", (35.2285, 128.8894)),
    ("진주", (35.1800, 128.1076)),
]

_REGION_FALLBACK_COORDS: list[tuple[str, tuple[float, float]]] = [
    ("서울", (37.5665, 126.9780)),
    ("경기", (37.2752, 127.0095)),
    ("인천", (37.4563, 126.7052)),
    ("부산", (35.1796, 129.0756)),
    ("대전", (36.3504, 127.3845)),
    ("대구", (35.8714, 128.6014)),
    ("광주", (35.1595, 126.8526)),
    ("울산", (35.5384, 129.3114)),
    ("세종", (36.4801, 127.2890)),
    ("충남", (36.6588, 126.6728)),
    ("충청남도", (36.6588, 126.6728)),
    ("충북", (36.6357, 127.4917)),
    ("충청북도", (36.6357, 127.4917)),
    ("강원", (37.8228, 128.1555)),
    ("전북", (35.8204, 127.1088)),
    ("전라북도", (35.8204, 127.1088)),
    ("전남", (34.8161, 126.4629)),
    ("전라남도", (34.8161, 126.4629)),
    ("경북", (36.5760, 128.5056)),
    ("경상북도", (36.5760, 128.5056)),
    ("경남", (35.2383, 128.6924)),
    ("경상남도", (35.2383, 128.6924)),
    ("제주", (33.4996, 126.5312)),
]


def _infer_coords(region: str, address: str, case_number: str = "") -> tuple[float, float]:
    """Infer accurate Korean lat/lng from region and address with small deterministic jitter."""
    combined = f"{region or ''} {address or ''}".strip()
    base: tuple[float, float] | None = None

    # First identify province fallback so a district name collision (e.g. 전북 진안군 성수면 vs 서울 성수동)
    # can NEVER place a property in the wrong province!
    province_coords: tuple[float, float] | None = None
    for reg_key, coords in _REGION_FALLBACK_COORDS:
        if reg_key in combined:
            province_coords = coords
            break

    for reg_key, dist_key, coords in _SCOPED_DISTRICT_COORDS:
        if reg_key in combined and dist_key in combined:
            base = coords
            break

    if base is None:
        for dist_key, coords in _DISTRICT_COORDS:
            if dist_key in combined:
                if province_coords is not None:
                    # Reject district match if > 0.9 deg away from the property's actual province
                    if abs(coords[0] - province_coords[0]) > 0.9 or abs(coords[1] - province_coords[1]) > 0.9:
                        continue
                base = coords
                break

    if base is None and province_coords is not None:
        base = province_coords

    if base is None:
        base = (_DEFAULT_LAT, _DEFAULT_LNG)

    jitter_key = (case_number or address or region or "").strip()
    if not jitter_key:
        return (round(base[0], 6), round(base[1], 6))

    digest = hashlib.md5(jitter_key.encode("utf-8")).digest()
    # Deterministic offset within ±0.006 deg (~500-600m) so same-district pins do not overlap
    lat_unit = (int.from_bytes(digest[0:2], "big") / 65535.0) * 2.0 - 1.0
    lng_unit = (int.from_bytes(digest[2:4], "big") / 65535.0) * 2.0 - 1.0
    lat = round(base[0] + lat_unit * 0.006, 6)
    lng = round(base[1] + lng_unit * 0.006, 6)
    return (lat, lng)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _resolve_db_path(db_path: str | Path | None) -> str:
    if db_path is None:
        ensure_directories()
        return str(DB_PATH)
    s = str(db_path)
    if s != ":memory:":
        Path(s).parent.mkdir(parents=True, exist_ok=True)
    return s


def _connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(_resolve_db_path(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=30000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def _serialize_json(value: Any) -> str:
    if isinstance(value, str):
        try:
            json.loads(value)
            return value
        except json.JSONDecodeError:
            return json.dumps([value], ensure_ascii=False)
    return json.dumps(value if value is not None else [], ensure_ascii=False)


_LEAN_SELECT_COLS: str = (
    "id, case_number, source, title, region, address, property_type, "
    "appraisal_price, min_price, fail_count, special_rights, signal_grade, signal_score, "
    "signal_summary, court_name, sale_date, land_area_m2, building_area_m2, status, "
    "farmland_cert_required, has_road_access, is_share, is_favorite, view_count, "
    "attribute_tags, lat, lng, deposit_rate, photos, pnu, redev_zone_id, redev_zone_name, "
    "redev_project_type, redev_stage, road_status, road_side_raw, asset_category, "
    "merged_sources, coord_verified, last_seen_at, bid_close_at, live_verified_at, "
    "winning_bid_price, winning_bid_rate, bidder_count, closed_date, closed_reason, "
    "prpos_area, land_use_zones, land_use_checked, share_checked, share_evidence, "
    "topo_height, topo_shape, land_use_sittn, slope_deg, elevation_m, terrain_checked, updated_at"
)


def _deserialize_lean_row(row: sqlite3.Row | None, include_portal_links: bool = False) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    for field in ("special_rights", "attribute_tags", "photos"):
        raw = data.get(field)
        if isinstance(raw, str):
            try:
                data[field] = json.loads(raw)
            except json.JSONDecodeError:
                data[field] = []
        elif raw is None:
            data[field] = []
    if include_portal_links:
        data["portal_links"] = build_portal_links(
            address=str(data.get("address") or ""),
            lat=float(data.get("lat") or 0.0),
            lng=float(data.get("lng") or 0.0),
            case_number=str(data.get("case_number") or ""),
            pnu=str(data.get("pnu") or ""),
            prop_id=data.get("id"),
            source=str(data.get("source") or ""),
        )
        if data["portal_links"].get("pnu"):
            data["pnu"] = data["portal_links"]["pnu"]
    return data


def _deserialize_row(row: sqlite3.Row | None, include_registry: bool = True) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    for field in _JSON_FIELDS:
        raw = data.get(field)
        if isinstance(raw, str):
            try:
                data[field] = json.loads(raw)
            except json.JSONDecodeError:
                data[field] = []
        elif raw is None:
            data[field] = []
    data["portal_links"] = build_portal_links(
        address=str(data.get("address") or ""),
        lat=float(data.get("lat") or 0.0),
        lng=float(data.get("lng") or 0.0),
        case_number=str(data.get("case_number") or ""),
        pnu=str(data.get("pnu") or ""),
        prop_id=data.get("id"),
        source=str(data.get("source") or ""),
    )
    if data["portal_links"].get("pnu"):
        data["pnu"] = data["portal_links"]["pnu"]
    if include_registry:
        reg_raw = data.get("registry_analysis")
        reg_obj: dict[str, Any] = {}
        if isinstance(reg_raw, str) and reg_raw.strip():
            try:
                parsed_reg = json.loads(reg_raw)
                if isinstance(parsed_reg, dict) and parsed_reg.get("entries"):
                    reg_obj = parsed_reg
            except json.JSONDecodeError:
                reg_obj = {}
        elif isinstance(reg_raw, dict) and reg_raw.get("entries"):
            reg_obj = reg_raw
        if not reg_obj:
            reg_obj = analyze_registry_text(str(data.get("raw_text") or ""), data)
        data["registry_analysis"] = reg_obj
    else:
        data.pop("registry_analysis", None)
    return data


def save_registry_analysis(
    prop_id: int,
    analysis: dict[str, Any],
    db_path: Path | str | None = None,
) -> dict[str, Any] | None:
    target = Path(db_path) if db_path is not None else DB_PATH
    with _connect(target) as conn:
        conn.execute(
            "UPDATE properties SET registry_analysis = ?, updated_at = ? WHERE id = ?",
            (json.dumps(analysis, ensure_ascii=False), _now_iso(), prop_id),
        )
        conn.commit()
    return get_property(prop_id, db_path=target)


_row_to_dict = _deserialize_row


SEED_VERSION = "v5_redev_pnu"

_SEED_CASES: list[dict[str, Any]] = [
    {
        "case_number": "2024타경51842",
        "source": "대법원경매",
        "title": "인천 남동구 구월동 근린상가 1층 (유치권 허점 포착)",
        "region": "인천",
        "address": "인천광역시 남동구 구월동 1142-8 102호",
        "property_type": "근린상가",
        "appraisal_price": 320_000_000,
        "min_price": 156_800_000,
        "fail_count": 2,
        "court_name": "인천지법",
        "sale_date": "2026-12-23",
        "land_area_m2": 32.4,
        "building_area_m2": 58.6,
        "status": "진행중",
        "farmland_cert_required": -1,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 534,
        "attribute_tags": ["유치권허점", "유찰2회", "1층상가"],
        "lat": 37.4508,
        "lng": 126.7052,
        "appraisal_date": "2024-06-18",
        "deposit_rate": 10,
        "occupancy_note": "현재 공실·폐문부재 (유치권자 현수막만 부착, 인도명령 대상)",
        "source_file": "seed_2024타경51842.txt",
        "raw_text": (
            "사건번호 2024타경51842. 인천 남동구 구월동 근린상가 1층. "
            "주식회사 OO인테리어로부터 공사대금 8,500만원 유치권 신고 있음. "
            "그러나 현황조사서상 경매개시결정 기입등기 이후 점유를 개시하여 현수막만 부착한 상태이며 "
            "방문 당시 폐문부재 및 공실 상태로 전기 계량기 정지, 점유 흔적 없음. "
            "도급계약서 및 세금계산서 등 소명자료 미제출."
        ),
    },
    {
        "case_number": "2024타경109215",
        "source": "대법원경매",
        "title": "경기 부천시 원미구 중동 오피스텔 (보증금 유치권 신고)",
        "region": "경기",
        "address": "경기도 부천시 원미구 중동 1154-2 805호",
        "property_type": "오피스텔",
        "appraisal_price": 240_000_000,
        "min_price": 117_600_000,
        "fail_count": 2,
        "court_name": "인천지법",
        "sale_date": "2026-12-24",
        "land_area_m2": 18.2,
        "building_area_m2": 44.5,
        "status": "진행중",
        "farmland_cert_required": -1,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 388,
        "attribute_tags": ["유치권허점", "역세권", "유찰2회"],
        "lat": 37.5045,
        "lng": 126.7642,
        "appraisal_date": "2024-08-12",
        "deposit_rate": 10,
        "occupancy_note": "공실 확인 (전 임차인 퇴거 완료, 보증금 유치권 견련성 부정)",
        "source_file": "seed_2024타경109215.txt",
        "raw_text": (
            "사건번호 2024타경109215. 부천 중동 오피스텔. "
            "전 임차인 김OO이 미반환 임대차보증금 및 관리비 정산금 4,200만원을 피담보채권으로 유치권 신고. "
            "공사대금과 무관한 보증금 반환채권으로 견련관계 부정 사안이며, 현재 비어 있음."
        ),
    },
    {
        "case_number": "2024타경33419",
        "source": "대법원경매",
        "title": "서울 강북구 미아동 다세대주택 (유치권 성립여부 불명)",
        "region": "서울",
        "address": "서울특별시 강북구 미아동 318-14 301호",
        "property_type": "다세대주택",
        "appraisal_price": 380_000_000,
        "min_price": 243_200_000,
        "fail_count": 2,
        "court_name": "서울중앙지법",
        "sale_date": "2026-12-28",
        "land_area_m2": 29.8,
        "building_area_m2": 54.2,
        "status": "진행중",
        "farmland_cert_required": -1,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 276,
        "attribute_tags": ["유치권검토", "신축빌라", "유찰2회"],
        "lat": 37.6258,
        "lng": 127.0268,
        "appraisal_date": "2024-05-22",
        "deposit_rate": 10,
        "occupancy_note": "시공사 유치권 신고 상태 — 현장 점유 여부 및 명도 협의 필요",
        "source_file": "seed_2024타경33419.txt",
        "raw_text": (
            "사건번호 2024타경33419. 서울 강북구 미아동 신축 다세대주택. "
            "시공사로부터 공사대금 1억 5,000만원 과다 유치권 신고가 접수되었으나 성립 여부 불명. "
            "감정가 대비 과다 신고 정황이 있어 법원 기록 열람 및 현장 임장 조사 필요. 유찰 2회로 최저가율 64%."
        ),
    },
    {
        "case_number": "2023타경88210",
        "source": "대법원경매",
        "title": "부산 해운대구 좌동 근린생활시설 (적법 유치권 고위험)",
        "region": "부산",
        "address": "부산광역시 해운대구 좌동 1479-3 2층",
        "property_type": "근린상가",
        "appraisal_price": 580_000_000,
        "min_price": 371_200_000,
        "fail_count": 2,
        "court_name": "부산지법",
        "sale_date": "2026-12-29",
        "land_area_m2": 45.0,
        "building_area_m2": 112.4,
        "status": "진행중",
        "farmland_cert_required": -1,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 310,
        "attribute_tags": ["유치권고위험", "해운대", "유찰2회"],
        "lat": 35.1704,
        "lng": 129.1772,
        "appraisal_date": "2023-11-15",
        "deposit_rate": 10,
        "occupancy_note": "유치권자 경비원 상주 점유 중 (적법 유치권 인수·명도 고위험)",
        "source_file": "seed_2023타경88210.txt",
        "raw_text": (
            "사건번호 2023타경88210. 부산 해운대구 좌동 상가. "
            "유치권자 OO건설이 경매개시 전부터 경비원 상주하며 적법 점유 확인됨. "
            "공사계약서 및 세금계산서 완비, 공사대금 2억 1,000만원 확정판결까지 존재하여 근거 명확."
        ),
    },
    {
        "case_number": "2024타경60477",
        "source": "대법원경매",
        "title": "경기 용인시 처인구 모현읍 대지 (법정지상권 성립여지)",
        "region": "경기",
        "address": "경기도 용인시 처인구 모현읍 왕산리 412-5",
        "property_type": "토지",
        "appraisal_price": 460_000_000,
        "min_price": 225_400_000,
        "fail_count": 2,
        "court_name": "수원지법",
        "sale_date": "2026-12-23",
        "land_area_m2": 512.0,
        "building_area_m2": 0.0,
        "status": "진행중",
        "farmland_cert_required": -1,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 295,
        "attribute_tags": ["법정지상권", "접도양호", "유찰2회"],
        "lat": 37.3348,
        "lng": 127.2512,
        "appraisal_date": "2024-07-04",
        "deposit_rate": 10,
        "occupancy_note": "지상 매각제외 건물 존재 — 지료 청구 및 건물주 매수 협의 필요",
        "source_file": "seed_2024타경60477.txt",
        "raw_text": (
            "사건번호 2024타경60477. 용인 처인구 대지 토지만 매각 사건. "
            "지상 매각제외 건물 존재하여 법정지상권 성립 여부 불명. "
            "토지 매수 후 적정 지료 청구 및 건물주 매수 협의 여지 높으며 유찰 2회로 최저가율 49%."
        ),
    },
    {
        "case_number": "온비드-2024-09124-001",
        "source": "온비드공매",
        "title": "충남 천안시 서북구 성정동 다가구 공유지분 1/2",
        "region": "충남",
        "address": "충청남도 천안시 서북구 성정동 722-9",
        "property_type": "다가구주택",
        "appraisal_price": 260_000_000,
        "min_price": 130_000_000,
        "fail_count": 4,
        "court_name": "온비드",
        "sale_date": "2026-12-24",
        "land_area_m2": 215.0,
        "building_area_m2": 340.0,
        "status": "진행중",
        "farmland_cert_required": -1,
        "has_road_access": 1,
        "is_share": 1,
        "is_favorite": 0,
        "view_count": 268,
        "attribute_tags": ["공유지분", "유찰4회", "공매"],
        "lat": 36.8206,
        "lng": 127.1368,
        "appraisal_date": "2024-04-29",
        "deposit_rate": 10,
        "occupancy_note": "타 공유자 단독 점유 중 (부당이득반환·공유물 분할청구 협의)",
        "source_file": "seed_onbid_09124.txt",
        "raw_text": (
            "공매번호 온비드-2024-09124-001. 천안 서북구 다가구주택 공유지분 1/2 지분매각. "
            "타 공유자 단독 점유 중이나 협의 여지 및 부당이득반환·공유물 분할청구 전략 유효. "
            "4회 유찰로 감정가 대비 최저가율 50% 도달."
        ),
    },
    {
        "case_number": "온비드-2024-11205-002",
        "source": "온비드공매",
        "title": "서울 은평구 응암동 빌라 (선순위임차인 가장 의심)",
        "region": "서울",
        "address": "서울특별시 은평구 응암동 594-11 202호",
        "property_type": "다세대주택",
        "appraisal_price": 340_000_000,
        "min_price": 204_000_000,
        "fail_count": 3,
        "court_name": "온비드",
        "sale_date": "2026-12-28",
        "land_area_m2": 26.5,
        "building_area_m2": 49.8,
        "status": "진행중",
        "farmland_cert_required": -1,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 442,
        "attribute_tags": ["가장임차인의심", "유찰3회", "공매"],
        "lat": 37.5936,
        "lng": 126.9182,
        "appraisal_date": "2024-06-05",
        "deposit_rate": 10,
        "occupancy_note": "선순위임차인 등재 (무상거주확인서 이력 — 공매 명도소송 대비)",
        "source_file": "seed_onbid_11205.txt",
        "raw_text": (
            "공매번호 온비드-2024-11205-002. 서울 은평구 응암동 빌라. "
            "말소기준권리 이전 전입한 선순위임차인 등재되어 있으나, 금융기관 무상거주확인서 제출 이력과 "
            "소유자 특수관계인 가장임차인 정황이 포착됨. 계약서 없음 및 소명자료 미제출."
        ),
    },
    {
        "case_number": "온비드-2024-13088-003",
        "source": "온비드공매",
        "title": "부산 사하구 하단동 아파트 (대항력 선순위임차인 고위험)",
        "region": "부산",
        "address": "부산광역시 사하구 하단동 528-4 104동 902호",
        "property_type": "아파트",
        "appraisal_price": 410_000_000,
        "min_price": 287_000_000,
        "fail_count": 2,
        "court_name": "온비드",
        "sale_date": "2026-12-29",
        "land_area_m2": 38.4,
        "building_area_m2": 84.7,
        "status": "진행중",
        "farmland_cert_required": -1,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 221,
        "attribute_tags": ["선순위임차인고위험", "유찰2회", "공매"],
        "lat": 35.1062,
        "lng": 128.9675,
        "appraisal_date": "2024-07-19",
        "deposit_rate": 10,
        "occupancy_note": "대항력 선순위임차인 거주 중 (보증금 2.5억 전액 인수 확정)",
        "source_file": "seed_onbid_13088.txt",
        "raw_text": (
            "공매번호 온비드-2024-13088-003. 부산 사하구 하단동 아파트. "
            "대항력 있는 선순위임차인(보증금 2억 5,000만원)이 배당요구 미실시 상태로 보증금 전액 인수 확정. "
            "고액 보증금 인수로 매수인 부담 과중."
        ),
    },
    {
        "case_number": "2024타경71503",
        "source": "대법원경매",
        "title": "서울 마포구 성산동 근린주택 (선순위 담보가등기 말소·재매각)",
        "region": "서울",
        "address": "서울특별시 마포구 성산동 241-17",
        "property_type": "근린주택",
        "appraisal_price": 540_000_000,
        "min_price": 276_480_000,
        "fail_count": 3,
        "court_name": "서울중앙지법",
        "sale_date": "2026-12-30",
        "land_area_m2": 132.0,
        "building_area_m2": 218.5,
        "status": "재매각",
        "farmland_cert_required": -1,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 519,
        "attribute_tags": ["재매각", "담보가등기말소", "유찰3회"],
        "lat": 37.5656,
        "lng": 126.9082,
        "appraisal_date": "2024-03-14",
        "deposit_rate": 20,
        "occupancy_note": "전 소유자·점유자 거주 (재매각 보증금 20%, 인도명령·명도 관리)",
        "source_file": "seed_2024타경71503.txt",
        "special_rights": ["선순위가등기", "재매각·명도리스크"],
        "raw_text": (
            "사건번호 2024타경71503. 서울 마포구 성산동 근린주택. "
            "말소기준권리 이전 선순위 가등기(소유권이전청구권가등기)가 등재되어 있으나 "
            "법원 채권신고서상 대여금 1억원 담보목적의 담보가등기로 확인되어 매각으로 말소 대상임. "
            "직전 매수인 잔금미납에 따른 재매각 사건으로 매수신청보증금 20% 적용되며, "
            "전 소유자 및 점유자에 대한 인도명령·명도리스크 관리가 필요함. 유찰 3회로 최저가율 51%."
        ),
    },
    {
        "case_number": "2024타경82914",
        "source": "대법원경매",
        "title": "경기 수원시 팔달구 인계동 다세대주택 (위반건축물·대지권미등기)",
        "region": "경기",
        "address": "경기도 수원시 팔달구 인계동 982-6 401호",
        "property_type": "다세대주택",
        "appraisal_price": 310_000_000,
        "min_price": 151_900_000,
        "fail_count": 2,
        "court_name": "수원지법",
        "sale_date": "2026-12-30",
        "land_area_m2": 24.0,
        "building_area_m2": 52.3,
        "status": "진행중",
        "farmland_cert_required": -1,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 334,
        "attribute_tags": ["위반건축물", "대지권미등기", "유찰2회"],
        "lat": 37.2658,
        "lng": 127.0324,
        "appraisal_date": "2024-08-02",
        "deposit_rate": 10,
        "occupancy_note": "후순위 점유자 거주 (인도명령 대상, 옥탑 원상복구 협의 필요)",
        "source_file": "seed_2024타경82914.txt",
        "special_rights": ["위반건축물", "대지권미등기·별도등기"],
        "raw_text": (
            "사건번호 2024타경82914. 경기 수원시 팔달구 인계동 다세대주택. "
            "건축물대장상 위반건축물(옥탑 불법증축 18㎡) 등재되어 구청 이행강제금 부과 내역 및 원상복구 비용 확인 필요. "
            "등기부상 대지권미등기 상태이나 분양대금 완납 및 대지사용권 존재 정황이 있어 "
            "법원 기록 열람 시 안전마진 확보 가능. 유찰 2회로 최저가율 49%."
        ),
    },
    {
        "case_number": "2024타경44128",
        "source": "대법원경매",
        "title": "강원 춘천시 신북읍 전·임야 (농취증·맹지 및 분묘기지권·제시외)",
        "region": "강원",
        "address": "강원특별자치도 춘천시 신북읍 율문리 산48-3",
        "property_type": "토지",
        "appraisal_price": 165_000_000,
        "min_price": 80_850_000,
        "fail_count": 2,
        "court_name": "춘천지법",
        "sale_date": "2027-01-05",
        "land_area_m2": 1480.0,
        "building_area_m2": 0.0,
        "status": "진행중",
        "farmland_cert_required": 1,
        "has_road_access": 0,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 198,
        "attribute_tags": ["농취증필요", "맹지", "분묘기지권"],
        "lat": 37.9345,
        "lng": 127.7418,
        "appraisal_date": "2024-05-10",
        "deposit_rate": 10,
        "occupancy_note": "토지·임야 (지상 분묘 2기 및 제시외 창고 존재, 통행권 확인)",
        "source_file": "seed_2024타경44128.txt",
        "special_rights": ["농취증·맹지", "분묘기지권·제시외"],
        "raw_text": (
            "사건번호 2024타경44128. 강원 춘천시 신북읍 농지(전) 및 임야. "
            "매각허가결정 기일까지 농지취득자격증명(농취증) 제출 필수이며 미제출 시 입찰보증금 몰수 위험. "
            "지적도상 도로 접면 없는 맹지이나 현황 농로 이용 중으로 주위토지통행권·토지사용승낙 검토 필요. "
            "지상에 연고자 미상 분묘 2기(분묘기지권 성립 여부 불명) 및 제시외 미등기 창고(매각제외) 존재."
        ),
    },
    {
        "case_number": "2024타경90311",
        "source": "대법원경매",
        "title": "제주 제주시 애월읍 단독주택 (선순위 처분금지가처분 고위험)",
        "region": "제주",
        "address": "제주특별자치도 제주시 애월읍 하귀리 1524-9",
        "property_type": "단독주택",
        "appraisal_price": 450_000_000,
        "min_price": 220_500_000,
        "fail_count": 2,
        "court_name": "제주지법",
        "sale_date": "2027-01-05",
        "land_area_m2": 396.0,
        "building_area_m2": 124.0,
        "status": "진행중",
        "farmland_cert_required": -1,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 374,
        "attribute_tags": ["선순위가처분", "제주단독", "유찰2회"],
        "lat": 33.4812,
        "lng": 126.4105,
        "appraisal_date": "2024-09-03",
        "deposit_rate": 10,
        "occupancy_note": "소유자 및 이해관계인 점유 (선순위 가처분 본안소송 진행 고위험)",
        "source_file": "seed_2024타경90311.txt",
        "special_rights": ["선순위가처분"],
        "raw_text": (
            "사건번호 2024타경90311. 제주 제주시 애월읍 단독주택. "
            "말소기준권리 이전 선순위 처분금지가처분 등기가 경료되어 매각으로 말소되지 않고 매수인 인수 확정. "
            "가처분권자가 원인무효에 의한 소유권이전등기 말소 본안소송을 제기하여 진행 중이며 "
            "가처분권자 승소 시 낙찰자 소유권 상실 고위험."
        ),
    },
    {
        "case_number": "온비드-2024-15402-001",
        "source": "온비드공매",
        "title": "인천 미추홀구 주안동 근린상가 (당해세·공매특수 및 명도소송 리스크)",
        "region": "인천",
        "address": "인천광역시 미추홀구 주안동 142-5 103호",
        "property_type": "근린상가",
        "appraisal_price": 280_000_000,
        "min_price": 140_000_000,
        "fail_count": 5,
        "court_name": "온비드",
        "sale_date": "2026-12-30",
        "land_area_m2": 28.0,
        "building_area_m2": 51.0,
        "status": "진행중",
        "farmland_cert_required": -1,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 287,
        "attribute_tags": ["당해세", "유찰5회", "공매"],
        "lat": 37.4636,
        "lng": 126.6806,
        "appraisal_date": "2024-02-20",
        "deposit_rate": 10,
        "occupancy_note": "공매 물건 (법원 인도명령 불가 — 비협조 시 명도소송 필요)",
        "source_file": "seed_onbid_15402.txt",
        "special_rights": ["당해세·공매특수", "재매각·명도리스크"],
        "raw_text": (
            "공매번호 온비드-2024-15402-001. 인천 미추홀구 주안동 근린상가. "
            "한국자산관리공사(캠코) 압류재산 공매 물건으로 국세·재산세 등 당해세 배분 순위 및 체납처분 압류 일자 확인 필요. "
            "공매 특성상 법원 인도명령 불가하여 점유자 비협조 시 명도소송 진행이 필요한 명도리스크 존재. "
            "5회 유찰로 감정가 대비 최저가율 50% 도달."
        ),
    },
    {
        "case_number": "온비드-2024-16890-002",
        "source": "온비드공매",
        "title": "충남 아산시 배방읍 오피스텔 (토지별도등기 말소정황·당해세 공매)",
        "region": "충남",
        "address": "충청남도 아산시 배방읍 공수리 1621 508호",
        "property_type": "오피스텔",
        "appraisal_price": 190_000_000,
        "min_price": 114_000_000,
        "fail_count": 4,
        "court_name": "온비드",
        "sale_date": "2027-01-05",
        "land_area_m2": 15.6,
        "building_area_m2": 36.2,
        "status": "진행중",
        "farmland_cert_required": -1,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 254,
        "attribute_tags": ["토지별도등기말소", "유찰4회", "공매"],
        "lat": 36.7745,
        "lng": 127.0588,
        "appraisal_date": "2024-06-27",
        "deposit_rate": 10,
        "occupancy_note": "선순위 임차인 없음 (공매 점유자 명도 협의 대상)",
        "source_file": "seed_onbid_16890.txt",
        "special_rights": ["대지권미등기·별도등기", "당해세·공매특수"],
        "raw_text": (
            "공매번호 온비드-2024-16890-002. 충남 아산시 배방읍 오피스텔. "
            "집합건물 등기부상 토지별도등기(선행 근저당)가 기재되어 있으나 채권자 배분요구 및 피담보채무 전액 변제·말소 정황이 확인되어 인수 부담 해소 여지 큼. "
            "국세 체납 압류재산 공매이나 선순위 임차인 없고 당해세 배분 후 추가 인수 부담 없음. 4회 유찰로 최저가율 60%."
        ),
    },
    # --- 4 NEW SEED CASES (v3_calendar_nl) ---
    {
        "case_number": "2026타경4102",
        "source": "대법원경매",
        "title": "경기 양평군 용문면 농지(전) — 도시지역 농취증 불요·접도 양호",
        "region": "경기",
        "address": "경기도 양평군 용문면 다문리 612-4",
        "property_type": "농지",
        "appraisal_price": 160_000_000,
        "min_price": 78_000_000,
        "fail_count": 2,
        "court_name": "수원지법 여주지원",
        "sale_date": "2026-12-23",
        "land_area_m2": 645.0,
        "building_area_m2": 0.0,
        "status": "진행중",
        "farmland_cert_required": 0,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 412,
        "signal_grade": "A",
        "signal_score": 86,
        "attribute_tags": ["농지", "농취증불요", "접도양호", "유찰2회"],
        "lat": 37.4846,
        "lng": 127.5948,
        "appraisal_date": "2026-04-15",
        "deposit_rate": 10,
        "occupancy_note": "나대지·경작지 현황 (인도 부담 경미, 경계측량 권장)",
        "source_file": "seed_2026타경4102.txt",
        "raw_text": (
            "사건번호 2026타경4102. 경기 양평군 용문면 농지(전). "
            "국토계획법상 도시지역 내 제1종일반주거지역에 편입된 농지로 농지취득자격증명(농취증) 불요 확인됨. "
            "폭 6m 아스팔트 포장도로에 접한 접도 양호 토지이며, 지분 물건 아님. "
            "유찰 2회로 감정가 대비 최저가율 48.7%로 가격 메리트 우수."
        ),
    },
    {
        "case_number": "온비드-2026-91204",
        "source": "온비드공매",
        "title": "충남 당진시 신평면 농지(답) — 전용허가 완료·농취증 불요 공매",
        "region": "충남",
        "address": "충청남도 당진시 신평면 거산리 348-11",
        "property_type": "농지",
        "appraisal_price": 125_000_000,
        "min_price": 64_000_000,
        "fail_count": 3,
        "court_name": "온비드",
        "sale_date": "2026-12-24",
        "land_area_m2": 520.0,
        "building_area_m2": 0.0,
        "status": "진행중",
        "farmland_cert_required": 0,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 389,
        "signal_grade": "A",
        "signal_score": 84,
        "attribute_tags": ["농지", "농취증불요", "접도양호", "공매"],
        "lat": 36.8858,
        "lng": 126.7685,
        "appraisal_date": "2026-03-11",
        "deposit_rate": 10,
        "occupancy_note": "현황 대지화·공터 (공매 물건, 점유자 없음 확인 필요)",
        "source_file": "seed_onbid_91204.txt",
        "raw_text": (
            "공매번호 온비드-2026-91204. 충남 당진시 신평면 농지(답). "
            "농지전용허가 완료 및 현황 대지화가 진행된 토지로 농지취득자격증명(농취증) 불필요 확인됨. "
            "현황 2차선 도로 접면으로 접도 양호하며 당해세 배분 후 추가 인수 부담 없음. "
            "3회 유찰로 최저가 6,400만원(감정가 대비 51.2%)."
        ),
    },
    {
        "case_number": "2026타경5219",
        "source": "대법원경매",
        "title": "충남 천안시 동남구 농지(전) — 농취증 필수·맹지 고위험",
        "region": "충남",
        "address": "충청남도 천안시 동남구 목천읍 신계리 219-7",
        "property_type": "농지",
        "appraisal_price": 140_000_000,
        "min_price": 92_000_000,
        "fail_count": 1,
        "court_name": "천안지원",
        "sale_date": "2026-12-23",
        "land_area_m2": 890.0,
        "building_area_m2": 0.0,
        "status": "진행중",
        "farmland_cert_required": 1,
        "has_road_access": 0,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 245,
        "signal_grade": "C",
        "signal_score": 32,
        "special_rights": ["농취증·맹지"],
        "attribute_tags": ["농지", "농취증필요", "맹지"],
        "lat": 36.7834,
        "lng": 127.2248,
        "appraisal_date": "2026-05-28",
        "deposit_rate": 10,
        "occupancy_note": "농지 점유·불법 성토 정황 (농취증 미제출 시 보증금 몰수)",
        "source_file": "seed_2026타경5219.txt",
        "raw_text": (
            "사건번호 2026타경5219. 충남 천안시 동남구 목천읍 농지(전). "
            "매각결정기일까지 농지취득자격증명(농취증) 제출 필수이며 미제출 시 입찰보증금 몰수 특별매각조건 적용. "
            "지적도상 도로에 접하지 않은 전형적인 맹지이며 불법 성토 정황으로 농취증 반려 위험 존재."
        ),
    },
    {
        "case_number": "2026타경6810",
        "source": "대법원경매",
        "title": "서울 성동구 성수동 아파트 (신건·선순위임차인 검토)",
        "region": "서울",
        "address": "서울특별시 성동구 성수동1가 656-12 102동 1403호",
        "property_type": "아파트",
        "appraisal_price": 980_000_000,
        "min_price": 980_000_000,
        "fail_count": 0,
        "court_name": "서울동부지법",
        "sale_date": "2026-12-28",
        "land_area_m2": 42.5,
        "building_area_m2": 84.9,
        "status": "신건",
        "farmland_cert_required": -1,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 628,
        "signal_grade": "B",
        "signal_score": 66,
        "special_rights": ["선순위임차인"],
        "attribute_tags": ["신건", "역세권"],
        "lat": 37.5446,
        "lng": 127.0436,
        "appraisal_date": "2026-08-20",
        "deposit_rate": 10,
        "occupancy_note": "선순위임차인 배당요구 완료 (낙찰가별 미배당 보증금 확인 후 명도)",
        "source_file": "seed_2026타경6810.txt",
        "raw_text": (
            "사건번호 2026타경6810. 서울 성동구 성수동 아파트 신건. "
            "말소기준권리 이전 전입한 선순위임차인이 배당요구 종기 내 배당요구를 완료하였으나 "
            "낙찰가에 따른 일부 미배당 보증금 인수 여부 확인이 필요함. 성수역 도보 5분 역세권."
        ),
    },
    # --- 4 NEW REDEVELOPMENT / MOATOWN SEED CASES (v5_redev_pnu) ---
    {
        "case_number": "2026타경8101",
        "source": "대법원경매",
        "title": "서울 강서구 화곡동 359-14 모아타운 다세대주택 (소액 지분투자 유망)",
        "region": "서울",
        "address": "서울특별시 강서구 화곡동 359-14 201호",
        "property_type": "다세대주택",
        "appraisal_price": 290_000_000,
        "min_price": 185_000_000,
        "fail_count": 2,
        "court_name": "서울남부지법",
        "sale_date": "2026-12-28",
        "land_area_m2": 28.4,
        "building_area_m2": 46.8,
        "status": "진행중",
        "farmland_cert_required": -1,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 512,
        "signal_grade": "A",
        "signal_score": 88,
        "attribute_tags": ["모아타운", "재개발유망", "유찰2회", "소액투자"],
        "lat": 37.5415,
        "lng": 126.8405,
        "appraisal_date": "2026-06-12",
        "deposit_rate": 10,
        "occupancy_note": "후순위 임차인 거주 (대항력 없음, 인도명령 대상)",
        "source_file": "seed_2026타경8101.txt",
        "raw_text": (
            "사건번호 2026타경8101. 서울 강서구 화곡동 359-14 모아타운 구역 내 다세대주택. "
            "말소기준권리 이후 전입한 후순위 임차인으로 매수인 인수 보증금 없음. "
            "화곡동 359 모아타운 관리계획 승인 구역 내 대지지분 28.4㎡ 확보 물건이며 "
            "유찰 2회로 최저가 1억 8,500만원(감정가 대비 63.8%) 안전마진 우수."
        ),
    },
    {
        "case_number": "2026타경8204",
        "source": "대법원경매",
        "title": "서울 관악구 봉천동 635-12 모아타운 빌라 (조합설립추진 구역)",
        "region": "서울",
        "address": "서울특별시 관악구 봉천동 635-12 302호",
        "property_type": "다세대주택",
        "appraisal_price": 310_000_000,
        "min_price": 212_000_000,
        "fail_count": 2,
        "court_name": "서울중앙지법",
        "sale_date": "2026-12-29",
        "land_area_m2": 25.1,
        "building_area_m2": 48.2,
        "status": "진행중",
        "farmland_cert_required": -1,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 438,
        "signal_grade": "B",
        "signal_score": 72,
        "special_rights": ["위반건축물"],
        "attribute_tags": ["모아타운", "빌라", "조합설립추진"],
        "lat": 37.4828,
        "lng": 126.9425,
        "appraisal_date": "2026-07-03",
        "deposit_rate": 10,
        "occupancy_note": "소유자 점유 중 (인도명령 대상, 발코니 확장 현황 확인 필요)",
        "source_file": "seed_2026타경8204.txt",
        "raw_text": (
            "사건번호 2026타경8204. 서울 관악구 봉천동 635-12 모아타운 구역 내 빌라. "
            "건축물대장상 소규모 발코니 위반건축물 등재되어 이행강제금 확인이 필요하나 "
            "봉천동 635-2 모아타운 조합설립추진 단계로 권리산정기준일 이전 신축·지분 인정 여부 검토 가치 높음."
        ),
    },
    {
        "case_number": "2026타경8319",
        "source": "대법원경매",
        "title": "서울 관악구 신림동 1480-5 신림10구역 재개발 단독주택 (신속통합기획)",
        "region": "서울",
        "address": "서울특별시 관악구 신림동 1480-5",
        "property_type": "단독주택",
        "appraisal_price": 530_000_000,
        "min_price": 340_000_000,
        "fail_count": 2,
        "court_name": "서울중앙지법",
        "sale_date": "2026-12-30",
        "land_area_m2": 94.5,
        "building_area_m2": 112.0,
        "status": "진행중",
        "farmland_cert_required": -1,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 594,
        "signal_grade": "A",
        "signal_score": 87,
        "attribute_tags": ["재개발", "신속통합기획", "단독주택", "대지지분우수"],
        "lat": 37.4742,
        "lng": 126.9295,
        "appraisal_date": "2026-05-18",
        "deposit_rate": 10,
        "occupancy_note": "전입 세대 모두 후순위 (대항력 없음, 명도 협의 용이)",
        "source_file": "seed_2026타경8319.txt",
        "raw_text": (
            "사건번호 2026타경8319. 서울 관악구 신림동 1480-5 신림10구역 재개발 단독주택. "
            "대지면적 94.5㎡ 단독주택으로 조합원 입주권 요건 유리하며 선순위 인수 권리 없음. "
            "유찰 2회로 최저가 3억 4,000만원(감정가 대비 64.2%) 형성."
        ),
    },
    {
        "case_number": "2026타경8452",
        "source": "대법원경매",
        "title": "서울 구로구 개봉동 49-18 정비사업 다세대주택 (소액 재개발 진입)",
        "region": "서울",
        "address": "서울특별시 구로구 개봉동 49-18 401호",
        "property_type": "다세대주택",
        "appraisal_price": 260_000_000,
        "min_price": 168_000_000,
        "fail_count": 2,
        "court_name": "서울남부지법",
        "sale_date": "2027-01-05",
        "land_area_m2": 26.2,
        "building_area_m2": 45.4,
        "status": "진행중",
        "farmland_cert_required": -1,
        "has_road_access": 1,
        "is_share": 0,
        "is_favorite": 0,
        "view_count": 467,
        "signal_grade": "A",
        "signal_score": 85,
        "attribute_tags": ["재개발", "개봉동정비사업", "유찰2회", "소액투자"],
        "lat": 37.4952,
        "lng": 126.8548,
        "appraisal_date": "2026-06-25",
        "deposit_rate": 10,
        "occupancy_note": "공실 확인 (관리비 체납 여부만 확인 후 즉시 인도 가능)",
        "source_file": "seed_2026타경8452.txt",
        "raw_text": (
            "사건번호 2026타경8452. 서울 구로구 개봉동 49-18 정비사업 구역 내 다세대주택. "
            "현재 공실 상태로 명도 부담 없고 말소기준권리 외 인수 권리 없음. "
            "1호선 개봉역 도보권 구역지정 정비사업지 내 유찰 2회 최저가 1억 6,800만원."
        ),
    },
]

SEED_CASES: list[dict[str, Any]] = _SEED_CASES


def _migrate_schema(conn: sqlite3.Connection) -> None:
    """Safely add any missing columns to an existing properties table."""
    existing_cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(properties)").fetchall()
    }
    for col_name, col_def in _NEW_COLUMNS:
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE properties ADD COLUMN {col_name} {col_def}")


def init_db(db_path: str | Path | None = None) -> None:
    """Create tables/indexes, migrate schema, backfill metadata, and seed all 18 Korean cases safely."""
    conn = _connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS properties (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                case_number TEXT UNIQUE NOT NULL,
                source TEXT NOT NULL,
                title TEXT NOT NULL,
                region TEXT NOT NULL,
                address TEXT NOT NULL,
                property_type TEXT NOT NULL,
                appraisal_price INTEGER NOT NULL DEFAULT 0,
                min_price INTEGER NOT NULL DEFAULT 0,
                fail_count INTEGER NOT NULL DEFAULT 0,
                special_rights TEXT NOT NULL DEFAULT '[]',
                signal_grade TEXT NOT NULL DEFAULT 'B',
                signal_score INTEGER NOT NULL DEFAULT 60,
                signal_summary TEXT NOT NULL DEFAULT '',
                signal_reasons TEXT NOT NULL DEFAULT '[]',
                precedents TEXT NOT NULL DEFAULT '[]',
                ordinance_query TEXT NOT NULL DEFAULT '',
                ordinance_url TEXT NOT NULL DEFAULT '',
                checklist TEXT NOT NULL DEFAULT '[]',
                raw_text TEXT NOT NULL DEFAULT '',
                analysis_engine TEXT NOT NULL DEFAULT 'rule',
                source_file TEXT NOT NULL DEFAULT '',
                court_name TEXT NOT NULL DEFAULT '',
                sale_date TEXT NOT NULL DEFAULT '',
                land_area_m2 REAL NOT NULL DEFAULT 0,
                building_area_m2 REAL NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT '진행중',
                farmland_cert_required INTEGER NOT NULL DEFAULT -1,
                has_road_access INTEGER NOT NULL DEFAULT 1,
                is_share INTEGER NOT NULL DEFAULT 0,
                is_favorite INTEGER NOT NULL DEFAULT 0,
                view_count INTEGER NOT NULL DEFAULT 150,
                attribute_tags TEXT NOT NULL DEFAULT '[]',
                lat REAL NOT NULL DEFAULT 37.5665,
                lng REAL NOT NULL DEFAULT 126.9780,
                appraisal_date TEXT NOT NULL DEFAULT '',
                deposit_rate INTEGER NOT NULL DEFAULT 10,
                occupancy_note TEXT NOT NULL DEFAULT '매수인 책임 (인도명령/명도 협의)',
                photos TEXT NOT NULL DEFAULT '[]',
                documents TEXT NOT NULL DEFAULT '[]',
                pnu TEXT NOT NULL DEFAULT '',
                redev_zone_id TEXT NOT NULL DEFAULT '',
                redev_zone_name TEXT NOT NULL DEFAULT '',
                redev_project_type TEXT NOT NULL DEFAULT '',
                redev_stage TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_properties_grade_price
                ON properties (signal_grade, min_price);
            CREATE INDEX IF NOT EXISTS idx_properties_region_grade
                ON properties (region, signal_grade, min_price);
            CREATE INDEX IF NOT EXISTS idx_properties_source_grade
                ON properties (source, signal_grade);
            CREATE INDEX IF NOT EXISTS idx_properties_score
                ON properties (signal_score DESC, min_price ASC);

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL DEFAULT ''
            );
            """
        )

        # Safe migration for pre-v3 databases
        _migrate_schema(conn)

        conn.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_properties_sale_date
                ON properties (sale_date);
            CREATE INDEX IF NOT EXISTS idx_properties_farmland
                ON properties (farmland_cert_required, has_road_access, is_share);
            CREATE INDEX IF NOT EXISTS idx_properties_status
                ON properties (status, is_favorite);
            CREATE INDEX IF NOT EXISTS idx_properties_redev
                ON properties (redev_zone_id, redev_project_type, redev_stage);
            """
        )

        ver_row = conn.execute(
            "SELECT value FROM app_settings WHERE key = 'seed_version'"
        ).fetchone()
        current_seed_version = ver_row["value"] if ver_row is not None else ""

        if current_seed_version != SEED_VERSION:
            existing_rows = {
                r["case_number"]: dict(r)
                for r in conn.execute("SELECT * FROM properties").fetchall()
            }
            now = _now_iso()
            for seed in _SEED_CASES:
                cn = seed["case_number"]
                if cn in existing_rows:
                    # Backfill missing structured metadata without overwriting user edits
                    row = existing_rows[cn]
                    updates: dict[str, Any] = {}
                    if not (row.get("court_name") or "").strip():
                        updates["court_name"] = seed.get("court_name", "")
                    if not (row.get("sale_date") or "").strip():
                        updates["sale_date"] = seed.get("sale_date", "")
                    if not row.get("land_area_m2"):
                        updates["land_area_m2"] = float(seed.get("land_area_m2", 0) or 0)
                    if not row.get("building_area_m2"):
                        updates["building_area_m2"] = float(seed.get("building_area_m2", 0) or 0)
                    if (row.get("status") or "진행중") == "진행중" and seed.get("status", "진행중") != "진행중":
                        updates["status"] = seed["status"]
                    if row.get("farmland_cert_required", -1) == -1 and seed.get("farmland_cert_required", -1) != -1:
                        updates["farmland_cert_required"] = int(seed["farmland_cert_required"])
                    if row.get("has_road_access", 1) == 1 and seed.get("has_road_access", 1) == 0:
                        updates["has_road_access"] = 0
                    if row.get("is_share", 0) == 0 and seed.get("is_share", 0) == 1:
                        updates["is_share"] = 1
                    if row.get("view_count", 150) == 150 and seed.get("view_count", 150) != 150:
                        updates["view_count"] = int(seed["view_count"])
                    if (row.get("attribute_tags") or "[]") == "[]" and seed.get("attribute_tags"):
                        updates["attribute_tags"] = _serialize_json(seed["attribute_tags"])
                    cur_lat = float(row.get("lat") or 0)
                    cur_lng = float(row.get("lng") or 0)
                    is_default_coord = (
                        (cur_lat == 0.0 and cur_lng == 0.0)
                        or (abs(cur_lat - _DEFAULT_LAT) < 1e-6 and abs(cur_lng - _DEFAULT_LNG) < 1e-6)
                    )
                    if is_default_coord:
                        seed_lat = seed.get("lat")
                        seed_lng = seed.get("lng")
                        if not seed_lat or not seed_lng:
                            seed_lat, seed_lng = _infer_coords(
                                seed.get("region", ""),
                                seed.get("address", ""),
                                cn,
                            )
                        updates["lat"] = float(seed_lat)
                        updates["lng"] = float(seed_lng)
                    if not (row.get("appraisal_date") or "").strip() and seed.get("appraisal_date"):
                        updates["appraisal_date"] = str(seed["appraisal_date"])
                    cur_dep = row.get("deposit_rate")
                    seed_dep = int(seed.get("deposit_rate", 20 if seed.get("status") == "재매각" else 10))
                    if not cur_dep or (int(cur_dep) == 10 and seed_dep != 10):
                        updates["deposit_rate"] = seed_dep
                    cur_occ = (row.get("occupancy_note") or "").strip()
                    if cur_occ in ("", _DEFAULT_OCCUPANCY_NOTE) and seed.get("occupancy_note"):
                        updates["occupancy_note"] = str(seed["occupancy_note"])
                    if not (row.get("pnu") or "").strip():
                        resolved = resolve_pnu(str(row.get("address") or seed.get("address") or ""))
                        if resolved:
                            updates["pnu"] = resolved
                    if not (row.get("redev_zone_id") or "").strip():
                        eff_lat = float(updates.get("lat", row.get("lat") or 0.0))
                        eff_lng = float(updates.get("lng", row.get("lng") or 0.0))
                        matched_z = match_redev_zone(
                            str(row.get("address") or seed.get("address") or ""),
                            eff_lat,
                            eff_lng,
                        )
                        if matched_z:
                            updates["redev_zone_id"] = str(matched_z["id"])
                            updates["redev_zone_name"] = str(matched_z["name"])
                            updates["redev_project_type"] = str(matched_z["project_type"])
                            updates["redev_stage"] = str(matched_z["stage"])

                    if updates:
                        set_sql = ", ".join(f"{k} = ?" for k in updates)
                        conn.execute(
                            f"UPDATE properties SET {set_sql} WHERE case_number = ?",
                            (*updates.values(), cn),
                        )
                    continue

                meta: dict[str, Any] = {
                    "title": seed["title"],
                    "region": seed["region"],
                    "property_type": seed["property_type"],
                    "appraisal_price": seed["appraisal_price"],
                    "min_price": seed["min_price"],
                    "fail_count": seed["fail_count"],
                }
                if seed.get("special_rights"):
                    meta["special_rights"] = list(seed["special_rights"])
                analysis = analyze_property_text(
                    raw_text=seed["raw_text"],
                    metadata=meta,
                    use_gemini=False,
                )
                grade = str(seed.get("signal_grade") or analysis["signal_grade"]).upper()
                score = int(seed.get("signal_score") or analysis["signal_score"])
                seed_lat = seed.get("lat")
                seed_lng = seed.get("lng")
                if not seed_lat or not seed_lng:
                    seed_lat, seed_lng = _infer_coords(
                        seed.get("region", ""),
                        seed.get("address", ""),
                        cn,
                    )
                seed_dep = int(seed.get("deposit_rate") or (20 if seed.get("status") == "재매각" else 10))
                seed_occ = str(seed.get("occupancy_note") or _DEFAULT_OCCUPANCY_NOTE)
                seed_pnu = resolve_pnu(str(seed.get("address") or ""))
                seed_zone = match_redev_zone(
                    str(seed.get("address") or ""),
                    float(seed_lat),
                    float(seed_lng),
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO properties (
                        case_number, source, title, region, address, property_type,
                        appraisal_price, min_price, fail_count,
                        special_rights, signal_grade, signal_score,
                        signal_summary, signal_reasons, precedents,
                        ordinance_query, ordinance_url, checklist,
                        raw_text, analysis_engine, source_file,
                        court_name, sale_date, land_area_m2, building_area_m2,
                        status, farmland_cert_required, has_road_access,
                        is_share, is_favorite, view_count, attribute_tags,
                        lat, lng, appraisal_date, deposit_rate, occupancy_note,
                        pnu, redev_zone_id, redev_zone_name, redev_project_type, redev_stage,
                        created_at, updated_at
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    (
                        seed["case_number"],
                        seed["source"],
                        seed["title"],
                        seed["region"],
                        seed["address"],
                        seed["property_type"],
                        seed["appraisal_price"],
                        seed["min_price"],
                        seed["fail_count"],
                        _serialize_json(analysis["special_rights"]),
                        grade,
                        score,
                        analysis["signal_summary"],
                        _serialize_json(analysis["signal_reasons"]),
                        _serialize_json(analysis["precedents"]),
                        analysis["ordinance_query"],
                        analysis["ordinance_url"],
                        _serialize_json(analysis["checklist"]),
                        seed["raw_text"],
                        analysis["analysis_engine"],
                        seed["source_file"],
                        str(seed.get("court_name", "")),
                        str(seed.get("sale_date", "")),
                        float(seed.get("land_area_m2", 0) or 0),
                        float(seed.get("building_area_m2", 0) or 0),
                        str(seed.get("status", "진행중")),
                        int(seed.get("farmland_cert_required", -1)),
                        int(seed.get("has_road_access", 1)),
                        int(seed.get("is_share", 0)),
                        int(seed.get("is_favorite", 0)),
                        int(seed.get("view_count", 150)),
                        _serialize_json(seed.get("attribute_tags", [])),
                        float(seed_lat),
                        float(seed_lng),
                        str(seed.get("appraisal_date", "")),
                        seed_dep,
                        seed_occ,
                        seed_pnu,
                        str(seed_zone["id"]) if seed_zone else "",
                        str(seed_zone["name"]) if seed_zone else "",
                        str(seed_zone["project_type"]) if seed_zone else "",
                        str(seed_zone["stage"]) if seed_zone else "",
                        now,
                        now,
                    ),
                )

            # Also backfill coordinates, deposit_rate, pnu & redev metadata for any non-seed existing rows
            seed_case_numbers = {s["case_number"] for s in _SEED_CASES}
            for cn, row in existing_rows.items():
                if cn in seed_case_numbers:
                    continue
                extra_updates: dict[str, Any] = {}
                cur_lat = float(row.get("lat") or 0)
                cur_lng = float(row.get("lng") or 0)
                if (cur_lat == 0.0 and cur_lng == 0.0) or (
                    abs(cur_lat - _DEFAULT_LAT) < 1e-6 and abs(cur_lng - _DEFAULT_LNG) < 1e-6
                ):
                    inferred_lat, inferred_lng = _infer_coords(
                        str(row.get("region") or ""),
                        str(row.get("address") or ""),
                        cn,
                    )
                    extra_updates["lat"] = inferred_lat
                    extra_updates["lng"] = inferred_lng
                if (row.get("status") or "") == "재매각" and int(row.get("deposit_rate") or 10) == 10:
                    extra_updates["deposit_rate"] = 20
                if not (row.get("pnu") or "").strip():
                    resolved = resolve_pnu(str(row.get("address") or ""))
                    if resolved:
                        extra_updates["pnu"] = resolved
                if not (row.get("redev_zone_id") or "").strip():
                    eff_lat = float(extra_updates.get("lat", cur_lat))
                    eff_lng = float(extra_updates.get("lng", cur_lng))
                    matched_z = match_redev_zone(str(row.get("address") or ""), eff_lat, eff_lng)
                    if matched_z:
                        extra_updates["redev_zone_id"] = str(matched_z["id"])
                        extra_updates["redev_zone_name"] = str(matched_z["name"])
                        extra_updates["redev_project_type"] = str(matched_z["project_type"])
                        extra_updates["redev_stage"] = str(matched_z["stage"])
                if extra_updates:
                    set_sql = ", ".join(f"{k} = ?" for k in extra_updates)
                    conn.execute(
                        f"UPDATE properties SET {set_sql} WHERE case_number = ?",
                        (*extra_updates.values(), cn),
                    )
            conn.execute(
                """
                INSERT INTO app_settings (key, value) VALUES ('seed_version', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (SEED_VERSION,),
            )
        _ensure_fts5_index(conn)
        conn.commit()
    finally:
        conn.close()


def _ensure_fts5_index(conn: sqlite3.Connection) -> None:
    """Create and keep synced a SQLite FTS5 trigram index (GitHub open-source Korean search pattern)."""
    try:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='properties_fts'"
        ).fetchone()
        if not exists:
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS properties_fts USING fts5(
                    case_number,
                    title,
                    address,
                    court_name,
                    redev_zone_name,
                    raw_text,
                    content='properties',
                    content_rowid='id',
                    tokenize='trigram'
                )
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS properties_fts_ai AFTER INSERT ON properties BEGIN
                    INSERT INTO properties_fts(rowid, case_number, title, address, court_name, redev_zone_name, raw_text)
                    VALUES (new.id, new.case_number, new.title, new.address, new.court_name, new.redev_zone_name, new.raw_text);
                END
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS properties_fts_ad AFTER DELETE ON properties BEGIN
                    INSERT INTO properties_fts(properties_fts, rowid, case_number, title, address, court_name, redev_zone_name, raw_text)
                    VALUES('delete', old.id, old.case_number, old.title, old.address, old.court_name, old.redev_zone_name, old.raw_text);
                END
                """
            )
            conn.execute(
                """
                CREATE TRIGGER IF NOT EXISTS properties_fts_au AFTER UPDATE ON properties BEGIN
                    INSERT INTO properties_fts(properties_fts, rowid, case_number, title, address, court_name, redev_zone_name, raw_text)
                    VALUES('delete', old.id, old.case_number, old.title, old.address, old.court_name, old.redev_zone_name, old.raw_text);
                    INSERT INTO properties_fts(rowid, case_number, title, address, court_name, redev_zone_name, raw_text)
                    VALUES (new.id, new.case_number, new.title, new.address, new.court_name, new.redev_zone_name, new.raw_text);
                END
                """
            )
            conn.execute("INSERT INTO properties_fts(properties_fts) VALUES('rebuild')")
    except sqlite3.OperationalError:
        # Older SQLite without FTS5 trigram safely degrades to LIKE queries
        pass


def _fts5_safe_phrase(tok: str) -> str:
    """Escape a token into a safe FTS5 quoted trigram phrase."""
    cleaned = str(tok or "").replace('"', "").strip()
    return f'"{cleaned}"' if cleaned else ""


def upsert_property(prop: dict[str, Any], db_path: str | Path | None = None) -> dict[str, Any]:
    """Insert or update a property by unique case_number and return the stored record."""
    now = _now_iso()
    case_number = str(prop["case_number"])
    region = str(prop.get("region", ""))
    address = str(prop.get("address", ""))
    status_val = str(prop.get("status", "진행중") or "진행중")
    sale_date_str = str(prop.get("sale_date", "") or "").strip()
    today_iso = datetime.now().strftime("%Y-%m-%d")
    if len(sale_date_str) == 10 and sale_date_str[4] == "-" and sale_date_str < today_iso:
        status_val = "기일경과"

    raw_lat = prop.get("lat")
    raw_lng = prop.get("lng")
    try:
        lat_val = float(raw_lat) if raw_lat is not None else 0.0
        lng_val = float(raw_lng) if raw_lng is not None else 0.0
    except (TypeError, ValueError):
        lat_val, lng_val = 0.0, 0.0
    # Never fabricate City Hall / district center fallback pins when geocoding fails
    if lat_val > 30.0 and lng_val > 120.0:
        coord_verified_val = int(prop.get("coord_verified", 1))
    else:
        lat_val, lng_val = 0.0, 0.0
        coord_verified_val = 0

    raw_court_meta = prop.get("court_meta_json")
    if isinstance(raw_court_meta, dict):
        court_meta_val = json.dumps(raw_court_meta, ensure_ascii=False)
    elif isinstance(raw_court_meta, str) and raw_court_meta.strip():
        court_meta_val = raw_court_meta.strip()
    else:
        court_meta_val = "{}"
    court_docs_synced_val = str(prop.get("court_docs_synced_at") or "")
    last_seen_val = str(prop.get("last_seen_at") or now)
    bid_close_val = str(prop.get("bid_close_at") or "").strip()
    live_verified_val = str(prop.get("live_verified_at") or "")
    now_local_ymdh = datetime.now().strftime("%Y-%m-%d %H:%M")
    if len(bid_close_val) >= 16 and bid_close_val[:16] < now_local_ymdh:
        if not any(k in status_val for k in ("낙찰", "종결", "취하", "마감", "목록제외")):
            status_val = "입찰마감/종결"

    raw_dep = prop.get("deposit_rate")
    try:
        deposit_rate_val = int(raw_dep) if raw_dep else (20 if status_val == "재매각" else 10)
    except (TypeError, ValueError):
        deposit_rate_val = 20 if status_val == "재매각" else 10

    appraisal_date_val = str(prop.get("appraisal_date", "") or "")
    occupancy_note_val = str(prop.get("occupancy_note") or _DEFAULT_OCCUPANCY_NOTE)

    raw_pnu_in = str(prop.get("pnu") or "").strip()
    pnu_val = normalize_pnu(raw_pnu_in, address, str(prop.get("source") or "")) if raw_pnu_in else resolve_pnu(address)
    redev_zone_id_val = str(prop.get("redev_zone_id") or "").strip()
    redev_zone_name_val = str(prop.get("redev_zone_name") or "").strip()
    redev_project_type_val = str(prop.get("redev_project_type") or "").strip()
    redev_stage_val = str(prop.get("redev_stage") or "").strip()
    if not redev_zone_id_val:
        matched_zone = match_redev_zone(address, lat_val, lng_val)
        if matched_zone:
            redev_zone_id_val = str(matched_zone["id"])
            redev_zone_name_val = str(matched_zone["name"])
            redev_project_type_val = str(matched_zone["project_type"])
            redev_stage_val = str(matched_zone["stage"])

    raw_incoming_photos = prop.get("photos")
    incoming_photos: list[str] = []
    if isinstance(raw_incoming_photos, str):
        try:
            parsed_in = json.loads(raw_incoming_photos)
            if isinstance(parsed_in, list):
                incoming_photos = [str(u).strip() for u in parsed_in if str(u).strip()]
        except json.JSONDecodeError:
            if raw_incoming_photos.strip():
                incoming_photos = [raw_incoming_photos.strip()]
    elif isinstance(raw_incoming_photos, (list, tuple)):
        incoming_photos = [str(u).strip() for u in raw_incoming_photos if str(u).strip()]

    def _normalize_docs(raw_docs: Any) -> list[dict[str, str]]:
        items: Any = raw_docs
        if isinstance(raw_docs, str):
            try:
                items = json.loads(raw_docs)
            except json.JSONDecodeError:
                items = []
        if not isinstance(items, (list, tuple)):
            return []
        result: list[dict[str, str]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            doc_type = str(item.get("doc_type") or "기타문서").strip() or "기타문서"
            filename = str(item.get("filename") or "").strip()
            uploaded_at = str(item.get("uploaded_at") or now).strip() or now
            result.append(
                {
                    "doc_type": doc_type,
                    "filename": filename,
                    "url": url,
                    "uploaded_at": uploaded_at,
                }
            )
        return result

    incoming_docs = _normalize_docs(prop.get("documents"))

    conn = _connect(db_path)
    try:
        existing_photos: list[str] = []
        existing_docs: list[dict[str, str]] = []
        existing_court_meta = "{}"
        existing_docs_synced = ""
        existing_row = conn.execute(
            "SELECT photos, documents, court_meta_json, court_docs_synced_at FROM properties WHERE case_number = ?",
            (case_number,),
        ).fetchone()
        if existing_row is not None:
            raw_existing = existing_row["photos"]
            if isinstance(raw_existing, str):
                try:
                    parsed_ex = json.loads(raw_existing)
                    if isinstance(parsed_ex, list):
                        existing_photos = [str(u).strip() for u in parsed_ex if str(u).strip()]
                except json.JSONDecodeError:
                    existing_photos = []
            existing_docs = _normalize_docs(existing_row["documents"])
            existing_court_meta = str(existing_row["court_meta_json"] or "{}")
            existing_docs_synced = str(existing_row["court_docs_synced_at"] or "")
        if court_meta_val == "{}" and existing_court_meta and existing_court_meta != "{}":
            court_meta_val = existing_court_meta
        if not court_docs_synced_val and existing_docs_synced:
            court_docs_synced_val = existing_docs_synced

        merged_photos: list[str] = list(existing_photos)
        for url in incoming_photos:
            if url not in merged_photos:
                merged_photos.append(url)

        merged_docs: list[dict[str, str]] = list(existing_docs)
        existing_doc_urls = {d["url"] for d in merged_docs}
        for doc in incoming_docs:
            if doc["url"] not in existing_doc_urls:
                merged_docs.append(doc)
                existing_doc_urls.add(doc["url"])

        conn.execute(
            """
            INSERT INTO properties (
                case_number, source, title, region, address, property_type,
                appraisal_price, min_price, fail_count,
                special_rights, signal_grade, signal_score,
                signal_summary, signal_reasons, precedents,
                ordinance_query, ordinance_url, checklist,
                raw_text, analysis_engine, source_file,
                court_name, sale_date, land_area_m2, building_area_m2,
                status, farmland_cert_required, has_road_access,
                is_share, is_favorite, view_count, attribute_tags,
                lat, lng, appraisal_date, deposit_rate, occupancy_note,
                photos, documents,
                pnu, redev_zone_id, redev_zone_name, redev_project_type, redev_stage,
                road_status, road_side_raw,
                asset_category, notice_url, merged_sources,
                court_meta_json, coord_verified, court_docs_synced_at,
                last_seen_at, bid_close_at, live_verified_at,
                created_at, updated_at
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
            ON CONFLICT(case_number) DO UPDATE SET
                source = excluded.source,
                title = excluded.title,
                region = excluded.region,
                address = excluded.address,
                property_type = excluded.property_type,
                appraisal_price = excluded.appraisal_price,
                min_price = excluded.min_price,
                fail_count = excluded.fail_count,
                special_rights = excluded.special_rights,
                signal_grade = excluded.signal_grade,
                signal_score = excluded.signal_score,
                signal_summary = excluded.signal_summary,
                signal_reasons = excluded.signal_reasons,
                precedents = excluded.precedents,
                ordinance_query = excluded.ordinance_query,
                ordinance_url = excluded.ordinance_url,
                checklist = excluded.checklist,
                raw_text = excluded.raw_text,
                analysis_engine = excluded.analysis_engine,
                source_file = excluded.source_file,
                court_name = excluded.court_name,
                sale_date = excluded.sale_date,
                land_area_m2 = excluded.land_area_m2,
                building_area_m2 = excluded.building_area_m2,
                status = excluded.status,
                farmland_cert_required = excluded.farmland_cert_required,
                has_road_access = excluded.has_road_access,
                is_share = excluded.is_share,
                is_favorite = excluded.is_favorite,
                view_count = excluded.view_count,
                attribute_tags = excluded.attribute_tags,
                lat = excluded.lat,
                lng = excluded.lng,
                appraisal_date = excluded.appraisal_date,
                deposit_rate = excluded.deposit_rate,
                occupancy_note = excluded.occupancy_note,
                photos = excluded.photos,
                documents = excluded.documents,
                pnu = excluded.pnu,
                redev_zone_id = excluded.redev_zone_id,
                redev_zone_name = excluded.redev_zone_name,
                redev_project_type = excluded.redev_project_type,
                redev_stage = excluded.redev_stage,
                road_status = excluded.road_status,
                road_side_raw = excluded.road_side_raw,
                asset_category = excluded.asset_category,
                notice_url = excluded.notice_url,
                merged_sources = excluded.merged_sources,
                court_meta_json = excluded.court_meta_json,
                coord_verified = excluded.coord_verified,
                court_docs_synced_at = excluded.court_docs_synced_at,
                last_seen_at = excluded.last_seen_at,
                bid_close_at = CASE WHEN excluded.bid_close_at != '' THEN excluded.bid_close_at ELSE properties.bid_close_at END,
                live_verified_at = CASE WHEN excluded.live_verified_at != '' THEN excluded.live_verified_at ELSE properties.live_verified_at END,
                updated_at = excluded.updated_at
            """,
            (
                case_number,
                str(prop.get("source", "대법원경매")),
                str(prop.get("title", case_number)),
                region,
                address,
                str(prop.get("property_type", "기타")),
                int(prop.get("appraisal_price", 0) or 0),
                int(prop.get("min_price", 0) or 0),
                int(prop.get("fail_count", 0) or 0),
                _serialize_json(prop.get("special_rights", [])),
                str(prop.get("signal_grade", "미분석")).strip(),
                int(prop.get("signal_score", 0) or 0),
                str(prop.get("signal_summary", "")),
                _serialize_json(prop.get("signal_reasons", [])),
                _serialize_json(prop.get("precedents", [])),
                str(prop.get("ordinance_query", "")),
                str(prop.get("ordinance_url", "")),
                _serialize_json(prop.get("checklist", [])),
                str(prop.get("raw_text", "")),
                str(prop.get("analysis_engine", "rule")),
                str(prop.get("source_file", "")),
                str(prop.get("court_name", "")),
                str(prop.get("sale_date", "")),
                float(prop.get("land_area_m2", 0) or 0),
                float(prop.get("building_area_m2", 0) or 0),
                status_val,
                int(prop.get("farmland_cert_required", -1)),
                int(prop.get("has_road_access", -1)),
                int(prop.get("is_share", 0)),
                int(prop.get("is_favorite", 0)),
                int(prop.get("view_count", 150) or 150),
                _serialize_json(prop.get("attribute_tags", [])),
                lat_val,
                lng_val,
                appraisal_date_val,
                deposit_rate_val,
                occupancy_note_val,
                _serialize_json(merged_photos),
                _serialize_json(merged_docs),
                pnu_val,
                redev_zone_id_val,
                redev_zone_name_val,
                redev_project_type_val,
                redev_stage_val,
                str(prop.get("road_status") or "정보 미기재"),
                str(prop.get("road_side_raw") or ""),
                "비부동산" if is_non_real_estate(
                    str(prop.get("property_type") or ""),
                    address,
                    str(prop.get("title") or ""),
                    str(prop.get("asset_category") or ""),
                ) else (str(prop.get("asset_category") or "부동산")),
                str(prop.get("notice_url") or ""),
                str(prop.get("merged_sources") or ""),
                court_meta_val,
                coord_verified_val,
                court_docs_synced_val,
                last_seen_val,
                bid_close_val,
                live_verified_val,
                str(prop.get("created_at") or now),
                now,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM properties WHERE case_number = ?",
            (case_number,),
        ).fetchone()
        return _deserialize_row(row) or {}
    finally:
        conn.close()


def _to_str_list(value: list[str] | tuple[str, ...] | str | None) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        items = [x.strip() for x in value.split(",") if x.strip()]
    else:
        items = [str(x).strip() for x in value if str(x).strip()]
    return [x for x in items if x != "전체"]


def _build_right_match_clause(right_name: str) -> tuple[str, list[Any]]:
    """Build an accurate SQL match predicate for all 19 exact Madang special-right filters + legacy aliases."""
    r = (right_name or "").strip()
    # --- 임차인 (2) ---
    if r == "선순위임차인":
        return (
            "(special_rights LIKE ? OR raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ?)",
            ["%선순위임차인%", "%선순위임차%", "%대항력 있는 임차%", "%대항력있는 임차%"],
        )
    if r == "임차권등기":
        return (
            "(special_rights LIKE ? OR raw_text LIKE ? OR raw_text LIKE ?)",
            ["%임차권등기%", "%임차권등기%", "%주택임차권%"],
        )
    # --- 등기에서 확인 (5) ---
    if r == "선순위전세권":
        return (
            "(special_rights LIKE ? OR raw_text LIKE ?)",
            ["%전세권%", "%전세권%"],
        )
    if r == "선순위가등기":
        return (
            "(special_rights LIKE ? OR (raw_text LIKE ? AND raw_text NOT LIKE ?))",
            ["%가등기%", "%가등기%", "%가등기 없음%"],
        )
    if r == "선순위가처분":
        return (
            "(special_rights LIKE ? OR (replace(COALESCE(raw_text,''), '환가처분', '') LIKE ? AND raw_text NOT LIKE ?))",
            ["%가처분%", "%가처분%", "%가처분 없음%"],
        )
    if r == "대지권미등기":
        return (
            "(raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ?)",
            ["%대지권미등기%", "%대지권 미등기%", "%대지권없음%", "%대지권 없음%"],
        )
    if r == "토지별도등기":
        return (
            "(raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ?)",
            ["%토지별도등기%", "%토지 별도등기%", "%별도등기%"],
        )
    # --- 등기 외 (6) ---
    if r == "위반건축물":
        return (
            "(special_rights LIKE ? OR raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ?)",
            ["%위반건축물%", "%위반건축물%", "%불법건축물%", "%무허가건물%"],
        )
    if r == "법정지상권":
        return (
            "(special_rights LIKE ? OR raw_text LIKE ?)",
            ["%법정지상권%", "%법정지상권%"],
        )
    if r == "유치권":
        return ("(special_rights LIKE ?)", ["%유치권%"])
    if r == "건물만매각":
        return (
            "(raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ? "
            "OR raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ? "
            "OR raw_text LIKE ? OR raw_text LIKE ? OR title LIKE ?)",
            [
                "%건물만 매각%", "%건물만매각%", "%건물만 입찰%", "%토지제외%", "%토지 제외%",
                "%대지권제외%", "%대지권 제외%", "%대지권 미포함%", "%토지 매각제외%", "%토지매각제외%", "%건물만%",
            ],
        )
    if r == "토지만매각":
        return (
            "(raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ? "
            "OR raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ? "
            "OR raw_text LIKE ? OR raw_text LIKE ? OR special_rights LIKE ?)",
            [
                "%토지만 매각%", "%토지만매각%", "%건물제외%", "%건물 제외%",
                "%건물 매각제외%", "%건물매각제외%", "%지상건물 제외%", "%지상건물제외%",
                "%제시외 건물 매각제외%", "%제시외건물 매각제외%", "%제시외(매각제외)%",
            ],
        )
    if r == "분묘기지권":
        return (
            "(special_rights LIKE ? OR raw_text LIKE ? OR raw_text LIKE ?)",
            ["%분묘%", "%분묘기지권%", "%분묘%"],
        )
    # --- 기타 (6) ---
    if r == "재매각":
        return (
            "(special_rights LIKE ? OR raw_text LIKE ? OR deposit_rate >= 20)",
            ["%재매각%", "%재매각%"],
        )
    if r == "형식적경매":
        return (
            "(raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ? "
            "OR raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ?)",
            [
                "%형식적경매%", "%형식적 경매%", "%공유물분할을위한경매%", "%공유물분할을 위한 경매%",
                "%공유물분할경매%", "%감정평가목적(공유물분할)%", "%유치권에 의한 경매%",
            ],
        )
    if r == "특별매각조건":
        return (
            "(raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ? "
            "OR raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ?)",
            [
                "%특별매각조건%", "%특별매각 조건%", "%매수신청보증금 20%", "%매수신청보증금20%",
                "%보증금 20%", "%보증금20%", "%매수신청보증금 30%", "%보증금 30%",
            ],
        )
    if r in ("농지취득자격증명", "농취증 필요"):
        return (
            "(farmland_cert_required = 1 OR ((raw_text LIKE ? OR raw_text LIKE ?) "
            "AND raw_text NOT LIKE ? AND raw_text NOT LIKE ? AND raw_text NOT LIKE ? "
            "AND raw_text NOT LIKE ? AND raw_text NOT LIKE ?))",
            [
                "%농지취득자격증명%", "%농취증%",
                "%농취증 불요%", "%농취증불요%", "%자격증명 불요%", "%제출 불요%", "%불요 확인%",
            ],
        )
    if r == "맹지":
        return (
            "(road_status IN ('맹지', '현황도로(사유지 주의)') OR has_road_access = 0 "
            "OR (raw_text LIKE ? AND raw_text NOT LIKE ? AND raw_text NOT LIKE ?))",
            ["%맹지%", "%맹지 아님%", "%맹지가 아니%"],
        )
    if r == "대항력포기":
        return (
            "(raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ? "
            "OR raw_text LIKE ? OR raw_text LIKE ? OR raw_text LIKE ?)",
            [
                "%대항력 포기%", "%대항력포기%", "%무상거주%",
                "%임차권등기 말소%", "%말소동의%", "%말소 동의%", "%확약서%",
            ],
        )
    # --- Backward-compatible aliases (NL search / legacy chips) ---
    if r in ("지분", "공유지분"):
        return ("(is_share = 1 OR special_rights LIKE ?)", ["%지분%"])
    if r == "세로(차량불가)":
        return ("(road_status = '세로(차량불가)')", [])
    if r == "제시외(매각제외)":
        return ("(special_rights LIKE ?)", ["%제시외(매각제외)%"])
    if r == "제시외(매각포함)":
        return ("(special_rights LIKE ?)", ["%제시외(매각포함)%"])
    if r == "대지권미등기·별도등기":
        return ("(special_rights LIKE ? OR special_rights LIKE ?)", ["%대지권미등기%", "%별도등기%"])
    if r == "미납관리비 인수주의":
        return ("(special_rights LIKE ?)", ["%미납관리비%"])
    if r == "사도·현황도로주의":
        return ("(road_status = '현황도로(사유지 주의)' OR special_rights LIKE ?)", ["%현황도로%"])
    if r == "당해세·공매특수":
        return ("(special_rights LIKE ?)", ["%당해세%"])
    if r == "재매각·명도리스크":
        return ("(special_rights LIKE ? OR deposit_rate >= 20)", ["%재매각%"])
    return ("(special_rights LIKE ?)", [f"%{r}%"])


def _build_property_type_clause(pt: str) -> tuple[str, list[Any]]:
    if pt == "주거용 전체":
        ug = _build_usage_group_clause("주거용건물")
        return ug or ("1=1", [])
    if pt == "상업용 전체":
        ug = _build_usage_group_clause("상업용건물")
        return ug or ("1=1", [])
    if pt == "토지 전체":
        ug = _build_usage_group_clause("토지")
        return ug or ("1=1", [])
    if pt == "기타 전체":
        ug = _build_usage_group_clause("기타")
        return ug or ("1=1", [])
    if pt == "임야":
        return (
            "(property_type LIKE ? OR raw_text LIKE ? OR title LIKE ?)",
            ["%임야%", "%용도/지목: 토지 임야%", "%임야%"],
        )
    if pt in ("농지", "농지(전·답)"):
        return (
            "(property_type LIKE ? OR property_type LIKE ? OR property_type LIKE ? OR property_type LIKE ?)",
            ["%농지%", "%전%", "%답%", "%과수원%"],
        )
    if pt in ("전", "답", "과수원", "잡종지", "대지"):
        return (
            "(title LIKE ? OR raw_text LIKE ? OR property_type LIKE ?)",
            [f"%({pt})%", f"%지목: {pt}%", f"%{pt}%"],
        )
    if pt in ("토지/임야", "토지"):
        return (
            "(property_type LIKE ? OR property_type LIKE ? OR property_type LIKE ? OR property_type LIKE ?)",
            ["%토지%", "%임야%", "%대지%", "%농지%"],
        )
    if pt in ("주상복합", "도시생활주택", "도시형생활주택", "연립", "다가구", "근린주택", "점포", "지식산업센터", "주유소", "숙박"):
        k = "도시형생활주택" if pt == "도시생활주택" else pt
        return (
            "(property_type LIKE ? OR title LIKE ? OR raw_text LIKE ?)",
            [f"%{k}%", f"%{k}%", f"%{k}%"],
        )
    if pt == "다세대":
        return ("(property_type LIKE ? OR title LIKE ?)", ["%다세대%", "%다세대%"])
    if pt in ("다세대/빌라", "빌라", "다세대주택"):
        return (
            "(property_type LIKE ? OR property_type LIKE ? OR property_type LIKE ?)",
            ["%다세대%", "%빌라%", "%연립%"],
        )
    if pt in ("근린상가", "상가", "근린시설"):
        return (
            "(property_type LIKE ? OR property_type LIKE ? OR property_type LIKE ?)",
            ["%상가%", "%근린생활%", "%점포%"],
        )
    if pt == "단독주택":
        return (
            "(property_type LIKE ? OR title LIKE ?)",
            ["%단독%", "%단독주택%"],
        )
    if pt in ("공장", "창고"):
        return (
            "(property_type LIKE ? OR title LIKE ?)",
            [f"%{pt}%", f"%{pt}%"],
        )
    if pt == "공장/창고":
        return (
            "(property_type LIKE ? OR property_type LIKE ? OR property_type LIKE ?)",
            ["%공장%", "%창고%", "%지식산업%"],
        )
    if pt == "파산재산":
        return ("(source IN ('파산재산', '파산자재산'))", [])
    return ("(property_type = ? OR property_type LIKE ?)", [pt, f"%{pt}%"])


def _build_usage_group_clause(usage_group: str) -> tuple[str, list[Any]] | None:
    ug = (usage_group or "").strip()
    if not ug or ug in ("전체", "all"):
        return None
    if ug == "주거용건물":
        patterns = ["%아파트%", "%다세대%", "%빌라%", "%연립%", "%단독%", "%다가구%", "%근린주택%", "%오피스텔%", "%주택%"]
        return ("(" + " OR ".join("property_type LIKE ?" for _ in patterns) + ")", patterns)
    if ug == "상업용건물":
        patterns = ["%상가%", "%근린생활%", "%점포%", "%공장%", "%창고%", "%지식산업%", "%업무%", "%숙박%"]
        return ("(" + " OR ".join("property_type LIKE ?" for _ in patterns) + ")", patterns)
    if ug == "토지":
        patterns = ["%토지%", "%임야%", "%대지%", "%농지%", "%전%", "%답%", "%과수원%"]
        return ("(" + " OR ".join("property_type LIKE ?" for _ in patterns) + ")", patterns)
    if ug == "농지":
        patterns = ["%농지%", "%전%", "%답%", "%과수원%"]
        return ("(" + " OR ".join("property_type LIKE ?" for _ in patterns) + ")", patterns)
    if ug == "기타":
        known = [
            "%아파트%", "%다세대%", "%빌라%", "%연립%", "%단독%", "%다가구%", "%근린주택%", "%오피스텔%", "%주택%",
            "%상가%", "%근린생활%", "%점포%", "%공장%", "%창고%", "%지식산업%", "%업무%", "%숙박%",
            "%토지%", "%임야%", "%대지%", "%농지%", "%전%", "%답%", "%과수원%",
        ]
        not_known = " AND ".join("property_type NOT LIKE ?" for _ in known)
        return (f"(property_type LIKE ? OR ({not_known}))", ["%기타%", *known])
    return _build_property_type_clause(ug)


def search_properties(
    grades: list[str] | tuple[str, ...] | str | None = None,
    max_price: int | None = None,
    min_price: int | None = None,
    region: str | list[str] | tuple[str, ...] | None = None,
    sigungu: str | None = None,
    emd: str | None = None,
    source: str | None = None,
    special_right: str | list[str] | tuple[str, ...] | None = None,
    exclude_rights: list[str] | tuple[str, ...] | str | None = None,
    include_zones: list[str] | tuple[str, ...] | str | None = None,
    exclude_zones: list[str] | tuple[str, ...] | str | None = None,
    topo_height: str | None = None,
    topo_shape: str | None = None,
    max_slope_deg: float | None = None,
    property_type: str | None = None,
    property_types: list[str] | tuple[str, ...] | str | None = None,
    farmland_cert_required: bool | int | None = None,
    require_road_access: bool | None = None,
    road_status: str | None = None,
    share_filter: str | None = None,
    min_fail_count: int | None = None,
    exact_fail_count: int | None = None,
    min_appraisal: int | None = None,
    max_appraisal: int | None = None,
    min_land_m2: float | None = None,
    max_land_m2: float | None = None,
    min_building_m2: float | None = None,
    max_building_m2: float | None = None,
    usage_group: str | None = None,
    sale_date: str | None = None,
    court_name: str | None = None,
    status: str | None = None,
    only_favorites: bool = False,
    only_real_estate: bool = True,
    only_active: bool = False,
    only_closed: bool = False,
    redev_zone_id: str | None = None,
    redev_only: bool = False,
    redev_project_type: str | None = None,
    redev_stage: str | None = None,
    location_keywords: list[str] | tuple[str, ...] | None = None,
    keyword: str | None = None,
    keywords_or: list[str] | tuple[str, ...] | None = None,
    near_lat: float | None = None,
    near_lng: float | None = None,
    near_radius_km: float | None = None,
    safety_mode: str | None = None,
    sort_by: str = "grade_price",
    lean: bool = False,
    limit: int | None = None,
    offset: int = 0,
    total_out: dict[str, int] | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Fast multi-condition cross-filtered query over indexed properties table."""
    clauses: list[str] = []
    params: list[Any] = []

    if grades:
        grade_list = [g.upper() for g in _to_str_list(grades)]
        if grade_list:
            placeholders = ",".join("?" for _ in grade_list)
            clauses.append(f"signal_grade IN ({placeholders})")
            params.extend(grade_list)

    if max_price is not None:
        clauses.append("min_price <= ?")
        params.append(int(max_price))

    if min_price is not None:
        clauses.append("min_price >= ?")
        params.append(int(min_price))

    if min_appraisal is not None:
        clauses.append("appraisal_price >= ?")
        params.append(int(min_appraisal))

    if max_appraisal is not None:
        clauses.append("appraisal_price <= ?")
        params.append(int(max_appraisal))

    if min_land_m2 is not None:
        clauses.append("land_area_m2 >= ?")
        params.append(float(min_land_m2))

    if max_land_m2 is not None:
        clauses.append("land_area_m2 <= ?")
        params.append(float(max_land_m2))

    if min_building_m2 is not None:
        clauses.append("building_area_m2 >= ?")
        params.append(float(min_building_m2))

    if max_building_m2 is not None:
        clauses.append("building_area_m2 <= ?")
        params.append(float(max_building_m2))

    region_list = _to_str_list(region)
    if region_list:
        sub_clauses: list[str] = []
        for r in region_list:
            sub_clauses.append("(region = ? OR region LIKE ?)")
            params.extend([r, f"{r}%"])
        clauses.append("(" + " OR ".join(sub_clauses) + ")")

    if sigungu and sigungu.strip() and sigungu.strip() != "전체":
        sg_toks = [t for t in sigungu.strip().split() if t]
        for st in sg_toks:
            clauses.append("address LIKE ?")
            params.append(f"%{st}%")

    if emd and emd.strip() and emd.strip() != "전체":
        clauses.append("address LIKE ?")
        params.append(f"%{emd.strip()}%")

    if source and source.strip() and source.strip() != "전체":
        src_clean = source.strip()
        if src_clean in ("파산재산", "파산자재산"):
            clauses.append("source IN ('파산재산', '파산자재산')")
        else:
            clauses.append("source = ?")
            params.append(src_clean)

    sr_list = _to_str_list(special_right)
    if sr_list:
        sr_or: list[str] = []
        for sr in sr_list:
            c_sql, c_p = _build_right_match_clause(sr)
            sr_or.append(c_sql)
            params.extend(c_p)
        clauses.append("(" + " OR ".join(sr_or) + ")")

    for er in _to_str_list(exclude_rights):
        c_sql, c_p = _build_right_match_clause(er)
        clauses.append(f"(NOT {c_sql})")
        params.extend(c_p)

    combined_types: list[str] = []
    for pt in _to_str_list(property_type) + _to_str_list(property_types):
        if pt not in combined_types:
            combined_types.append(pt)
    if combined_types:
        pt_clauses: list[str] = []
        for pt in combined_types:
            c_sql, c_params = _build_property_type_clause(pt)
            pt_clauses.append(c_sql)
            params.extend(c_params)
        clauses.append("(" + " OR ".join(pt_clauses) + ")")

    if usage_group and usage_group.strip() and usage_group.strip() not in ("전체", "all"):
        ug_clause = _build_usage_group_clause(usage_group)
        if ug_clause is not None:
            clauses.append(ug_clause[0])
            params.extend(ug_clause[1])

    if farmland_cert_required is not None:
        if farmland_cert_required is False or farmland_cert_required == 0:
            clauses.append("farmland_cert_required = 0")
        elif farmland_cert_required is True or farmland_cert_required == 1:
            clauses.append("farmland_cert_required = 1")
        else:
            clauses.append("farmland_cert_required = ?")
            params.append(int(farmland_cert_required))

    eff_road = (road_status or "").strip()
    road_priority_order = False
    if eff_road in ("접도(차량가능)", "접도 확인", "confirmed"):
        clauses.append("road_status = '접도(차량가능)'")
    elif eff_road in ("세로(차량불가)", "narrow_no_car"):
        clauses.append("road_status = '세로(차량불가)'")
    elif eff_road in ("접도 전체", "any_road"):
        clauses.append("road_status IN ('접도(차량가능)', '세로(차량불가)')")
        road_priority_order = True
    elif eff_road in ("exclude_blind", "맹지제외"):
        clauses.append("road_status != '맹지'")
        road_priority_order = True
    elif eff_road in ("맹지", "blind"):
        clauses.append("road_status = '맹지'")
    elif eff_road in ("정보 미기재", "unknown"):
        clauses.append("road_status = '정보 미기재'")
    elif require_road_access is True:
        clauses.append("road_status = '접도(차량가능)'")
    elif require_road_access is False:
        clauses.append("road_status = '맹지'")

    if share_filter == "exclude_share":
        clauses.append("is_share = 0")
    elif share_filter == "share_only":
        clauses.append("is_share = 1")

    if exact_fail_count is not None:
        clauses.append("fail_count = ?")
        params.append(int(exact_fail_count))
    elif min_fail_count is not None:
        clauses.append("fail_count >= ?")
        params.append(int(min_fail_count))

    if sale_date and sale_date.strip() and sale_date.strip() != "전체":
        sd = sale_date.strip()
        if len(sd) == 7:
            clauses.append("sale_date LIKE ?")
            params.append(f"{sd}-%")
        else:
            clauses.append("sale_date = ?")
            params.append(sd)

    if court_name and court_name.strip() and court_name.strip() != "전체":
        cn = court_name.strip()
        clauses.append("(court_name = ? OR court_name LIKE ?)")
        params.extend([cn, f"%{cn}%"])

    if only_closed:
        c_sql, c_params = _closed_status_sql()
        clauses.append(c_sql)
        params.extend(c_params)
    elif status and status.strip() and status.strip() != "전체":
        st_clean = status.strip()
        if st_clean == "낙찰":
            clauses.append("(status LIKE '%낙찰%' OR winning_bid_price > 0)")
        elif st_clean in ("취하/취소", "취하/취소/종결"):
            clauses.append("(status LIKE '%취하%' OR status LIKE '%취소%' OR status LIKE '%목록제외%' OR status LIKE '%기일경과%' OR status LIKE '%마감%')")
        elif st_clean == "진행중":
            a_sql, a_params = _active_status_sql()
            clauses.append(a_sql)
            params.extend(a_params)
        else:
            clauses.append("status = ?")
            params.append(st_clean)
    elif only_active and not only_favorites:
        a_sql, a_params = _active_status_sql()
        clauses.append(a_sql)
        params.extend(a_params)

    if only_favorites:
        clauses.append("is_favorite = 1")

    if only_real_estate:
        clauses.append(f"({_REAL_ESTATE_ONLY_SQL})")

    if redev_zone_id and redev_zone_id.strip() and redev_zone_id.strip() not in ("전체", "all"):
        clauses.append("redev_zone_id = ?")
        params.append(redev_zone_id.strip())

    if redev_only:
        clauses.append("redev_zone_id != ''")

    if redev_project_type and redev_project_type.strip() and redev_project_type.strip() not in ("전체", "all"):
        clauses.append("redev_project_type = ?")
        params.append(redev_project_type.strip())

    if redev_stage and redev_stage.strip() and redev_stage.strip() not in ("전체", "all"):
        clauses.append("redev_stage = ?")
        params.append(redev_stage.strip())

    loc_list = [str(x).strip() for x in (location_keywords or []) if str(x).strip()]
    if loc_list:
        for loc in loc_list:
            loc_like = f"%{loc}%"
            clauses.append(
                "(address LIKE ? OR title LIKE ? OR redev_zone_name LIKE ? OR court_name LIKE ?)"
            )
            params.extend([loc_like] * 4)

    if near_lat is not None and near_lng is not None and near_radius_km is not None and near_radius_km > 0:
        import math as _math
        dlat = float(near_radius_km) / 111.0
        dlng = float(near_radius_km) / max(30.0, 111.0 * _math.cos(_math.radians(float(near_lat))))
        clauses.append("lat BETWEEN ? AND ? AND lng BETWEEN ? AND ? AND lat > 30.0 AND lng > 120.0")
        params.extend([near_lat - dlat, near_lat + dlat, near_lng - dlng, near_lng + dlng])

    conn = _connect(db_path)
    try:
        has_fts = bool(
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='properties_fts'"
            ).fetchone()
        )
        if keyword and keyword.strip():
            raw_kw = keyword.strip()
            tokens = [t.strip() for t in re.split(r"[\s,]+", raw_kw) if t.strip()] or [raw_kw]
            for tok in tokens:
                tok_like = f"%{tok}%"
                if has_fts and len(tok) >= 3:
                    phrase = _fts5_safe_phrase(tok)
                    clauses.append(
                        "(id IN (SELECT rowid FROM properties_fts WHERE properties_fts MATCH ?) "
                        "OR case_number LIKE ? OR address LIKE ?)"
                    )
                    params.extend([phrase, tok_like, tok_like])
                else:
                    clauses.append(
                        "(case_number LIKE ? OR title LIKE ? OR address LIKE ? OR region LIKE ? "
                        "OR property_type LIKE ? OR court_name LIKE ? OR attribute_tags LIKE ? "
                        "OR signal_summary LIKE ? OR raw_text LIKE ?)"
                    )
                    params.extend([tok_like] * 9)

        kw_or_list = [str(k).strip() for k in (keywords_or or []) if str(k).strip()]
        if kw_or_list:
            or_parts: list[str] = []
            for k in kw_or_list:
                like_k = f"%{k}%"
                if has_fts and len(k) >= 3:
                    phrase = _fts5_safe_phrase(k)
                    or_parts.append(
                        "(id IN (SELECT rowid FROM properties_fts WHERE properties_fts MATCH ?) "
                        "OR title LIKE ? OR address LIKE ?)"
                    )
                    params.extend([phrase, like_k, like_k])
                else:
                    or_parts.append(
                        "(title LIKE ? OR address LIKE ? OR property_type LIKE ? "
                        "OR attribute_tags LIKE ? OR signal_summary LIKE ? OR raw_text LIKE ?)"
                    )
                    params.extend([like_k] * 6)
            clauses.append("(" + " OR ".join(or_parts) + ")")

        if (safety_mode or "").strip().lower() == "safe":
            clauses.append("(signal_grade IS NULL OR signal_grade != 'C')")
            clauses.append("(fail_count IS NULL OR fail_count < 5)")

        inc_zones_list = _to_str_list(include_zones)
        if inc_zones_list:
            z_or: list[str] = []
            for zn in inc_zones_list:
                like_z = f"%{zn}%"
                if zn == "보전산지":
                    z_or.append(
                        "((prpos_area LIKE '%보전산지%' AND prpos_area NOT LIKE '%준보전산지%') "
                        "OR (REPLACE(land_use_zones, '준보전산지', '') LIKE '%보전산지%'))"
                    )
                else:
                    z_or.append("(prpos_area LIKE ? OR land_use_zones LIKE ?)")
                    params.extend([like_z, like_z])
            clauses.append("(" + " OR ".join(z_or) + ")")

        exc_zones_list = _to_str_list(exclude_zones)
        if exc_zones_list:
            # Strict honesty rule: ONLY return parcels whose official MOLIT VWorld land-use plan was ACTUALLY verified!
            clauses.append("land_use_checked = 1")
            for zn in exc_zones_list:
                like_z = f"%{zn}%"
                if zn == "보전산지":
                    clauses.append(
                        "(REPLACE(COALESCE(land_use_zones, ''), '준보전산지', '') NOT LIKE '%보전산지%' "
                        "AND REPLACE(COALESCE(prpos_area, ''), '준보전산지', '') NOT LIKE '%보전산지%')"
                    )
                else:
                    clauses.append("(COALESCE(land_use_zones, '') NOT LIKE ? AND COALESCE(prpos_area, '') NOT LIKE ?)")
                    params.extend([like_z, like_z])

        th_val = (topo_height or "").strip()
        if th_val:
            if th_val == "exclude_steep":
                clauses.append("terrain_checked = 1 AND topo_height NOT IN ('급경사', '고지') AND topo_height != ''")
            elif th_val == "평지·완경사":
                clauses.append("topo_height IN ('평지', '완경사')")
            elif th_val in ("평지", "완경사", "급경사", "고지", "저지"):
                clauses.append("topo_height = ?")
                params.append(th_val)

        tf_val = (topo_shape or "").strip()
        if tf_val:
            if tf_val == "good_shape":
                clauses.append("topo_shape IN ('정방형', '가로장방', '세로장방', '사다리형')")
            elif tf_val == "exclude_flag":
                clauses.append("terrain_checked = 1 AND topo_shape NOT IN ('자루형', '삼각형', '역삼각형') AND topo_shape != ''")
            else:
                clauses.append("topo_shape = ?")
                params.append(tf_val)

        if max_slope_deg is not None and float(max_slope_deg) > 0:
            lim_s = float(max_slope_deg)
            clauses.append(
                "(terrain_checked = 1 AND ((slope_deg IS NOT NULL AND slope_deg <= ?) "
                "OR (slope_deg IS NULL AND topo_height IN ('평지', '완경사'))))"
            )
            params.append(lim_s)
            if lim_s <= 20.0:
                clauses.append("topo_height NOT IN ('급경사', '고지')")

        order_map = {
            "grade_price": (
                "CASE signal_grade WHEN 'A' THEN 1 WHEN 'B' THEN 2 WHEN 'C' THEN 3 ELSE 4 END ASC, "
                "signal_score DESC, CASE WHEN min_price > 0 THEN 0 ELSE 1 END ASC, min_price ASC"
            ),
            "price_asc": "CASE WHEN min_price > 0 THEN 0 ELSE 1 END ASC, min_price ASC, signal_score DESC",
            "price_desc": "CASE WHEN min_price > 0 THEN 0 ELSE 1 END ASC, min_price DESC, signal_score DESC",
            "appraisal_asc": "CASE WHEN appraisal_price > 0 THEN 0 ELSE 1 END ASC, appraisal_price ASC, min_price ASC",
            "appraisal_desc": "CASE WHEN appraisal_price > 0 THEN 0 ELSE 1 END ASC, appraisal_price DESC, min_price DESC",
            "discount_desc": (
                "CASE WHEN appraisal_price > 0 AND min_price > 0 THEN 0 ELSE 1 END ASC, "
                "CASE WHEN appraisal_price > 0 AND min_price > 0 THEN (CAST(min_price AS REAL) / appraisal_price) ELSE 9.9 END ASC, "
                "min_price ASC"
            ),
            "discount_asc": (
                "CASE WHEN appraisal_price > 0 AND min_price > 0 THEN 0 ELSE 1 END ASC, "
                "CASE WHEN appraisal_price > 0 AND min_price > 0 THEN (CAST(min_price AS REAL) / appraisal_price) ELSE -1.0 END DESC, "
                "min_price DESC"
            ),
            "score_desc": "signal_score DESC, min_price ASC",
            "fail_desc": "COALESCE(fail_count, 0) DESC, CASE WHEN min_price > 0 THEN 0 ELSE 1 END ASC, min_price ASC",
            "fail_asc": "COALESCE(fail_count, 0) ASC, CASE WHEN min_price > 0 THEN 0 ELSE 1 END ASC, min_price ASC",
            "sale_date": "CASE WHEN sale_date = '' OR sale_date IS NULL THEN '9999-99-99' ELSE sale_date END ASC, min_price ASC",
            "sale_date_asc": "CASE WHEN sale_date = '' OR sale_date IS NULL THEN '9999-99-99' ELSE sale_date END ASC, min_price ASC",
            "sale_date_desc": "CASE WHEN sale_date = '' OR sale_date IS NULL THEN 1 ELSE 0 END ASC, sale_date DESC, min_price ASC",
            "area_desc": "CASE WHEN COALESCE(land_area_m2, 0) > 0 OR COALESCE(building_area_m2, 0) > 0 THEN 0 ELSE 1 END ASC, MAX(COALESCE(land_area_m2, 0), COALESCE(building_area_m2, 0)) DESC, min_price ASC",
            "area_asc": "CASE WHEN COALESCE(land_area_m2, 0) > 0 OR COALESCE(building_area_m2, 0) > 0 THEN 0 ELSE 1 END ASC, MAX(COALESCE(land_area_m2, 0), COALESCE(building_area_m2, 0)) ASC, min_price ASC",
            "views": "view_count DESC, min_price ASC",
            "recent": "updated_at DESC, id DESC",
            "closed_recent": "CASE WHEN winning_bid_price > 0 THEN 0 ELSE 1 END ASC, closed_date DESC, live_verified_at DESC, updated_at DESC, id DESC",
        }
        eff_sort_key = "closed_recent" if (only_closed and sort_by == "grade_price") else sort_by
        order_sql = order_map.get(eff_sort_key, order_map["grade_price"])
        if road_priority_order:
            order_sql = (
                "CASE road_status "
                "WHEN '접도(차량가능)' THEN 0 "
                "WHEN '세로(차량불가)' THEN 1 "
                "WHEN '정보 미기재' THEN 2 "
                "ELSE 3 END ASC, "
                + order_sql
            )

        select_cols = _LEAN_SELECT_COLS if lean else "*"
        where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""

        use_sql_paging = (
            limit is not None
            and limit > 0
            and not (near_lat is not None and near_lng is not None and near_radius_km is not None and near_radius_km > 0)
        )
        if use_sql_paging:
            if total_out is not None:
                cnt_row = conn.execute(f"SELECT COUNT(*) FROM properties{where_sql}", params).fetchone()
                total_out["total"] = int((cnt_row[0] if cnt_row else 0) or 0)
            sql = f"SELECT {select_cols} FROM properties{where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?"
            rows = conn.execute(sql, [*params, int(limit), max(0, int(offset))]).fetchall()
        else:
            sql = f"SELECT {select_cols} FROM properties{where_sql} ORDER BY {order_sql}"
            rows = conn.execute(sql, params).fetchall()

        if lean:
            results = [_deserialize_lean_row(r, include_portal_links=False) for r in rows if r is not None]
        else:
            results = [_deserialize_row(r, include_registry=False) for r in rows if r is not None]
        if near_lat is not None and near_lng is not None and near_radius_km is not None and near_radius_km > 0:
            from backend.vworld_search import haversine_km

            filtered_geo: list[dict[str, Any]] = []
            for item in results:
                d_km = haversine_km(float(near_lat), float(near_lng), float(item.get("lat") or 0), float(item.get("lng") or 0))
                if d_km <= float(near_radius_km):
                    item["distance_km"] = round(d_km, 2)
                    filtered_geo.append(item)
            filtered_geo.sort(key=lambda x: x.get("distance_km", 999.0))
            return filtered_geo
        return results
    finally:
        conn.close()


def compute_search_funnel(
    grades: list[str] | tuple[str, ...] | str | None = None,
    max_price: int | None = None,
    min_price: int | None = None,
    region: str | list[str] | tuple[str, ...] | None = None,
    sigungu: str | None = None,
    emd: str | None = None,
    source: str | None = None,
    special_right: str | list[str] | tuple[str, ...] | None = None,
    exclude_rights: list[str] | tuple[str, ...] | str | None = None,
    include_zones: list[str] | tuple[str, ...] | str | None = None,
    exclude_zones: list[str] | tuple[str, ...] | str | None = None,
    topo_height: str | None = None,
    topo_shape: str | None = None,
    max_slope_deg: float | None = None,
    property_type: str | None = None,
    property_types: list[str] | tuple[str, ...] | str | None = None,
    farmland_cert_required: bool | int | None = None,
    road_status: str | None = None,
    share_filter: str | None = None,
    min_fail_count: int | None = None,
    exact_fail_count: int | None = None,
    status: str | None = None,
    only_favorites: bool = False,
    only_real_estate: bool = True,
    only_active: bool = False,
    only_closed: bool = False,
    location_keywords: list[str] | tuple[str, ...] | None = None,
    keyword: str | None = None,
    keywords_or: list[str] | tuple[str, ...] | None = None,
    safety_mode: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Compute step-by-step filter drop-off funnel and road_status breakdown for transparent diagnostics."""
    conn = _connect(db_path)
    try:
        base_clauses: list[str] = [f"({_REAL_ESTATE_ONLY_SQL})"] if only_real_estate else []
        base_params: list[Any] = []
        base_label = "전체 부동산" if only_real_estate else "전체 물건"
        if only_closed:
            c_sql, c_params = _closed_status_sql()
            base_clauses.append(c_sql)
            base_params.extend(c_params)
            base_label = "낙찰·종결 물건"
        elif only_active and not only_favorites:
            a_sql, a_params = _active_status_sql()
            base_clauses.append(a_sql)
            base_params.extend(a_params)
            base_label = "진행중 부동산" if only_real_estate else "진행중 물건"
        base_where = (" WHERE " + " AND ".join(base_clauses)) if base_clauses else ""
        total = int(conn.execute(f"SELECT COUNT(*) FROM properties{base_where}", base_params).fetchone()[0])
        steps: list[dict[str, Any]] = [{"label": base_label, "count": total}]
        acc_clauses: list[str] = list(base_clauses)
        acc_params: list[Any] = list(base_params)

        def _push_step(label: str, clause: str, c_params: list[Any]) -> int:
            acc_clauses.append(clause)
            acc_params.extend(c_params)
            cnt = int(
                conn.execute(
                    "SELECT COUNT(*) FROM properties WHERE " + " AND ".join(acc_clauses),
                    acc_params,
                ).fetchone()[0]
            )
            steps.append({"label": label, "count": cnt})
            return cnt

        if max_price is not None:
            eok = max_price / 100_000_000
            p_lbl = f"{int(eok)}억 이하" if max_price % 100_000_000 == 0 else f"{max_price // 10_000:,}만원 이하"
            _push_step(p_lbl, "min_price <= ?", [int(max_price)])
        if min_price is not None:
            eok = min_price / 100_000_000
            p_lbl = f"{int(eok)}억 이상" if min_price % 100_000_000 == 0 else f"{min_price // 10_000:,}만원 이상"
            _push_step(p_lbl, "min_price >= ?", [int(min_price)])

        region_list = _to_str_list(region)
        if region_list:
            sub_clauses: list[str] = []
            r_params: list[Any] = []
            for r in region_list:
                sub_clauses.append("(region = ? OR region LIKE ?)")
                r_params.extend([r, f"{r}%"])
            _push_step(f"지역: {','.join(region_list)}", "(" + " OR ".join(sub_clauses) + ")", r_params)

        combined_types: list[str] = []
        for pt in _to_str_list(property_type) + _to_str_list(property_types):
            if pt not in combined_types:
                combined_types.append(pt)
        if combined_types:
            pt_clauses: list[str] = []
            pt_params: list[Any] = []
            for pt in combined_types:
                c_sql, c_p = _build_property_type_clause(pt)
                pt_clauses.append(c_sql)
                pt_params.extend(c_p)
            _push_step(f"물건: {','.join(combined_types)}", "(" + " OR ".join(pt_clauses) + ")", pt_params)

        if share_filter == "exclude_share":
            _push_step("지분 제외", "is_share = 0", [])
        elif share_filter == "share_only":
            _push_step("지분 물건만", "is_share = 1", [])

        if farmland_cert_required is False or farmland_cert_required == 0:
            _push_step("농취증 불요", "farmland_cert_required = 0", [])
        elif farmland_cert_required is True or farmland_cert_required == 1:
            _push_step("농취증 필요", "farmland_cert_required = 1", [])

        for sr in _to_str_list(special_right):
            _push_step(f"특수권리: {sr}", "special_rights LIKE ?", [f'%"{sr}"%'])

        for er in _to_str_list(exclude_rights):
            if er == "지분" and share_filter == "exclude_share":
                continue
            _push_step(f"{er} 제외", "special_rights NOT LIKE ?", [f'%"{er}"%'])

        if source and source.strip() and source.strip() != "전체":
            src_clean = source.strip()
            if src_clean in ("파산재산", "파산자재산"):
                _push_step("출처: 파산재산", "source IN ('파산재산', '파산자재산')", [])
            else:
                _push_step(f"출처: {src_clean}", "source = ?", [src_clean])

        if status and status.strip() and status.strip() != "전체":
            _push_step(f"상태: {status.strip()}", "status = ?", [status.strip()])

        if only_favorites:
            _push_step("관심물건", "is_favorite = 1", [])

        if exact_fail_count is not None:
            _push_step(f"유찰 {exact_fail_count}회", "fail_count = ?", [int(exact_fail_count)])
        elif min_fail_count is not None:
            _push_step(f"유찰 {min_fail_count}회 이상", "fail_count >= ?", [int(min_fail_count)])

        if grades:
            grade_list = [g.strip() for g in _to_str_list(grades)]
            if grade_list:
                placeholders = ",".join("?" for _ in grade_list)
                _push_step(f"등급: {','.join(grade_list)}", f"signal_grade IN ({placeholders})", grade_list)

        # Before applying road_status, capture exact road_status breakdown of matched subset!
        road_breakdown = {
            "접도(차량가능)": 0,
            "세로(차량불가)": 0,
            "맹지": 0,
            "정보 미기재": 0,
        }
        where_before_road = (" WHERE " + " AND ".join(acc_clauses)) if acc_clauses else ""
        for rrow in conn.execute(
            f"SELECT road_status, COUNT(*) AS cnt FROM properties{where_before_road} GROUP BY road_status",
            acc_params,
        ):
            r_key = rrow["road_status"] or "정보 미기재"
            road_breakdown[r_key] = road_breakdown.get(r_key, 0) + int(rrow["cnt"])

        eff_road = (road_status or "").strip()
        if eff_road in ("접도(차량가능)", "접도 확인", "confirmed"):
            _push_step("도로: 접도(차량가능)", "road_status = '접도(차량가능)'", [])
        elif eff_road in ("세로(차량불가)", "narrow_no_car"):
            _push_step("도로: 세로(차량불가)", "road_status = '세로(차량불가)'", [])
        elif eff_road in ("접도 전체", "any_road"):
            _push_step("도로: 접도 전체", "road_status IN ('접도(차량가능)', '세로(차량불가)')", [])
        elif eff_road in ("맹지", "blind"):
            _push_step("도로: 맹지", "road_status = '맹지'", [])
        elif eff_road in ("정보 미기재", "unknown"):
            _push_step("도로: 정보 미기재", "road_status = '정보 미기재'", [])
        elif eff_road in ("exclude_blind", "맹지제외"):
            _push_step("도로: 맹지 제외(미기재 포함)", "road_status != '맹지'", [])

        loc_list_f = [str(x).strip() for x in (location_keywords or []) if str(x).strip()]
        if loc_list_f:
            for loc in loc_list_f:
                loc_like = f"%{loc}%"
                _push_step(
                    f"세부지역: {loc}",
                    "(address LIKE ? OR title LIKE ? OR redev_zone_name LIKE ? OR court_name LIKE ?)",
                    [loc_like] * 4,
                )

        if keyword and keyword.strip():
            kw = f"%{keyword.strip()}%"
            _push_step(
                f"키워드: {keyword.strip()}",
                "(case_number LIKE ? OR title LIKE ? OR address LIKE ? OR region LIKE ? "
                "OR property_type LIKE ? OR court_name LIKE ? OR attribute_tags LIKE ? "
                "OR signal_summary LIKE ? OR raw_text LIKE ?)",
                [kw] * 9,
            )

        kw_or_list = [str(k).strip() for k in (keywords_or or []) if str(k).strip()]
        if kw_or_list:
            or_parts_f: list[str] = []
            or_params_f: list[Any] = []
            for k in kw_or_list:
                like_k = f"%{k}%"
                or_parts_f.append(
                    "(title LIKE ? OR address LIKE ? OR property_type LIKE ? "
                    "OR attribute_tags LIKE ? OR signal_summary LIKE ? OR raw_text LIKE ?)"
                )
                or_params_f.extend([like_k] * 6)
            kw_label = f"키워드({'·'.join(kw_or_list[:3])}{' 등' if len(kw_or_list) > 3 else ''})"
            _push_step(kw_label, "(" + " OR ".join(or_parts_f) + ")", or_params_f)

        pre_safety_count = steps[-1]["count"] if steps else total
        eff_safety = (safety_mode or "").strip().lower()
        if eff_safety == "safe":
            _push_step("고위험·다수유찰(5회↑) 제외", "((signal_grade IS NULL OR signal_grade != 'C') AND (fail_count IS NULL OR fail_count < 5))", [])

        return {
            "steps": steps,
            "safety_mode": eff_safety or "all",
            "pre_safety_count": pre_safety_count,
            "road_breakdown": road_breakdown,
            "road_unknown_count": road_breakdown.get("정보 미기재", 0),
            "road_confirmed_count": road_breakdown.get("접도(차량가능)", 0),
            "road_narrow_count": road_breakdown.get("세로(차량불가)", 0),
            "road_blind_count": road_breakdown.get("맹지", 0),
        }
    finally:
        conn.close()


def has_case_number(case_number: str, db_path: str | Path | None = None) -> bool:
    """Fast check whether a case_number already exists (for incremental sync)."""
    if not case_number:
        return False
    conn = _connect(db_path)
    try:
        row = conn.execute(
            "SELECT 1 FROM properties WHERE case_number = ? LIMIT 1",
            (str(case_number).strip(),),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def upsert_or_merge_bankruptcy_property(
    prop: dict[str, Any],
    onbid_ref_no: str = "",
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Insert a court bankruptcy notice or merge into an existing Onbid row if same case/onbid/address."""
    conn = _connect(db_path)
    matched_row = None
    try:
        # 1. Match by Onbid management number if mentioned in court notice
        if onbid_ref_no:
            matched_row = conn.execute(
                "SELECT * FROM properties WHERE case_number LIKE ? OR raw_text LIKE ? LIMIT 1",
                (f"%{onbid_ref_no}%", f"%{onbid_ref_no}%"),
            ).fetchone()
        # 2. Match by normalized address (only for real detailed addresses >= 10 chars with digits)
        addr = str(prop.get("address") or "").strip()
        if matched_row is None and len(addr) >= 10 and any(ch.isdigit() for ch in addr):
            core_addr = " ".join(addr.split()[:4])
            if len(core_addr) >= 8:
                matched_row = conn.execute(
                    "SELECT * FROM properties WHERE source = '온비드공매' AND address LIKE ? LIMIT 1",
                    (f"%{core_addr}%",),
                ).fetchone()
    finally:
        conn.close()

    if matched_row is not None:
        existing = _deserialize_row(matched_row, include_registry=False) or {}
        merged_tags = list(existing.get("attribute_tags") or [])
        for t in ("법원 파산공고 + 온비드 연동", *(prop.get("attribute_tags") or [])):
            if t and t not in merged_tags:
                merged_tags.append(t)
        merged_docs = list(existing.get("documents") or [])
        existing_urls = {d.get("url") for d in merged_docs if isinstance(d, dict)}
        for d in (prop.get("documents") or []):
            if isinstance(d, dict) and d.get("url") and d["url"] not in existing_urls:
                merged_docs.append(d)
                existing_urls.add(d["url"])
        merged_raw = (existing.get("raw_text") or "") + "\n\n[법원 회생·파산 공고 병합]\n" + (prop.get("raw_text") or "")
        updated_prop = {
            **existing,
            "source": "파산재산",
            "merged_sources": "법원 파산공고 + 온비드 연동",
            "notice_url": prop.get("notice_url") or existing.get("notice_url") or "",
            "attribute_tags": merged_tags,
            "documents": merged_docs,
            "raw_text": merged_raw,
        }
        saved = upsert_property(updated_prop, db_path=db_path)
        return {"action": "merged", "property": saved}

    saved = upsert_property(prop, db_path=db_path)
    return {"action": "inserted", "property": saved}


def get_property(prop_id: int, db_path: str | Path | None = None) -> dict[str, Any] | None:
    """Fetch a single property by primary key id."""
    conn = _connect(db_path)
    try:
        row = conn.execute("SELECT * FROM properties WHERE id = ?", (int(prop_id),)).fetchone()
        return _deserialize_row(row)
    finally:
        conn.close()


def toggle_favorite(prop_id: int, db_path: str | Path | None = None) -> dict[str, Any] | None:
    """Toggle is_favorite (0 <-> 1) for a property and return the updated record."""
    now = _now_iso()
    conn = _connect(db_path)
    try:
        cur = conn.execute(
            """
            UPDATE properties
               SET is_favorite = CASE WHEN is_favorite = 1 THEN 0 ELSE 1 END,
                   updated_at = ?
             WHERE id = ?
            """,
            (now, int(prop_id)),
        )
        conn.commit()
        if cur.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM properties WHERE id = ?", (int(prop_id),)).fetchone()
        return _deserialize_row(row)
    finally:
        conn.close()


def increment_view_count(prop_id: int, db_path: str | Path | None = None) -> int | None:
    """Increment view_count by 1 for a property and return the new count (or None if missing)."""
    conn = _connect(db_path)
    try:
        cur = conn.execute(
            "UPDATE properties SET view_count = COALESCE(view_count, 0) + 1 WHERE id = ?",
            (int(prop_id),),
        )
        conn.commit()
        if cur.rowcount == 0:
            return None
        row = conn.execute(
            "SELECT view_count FROM properties WHERE id = ?",
            (int(prop_id),),
        ).fetchone()
        return int(row["view_count"]) if row is not None else None
    finally:
        conn.close()


def get_calendar_summary(
    year: int,
    month: int,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Return auction schedule counts grouped by day, court, and region for a given month."""
    y = int(year)
    m = int(month)
    prefix = f"{y:04d}-{m:02d}-"
    conn = _connect(db_path)
    try:
        a_sql, a_params = _active_status_sql()
        rows = conn.execute(
            f"""
            SELECT sale_date, court_name, region
              FROM properties
             WHERE sale_date LIKE ?
               AND ({_REAL_ESTATE_ONLY_SQL})
               AND {a_sql}
             ORDER BY sale_date ASC
            """,
            (f"{prefix}%", *a_params),
        ).fetchall()

        days: dict[str, dict[str, Any]] = {}
        courts_total: dict[str, int] = {}
        regions_total: dict[str, int] = {}

        for row in rows:
            sd = (row["sale_date"] or "").strip()
            if not sd:
                continue
            court = (row["court_name"] or "기타").strip() or "기타"
            reg = (row["region"] or "기타").strip() or "기타"

            day_entry = days.setdefault(sd, {"total": 0, "courts": {}, "regions": {}})
            day_entry["total"] += 1
            day_entry["courts"][court] = day_entry["courts"].get(court, 0) + 1
            day_entry["regions"][reg] = day_entry["regions"].get(reg, 0) + 1

            courts_total[court] = courts_total.get(court, 0) + 1
            regions_total[reg] = regions_total.get(reg, 0) + 1

        return {
            "year": y,
            "month": m,
            "days": days,
            "courts_total": courts_total,
            "regions_total": regions_total,
        }
    finally:
        conn.close()


def update_checklist(
    prop_id: int,
    checklist: list[dict[str, Any]],
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Update checklist JSON for a property and return the updated record."""
    now = _now_iso()
    conn = _connect(db_path)
    try:
        cur = conn.execute(
            "UPDATE properties SET checklist = ?, updated_at = ? WHERE id = ?",
            (_serialize_json(checklist), now, int(prop_id)),
        )
        conn.commit()
        if cur.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM properties WHERE id = ?", (int(prop_id),)).fetchone()
        return _deserialize_row(row)
    finally:
        conn.close()


def add_property_photos(
    prop_id: int,
    photo_urls: list[str],
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Append unique photo_urls to a property's photos JSON list and return the updated record."""
    now = _now_iso()
    conn = _connect(db_path)
    try:
        row = conn.execute("SELECT * FROM properties WHERE id = ?", (int(prop_id),)).fetchone()
        if row is None:
            return None
        existing_data = _deserialize_row(row) or {}
        existing_photos = existing_data.get("photos")
        merged: list[str] = (
            [str(u).strip() for u in existing_photos if str(u).strip()]
            if isinstance(existing_photos, list)
            else []
        )
        for url in photo_urls or []:
            cleaned = str(url).strip()
            if cleaned and cleaned not in merged:
                merged.append(cleaned)

        conn.execute(
            "UPDATE properties SET photos = ?, updated_at = ? WHERE id = ?",
            (_serialize_json(merged), now, int(prop_id)),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM properties WHERE id = ?", (int(prop_id),)).fetchone()
        return _deserialize_row(updated)
    finally:
        conn.close()


def add_property_document(
    prop_id: int,
    doc_entry: dict[str, Any],
    db_path: str | Path | None = None,
) -> dict[str, Any] | None:
    """Append or deduplicate (by url) a document entry on a property and return the updated record."""
    now = _now_iso()
    conn = _connect(db_path)
    try:
        row = conn.execute("SELECT * FROM properties WHERE id = ?", (int(prop_id),)).fetchone()
        if row is None:
            return None
        existing_data = _deserialize_row(row) or {}
        existing_docs = existing_data.get("documents")
        merged: list[dict[str, str]] = []
        if isinstance(existing_docs, list):
            for item in existing_docs:
                if isinstance(item, dict) and str(item.get("url") or "").strip():
                    merged.append(
                        {
                            "doc_type": str(item.get("doc_type") or "기타문서").strip() or "기타문서",
                            "filename": str(item.get("filename") or "").strip(),
                            "url": str(item.get("url") or "").strip(),
                            "uploaded_at": str(item.get("uploaded_at") or now).strip() or now,
                        }
                    )

        if isinstance(doc_entry, dict):
            new_url = str(doc_entry.get("url") or "").strip()
            if new_url:
                normalized_entry = {
                    "doc_type": str(doc_entry.get("doc_type") or "기타문서").strip() or "기타문서",
                    "filename": str(doc_entry.get("filename") or "").strip(),
                    "url": new_url,
                    "uploaded_at": str(doc_entry.get("uploaded_at") or now).strip() or now,
                }
                replaced = False
                for idx, existing_item in enumerate(merged):
                    if existing_item["url"] == new_url:
                        merged[idx] = normalized_entry
                        replaced = True
                        break
                if not replaced:
                    merged.append(normalized_entry)

        conn.execute(
            "UPDATE properties SET documents = ?, updated_at = ? WHERE id = ?",
            (_serialize_json(merged), now, int(prop_id)),
        )
        conn.commit()
        updated = conn.execute("SELECT * FROM properties WHERE id = ?", (int(prop_id),)).fetchone()
        return _deserialize_row(updated)
    finally:
        conn.close()


def delete_property(prop_id: int, db_path: str | Path | None = None) -> bool:
    """Delete a property by id. Returns True if a row was deleted."""
    conn = _connect(db_path)
    try:
        cur = conn.execute("DELETE FROM properties WHERE id = ?", (int(prop_id),))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def get_filter_metadata(db_path: str | Path | None = None) -> dict[str, Any]:
    """Return real 3-level region hierarchy (시도->시군구->읍면동) and real court list from DB."""
    from collections import defaultdict

    conn = _connect(db_path)
    try:
        rows = conn.execute(
            f"""
            SELECT region, address, court_name, source
              FROM properties
             WHERE ({_REAL_ESTATE_ONLY_SQL})
            """
        ).fetchall()
    finally:
        conn.close()

    region_order = [
        "서울", "경기", "인천", "부산", "대전", "대구", "울산", "세종",
        "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주", "광주",
    ]
    # Keep 광주 right after 대전/대구
    region_order = [
        "서울", "경기", "인천", "부산", "대구", "대전", "광주", "울산", "세종",
        "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주",
    ]
    sgg_map: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    court_counts: dict[str, int] = defaultdict(int)
    region_counts: dict[str, int] = defaultdict(int)

    for r in rows:
        reg = str(r["region"] or "").strip()
        addr = str(r["address"] or "").strip()
        court = str(r["court_name"] or "").strip()
        src = str(r["source"] or "").strip()

        if reg:
            region_counts[reg] += 1
        if court:
            base_c = re.sub(r"\s*경매\d+계.*$", "", court).strip()
            if "법원" in base_c or "지원" in base_c:
                court_counts[base_c] += 1
        elif src == "온비드공매":
            court_counts["온비드(캠코 공매)"] += 1

        if reg and addr:
            toks = addr.split()
            sgg = ""
            emd = ""
            for i, tok in enumerate(toks[1:5], start=1):
                if not sgg and re.search(r"(?:시|군|구)$", tok) and 2 <= len(tok) <= 6:
                    sgg = tok
                    if tok.endswith("시") and i + 1 < len(toks) and toks[i + 1].endswith("구") and len(toks[i + 1]) <= 5:
                        sgg = f"{tok} {toks[i + 1]}"
                elif sgg and not emd and re.search(r"(?:읍|면|동\d*가?|가)$", tok) and 2 <= len(tok) <= 7:
                    emd = tok
            if sgg:
                if emd:
                    sgg_map[reg][sgg].add(emd)
                else:
                    sgg_map[reg][sgg]

    regions_out: list[dict[str, Any]] = []
    for reg in region_order:
        sggs = sgg_map.get(reg, {})
        sgg_list = [
            {"name": sg, "emds": sorted(emds)}
            for sg, emds in sorted(sggs.items())
        ]
        regions_out.append({
            "name": reg,
            "count": region_counts.get(reg, 0),
            "sigungus": sgg_list,
        })

    courts_out = [
        {"name": cname, "count": cnt}
        for cname, cnt in sorted(court_counts.items(), key=lambda x: (-x[1], x[0]))
    ]
    return {
        "regions": regions_out,
        "courts": courts_out,
    }


def get_stats(db_path: str | Path | None = None) -> dict[str, Any]:
    """Return aggregate statistics for dashboard cards and filter badges (active real estate + closed_total)."""
    conn = _connect(db_path)
    try:
        a_sql, a_params = _active_status_sql()
        c_sql, c_params = _closed_status_sql()
        re_active_w = f"WHERE ({_REAL_ESTATE_ONLY_SQL}) AND {a_sql}"
        re_closed_w = f"WHERE ({_REAL_ESTATE_ONLY_SQL}) AND {c_sql}"

        total = conn.execute(f"SELECT COUNT(*) FROM properties {re_active_w}", a_params).fetchone()[0]
        closed_total = conn.execute(f"SELECT COUNT(*) FROM properties {re_closed_w}", c_params).fetchone()[0]
        by_grade = {"A": 0, "B": 0, "C": 0, "미분석": 0}
        for row in conn.execute(
            f"SELECT signal_grade, COUNT(*) AS cnt FROM properties {re_active_w} GROUP BY signal_grade",
            a_params,
        ):
            by_grade[row["signal_grade"]] = row["cnt"]

        by_road_status = {
            "접도(차량가능)": 0,
            "세로(차량불가)": 0,
            "맹지": 0,
            "정보 미기재": 0,
        }
        try:
            for row in conn.execute(
                f"SELECT road_status, COUNT(*) AS cnt FROM properties {re_active_w} GROUP BY road_status",
                a_params,
            ):
                r_key = row["road_status"] or "정보 미기재"
                by_road_status[r_key] = by_road_status.get(r_key, 0) + int(row["cnt"])
        except sqlite3.OperationalError:
            pass

        by_source: dict[str, int] = {}
        for row in conn.execute(
            f"SELECT source, COUNT(*) AS cnt FROM properties {re_active_w} GROUP BY source",
            a_params,
        ):
            by_source[row["source"]] = row["cnt"]

        by_region: dict[str, int] = {}
        for row in conn.execute(
            f"SELECT region, COUNT(*) AS cnt FROM properties {re_active_w} GROUP BY region ORDER BY cnt DESC",
            a_params,
        ):
            by_region[row["region"]] = row["cnt"]

        by_special_right: dict[str, int] = {}
        for row in conn.execute(f"SELECT special_rights FROM properties {re_active_w}", a_params):
            try:
                rights = json.loads(row["special_rights"] or "[]")
            except json.JSONDecodeError:
                rights = []
            for r in rights:
                by_special_right[r] = by_special_right.get(r, 0) + 1

        price_row = conn.execute(
            f"SELECT AVG(min_price) AS avg_p, MIN(min_price) AS min_p, MAX(min_price) AS max_p FROM properties {re_active_w}",
            a_params,
        ).fetchone()

        return {
            "total": total,
            "active_total": total,
            "closed_total": closed_total,
            "all_real_estate_total": total + closed_total,
            "by_grade": by_grade,
            "by_road_status": by_road_status,
            "by_source": by_source,
            "by_region": by_region,
            "by_special_right": by_special_right,
            "avg_min_price": int(price_row["avg_p"] or 0),
            "min_price_floor": int(price_row["min_p"] or 0),
            "max_price_ceiling": int(price_row["max_p"] or 0),
        }
    finally:
        conn.close()


def get_redev_summary(
    region: str | None = None,
    source: str | None = None,
    project_type: str | None = None,
    stage: str | None = None,
    only_with_items: bool = False,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Return redevelopment/MoaTown zones enriched with matched auction/onbid items and district totals."""
    eff_region = (region or "").strip()
    if eff_region in ("전체", "all"):
        eff_region = ""
    eff_source = (source or "").strip()
    if eff_source in ("전체", "all"):
        eff_source = ""
    eff_project_type = (project_type or "").strip()
    if eff_project_type in ("전체", "all"):
        eff_project_type = ""
    eff_stage = (stage or "").strip()
    if eff_stage in ("전체", "all"):
        eff_stage = ""

    a_sql, a_params = _active_status_sql()
    clauses = ["redev_zone_id != ''", f"({_REAL_ESTATE_ONLY_SQL})", a_sql]
    params: list[Any] = list(a_params)
    if eff_region:
        clauses.append("(region = ? OR region LIKE ?)")
        params.extend([eff_region, f"{eff_region}%"])
    if eff_source:
        clauses.append("source = ?")
        params.append(eff_source)
    if eff_project_type:
        clauses.append("redev_project_type = ?")
        params.append(eff_project_type)
    if eff_stage:
        clauses.append("redev_stage = ?")
        params.append(eff_stage)

    sql = (
        "SELECT * FROM properties WHERE "
        + " AND ".join(clauses)
        + " ORDER BY CASE signal_grade WHEN 'A' THEN 1 WHEN 'B' THEN 2 ELSE 3 END ASC, "
        + "signal_score DESC, min_price ASC"
    )

    conn = _connect(db_path)
    try:
        rows = conn.execute(sql, params).fetchall()
        matched_items = [_deserialize_row(r, include_registry=False) for r in rows if r is not None]
    finally:
        conn.close()

    items_by_zone: dict[str, list[dict[str, Any]]] = {}
    for item in matched_items:
        zid = str(item.get("redev_zone_id") or "").strip()
        if zid:
            items_by_zone.setdefault(zid, []).append(item)

    zones_out: list[dict[str, Any]] = []
    district_map: dict[tuple[str, str], dict[str, Any]] = {}

    for z in REDEV_ZONES:
        if eff_region and z["region"] != eff_region and not z["region"].startswith(eff_region):
            continue
        if eff_project_type and z["project_type"] != eff_project_type:
            continue
        if eff_stage and z["stage"] != eff_stage:
            continue

        z_items = items_by_zone.get(z["id"], [])
        if only_with_items and not z_items:
            continue

        grade_a_cnt = sum(1 for it in z_items if str(it.get("signal_grade") or "").upper() == "A")
        min_floor = min((int(it.get("min_price") or 0) for it in z_items), default=0)

        zone_entry = {
            **z,
            "item_count": len(z_items),
            "grade_a_count": grade_a_cnt,
            "min_price_floor": min_floor,
            "items": z_items,
        }
        zones_out.append(zone_entry)

        dkey = (str(z["region"]), str(z["district"]))
        d_entry = district_map.setdefault(
            dkey,
            {
                "region": z["region"],
                "district": z["district"],
                "zone_count": 0,
                "item_count": 0,
            },
        )
        d_entry["zone_count"] += 1
        d_entry["item_count"] += len(z_items)

    zones_out.sort(key=lambda z: (-int(z["item_count"]), -int(z["stage_step"]), z["name"]))
    districts_out = sorted(
        district_map.values(),
        key=lambda d: (-int(d["item_count"]), -int(d["zone_count"]), d["region"], d["district"]),
    )

    return {
        "zones": zones_out,
        "districts": districts_out,
        "total_items": len(matched_items),
        "items": matched_items,
    }


def get_setting(key: str, default: str = "", db_path: str | Path | None = None) -> str:
    """Get an application setting value by key."""
    conn = _connect(db_path)
    try:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?",
            (str(key),),
        ).fetchone()
        return row["value"] if row is not None else default
    finally:
        conn.close()


def set_setting(key: str, value: str, db_path: str | Path | None = None) -> None:
    """Upsert an application setting value."""
    conn = _connect(db_path)
    try:
        conn.execute(
            """
            INSERT INTO app_settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (str(key), str(value)),
        )
        conn.commit()
    finally:
        conn.close()


def refresh_expired_statuses(db_path: str | Path | None = None) -> int:
    """Mark expired sale_date / bid_close_at / closed-status rows cleanly (never deletes user data)."""
    today_iso = datetime.now().strftime("%Y-%m-%d")
    now_ymdh = datetime.now().strftime("%Y-%m-%d %H:%M")
    conn = _connect(db_path)
    try:
        total_updated = 0
        # 1. Exact bid_close_at (YYYY-MM-DD HH:MM) strictly in the past
        c1 = conn.execute(
            """
            UPDATE properties
               SET status = '입찰마감/종결'
             WHERE bid_close_at IS NOT NULL
               AND LENGTH(TRIM(bid_close_at)) >= 16
               AND SUBSTR(TRIM(bid_close_at), 1, 16) < ?
               AND status NOT LIKE '%마감%'
               AND status NOT LIKE '%낙찰%'
               AND status NOT LIKE '%종결%'
               AND status NOT LIKE '%목록제외%'
            """,
            (now_ymdh,),
        )
        total_updated += int(c1.rowcount or 0)

        # 2. sale_date (YYYY-MM-DD) strictly earlier than today
        c2 = conn.execute(
            """
            UPDATE properties
               SET status = '기일경과'
             WHERE sale_date IS NOT NULL
               AND LENGTH(TRIM(sale_date)) = 10
               AND SUBSTR(TRIM(sale_date), 5, 1) = '-'
               AND TRIM(sale_date) < ?
               AND status NOT LIKE '%기일경과%'
               AND status NOT LIKE '%마감%'
               AND status NOT LIKE '%낙찰%'
               AND status NOT LIKE '%종결%'
               AND status NOT LIKE '%목록제외%'
            """,
            (today_iso,),
        )
        total_updated += int(c2.rowcount or 0)

        # 3. Parse Onbid raw_text exact bid closing timestamp ("입찰기간: YYYYMMDDHHMM ~ YYYYMMDDHHMM")
        onbid_rows = conn.execute(
            """
            SELECT id, raw_text, status, bid_close_at
              FROM properties
             WHERE source = '온비드공매'
               AND (bid_close_at IS NULL OR bid_close_at = '')
               AND raw_text LIKE '%입찰기간:%'
            """
        ).fetchall()
        import re as _re
        for r in onbid_rows:
            m = _re.search(r"입찰기간:\s*\d{8,14}\s*~\s*(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})", str(r["raw_text"] or ""))
            if not m:
                continue
            close_str = f"{m.group(1)}-{m.group(2)}-{m.group(3)} {m.group(4)}:{m.group(5)}"
            new_st = r["status"]
            if close_str < now_ymdh and not any(k in str(new_st or "") for k in ("마감", "낙찰", "종결", "목록제외")):
                new_st = "입찰마감/종결"
                total_updated += 1
            conn.execute(
                "UPDATE properties SET bid_close_at = ?, status = ? WHERE id = ?",
                (close_str, new_st, r["id"]),
            )

        conn.commit()
        return total_updated
    finally:
        conn.close()


def lightweight_update_listing(
    case_number: str,
    *,
    min_price: int | None = None,
    appraisal_price: int | None = None,
    fail_count: int | None = None,
    sale_date: str | None = None,
    status: str | None = None,
    bid_close_at: str | None = None,
    last_seen_at: str | None = None,
    court_meta_json: dict[str, Any] | str | None = None,
    db_path: str | Path | None = None,
) -> bool:
    """Zero-extra-network lightweight UPSERT for existing listings (preserves PDFs/photos/favorites)."""
    now = _now_iso()
    seen_ts = last_seen_at or now
    sets: list[str] = ["last_seen_at = ?", "updated_at = ?"]
    params: list[Any] = [seen_ts, now]

    if min_price is not None and min_price > 0:
        sets.append("min_price = ?")
        params.append(int(min_price))
    if appraisal_price is not None and appraisal_price > 0:
        sets.append("appraisal_price = ?")
        params.append(int(appraisal_price))
    if fail_count is not None:
        sets.append("fail_count = ?")
        params.append(int(fail_count))
    if sale_date:
        sets.append("sale_date = ?")
        params.append(str(sale_date).strip())
    if status:
        sets.append("status = ?")
        params.append(str(status).strip())
    if bid_close_at:
        sets.append("bid_close_at = ?")
        params.append(str(bid_close_at).strip())
    if court_meta_json is not None:
        cm_str = json.dumps(court_meta_json, ensure_ascii=False) if isinstance(court_meta_json, dict) else str(court_meta_json)
        if cm_str and cm_str != "{}":
            sets.append("court_meta_json = CASE WHEN court_meta_json = '{}' OR court_meta_json = '' THEN ? ELSE court_meta_json END")
            params.append(cm_str)

    params.append(case_number)
    conn = _connect(db_path)
    try:
        cur = conn.execute(f"UPDATE properties SET {', '.join(sets)} WHERE case_number = ?", params)
        conn.commit()
        return (cur.rowcount or 0) > 0
    finally:
        conn.close()


def sweep_unseen_court_listings(
    court_name: str,
    sweep_started_at: str,
    db_path: str | Path | None = None,
) -> int:
    """Safe Sweep: ONLY called after a single court completes 100% (page 1..last, 0 errors).

    Marks unseen active rows for this court as '목록제외(낙찰·취하·기일변경)' while preserving
    all local PDFs, photos, and favorites.
    """
    if not court_name or not sweep_started_at:
        return 0
    conn = _connect(db_path)
    try:
        cur = conn.execute(
            """
            UPDATE properties
               SET status = '목록제외(낙찰·취하·기일변경)',
                   updated_at = ?
             WHERE source = '대법원경매'
               AND court_name LIKE ?
               AND (last_seen_at IS NULL OR last_seen_at = '' OR last_seen_at < ?)
               AND status NOT LIKE '%낙찰%'
               AND status NOT LIKE '%종결%'
               AND status NOT LIKE '%취하%'
               AND status NOT LIKE '%목록제외%'
               AND status NOT LIKE '%기일경과%'
            """,
            (_now_iso(), f"{court_name.strip()}%", sweep_started_at),
        )
        conn.commit()
        return int(cur.rowcount or 0)
    finally:
        conn.close()


def sweep_unseen_onbid_listings(
    sweep_started_at: str,
    db_path: str | Path | None = None,
) -> int:
    """Safe Sweep for Onbid: ONLY called after full Onbid sync finishes cleanly with 0 errors."""
    if not sweep_started_at:
        return 0
    conn = _connect(db_path)
    try:
        cur = conn.execute(
            """
            UPDATE properties
               SET status = '입찰마감/종결',
                   updated_at = ?
             WHERE source = '온비드공매'
               AND (last_seen_at IS NULL OR last_seen_at = '' OR last_seen_at < ?)
               AND status NOT LIKE '%낙찰%'
               AND status NOT LIKE '%종결%'
               AND status NOT LIKE '%마감%'
               AND status NOT LIKE '%목록제외%'
            """,
            (_now_iso(), sweep_started_at),
        )
        conn.commit()
        return int(cur.rowcount or 0)
    finally:
        conn.close()
