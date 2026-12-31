"""4-Gate Korean Real Estate Legal Permit Advisor & Reverse Property Recommender.

목적·업종·법령 4관문 역방향 매물 추천 엔진:
A. Comprehensive Korean Law Nickname & Typo Expander (`LAW_ALIAS_MAP`, `expand_law_aliases`)
   - Expands colloquial short names & typos (분뇨법, 국계법, 산지법, 농지법, 동보법, 그린벨트, GB,
     팔당, 군보법 등) to official statutory names, linked land-use zones, and `law.go.kr` links.
B. 10 Built-in 2025~2026 Korean 4-Gate Legal Permit Blueprints (`PERMIT_BLUEPRINTS`):
   1. 동물위탁관리업 (강아지 학교·애견유치원·애견호텔·반려견 훈련소·애견운동장 등)
   2. 가축사육·축사 (한우·양돈·양계·목장·분뇨법 등)
   3. 야영장·캠핑장 (글램핑·카라반·오토캠핑 등)
   4. 펜션·농어촌민박·숙박 (풀빌라·게스트하우스·모텔 등)
   5. 카페·음식점(근린생활시설) (베이커리·식당·상가 창업 등)
   6. 전원주택·농막·체류형쉼터 (세컨하우스·귀농·귀촌 등)
   7. 공장·창고·물류센터 (제조업 허가·공장 설립 등)
   8. 요양원·노유자시설 (주간보호센터·실버타운·어린이집 등)
   9. 태양광 발전사업 (발전소·신재생에너지 등)
   10. 스마트팜·영농·과수원 (비닐하우스·귀농 농사 등)
C. Dynamic Gemini AI Fallback (`resolve_permit_blueprint`, `detect_permit_intent`)
   - Generates an identical 4-Gate Permit Blueprint JSON for ANY novel business/permit request
     (세차장, 스크린골프, 수목장, 고물상, 사찰, 병원, 주차장 등) via live Google Gemini
     (`gemini-3.1-flash-lite`, 5s timeout, 30-min in-memory cache).
D. Real DB 4-Gate Evaluator & 3-Tier Ranker (`filter_and_score_for_permit`)
   - Hard-rejects impossible parcels (위반건축물, 맹지/현황도로, 금지 용도지역·규제구역, 불가 유형/지목).
   - Ranks surviving parcels into Tier 1 (적합·최우선, 85~98), Tier 2 (조건부 가능·조례/전용 확인, 65~84),
     and Tier 3 (토지이용계획 미조회 후보, 45~60 — included only if Tier 1+2 < 15).
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

# Ensure .env is loaded even when permit_advisor is imported standalone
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
# Law.go.kr Official URL Helpers
# ---------------------------------------------------------------------------

_LAW_BASE_URL = "https://www.law.go.kr/lsSc.do?menuId=1&subMenuId=15&tabMenuId=81&query="
_ORDIN_BASE_URL = "https://www.law.go.kr/ordinSc.do?menuId=3&subMenuId=27&tabMenuId=139&query="


def build_law_url(law_name: str) -> str:
    """Build official Korean Ministry of Government Legislation (법제처) statute search link."""
    return f"{_LAW_BASE_URL}{quote((law_name or '').strip())}"


def build_ordinance_url(query: str) -> str:
    """Build official law.go.kr municipal ordinance search link."""
    return f"{_ORDIN_BASE_URL}{quote((query or '').strip())}"


# ---------------------------------------------------------------------------
# A. Comprehensive Korean Law Nickname & Typo Expander
# ---------------------------------------------------------------------------

_LAW_DEFINITIONS: list[dict[str, Any]] = [
    {
        "official_name": "가축분뇨의 관리 및 이용에 관한 법률",
        "short_name": "가축분뇨법",
        "aliases": [
            "가축분뇨의 관리 및 이용에 관한 법률",
            "가축분뇨법",
            "가축분뇨관리법",
            "분뇨법",
            "분료법",
            "가축법",
            "축분법",
            "가축사육제한법",
        ],
        "linked_zones": ["가축사육제한구역"],
        "positive_zone_direct": False,
        "summary": "가축 사육 및 분뇨 처리·가축사육제한구역(지자체 조례 이격거리 포함) 규정",
    },
    {
        "official_name": "국토의 계획 및 이용에 관한 법률",
        "short_name": "국토계획법",
        "aliases": [
            "국토의 계획 및 이용에 관한 법률",
            "국토계획법",
            "국계법",
            "국토법",
            "국토이용법",
            "도시계획법",
        ],
        "linked_zones": [
            "계획관리지역",
            "생산관리지역",
            "보전관리지역",
            "자연녹지지역",
            "농림지역",
            "자연환경보전지역",
            "지구단위계획구역",
        ],
        "positive_zone_direct": False,
        "summary": "용도지역·용도지구·용도구역별 건축물 허용 용도 및 건폐율·용적률 규정",
    },
    {
        "official_name": "산지관리법",
        "short_name": "산지관리법",
        "aliases": ["산지관리법", "산지법", "산림법", "산지전용법", "임야법"],
        "linked_zones": ["보전산지", "준보전산지"],
        "positive_zone_direct": False,
        "summary": "보전산지(임업용·공익용)·준보전산지 구분 및 산지전용허가·경사도·복구의무 규정",
    },
    {
        "official_name": "농지법",
        "short_name": "농지법",
        "aliases": [
            "농지법",
            "절대농지",
            "농취증법",
            "농지전용법",
            "농업진흥법",
        ],
        "linked_zones": ["농업진흥구역", "농업보호구역"],
        "positive_zone_direct": False,
        "direct_zone_aliases": {"절대농지": ["농업진흥구역"]},
        "summary": "농업진흥구역(절대농지)·농업보호구역 행위제한 및 농지취득자격증명·농지전용 규정",
    },
    {
        "official_name": "건축법",
        "short_name": "건축법",
        "aliases": ["건축법", "건축물법", "접도법", "용도변경법"],
        "linked_zones": ["위반건축물", "접도"],
        "positive_zone_direct": False,
        "summary": "건축물 용도분류(시행령 별표1), 폭 4m 도로 2m 접도 의무, 용도변경·위반건축물 규정",
    },
    {
        "official_name": "동물보호법",
        "short_name": "동물보호법",
        "aliases": ["동물보호법", "동물법", "동보법", "반려동물법", "애견법"],
        "linked_zones": [],
        "positive_zone_direct": False,
        "summary": "동물위탁관리업·동물미용업·동물운송업·동물판매업 영업등록 및 시설·인력 기준 규정",
    },
    {
        "official_name": "관광진흥법",
        "short_name": "관광진흥법",
        "aliases": ["관광진흥법", "관광법", "야영장법", "캠핑장법", "야영법"],
        "linked_zones": ["관광단지"],
        "positive_zone_direct": False,
        "summary": "일반야영장·자동차야영장(캠핑·글램핑·카라반) 등록 기준 및 안전·위생 규정",
    },
    {
        "official_name": "식품위생법",
        "short_name": "식품위생법",
        "aliases": ["식품위생법", "식품법", "식위법", "음식점법"],
        "linked_zones": [],
        "positive_zone_direct": False,
        "summary": "휴게음식점(카페·제과)·일반음식점 영업신고 및 시설기준 규정",
    },
    {
        "official_name": "개발제한구역의 지정 및 관리에 관한 특별조치법",
        "short_name": "개발제한구역법",
        "aliases": [
            "개발제한구역의 지정 및 관리에 관한 특별조치법",
            "개발제한구역법",
            "개발제한법",
            "개특법",
            "그린벨트",
            "그린밸트",
            "개제구",
            "GB",
        ],
        "linked_zones": ["개발제한구역"],
        "positive_zone_direct": True,
        "summary": "개발제한구역(그린벨트) 내 건축·형질변경·용도변경 엄격 제한 규정",
    },
    {
        "official_name": "수도법",
        "short_name": "수도법",
        "aliases": [
            "수도법",
            "상수원법",
            "상수원보호법",
            "팔당법",
            "팔당",
            "한강수계법",
        ],
        "linked_zones": ["상수원보호구역", "수변구역", "수질보전특별대책지역"],
        "positive_zone_direct": False,
        "direct_zone_aliases": {
            "팔당": ["상수원보호구역", "수변구역", "수질보전특별대책지역"],
            "팔당법": ["상수원보호구역", "수변구역", "수질보전특별대책지역"],
            "상수원법": ["상수원보호구역"],
            "상수원보호법": ["상수원보호구역"],
        },
        "summary": "상수원보호구역·수변구역·수질보전특별대책지역 내 행위제한 및 오수처리 기준 규정",
    },
    {
        "official_name": "군사기지 및 군사시설 보호법",
        "short_name": "군사기지법",
        "aliases": [
            "군사기지 및 군사시설 보호법",
            "군사기지법",
            "군사시설법",
            "군사보호법",
            "군사법",
            "군보법",
            "비행안전법",
        ],
        "linked_zones": ["군사시설보호구역", "비행안전"],
        "positive_zone_direct": False,
        "summary": "통제·제한보호구역, 비행안전구역, 대공방어협조구역 군부대 협의 및 고도제한 규정",
    },
    {
        "official_name": "자연공원법",
        "short_name": "자연공원법",
        "aliases": ["자연공원법", "국립공원법", "도립공원법", "공원법"],
        "linked_zones": ["자연공원"],
        "positive_zone_direct": False,
        "summary": "국립·도립·군립공원 내 행위허가 및 건축·형질변경 제한 규정",
    },
    {
        "official_name": "하천법",
        "short_name": "하천법",
        "aliases": ["하천법", "소하천법", "소하천정비법"],
        "linked_zones": ["하천구역"],
        "positive_zone_direct": False,
        "summary": "하천구역·소하천구역 점용허가 및 하천연안 건축제한 규정",
    },
    {
        "official_name": "문화유산의 보존 및 활용에 관한 법률",
        "short_name": "문화유산법(구 문화재보호법)",
        "aliases": [
            "문화유산의 보존 및 활용에 관한 법률",
            "문화재보호법",
            "문화재법",
            "문화유산법",
            "유산법",
        ],
        "linked_zones": ["문화재보호구역"],
        "positive_zone_direct": False,
        "summary": "문화재보호구역·역사문화환경보존지역 현상변경 허가 및 고도·외관 규제",
    },
    {
        "official_name": "노인복지법",
        "short_name": "노인복지법",
        "aliases": ["노인복지법", "요양원법", "노복법"],
        "linked_zones": [],
        "positive_zone_direct": False,
        "summary": "노인의료복지시설(요양원)·재가노인복지시설(주간보호) 설치·인력·시설기준 규정",
    },
    {
        "official_name": "농어촌정비법",
        "short_name": "농어촌정비법",
        "aliases": ["농어촌정비법", "민박법", "농어촌민박법"],
        "linked_zones": ["자연취락지구"],
        "positive_zone_direct": False,
        "summary": "농어촌민박사업 신고(연면적 230㎡ 미만 단독주택, 실거주 요건 등) 및 관광농원 규정",
    },
    {
        "official_name": "전기사업법",
        "short_name": "전기사업법",
        "aliases": ["전기사업법", "태양광법", "발전사업법", "신재생법"],
        "linked_zones": [],
        "positive_zone_direct": False,
        "summary": "태양광 등 신재생에너지 발전사업 허가 및 계통연계 기준 규정",
    },
    {
        "official_name": "산업집적활성화 및 공장설립에 관한 법률",
        "short_name": "산업집적법",
        "aliases": [
            "산업집적활성화 및 공장설립에 관한 법률",
            "산업집적법",
            "산집법",
            "공장설립법",
            "산단법",
        ],
        "linked_zones": ["배출시설설치제한지역", "공장설립제한지역"],
        "positive_zone_direct": False,
        "summary": "공장설립 승인·등록(500㎡ 이상), 수도권 공장총량제 및 지식산업센터 규정",
    },
    {
        "official_name": "도시개발법",
        "short_name": "도시개발법",
        "aliases": ["도시개발법", "도개법", "환지법"],
        "linked_zones": ["도시개발구역"],
        "positive_zone_direct": False,
        "summary": "도시개발구역 지정·환지계획 및 개발행위 제한 규정",
    },
    {
        "official_name": "빈집 및 소규모주택 정비에 관한 특례법",
        "short_name": "빈집특례법",
        "aliases": [
            "빈집 및 소규모주택 정비에 관한 특례법",
            "빈집특례법",
            "소규모정비법",
            "모아타운법",
            "가로주택법",
        ],
        "linked_zones": [],
        "positive_zone_direct": False,
        "summary": "가로주택정비·소규모재건축·모아타운 사업요건 및 조합원 지위 규정",
    },
    {
        "official_name": "민사집행법",
        "short_name": "민사집행법",
        "aliases": ["민사집행법", "민집법", "경매법"],
        "linked_zones": [],
        "positive_zone_direct": False,
        "summary": "부동산 강제·임의경매, 배당순위, 말소기준권리, 인도명령, 재매각 절차 규정",
    },
    {
        "official_name": "채무자 회생 및 파산에 관한 법률",
        "short_name": "채무자회생법",
        "aliases": [
            "채무자 회생 및 파산에 관한 법률",
            "채무자회생법",
            "회생법",
            "파산법",
            "도산법",
            "통합도산법",
        ],
        "linked_zones": [],
        "positive_zone_direct": False,
        "summary": "파산재산 환가·별제권·파산관재인 임의매각 및 회생담보권 규정",
    },
    {
        "official_name": "물환경보전법",
        "short_name": "물환경보전법",
        "aliases": ["물환경보전법", "물환경법", "수질법", "배출시설법", "수변법"],
        "linked_zones": ["배출시설설치제한지역", "수질보전특별대책지역", "수변구역"],
        "positive_zone_direct": False,
        "summary": "폐수배출시설 설치허가·제한지역(세차장·공장 등 수질오염물질 배출) 규정",
    },
    {
        "official_name": "수도권정비계획법",
        "short_name": "수도권정비계획법",
        "aliases": ["수도권정비계획법", "수도권정비법", "수정법"],
        "linked_zones": ["자연보전권역", "과밀억제권역", "성장관리권역"],
        "positive_zone_direct": False,
        "summary": "수도권 3대 권역(과밀억제·성장관리·자연보전) 내 공장·대형건축 행위제한 규정",
    },
    {
        "official_name": "도로법",
        "short_name": "도로법",
        "aliases": ["도로법", "접도구역법"],
        "linked_zones": ["접도구역"],
        "positive_zone_direct": False,
        "summary": "고속국도·일반국도·지방도 접도구역 내 건축물 신축·증축 제한 및 도로점용허가 규정",
    },
    {
        "official_name": "도시 및 주거환경정비법",
        "short_name": "도시정비법",
        "aliases": ["도시 및 주거환경정비법", "도시정비법", "도정법", "재개발법", "재건축법"],
        "linked_zones": ["재정비촉진지구"],
        "positive_zone_direct": False,
        "summary": "재개발·재건축 정비구역 지정, 조합원 분양자격, 현금청산·전매제한 규정",
    },
    {
        "official_name": "공중위생관리법",
        "short_name": "공중위생관리법",
        "aliases": ["공중위생관리법", "공중위생법", "공위법", "숙박업법"],
        "linked_zones": [],
        "positive_zone_direct": False,
        "summary": "일반·생활숙박업, 목욕장업, 이용·미용업 영업신고 및 위생기준 규정",
    },
    {
        "official_name": "스마트농업 육성 및 지원에 관한 법률",
        "short_name": "스마트농업법",
        "aliases": ["스마트농업 육성 및 지원에 관한 법률", "스마트농업법", "스마트팜법"],
        "linked_zones": ["농림지역", "농업진흥구역"],
        "positive_zone_direct": False,
        "summary": "스마트팜·수직농장 등 스마트농업 시설 설치 지원 및 농지 타용도 일시사용 규정",
    },
    {
        "official_name": "장사 등에 관한 법률",
        "short_name": "장사법",
        "aliases": ["장사 등에 관한 법률", "장사법", "분묘법", "수목장법"],
        "linked_zones": [],
        "positive_zone_direct": False,
        "summary": "분묘 설치기간·개장허가·분묘기지권(2001.1.13. 기준) 및 수목장림·봉안시설 허가 규정",
    },
    {
        "official_name": "폐기물관리법",
        "short_name": "폐기물관리법",
        "aliases": ["폐기물관리법", "폐기물법", "고물상법", "자원순환법"],
        "linked_zones": [],
        "positive_zone_direct": False,
        "summary": "폐기물처리업·재활용업(자원순환관련시설)·고물상 허가 및 입지제한 규정",
    },
    {
        "official_name": "주차장법",
        "short_name": "주차장법",
        "aliases": ["주차장법"],
        "linked_zones": [],
        "positive_zone_direct": False,
        "summary": "노외주차장·부설주차장 설치 기준 및 용도변경 시 주차대수 확보 의무 규정",
    },
    {
        "official_name": "영유아보육법",
        "short_name": "영유아보육법",
        "aliases": ["영유아보육법", "보육법", "어린이집법"],
        "linked_zones": [],
        "positive_zone_direct": False,
        "summary": "어린이집 인가 기준, 층수·비상재해대비시설 및 교육환경보호구역 요건 규정",
    },
]

# Public flat lookup map: alias -> normalized metadata dict (including official law.go.kr link)
LAW_ALIAS_MAP: dict[str, dict[str, Any]] = {}
for _ldef in _LAW_DEFINITIONS:
    _url = build_law_url(_ldef["official_name"])
    for _al in _ldef["aliases"]:
        LAW_ALIAS_MAP[_al] = {
            "alias": _al,
            "official_name": _ldef["official_name"],
            "short_name": _ldef["short_name"],
            "linked_zones": list(_ldef["linked_zones"]),
            "direct_zones": list((_ldef.get("direct_zone_aliases") or {}).get(_al, _ldef["linked_zones"])),
            "positive_zone_direct": bool(_ldef.get("positive_zone_direct"))
            or (_al in (_ldef.get("direct_zone_aliases") or {})),
            "url": _url,
            "summary": _ldef["summary"],
        }

_SORTED_LAW_ALIASES: list[str] = sorted(LAW_ALIAS_MAP.keys(), key=len, reverse=True)

_LAW_NEG_SUFFIX_RE = re.compile(
    r"^(?:이|가|은|는|에|을|를|도|의|으로|로)?\s*"
    r"(?:안\s*걸리\w*|안걸리\w*|걸리지\s*않\w*|안\s*받\w*|받지\s*않\w*|안\s*묶\w*|묶이지\s*않\w*|"
    r"적용\s*안\s*되\w*|미적용\w*|미해당\w*|무관\w*|제외\w*|빼고|말고|없는|없음|없고|아닌|아님|"
    r"피하\w*|피해\w*|벗어난|밖\w*|해제\w*|규제\s*없\w*)"
)

_LAW_TRAIL_PARTICLE_RE = re.compile(r"^(?:이|가|은|는|에|을|를|도|의|으로|로|상|관련|규제)?")


def expand_law_aliases(text: str) -> dict[str, Any]:
    """Expand Korean law nicknames/typos to official names, linked zones, and law.go.kr links.

    Also detects negation around law aliases (e.g. '분뇨법 안 걸리는', '그린벨트 제외')
    so callers can immediately add linked zones to `exclude_zones` and mask spans cleanly.
    """
    raw = (text or "").strip()
    if not raw:
        return {
            "matched": [],
            "expanded_text": "",
            "inferred_include_zones": [],
            "inferred_exclude_zones": [],
            "matched_spans": [],
            "display_pairs": [],
        }

    matched: list[dict[str, Any]] = []
    matched_spans: list[tuple[int, int]] = []
    seen_officials: set[str] = set()
    occupied = [False] * len(raw)

    for alias in _SORTED_LAW_ALIASES:
        is_ascii = alias.isascii()
        if is_ascii:
            pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(alias)}(?![A-Za-z0-9])", re.IGNORECASE)
        else:
            # Guard Korean boundary on left (e.g., avoid matching '수도법' inside unrelated compounds)
            pat = re.compile(rf"(?<![가-힣]){re.escape(alias)}")

        for m in pat.finditer(raw):
            s, e = m.start(), m.end()
            if any(occupied[i] for i in range(s, e)):
                continue

            # Guard: do not match '팔당' inside a real station/dong if followed by 역/동/리/댐?
            # Actually '팔당' alone or '팔당 규제/제외/상수원' is fine; skip '팔당역'/'팔당리' location queries!
            if alias == "팔당" and e < len(raw) and raw[e] in ("역", "동", "리", "면"):
                continue

            meta = LAW_ALIAS_MAP[alias]
            tail = raw[e:]
            m_neg = _LAW_NEG_SUFFIX_RE.match(tail)
            negated = bool(m_neg)
            span_end = e + m_neg.end() if m_neg else e
            if not m_neg:
                m_part = _LAW_TRAIL_PARTICLE_RE.match(tail)
                if m_part and m_part.end() > 0:
                    span_end = e + m_part.end()

            for i in range(s, min(len(raw), span_end)):
                occupied[i] = True
            matched_spans.append((s, span_end))

            if meta["official_name"] not in seen_officials:
                seen_officials.add(meta["official_name"])
                matched.append(
                    {
                        "alias": m.group(0),
                        "official_name": meta["official_name"],
                        "short_name": meta["short_name"],
                        "linked_zones": list(meta["direct_zones"] or meta["linked_zones"]),
                        "url": meta["url"],
                        "summary": meta["summary"],
                        "negated": negated,
                        "span": [s, span_end],
                        "positive_zone_direct": meta["positive_zone_direct"],
                    }
                )

    inferred_include_zones: list[str] = []
    inferred_exclude_zones: list[str] = []
    display_pairs: list[str] = []

    for item in matched:
        al = item["alias"]
        off = item["official_name"]
        if al != off:
            display_pairs.append(f"{al} → {off}")
        else:
            display_pairs.append(off)

        zones = item["linked_zones"]
        if item["negated"]:
            for z in zones:
                if z not in ("위반건축물", "접도") and z not in inferred_exclude_zones:
                    inferred_exclude_zones.append(z)
        elif item["positive_zone_direct"]:
            for z in zones:
                if z not in ("위반건축물", "접도") and z not in inferred_include_zones:
                    inferred_include_zones.append(z)

    # Build human-readable expanded_text
    expanded = raw
    for item in matched:
        if item["alias"] != item["official_name"]:
            expanded += f" ({item['official_name']})"

    return {
        "matched": matched,
        "expanded_text": expanded,
        "inferred_include_zones": inferred_include_zones,
        "inferred_exclude_zones": inferred_exclude_zones,
        "matched_spans": matched_spans,
        "display_pairs": display_pairs,
    }


# ---------------------------------------------------------------------------
# B. 10 Built-in 2025~2026 Korean 4-Gate Legal Permit Blueprints
# ---------------------------------------------------------------------------

def _statute(name: str, official_name: str, note: str) -> dict[str, str]:
    return {
        "name": name,
        "official_name": official_name,
        "note": note,
        "url": build_law_url(official_name),
    }


PERMIT_BLUEPRINTS: dict[str, dict[str, Any]] = {
    "동물위탁관리업": {
        "key": "동물위탁관리업",
        "business_name": "동물위탁관리업 (애견학교·유치원·호텔·훈련소)",
        "short_name": "동물위탁관리업",
        "category": "반려동물·서비스",
        "source": "builtin",
        "triggers": [
            "강아지 학교", "강아지학교", "애견학교", "애견 학교",
            "애견유치원", "애견 유치원", "강아지 유치원", "강아지유치원", "펫유치원",
            "애견호텔", "애견 호텔", "강아지 호텔", "강아지호텔", "펫호텔", "펫시팅",
            "반려견 훈련소", "반려견훈련소", "강아지 훈련소", "강아지훈련소", "애견훈련소", "애견훈련",
            "반려견 학교", "반려견학교", "동물위탁관리업", "동물위탁", "반려동물 위탁", "반려동물",
            "애견카페", "강아지 카페", "애견운동장", "강아지 운동장", "강아지운동장",
            "애견놀이터", "강아지 놀이터", "반려견 운동장", "애견펜션",
        ],
        "statutes": [
            _statute("동물보호법 (등록제)", "동물보호법", "관할 시·군·구청 축산과(동물보호팀) 영업등록 필수"),
            _statute("건축법 시행령 별표1 (근린생활시설)", "건축법", "300㎡ 미만 제1종 근생 / 300㎡ 이상 제2종 근생"),
            _statute("국토의 계획 및 이용에 관한 법률", "국토의 계획 및 이용에 관한 법률", "용도지역별 근린생활시설 건축·입지 허용 여부"),
            _statute("농지법", "농지법", "비진흥 농지(전·답·과수원) 전용허가 및 농업진흥구역 제한"),
            _statute("산지관리법", "산지관리법", "준보전산지 산지전용허가 및 보전산지 원칙 불가"),
            _statute("가축분뇨의 관리 및 이용에 관한 법률", "가축분뇨의 관리 및 이용에 관한 법률", "교외 60㎡ 초과 대형·야외 사육시설 시 환경과 조례 확인"),
        ],
        "gate1_building": {
            "title": "관문 1 · 건축물 용도",
            "allowed": "300㎡ 미만 = 제1종 근린생활시설 / 300㎡ 이상 = 제2종 근린생활시설",
            "forbidden": "주택(단독·다가구·다세대·아파트 용도변경 전), 기존 축사·견사(동물·식물관련시설), 가설건축물(농막·컨테이너), 위반건축물",
            "preferred_building_keywords": ["근린생활시설", "근린상가", "제1종근린", "제2종근린", "상가", "점포"],
            "cond_building_keywords": ["단독주택", "다가구", "창고", "공장"],
            "forbidden_building_keywords": ["아파트", "다세대", "연립", "축사", "견사", "동식물", "농막", "컨테이너", "가설건축물", "위반건축물"],
        },
        "gate2_jimok": {
            "title": "관문 2 · 지목 (토지 성격)",
            "optimal": "대(대지), 잡종지",
            "conditional": "전·답·과수원(비진흥 농지 → 농지전용 필요), 임야(준보전산지 → 산지전용 필요), 창고·공장용지(지목변경·용도변경 확인)",
            "forbidden": "농업진흥구역(절대농지), 보전산지(임업용·공익용산지)",
            "optimal_jimoks": ["대", "대지", "잡종지"],
            "conditional_jimoks": ["전", "답", "과수원", "임야", "창고용지", "공장용지", "목장용지"],
            "forbidden_jimoks": ["하천", "구거", "유지", "제방", "도로", "철도용지", "묘지"],
        },
        "gate3_prpos": {
            "title": "관문 3 · 용도지역 (국토계획법)",
            "optimal": "계획관리지역(건폐율 40%), 자연녹지지역(마당형 20%), 준주거, 중심·일반·근린상업, 일반·준공업",
            "conditional": "제1·2·3종 일반주거지역(방음·소음 민원 및 조례 확인), 생산·보전관리지역(지자체 조례 확인)",
            "forbidden": "농림지역, 자연환경보전지역, 보전녹지지역",
            "optimal_zones": [
                "계획관리지역", "자연녹지지역", "준주거지역",
                "중심상업지역", "일반상업지역", "근린상업지역",
                "일반공업지역", "준공업지역",
            ],
            "conditional_zones": [
                "제1종일반주거지역", "제2종일반주거지역", "제3종일반주거지역",
                "생산관리지역", "보전관리지역", "자연취락지구",
            ],
        },
        "gate4_traps": {
            "title": "관문 4 · 금지 구역 · 실무 함정",
            "items": [
                "개발제한구역(그린벨트) · 상수원보호구역 · 수변구역 · 수질보전특별대책지역",
                "가축사육제한구역 (60㎡ 초과 교외 대형시설은 가축분뇨법 배출시설 적용 여부 환경과 확인 필수)",
                "맹지 절대 불가 (건축법상 폭 4m 이상 도로에 2m 이상 접도 필수 — 현황도로·사유지 주의)",
                "위반건축물 (불법증축·무단용도변경 해소 전 영업등록 불가)",
                "지구단위계획 불허업종 · 집합건물(상가/오피스텔) 관리규약상 반려동물 금지 조항",
            ],
        },
        "check_depts": ["축산과(동물보호팀)", "건축과(근생 용도변경·접도)", "환경과(교외 60㎡ 초과 시 가축분뇨법 확인)"],
        "ordinance_keywords": ["도시계획 조례", "가축분뇨 관리 조례", "동물보호 조례"],
        "facility_notes": "이중문·개별휴식실·CCTV 전면 의무·20마리당 1명 관리인력 필수 / 목욕→동물미용업, 픽업→동물운송업, 음료판매→휴게음식점 별도 영업등록 필요",
        "preferred_types": ["대지", "토지", "근린상가", "공장/창고", "임야", "농지"],
        "optimal_types": ["대지", "근린상가", "토지"],
        "conditional_types": ["공장/창고", "임야", "농지", "단독주택", "단독/다가구"],
        "forbidden_types": ["아파트", "다세대/빌라", "도시형생활주택"],
        "preferred_zones": [
            "계획관리지역", "자연녹지지역", "준주거지역",
            "중심상업지역", "일반상업지역", "근린상업지역",
            "일반공업지역", "준공업지역", "생산관리지역",
            "제1종일반주거지역", "제2종일반주거지역", "제3종일반주거지역",
        ],
        "forbidden_zones": [
            "개발제한구역", "농림지역", "자연환경보전지역", "보전녹지지역",
            "상수원보호구역", "수변구역", "농업진흥구역", "보전산지",
        ],
        "warn_zones": ["가축사육제한구역", "수질보전특별대책지역", "지구단위계획구역"],
        "warn_zone_messages": {
            "가축사육제한구역": "⚠️ 60㎡ 초과 시 관할 환경과 가축분뇨법 조례 확인 필수!",
            "수질보전특별대책지역": "⚠️ 수질보전특별대책지역 — 오수처리시설 용량·입지 제한 확인 필수",
            "지구단위계획구역": "⚠️ 지구단위계획구역 — 불허용도(반려동물/근생 업종 제한) 확인 필수",
        },
        "db_exclude_zones": [],
        "exclude_rights": ["위반건축물"],
        "require_non_blind_road": True,
        "summary_one_liner": "동물보호법 등록제(300㎡ 미만 1종·이상 2종 근생) — 계획관리·자연녹지·준주거·상업·공업 대지/근생 우선, 그린벨트·농림·절대농지·보전산지·맹지·위반건축물 배제",
    },
    "가축사육·축사": {
        "key": "가축사육·축사",
        "business_name": "가축사육·축사 (한우·양돈·양계·목장)",
        "short_name": "가축사육·축사",
        "category": "축산·농업",
        "source": "builtin",
        "triggers": [
            "축사", "우사", "돈사", "계사", "한우", "양돈", "양계",
            "가축 키울", "소 키울", "돼지 키울", "닭 키울", "염소 키울",
            "가축 사육", "가축사육", "목장", "축산업", "축사 부지", "분뇨법", "가축분뇨법",
        ],
        "statutes": [
            _statute("가축분뇨의 관리 및 이용에 관한 법률", "가축분뇨의 관리 및 이용에 관한 법률", "가축사육제한구역 외 입지 및 가축분뇨 배출시설 설치허가·신고"),
            _statute("축산법", "축산법", "축산업 허가·등록 기준 및 단위면적당 적정 사육두수"),
            _statute("국토의 계획 및 이용에 관한 법률", "국토의 계획 및 이용에 관한 법률", "관리·농림지역 동식물관련시설 건축 허용"),
            _statute("농지법 · 산지관리법", "농지법", "농지전용·산지전용 허가 및 농업진흥구역 축사 특례 확인"),
        ],
        "gate1_building": {
            "title": "관문 1 · 건축물 용도",
            "allowed": "동물 및 식물 관련 시설 (축사·퇴비사·가축분뇨처리시설)",
            "forbidden": "주거용 건물(아파트·빌라·주택), 상업시설, 위반건축물",
            "preferred_building_keywords": ["축사", "동식물", "목장", "창고"],
            "cond_building_keywords": ["공장", "근린"],
            "forbidden_building_keywords": ["아파트", "다세대", "연립", "오피스텔", "위반건축물"],
        },
        "gate2_jimok": {
            "title": "관문 2 · 지목 (토지 성격)",
            "optimal": "목장용지, 잡종지, 대(대지), 전·답(축사 전용 가능 농지)",
            "conditional": "임야(준보전산지 → 산지전용·경사도 확인)",
            "forbidden": "하천·구거·유지·도로·묘지, 공익용산지",
            "optimal_jimoks": ["목장용지", "전", "답", "과수원", "잡종지", "대", "대지"],
            "conditional_jimoks": ["임야", "창고용지"],
            "forbidden_jimoks": ["하천", "구거", "유지", "제방", "도로", "철도용지", "묘지"],
        },
        "gate3_prpos": {
            "title": "관문 3 · 용도지역 (국토계획법)",
            "optimal": "계획관리지역, 생산관리지역, 농림지역, 보전관리지역",
            "conditional": "자연녹지지역(지자체 조례상 축사 허용 여부 극히 엄격)",
            "forbidden": "주거지역 전체, 상업지역 전체, 자연환경보전지역, 개발제한구역",
            "optimal_zones": ["계획관리지역", "생산관리지역", "농림지역", "보전관리지역"],
            "conditional_zones": ["자연녹지지역", "생산녹지지역"],
        },
        "gate4_traps": {
            "title": "관문 4 · 금지 구역 · 실무 함정",
            "items": [
                "가축사육제한구역 절대 불가 (지자체 가축분뇨 관리 조례상 주거밀집지역·하천·도로 이격거리 100m~2,000m 필수 확인)",
                "개발제한구역(그린벨트) · 상수원보호구역 · 수변구역 · 배출시설설치제한지역",
                "맹지 불가 (사료차·분뇨수거차 진입 가능한 폭 4m 이상 도로 접도 필수)",
                "주변 민원(악취·소음) 및 기존 축사 무허가 적법화 여부",
            ],
        },
        "check_depts": ["환경과(가축분뇨 배출시설·이격거리)", "축산과(축산업 허가)", "건축과(동식물관련시설 건축허가)"],
        "ordinance_keywords": ["가축분뇨의 관리 및 이용에 관한 조례", "가축사육제한 조례", "도시계획 조례"],
        "facility_notes": "축종별(소·돼지·닭·개) 주거밀집지역 이격거리가 시·군 조례마다 상이(소 100~500m, 돼지·닭 500~2,000m)하므로 지번별 환경과 사전조회 필수",
        "preferred_types": ["임야", "농지", "토지"],
        "optimal_types": ["농지", "토지", "임야"],
        "conditional_types": ["대지", "공장/창고"],
        "forbidden_types": ["아파트", "다세대/빌라", "오피스텔", "도시형생활주택", "근린상가", "숙박시설"],
        "preferred_zones": ["계획관리지역", "생산관리지역", "농림지역", "보전관리지역"],
        "forbidden_zones": [
            "가축사육제한구역", "개발제한구역", "상수원보호구역", "수변구역",
            "주거지역", "상업지역", "자연환경보전지역",
        ],
        "warn_zones": ["수질보전특별대책지역", "배출시설설치제한지역", "보전산지", "군사시설보호구역"],
        "warn_zone_messages": {
            "수질보전특별대책지역": "⚠️ 수질보전특별대책지역 — 축산폐수 배출시설 입지 제한 확인 필수",
            "배출시설설치제한지역": "⚠️ 배출시설설치제한지역 — 가축분뇨 배출시설 허가 불가 가능성 높음(환경과 필수 확인)",
            "보전산지": "⚠️ 보전산지(임업용·공익용) 포함 — 농림어업인 자격 축사 특례 여부 확인 필수",
            "군사시설보호구역": "⚠️ 군사시설보호구역 — 관할 군부대 협의 필요",
        },
        "db_exclude_zones": ["가축사육제한구역"],
        "exclude_rights": ["위반건축물"],
        "require_non_blind_road": True,
        "summary_one_liner": "가축분뇨법 핵심 — 가축사육제한구역·그린벨트·상수원·주거/상업지역 절대 배제, 계획·생산·보전관리·농림지역 비제한 토지 최우선",
    },
    "야영장·캠핑장": {
        "key": "야영장·캠핑장",
        "business_name": "야영장·캠핑장 (글램핑·카라반·오토캠핑)",
        "short_name": "야영장·캠핑장",
        "category": "관광·레저",
        "source": "builtin",
        "triggers": [
            "캠핑장", "글램핑", "카라반", "오토캠핑", "야영장",
            "캠핑 부지", "캠핑장 허가", "야영장 등록",
        ],
        "statutes": [
            _statute("관광진흥법 (야영장업 등록)", "관광진흥법", "일반야영장·자동차야영장 등록(부지 면적·진입로·소화·오수·전기 안전기준)"),
            _statute("국토의 계획 및 이용에 관한 법률", "국토의 계획 및 이용에 관한 법률", "계획·생산·보전관리·자연녹지 야영장시설 개발행위허가"),
            _statute("산지관리법", "산지관리법", "준보전산지 산지전용·경사도·입목축적 기준 확인"),
            _statute("농지법", "농지법", "비진흥 농지 전용허가 (농업진흥구역 야영장 원칙 불가)"),
        ],
        "gate1_building": {
            "title": "관문 1 · 건축물 용도",
            "allowed": "야영장 시설 (관리동·화장실·샤워실·취사장 합계 300㎡ 미만 건축허가·가설건축물 특례)",
            "forbidden": "공동주택(아파트·빌라), 위반건축물, 무단 농막·불법 카라반",
            "preferred_building_keywords": ["야영장", "캠핑", "근린생활시설", "단독주택"],
            "cond_building_keywords": ["창고", "숙박"],
            "forbidden_building_keywords": ["아파트", "다세대", "연립", "오피스텔", "위반건축물"],
        },
        "gate2_jimok": {
            "title": "관문 2 · 지목 (토지 성격)",
            "optimal": "유원지, 잡종지, 대(대지)",
            "conditional": "임야(준보전산지 → 산지전용), 전·답·과수원(비진흥 농지 → 농지전용)",
            "forbidden": "농업진흥구역(절대농지), 보전산지(임업용·공익용산지), 하천·구거",
            "optimal_jimoks": ["유원지", "대", "대지", "잡종지"],
            "conditional_jimoks": ["임야", "전", "답", "과수원", "목장용지"],
            "forbidden_jimoks": ["하천", "구거", "유지", "제방", "도로", "철도용지", "묘지"],
        },
        "gate3_prpos": {
            "title": "관문 3 · 용도지역 (국토계획법)",
            "optimal": "계획관리지역, 보전관리지역, 생산관리지역, 자연녹지지역",
            "conditional": "자연취락지구, 농림지역(산림청 숲속야영장 별도 특례만 가능)",
            "forbidden": "개발제한구역, 상수원보호구역, 농업진흥구역, 보전산지, 자연환경보전지역",
            "optimal_zones": ["계획관리지역", "보전관리지역", "생산관리지역", "자연녹지지역"],
            "conditional_zones": ["자연취락지구", "계획관리"],
        },
        "gate4_traps": {
            "title": "관문 4 · 금지 구역 · 실무 함정",
            "items": [
                "개발제한구역 · 상수원보호구역 · 농업진흥구역 · 보전산지(임업용·공익용산지)",
                "진입도로 요건: 야영장업 등록 시 차량 통행 가능한 진입로 확보 필수(맹지·현황도로 불가)",
                "산사태위험지역·침수위험지역(소하천 인접)·경사도 초과(보통 15~25도 미만 조례 기준)",
                "오수처리시설(개인하수처리시설) 방류수역·하천 점용허가 가능 여부",
            ],
        },
        "check_depts": ["문화관광과(야영장업 등록)", "허가과·산림과(개발행위·산지전용)", "환경과(오수처리·하천 방류)"],
        "ordinance_keywords": ["도시계획 조례", "개발행위허가 경사도 조례", "야영장 등록 기준"],
        "facility_notes": "야영지 1사이트당 최소 면적·소화기·일산화탄소 경보기·비상방송·대피로 확보 필수, 글램핑·카라반은 관광진흥법 시행규칙 안전·위생기준 충족 필요",
        "preferred_types": ["임야", "토지", "대지", "농지"],
        "optimal_types": ["대지", "토지", "임야"],
        "conditional_types": ["농지", "단독주택", "단독/다가구", "숙박시설"],
        "forbidden_types": ["아파트", "다세대/빌라", "오피스텔", "도시형생활주택", "공장/창고"],
        "preferred_zones": ["계획관리지역", "보전관리지역", "생산관리지역", "자연녹지지역"],
        "forbidden_zones": [
            "개발제한구역", "상수원보호구역", "농업진흥구역", "보전산지",
            "자연환경보전지역", "공업지역",
        ],
        "warn_zones": ["수변구역", "수질보전특별대책지역", "소하천구역", "문화재보호구역", "군사시설보호구역"],
        "warn_zone_messages": {
            "수변구역": "⚠️ 수변구역 — 오수처리 및 야영장 시설 입지 제한 확인 필수",
            "수질보전특별대책지역": "⚠️ 수질보전특별대책지역 — 오수방류·정화조 기준 엄격(환경과 확인)",
            "소하천구역": "⚠️ 소하천구역 인접 — 침수위험구역 여부 및 하천점용 확인 필수",
            "문화재보호구역": "⚠️ 문화재·역사문화환경보존지역 — 현상변경 허가 검토 필요",
            "군사시설보호구역": "⚠️ 군사시설보호구역 — 관할 군부대 협의 필요",
        },
        "db_exclude_zones": [],
        "exclude_rights": ["위반건축물"],
        "require_non_blind_road": True,
        "summary_one_liner": "관광진흥법 야영장업 — 계획·생산·보전관리·자연녹지(준보전산지·비진흥농지·대지) 우선, 그린벨트·상수원·절대농지·보전산지·맹지 배제",
    },
    "펜션·농어촌민박·숙박": {
        "key": "펜션·농어촌민박·숙박",
        "business_name": "펜션·농어촌민박·숙박업 (풀빌라·게스트하우스)",
        "short_name": "펜션·숙박업",
        "category": "숙박·관광",
        "source": "builtin",
        "triggers": [
            "펜션", "농어촌민박", "민박", "풀빌라", "게스트하우스",
            "숙박업", "모텔", "독채펜션", "숙박시설", "스테이",
        ],
        "statutes": [
            _statute("농어촌정비법 (농어촌민박)", "농어촌정비법", "농어촌지역 단독·다가구주택 연면적 230㎡ 미만, 실거주 요건(전입·거주)"),
            _statute("공중위생관리법 (숙박업)", "공중위생관리법", "일반숙박업·생활숙박업 신고(숙박시설 건축물 용도 필수)"),
            _statute("국토의 계획 및 이용에 관한 법률", "국토의 계획 및 이용에 관한 법률", "계획관리·상업·준주거·자연취락지구 숙박/민박 입지 규정"),
            _statute("건축법", "건축법", "단독주택(민박) vs 숙박시설(일반펜션/모텔) 용도 구분 및 접도 요건"),
        ],
        "gate1_building": {
            "title": "관문 1 · 건축물 용도",
            "allowed": "농어촌민박 = 단독주택·다가구주택(연면적 230㎡ 미만) / 일반 숙박업 = 숙박시설",
            "forbidden": "공동주택(아파트·빌라·오피스텔 불법숙박), 근생 무단숙박, 위반건축물",
            "preferred_building_keywords": ["숙박시설", "펜션", "민박", "단독주택", "다가구", "모텔", "호텔"],
            "cond_building_keywords": ["근린생활시설", "근린주택"],
            "forbidden_building_keywords": ["아파트", "다세대", "연립", "공장", "창고", "축사", "위반건축물"],
        },
        "gate2_jimok": {
            "title": "관문 2 · 지목 (토지 성격)",
            "optimal": "대(대지), 잡종지",
            "conditional": "전·답·과수원(비진흥 농지 전용), 임야(준보전산지 전용)",
            "forbidden": "농업진흥구역(절대농지), 보전산지(임업용·공익용산지)",
            "optimal_jimoks": ["대", "대지", "잡종지"],
            "conditional_jimoks": ["전", "답", "과수원", "임야"],
            "forbidden_jimoks": ["하천", "구거", "유지", "제방", "도로", "철도용지", "묘지"],
        },
        "gate3_prpos": {
            "title": "관문 3 · 용도지역 (국토계획법)",
            "optimal": "계획관리지역, 자연취락지구, 자연녹지지역(민박), 상업지역(일반숙박), 준주거지역",
            "conditional": "생산·보전관리지역(단독주택 신축 후 농어촌민박 한정, 일반숙박 불가)",
            "forbidden": "개발제한구역, 상수원보호구역, 농업진흥구역, 보전산지, 자연환경보전지역",
            "optimal_zones": [
                "계획관리지역", "자연취락지구", "자연녹지지역",
                "중심상업지역", "일반상업지역", "근린상업지역", "준주거지역",
            ],
            "conditional_zones": ["생산관리지역", "보전관리지역", "제1종일반주거지역", "제2종일반주거지역"],
        },
        "gate4_traps": {
            "title": "관문 4 · 금지 구역 · 실무 함정",
            "items": [
                "개발제한구역 · 상수원보호구역 · 농업진흥구역 · 보전산지",
                "학교정화구역(상대보호구역·절대보호구역 — 일반숙박업은 교육청 심의·금지 주의)",
                "계획관리지역 숙박시설은 조례상 주거밀집지·관광지 이격 및 오수처리 기준 확인 필수",
                "농어촌민박은 주택 소유·임차인의 관할 시·군 6개월 이상 실거주(예외 사유 포함) 요건 확인",
            ],
        },
        "check_depts": ["농정과·관광과(농어촌민박 신고)", "위생과(일반숙박업 신고)", "건축과(단독/숙박 용도·접도)"],
        "ordinance_keywords": ["도시계획 조례", "농어촌민박 운영 지침", "하수도 조례"],
        "facility_notes": "농어촌민박은 연면적 230㎡ 미만·소화기·단독경보형감지기·일산화탄소경보기·피난유도등 필수 / 풀빌라 수영장은 체육시설법·오수처리 용량 별도 확인",
        "preferred_types": ["숙박시설", "단독주택", "단독/다가구", "대지", "토지", "임야"],
        "optimal_types": ["숙박시설", "단독주택", "단독/다가구", "대지"],
        "conditional_types": ["토지", "임야", "농지", "근린상가"],
        "forbidden_types": ["아파트", "다세대/빌라", "도시형생활주택", "공장/창고"],
        "preferred_zones": [
            "계획관리지역", "자연취락지구", "자연녹지지역",
            "중심상업지역", "일반상업지역", "근린상업지역", "준주거지역",
            "생산관리지역", "보전관리지역",
        ],
        "forbidden_zones": [
            "개발제한구역", "상수원보호구역", "농업진흥구역", "보전산지",
            "자연환경보전지역", "공업지역",
        ],
        "warn_zones": ["상대보호구역", "절대보호구역", "수변구역", "수질보전특별대책지역", "지구단위계획구역"],
        "warn_zone_messages": {
            "상대보호구역": "⚠️ 학교 상대보호구역 — 일반숙박업 금지·심의 대상(교육지원청 확인 필수)",
            "절대보호구역": "⚠️ 학교 절대보호구역 — 일반숙박업 불가(농어촌민박만 별도 검토)",
            "수변구역": "⚠️ 수변구역 — 숙박시설 신축 제한(농어촌민박·기존주택 여부 확인)",
            "수질보전특별대책지역": "⚠️ 수질보전특별대책지역 — 오수처리시설 방류 기준 엄격",
            "지구단위계획구역": "⚠️ 지구단위계획구역 — 숙박용도 불허 여부 확인 필수",
        },
        "db_exclude_zones": [],
        "exclude_rights": ["위반건축물"],
        "require_non_blind_road": True,
        "summary_one_liner": "농어촌정비법(민박 230㎡ 미만)·공중위생법(숙박업) — 계획관리·자연취락·자연녹지·상업·준주거 숙박/단독/대지 우선, 그린벨트·상수원·절대농지·보전산지 배제",
    },
    "카페·음식점(근린생활시설)": {
        "key": "카페·음식점(근린생활시설)",
        "business_name": "카페·음식점 (제1·2종 근린생활시설 창업·신축)",
        "short_name": "카페·음식점",
        "category": "외식·근린상업",
        "source": "builtin",
        "triggers": [
            "카페", "베이커리", "대형카페", "브런치카페", "디저트카페", "커피숍",
            "식당", "음식점", "레스토랑", "근생 신축", "근린생활시설 신축", "상가 창업",
        ],
        "statutes": [
            _statute("식품위생법 (휴게·일반음식점)", "식품위생법", "휴게음식점(300㎡ 미만 1종 / 이상 2종)·일반음식점(2종 근생) 영업신고"),
            _statute("건축법 시행령 별표1", "건축법", "제1종·제2종 근린생활시설 용도, 부설주차장 및 접도 요건"),
            _statute("국토의 계획 및 이용에 관한 법률", "국토의 계획 및 이용에 관한 법률", "용도지역별 휴게·일반음식점 허용 면적·조례 확인"),
            _statute("하수도법", "하수도법", "대형카페·음식점 하수도원인자부담금 및 정화조(오수처리) 용량"),
        ],
        "gate1_building": {
            "title": "관문 1 · 건축물 용도",
            "allowed": "제1종 근린생활시설(300㎡ 미만 휴게음식점·제과점) / 제2종 근린생활시설(일반음식점·300㎡ 이상 카페)",
            "forbidden": "주거용 주택(용도변경 전), 창고·공장 무단영업, 위반건축물",
            "preferred_building_keywords": ["근린생활시설", "근린상가", "제1종근린", "제2종근린", "상가", "판매시설"],
            "cond_building_keywords": ["단독주택", "다가구", "근린주택"],
            "forbidden_building_keywords": ["아파트", "다세대", "연립", "축사", "위반건축물"],
        },
        "gate2_jimok": {
            "title": "관문 2 · 지목 (토지 성격)",
            "optimal": "대(대지), 잡종지",
            "conditional": "전·답·과수원(비진흥 농지 전용), 임야(준보전산지 전용)",
            "forbidden": "농업진흥구역(절대농지), 보전산지(임업용·공익용산지)",
            "optimal_jimoks": ["대", "대지", "잡종지"],
            "conditional_jimoks": ["전", "답", "과수원", "임야", "창고용지"],
            "forbidden_jimoks": ["하천", "구거", "유지", "제방", "도로", "철도용지", "묘지"],
        },
        "gate3_prpos": {
            "title": "관문 3 · 용도지역 (국토계획법)",
            "optimal": "계획관리지역, 자연녹지지역, 준주거지역, 상업지역, 제1·2·3종 일반주거지역, 자연취락지구",
            "conditional": "생산관리지역(조례상 1종 근생 휴게음식점 일부 허용, 일반음식점 제한 주의)",
            "forbidden": "개발제한구역, 농림지역, 자연환경보전지역, 농업진흥구역, 보전산지",
            "optimal_zones": [
                "계획관리지역", "자연녹지지역", "준주거지역",
                "중심상업지역", "일반상업지역", "근린상업지역", "유통상업지역",
                "제1종일반주거지역", "제2종일반주거지역", "제3종일반주거지역",
                "자연취락지구",
            ],
            "conditional_zones": ["생산관리지역", "준공업지역", "일반공업지역"],
        },
        "gate4_traps": {
            "title": "관문 4 · 금지 구역 · 실무 함정",
            "items": [
                "개발제한구역 · 농림지역 · 자연환경보전지역 · 농업진흥구역 · 보전산지",
                "상수원보호구역 · 수변구역 · 수질보전특별대책지역 (오수처리·음식점 신축 제한)",
                "주차장 확보 의무 (교외 대형카페·근생 용도변경 시 부설주차장 대수 부족 주의)",
                "위반건축물 등재 및 정화조 용량 부족(하수도 원인자부담금 수천만 원 발생 가능)",
            ],
        },
        "check_depts": ["위생과(영업신고)", "건축과(근생 용도변경·주차장)", "환경과·하수과(정화조·오수처리)"],
        "ordinance_keywords": ["도시계획 조례", "주차장 설치 및 관리 조례", "하수도 사용 조례"],
        "facility_notes": "베이커리 대형카페는 300㎡ 이상 시 2종 근생(또는 판매시설) + 정화조 용량 증설·소방설비 필수, 기존 단독주택 개조 시 내진·주차장·장애인편의시설 검토 필요",
        "preferred_types": ["근린상가", "대지", "토지", "단독주택", "단독/다가구"],
        "optimal_types": ["근린상가", "대지"],
        "conditional_types": ["토지", "단독주택", "단독/다가구", "농지", "임야"],
        "forbidden_types": ["아파트", "다세대/빌라", "도시형생활주택"],
        "preferred_zones": [
            "계획관리지역", "자연녹지지역", "준주거지역",
            "중심상업지역", "일반상업지역", "근린상업지역",
            "제1종일반주거지역", "제2종일반주거지역", "제3종일반주거지역",
            "자연취락지구",
        ],
        "forbidden_zones": [
            "개발제한구역", "농림지역", "자연환경보전지역",
            "농업진흥구역", "보전산지",
        ],
        "warn_zones": ["상수원보호구역", "수변구역", "수질보전특별대책지역", "지구단위계획구역"],
        "warn_zone_messages": {
            "상수원보호구역": "⚠️ 상수원보호구역 — 음식점·카페 신축·용도변경 엄격 제한(환경과 확인 필수)",
            "수변구역": "⚠️ 수변구역 — 식품접객업 신축 제한 여부 확인 필수",
            "수질보전특별대책지역": "⚠️ 수질보전특별대책지역 — 오수처리시설 용량 기준 엄격",
            "지구단위계획구역": "⚠️ 지구단위계획구역 — 허용용도·건폐율 세부계획 확인 필요",
        },
        "db_exclude_zones": [],
        "exclude_rights": ["위반건축물"],
        "require_non_blind_road": True,
        "summary_one_liner": "식품위생법·건축법 제1·2종 근생 — 계획관리·자연녹지·주거·상업·취락지구 근린상가/대지 최우선, 그린벨트·농림·절대농지·보전산지·맹지 배제",
    },
    "전원주택·농막·체류형쉼터": {
        "key": "전원주택·농막·체류형쉼터",
        "business_name": "전원주택·농막·농촌체류형쉼터 (귀농·귀촌·세컨하우스)",
        "short_name": "전원주택·쉼터",
        "category": "주거·귀농귀촌",
        "source": "builtin",
        "triggers": [
            "전원주택", "농막", "체류형쉼터", "농촌체류형쉼터", "세컨하우스",
            "귀농", "귀촌", "집 짓고", "집 지을", "시골집 짓", "전원생활", "주말농장",
        ],
        "statutes": [
            _statute("건축법 (단독주택 신축)", "건축법", "단독주택 건축허가·신고 및 폭 4m 도로 2m 접도 의무"),
            _statute("농지법 (농막·농촌체류형쉼터)", "농지법", "농막(20㎡ 이하) · 2025 농촌체류형쉼터(연면적 33㎡ 이하, 가설건축물 축조신고·소방도로 접도)"),
            _statute("산지관리법", "산지관리법", "준보전산지 단독주택 산지전용허가·대체산림자원조성비"),
            _statute("국토의 계획 및 이용에 관한 법률", "국토의 계획 및 이용에 관한 법률", "관리·자연녹지·자연취락지구 건폐율(20~60%) 규정"),
        ],
        "gate1_building": {
            "title": "관문 1 · 건축물 용도",
            "allowed": "단독주택(전원주택) / 가설건축물(농막 20㎡ 이하, 농촌체류형쉼터 33㎡ 이하)",
            "forbidden": "위반건축물, 불법 증축 농막(데크·정화조 무단 설치)",
            "preferred_building_keywords": ["단독주택", "다가구", "전원주택", "농가주택"],
            "cond_building_keywords": ["근린주택", "창고"],
            "forbidden_building_keywords": ["공장", "축사", "위반건축물"],
        },
        "gate2_jimok": {
            "title": "관문 2 · 지목 (토지 성격)",
            "optimal": "대(대지), 잡종지",
            "conditional": "전·답·과수원(전원주택 시 농지전용 / 농막·체류형쉼터 시 농지 유지 가능), 임야(준보전산지 산지전용)",
            "forbidden": "공익용산지, 하천·구거·도로·묘지",
            "optimal_jimoks": ["대", "대지", "잡종지"],
            "conditional_jimoks": ["전", "답", "과수원", "임야"],
            "forbidden_jimoks": ["하천", "구거", "유지", "제방", "도로", "철도용지", "묘지"],
        },
        "gate3_prpos": {
            "title": "관문 3 · 용도지역 (국토계획법)",
            "optimal": "계획관리지역(건폐율 40%), 자연취락지구(건폐율 60%), 생산관리지역, 보전관리지역, 자연녹지지역(20%)",
            "conditional": "농림지역(농업인주택 자격 충족 시에만 가능), 일반주거지역",
            "forbidden": "개발제한구역, 자연환경보전지역, 공익용산지",
            "optimal_zones": [
                "계획관리지역", "자연취락지구", "생산관리지역",
                "보전관리지역", "자연녹지지역",
            ],
            "conditional_zones": ["농림지역", "제1종일반주거지역", "제2종일반주거지역", "제1종전용주거지역"],
        },
        "gate4_traps": {
            "title": "관문 4 · 금지 구역 · 실무 함정",
            "items": [
                "개발제한구역(그린벨트) · 자연환경보전지역 · 공익용산지",
                "맹지 · 사유지 현황도로(도로 소유자 토지사용승낙서 없이는 건축허가 불가)",
                "농지취득자격증명(농취증) 발급 불가 시 입찰보증금 몰수 위험(불법 형질변경 농지 주의)",
                "농촌체류형쉼터는 방재지구·붕괴위험지역·자연재해위험개선지구 불가 + 소방차 진입도로 필수",
            ],
        },
        "check_depts": ["건축과(단독주택 허가·가설건축물 신고)", "농지과(농취증·농지전용)", "산림과(산지전용)"],
        "ordinance_keywords": ["도시계획 조례", "건축 조례", "개발행위허가 운영지침"],
        "facility_notes": "농지(전·답) 낙찰 시 매각결정기일 전 농취증 제출 필수 / 2025년 신설 농촌체류형쉼터는 33㎡ 이하(데크·정화조·주차장 별도)로 최장 12년 사용 가능",
        "preferred_types": ["대지", "토지", "농지", "임야", "단독주택", "단독/다가구"],
        "optimal_types": ["대지", "단독주택", "단독/다가구", "토지"],
        "conditional_types": ["농지", "임야"],
        "forbidden_types": ["아파트", "오피스텔", "공장/창고", "숙박시설"],
        "preferred_zones": [
            "계획관리지역", "생산관리지역", "보전관리지역",
            "자연녹지지역", "자연취락지구",
        ],
        "forbidden_zones": ["개발제한구역", "자연환경보전지역", "공익용산지"],
        "warn_zones": ["농업진흥구역", "임업용산지", "상수원보호구역", "수변구역", "군사시설보호구역"],
        "warn_zone_messages": {
            "농업진흥구역": "⚠️ 농업진흥구역(절대농지) — 일반 전원주택 신축 불가(농업인주택·농막/쉼터만 제한적 검토)",
            "임업용산지": "⚠️ 임업용산지 — 일반인 주택 불가(임업인 주택 자격 필요)",
            "상수원보호구역": "⚠️ 상수원보호구역 — 원주민 외 신축 엄격 제한",
            "수변구역": "⚠️ 수변구역 — 오수처리 기준 및 주택 신축 제한 확인 필수",
            "군사시설보호구역": "⚠️ 군사시설보호구역 — 군부대 건축 협의 필요",
        },
        "db_exclude_zones": [],
        "exclude_rights": ["위반건축물"],
        "require_non_blind_road": True,
        "summary_one_liner": "건축법·농지법·산지관리법 — 계획·생산·보전관리·자연녹지·취락지구 대지/단독/비진흥농지 우선, 그린벨트·자연환경보전·공익용산지·맹지 배제",
    },
    "공장·창고·물류센터": {
        "key": "공장·창고·물류센터",
        "business_name": "공장·창고·물류센터 (제조업 허가·설립)",
        "short_name": "공장·창고",
        "category": "산업·물류",
        "source": "builtin",
        "triggers": [
            "공장 짓", "공장 지을", "공장 신축", "공장 설립", "공장 창업", "제조업 허가",
            "창고 짓", "창고 지을", "창고 신축", "창고 허가", "물류센터", "물류창고", "제조장",
        ],
        "statutes": [
            _statute("산업집적활성화 및 공장설립에 관한 법률", "산업집적활성화 및 공장설립에 관한 법률", "건축면적 500㎡ 이상 공장설립 승인, 미만 제조업소(2종 근생)"),
            _statute("건축법 (공장·창고시설)", "건축법", "공장·창고시설 용도 및 대형화물차 진입 도로폭(6~8m 이상 권장) 확보"),
            _statute("국토의 계획 및 이용에 관한 법률", "국토의 계획 및 이용에 관한 법률", "공업지역·계획관리지역 공장/창고 허용 및 업종 제한"),
            _statute("물환경보전법 · 수도권정비계획법", "물환경보전법", "배출시설설치제한지역·자연보전권역 공장 신·증설 제한"),
        ],
        "gate1_building": {
            "title": "관문 1 · 건축물 용도",
            "allowed": "공장(500㎡ 이상), 제2종 근린생활시설 제조업소(500㎡ 미만), 창고시설",
            "forbidden": "주거용 건물, 숙박시설, 위반건축물",
            "preferred_building_keywords": ["공장", "창고", "물류", "지식산업센터", "제조업소"],
            "cond_building_keywords": ["근린생활시설"],
            "forbidden_building_keywords": ["아파트", "다세대", "연립", "오피스텔", "숙박", "위반건축물"],
        },
        "gate2_jimok": {
            "title": "관문 2 · 지목 (토지 성격)",
            "optimal": "공장용지, 창고용지, 대(대지), 잡종지",
            "conditional": "전·답(비진흥 농지 전용), 임야(준보전산지 전용)",
            "forbidden": "농업진흥구역(절대농지), 보전산지(임업용·공익용산지)",
            "optimal_jimoks": ["공장용지", "창고용지", "대", "대지", "잡종지"],
            "conditional_jimoks": ["전", "답", "과수원", "임야"],
            "forbidden_jimoks": ["하천", "구거", "유지", "제방", "도로", "철도용지", "묘지"],
        },
        "gate3_prpos": {
            "title": "관문 3 · 용도지역 (국토계획법)",
            "optimal": "일반공업지역, 준공업지역, 전용공업지역, 계획관리지역, 자연녹지지역(창고·일부 제조)",
            "conditional": "생산관리지역(농산물 창고·소규모 제한적 허용)",
            "forbidden": "개발제한구역, 상수원보호구역, 배출시설설치제한지역, 공장설립제한지역, 주거지역, 농업진흥구역, 보전산지",
            "optimal_zones": [
                "일반공업지역", "준공업지역", "전용공업지역",
                "계획관리지역", "자연녹지지역",
            ],
            "conditional_zones": ["생산관리지역", "유통상업지역"],
        },
        "gate4_traps": {
            "title": "관문 4 · 금지 구역 · 실무 함정",
            "items": [
                "배출시설설치제한지역 · 공장설립제한지역 · 상수원보호구역 · 개발제한구역",
                "주거지역(공장 불가) · 농업진흥구역 · 보전산지",
                "수도권 자연보전권역·과밀억제권역 공장총량제 및 면적 상한(자연보전권역 1,000㎡ 제한 등)",
                "대형 트럭(5톤·윙바디) 진출입 도로폭·회차공간 및 전력 인입(삼상 동력) 확인",
            ],
        },
        "check_depts": ["기업지원과(공장설립 승인)", "건축과(공장·창고 건축허가)", "환경과(대기·폐수 배출시설 확인)"],
        "ordinance_keywords": ["도시계획 조례", "공장설립 제한지역", "성장관리계획"],
        "facility_notes": "계획관리지역 내 공장은 특정대기·수질유해물질 배출업종 불가 및 성장관리계획 수립 여부 필수 확인",
        "preferred_types": ["공장/창고", "대지", "토지"],
        "optimal_types": ["공장/창고", "대지", "토지"],
        "conditional_types": ["농지", "임야"],
        "forbidden_types": ["아파트", "다세대/빌라", "오피스텔", "도시형생활주택", "숙박시설"],
        "preferred_zones": [
            "계획관리지역", "일반공업지역", "준공업지역",
            "전용공업지역", "자연녹지지역",
        ],
        "forbidden_zones": [
            "개발제한구역", "상수원보호구역", "배출시설설치제한지역",
            "공장설립제한지역", "주거지역", "농업진흥구역", "보전산지",
            "자연환경보전지역",
        ],
        "warn_zones": ["자연보전권역", "과밀억제권역", "공장설립승인지역", "수질보전특별대책지역", "수변구역"],
        "warn_zone_messages": {
            "자연보전권역": "⚠️ 수도권 자연보전권역 — 공장 신·증설 면적 엄격 제한(수도권정비계획법 확인)",
            "과밀억제권역": "⚠️ 과밀억제권역 — 수도권 공장총량제 및 도시형공장 여부 확인 필요",
            "공장설립승인지역": "⚠️ 공장설립승인지역 — 폐수 배출 불가·수도법 승인 조건 확인 필수",
            "수질보전특별대책지역": "⚠️ 수질보전특별대책지역 — 오폐수 배출업종 입지 제한 확인 필수",
            "수변구역": "⚠️ 수변구역 — 공장 신축 엄격 제한(환경과 확인)",
        },
        "db_exclude_zones": [],
        "exclude_rights": ["위반건축물"],
        "require_non_blind_road": True,
        "summary_one_liner": "산업집적법·건축법 — 공업지역·계획관리·자연녹지 공장/창고/대지 최우선, 배출시설제한·공장제한·그린벨트·상수원·주거·절대농지·보전산지 배제",
    },
    "요양원·노유자시설": {
        "key": "요양원·노유자시설",
        "business_name": "요양원·노유자시설 (주간보호센터·실버타운·어린이집)",
        "short_name": "요양원·노유자",
        "category": "복지·의료",
        "source": "builtin",
        "triggers": [
            "요양원", "주간보호센터", "데이케어센터", "실버타운",
            "어린이집", "노유자시설", "노인요양", "재가복지", "유치원",
        ],
        "statutes": [
            _statute("노인복지법 (장기요양기관)", "노인복지법", "노인의료복지시설(요양원)·재가노인복지시설(주간보호) 인력·시설기준 및 장기요양기관 지정"),
            _statute("영유아보육법 (어린이집)", "영유아보육법", "어린이집 인가 기준 및 비상재해대비시설"),
            _statute("건축법 시행령 별표1 (노유자시설)", "건축법", "노유자시설 용도변경, 스프링클러·피난구·엘리베이터·장애인편의시설 기준"),
            _statute("국토의 계획 및 이용에 관한 법률", "국토의 계획 및 이용에 관한 법률", "주거·준주거·상업·자연녹지·계획관리지역 노유자시설 입지 허용"),
        ],
        "gate1_building": {
            "title": "관문 1 · 건축물 용도",
            "allowed": "노유자시설 (건축물대장 용도변경 필수 — 10인 이상 요양원 토지·건물 소유권 또는 임대요건 확인)",
            "forbidden": "위반건축물, 지하층·피난불가 층, 공장·위험물 인접",
            "preferred_building_keywords": ["노유자시설", "요양원", "어린이집", "근린생활시설", "의료시설", "단독주택"],
            "cond_building_keywords": ["다가구", "근린상가", "업무시설"],
            "forbidden_building_keywords": ["공장", "창고", "축사", "위험물", "위반건축물"],
        },
        "gate2_jimok": {
            "title": "관문 2 · 지목 (토지 성격)",
            "optimal": "대(대지), 잡종지",
            "conditional": "전·답·과수원(비진흥 농지 전용), 임야(준보전산지 전용)",
            "forbidden": "농업진흥구역(절대농지), 보전산지(임업용·공익용산지)",
            "optimal_jimoks": ["대", "대지", "잡종지"],
            "conditional_jimoks": ["전", "답", "과수원", "임야"],
            "forbidden_jimoks": ["하천", "구거", "유지", "제방", "도로", "철도용지", "묘지"],
        },
        "gate3_prpos": {
            "title": "관문 3 · 용도지역 (국토계획법)",
            "optimal": "계획관리지역, 자연녹지지역, 제1·2·3종 일반주거지역, 준주거지역, 상업지역",
            "conditional": "생산관리지역, 자연취락지구, 준공업지역(유해시설 이격 확인)",
            "forbidden": "개발제한구역, 전용공업지역, 농림지역, 보전산지, 자연환경보전지역",
            "optimal_zones": [
                "계획관리지역", "자연녹지지역",
                "제1종일반주거지역", "제2종일반주거지역", "제3종일반주거지역",
                "준주거지역", "중심상업지역", "일반상업지역", "근린상업지역",
            ],
            "conditional_zones": ["생산관리지역", "자연취락지구", "준공업지역"],
        },
        "gate4_traps": {
            "title": "관문 4 · 금지 구역 · 실무 함정",
            "items": [
                "개발제한구역 · 전용공업지역 · 농림지역 · 보전산지 · 자연환경보전지역",
                "소방시설법 강화 기준: 요양원·노유자시설 간이스프링클러·자동화재속보설비·피난경사로 필수",
                "30인 이상 요양원은 토지·건물 소유권 확보 원칙(임대 제한), 지자체 장기요양기관 지정심사 총량 확인",
                "위반건축물 · 맹지(구급차·소방차 진입 가능 도로 필수)",
            ],
        },
        "check_depts": ["노인장애인과·보육과(지정·인가)", "건축과(노유자시설 용도변경)", "관할 소방서(스프링클러·피난기준)"],
        "ordinance_keywords": ["도시계획 조례", "장기요양기관 지정 심사 기준", "건축 조례"],
        "facility_notes": "침실당 입소정원 4인 이하·1인당 6.6㎡ 이상·복도폭·엘리베이터(2층 이상) 요건 필수, 용도변경 전 기존 건물 정화조·주차장·구조안전 진단 필요",
        "preferred_types": ["근린상가", "단독주택", "단독/다가구", "대지", "토지"],
        "optimal_types": ["근린상가", "단독주택", "단독/다가구", "대지"],
        "conditional_types": ["토지", "농지", "임야"],
        "forbidden_types": ["공장/창고", "아파트", "도시형생활주택"],
        "preferred_zones": [
            "계획관리지역", "자연녹지지역",
            "제1종일반주거지역", "제2종일반주거지역", "제3종일반주거지역",
            "준주거지역", "중심상업지역", "일반상업지역", "근린상업지역",
        ],
        "forbidden_zones": [
            "개발제한구역", "전용공업지역", "농림지역", "보전산지",
            "자연환경보전지역",
        ],
        "warn_zones": ["일반공업지역", "지구단위계획구역", "상수원보호구역"],
        "warn_zone_messages": {
            "일반공업지역": "⚠️ 일반공업지역 — 유해·위험시설 인접 여부 및 조례상 노유자시설 제한 확인",
            "지구단위계획구역": "⚠️ 지구단위계획구역 — 허용용도(노유자시설 포함 여부) 확인 필수",
            "상수원보호구역": "⚠️ 상수원보호구역 — 증축·용도변경 제한 확인 필수",
        },
        "db_exclude_zones": [],
        "exclude_rights": ["위반건축물"],
        "require_non_blind_road": True,
        "summary_one_liner": "노인복지법·건축법 노유자시설 — 계획관리·자연녹지·주거·상업 근린상가/단독/대지 최우선, 그린벨트·전용공업·농림·보전산지·맹지 배제",
    },
    "태양광 발전사업": {
        "key": "태양광 발전사업",
        "business_name": "태양광 발전사업 (신재생에너지 발전소)",
        "short_name": "태양광 발전",
        "category": "에너지·발전",
        "source": "builtin",
        "triggers": [
            "태양광", "발전소", "신재생에너지", "태양광 발전",
            "태양광 부지", "태양광 설치", "영농형 태양광",
        ],
        "statutes": [
            _statute("전기사업법 (발전사업허가)", "전기사업법", "3MW 이하 시·도지사 / 초과 산업부 발전사업허가 및 한전 계통연계 용량 확인"),
            _statute("산지관리법 (임야 태양광)", "산지관리법", "평균경사도 15도 이하·산지일시사용허가(최대 20년) 및 복구비 예치"),
            _statute("국토의 계획 및 이용에 관한 법률", "국토의 계획 및 이용에 관한 법률", "개발행위허가 및 지자체별 태양광 도로·주거지 이격거리 조례"),
            _statute("농지법", "농지법", "염해간척지·영농형 태양광 외 농업진흥구역 일반 태양광 제한"),
        ],
        "gate1_building": {
            "title": "관문 1 · 건축물·시설 용도",
            "allowed": "발전시설(토지형 태양광) 또는 기존 공장·창고·축사 지붕형 태양광(이격거리 면제 장점)",
            "forbidden": "위반건축물(지붕형 설치 불가), 불법 형질변경지",
            "preferred_building_keywords": ["공장", "창고", "발전", "축사"],
            "cond_building_keywords": ["근린생활시설"],
            "forbidden_building_keywords": ["아파트", "다세대", "연립", "오피스텔", "위반건축물"],
        },
        "gate2_jimok": {
            "title": "관문 2 · 지목 (토지 성격)",
            "optimal": "잡종지, 공장용지, 창고용지, 대(대지), 전·답(비진흥 농지)",
            "conditional": "임야(준보전산지·경사도 15도 이하 필수 — REC 가중치 하락 반영)",
            "forbidden": "하천·구거·유지·제방·도로·묘지",
            "optimal_jimoks": ["잡종지", "공장용지", "창고용지", "대", "대지", "전", "답"],
            "conditional_jimoks": ["임야", "과수원", "목장용지"],
            "forbidden_jimoks": ["하천", "구거", "유지", "제방", "도로", "철도용지", "묘지"],
        },
        "gate3_prpos": {
            "title": "관문 3 · 용도지역 (국토계획법)",
            "optimal": "계획관리지역, 생산관리지역, 농림지역(비진흥), 공업지역(지붕형·부지형)",
            "conditional": "보전관리지역, 자연녹지지역(지자체 개발행위허가 조례 확인)",
            "forbidden": "개발제한구역, 상수원보호구역, 문화재보호구역, 자연환경보전지역",
            "optimal_zones": [
                "계획관리지역", "생산관리지역", "농림지역",
                "일반공업지역", "준공업지역", "전용공업지역",
            ],
            "conditional_zones": ["보전관리지역", "자연녹지지역"],
        },
        "gate4_traps": {
            "title": "관문 4 · 금지 구역 · 실무 함정",
            "items": [
                "지자체 태양광 이격거리 조례 (도로·주거밀집지역으로부터 100m~1,000m 이격거리 규정 필수 확인!)",
                "한국전력(KEPCO) 변전소·배전선로 계통연계 잔여용량(전주 거리·접속대기 여부)",
                "개발제한구역 · 상수원보호구역 · 문화재보호구역(역사문화환경보존지역) · 자연환경보전지역",
                "임야 경사도 15도 초과 시 산지일시사용허가 불가 (지붕형 공장/창고는 경사도·이격거리 유리)",
            ],
        },
        "check_depts": ["에너지과·경제과(발전사업허가)", "허가과(개발행위·이격거리 조례)", "한국전력공사(계통연계 용량 조회)"],
        "ordinance_keywords": ["태양광 이격거리 조례", "도시계획 조례", "개발행위허가 운영지침"],
        "facility_notes": "기존 합법 공장·창고 지붕형 태양광은 이격거리 조례 적용 제외·REC 가중치 우대(1.5)로 수익성 우수 — 단, 건물 구조안전 및 한전 선로용량 선확인 필수",
        "preferred_types": ["임야", "토지", "농지", "공장/창고"],
        "optimal_types": ["공장/창고", "토지", "임야", "농지"],
        "conditional_types": ["대지"],
        "forbidden_types": ["아파트", "다세대/빌라", "오피스텔", "도시형생활주택", "숙박시설"],
        "preferred_zones": [
            "계획관리지역", "생산관리지역", "농림지역",
            "일반공업지역", "준공업지역", "전용공업지역",
        ],
        "forbidden_zones": [
            "개발제한구역", "상수원보호구역", "문화재보호구역", "자연환경보전지역",
        ],
        "warn_zones": ["보전산지", "농업진흥구역", "자연취락지구", "군사시설보호구역", "경관지구"],
        "warn_zone_messages": {
            "보전산지": "⚠️ 보전산지(임업용·공익용) — 산지일시사용허가 엄격 제한(경사도 15도·산림청 기준 확인)",
            "농업진흥구역": "⚠️ 농업진흥구역(절대농지) — 일반 토지형 태양광 불가(염해지·영농형·건물지붕만 검토)",
            "자연취락지구": "⚠️ 자연취락지구 — 주거밀집 이격거리 조례 저촉 가능성 높음(허가과 확인)",
            "군사시설보호구역": "⚠️ 군사시설보호구역 — 빛반사·비행안전 군부대 협의 필요",
            "경관지구": "⚠️ 경관지구 — 경관심의·설치 제한 확인 필수",
        },
        "db_exclude_zones": [],
        "exclude_rights": ["위반건축물"],
        "require_non_blind_road": True,
        "summary_one_liner": "전기사업법·산지관리법·이격거리 조례 — 계획·생산관리·농림·공업지역 임야/토지/공장지붕 우선, 그린벨트·상수원·문화재·자연환경보전 배제",
    },
    "스마트팜·영농·과수원": {
        "key": "스마트팜·영농·과수원",
        "business_name": "스마트팜·영농·과수원 (시설원예·비닐하우스·귀농 농사)",
        "short_name": "스마트팜·영농",
        "category": "농업·스마트팜",
        "source": "builtin",
        "triggers": [
            "스마트팜", "비닐하우스", "영농", "귀농 농사", "과수원",
            "시설원예", "농사 지을", "농사짓", "작물 재배", "화훼단지", "온실", "수직농장",
        ],
        "statutes": [
            _statute("농지법 (농취증·농업경영계획서)", "농지법", "농지취득자격증명 발급, 비닐하우스·고정식온실(농지이용행위), 수직농장 타용도 일시사용"),
            _statute("스마트농업 육성 및 지원에 관한 법률", "스마트농업 육성 및 지원에 관한 법률", "스마트팜·수직농장 설치 기준 및 농식품부 지원사업"),
            _statute("국토의 계획 및 이용에 관한 법률", "국토의 계획 및 이용에 관한 법률", "농림·관리지역 동식물관련시설(온실·선별장) 건폐율·건축허가"),
        ],
        "gate1_building": {
            "title": "관문 1 · 건축물·시설 용도",
            "allowed": "고정식온실·유리온실·비닐하우스(농지이용행위 또는 동식물관련시설 건축신고·허가)",
            "forbidden": "주거·상업·공업용 전용 건물, 위반건축물",
            "preferred_building_keywords": ["온실", "비닐하우스", "동식물", "창고", "농업"],
            "cond_building_keywords": ["단독주택"],
            "forbidden_building_keywords": ["아파트", "다세대", "연립", "오피스텔", "숙박", "위반건축물"],
        },
        "gate2_jimok": {
            "title": "관문 2 · 지목 (토지 성격)",
            "optimal": "전, 답, 과수원",
            "conditional": "잡종지, 임야(개간허가·산지전용 필요)",
            "forbidden": "하천·구거·유지·제방·도로·묘지",
            "optimal_jimoks": ["전", "답", "과수원"],
            "conditional_jimoks": ["잡종지", "임야", "대", "대지"],
            "forbidden_jimoks": ["하천", "구거", "유지", "제방", "도로", "철도용지", "묘지"],
        },
        "gate3_prpos": {
            "title": "관문 3 · 용도지역 (국토계획법)",
            "optimal": "농림지역, 농업진흥구역, 계획관리지역, 생산관리지역",
            "conditional": "보전관리지역, 자연녹지지역, 생산녹지지역",
            "forbidden": "상업지역, 공업지역",
            "optimal_zones": ["농림지역", "농업진흥구역", "계획관리지역", "생산관리지역"],
            "conditional_zones": ["보전관리지역", "자연녹지지역", "생산녹지지역", "농업보호구역"],
        },
        "gate4_traps": {
            "title": "관문 4 · 금지 구역 · 실무 함정",
            "items": [
                "농지취득자격증명(농취증) 필수 — 매각결정기일(통상 7일) 내 미제출 시 입찰보증금 10% 몰수!",
                "지상 불법건축물·성토·무단형질변경 존재 시 농취증 발급 반려 위험(사전 읍·면사무소 확인 필수)",
                "스마트팜(유리온실·양액재배) 설치 시 농사용 전기(삼상)·농업용수(지하수·관정)·배수로 확보 필수",
                "상업지역·공업지역 부적합, 개발제한구역·상수원보호구역 내 고정식온실 규모 제한 확인",
            ],
        },
        "check_depts": ["읍·면·동 농지담당(농취증 사전확인)", "농업기술센터(스마트팜 지원)", "건축과(고정식온실 건축신고)"],
        "ordinance_keywords": ["농지법 시행령", "도시계획 조례", "농업용수·지하수 조례"],
        "facility_notes": "농업진흥구역(절대농지)도 농지 자체이므로 비닐하우스·스마트팜 온실은 적법 설치 가능(단, 콘크리트 기초 타설 여부·수직농장은 농지법 최신 특례 확인 필수)",
        "preferred_types": ["농지", "토지"],
        "optimal_types": ["농지", "토지"],
        "conditional_types": ["임야", "대지"],
        "forbidden_types": ["아파트", "다세대/빌라", "오피스텔", "도시형생활주택", "근린상가", "숙박시설"],
        "preferred_zones": ["농림지역", "계획관리지역", "생산관리지역", "농업진흥구역"],
        "forbidden_zones": ["상업지역", "공업지역"],
        "warn_zones": ["개발제한구역", "상수원보호구역", "수변구역", "군사시설보호구역"],
        "warn_zone_messages": {
            "개발제한구역": "⚠️ 개발제한구역 — 유리온실·스마트팜 허가 면적·요건 확인 필수",
            "상수원보호구역": "⚠️ 상수원보호구역 — 양액·비료 유출 방지 및 시설 제한 확인",
            "수변구역": "⚠️ 수변구역 — 농업용 시설 오수·배수 기준 확인 필요",
            "군사시설보호구역": "⚠️ 군사시설보호구역 — 온실 높이·시설 협의 여부 확인",
        },
        "db_exclude_zones": [],
        "exclude_rights": ["위반건축물"],
        "require_non_blind_road": True,
        "summary_one_liner": "농지법·스마트농업법 — 농림·계획·생산관리·농업진흥구역 농지(전·답·과수원) 최우선, 상업·공업·맹지·농취증 반려 위험 배제",
    },
}

# Build trigger index sorted longest-first for crisp, ambiguity-free matching
_BUILTIN_TRIGGER_INDEX: list[tuple[str, str]] = []
for _bp_key, _bp in PERMIT_BLUEPRINTS.items():
    for _trig in _bp["triggers"]:
        _BUILTIN_TRIGGER_INDEX.append((_trig, _bp_key))
# Prefer longest trigger, and on ties preserve blueprint declaration order (e.g. 동물위탁관리업 before 카페/펜션)
_BP_ORDER = {k: idx for idx, k in enumerate(PERMIT_BLUEPRINTS.keys())}
_BUILTIN_TRIGGER_INDEX.sort(key=lambda pair: (-len(pair[0]), _BP_ORDER.get(pair[1], 99)))

# Words that strongly signal reverse-permit / development / startup / site-finding intent
PERMIT_ACTION_INTENT_RE = re.compile(
    r"만들고|만들기|만들\s*수|창업|허가|인허가|영업\s*등록|등록\s*가능|신축|짓고|지을|짓기|"
    r"운영\s*가능|운영할|개업|차리고|차릴|열고\s*싶|설립|용도변경|개발\s*가능|"
    r"할\s*수\s*있는|키울|사육\s*가능|가능한\s*(?:땅|토지|임야|대지|농지|상가|건물|매물|부지|곳)"
)

# Novel business / facility keywords NOT covered by the 10 built-ins (triggers dynamic Gemini 4-Gate!)
_NOVEL_BUSINESS_NOUNS_RE = re.compile(
    r"세차장|셀프\s*세차|손세차|스크린\s*골프|골프\s*연습장|실내\s*골프|"
    r"수목장|납골당|봉안당|장례식장|화장장|"
    r"사찰|교회|성당|종교시설|기도원|"
    r"고물상|폐차장|자원순환|재활용\s*센터|폐기물|"
    r"주차장|노외\s*주차장|차고지|화물\s*차고지|"
    r"병원|의원|치과|한의원|약국|동물병원|애견미용|"
    r"학원|독서실|스터디\s*카페|키즈\s*카페|실내\s*놀이터|"
    r"PC방|피시방|코인\s*노래방|노래방|당구장|볼링장|헬스장|필라테스|요가원|체육관|실내\s*체육|테니스장|풋살장|승마장|"
    r"주유소|충전소|전기차\s*충전|정비\s*공장|카센터|공업사|"
    r"목욕탕|사우나|찜질방|"
    r"빨래방|셀프\s*빨래방|세탁소|미용실|"
    r"공유\s*창고|셀프\s*스토리지|스튜디오|촬영장|웨딩홀|예식장|"
    r"미술관|박물관|전시장|연수원|수련원|식물원|수목원|양어장|양식장|낚시터|"
    r"레미콘|아스콘|채석장|도축장|도정\s*공장|식품\s*공장|양조장|와이너리|브루어리|공방|목공방"
)

# Phrases containing "가능한" / "만들" that are pure auction rights/living queries, NOT business permits
_NON_PERMIT_ACTION_GUARD_RE = re.compile(
    r"(?:해결|공략|배척|협상|검토|입주|거주|대출|낙찰|투자|차량|진입|통행|접근|살\s*수|수익)\s*가능"
)


# ---------------------------------------------------------------------------
# C. Dynamic Gemini AI 4-Gate Blueprint Generator (5s timeout, 30-min cache)
# ---------------------------------------------------------------------------

_BLUEPRINT_CACHE_TTL_SEC: float = 1800.0  # 30 minutes
_BLUEPRINT_CACHE_MAX: int = 256
_BLUEPRINT_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_BLUEPRINT_CACHE_LOCK = threading.Lock()

_GEMINI_TIMEOUT_SEC: float = 5.0
_GEMINI_MODELS: tuple[str, ...] = (
    "gemini-3.1-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-3-flash-preview",
)
_GEMINI_COOLDOWN_UNTIL: dict[str, float] = {}
_GEMINI_CURSOR: int = 0
_GEMINI_LOCK = threading.Lock()

_ALLOWED_DB_PROPERTY_TYPES: tuple[str, ...] = (
    "대지", "토지", "근린상가", "공장/창고", "단독주택",
    "단독/다가구", "숙박시설", "임야", "농지", "오피스텔",
    "다세대/빌라", "아파트", "도시형생활주택",
)
_ALLOWED_DB_TYPE_SET: set[str] = set(_ALLOWED_DB_PROPERTY_TYPES)


def _get_gemini_keys() -> list[str]:
    keys: list[str] = []
    seen: set[str] = set()

    def _push(raw_s: str) -> None:
        for k in (raw_s or "").split(","):
            ck = k.strip()
            if ck and ck not in seen:
                seen.add(ck)
                keys.append(ck)

    try:
        from backend.ai_analyst import _get_keys as _analyst_get_keys

        for k in _analyst_get_keys("GEMINI_API_KEYS", "GEMINI_API_KEY"):
            if k and k not in seen:
                seen.add(k)
                keys.append(k)
    except Exception:
        pass

    _push(os.getenv("GEMINI_API_KEYS", ""))
    _push(os.getenv("GEMINI_API_KEY", ""))

    try:
        from backend.database import get_setting

        saved = (get_setting("gemini_api_key", "") or "").strip()
        if saved and saved not in seen:
            seen.add(saved)
            keys.append(saved)
    except Exception:
        pass

    return keys


def _rotate_gemini_keys(keys: list[str]) -> list[str]:
    global _GEMINI_CURSOR
    if len(keys) <= 1:
        return list(keys)
    with _GEMINI_LOCK:
        start = _GEMINI_CURSOR % len(keys)
        _GEMINI_CURSOR += 1
    return keys[start:] + keys[:start]


def _parse_json_obj(txt: str) -> dict[str, Any] | None:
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


def _bp_cache_get(key: str) -> dict[str, Any] | None:
    now = time.monotonic()
    with _BLUEPRINT_CACHE_LOCK:
        entry = _BLUEPRINT_CACHE.get(key)
        if not entry:
            return None
        ts, val = entry
        if (now - ts) >= _BLUEPRINT_CACHE_TTL_SEC:
            _BLUEPRINT_CACHE.pop(key, None)
            return None
        out = copy.deepcopy(val)
        out["cache_hit"] = True
        return out


def _bp_cache_put(key: str, val: dict[str, Any]) -> None:
    now = time.monotonic()
    with _BLUEPRINT_CACHE_LOCK:
        if len(_BLUEPRINT_CACHE) >= _BLUEPRINT_CACHE_MAX:
            expired = [k for k, (t, _) in _BLUEPRINT_CACHE.items() if (now - t) >= _BLUEPRINT_CACHE_TTL_SEC]
            for k in expired:
                _BLUEPRINT_CACHE.pop(k, None)
            if len(_BLUEPRINT_CACHE) >= _BLUEPRINT_CACHE_MAX:
                oldest = min(_BLUEPRINT_CACHE.items(), key=lambda kv: kv[1][0])[0]
                _BLUEPRINT_CACHE.pop(oldest, None)
        _BLUEPRINT_CACHE[key] = (now, copy.deepcopy(val))


def clear_permit_cache() -> None:
    """Clear the 30-minute dynamic Gemini permit blueprint cache."""
    with _BLUEPRINT_CACHE_LOCK:
        _BLUEPRINT_CACHE.clear()


def _extract_novel_subject(raw_query: str) -> str:
    """Extract concise business subject for cache key & fallback title (e.g. '세차장')."""
    m = _NOVEL_BUSINESS_NOUNS_RE.search(raw_query)
    if m:
        return re.sub(r"\s+", "", m.group(0))
    # Strip prices, regions, common land words & action verbs
    cleaned = re.sub(
        r"\d+(?:\.\d+)?\s*(?:억|천|백|만)\s*원?\s*(?:이하|이상|미만|초과)?|"
        r"서울|경기|인천|부산|대구|대전|광주|울산|세종|강원|충북|충남|전북|전남|경북|경남|제주|"
        r"계획관리\w*|생산관리\w*|보전관리\w*|자연녹지\w*|농림지역|주거지역|상업지역|공업지역|"
        r"창업|허가|인허가|신축|등록|설립|운영|개발|가능한|가능|만들고\s*싶\w*|만들고|만들기|짓고\s*싶\w*|짓고|지을|"
        r"땅|토지|임야|대지|농지|상가|건물|매물|부지|찾아줘|추천|보여줘",
        " ",
        raw_query,
    )
    toks = [t.strip() for t in cleaned.split() if len(t.strip()) >= 2]
    return toks[0] if toks else raw_query.strip()[:20]


def is_novel_permit_query(raw_query: str) -> bool:
    """Return True if raw_query asks about a novel business/facility permit not in built-ins."""
    raw = (raw_query or "").strip()
    if not raw:
        return False
    # If already matches a built-in blueprint, it's NOT novel
    if _match_builtin_blueprint(raw) is not None:
        return False
    # Explicit novel business/facility noun combined with permit/site/land context OR standalone buildable facility
    has_novel_noun = bool(_NOVEL_BUSINESS_NOUNS_RE.search(raw))
    has_action = bool(PERMIT_ACTION_INTENT_RE.search(raw)) and not bool(_NON_PERMIT_ACTION_GUARD_RE.search(raw))
    has_land_word = bool(re.search(r"땅|토지|임야|대지|농지|부지|상가|건물|용도지역|계획관리|자연녹지", raw))
    if has_novel_noun and (has_action or has_land_word):
        return True
    if has_action and re.search(r"창업|인허가|허가|영업\s*등록|만들고\s*싶|개업|설립|용도변경", raw):
        return True
    return False


def _match_builtin_blueprint(raw_query: str) -> tuple[str, str] | None:
    """Match one of the 10 built-in blueprints; returns (blueprint_key, matched_trigger) or None."""
    raw = (raw_query or "").strip()
    if not raw:
        return None
    for trigger, bp_key in _BUILTIN_TRIGGER_INDEX:
        if trigger in raw:
            # Guard: '카페'/'펜션'/'모텔'/'요양원'/'어린이집' alone without permit/land context still gives
            # helpful blueprint info, EXCEPT guard '분뇨법' when user explicitly asks about a non-livestock facility
            if trigger in ("분뇨법", "가축분뇨법") and _NOVEL_BUSINESS_NOUNS_RE.search(raw):
                return None
            return bp_key, trigger
    return None


def _normalize_blueprint(raw_bp: dict[str, Any], subject: str, source: str, ai_provider: str = "") -> dict[str, Any]:
    """Validate and normalize a Gemini-generated (or fallback) 4-Gate Permit Blueprint."""
    biz = str(raw_bp.get("business_name") or subject or "인허가 업종").strip()
    short_name = str(raw_bp.get("short_name") or re.split(r"[\(\[]", biz)[0].strip() or subject).strip()[:24]

    # Statutes with guaranteed official law.go.kr URLs
    statutes_out: list[dict[str, str]] = []
    for st in raw_bp.get("statutes") or []:
        if isinstance(st, str) and st.strip():
            off = st.strip()
            statutes_out.append(_statute(off, off, "관계 법령 및 인허가 요건 확인"))
        elif isinstance(st, dict):
            nm = str(st.get("name") or st.get("official_name") or "").strip()
            off = str(st.get("official_name") or nm).strip()
            note = str(st.get("note") or "").strip()
            if off:
                statutes_out.append(_statute(nm or off, off, note))
    if not statutes_out:
        statutes_out = [
            _statute("국토의 계획 및 이용에 관한 법률", "국토의 계획 및 이용에 관한 법률", "용도지역별 허용 용도 확인"),
            _statute("건축법", "건축법", "건축물 용도분류 및 접도 의무 확인"),
        ]

    # Gate 1..4 normalization
    g1_in = raw_bp.get("gate1_building") if isinstance(raw_bp.get("gate1_building"), dict) else {}
    g2_in = raw_bp.get("gate2_jimok") if isinstance(raw_bp.get("gate2_jimok"), dict) else {}
    g3_in = raw_bp.get("gate3_prpos") if isinstance(raw_bp.get("gate3_prpos"), dict) else {}
    g4_in = raw_bp.get("gate4_traps")
    g4_items: list[str] = []
    if isinstance(g4_in, dict):
        g4_items = [str(x).strip() for x in (g4_in.get("items") or []) if str(x).strip()]
    elif isinstance(g4_in, list):
        g4_items = [str(x).strip() for x in g4_in if str(x).strip()]
    elif isinstance(g4_in, str) and g4_in.strip():
        g4_items = [g4_in.strip()]
    if not g4_items:
        g4_items = [
            "개발제한구역(그린벨트) · 상수원보호구역 · 수변구역",
            "맹지 불가 (폭 4m 도로 2m 접도 필수)",
            "위반건축물 · 지구단위계획 불허용도",
        ]

    # Valid DB property types
    pref_types = [
        str(t).strip()
        for t in (raw_bp.get("preferred_types") or [])
        if str(t).strip() in _ALLOWED_DB_TYPE_SET
    ]
    if not pref_types:
        pref_types = ["대지", "토지", "근린상가", "공장/창고"]

    opt_types = [
        str(t).strip()
        for t in (raw_bp.get("optimal_types") or pref_types[:3])
        if str(t).strip() in _ALLOWED_DB_TYPE_SET
    ] or pref_types[:2]

    cond_types = [
        str(t).strip()
        for t in (raw_bp.get("conditional_types") or ["임야", "농지"])
        if str(t).strip() in _ALLOWED_DB_TYPE_SET and str(t).strip() not in opt_types
    ]

    forb_types = [
        str(t).strip()
        for t in (raw_bp.get("forbidden_types") or ["아파트", "다세대/빌라", "도시형생활주택"])
        if str(t).strip() in _ALLOWED_DB_TYPE_SET and str(t).strip() not in pref_types
    ]

    pref_zones = [str(z).strip() for z in (raw_bp.get("preferred_zones") or []) if str(z).strip()]
    if not pref_zones:
        pref_zones = [
            "계획관리지역", "자연녹지지역", "준주거지역",
            "일반상업지역", "근린상업지역", "일반공업지역", "준공업지역",
        ]
    forb_zones = [str(z).strip() for z in (raw_bp.get("forbidden_zones") or []) if str(z).strip()]
    if not forb_zones:
        forb_zones = [
            "개발제한구역", "상수원보호구역", "농림지역",
            "자연환경보전지역", "보전녹지지역", "농업진흥구역", "보전산지",
        ]
    warn_zones = [str(z).strip() for z in (raw_bp.get("warn_zones") or []) if str(z).strip()]
    warn_msgs_in = raw_bp.get("warn_zone_messages") if isinstance(raw_bp.get("warn_zone_messages"), dict) else {}
    warn_msgs = {str(k).strip(): str(v).strip() for k, v in warn_msgs_in.items() if str(k).strip() and str(v).strip()}

    exc_rights = [str(r).strip() for r in (raw_bp.get("exclude_rights") or ["위반건축물"]) if str(r).strip()]
    if "위반건축물" not in exc_rights:
        exc_rights.append("위반건축물")

    opt_zones = [str(z).strip() for z in (g3_in.get("optimal_zones") or pref_zones) if str(z).strip()]
    cond_zones = [str(z).strip() for z in (g3_in.get("conditional_zones") or []) if str(z).strip()]

    check_depts = [str(d).strip() for d in (raw_bp.get("check_depts") or []) if str(d).strip()] or [
        "건축과(용도·접도)",
        "환경과(오수·배출시설)",
        "관할 인허가 담당부서",
    ]
    ord_kws = [str(k).strip() for k in (raw_bp.get("ordinance_keywords") or []) if str(k).strip()] or [
        "도시계획 조례",
        "건축 조례",
    ]

    return {
        "key": short_name,
        "business_name": biz,
        "short_name": short_name,
        "category": str(raw_bp.get("category") or "AI 맞춤 인허가").strip(),
        "source": source,
        "ai_provider": ai_provider,
        "cache_hit": False,
        "triggers": [subject] if subject else [],
        "statutes": statutes_out,
        "gate1_building": {
            "title": "관문 1 · 건축물 용도",
            "allowed": str(g1_in.get("allowed") or (raw_bp.get("gate1_building") if isinstance(raw_bp.get("gate1_building"), str) else "관할 건축법 시행령 별표1 해당 시설 용도")).strip(),
            "forbidden": str(g1_in.get("forbidden") or "주거용 공동주택(아파트·다세대), 가설건축물, 위반건축물").strip(),
            "preferred_building_keywords": [str(x).strip() for x in (g1_in.get("preferred_building_keywords") or []) if str(x).strip()],
            "cond_building_keywords": [str(x).strip() for x in (g1_in.get("cond_building_keywords") or []) if str(x).strip()],
            "forbidden_building_keywords": [str(x).strip() for x in (g1_in.get("forbidden_building_keywords") or ["아파트", "다세대", "연립", "위반건축물"]) if str(x).strip()],
        },
        "gate2_jimok": {
            "title": "관문 2 · 지목 (토지 성격)",
            "optimal": str(g2_in.get("optimal") or (raw_bp.get("gate2_jimok") if isinstance(raw_bp.get("gate2_jimok"), str) else "대(대지), 잡종지")).strip(),
            "conditional": str(g2_in.get("conditional") or "전·답·과수원(비진흥 농지 전용), 임야(준보전산지 전용)").strip(),
            "forbidden": str(g2_in.get("forbidden") or "농업진흥구역(절대농지), 보전산지(임업용·공익용산지)").strip(),
            "optimal_jimoks": [str(x).strip() for x in (g2_in.get("optimal_jimoks") or ["대", "대지", "잡종지"]) if str(x).strip()],
            "conditional_jimoks": [str(x).strip() for x in (g2_in.get("conditional_jimoks") or ["전", "답", "과수원", "임야", "공장용지", "창고용지"]) if str(x).strip()],
            "forbidden_jimoks": [str(x).strip() for x in (g2_in.get("forbidden_jimoks") or ["하천", "구거", "유지", "제방", "도로", "철도용지", "묘지"]) if str(x).strip()],
        },
        "gate3_prpos": {
            "title": "관문 3 · 용도지역 (국토계획법)",
            "optimal": str(g3_in.get("optimal") or (raw_bp.get("gate3_prpos") if isinstance(raw_bp.get("gate3_prpos"), str) else ", ".join(opt_zones[:6]))).strip(),
            "conditional": str(g3_in.get("conditional") or ", ".join(cond_zones[:4]) or "지자체 도시계획조례 확인 구역").strip(),
            "forbidden": str(g3_in.get("forbidden") or ", ".join(forb_zones[:6])).strip(),
            "optimal_zones": opt_zones,
            "conditional_zones": cond_zones,
        },
        "gate4_traps": {
            "title": "관문 4 · 금지 구역 · 실무 함정",
            "items": g4_items,
        },
        "check_depts": check_depts,
        "ordinance_keywords": ord_kws,
        "facility_notes": str(raw_bp.get("facility_notes") or "입찰 전 관할 시·군·구청 인허가 부서 및 토지이음·도시계획조례 최종 확인 필수").strip(),
        "preferred_types": pref_types,
        "optimal_types": opt_types,
        "conditional_types": cond_types,
        "forbidden_types": forb_types,
        "preferred_zones": pref_zones,
        "forbidden_zones": forb_zones,
        "warn_zones": warn_zones,
        "warn_zone_messages": warn_msgs,
        "db_exclude_zones": [str(z).strip() for z in (raw_bp.get("db_exclude_zones") or []) if str(z).strip()],
        "exclude_rights": exc_rights,
        "require_non_blind_road": bool(raw_bp.get("require_non_blind_road", True)),
        "summary_one_liner": str(
            raw_bp.get("summary_one_liner")
            or f"{biz} — {', '.join(opt_zones[:4])} 우선, {', '.join(forb_zones[:4])}·맹지·위반건축물 배제"
        ).strip(),
    }


def _build_gemini_permit_prompt(raw_query: str, subject: str) -> str:
    return (
        "당신은 2025~2026년 대한민국 부동산 인허가 전문 건축사·행정사·법률전문가입니다.\n"
        "아래 사용자가 창업·신축·인허가하려는 업종/목적에 대해 대한민국 현행법(국토계획법, 건축법 시행령 별표1, "
        "농지법, 산지관리법, 물환경보전법, 개별업법) 기준의 정확한 **4관문 인허가 블루프린트 JSON** 1개만 출력하세요.\n\n"
        f"[사용자 질의] {raw_query}\n"
        f"[추출 업종/목적] {subject}\n"
        f"[허용 DB property_types] {json.dumps(list(_ALLOWED_DB_PROPERTY_TYPES), ensure_ascii=False)}\n\n"
        "[필수 준수 규칙]\n"
        "1. 마크다운이나 설명 없이 순수 JSON 객체 1개만 출력하세요.\n"
        "2. `preferred_types`, `optimal_types`, `conditional_types`, `forbidden_types`는 반드시 위 허용 DB property_types 중에서만 고르세요.\n"
        "3. `preferred_zones`, `forbidden_zones`, `warn_zones`는 반드시 한국 공식 용도지역·규제구역 명칭을 사용하세요.\n"
        "   예: 계획관리지역, 생산관리지역, 보전관리지역, 자연녹지지역, 보전녹지지역, 생산녹지지역, 농림지역, 자연환경보전지역, "
        "제1종일반주거지역, 제2종일반주거지역, 제3종일반주거지역, 준주거지역, 중심상업지역, 일반상업지역, 근린상업지역, "
        "일반공업지역, 준공업지역, 전용공업지역, 개발제한구역, 상수원보호구역, 수변구역, 수질보전특별대책지역, "
        "배출시설설치제한지역, 가축사육제한구역, 농업진흥구역, 보전산지, 지구단위계획구역, 군사시설보호구역, 문화재보호구역.\n"
        "4. `statutes`에는 실제 존재하는 대한민국 현행 공식 법령명을 `official_name`에 정확히 적으세요.\n\n"
        "출력 JSON 스키마:\n"
        "{\n"
        '  "business_name": "업종 정식명칭 (예: 자동차 세차장 · 자동차관련시설)",\n'
        '  "short_name": "짧은 이름 (10자 이내)",\n'
        '  "category": "업종 카테고리",\n'
        '  "statutes": [{"name": "법령명(핵심)", "official_name": "공식 법령명", "note": "핵심 인허가 요건"}],\n'
        '  "gate1_building": {\n'
        '    "allowed": "허용 건축물 용도 (건축법 시행령 별표1 기준)",\n'
        '    "forbidden": "불가 건축물 용도",\n'
        '    "preferred_building_keywords": ["자동차관련시설", "근린생활시설"],\n'
        '    "cond_building_keywords": ["창고", "공장"],\n'
        '    "forbidden_building_keywords": ["아파트", "다세대", "연립", "위반건축물"]\n'
        '  },\n'
        '  "gate2_jimok": {\n'
        '    "optimal": "최적 지목",\n'
        '    "conditional": "조건부 지목(전용·지목변경 필요)",\n'
        '    "forbidden": "원칙 불가 지목/구역",\n'
        '    "optimal_jimoks": ["대", "대지", "잡종지"],\n'
        '    "conditional_jimoks": ["전", "답", "임야", "공장용지", "창고용지"],\n'
        '    "forbidden_jimoks": ["하천", "구거", "유지", "제방", "도로", "철도용지", "묘지"]\n'
        '  },\n'
        '  "gate3_prpos": {\n'
        '    "optimal": "최적 용도지역 설명",\n'
        '    "conditional": "조건부 용도지역(조례 확인)",\n'
        '    "forbidden": "원칙 불가 용도지역",\n'
        '    "optimal_zones": ["계획관리지역", "자연녹지지역", "준주거지역", "일반상업지역", "준공업지역"],\n'
        '    "conditional_zones": ["생산관리지역", "제2종일반주거지역"]\n'
        '  },\n'
        '  "gate4_traps": {"items": ["금지구역/실무함정1", "함정2", "함정3", "함정4"]},\n'
        '  "check_depts": ["환경과(폐수배출시설)", "건축과(용도·접도)", "관할 부서"],\n'
        '  "ordinance_keywords": ["도시계획 조례", "핵심 조례"],\n'
        '  "facility_notes": "시설·환경·주차·소음 등 핵심 실무 주의사항",\n'
        '  "preferred_types": ["대지", "토지", "근린상가", "공장/창고"],\n'
        '  "optimal_types": ["대지", "토지", "공장/창고"],\n'
        '  "conditional_types": ["근린상가", "농지", "임야"],\n'
        '  "forbidden_types": ["아파트", "다세대/빌라", "도시형생활주택"],\n'
        '  "preferred_zones": ["계획관리지역", "자연녹지지역", "준주거지역", "일반상업지역", "일반공업지역", "준공업지역"],\n'
        '  "forbidden_zones": ["개발제한구역", "상수원보호구역", "수변구역", "농림지역", "자연환경보전지역", "농업진흥구역", "보전산지"],\n'
        '  "warn_zones": ["수질보전특별대책지역", "배출시설설치제한지역", "지구단위계획구역"],\n'
        '  "warn_zone_messages": {"배출시설설치제한지역": "⚠️ 폐수배출시설 설치 제한 여부 관할 환경과 확인 필수"},\n'
        '  "exclude_rights": ["위반건축물"],\n'
        '  "require_non_blind_road": true,\n'
        '  "summary_one_liner": "핵심 1줄 요약"\n'
        "}"
    )


def _generate_gemini_blueprint(raw_query: str, subject: str) -> dict[str, Any] | None:
    """Call live Google Gemini (5s timeout, key rotation) to generate a 4-Gate Permit Blueprint."""
    try:
        import requests
    except ImportError:
        return None

    gm_keys = _get_gemini_keys()
    if not gm_keys:
        return None

    prompt = _build_gemini_permit_prompt(raw_query, subject)
    rot_keys = _rotate_gemini_keys(gm_keys)
    now = time.monotonic()

    for gm_model in _GEMINI_MODELS:
        for key in rot_keys[:3]:
            tag = f"permit:{gm_model}:{key[-6:]}"
            with _GEMINI_LOCK:
                if now < _GEMINI_COOLDOWN_UNTIL.get(tag, 0.0):
                    continue
            try:
                resp = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{gm_model}:generateContent",
                    params={"key": key},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {
                            "temperature": 0.1,
                            "responseMimeType": "application/json",
                        },
                    },
                    timeout=_GEMINI_TIMEOUT_SEC,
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
                        parsed = _parse_json_obj(txt)
                        if parsed and (parsed.get("business_name") or parsed.get("preferred_zones")):
                            return _normalize_blueprint(
                                parsed,
                                subject=subject,
                                source="gemini_ai",
                                ai_provider=f"Gemini AI ({gm_model})",
                            )
                elif resp.status_code == 404:
                    break
                elif resp.status_code in (401, 403, 429):
                    with _GEMINI_LOCK:
                        _GEMINI_COOLDOWN_UNTIL[tag] = time.monotonic() + 180.0
            except Exception:
                continue

    return None


def _offline_novel_fallback_blueprint(subject: str) -> dict[str, Any]:
    """Deterministic safety fallback ONLY when Gemini is unreachable/offline."""
    # Add light domain-aware enrichment for ultra-common offline queries like 세차장/수목장/고물상
    s = subject or "맞춤 업종"
    if "세차" in s:
        raw = {
            "business_name": "세차장 (자동차관련시설 · 폐수배출시설)",
            "short_name": "세차장",
            "category": "자동차·서비스",
            "statutes": [
                _statute("건축법 시행령 별표1 (자동차관련시설)", "건축법", "세차장은 자동차관련시설 용도 확보 필수"),
                _statute("물환경보전법 (폐수배출시설)", "물환경보전법", "오폐수처리시설 설치신고 및 배출시설설치제한지역 확인"),
                _statute("국토의 계획 및 이용에 관한 법률", "국토의 계획 및 이용에 관한 법률", "계획관리·자연녹지·준주거·상업·공업지역 조례 허용 여부"),
            ],
            "gate1_building": {
                "allowed": "자동차관련시설 (세차장)",
                "forbidden": "공동주택(아파트·빌라), 위반건축물, 무단 가설건축물",
                "preferred_building_keywords": ["자동차관련시설", "세차장", "주유소", "근린생활시설"],
            },
            "gate2_jimok": {
                "optimal": "대(대지), 잡종지, 주유소용지, 주차장",
                "conditional": "전·답(비진흥 농지 전용), 임야(준보전산지 전용), 창고·공장용지",
                "forbidden": "농업진흥구역(절대농지), 보전산지(임업용·공익용산지)",
                "optimal_jimoks": ["대", "대지", "잡종지", "주유소용지", "주차장"],
            },
            "gate3_prpos": {
                "optimal": "계획관리지역, 자연녹지지역, 준주거지역, 일반·근린·유통상업지역, 일반·준공업지역",
                "conditional": "제2·3종 일반주거지역(소음·야간민원 및 도시계획조례 확인)",
                "forbidden": "개발제한구역, 상수원보호구역, 수변구역, 배출시설설치제한지역, 농림지역, 자연환경보전지역, 보전녹지지역",
                "optimal_zones": [
                    "계획관리지역", "자연녹지지역", "준주거지역",
                    "일반상업지역", "근린상업지역", "유통상업지역",
                    "일반공업지역", "준공업지역",
                ],
                "conditional_zones": ["제2종일반주거지역", "제3종일반주거지역", "생산관리지역"],
            },
            "gate4_traps": {
                "items": [
                    "배출시설설치제한지역 · 상수원보호구역 · 수변구역 · 수질보전특별대책지역 (폐수배출시설 설치 제한)",
                    "개발제한구역 · 농림지역 · 자연환경보전지역 · 농업진흥구역 · 보전산지",
                    "맹지 및 좁은 도로 불가 (차량 진출입·회차 동선 및 가감속차로/도로점용허가 필수)",
                    "주거지 인접 소음 민원 및 공공하수관로(오수관) 연결 가능 여부",
                ]
            },
            "check_depts": ["환경과(폐수배출시설 설치신고)", "건축과(자동차관련시설 용도·접도)", "도로과(도로점용·진출입로)"],
            "ordinance_keywords": ["도시계획 조례", "하수도 사용 조례", "소음·진동 관리 기준"],
            "facility_notes": "폐수배출시설(유수분리기·침전조) 설치신고, 공공하수관로 연결 및 차량 진출입 도로점용허가 사전확인 필수",
            "preferred_types": ["대지", "토지", "근린상가", "공장/창고"],
            "optimal_types": ["대지", "토지", "공장/창고"],
            "conditional_types": ["근린상가", "농지", "임야"],
            "forbidden_types": ["아파트", "다세대/빌라", "도시형생활주택", "숙박시설"],
            "preferred_zones": [
                "계획관리지역", "자연녹지지역", "준주거지역",
                "일반상업지역", "근린상업지역", "유통상업지역",
                "일반공업지역", "준공업지역",
            ],
            "forbidden_zones": [
                "개발제한구역", "상수원보호구역", "수변구역", "배출시설설치제한지역",
                "농림지역", "자연환경보전지역", "보전녹지지역", "농업진흥구역", "보전산지",
            ],
            "warn_zones": ["수질보전특별대책지역", "지구단위계획구역", "상대보호구역"],
            "warn_zone_messages": {
                "수질보전특별대책지역": "⚠️ 수질보전특별대책지역 — 세차 폐수 배출시설 설치 제한 여부 환경과 필수 확인",
                "지구단위계획구역": "⚠️ 지구단위계획구역 — 자동차관련시설 불허용도 여부 확인 필수",
                "상대보호구역": "⚠️ 학교 상대보호구역 — 차량 진출입·소음 민원 주의",
            },
            "exclude_rights": ["위반건축물"],
            "require_non_blind_road": True,
        }
        return _normalize_blueprint(raw, subject=s, source="rule_fallback")

    return _normalize_blueprint(
        {
            "business_name": f"{s} 인허가·창업 분석",
            "short_name": s[:12],
            "category": "일반 인허가",
            "preferred_types": ["대지", "토지", "근린상가", "공장/창고"],
        },
        subject=s,
        source="rule_fallback",
    )


def resolve_permit_blueprint(
    raw_query: str,
    *,
    use_ai: bool = True,
    allow_fallback: bool = True,
) -> dict[str, Any] | None:
    """Resolve a 4-Gate Permit Blueprint for any built-in OR novel business/permit query.

    1. Instant <1ms match against 10 built-in Korean 2025~2026 blueprints.
    2. For any novel business/permit intent (세차장, 스크린골프, 수목장 등),
       checks 30-min in-memory cache -> calls live Gemini AI (`gemini-3.1-flash-lite`, 5s timeout).
    3. When `allow_fallback=False` (used by fast local pre-pass), returns None for uncached novel
       queries so the caller can invoke live Gemini AI in the AI stage.
    """
    raw = (raw_query or "").strip()
    if not raw:
        return None

    # 1. Built-in 10 blueprints (instant <1ms)
    hit = _match_builtin_blueprint(raw)
    if hit is not None:
        bp_key, matched_trigger = hit
        bp = copy.deepcopy(PERMIT_BLUEPRINTS[bp_key])
        bp["matched_trigger"] = matched_trigger
        bp["cache_hit"] = False
        return bp

    # 2. Novel business/permit intent -> dynamic Gemini AI with 30-min cache
    if not is_novel_permit_query(raw):
        return None

    subject = _extract_novel_subject(raw)
    cache_key = re.sub(r"\s+", " ", subject or raw).strip().lower()

    cached = _bp_cache_get(cache_key)
    if cached is not None:
        cached["matched_trigger"] = subject
        return cached

    if use_ai:
        ai_bp = _generate_gemini_blueprint(raw, subject)
        if ai_bp is not None:
            ai_bp["matched_trigger"] = subject
            _bp_cache_put(cache_key, ai_bp)
            return ai_bp

    if not allow_fallback:
        return None

    fb = _offline_novel_fallback_blueprint(subject)
    fb["matched_trigger"] = subject
    return fb


def detect_permit_intent(
    raw_query: str,
    *,
    use_ai: bool = True,
    allow_fallback: bool = True,
) -> dict[str, Any] | None:
    """Alias entrypoint called by `backend/nl_search.py` to detect and resolve 4-Gate permit intent."""
    return resolve_permit_blueprint(raw_query, use_ai=use_ai, allow_fallback=allow_fallback)


# ---------------------------------------------------------------------------
# D. Real DB 4-Gate Evaluator & 3-Tier Ranker
# ---------------------------------------------------------------------------

_ZONE_ALIAS_FAMILIES: dict[str, tuple[str, ...]] = {
    "보전산지": ("보전산지", "임업용산지", "공익용산지"),
    "주거지역": (
        "주거지역", "제1종일반주거지역", "제2종일반주거지역", "제3종일반주거지역",
        "제1종전용주거지역", "제2종전용주거지역", "준주거지역",
    ),
    "상업지역": ("상업지역", "중심상업지역", "일반상업지역", "근린상업지역", "유통상업지역"),
    "공업지역": ("공업지역", "전용공업지역", "일반공업지역", "준공업지역"),
    "녹지지역": ("녹지지역", "자연녹지지역", "생산녹지지역", "보전녹지지역"),
    "수질보전특별대책지역": ("수질보전특별대책지역", "특별대책지역"),
    "지구단위계획구역": ("지구단위계획구역", "지구단위계획"),
    "문화재보호구역": ("문화재보호구역", "역사문화환경보존지역", "문화유산보호구역"),
    "군사시설보호구역": ("군사시설보호구역", "군사기지", "제한보호구역", "통제보호구역", "대공방어협조구역"),
    "하천구역": ("하천구역", "소하천구역"),
    "자연공원": ("자연공원", "국립공원", "도립공원", "군립공원"),
    "농업진흥구역": ("농업진흥구역", "농업진흥지역"),
}

_JIMOK_EXTRACT_RE = re.compile(
    r"(?:지목\s*:\s*|용도/지목\s*:\s*[^\n/]*?\s)"
    r"(대지|잡종지|공장용지|창고용지|목장용지|주유소용지|주차장|유원지|종교용지|체육용지|학교용지|철도용지|과수원|임야|하천|구거|유지|제방|도로|묘지|대|전|답)"
    r"(?=[\s/,)]|$)"
)

_JIMOK_TITLE_FALLBACK: list[tuple[str, str]] = [
    ("잡종지", "잡종지"),
    ("공장용지", "공장용지"),
    ("창고용지", "창고용지"),
    ("목장용지", "목장용지"),
    ("주유소용지", "주유소용지"),
    ("유원지", "유원지"),
    ("과수원", "과수원"),
    ("대지", "대지"),
    ("임야", "임야"),
    ("전답", "전"),
]


def _extract_special_rights(item: dict[str, Any]) -> list[str]:
    sr = item.get("special_rights")
    if isinstance(sr, list):
        return [str(x).strip() for x in sr if str(x).strip()]
    if isinstance(sr, str) and sr.strip():
        try:
            parsed = json.loads(sr)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except Exception:
            return [x.strip() for x in sr.split(",") if x.strip()]
    return []


def _extract_jimok(item: dict[str, Any]) -> str:
    explicit = str(item.get("jimok") or "").strip()
    if explicit:
        return explicit

    raw_text = str(item.get("raw_text") or "")
    if raw_text:
        m = _JIMOK_EXTRACT_RE.search(raw_text)
        if m:
            return m.group(1)

    meta_raw = item.get("court_meta_json")
    if isinstance(meta_raw, dict):
        for k in ("jimok", "lndcgr", "지목"):
            if meta_raw.get(k):
                return str(meta_raw[k]).strip()
    elif isinstance(meta_raw, str) and "jimok" in meta_raw:
        try:
            md = json.loads(meta_raw)
            if isinstance(md, dict):
                for k in ("jimok", "lndcgr", "지목"):
                    if md.get(k):
                        return str(md[k]).strip()
        except Exception:
            pass

    title = str(item.get("title") or "")
    for tok, jm in _JIMOK_TITLE_FALLBACK:
        if tok in title:
            return jm

    pt = str(item.get("property_type") or "").strip()
    pt_to_jimok = {
        "대지": "대지",
        "임야": "임야",
        "농지": "전",
        "공장/창고": "공장용지",
        "근린상가": "대지",
        "단독주택": "대지",
        "단독/다가구": "대지",
        "숙박시설": "대지",
    }
    return pt_to_jimok.get(pt, "")


def _extract_detailed_type(item: dict[str, Any]) -> str:
    explicit = str(item.get("detailed_type") or "").strip()
    if explicit:
        return explicit
    parts: list[str] = []
    pt = str(item.get("property_type") or "").strip()
    if pt:
        parts.append(pt)
    title = str(item.get("title") or "").strip()
    if title:
        parts.append(title)
    raw_text = str(item.get("raw_text") or "")
    if raw_text:
        m = re.search(r"용도/지목\s*:\s*([^\n]+)", raw_text)
        if m:
            parts.append(m.group(1).strip())
    return " ".join(parts)


def _zone_matches(pattern: str, prpos_area: str, land_use_zones: str) -> str | None:
    """Return the matched official token if zone pattern hits prpos_area or land_use_zones.

    Tokenizes on `|` / `,` so '보전산지' NEVER falsely matches '준보전산지'!
    """
    pat = (pattern or "").strip()
    if not pat:
        return None
    raw_tokens: list[str] = []
    for src in (prpos_area or "", land_use_zones or ""):
        for part in re.split(r"[|,;\n]+", src):
            tok = part.strip()
            if tok:
                raw_tokens.append(tok)
    if not raw_tokens:
        return None

    candidates = _ZONE_ALIAS_FAMILIES.get(pat, (pat,))
    for cand in candidates:
        if not cand:
            continue
        for tok in raw_tokens:
            if cand == "보전산지":
                # Strict 산지관리법 guard: '준보전산지' is developable, NEVER '보전산지'!
                if "준보전산지" in tok:
                    continue
                if "보전산지" in tok:
                    return tok
            elif cand in tok:
                return tok
    return None


def _extract_municipality_prefix(item: dict[str, Any]) -> str:
    """Extract '시/군/구' name from address for targeted law.go.kr municipal ordinance link."""
    addr = str(item.get("address") or "")
    m = re.search(r"([가-힣]{2,6}(?:시|군|구))", addr)
    if m:
        first = m.group(1)
        # Skip 광역시/특별시 prefix and pick the next sigungu if available
        if first.endswith(("특별시", "광역시", "특별자치시")):
            m2 = re.search(r"(?:특별시|광역시|특별자치시)\s+([가-힣]{2,5}(?:시|군|구))", addr)
            if m2:
                return m2.group(1)
        return first
    return str(item.get("region") or "").strip()


def _grade_rank(grade: str) -> int:
    g = (grade or "").strip().upper()
    if g == "A":
        return 0
    if g == "B":
        return 1
    if g == "C":
        return 2
    return 3


def filter_and_score_for_permit(
    items: list[dict[str, Any]],
    blueprint: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Evaluate every candidate property against all 4 legal permit gates and rank into Tiers 1~3.

    Hard Rejects:
      - `exclude_rights` (e.g. 위반건축물)
      - `맹지` / `현황도로(사유지 주의)` when `require_non_blind_road` is True
      - Any `forbidden_zones` hit in `prpos_area` or `land_use_zones`
      - Forbidden property_type / forbidden building type / forbidden jimok

    Tiers:
      - Tier 1 (`적합 · 최우선`, score 85~98): `land_use_checked=1` + matches `preferred_zones`
        + optimal `jimok`/`property_type` + `접도(차량가능)` + NO `warn_zones`!
      - Tier 2 (`조건부 가능 · 조례/전용 확인`, score 65~84): `land_use_checked=1` + passes forbidden
        gates (may have `warn_zones` with explicit warning, conditional zone, road verification,
        or 농지/산지전용 needed).
      - Tier 3 (`토지이용계획 미조회 후보`, score 45~60): included ONLY if Tier 1 + Tier 2 < 15 items,
        clearly labeled with 토지이음 confirmation notice.
    """
    if not blueprint:
        return list(items), {
            "business_name": "",
            "total_input": len(items),
            "passed_count": len(items),
            "rejected_count": 0,
            "tier1_count": 0,
            "tier2_count": 0,
            "tier3_count": 0,
        }

    req_non_blind = bool(blueprint.get("require_non_blind_road", True))
    exc_rights = [str(r).strip() for r in (blueprint.get("exclude_rights") or ["위반건축물"]) if str(r).strip()]
    forb_zones = [str(z).strip() for z in (blueprint.get("forbidden_zones") or []) if str(z).strip()]
    pref_zones = [str(z).strip() for z in (blueprint.get("preferred_zones") or []) if str(z).strip()]
    warn_zones = [str(z).strip() for z in (blueprint.get("warn_zones") or []) if str(z).strip()]
    warn_msgs = blueprint.get("warn_zone_messages") or {}

    g1 = blueprint.get("gate1_building") or {}
    g2 = blueprint.get("gate2_jimok") or {}
    g3 = blueprint.get("gate3_prpos") or {}

    opt_zones = [str(z).strip() for z in (g3.get("optimal_zones") or pref_zones) if str(z).strip()]
    cond_zones = [str(z).strip() for z in (g3.get("conditional_zones") or []) if str(z).strip()]

    opt_types = set(blueprint.get("optimal_types") or blueprint.get("preferred_types") or [])
    pref_types = set(blueprint.get("preferred_types") or [])
    forb_types = set(blueprint.get("forbidden_types") or [])

    opt_jimoks = set(g2.get("optimal_jimoks") or ["대", "대지", "잡종지"])
    cond_jimoks = set(g2.get("conditional_jimoks") or ["전", "답", "과수원", "임야", "공장용지", "창고용지"])
    forb_jimoks = set(g2.get("forbidden_jimoks") or ["하천", "구거", "유지", "제방", "도로", "철도용지", "묘지"])

    forb_bldg_kws = [str(k).strip() for k in (g1.get("forbidden_building_keywords") or []) if str(k).strip()]
    pref_bldg_kws = [str(k).strip() for k in (g1.get("preferred_building_keywords") or []) if str(k).strip()]

    ord_kw = (blueprint.get("ordinance_keywords") or ["도시계획 조례"])[0]

    tier1_items: list[dict[str, Any]] = []
    tier2_items: list[dict[str, Any]] = []
    tier3_items: list[dict[str, Any]] = []

    rej_breakdown = {
        "forbidden_right": 0,
        "blind_road": 0,
        "forbidden_type_or_jimok": 0,
        "forbidden_zone": 0,
    }

    for raw_item in items:
        pt = str(raw_item.get("property_type") or "").strip()
        detailed = _extract_detailed_type(raw_item)
        jimok = _extract_jimok(raw_item)
        prpos = str(raw_item.get("prpos_area") or "").strip()
        lu_zones = str(raw_item.get("land_use_zones") or "").strip()
        lu_checked = int(raw_item.get("land_use_checked") or 0) == 1
        road = str(raw_item.get("road_status") or "정보 미기재").strip()
        rights = _extract_special_rights(raw_item)
        grade = str(raw_item.get("signal_grade") or "").strip().upper()
        bldg_area = float(raw_item.get("building_area_m2") or 0.0)

        # ---- HARD REJECT 1: Forbidden special rights (위반건축물 등) ----
        rights_blob = " ".join(rights) + " " + " ".join(
            str(t) for t in (raw_item.get("attribute_tags") or []) if isinstance(raw_item.get("attribute_tags"), list)
        )
        if any(er in rights_blob for er in exc_rights) or ("위반건축물" in rights_blob) or ("불법증축" in rights_blob):
            rej_breakdown["forbidden_right"] += 1
            continue

        # ---- HARD REJECT 2: Blind road / Private road trap (맹지 / 현황도로) ----
        if req_non_blind and (
            road in ("맹지", "현황도로(사유지 주의)")
            or "맹지" in road
            or "사유지 주의" in road
        ):
            rej_breakdown["blind_road"] += 1
            continue

        # ---- HARD REJECT 3: Gate 1 & Gate 2 impossible property_type / building / jimok ----
        if pt in forb_types:
            rej_breakdown["forbidden_type_or_jimok"] += 1
            continue
        if jimok and jimok in forb_jimoks:
            rej_breakdown["forbidden_type_or_jimok"] += 1
            continue
        # Only reject forbidden building keyword when it's actually an existing building (or explicit title type)
        if bldg_area > 0 or pt not in ("토지", "대지", "임야", "농지"):
            if any(fk in detailed for fk in forb_bldg_kws if fk not in ("위반건축물",)):
                rej_breakdown["forbidden_type_or_jimok"] += 1
                continue

        # ---- HARD REJECT 4: Gate 3 & Gate 4 forbidden zones (when land-use data exists) ----
        has_zone_data = lu_checked or bool(prpos or lu_zones)
        if has_zone_data:
            hit_forb = None
            for fz in forb_zones:
                m_fz = _zone_matches(fz, prpos, lu_zones)
                if m_fz:
                    hit_forb = m_fz
                    break
            if hit_forb:
                rej_breakdown["forbidden_zone"] += 1
                continue

        # ---- SCORING ACROSS 4 GATES ----
        reasons: list[str] = []
        warnings: list[str] = []
        muni = _extract_municipality_prefix(raw_item)
        ordinance_url = build_ordinance_url(f"{muni} {ord_kw}".strip())

        is_road_verified = road in ("접도(차량가능)", "접도 확인")
        is_narrow_road = road == "세로(차량불가)"
        is_share_item = (
            bool(raw_item.get("is_share"))
            or ("공유지분" in rights_blob)
            or ("지분" in rights)
        )
        if is_share_item:
            warnings.append("공유지분 물건 — 신축·용도변경·영업등록 시 공유자 전원 동의(또는 공유물분할) 필수")

        # Gate 5 (Physical Terrain · Slope · Shape check — 산지관리법/도시계획조례 경사도 반영!)
        topo_h = str(raw_item.get("topo_height") or "").strip()
        topo_f = str(raw_item.get("topo_shape") or "").strip()
        raw_sdeg = raw_item.get("slope_deg")
        slope_deg = float(raw_sdeg) if raw_sdeg is not None and str(raw_sdeg) != "" else None
        from backend.terrain_permit import get_municipality_slope_limit as _get_muni_slope

        muni_lim = _get_muni_slope(str(raw_item.get("address") or ""), str(raw_item.get("region") or ""))
        ord_slope_cap = float(muni_lim["max_slope_deg"])
        is_steep_terrain = (
            topo_h in ("급경사", "고지")
            or (slope_deg is not None and slope_deg >= ord_slope_cap)
        )
        if is_steep_terrain:
            warnings.append(
                f"⛰️ 급경사·고지 위험 (공적 [{topo_h or '경사지'}]"
                f"{f' · DEM {slope_deg}°' if slope_deg is not None else ''} / "
                f"{muni_lim['municipality']} 조례 상한 {ord_slope_cap}° 초과 시 개발행위허가 불가 — 정밀 경사도 측량 필수)"
            )
        elif topo_h == "평지":
            reasons.append(f"지형 유리: 평지{f' (DEM {slope_deg}°)' if slope_deg is not None else ''}")
        elif topo_h == "완경사":
            reasons.append(f"지형 양호: 완경사{f' (DEM {slope_deg}°)' if slope_deg is not None else ''}")
        if topo_f in ("자루형", "삼각형", "역삼각형"):
            warnings.append(f"📐 토지 형상 [{topo_f}] — 건축배치·진입로 폭(4m) 확보 여부 확인 필요")
        elif topo_f in ("정방형", "가로장방", "세로장방", "사다리형"):
            reasons.append(f"정형 필지({topo_f})")

        # Gate 1 evaluation
        is_opt_type = pt in opt_types or any(pk in detailed for pk in pref_bldg_kws)
        if is_opt_type:
            reasons.append(f"관문1 유형 적합: {pt}")
            gate1_state = "pass"
        elif pt in pref_types:
            reasons.append(f"관문1 조건부 유형: {pt} (용도변경·신축 검토)")
            gate1_state = "cond"
        else:
            warnings.append(f"관문1 건축물 용도({pt or '미상'}) 인허가 적합성·용도변경 확인 필요")
            gate1_state = "cond"

        # Gate 2 evaluation (지목 & 전용 필요 여부)
        needs_conversion = False
        is_opt_jimok = (jimok in opt_jimoks) if jimok else (pt in opt_types)
        if is_opt_jimok:
            reasons.append(f"관문2 지목 최적: {jimok or pt}")
            gate2_state = "pass"
        elif jimok in cond_jimoks or pt in ("농지", "임야"):
            needs_conversion = True
            gate2_state = "cond"
            if jimok == "임야" or pt == "임야":
                if "준보전산지" in lu_zones:
                    reasons.append("관문2 준보전산지 확인 (산지전용 검토 가능)")
                warnings.append("임야 산지전용허가·경사도 및 지목변경 비용 확인 필요")
            elif jimok in ("전", "답", "과수원") or pt == "농지":
                warnings.append("농지(전·답·과수원) 농지전용허가·농지보전부담금 및 농취증 확인 필요")
            else:
                warnings.append(f"지목({jimok}) 변경·용도변경 가능 여부 확인 필요")
        else:
            gate2_state = "cond"

        # Gate 4 road evaluation
        if is_road_verified:
            reasons.append("관문4 도로 적합: 접도(차량가능)")
        elif is_narrow_road:
            warnings.append("세로(차량불가) — 건축법상 폭 4m 이상 도로 2m 접도 요건 충족 여부 확인 필수")
        else:
            warnings.append("도로 접도 정보 미기재 — 지적도·현장 임장으로 폭 4m 도로 접도 확인 필수")

        # ---- TIER 3: 토지이용계획 미조회 후보 (land_use_checked == 0) ----
        if not lu_checked:
            score = 50
            if is_opt_type:
                score += 4
            if is_opt_jimok:
                score += 3
            if is_road_verified:
                score += 3
            elif is_narrow_road:
                score -= 3
            if grade == "A":
                score += 2
            elif grade == "C":
                score -= 3
            score = max(45, min(60, score))
            warnings.insert(0, "🔍 토지이용계획 미확인 — 상단 [토지이음] 클릭해 용도지역 확인 필수")

            enriched = dict(raw_item)
            enriched["permit_eval"] = {
                "tier": 3,
                "score": score,
                "badge": "토지이용계획 미조회 후보",
                "level": "check",
                "reasons": reasons[:4],
                "warnings": warnings[:5],
                "ordinance_url": ordinance_url,
                "gates": {
                    "gate1": gate1_state,
                    "gate2": gate2_state,
                    "gate3": "check",
                    "gate4": "pass" if is_road_verified else "check",
                },
            }
            tier3_items.append(enriched)
            continue

        # ---- LAND-USE VERIFIED (land_use_checked == 1): Gate 3 & Gate 4 Warnings ----
        matched_opt_zone = None
        for oz in opt_zones:
            hit_z = _zone_matches(oz, prpos, lu_zones)
            if hit_z:
                matched_opt_zone = hit_z
                break

        matched_pref_zone = matched_opt_zone
        if not matched_pref_zone:
            for pz in pref_zones:
                hit_z = _zone_matches(pz, prpos, lu_zones)
                if hit_z:
                    matched_pref_zone = hit_z
                    break

        matched_cond_zone = None
        for cz in cond_zones:
            hit_z = _zone_matches(cz, prpos, lu_zones)
            if hit_z:
                matched_cond_zone = hit_z
                break

        if matched_opt_zone:
            reasons.insert(0, f"관문3 용도지역 최적: {matched_opt_zone}")
            gate3_state = "pass"
        elif matched_pref_zone:
            reasons.insert(0, f"관문3 용도지역 적합: {matched_pref_zone}")
            gate3_state = "pass"
        elif matched_cond_zone:
            reasons.insert(0, f"관문3 조건부 용도지역: {matched_cond_zone}")
            warnings.append(f"{matched_cond_zone} — 관할 지자체 도시계획조례상 세부 허용업종 확인 필수")
            gate3_state = "cond"
        else:
            if prpos:
                warnings.append(f"용도지역({prpos}) — 관할 지자체 도시계획조례 허용 여부 확인 필요")
            gate3_state = "cond"

        # Warn zones check (e.g. 가축사육제한구역 for 동물위탁관리업 -> explicit 60㎡ warning!)
        hit_warns: list[str] = []
        for wz in warn_zones:
            m_wz = _zone_matches(wz, prpos, lu_zones)
            if m_wz:
                hit_warns.append(wz)
                msg = warn_msgs.get(wz) or f"⚠️ {m_wz} 포함 — 관할 부서 조례·인허가 기준 확인 필수"
                if msg not in warnings:
                    warnings.append(msg)

        if grade == "A":
            reasons.append("권리분석 청신호(A등급)")
        elif grade == "B":
            reasons.append("권리분석 검토가능(B등급)")

        # ---- TIER 1 vs TIER 2 CLASSIFICATION ----
        # Tier 1 (`적합 · 최우선`, 85~98):
        #   land_use_checked=1 + matches preferred_zones + optimal jimok/property_type
        #   + 접도(차량가능) + NO warn_zones + no conversion hurdle
        qualifies_tier1 = (
            bool(matched_pref_zone)
            and (is_opt_jimok or is_opt_type)
            and not needs_conversion
            and is_road_verified
            and not hit_warns
            and not is_share_item
            and not is_steep_terrain
        )

        if qualifies_tier1:
            score = 88
            if matched_opt_zone:
                score += 4
            if is_opt_jimok and is_opt_type:
                score += 3
            if grade == "A":
                score += 3
            elif grade == "B":
                score += 1
            elif grade == "C":
                score -= 2
            score = max(85, min(98, score))

            enriched = dict(raw_item)
            enriched["permit_eval"] = {
                "tier": 1,
                "score": score,
                "badge": "적합 · 최우선",
                "level": "best",
                "reasons": reasons[:5],
                "warnings": warnings[:4],
                "ordinance_url": ordinance_url,
                "gates": {
                    "gate1": "pass",
                    "gate2": "pass",
                    "gate3": "pass",
                    "gate4": "pass",
                },
            }
            tier1_items.append(enriched)
        else:
            # Tier 2 (`조건부 가능 · 조례/전용 확인`, 65~84)
            score = 72
            if matched_opt_zone:
                score += 6
            elif matched_pref_zone:
                score += 4
            elif matched_cond_zone:
                score += 1
            else:
                score -= 4
            if is_opt_jimok:
                score += 3
            elif needs_conversion:
                score -= 2
            if is_opt_type:
                score += 2
            if is_road_verified:
                score += 4
            elif is_narrow_road:
                score -= 3
            if hit_warns:
                score -= min(6, 2 * len(hit_warns))
            if grade == "A":
                score += 2
            elif grade == "C":
                score -= 3
            score = max(65, min(84, score))

            enriched = dict(raw_item)
            enriched["permit_eval"] = {
                "tier": 2,
                "score": score,
                "badge": "조건부 가능 · 조례/전용 확인",
                "level": "cond",
                "reasons": reasons[:5],
                "warnings": warnings[:5],
                "ordinance_url": ordinance_url,
                "gates": {
                    "gate1": gate1_state,
                    "gate2": gate2_state,
                    "gate3": gate3_state,
                    "gate4": "cond" if (hit_warns or not is_road_verified) else "pass",
                },
            }
            tier2_items.append(enriched)

    def _sort_key(it: dict[str, Any]) -> tuple[int, int, int, int]:
        pe = it["permit_eval"]
        price = int(it.get("min_price") or 0)
        return (
            int(pe["tier"]),
            -int(pe["score"]),
            _grade_rank(str(it.get("signal_grade") or "")),
            price if price > 0 else 999_999_999_999,
        )

    tier1_items.sort(key=_sort_key)
    tier2_items.sort(key=_sort_key)
    tier3_items.sort(key=_sort_key)

    # Include Tier 3 ONLY if Tier 1 + Tier 2 < 15 items!
    verified_count = len(tier1_items) + len(tier2_items)
    if verified_count < 15:
        need = max(15 - verified_count, 10)
        tier3_included = tier3_items[:need]
    else:
        tier3_included = []

    ranked_items = tier1_items + tier2_items + tier3_included
    rejected_total = sum(rej_breakdown.values())

    stats_summary = {
        "business_name": blueprint.get("business_name", ""),
        "blueprint_key": blueprint.get("key", ""),
        "source": blueprint.get("source", "builtin"),
        "total_input": len(items),
        "passed_count": len(ranked_items),
        "verified_passed_count": verified_count,
        "rejected_count": rejected_total,
        "rejected_breakdown": rej_breakdown,
        "tier1_count": len(tier1_items),
        "tier2_count": len(tier2_items),
        "tier3_count": len(tier3_included),
        "tier3_total_available": len(tier3_items),
    }
    return ranked_items, stats_summary
