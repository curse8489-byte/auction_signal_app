"""Natural-Language Multi-Condition Korean Real Estate Auction Search Parser.

Features:
- Live Free AI Text-to-Filter JSON (Gemini 3.1 Flash Lite -> Gemini Flash Lite Latest ->
  Gemini 3 Flash Preview -> SiliconFlow -> Cohere) with 5s timeout, key rotation,
  per-key circuit breaker, and 10-minute TTL in-memory query cache.
- Zero-Dead-End Guardrails: never dumps conversational filler into SQL LIKE text search;
  preserves Korean administrative locations (sigungu/emd/location_keywords) cleanly.
- Step-by-step Relaxation Engine (`execute_smart_search_with_relaxation`) so conversational
  queries never hit a dead-end 0-result wall.
- Strengthened offline/rate-limited Korean real-estate local fallback parser.
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

# Ensure .env is loaded even when nl_search is imported standalone
try:
    import backend.config as _cfg  # noqa: F401
except Exception:
    try:
        from dotenv import load_dotenv

        _env_candidate = Path(__file__).resolve().parent.parent / ".env"
        if _env_candidate.exists():
            load_dotenv(dotenv_path=_env_candidate, override=False)
    except Exception:
        pass

# ---------------------------------------------------------------------------
# Price formatting & parsing
# ---------------------------------------------------------------------------

def _format_korean_price(won: int) -> str:
    """Format KRW integer into concise Korean price label (e.g., 150000000 -> '1억 5천')."""
    if won <= 0:
        return "0원"
    eok, rem = divmod(won, 100_000_000)
    man = rem // 10_000
    parts: list[str] = []
    if eok > 0:
        parts.append(f"{eok}억")
    if man > 0:
        if man % 1000 == 0:
            parts.append(f"{man // 1000}천" if eok > 0 else f"{man // 1000}천만")
        else:
            parts.append(f"{man:,}만")
    if not parts:
        return f"{won:,}원"
    return " ".join(parts)


_SINGLE_PRICE_RE = re.compile(
    r"(?:"
    r"(?P<eok>\d+(?:\.\d+)?)\s*억"
    r"(?:\s*(?P<eok_cheon>\d+)\s*천(?:\s*(?P<eok_baek>\d+)\s*백)?(?:\s*만)?(?:\s*원)?"
    r"|\s*(?P<eok_man>\d{1,4}(?:,\d{3})*)\s*만(?:\s*원)?)?"
    r"(?:\s*원)?"
    r"|"
    r"(?P<cheon>\d+(?:\.\d+)?)\s*천(?:\s*(?P<baek>\d+)\s*백)?\s*만(?:\s*원)?"
    r"|"
    r"(?P<man>\d+(?:,\d{3})*)\s*만(?:\s*원)?"
    r")"
)


def _match_to_won(m: re.Match[str]) -> int:
    total = 0.0
    if m.group("eok"):
        total += float(m.group("eok")) * 100_000_000
        if m.group("eok_cheon"):
            total += int(m.group("eok_cheon")) * 10_000_000
        if m.group("eok_baek"):
            total += int(m.group("eok_baek")) * 1_000_000
        if m.group("eok_man"):
            total += int(m.group("eok_man").replace(",", "")) * 10_000
    elif m.group("cheon"):
        total += float(m.group("cheon")) * 10_000_000
        if m.group("baek"):
            total += int(m.group("baek")) * 1_000_000
    elif m.group("man"):
        total += int(m.group("man").replace(",", "")) * 10_000
    return int(round(total))


_PRICE_TOKEN_PAT = (
    r"(?:"
    r"\d+(?:\.\d+)?\s*억"
    r"(?:\s*\d+\s*천(?:\s*\d+\s*백)?(?:\s*만)?(?:\s*원)?"
    r"|\s*\d{1,4}(?:,\d{3})*\s*만(?:\s*원)?)?"
    r"(?:\s*원)?"
    r"|"
    r"\d+(?:\.\d+)?\s*천(?:\s*\d+\s*백)?\s*만(?:\s*원)?"
    r"|"
    r"\d+(?:,\d{3})*\s*만(?:\s*원)?"
    r")"
)

_PRICE_RANGE_RE = re.compile(
    rf"(?P<p1>{_PRICE_TOKEN_PAT})\s*(?:~|-|에서|부터)\s*"
    rf"(?P<p2>{_PRICE_TOKEN_PAT})\s*(?:까지|사이|이하|의)?"
)

_PRICE_BOUND_RE = re.compile(
    rf"(?P<price>{_PRICE_TOKEN_PAT})\s*"
    r"(?P<bound>이하|미만|까지|이내|안쪽|밑|아래|이상|초과|부터|넘는|위)?"
    r"(?:의|인|짜리|대)?"
)

# ---------------------------------------------------------------------------
# 10-Minute TTL Query Cache, Provider Circuit Breaker & Constants
# ---------------------------------------------------------------------------

_NL_CACHE_TTL_SEC: float = 600.0  # 10 minutes
_NL_CACHE_MAX: int = 512
_NL_PARSE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_NL_CACHE_LOCK = threading.Lock()

_AI_TIMEOUT_SEC: float = 5.0
_PROVIDER_COOLDOWN_SEC: float = 300.0  # 5-minute cooldown for exhausted/402/429 keys
_FAILED_KEY_UNTIL: dict[str, float] = {}
_KEY_CURSOR: int = 0
_PROVIDER_LOCK = threading.Lock()

# Fastest live free Gemini models first (verified 200 OK ~850-1150ms)
_GEMINI_FAST_MODELS: tuple[str, ...] = (
    "gemini-3.1-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-3-flash-preview",
)

_DIRECT_CASE_RE = re.compile(
    r"^(?:[가-힣]{2,6}\s+)?(?:\d{4}타경\d+(?:\(\d+\))?|온비드[\s-][\d-]+|\d{4}-\d{4,6}-\d{3})$"
)

_HIGH_RISK_RIGHTS: tuple[str, ...] = (
    "유치권",
    "선순위임차인",
    "법정지상권",
    "미납관리비 인수주의",
    "선순위가등기",
    "선순위가처분",
    "위반건축물",
    "분묘기지권",
    "제시외(매각제외)",
    "당해세·공매특수",
)

_SPECIALTY_SYNONYMS: dict[str, list[str]] = {
    "주유소": [
        "주유소",
        "주유소용지",
        "주유소 용지",
        "주유취급소",
        "위험물저장및처리시설",
        "위험물저장",
        "LPG충전소",
        "가스충전소",
        "충전소",
    ],
    "충전소": ["충전소", "LPG충전소", "가스충전소", "주유소", "주유소용지", "위험물저장및처리시설"],
    "모텔": ["모텔", "숙박시설", "여관", "호텔"],
    "호텔": ["호텔", "숙박시설", "모텔", "생활숙박"],
    "펜션": ["펜션", "민박", "숙박시설", "리조트"],
    "요양원": ["요양원", "노유자시설", "요양병원", "노인복지"],
    "요양병원": ["요양병원", "의료시설", "요양원", "병원"],
    "병원": ["병원", "의료시설", "의원", "클리닉"],
    "어린이집": ["어린이집", "유치원", "노유자시설"],
    "목욕탕": ["목욕탕", "사우나", "찜질방", "목욕장"],
    "교회": ["교회", "종교시설", "성당", "사찰"],
    "골프장": ["골프장", "골프연습장", "체육시설"],
    "캠핑장": ["캠핑장", "야영장", "글램핑"],
    "세차장": ["세차장", "자동차관련시설", "정비공장"],
    "물류창고": ["물류창고", "물류센터", "창고시설", "냉동창고"],
}

_SAFETY_QUERY_RE = re.compile(
    r"안전한|안전(?=\s|$)|깨끗한|깨끗(?=\s|$)|위험\s*없는|위험없는|하자\s*없는|하자없는|권리\s*깨끗|고위험\s*제외"
)

_KOREAN_PARTICLE_SUFFIX_RE = re.compile(
    r"(?:에서|부터|까지|으로|위주로|이나|이나마|인데|이고|이며|에도|에는|에만|만|은|는|이|가|을|를|도|로|에|의|좀)$"
)

# Canonical mapping from LLM / colloquial aliases -> valid DB property types
_PROPERTY_TYPE_CANONICAL_MAP: dict[str, str] = {
    "아파트": "아파트",
    "주상복합": "아파트",
    "오피스텔": "오피스텔",
    "도시형생활주택": "도시형생활주택",
    "도시생활주택": "도시형생활주택",
    "다세대/빌라": "다세대/빌라",
    "다세대주택": "다세대/빌라",
    "다세대주택(빌라)": "다세대/빌라",
    "다세대": "다세대/빌라",
    "빌라": "다세대/빌라",
    "연립주택": "다세대/빌라",
    "연립": "다세대/빌라",
    "단독주택": "단독주택",
    "단독/다가구": "단독주택",  # database.py matches '%단독%' -> hits BOTH 단독/다가구 & 단독주택!
    "다가구주택": "단독주택",
    "다가구": "단독주택",
    "근린주택": "단독주택",
    "전원주택": "단독주택",
    "근린상가": "근린상가",
    "근린생활시설": "근린상가",
    "근린시설": "근린상가",
    "상가": "근린상가",
    "점포": "근린상가",
    "판매시설": "근린상가",
    "업무시설": "근린상가",
    "공장/창고": "공장/창고",
    "공장": "공장/창고",
    "창고": "공장/창고",
    "지식산업센터": "공장/창고",
    "숙박시설": "숙박시설",
    "토지": "토지",
    "대지": "대지",
    "농지": "농지",
    "전": "농지",
    "답": "농지",
    "과수원": "농지",
    "임야": "임야",
}

# Filler / conversational / lifestyle / permit-action words that MUST NEVER enter location_keywords or keywords_or
_CONVERSATIONAL_NON_LOCATION_WORDS: set[str] = {
    "시골", "지방", "외곽", "도심", "시내", "교외", "한적", "한적한", "조용", "조용히", "조용한",
    "전원", "전원주택", "전원생활", "귀농", "귀촌", "주말농장", "농막", "체류형쉼터", "세컨하우스", "텃밭", "별장",
    "역세권", "초역세권", "학세권", "숲세권", "슬세권", "더블역세권", "신축", "구축", "준신축",
    "소형", "중형", "대형", "꼬마", "꼬마빌딩", "원룸", "투룸", "쓰리룸", "복층", "테라스",
    "월세", "전세", "임대", "수익", "수익형", "임대수익", "고수익", "투자", "실거주", "갭투자", "단타",
    "안전", "안전한", "깨끗", "깨끗한", "저렴", "저렴한", "급매", "가성비", "저평가", "알짜", "유망",
    "인기", "초보", "초보자", "신혼", "신혼부부", "은퇴", "노후", "자녀", "학군", "초품아",
    "바다", "오션뷰", "강뷰", "리버뷰", "남향", "평지", "코너", "대로변",
    "짓고", "지을", "살만한", "살만", "살고", "살기", "만한", "나올만한", "나올", "받을", "받기",
    "깨볼만한", "깨볼", "깨질만한", "깨기", "해결", "가능한", "가능", "공략", "허점", "배척",
    "붙은", "붙어", "있는", "없는", "좋은", "괜찮은", "추천", "물건", "매물", "부동산", "경매", "공매",
    "땅", "집", "건물", "호실", "빌라", "오피스텔", "아파트", "상가", "공장", "창고", "토지", "농지", "임야",
    "유치권", "지분", "맹지", "도로", "접도", "농취증", "선순위", "임차인", "재매각", "신건",
    "하나", "정도", "제일", "가장", "진짜", "정말", "아주", "너무", "매우", "그냥", "혹시", "어디",
    "좀", "잘", "바로", "빨리", "싸게", "싼", "저가", "소액", "무피", "소자본", "풀옵션",
    # Business / permit / statutory query tokens (NEVER leak into location_keywords, e.g. 함평군 학교면!)
    "강아지", "애견", "반려견", "반려동물", "학교", "유치원", "호텔", "훈련소", "운동장", "놀이터",
    "만들고", "만들기", "만들", "싶어", "싶은", "싶어요", "창업", "허가", "인허가", "등록", "운영",
    "개업", "설립", "부지", "용도변경", "걸리는", "안걸리는", "걸리지",
    "축사", "우사", "돈사", "계사", "목장", "한우", "양돈", "양계", "가축", "사육", "키울",
    "캠핑장", "야영장", "글램핑", "카라반", "오토캠핑", "펜션", "민박", "풀빌라", "게스트하우스", "숙박업", "모텔",
    "카페", "베이커리", "식당", "음식점", "물류센터", "물류창고", "제조업", "요양원", "주간보호센터", "실버타운",
    "어린이집", "노유자시설", "태양광", "발전소", "신재생에너지", "스마트팜", "비닐하우스", "영농", "과수원",
    "세차장", "셀프세차", "스크린골프", "골프연습장", "수목장", "납골당", "사찰", "교회", "고물상", "주차장",
    "병원", "의원", "동물병원", "목욕탕", "주유소", "충전소", "정비공장", "카센터",
    "분뇨법", "가축분뇨법", "가축법", "국계법", "국토법", "국토계획법", "산지법", "농지법", "절대농지",
    "건축법", "동물법", "동보법", "관광법", "야영장법", "식품법", "식위법", "그린벨트", "그린밸트", "개제구",
    "수도법", "상수원법", "팔당", "군사법", "군보법", "자연공원법", "하천법", "문화재보호법", "노인복지법",
    "농어촌정비법", "전기사업법", "산업집적법", "도시개발법", "빈집특례법", "민집법", "채무자회생법",
}

_CONV_VERB_ADJ_END_RE = re.compile(
    r"(?:만한|볼만한|올만한|할만한|살만한|짓고|하고|되고|이고|있고|없고|받고|나올|받을|지을|살|"
    r"만들고|만들기|싶어|싶은|싶어요|걸리는|안걸리는|차리고|열고|키울|"
    r"조용히|한적히|안전하게|편하게|쉽게|싸게|잘|이요|에요|예요|나요|어요|아요|세요|줘요|주세요|"
    r"할까요|인가요|입니다|합니다|가능한|어려운|쉬운|좋은|괜찮은|저렴한|넓은|작은|높은|낮은|붙은|있는|없는)$"
)

# Trigger AI escalation when query clearly expresses conversational/conceptual intent
_AI_ESCALATION_HINT_RE = re.compile(
    r"시골|조용|한적|전원|귀농|귀촌|주말농장|농막|세컨하우스|짓고|살\s*만|살기|"
    r"월세|수익형|임대수익|역세권|소형|신축|구축|깨볼|깨질|해결\s*가능|공략\s*가능|"
    r"나올\s*만|받을|추천|괜찮은|좋은|저평가|가성비|초보|신혼|은퇴|노후|소액|급매|"
    r"어디|어떤|뭐가|찾아줘|보여줘|알려줘"
)


def _strip_korean_particle(token: str) -> str:
    t = (token or "").strip()
    if len(t) <= 2:
        return t
    stripped = _KOREAN_PARTICLE_SUFFIX_RE.sub("", t).strip()
    return stripped if len(stripped) >= 2 else t


# ---------------------------------------------------------------------------
# Cached DB Property Types & Korean Admin Place Index (for exact sigungu/emd)
# ---------------------------------------------------------------------------

_DB_TYPES_CACHE: tuple[float, list[str]] = (0.0, [])
_ADMIN_PLACE_CACHE: tuple[float, dict[str, Any]] = (0.0, {})
_META_CACHE_TTL: float = 300.0


def _get_db_property_types() -> list[str]:
    global _DB_TYPES_CACHE
    now = time.monotonic()
    if _DB_TYPES_CACHE[1] and (now - _DB_TYPES_CACHE[0]) < _META_CACHE_TTL:
        return list(_DB_TYPES_CACHE[1])

    fallback = [
        "아파트", "오피스텔", "도시형생활주택", "다세대/빌라",
        "단독주택", "단독/다가구", "근린상가", "공장/창고",
        "숙박시설", "토지", "대지", "임야", "농지",
    ]
    try:
        from backend.database import _REAL_ESTATE_ONLY_SQL, _connect

        conn = _connect()
        try:
            rows = conn.execute(
                f"SELECT DISTINCT property_type FROM properties "
                f"WHERE property_type IS NOT NULL AND TRIM(property_type) != '' "
                f"AND ({_REAL_ESTATE_ONLY_SQL}) "
                f"ORDER BY property_type"
            ).fetchall()
            types = [
                str(r[0]).strip()
                for r in rows
                if str(r[0]).strip() and str(r[0]).strip() not in ("기타", "부동산")
            ]
            # Always ensure canonical core searchable types are present
            for core in ("단독주택", "토지", "대지", "농지", "임야", "공장/창고", "다세대/빌라", "근린상가", "오피스텔", "아파트"):
                if core not in types:
                    types.append(core)
            _DB_TYPES_CACHE = (now, types or fallback)
            return list(_DB_TYPES_CACHE[1])
        finally:
            conn.close()
    except Exception:
        return fallback


def _get_known_admin_places() -> dict[str, Any]:
    """Build lightweight cached index of real Korean sigungu/emd names present in DB addresses.

    Allows crisp location queries like '인천 금곡' -> region='인천', emd='금곡동',
    while rejecting conversational filler like '조용히'/'짓고'/'만한' with 100% precision.
    """
    global _ADMIN_PLACE_CACHE
    now = time.monotonic()
    if _ADMIN_PLACE_CACHE[1] and (now - _ADMIN_PLACE_CACHE[0]) < _META_CACHE_TTL:
        return _ADMIN_PLACE_CACHE[1]

    sigungu_by_stem: dict[tuple[str, str], str] = {}
    emd_by_stem: dict[tuple[str, str], str] = {}
    all_stems: set[str] = set()

    # Seed common major Korean sigungu & landmark dong/eup/myeon stems
    seed_sigungu = (
        ("서울", "강남구"), ("서울", "서초구"), ("서울", "송파구"), ("서울", "강동구"), ("서울", "마포구"),
        ("서울", "용산구"), ("서울", "성동구"), ("서울", "광진구"), ("서울", "영등포구"), ("서울", "구로구"),
        ("서울", "금천구"), ("서울", "강서구"), ("서울", "양천구"), ("서울", "은평구"), ("서울", "서대문구"),
        ("서울", "종로구"), ("서울", "중구"), ("서울", "동대문구"), ("서울", "중랑구"), ("서울", "성북구"),
        ("서울", "강북구"), ("서울", "도봉구"), ("서울", "노원구"), ("서울", "관악구"), ("서울", "동작구"),
        ("부산", "해운대구"), ("부산", "수영구"), ("부산", "부산진구"), ("부산", "동래구"), ("부산", "사하구"),
        ("부산", "기장군"), ("부산", "강서구"), ("부산", "금정구"), ("부산", "연제구"),
        ("인천", "연수구"), ("인천", "남동구"), ("인천", "부평구"), ("인천", "계양구"), ("인천", "미추홀구"),
        ("인천", "서구"), ("인천", "동구"), ("인천", "중구"), ("인천", "강화군"), ("인천", "옹진군"),
        ("경기", "수원시"), ("경기", "성남시"), ("경기", "분당구"), ("경기", "용인시"), ("경기", "화성시"),
        ("경기", "고양시"), ("경기", "일산동구"), ("경기", "일산서구"), ("경기", "부천시"), ("경기", "안양시"),
        ("경기", "안산시"), ("경기", "남양주시"), ("경기", "평택시"), ("경기", "시흥시"), ("경기", "파주시"),
        ("경기", "김포시"), ("경기", "광주시"), ("경기", "하남시"), ("경기", "양평군"), ("경기", "가평군"),
        ("경기", "여주시"), ("경기", "이천시"), ("경기", "포천시"), ("경기", "양주시"), ("경기", "의정부시"),
    )
    for reg, sg in seed_sigungu:
        stem = sg[:-1] if len(sg) >= 3 else sg
        sigungu_by_stem[(reg, sg)] = sg
        sigungu_by_stem[(reg, stem)] = sg
        sigungu_by_stem[("", sg)] = sg
        sigungu_by_stem[("", stem)] = sg
        all_stems.add(sg)
        all_stems.add(stem)

    try:
        from backend.database import _connect

        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT DISTINCT region, address FROM properties WHERE address IS NOT NULL AND address != ''"
            ).fetchall()
            for r in rows:
                reg = str(r[0] or "").strip()
                addr = str(r[1] or "")
                # Extract sigungu (시/군/구)
                for m_sg in re.finditer(r"(?<![가-힣])([가-힣]{2,5}(?:시|군|구))(?![가-힣])", addr):
                    sg = m_sg.group(1)
                    if sg.endswith(("특별시", "광역시", "자치시")):
                        continue
                    stem = sg[:-1] if len(sg) >= 3 else sg
                    sigungu_by_stem.setdefault((reg, sg), sg)
                    sigungu_by_stem.setdefault((reg, stem), sg)
                    sigungu_by_stem.setdefault(("", sg), sg)
                    sigungu_by_stem.setdefault(("", stem), sg)
                    all_stems.add(sg)
                    all_stems.add(stem)
                # Extract emd (읍/면/동/리, including parenthesized "(금곡동,...)")
                for m_emd in re.finditer(r"(?<![가-힣])([가-힣]{2,5}(?:읍|면|동|리))(?![가-힣])", addr):
                    em = m_emd.group(1)
                    if em in ("주건축물", "부속건물", "지상동", "상가동", "관리동", "본동", "별동", "신동"):
                        continue
                    stem = em[:-1] if len(em) >= 3 else em
                    emd_by_stem.setdefault((reg, em), em)
                    emd_by_stem.setdefault((reg, stem), em)
                    emd_by_stem.setdefault(("", em), em)
                    emd_by_stem.setdefault(("", stem), em)
                    all_stems.add(em)
                    all_stems.add(stem)
        finally:
            conn.close()
    except Exception:
        pass

    idx = {
        "sigungu_by_stem": sigungu_by_stem,
        "emd_by_stem": emd_by_stem,
        "all_stems": all_stems,
    }
    _ADMIN_PLACE_CACHE = (now, idx)
    return idx


def _resolve_admin_token(token: str, regions: list[str]) -> tuple[str | None, str | None, bool]:
    """Classify a candidate token as (sigungu, emd, is_known_place)."""
    tok = (token or "").strip()
    if not tok or tok in _CONVERSATIONAL_NON_LOCATION_WORDS or _CONV_VERB_ADJ_END_RE.search(tok):
        return None, None, False

    idx = _get_known_admin_places()
    sg_map = idx["sigungu_by_stem"]
    emd_map = idx["emd_by_stem"]

    # Explicit station / road / jibun pattern is always a valid location token
    # CRITICAL GUARD: Exclude zoning/administrative/statutory terms ending in 역/법/구역/지구 etc.
    if re.search(r"(?:구역|지역|권역|해역|수역|전역|방역|용역|무역|번역|지구|산지|용지|제한|보호|보전|법|조례|허가|시설|관리업)$", tok):
        return None, None, False
    if re.search(r"^[가-힣0-9]{2,8}역$|^(?:산)?\d{1,5}(?:-\d{1,5})?$", tok):
        return None, None, True

    # Try region-scoped match first, then nationwide match
    search_regs = list(regions) + [""]
    # Prefer emd when explicit suffix 읍/면/동/리
    if re.fullmatch(r"[가-힣]{2,5}(?:읍|면|동|리)", tok):
        return None, tok, True
    if re.fullmatch(r"[가-힣]{2,5}(?:시|군|구)", tok):
        return tok, None, True

    for reg in search_regs:
        if (reg, tok) in emd_map:
            return None, emd_map[(reg, tok)], True
        if (reg, tok) in sg_map:
            return sg_map[(reg, tok)], None, True

    # Also allow explicit road/building suffix tokens (e.g. 금곡로, 센트럴자이, 래미안)
    if re.search(r"[가-힣]{2,}(?:로|길|단지|타운|힐스|자이|래미안|푸르지오|아이파크|센트럴|테크노밸리|산단)$", tok):
        return None, None, True

    return None, None, False


# ---------------------------------------------------------------------------
# Free AI Key Collection & Live Provider Chain (Gemini -> SiliconFlow -> Cohere)
# ---------------------------------------------------------------------------

def _get_free_ai_keys(multi_env: str, single_env: str = "") -> list[str]:
    """Load and deduplicate keys from ai_analyst helper + env (+ optional DB setting)."""
    keys: list[str] = []
    seen: set[str] = set()

    def _push_csv(raw_str: str) -> None:
        for k in (raw_str or "").split(","):
            ck = k.strip()
            if ck and ck not in seen:
                seen.add(ck)
                keys.append(ck)

    try:
        from backend.ai_analyst import _get_keys as _analyst_get_keys

        for k in _analyst_get_keys(multi_env, single_env):
            if k and k not in seen:
                seen.add(k)
                keys.append(k)
    except Exception:
        pass

    _push_csv(os.getenv(multi_env, ""))
    if single_env:
        _push_csv(os.getenv(single_env, ""))

    if multi_env == "GEMINI_API_KEYS":
        try:
            from backend.database import get_setting

            saved = (get_setting("gemini_api_key", "") or "").strip()
            if saved and saved not in seen:
                seen.add(saved)
                keys.append(saved)
        except Exception:
            pass

    return keys


def _is_key_in_cooldown(tag: str) -> bool:
    now = time.monotonic()
    with _PROVIDER_LOCK:
        until = _FAILED_KEY_UNTIL.get(tag, 0.0)
        return now < until


def _mark_key_cooldown(tag: str, seconds: float = _PROVIDER_COOLDOWN_SEC) -> None:
    with _PROVIDER_LOCK:
        _FAILED_KEY_UNTIL[tag] = time.monotonic() + seconds


def _rotated_keys(keys: list[str]) -> list[str]:
    """Round-robin key order so load distributes evenly across all free keys."""
    global _KEY_CURSOR
    if len(keys) <= 1:
        return list(keys)
    with _PROVIDER_LOCK:
        start = _KEY_CURSOR % len(keys)
        _KEY_CURSOR += 1
    return keys[start:] + keys[:start]


def _parse_json_text(txt: str) -> dict[str, Any] | None:
    s = (txt or "").strip()
    if not s:
        return None
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.DOTALL).strip()
    m = re.search(r"\{[\s\S]*\}", s)
    if m:
        s = m.group(0)
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


def _build_llm_prompt(raw_query: str, allowed_property_types: list[str]) -> str:
    ptypes_json = json.dumps(allowed_property_types, ensure_ascii=False)
    return (
        "당신은 한국 부동산 경·공매 자연어 검색을 정확한 정형 필터 JSON으로 변환하는 전문가입니다.\n"
        "SQL은 절대 생성하지 말고, 아래 스키마의 순수 JSON 객체 1개만 출력하세요.\n\n"
        f"[사용자 검색어] {raw_query}\n"
        f"[허용된 DB property_types 목록] {ptypes_json}\n\n"
        "[절대 규칙 — 0건 데드엔드 방지 · 환각 0건]\n"
        "1. 대화형 수식어/감성어('시골', '조용히', '전원주택 짓고 살 만한', '월세 잘 나올만한', '역세권', '소형', "
        "'깨볼만한', '괜찮은', '추천', '좋은', '길 붙은', '땅')는 절대 keywords_or나 location_keywords에 넣지 마세요!\n"
        "2. 의도→DB 물건유형 매핑:\n"
        "   - '전원주택 짓고 살 땅'/'시골 땅'/'귀농'/'주말농장' -> property_types: [\"토지\", \"농지\", \"임야\"] (대지 포함 가능)\n"
        "   - '월세/수익형' + 특정유형('오피스텔이나 빌라') -> 언급된 유형만 선택: [\"오피스텔\", \"다세대/빌라\"]\n"
        "   - '월세/수익형' (유형 미언급) -> [\"오피스텔\", \"다세대/빌라\", \"근린상가\"]\n"
        "   - '공장'/'창고'/'지식산업센터' -> [\"공장/창고\"]\n"
        "   - '주유소'/'충전소'/'모텔'/'펜션'/'요양원'/'병원'/'교회'/'캠핑장' 등 특수시설 -> property_types: [] 로 비우고 keywords_or에 실무 동의어만 넣으세요.\n"
        "3. 위치 파싱:\n"
        "   - regions: 광역시·도 단축명 배열([\"서울\", \"경기\", \"인천\", \"부산\", \"대구\", \"대전\", \"광주\", \"울산\", \"세종\", \"강원\", \"충북\", \"충남\", \"전북\", \"전남\", \"경북\", \"경남\", \"제주\"])\n"
        "   - sigungu: 시·군·구 명칭(예: \"해운대구\", \"남동구\", \"양평군\"). 불명확하면 null.\n"
        "   - emd: 읍·면·동·리 명칭(예: \"인천 금곡\" -> regions:[\"인천\"], emd:\"금곡동\", location_keywords:[\"금곡\"]). 없으면 null.\n"
        "   - location_keywords: 지명·역명·단지명 등 실제 위치 단어만(없으면 []). '인천 금곡' 같은 지역 검색에 property_types를 임의로 넣지 마세요!\n"
        "4. 권리·조건 매핑:\n"
        "   - '길 붙은'/'도로 있는'/'차 들어가는'/'맹지 아닌'/'접도' -> road_required: true\n"
        "   - '맹지' -> road_required: false\n"
        "   - '지분 빼고'/'지분 제외'/'단독소유' -> exclude_share: true\n"
        "   - '농취증 없는'/'농취증 불요' -> no_nongchijeung: true\n"
        "   - '유치권 깨볼만한'/'유치권 해결 가능한' -> special_rights_include: [\"유치권\"], grades: [\"A\", \"B\"]\n"
        "   - '안전한'/'깨끗한'/'하자 없는' -> safety_mode: \"safe\" (없으면 \"all\")\n"
        "   - 용도지역·규제구역: '계획관리지역'/'생산관리지역'/'농림지역'/'자연녹지지역'/'준보전산지' 등은 include_zones에, "
        "'가축제한구역 제외'/'가축사육제한구역 빼고'/'축사 가능'/'소·돼지 키울 땅' -> exclude_zones: [\"가축사육제한구역\"], "
        "'그린벨트 제외'/'개발제한구역 제외' -> exclude_zones: [\"개발제한구역\"], '보전산지 제외' -> exclude_zones: [\"보전산지\"], "
        "'상수원보호구역 제외' -> exclude_zones: [\"상수원보호구역\"]. (절대 location_keywords에 넣지 마세요!)\n"
        "   - 지형/경사/형상 조건: '평지' -> topo_height=\"평지\", '완경사'/'경사 완만한' -> topo_height=\"평지·완경사\", "
        "'급경사 제외' -> topo_height=\"exclude_steep\", '경사도 N도 이하' -> max_slope_deg=N(숫자), "
        "'자루형 제외' -> topo_shape=\"exclude_flag\", '정방형/네모난/사다리형' -> topo_shape=\"good_shape\".\n"
        "   - 금액은 원 단위 정수(1억=100000000, 2억=200000000, 5천만=50000000). 없으면 null.\n\n"
        "출력 JSON 스키마:\n"
        "{\n"
        '  "regions": [],\n'
        '  "sigungu": null,\n'
        '  "emd": null,\n'
        '  "location_keywords": [],\n'
        '  "property_types": [],\n'
        '  "keywords_or": [],\n'
        '  "include_zones": [],\n'
        '  "exclude_zones": [],\n'
        '  "topo_height": null,\n'
        '  "topo_shape": null,\n'
        '  "max_slope_deg": null,\n'
        '  "max_price": null,\n'
        '  "min_price": null,\n'
        '  "exclude_share": false,\n'
        '  "road_required": null,\n'
        '  "no_nongchijeung": null,\n'
        '  "special_rights_include": [],\n'
        '  "special_rights_exclude": [],\n'
        '  "grades": [],\n'
        '  "safety_mode": "all",\n'
        '  "soft_preferences": [],\n'
        '  "interpretation": "한국어 1줄 자연어 해석 요약"\n'
        "}"
    )


def _call_free_ai_text_to_filter(
    raw_query: str,
    allowed_property_types: list[str],
) -> tuple[dict[str, Any] | None, str]:
    """Call live free AI APIs (Gemini 3.1 Flash Lite -> SiliconFlow -> Cohere, 5s timeout).

    Strictly ZERO raw SQL generation — outputs validated filter JSON only.
    """
    try:
        import requests
    except ImportError:
        return None, ""

    gm_keys = _get_free_ai_keys("GEMINI_API_KEYS", "GEMINI_API_KEY")
    sf_keys = _get_free_ai_keys("SILICONFLOW_API_KEYS", "SILICONFLOW_API_KEY")
    co_keys = _get_free_ai_keys("COHERE_API_KEYS", "COHERE_API_KEY")
    if not (gm_keys or sf_keys or co_keys):
        return None, ""

    prompt = _build_llm_prompt(raw_query, allowed_property_types)

    # 1. Google Gemini (Fastest live provider: 5/5 free keys 200 OK ~0.9s on gemini-3.1-flash-lite)
    if gm_keys:
        rot_gm = _rotated_keys(gm_keys)
        for gm_model in _GEMINI_FAST_MODELS:
            for key in rot_gm[:3]:
                tag = f"gemini:{gm_model}:{key[-6:]}"
                if _is_key_in_cooldown(tag):
                    continue
                try:
                    resp = requests.post(
                        f"https://generativelanguage.googleapis.com/v1beta/models/{gm_model}:generateContent",
                        params={"key": key},
                        json={
                            "contents": [{"parts": [{"text": prompt}]}],
                            "generationConfig": {
                                "temperature": 0.0,
                                "responseMimeType": "application/json",
                            },
                        },
                        timeout=_AI_TIMEOUT_SEC,
                    )
                    if resp.status_code == 200:
                        cands = resp.json().get("candidates") or []
                        if cands:
                            parts = cands[0].get("content", {}).get("parts") or []
                            txt = "".join(
                                p.get("text", "")
                                for p in parts
                                if isinstance(p, dict) and not p.get("thought")
                            )
                            parsed = _parse_json_text(txt)
                            if parsed:
                                return parsed, f"Gemini AI ({gm_model})"
                    elif resp.status_code == 404:
                        break
                    elif resp.status_code in (401, 403, 429):
                        _mark_key_cooldown(tag, 180.0)
                except Exception:
                    continue

    # 2. SiliconFlow fallback (skipped quickly if balance/auth cooldown active)
    if sf_keys:
        for base in ("https://api.siliconflow.com/v1", "https://api.siliconflow.cn/v1"):
            for key in sf_keys[:2]:
                tag = f"sf:{base}:{key[-6:]}"
                if _is_key_in_cooldown(tag):
                    continue
                try:
                    resp = requests.post(
                        f"{base}/chat/completions",
                        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                        json={
                            "model": "Qwen/Qwen2.5-7B-Instruct",
                            "messages": [
                                {"role": "system", "content": "Output valid JSON only. No markdown, no SQL."},
                                {"role": "user", "content": prompt},
                            ],
                            "temperature": 0.0,
                            "max_tokens": 420,
                        },
                        timeout=_AI_TIMEOUT_SEC,
                    )
                    if resp.status_code == 200:
                        parsed = _parse_json_text(resp.json()["choices"][0]["message"]["content"])
                        if parsed:
                            return parsed, "SiliconFlow AI (Qwen2.5-7B)"
                    elif resp.status_code in (401, 402, 429):
                        _mark_key_cooldown(tag)
                except Exception:
                    continue

    # 3. Cohere fallback (skipped quickly if trial-limit 429 cooldown active)
    if co_keys:
        for co_model in ("command-r-plus-08-2024", "command-r-08-2024"):
            for key in co_keys[:2]:
                tag = f"cohere:{key[-6:]}"
                if _is_key_in_cooldown(tag):
                    continue
                try:
                    resp = requests.post(
                        "https://api.cohere.com/v2/chat",
                        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                        json={
                            "model": co_model,
                            "messages": [{"role": "user", "content": prompt}],
                        },
                        timeout=_AI_TIMEOUT_SEC,
                    )
                    if resp.status_code == 200:
                        content = resp.json().get("message", {}).get("content", [])
                        parsed = _parse_json_text(
                            "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
                        )
                        if parsed:
                            return parsed, f"Cohere AI ({co_model})"
                    elif resp.status_code in (401, 402, 429):
                        _mark_key_cooldown(tag)
                        break
                    elif resp.status_code == 404:
                        break
                except Exception:
                    continue

    return None, ""


# ---------------------------------------------------------------------------
# Reference dictionaries for Strengthened Local Rule Parser
# ---------------------------------------------------------------------------

_REGION_PATTERNS: list[tuple[str, list[str]]] = [
    (r"(?<![가-힣])수도권", ["서울", "경기", "인천"]),
    (r"(?<![가-힣])서울(?:특별시|시)?", ["서울"]),
    (r"(?<![가-힣])경기(?:도)?", ["경기"]),
    (r"(?<![가-힣])인천(?:광역시|시)?", ["인천"]),
    (r"(?<![가-힣])부산(?:광역시|시)?", ["부산"]),
    (r"(?<![가-힣])대구(?:광역시|시)?", ["대구"]),
    (r"(?<![가-힣])대전(?:광역시|시)?", ["대전"]),
    (r"(?<![가-힣])광주(?:광역시|시)?", ["광주"]),
    (r"(?<![가-힣])울산(?:광역시|시)?", ["울산"]),
    (r"(?<![가-힣])세종(?:특별자치시|시)?", ["세종"]),
    (r"(?<![가-힣])강원(?:특별자치도|도)?", ["강원"]),
    (r"(?<![가-힣])(?:충청북도|충북)", ["충북"]),
    (r"(?<![가-힣])(?:충청남도|충남)", ["충남"]),
    (r"(?<![가-힣])(?:전북특별자치도|전라북도|전북)", ["전북"]),
    (r"(?<![가-힣])(?:전라남도|전남)", ["전남"]),
    (r"(?<![가-힣])(?:경상북도|경북)", ["경북"]),
    (r"(?<![가-힣])(?:경상남도|경남)", ["경남"]),
    (r"(?<![가-힣])제주(?:특별자치도|도|시)?", ["제주"]),
]

_PROPERTY_TYPE_PATTERNS: list[tuple[str, str]] = [
    (r"도시형\s*생활주택|도시생활주택", "도시형생활주택"),
    (r"임야|산지|야산|산림", "임야"),
    (r"농지|전답|과수원|논밭", "농지"),
    (r"대지(?![권])", "대지"),
    (r"근린상가|근린생활시설|상가|점포|상업시설", "근린상가"),
    (r"아파트|주상복합", "아파트"),
    (r"다세대주택|다세대|빌라|연립주택|연립", "다세대/빌라"),
    (r"오피스텔", "오피스텔"),
    (r"다가구주택|다가구|근린주택|단독주택|단독", "단독주택"),
    (r"공장|창고|지식산업센터", "공장/창고"),
    (r"숙박시설|생활숙박시설", "숙박시설"),
    (r"토지|잡종지|땅", "토지"),
]

_RIGHT_PATTERNS: list[tuple[str, str]] = [
    (r"유치권", "유치권"),
    (r"법정지상권|지상권", "법정지상권"),
    (r"선순위\s*임차인|대항력\s*임차인|선순위\s*전세|보증금\s*인수|임차\s*보증금", "선순위임차인"),
    (r"선순위\s*가등기|보전\s*가등기|담보\s*가등기|가등기", "선순위가등기"),
    (r"선순위\s*가처분|처분금지\s*가처분|가처분", "선순위가처분"),
    (r"위반건축물|불법건축물|불법증축|위반건물", "위반건축물"),
    (r"대지권\s*미등기|토지\s*별도등기|별도등기", "대지권미등기·별도등기"),
    (r"분묘기지권|분묘|제시외", "분묘기지권·제시외"),
    (r"당해세|압류재산", "당해세·공매특수"),
    (r"명도리스크|명도\s*위험", "재매각·명도리스크"),
]

_ZONE_PATTERNS: list[tuple[str, str]] = [
    # --- 타법령 주요 규제구역 (specific -> general, including fuzzy/typo aliases) ---
    (r"가축\s*사육\s*제한\s*구역|가축\s*제한\s*구역|가축\s*사육\s*제한|가축\s*제한|축사\s*제한\s*구역|축사\s*제한|가축\s*분뇨(?:\s*제한)?|분뇨\s*법", "가축사육제한구역"),
    (r"개발\s*제한\s*구역|그린\s*벨트|그린\s*밸트|개제구|(?<![A-Za-z0-9])[Gg][Bb](?![A-Za-z0-9])", "개발제한구역"),
    (r"도시\s*자연\s*공원\s*구역", "도시자연공원구역"),
    (r"시가화\s*조정\s*구역", "시가화조정구역"),
    (r"수산\s*자원\s*보호\s*구역", "수산자원보호구역"),
    (r"입지\s*규제\s*최소\s*구역", "입지규제최소구역"),
    (r"준\s*보전\s*산지|준\s*보전\s*임야", "준보전산지"),
    (r"보전\s*산지|임업용\s*산지|공익용\s*산지|보전\s*임야", "보전산지"),
    (r"상수원\s*보호\s*구역|상수원\s*보호|상수원\s*구역", "상수원보호구역"),
    (r"수질\s*보전\s*특별\s*대책\s*지역|수질\s*보전\s*특별\s*대책|특별\s*대책\s*지역", "수질보전특별대책지역"),
    (r"수변\s*구역", "수변구역"),
    (r"배출\s*시설\s*설치\s*제한\s*지역|배출\s*시설\s*제한", "배출시설설치제한지역"),
    (r"공장\s*설립\s*제한\s*지역", "공장설립제한지역"),
    (r"공장\s*설립\s*승인\s*지역", "공장설립승인지역"),
    (r"군사\s*(?:기지\s*및\s*군사)?\s*시설\s*보호\s*구역|군사\s*보호\s*구역|제한\s*보호\s*구역|통제\s*보호\s*구역|대공\s*방어\s*협조\s*구역", "군사시설보호구역"),
    (r"비행\s*안전\s*(?:제\d)?\s*구역|비행\s*안전", "비행안전"),
    (r"농업\s*진흥\s*구역|농업\s*진흥\s*지역|절대\s*농지", "농업진흥구역"),
    (r"농업\s*보호\s*구역", "농업보호구역"),
    (r"자연\s*보전\s*권역", "자연보전권역"),
    (r"과밀\s*억제\s*권역", "과밀억제권역"),
    (r"성장\s*관리\s*권역|성장\s*관리\s*계획\s*구역", "성장관리권역"),
    (r"(?:제\d종\s*)?지구\s*단위\s*계획\s*구역|지구\s*단위\s*계획|지단\s*구역|(?<![가-힣])지단(?![가-힣])", "지구단위계획구역"),
    (r"문화재\s*보호\s*구역|문화\s*유산\s*보호\s*구역|역사\s*문화\s*환경\s*보존\s*지역", "문화재보호구역"),
    (r"소하천\s*구역|하천\s*구역", "하천구역"),
    (r"접도\s*구역", "접도구역"),
    (r"자연\s*공원|국립\s*공원|도립\s*공원|군립\s*공원", "자연공원"),
    (r"재정비\s*촉진\s*지구|토지\s*거래\s*(?:계약에\s*관한\s*)?허가\s*구역|토허제", "재정비촉진지구"),
    # --- 주요 용도지구 (국토계획법) ---
    (r"자연\s*취락\s*지구|취락\s*지구", "자연취락지구"),
    (r"집단\s*취락\s*지구", "집단취락지구"),
    (r"(?:주거|산업[·\s]?유통|관광[·\s]?휴양|복합)?\s*개발\s*진흥\s*지구", "개발진흥지구"),
    (r"방화\s*지구", "방화지구"),
    (r"(?:자연|시가지|특화|중점)?\s*경관\s*지구", "경관지구"),
    (r"고도\s*지구", "고도지구"),
    (r"(?:역사문화환경|중요시설물|생태계|상대|절대)?\s*보호\s*지구", "보호지구"),
    (r"특정\s*용도\s*제한\s*지구", "특정용도제한지구"),
    (r"방재\s*지구", "방재지구"),
    (r"복합\s*용도\s*지구", "복합용도지구"),
    # --- 21개 용도지역 전체 (specific -> general) ---
    # 주거지역 6종
    (r"제?\s*1\s*종\s*전용\s*주거\s*지역|1\s*종\s*전용\s*주거", "제1종전용주거지역"),
    (r"제?\s*2\s*종\s*전용\s*주거\s*지역|2\s*종\s*전용\s*주거", "제2종전용주거지역"),
    (r"제?\s*1\s*종\s*일반\s*주거\s*지역|1\s*종\s*일반\s*주거|1\s*종\s*주거", "제1종일반주거지역"),
    (r"제?\s*2\s*종\s*일반\s*주거\s*지역|2\s*종\s*일반\s*주거|2\s*종\s*주거", "제2종일반주거지역"),
    (r"제?\s*3\s*종\s*일반\s*주거\s*지역|3\s*종\s*일반\s*주거|3\s*종\s*주거", "제3종일반주거지역"),
    (r"준\s*주거\s*지역|준\s*주거", "준주거지역"),
    (r"전용\s*주거\s*지역|전용\s*주거", "전용주거지역"),
    (r"일반\s*주거\s*지역|일반\s*주거|주거\s*지역|(?<![가-힣])주거지(?![역])", "주거지역"),
    # 상업지역 4종
    (r"중심\s*상업\s*지역|중심\s*상업", "중심상업지역"),
    (r"일반\s*상업\s*지역|일반\s*상업", "일반상업지역"),
    (r"근린\s*상업\s*지역|근린\s*상업", "근린상업지역"),
    (r"유통\s*상업\s*지역|유통\s*상업", "유통상업지역"),
    (r"상업\s*지역|(?<![가-힣])상업지(?![역])", "상업지역"),
    # 공업지역 3종
    (r"전용\s*공업\s*지역|전용\s*공업", "전용공업지역"),
    (r"일반\s*공업\s*지역|일반\s*공업", "일반공업지역"),
    (r"준\s*공업\s*지역|준\s*공업", "준공업지역"),
    (r"공업\s*지역|(?<![가-힣])공업지(?![역])", "공업지역"),
    # 녹지지역 3종
    (r"자연\s*녹지\s*지역|자연\s*녹지", "자연녹지지역"),
    (r"보전\s*녹지\s*지역|보전\s*녹지", "보전녹지지역"),
    (r"생산\s*녹지\s*지역|생산\s*녹지", "생산녹지지역"),
    (r"녹지\s*지역", "녹지지역"),
    # 관리지역 3종
    (r"계획\s*관리\s*지역|계획\s*관리", "계획관리지역"),
    (r"생산\s*관리\s*지역|생산\s*관리", "생산관리지역"),
    (r"보전\s*관리\s*지역|보전\s*관리", "보전관리지역"),
    (r"관리\s*지역", "관리지역"),
    # 농림·자연환경보전·도시지역
    (r"농림\s*지역|(?<![가-힣])농림지(?![역])", "농림지역"),
    (r"자연\s*환경\s*보전\s*지역|자연\s*환경\s*보전|자보\s*지역", "자연환경보전지역"),
    (r"도시\s*지역", "도시지역"),
]

_TRAIL_PARTICLE = r"(?:인데|이고|이며|이나|중에|중|에서|으로|로|에|의|은|는|이|가|을|를|만|도)?"
_NEG_AFTER_RIGHT = (
    r"(?:이|가|은|는|에|을|를|도)?\s*"
    r"(?:안\s*걸리\w*|안걸리\w*|걸리지\s*않\w*|안\s*받\w*|안\s*묶\w*|묶이지\s*않\w*|"
    r"없는|없음|없고|없어야|아닌|아님|제외\w*|빼고|말고|미해당\w*|미적용\w*|불포함|무관\w*|해제\w*|피하\w*|피해\w*|벗어난|밖\w*)"
)

_STOP_TOKENS: set[str] = {
    "의", "에", "에서", "으로", "로", "은", "는", "이", "가", "을", "를", "도", "만",
    "와", "과", "하고", "및", "또는", "이나", "인데", "이고", "이며", "인",
    "있는", "없는", "아닌", "아님", "빼고", "제외", "말고", "중", "중에", "중에서",
    "옆에", "옆", "근처", "주변", "쪽", "정도", "같은", "위한", "대한", "관한",
    "물건", "부동산", "매물", "경매", "찾아줘", "찾아", "보여줘", "검색", "추천", "좀",
    "알려줘", "해줘", "해주세요", "있나요", "있어요", "있을까", "것", "거",
    "이상", "이하", "미만", "초과", "가능한", "가능", "이하의", "이상의",
    "필요없는", "필요없음", "필요한", "필요", "불요",
}


def _mask_span(chars: list[str], start: int, end: int) -> None:
    for i in range(max(0, start), min(len(chars), end)):
        chars[i] = " "


def _add_unique(lst: list[str], value: str) -> None:
    if value and value not in lst:
        lst.append(value)


def _add_chip(chips: list[dict[str, str]], label: str, chip_type: str) -> None:
    if label and not any(c["label"] == label and c["type"] == chip_type for c in chips):
        chips.append({"label": label, "type": chip_type})


def _empty_result(raw: str = "") -> dict[str, Any]:
    return {
        "raw_query": raw,
        "max_price": None,
        "min_price": None,
        "regions": [],
        "region": "",
        "sigungu": None,
        "emd": None,
        "location_keywords": [],
        "property_types": [],
        "include_rights": [],
        "exclude_rights": [],
        "special_rights_include": [],
        "special_rights_exclude": [],
        "include_zones": [],
        "exclude_zones": [],
        "topo_height": None,
        "topo_shape": None,
        "max_slope_deg": None,
        "grades": [],
        "farmland_cert_required": None,
        "no_nongchijeung": None,
        "require_road_access": None,
        "road_required": None,
        "road_status": None,
        "share_filter": "all",
        "exclude_share": False,
        "min_fail_count": None,
        "source": None,
        "status": None,
        "safety_mode": "all",
        "keywords_or": [],
        "soft_preferences": [],
        "interpretation": "",
        "parser_mode": "local_fast",
        "ai_provider": "",
        "cache_hit": False,
        "remaining_keywords": [],
        "unrecognized_tokens": [],
        "translator_stage": "rule",
        "law_aliases_resolved": [],
        "permit_blueprint": None,
        "is_permit_mode": False,
        "parsed_chips": [],
        "relaxation_tiers": [],
    }


def _sync_alias_fields(res: dict[str, Any]) -> None:
    """Keep all legacy + structured API field names strictly synchronized."""
    res["region"] = res["regions"][0] if res["regions"] else ""
    res["special_rights_include"] = list(res["include_rights"])
    res["special_rights_exclude"] = list(res["exclude_rights"])
    res["exclude_share"] = res["share_filter"] == "exclude_share"
    res["road_required"] = res["require_road_access"]
    if res["farmland_cert_required"] is False:
        res["no_nongchijeung"] = True
    elif res["farmland_cert_required"] is True:
        res["no_nongchijeung"] = False
    else:
        res["no_nongchijeung"] = None


def _rebuild_chips(res: dict[str, Any]) -> list[dict[str, str]]:
    chips: list[dict[str, str]] = []
    bp = res.get("permit_blueprint")
    if isinstance(bp, dict) and (bp.get("short_name") or bp.get("key") or bp.get("business_name")):
        bp_label = str(bp.get("short_name") or bp.get("key") or bp.get("business_name")).strip()
        _add_chip(chips, f"🏛 인허가분석: {bp_label} (4관문)", "permit")
    for law_item in (res.get("law_aliases_resolved") or [])[:2]:
        if isinstance(law_item, dict):
            al = str(law_item.get("alias") or "").strip()
            off = str(law_item.get("official_name") or "").strip()
            if al and off and al != off:
                _add_chip(chips, f"⚖ 법령: {al} → {off}", "law")
            elif off:
                _add_chip(chips, f"⚖ 법령: {off}", "law")
    if res["min_price"] is not None:
        _add_chip(chips, f"최저가 ≥ {_format_korean_price(res['min_price'])}", "price")
    if res["max_price"] is not None:
        _add_chip(chips, f"최저가 ≤ {_format_korean_price(res['max_price'])}", "price")
    if res["safety_mode"] == "safe":
        _add_chip(chips, "고위험 제외(안전)", "grade")
    if res.get("max_slope_deg") is not None:
        _add_chip(chips, f"⛰️ 경사 ≤ {res['max_slope_deg']:g}°", "road")
    if res.get("topo_height"):
        th_lbl = "급경사·고지 제외" if res["topo_height"] == "exclude_steep" else str(res["topo_height"])
        _add_chip(chips, f"⛰️ 지형: {th_lbl}", "road")
    if res.get("topo_shape"):
        tf_lbl = "자루형 제외" if res["topo_shape"] == "exclude_flag" else ("정형 필지" if res["topo_shape"] == "good_shape" else str(res["topo_shape"]))
        _add_chip(chips, f"📐 형상: {tf_lbl}", "road")
    for r in res["regions"]:
        _add_chip(chips, f"지역: {r}", "region")
    sub_locs: list[str] = []
    if res.get("sigungu"):
        _add_unique(sub_locs, str(res["sigungu"]))
    if res.get("emd"):
        _add_unique(sub_locs, str(res["emd"]))
    for lk in res.get("location_keywords") or []:
        if not any(lk in s for s in sub_locs):
            _add_unique(sub_locs, lk)
    if sub_locs:
        _add_chip(chips, f"세부지역: {' · '.join(sub_locs[:4])}", "region")
    for pt in res["property_types"]:
        _add_chip(chips, f"물건: {pt}", "type")
    if res["source"]:
        _add_chip(chips, f"출처: {res['source']}", "source")
    if res["status"]:
        _add_chip(chips, f"상태: {res['status']}", "status")
    if res["grades"]:
        if res["grades"] == ["A", "B"]:
            _add_chip(chips, "등급: A·B (해결가능)", "grade")
        else:
            _add_chip(chips, f"등급: {'·'.join(res['grades'])}", "grade")
    for r in res["include_rights"]:
        if r == "지분" and res["share_filter"] == "share_only":
            continue
        _add_chip(chips, f"특수권리: {r}", "right")
    for r in res["exclude_rights"]:
        if r == "지분" and res["share_filter"] == "exclude_share":
            continue
        if res["safety_mode"] == "safe" and r in _HIGH_RISK_RIGHTS:
            continue
        _add_chip(chips, f"{r} 제외", "right_exclude")
    for zn in res.get("include_zones") or []:
        _add_chip(chips, f"용도·구역: {zn}", "attr")
    for zn in res.get("exclude_zones") or []:
        _add_chip(chips, f"{zn} 제외", "right_exclude")
    if res["farmland_cert_required"] is False:
        _add_chip(chips, "농취증 불요", "attr")
    elif res["farmland_cert_required"] is True:
        _add_chip(chips, "농취증 필요", "attr")
    if res["road_status"] in ("접도(차량가능)", "접도 확인"):
        _add_chip(chips, "도로: 접도(차량가능)", "attr")
    elif res["road_status"] == "세로(차량불가)":
        _add_chip(chips, "도로: 세로(차량불가)", "attr")
    elif res["road_status"] == "맹지" or res["require_road_access"] is False:
        _add_chip(chips, "도로: 맹지", "attr")
    elif res["require_road_access"] is True:
        _add_chip(chips, "도로: 접도(차량가능)", "attr")
    if res["share_filter"] == "exclude_share":
        _add_chip(chips, "지분 제외", "attr")
    elif res["share_filter"] == "share_only":
        _add_chip(chips, "지분 물건만", "attr")
    if res["min_fail_count"] is not None:
        _add_chip(chips, f"유찰 {res['min_fail_count']}회 이상", "attr")
    if res["keywords_or"]:
        _add_chip(chips, f"키워드: {'·'.join(res['keywords_or'][:5])}", "keyword")
    return chips


def _parse_local_rules(raw: str) -> dict[str, Any]:
    """Strengthened deterministic <2ms Korean auction query parser with zero filler leakage."""
    result = _empty_result(raw)
    if not raw:
        return result

    work = list(raw)

    def current_text() -> str:
        return "".join(work)

    # 0a. Korean Law Nickname & Typo Expansion (분뇨법, 국계법, 산지법, 그린벨트, 팔당 등)
    try:
        from backend.permit_advisor import (
            PERMIT_ACTION_INTENT_RE,
            detect_permit_intent,
            expand_law_aliases,
            is_novel_permit_query,
        )

        law_info = expand_law_aliases(raw)
        if law_info.get("matched"):
            result["law_aliases_resolved"] = list(law_info["matched"])
            for zn in law_info.get("inferred_exclude_zones") or []:
                _add_unique(result["exclude_zones"], zn)
            for zn in law_info.get("inferred_include_zones") or []:
                _add_unique(result["include_zones"], zn)
            for sp_s, sp_e in law_info.get("matched_spans") or []:
                _mask_span(work, sp_s, sp_e)

        # 0b. Built-in 4-Gate Permit Intent Hook (instant <1ms; novel business AI runs in parse_nl_query)
        bp_local = detect_permit_intent(raw, use_ai=False, allow_fallback=False)
        novel_permit_hint = (bp_local is None) and is_novel_permit_query(raw)
        has_permit_build_cue = bool(PERMIT_ACTION_INTENT_RE.search(raw)) or bool(
            re.search(
                r"땅|토지|임야|대지|농지|부지|계획관리|생산관리|보전관리|자연녹지|"
                r"분뇨법|가축|강아지|애견|반려견|반려동물|펫|태양광|스마트팜|전원주택|농막|체류형쉼터|귀농|귀촌|축사|목장",
                raw,
            )
        )
        if bp_local is not None:
            result["permit_blueprint"] = bp_local
            result["is_permit_mode"] = True
            matched_trig = str(bp_local.get("matched_trigger") or "").strip()
            if matched_trig:
                for m_tr in list(re.finditer(rf"{re.escape(matched_trig)}{_TRAIL_PARTICLE}", current_text())):
                    _mask_span(work, m_tr.start(), m_tr.end())
            for m_act in list(
                re.finditer(
                    r"만들고\s*싶\w*|만들고|만들기|창업|인허가|허가|영업\s*등록|등록|신축|개업|설립|용도변경|부지|운영\s*가능\w*",
                    current_text(),
                )
            ):
                _mask_span(work, m_act.start(), m_act.end())
        elif novel_permit_hint:
            for m_act in list(
                re.finditer(
                    r"만들고\s*싶\w*|만들고|만들기|창업|인허가|허가|영업\s*등록|등록|신축|개업|설립|용도변경|부지|운영\s*가능\w*",
                    current_text(),
                )
            ):
                _mask_span(work, m_act.start(), m_act.end())
    except Exception:
        bp_local = None
        novel_permit_hint = False
        has_permit_build_cue = False

    # 1. Price parsing (range first, then bounded/bare prices)
    text = current_text()
    for m in list(_PRICE_RANGE_RE.finditer(text)):
        m1 = _SINGLE_PRICE_RE.search(m.group("p1"))
        m2 = _SINGLE_PRICE_RE.search(m.group("p2"))
        if m1 and m2:
            v1, v2 = _match_to_won(m1), _match_to_won(m2)
            result["min_price"] = min(v1, v2)
            result["max_price"] = max(v1, v2)
            _mask_span(work, m.start(), m.end())

    text = current_text()
    for m in list(_PRICE_BOUND_RE.finditer(text)):
        pm = _SINGLE_PRICE_RE.search(m.group("price"))
        if not pm:
            continue
        won = _match_to_won(pm)
        if won <= 0:
            continue
        bound = (m.group("bound") or "").strip()
        if bound in ("이상", "초과", "부터", "넘는", "위"):
            result["min_price"] = won
        else:
            result["max_price"] = won
        _mask_span(work, m.start(), m.end())

    # 2. Farmland certificate (must run before generic rights & property types)
    text = current_text()
    m_farm_no = re.search(
        r"(?:농취증|농지취득자격증명(?:서)?)(?:이|을|은|도)?\s*"
        r"(?:필요\s*없\w*|불요|불필요|안\s*필요\w*|없어도\s*되\w*|없는|없음|제외\w*|미필요|면제|미제출\s*가능)",
        text,
    )
    if m_farm_no:
        result["farmland_cert_required"] = False
        _mask_span(work, m_farm_no.start(), m_farm_no.end())
    else:
        m_farm_yes = re.search(
            r"(?:농취증|농지취득자격증명(?:서)?)(?:이|을|은)?\s*"
            r"(?:필요\w*|필수\w*|있어야\w*|요함|제출\w*)",
            text,
        )
        if m_farm_yes:
            result["farmland_cert_required"] = True
            _mask_span(work, m_farm_yes.start(), m_farm_yes.end())

    # 3. Road access (세로(차량불가) / 접도(차량가능) / 맹지)
    text = current_text()
    m_road_narrow = re.search(
        rf"(?:세로\s*불가|차량\s*불가|세로\s*\(불\)|세로\s*\(차량불가\)){_TRAIL_PARTICLE}",
        text,
    )
    if m_road_narrow:
        result["require_road_access"] = True
        result["road_status"] = "세로(차량불가)"
        _mask_span(work, m_road_narrow.start(), m_road_narrow.end())
    else:
        m_road_yes = re.search(
            r"맹지(?:가|는|이|을)?\s*(?:아닌|아님|제외\w*|빼고|없는|없음|말고)"
            r"|(?:포장\s*도로|현황\s*도로|아스팔트\s*도로)(?:가|에|와|랑)?\s*(?:옆에\s*있는|옆에|붙은|붙어\s*있는|접한|접해\s*있는|있는|있고|인접\w*|낀)?"
            r"|도로(?:가|에|와|랑)?\s*(?:바로\s*)?(?:옆에\s*있는|옆에\s*있고|옆에|붙은|붙어\s*있는|접한|접해\s*있는|접면\w*|있는|있고|인접\w*|낀|끼고\s*있는|닿은|닿아\s*있는|연결\w*|접도\w*)"
            r"|길(?:이|에)?\s*(?:바로\s*)?(?:붙은|붙어\s*있는|있는|있고|옆에\s*있는|옆에|접한|접해\s*있는|연결\w*|뚫린|통하는)"
            r"|차(?:량)?(?:가|이)?\s*(?:들어가는|들어갈\s*수\s*있는|진입\s*가능\w*|접근\s*가능\w*|다니는|통행\s*가능\w*)"
            r"|접도(?:\s*(?:양호|가능|확인|있는|있음|필수|되는|조건))?",
            text,
        )
        if m_road_yes:
            result["require_road_access"] = True
            result["road_status"] = "접도(차량가능)"
            _mask_span(work, m_road_yes.start(), m_road_yes.end())
        else:
            m_road_no = re.search(rf"맹지{_TRAIL_PARTICLE}", text)
            if m_road_no:
                result["require_road_access"] = False
                result["road_status"] = "맹지"
                _mask_span(work, m_road_no.start(), m_road_no.end())

    # 3b. Terrain / Slope / Parcel Shape (산 경사도 · 평지 · 완경사 · 급경사 제외 · 자루형 제외)
    text = current_text()
    m_slope_deg = re.search(
        r"(?:평균\s*)?경사(?:도)?(?:가|는|이)?\s*(\d{1,2}(?:\.\d+)?)\s*도?\s*(?:이하|미만|이내|안쪽|낮은)",
        text,
    )
    if m_slope_deg:
        try:
            result["max_slope_deg"] = float(m_slope_deg.group(1))
        except ValueError:
            pass
        _mask_span(work, m_slope_deg.start(), m_slope_deg.end())
    text = current_text()
    m_no_steep = re.search(
        r"(?:급경사|고지대?)(?:가|는|이|을)?\s*(?:제외\w*|빼고|말고|아닌|아님|없는|없음)",
        text,
    )
    if m_no_steep:
        result["topo_height"] = "exclude_steep"
        _mask_span(work, m_no_steep.start(), m_no_steep.end())
    else:
        m_gentle = re.search(
            r"(?:경사(?:도)?(?:가|는|이)?\s*(?:완만\w*|낮\w*|적\w*|없\w*|안\s*가파른)|완만\w*\s*(?:경사(?:도)?|산)?|완경사)",
            text,
        )
        if m_gentle:
            result["topo_height"] = "평지·완경사"
            _mask_span(work, m_gentle.start(), m_gentle.end())
        else:
            m_flat = re.search(rf"(?:평지|평탄\w*){_TRAIL_PARTICLE}", text)
            if m_flat:
                result["topo_height"] = "평지"
                _mask_span(work, m_flat.start(), m_flat.end())
            else:
                m_steep = re.search(rf"급경사{_TRAIL_PARTICLE}", text)
                if m_steep:
                    result["topo_height"] = "급경사"
                    _mask_span(work, m_steep.start(), m_steep.end())
    text = current_text()
    m_no_flag = re.search(r"(?:자루형|삼각형)(?:은|는|이|을)?\s*(?:제외\w*|빼고|말고|아닌|아님)", text)
    if m_no_flag:
        result["topo_shape"] = "exclude_flag"
        _mask_span(work, m_no_flag.start(), m_no_flag.end())
    else:
        m_good_shape = re.search(r"(?:정방형|사다리형|네모난|반듯한)", text)
        if m_good_shape:
            result["topo_shape"] = "good_shape"
            _mask_span(work, m_good_shape.start(), m_good_shape.end())

    # 4. Share filter (지분 빼고 / 지분만)
    text = current_text()
    m_share_ex = re.search(
        r"(?:공유)?지분(?:물건|매각|경매)?(?:은|는|이|을|가)?\s*(?:빼고|제외\w*|말고|아닌|아님|없는|없음|안\s*봄|제거)"
        r"|전체\s*지분(?:만)?|단독\s*소유",
        text,
    )
    if m_share_ex:
        result["share_filter"] = "exclude_share"
        _add_unique(result["exclude_rights"], "지분")
        _mask_span(work, m_share_ex.start(), m_share_ex.end())
    else:
        m_share_only = re.search(
            rf"(?:공유)?지분(?:물건|매각|경매)?(?:만)?{_TRAIL_PARTICLE}",
            text,
        )
        if m_share_only:
            result["share_filter"] = "share_only"
            _add_unique(result["include_rights"], "지분")
            _mask_span(work, m_share_only.start(), m_share_only.end())

    # 5. Fail count (유찰 N회 이상)
    text = current_text()
    m_fail = re.search(
        r"유찰\s*(\d+)\s*(?:회|번)\s*(?:이상|초과)?|(\d+)\s*(?:회|번)\s*(?:이상\s*)?유찰|(\d+)\s*유찰",
        text,
    )
    if m_fail:
        num = next(g for g in m_fail.groups() if g is not None)
        result["min_fail_count"] = int(num)
        _mask_span(work, m_fail.start(), m_fail.end())

    # 6. Source (파산재산 / 온비드공매 / 대법원경매)
    text = current_text()
    m_src_bank = re.search(
        rf"(?:파산자\s*재산|파산\s*재산|파산\s*부동산|파산\s*관재인|파산|회생\s*재산){_TRAIL_PARTICLE}",
        text,
    )
    if m_src_bank:
        result["source"] = "파산재산"
        _mask_span(work, m_src_bank.start(), m_src_bank.end())
    else:
        m_src_onbid = re.search(rf"(?:온비드\s*공매|온비드|공매|캠코){_TRAIL_PARTICLE}", text)
        if m_src_onbid:
            result["source"] = "온비드공매"
            _mask_span(work, m_src_onbid.start(), m_src_onbid.end())
        else:
            m_src_court = re.search(rf"(?:대법원\s*경매|법원\s*경매|대법원|경매){_TRAIL_PARTICLE}", text)
            if m_src_court:
                result["source"] = "대법원경매"
                _mask_span(work, m_src_court.start(), m_src_court.end())

    # 7. Status (신건 / 재매각 / 진행중 / 준비중)
    text = current_text()
    for pat, status_val in (
        (rf"(?:신건|신규\s*물건){_TRAIL_PARTICLE}", "신건"),
        (rf"재매각{_TRAIL_PARTICLE}", "재매각"),
        (rf"(?:진행중|진행\s*물건){_TRAIL_PARTICLE}", "진행중"),
        (rf"준비중{_TRAIL_PARTICLE}", "준비중"),
    ):
        m_st = re.search(pat, text)
        if m_st:
            result["status"] = status_val
            _mask_span(work, m_st.start(), m_st.end())
            break

    # 8. Conversational Solvability / Livable / Clean-title / Safety
    text = current_text()
    m_livable = re.search(
        r"(?:사면\s*)?(?:바로\s*)?(?:입주\s*가능\w*|실거주\w*|바로\s*거주\w*|거주\s*가능\w*|바로\s*살\s*수\s*있\w*)",
        text,
    )
    if m_livable:
        if not result["grades"]:
            result["grades"] = ["A", "B"]
        result["share_filter"] = "exclude_share"
        _add_unique(result["exclude_rights"], "지분")
        for risk_r in ("선순위임차인", "유치권"):
            _add_unique(result["exclude_rights"], risk_r)
        _add_unique(result["soft_preferences"], "실거주·입주용이")
        _mask_span(work, m_livable.start(), m_livable.end())

    text = current_text()
    m_clean = re.search(
        r"(?:낙찰\s*시\s*|매각\s*시\s*|입찰\s*시\s*)?(?:인수\s*조건|인수할\s*권리|인수\s*권리|인수\s*사항|권리\s*하자|하자)(?:이|가|은|는)?\s*(?:없음|없는|없\w*|제로|0)",
        text,
    )
    if m_clean:
        if not result["grades"]:
            result["grades"] = ["A", "B"]
        for risk_r in ("선순위임차인", "선순위가등기", "선순위가처분"):
            _add_unique(result["exclude_rights"], risk_r)
        _add_unique(result["soft_preferences"], "인수조건 없음")
        _mask_span(work, m_clean.start(), m_clean.end())

    text = current_text()
    m_ab = re.search(
        r"(?:깨볼\s*만한|깨질\s*만한|깨기\s*쉬운|해결\s*가능\w*|공략\s*가능\w*|협상\s*가능\w*|검토\s*가능\w*|배척\s*가능\w*|"
        r"B등급\s*이상|A/?B\s*등급|AB등급|고위험\s*(?:제외|빼고|아닌)|적신호\s*(?:제외|빼고)|C등급\s*(?:제외|빼고))",
        text,
        re.IGNORECASE,
    )
    if m_ab:
        result["grades"] = ["A", "B"]
        _mask_span(work, m_ab.start(), m_ab.end())
    else:
        m_a = re.search(r"(?:A\s*등급(?:\s*만)?|A급|청신호(?:\s*만)?|최우수|허점\s*포착)", text, re.IGNORECASE)
        m_b = re.search(r"(?:B\s*등급(?:\s*만)?|B급|황신호(?:\s*만)?)", text, re.IGNORECASE)
        m_c = re.search(r"(?:C\s*등급(?:\s*만)?|C급|적신호(?:\s*만)?|고위험)", text, re.IGNORECASE)
        for m_g, g_code in ((m_a, "A"), (m_b, "B"), (m_c, "C")):
            if m_g:
                _add_unique(result["grades"], g_code)
                _mask_span(work, m_g.start(), m_g.end())

    for m_safe in list(_SAFETY_QUERY_RE.finditer(current_text())):
        result["safety_mode"] = "safe"
        for hr in _HIGH_RISK_RIGHTS:
            _add_unique(result["exclude_rights"], hr)
        _mask_span(work, m_safe.start(), m_safe.end())

    # 9. Special rights (include / exclude)
    for pat, canonical in _RIGHT_PATTERNS:
        text = current_text()
        m_ex = re.search(rf"(?:{pat})\s*{_NEG_AFTER_RIGHT}", text)
        if m_ex:
            _add_unique(result["exclude_rights"], canonical)
            _mask_span(work, m_ex.start(), m_ex.end())
            continue
        m_in = re.search(rf"(?:{pat}){_TRAIL_PARTICLE}", text)
        if m_in:
            _add_unique(result["include_rights"], canonical)
            _mask_span(work, m_in.start(), m_in.end())

    # 10. Regions
    for pat, region_list in _REGION_PATTERNS:
        text = current_text()
        m_reg = re.search(rf"(?:{pat}){_TRAIL_PARTICLE}", text)
        if m_reg:
            for r in region_list:
                _add_unique(result["regions"], r)
            _mask_span(work, m_reg.start(), m_reg.end())

    # 11. Rich Korean Real-Estate Lifestyle / Intent Synonyms -> Property Types & Soft Preferences
    text = current_text()
    is_rural_land_intent = bool(
        re.search(
            r"(?:전원주택\s*(?:짓고|지을|부지|터)|귀농|귀촌|주말농장|농막|텃밭|"
            r"(?:시골|한적|조용\w*).{0,20}(?:땅|토지|전원주택\s*짓))",
            raw,
        )
    )
    if is_rural_land_intent:
        for pt in ("토지", "농지", "임야"):
            _add_unique(result["property_types"], pt)
        _add_unique(result["soft_preferences"], "전원·귀농용 토지")
        for m_rur in list(
            re.finditer(
                r"시골(?:에|에서|의)?|조용히|조용한|한적한|전원주택(?:\s*짓고|\s*지을)?|귀농|귀촌|주말농장|농막|텃밭|살\s*만한|땅(?:이|을|은|는)?",
                current_text(),
            )
        ):
            _mask_span(work, m_rur.start(), m_rur.end())
    elif re.search(r"전원주택|세컨하우스", text):
        for pt in ("단독주택", "토지"):
            _add_unique(result["property_types"], pt)
        _add_unique(result["soft_preferences"], "전원주택")
        for m_ch in list(re.finditer(r"전원주택|세컨하우스", current_text())):
            _mask_span(work, m_ch.start(), m_ch.end())

    # Soft rental / yield / station / size preferences (NEVER leak into LIKE search!)
    has_rental_intent = False
    for pat, pref_label in (
        (r"월세(?:\s*잘\s*나올\w*|\s*나올\w*|\s*받을|\s*수익)?|수익형|임대수익|고수익", "월세·수익형"),
        (r"초역세권|역세권|더블역세권", "역세권 선호"),
        (r"소형|원룸|투룸|소자본|소액", "소형/소액"),
        (r"신축|준신축", "신축 선호"),
        (r"시골|조용히|조용한|한적한", "한적한 환경"),
    ):
        for m_pref in list(re.finditer(pat, current_text())):
            _add_unique(result["soft_preferences"], pref_label)
            if pref_label == "월세·수익형":
                has_rental_intent = True
            _mask_span(work, m_pref.start(), m_pref.end())

    # 11b. Land-use zones & regulatory districts (용도지역·규제구역 — NEVER confuse with location names!)
    for z_pat, z_canon in _ZONE_PATTERNS:
        text = current_text()
        m_z_neg = re.search(rf"(?:{z_pat})\s*{_NEG_AFTER_RIGHT}", text)
        if m_z_neg:
            _add_unique(result["exclude_zones"], z_canon)
            _mask_span(work, m_z_neg.start(), m_z_neg.end())
            continue
        m_z_pos = re.search(rf"(?:{z_pat}){_TRAIL_PARTICLE}", text)
        if m_z_pos:
            _add_unique(result["include_zones"], z_canon)
            _mask_span(work, m_z_pos.start(), m_z_pos.end())

    # Livestock / barn farming intent ("축사 가능", "소/돼지/가축 키울 땅") -> exclude 가축사육제한구역
    if re.search(r"축사\s*(?:가능|지을|짓|부지)|(?:소|돼지|한우|양계|가축)\s*(?:키울|사육\s*가능)", raw):
        _add_unique(result["exclude_zones"], "가축사육제한구역")

    # 12. Explicit Property Types
    explicit_non_generic_types: list[str] = []
    for pat, canonical_type in _PROPERTY_TYPE_PATTERNS:
        text = current_text()
        m_pt = re.search(rf"(?:{pat}){_TRAIL_PARTICLE}", text)
        if m_pt:
            _add_unique(result["property_types"], canonical_type)
            if canonical_type != "토지":
                _add_unique(explicit_non_generic_types, canonical_type)
            _mask_span(work, m_pt.start(), m_pt.end())

    # 12b. Apply 4-Gate Permit Blueprint DB Filter Rules (when in reverse-permit / site-finding mode)
    skip_specialty_like = False
    if bp_local is not None:
        for er in bp_local.get("exclude_rights") or []:
            _add_unique(result["exclude_rights"], str(er))
        for ez in bp_local.get("db_exclude_zones") or []:
            _add_unique(result["exclude_zones"], str(ez))
        if has_permit_build_cue:
            skip_specialty_like = True
            # Keep user's explicit specific property type (e.g. '임야'); otherwise expand from blueprint preferred_types
            if not explicit_non_generic_types and not is_rural_land_intent:
                bp_pts = [str(p).strip() for p in (bp_local.get("preferred_types") or []) if str(p).strip()]
                if bp_pts:
                    result["property_types"] = list(bp_pts)
    elif novel_permit_hint:
        skip_specialty_like = True

    # Conversational "집" / "주거" when no explicit property type found
    text = current_text()
    if not result["property_types"]:
        m_home = re.search(r"(?:살\s*)?집(?:이요|이에요|이|을|은|는|으로|만)?|주거용(?:건물)?", text)
        if m_home:
            for pt in ("아파트", "다세대/빌라", "단독주택", "오피스텔"):
                _add_unique(result["property_types"], pt)
            _mask_span(work, m_home.start(), m_home.end())

    # Rental / yield intent fallback when user didn't specify property type (e.g. "월세 잘 나오는 2억 이하")
    if has_rental_intent and not result["property_types"]:
        for pt in ("오피스텔", "다세대/빌라", "근린상가"):
            _add_unique(result["property_types"], pt)

    # 13. Specialty facility synonyms (주유소, 모텔, 요양원, 캠핑장, etc. — ONLY for existing-facility search, NOT permit land search!)
    if not skip_specialty_like:
        for spec_kw, syns in _SPECIALTY_SYNONYMS.items():
            if spec_kw in raw:
                for s in syns:
                    _add_unique(result["keywords_or"], s)
                for m_sp in list(re.finditer(rf"{re.escape(spec_kw)}(?:만|은|는|이|가|을|를|도)?", current_text())):
                    _mask_span(work, m_sp.start(), m_sp.end())
                result["property_types"] = []

    # 14. Leftover tokens -> ONLY verified Korean locations/entities enter location_keywords!
    #     Conversational filler NEVER leaks into location_keywords, keywords_or, or remaining_keywords!
    leftover_raw = re.sub(r"[,./!?;:()\[\]\"'~]+", " ", current_text())
    loc_tokens: list[str] = []
    other_unrec: list[str] = []

    for tok in leftover_raw.split():
        cleaned = _strip_korean_particle(tok.strip())
        if not cleaned or len(cleaned) <= 1 or cleaned in _STOP_TOKENS:
            continue
        if cleaned in _CONVERSATIONAL_NON_LOCATION_WORDS or _CONV_VERB_ADJ_END_RE.search(cleaned):
            continue

        sg, em, is_place = _resolve_admin_token(cleaned, result["regions"])
        if is_place:
            if sg and not result["sigungu"]:
                result["sigungu"] = sg
            if em and not result["emd"]:
                result["emd"] = em
            _add_unique(loc_tokens, cleaned)
        else:
            _add_unique(other_unrec, cleaned)

    result["location_keywords"] = loc_tokens
    result["remaining_keywords"] = []  # NEVER dump conversational words into LIKE text_query!
    result["unrecognized_tokens"] = other_unrec

    _sync_alias_fields(result)
    result["parsed_chips"] = _rebuild_chips(result)
    pref_suffix = f" ({', '.join(result['soft_preferences'])})" if result["soft_preferences"] else ""
    result["interpretation"] = (
        (" · ".join(c["label"] for c in result["parsed_chips"]) + pref_suffix)
        if result["parsed_chips"]
        else raw
    )
    result["relaxation_tiers"] = build_relaxation_tiers(result)
    return result


# ---------------------------------------------------------------------------
# Smart Step-by-Step Zero-Dead-End Relaxation Engine
# ---------------------------------------------------------------------------

def _filters_signature(f: dict[str, Any]) -> str:
    keys = (
        "regions", "sigungu", "emd", "location_keywords", "property_types",
        "keywords_or", "remaining_keywords", "max_price", "min_price",
        "include_rights", "exclude_rights", "include_zones", "exclude_zones",
        "topo_height", "topo_shape", "max_slope_deg",
        "grades", "road_status", "require_road_access", "farmland_cert_required",
        "share_filter", "safety_mode", "source", "status", "min_fail_count",
    )
    snap = {k: f.get(k) for k in keys}
    return json.dumps(snap, ensure_ascii=False, sort_keys=True)


def build_relaxation_tiers(parsed_filters: dict[str, Any]) -> list[dict[str, Any]]:
    """Build ordered relaxation tiers (Step A -> Step B -> Step C) from parsed filters.

    Ensures conversational searches gracefully broaden when strict criteria yield 0 rows.
    """
    base = copy.deepcopy(parsed_filters)
    _sync_alias_fields(base)
    seen_sigs: set[str] = {_filters_signature(base)}
    tiers: list[dict[str, Any]] = []

    has_primary_non_kw = bool(
        base.get("property_types")
        or base.get("regions")
        or base.get("include_rights")
        or base.get("location_keywords")
    )

    def _add_tier(step: str, label: str, reason: str, cand: dict[str, Any]) -> None:
        _sync_alias_fields(cand)
        sig = _filters_signature(cand)
        if sig not in seen_sigs:
            seen_sigs.add(sig)
            tiers.append({"step": step, "label": label, "reason": reason, "filters": cand})

    # Step A: Drop narrow keywords_or / remaining_keywords (ONLY if another primary filter exists)
    #         and relax strict grades when paired with special rights (e.g. 유치권 공장)
    cand_a = copy.deepcopy(base)
    a_notes: list[str] = []
    if has_primary_non_kw and cand_a.get("keywords_or"):
        cand_a["keywords_or"] = []
        a_notes.append("세부 키워드 제외")
    if cand_a.get("remaining_keywords"):
        cand_a["remaining_keywords"] = []
        a_notes.append("텍스트 검색어 완화")
    if cand_a.get("grades") and (cand_a.get("include_rights") or cand_a.get("keywords_or")):
        cand_a["grades"] = []
        a_notes.append("등급 제한 완화")
    if a_notes:
        _add_tier(
            "step_a",
            "Step A: 세부 키워드·등급 완화",
            ", ".join(a_notes) + " (유형·지역·가격 유지)",
            cand_a,
        )

    # Step B: Widen max_price by +30% / min_price by -20%, drop road_required / farmland / safety_mode
    prev = copy.deepcopy(tiers[-1]["filters"] if tiers else base)
    cand_b = copy.deepcopy(prev)
    b_notes: list[str] = []
    if cand_b.get("max_price"):
        widened = int(round(int(cand_b["max_price"]) * 1.3))
        cand_b["max_price"] = widened
        b_notes.append(f"최저가 상한 +30% ({_format_korean_price(widened)})")
    if cand_b.get("min_price"):
        cand_b["min_price"] = int(round(int(cand_b["min_price"]) * 0.8))
    if cand_b.get("require_road_access") is not None or cand_b.get("road_status"):
        cand_b["require_road_access"] = None
        cand_b["road_status"] = None
        b_notes.append("도로 접도 조건 완화")
    if cand_b.get("farmland_cert_required") is not None:
        cand_b["farmland_cert_required"] = None
        b_notes.append("농취증 조건 완화")
    if cand_b.get("safety_mode") == "safe":
        cand_b["safety_mode"] = "all"
        cand_b["exclude_rights"] = [r for r in (cand_b.get("exclude_rights") or []) if r == "지분"]
        b_notes.append("안전 필터(고위험 제외) 완화")
    if cand_b.get("grades"):
        cand_b["grades"] = []
        b_notes.append("등급 제한 완화")
    if b_notes:
        _add_tier(
            "step_b",
            "Step B: 예산(+30%)·도로·안전 조건 완화",
            ", ".join(b_notes),
            cand_b,
        )

    # Step C1: Keep region + property_types (drop fine-grained emd/sigungu/location_keywords & exclude_rights)
    prev = copy.deepcopy(tiers[-1]["filters"] if tiers else base)
    cand_c1 = copy.deepcopy(prev)
    c1_notes: list[str] = []
    if cand_c1.get("location_keywords") or cand_c1.get("emd") or cand_c1.get("sigungu"):
        cand_c1["location_keywords"] = []
        cand_c1["emd"] = None
        cand_c1["sigungu"] = None
        c1_notes.append("세부 동/지명 → 광역 지역 확장")
    if cand_c1.get("exclude_rights") or cand_c1.get("share_filter") != "all":
        cand_c1["exclude_rights"] = []
        cand_c1["share_filter"] = "all"
        c1_notes.append("제외 권리·지분 조건 완화")
    if c1_notes and (cand_c1.get("regions") or cand_c1.get("property_types") or cand_c1.get("keywords_or")):
        _add_tier(
            "step_c1",
            "Step C-1: 광역 지역·유형 확장",
            ", ".join(c1_notes),
            cand_c1,
        )

    # Step C2: Broad region OR broad property_type + include_rights (e.g. rare regional+right combo -> nationwide)
    prev = copy.deepcopy(tiers[-1]["filters"] if tiers else base)
    if prev.get("regions") and (prev.get("property_types") or prev.get("include_rights") or prev.get("keywords_or")):
        cand_c2 = copy.deepcopy(prev)
        cand_c2["regions"] = []
        cand_c2["location_keywords"] = []
        cand_c2["sigungu"] = None
        cand_c2["emd"] = None
        _add_tier(
            "step_c2",
            "Step C-2: 전국 범위 동일 유형/권리 확장",
            "지역 제한 해제 (동일 물건유형·권리 기준 전국 추천)",
            cand_c2,
        )

    # Step C2b: If price + special_rights/keywords still yielded 0, keep property_types + include_rights/keywords_or nationwide without price cap
    if (base.get("include_rights") or base.get("keywords_or")) and (base.get("max_price") or base.get("min_price")):
        cand_c2b = _empty_result(base.get("raw_query", ""))
        cand_c2b["property_types"] = list(base.get("property_types") or [])
        cand_c2b["include_rights"] = list(base.get("include_rights") or [])
        cand_c2b["keywords_or"] = list(base.get("keywords_or") or [])
        _add_tier(
            "step_c2b",
            "Step C-2b: 핵심 유형·특수권리 중심 확장",
            "가격·지역 제한 해제 (핵심 물건유형·특수권리 유지)",
            cand_c2b,
        )

    # Step C3: Broadest fallback keeping ONLY property_types or ONLY regions (never dead-end!)
    if base.get("property_types"):
        cand_c3 = _empty_result(base.get("raw_query", ""))
        cand_c3["property_types"] = list(base["property_types"])
        _add_tier(
            "step_c3",
            "Step C-3: 동일 물건유형 전체 추천",
            f"물건유형({', '.join(base['property_types'])}) 기준 폭넓은 추천",
            cand_c3,
        )
    elif base.get("regions"):
        cand_c3 = _empty_result(base.get("raw_query", ""))
        cand_c3["regions"] = list(base["regions"])
        _add_tier(
            "step_c3",
            "Step C-3: 동일 지역 전체 추천",
            f"지역({', '.join(base['regions'])}) 기준 폭넓은 추천",
            cand_c3,
        )

    return tiers


def make_db_search_fn(
    *,
    only_active: bool = True,
    only_real_estate: bool = True,
    sort_by: str = "grade_price",
    lean: bool = False,
    db_path: str | Path | None = None,
) -> Callable[[dict[str, Any]], list[dict[str, Any]]]:
    """Create a search_fn(parsed_filters) adapter backed by backend.database.search_properties."""
    from backend.database import search_properties

    def _run(f: dict[str, Any]) -> list[dict[str, Any]]:
        regions = f.get("regions") or []
        eff_region = regions if len(regions) > 1 else (regions[0] if regions else None)
        inc_rights = f.get("include_rights") or f.get("special_rights_include") or []
        exc_rights = f.get("exclude_rights") or f.get("special_rights_exclude") or []
        eff_safety = (f.get("safety_mode") or "all").lower()
        # Avoid double-excluding when safety_mode='all'
        if eff_safety == "all":
            exc_rights = [r for r in exc_rights if r not in _HIGH_RISK_RIGHTS or r == "지분"]

        eff_road_status = f.get("road_status")
        req_road = f.get("require_road_access")
        if req_road is None:
            req_road = f.get("road_required")
        if eff_road_status is None:
            if req_road is True:
                eff_road_status = "접도(차량가능)"
            elif req_road is False:
                eff_road_status = "맹지"

        eff_farm = f.get("farmland_cert_required")
        if eff_farm is None and f.get("no_nongchijeung") is True:
            eff_farm = False

        eff_share = f.get("share_filter")
        if (not eff_share or eff_share == "all") and f.get("exclude_share") is True:
            eff_share = "exclude_share"

        rem_kw = f.get("remaining_keywords") or []
        kw_str = " ".join(str(x).strip() for x in rem_kw if str(x).strip()) if isinstance(rem_kw, list) else str(rem_kw or "").strip()

        return search_properties(
            grades=f.get("grades") or None,
            max_price=f.get("max_price"),
            min_price=f.get("min_price"),
            region=eff_region,
            sigungu=f.get("sigungu") if not f.get("location_keywords") else None,
            emd=f.get("emd") if not f.get("location_keywords") else None,
            source=f.get("source"),
            special_right=inc_rights[0] if inc_rights else None,
            exclude_rights=exc_rights or None,
            include_zones=f.get("include_zones") or None,
            exclude_zones=f.get("exclude_zones") or None,
            topo_height=f.get("topo_height"),
            topo_shape=f.get("topo_shape"),
            max_slope_deg=f.get("max_slope_deg"),
            property_types=f.get("property_types") or None,
            farmland_cert_required=eff_farm,
            road_status=eff_road_status,
            share_filter=eff_share if eff_share and eff_share != "all" else None,
            min_fail_count=f.get("min_fail_count"),
            status=f.get("status"),
            only_real_estate=only_real_estate,
            only_active=only_active,
            location_keywords=f.get("location_keywords") or None,
            keyword=kw_str or None,
            keywords_or=f.get("keywords_or") or None,
            safety_mode=eff_safety,
            sort_by=sort_by,
            lean=lean,
            db_path=db_path,
        )

    return _run


def execute_smart_search_with_relaxation(
    parsed_filters: dict[str, Any],
    search_fn: Callable[[dict[str, Any]], list[dict[str, Any]]],
) -> dict[str, Any]:
    """Execute strict search first; if 0 items, progressively relax (Step A -> B -> C).

    Guarantees a clear Korean `relaxed_note` whenever relaxation is triggered so users
    never hit a dead-end 0-result wall on conversational natural-language queries.
    """
    strict_filters = copy.deepcopy(parsed_filters)
    _sync_alias_fields(strict_filters)
    attempted: list[dict[str, Any]] = []

    strict_items = search_fn(strict_filters) or []
    attempted.append({"step": "strict", "count": len(strict_items)})
    if len(strict_items) > 0:
        return {
            "items": strict_items,
            "count": len(strict_items),
            "relaxed": False,
            "relaxation_step": None,
            "relaxation_label": "정확 일치",
            "applied_filters": strict_filters,
            "relaxed_note": "",
            "attempted_tiers": attempted,
        }

    tiers = build_relaxation_tiers(strict_filters)
    for tier in tiers:
        cand_items = search_fn(tier["filters"]) or []
        attempted.append({"step": tier["step"], "label": tier["label"], "count": len(cand_items)})
        if len(cand_items) > 0:
            note = (
                f"정확히 일치하는 매물이 없어 [{tier['reason']}] 기준으로 "
                f"가장 유사한 {len(cand_items)}건을 추천합니다."
            )
            return {
                "items": cand_items,
                "count": len(cand_items),
                "relaxed": True,
                "relaxation_step": tier["step"],
                "relaxation_label": tier["label"],
                "applied_filters": tier["filters"],
                "relaxed_note": note,
                "attempted_tiers": attempted,
            }

    return {
        "items": [],
        "count": 0,
        "relaxed": False,
        "relaxation_step": None,
        "relaxation_label": "매물 없음",
        "applied_filters": strict_filters,
        "relaxed_note": "조건을 단계적으로 완화해 보았으나 현재 진행 중인 유사 매물이 없습니다.",
        "attempted_tiers": attempted,
    }


# ---------------------------------------------------------------------------
# Main Hybrid Entrypoint: parse_nl_query
# ---------------------------------------------------------------------------

def _normalize_ai_property_types(raw_pts: list[Any], allowed_set: set[str]) -> list[str]:
    out: list[str] = []
    for item in raw_pts or []:
        s = str(item or "").strip()
        if not s:
            continue
        mapped = _PROPERTY_TYPE_CANONICAL_MAP.get(s, s)
        if mapped in allowed_set:
            _add_unique(out, mapped)
        elif s in allowed_set:
            _add_unique(out, s)
    return out


def _sanitize_ai_keywords(raw_kws: list[Any], property_types: list[str], regions: list[str]) -> list[str]:
    out: list[str] = []
    pt_set = set(property_types)
    reg_set = set(regions)
    for item in raw_kws or []:
        k = str(item or "").strip()
        if not k or len(k) <= 1:
            continue
        if k in _CONVERSATIONAL_NON_LOCATION_WORDS or _CONV_VERB_ADJ_END_RE.search(k):
            continue
        if k in pt_set or k in reg_set:
            continue
        _add_unique(out, k)
        for spec_k, syns in _SPECIALTY_SYNONYMS.items():
            if spec_k in k:
                for syn in syns:
                    _add_unique(out, syn)
    return out


def _sanitize_ai_locations(
    ai_locs: list[Any],
    ai_sigungu: str | None,
    ai_emd: str | None,
    local_res: dict[str, Any],
    regions: list[str],
    property_types: list[str],
    keywords_or: list[str],
) -> tuple[str | None, str | None, list[str]]:
    """Merge AI + local location tokens with strict Anti-Filler & Anti-Drop guardrails."""
    sigungu: str | None = local_res.get("sigungu")
    emd: str | None = local_res.get("emd")
    merged: list[str] = []

    def _clean_admin(val: Any) -> str | None:
        s = str(val or "").strip()
        if not s or s.lower() in ("null", "none", "전체"):
            return None
        if s in _CONVERSATIONAL_NON_LOCATION_WORDS or _CONV_VERB_ADJ_END_RE.search(s):
            return None
        return s

    ai_sg_clean = _clean_admin(ai_sigungu)
    ai_emd_clean = _clean_admin(ai_emd)
    if ai_sg_clean and not sigungu:
        sigungu = ai_sg_clean
    if ai_emd_clean and not emd:
        emd = ai_emd_clean

    raw_candidates: list[str] = []
    for x in ai_locs or []:
        s = _clean_admin(x)
        if s:
            raw_candidates.append(s)
    for x in local_res.get("location_keywords") or []:
        s = _clean_admin(x)
        if s:
            raw_candidates.append(s)
    if ai_sg_clean:
        raw_candidates.append(ai_sg_clean)
    if ai_emd_clean:
        raw_candidates.append(ai_emd_clean)

    for loc in raw_candidates:
        if loc in regions or loc in property_types or loc in keywords_or:
            continue
        # Only keep genuine places / admin tokens / stations / complexes
        sg_res, em_res, is_place = _resolve_admin_token(loc, regions)
        if not is_place:
            continue
        if sg_res and not sigungu:
            sigungu = sg_res
        if em_res and not emd:
            emd = em_res
        # Keep concise root stem (e.g. '금곡' instead of duplicating both '금곡' and '금곡동')
        stem = loc[:-1] if (len(loc) >= 3 and loc.endswith(("동", "읍", "면", "리")) and loc[:-1] in merged) else loc
        if stem == loc and any(loc.startswith(existing) and len(loc) == len(existing) + 1 for existing in merged):
            continue
        _add_unique(merged, stem)

    return sigungu, emd, merged


def _cache_get(cache_key: str) -> dict[str, Any] | None:
    if not cache_key:
        return None
    now = time.monotonic()
    with _NL_CACHE_LOCK:
        entry = _NL_PARSE_CACHE.get(cache_key)
        if not entry:
            return None
        ts, payload = entry
        if (now - ts) >= _NL_CACHE_TTL_SEC:
            _NL_PARSE_CACHE.pop(cache_key, None)
            return None
        out = copy.deepcopy(payload)
        out["cache_hit"] = True
        return out


def _cache_put(cache_key: str, payload: dict[str, Any]) -> None:
    if not cache_key:
        return
    now = time.monotonic()
    with _NL_CACHE_LOCK:
        if len(_NL_PARSE_CACHE) >= _NL_CACHE_MAX:
            # Evict expired first; if still full, drop oldest
            expired = [k for k, (t, _) in _NL_PARSE_CACHE.items() if (now - t) >= _NL_CACHE_TTL_SEC]
            for k in expired:
                _NL_PARSE_CACHE.pop(k, None)
            if len(_NL_PARSE_CACHE) >= _NL_CACHE_MAX:
                oldest_k = min(_NL_PARSE_CACHE.items(), key=lambda kv: kv[1][0])[0]
                _NL_PARSE_CACHE.pop(oldest_k, None)
        _NL_PARSE_CACHE[cache_key] = (now, copy.deepcopy(payload))


def clear_nl_cache() -> None:
    """Clear the 10-minute in-memory query cache (useful for testing)."""
    with _NL_CACHE_LOCK:
        _NL_PARSE_CACHE.clear()


def parse_nl_query(query: str, *, use_ai: bool = True) -> dict[str, Any]:
    """Hybrid Fast-Local (<2ms) + Live Free AI Text-to-Filter with 10-min TTL cache.

    - Direct case numbers & crisp pure-location queries (e.g. '인천 금곡') return in <2ms.
    - Conversational / multi-condition natural-language queries call live Free AI
      (Gemini 3.1 Flash Lite -> SiliconFlow -> Cohere, 5s timeout) and merge with
      strict Anti-Drop Location & Zero-Filler guardrails.
    - Seamlessly falls back to strengthened local parser when offline/rate-limited.
    """
    raw = (query or "").strip()
    cache_key = re.sub(r"\s+", " ", raw)

    if use_ai:
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

    if not raw:
        return _empty_result("")

    # 1. Direct case number / management number fast-pass (<1ms)
    if _DIRECT_CASE_RE.match(cache_key):
        res = _empty_result(raw)
        res["parser_mode"] = "direct_case"
        res["remaining_keywords"] = [cache_key]
        res["interpretation"] = f"사건·관리번호 직접 조회: {cache_key}"
        res["parsed_chips"] = [{"label": f"사건번호: {cache_key}", "type": "keyword"}]
        res["relaxation_tiers"] = []
        if use_ai:
            _cache_put(cache_key, res)
        return res

    # 2. ALWAYS run strengthened deterministic local parser first (<2ms)
    local_res = _parse_local_rules(raw)

    # 2b. Dynamic Gemini 4-Gate Permit Blueprint Hook for ANY novel business/permit request
    #     (e.g. "세차장 창업 가능한 땅", "스크린골프 신축 부지", "수목장 허가 가능한 임야")
    if local_res.get("permit_blueprint") is None:
        try:
            from backend.permit_advisor import is_novel_permit_query, resolve_permit_blueprint

            if is_novel_permit_query(raw):
                dyn_bp = resolve_permit_blueprint(raw, use_ai=use_ai)
                if dyn_bp is not None:
                    local_res["permit_blueprint"] = dyn_bp
                    local_res["is_permit_mode"] = True
                    if dyn_bp.get("source") == "gemini_ai":
                        local_res["parser_mode"] = "ai_permit"
                        local_res["ai_provider"] = str(dyn_bp.get("ai_provider") or "")
                        local_res["translator_stage"] = "ai_permit"
                    else:
                        local_res["parser_mode"] = "local_permit"
                        local_res["translator_stage"] = "rule_permit"
                    # Reverse-permit site search: never lock onto literal business title LIKE!
                    local_res["keywords_or"] = []
                    allowed_set_dyn = set(_get_db_property_types())
                    if not local_res["property_types"] or local_res["property_types"] == ["토지"]:
                        bp_pts = _normalize_ai_property_types(dyn_bp.get("preferred_types") or [], allowed_set_dyn)
                        if bp_pts:
                            local_res["property_types"] = bp_pts
                    for er in dyn_bp.get("exclude_rights") or []:
                        _add_unique(local_res["exclude_rights"], str(er))
                    for ez in dyn_bp.get("db_exclude_zones") or []:
                        _add_unique(local_res["exclude_zones"], str(ez))
                    trig_subj = str(dyn_bp.get("matched_trigger") or "").strip()
                    if trig_subj:
                        local_res["location_keywords"] = [
                            lk for lk in local_res["location_keywords"] if lk != trig_subj and trig_subj not in lk
                        ]
                        local_res["unrecognized_tokens"] = [
                            ut for ut in local_res["unrecognized_tokens"] if ut != trig_subj and trig_subj not in ut
                        ]
                    _sync_alias_fields(local_res)
                    local_res["parsed_chips"] = _rebuild_chips(local_res)
                    local_res["interpretation"] = (
                        " · ".join(c["label"] for c in local_res["parsed_chips"])
                        or raw
                    )
                    local_res["relaxation_tiers"] = build_relaxation_tiers(local_res)
        except Exception:
            pass

    # 3. Decide whether to invoke Live Free AI:
    #    - Skip external API for crisp pure-location queries (e.g. '인천 금곡', '부산 해운대') -> ~1ms, zero bogus filters!
    #    - Skip redundant generic AI when a 4-Gate Permit Blueprint already cleanly resolved all tokens (zero hallucination!)
    #    - Invoke Live Free AI for conversational, conceptual, multi-clause, or unrecognized queries!
    word_count = len(cache_key.split())
    is_clean_permit = bool(local_res.get("permit_blueprint")) and not local_res["unrecognized_tokens"]
    is_pure_location = (
        bool(local_res["regions"] or local_res["location_keywords"])
        and not local_res["property_types"]
        and not local_res["keywords_or"]
        and not local_res["include_zones"]
        and not local_res["exclude_zones"]
        and not local_res["unrecognized_tokens"]
        and not local_res["soft_preferences"]
        and word_count <= 3
        and not _AI_ESCALATION_HINT_RE.search(raw)
    )
    needs_ai = use_ai and (not is_pure_location) and (not is_clean_permit) and (
        bool(local_res["unrecognized_tokens"])
        or bool(_AI_ESCALATION_HINT_RE.search(raw))
        or word_count >= 3
        or (len(raw) >= 12 and not local_res["parsed_chips"])
    )

    if not needs_ai:
        if not use_ai and not local_res.get("permit_blueprint"):
            local_res["parser_mode"] = "local_fallback"
        if use_ai:
            _cache_put(cache_key, local_res)
        return local_res

    # 4. Call Live Free AI Text-to-Filter JSON (5s timeout, Gemini -> SiliconFlow -> Cohere)
    allowed_ptypes = _get_db_property_types()
    allowed_set = set(allowed_ptypes)
    ai_json, ai_provider = _call_free_ai_text_to_filter(raw, allowed_ptypes)
    if not ai_json:
        if not local_res.get("permit_blueprint"):
            local_res["parser_mode"] = "local_fallback"
        _cache_put(cache_key, local_res)
        return local_res

    # 5. Merge AI structured JSON with Anti-Drop Location & Zero-Filler Guardrails
    result = _empty_result(raw)
    result["parser_mode"] = "ai"
    result["ai_provider"] = ai_provider
    result["translator_stage"] = "ai_json"
    result["law_aliases_resolved"] = list(local_res.get("law_aliases_resolved") or [])
    result["permit_blueprint"] = copy.deepcopy(local_res.get("permit_blueprint"))
    result["is_permit_mode"] = bool(local_res.get("is_permit_mode"))

    # Regions
    for r in (ai_json.get("regions") or []) + local_res["regions"]:
        rs = str(r or "").strip()
        if rs and rs not in _CONVERSATIONAL_NON_LOCATION_WORDS:
            _add_unique(result["regions"], rs)

    # Specialty detection (disabled in reverse-permit mode so land/site search isn't killed by LIKE!)
    has_specialty = (not result["is_permit_mode"]) and any(spec_k in raw for spec_k in _SPECIALTY_SYNONYMS)

    # Property types (strictly valid DB types!)
    ai_pts = _normalize_ai_property_types(ai_json.get("property_types") or [], allowed_set)
    result["property_types"] = [] if has_specialty else ai_pts
    if not result["property_types"] and not has_specialty and local_res["property_types"]:
        result["property_types"] = _normalize_ai_property_types(local_res["property_types"], allowed_set)

    # Keywords (genuine domain/specialty nouns ONLY — NEVER conversational filler or permit-mode noise!)
    if result["is_permit_mode"]:
        result["keywords_or"] = list(local_res["keywords_or"])
    else:
        result["keywords_or"] = _sanitize_ai_keywords(
            (ai_json.get("keywords_or") or []) + local_res["keywords_or"],
            result["property_types"],
            result["regions"],
        )

    # Locations (sigungu, emd, location_keywords) with Anti-Drop + Anti-Filler Guardrail
    sigungu, emd, merged_locs = _sanitize_ai_locations(
        ai_json.get("location_keywords") or [],
        ai_json.get("sigungu"),
        ai_json.get("emd"),
        local_res,
        result["regions"],
        result["property_types"],
        result["keywords_or"],
    )
    result["sigungu"] = sigungu
    result["emd"] = emd
    result["location_keywords"] = merged_locs

    # Prices (support both max_price and legacy max_price_krw)
    for target_k, ai_keys in (("max_price", ("max_price", "max_price_krw")), ("min_price", ("min_price", "min_price_krw"))):
        for ak in ai_keys:
            if ai_json.get(ak) is not None:
                try:
                    val = int(ai_json[ak])
                    if val > 0:
                        result[target_k] = val
                        break
                except (TypeError, ValueError):
                    pass
        if result[target_k] is None and local_res[target_k]:
            result[target_k] = local_res[target_k]

    # Safety mode
    sm = str(ai_json.get("safety_mode") or local_res["safety_mode"] or "all").strip().lower()
    result["safety_mode"] = "safe" if (sm == "safe" or local_res["safety_mode"] == "safe") else "all"
    if result["safety_mode"] == "safe":
        for hr in _HIGH_RISK_RIGHTS:
            _add_unique(result["exclude_rights"], hr)

    # Share filter
    if ai_json.get("exclude_share") is True or local_res["share_filter"] == "exclude_share":
        result["share_filter"] = "exclude_share"
        _add_unique(result["exclude_rights"], "지분")
    elif local_res["share_filter"] == "share_only":
        result["share_filter"] = "share_only"
        _add_unique(result["include_rights"], "지분")

    # Road access
    if ai_json.get("road_required") is True or local_res["require_road_access"] is True:
        result["require_road_access"] = True
        result["road_status"] = local_res["road_status"] or "접도(차량가능)"
    elif ai_json.get("road_required") is False or local_res["require_road_access"] is False:
        result["require_road_access"] = False
        result["road_status"] = "맹지"

    # Farmland cert
    if ai_json.get("no_nongchijeung") is True or local_res["farmland_cert_required"] is False:
        result["farmland_cert_required"] = False
    elif ai_json.get("no_nongchijeung") is False or local_res["farmland_cert_required"] is True:
        result["farmland_cert_required"] = True

    # Rights, land-use zones & grades
    for inc in (ai_json.get("special_rights_include") or []) + local_res["include_rights"]:
        s = str(inc or "").strip()
        if s:
            _add_unique(result["include_rights"], s)
    for exc in (ai_json.get("special_rights_exclude") or []) + local_res["exclude_rights"]:
        s = str(exc or "").strip()
        if s:
            _add_unique(result["exclude_rights"], s)
    for zin in (ai_json.get("include_zones") or []) + local_res["include_zones"]:
        s = str(zin or "").strip()
        if s:
            _add_unique(result["include_zones"], s)
    for zex in (ai_json.get("exclude_zones") or []) + local_res["exclude_zones"]:
        s = str(zex or "").strip()
        if s:
            _add_unique(result["exclude_zones"], s)
    for g in (ai_json.get("grades") or []) + local_res["grades"]:
        gs = str(g or "").strip().upper()
        if gs in ("A", "B", "C"):
            _add_unique(result["grades"], gs)

    # Terrain / Slope / Parcel Shape (preserve local deterministic rules + merge AI)
    result["topo_height"] = local_res.get("topo_height") or (
        str(ai_json.get("topo_height") or "").strip() or None
    )
    result["topo_shape"] = local_res.get("topo_shape") or (
        str(ai_json.get("topo_shape") or "").strip() or None
    )
    if local_res.get("max_slope_deg") is not None:
        result["max_slope_deg"] = local_res.get("max_slope_deg")
    elif ai_json.get("max_slope_deg") is not None:
        try:
            msd = float(ai_json.get("max_slope_deg"))
            if 0 < msd <= 45:
                result["max_slope_deg"] = msd
        except (TypeError, ValueError):
            pass

    # Source / Status / Fail count / Soft preferences
    result["source"] = local_res["source"]
    result["status"] = local_res["status"]
    result["min_fail_count"] = local_res["min_fail_count"]
    for pref in (ai_json.get("soft_preferences") or []) + local_res["soft_preferences"]:
        ps = str(pref or "").strip()
        if ps:
            _add_unique(result["soft_preferences"], ps)

    # Finalize synchronized fields, chips, interpretation & relaxation tiers
    _sync_alias_fields(result)
    result["parsed_chips"] = _rebuild_chips(result)
    result["interpretation"] = (
        str(ai_json.get("interpretation") or "").strip()
        or " · ".join(c["label"] for c in result["parsed_chips"])
        or raw
    )
    result["relaxation_tiers"] = build_relaxation_tiers(result)

    _cache_put(cache_key, result)
    return result
