"""Saju-to-Land Real Estate Matcher v4 (saju_land_matcher.py).

Strictly READ-ONLY integration with the user's refined Saju workspace:
- Precision Manseryeok via `manseryeok_calc.py` (ZERO LLM guessing)
- Classical Myeongri citations via `saju_kb_v3.sqlite` (`?mode=ro`, 8,568 cards)
- Saju-First Deep Matching (2 transparent axes on EVERY property):
  1. `saju_core_score` (순수 사주×땅 궁합 0~100: 용신·희신 오행 + 지목 + 지역 지리 오행 + 방위/물상 + 일지 합·충)
  2. `rights_fit_detail` (지목·입지 특징 + 내 사주 원국 비겁·관살·인성·식상 기준 지분/특수권리 해결력 판정 + 핵심 법률·판례 1~2줄)
- Dual-Output Engine + Daily Saju Auction Calendar:
  1. `items` (✅ 내 사주 맞춤 추천 매물 전체, default `safety_lock=False`, sorted by `saju_core_score`)
  2. `danger_items` (🚨 사면 큰일 나는 매물: 사주 기신 이중충돌 + 치명적 현실 지뢰 집중)
  3. `build_saju_auction_calendar(...)` (📅 월별 사주 일진 길일·흉일 × 실경공매 매각기일 연동 달력)
"""

from __future__ import annotations

import calendar as pycal
from datetime import date, timedelta
import importlib.util
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

from backend.database import (
    _REAL_ESTATE_ONLY_SQL,
    _active_status_sql,
    _connect,
    search_properties,
)

SAJU_WORKSPACE = Path(r"C:\Users\sh\Desktop\사주")
MANSERYEOK_SCRIPT = SAJU_WORKSPACE / ".agents" / "skills" / "saju-reading" / "scripts" / "manseryeok_calc.py"
SAJU_KB_SQLITE = SAJU_WORKSPACE / "refined_saju_docs" / "saju_kb_v3.sqlite"

_MANSERYEOK_MOD: Any = None
_DAY_GANZHI_CACHE: dict[tuple[int, int, int], tuple[str, str, str]] = {}

ALL_17_REGIONS: tuple[str, ...] = (
    "서울", "경기", "인천", "부산", "대구", "대전", "광주", "울산", "세종",
    "강원", "충북", "충남", "전북", "전남", "경북", "경남", "제주",
)

ELEM_KR = {"木": "목(木)", "火": "화(火)", "土": "토(土)", "金": "금(金)", "水": "수(水)"}
WEEKDAY_KR = ("일", "월", "화", "수", "목", "금", "토")

# Intrinsic Five-Elements Geography of Korea (삼명통회 오행방위·물상 + 대한민국 17개 시도·시군구 지리 특성)
REGION_BASE_ELEMENTS: dict[str, tuple[str, str, str]] = {
    "강원": ("木", "水", "동방 산림·태백산맥(木) + 동해·호반(水)"),
    "경북": ("木", "金", "동북 산악·내륙녹지(木) + 구미·포항 산업권(金)"),
    "대구": ("火", "土", "영남 남부 분지 양기·도심상권(火) + 내륙(土)"),
    "광주": ("火", "土", "호남 남부 양기·상권(火) + 평야(土)"),
    "제주": ("火", "水", "최남단 화산섬 양기(火) + 사면 바다·관광(水)"),
    "전남": ("水", "火", "다도해·해안·항만 수기(水) + 온난 남방(火)"),
    "경남": ("水", "金", "남해안·항만 수기(水) + 창원·사천 기계·산업권(金)"),
    "부산": ("水", "火", "대표 해양·항만·물류 수기(水) + 남방 대도시 상권(火)"),
    "울산": ("金", "水", "중공업·제조·금속 산업도시(金) + 동해 항만(水)"),
    "인천": ("金", "水", "서방 관문·공항·산업벨트(金) + 서해 항만(水)"),
    "서울": ("土", "火", "대한민국 중추 핵심지(土) + 도심·강남 상권(火)"),
    "세종": ("土", "木", "국토 중앙 행정 중심지(土) + 신도시 성장(木)"),
    "대전": ("土", "火", "국토 중앙 교통·중추(土) + 연구·도심(火)"),
    "충북": ("土", "木", "내륙 중심·구릉지(土) + 산림·녹지(木)"),
    "충남": ("土", "金", "중부 평야·서해 내륙(土) + 천안·아산·당진 산업권(金)"),
    "전북": ("土", "水", "호남 대평야·농지(土) + 새만금·서해안(水)"),
    "경기": ("土", "金", "수도권 핵심 배후 대지(土) + 산업·주거(金)"),
}

SIGUNGU_ELEMENT_OVERRIDES: list[tuple[tuple[str, ...], str, str, str]] = [
    (("파주", "의정부", "포천", "연천", "동두천", "양주", "고양", "구리"), "水", "木", "수도권 북방 수기·임진강/한강 수계"),
    (("부천", "시흥", "안산", "김포", "광명", "평택"), "金", "水", "수도권 서방 산업·항만권"),
    (("양평", "가평", "남양주", "여주", "광주시", "이천"), "木", "土", "수도권 동방 산림·녹지권"),
    (("수원", "용인", "성남", "화성", "안성", "오산", "과천", "안양", "의왕", "군포"), "土", "火", "수도권 중남부 핵심 대지·신도시"),
    (("속초", "강릉", "동해", "삼척", "고성", "양양", "춘천"), "水", "木", "강원 동해안·호반 수기 + 산림"),
    (("홍천", "인제", "평창", "정선", "영월", "태백", "횡성", "화천", "양구"), "木", "土", "강원 동방 태백산맥·산림 녹지"),
    (("창원", "김해", "사천", "양산"), "金", "水", "경남 기계·항공·제조 산업벨트 + 항만"),
    (("통영", "거제", "남해", "고성군", "하동"), "水", "火", "경남 남해안 해안·관광 수기"),
    (("진주", "밀양", "창녕", "함안", "거창", "합천", "산청", "함양"), "土", "火", "경남 내륙 평야·남방 양기"),
    (("구미", "포항", "경산", "칠곡", "김천"), "金", "土", "경북 제조·철강 산업벨트"),
    (("울진", "영덕", "봉화", "영양", "청송", "안동", "영주", "문경"), "木", "土", "경북 동북 산림·녹지권"),
    (("천안", "아산", "당진", "서산"), "金", "土", "충남 서북부 산업·철강·서해권"),
    (("태안", "보령", "서천"), "水", "金", "충남 서해안 해안·관광 수기"),
    (("여수", "목포", "완도", "진도", "신안", "해남", "고흥", "광양", "순천"), "水", "火", "전남 남해안 항만·수변·관광"),
    (("강남", "서초", "송파", "마포", "영등포", "중구", "종로", "용산"), "火", "土", "서울 핵심 도심·상권 양기"),
    (("강서", "구로", "금천", "양천"), "金", "土", "서울 서부 업무·산업권"),
    (("노원", "도봉", "강북", "은평"), "水", "木", "서울 북부 수기·산림 배후"),
    (("강동", "광진", "성동"), "木", "火", "서울 동부 녹지·한강 성장축"),
]

ELEM_LAND_PROFILE: dict[str, dict[str, Any]] = {
    "木": {
        "direction_kr": "동방(東 · 산림·녹지·신성장권)",
        "recommended_regions": ["강원(홍천·평창·인제·횡성)", "경북 동북(안동·봉화·울진·영덕)", "경기 동부(양평·가평·남양주·여주)", "충북 산림권", "세종"],
        "recommended_region_codes": ["강원", "경북", "경기", "충북", "세종"],
        "preferred_jimok": ["임야", "과수원", "목장용지", "공원"],
        "preferred_types": ["임야", "농지", "토지", "단독/다가구"],
        "keywords": ["임야", "산", "림", "숲", "공원", "녹지", "수목", "과수", "전원", "신도시", "재개발"],
        "headline": "성장·녹지·산림의 기운 — 임야·과수원·전원토지·강원/경기동부/경북 녹지권 유리",
        "detail": "삼명통회 오행론상 木은 동방(東方)과 생발(生發)·성장을 관장합니다. 지목이 임야·과수원·녹지이거나 강원·경기동부·경북 산림권, 초기 재개발처럼 장기 성장성이 큰 땅이 잘 맞습니다.",
        "gisin_warning": "木 기운이 기신일 때 개발 허가가 불투명한 산지·임야나 장기 방치 녹지 토지에 무리하게 묶이면 자금 동결·산지복구 분쟁 위험이 커집니다.",
    },
    "火": {
        "direction_kr": "남방(南 · 도심상권·양기·남부권)",
        "recommended_regions": ["대구", "광주", "제주", "서울 도심/강남권", "경남·전남 남부"],
        "recommended_region_codes": ["대구", "광주", "제주", "서울", "경남", "전남"],
        "preferred_jimok": ["대", "주유소용지", "주차장", "종교용지"],
        "preferred_types": ["근린상가", "오피스텔", "다세대/빌라", "아파트"],
        "keywords": ["상가", "근린", "역", "대로", "중심", "상업", "타워", "남향", "재건축", "모아타운", "관광"],
        "headline": "화려·유동·도심 상권의 기운 — 상가·역세권·도심 주거·대구/광주/제주/도심권 유리",
        "detail": "삼명통회 오행론상 火는 남방(南方)과 밝음·확산·상권 활력을 관장합니다. 유동인구가 몰리는 도심 근린상가·역세권 주거·상업대지 및 대구·광주·제주·서울 핵심 상권에 강점이 있습니다.",
        "gisin_warning": "火 기운이 기신일 때 과열된 도심 고점 상가·분위기 휩쓸림 추격 입찰·대구/남부 화기 과밀 상권에 무리한 대출로 진입하면 공실·명도·감정적 판단 손실 위험이 큽니다.",
    },
    "土": {
        "direction_kr": "중앙(中 · 평야·대지·국토 중추)",
        "recommended_regions": ["서울", "경기 남부(수원·용인·화성·평택)", "세종", "대전", "충북·충남 내륙", "전북 평야권"],
        "recommended_region_codes": ["서울", "경기", "세종", "대전", "충북", "충남", "전북"],
        "preferred_jimok": ["대", "전", "답", "잡종지"],
        "preferred_types": ["토지", "농지", "단독/다가구", "다세대/빌라"],
        "keywords": ["대지", "토지", "전", "답", "농지", "잡종지", "택지", "주택", "전원", "평지", "단지"],
        "headline": "대지·축적·부동산 본연의 기운 — 대지·전/답·잡종지·세종/대전/경기남부/충청·전북 평야권 유리",
        "detail": "삼명통회 오행 배속상 土는 중앙(中央)이자 토지·부동산 그 자체를 관장합니다. 지목이 대(대지)·전·답·잡종지이고 면적이 넉넉한 땅, 국토 중추(수도권·충청·세종·대전·전북 평야)의 장기보유 자산이 잘 맞습니다.",
        "gisin_warning": "土 기운이 기신일 때 환금성이 떨어지는 내륙 고립 토지·맹지·농취증 까다로운 농지·분묘/지분 얽힌 땅에 돈이 묶이면 장기간 매도가 막히는 체증 위험이 큽니다.",
    },
    "金": {
        "direction_kr": "서방(西 · 산업·제조·금융·서해권)",
        "recommended_regions": ["인천", "울산", "경기 서부(안산·시흥·김포·부천·평택)", "충남 산업벨트(천안·아산·당진)", "경남 창원·경북 구미/포항"],
        "recommended_region_codes": ["인천", "울산", "경기", "충남", "경남", "경북"],
        "preferred_jimok": ["공장용지", "창고용지", "대", "잡종지"],
        "preferred_types": ["공장/창고", "아파트", "오피스텔", "근린상가"],
        "keywords": ["공장", "창고", "지식산업", "산업단지", "공단", "제조", "금융", "아파트", "철근", "서구", "강서"],
        "headline": "결실·규격·산업/금융의 기운 — 공장/창고용지·아파트·오피스텔·인천/울산/창원/천안·아산/경기서부 유리",
        "detail": "삼명통회 오행론상 金은 서방(西方)과 결실·규격·산업 인프라를 관장합니다. 공장용지·창고용지·산업단지 배후 토지, 규격화된 아파트·오피스텔 및 인천·울산·창원·경기서부·충남 산업권이 잘 맞습니다.",
        "gisin_warning": "金 기운이 기신일 때 기계·유치권·공사대금 분쟁이 얽힌 공장/창고나 공급 과잉 공단/규격 건물에 들어가면 법적 송사·강제집행·명도 마찰 위험이 커집니다.",
    },
    "水": {
        "direction_kr": "북방(北 · 해양·항만·수변·물류권)",
        "recommended_regions": ["부산", "인천(항만·해안)", "경기 북부(파주·의정부·포천·고양)", "강원 동해안·춘천", "경남·전남 남해안(여수·통영·거제)", "제주 해안"],
        "recommended_region_codes": ["부산", "인천", "경기", "강원", "경남", "전남", "제주"],
        "preferred_jimok": ["하천", "유지", "양어장", "창고용지", "주유소용지", "잡종지"],
        "preferred_types": ["토지", "공장/창고", "근린상가", "오피스텔"],
        "keywords": ["강", "천", "해", "바다", "항", "포", "호수", "수변", "물류", "유통", "관광", "숙박", "펜션", "주유소", "해변"],
        "headline": "유통·수변·해양물류의 기운 — 해안/강변 토지·물류/창고·주유소·부산/인천/경기북부/남해안·동해안 유리",
        "detail": "삼명통회 및 궁통보감상 水는 북방(北方)과 흐름·물류·수변을 관장합니다. 부산·인천·남해안·동해안·경기북부 등 해양·항만·강변 수기 지역과 물류·창고·유통·관광·숙박형 토지/부동산에서 재물 흐름이 살아납니다.",
        "gisin_warning": "水 기운이 기신일 때 침수·습지·하천구역 규제 토지나 변동성이 극심한 해안 관광/유흥·숙박 상권에 들어가면 현금흐름 급변·누수/하자 리스크가 커집니다.",
    },
}

_PRODUCES = {"木": "火", "火": "土", "土": "金", "金": "水", "水": "木"}
_PRODUCED_BY = {v: k for k, v in _PRODUCES.items()}
_CONTROLS = {"木": "土", "土": "水", "水": "火", "火": "金", "金": "木"}
_CONTROLLED_BY = {v: k for k, v in _CONTROLS.items()}

# Day-Branch Chung (충), Yukhap (육합), Samhap (삼합) & Branch Elements
_BRANCH_CHUNG = {
    "子": "午", "午": "子", "丑": "未", "未": "丑", "寅": "申", "申": "寅",
    "卯": "酉", "酉": "卯", "辰": "戌", "戌": "辰", "巳": "亥", "亥": "巳",
}
_BRANCH_YUKHAP = {
    "子": "丑", "丑": "子", "寅": "亥", "亥": "寅",
    "卯": "戌", "戌": "卯", "辰": "酉", "酉": "辰",
    "巳": "申", "申": "巳", "午": "未", "未": "午",
}
_BRANCH_SAMHAP_ELEM = {
    "申": "水", "子": "水", "辰": "水",
    "亥": "木", "卯": "木", "未": "木",
    "寅": "火", "午": "火", "戌": "火",
    "巳": "金", "酉": "金", "丑": "金",
}
_BRANCH_ELEM = {
    "子": "水", "丑": "土", "寅": "木", "卯": "木",
    "辰": "土", "巳": "火", "午": "火", "未": "土",
    "申": "金", "酉": "金", "戌": "土", "亥": "水",
}
_BRANCH_DIR_KR = {
    "子": "정북(子 · 水)", "丑": "동북(丑 · 濕土)", "寅": "동북(寅 · 木)", "卯": "정동(卯 · 木)",
    "辰": "동남(辰 · 濕土)", "巳": "동남(巳 · 火)", "午": "정남(午 · 火)", "未": "서남(未 · 燥土)",
    "申": "서남(申 · 金)", "酉": "정서(酉 · 金)", "戌": "서북(戌 · 燥土)", "亥": "서북(亥 · 水)",
}
_BRANCH_COMPASS_REGIONS: dict[str, set[str]] = {
    "寅": {"강원", "경북"},
    "卯": {"강원", "경북", "울산"},
    "巳": {"대구", "광주", "부산", "경남", "전남", "제주"},
    "午": {"대구", "광주", "제주", "전남", "경남"},
    "申": {"인천", "충남", "전북"},
    "酉": {"인천", "충남", "울산"},
    "亥": {"부산", "강원", "인천", "전남"},
    "子": {"부산", "강원", "전남", "경남"},
    "辰": {"서울", "세종", "대전", "충북", "경기"},
    "戌": {"서울", "경기", "충남", "세종"},
    "丑": {"경기", "충북", "강원", "경북"},
    "未": {"전북", "충남", "경남", "대구"},
}

_VALID_JIMOKS = (
    "공장용지", "창고용지", "주유소용지", "목장용지", "종교용지", "학교용지",
    "체육용지", "철도용지", "수도용지", "주차장", "과수원", "잡종지", "광천지",
    "양어장", "유원지", "사적지", "임야", "대지", "염전", "도로", "제방",
    "하천", "구거", "유지", "공원", "묘지", "전", "답", "대",
)


def _load_manseryeok_module() -> Any:
    global _MANSERYEOK_MOD
    if _MANSERYEOK_MOD is not None:
        return _MANSERYEOK_MOD
    if not MANSERYEOK_SCRIPT.exists():
        raise FileNotFoundError(f"만세력 계산기를 찾을 수 없습니다: {MANSERYEOK_SCRIPT}")
    spec = importlib.util.spec_from_file_location("saju_manseryeok_readonly", str(MANSERYEOK_SCRIPT))
    if spec is None or spec.loader is None:
        raise RuntimeError("만세력 모듈 로드 실패")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["saju_manseryeok_readonly"] = mod
    spec.loader.exec_module(mod)
    _MANSERYEOK_MOD = mod
    return mod


def _normalize_jimok_token(tok: str) -> str:
    clean = re.sub(r"\s+", "", str(tok or "")).strip(".,·/")
    if not clean or clean in ("기재없음", "미상", "없음", "토지", "부동산", "-"):
        return ""
    if clean == "대지":
        return "대"
    if clean in _VALID_JIMOKS:
        return clean
    for jm in _VALID_JIMOKS:
        if len(jm) >= 2 and jm in clean:
            return "대" if jm == "대지" else jm
    if clean in ("전답", "전,답", "전·답"):
        return "전·답"
    return clean[:12]


def _extract_jimok(prop: dict[str, Any]) -> str:
    raw = str(prop.get("raw_text") or "")[:1200]
    # 1. Explicit "지목: 대" (Court)
    m = re.search(r"(?<![가-힣/])지목\s*[:：]\s*([가-힣,·\s]{1,20})", raw)
    if m:
        val = _normalize_jimok_token(m.group(1).splitlines()[0])
        if val:
            return val
    # 2. Onbid "용도/지목: 토지 임야 / ..." or "용도/지목: 토지 공장용지"
    m_ob = re.search(r"용도/지목\s*[:：]\s*토지\s+([가-힣]{1,10})", raw)
    if m_ob:
        val = _normalize_jimok_token(m_ob.group(1))
        if val:
            return val
    # 3. Court detail "[토지 대 303㎡]" or "[토지 임야 1,234㎡]"
    m2 = re.search(r"\[토지\s+([가-힣]{1,8})\s+[0-9,.]+㎡\]", raw)
    if m2:
        val = _normalize_jimok_token(m2.group(1))
        if val:
            return val
    # 4. Title hint "(임야)", "(대지)", "공장용지 (기타일반재산)", "전 (기타일반재산)"
    title = str(prop.get("title") or "")
    m3 = re.search(
        r"(?:\(|(?:\s))(전답|임야|대지|잡종지|공장용지|창고용지|주유소용지|과수원|목장용지|주차장|도로|하천|유지|양어장|전|답|대)(?:\)|(?:\s+\())",
        title,
    )
    if m3:
        val = _normalize_jimok_token(m3.group(1))
        if val:
            return val
    ptype = str(prop.get("property_type") or "")
    if ptype == "임야":
        return "임야"
    if ptype == "농지":
        return "전·답"
    if ptype == "토지":
        return "토지"
    return ""


def _extract_detailed_type(prop: dict[str, Any], jimok: str) -> str:
    """Extract human-friendly detailed property classification (세부유형) from raw_text/title."""
    raw = str(prop.get("raw_text") or "")[:900]
    ptype = str(prop.get("property_type") or "기타").strip() or "기타"
    title = str(prop.get("title") or "")

    sub = ""
    # Court "물건종류: 상가,오피스텔,근린시설"
    m_court = re.search(r"물건종류\s*[:：]\s*([^\r\n/]{2,36})", raw)
    if m_court:
        sub = m_court.group(1).strip().replace(",", "·")
    else:
        # Onbid "용도/지목: 상가용및업무용건물 근린생활시설 / 재산구분: 압류재산"
        m_onbid = re.search(r"용도/지목\s*[:：]\s*([^\r\n/]{2,40})", raw)
        if m_onbid:
            parts = m_onbid.group(1).strip().split()
            sub = parts[-1] if len(parts) >= 2 and parts[-1] != parts[0] else m_onbid.group(1).strip()

    # Onbid asset sub-category tag
    asset_tag = ""
    if "압류재산" in title or "재산구분: 압류재산" in raw:
        asset_tag = "압류재산"
    elif "기타일반재산" in title or "재산구분: 기타일반재산" in raw:
        asset_tag = "일반재산"
    elif "국유재산" in title or "재산구분: 국유재산" in raw:
        asset_tag = "국유재산"
    elif "일괄매각" in title or "일괄매각" in raw:
        asset_tag = "일괄매각"
    elif "집합건물" in raw and ptype not in ("아파트", "오피스텔"):
        asset_tag = "집합건물"

    base = sub if (sub and sub not in ("토지", "부동산", "기타")) else ptype
    if jimok and jimok not in base and jimok != "토지":
        jm_disp = "대지" if jimok == "대" else jimok
        if ptype in ("임야", "토지", "농지"):
            base = f"{ptype}·{jm_disp}" if ptype != jm_disp else jm_disp
        else:
            base = f"{base} ({jm_disp})"

    if asset_tag and asset_tag not in base:
        return f"{base} · {asset_tag}"[:38]
    return base[:38]


def _get_region_intrinsic_elements(region: str, address: str) -> tuple[str, str, str]:
    addr = str(address or "")
    for sigungu_keys, p_el, s_el, desc in SIGUNGU_ELEMENT_OVERRIDES:
        if any(k in addr for k in sigungu_keys):
            return p_el, s_el, desc
    reg = str(region or "").strip()
    if reg in REGION_BASE_ELEMENTS:
        return REGION_BASE_ELEMENTS[reg]
    for rk, val in REGION_BASE_ELEMENTS.items():
        if rk in addr:
            return val
    return ("土", "木", "대한민국 내륙 일반권")


def _infer_property_elements(prop: dict[str, Any], jimok: str) -> tuple[list[str], str]:
    ptype = str(prop.get("property_type") or "")
    text_blob = f"{prop.get('title', '')} {prop.get('address', '')} {prop.get('redev_zone_name', '')} {jimok}"
    scores: dict[str, float] = {e: 0.0 for e in ("木", "火", "土", "金", "水")}
    cue_parts: list[str] = []

    if any(k in jimok for k in ("임야", "과수원", "목장", "공원")):
        scores["木"] += 5.0
        scores["土"] += 1.5
        cue_parts.append(f"지목({jimok}=木)")
    elif any(k in jimok for k in ("공장", "창고")):
        scores["金"] += 5.0
        scores["水"] += 1.5
        cue_parts.append(f"지목({jimok}=金)")
    elif any(k in jimok for k in ("주유소", "하천", "유지", "양어장", "염전")):
        scores["水"] += 5.0
        if "주유소" in jimok:
            scores["火"] += 2.0
        cue_parts.append(f"지목({jimok}=水)")
    elif any(k in jimok for k in ("전", "답", "농지")):
        scores["土"] += 4.5
        scores["木"] += 2.5
        cue_parts.append(f"지목({jimok}=土·木)")
    elif any(k in jimok for k in ("대", "잡종지", "토지", "도로", "주차장")):
        scores["土"] += 4.5
        if "주차장" in jimok:
            scores["火"] += 1.5
        cue_parts.append(f"지목({jimok}=土)")

    if "임야" in ptype:
        scores["木"] += 3.5
    elif "농지" in ptype:
        scores["土"] += 3.0
        scores["木"] += 2.0
    elif "토지" in ptype:
        scores["土"] += 3.5
    elif "상가" in ptype or "근린" in ptype:
        scores["火"] += 3.5
        scores["金"] += 1.0
    elif "아파트" in ptype:
        scores["金"] += 3.2
        scores["土"] += 1.5
    elif "오피스텔" in ptype:
        scores["金"] += 2.5
        scores["火"] += 2.5
    elif "공장" in ptype or "창고" in ptype:
        scores["金"] += 4.0
        scores["水"] += 1.5
    elif any(k in ptype for k in ("단독", "다가구", "주택")):
        scores["土"] += 3.5
        scores["火"] += 1.0
    elif any(k in ptype for k in ("다세대", "빌라")):
        scores["土"] += 2.2
        scores["火"] += 1.8

    for elem, prof in ELEM_LAND_PROFILE.items():
        hits = sum(1 for kw in prof["keywords"] if kw in text_blob)
        if hits:
            scores[elem] += min(3.0, hits * 1.1)

    if prop.get("redev_zone_name"):
        scores["木"] += 1.5
        scores["火"] += 1.5
        cue_parts.append("정비구역(木·火)")

    ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    elems = [e for e, sc in ranked if sc > 0][:2] or ["土"]
    return elems, (" · ".join(cue_parts) if cue_parts else f"{ptype or '부동산'}({ELEM_KR[elems[0]]})")


def _analyze_elements_and_yongsin(calc: dict[str, Any], mod: Any) -> dict[str, Any]:
    stem_elem: dict[str, str] = mod.STEM_ELEMENT
    jizanggan: dict[str, list[str]] = mod.JIZANGGAN
    branch_main: dict[str, str] = mod.BRANCH_MAIN_STEM

    dm = calc["day_master"]
    dm_elem = stem_elem[dm]
    mb = calc["month_branch"]
    pillars = calc["pillars"]
    day_branch = pillars[2][1]
    chung_branch = _BRANCH_CHUNG.get(day_branch, "")
    yukhap_branch = _BRANCH_YUKHAP.get(day_branch, "")

    scores: dict[str, float] = {e: 0.0 for e in ("木", "火", "土", "金", "水")}
    raw_counts: dict[str, int] = {e: 0 for e in ("木", "火", "土", "金", "水")}

    for idx, p in enumerate(pillars):
        st, br = p[0], p[1]
        se = stem_elem[st]
        be = stem_elem[branch_main[br]]
        raw_counts[se] += 1
        raw_counts[be] += 1
        scores[se] += 1.0 if idx != 2 else 1.2
        br_weight = 2.8 if idx == 1 else (1.5 if idx == 2 else 1.2)
        jz = jizanggan[br]
        w_parts = (0.15, 0.25, 0.60) if len(jz) == 3 else ((0.30, 0.70) if len(jz) == 2 else (1.0,))
        for gst, wp in zip(jz, w_parts):
            scores[stem_elem[gst]] += br_weight * wp

    total_w = sum(scores.values()) or 1.0
    elem_pct = {e: round((v / total_w) * 100.0, 1) for e, v in scores.items()}

    support_elems = {dm_elem, _PRODUCED_BY[dm_elem]}
    support_ratio = sum(scores[e] for e in support_elems) / total_w

    if support_ratio >= 0.54:
        strength, strength_code = "신강(身强)", "strong"
    elif support_ratio <= 0.40:
        strength, strength_code = "신약(身弱)", "weak"
    else:
        strength, strength_code = "중화(中和)", "balanced"

    johu_elem = ""
    johu_note = "사계절 조후 균형 구간 (억부·격국 중심 용신 판별)"
    if mb in ("亥", "子", "丑"):
        johu_elem = "火"
        johu_note = f"겨울 월령({mb}월) 한습 명조 — 궁통보감 원칙상 따뜻한 火(화) 조후 기운이 핵심"
    elif mb in ("巳", "午", "未"):
        johu_elem = "水"
        johu_note = f"여름 월령({mb}월) 조열 명조 — 궁통보감 원칙상 시원한 水(수) 윤하 조후 기운이 핵심"

    in_elem = _PRODUCED_BY[dm_elem]
    sik_elem = _PRODUCES[dm_elem]
    jae_elem = _CONTROLS[dm_elem]
    gwan_elem = _CONTROLLED_BY[dm_elem]

    if strength_code == "weak":
        if johu_elem and scores[johu_elem] < 1.2 and johu_elem in (in_elem, dm_elem):
            yongsin, heesin = johu_elem, (in_elem if johu_elem != in_elem else dm_elem)
        else:
            yongsin = in_elem if scores[in_elem] <= scores[dm_elem] + 1.0 else dm_elem
            heesin = dm_elem if yongsin == in_elem else in_elem
            if johu_elem and scores[johu_elem] < 0.8:
                heesin = johu_elem
        gisin = max((jae_elem, gwan_elem, sik_elem), key=lambda e: scores[e])
        yongsin_basis = (
            f"일간 {dm}({ELEM_KR[dm_elem]})이 월령 {mb}에서 신약(지원비중 {round(support_ratio*100)}%)하므로 "
            f"일간을 생조·문서화하는 {ELEM_KR[yongsin]} 용신 · {ELEM_KR[heesin]} 희신이 유리합니다."
        )
    elif strength_code == "strong":
        cands = [jae_elem, sik_elem, gwan_elem]
        if johu_elem in cands and scores[johu_elem] < 2.2:
            yongsin = johu_elem
            heesin = min([e for e in cands if e != yongsin], key=lambda e: scores[e])
        else:
            ordered = sorted(cands, key=lambda e: (0 if e == jae_elem else 1, scores[e]))
            yongsin, heesin = ordered[0], ordered[1]
        gisin = dm_elem if scores[dm_elem] >= scores[in_elem] else in_elem
        yongsin_basis = (
            f"일간 {dm}({ELEM_KR[dm_elem]})이 월령 {mb}에서 신강(지원비중 {round(support_ratio*100)}%)하므로 "
            f"강한 기운을 재물·자산으로 유통시키는 {ELEM_KR[yongsin]} 용신 · {ELEM_KR[heesin]} 희신이 유리합니다."
        )
    else:
        if johu_elem and scores[johu_elem] < 1.8:
            yongsin = johu_elem
            heesin = min([e for e in ("木", "火", "土", "金", "水") if e != yongsin], key=lambda e: scores[e])
        else:
            sorted_all = sorted(("木", "火", "土", "金", "水"), key=lambda e: scores[e])
            yongsin, heesin = sorted_all[0], sorted_all[1]
        gisin = max(("木", "火", "土", "金", "水"), key=lambda e: scores[e])
        yongsin_basis = (
            f"일간 {dm}({ELEM_KR[dm_elem]})이 중화(지원비중 {round(support_ratio*100)}%) 상태이므로 "
            f"조후와 오행 편중을 보정하는 {ELEM_KR[yongsin]} 용신 · {ELEM_KR[heesin]} 희신이 길합니다."
        )

    other_elems = [e for e in ("木", "火", "土", "金", "水") if e not in (yongsin, heesin, gisin)]
    gushin = max(other_elems, key=lambda e: scores[e]) if other_elems else gisin

    has_strong_in = scores[in_elem] >= 2.0
    has_strong_jae = scores[jae_elem] >= 2.0
    if has_strong_in and has_strong_jae:
        invest_style = "문서(인성)+재물(재성) 겸비형 — 장기 지가상승 토지·임야와 수익형 상가·주거 모두 균형 공략 가능"
        invest_style_short = "문서+재물 균형형"
    elif has_strong_in:
        invest_style = "문서운(인성) 우세형 — 단기 회전보다 대지·토지·임야·재개발 등 등기 보유·장기 가치상승형 강점"
        invest_style_short = "문서·장기보유형"
    elif has_strong_jae:
        invest_style = "재물운(재성) 우세형 — 현금흐름이 도는 상가·오피스텔·공장·저평가 급매 단기회전형 강점"
        invest_style_short = "재물·현금흐름형"
    else:
        invest_style = "실속·안정형 — 무리한 특수권리보다 도로·권리가 깨끗한 안전마진 물건 중심 권장"
        invest_style_short = "실속·안정형"

    rec_regions_text: list[str] = []
    seen_reg_prefix: set[str] = set()
    for r in ELEM_LAND_PROFILE[yongsin]["recommended_regions"] + ELEM_LAND_PROFILE[heesin]["recommended_regions"][:4]:
        base_nm = r.split("(")[0].strip()
        if base_nm not in seen_reg_prefix:
            seen_reg_prefix.add(base_nm)
            rec_regions_text.append(r)

    rec_region_codes: list[str] = []
    for rc in ELEM_LAND_PROFILE[yongsin]["recommended_region_codes"] + ELEM_LAND_PROFILE[heesin]["recommended_region_codes"]:
        if rc not in rec_region_codes:
            rec_region_codes.append(rc)

    gisin_prof = ELEM_LAND_PROFILE[gisin]
    avoid_regions = [r for r in gisin_prof["recommended_regions"] if r.split("(")[0].strip() not in seen_reg_prefix] or gisin_prof["recommended_regions"][:3]
    avoid_profile = {
        "gisin_kr": ELEM_KR[gisin],
        "gushin_kr": ELEM_KR[gushin],
        "day_branch": day_branch,
        "yukhap_branch": yukhap_branch,
        "chung_branch": chung_branch,
        "chung_dir_kr": _BRANCH_DIR_KR.get(chung_branch, ""),
        "avoid_regions": avoid_regions,
        "avoid_jimok": gisin_prof["preferred_jimok"],
        "avoid_types": gisin_prof["preferred_types"],
        "gisin_warning": gisin_prof["gisin_warning"],
        "day_branch_warning": (
            f"내 일지(집·땅 자리)는 {day_branch}이며, 이를 정면 충돌하는 지지 방위는 {chung_branch}({_BRANCH_DIR_KR.get(chung_branch, '')})입니다. "
            f"특히 기신 {ELEM_KR[gisin]} 기운이 강한 지역·지목에 권리 하자(맹지·사유지 현황도로·유치권·선순위임차인)까지 겹친 물건은 절대 피해야 합니다."
        ),
    }

    timing_notes: list[dict[str, Any]] = []
    for sw in (calc.get("sewoon_5y") or [])[:3]:
        gz = sw["ganzhi"]
        se_e = stem_elem[gz[0]]
        br_e = stem_elem[branch_main[gz[1]]]
        stem_good = se_e in (yongsin, heesin)
        branch_good = br_e in (yongsin, heesin)
        stem_gi = se_e == gisin
        branch_gi = br_e == gisin
        hits_chung = (gz[1] == chung_branch)
        hit_doc = (sw["ten_god_stem"] in ("정인", "편인")) or (sw["ten_god_branch"] in ("정인", "편인"))

        if stem_gi and branch_gi:
            verdict = f"기신({ELEM_KR[gisin]}) 중첩 — 무리한 매수 자제·관망(주의)"
            verdict_level = "warn"
        elif branch_gi and hits_chung:
            verdict = f"기신({ELEM_KR[gisin]})·일지충 겹침 — 보수적 관망(주의)"
            verdict_level = "warn"
        elif branch_gi:
            verdict = f"지지 기신({ELEM_KR[gisin]}) 유입 — 초저가·안전물건만 선별(주의)"
            verdict_level = "warn"
        elif hits_chung:
            verdict = f"일지충({day_branch}↔{chung_branch}) 변동 — 급매·안전마진 확인(주의)"
            verdict_level = "warn"
        elif (stem_good and branch_good) or (branch_good and hit_doc):
            verdict = "용희신 적기 — 매수·문서취득 유망(대길)"
            verdict_level = "great"
        elif branch_good or (stem_good and not branch_gi):
            verdict = "선별 매수 유망(길)"
            verdict_level = "good"
        elif stem_gi:
            verdict = f"천간 기신({ELEM_KR[gisin]}) — 자금 여력·권리 보수 점검(평)"
            verdict_level = "neutral"
        else:
            verdict = "평운 — 권리 안전·저평가 위주 신중 접근"
            verdict_level = "neutral"

        timing_notes.append(
            {
                "year": sw["year"],
                "ganzhi": f"{gz}({sw['ganzhi_kr']})",
                "elements": f"{ELEM_KR[se_e]} / {ELEM_KR[br_e]}",
                "ten_gods": f"{sw['ten_god_stem']} / {sw['ten_god_branch']}",
                "verdict": verdict,
                "verdict_level": verdict_level,
            }
        )

    tg_counts = {"비겁": 0, "식상": 0, "재성": 0, "관살": 0, "인성": 0}
    has_pyeongwan = False
    has_sanggwan = False
    has_geopjae = False
    for p_info in (calc.get("pillar_details") or []):
        for tg_key in ("stem_ten_god", "branch_ten_god"):
            tg = str(p_info.get(tg_key) or "")
            if tg in ("비견", "겁재"):
                tg_counts["비겁"] += 1
                if tg == "겁재":
                    has_geopjae = True
            elif tg in ("식신", "상관"):
                tg_counts["식상"] += 1
                if tg == "상관":
                    has_sanggwan = True
            elif tg in ("정재", "편재"):
                tg_counts["재성"] += 1
            elif tg in ("정관", "편관"):
                tg_counts["관살"] += 1
                if tg == "편관":
                    has_pyeongwan = True
            elif tg in ("정인", "편인"):
                tg_counts["인성"] += 1

    t2026 = next((t for t in timing_notes if int(t.get("year") or 0) == 2026), timing_notes[0] if timing_notes else {})
    t2027 = next((t for t in timing_notes if int(t.get("year") or 0) == 2027), timing_notes[1] if len(timing_notes) > 1 else {})
    tg2026 = str(t2026.get("ten_gods") or "")
    is_2026_jaengjae = ("겁재" in tg2026 or "비견" in tg2026) and ("주의" in str(t2026.get("verdict") or "") or strength_code == "strong")

    if strength_code == "strong" and (has_pyeongwan or has_sanggwan or tg_counts["관살"] >= 2) and not is_2026_jaengjae and tg_counts["비겁"] <= 3:
        special_aptitude_code = "conditional"
        special_aptitude_label = "특수물건 조건부 공략형 (협상·해결력 보유)"
        special_aptitude_detail = (
            f"신강 원국에 관살({tg_counts['관살']})·식상({tg_counts['식상']}) 추진력이 있어 유치권·공유지분 협의·명도 등 난이도 있는 경매 해결 역량이 있습니다. "
            "다만 공유지분은 우선매수·분할소송 변수가 크므로 안전마진과 출구전략을 확인한 뒤 선별 공략하세요."
        )
        share_verdict_global = "조건부 감당 가능 — 사주와 맞는 지분물건은 초저가 마진·공유자 협의 시나리오가 설 때 선별 검토"
    elif is_2026_jaengjae or tg_counts["비겁"] >= 3:
        special_aptitude_code = "avoid_special"
        special_aptitude_label = "단독·안전물건 집중형 (지분·분쟁 감당 주의)"
        special_aptitude_detail = (
            f"원국 비겁(비견·겁재 {tg_counts['비겁']}개) 또는 2026년 세운({t2026.get('ganzhi', '')} · {tg2026})에 "
            "군비쟁재(群比爭財) 기운이 강해 공유지분·명도분쟁·유치권 특수물건에 들어가면 협상 교착·소송 장기화 위험이 큽니다. "
            "사주 궁합이 높은 지분물건이라도 단독화 전략·전문가 동행 없이는 보수적으로 판단하세요."
        )
        share_verdict_global = "⚠️ 지분 감당 주의(군비쟁재) — 사주 땅 궁합이 높아도 공유자 협상·분할소송 리스크를 별도 점검 필수"
    else:
        special_aptitude_code = "safe_first"
        special_aptitude_label = "안정·단독소유 우선형 (특수물건 보수 접근)"
        special_aptitude_detail = (
            f"원국(인성 {tg_counts['인성']}·재성 {tg_counts['재성']}·관살 {tg_counts['관살']}·식상 {tg_counts['식상']})상 "
            "안정적으로 문서(등기)·자산을 축적할 때 복이 쌓이는 명조입니다. 지분·유치권·법정지상권 등 특수물건은 "
            "명확한 해결 근거와 높은 할인율이 뒷받침될 때만 선별 검토하세요."
        )
        share_verdict_global = "⚠️ 지분 보수 검토 — 사주 궁합이 우수하면 과반수 지분·공유자 매각 협의 가능성 확인 후 접근"

    bid_fortune_summary = (
        f"2026년({t2026.get('ganzhi', '-')}, {t2026.get('ten_gods', '-')})은 '{t2026.get('verdict', '-')}' 흐름이며, "
        f"2027년({t2027.get('ganzhi', '-')}, {t2027.get('ten_gods', '-')})은 '{t2027.get('verdict', '-')}' 구간입니다. "
        + (
            "경쟁이 몰리는 인기 물건에 감정적으로 고가 추격 입찰하는 것을 가장 경계하고, 유찰로 안전마진이 확보된 저경쟁 물건에 보수적으로 응찰하세요."
            if is_2026_jaengjae or "주의" in str(t2026.get("verdict") or "")
            else "권리·도로가 검증된 용희신 입지 물건을 중심으로 감정가 대비 충분한 안전마진을 두고 단계적 응찰이 유리합니다."
        )
    )

    auction_aptitude = {
        "special_code": special_aptitude_code,
        "special_label": special_aptitude_label,
        "special_detail": special_aptitude_detail,
        "share_verdict": share_verdict_global,
        "bid_fortune": bid_fortune_summary,
        "is_2026_jaengjae": is_2026_jaengjae,
        "has_pyeongwan": has_pyeongwan,
        "has_sanggwan": has_sanggwan,
        "has_geopjae": has_geopjae,
    }

    return {
        "day_master": dm,
        "day_master_elem": dm_elem,
        "day_master_kr": f"{dm}({mod.STEM_KR_MAP[dm]}{dm_elem})",
        "month_branch": mb,
        "day_branch": day_branch,
        "yukhap_branch": yukhap_branch,
        "chung_branch": chung_branch,
        "elem_counts": raw_counts,
        "elem_pct": elem_pct,
        "ten_god_counts": tg_counts,
        "strength": strength,
        "strength_code": strength_code,
        "support_pct": round(support_ratio * 100.0, 1),
        "johu_elem": johu_elem,
        "johu_note": johu_note,
        "yongsin": yongsin,
        "yongsin_kr": ELEM_KR[yongsin],
        "heesin": heesin,
        "heesin_kr": ELEM_KR[heesin],
        "gisin": gisin,
        "gisin_kr": ELEM_KR[gisin],
        "gushin": gushin,
        "gushin_kr": ELEM_KR[gushin],
        "yongsin_basis": yongsin_basis,
        "invest_style": invest_style,
        "invest_style_short": invest_style_short,
        "recommended_regions": rec_regions_text,
        "yongsin_regions": list(ELEM_LAND_PROFILE[yongsin]["recommended_regions"]),
        "heesin_regions": [
            r for r in ELEM_LAND_PROFILE[heesin]["recommended_regions"]
            if r.split("(")[0].strip() not in {x.split("(")[0].strip() for x in ELEM_LAND_PROFILE[yongsin]["recommended_regions"]}
        ],
        "recommended_region_codes": rec_region_codes,
        "yongsin_profile": ELEM_LAND_PROFILE[yongsin],
        "heesin_profile": ELEM_LAND_PROFILE[heesin],
        "gisin_profile": gisin_prof,
        "avoid_profile": avoid_profile,
        "auction_aptitude": auction_aptitude,
        "timing_3y": timing_notes,
    }


def _parse_and_compute_chart(
    birth_input: str = "",
    *,
    calendar: str | None = None,
    gender: str | None = None,
    birth_date: str | None = None,
    birth_time: str | None = None,
    unknown_time: bool = False,
) -> tuple[dict[str, Any] | None, Any, dict[str, Any] | None, dict[str, Any] | None]:
    """Shared input parser + precision Manseryeok + Yongsin analyzer.

    Returns `(error_dict, mod, calc, profile)`. If `error_dict` is not None, return it immediately.
    """
    mod = _load_manseryeok_module()

    raw_in = (birth_input or "").strip()
    if birth_date or calendar or gender:
        cal_prefix = ""
        cal_norm = (calendar or "").strip().lower()
        if cal_norm in ("lunar_leap", "leap", "윤달"):
            cal_prefix = "윤달 "
        elif cal_norm in ("lunar", "음력"):
            cal_prefix = "음력 "
        elif cal_norm in ("solar", "양력"):
            cal_prefix = "양력 "

        g_norm = (gender or "").strip().upper()
        g_suffix = " 남" if g_norm in ("M", "남", "남자", "남성") else (" 여" if g_norm in ("F", "여", "여자", "여성") else "")

        if birth_date:
            bd = re.sub(r"[^0-9]", "", birth_date)
            if len(bd) not in (6, 8):
                return (
                    {
                        "ok": False,
                        "status": "INVALID_DATE",
                        "message": "생년월일은 8자리(예: 19700904) 또는 6자리(예: 970704) 숫자로 입력해 주세요.",
                    },
                    mod,
                    None,
                    None,
                )
            bt = ""
            if not unknown_time and birth_time:
                bt_digits = re.sub(r"[^0-9]", "", birth_time)
                if len(bt_digits) == 4:
                    bt = f" {bt_digits}"
                elif len(bt_digits) in (1, 2):
                    bt = f" {bt_digits.zfill(2)}00"
                elif len(bt_digits) == 3:
                    bt = f" 0{bt_digits}"
                elif bt_digits:
                    return (
                        {
                            "ok": False,
                            "status": "INVALID_TIME",
                            "message": "출생시간은 4자리(예: 0430, 1907)로 입력하거나 '시간 모름(삼주)'을 체크해 주세요.",
                        },
                        mod,
                        None,
                        None,
                    )
            raw_in = f"{cal_prefix}{bd}{bt}{g_suffix}".strip()
        elif raw_in:
            cleaned = re.sub(r"^(?:양력|음력|윤달|양|음)\s*", "", raw_in).strip()
            if g_suffix:
                cleaned = re.sub(r"\s*(?:남자|여자|남성|여성|남|여)$", "", cleaned).strip()
            if unknown_time:
                cleaned = re.sub(r"\s+\d{1,4}$", "", cleaned).strip()
            raw_in = f"{cal_prefix}{cleaned}{g_suffix}".strip()

    if not raw_in:
        return (
            {"ok": False, "status": "EMPTY_INPUT", "message": "생년월일시와 성별을 입력해 주세요. (예: 19970704 1907)"},
            mod,
            None,
            None,
        )

    parsed = mod.parse_birth_input(raw_in)
    if not parsed.get("parsed"):
        return (
            {
                "ok": False,
                "status": "INVALID_INPUT",
                "message": "생년월일 형식을 인식하지 못했습니다. 8자리 생년월일과 4자리 시간(예: 19700904 0430)을 확인해 주세요.",
            },
            mod,
            None,
            None,
        )
    if parsed.get("status") == "NEED_GENDER":
        return (
            {"ok": False, "status": "NEED_GENDER", "message": "성별(남 / 여) 버튼을 선택해 주세요."},
            mod,
            None,
            None,
        )

    if calendar:
        cal_norm = calendar.strip().lower()
        if cal_norm in ("lunar_leap", "leap", "윤달"):
            parsed["calendar"] = "lunar"
            parsed["is_leap"] = True
        elif cal_norm in ("lunar", "음력"):
            parsed["calendar"] = "lunar"
            parsed["is_leap"] = False
        elif cal_norm in ("solar", "양력"):
            parsed["calendar"] = "solar"
            parsed["is_leap"] = False
    if unknown_time:
        parsed["hour"] = None
        parsed["minute"] = None

    try:
        calc = mod.calculate_manseryeok(
            year=parsed["year"],
            month=parsed["month"],
            day=parsed["day"],
            gender=parsed["gender"],
            hour=parsed["hour"],
            minute=parsed["minute"],
            calendar=parsed["calendar"],
            is_leap=parsed["is_leap"],
            yajasi=parsed["yajasi"],
            apply_tst=parsed["apply_tst"],
            apply_dst=parsed["apply_dst"],
        )
    except Exception as exc:
        err_msg = str(exc)
        if parsed.get("is_leap"):
            return (
                {
                    "ok": False,
                    "status": "INVALID_LEAP_DATE",
                    "message": f"{parsed['year']}년 음력 {parsed['month']}월은 윤달이 없거나 유효하지 않은 날짜입니다. 일반 '음력' 또는 '양력'을 선택해 주세요.",
                },
                mod,
                None,
                None,
            )
        return (
            {
                "ok": False,
                "status": "CALC_ERROR",
                "message": f"유효하지 않은 생년월일시입니다 ({err_msg}). 날짜와 시간(00:00~23:59)을 다시 확인해 주세요.",
            },
            mod,
            None,
            None,
        )

    profile = _analyze_elements_and_yongsin(calc, mod)
    return None, mod, calc, profile


def _query_classical_saju_cards(profile: dict[str, Any]) -> list[dict[str, str]]:
    if not SAJU_KB_SQLITE.exists():
        return []
    uri = f"file:///{SAJU_KB_SQLITE.as_posix()}?mode=ro"
    dm = profile["day_master"]
    mb = profile["month_branch"]
    yong = profile["yongsin"]
    results: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            queries = [
                (
                    "SELECT card_id, source_classic_norm, topic, title, base_rule FROM cards "
                    "WHERE (title LIKE ? OR base_rule LIKE ?) AND (title LIKE ? OR base_rule LIKE ?) "
                    "AND topic IN ('05_조후_한난조습_천간배합', '03_격국_상신_성패구응', '04_신강신약_억부_종격_기세') LIMIT 2",
                    (f"%{dm}%", f"%{dm}%", f"%{mb}%", f"%{mb}%"),
                ),
                (
                    "SELECT card_id, source_classic_norm, topic, title, base_rule FROM cards "
                    "WHERE card_id IN ('C01-L4-0138', 'C01-L4-0137', 'C01-L4-0122') LIMIT 3",
                    (),
                ),
                (
                    "SELECT card_id, source_classic_norm, topic, title, base_rule FROM cards "
                    "WHERE topic = '09_직업_재물_궁합_이혼' AND (base_rule LIKE ? OR base_rule LIKE ?) LIMIT 2",
                    (f"%{yong}%", "%부동산%"),
                ),
            ]
            for sql, params in queries:
                for row in conn.execute(sql, params).fetchall():
                    cid = str(row["card_id"])
                    if cid in seen_ids:
                        continue
                    seen_ids.add(cid)
                    results.append(
                        {
                            "card_id": cid,
                            "classic": str(row["source_classic_norm"] or "고전명리"),
                            "topic": str(row["topic"] or ""),
                            "title": str(row["title"] or ""),
                            "rule": str(row["base_rule"] or "")[:260],
                        }
                    )
        finally:
            conn.close()
    except Exception:
        return []
    return results[:6]


def _detect_effective_share(prop: dict[str, Any]) -> bool:
    """Catch ALL share/co-ownership properties even when DB is_share flag was missed."""
    if bool(prop.get("is_share")):
        return True
    sr_list = [str(r) for r in (prop.get("special_rights") or [])]
    if any("지분" in r for r in sr_list):
        return True
    title_addr = f"{prop.get('title') or ''} {prop.get('address') or ''}"
    if re.search(r"공유지분|지분\s*매각|지분매각|지분\s*\d+\s*/\s*\d+|\(\s*지분", title_addr):
        return True
    raw = str(prop.get("raw_text") or "")
    raw_clean = re.sub(r"공유지분\s*(?:특이사항\s*)?없음|지분\s*(?:해당)?없음", "", raw)
    if re.search(r"지분\s*매각|지분매각|공유지분\s*\(?\d+\s*/\s*\d+|지분\s*\d+분의\s*\d+|지분\s*이전", raw_clean):
        return True
    return False


_SEVERE_RIGHT_KEYS = (
    "유치권", "선순위임차인", "법정지상권", "사도·현황도로주의",
    "인허가실효", "분묘기지권", "선순위가등기", "선순위가처분",
    "미납관리비", "위반건축물", "제시외(매각제외)", "농취증·맹지", "공유지분",
)
_FATAL_RIGHT_KEYS = (
    "유치권", "선순위임차인", "법정지상권", "사도·현황도로주의",
    "인허가실효", "분묘기지권", "선순위가등기", "선순위가처분",
    "위반건축물", "제시외(매각제외)",
)


def _build_rights_fit_detail(
    prop: dict[str, Any],
    profile: dict[str, Any],
    jimok: str,
    detailed_type: str,
    reg_desc: str,
    is_share: bool,
    severe_hits: list[str],
    caution_hits: list[str],
    rs_str: str,
    grade: str,
) -> dict[str, str]:
    """Generate deep per-property explanation:
    1) Land/jimok/location feature
    2) Whether the user's natal chart (비겁·관살·인성·식상) can handle share/special rights
    3) 1~2 concise lines of core Korean statutory/precedent law + field inspection tip
    """
    tg = profile.get("ten_god_counts") or {}
    n_bi = int(tg.get("비겁") or 0)
    n_sik = int(tg.get("식상") or 0)
    n_jae = int(tg.get("재성") or 0)
    n_gwan = int(tg.get("관살") or 0)
    n_in = int(tg.get("인성") or 0)
    tg_tag = f"비겁 {n_bi}·관살 {n_gwan}·인성 {n_in}·식상 {n_sik}"
    strength_code = str(profile.get("strength_code") or "balanced")
    apt = profile.get("auction_aptitude") or {}
    is_jaengjae = bool(apt.get("is_2026_jaengjae"))
    inv_short = str(profile.get("invest_style_short") or "안정형")

    ptype = str(prop.get("property_type") or "부동산")
    source = str(prop.get("source") or "")
    jm_label = ("대지(대)" if jimok == "대" else jimok) if jimok else ptype
    land_m2 = float(prop.get("land_area_m2") or 0.0)
    bldg_m2 = float(prop.get("building_area_m2") or 0.0)
    area_note = (
        f"토지 {round(land_m2 / 3.3058, 1)}평" + (f" · 건물 {round(bldg_m2 / 3.3058, 1)}평" if bldg_m2 > 0 else "")
        if land_m2 > 0
        else (f"전용/건물 {round(bldg_m2 / 3.3058, 1)}평" if bldg_m2 > 0 else "면적 명세서 확인")
    )
    redev_name = str(prop.get("redev_zone_name") or "").strip()
    redev_part = f" · 정비구역({redev_name})" if redev_name else ""
    land_location_note = f"지목·유형 [{jm_label} / {detailed_type}] · {reg_desc} · {area_note}{redev_part}"

    sr_joined = " ".join(severe_hits + caution_hits)
    has_lien = "유치권" in sr_joined
    has_stat_lease = "법정지상권" in sr_joined
    has_senior_tenant = "선순위임차인" in sr_joined
    has_senior_reg = ("선순위가등기" in sr_joined) or ("선순위가처분" in sr_joined)
    has_road_mine = (rs_str in ("맹지", "현황도로(사유지 주의)")) or ("사도·현황도로주의" in sr_joined)
    has_farmland = ("농취증" in sr_joined) or (ptype == "농지") or (jimok in ("전", "답", "전·답", "과수원"))
    has_grave = "분묘기지권" in sr_joined or "제시외(매각제외)" in sr_joined
    has_illegal = "위반건축물" in sr_joined
    has_onbid_tax = ("당해세" in sr_joined) or (source == "온비드공매")
    has_reauction = "재매각" in sr_joined
    has_daejikwon = "대지권미등기" in sr_joined or "별도등기" in sr_joined

    # Determine Saju handling capacity & law citations
    legal_lines: list[str] = []
    field_tips: list[str] = []

    if is_share:
        if strength_code == "strong" and (n_gwan >= 2 or n_sik >= 2) and not is_jaengjae and n_bi <= 2:
            can_handle = "조건부 감당 가능 (지분 협의·소송형)"
            cap_level = "conditional"
            saju_cap = (
                f"내 원국({tg_tag}, {profile.get('strength')})은 관살·식상 해결력이 있어 공유자 협의 매도나 "
                "공유물분할청구 절차를 냉정하게 끌고 갈 역량이 있습니다. 다만 우선매수신고 변수와 6~12개월 자금 묶임을 감안해 초저가 마진일 때만 진입하세요."
            )
        elif is_jaengjae or n_bi >= 3:
            can_handle = "지분 감당 비추천 (군비쟁재 주의)"
            cap_level = "danger"
            saju_cap = (
                f"내 원국({tg_tag})의 비겁·쟁재 기운이 강해 공유지분처럼 타인과 지분을 나누는 물건은 협상 감정 충돌·소송 장기화·자금 동결 위험이 큽니다. "
                "땅 자체 사주 궁합이 좋아도 단독 매입 가능한 구조인지 먼저 확인하세요."
            )
        elif n_in >= 2 and n_gwan == 0:
            can_handle = "지분 신중 검토 (인성 보유형·분쟁 피로)"
            cap_level = "warn"
            saju_cap = (
                f"내 원국({tg_tag})은 인성 문서·장기보유형으로 소송·명도 갈등 피로도가 높습니다. "
                "타 공유자와 우호적 협의가 가능한 소액·과반수 지분이 아니라면 단독소유 물건이 훨씬 유리합니다."
            )
        else:
            can_handle = "지분 조건부 검토 (전문가·마진 필수)"
            cap_level = "warn"
            saju_cap = (
                f"내 원국({tg_tag}) 기준 공유지분은 단독 활용이 제한되므로, 감정가 50% 이하 안전마진·타 공유자 지분 구성·"
                "분할소송 출구전략을 사전 계산한 뒤 제한적으로 검토하세요."
            )
        legal_lines.append(
            "민법 제268조(공유물분할청구)·민사집행법 제140조(공유자 우선매수신고) — 협의 불성립 시 대금분할 경매 가능(대법원 2014다233428), "
            "단독 점유 공유자에게 지분 비율 차임 부당이득반환 청구 가능(대법원 2020다220602)."
        )
        field_tips.append("등기부 갑구 공유자 수·지분비율·가족관계 여부 및 배타적 점유자 확인")
    elif has_lien or has_stat_lease or has_senior_tenant or has_senior_reg:
        # High-difficulty legal rights
        right_label = ", ".join([r for r in severe_hits if r != "공유지분"][:2]) or "특수권리"
        if has_senior_reg or has_senior_tenant:
            can_handle = f"인수액·본안 정밀 검증 필수 ({right_label})"
            cap_level = "danger" if grade == "C" else "warn"
            saju_cap = (
                f"내 원국({tg_tag})의 추진력보다 등기·임차 보증금 인수액 계산이 절대 우선인 물건입니다. "
                + ("관살·식상 분석력으로 배당표·무상거주확인서 여부를 따져볼 여지는 있으나, " if (n_gwan >= 1 or n_sik >= 1) else "인성·안정 지향 원국이므로 ")
                + "인수 보증금/본안 패소 리스크가 감정가를 넘지 않는지 확인 후 입찰하세요."
            )
        elif strength_code == "strong" and (n_gwan >= 1 and n_sik >= 1) and not is_jaengjae:
            can_handle = f"조건부 해결 가능 ({right_label})"
            cap_level = "conditional"
            saju_cap = (
                f"내 원국({tg_tag}, {profile.get('strength')})은 관살의 법적 절차 대응력과 식상의 협상력이 받쳐줘 "
                f"{right_label} 허점(압류 후 점유·나대지 근저당 등)을 파고들 역량이 있습니다."
            )
        else:
            can_handle = f"특수권리 감당 주의 ({right_label})"
            cap_level = "warn"
            saju_cap = (
                f"내 원국({tg_tag})은 복잡한 법적 송사보다 안정적 등기 취득({inv_short})이 유리합니다. "
                f"{right_label}은 전문 변호사·경매 컨설팅으로 성립/배척 근거가 100% 확인될 때만 진입하세요."
            )
    elif has_road_mine:
        can_handle = f"도로 치명 주의 ({rs_str})"
        cap_level = "danger"
        saju_cap = (
            f"내 원국({tg_tag})과 땅의 오행 궁합이 맞아도 진입도로가 막히면 건축·환금성이 정지됩니다. "
            "인접 공도(국·공유 도로) 연결 여부 또는 도로 소유자 토지사용승낙서 확보 없이는 입찰을 보류하세요."
        )
    elif has_grave or has_illegal or has_daejikwon:
        r_lbl = ", ".join(severe_hits[:2]) or "물건 하자"
        can_handle = f"사전 비용 산출 후 조건부 ({r_lbl})"
        cap_level = "warn"
        saju_cap = (
            f"내 원국({tg_tag})의 {inv_short} 성향상 원상복구비·이행강제금·개장/대지권 정리 비용을 "
            "입찰가에서 미리 차감해 안전마진을 확보하면 감당 가능한 범위입니다."
        )
    elif caution_hits or has_onbid_tax or has_reauction:
        c_lbl = ", ".join(caution_hits[:2]) or ("공매 특수" if has_onbid_tax else "재매각")
        can_handle = f"단독소유 · 절차 확인 ({c_lbl})"
        cap_level = "conditional" if (has_reauction or "미납관리비" in sr_joined) else "good"
        saju_cap = (
            f"단독소유 매물로 내 원국({tg_tag})의 {inv_short} 장점을 살리기 좋습니다. "
            f"다만 {c_lbl} 특성상 명도 절차·체납 공과금·보증금 비율만 사전에 체크하면 안정적입니다."
        )
    else:
        can_handle = "단독·일반 (내 사주 온전 감당)"
        cap_level = "good"
        saju_cap = (
            f"단독소유·주요 특수권리 지뢰가 없어 내 원국({tg_tag})의 {inv_short} 기질을 "
            "법적 분쟁 소모 없이 온전히 발휘할 수 있는 물건입니다."
        )

    # Legal citations (1~2 crisp, exact lines)
    if has_lien:
        legal_lines.append(
            "민법 제320조·민사집행법 제91조 제5항 — 경매개시결정 기입등기(압류) 후 점유 취득 유치권은 매수인 대항 불가(대법원 2005다22688), "
            "공사대금 견련성·실질 계속점유 부재 시 배척(대법원 2014다226086)."
        )
        field_tips.append("현장 점유 실태·전기/수도 계량기·현수막 설치 시점 및 유치권 신고서 채권내역 확인")
    if has_stat_lease:
        legal_lines.append(
            "민법 제366조(법정지상권) — 저당권 설정 당시 나대지였다면 불성립·철거 청구 가능(대법원 2003다29043), "
            "성립 시에도 법원 감정 지료 청구 및 2년 연체 시 소멸청구 가능(민법 제287조)."
        )
        field_tips.append("건축물대장 신축일자와 토지 최초 근저당권 설정일자 선후 대조 필수")
    if has_senior_tenant:
        legal_lines.append(
            "주택임대차보호법 제3조·민사집행법 제91조 — 말소기준권리 이전 대항력 임차인의 미배당 보증금은 매수인 전액 인수(대법원 2001다80204); "
            "무상거주확인서 작성 시 대항력 배척 가능(대법원 2013다212553)."
        )
        field_tips.append("전입세대열람내역·확정일자·배당요구 종기 내 신청 여부 및 보증금 인수액 산정")
    if has_senior_reg:
        legal_lines.append(
            "민법 제564조·민사집행법 제300조 — 보전가등기 예약완결권 10년 제척기간 도과 여부(대법원 2003다6077) 및 "
            "선순위 처분금지가처분 본안소송 경과(대법원 2000다29451) 반드시 확인."
        )
        field_tips.append("가등기 원인(담보/보전)·등기일자 10년 도과 여부 및 가처분 본안 사건번호 조회")
    if has_road_mine:
        legal_lines.append(
            "건축법 제44조(대지는 폭 4m 이상 도로에 2m 이상 접면 필수)·민법 제219조(주위토지통행권) — "
            "공부상 맹지·사유지 현황도로는 도로 소유자 토지사용승낙서 없이는 건축허가 불가."
        )
        field_tips.append("지적도·토지이음·인접 도로 필지 등기부(국·공유지 vs 개인 사도) 실확인 필수")
    if has_farmland and len(legal_lines) < 2:
        legal_lines.append(
            "농지법 제8조(농지취득자격증명) — 매각결정기일까지 미제출 시 매각불허가 및 입찰보증금 몰수(민사집행법 제121조); "
            "소재지 읍·면·동 농지담당자에 농취증 발급·불법형질변경 여부 사전 문의 필수."
        )
        field_tips.append("관할 지자체 농지취득자격증명 발급 가능 여부·현황 농작물/비농지 여부 전화 확인")
    if (ptype == "임야" or jimok == "임야") and len(legal_lines) < 2:
        legal_lines.append(
            "산지관리법 제14조·제39조(산지전용허가·복구의무) — 보전산지(임업용·공익용) vs 준보전산지 구분, "
            "경사도·입목축적 및 과거 인허가 실효 시 복구의무 승계 여부 확인 필수."
        )
        field_tips.append("토지이음 산지구분(보전/준보전)·임도 접면·분묘 존재 여부 현장 답사")
    if has_grave and len(legal_lines) < 2:
        legal_lines.append(
            "장사 등에 관한 법률 제27조 — 2001.1.13. 이전 설치 분묘는 분묘기지권 시효취득 가능, 이후 무단 설치 분묘는 철거·개장 요구 가능; "
            "제시외 건물·수목의 매각 포함 여부 명세서 확인."
        )
        field_tips.append("위성지도·현장 답사로 분묘 기수·설치시기 및 제시외 건물 경계 확인")
    if has_illegal and len(legal_lines) < 2:
        legal_lines.append(
            "건축법 제79조·제80조 — 건축물대장 위반건축물 등재 시 현 소유자에게 이행강제금 매년 반복 부과 및 "
            "시중은행 담보대출 제한(대법원 2015두48877)."
        )
        field_tips.append("건축물대장 위반면적·원상복구 가능성 및 관할 구청 이행강제금 부과액 조회")
    if has_daejikwon and len(legal_lines) < 2:
        legal_lines.append(
            "집합건물법 제20조 — 분양대금 완납 시 대지권미등기 구분건물도 대지사용권 취득 가능(대법원 2000다62179), "
            "토지별도등기 선순위 근저당 인수 여부 매각물건명세서 확인."
        )
        field_tips.append("대지권 미등기 사유(환지/미정산) 및 토지등기부 별도 근저당 금액 확인")
    if has_onbid_tax and len(legal_lines) < 2:
        legal_lines.append(
            "국세징수법 제67조·제79조 — 온비드 공매는 법원 인도명령 제도가 없어 점유자 비협조 시 명도소송 필요; "
            "공매재산명세서상 당해세 배분순위·체납 공과금·임차인 현황 사전 확인 필수."
        )
        field_tips.append("온비드 공매재산명세서·등기부등본·점유자 인도 협의 가능성 확인")
    if has_reauction and len(legal_lines) < 2:
        legal_lines.append(
            "민사집행법 제138조(재매각)·제136조(인도명령) — 전 매수인 미납 재매각은 보증금 20~30% 상향되므로 "
            "미납 사유(숨은 선순위 권리·명도 저항) 재검증 필수."
        )
        field_tips.append("전 회차 매각불허가/미납 사유 및 관리비 체납·점유 현황 재확인")

    if not legal_lines:
        legal_lines.append(
            "민사집행법 제91조(말소기준권리 소멸주의)·부동산등기법 — 말소기준권리 이후 근저당·가압류는 매각으로 일괄 소멸; "
            "최종 입찰 전 등기부등본·매각물건명세서·현황조사서 교차 대조 권장."
        )
    if not field_tips:
        if ptype in ("근린상가", "오피스텔", "공장/창고"):
            field_tips.append("공실률·주변 임대시세·체납 관리비(공용부분 승계) 및 주차·접근성 현장 확인")
        elif ptype in ("토지", "임야", "농지"):
            field_tips.append("토지이음 용도지역·건폐율/용적률·진입도로 폭 및 경계 현황 확인")
        else:
            field_tips.append("최근 실거래가·급매 시세·체납 관리비 및 내부 상태·점유자 현황 확인")

    legal_text = " / ".join(legal_lines[:2])
    tip_text = " · ".join(field_tips[:2])
    summary = f"[{can_handle}] {saju_cap}"

    return {
        "land_location_note": land_location_note,
        "can_handle_special": can_handle,
        "capacity_level": cap_level,
        "saju_capacity_verdict": saju_cap,
        "legal_points": legal_text,
        "field_check_tip": tip_text,
        "summary": summary,
    }


def _evaluate_property_for_saju(
    prop: dict[str, Any],
    profile: dict[str, Any],
    *,
    include_rights_detail: bool = True,
) -> dict[str, Any]:
    """Unified 2-Axis Saju Deep Evaluator used by both match_saju_to_lands and build_saju_auction_calendar."""
    yong = profile["yongsin"]
    hee = profile["heesin"]
    gi = profile["gisin"]
    gu = profile["gushin"]
    user_day_br = str(profile.get("day_branch") or "")
    yukhap_br = str(profile.get("yukhap_branch") or _BRANCH_YUKHAP.get(user_day_br, ""))
    chung_br = str(profile.get("chung_branch") or _BRANCH_CHUNG.get(user_day_br, ""))
    yukhap_el = _BRANCH_ELEM.get(yukhap_br, "")
    chung_el = _BRANCH_ELEM.get(chung_br, "")
    samhap_el = _BRANCH_SAMHAP_ELEM.get(user_day_br, "")

    jimok = _extract_jimok(prop)
    detailed_type = _extract_detailed_type(prop, jimok)
    prop_elems, elem_cue = _infer_property_elements(prop, jimok)
    primary_el = prop_elems[0]
    secondary_el = prop_elems[1] if len(prop_elems) > 1 else ""
    region_str = str(prop.get("region") or "").strip()
    addr_str = str(prop.get("address") or "")
    reg_p, reg_s, reg_desc = _get_region_intrinsic_elements(region_str, addr_str)

    grade = str(prop.get("signal_grade") or "미분석")
    rs_str = str(prop.get("road_status") or "정보 미기재")
    is_share = _detect_effective_share(prop)
    fail_cnt = int(prop.get("fail_count") or 0)
    sr_list = [str(r) for r in (prop.get("special_rights") or [])]
    severe_hits = [r for r in sr_list if any(k in r for k in _SEVERE_RIGHT_KEYS)]
    fatal_hits = [r for r in sr_list if any(k in r for k in _FATAL_RIGHT_KEYS)]
    caution_hits = [r for r in sr_list if ("당해세" in r or "농취증" in r or "재매각" in r) and r not in severe_hits]

    # ---------- AXIS 1: Pure Saju x Land Compatibility (`saju_core_score` 0~100) ----------
    saju_reasons: list[str] = []

    # 1A. Element harmony (0~38)
    if primary_el == yong:
        elem_score = 38.0
        saju_reasons.append(f"용신 {ELEM_KR[yong]} {elem_cue} 핵심 일치")
    elif primary_el == hee:
        elem_score = 32.0
        saju_reasons.append(f"희신 {ELEM_KR[hee]} {elem_cue} 상생")
    elif secondary_el == yong:
        elem_score = 28.0
        saju_reasons.append(f"용신 {ELEM_KR[yong]} 보조 기운({elem_cue})")
    elif secondary_el == hee:
        elem_score = 22.0
        saju_reasons.append(f"희신 {ELEM_KR[hee]} 보조 기운({elem_cue})")
    elif primary_el == gi:
        elem_score = 4.0
    else:
        elem_score = 14.0

    # 1B. Regional geography element harmony (0~32)
    if reg_p == yong:
        reg_score = 32.0
        saju_reasons.append(f"용신 입지({reg_desc})")
    elif reg_p == hee:
        reg_score = 26.0
        saju_reasons.append(f"희신 입지({reg_desc})")
    elif reg_s == yong:
        reg_score = 22.0
        saju_reasons.append(f"용신 보조입지({reg_desc})")
    elif reg_s == hee:
        reg_score = 17.0
        saju_reasons.append(f"희신 보조입지({reg_desc})")
    elif reg_p == gi:
        reg_score = 4.0
    else:
        reg_score = 12.0

    # 1C. Jimok & Property-type Saju resonance (-4 ~ +14)
    yong_jims = ELEM_LAND_PROFILE[yong]["preferred_jimok"]
    hee_jims = ELEM_LAND_PROFILE[hee]["preferred_jimok"]
    gi_jims = ELEM_LAND_PROFILE[gi]["preferred_jimok"]
    yong_types = ELEM_LAND_PROFILE[yong]["preferred_types"]
    hee_types = ELEM_LAND_PROFILE[hee]["preferred_types"]
    ptype = str(prop.get("property_type") or "")

    jimok_bonus = 0.0
    if jimok:
        if any(jm in jimok or jimok in jm for jm in yong_jims):
            jimok_bonus = 14.0
            saju_reasons.append(f"용신 지목 '{jimok}' 정합")
        elif any(jm in jimok or jimok in jm for jm in hee_jims):
            jimok_bonus = 10.0
            saju_reasons.append(f"희신 지목 '{jimok}' 조화")
        elif any(jm in jimok or jimok in jm for jm in gi_jims) and primary_el == gi:
            jimok_bonus = -4.0
        else:
            jimok_bonus = 3.0
    else:
        if ptype in yong_types:
            jimok_bonus = 10.0
        elif ptype in hee_types:
            jimok_bonus = 7.0
        else:
            jimok_bonus = 2.0

    # 1D. Direction / Mulsang / Invest-style resonance (0~10)
    text_blob = f"{prop.get('title', '')} {addr_str} {detailed_type} {prop.get('redev_zone_name', '')}"
    kw_hits_y = sum(1 for kw in ELEM_LAND_PROFILE[yong]["keywords"] if kw in text_blob)
    kw_hits_h = sum(1 for kw in ELEM_LAND_PROFILE[hee]["keywords"] if kw in text_blob)
    mulsang_bonus = min(6.0, kw_hits_y * 2.2 + kw_hits_h * 1.4)

    land_m2 = float(prop.get("land_area_m2") or 0.0)
    inv_short = str(profile.get("invest_style_short") or "")
    if "문서" in inv_short and (land_m2 >= 200.0 or ptype in ("임야", "토지", "농지") or prop.get("redev_zone_name")):
        mulsang_bonus += 4.0
    elif "재물" in inv_short and (ptype in ("근린상가", "공장/창고", "오피스텔", "아파트")):
        mulsang_bonus += 4.0
    elif land_m2 >= 150.0 or prop.get("redev_zone_name"):
        mulsang_bonus += 2.5
    mulsang_bonus = round(min(10.0, mulsang_bonus), 1)

    # 1E. Day-Branch Yukhap / Samhap / Chung (-7 ~ +6)
    yukhap_regs = _BRANCH_COMPASS_REGIONS.get(yukhap_br, set())
    chung_regs = _BRANCH_COMPASS_REGIONS.get(chung_br, set())
    hits_yukhap = (region_str in yukhap_regs and reg_p == yukhap_el) or (primary_el == yukhap_el and reg_p in (yong, hee))
    hits_day_chung = (region_str in chung_regs and reg_p == chung_el) and (reg_p != yong and primary_el != yong)

    day_branch_adj = 0.0
    if hits_day_chung:
        day_branch_adj = -7.0
        saju_reasons.append(f"일지충({user_day_br}↔{chung_br}) 방위 변동 주의")
    elif hits_yukhap and primary_el != gi and reg_p != gi:
        day_branch_adj = 6.0
        saju_reasons.append(f"일지 육합({user_day_br}↔{yukhap_br}) 안착 방위")
    elif samhap_el in (yong, hee) and (primary_el == samhap_el or reg_p == samhap_el):
        day_branch_adj = 4.0
        saju_reasons.append(f"일지 삼합({ELEM_KR[samhap_el]}) 상생")

    raw_core = elem_score + reg_score + jimok_bonus + mulsang_bonus + day_branch_adj
    saju_core_score = round(max(5.0, min(99.0, raw_core)), 1)

    # ---------- AXIS 2: Practical Safety & Rights-Fit Explanation ----------
    prac_score = 8.0
    if grade == "A":
        prac_score += 10.0
    elif grade == "B":
        prac_score += 6.0
    elif grade == "미분석":
        prac_score += 3.0
    else:
        prac_score -= 12.0

    if rs_str == "접도(차량가능)":
        prac_score += 7.0
        saju_reasons.append("접도(차량가능) 확인")
    elif rs_str in ("맹지", "현황도로(사유지 주의)"):
        prac_score -= 20.0

    if is_share:
        prac_score -= 16.0
    elif fatal_hits:
        prac_score -= 16.0
    elif caution_hits:
        prac_score -= 3.0

    app_p = int(prop.get("appraisal_price") or 0)
    min_p = int(prop.get("min_price") or 0)
    disc = (min_p / app_p) * 100.0 if (app_p > 0 and min_p > 0) else 100.0
    if disc <= 60.0:
        prac_score += 4.0
    elif disc <= 75.0:
        prac_score += 2.0

    if include_rights_detail:
        rights_fit_detail = _build_rights_fit_detail(
            prop, profile, jimok, detailed_type, reg_desc,
            is_share, severe_hits, caution_hits, rs_str, grade,
        )
        cap_level = rights_fit_detail["capacity_level"]
        can_handle = rights_fit_detail["can_handle_special"]
    else:
        rights_fit_detail = {}
        cap_level = "danger" if (rs_str in ("맹지", "현황도로(사유지 주의)") or grade == "C") else ("warn" if (is_share or fatal_hits) else "good")
        can_handle = ""

    if cap_level == "good":
        bid_verdict = f"✅ {can_handle}" if can_handle else "✅ 단독·일반"
        bid_verdict_level = "good"
    elif cap_level == "conditional":
        bid_verdict = f"🔷 {can_handle}" if can_handle else "🔷 조건부"
        bid_verdict_level = "good" if not is_share else "warn"
    elif cap_level == "warn":
        bid_verdict = f"⚠️ {can_handle}" if can_handle else "⚠️ 주의"
        bid_verdict_level = "warn"
    else:
        bid_verdict = f"🚫 {can_handle}" if can_handle else "🚫 회피"
        bid_verdict_level = "danger"

    is_real_world_danger = (
        grade == "C"
        or rs_str in ("맹지", "현황도로(사유지 주의)")
        or is_share
        or fail_cnt >= 5
        or bool(fatal_hits)
    )

    if not saju_reasons:
        saju_reasons.append(f"{elem_cue} · {reg_desc}")

    return {
        "jimok": jimok,
        "detailed_type": detailed_type,
        "prop_elems": prop_elems,
        "primary_el": primary_el,
        "secondary_el": secondary_el,
        "elem_cue": elem_cue,
        "reg_p": reg_p,
        "reg_s": reg_s,
        "reg_desc": reg_desc,
        "grade": grade,
        "rs_str": rs_str,
        "is_share": is_share,
        "fail_cnt": fail_cnt,
        "severe_hits": severe_hits,
        "fatal_hits": fatal_hits,
        "caution_hits": caution_hits,
        "hits_day_chung": hits_day_chung,
        "is_real_world_danger": is_real_world_danger,
        "saju_core_score": saju_core_score,
        "real_safety_score": round(prac_score, 1),
        "saju_reasons": saju_reasons,
        "rights_fit_detail": rights_fit_detail,
        "bid_verdict": bid_verdict,
        "bid_verdict_level": bid_verdict_level,
        "score_breakdown": {
            "saju_core": saju_core_score,
            "saju_geo": round(elem_score + reg_score, 1),
            "elem_score": round(elem_score, 1),
            "reg_score": round(reg_score, 1),
            "jimok_bonus": round(jimok_bonus, 1),
            "mulsang_bonus": round(mulsang_bonus, 1),
            "day_branch_adj": round(day_branch_adj, 1),
            "real_safety": round(prac_score, 1),
        },
        "gisin": gi,
        "gushin": gu,
    }


def _make_lean_item(
    prop: dict[str, Any],
    ev: dict[str, Any],
    score: float,
    reasons: list[str],
    *,
    is_danger: bool = False,
    danger_tags: list[str] | None = None,
    bid_verdict_override: str | None = None,
    bid_verdict_level_override: str | None = None,
) -> dict[str, Any]:
    ptype_str = str(prop.get("property_type") or "기타")
    if ptype_str in ("임야", "토지", "농지"):
        cat_group = "순수땅"
    elif any(k in ptype_str for k in ("상가", "근린", "공장", "창고")):
        cat_group = "상가·공장"
    else:
        cat_group = "주거·기타"
    app_p = int(prop.get("appraisal_price") or 0)
    min_p = int(prop.get("min_price") or 0)
    discount_pct = round((min_p / app_p) * 100.0, 1) if (app_p > 0 and min_p > 0) else 100.0
    pid = prop["id"]
    return {
        "id": pid,
        "case_number": prop.get("case_number"),
        "source": prop.get("source"),
        "title": prop.get("title"),
        "region": str(prop.get("region") or "기타"),
        "address": prop.get("address"),
        "pnu": str(prop.get("pnu") or ""),
        "court_name": str(prop.get("court_name") or ""),
        "property_type": ptype_str,
        "detailed_type": ev["detailed_type"],
        "jimok": ev["jimok"],
        "cat_group": cat_group,
        "appraisal_price": app_p,
        "min_price": min_p,
        "discount_pct": discount_pct,
        "fail_count": int(prop.get("fail_count") or 0),
        "land_area_m2": float(prop.get("land_area_m2") or 0.0),
        "building_area_m2": float(prop.get("building_area_m2") or 0.0),
        "sale_date": str(prop.get("sale_date") or ""),
        "thumb_url": f"/api/properties/{pid}/thumb-image",
        "signal_grade": ev["grade"],
        "signal_score": int(prop.get("signal_score") or 0),
        "road_status": ev["rs_str"],
        "special_rights": prop.get("special_rights") or [],
        "is_share": ev["is_share"],
        "redev_zone_name": prop.get("redev_zone_name") or "",
        "saju_core_score": ev["saju_core_score"],
        "saju_fit_score": score,
        "saju_elements": [ELEM_KR[e] for e in ev["prop_elems"]],
        "saju_region_elem": f"{ELEM_KR[ev['reg_p']]} · {ev['reg_desc']}",
        "saju_reasons": reasons[:4],
        "rights_fit_detail": ev["rights_fit_detail"],
        "bid_verdict": bid_verdict_override or ev["bid_verdict"],
        "bid_verdict_level": bid_verdict_level_override or ev["bid_verdict_level"],
        "score_breakdown": ev["score_breakdown"],
        "is_danger": is_danger,
        "danger_tags": danger_tags or [],
    }


def match_saju_to_lands(
    birth_input: str = "",
    *,
    calendar: str | None = None,
    gender: str | None = None,
    birth_date: str | None = None,
    birth_time: str | None = None,
    unknown_time: bool = False,
    max_price: int | None = None,
    region: str | None = None,
    property_type: str | None = None,
    safety_lock: bool = False,
    limit: int | None = None,
) -> dict[str, Any]:
    """Saju-First Deep Matching -> ALL Saju-Good lands (default safety_lock=False, sorted by pure `saju_core_score`)
    AND strictly focused Danger lands (genuine Saju Gisin clash + fatal landmines)."""
    err, _mod, calc, profile = _parse_and_compute_chart(
        birth_input,
        calendar=calendar,
        gender=gender,
        birth_date=birth_date,
        birth_time=birth_time,
        unknown_time=unknown_time,
    )
    if err is not None or calc is None or profile is None:
        return err or {"ok": False, "status": "CALC_ERROR", "message": "만세력 분석에 실패했습니다."}

    classical_cards = _query_classical_saju_cards(profile)

    eff_ptype: str | None = None
    eff_ptypes: list[str] | None = None
    pt_clean = (property_type or "").strip()
    if pt_clean == "순수땅":
        eff_ptypes = ["임야", "토지", "농지"]
    elif pt_clean == "땅중심":
        eff_ptypes = ["임야", "토지", "농지", "단독주택", "공장/창고", "근린상가"]
    elif pt_clean and pt_clean != "전체":
        eff_ptype = pt_clean

    all_candidates = search_properties(
        max_price=max_price,
        region=region if (region and region != "전체") else None,
        property_type=eff_ptype,
        property_types=eff_ptypes,
        only_real_estate=True,
        only_active=True,
        sort_by="grade_price",
    )

    yong = profile["yongsin"]
    hee = profile["heesin"]
    gi = profile["gisin"]
    gu = profile["gushin"]

    good_scored: list[tuple[float, float, dict[str, Any]]] = []
    danger_scored: list[tuple[float, dict[str, Any]]] = []
    good_region_counts: dict[str, int] = {}
    good_cat_counts: dict[str, int] = {"순수땅": 0, "상가·공장": 0, "주거·기타": 0}
    danger_region_counts: dict[str, int] = {}
    danger_cat_counts: dict[str, int] = {"순수땅": 0, "상가·공장": 0, "주거·기타": 0}
    _bid_day_cache: dict[str, dict[str, Any] | None] = {}

    def _get_bid_day_saju(sd_raw: str) -> dict[str, Any] | None:
        sd = str(sd_raw or "").strip()[:10]
        if len(sd) != 10 or sd.startswith("2999"):
            return None
        if sd in _bid_day_cache:
            return _bid_day_cache[sd]
        try:
            yy, mm, dd = int(sd[0:4]), int(sd[5:7]), int(sd[8:10])
            ev_d = _evaluate_single_day_saju(_mod, profile, yy, mm, dd)
            mini = {
                "date": sd,
                "ganzhi": ev_d["ganzhi"],
                "ganzhi_kr": ev_d["ganzhi_kr"],
                "weekday_kr": ev_d["weekday_kr"],
                "day_grade": ev_d["day_grade"],
                "day_pill_short": ev_d["day_pill_short"],
                "action_guide": ev_d["action_guide"],
                "is_cheoneul": ev_d["is_cheoneul"],
            }
        except Exception:
            mini = None
        _bid_day_cache[sd] = mini
        return mini

    for prop in all_candidates:
        ev = _evaluate_property_for_saju(prop, profile)
        primary_el = ev["primary_el"]
        secondary_el = ev["secondary_el"]
        reg_p = ev["reg_p"]
        reg_s = ev["reg_s"]
        reg_desc = ev["reg_desc"]
        elem_cue = ev["elem_cue"]
        grade = ev["grade"]
        rs_str = ev["rs_str"]
        is_share = ev["is_share"]
        fail_cnt = ev["fail_cnt"]
        fatal_hits = ev["fatal_hits"]
        hits_day_chung = ev["hits_day_chung"]

        # ---- CHECK 1: Strictly Focused "사면 큰일 나는 땅" (Genuine Saju Gisin Clash + Fatal Landmines) ----
        has_gisin_double = (primary_el == gi and reg_p == gi)
        has_gisin_single = (primary_el == gi or reg_p == gi or (primary_el == gu and reg_p == gu) or hits_day_chung)
        has_fatal_mine = (
            grade == "C"
            or rs_str in ("맹지", "현황도로(사유지 주의)")
            or bool(fatal_hits)
            or fail_cnt >= 6
        )

        danger_pts = 0.0
        danger_reasons: list[str] = []
        danger_tags: list[str] = []

        if has_gisin_double:
            danger_pts += 52.0
            danger_tags.append(f"기신 {ELEM_KR[gi]} 이중충돌")
            danger_reasons.append(f"🚨 사주 대흉: 기신 {ELEM_KR[gi]} 지역({reg_desc}) + 기신 물건({elem_cue}) 이중 정면 충돌")
        elif primary_el == gi:
            danger_pts += 26.0
            danger_tags.append(f"기신 {ELEM_KR[gi]} 물건")
            danger_reasons.append(f"사주 기신 {ELEM_KR[gi]} 물건({elem_cue}) — 원국 흉기 자극")
        elif reg_p == gi:
            danger_pts += 24.0
            danger_tags.append(f"기신 {ELEM_KR[gi]} 지역")
            danger_reasons.append(f"사주 기신 {ELEM_KR[gi]} 지역({reg_desc}) — 입지 기운 충돌")
        elif primary_el == gu and reg_p == gu:
            danger_pts += 22.0
            danger_tags.append(f"구신 {ELEM_KR[gu]} 중첩")
            danger_reasons.append(f"보조 흉신({ELEM_KR[gu]}) 지역·물건 중첩")

        if hits_day_chung:
            danger_pts += 16.0
            danger_tags.append(f"일지충({profile['day_branch']}↔{profile['chung_branch']})")
            danger_reasons.append(f"일지충 방위({reg_desc}) 변동·마찰 리스크")

        if rs_str == "현황도로(사유지 주의)":
            danger_pts += 32.0
            danger_tags.append("사실상 맹지(사유지도로)")
            danger_reasons.append("현실 치명: 사유지 현황도로(도로 매입·토지사용승낙서 필수)")
        elif rs_str == "맹지":
            danger_pts += 32.0
            danger_tags.append("공부상 맹지")
            danger_reasons.append("현실 치명: 도로 미접면 공부상 맹지 — 건축 불가 위험")

        if grade == "C":
            danger_pts += 26.0
            danger_tags.append("C등급 고위험")
            danger_reasons.append(f"현실 고위험 C등급({prop.get('signal_score', 0)}점)")
        if fatal_hits:
            danger_pts += min(28.0, len(fatal_hits) * 14.0)
            danger_tags.extend(fatal_hits[:3])
            danger_reasons.append(f"치명 특수권리: {', '.join(fatal_hits[:3])}")
        if is_share and (has_gisin_double or has_fatal_mine):
            danger_pts += 16.0
            danger_tags.append("공유지분 복합")
            danger_reasons.append("공유지분 + 기신/치명 지뢰 복합 — 분쟁·자금동결 위험")
        if fail_cnt >= 6:
            danger_pts += 14.0
            danger_tags.append(f"장기유찰 {fail_cnt}회")
            danger_reasons.append(f"유찰 {fail_cnt}회 누적 — 시장 외면 숨은 하자 주의")

        qualifies_danger = (
            (has_gisin_double and (has_fatal_mine or is_share or danger_pts >= 52.0))
            or (has_gisin_single and has_fatal_mine and danger_pts >= 50.0)
        )
        if qualifies_danger:
            d_score = round(min(99.0, danger_pts), 1)
            d_verdict = (
                "🚫 사주 기신 이중충돌 + 치명 지뢰 — 입찰 절대 회피"
                if (has_gisin_double and has_fatal_mine)
                else ("🚫 사주 기신 이중충돌 — 입찰 강력 회피" if has_gisin_double else "🚫 기신 충돌 + 현실 지뢰 — 입찰 회피 권장")
            )
            d_item = _make_lean_item(
                prop, ev, d_score, danger_reasons,
                is_danger=True,
                danger_tags=list(dict.fromkeys(danger_tags))[:4],
                bid_verdict_override=d_verdict,
                bid_verdict_level_override="danger",
            )
            d_item["bid_day_saju"] = _get_bid_day_saju(d_item.get("sale_date", ""))
            danger_scored.append((d_score, d_item))
            danger_cat_counts[d_item["cat_group"]] = danger_cat_counts.get(d_item["cat_group"], 0) + 1
            danger_region_counts[d_item["region"]] = danger_region_counts.get(d_item["region"], 0) + 1

        # ---- CHECK 2: Saju-First Deep Matching (`items`, default safety_lock=False!) ----
        if safety_lock and ev["is_real_world_danger"]:
            continue

        prop_hits_yh = (primary_el in (yong, hee)) or (secondary_el in (yong, hee))
        reg_hits_yh = (reg_p in (yong, hee)) or (reg_s in (yong, hee))
        core_sc = ev["saju_core_score"]
        if (not prop_hits_yh and not reg_hits_yh) or has_gisin_double or core_sc < 45.0:
            continue

        g_item = _make_lean_item(
            prop, ev, core_sc, ev["saju_reasons"],
            is_danger=False,
        )
        g_item["bid_day_saju"] = _get_bid_day_saju(g_item.get("sale_date", ""))
        good_scored.append((core_sc, ev["real_safety_score"], g_item))
        good_cat_counts[g_item["cat_group"]] = good_cat_counts.get(g_item["cat_group"], 0) + 1
        good_region_counts[g_item["region"]] = good_region_counts.get(g_item["region"], 0) + 1

    # Strictly sort `items` by pure `saju_core_score` (tie-break by real_safety_score, then lower price)
    good_scored.sort(key=lambda x: (x[0], x[1], -x[2]["min_price"]), reverse=True)
    danger_scored.sort(key=lambda x: (x[0], -x[1]["saju_core_score"], x[1]["fail_count"]), reverse=True)

    all_good = [x[2] for x in good_scored]
    all_danger = [x[1] for x in danger_scored]
    if limit is not None and limit > 0:
        all_good = all_good[:limit]
        all_danger = all_danger[:limit]

    good_region_breakdown = [
        {"region": r, "count": good_region_counts[r]}
        for r in ALL_17_REGIONS
        if good_region_counts.get(r, 0) > 0
    ]
    danger_region_breakdown = [
        {"region": r, "count": danger_region_counts[r]}
        for r in ALL_17_REGIONS
        if danger_region_counts.get(r, 0) > 0
    ]

    return {
        "ok": True,
        "status": "OK",
        "safety_lock": safety_lock,
        "all_17_regions": list(ALL_17_REGIONS),
        "chart": {
            "input_solar": calc["input_solar"],
            "input_lunar": calc["input_lunar"],
            "gender": calc["gender"],
            "is_samju": calc["is_samju"],
            "correction_notes": calc["correction_notes"],
            "pillars_str": calc["pillars_str"],
            "pillars_kr_str": calc["pillars_kr_str"],
            "pillar_details": calc["pillar_details"],
            "relations": calc["relations"],
            "sinsal": calc["sinsal"],
            "daewoon_current": calc["daewoon"]["current"],
            "daewoon_direction": calc["daewoon"]["direction"],
            "daewoon_num": calc["daewoon"]["daewoon_num"],
        },
        "profile": profile,
        "classical_cards": classical_cards,
        "total_screened": len(all_candidates),
        "matched_count": len(all_good),
        "danger_count": len(all_danger),
        "by_category": good_cat_counts,
        "region_breakdown": good_region_breakdown,
        "danger_by_category": danger_cat_counts,
        "danger_region_breakdown": danger_region_breakdown,
        "items": all_good,
        "danger_items": all_danger,
    }


def _query_month_auction_rows(
    year: int,
    month: int,
    *,
    region: str | None = None,
    max_price: int | None = None,
) -> list[dict[str, Any]]:
    """Fast direct SQLite query for ALL active real-estate items scheduled in `(year, month)`."""
    prefix = f"{year:04d}-{month:02d}-"
    a_sql, a_params = _active_status_sql()
    clauses = [
        "sale_date LIKE ?",
        f"({_REAL_ESTATE_ONLY_SQL})",
        a_sql,
    ]
    params: list[Any] = [f"{prefix}%", *a_params]

    reg_clean = (region or "").strip()
    if reg_clean and reg_clean not in ("전체", "all"):
        clauses.append("(region = ? OR region LIKE ?)")
        params.extend([reg_clean, f"{reg_clean}%"])

    if max_price is not None and int(max_price) > 0:
        clauses.append("min_price <= ?")
        params.append(int(max_price))

    sql = (
        "SELECT id, case_number, source, title, region, address, pnu, court_name, "
        "property_type, appraisal_price, min_price, fail_count, land_area_m2, building_area_m2, "
        "sale_date, signal_grade, signal_score, road_status, special_rights, is_share, "
        "redev_zone_name, SUBSTR(raw_text, 1, 600) AS raw_text "
        f"FROM properties WHERE {' AND '.join(clauses)} "
        "ORDER BY sale_date ASC, min_price ASC"
    )
    conn = _connect()
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        sr_raw = d.get("special_rights")
        if isinstance(sr_raw, str):
            try:
                d["special_rights"] = json.loads(sr_raw)
            except json.JSONDecodeError:
                d["special_rights"] = []
        elif sr_raw is None:
            d["special_rights"] = []
        out.append(d)
    return out


_KR_PUBLIC_HOLIDAYS: set[str] = {
    # 2026~2028 major statutory Korean court/registry/bank holidays
    "2026-01-01", "2026-02-16", "2026-02-17", "2026-02-18", "2026-03-01", "2026-03-02",
    "2026-05-05", "2026-05-24", "2026-05-25", "2026-06-06", "2026-08-15", "2026-08-17",
    "2026-09-24", "2026-09-25", "2026-09-26", "2026-10-03", "2026-10-05", "2026-10-09", "2026-12-25",
    "2027-01-01", "2027-02-06", "2027-02-07", "2027-02-08", "2027-02-09", "2027-03-01",
    "2027-05-05", "2027-05-13", "2027-06-06", "2027-08-15", "2027-08-16",
    "2027-09-14", "2027-09-15", "2027-09-16", "2027-10-03", "2027-10-04", "2027-10-09", "2027-10-11", "2027-12-25",
    "2028-01-01", "2028-01-26", "2028-01-27", "2028-01-28", "2028-03-01", "2028-05-02", "2028-05-05",
    "2028-06-06", "2028-08-15", "2028-10-02", "2028-10-03", "2028-10-04", "2028-10-09", "2028-12-25",
}


def _is_kr_business_day(d: date) -> bool:
    return d.weekday() < 5 and d.isoformat() not in _KR_PUBLIC_HOLIDAYS


def _next_business_day(d: date) -> date:
    cur = d
    while not _is_kr_business_day(cur):
        cur += timedelta(days=1)
    return cur


def _add_business_days(d: date, n: int) -> date:
    cur = d
    added = 0
    while added < n:
        cur += timedelta(days=1)
        if _is_kr_business_day(cur):
            added += 1
    return cur


def _evaluate_single_day_saju(mod: Any, profile: dict[str, Any], y: int, m: int, d: int) -> dict[str, Any]:
    """Astronomically exact single-day GanZhi & 4-action real-estate Saju verdict (입찰·계약·소유권이전·임장)."""
    dt_obj = date(y, m, d)
    date_str = dt_obj.isoformat()
    sun_wd = (dt_obj.weekday() + 1) % 7  # Sun=0..Sat=6
    wd_kr = WEEKDAY_KR[sun_wd]
    is_biz = _is_kr_business_day(dt_obj)

    dm = profile["day_master"]
    yong = profile["yongsin"]
    hee = profile["heesin"]
    gi = profile["gisin"]
    user_day_br = profile["day_branch"]
    chung_br = profile["chung_branch"]
    yukhap_br = profile["yukhap_branch"]
    cheoneul_set: set[str] = set(mod.CHEONEUL_GUIIN.get(dm) or ())
    stem_elem: dict[str, str] = mod.STEM_ELEMENT
    branch_main: dict[str, str] = mod.BRANCH_MAIN_STEM

    cache_key = (y, m, d)
    cached_gz = _DAY_GANZHI_CACHE.get(cache_key)
    if cached_gz is not None:
        day_pillar, day_gz_kr, lunar_short = cached_gz
    else:
        day_calc = mod.calculate_manseryeok(
            year=y,
            month=m,
            day=d,
            gender="M",
            hour=12,
            minute=0,
            calendar="solar",
            is_leap=False,
            yajasi=True,
            apply_tst=False,
            apply_dst=False,
        )
        day_pillar = day_calc["pillars"][2]
        day_gz_kr = mod.pillar_kr(day_pillar)
        lunar_raw = str(day_calc.get("input_lunar") or "")
        m_lun = re.search(r"음력\s+\d{4}-(\d{2})-(\d{2})(\s*\(윤달\))?", lunar_raw)
        lunar_short = (
            f"음{'윤' if m_lun.group(3) else ''} {int(m_lun.group(1))}.{int(m_lun.group(2))}"
            if m_lun
            else ""
        )
        _DAY_GANZHI_CACHE[cache_key] = (day_pillar, day_gz_kr, lunar_short)

    d_stem, d_branch = day_pillar[0], day_pillar[1]
    s_el = stem_elem[d_stem]
    b_main = branch_main[d_branch]
    b_el = stem_elem[b_main]
    tg_s = mod.get_ten_god(dm, d_stem)
    tg_b = mod.get_ten_god(dm, b_main)

    is_cheoneul = d_branch in cheoneul_set
    is_day_chung = (d_branch == chung_br)
    is_day_yukhap = (d_branch == yukhap_br)
    is_doc_luck = (tg_s in ("정인", "편인") or tg_b in ("정인", "편인"))
    is_jeongin = (tg_s == "정인" or tg_b == "정인")
    is_wealth_luck = (tg_s in ("정재", "편재") or tg_b in ("정재", "편재"))
    is_jeongjae = (tg_s == "정재" or tg_b == "정재")

    stem_yong = (s_el == yong)
    stem_hee = (s_el == hee)
    stem_gi = (s_el == gi)
    branch_yong = (b_el == yong)
    branch_hee = (b_el == hee)
    branch_gi = (b_el == gi)
    stem_good = stem_yong or stem_hee
    branch_good = branch_yong or branch_hee

    day_tags: list[str] = []
    if is_cheoneul:
        day_tags.append("천을귀인")
    if branch_yong:
        day_tags.append(f"지지 용신({ELEM_KR[yong]})")
    elif branch_hee:
        day_tags.append(f"지지 희신({ELEM_KR[hee]})")
    elif branch_gi:
        day_tags.append(f"지지 기신({ELEM_KR[gi]})")
    if stem_yong:
        day_tags.append(f"천간 용신({ELEM_KR[yong]})")
    elif stem_hee:
        day_tags.append(f"천간 희신({ELEM_KR[hee]})")
    elif stem_gi:
        day_tags.append(f"천간 기신({ELEM_KR[gi]})")
    if is_day_chung:
        day_tags.append(f"일지충({user_day_br}↔{d_branch})")
    elif is_day_yukhap:
        day_tags.append(f"일지육합({user_day_br}↔{d_branch})")
    if is_doc_luck:
        day_tags.append(f"문서운({'정인' if is_jeongin else '편인'})")
    if is_wealth_luck:
        day_tags.append(f"재물운({'정재' if is_jeongjae else '편재'})")

    # 4-Tier Classical Grade Classification
    if is_day_chung or (stem_gi and branch_gi) or (branch_gi and not is_cheoneul and not is_day_yukhap and not stem_yong):
        day_grade = "avoid"
        day_grade_label = "🔴 흉일·주의일 · 입찰/이전 회피"
        day_pill_short = "🔴 흉일·주의"
        if is_day_chung and branch_gi:
            action_guide = f"일지충({user_day_br}↔{d_branch}) + 기신 중첩 — 낙찰·계약·소유권이전 모두 회피 권장"
        elif is_day_chung:
            action_guide = f"일지충({user_day_br}↔{d_branch}) 변동 흉일 — 고가 추격 입찰·잔금/등기 접수 회피"
        elif stem_gi and branch_gi:
            action_guide = f"기신({ELEM_KR[gi]}) 중첩 흉일 — 신규 입찰·계약·소유권이전 보류 권장"
        else:
            action_guide = f"지지 기신({ELEM_KR[gi]}) 유입 — 무리한 입찰·등기 자제, 서류·현장 점검만 권장"
        saju_detail = (
            f"{day_pillar}({day_gz_kr})일은 천간 {ELEM_KR[s_el]}({tg_s}) · 지지 {ELEM_KR[b_el]}({tg_b})로 "
            f"내 일지({user_day_br}) 또는 기신({ELEM_KR[gi]})과 정면 충돌합니다. "
            "입찰표 제출·계약 날인·잔금 및 소유권이전 등기는 가급적 피하시고, 불가피한 기일이라면 보수적 상한선만 엄수하세요."
        )
    elif (not branch_gi) and (
        (branch_yong and (stem_good or is_cheoneul or is_doc_luck or is_wealth_luck or is_day_yukhap))
        or (is_cheoneul and (stem_good or branch_good))
        or (stem_yong and branch_good)
        or (branch_good and is_doc_luck and not stem_gi)
    ):
        day_grade = "best_bid"
        day_grade_label = "🟢 대길 · 낙찰/입찰·등기 최적일"
        day_pill_short = "🟢 낙찰대길"
        if is_cheoneul:
            action_guide = "천을귀인·용희신 대길일 — 핵심 물건 입찰·낙찰·소유권이전 최적"
        elif is_doc_luck:
            action_guide = "용희신·문서운(인성) 대길일 — 입찰·낙찰·소유권이전 등기 최상"
        elif is_day_yukhap:
            action_guide = f"일지육합({user_day_br}↔{d_branch})·용희신 대길일 — 안정적 낙찰·소유권이전 최적"
        else:
            action_guide = "낙찰·입찰·등기 대길일 — 준비된 용희신 물건 적극 응찰 및 잔금·이전 추천"
        saju_detail = (
            f"{day_pillar}({day_gz_kr})일은 천간 {ELEM_KR[s_el]}({tg_s}) · 지지 {ELEM_KR[b_el]}({tg_b})로 "
            f"내 용신({ELEM_KR[yong]})·희신({ELEM_KR[hee]})이 무충으로 들어오는 최고의 길일입니다. "
            "경공매 입찰·낙찰은 물론 잔금납부·소유권이전 등기에도 문서운과 재물운이 함께 실립니다."
        )
    elif (
        (not branch_gi and (is_jeongin or is_jeongjae))
        or (branch_good and not stem_gi)
        or (not branch_gi and stem_good and (is_doc_luck or is_wealth_luck or is_day_yukhap))
        or (is_cheoneul and (stem_good or is_day_yukhap))
    ):
        day_grade = "good_transfer"
        day_grade_label = "🔵 길일 · 잔금/소유권이전·계약 추천일"
        day_pill_short = "🔵 이전·계약길일"
        if is_cheoneul and branch_gi:
            action_guide = "천을귀인 보완 길일 — 계약 협의·명도 타협·잔금·소유권이전 추천"
        elif is_jeongin:
            action_guide = "정인 문서안정 길일 — 잔금납부·소유권이전 등기·계약서 작성 최적"
        elif is_jeongjae:
            action_guide = "정재 실속 길일 — 매매계약·잔금 정산·안전마진 입찰 유리"
        elif is_cheoneul:
            action_guide = "천을귀인 귀인일 — 소유권이전·명도 협의·계약 체결 추천"
        else:
            action_guide = "계약서 작성·잔금·소유권이전 등기 길일 — 차분한 선별 입찰도 양호"
        saju_detail = (
            f"{day_pillar}({day_gz_kr})일은 천간 {ELEM_KR[s_el]}({tg_s}) · 지지 {ELEM_KR[b_el]}({tg_b})로 "
            "충돌 없이 문서·재물·귀인 기운이 안정적으로 흐릅니다. 계약 체결, 잔금 납부, 소유권 이전 등기, 명도 협의에 강력 추천합니다."
        )
    else:
        day_grade = "normal"
        day_grade_label = "🟡 평일 · 선별 입찰/실무 가능"
        day_pill_short = "🟡 평"
        if branch_gi and stem_yong:
            action_guide = f"천간 용신({ELEM_KR[yong]})·지지 기신({ELEM_KR[gi]}) 혼재 — 안전마진·단독물건만 신중 선별"
        else:
            action_guide = "평운일 — 권리 안전성·감정가 대비 할인율 기준 선별 접근"
        saju_detail = (
            f"{day_pillar}({day_gz_kr})일은 천간 {ELEM_KR[s_el]}({tg_s}) · 지지 {ELEM_KR[b_el]}({tg_b})의 평운일입니다. "
            "특별한 길흉 편중이 없으므로 물건 자체의 안전마진과 권리 깨끗함 위주로 판단하세요."
        )

    # Compute dedicated Ownership Transfer (잔금·소유권이전등기) score & 4-action matrix
    t_score = 50.0
    if branch_yong:
        t_score += 22.0
    elif branch_hee:
        t_score += 14.0
    elif branch_gi:
        t_score -= 28.0
    if stem_yong:
        t_score += 12.0
    elif stem_hee:
        t_score += 8.0
    elif stem_gi:
        t_score -= 14.0
    if is_jeongin:
        t_score += 18.0
    elif is_doc_luck:
        t_score += 10.0
    if is_cheoneul:
        t_score += 16.0
    if is_day_yukhap:
        t_score += 12.0
    if is_jeongjae:
        t_score += 9.0
    if is_day_chung:
        t_score -= 40.0

    if day_grade == "best_bid":
        action_matrix = {
            "bid": {"status": "대길(적극추천)", "level": "best", "note": "핵심 목표 매물 응찰·낙찰 최적"},
            "contract": {"status": "추천", "level": "best", "note": "계약서 날인·보증금 납부 유리"},
            "transfer": {"status": "최적(문서길)" if (is_doc_luck or is_cheoneul) else "추천", "level": "best", "note": "잔금납부·소유권이전 등기 적합"},
            "field": {"status": "귀인길" if is_cheoneul else "좋음", "level": "good", "note": "임장·명도 협의 원만"},
        }
    elif day_grade == "good_transfer":
        action_matrix = {
            "bid": {"status": "양호(선별)", "level": "good", "note": "안전마진 확보 물건 입찰 양호"},
            "contract": {"status": "최적(추천)", "level": "best", "note": "계약 체결·보증금 지급 추천"},
            "transfer": {"status": "최적(강력추천)", "level": "best", "note": "잔금납부·소유권이전등기 촉탁 최적"},
            "field": {"status": "귀인최적" if is_cheoneul else "추천", "level": "best" if is_cheoneul else "good", "note": "명도 타협·등기 서류 접수 유리"},
        }
    elif day_grade == "avoid":
        action_matrix = {
            "bid": {"status": "회피(흉일)", "level": "avoid", "note": "추격 입찰·감정적 고가 응찰 금물"},
            "contract": {"status": "회피", "level": "avoid", "note": "큰 금액 계약·날인 하루 미루기 권장"},
            "transfer": {"status": "회피(등기주의)", "level": "avoid", "note": "잔금·소유권이전 등기는 다른 평일 길일 선택"},
            "field": {"status": "점검만", "level": "normal", "note": "단순 현장 답사·서류 열람만 권장"},
        }
    else:
        action_matrix = {
            "bid": {"status": "선별가능", "level": "normal", "note": "권리 깨끗한 저가 물건 중심"},
            "contract": {"status": "무난", "level": "normal", "note": "표준 조건 계약 무난"},
            "transfer": {"status": "무난", "level": "normal", "note": "기한 임박 시 잔금·이전 무난"},
            "field": {"status": "무난", "level": "normal", "note": "현장 임장·시세 조사 적합"},
        }

    return {
        "date": date_str,
        "day": d,
        "weekday": sun_wd,
        "weekday_kr": wd_kr,
        "is_business_day": is_biz,
        "lunar_date": lunar_short,
        "ganzhi": day_pillar,
        "ganzhi_kr": day_gz_kr,
        "stem_elem_kr": ELEM_KR[s_el],
        "branch_elem_kr": ELEM_KR[b_el],
        "ten_god_stem": tg_s,
        "ten_god_branch": tg_b,
        "is_cheoneul": is_cheoneul,
        "is_day_chung": is_day_chung,
        "is_day_yukhap": is_day_yukhap,
        "is_doc_luck": is_doc_luck,
        "is_jeongin": is_jeongin,
        "is_wealth_luck": is_wealth_luck,
        "day_grade": day_grade,
        "day_grade_label": day_grade_label,
        "day_pill_short": day_pill_short,
        "action_guide": action_guide,
        "saju_tags": day_tags,
        "saju_detail": saju_detail,
        "transfer_score": round(t_score, 1),
        "action_matrix": action_matrix,
    }


def _mini_step(ev: dict[str, Any], label: str, legal_basis: str) -> dict[str, Any]:
    return {
        "label": label,
        "legal_basis": legal_basis,
        "date": ev["date"],
        "weekday_kr": ev["weekday_kr"],
        "ganzhi": ev["ganzhi"],
        "ganzhi_kr": ev["ganzhi_kr"],
        "lunar_date": ev["lunar_date"],
        "day_grade": ev["day_grade"],
        "day_pill_short": ev["day_pill_short"],
        "saju_tags": ev["saju_tags"][:4],
        "action_guide": ev["action_guide"],
        "transfer_score": ev["transfer_score"],
    }


def compute_post_bid_timeline(mod: Any, profile: dict[str, Any], bid_date_str: str) -> dict[str, Any]:
    """Compute statutory Korean Court Auction & Onbid Post-Bid Schedule (매각허가→확정→잔금납부·소유권이전등기 최적 길일)."""
    yy, mm, dd = int(bid_date_str[0:4]), int(bid_date_str[5:7]), int(bid_date_str[8:10])
    d0 = date(yy, mm, dd)

    def _ev(dt_v: date) -> dict[str, Any]:
        return _evaluate_single_day_saju(mod, profile, dt_v.year, dt_v.month, dt_v.day)

    def _pick_window_days(start_d: date, end_d: date, top_n: int = 4) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        good_cands: list[tuple[float, str, dict[str, Any]]] = []
        avoid_cands: list[dict[str, Any]] = []
        cur = start_d
        while cur <= end_d:
            if _is_kr_business_day(cur):
                ev = _ev(cur)
                if ev["day_grade"] == "avoid":
                    avoid_cands.append(_mini_step(ev, "잔금·이전 회피 흉일", "일지충/기신 평일"))
                else:
                    # Slight bonus for good_transfer / best_bid / 정인 문서운 / 천을귀인
                    rank_sc = ev["transfer_score"] + (6.0 if ev["day_grade"] in ("best_bid", "good_transfer") else 0.0)
                    good_cands.append((rank_sc, ev["date"], ev))
            cur += timedelta(days=1)
        good_cands.sort(key=lambda x: (-x[0], x[1]))
        best_list = [
            _mini_step(
                ev,
                "잔금·소유권이전 최적" if (ev["day_grade"] in ("best_bid", "good_transfer")) else "잔금·이전 무난",
                " · ".join(ev["saju_tags"][:3]) or f"{ev['ganzhi']}({ev['ganzhi_kr']}) 평일 등기소 영업일",
            )
            for _sc, _ds, ev in good_cands[:top_n]
        ]
        # Sort top picks chronologically for intuitive reading while preserving top-pick badge
        if best_list:
            best_list[0]["is_top_pick"] = True
        return best_list, avoid_cands[:6]

    # 1. 대법원 법원경매 법정 절차 (민사집행법 제126조·129조·136조·142조)
    c_permit = _next_business_day(d0 + timedelta(days=7))
    c_confirm = _next_business_day(c_permit + timedelta(days=7))
    c_pay_start = _next_business_day(c_confirm + timedelta(days=3))
    c_pay_end = _next_business_day(c_confirm + timedelta(days=30))
    c_best_transfer, c_avoid_transfer = _pick_window_days(c_pay_start, c_pay_end, top_n=4)
    c_evict_best, _ = _pick_window_days(c_pay_start, c_pay_start + timedelta(days=18), top_n=2)

    # 2. 온비드 공매 법정 절차 (국세징수법·캠코 일반기준)
    o_open = _add_business_days(d0, 1)
    o_decide = _add_business_days(d0, 3)
    o_contract_end = _add_business_days(o_decide, 5)
    o_best_contract, _ = _pick_window_days(o_decide, o_contract_end, top_n=2)
    o_small_end = _next_business_day(o_decide + timedelta(days=7))
    o_large_end = _next_business_day(o_decide + timedelta(days=30))
    o_best_transfer, o_avoid_transfer = _pick_window_days(o_decide + timedelta(days=1), o_large_end, top_n=4)

    return {
        "bid_date": bid_date_str,
        "court": {
            "title": "⚖️ 대법원 법원경매 낙찰 시 사주 소유권이전 일정 (민사집행법 기준)",
            "steps": [
                _mini_step(_ev(d0), "① 입찰·매각기일 (낙찰일)", "경매 법정 응찰 · 최고가매수신고"),
                _mini_step(_ev(c_permit), "② 매각허가결정일 (D+7일)", "민사집행법 제126조 법원 매각허가"),
                _mini_step(_ev(c_confirm), "③ 매각허가확정일 (D+14일)", "즉시항고 기간(7일) 경과 · 잔금통지 발송"),
            ],
            "payment_window_start": c_pay_start.isoformat(),
            "payment_window_end": c_pay_end.isoformat(),
            "payment_window_note": "매각허가 확정 후 통상 1개월 이내(법원 대금지급기한 통지서 기준) 잔금 납부 즉시 소유권 취득 & 법원 소유권이전등기 촉탁",
            "best_transfer_days": c_best_transfer,
            "avoid_transfer_days": c_avoid_transfer,
            "eviction_best_days": c_evict_best,
            "eviction_note": "인도명령 신청 기한: 잔금 납부일로부터 6개월 이내 (민사집행법 제136조)",
        },
        "onbid": {
            "title": "🏛️ 온비드 공매 낙찰 시 사주 계약·소유권이전 일정 (국세징수법/캠코 기준)",
            "steps": [
                _mini_step(_ev(d0), "① 입찰마감일", "온비드 전자입찰 마감"),
                _mini_step(_ev(o_open), "② 개찰일 (+1영업일)", "개찰 및 최고가 낙찰자 선정"),
                _mini_step(_ev(o_decide), "③ 매각결정일 (+3영업일)", "압류재산 매각결정기일"),
            ],
            "contract_window_end": o_contract_end.isoformat(),
            "best_contract_days": o_best_contract,
            "transfer_window_small_end": o_small_end.isoformat(),
            "transfer_window_large_end": o_large_end.isoformat(),
            "payment_window_note": "압류재산 매각대금 납부기한: 낙찰가 3천만원 미만 7일 이내 / 3천만원 이상 30일 이내 (납부 후 공매기관 소유권이전등기 촉탁)",
            "best_transfer_days": o_best_transfer,
            "avoid_transfer_days": o_avoid_transfer,
        },
    }


def _query_available_auction_months() -> list[dict[str, Any]]:
    """Return active real-estate auction counts grouped by YYYY-MM so the calendar shows live months."""
    a_sql, a_params = _active_status_sql()
    conn = _connect()
    try:
        rows = conn.execute(
            f"""
            SELECT SUBSTR(sale_date, 1, 7) AS ym,
                   COUNT(*) AS total_cnt,
                   SUM(CASE WHEN source = '대법원경매' THEN 1 ELSE 0 END) AS court_cnt,
                   SUM(CASE WHEN source = '온비드공매' THEN 1 ELSE 0 END) AS onbid_cnt,
                   SUM(CASE WHEN source LIKE '%파산%' THEN 1 ELSE 0 END) AS bk_cnt
              FROM properties
             WHERE ({_REAL_ESTATE_ONLY_SQL})
               AND {a_sql}
               AND length(sale_date) >= 10
               AND SUBSTR(sale_date, 1, 4) != '2999'
             GROUP BY ym
             ORDER BY ym ASC
            """,
            a_params,
        ).fetchall()
    finally:
        conn.close()
    out: list[dict[str, Any]] = []
    for r in rows:
        ym = str(r["ym"] or "")
        if len(ym) == 7 and ym[4] == "-":
            out.append(
                {
                    "ym": ym,
                    "year": int(ym[:4]),
                    "month": int(ym[5:7]),
                    "total": int(r["total_cnt"] or 0),
                    "court": int(r["court_cnt"] or 0),
                    "onbid": int(r["onbid_cnt"] or 0),
                    "bankruptcy": int(r["bk_cnt"] or 0),
                }
            )
    return out


def build_saju_auction_calendar(
    birth_input: str = "",
    *,
    calendar: str | None = None,
    gender: str | None = None,
    birth_date: str | None = None,
    birth_time: str | None = None,
    unknown_time: bool = False,
    year: int = 2027,
    month: int = 1,
    region: str | None = None,
    max_price: int | None = None,
) -> dict[str, Any]:
    """Build a precision monthly Saju Daily GanZhi (일진) x Real Auction Schedule + Ownership Transfer Timeline."""
    try:
        y = int(year)
        m = int(month)
    except (TypeError, ValueError):
        return {"ok": False, "status": "INVALID_YM", "message": "조회 연·월이 올바르지 않습니다."}
    if not (1900 <= y <= 2100 and 1 <= m <= 12):
        return {"ok": False, "status": "INVALID_YM", "message": "조회 가능한 연도(1900~2100)와 월(1~12)을 선택해 주세요."}

    err, mod, calc, profile = _parse_and_compute_chart(
        birth_input,
        calendar=calendar,
        gender=gender,
        birth_date=birth_date,
        birth_time=birth_time,
        unknown_time=unknown_time,
    )
    if err is not None or calc is None or profile is None:
        return err or {"ok": False, "status": "CALC_ERROR", "message": "만세력 분석에 실패했습니다."}

    dm = profile["day_master"]
    user_day_br = profile["day_branch"]
    chung_br = profile["chung_branch"]
    cheoneul_set: set[str] = set(mod.CHEONEUL_GUIIN.get(dm) or ())

    # 1. Fetch ALL active real-estate items scheduled in (y, m) and bucket by exact YYYY-MM-DD
    month_rows = _query_month_auction_rows(y, m, region=region, max_price=max_price)
    by_date: dict[str, list[dict[str, Any]]] = {}
    for prop in month_rows:
        sd = str(prop.get("sale_date") or "").strip()[:10]
        if len(sd) == 10:
            by_date.setdefault(sd, []).append(prop)

    # 2. Evaluate EVERY calendar day 1..last_day with astronomically exact GanZhi + Post-Bid Ownership Transfer Timeline
    _first_wd_mon0, last_day = pycal.monthrange(y, m)
    days_out: list[dict[str, Any]] = []
    month_court_total = 0
    month_onbid_total = 0
    month_bk_total = 0
    month_total = 0

    for d in range(1, last_day + 1):
        ev_day = _evaluate_single_day_saju(mod, profile, y, m, d)
        date_str = ev_day["date"]
        post_timeline = compute_post_bid_timeline(mod, profile, date_str)

        # Evaluate scheduled auctions on this exact YYYY-MM-DD (fast 2-pass: score all, enrich top 25!)
        day_props = by_date.get(date_str) or []
        court_cnt = 0
        onbid_cnt = 0
        bk_cnt = 0
        fast_ranked: list[tuple[float, int, dict[str, Any], dict[str, Any]]] = []

        for prop in day_props:
            src = str(prop.get("source") or "")
            if src == "대법원경매":
                court_cnt += 1
            elif src == "온비드공매":
                onbid_cnt += 1
            elif "파산" in src:
                bk_cnt += 1

            ev_fast = _evaluate_property_for_saju(prop, profile, include_rights_detail=False)
            min_p = int(prop.get("min_price") or 0)
            fast_ranked.append((ev_fast["saju_core_score"], -min_p, prop, ev_fast))

        fast_ranked.sort(key=lambda x: (x[0], x[1]), reverse=True)
        top_items: list[dict[str, Any]] = []
        for _sc, _neg_p, prop, ev_fast in fast_ranked[:25]:
            rfd = _build_rights_fit_detail(
                prop, profile, ev_fast["jimok"], ev_fast["detailed_type"], ev_fast["reg_desc"],
                ev_fast["is_share"], ev_fast["severe_hits"], ev_fast["caution_hits"],
                ev_fast["rs_str"], ev_fast["grade"],
            )
            cap_l = rfd["capacity_level"]
            can_h = rfd["can_handle_special"]
            bv = (
                f"✅ {can_h}" if cap_l == "good"
                else (f"🔷 {can_h}" if cap_l == "conditional" else (f"⚠️ {can_h}" if cap_l == "warn" else f"🚫 {can_h}"))
            )
            bvl = "good" if cap_l == "good" else (("good" if not ev_fast["is_share"] else "warn") if cap_l == "conditional" else cap_l)
            pid = prop["id"]
            app_p = int(prop.get("appraisal_price") or 0)
            min_p = int(prop.get("min_price") or 0)
            disc = round((min_p / app_p) * 100.0, 1) if (app_p > 0 and min_p > 0) else 100.0
            top_items.append(
                {
                    "id": pid,
                    "case_number": prop.get("case_number"),
                    "source": str(prop.get("source") or ""),
                    "region": str(prop.get("region") or "기타"),
                    "address": prop.get("address") or prop.get("title") or "",
                    "court_name": str(prop.get("court_name") or ""),
                    "property_type": str(prop.get("property_type") or "기타"),
                    "detailed_type": ev_fast["detailed_type"],
                    "jimok": ev_fast["jimok"],
                    "appraisal_price": app_p,
                    "min_price": min_p,
                    "discount_pct": disc,
                    "fail_count": int(prop.get("fail_count") or 0),
                    "sale_date": date_str,
                    "signal_grade": ev_fast["grade"],
                    "road_status": ev_fast["rs_str"],
                    "saju_core_score": ev_fast["saju_core_score"],
                    "saju_elements": [ELEM_KR[e] for e in ev_fast["prop_elems"]],
                    "is_share": ev_fast["is_share"],
                    "bid_verdict": bv,
                    "bid_verdict_level": bvl,
                    "rights_fit_detail": rfd,
                    "rights_fit_summary": rfd["summary"],
                    "legal_points": rfd["legal_points"],
                    "thumb_url": f"/api/properties/{pid}/thumb-image",
                }
            )

        day_total = len(day_props)
        month_court_total += court_cnt
        month_onbid_total += onbid_cnt
        month_bk_total += bk_cnt
        month_total += day_total

        day_entry = dict(ev_day)
        day_entry.update(
            {
                "court_count": court_cnt,
                "onbid_count": onbid_cnt,
                "bankruptcy_count": bk_cnt,
                "total_count": day_total,
                "post_bid_timeline": post_timeline,
                "items": top_items,
            }
        )
        days_out.append(day_entry)

    def _compact_day(entry: dict[str, Any]) -> dict[str, Any]:
        return {
            "date": entry["date"],
            "day": entry["day"],
            "weekday_kr": entry["weekday_kr"],
            "ganzhi": entry["ganzhi"],
            "ganzhi_kr": entry["ganzhi_kr"],
            "court_count": entry["court_count"],
            "onbid_count": entry["onbid_count"],
            "bankruptcy_count": entry["bankruptcy_count"],
            "total_count": entry["total_count"],
            "action_guide": entry["action_guide"],
        }

    best_bid_days = [_compact_day(x) for x in days_out if x["day_grade"] == "best_bid"]
    good_transfer_days = [_compact_day(x) for x in days_out if x["day_grade"] == "good_transfer"]
    avoid_days = [_compact_day(x) for x in days_out if x["day_grade"] == "avoid"]
    available_months = _query_available_auction_months()

    summary = {
        "year": y,
        "month": m,
        "month_label": f"{y}년 {m}월",
        "total_days": last_day,
        "total_auctions": month_total,
        "court_total": month_court_total,
        "onbid_total": month_onbid_total,
        "bankruptcy_total": month_bk_total,
        "best_bid_count": len(best_bid_days),
        "good_transfer_count": len(good_transfer_days),
        "avoid_count": len(avoid_days),
        "best_bid_days": best_bid_days,
        "good_transfer_days": good_transfer_days,
        "avoid_days": avoid_days,
        "best_bid_dates": [x["date"] for x in best_bid_days],
        "good_transfer_dates": [x["date"] for x in good_transfer_days],
        "avoid_dates": [x["date"] for x in avoid_days],
        "available_months": available_months,
        "day_master_kr": profile["day_master_kr"],
        "yongsin_kr": profile["yongsin_kr"],
        "heesin_kr": profile["heesin_kr"],
        "gisin_kr": profile["gisin_kr"],
        "day_branch": user_day_br,
        "chung_branch": chung_br,
        "cheoneul_branches": sorted(cheoneul_set),
    }

    return {
        "ok": True,
        "status": "OK",
        "year": y,
        "month": m,
        "summary": summary,
        "chart": {
            "input_solar": calc["input_solar"],
            "input_lunar": calc["input_lunar"],
            "gender": calc["gender"],
            "pillars_str": calc["pillars_str"],
            "pillars_kr_str": calc["pillars_kr_str"],
        },
        "days": days_out,
    }


def generate_saju_land_ai_summary(match_result: dict[str, Any]) -> dict[str, Any]:
    """Generate personalized Saju x Real Estate consulting report covering BOTH Best Lands AND Danger Lands."""
    from backend.ai_analyst import _call_gemini, _get_keys

    chart = match_result.get("chart") or {}
    prof = match_result.get("profile") or {}
    avoid = prof.get("avoid_profile") or {}
    cards = match_result.get("classical_cards") or []
    top_items = (match_result.get("items") or [])[:5]
    danger_items = (match_result.get("danger_items") or [])[:5]

    cards_txt = "\n".join(
        f"- [{c['card_id']} · {c['classic']}] {c['title']}: {c['rule']}" for c in cards[:5]
    ) or "- 고전 원전 카드 참조 없음"
    good_txt = "\n".join(
        f"- {idx+1}위(순수궁합 {it.get('saju_core_score', it.get('saju_fit_score'))}점): {it['case_number']} | {it['address']} | "
        f"{it.get('detailed_type') or it['property_type']}(지목:{it.get('jimok') or '-'}) | 최저가 {int(it.get('min_price') or 0):,}원 | "
        f"권리감당력:{(it.get('rights_fit_detail') or {}).get('can_handle_special', it.get('bid_verdict', '-'))} | "
        f"근거:{', '.join(it.get('saju_reasons') or [])}"
        for idx, it in enumerate(top_items)
    ) or "- 없음"
    danger_txt = "\n".join(
        f"- 위험{idx+1}(위험 {it['saju_fit_score']}점 / 순수궁합 {it.get('saju_core_score', '-')}점): {it['case_number']} | {it['address']} | "
        f"{it.get('detailed_type') or it['property_type']}(지목:{it.get('jimok') or '-'}) | 최저가 {int(it.get('min_price') or 0):,}원 | "
        f"위험근거:{', '.join(it.get('saju_reasons') or [])}"
        for idx, it in enumerate(danger_items)
    ) or "- 없음"

    prompt = (
        "당신은 대한민국 정통 고전 사주명리학(자평진전·적천수·궁통보감·삼명통회)과 실전 부동산 경공매 투자에 정통한 컨설턴트입니다.\n"
        "[절대 원칙]\n"
        "1. 특정 물건종류나 지분·특수물건을 1차원적으로 배제하지 말고, 순수 사주×땅 궁합과 내 사주 원국(비겁·관살·인성·식상)의 권리 해결력을 구분해 객관 평가하세요.\n"
        "2. '사면 좋은 땅'뿐 아니라 '사면 큰일 나는 땅(기신 이중충돌 + 치명 지뢰)'을 똑같이 구체적으로 경고하세요.\n"
        "3. 사주 궁합은 입지·지목·타이밍 참고 지표이며, 최종 입찰은 등기부·도로·명세서 확인이 최우선임을 명시하세요.\n\n"
        f"[확정 만세력]\n"
        f"- 원국: {chart.get('pillars_str')} [{chart.get('pillars_kr_str')}] ({chart.get('gender')})\n"
        f"- 일간/월지/일지: {prof.get('day_master_kr')} / 월지 {prof.get('month_branch')} / 일지 {prof.get('day_branch')} | 신강약: {prof.get('strength')} ({prof.get('support_pct')}%)\n"
        f"- 원국 십성 분포: {prof.get('ten_god_counts')}\n"
        f"- 오행 비중: {prof.get('elem_pct')}\n"
        f"- 용신: {prof.get('yongsin_kr')} / 희신: {prof.get('heesin_kr')} / 기신: {prof.get('gisin_kr')}\n"
        f"- 추천 전국 지역: {', '.join(prof.get('recommended_regions') or [])}\n"
        f"- 회피 금기 지역·경고: {', '.join(avoid.get('avoid_regions') or [])} | {avoid.get('gisin_warning')}\n"
        f"- 3년 세운 흐름: {prof.get('timing_3y')}\n\n"
        f"[고전 명리 정제 DB 실인용 카드]\n{cards_txt}\n\n"
        f"[✅ 사주 맞춤 추천 TOP 5 (전체 {match_result.get('matched_count', 0)}건 중)]\n{good_txt}\n\n"
        f"[🚨 사면 큰일 나는 땅·부동산 WORST 5 (전체 {match_result.get('danger_count', 0)}건 중)]\n{danger_txt}\n\n"
        "아래 4개 항목으로 간결하고 날카로운 실전 리포트를 작성하세요:\n"
        "1. [내 사주에 딱 맞는 지역·지목·물건 총평] (고전 원전 인용)\n"
        "2. [✅ 추천 매물 TOP 1~3 맞춤 해설] (순수 사주 궁합 + 지분/특수권리 감당력 + 핵심 법률 체크포인트)\n"
        "3. [🚨 사면 큰일 나는 땅 WORST 1~3 경고 해설] (왜 내 사주 기신·일지충과 부딪히고 현실 권리/맹지까지 위험한지 구체적 경고)\n"
        "4. [2026~2028년 매수 vs 관망 행동 전략]\n"
    )

    gm_keys = _get_keys("GEMINI_API_KEYS", "GEMINI_API_KEY")
    if gm_keys:
        res = _call_gemini(prompt, gm_keys)
        if res:
            return {"ok": True, "live_ai": True, "provider": res[1], "report": res[0]}

    fallback = (
        f"1. [내 사주 맞춤 총평]\n- 원국 {chart.get('pillars_str')} ({prof.get('strength')}): 용신 {prof.get('yongsin_kr')} · 희신 {prof.get('heesin_kr')} / 추천 지역: {', '.join(prof.get('recommended_regions') or [])}\n\n"
        f"2. [🚨 사면 큰일 나는 금기]\n- 기신 {avoid.get('gisin_kr')} 지역({', '.join(avoid.get('avoid_regions') or [])}) 및 {avoid.get('gisin_warning')}\n- {avoid.get('day_branch_warning')}"
    )
    return {"ok": True, "live_ai": False, "provider": "정통 고전 규칙 엔진", "report": fallback}
