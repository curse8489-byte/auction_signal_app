"""Multi-Provider Free AI Deep Rights Analyst (Gemini 3 Flash -> Gemini 3.1 Flash Lite -> Cohere -> SiliconFlow -> Rule Fallback).

Uses the user's local .env keys with automatic model & key rotation AND injects live VWorld
adjacent-parcel legal road audit data (`road_legal_audit`) so every single property receives
a pro-investor-grade legal & physical risk dossier in crisp Korean.
"""
from __future__ import annotations

import os
import re
from typing import Any

import requests

_TIMEOUT = 35
_GEMINI_MODELS = (
    "gemini-3-flash-preview",
    "gemini-3.1-flash-lite",
    "gemini-flash-lite-latest",
)
_GEMINI_MODEL_LABELS = {
    "gemini-3-flash-preview": "Google Gemini 3 Flash",
    "gemini-3.1-flash-lite": "Google Gemini 3.1 Flash Lite",
    "gemini-flash-lite-latest": "Google Gemini Flash Lite",
}


def _get_keys(env_multi: str, env_single: str = "") -> list[str]:
    raw = os.getenv(env_multi, "") or (os.getenv(env_single, "") if env_single else "")
    return [k.strip() for k in raw.split(",") if k.strip()]


def _clean_occupancy_note(raw_note: str) -> str:
    s = re.sub(r"\s+", " ", str(raw_note or "")).strip()
    if not s:
        return "미확인 (현장 점유·임대차 직접 확인 필요)"
    if re.fullmatch(r"번호\s*소재지\s*임대차관계(?:\s*조사서)?", s) or s.startswith("번호 소재지 임대차관계"):
        return "현황조사서상 등록 임차내역 미기재 (현장 점유·무단점유·임대차 직접 확인 필요)"
    return s


def _format_road_audit_block(road_audit: dict[str, Any] | None) -> str:
    if not road_audit or not road_audit.get("ok"):
        return "인접 필지 도로 실조회 데이터 없음 (토지이음·지적도 직접 확인 필요)"

    lc = road_audit.get("subject_land_char") or {}
    pos = road_audit.get("subject_possession") or {}
    lu = road_audit.get("subject_land_use") or []
    neighbors = road_audit.get("adjacent_parcels") or []
    warns = road_audit.get("warnings") or []

    lines: list[str] = [
        f"- 법적 접도 판정: [{road_audit.get('verdict')}] {road_audit.get('verdict_label')}",
        f"- 판정 요약: {road_audit.get('summary')}",
        (
            f"- 본건 토지특성(VWorld 공식): 지목={lc.get('jimok') or '-'} / 용도지역={lc.get('prpos_area') or '-'} "
            f"/ 도로접면={lc.get('road_side') or '-'} / 지형={lc.get('terrain_height') or '-'}·{lc.get('terrain_shape') or '-'} "
            f"/ 이용상황={lc.get('land_use_status') or '-'} / 공시지가={int(lc.get('official_price_m2') or 0):,}원/㎡ ({lc.get('stdr_year') or '-'}년)"
        ),
        f"- 본건 소유구분: {pos.get('owner_type') or '-'} (공유인수 {pos.get('co_owners', 0)}명, 거주지 {pos.get('owner_residence') or '-'})",
    ]
    if lc.get("past_blind_years"):
        lines.append(f"- 과거 맹지 이력: {', '.join(lc['past_blind_years'])}년 토지특성표에서 '맹지'로 기록됨")
    if lu:
        lines.append(f"- 토지이용계획 구역: {', '.join(lu[:8])}")
    if warns:
        lines.append("- 자동 포착 경고:")
        for w in warns:
            lines.append(f"  * {w}")

    lines.append(
        f"- 직접 맞닿은 인접 필지 실조회 (총 {len(neighbors)}필지 중 국·공유 공도 {road_audit.get('public_road_count', 0)}필지 / "
        f"사유지 도로 {road_audit.get('private_road_count', 0)}필지 / 세장형 사유지 비도로 의심 {road_audit.get('strip_candidate_count', 0)}필지):"
    )
    for nb in neighbors[:10]:
        flag = ""
        if nb.get("is_road_jimok") and nb.get("is_public_owner"):
            flag = " [국·공유 공도]"
        elif nb.get("is_road_jimok"):
            flag = " [사유지 도로]"
        elif nb.get("is_road_strip_candidate"):
            flag = f" [⚠ 도로형태 세장형 사유지 — 폭 약 {nb.get('width_m')}m, 길이 약 {nb.get('length_m')}m]"
        lines.append(
            f"  * {nb.get('jibun')} | 지목:{nb.get('jimok')} | 소유:{nb.get('owner_type')} "
            f"| 거리:{nb.get('distance_m')}m | 공시지가:{int(nb.get('official_price_m2') or 0):,}원/㎡{flag}"
        )
    return "\n".join(lines)


def _build_legal_context_block(prop: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Assemble matched Supreme Court precedents, 시·군·구 ordinance, slope limit, registry risks, and optional live law.go.kr results."""
    from backend.law_api import fetch_live_law_context
    from backend.legal_kb import build_ordinance_link, get_precedents_for_signals

    region = str(prop.get("region") or "")
    ptype = str(prop.get("property_type") or "")
    address = str(prop.get("address") or "")
    special_rights = list(prop.get("special_rights") or [])

    # 1. Precise 시·군·구 ordinance link
    ord_query, ord_url = build_ordinance_link(region, ptype, address=address)

    # 2. Municipal urban-planning ordinance slope limit (if available)
    slope_info = ""
    slope_limit_deg = None
    try:
        from backend.terrain_permit import get_ordinance_slope_limit

        s_res = get_ordinance_slope_limit(address or region)
        if isinstance(s_res, dict) and s_res.get("limit_deg"):
            slope_limit_deg = s_res.get("limit_deg")
            slope_info = (
                f"{s_res.get('municipality') or ord_query} 개발행위허가 경사도 상한: "
                f"{slope_limit_deg}° ({s_res.get('source_label') or '도시계획조례'})"
            )
    except Exception:
        pass

    # 3. Matched Supreme Court precedents (from prop or freshly matched from legal_kb)
    precs = list(prop.get("precedents") or [])
    if not precs and special_rights:
        try:
            precs = get_precedents_for_signals(special_rights, [])
        except Exception:
            precs = []

    # 4. Registry analysis assumed/extinguished entries
    reg = prop.get("registry_analysis") or {}
    reg_entries = [e for e in (reg.get("entries") or []) if isinstance(e, dict)]
    assumed_entries = [e for e in reg_entries if e.get("status") == "인수위험"]

    # 5. Optional live law.go.kr DRF API lookup (active when LAW_API_OC is configured)
    live_law = fetch_live_law_context(prop, ordinance_query=ord_query)

    # 6. Distilled practical auction/공매 master KB (2,102 refined cases — balanced profit + trap)
    galmaegi_block = ""
    galmaegi_meta: dict[str, Any] = {"galmaegi_cases_used": 0, "galmaegi_categories": []}
    try:
        from backend.galmaegi_kb import format_galmaegi_prompt_block

        galmaegi_block, galmaegi_meta = format_galmaegi_prompt_block(prop, limit=4)
    except Exception:
        pass

    lines: list[str] = [
        f"- 관할 시·군·구 적용 조례: {ord_query} ({ord_url})",
    ]
    if slope_info:
        lines.append(f"- 지자체 경사도 조례 기준: {slope_info}")
    if prop.get("prpos_area") or prop.get("land_use_zones"):
        lu_str = ", ".join(prop.get("land_use_zones") or []) if isinstance(prop.get("land_use_zones"), list) else str(prop.get("land_use_zones") or "")
        lines.append(f"- 용도지역·지구: {prop.get('prpos_area') or '-'} / {lu_str[:160] or '-'}")

    if precs:
        lines.append(f"- 매칭 대법원 판례 ({len(precs)}건 — 분석 시 사건번호와 법리를 반드시 인용):")
        for p in precs[:5]:
            if isinstance(p, dict):
                lines.append(
                    f"  * [{p.get('case_no') or '-'}] {p.get('title') or ''} — {str(p.get('point') or '')[:220]}"
                )
    else:
        lines.append("- 매칭 대법원 판례: 특수권리 태그 미탐지 (일반 경매 민사집행법·임대차보호법 기준 적용)")

    if assumed_entries:
        lines.append(f"- 등기부등본 인수위험 권리 ({len(assumed_entries)}건):")
        for ent in assumed_entries[:6]:
            lines.append(
                f"  * {ent.get('section') or ''} {ent.get('date') or ''} {ent.get('right') or ''} "
                f"({ent.get('amount') or ''}) — {ent.get('reason') or '인수주의'}"
            )

    if live_law.get("live_connected"):
        if live_law.get("ordinances"):
            lines.append("- 법제처 실시간 조회 조례:")
            for o in live_law["ordinances"][:3]:
                lines.append(f"  * {o.get('name')} ({o.get('org')}, 시행 {o.get('effective_date')})")
        if live_law.get("precedents"):
            lines.append("- 법제처 실시간 조회 판례:")
            for lp in live_law["precedents"][:3]:
                lines.append(f"  * [{lp.get('case_no')}] {lp.get('title')} ({lp.get('court')} {lp.get('date')})")

    if galmaegi_block:
        lines.append("\n[실전 경공매 해결 전략 & 주의 기준]")
        lines.append(galmaegi_block)

    meta = {
        "ordinance_query": ord_query,
        "ordinance_url": ord_url,
        "slope_limit_deg": slope_limit_deg,
        "precedent_count": len(precs),
        "assumed_right_count": len(assumed_entries),
        "live_law_connected": bool(live_law.get("live_connected")),
        "live_law_reason": str(live_law.get("reason") or ""),
        "playbook_rules_used": int(galmaegi_meta.get("playbook_rules_used") or 0),
        "playbook_categories": galmaegi_meta.get("playbook_categories") or [],
    }
    return "\n".join(lines), meta


def _build_prompt(
    prop: dict[str, Any],
    road_audit: dict[str, Any] | None = None,
    legal_context_block: str = "",
) -> str:
    reg = prop.get("registry_analysis") or {}
    base = reg.get("base_right") or {}
    docs = prop.get("documents") or []
    has_reg_doc = any(isinstance(d, dict) and d.get("doc_type") == "등기부등본" for d in docs)
    has_spec_doc = any(
        isinstance(d, dict) and d.get("doc_type") in ("매각물건명세서", "재산명세서", "공매재산명세서")
        for d in docs
    )
    has_appraisal_doc = any(isinstance(d, dict) and d.get("doc_type") == "감정평가서" for d in docs)
    has_status_doc = any(isinstance(d, dict) and d.get("doc_type") == "현황조사서" for d in docs)

    reg_line = (
        f"확보됨 (말소기준: {base.get('date', '-')} {base.get('right', '-')} / 인수위험 {reg.get('assumed_count', 0)}건)"
        if has_reg_doc
        else "미등록 (말소기준권리·갑구/을구 인수권리 확인 불가)"
    )
    spec_line = "확보됨" if has_spec_doc else "미등록"
    appr_line = "확보됨" if has_appraisal_doc else "미등록"
    stat_line = "확보됨" if has_status_doc else "미등록"

    clean_raw = re.sub(r"<!--.*?-->", "", str(prop.get("raw_text") or ""), flags=re.DOTALL).strip()
    appraisal = int(prop.get("appraisal_price") or 0)
    min_p = int(prop.get("min_price") or 0)
    ratio = round((min_p / appraisal) * 100, 1) if appraisal > 0 else 0.0
    occ_note = _clean_occupancy_note(str(prop.get("occupancy_note") or ""))

    deposit_rate = int(prop.get("deposit_rate") or 10)
    if re.search(r"매수신청보증금.{0,18}(?:2할|20%)", clean_raw):
        deposit_rate = 20
    elif re.search(r"매수신청보증금.{0,18}(?:3할|30%)", clean_raw):
        deposit_rate = 30

    road_audit_block = _format_road_audit_block(road_audit)
    signal_reasons = [str(r).strip() for r in (prop.get("signal_reasons") or []) if str(r).strip()]
    reasons_block = "\n".join(f"  * {r}" for r in signal_reasons[:6]) if signal_reasons else "  * (1차 규칙 특이근거 없음)"

    return (
        "당신은 대한민국 최상위 부동산 경매·공매 실전 권리분석 및 토지개발 리스크 전문가입니다.\n"
        "[절대 원칙 — 환각 0건 & 판례·조례 근거 필수 인용]\n"
        "1. 제공된 원문 및 VWorld 공공데이터 실조회 결과에 없는 권리(예: 유치권 신고가 없는데 유치권 운운)는 절대 지어내지 마세요.\n"
        "2. 아래 [적용 대법원 판례·시군구 조례·등기부 근거]에 제시된 대법원 판례 사건번호와 관할 시·군·구 조례·경사도 기준을 반드시 인용해 구체적인 공략 논리(말소·인수·협상·인허가 가능성)를 제시하세요.\n"
        "3. 반대로 원문 비고나 VWorld 인접필지 실조회에 드러난 치명적 함정(타인 사유지 임야 위 현황도로/사실상 맹지, 산지전용허가 실효 및 복구의무, 분묘 수기 및 지적경계 불분명, 보증금 2할 대금미납 재매각, 일괄매각 도로 포함 여부 등)은 단 하나도 누락하지 말고 실무 변호사·시행사 수준으로 날카롭게 파고들어 분석하세요.\n"
        "4. VWorld 토지특성상 '세로한면(가)'이라도 인접 필지에 국·공유지 법정도로(지목 '도로')가 0건이고 주변이 타인 사유지 '임야'라면, 건축법상 도로가 아닌 '사실상 맹지(사유지 현황도로)' 위험을 최우선 경고하세요.\n"
        "5. 미확보 서류(등기부등본·매각물건명세서·감정평가서)로 아직 확인할 수 없는 부분은 '미확인 리스크'로 명확히 분리하세요.\n\n"
        f"[물건 기본 정보]\n"
        f"- 사건/물건번호: {prop.get('case_number')}\n"
        f"- 출처/기관: {prop.get('source')} / {prop.get('court_name') or '-'}\n"
        f"- 물건종류: {prop.get('property_type')} / 주소: {prop.get('address')} (PNU: {prop.get('pnu') or '-'})\n"
        f"- 감정가: {appraisal:,}원 / 최저가: {min_p:,}원 (최저가율 {ratio}%) / 유찰: {prop.get('fail_count', 0)}회\n"
        f"- 매각기일: {prop.get('sale_date') or '-'} / 입찰보증금: {deposit_rate}%\n"
        f"- 면적: 토지 {prop.get('land_area_m2', 0)}㎡ / 건물 {prop.get('building_area_m2', 0)}㎡\n"
        f"- 특수권리 태그: {', '.join(prop.get('special_rights') or []) or '특이태그 없음'}\n"
        f"- 1차 규칙 시그널: {prop.get('signal_grade')}등급 ({prop.get('signal_score')}점) — {prop.get('signal_summary')}\n"
        f"- 1차 포착 근거:\n{reasons_block}\n"
        f"- 서류 확보 현황: 등기부등본({reg_line}) | 매각물건명세서({spec_line}) | 감정평가서({appr_line}) | 현황조사서({stat_line})\n"
        f"- 점유/명도 현황: {occ_note}\n\n"
        f"[적용 대법원 판례·시군구 조례·등기부 근거]\n"
        f"{legal_context_block or '- 추가 법률 컨텍스트 없음'}\n\n"
        f"[VWorld 무료 공공데이터 인접필지·도로 법적 실조회 결과]\n"
        f"{road_audit_block}\n\n"
        f"[법원/공매 원문·비고·회차 내역 전문]\n"
        f"{clean_raw[:4500]}\n\n"
        "위 실제 데이터와 판례·조례만 근거로 아래 5개 섹션으로 구체적이고 실전적인 분석 리포트를 작성하세요 (구체적 지번·금액·판례번호·시군구 조례 기준 포함, 뻔한 원론 금지):\n"
        "1. [한 줄 최종 판정 & 위험도] (추천 / 조건부 검토 / 고위험 보류 중 택1 + 핵심 이유 2줄)\n"
        "2. [판례·시군구 조례 기반 권리 공략 전략] (매칭된 대법원 판례 사건번호를 인용한 특수권리 깨기/인수 방어 논리 + 관할 시·군·구 도시계획/건축 조례 및 경사도 상한 기준 적용)\n"
        "3. [도로·접도 법적 실체 및 숨은 함정 해독] (국·공유 공도 vs 타인 사유지 현황도로, 인접 필지 지번·지목·소유구분, 산지전용·분묘·보증금 20% 재매각 등 원문 비고 리스크 전수 해석)\n"
        "4. [등기·명도·미확인 서류 리스크 분리] (확인된 사실과 서류 미확보로 확인 불가한 리스크를 명확히 구분)\n"
        "5. [실전 입찰가·협상 전략 & 관할 시군구청·현장 임장 체크리스트 4가지] (예상 추가비용 항목별 차감 구조 + 건축과·산림과·도로과/현장 확인 핵심 질문 4가지)\n"
    )


def _call_gemini(prompt: str, keys: list[str]) -> tuple[str, str] | None:
    """Try live 2026 Gemini 3 Flash / 3.1 Flash Lite across all configured user keys."""
    for model in _GEMINI_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        label = _GEMINI_MODEL_LABELS.get(model, f"Google {model}")
        for key in keys:
            try:
                resp = requests.post(
                    url,
                    params={"key": key},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {
                            "temperature": 0.25,
                            "maxOutputTokens": 8192,
                        },
                    },
                    timeout=_TIMEOUT,
                )
                if resp.status_code == 200:
                    cands = resp.json().get("candidates") or []
                    if cands:
                        parts = cands[0].get("content", {}).get("parts") or []
                        text = "\n".join(
                            p.get("text", "")
                            for p in parts
                            if isinstance(p, dict) and not p.get("thought")
                        ).strip()
                        if text:
                            return text, label
                elif resp.status_code == 404:
                    break  # model unavailable; move to next model
            except Exception:
                continue
    return None


def _call_cohere(prompt: str, keys: list[str]) -> tuple[str, str] | None:
    for key in keys:
        try:
            resp = requests.post(
                "https://api.cohere.com/v2/chat",
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": "command-r-plus-08-2024",
                    "messages": [{"role": "user", "content": prompt}],
                },
                timeout=_TIMEOUT,
            )
            if resp.status_code == 200:
                content = resp.json().get("message", {}).get("content", [])
                text = "\n".join(c.get("text", "") for c in content if isinstance(c, dict)).strip()
                if text:
                    return text, "Cohere (Command R+)"
        except Exception:
            continue
    return None


def _call_siliconflow(prompt: str, keys: list[str]) -> tuple[str, str] | None:
    for base in ("https://api.siliconflow.com/v1", "https://api.siliconflow.cn/v1"):
        for key in keys:
            try:
                resp = requests.post(
                    f"{base}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": "Qwen/Qwen2.5-7B-Instruct",
                        "messages": [
                            {
                                "role": "system",
                                "content": "대한민국 부동산 경공매 실전 권리분석 전문가입니다. 제공된 원문과 VWorld 인접필지 실조회 데이터만 근거로 사실과 미확인 서류를 엄격히 분리해 답변하세요.",
                            },
                            {"role": "user", "content": prompt},
                        ],
                        "temperature": 0.25,
                        "max_tokens": 1400,
                    },
                    timeout=_TIMEOUT,
                )
                if resp.status_code == 200:
                    text = resp.json()["choices"][0]["message"]["content"].strip()
                    if text:
                        return text, "SiliconFlow (Qwen2.5-7B)"
                elif resp.status_code in (401, 402):
                    continue
            except Exception:
                continue
    return None


def _rule_fallback_report(
    prop: dict[str, Any],
    road_audit: dict[str, Any] | None = None,
    legal_context_block: str = "",
) -> str:
    appraisal = int(prop.get("appraisal_price") or 0)
    min_p = int(prop.get("min_price") or 0)
    ratio = round((min_p / appraisal) * 100, 1) if appraisal > 0 else 0
    grade = prop.get("signal_grade", "B")
    verdict = "우선 검토 추천" if grade == "A" else ("현장 확인 후 조건부 검토" if grade == "B" else "고위험 · 보류 권장")
    reasons = prop.get("signal_reasons") or ["서류 및 현황 추가 확인 필요"]
    checklist = [c.get("text", "") for c in (prop.get("checklist") or [])]
    occ_note = _clean_occupancy_note(str(prop.get("occupancy_note") or ""))
    road_line = (
        f"- VWorld 인접필지 실조회 판정: {road_audit.get('verdict_label')}\n- {road_audit.get('summary')}"
        if road_audit and road_audit.get("ok")
        else f"- 도로접면 표시: {prop.get('road_status') or '정보 미기재'} ({prop.get('road_side_raw') or '-'})"
    )
    legal_section = legal_context_block or "- 매칭된 판례·조례 정보 없음"
    return (
        f"1. [한 줄 최종 판정] {verdict} — 감정가 대비 최저가율 {ratio}% (공략 {grade}등급)\n\n"
        f"2. [적용 대법원 판례 · 시군구 조례 근거]\n{legal_section}\n\n"
        f"3. [도로·접도 법적 실체 점검]\n{road_line}\n\n"
        "4. [핵심 리스크·확인 포인트]\n"
        + "\n".join(f"- {r}" for r in reasons[:5])
        + "\n\n5. [추천 입찰 전략 및 임장·관청 체크]\n"
        f"- 현재 최저가 {min_p:,}원 기준, 취득세(약 4.6%)·도로 확보/사용료·분묘·복구비·명도비를 차감한 순마진을 보수적으로 산정하세요.\n"
        f"- 점유/명도 현황: {occ_note}\n"
        + "\n".join(f"- {c}" for c in checklist[:4])
    )


def generate_ai_report(
    prop: dict[str, Any],
    *,
    vworld_key: str = "",
    road_audit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate a deep Korean rights & land-road audit report using live free AI keys + precedent/ordinance context."""
    effective_audit = road_audit
    vw = (vworld_key or os.getenv("VWORLD_API_KEY", "")).strip()
    if effective_audit is None and vw and str(prop.get("property_type") or "") in ("임야", "토지", "농지"):
        try:
            from backend.land_road_verifier import audit_land_road_legality

            effective_audit = audit_land_road_legality(prop, vw)
        except Exception:
            effective_audit = None

    legal_block, law_meta = _build_legal_context_block(prop)
    prompt = _build_prompt(prop, road_audit=effective_audit, legal_context_block=legal_block)

    # Priority: Google Gemini 3 (5 live free keys) -> Cohere -> SiliconFlow (.com) -> Rule fallback
    gm_keys = _get_keys("GEMINI_API_KEYS", "GEMINI_API_KEY")
    if gm_keys:
        res = _call_gemini(prompt, gm_keys)
        if res:
            return {
                "ok": True,
                "live_ai": True,
                "provider": res[1],
                "report": res[0],
                "road_legal_audit": effective_audit,
                "law_context": law_meta,
            }

    co_keys = _get_keys("COHERE_API_KEYS", "COHERE_API_KEY")
    if co_keys:
        res = _call_cohere(prompt, co_keys)
        if res:
            return {
                "ok": True,
                "live_ai": True,
                "provider": res[1],
                "report": res[0],
                "road_legal_audit": effective_audit,
                "law_context": law_meta,
            }

    sf_keys = _get_keys("SILICONFLOW_API_KEYS", "SILICONFLOW_API_KEY")
    if sf_keys:
        res = _call_siliconflow(prompt, sf_keys)
        if res:
            return {
                "ok": True,
                "live_ai": True,
                "provider": res[1],
                "report": res[0],
                "road_legal_audit": effective_audit,
                "law_context": law_meta,
            }

    return {
        "ok": True,
        "live_ai": False,
        "provider": "로컬 정밀 규칙 엔진 (판례·조례 주입 폴백)",
        "report": _rule_fallback_report(prop, road_audit=effective_audit, legal_context_block=legal_block),
        "road_legal_audit": effective_audit,
        "law_context": law_meta,
    }
