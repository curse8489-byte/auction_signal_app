"""Distilled Practical Auction & Onbid Tactical Playbook (실전 권리 공략 · 해결 & 주의 가이드).

All raw source materials are distilled into clean, neutral, self-contained Korean auction tactics
(해결 방법 + 핵심 주의사항) with ZERO third-party names, lecture titles, video references, or external links.
"""

from __future__ import annotations

import glob
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from backend.config import APP_ROOT, DATA_DIR

GALMAEGI_SRC_DIR = APP_ROOT / "갈매기"
GALMAEGI_DB_PATH = DATA_DIR / "galmaegi_kb.sqlite"

# Clean, neutral, actionable tactical guides distilled from 2,102 practical cases (15 categories)
# Each entry provides: kind ("주의·함정" | "해결·공략"), title (concise tactic), summary (actionable rule)
DISTILLED_TACTICS: dict[str, list[dict[str, str]]] = {
    "유치권": [
        {
            "kind": "주의·함정",
            "title": "말소기준권리 이후에도 소멸하지 않는 인수 리스크 점검",
            "summary": "적법하게 성립된 유치권(압류 전 점유 개시 + 목적물과의 견련관계 + 변제기 도래)은 말소기준권리보다 후순위여도 매각으로 소멸하지 않습니다. 단순 현수막이 아닌 실제 상주·관리 여부, 공사계약서·세금계산서·금융거래 내역 실존 여부를 반드시 검증해야 합니다.",
        },
        {
            "kind": "해결·공략",
            "title": "압류 후 점유·점유 상실·허위 신고 깨기 전략",
            "summary": "경매개시결정 기입등기(압류) 이후 점유를 시작했거나, 현황조사서상 '폐문부재·점유자 미상'으로 계속 점유가 끊긴 경우 대항력을 부정할 수 있습니다. 유치권 신고 물건은 경쟁률이 크게 낮아지므로, 인도명령·유치권부존재확인소송과 적정 합의금(공사비 대비 소액)을 병행해 시세 대비 큰 안전마진을 확보합니다.",
        },
    ],
    "법정지상권": [
        {
            "kind": "주의·함정",
            "title": "토지·건물 소유자 동일 시점과 철거 불가 함정",
            "summary": "저당권 설정 당시 토지와 건물이 동일 소유자였고 경매로 소유자가 달라지면 법정지상권이 성립해 건물 철거가 불가능합니다. 미등기·무허가 건물이라도 성립할 수 있으므로, 반드시 근저당 설정일 기준 건축물대장·과세대장·항공사진으로 건물 존재 시점을 대조해야 합니다.",
        },
        {
            "kind": "해결·공략",
            "title": "지료 청구·지료 체납 소멸청구 및 건물주 협의 매각",
            "summary": "법정지상권이 성립하더라도 토지 낙찰자는 감정가 기준 연 5~7% 수준의 지료를 청구할 수 있으며, 지료를 2년 이상 연체하면 지상권 소멸청구 후 철거·매수 압박이 가능합니다. 토지 시세 대비 40~50% 이하 저가 낙찰 시 건물주에게 토지를 되팔거나 건물을 헐값에 매입하는 양방향 출구전략이 유효합니다.",
        },
    ],
    "공유지분": [
        {
            "kind": "주의·함정",
            "title": "공유자 우선매수신고 및 토지 지분 낙찰 시 건물 철거 한계",
            "summary": "일반 지분경매에서는 다른 공유자가 최고가로 우선매수신고를 행사해 입찰이 무산될 수 있으며(형식적경매인 공유물분할 경매는 원칙 제외), 토지 지분만 낙찰받아도 단독으로 지상 건물을 즉시 철거하기 어렵습니다. 공유자 수가 과도하게 많으면 협의·송달 비용과 기간이 길어집니다.",
        },
        {
            "kind": "해결·공략",
            "title": "지분 저가 낙찰 → 공유자 협의 매도 · 부당이득반환 · 공유물분할",
            "summary": "지분 물건은 일반 매수자가 꺼려 감정가 대비 30~50%대 저가 낙찰 기회가 많습니다. 낙찰 후 점유 중인 타 공유자에게 지분 비율만큼 임료(부당이득반환)를 청구하고, 협의 불발 시 공유물분할청구소송(현물분할 또는 대금분할 경매)을 통해 전체 매각 대금에서 시세 기준 배당을 받아 수익을 실현합니다.",
        },
    ],
    "선순위임차인": [
        {
            "kind": "주의·함정",
            "title": "배당요구 미제출·보증금 미배당분 전액 인수 및 HUG·보증보험 조건 확인",
            "summary": "말소기준권리보다 전입일이 빠른 선순위 임차인이 배당요구를 하지 않았거나 배당에서 전액 회수하지 못하면 잔여 보증금을 낙찰자가 전액 인수합니다. 주택도시보증공사(HUG)·보증보험 대위변제 물건은 대항력 포기 여부를 매각물건명세서에서 반드시 확인해야 합니다.",
        },
        {
            "kind": "해결·공략",
            "title": "전액 배당 소멸 · 무상거주확인서 · 가장임차인 검증 공략",
            "summary": "선순위 임차인이라도 배당요구 종기 내 배당요구를 했고 낙찰가에서 보증금이 전액 배당되면 인수 부담이 0원이 됩니다. 금융기관 대출 시 제출된 무상거주확인서 존재 여부, 임대차계약서·이체내역 부재(가장임차인) 여부를 열람해 허위 대항력을 걸러내면 고수익 기회가 열립니다.",
        },
    ],
    "선순위가등기": [
        {
            "kind": "주의·함정",
            "title": "소유권이전청구권 보전가등기 본등기 시 소유권 상실 위험",
            "summary": "말소기준권리보다 앞선 소유권이전청구권 보전가등기는 매각으로 소멸하지 않으며, 추후 본등기가 경료되면 낙찰자가 소유권을 잃고 배당금 회수도 극히 어려워집니다. 가등기 원인이 매매예약인지 담보인지 확인 없이 입찰하면 치명적입니다.",
        },
        {
            "kind": "해결·공략",
            "title": "담보가등기 배당요구 소멸 및 매매예약완결권 10년 제척기간 도과 확인",
            "summary": "채권신고·배당요구를 한 담보가등기는 저당권과 동일하게 매각으로 소멸합니다. 또한 보전가등기라도 매매예약일로부터 10년이 지나 제척기간이 도과했다면 가등기말소청구소송으로 말소할 수 있어, 등기원인 일자와 채권신고 여부를 정밀 확인해 공략합니다.",
        },
    ],
    "선순위가처분": [
        {
            "kind": "주의·함정",
            "title": "말소기준권리 이전 처분금지가처분 인수 및 본안소송 패소 리스크",
            "summary": "선순위 가처분권자가 본안소송에서 승소하면 낙찰자의 소유권 이전등기가 말소될 수 있습니다. 특히 토지 소유자가 건물 철거를 위해 걸어둔 후순위 가처분은 말소기준권리보다 늦어도 예외적으로 소멸하지 않으므로 피보전권리 확인이 필수입니다.",
        },
        {
            "kind": "해결·공략",
            "title": "본안소송 취하·패소 확정 및 3년 이상 방치 가처분 취소 전략",
            "summary": "법원 사건검색으로 가처분의 본안소송이 이미 패소·취하·화해 종결되었거나, 가처분 집행 후 3년간 본안소송을 제기하지 않은 경우 사정변경에 따른 가처분 취소 신청으로 말소할 수 있습니다.",
        },
    ],
    "대지권미등기·별도등기": [
        {
            "kind": "주의·함정",
            "title": "토지 별도등기 근저당·가압류 인수 폭탄 주의",
            "summary": "집합건물(빌라·아파트·상가) 등기부에 '토지 별도등기 있음'이 기재돼 있으면 토지 등기부를 반드시 별도 발급해야 합니다. 토지에 설정된 선순위 근저당·가압류가 말소되지 않고 인수되면 수천만 원 이상의 예기치 못한 추가 부담이 발생할 수 있습니다.",
        },
        {
            "kind": "해결·공략",
            "title": "분양대금 완납 확인 및 감정평가서 대지권 포함 여부 검증",
            "summary": "대지권 미등기라도 감정평가서에 토지(대지권) 가격이 포함되어 있고 원분양자가 분양대금을 완납했다면, 낙찰 후 절차적 등기만 정리해 온전한 권리를 취득할 수 있습니다. 토지 별도등기 근저당이 배당으로 전액 소멸하는지 배당표 시뮬레이션 후 저가 공략합니다.",
        },
    ],
    "위반건축물": [
        {
            "kind": "주의·함정",
            "title": "이행강제금 매년 반복 부과 및 경락잔금 대출 한도 축소",
            "summary": "건축물대장에 위반건축물로 등재되면 원상복구 전까지 이행강제금이 매년 반복 부과(영리·상습 시 가중)되며, 1금융권 주택담보·경락잔금 대출이 거절되거나 한도가 크게 줄어듭니다.",
        },
        {
            "kind": "해결·공략",
            "title": "경미한 증축 철거·양성화 가능성 및 자금 여력 기반 저가 낙찰",
            "summary": "베란다 확장·경량판넬 창고 등 원상복구 비용이 소액(수백만 원)이거나 건폐율·용적률 여유로 추인(양성화)이 가능한 물건은, 대출 제약 때문에 경쟁이 줄어든 틈을 타 현금·2금융 자금으로 저가 낙찰 후 원상복구하여 시세를 회복합니다.",
        },
    ],
    "농지·농취증": [
        {
            "kind": "주의·함정",
            "title": "농취증 미제출 시 매각불허가 및 입찰보증금 몰수(특별매각조건)",
            "summary": "지목이 전·답·과수원이거나 공부상 지목이 하천·임야라도 현황이 농지이면 농지취득자격증명(농취증)이 요구됩니다. 불법 건축물·무단 형질변경·묘지가 있으면 원상복구 전까지 농취증이 반려되어 보증금(10~20%)이 몰수될 수 있으므로 입찰 전 관할 읍·면·동 농지담당자 확인이 필수입니다.",
        },
        {
            "kind": "해결·공략",
            "title": "농취증 반려 통지서 활용 · 주말체험영농 · 농지연금 출구전략",
            "summary": "현황이 이미 도로·대지화되어 농지법상 농지가 아닌 경우 지자체의 '농지 아님(미발급/반려) 확인서'를 법원에 제출해 매각허가를 받을 수 있습니다. 정상 농지는 낙찰 후 2년 보유·영농 요건을 충족해 농촌체류형쉼터·주말농장 또는 농지연금으로 안정적 현금흐름을 설계합니다.",
        },
    ],
    "맹지·도로": [
        {
            "kind": "주의·함정",
            "title": "현황도로가 있어도 건축법상 도로가 아니면 건축 불가 · 도로 낙찰 지료 한계",
            "summary": "지적도상 도로와 접하지 않은 맹지는 현황상 진입로(폭 3m 등)가 있어도 타인 사유지·하천구역을 지나면 건축허가가 나지 않아 장기간 재산권 행사가 묶일 수 있습니다. 또한 도로 지목 토지를 낙찰받더라도 대법원 판례상 독점적·배타적 사용수익권이 제한되어 무리한 지료 청구는 어렵습니다.",
        },
        {
            "kind": "해결·공략",
            "title": "진입로 토지사용승낙·지분 매입 사전 타진 및 비건축 수익 출구 확보",
            "summary": "입찰 전 인접 필지 소유자를 확인해 폭 4m 도로지정(토지사용승낙서) 또는 일부 도로 매입 가능성을 먼저 타진해야 합니다. 건축이 어려운 맹지라도 국·공유지 인접 여부, 재개발·도로 수용 보상, 농지연금·임업/체험 등 비건축 수익 출구가 확실할 때만 감정가 50% 이하로 보수적 접근합니다.",
        },
    ],
    "분묘·제시외·수목": [
        {
            "kind": "주의·함정",
            "title": "2001년 이전 분묘기지권 성립 및 매각제외 제시외 건물·수목 권리 충돌",
            "summary": "2001년 1월 장사법 시행 이전 설치되어 20년간 평온·공연하게 점유한 분묘는 분묘기지권이 성립해 임의 이장이 불가합니다. 또한 매각물건명세서에 '수목·제시외 건물 매각 제외'가 적혀 있으면 낙찰자 소유가 아니므로 임의 훼손 시 손해배상 책임이 발생합니다.",
        },
        {
            "kind": "해결·공략",
            "title": "설치 시기(2001년 이후)·무연고 분묘 공고 개장 및 지료 청구",
            "summary": "2001년 이후 무단 설치된 분묘는 분묘기지권이 인정되지 않아 철거·이장을 청구할 수 있으며, 적법 분묘라도 지료 청구가 가능합니다. 관리되지 않은 무연고 분묘는 지자체 개장 허가·공고 절차를 거쳐 합법적으로 정리할 수 있으므로, 이장·정리 비용을 입찰가에서 선차감해 공략합니다.",
        },
    ],
    "공매·당해세·신탁": [
        {
            "kind": "주의·함정",
            "title": "공매 인도명령 불가(명도소송 필요) 및 당해세·신탁공매 우선순위 점검",
            "summary": "온비드 압류재산·신탁공매는 법원 경매와 달리 '인도명령' 제도가 없어 점유자가 버티면 명도소송(6개월~1년)을 거쳐야 합니다. 신탁공매는 1회차 예정가가 감정가보다 높게 책정되는 경우가 많고, 체납 관리비·임차인 인수 조건이 공고문 특약에 숨어 있어 공고문 정독이 필수입니다.",
        },
        {
            "kind": "해결·공략",
            "title": "경쟁 낮은 온비드 저평가 물건 선별 및 공실·협의 명도 전략",
            "summary": "온비드 공매는 일반 경매보다 입찰 경쟁이 적어 유찰 후 시세 대비 저평가 구간이 자주 발생합니다. 공실 물건이나 점유자가 명확한 물건을 우선 선별하고, 명도소송 비용·기간을 이사비 협의 자금으로 전환해 빠른 합의를 이끌어내면 높은 수익률을 확보할 수 있습니다.",
        },
    ],
    "명도·관리비·재매각": [
        {
            "kind": "주의·함정",
            "title": "공용부분 체납관리비(3년치) 인수 및 재매각 보증금 20~30% 상향",
            "summary": "대법원 판례상 전 소유자의 체납 관리비 중 '공용부분(소멸시효 3년 이내)'은 낙찰자가 인수해야 하므로 입찰 전 관리사무소에서 미납액을 반드시 확인해야 합니다. 전 낙찰자의 대금 미납으로 인한 재매각 물건은 입찰보증금이 20~30%로 상향되며, 미납 사유(숨은 하자 vs 단순 자금부족)를 반드시 구분해야 합니다.",
        },
        {
            "kind": "해결·공략",
            "title": "잔금 납부 즉시 인도명령·점유이전금지가처분 신청과 합리적 이사비 협의",
            "summary": "잔금 납부와 동시에 인도명령과 점유이전금지가처분을 접수해 법적 압박 카드를 확보한 뒤, 강제집행 비용 범위 내에서 이사비를 제시하면 대부분 1~2개월 내 원만하게 명도를 마무리할 수 있습니다.",
        },
    ],
    "재개발·재건축": [
        {
            "kind": "주의·함정",
            "title": "조합원 지위 양도 제한·현금청산 대상 및 공사비 분담금 폭탄 주의",
            "summary": "투기과열지구·사업시행인가 이후 단계에서는 낙찰받아도 입주권이 나오지 않고 현금청산될 수 있으며, 다물권자(권리산정기준일 이후 지분 쪼개기) 물건도 입주권이 박탈됩니다. 최근 공사비 급등으로 추가 분담금이 수억 원에 달할 수 있어 조합 사무실 직접 확인이 필수입니다.",
        },
        {
            "kind": "해결·공략",
            "title": "권리산정기준일·입주권 자격 사전 확인 및 감정가+프리미엄 역산 입찰",
            "summary": "조합 사무실과 관할 구청에서 입주권 승계 가능 여부, 예상 권리가액, 비례율, 예상 분담금을 확인한 뒤 [입주 후 예상 시세 - 추가 분담금 - 취등록세·금융비용] 기준으로 안전마진이 15% 이상 남는 상한가 내에서만 응찰합니다.",
        },
    ],
    "수익사례·입찰·세금": [
        {
            "kind": "주의·함정",
            "title": "단순 최저가율 착시 및 취득세·양도세·대출이자 누락 주의",
            "summary": "감정가 자체가 시세보다 높게 잡힌 경우(특히 비인기 상가·오피스텔·지방 토지) 50%에 낙찰받아도 실제 급매가보다 비쌀 수 있습니다. 취득세(4.6% 이상)·명도비·수리비·보유 중 대출이자·단기 양도세율을 빼고 나면 적자가 나는 사례가 많습니다.",
        },
        {
            "kind": "해결·공략",
            "title": "급매 실거래가 기준 역산 입찰가 공식 적용",
            "summary": "감정가가 아닌 인근 공인중개사 '즉시 매도 가능한 급매가'를 기준으로 [급매가 - 목표 순수익 - 취등록세·등기비 - 명도·수리·관리비 - 금융비용] 공식으로 최대 입찰가를 역산하고, 1회차보다는 유찰 후 안전마진이 확보된 구간에서 보수적으로 응찰합니다.",
        },
    ],
}


def _map_property_to_categories(prop: dict[str, Any]) -> list[str]:
    cats: list[str] = []
    rights = [str(r) for r in (prop.get("special_rights") or [])]
    rights_blob = " ".join(rights)
    ptype = str(prop.get("property_type") or "")
    source = str(prop.get("source") or "")
    road = str(prop.get("road_status") or "")
    reasons_blob = " ".join(str(x) for x in (prop.get("signal_reasons") or []))
    combined = f"{rights_blob} {reasons_blob}"

    if "유치권" in combined:
        cats.append("유치권")
    if "법정지상권" in combined:
        cats.append("법정지상권")
    if "공유지분" in combined or "지분" in combined or "공유물분할" in combined or prop.get("is_share"):
        cats.append("공유지분")
    if "선순위임차인" in combined or "임차" in combined or "대항력" in combined:
        cats.append("선순위임차인")
    if "가등기" in combined:
        cats.append("선순위가등기")
    if "가처분" in combined:
        cats.append("선순위가처분")
    if "대지권" in combined or "별도등기" in combined:
        cats.append("대지권미등기·별도등기")
    if "위반건축물" in combined:
        cats.append("위반건축물")
    if "농취증" in combined or "농지" in ptype:
        cats.append("농지·농취증")
    if "맹지" in combined or "맹지" in road or "세로" in road or "도시계획도로" in combined or ptype in ("임야", "토지", "대지"):
        cats.append("맹지·도로")
    if "분묘" in combined or "제시외" in combined or "수목" in combined:
        cats.append("분묘·제시외·수목")
    if "온비드" in source or "당해세" in combined or "공매" in combined or "신탁" in combined:
        cats.append("공매·당해세·신탁")
    if "재매각" in combined or "관리비" in combined or "명도" in combined:
        cats.append("명도·관리비·재매각")
    if prop.get("redev_zone_name"):
        cats.append("재개발·재건축")

    if not cats:
        cats.append("수익사례·입찰·세금")
    return list(dict.fromkeys(cats))


def query_galmaegi_playbook(
    prop: dict[str, Any],
    *,
    limit: int = 4,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Return clean, neutral, self-contained practical resolution & warning tactics for this property."""
    cats = _map_property_to_categories(prop)
    primary_cats = cats[:3]

    traps: list[dict[str, Any]] = []
    solutions: list[dict[str, Any]] = []
    for c in primary_cats:
        for item in DISTILLED_TACTICS.get(c, []):
            entry = {
                "category": c,
                "kind": item["kind"],
                "title": item["title"],
                "summary": item["summary"],
            }
            if item["kind"] == "주의·함정":
                traps.append(entry)
            else:
                solutions.append(entry)

    # Interleave: warning + solution for each matched issue so both risk & resolution are immediately clear
    selected: list[dict[str, Any]] = []
    for i in range(max(len(traps), len(solutions))):
        if i < len(traps) and len(selected) < limit:
            selected.append(traps[i])
        if i < len(solutions) and len(selected) < limit:
            selected.append(solutions[i])

    # Ensure at least 2 general tactical rules if needed
    if len(selected) < 2:
        for item in DISTILLED_TACTICS["수익사례·입찰·세금"]:
            if len(selected) < limit:
                selected.append(
                    {
                        "category": "수익사례·입찰·세금",
                        "kind": item["kind"],
                        "title": item["title"],
                        "summary": item["summary"],
                    }
                )

    return {
        "available": True,
        "categories": primary_cats,
        "cases": selected[:limit],
    }


def format_galmaegi_prompt_block(prop: dict[str, Any], limit: int = 4) -> tuple[str, dict[str, Any]]:
    """Format clean, source-free tactical resolution & warning guidelines for AI prompt injection."""
    res = query_galmaegi_playbook(prop, limit=limit)
    cases = res.get("cases") or []
    if not cases:
        return "", {"playbook_rules_used": 0, "playbook_categories": []}

    lines = [
        f"- 적용 실전 영역: {', '.join(res.get('categories') or [])} (아래 해결 전략과 주의사항을 분석에 자연스럽게 반영하되 외부 출처·강의명은 절대 언급 금지):"
    ]
    for c in cases:
        lines.append(f"  * [{c['kind']} · {c['category']}] {c['title']} — {c['summary']}")
    return "\n".join(lines), {
        "playbook_rules_used": len(cases),
        "playbook_categories": res.get("categories") or [],
    }
