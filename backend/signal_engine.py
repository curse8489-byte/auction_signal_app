"""Signal analysis engine: rule-based Korean auction signal grader + optional Gemini 2.0 Flash."""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any

from .config import DEFAULT_RATE_LIMIT_SECONDS
from .legal_kb import (
    ALL_SPECIAL_RIGHTS,
    build_ordinance_link,
    get_killer_checklist,
    get_precedents_for_signals,
)

GEMINI_API_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "gemini-3-flash-preview:generateContent"
)

_VALID_RIGHTS_SET: set[str] = set(ALL_SPECIAL_RIGHTS)


class RateLimiter:
    """Thread-safe minimum-interval rate limiter (default 15s for Gemini Free Tier 5 RPM)."""

    def __init__(self, min_interval: float = DEFAULT_RATE_LIMIT_SECONDS) -> None:
        self.min_interval = max(0.0, float(min_interval))
        self._lock = threading.Lock()
        self._last_called: float = 0.0

    def wait(self) -> float:
        """Block if needed so calls are spaced by at least min_interval seconds.

        Returns the number of seconds slept.
        """
        with self._lock:
            now = time.monotonic()
            slept = 0.0
            if self._last_called > 0.0 and self.min_interval > 0.0:
                elapsed = now - self._last_called
                remaining = self.min_interval - elapsed
                if remaining > 0.0:
                    time.sleep(remaining)
                    slept = remaining
            self._last_called = time.monotonic()
            return slept


_GLOBAL_RATE_LIMITER = RateLimiter(DEFAULT_RATE_LIMIT_SECONDS)
_LIMITER_LOCK = threading.Lock()


def _get_rate_limiter(rate_limit_seconds: float) -> RateLimiter:
    with _LIMITER_LOCK:
        target = max(0.0, float(rate_limit_seconds))
        if abs(_GLOBAL_RATE_LIMITER.min_interval - target) > 1e-6:
            _GLOBAL_RATE_LIMITER.min_interval = target
        return _GLOBAL_RATE_LIMITER


_DEFAULT_NEG_CLAUSE = (
    r"(?:신고\s*)?(?:등재\s*)?(?:내역\s*)?(?:없음|없다|없고|해당\s*없|미해당|미등재|"
    r"존재하지\s*않|아님|불필요|해제\s*완료|말소\s*완료|취하\s*완료)"
)


def _has_positive_match(
    pattern: str,
    text: str,
    neg_pattern: str = _DEFAULT_NEG_CLAUSE,
    window: int = 25,
) -> bool:
    """Return True if at least one regex match is not negated within the same trailing clause."""
    for m in re.finditer(pattern, text):
        raw_trailing = text[m.end() : min(len(text), m.end() + window)]
        clause = re.split(r"[.\n,;]", raw_trailing, maxsplit=1)[0]
        if not re.search(neg_pattern, clause):
            return True
    return False


def detect_co_ownership_share(text: str) -> dict[str, Any]:
    """Accurately detect co-ownership / share sale while excluding 대지권 지분 and negations."""
    if not text:
        return {"is_share": False, "share_ratio": "", "excerpt": ""}

    # Remove false-positive apartment land-share phrases, dates (YYYY/MM/DD), and our own negative status lines
    cleaned = re.sub(r"\b(?:19|20)\d{2}/\d{1,2}/\d{1,2}\b", " ", text)
    cleaned = re.sub(
        r"공식\s*매각지분\s*:\s*대지권[\s\S]{0,220}|"
        r"대지권의\s*표시[\s\S]{0,220}|"
        r"대지권의\s*(?:종류|비율)\s*[:：]?[^\n]*|"
        r"대지권\s*(?:의\s*)?지분|대지권\s*비율|대지\s*사용권\s*지분|"
        r"대지권[^\n)]{0,35}\d[\d.,]*\s*분의\s*\d[\d.,]*|"
        r"대지권[이가은는]?\s*미등기[^.\n]{0,120}|"
        r"지분비율의\s*증감[^.\n]{0,40}|"
        r"토지는\s*수인이\s*공유지분의\s*형태로[^.\n]{0,120}|"
        r"공유지분\s*(?:없음|특이사항\s*없음)|"
        r"지분\s*매각\s*(?:아님|특이\s*문구\s*미탐지)|지분판별\s*:[^\n]*(?:미탐지|없음|추정)[^\n]*|"
        r"지분\s*해당\s*없음|전부\s*매각|전체\s*(?:지분|매각)\s*추정",
        " ",
        cleaned,
    )
    # Whole-sale guard: if multiple co-owner shares listed in the same line sum to 100% (e.g. 2분의1 A 지분 + 2분의1 B 지분),
    # all co-owners' shares are sold together = 100% whole sale, NOT partial share sale!
    co_fracs = re.findall(r"(?:공유자\s*지분\s*(?:중\s*)?)?(\d[\d,]*)\s*분의\s*(\d[\d.,]*)\s*[가-힣]{2,4}\s*지분", cleaned)
    if len(co_fracs) >= 2:
        try:
            total_ratio = sum(float(num.replace(",", "")) / float(den.replace(",", "")) for den, num in co_fracs if float(den.replace(",", "")) > 0)
            if 0.995 <= total_ratio <= 1.005:
                cleaned = re.sub(r"(?:공유자\s*지분\s*(?:중\s*)?)?\d[\d,]*\s*분의\s*\d[\d.,]*\s*[가-힣]{2,4}\s*지분", " ", cleaned)
        except Exception:
            pass
    patterns = [
        r"(?:공유\s*지분|지분\s*매각|매각\s*지분|지분\s*경매|지분\s*공매|소유\s*지분|지분\s*비율|공유자\s*우선매수|지분\s*이전|지분물건|지분\s*전부|일부\s*지분|소유권의\s*일부)",
        r"(?:공유자\s*권리자\s*:|\(공유자\)\s*\d[\d,]*\s*분의\s*\d[\d.,]*)",
        r"(?:지분\s*(?:\d+\s*/\s*\d+|\d[\d,]*\s*분의\s*\d[\d.,]*)|(?:\d+\s*/\s*\d+|\d[\d,]*\s*분의\s*\d[\d.,]*)\s*\)?\s*지분)",
    ]
    for pat in patterns:
        for m in re.finditer(pat, cleaned):
            trailing = cleaned[m.end() : min(len(cleaned), m.end() + 25)]
            if re.search(r"^\s*[:·\-()]*\s*(?:해당\s*없|미해당|아님|없음|없다|특이사항\s*없음)", trailing):
                continue
            start = max(0, m.start() - 25)
            end = min(len(cleaned), m.end() + 65)
            excerpt = re.sub(r"\s+", " ", cleaned[start:end]).strip()
            ratio_m = re.search(
                r"(?<![\d/])(\d{1,12}\s*/\s*\d{1,12}|\d{1,12}\s*분의\s*\d{1,12}(?:\.\d+)?|\d{1,2}(?:\.\d+)?\s*%)(?![\d/])",
                cleaned[max(0, m.start() - 30) : min(len(cleaned), m.end() + 55)],
            )
            ratio = re.sub(r"\s+", "", ratio_m.group(1)) if ratio_m else ""
            if ratio in ("100%", "1/1", "1분의1"):
                continue
            return {"is_share": True, "share_ratio": ratio, "excerpt": excerpt}
    return {"is_share": False, "share_ratio": "", "excerpt": ""}


def _detect_special_rights(text: str) -> list[str]:
    rights: list[str] = []

    # 1. 유치권
    if _has_positive_match(
        r"유치권|유치고지|공사대금\s*신고|공사비\s*유치",
        text,
        neg_pattern=r"^\s*[:·\-()]*\s*(?:신고\s*)?(?:등재\s*)?(?:내역\s*)?(?:없음|없다|해당\s*없|미해당|미신고|존재하지\s*않)",
    ):
        rights.append("유치권")

    # 2. 법정지상권
    if _has_positive_match(
        r"법정지상권|지상권\s*성립|토지만\s*매각|건물만\s*매각|매각제외\s*건물",
        text,
        neg_pattern=r"^\s*(?:개요|성립\s*여부|여부|내역)?\s*[:·\-()]*\s*(?:해당\s*사항\s*없|해당\s*없|미해당|없음|없다|불성립|미성립)",
    ):
        rights.append("법정지상권")

    # 3. 공유지분 (정밀 탐지 — 대지권 지분 오탐 차단) + 형식적경매(공유물분할) 별도 표시
    share_res = detect_co_ownership_share(text)
    if share_res["is_share"]:
        tag = f"공유지분({share_res['share_ratio']})" if share_res.get("share_ratio") else "공유지분"
        rights.append(tag)
    if re.search(r"공유물\s*분할(?:을\s*위한\s*경매|경매)|형식적\s*경매", text):
        rights.append("형식적경매(공유물분할)")

    # 4. 선순위임차인 / 보증금 매수인 인수 주의 (negation-safe)
    has_senior_tenant = False
    for m in re.finditer(
        r"선순위\s*임차인|선순위\s*전세|대항력\s*있는\s*임차|대항력\s*있음|말소기준권리\s*이전\s*전입|"
        r"(?:임차)?보증금[은이가을를]?\s*(?:전액\s*)?매수인(?:에게|이)\s*인수|"
        r"매수인(?:이|에게)\s*(?:인수|부담)[^\n.]{0,20}(?:임차)?보증금|"
        r"배(?:분|당)요구(?:서)?\s*(?:미제출|기한\s*내\s*미제출)[^\n.]{0,45}인수",
        text,
    ):
        trailing = text[m.end() : min(len(text), m.end() + 25)]
        clause = re.split(r"[.\n,;]", trailing, maxsplit=1)[0]
        if not re.search(
            r"등재\s*내역\s*없|임차인\s*없|해당\s*없|인수\s*없|^\s*[:·\-()]*\s*없(?:음|다)",
            clause,
        ):
            has_senior_tenant = True
            break
    if has_senior_tenant:
        rights.append("선순위임차인")

    # 5. 선순위가등기
    if _has_positive_match(
        r"선순위\s*가등기|보전\s*가등기|담보\s*가등기|소유권이전\s*청구권\s*가등기|매매예약\s*가등기|가등기\s*인수|말소기준권리\s*이전\s*가등기",
        text,
    ):
        rights.append("선순위가등기")

    # 6. 선순위가처분
    if _has_positive_match(
        r"선순위\s*가처분|처분금지\s*가처분|점유이전금지\s*가처분|가처분\s*인수|말소기준권리\s*이전\s*가처분",
        text,
    ):
        rights.append("선순위가처분")

    # 7. 대지권미등기·별도등기
    if _has_positive_match(
        r"대지권\s*미등기|대지권\s*없음|대지사용권\s*미등기|대지권\s*비율\s*미정|별도등기\s*있음|별도등기\s*인수",
        text,
        neg_pattern=r"^\s*[:·\-()]*\s*(?:해당\s*없|미해당|해제\s*완료|정리\s*완료)",
    ) or _has_positive_match(
        r"토지\s*별도\s*등기",
        text,
    ):
        rights.append("대지권미등기·별도등기")

    # 8. 위반건축물
    if _has_positive_match(
        r"위반\s*건축물|불법\s*증축|불법\s*용도변경|이행강제금|시정명령|무허가\s*증축|건축물대장\s*위반",
        text,
    ):
        rights.append("위반건축물")

    # 9. 농취증·맹지 (strip Onbid template label `[매수자격·농취증]` so empty `-` never false-triggers!)
    text_no_onbid_hdr = re.sub(r"\[매수자격·농취증\]\s*\n?\s*(?:-|\s|$)", " ", text)
    if _has_positive_match(
        r"농취증|농지취득자격증명|농지\s*전용|맹지|도로\s*미접|접도\s*불가|주위토지통행권|농지\s*경매",
        text_no_onbid_hdr,
        neg_pattern=r"^\s*[:·\-()]*\s*(?:해당\s*없|미해당|불필요|불요|제외|아님|없음|없다|-)",
    ) or _has_positive_match(
        r"진입로\s*없",
        text_no_onbid_hdr,
        neg_pattern=r"^\s*[:·\-()]*\s*(?:해당\s*없|아님)",
    ):
        rights.append("농취증·맹지")

    # 10a. 분묘기지권 (STRICT: ONLY when actual 분묘/묘지/봉분/무연고 묘 exists — never from 제시외 or "분묘는 없는"!)
    if _has_positive_match(
        r"분묘기지권|분묘\s*소재|분묘\s*존재|분묘\s*\d+기|분묘\s*다수|무연고\s*(?:분)?묘|묘지\s*존재|봉분\s*존재|분묘",
        text,
        neg_pattern=r"(?:없음|없다|없는|없고|없으며|해당\s*없|미해당|존재하지\s*않|소재하지\s*않|미확인|발견되지\s*않)",
        window=22,
    ):
        rights.append("분묘기지권")

    # 10b. 제시외 (separate from 분묘기지권; distinguish 매각제외 high-risk vs 매각포함 normal)
    if _has_positive_match(
        r"제시외\s*(?:건물|물건|수목|기계|구축물|시설)|매각(?:에서)?\s*제외.{0,15}제시외|제시외.{0,15}(?:포함|제외)",
        text,
        neg_pattern=r"^\s*[:·\-()]*\s*(?:없음|없다|해당\s*없)",
    ):
        if re.search(
            r"제시외.{0,25}(?:매각\s*제외|매각에서\s*제외|경매\s*제외|법정지상권)|매각(?:에서)?\s*제외.{0,18}제시외",
            text,
        ):
            rights.append("제시외(매각제외)")
        else:
            rights.append("제시외(매각포함)")

    # 11. 당해세·공매특수
    if _has_positive_match(
        r"당해세|온비드|캠코|한국자산관리공사|압류재산\s*공매|국세\s*우선|지방세\s*우선|배분요구\s*종기|공매\s*특수|조세채권\s*인수|체납처분\s*공매",
        text,
    ):
        rights.append("당해세·공매특수")

    # 12. 재매각·명도리스크 (매수신청보증금 2할/20%/3할 포함!)
    if _has_positive_match(
        r"재매각|대금\s*미납|입찰보증금\s*(?:20|30)%|매수신청보증금[^\n.]{0,20}(?:2할|3할|20%|30%)|"
        r"보증금\s*상향|특별매각조건|명도\s*리스크|강제집행\s*필요|인도명령\s*불가|점유자\s*다수|특수\s*명도|명도\s*저항",
        text,
    ):
        rights.append("재매각·명도리스크")

    # 13. 미납관리비 인수주의 (공용부분 관리비 미납 매수인 승계 위험)
    if _has_positive_match(
        r"공용\s*부분.{0,25}관리비.{0,25}미납|미납\s*관리비|관리비.{0,25}미납|관리비.{0,20}매수인.{0,12}인수|체납\s*관리비",
        text,
        neg_pattern=r"^\s*[:·\-()]*\s*(?:없음|미납\s*없|완납)",
    ):
        rights.append("미납관리비 인수주의")

    # 14. 임차권등기·확약서 (임차권등기명령 / 대항력 포기·말소 동의 확약서)
    if _has_positive_match(
        r"임차권\s*등기|대항력.{0,12}포기.{0,20}확약서|말소.{0,15}동의.{0,15}확약서",
        text,
        neg_pattern=r"^\s*[:·\-()]*\s*(?:없음|해당\s*없|말소\s*완료)",
    ):
        rights.append("임차권등기·확약서")

    # 15. 사도·현황도로주의 (공부상 임야·전·답이나 현황 도로 — 사유지 진입로/사실상 맹지 위험)
    if _has_positive_match(
        r"공부상.{0,12}(?:임야|전|답|대).{0,18}현황.{0,10}도로|현황\s*도로.{0,15}(?:사유지|임야|타인)|사도\s*통과|사실상\s*맹지",
        text,
        neg_pattern=r"^\s*[:·\-()]*\s*(?:없음|해당\s*없|아님)",
    ):
        rights.append("사도·현황도로주의")

    # 16. 인허가실효·복구주의 (산지전용허가·개발행위허가 실효 및 복구의무 승계 위험)
    if _has_positive_match(
        r"산지전용\s*허가.{0,30}실효|개발행위\s*허가.{0,30}실효|건축\s*허가.{0,25}실효|허가가\s*실효|허가\s*실효|산지\s*복구\s*의무",
        text,
        neg_pattern=r"^\s*[:·\-()]*\s*(?:없음|해당\s*없|복구\s*완료)",
    ):
        rights.append("인허가실효·복구주의")

    return rights


def _rule_based_analyze(raw_text: str, metadata: dict[str, Any]) -> dict[str, Any]:
    text = (raw_text or "").strip()
    title = str(metadata.get("title", "") or "")
    combined = f"{title}\n{text}"

    special_rights = _detect_special_rights(combined)
    # Also respect explicit metadata special_rights if passed
    meta_rights = metadata.get("special_rights")
    if isinstance(meta_rights, list):
        for r in meta_rights:
            if r in _VALID_RIGHTS_SET and r not in special_rights:
                special_rights.append(r)

    appraisal_price = int(metadata.get("appraisal_price") or 0)
    min_price = int(metadata.get("min_price") or 0)
    fail_count = int(metadata.get("fail_count") or 0)
    region = str(metadata.get("region") or "")
    property_type = str(metadata.get("property_type") or "")

    price_ratio = (min_price / appraisal_price) if (appraisal_price > 0 and min_price > 0) else 1.0

    reason_tags: list[str] = []
    reasons: list[str] = []
    a_hits = 0
    b_hits = 0
    c_hits = 0

    # Strip stray HTML comments like <!--vw--> before analysis
    combined = re.sub(r"<!--.*?-->", "", combined, flags=re.DOTALL)

    has_lien_claim = "유치권" in special_rights

    # =========================================================================
    # Grade A indicators (STRICT ISSUE-GATING — never fire lien loopholes without actual lien claim!)
    # =========================================================================

    if has_lien_claim:
        # [유치권 A] 압류/기입등기 후 점유·신고
        if re.search(
            r"(압류|경매개시결정|기입등기).{0,25}(이후|후|뒤).{0,20}(점유|신고|공사|개시|취득)",
            combined,
        ):
            a_hits += 2
            reason_tags.extend(["압류후점유", "기입등기후"])
            reasons.append("경매개시결정 기입등기(압류) 이후 점유 또는 유치권 신고 정황 — 대법원 2005다22688상 대항력 부정 유력")

        # [유치권 A] 폐문부재·공실·형식적 점유
        if re.search(
            r"폐문부재|점유\s*흔적\s*없|점유\s*사실\s*없|공실|비어\s*있|현수막만|안내문만|형식적\s*점유|계량기\s*정지",
            combined,
        ):
            a_hits += 2
            reason_tags.extend(["점유부재", "폐문부재", "공실"])
            reasons.append("유치권 신고 물건이나 폐문부재·공실·형식적 현수막 등 실질 점유 부재 정황 — 계속적 점유 요건 결여 가능성 높음")

        # [유치권 A] 공사대금 무관 채권
        if re.search(
            r"(보증금|임대차보증금|권리금|관리비|대여금|차용금|임대차).{0,25}(유치권|신고|주장)",
            combined,
        ) or re.search(r"공사대금.{0,10}(무관|아니|아닌)|견련관계\s*(없|부정)", combined):
            a_hits += 2
            reason_tags.extend(["공사대금무관", "견련관계부정"])
            reasons.append("공사대금과 무관한 보증금·관리비·임대차 채권 기반 유치권 신고 — 목적물 견련관계 결여로 유치권 불성립 유력")

        # [유치권 A] 변제기 미도래
        if re.search(r"변제기\s*미도래|공사\s*미완성|준공\s*전|기성고\s*미확정", combined):
            a_hits += 2
            reason_tags.append("변제기미도래")
            reasons.append("피담보채권 변제기 미도래 또는 공사 미완성 정황 — 유치권 성립요건 흠결")

        # [유치권 A] 허위·작출·소명자료 미제출
        if re.search(
            r"허위\s*유치권|작출|가장\s*유치권|소명자료\s*미제출|"
            r"(?:계약서|세금계산서|증빙서류).{0,25}(?:미제출|제출하지\s*않|없음|없다)|"
            r"계약서\s*없|세금계산서\s*없|특수관계인",
            combined,
        ):
            a_hits += 2
            reason_tags.extend(["허위유치권", "허위정황"])
            reasons.append("허위·작출 정황 또는 소명자료 미제출 — 유치권 배척 여지 매우 큼")

    # [선순위임차인 A] 가장임차인·무상거주확인서
    if "선순위임차인" in special_rights and re.search(
        r"가장\s*임차인|무상거주확인서|특수관계인",
        combined,
    ):
        a_hits += 2
        reason_tags.extend(["가장임차인", "무상거주확인서"])
        reasons.append("무상거주확인서·특수관계인 등 가장임차인 정황 — 대항력 배척 가능성 높음")

    # [선순위임차인 A] 배당으로 보증금 전액 변제·소멸
    if "선순위임차인" in special_rights and re.search(
        r"전액\s*배당|배당으로\s*전액\s*(?:변제|소멸)|인수\s*보증금\s*없|인수금액\s*0|보증금\s*전액\s*변제",
        combined,
    ):
        a_hits += 2
        reason_tags.append("전액배당소멸")
        reasons.append("선순위임차인 보증금이 배당절차에서 전액 변제·소멸 예정 — 매수인 추가 인수 부담 없음")

    # [법정지상권 A] 불성립 정황 (STRICT GATE: only when 법정지상권 is actually present)
    if "법정지상권" in special_rights and re.search(
        r"나대지\s*상태.{0,15}근저당|저당권\s*설정\s*당시.{0,15}건물\s*없|"
        r"토지.{0,10}건물.{0,10}소유자\s*(?:상이|다름|달라)|철거\s*특약|법정지상권\s*불성립",
        combined,
    ):
        a_hits += 2
        reason_tags.append("법정지상권불성립")
        reasons.append("근저당 설정 당시 나대지·소유자 상이 또는 철거특약 정황 — 법정지상권 불성립으로 철거·협상 우위 유력")

    # [임차권등기·확약서 — 정확한 사건별 법률 해석]
    if "임차권등기·확약서" in special_rights:
        if re.search(r"대항력.{0,12}포기|말소.{0,15}동의|확약서", combined):
            b_hits += 2
            reason_tags.extend(["임차권등기", "대항력포기"])
            reasons.append(
                "임차권등기·대항력 포기 확약서 쟁점 — 보증보험·임차인의 대항력 포기 및 임차권등기 말소 동의 확약서가 제출된 사건이므로, 매각물건명세서 원문 기재 여부·양수인의 포기 권한·잔금 납부 후 말소촉탁 절차를 반드시 확인해야 합니다."
            )
        else:
            c_hits += 1
            b_hits += 2
            reason_tags.append("임차권등기")
            reasons.append(
                "임차권등기 기재 확인 — 등기부등본상 말소기준권리와의 선후 관계 및 매수인 보증금 인수 여부를 반드시 확인해야 합니다."
            )

    # [비유치권 사건의 폐문부재·폐문상태 — 유치권 근거가 아닌 점유·임장 확인 사항으로 정확히 해석]
    if not has_lien_claim and re.search(r"폐문부재|폐문\s*상태|폐문으로", combined):
        reasons.append(
            "현황조사서상 폐문부재(점유자 미확인) — 유치권 쟁점이 아니라 실제 점유·임대차 유무, 내부 하자 및 미납 관리비를 현장 임장과 전입세대열람으로 직접 확인해야 합니다."
        )

    # [지분 A] 과반수 지분 확보 또는 공유자 매각 동의·협의 완료
    if "지분" in special_rights and re.search(
        r"과반수\s*지분|지분\s*(?:[6-9]\d|5[1-9])%|공유자\s*(?:매각\s*)?동의|지분\s*협의\s*완료",
        combined,
    ):
        a_hits += 2
        reason_tags.append("과반수지분우위")
        reasons.append("과반수 지분 확보 또는 타 공유자 협의 완료 정황 — 관리·수익권 및 매각 출구전략 우위")

    # [선순위가등기 A] 10년 제척기간 도과 또는 담보가등기 배당요구(말소 예정)
    if re.search(
        r"제척기간.{0,15}(?:도과|만료|경과)|10년.{0,15}(?:도과|경과|소멸)|예약완결권\s*소멸",
        combined,
    ):
        a_hits += 2
        reason_tags.append("가등기제척기간도과")
        reasons.append("선순위 가등기 예약완결권 제척기간(10년) 도과 — 대법원 2003다6077상 말소 청구 가능 유력")

    if re.search(
        r"담보\s*가등기.{0,20}(?:배당요구|채권계산서|말소\s*예정|소멸)|가등기.{0,15}배당\s*소멸",
        combined,
    ):
        a_hits += 2
        reason_tags.append("담보가등기말소")
        reasons.append("실질 담보가등기의 배당요구·채권신고 확인 — 경매 매각으로 말소되는 저당권 취급 유력")

    # [선순위가처분 A] 본안소송 취하·패소 확정 또는 시효 소멸
    if "선순위가처분" in special_rights and re.search(
        r"본안.{0,15}(?:취하|패소\s*확정|각하|기각)|가처분.{0,15}(?:해제\s*예정|실효|취소\s*가능)|피보전권리\s*소멸",
        combined,
    ):
        a_hits += 2
        reason_tags.append("가처분실효")
        reasons.append("선순위 가처분 본안소송 취하·패소 또는 피보전권리 소멸 정황 — 사정변경 가처분취소 가능")

    # [대지권미등기·별도등기 A] 분양대금 완납 확인 또는 토지별도등기 배당 말소
    if re.search(
        r"분양대금\s*완납|대지권\s*사후\s*취득\s*가능|대지사용권\s*취득\s*확인",
        combined,
    ):
        a_hits += 2
        reason_tags.append("분양대금완납")
        reasons.append("대지권미등기 상태이나 분양대금 완납 확인 — 대법원 2000다62179상 대지사용권 적법 취득 유력")

    if re.search(
        r"(?:토지\s*)?별도등기.{0,20}(?:배당\s*말소|전액\s*변제|말소\s*확인|인수\s*없음|소액\s*말소)",
        combined,
    ):
        a_hits += 2
        reason_tags.append("별도등기말소")
        reasons.append("토지별도등기 채권이 배당으로 전액 변제·말소 예정 — 매수인 추가 인수 부담 미미")

    # [위반건축물 A] 원상복구 경미·철거 용이·양성화 가능
    if "위반건축물" in special_rights and re.search(
        r"원상복구\s*(?:경미|용이|간단)|철거\s*용이|경량\s*판넬|가설\s*건축물|양성화\s*가능|이행강제금\s*소액",
        combined,
    ):
        a_hits += 2
        reason_tags.append("원상복구경미")
        reasons.append("위반건축물 위반 부분이 경미하여 저비용 철거·원상복구 또는 양성화 가능 — 과도한 유찰 할인 공략 적기")

    # [농취증·맹지 A] 농취증 발급 가능 확인 또는 통행로·도로지분 확보
    if "농취증·맹지" in special_rights and re.search(
        r"농취증\s*발급\s*가능|주말체험영농\s*가능|농지전용\s*완료|현황도로\s*확보|도로\s*지분\s*확보|통행권\s*인정|사용승낙\s*확보",
        combined,
    ):
        a_hits += 2
        reason_tags.extend(["농취증발급가능", "통행로확보"])
        reasons.append("농취증 발급 요건 충족 또는 통행로·도로지분 확보 정황 — 저평가 구간 공략 가능")

    # [분묘기지권 A] 2001년 장사법 시행 이후 설치 분묘
    if "분묘기지권" in special_rights and re.search(
        r"2001년.{0,15}(?:이후|뒤).{0,15}(?:설치|조성)|장사법\s*시행\s*이후|분묘기지권\s*불성립|개장\s*합의\s*완료",
        combined,
    ):
        a_hits += 2
        reason_tags.append("장사법이후분묘")
        reasons.append("2001년 장사법 시행 이후 설치된 분묘 — 대법원 2013다17292 전원합의체상 시효취득 부정·철거 청구 가능")

    if "제시외(매각포함)" in special_rights:
        reasons.append("제시외 물건(매각포함) — 매각 대상에 포함되어 일반적인 주유소·건물 부속시설로 인수 위험 낮음")
    elif "제시외(매각제외)" in special_rights:
        c_hits += 2
        reason_tags.append("제시외매각제외")
        reasons.append("제시외 건물·물건 매각제외 — 법정지상권 성립 또는 철거 소송·명도 분쟁 위험 주의")

    # [당해세·공매특수 A] 당해세 소액·배분 전액 충당 + 명도 협의 완료
    if "당해세·공매특수" in special_rights and re.search(
        r"당해세\s*(?:소액|없음|전액\s*충당)|배분\s*전액\s*충당|조세\s*인수\s*없음|점유자\s*명도\s*합의",
        combined,
    ):
        a_hits += 2
        reason_tags.append("당해세전액충당")
        reasons.append("당해세 소액·배분 전액 충당 확인 — 공매 저평가 마진 구간에서 조세 인수 부담 없음")

    # [재매각·명도리스크 A] 단순 자금미납 재매각 + 유찰 급락 마진 우수 / 인도명령 명확
    if "재매각·명도리스크" in special_rights and re.search(
        r"단순\s*자금\s*미납|단순\s*잔금\s*미납|권리\s*하자\s*없|유찰\s*급락\s*마진|인도명령\s*대상\s*명확|명도\s*용이",
        combined,
    ):
        a_hits += 2
        reason_tags.extend(["단순자금미납재매각", "인도명령명확"])
        reasons.append("권리하자 없는 단순 자금미납 재매각 또는 인도명령 대상 명확 — 보증금 상향에 따른 경쟁률 저하 공략 적기")

    # =========================================================================
    # Grade C indicators (high-risk / verified heavy encumbrance / hold)
    # =========================================================================

    # [유치권 C] 적법·상시 점유 확인
    if re.search(
        r"적법\s*점유\s*확인|상시\s*점유|경비원\s*상주|직접\s*점유\s*중|점유\s*인정|실제\s*점유\s*확인",
        combined,
    ):
        c_hits += 2
        reason_tags.append("적법점유확인")
        reasons.append("현황조사상 적법·상시 점유 사실 확인 — 유치권 깨기 난이도 높음")

    # [유치권 C] 객관적 채권 근거 명확 (negation-safe)
    has_positive_doc_proof = False
    for m in re.finditer(
        r"(?:공사계약서|도급계약서).{0,35}(?:완비|제출\s*완료|근거\s*명확|확인됨|확정판결|공정증서)|"
        r"(?:세금계산서|금융거래).{0,20}(?:완비|제출\s*완료|확인됨|확인\b|근거\s*명확)|"
        r"확정판결|유치권\s*성립\s*인정|근거\s*명확",
        combined,
    ):
        window = combined[m.start() : min(len(combined), m.end() + 20)]
        if not re.search(r"미제출|제출하지\s*않|없음|없다|불명|미확인", window):
            has_positive_doc_proof = True
            break
    if has_positive_doc_proof:
        c_hits += 2
        reason_tags.append("근거명확")
        reasons.append("공사계약서·세금계산서·확정판결 등 객관적 채권 근거 명확 — 고위험 보류 권고")

    # [선순위임차인 C] 대항력 고액 선순위임차인 / 배분·배당요구 미제출 보증금 매수인 인수
    if (
        "선순위임차인" in special_rights
        and re.search(
            r"배(?:당|분)요구(?:서)?\s*(?:미실시|미제출)|미배당|보증금[은이가을를]?\s*(?:전액\s*)?매수인(?:에게|이)\s*인수|"
            r"매수인(?:이|에게)\s*(?:인수|부담)[^\n.]{0,20}보증금|보증금\s*전액\s*인수|고액\s*보증금|대항력\s*확실|인수\s*확정",
            combined,
        )
        and "가장임차인" not in reason_tags
        and "전액배당소멸" not in reason_tags
    ):
        c_hits += 3
        reason_tags.append("고액선순위임차인")
        reasons.append("대항력 있는 선순위임차인의 고액 보증금 인수 위험 — 수익성 잠식 우려")

    # [법정지상권 C] 동일인 소유·근저당 당시 건물 존재 확정 + 철거 불가
    if "법정지상권" in special_rights and re.search(
        r"법정지상권\s*성립\s*(?:확정|확실|유력)|동일인\s*소유\s*확정|철거\s*불가",
        combined,
    ) and "법정지상권불성립" not in reason_tags:
        c_hits += 2
        reason_tags.append("법정지상권성립확정")
        reasons.append("법정지상권 성립 확정 및 건물 철거 불가 — 토지 활용 장기 제한 고위험")

    # [지분 C] 극소수 지분 + 공유자 분쟁 극심
    if "지분" in special_rights and re.search(
        r"극소수\s*지분|공유자\s*분쟁\s*극심|분할\s*실익\s*없|매각\s*불가\s*수준",
        combined,
    ):
        c_hits += 2
        reason_tags.append("지분고위험")
        reasons.append("극소수 지분 및 공유자 간 분쟁 극심 — 회수 기간 장기화·유동성 리스크 높음")

    # [선순위가등기 C] 소유권이전 보전가등기 본등기 위험 높음
    if "선순위가등기" in special_rights and re.search(
        r"보전\s*가등기.{0,20}(?:본등기\s*위험|인수\s*확정|소유권\s*상실)|본등기\s*위험\s*높음|제척기간\s*내\s*보전",
        combined,
    ) and "가등기제척기간도과" not in reason_tags and "담보가등기말소" not in reason_tags:
        c_hits += 2
        reason_tags.append("보전가등기본등기위험")
        reasons.append("선순위 소유권이전 보전가등기 본등기 실행 위험 높음 — 낙찰 후 소유권 상실 고위험 보류")

    # [선순위가처분 C] 본안소송 승소 유력·소유권 상실 위험
    if "선순위가처분" in special_rights and re.search(
        r"본안.{0,15}승소\s*(?:유력|확정)|소유권\s*상실\s*위험|가처분\s*인수\s*확정",
        combined,
    ) and "가처분실효" not in reason_tags:
        c_hits += 2
        reason_tags.append("가처분소유권상실위험")
        reasons.append("선순위 처분금지가처분 본안 승소 유력 — 대법원 2000다29451상 매수인 소유권 상실 고위험")

    # [대지권미등기·별도등기 C] 토지별도등기 말소불가 고액 근저당 인수 / 분양대금 미납
    if "대지권미등기·별도등기" in special_rights and re.search(
        r"말소\s*불가.{0,20}(?:근저당|인수)|고액\s*(?:근저당|별도등기)\s*인수|분양대금\s*미납|대지사용권\s*없음\s*확정",
        combined,
    ) and "분양대금완납" not in reason_tags and "별도등기말소" not in reason_tags:
        c_hits += 2
        reason_tags.append("별도등기고액인수")
        reasons.append("토지별도등기 말소불가 고액 근저당 인수 또는 분양대금 미납 확정 — 취득원가 초과 고위험")

    # [위반건축물 C] 대규모 불법 증축·원상복구 불가·이행강제금 반복 부과·대출 불가
    if "위반건축물" in special_rights and re.search(
        r"원상복구\s*불가|대규모\s*불법\s*증축|이행강제금.{0,15}(?:반복|고액|누적)|대출\s*불가",
        combined,
    ) and "원상복구경미" not in reason_tags:
        c_hits += 2
        reason_tags.append("위반건축물고위험")
        reasons.append("대규모 위반건축물로 원상복구 불가·고액 이행강제금 반복 부과 및 대출 제한 — 고위험 보류")

    # [농취증·맹지 C] 맹지+건축불가 / 농취증 반려 확정·보증금 몰수
    if "농취증·맹지" in special_rights and re.search(
        r"건축\s*불가|통행로\s*승낙\s*불가|농취증\s*반려\s*확정|보증금\s*몰수\s*(?:위험\s*높|확정)|맹지.{0,15}개발\s*불가",
        combined,
    ) and "농취증발급가능" not in reason_tags and "통행로확보" not in reason_tags:
        c_hits += 2
        reason_tags.extend(["맹지건축불가", "농취증반려확정"])
        reasons.append("맹지 건축불가 또는 농취증 반려 확정(입찰보증금 몰수 위험) — 출구전략 부재 고위험")

    # [분묘기지권 C] 2001년 이전 설치 분묘 다수·개발 불가
    if "분묘기지권" in special_rights and re.search(
        r"분묘\s*다수|2001년\s*이전.{0,15}분묘|분묘기지권\s*성립\s*(?:유력|확정)|분묘.{0,15}개발\s*불가",
        combined,
    ) and "장사법이후분묘" not in reason_tags:
        c_hits += 2
        reason_tags.append("분묘기지권고위험")
        reasons.append("분묘 다수 소재 또는 2001년 이전 설치 분묘기지권 성립 유력 — 토지 개발·매각 제한 고위험")

    # [당해세·공매특수 C] 고액 당해세 인수 확정 / 명도소송 장기화 불가피
    if "당해세·공매특수" in special_rights and re.search(
        r"고액\s*당해세|당해세\s*인수\s*확정|조세채권\s*인수\s*확정|명도소송\s*장기화\s*불가피",
        combined,
    ) and "당해세전액충당" not in reason_tags:
        c_hits += 2
        reason_tags.append("당해세고액인수")
        reasons.append("고액 당해세·선순위 조세채권 인수 확정 또는 공매 명도소송 장기화 불가피 — 고위험 보류")

    # [재매각·명도리스크 C] 중대 권리하자·반복 대금미납·강제집행 저항 극심
    if "재매각·명도리스크" in special_rights and re.search(
        r"중대\s*(?:권리\s*)?하자|반복\s*대금\s*미납|인도명령\s*불가|명도\s*저항\s*극심|강제집행\s*난항",
        combined,
    ) and "단순자금미납재매각" not in reason_tags:
        c_hits += 2
        reason_tags.append("재매각중대하자")
        reasons.append("중대 권리하자에 따른 대금미납 재매각 또는 인도명령 불가·명도 저항 극심 — 고위험 보류")

    # [토지·임야·농지 C] 공식 토지특성정보상 맹지 또는 VWorld 인접필지 사유지 현황도로(사실상 맹지) 확인
    road_status_meta = str(metadata.get("road_status") or "").strip()
    road_audit_meta = metadata.get("road_legal_audit") if isinstance(metadata.get("road_legal_audit"), dict) else None
    if road_audit_meta and road_audit_meta.get("ok"):
        verdict = str(road_audit_meta.get("verdict") or "")
        if verdict in ("DE_FACTO_BLIND_LAND", "PRIVATE_ROAD_WARNING"):
            if "사도·현황도로주의" not in special_rights:
                special_rights.append("사도·현황도로주의")
            road_status_meta = "현황도로(사유지 주의)"

    if road_status_meta == "맹지" and "통행로확보" not in reason_tags:
        c_hits += 2
        reason_tags.append("맹지확인")
        reasons.append("국토교통부 토지특성정보상 도로 미접면(맹지) 확인 — 건축·진입 제한 고위험 보류 권장")

    if "사도·현황도로주의" in special_rights:
        c_hits += 2
        reason_tags.append("사도현황도로")
        if road_audit_meta and road_audit_meta.get("ok") and road_audit_meta.get("summary"):
            reasons.append(f"사유지 현황도로·사실상 맹지 주의 — {road_audit_meta['summary']}")
        else:
            reasons.append(
                "공부상 지목이 '임야·전·답'인 현황도로(사도) 기재 — 진입로 필지가 매각대상에 포함되지 않거나 타인 사유지라면 도로 매입·토지사용승낙서 없이는 건축 불가(사실상 맹지) 고위험"
            )

    if "인허가실효·복구주의" in special_rights:
        c_hits += 2
        reason_tags.append("산지전용실효")
        reasons.append(
            "과거 산지전용허가·개발행위허가 실효 확인 — 산지관리법상 복구의무 승계·복구비 부담 및 재허가 가능 여부를 관할 지자체 산림과에서 반드시 사전 확인해야 하는 고위험 사유"
        )

    if "재매각·명도리스크" in special_rights and re.search(
        r"매수신청보증금[^\n.]{0,20}(?:2할|3할|20%|30%)|입찰보증금\s*(?:20|30)%",
        combined,
    ):
        c_hits += 1
        reason_tags.append("대금미납재매각")
        reasons.append(
            "매수신청보증금 2할(20% 이상) 재매각 사건 — 전 낙찰자가 대금을 미납하고 보증금을 포기한 이력이 있어, 맹지·사도·분묘·인허가 실효 등 치명적 숨은 하자 여부를 최우선 검증해야 합니다"
        )

    if "분묘기지권" in special_rights and re.search(r"분묘\s*수기|분묘\s*다수|경계.{0,12}불분명", combined):
        c_hits += 1
        reason_tags.append("분묘기지권고위험")
        reasons.append(
            "분묘 수기 소재 및 지적경계 불분명 기재 — 본건 토지 내 포함 여부 측량과 2001년 장사법 시행 이전 설치(분묘기지권 성립) 여부를 현장 확인해야 합니다"
        )

    # [공용부분 미납 관리비 인수 리스크] 매수인 승계 금액에 따른 보수적 감점 (A등급 오판 원천 차단)
    unpaid_fee_won = 0
    if "미납관리비 인수주의" in special_rights:
        m_fee = re.search(
            r"(?:관리비|체납액)[^0-9]{0,20}(?:금\s*)?([0-9,]{5,})\s*원",
            combined,
        )
        if m_fee:
            try:
                unpaid_fee_won = int(m_fee.group(1).replace(",", ""))
            except ValueError:
                unpaid_fee_won = 0
        else:
            m_man = re.search(r"관리비[^0-9]{0,15}([0-9,]+)\s*만\s*원", combined)
            if m_man:
                try:
                    unpaid_fee_won = int(m_man.group(1).replace(",", "")) * 10000
                except ValueError:
                    unpaid_fee_won = 0

        fee_ratio = (unpaid_fee_won / min_price) if (unpaid_fee_won > 0 and min_price > 0) else 0.0
        reason_tags.append("미납관리비인수")
        if unpaid_fee_won >= 20_000_000 or fee_ratio >= 0.05:
            c_hits += 2
            man_txt = f"약 {unpaid_fee_won // 10000:,}만 원" if unpaid_fee_won > 0 else "고액"
            reasons.append(
                f"공용부분 미납 관리비({man_txt}) 매수인 인수 주의 — 대법원 판례(2001다8677)상 공용부분 연체 관리비는 낙찰자 승계 위험이 커 입찰가 산정 시 반드시 차감 필요"
            )
        else:
            c_hits += 1
            b_hits += 2
            man_txt = f"약 {unpaid_fee_won // 10000:,}만 원" if unpaid_fee_won > 0 else "미납 정황"
            reasons.append(
                f"공용부분 관리비 미납({man_txt}) 신고 확인 — 관리사무소 실사 및 공용/전유부분 구분 확인 필수"
            )

    # =========================================================================
    # Grade B indicators (field/court review worth doing — NOT bulk default!)
    # =========================================================================

    if re.search(
        r"성립\s*여부\s*불명|성립\s*미상|진위\s*불명|확인\s*불가|조사\s*필요|불분명|소명\s*부족",
        combined,
    ):
        b_hits += 2
        reason_tags.append("성립불명")
        reasons.append("권리 성립 여부 불명·미상 — 법원 기록 열람 및 현장 임장 시 높은 수익 기회 존재")

    if re.search(r"과다\s*신고|과다\s*유치권|감정가\s*대비\s*과다|시세\s*대비\s*과다|부풀", combined):
        b_hits += 2
        reason_tags.append("과다신고")
        reasons.append("감정가 대비 과다 유치권 신고 정황 — 실제 공사원가 검증 시 대폭 감액·협상 여지")

    # Non-generic special rights (exclude generic '당해세·공매특수' that appears on every bulk Onbid row)
    substantive_rights = [r for r in special_rights if r != "당해세·공매특수"]
    has_attached_docs = bool(metadata.get("documents"))

    if (substantive_rights or has_attached_docs) and (fail_count >= 2 or (appraisal_price > 0 and 0 < min_price and price_ratio <= 0.65)):
        b_hits += 2
        reason_tags.append("유찰마진")
        pct = int(round(price_ratio * 100)) if appraisal_price > 0 else 0
        if fail_count >= 2 and price_ratio <= 0.65:
            reasons.append(f"유찰 {fail_count}회 및 최저가율 {pct}% — 특수권리·서류 검토 시 안전마진 구간")
        elif fail_count >= 2:
            reasons.append(f"유찰 {fail_count}회 누적 — 가격 메리트 형성으로 임장 검토 가치 높음")
        else:
            reasons.append(f"감정가 대비 최저가율 {pct}% 이하 — 가격 할인폭이 커 정밀 검토 권장")

    if any(r in special_rights for r in ("지분", "법정지상권")) and re.search(
        r"협의\s*여지|공유물\s*분할|지료\s*청구|부당이득|우선매수|협상\s*가능|단독\s*점유",
        combined,
    ):
        b_hits += 2
        reason_tags.append("협의여지")
        reasons.append("지분·법정지상권 구조상 지료청구·공유물분할 등 협상 레버리지 확보 가능")

    if "선순위가등기" in special_rights and re.search(
        r"담보\s*가등기.{0,15}확인|보전.{0,10}담보.{0,10}불명|배당요구\s*여부\s*확인",
        combined,
    ):
        b_hits += 2
        reason_tags.append("가등기성격확인")
        reasons.append("선순위 가등기의 담보·보전 성격 및 배당요구 여부 확인 필요 — 법원 기록 열람 가치 높음")

    if "선순위가처분" in special_rights and re.search(
        r"본안\s*소송\s*확인|본안\s*진행\s*확인|가처분\s*사유\s*확인",
        combined,
    ):
        b_hits += 2
        reason_tags.append("가처분본안확인")
        reasons.append("선순위 가처분 본안소송 진행 경과 및 피보전권리 열람 필요 — 취하·패소 시 큰 수익 기회")

    if "대지권미등기·별도등기" in special_rights and re.search(
        r"분양대금\s*확인|대지권\s*사유\s*확인|별도등기\s*확인",
        combined,
    ):
        b_hits += 2
        reason_tags.append("대지권확인필요")
        reasons.append("분양대금 납부 현황 및 토지별도등기 말소 조건 확인 시 저평가 매입 여지 존재")

    if "위반건축물" in special_rights and re.search(
        r"이행강제금\s*확인|원상복구\s*비용\s*확인|시정명령\s*확인",
        combined,
    ):
        b_hits += 2
        reason_tags.append("이행강제금확인")
        reasons.append("관할 지자체 이행강제금 규모 및 원상복구 비용 확인 시 안전마진 확보 가능")

    if "농취증·맹지" in special_rights and re.search(
        r"농취증\s*반려\s*조건부|조건부\s*발급|원상복구\s*조건|통행로\s*확인|현황도로\s*확인",
        combined,
    ):
        b_hits += 2
        reason_tags.extend(["농취증조건부", "맹지통행확인"])
        reasons.append("농취증 조건부 발급 요건 또는 맹지 통행로 현황 임장 확인 시 저평가 공략 가능")

    if "분묘기지권·제시외" in special_rights and re.search(
        r"설치\s*시기\s*확인|연고자\s*확인|제시외.{0,15}확인",
        combined,
    ):
        b_hits += 2
        reason_tags.append("분묘시기확인")
        reasons.append("분묘 설치 시기(2001년 전후) 및 제시외 물건 범위 현장 확인 시 협상·개발 여지 존재")

    if "당해세·공매특수" in special_rights and re.search(
        r"당해세.{0,15}확인|배분요구\s*확인|공매.{0,15}확인|점유자\s*확인",
        combined,
    ):
        b_hits += 2
        reason_tags.append("공매배분확인")
        reasons.append("온비드 공매 당해세·배분요구 내역 및 명도 조건 사전 확인 시 저평가 매입 기회")

    if "재매각·명도리스크" in special_rights and re.search(
        r"미납\s*사유\s*확인|재매각\s*사유\s*확인|명도\s*협의\s*확인",
        combined,
    ):
        b_hits += 2
        reason_tags.append("재매각사유확인")
        reasons.append("전 매수인 대금미납 사유 열람 및 점유자 명도 협의 타진 가치 높음")

    # =========================================================================
    # Compound High-Risk Penalty (prevents B-74 inflation on multi-right landmines!)
    # =========================================================================
    substantive_rights_all = [r for r in special_rights if r != "당해세·공매특수"]
    has_share_right = any("지분" in r for r in special_rights)
    if len(substantive_rights_all) >= 3:
        c_hits += 3
        reason_tags.append("복합특수권리중첩")
        reasons.append(
            f"복합 특수권리 {len(substantive_rights_all)}종({', '.join(substantive_rights_all[:4])}) 동시 중첩 — 권리 해결 난이도가 매우 높은 고위험 물건"
        )
    elif len(substantive_rights_all) >= 2 and fail_count >= 5:
        c_hits += 3
        reason_tags.append("다수유찰복합권리")
        reasons.append(
            f"특수권리 {len(substantive_rights_all)}종 + 유찰 {fail_count}회 누적(초저가 장기 유찰) — 숨은 하자·매각 제한 고위험 주의"
        )
    elif fail_count >= 6 and substantive_rights_all:
        c_hits += 2
        reason_tags.append("장기유찰주의")
        reasons.append(f"유찰 {fail_count}회 누적 및 특수권리 존재 — 시장에서 반복 외면된 사유(맹지·분묘·지분·인수금) 정밀 확인 필수")
    elif "분묘기지권" in special_rights and has_share_right:
        c_hits += 2
        reason_tags.append("분묘지분중첩")
        reasons.append("분묘기지권과 공유지분이 동시 존재 — 출구전략(분할·개장) 난이도 높음")

    # =========================================================================
    # Determine Grade & Score (4 realistic tiers + Core-Document A-Grade Lock!)
    # =========================================================================
    raw_docs_meta = metadata.get("documents") or []
    has_registry_doc = any(
        isinstance(d, dict) and str(d.get("doc_type") or "") == "등기부등본"
        for d in raw_docs_meta
    )
    has_spec_doc = any(
        isinstance(d, dict) and str(d.get("doc_type") or "") in ("매각물건명세서", "재산명세서", "공매재산명세서")
        for d in raw_docs_meta
    )
    missing_core_docs = (not has_registry_doc) and (not has_spec_doc)

    if a_hits >= 2 and c_hits == 0:
        if missing_core_docs:
            # LOCK A-grade when both 등기부등본 & 매각물건명세서 are missing!
            grade = "B"
            score = 66
            reasons.append(
                "핵심서류 미확인(등기부등본·매각물건명세서 부재) — 말소기준권리 및 기타 인수권리 확인 불가로 A등급 부여 보류(예비검토)"
            )
        else:
            grade = "A"
            base = 82 + min(10, (a_hits - 2) * 3) + (4 if (fail_count >= 2 or price_ratio <= 0.65) else 0)
            score = max(80, min(96, base))
    elif (
        (not missing_core_docs)
        and c_hits == 0
        and (not substantive_rights_all)
        and (not has_share_right)
        and (fail_count >= 2 or (0 < price_ratio <= 0.65))
    ):
        grade = "A"
        road_bonus = 3 if road_status_meta == "접도(차량가능)" else 0
        disc_bonus = 4 if (0 < price_ratio <= 0.55) else (2 if (0 < price_ratio <= 0.65) else 0)
        score = max(80, min(90, 81 + road_bonus + disc_bonus))
        pct_txt = f"{round(price_ratio * 100)}%" if 0 < price_ratio <= 1.0 else "-"
        reasons.append(
            f"핵심서류 확보·인수위험 특수권리 미탐지 + 저평가 안전마진(유찰 {fail_count}회·최저가율 {pct_txt}) — 우선 공략 검토 추천"
        )
    elif (not missing_core_docs) and c_hits == 0 and (not substantive_rights_all) and (not has_share_right):
        grade = "B"
        road_bonus = 3 if road_status_meta == "접도(차량가능)" else 0
        score = max(60, min(76, (69 if (fail_count >= 1 or (0 < price_ratio <= 0.80)) else 62) + road_bonus))
        reasons.append(
            "핵심서류(매각물건명세서·등기부) 확보 및 특이 인수권리 미탐지 — 시세·현장 비교 후 입찰 검토"
        )
    elif c_hits >= 2 and a_hits < 2:
        grade = "C"
        base = 44 - min(22, (c_hits - 2) * 7) - min(10, len(substantive_rights_all) * 2) - (5 if "고액선순위임차인" in reason_tags else 0)
        if fail_count in (2, 3, 4) and price_ratio <= 0.55 and len(substantive_rights_all) <= 2:
            base += 5
        score = max(15, min(49, base))
    elif a_hits >= 2 and c_hits >= 2:
        grade = "B"
        score = 64 if not missing_core_docs else 58
        reasons.append("서류상 허점과 적법 성립·인수 위험 정황이 혼재하여 법원 기록 정밀 열람 필수")
    elif b_hits >= 2 or (substantive_rights and (fail_count >= 1 or price_ratio <= 0.80)):
        grade = "B"
        road_bonus = 4 if road_status_meta == "접도(차량가능)" else 0
        fail_bonus = 4 if fail_count in (1, 2, 3) else (1 if fail_count == 4 else -4)
        risk_pen = min(10, len(substantive_rights_all) * 4)
        base = 58 + min(10, b_hits * 2) + road_bonus + fail_bonus - risk_pen
        score = max(52, min(72 if missing_core_docs else 78, base))
        if missing_core_docs:
            reasons.append(
                "등기부등본·매각물건명세서 미확보 — 말소기준권리 및 기타 인수권리 확인 불가 (서류 확보 후 최종 입찰 판단 필수)"
            )
    else:
        grade = "미분석"
        score = 0
        reasons.append("정밀 서류(등기부등본·매각물건명세서) 분석 전 일반 수집 물건 — 핵심 서류 확인 후 입찰 판단 권장")

    # Deduplicate tags preserving order
    dedup_tags = list(dict.fromkeys(reason_tags))

    if not reasons:
        reasons.append("상세 공고 및 매각물건명세서 확인 후 입찰 판단 권장")

    rights_label = ", ".join(special_rights) if special_rights else "일반물건"
    if grade == "A":
        summary = f"[A등급 공략근거 포착] {rights_label} 서류상 명백한 허점·공략 포인트 탐지 (점수 {score})"
    elif grade == "B":
        summary = f"[B등급 임장·검토가치] {rights_label} 성립 불명·저평가 마진 구간 — 열람·현장 확인 권장 (점수 {score})"
    elif grade == "C":
        summary = f"[C등급 고위험·보류] {rights_label} 적법 성립·맹지·인수 부담 확인 — 보수적 접근·보류 권장 (점수 {score})"
    else:
        summary = f"[미분석 일반수집] {rights_label} 기본 공고만 수집됨 — 상세 서류 확인 전 등급 미부여"

    precedents = get_precedents_for_signals(special_rights, dedup_tags)
    ordinance_query, ordinance_url = build_ordinance_link(
        region,
        property_type,
        address=str(metadata.get("address") or ""),
    )
    checklist = get_killer_checklist(special_rights, grade, dedup_tags)

    return {
        "special_rights": special_rights,
        "signal_grade": grade,
        "signal_score": score,
        "signal_summary": summary,
        "signal_reasons": reasons,
        "precedents": precedents,
        "ordinance_query": ordinance_query,
        "ordinance_url": ordinance_url,
        "checklist": checklist,
        "analysis_engine": "rule",
        "_reason_tags": dedup_tags,
    }


def _call_gemini_analysis(
    raw_text: str,
    metadata: dict[str, Any],
    gemini_api_key: str,
    rate_limit_seconds: float,
) -> dict[str, Any] | None:
    """Call Gemini 2.0 Flash REST API with rate limiting. Return parsed JSON dict or None on failure."""
    try:
        import requests
    except ImportError:
        return None

    limiter = _get_rate_limiter(rate_limit_seconds)
    limiter.wait()

    rights_schema = "|".join(f'"{r}"' for r in ALL_SPECIAL_RIGHTS)
    prompt = (
        "당신은 대한민국 부동산 경매·공매 12대 특수물건(유치권, 법정지상권, 지분, 선순위임차인, 선순위가등기, "
        "선순위가처분, 대지권미등기·별도등기, 위반건축물, 농취증·맹지, 분묘기지권·제시외, 당해세·공매특수, "
        "재매각·명도리스크) 전문 법률 분석가입니다.\n"
        "아래 물건 텍스트와 메타데이터를 분석하여 반드시 JSON 객체만 반환하세요.\n"
        "등급 기준:\n"
        "- A (80~96점): 서류상 명백한 공략 허점(압류후 점유·폐문부재·허위유치권, 선순위가등기 10년 제척기간 도과·담보가등기 배당요구, "
        "무상거주확인서·가장임차인·전액배당소멸, 법정지상권 불성립, 2001년 장사법 이후 분묘, 분양대금 완납, 위반건축물 원상복구 경미, 단순자금미납 재매각 등)\n"
        "- B (55~79점): 임장·열람 가치 높음(성립여부 불명, 과다신고, 유찰 2회 이상 또는 최저가율 65% 이하 마진, 지분·법정지상권 협의 여지, "
        "농취증 조건부·맹지 통행로 확인, 이행강제금 확인, 온비드 공매 당해세·배분요구 확인, 가처분 본안소송 확인 등)\n"
        "- C (15~54점): 고위험/보류(적법 점유·근거 명확 유치권, 고액 선순위임차인 전액 인수, 보전가등기 본등기 위험, 토지별도등기 말소불가 고액 근저당, "
        "맹지 건축불가·분묘 다수, 고액 당해세 인수 확정, 재매각 중대하자 등)\n\n"
        "반환 JSON 스키마:\n"
        f'{{"special_rights": [{rights_schema}], '
        '"signal_grade": "A"|"B"|"C", '
        '"signal_score": 0~100 정수, '
        '"signal_summary": "한 줄 핵심 요약", '
        '"signal_reasons": ["근거1", "근거2"], '
        '"reason_tags": ["관련태그1", "관련태그2"]}}\n\n'
        f"메타데이터: {json.dumps(metadata, ensure_ascii=False)}\n"
        f"원문:\n{raw_text[:6000]}"
    )

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json",
        },
    }

    try:
        resp = requests.post(
            GEMINI_API_URL,
            params={"key": gemini_api_key},
            json=payload,
            timeout=30,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            return None
        parts = candidates[0].get("content", {}).get("parts") or []
        if not parts:
            return None
        text_out = parts[0].get("text", "").strip()
        if not text_out:
            return None
        # Strip markdown fences if present
        if text_out.startswith("```"):
            text_out = re.sub(r"^```(?:json)?\s*|\s*```$", "", text_out, flags=re.DOTALL).strip()
        parsed = json.loads(text_out)
        if not isinstance(parsed, dict):
            return None
        return parsed
    except Exception:
        return None


def analyze_property_text(
    raw_text: str,
    metadata: dict | None = None,
    use_gemini: bool = False,
    gemini_api_key: str = "",
    rate_limit_seconds: float = DEFAULT_RATE_LIMIT_SECONDS,
) -> dict:
    """Analyze auction/public-sale property text and return structured signal output."""
    meta = dict(metadata or {})
    rule_result = _rule_based_analyze(raw_text, meta)
    rule_tags = rule_result.pop("_reason_tags", [])

    if use_gemini and (gemini_api_key or "").strip():
        gem = _call_gemini_analysis(
            raw_text=raw_text,
            metadata=meta,
            gemini_api_key=gemini_api_key.strip(),
            rate_limit_seconds=rate_limit_seconds,
        )
        if gem:
            g_rights = [
                r for r in (gem.get("special_rights") or []) if r in _VALID_RIGHTS_SET
            ] or rule_result["special_rights"]

            g_grade = str(gem.get("signal_grade") or "").upper()
            if g_grade not in ("A", "B", "C"):
                g_grade = rule_result["signal_grade"]

            try:
                g_score = int(gem.get("signal_score"))
            except (TypeError, ValueError):
                g_score = rule_result["signal_score"]

            # Clamp score to grade band
            if g_grade == "A":
                g_score = max(80, min(96, g_score))
            elif g_grade == "B":
                g_score = max(55, min(79, g_score))
            else:
                g_score = max(15, min(54, g_score))

            g_summary = str(gem.get("signal_summary") or "").strip() or rule_result["signal_summary"]
            g_reasons = [
                str(r).strip() for r in (gem.get("signal_reasons") or []) if str(r).strip()
            ] or rule_result["signal_reasons"]
            g_tags = [
                str(t).strip() for t in (gem.get("reason_tags") or []) if str(t).strip()
            ] or rule_tags

            region = str(meta.get("region") or "")
            property_type = str(meta.get("property_type") or "")
            ordinance_query, ordinance_url = build_ordinance_link(
                region,
                property_type,
                address=str(meta.get("address") or ""),
            )

            return {
                "special_rights": g_rights,
                "signal_grade": g_grade,
                "signal_score": g_score,
                "signal_summary": g_summary,
                "signal_reasons": g_reasons,
                "precedents": get_precedents_for_signals(g_rights, g_tags),
                "ordinance_query": ordinance_query,
                "ordinance_url": ordinance_url,
                "checklist": get_killer_checklist(g_rights, g_grade, g_tags),
                "analysis_engine": "gemini",
            }

    return rule_result
