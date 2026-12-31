"""Korean 19-digit PNU (Parcel Number Unique) resolver and direct portal deep-link builder."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

# Official 10-digit Korean 법정동코드 (BJD codes)
# Keys use normalized short region names ("서울", "인천", "경기", "부산", "충남", "강원", "제주", etc.)
_BJD_CODES: dict[str, str] = {
    # 서울특별시
    "서울 강서구 화곡동": "1150010300",
    "서울 강서구 등촌동": "1150010200",
    "서울 강서구 염창동": "1150010100",
    "서울 강서구 방화동": "1150010900",
    "서울 강서구 마곡동": "1150010500",
    "서울 관악구 봉천동": "1162010100",
    "서울 관악구 신림동": "1162010200",
    "서울 관악구 남현동": "1162010300",
    "서울 성동구 성수동1가": "1120011400",
    "서울 성동구 성수동2가": "1120011500",
    "서울 성동구 성수동": "1120011400",
    "서울 성동구 행당동": "1120010700",
    "서울 성동구 금호동": "1120010900",
    "서울 성동구 옥수동": "1120011300",
    "서울 송파구 잠실동": "1171010100",
    "서울 송파구 신천동": "1171010200",
    "서울 송파구 송파동": "1171010400",
    "서울 송파구 가락동": "1171010700",
    "서울 송파구 문정동": "1171010800",
    "서울 구로구 개봉동": "1153010700",
    "서울 구로구 구로동": "1153010200",
    "서울 구로구 신도림동": "1153010100",
    "서울 구로구 고척동": "1153010600",
    "서울 구로구 오류동": "1153010800",
    "서울 양천구 신월동": "1147010300",
    "서울 양천구 목동": "1147010200",
    "서울 양천구 신정동": "1147010100",
    "서울 강남구 역삼동": "1168010100",
    "서울 강남구 대치동": "1168010600",
    "서울 강남구 삼성동": "1168010500",
    "서울 강남구 논현동": "1168010800",
    "서울 강남구 청담동": "1168010400",
    "서울 강남구 개포동": "1168010300",
    "서울 강남구 압구정동": "1168011000",
    "서울 서초구 서초동": "1165010800",
    "서울 서초구 반포동": "1165010700",
    "서울 서초구 잠원동": "1165010600",
    "서울 서초구 방배동": "1165010100",
    "서울 마포구 아현동": "1144010100",
    "서울 마포구 성산동": "1144012500",
    "서울 마포구 공덕동": "1144010200",
    "서울 마포구 상암동": "1144012700",
    "서울 마포구 합정동": "1144012200",
    "서울 마포구 망원동": "1144012300",
    "서울 강북구 미아동": "1130510100",
    "서울 강북구 번동": "1130510200",
    "서울 강북구 수유동": "1130510300",
    "서울 은평구 응암동": "1138010700",
    "서울 은평구 불광동": "1138010300",
    "서울 은평구 대조동": "1138010600",
    "서울 은평구 녹번동": "1138010200",
    "서울 용산구 한남동": "1117013100",
    "서울 용산구 이촌동": "1117012900",
    "서울 영등포구 여의도동": "1156011000",
    "서울 영등포구 신길동": "1156013200",
    "서울 동작구 노량진동": "1159010100",
    "서울 동작구 흑석동": "1159010500",
    "서울 동작구 상도동": "1159010200",
    "서울 노원구 상계동": "1135010500",
    "서울 노원구 중계동": "1135010600",
    "서울 성북구 길음동": "1129013400",
    "서울 성북구 장위동": "1129013800",
    "서울 동대문구 이문동": "1123011000",
    "서울 동대문구 휘경동": "1123010900",
    "서울 강동구 둔촌동": "1174010600",
    "서울 강동구 천호동": "1174010900",
    # 인천광역시
    "인천 남동구 구월동": "2820010100",
    "인천 남동구 간석동": "2820010200",
    "인천 남동구 만수동": "2820010300",
    "인천 남동구 논현동": "2820011000",
    "인천 미추홀구 주안동": "2817710500",
    "인천 미추홀구 숭의동": "2817710100",
    "인천 미추홀구 용현동": "2817710200",
    "인천 연수구 송도동": "2818510600",
    "인천 연수구 연수동": "2818510400",
    "인천 부평구 부평동": "2823710100",
    "인천 서구 청라동": "2826012200",
    "인천 서구 검단동": "2826011800",
    # 경기도
    "경기 부천시 원미구 중동": "4119210800",
    "경기 부천시 중동": "4119210800",
    "경기 부천시 원미구 상동": "4119210900",
    "경기 용인시 처인구 모현읍 왕산리": "4146125321",
    "경기 용인시 처인구 모현읍": "4146125300",
    "경기 용인시 기흥구 구갈동": "4146310200",
    "경기 용인시 수지구 풍덕천동": "4146510100",
    "경기 수원시 팔달구 인계동": "4111514100",
    "경기 수원시 팔달구 매교동": "4111512900",
    "경기 수원시 팔달구 우만동": "4111514000",
    "경기 수원시 영통구 영통동": "4111710500",
    "경기 수원시 영통구 매탄동": "4111710100",
    "경기 수원시 영통구 원천동": "4111710200",
    "경기 수원시 영통구 이의동": "4111710300",
    "경기 양평군 용문면 다문리": "4183037021",
    "경기 양평군 용문면": "4183037021",
    "경기 성남시 수정구 복정동": "4113111000",
    "경기 성남시 수정구 수진동": "4113110200",
    "경기 성남시 수정구 신흥동": "4113110100",
    "경기 성남시 분당구 정자동": "4113510300",
    "경기 성남시 분당구 서현동": "4113510500",
    "경기 광명시 광명동": "4121010100",
    "경기 광명시 철산동": "4121010200",
    "경기 화성시 봉담읍": "4159025300",
    "경기 화성시 향남읍": "4159025900",
    "경기 화성시 반송동": "4159012700",
    "경기 화성시 청계동": "4159013000",
    "경기 화성시 오산동": "4159013200",
    "경기 의정부시 의정부동": "4115010100",
    "경기 의정부시 호원동": "4115010200",
    "경기 의정부시 가능동": "4115010800",
    "경기 의정부시 민락동": "4115010600",
    "경기 고양시 일산동구 장항동": "4128510400",
    "경기 안양시 동안구 평촌동": "4117310300",
    "경기 평택시 비전동": "4122011800",
    "경기 김포시 사우동": "4157010400",
    "경기 하남시 신장동": "4145010800",
    # 부산광역시
    "부산 해운대구 좌동": "2635010600",
    "부산 해운대구 우동": "2635010500",
    "부산 해운대구 중동": "2635010400",
    "부산 해운대구 재송동": "2635010200",
    "부산 사하구 하단동": "2638010300",
    "부산 사하구 괴정동": "2638010100",
    "부산 수영구 광안동": "2650010400",
    "부산 부산진구 부전동": "2623010300",
    # 충청남도
    "충남 천안시 서북구 성정동": "4413310200",
    "충남 천안시 서북구 두정동": "4413310400",
    "충남 천안시 서북구 불당동": "4413310800",
    "충남 천안시 동남구 목천읍 신계리": "4413125029",
    "충남 천안시 동남구 목천읍": "4413125000",
    "충남 천안시 동남구 신부동": "4413111000",
    "충남 아산시 배방읍 공수리": "4420025321",
    "충남 아산시 배방읍": "4420025300",
    "충남 당진시 신평면 거산리": "4427038022",
    "충남 당진시 신평면": "4427038000",
    # 강원특별자치도
    "강원 춘천시 신북읍 율문리": "5111025021",
    "강원 춘천시 신북읍": "5111025000",
    "강원 춘천시 퇴계동": "5111012400",
    "강원 춘천시 석사동": "5111012300",
    "강원 원주시 무실동": "5113011700",
    # 제주특별자치도
    "제주 제주시 애월읍 하귀리": "5011025321",
    "제주 제주시 애월읍 하귀1리": "5011025321",
    "제주 제주시 애월읍": "5011025300",
    "제주 제주시 노형동": "5011013700",
    "제주 제주시 연동": "5011013600",
    "제주 서귀포시 중문동": "5013011400",
}

_REGION_PREFIX_MAP: list[tuple[str, str]] = [
    ("전남광주통합특별시", "전남"),
    ("서울특별시", "서울"),
    ("서울시", "서울"),
    ("인천광역시", "인천"),
    ("인천시", "인천"),
    ("부산광역시", "부산"),
    ("부산시", "부산"),
    ("대구광역시", "대구"),
    ("대구시", "대구"),
    ("대전광역시", "대전"),
    ("대전시", "대전"),
    ("광주광역시", "광주"),
    ("울산광역시", "울산"),
    ("세종특별자치시", "세종"),
    ("경기도", "경기"),
    ("충청남도", "충남"),
    ("충청북도", "충북"),
    ("강원특별자치도", "강원"),
    ("강원도", "강원"),
    ("전북특별자치도", "전북"),
    ("전라북도", "전북"),
    ("전라남도", "전남"),
    ("경상북도", "경북"),
    ("경상남도", "경남"),
    ("제주특별자치도", "제주"),
    ("제주도", "제주"),
]

# Pre-sorted by key length descending so longest (most specific) 법정동 always wins
_SORTED_BJD_ENTRIES: list[tuple[str, str]] = sorted(
    _BJD_CODES.items(),
    key=lambda kv: len(kv[0]),
    reverse=True,
)

# Shortened suffix keys (e.g. "남동구 구월동", "강서구 화곡동") for addresses without sido prefix
_SUFFIX_BJD_ENTRIES: list[tuple[str, str]] = []
_seen_suffix: set[str] = set()
for _full_key, _code in _SORTED_BJD_ENTRIES:
    _parts = _full_key.split()
    if len(_parts) >= 3:
        _sub = " ".join(_parts[1:])
        if _sub not in _seen_suffix:
            _seen_suffix.add(_sub)
            _SUFFIX_BJD_ENTRIES.append((_sub, _code))
_SUFFIX_BJD_ENTRIES.sort(key=lambda kv: len(kv[0]), reverse=True)

# Administrative dong like "신월1동" -> "신월동", while keeping "성수동1가" intact
_ADMIN_DONG_RE = re.compile(r"([가-힣]{2,})\d+동(?=\s|$)")
# Parcel number pattern right after matched dong/ri: optional "산", main number (1~4 digits), optional "-sub" (1~4 digits)
_PARCEL_RE = re.compile(r"(산)?\s*(\d{1,4})(?:\s*-\s*(\d{1,4}))?")


def _normalize_address(address: str) -> str:
    text = re.sub(r"\s+", " ", (address or "").strip())
    for full_name, short_name in _REGION_PREFIX_MAP:
        if full_name in text:
            text = text.replace(full_name, short_name)
    text = _ADMIN_DONG_RE.sub(r"\1동", text)
    return text


def resolve_pnu(address: str) -> str:
    """Resolve a Korean lot address to its 19-digit PNU code (or '' if unmatched).

    PNU structure (19 digits):
      - 10 digits: 법정동코드 (BJD code)
      -  1 digit : 대지구분 ('1'=일반, '2'=산)
      -  4 digits: 본번 (zero-padded)
      -  4 digits: 부번 (zero-padded, '0000' if omitted)
    """
    norm = _normalize_address(address)
    if not norm:
        return ""

    matched_code = ""
    remainder = ""

    for key, code in _SORTED_BJD_ENTRIES:
        idx = norm.find(key)
        if idx != -1:
            matched_code = code
            remainder = norm[idx + len(key):].strip()
            break

    if not matched_code:
        for key, code in _SUFFIX_BJD_ENTRIES:
            idx = norm.find(key)
            if idx != -1:
                matched_code = code
                remainder = norm[idx + len(key):].strip()
                break

    if not matched_code:
        return ""

    # Strip leading "번지" artifacts if any, then parse parcel number
    m = _PARCEL_RE.search(remainder)
    if not m:
        return ""

    is_mountain = bool(m.group(1))
    main_no = int(m.group(2))
    sub_no = int(m.group(3)) if m.group(3) else 0

    if main_no <= 0 or main_no > 9999 or sub_no < 0 or sub_no > 9999:
        return ""

    land_type = "2" if is_mountain else "1"
    pnu = f"{matched_code}{land_type}{main_no:04d}{sub_no:04d}"
    return pnu if (len(pnu) == 19 and pnu.isdigit()) else ""


def normalize_pnu(pnu: str, address: str = "", source: str = "") -> str:
    """Normalize a 19-digit Korean PNU to national standard (digit-11: '1'=일반, '2'=산).

    Onbid's API (`ltnoPnu`) uses 0-based mountain flags ('0'=일반, '1'=산), which causes
    토지이음(eum.go.kr) and 디스코(disco.re) lookup failures unless converted to standard '1'/'2'.
    """
    p = re.sub(r"\D+", "", str(pnu or "").strip())
    if len(p) != 19:
        return ""
    d11 = p[10]
    addr = str(address or "")
    has_san = bool(re.search(r"(?:^|\s)산\s*\d{1,4}(?:-\d{1,4})?(?:\s|$|\(|외)", addr))
    if d11 == "0":
        return f"{p[:10]}{'2' if has_san else '1'}{p[11:]}"
    if d11 == "1" and has_san:
        return f"{p[:10]}2{p[11:]}"
    return p


def clean_map_search_address(address: str) -> str:
    """Strip Onbid/court noise like '(토지,건물)', '(압류재산)', '외 N필지', '제1층 제101호'
    so Kakao(Daum), Naver Map, VWorld Geocode, and DISCO resolve the exact parcel cleanly."""
    s = re.sub(r"\s+", " ", str(address or "")).strip()
    if not s:
        return ""
    # Fix synthetic administrative name not recognized by Naver/Kakao maps
    if s.startswith("전남광주통합특별시 "):
        rest = s[len("전남광주통합특별시 "):]
        if re.match(r"^(?:동구|서구|남구|북구|광산구)\b", rest):
            s = "광주광역시 " + rest
        else:
            s = "전라남도 " + rest
    # Strip trailing parentheticals like (토지,건물), (압류재산), (공유지분), (숭의동,휴프라임)
    s = re.sub(r"\s*\([^)]*(?:토지|건물|압류|수탁|일반재산|이용기관|공유|지분|대지|임야|공장|창고|상가|주택|아파트|다세대|오피스텔)[^)]*\)", "", s)
    # Strip '외 N필지...' / '외 N개필지...' / '등 N필지...'
    s = re.sub(r"\s*(?:외|등)\s*\d+\s*(?:개\s*)?(?:필지|건|호).*$", "", s)
    # Strip trailing unit/floor info when a clear lot number (지번) precedes it
    m_jibun = re.match(
        r"^(.+?(?:동|읍|면|리|가)\s+(?:산\s*)?\d{1,4}(?:-\d{1,4})?)\b",
        s,
    )
    if m_jibun:
        return re.sub(r"\s+", " ", m_jibun.group(1)).strip()
    # Otherwise remove remaining noise tags and trailing building/floor clauses
    s = re.sub(r"\s*\([^)]*\)\s*$", "", s)
    s = re.sub(r"\s+(?:제?\d+\s*동|제?\d+\s*층|제?\d+\s*호|기타토지|대지|임야).*$", "", s)
    return re.sub(r"\s+", " ", s).strip()


def build_portal_links(
    address: str,
    lat: float,
    lng: float,
    case_number: str = "",
    pnu: str = "",
    prop_id: int | None = None,
    source: str = "",
) -> dict[str, Any]:
    """Build direct deep-links to Korean real estate portals, using cleaned parcel address + verified coords/PNU."""
    raw_addr = (address or "").strip()
    clean_addr = clean_map_search_address(raw_addr) or raw_addr
    raw_pnu = (pnu or "").strip()
    resolved_pnu = normalize_pnu(raw_pnu, clean_addr, source) if raw_pnu else resolve_pnu(clean_addr)

    encoded_addr = quote(clean_addr) if clean_addr else ""
    lat_val = float(lat or 0.0)
    lng_val = float(lng or 0.0)
    has_valid_coord = 32.0 < lat_val < 39.5 and 124.0 < lng_val < 132.5

    # Clean eum.go.kr direct URL WITHOUT '&mode=search&isNoScr=script' (which triggers '코드:-1' error on eum.go.kr!)
    tojieum = (
        f"https://www.eum.go.kr/web/ar/lu/luLandDet.jsp?pnu={resolved_pnu}"
        if resolved_pnu
        else "https://www.eum.go.kr/web/am/amMain.jsp"
    )
    bdsplanet = (
        f"https://www.bdsplanet.com/map/realprice_map.ytp?pnu={resolved_pnu}"
        if resolved_pnu
        else "https://www.bdsplanet.com/map/realprice_map.ytp"
    )
    disco = (
        f"/api/properties/{int(prop_id)}/disco-redirect"
        if prop_id
        else "https://www.disco.re/"
    )

    # NEVER emit Kakao/Daum map links pointing at (0.0, 0.0) in the Atlantic Ocean!
    kakao_map = (
        f"https://map.kakao.com/link/map/{encoded_addr},{lat_val},{lng_val}"
        if has_valid_coord
        else (f"https://map.kakao.com/?q={encoded_addr}" if encoded_addr else "https://map.kakao.com/")
    )
    kakao_roadview = (
        f"https://map.kakao.com/link/roadview/{lat_val},{lng_val}"
        if has_valid_coord
        else (f"https://map.kakao.com/?q={encoded_addr}" if encoded_addr else "https://map.kakao.com/")
    )
    naver_map = (
        f"https://map.naver.com/p/search/{encoded_addr}"
        if encoded_addr
        else "https://map.naver.com/"
    )

    return {
        "pnu": resolved_pnu,
        "clean_address": clean_addr,
        "tojieum": tojieum,
        "disco": disco,
        "disco_direct": bool(prop_id and (resolved_pnu or clean_addr)),
        "bdsplanet": bdsplanet,
        "kakao_map": kakao_map,
        "kakao_roadview": kakao_roadview,
        "naver_map": naver_map,
        "naver_land": f"https://new.land.naver.com/search?sk={encoded_addr}" if encoded_addr else "https://new.land.naver.com/",
        "hogangnono": f"https://hogangnono.com/search?q={encoded_addr}" if encoded_addr else "https://hogangnono.com/",
        "asil": "https://asil.kr/asil/index.jsp",
        "molit_rt": "https://rt.molit.go.kr/",
        "onbid": "https://www.onbid.co.kr/op/cta/cltrdtl/collateralRealEstateList.do",
    }
