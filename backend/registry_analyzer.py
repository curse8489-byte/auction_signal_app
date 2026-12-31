"""Korean Real Estate Registry (등기부등본 / 등기사항전부증명서) Analyzer.

Supports BOTH:
1. Real multi-line 인터넷등기소 (iros.go.kr) PDF extracted text (갑구 · 을구 · 말소 순위 제거)
2. Single-line structured registry records (e.g., Onbid official API `rgstPrmrInfList`)

ZERO synthetic/fake entries: if no real registry entries are found, honestly reports 미확인.
"""
from __future__ import annotations

import re
from typing import Any

# Rights that qualify as 말소기준권리 (earliest active date wins)
_BASE_RIGHT_KEYWORDS = (
    "근저당권",
    "저당권",
    "가압류",
    "압류",
    "담보가등기",
    "임의경매개시결정",
    "강제경매개시결정",
    "경매개시결정",
    "공매공고",
)

# Rights that are assumed if registered prior to 말소기준권리
_SENIOR_ASSUME_KEYWORDS = (
    "소유권이전청구권가등기",
    "가등기",
    "처분금지가처분",
    "가처분",
    "전세권",
    "지상권",
    "지역권",
    "환매특약",
    "임차권등기",
    "주택임차권",
    "상가임차권",
    "예고등기",
    "신탁",
)

# Rights that can survive even after base right in special legal exceptions
_POST_BASE_EXCEPTION_KEYWORDS = (
    "건물철거",
    "토지인도",
    "유치권",
    "법정지상권",
    "신탁",
)

_DATE_RE = re.compile(r"(20\d{2}|19\d{2})\s*[년.\-/]\s*(\d{1,2})\s*[월.\-/]\s*(\d{1,2})\s*일?")
_AMOUNT_RE = re.compile(
    r"(?:채권최고액|청구금액|전세금|임차보증금|보증금|채권액|설정금액|금)\s*[:：]?\s*"
    r"(?:금\s*)?([0-9,]+(?:\s*억(?:\s*[0-9,]+\s*만)?|\s*만)?)\s*원"
)

_RIGHT_CANDIDATES = [
    "소유권이전청구권가등기",
    "담보가등기",
    "처분금지가처분",
    "점유이전금지가처분",
    "임의경매개시결정",
    "강제경매개시결정",
    "경매개시결정",
    "근저당권설정",
    "근저당권이전",
    "근저당권변경",
    "근저당권",
    "저당권설정",
    "저당권",
    "가압류",
    "압류",
    "가처분",
    "가등기",
    "전세권설정",
    "전세권",
    "지상권설정",
    "지상권",
    "지역권",
    "임차권등기명령",
    "주택임차권",
    "상가임차권",
    "임차권등기",
    "환매특약",
    "예고등기",
    "신탁등기",
    "신탁",
]


def _normalize_date(match: re.Match[str]) -> str:
    y, m, d = int(match.group(1)), int(match.group(2)), int(match.group(3))
    return f"{y:04d}-{m:02d}-{d:02d}"


def _parse_amount_won(text: str) -> int:
    m = _AMOUNT_RE.search(text)
    if not m:
        return 0
    raw = m.group(1).replace(",", "").replace(" ", "")
    if "억" in raw:
        parts = raw.split("억")
        eok = int(parts[0]) if parts[0].isdigit() else 0
        man_str = parts[1].replace("만", "")
        man = int(man_str) if man_str.isdigit() else 0
        return eok * 100_000_000 + man * 10_000
    if "만" in raw:
        num = raw.replace("만", "")
        return int(num) * 10_000 if num.isdigit() else 0
    return int(raw) if raw.isdigit() else 0


def _classify_section(right_name: str, current_section: str) -> str:
    if any(k in right_name for k in ("근저당", "저당", "전세권", "지상권", "지역권", "임차권")):
        return "을구"
    if any(k in right_name for k in ("압류", "가압류", "가처분", "가등기", "경매", "소유권", "환매", "예고", "신탁")):
        return "갑구"
    return current_section or "갑구"


def _detect_right_name(line: str) -> str:
    for cand in _RIGHT_CANDIDATES:
        if cand in line:
            if cand.endswith(("설정", "등기")) and cand not in ("가등기", "임차권등기", "예고등기", "담보가등기", "소유권이전청구권가등기"):
                return cand[:-2]
            return cand
    return ""


def _extract_holder(text: str) -> str:
    m = re.search(
        r"(?:근저당권자|채권자|권리자|전세권자|가등기권자|임차권자|수탁자|처분청|압류권자)\s*[:：]?\s*([가-힣A-Za-z0-9()주식회사㈜·\s]{2,28})",
        text,
    )
    if m:
        val = re.split(r"(?:\s{2,}|주소|주민|사업자|등록번호|금\s*[0-9])", m.group(1).strip())[0].strip()
        if val:
            return val[:28]
    m_org = re.search(
        r"([가-힣A-Za-z0-9]+(?:은행|농협|수협|신협|새마을금고|캐피탈|저축은행|보증공사|보증보험|자산관리공사|세무서|구청|시청|군청|신탁|공사|공단))",
        text,
    )
    if m_org:
        return m_org.group(1)[:28]
    return "-"


def _collect_cancelled_ranks(lines: list[str]) -> set[tuple[str, str]]:
    """Collect (section, rank_no) pairs that were explicitly cancelled (말소) in 갑구/을구."""
    cancelled: set[tuple[str, str]] = set()
    cur_sec = "갑구"
    for ln in lines:
        s = ln.strip()
        if "을 구" in s or "을구" in s or "소유권 이외의 권리" in s:
            cur_sec = "을구"
        elif "갑 구" in s or "갑구" in s or "소유권에 관한 사항" in s:
            cur_sec = "갑구"
        for m in re.finditer(r"(\d+(?:-\d+)?)\s*번\s*[가-힣]{2,14}\s*말소", s):
            cancelled.add((cur_sec, m.group(1)))
    return cancelled


def analyze_registry_text(
    raw_text: str,
    metadata: dict[str, Any] | None = None,
    source_label: str = "등기부등본 PDF",
) -> dict[str, Any]:
    """Parse real Korean 등기부등본 (multi-line iros PDF OR single-line Onbid API list).

    NEVER generates synthetic/fake registry entries.
    """
    text = raw_text or ""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    cancelled_ranks = _collect_cancelled_ranks(lines)

    entries: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, str]] = set()
    current_section = "갑구"
    i = 0

    while i < len(lines):
        line = lines[i]
        if "을 구" in line or "을구" in line or "소유권 이외의 권리" in line:
            current_section = "을구"
            i += 1
            continue
        if "갑 구" in line or "갑구" in line or "소유권에 관한 사항" in line:
            current_section = "갑구"
            i += 1
            continue
        if "표 제 부" in line or "표제부" in line:
            current_section = "표제부"
            i += 1
            continue
        if current_section == "표제부":
            i += 1
            continue

        # Skip explicit cancellation / alteration / header lines
        if re.search(r"말소(?:등기)?|해지|해제", line) and "말소기준" not in line and "소멸" not in line:
            i += 1
            continue

        # Check if this line starts a registry right entry
        right_name = _detect_right_name(line)
        if not right_name:
            i += 1
            continue

        # Ignore pure ownership transfer unless it's a share/trust note
        if right_name in ("근저당권이전", "근저당권변경"):
            i += 1
            continue

        # Check rank number at line start or previous line
        rank_no = ""
        rm = re.match(r"^(\d+(?:-\d+)?)\s+", line)
        if rm:
            rank_no = rm.group(1)
        elif i > 0 and re.fullmatch(r"\d+(?:-\d+)?", lines[i - 1]):
            rank_no = lines[i - 1]

        sec = _classify_section(right_name, current_section)
        if rank_no and (sec, rank_no) in cancelled_ranks:
            i += 1
            continue

        # Gather up to 5 subsequent lines belonging to this multi-line iros table row
        block_lines = [line]
        j = i + 1
        while j < min(len(lines), i + 6):
            nxt = lines[j]
            if any(h in nxt for h in ("갑 구", "갑구", "을 구", "을구", "표제부", "요약정보")):
                break
            if re.fullmatch(r"\d+(?:-\d+)?", nxt) or (re.match(r"^\d+(?:-\d+)?\s+", nxt) and _detect_right_name(nxt)):
                break
            if j > i + 1 and _detect_right_name(nxt) and _DATE_RE.search(nxt):
                break
            block_lines.append(nxt)
            j += 1

        block = " ".join(block_lines)
        # Skip if block itself says cancelled/deleted
        if re.search(r"\d+번\s*[가-힣]+말소|등기\s*말소", block):
            i = j
            continue

        dm = _DATE_RE.search(block)
        if not dm:
            i += 1
            continue

        date_str = _normalize_date(dm)
        amount = _parse_amount_won(block)
        holder = _extract_holder(block)
        dedup_key = (date_str, sec, right_name)
        if dedup_key not in seen_keys:
            seen_keys.add(dedup_key)
            entries.append(
                {
                    "date": date_str,
                    "section": sec,
                    "right": right_name,
                    "holder": holder,
                    "amount_won": amount,
                    "note": block[:140],
                    "status": "확인필요",
                    "reason": "",
                }
            )
        i = j if len(block_lines) > 1 else i + 1

    # Also detect ownership share / trust warnings from raw registry text
    reg_flags: list[str] = []
    if re.search(r"신탁원부|수탁자|부동산담보신탁|관리신탁", text):
        reg_flags.append("신탁등기 확인 — 수탁자 동의 없는 임대차·처분 무효 주의")
    if re.search(r"공유자|지분\s*\d+\s*분의\s*\d+|지분\s*\d+/\d+|소유권일부이전", text):
        reg_flags.append("등기부 갑구 공유지분(일부이전) 기재 확인")

    return _evaluate_entries(entries, synthesized=False, source_label=source_label, extra_flags=reg_flags)


def _evaluate_entries(
    entries: list[dict[str, Any]],
    synthesized: bool = False,
    source_label: str = "등기부등본 PDF",
    extra_flags: list[str] | None = None,
) -> dict[str, Any]:
    entries.sort(key=lambda e: e.get("date", "9999-99-99"))

    base_entry: dict[str, Any] | None = None
    for e in entries:
        r = e["right"]
        if any(k in r for k in _BASE_RIGHT_KEYWORDS):
            base_entry = e
            break

    base_date = base_entry["date"] if base_entry else None
    assumed_count = 0
    extinguished_count = 0

    for e in entries:
        r = e["right"]
        d = e["date"]
        note = e.get("note", "")

        if base_entry is not None and e is base_entry:
            e["status"] = "말소기준"
            e["reason"] = "최선순위 담보·압류 권리 (매각으로 소멸, 이후 후순위 권리 일괄 말소)"
            extinguished_count += 1
            continue

        if base_date is None:
            if any(k in r for k in ("신탁", "가등기", "가처분", "전세권", "지상권", "임차권")):
                e["status"] = "인수위험"
                e["reason"] = "말소기준권리 미확인 상태에서 인수 가능 권리 — 원문 확인 필수"
                assumed_count += 1
            else:
                e["status"] = "확인필요"
                e["reason"] = "말소기준권리 확인 필요"
            continue

        if d < base_date:
            if any(k in r for k in _SENIOR_ASSUME_KEYWORDS):
                e["status"] = "인수위험"
                if "신탁" in r:
                    e["reason"] = "선순위 신탁등기 — 소유권이 수탁자에게 있어 공매/경매 효력·인수 여부 필수 확인"
                elif "전세권" in r:
                    e["reason"] = "말소기준권리 이전 선순위 전세권 — 배당요구 미제출 시 매수인 전액 인수"
                elif "가등기" in r:
                    e["reason"] = "말소기준권리 이전 선순위 가등기 — 소유권이전청구권 보전가등기면 매수인 소유권 상실 위험"
                elif "가처분" in r:
                    e["reason"] = "말소기준권리 이전 선순위 가처분 — 본안 소송 패소 시 소유권 상실 위험"
                else:
                    e["reason"] = "말소기준권리 이전 선순위 설정 — 매수인 인수 위험 높음"
                assumed_count += 1
            else:
                e["status"] = "소멸"
                e["reason"] = "매각으로 말소 대상 (단, 당해세·조세 압류 배분순위 확인)"
                extinguished_count += 1
        else:
            if any(k in r or k in note for k in _POST_BASE_EXCEPTION_KEYWORDS):
                e["status"] = "인수위험"
                e["reason"] = "후순위이나 예외적 인수 가능 권리(건물철거/토지인도/신탁 등) — 별도 확인 필수"
                assumed_count += 1
            else:
                e["status"] = "소멸"
                e["reason"] = "말소기준권리 이후 후순위 권리 — 매각(잔금납부)으로 자동 말소"
                extinguished_count += 1

    if not entries:
        risk_level = "미확인"
        summary = "등기부등본 PDF(또는 온비드 등기권리목록)가 아직 분석되지 않았습니다. 등기부등본 PDF를 업로드하면 갑구·을구 말소기준권리를 즉시 분석합니다."
    elif assumed_count > 0:
        risk_level = "주의"
        summary = f"[{source_label}] 말소기준권리 이전(또는 예외) 인수위험 권리 {assumed_count}건이 탐지되었습니다. 원문 정밀 확인이 필수입니다."
    else:
        risk_level = "양호"
        summary = f"[{source_label}] 등기부상 말소기준권리({base_entry['date']} {base_entry['right']}) 이전의 인수위험 권리가 탐지되지 않았습니다. (단, 미등기 임차인·유치권·관리비는 별도 확인)"

    if extra_flags:
        summary += " | " + " / ".join(extra_flags)

    return {
        "synthesized": synthesized,
        "source_label": source_label,
        "base_right": base_entry,
        "assumed_count": assumed_count,
        "extinguished_count": extinguished_count,
        "risk_level": risk_level,
        "summary": summary,
        "extra_flags": extra_flags or [],
        "entries": entries,
    }
