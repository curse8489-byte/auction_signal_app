"""Detailed Property Type, Official Jimok (지목), and Building Subtype Resolver.

Eliminates vague '기타' / '부동산' / generic '토지' classifications by extracting
strictly factual evidence from official court/Onbid raw_text, titles, and addresses
(ZERO fabrication: genuinely unspecified records remain honestly marked).
"""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Official 28 Korean 지목 (Land Categories) & Extraction Patterns
# ---------------------------------------------------------------------------

_OFFICIAL_JIMOK_ORDER: tuple[str, ...] = (
    "주유소용지",
    "공장용지",
    "창고용지",
    "목장용지",
    "학교용지",
    "철도용지",
    "수도용지",
    "체육용지",
    "종교용지",
    "과수원",
    "광천지",
    "주차장",
    "양어장",
    "유원지",
    "사적지",
    "잡종지",
    "대지",
    "임야",
    "도로",
    "염전",
    "제방",
    "하천",
    "구거",
    "유지",
    "공원",
    "묘지",
    "전",
    "답",
    "대",
)

_JIMOK_NORMALIZE: dict[str, str] = {
    "대": "대지",
    "대지": "대지",
    "주택부지": "대지",
    "임": "임야",
    "임야": "임야",
    "전": "전",
    "답": "답",
    "과수원": "과수원",
    "잡종지": "잡종지",
    "도로": "도로",
    "공장용지": "공장용지",
    "창고용지": "창고용지",
    "주유소용지": "주유소용지",
    "목장용지": "목장용지",
    "주차장": "주차장",
    "주차장용지": "주차장",
    "종교용지": "종교용지",
    "유원지": "유원지",
    "체육용지": "체육용지",
    "학교용지": "학교용지",
    "철도용지": "철도용지",
    "수도용지": "수도용지",
    "하천": "하천",
    "구거": "구거",
    "유지": "유지",
    "제방": "제방",
    "공원": "공원",
    "묘지": "묘지",
    "염전": "염전",
    "광천지": "광천지",
    "양어장": "양어장",
    "사적지": "사적지",
}

_JIMOK_IGNORE: set[str] = {
    "",
    "기재없음",
    "기재 없음",
    "없음",
    "미상",
    "기타",
    "기타토지",
    "미기재",
    "-",
}

_NON_REAL_ESTATE_HEADER_RE = re.compile(
    r"광업권|어업권|양식업권|지식재산권|특허권|출자증권|유가증권|유체동산|동력선|화물선|어선|항공기|건설기계"
)

# Proximity mentions in remarks (e.g. "인근에 아파트", "주변 상가") must NOT misclassify subject!
_PROXIMITY_CONTEXT_RE = re.compile(
    r"(?:인근|부근|인접|주변|근처|맞은편|건너편|동측|서측|남측|북측|남동측|북서측|방면)[^\n.,;]{0,22}"
)

_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_HISTORY_FOOTER_RE = re.compile(r"\[대법원 매각기일 회차 내역\][\s\S]*$")

# Concrete DB property_types allowed for backfill updates (100% compatible with database.py filters)
_BACKFILL_ALLOWED_DB_TYPES: set[str] = {
    "도시형생활주택",
    "오피스텔",
    "다세대/빌라",
    "단독주택",
    "아파트",
    "근린상가",
    "공장/창고",
    "숙박시설",
    "임야",
    "농지",
    "대지",
}


def _clean_raw_text(raw_text: str) -> str:
    txt = _HTML_COMMENT_RE.sub(" ", str(raw_text or ""))
    txt = _HISTORY_FOOTER_RE.sub("", txt)
    return txt.strip()


def _extract_sections(raw_text: str) -> dict[str, str]:
    """Split court/Onbid structured raw_text into header fields and cleaned remark."""
    clean = _clean_raw_text(raw_text)
    sections = {
        "clean": clean,
        "yongdo_jimok": "",
        "naeyuk": "",
        "mulgeon_kind": "",
        "jimok_field": "",
        "bigo": "",
    }
    m_yj = re.search(r"용도/지목:\s*([^\n]+)", clean)
    if m_yj:
        yj = m_yj.group(1)
        yj = re.split(r"\s*/\s*재산구분:", yj)[0].strip()
        sections["yongdo_jimok"] = yj

    m_ny = re.search(r"내역:\s*(.*?)(?=\s*/\s*지목:|\n물건종류:|\n면적:|\n감정가:|$)", clean, re.DOTALL)
    if m_ny:
        sections["naeyuk"] = re.sub(r"\s+", " ", m_ny.group(1)).strip()

    m_jm = re.search(r"지목:\s*([^\n/|]+)", clean)
    if m_jm:
        sections["jimok_field"] = m_jm.group(1).strip()

    m_mk = re.search(r"물건종류:\s*([^\n/|]+)", clean)
    if m_mk:
        sections["mulgeon_kind"] = m_mk.group(1).strip()

    m_bg = re.search(r"비고/특수권리:\s*([\s\S]+)$", clean)
    if m_bg:
        bigo = re.sub(r"\s+", " ", m_bg.group(1)).strip()
        if bigo not in ("기재 없음", "기재없음", "없음", "-"):
            sections["bigo"] = bigo
    return sections


def extract_jimok(prop: dict[str, Any], sections: dict[str, str] | None = None) -> str:
    """Extract normalized Korean official 지목 from structured fields only (zero hallucination)."""
    sec = sections if sections is not None else _extract_sections(str(prop.get("raw_text") or ""))
    title = str(prop.get("title") or "")
    ptype = str(prop.get("property_type") or "").strip()

    # 1. Explicit "지목: XXX" field (court auction)
    jm_field = sec["jimok_field"].strip()
    if jm_field and jm_field not in _JIMOK_IGNORE:
        first_tok = re.split(r"[\s,/()]+", jm_field)[0].strip()
        if first_tok in _JIMOK_NORMALIZE:
            return _JIMOK_NORMALIZE[first_tok]
        for cand in _OFFICIAL_JIMOK_ORDER:
            if cand == jm_field or (len(cand) >= 2 and cand in jm_field):
                return _JIMOK_NORMALIZE.get(cand, cand)

    # 2. Explicit Onbid "용도/지목: 토지 XXX"
    yj = sec["yongdo_jimok"]
    if yj:
        m_land_yj = re.search(r"토지\s+([가-힣]+)", yj)
        if m_land_yj:
            tok = m_land_yj.group(1).strip()
            if tok not in _JIMOK_IGNORE:
                if tok in _JIMOK_NORMALIZE:
                    return _JIMOK_NORMALIZE[tok]
                for cand in _OFFICIAL_JIMOK_ORDER:
                    if len(cand) >= 2 and cand in tok:
                        return _JIMOK_NORMALIZE.get(cand, cand)

    # 3. Court "내역: [토지 전 500㎡]" or "[토지 대 321.5㎡]"
    ny = sec["naeyuk"]
    if ny:
        m_ny_jm = re.search(
            r"\[토지\s+(주유소용지|공장용지|창고용지|목장용지|학교용지|철도용지|수도용지|체육용지|종교용지|"
            r"과수원|광천지|주차장|양어장|유원지|사적지|잡종지|대지|임야|도로|염전|제방|하천|구거|유지|공원|묘지|전|답|대)"
            r"(?:\s|\d|,|\]|$)",
            ny,
        )
        if m_ny_jm:
            return _JIMOK_NORMALIZE.get(m_ny_jm.group(1), m_ny_jm.group(1))

    # 4. Parenthesized land jimok in title e.g. "(전)", "(답)", "(대지)", "(임야)", "(과수원)", "(잡종지)"
    m_t_jm = re.search(
        r"\((주유소용지|공장용지|창고용지|목장용지|과수원|잡종지|대지|임야|도로|전|답|대)\)",
        title,
    )
    if m_t_jm:
        return _JIMOK_NORMALIZE.get(m_t_jm.group(1), m_t_jm.group(1))

    # 5. If property_type itself is an explicit jimok (임야, 대지, 과수원, 잡종지, 도로)
    if ptype in ("임야", "대지", "과수원", "잡종지", "도로"):
        return _JIMOK_NORMALIZE.get(ptype, ptype)

    return ""


def _strip_proximity(text: str) -> str:
    return _PROXIMITY_CONTEXT_RE.sub(" ", text or "")


def _is_unit_address(title: str, address: str) -> bool:
    """Return True when title/address clearly specifies a strata/condo unit (층/호)."""
    blob = f"{address or ''} {title or ''}"
    return bool(re.search(r"(?:제?\d+(?:-\d+)?호|제?[가-힣A-Za-z]-?\d+호|\d+층\s*[가-힣A-Za-z0-9-]+호)", blob))


def resolve_property_spec(prop: dict[str, Any]) -> dict[str, Any]:
    """Resolve exact detailed_type, jimok, building_subtype, usage_category, and canonical_property_type.

    Strictly evidence-based: never invents a usage category absent from official text/metadata.
    """
    source = str(prop.get("source") or "").strip()
    cur_ptype = str(prop.get("property_type") or "").strip()
    title = str(prop.get("title") or "").strip()
    address = str(prop.get("address") or "").strip()
    raw_text = str(prop.get("raw_text") or "")
    land_m2 = float(prop.get("land_area_m2") or 0.0)
    bldg_m2 = float(prop.get("building_area_m2") or 0.0)

    sec = _extract_sections(raw_text)
    yj = sec["yongdo_jimok"]
    ny = sec["naeyuk"]
    mk = sec["mulgeon_kind"]
    bigo = sec["bigo"]
    bigo_clean = _strip_proximity(bigo)
    header_blob = f"{yj} | {ny} | {mk}"
    title_addr = f"{title} {address}"
    jimok = extract_jimok(prop, sections=sec)

    is_strata = "[집합건물" in ny or _is_unit_address(title, address)
    is_bankruptcy = source in ("파산재산", "파산자재산")
    # Strict land-only guard: when court/Onbid official header declares a pure land parcel
    # with zero building area, remarks mentioning excluded buildings/tenants must NEVER turn land into a building!
    is_pure_land_subject = (
        bldg_m2 <= 0
        and not is_strata
        and "[건물" not in ny
        and "[집합건물" not in ny
        and (
            "[토지" in ny
            or yj.startswith("토지 ")
            or (cur_ptype in ("토지", "농지", "임야", "대지") and jimok != "" and "건물" not in yj)
        )
    )

    def _out(
        detailed_type: str,
        building_subtype: str,
        usage_category: str,
        canonical_pt: str,
        evidence: str,
    ) -> dict[str, Any]:
        return {
            "detailed_type": detailed_type,
            "jimok": jimok,
            "building_subtype": building_subtype,
            "usage_category": usage_category,
            "canonical_property_type": canonical_pt,
            "evidence": evidence,
        }

    # 0. Non-real-estate guard (e.g. 광업권 accidentally placed under 기타)
    if _NON_REAL_ESTATE_HEADER_RE.search(header_blob) or _NON_REAL_ESTATE_HEADER_RE.search(title):
        m_nre = _NON_REAL_ESTATE_HEADER_RE.search(f"{header_blob} {title}")
        label = m_nre.group(0) if m_nre else "비부동산"
        return _out(label, label, "비부동산", cur_ptype or "기타", f"비부동산 자산({label})")

    # 0b. Pure Land Subject short-circuit (zero building area & official land header)
    #     Only official industrial/commercial land jimoks (주유소용지/공장용지/창고용지) map to specialty/industrial;
    #     all other pure-land parcels classify strictly by official 지목 (never hijacked by excluded-building remarks!).
    if is_pure_land_subject and jimok:
        if jimok == "주유소용지":
            return _out("주유소", "주유소용지(토지)", "특수/상업용", "토지", "지목 주유소용지 명시")
        if jimok == "공장용지":
            return _out("공장용지", "", "공업/물류용", "공장/창고", "지목 공장용지 명시")
        if jimok == "창고용지":
            return _out("창고용지", "", "공업/물류용", "공장/창고", "지목 창고용지 명시")
        if jimok == "임야":
            return _out("임야", "", "토지/임야", "임야", "지목 임야 명시")
        if jimok == "전":
            return _out("농지(전)", "", "농지", "농지", "지목 전 명시")
        if jimok == "답":
            return _out("농지(답)", "", "농지", "농지", "지목 답 명시")
        if jimok == "과수원":
            return _out("과수원", "", "농지", "농지", "지목 과수원 명시")
        if jimok == "대지":
            return _out("대지", "", "토지", "대지", "지목 대(대지) 명시")
        if jimok == "잡종지":
            return _out("잡종지", "", "토지", "토지", "지목 잡종지 명시")
        if jimok == "도로":
            return _out("도로", "", "토지", "토지", "지목 도로 명시")
        if jimok == "목장용지":
            return _out("목장용지", "", "토지", "토지", "지목 목장용지 명시")
        return _out(jimok, "", "토지", "토지", f"지목 {jimok} 명시")

    # 1. Explicit 지식산업센터 (including common court typo '지식사업센터')
    if re.search(r"지식산업센터|지식사업센터", f"{title_addr} {header_blob} {bigo_clean}"):
        sub = "지식산업센터(기숙사)" if "기숙사" in f"{title_addr} {bigo_clean}" else "지식산업센터"
        return _out("지식산업센터", sub, "공업/물류용", "공장/창고", "지식산업센터 명시")

    # 2. Explicit 도시형생활주택 (must precede 다세대/단독 so misclassified 온비드 rows are fixed!)
    if re.search(r"도시형\s*생활주택|도시생활주택", f"{header_blob} {title} {bigo_clean}"):
        sub = "도시형생활주택"
        if "원룸" in f"{bigo_clean} {title}":
            sub = "도시형생활주택(원룸형)"
        elif "단지형다세대" in f"{bigo_clean} {title}":
            sub = "도시형생활주택(단지형다세대)"
        elif "단지형연립" in f"{bigo_clean} {title}":
            sub = "도시형생활주택(단지형연립)"
        return _out("도시형생활주택", sub, "주거용", "도시형생활주택", "도시형생활주택 명시")

    # 3. Explicit 주유소 / 충전소 (subject-level evidence only)
    if jimok == "주유소용지" or re.search(
        r"주유소|주유취급소|위험물저장및처리시설|LPG충전소|가스충전소",
        f"{header_blob} {title} {bigo_clean}",
        re.IGNORECASE,
    ):
        sub = "주유소(주유소용지)" if jimok == "주유소용지" else "주유소/충전소"
        canon = "토지" if (jimok == "주유소용지" and bldg_m2 == 0) else "근린상가"
        return _out("주유소", sub, "특수/상업용", canon, "주유소·위험물저장시설 명시")

    # 4. Explicit 숙박시설 (생활숙박시설, 일반숙박시설, 콘도미니엄, 모텔, 호텔, 펜션, 야영장시설)
    m_lodg = re.search(
        r"생활숙박시설|일반숙박시설|숙박시설|콘도미니[엄움]|모텔|호텔|펜션|리조트|야영장시설",
        f"{header_blob} {title} {bigo_clean}",
    )
    if m_lodg:
        tok = m_lodg.group(0)
        if "생활숙박" in tok:
            sub = "생활숙박시설"
        elif "일반숙박" in tok:
            sub = "일반숙박시설"
        elif "콘도" in tok:
            sub = "콘도미니엄"
        elif "야영장" in tok:
            sub = "야영장/캠핑시설"
        else:
            sub = tok
        return _out("숙박시설", sub, "상업/업무용", "숙박시설", f"숙박용도 명시({tok})")

    # 5. Explicit 오피스텔 (guard against commercial unit inside mixed officetel building)
    if re.search(r"오피스텔", f"{header_blob} {title}") or re.search(
        r"(?:용도|공부상|현황|건축물대장)[^\n.]{0,20}오피스텔|오피스텔로\s*이용",
        bigo_clean,
    ):
        if not re.search(r"상가동|근린상가|근린생활시설|소매점|판매시설", f"{yj} {ny} {title}"):
            return _out("오피스텔", "오피스텔", "주거/업무용", "오피스텔", "오피스텔 명시")

    # 6. Explicit 주상복합 / 주/상용건물
    if re.search(r"주상복합|주/상용건물|주상용건물", f"{header_blob} {title}"):
        if not is_strata and land_m2 > 0 and bldg_m2 > 0:
            # Whole-building mixed residential+commercial parcel = 근린주택 (상가주택), NOT an apartment unit!
            return _out("근린주택", "주/상용건물(상가주택)", "주거/상업용", "근린상가", "주/상용건물 단독통매각 명시")
        sub = "주상복합(주/상용건물)" if "주/상용" in f"{header_blob} {title}" else "주상복합"
        canon = "근린상가" if re.search(r"상가|점포|판매|근린", f"{title} {bigo_clean}") else "아파트"
        return _out("주상복합", sub, "주거용" if canon == "아파트" else "상업/업무용", canon, "주상복합/주·상용건물 명시")

    # 7. Explicit 근린생활시설 / 근린상가 / 판매시설 / 업무시설 / 자동차관련시설 / 주차장
    #    Check BEFORE 아파트 so commercial units inside apartment complexes stay 근린상가!
    m_comm_hdr = re.search(
        r"제[12]종\s*근린생활시설|근린생활시설|근린상가|판매시설|업무시설|사무실|사무소|상가동|상가|점포|"
        r"소매점|휴게음식점|일반음식점|자동차관련시설|자동차매매장|오픈형\s*상가",
        f"{header_blob} {title}",
    )
    m_comm_bigo = re.search(
        r"(?:집합건축물대장|건축물대장|공부상|용도는|현황은?)[^\n.]{0,30}"
        r"(제[12]종\s*근린생활시설|근린생활시설|판매시설|업무시설|소매점|휴게음식점|일반음식점|사무소|사무실|의원|상가|점포|주차장)|"
        r"(오픈형\s*상가|사무실로\s*이용|주차장으로\s*이용|골프연습장으로\s*이용|편의점으로)",
        bigo_clean,
    )
    # Also recognize unambiguous well-known retail mall buildings explicitly present in court records
    m_comm_mall = re.search(r"가든파이브라이프|테크노-?마트21", title)

    if m_comm_hdr or m_comm_bigo or m_comm_mall:
        matched_tok = (
            m_comm_hdr.group(0)
            if m_comm_hdr
            else (
                next((g for g in m_comm_bigo.groups() if g), m_comm_bigo.group(0))
                if m_comm_bigo
                else m_comm_mall.group(0)
            )
        )
        matched_tok = re.sub(r"\s+", "", matched_tok)
        if "근린생활시설" in matched_tok:
            det = "근린생활시설"
            sub = matched_tok
        elif any(k in matched_tok for k in ("자동차관련", "자동차매매")):
            det = "근린상가"
            sub = "자동차관련시설"
        elif "주차장" in matched_tok:
            det = "근린상가"
            sub = "주차장시설"
        elif any(k in matched_tok for k in ("판매시설", "소매점", "오픈형상가", "가든파이브", "테크노마트", "테크노-마트")):
            det = "근린상가"
            sub = "판매시설(상가)"
        elif any(k in matched_tok for k in ("업무시설", "사무실", "사무소")):
            det = "근린상가"
            sub = "업무시설(사무실)"
        elif any(k in matched_tok for k in ("음식점", "의원", "편의점", "골프연습장")):
            det = "근린생활시설"
            sub = f"근린생활시설({matched_tok.replace('으로', '').replace('로이용', '')})"
        else:
            det = "근린상가"
            sub = matched_tok
        # Exception: if 공부상 근린생활시설이지만 현황 주택 -> keep canonical 근린상가 (공부 기준) and note subtype
        if "현황" in bigo_clean and "주택" in bigo_clean:
            sub = f"{sub}(현황 주택)"
        return _out(det, sub, "상업/업무용", "근린상가", f"상업/근린 용도 명시({matched_tok})")

    # 8. Explicit 공장 / 창고 (building or factory/warehouse land)
    m_fac = re.search(
        r"공장시설|기타제조공장|제조업소|공장용지|(?<![가-힣])공장(?![가-힣])",
        f"{header_blob} {title}",
    ) or re.search(
        r"(?:집합건축물대장|건축물대장|공부상|용도는|현황)[^\n.]{0,25}(공장|제조업소)",
        bigo_clean,
    )
    if m_fac:
        sub = "공장용지" if (jimok == "공장용지" and bldg_m2 == 0) else "공장시설"
        det = "공장용지" if sub == "공장용지" else "공장"
        return _out(det, sub, "공업/물류용", "공장/창고", "공장 용도 명시")

    m_wh = re.search(
        r"창고시설|창고용지|물류창고|물류센터|냉동창고|(?<![가-힣])창고(?![가-힣])",
        f"{header_blob} {title}",
    ) or re.search(
        r"(?:집합건축물대장|건축물대장|공부상|용도는)[^\n.]{0,25}(창고|물류)",
        bigo_clean,
    )
    if m_wh:
        sub = "창고용지" if (jimok == "창고용지" and bldg_m2 == 0) else "창고시설"
        det = "창고용지" if sub == "창고용지" else "창고"
        return _out(det, sub, "공업/물류용", "공장/창고", "창고 용도 명시")

    # 9. Explicit Residential Building Types (아파트, 연립주택, 다세대주택, 다가구주택, 근린주택, 단독주택)
    if cur_ptype == "아파트" or re.search(r"아파트", f"{header_blob} {title}"):
        return _out("아파트", "아파트", "주거용", "아파트", "아파트 명시")

    if re.search(r"연립주택|(?<![가-힣])연립(?![가-힣])", f"{header_blob} {title} {bigo_clean}"):
        return _out("연립주택", "연립주택", "주거용", "다세대/빌라", "연립주택 명시")

    if cur_ptype in ("다세대/빌라", "다세대주택", "빌라") or re.search(
        r"다세대주택|다세대|빌라",
        f"{header_blob} {title} {bigo_clean}",
    ):
        return _out("다세대주택(빌라)", "다세대주택", "주거용", "다세대/빌라", "다세대/빌라 명시")

    if re.search(r"근린주택", f"{header_blob} {title} {bigo_clean}"):
        return _out("근린주택", "근린주택", "주거용", "단독/다가구" if cur_ptype == "단독/다가구" else "단독주택", "근린주택 명시")

    if re.search(r"다가구주택|다가구", f"{header_blob} {title} {bigo_clean}"):
        return _out("다가구주택", "다가구주택", "주거용", "단독/다가구" if cur_ptype == "단독/다가구" else "단독주택", "다가구주택 명시")

    if re.search(r"단독주택|전원주택|단독", f"{header_blob} {title}") or cur_ptype == "단독주택":
        return _out("단독주택", "단독주택", "주거용", "단독주택", "단독주택 명시")

    if cur_ptype == "단독/다가구":
        return _out("단독주택", "단독/다가구주택", "주거용", "단독/다가구", "기존 단독/다가구 분류")

    # 10. Onbid "주거용건물 기타주거용건물" — factually residential! Distinguish strata unit vs single house
    if "기타주거용건물" in yj or ("주거용건물" in yj and cur_ptype in ("부동산", "기타", "주택", "")):
        if is_strata:
            return _out(
                "다세대주택(빌라)",
                "공동주택(기타주거용)",
                "주거용",
                "다세대/빌라",
                "온비드 주거용건물 구분호실(층·호)",
            )
        return _out(
            "단독주택",
            "기타주거용건물(단독)",
            "주거용",
            "단독주택",
            "온비드 주거용건물 비구분 단독",
        )

    # 11. Explicit Special Purpose Facilities (노유자시설, 교육연구시설, 종교시설, 의료시설, 동·식물관련시설)
    for pat, det_name, sub_name in (
        (r"노유자시설|보육시설|요양원|어린이집|유치원", "노유자시설", "노유자/보육·요양시설"),
        (r"교육연구시설|학원|학교시설", "교육연구시설", "교육연구시설"),
        (r"종교시설|교회|성당|사찰", "종교시설", "종교시설"),
        (r"의료시설|요양병원|병원", "의료시설", "의료시설"),
        (r"동[,·\s]*식물관련시설|동물및식물관련시설|축사|돈사|우사|계사", "동·식물관련시설", "동·식물관련시설"),
        (r"운동시설|체육시설", "운동시설", "운동/체육시설"),
        (r"기숙사", "기숙사", "기숙사"),
    ):
        if re.search(pat, f"{header_blob} {title}") or re.search(
            rf"(?:건축물대장|공부상|용도는)[^\n.]{{0,20}}(?:{pat})",
            bigo_clean,
        ):
            return _out(det_name, sub_name, "특수시설", cur_ptype or "기타", f"특수용도 명시({det_name})")

    # 12. Pure Land / 지목-driven classification (임야, 농지(전), 농지(답), 과수원, 대지, 잡종지, 도로, etc.)
    is_land_like = (
        cur_ptype in ("토지", "농지", "임야", "대지", "기타", "부동산", "")
        and (bldg_m2 <= 0 or cur_ptype in ("토지", "농지", "임야", "대지"))
    )
    if jimok and (is_land_like or "토지" in yj or "[토지" in ny):
        if jimok == "임야":
            return _out("임야", "", "토지/임야", "임야", "지목 임야 명시")
        if jimok == "전":
            return _out("농지(전)", "", "농지", "농지", "지목 전 명시")
        if jimok == "답":
            return _out("농지(답)", "", "농지", "농지", "지목 답 명시")
        if jimok == "과수원":
            return _out("과수원", "", "농지", "농지", "지목 과수원 명시")
        if jimok == "대지":
            return _out("대지", "", "토지", "대지", "지목 대(대지) 명시")
        if jimok == "공장용지":
            return _out("공장용지", "", "공업/물류용", "공장/창고", "지목 공장용지 명시")
        if jimok == "창고용지":
            return _out("창고용지", "", "공업/물류용", "공장/창고", "지목 창고용지 명시")
        if jimok == "잡종지":
            return _out("잡종지", "", "토지", "토지", "지목 잡종지 명시")
        if jimok == "도로":
            return _out("도로", "", "토지", "토지", "지목 도로 명시")
        if jimok == "목장용지":
            return _out("목장용지", "", "토지", "토지", "지목 목장용지 명시")
        return _out(jimok, "", "토지", "토지", f"지목 {jimok} 명시")

    # 13. Fallback for existing concrete property_type (근린상가, 공장/창고, 오피스텔, 농지, 임야, 토지)
    if cur_ptype == "근린상가":
        return _out("근린상가", "근린생활시설/상가", "상업/업무용", "근린상가", "기존 근린상가 분류")
    if cur_ptype == "공장/창고":
        return _out("공장/창고", "공장/창고", "공업/물류용", "공장/창고", "기존 공장/창고 분류")
    if cur_ptype == "오피스텔":
        return _out("오피스텔", "오피스텔", "주거/업무용", "오피스텔", "기존 오피스텔 분류")
    if cur_ptype == "농지":
        return _out("농지", "", "농지", "농지", "기존 농지 분류")
    if cur_ptype == "임야":
        return _out("임야", "", "토지/임야", "임야", "기존 임야 분류")
    if cur_ptype == "토지":
        return _out("토지", "", "토지", "토지", "지목 미기재 토지")

    # 14. Bankruptcy asset without concrete building/land cue
    if is_bankruptcy:
        return _out("파산재산", "파산관재인 매각", "파산재산", cur_ptype or "부동산", "법원 회생·파산 자산공고")

    # 15. Onbid 용도복합용건물 without specific sub-usage
    if "용도복합용건물" in yj:
        return _out("복합용건물", "용도복합용건물", "상업/업무용", "근린상가" if is_strata else cur_ptype, "온비드 용도복합용건물 명시")

    # 16. Genuinely unspecified court '기타' / '부동산' — honest, ZERO fabrication!
    if "[집합건물" in ny:
        return _out("집합건물(용도 미기재)", "집합건물", "기타", cur_ptype or "기타", "")
    if "[건물" in ny or bldg_m2 > 0:
        return _out("일반건물(용도 미기재)", "일반건물", "기타", cur_ptype or "기타", "")
    if land_m2 > 0:
        return _out("토지(지목 미기재)", "", "토지", cur_ptype or "토지", "")
    return _out(cur_ptype or "부동산(용도 미기재)", "", "기타", cur_ptype or "기타", "")


def _get_connection(db_path: str | Path | None = None) -> sqlite3.Connection:
    try:
        from backend.database import _connect

        return _connect(db_path)
    except Exception:
        target = Path(db_path) if db_path else (Path(__file__).resolve().parent.parent / "data" / "auction_signal.db")
        conn = sqlite3.connect(str(target))
        conn.row_factory = sqlite3.Row
        return conn


def backfill_vague_property_types(
    db_path: str | Path | None = None,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Inspect active vague rows ('기타', '부동산', '토지', '주택', + misclassified 도시형생활주택)
    and update property_type in SQLite ONLY when raw_text/title factually reveals a concrete type.
    """
    today_iso = datetime.now().strftime("%Y-%m-%d")
    now_ymdh = datetime.now().strftime("%Y-%m-%d %H:%M")

    active_where = (
        "(asset_category IS NULL OR asset_category = '' OR asset_category = '부동산') "
        "AND status NOT LIKE '%낙찰%' AND status NOT LIKE '%종결%' AND status NOT LIKE '%취하%' "
        "AND status NOT LIKE '%마감%' AND status NOT LIKE '%목록제외%' AND status NOT LIKE '%기일경과%' "
        "AND status NOT LIKE '%취소%' AND status NOT LIKE '%정지%' AND status NOT LIKE '%종료%' "
        "AND status NOT LIKE '%개찰%' AND status NOT LIKE '%매각%' "
        "AND (sale_date = '' OR sale_date IS NULL OR sale_date >= ?) "
        "AND (bid_close_at = '' OR bid_close_at IS NULL OR SUBSTR(bid_close_at, 1, 16) >= ?)"
    )

    conn = _get_connection(db_path)
    try:
        before_rows = conn.execute(
            f"SELECT property_type, COUNT(*) AS cnt FROM properties "
            f"WHERE {active_where} "
            f"  AND property_type IN ('기타', '부동산', '토지', '주택', '단독/다가구') "
            f"GROUP BY property_type",
            (today_iso, now_ymdh),
        ).fetchall()
        before_counts = {str(r["property_type"]): int(r["cnt"]) for r in before_rows}

        target_rows = conn.execute(
            f"""
            SELECT id, case_number, source, title, address, property_type,
                   land_area_m2, building_area_m2, raw_text
              FROM properties
             WHERE {active_where}
               AND (
                   property_type IN ('기타', '부동산', '토지', '주택')
                   OR (property_type = '단독/다가구' AND (raw_text LIKE '%도시형생활주택%' OR raw_text LIKE '%도시생활주택%'))
               )
            """,
            (today_iso, now_ymdh),
        ).fetchall()

        transitions: Counter[str] = Counter()
        updates: list[tuple[str, int]] = []
        samples: list[dict[str, Any]] = []
        skipped_ambiguous = 0

        for row in target_rows:
            prop = dict(row)
            old_pt = str(prop.get("property_type") or "").strip()
            spec = resolve_property_spec(prop)
            new_pt = str(spec.get("canonical_property_type") or "").strip()
            evidence = str(spec.get("evidence") or "").strip()

            # Strictly require concrete factual evidence & an allowed canonical DB type
            if (
                not evidence
                or new_pt not in _BACKFILL_ALLOWED_DB_TYPES
                or new_pt == old_pt
            ):
                skipped_ambiguous += 1
                continue

            updates.append((new_pt, int(prop["id"])))
            transitions[f"{old_pt} -> {new_pt}"] += 1
            if len(samples) < 25:
                samples.append(
                    {
                        "id": int(prop["id"]),
                        "case_number": str(prop.get("case_number") or ""),
                        "old_type": old_pt,
                        "new_type": new_pt,
                        "detailed_type": spec["detailed_type"],
                        "jimok": spec["jimok"],
                        "building_subtype": spec["building_subtype"],
                        "evidence": evidence,
                    }
                )

        if not dry_run and updates:
            conn.executemany(
                "UPDATE properties SET property_type = ? WHERE id = ?",
                updates,
            )
            conn.commit()

        after_rows = conn.execute(
            f"SELECT property_type, COUNT(*) AS cnt FROM properties "
            f"WHERE {active_where} "
            f"GROUP BY property_type ORDER BY cnt DESC",
            (today_iso, now_ymdh),
        ).fetchall()
        after_all_counts = {str(r["property_type"]): int(r["cnt"]) for r in after_rows}

        return {
            "ok": True,
            "dry_run": dry_run,
            "inspected": len(target_rows),
            "updated": len(updates),
            "skipped_ambiguous": skipped_ambiguous,
            "transitions": dict(transitions.most_common()),
            "before_vague_counts": before_counts,
            "after_all_active_counts": after_all_counts,
            "samples": samples,
        }
    finally:
        conn.close()
