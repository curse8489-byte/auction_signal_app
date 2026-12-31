"""Onbid live status verification & 공매재산명세서 A4 PDF auto-extractor (0-won local)."""
from __future__ import annotations

import html
import json
import logging
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import requests

from backend.config import DATA_DIR, DB_PATH, DOCS_DIR, ensure_directories
from backend.database import (
    add_property_document,
    get_property,
    get_setting,
    save_registry_analysis,
    upsert_property,
)
from backend.ingest_onbid import ONBID_DETAIL_URL, fetch_onbid_detail_and_attach
from backend.registry_analyzer import analyze_registry_text
from backend.signal_engine import analyze_property_text, detect_co_ownership_share

logger = logging.getLogger(__name__)

ONBID_DOCS_DIR = DATA_DIR / "onbid_docs"
ONBID_ACTIVE_LIST_URL = (
    "https://www.onbid.co.kr/op/cltrpbancinf/clbtcltrclg/cltrclbtcltrclg/"
    "CltrClbtCltrClgController/inqCltrClbtRlstClg.do"
)
ONBID_BID_RESULT_URL = (
    "https://www.onbid.co.kr/op/cltrpbancinf/bidrsltmng/cltrbidrslt/"
    "CltrBidRsltController/cltrBidRsltClg.do"
)
CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
]
TERMINAL_ONBID_KEYWORDS = ("낙찰", "매각", "공매취소", "취소", "중지", "수의계약완료")


def _find_chrome() -> str | None:
    for c in CHROME_CANDIDATES:
        if os.path.exists(c):
            return c
    return None


def _safe_int(val: Any, default: int = 0) -> int:
    if val is None:
        return default
    s = re.sub(r"[^0-9]", "", str(val))
    return int(s) if s else default


def _fmt_dt(raw: str) -> str:
    s = re.sub(r"[^0-9]", "", str(raw or ""))
    if len(s) >= 12:
        return f"{s[:4]}-{s[4:6]}-{s[6:8]} {s[8:10]}:{s[10:12]}"
    if len(s) >= 8:
        return f"{s[:4]}-{s[4:6]}-{s[6:8]}"
    return str(raw or "").strip()


def _extract_pdf_text_for_property(prop: dict[str, Any]) -> str:
    """Read text from locally cached 감정평가서 PDFs for cross-checking share/rights."""
    docs = prop.get("documents") or []
    texts: list[str] = []
    try:
        import fitz  # PyMuPDF
    except Exception:
        return ""
    for d in docs:
        url = str(d.get("url") or "")
        # Never scan our own generated 공매재산명세서.pdf to prevent self-feedback loops
        if url.startswith("/media/onbid_docs/"):
            continue
        file_path: Path | None = None
        if url.startswith("/media/docs/"):
            rel = url.replace("/media/docs/", "", 1)
            file_path = DOCS_DIR / rel
        if file_path and file_path.exists() and file_path.suffix.lower() == ".pdf":
            try:
                pdf = fitz.open(str(file_path))
                page_txts = []
                for idx in range(min(len(pdf), 25)):
                    page_txts.append(pdf[idx].get_text("text") or "")
                pdf.close()
                joined = "\n".join(page_txts).strip()
                if joined:
                    texts.append(joined)
            except Exception as exc:
                logger.debug("PDF text read failed (%s): %s", file_path.name, exc)
    return "\n\n".join(texts)


def verify_onbid_live_status(mng_no: str) -> dict[str, Any]:
    """Query live onbid.co.kr endpoints for real-time active rounds and bid results."""
    clean_no = re.sub(r"^온비드-", "", str(mng_no or "").strip())
    now = datetime.now()
    now_ymdh = now.strftime("%Y-%m-%d %H:%M")
    today_ymd = now.strftime("%Y-%m-%d")
    past_365 = (now - timedelta(days=365)).strftime("%Y-%m-%d")
    future_180 = (now + timedelta(days=180)).strftime("%Y-%m-%d")

    sess = requests.Session()
    sess.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "X-Requested-With": "XMLHttpRequest",
            "Referer": "https://www.onbid.co.kr/",
        }
    )

    active_rounds: list[dict[str, Any]] = []
    bid_results: list[dict[str, Any]] = []
    errors: list[str] = []

    try:
        r_act = sess.post(
            ONBID_ACTIVE_LIST_URL,
            data={
                "pageIndex": "1",
                "srchCltrMnmtNo": clean_no,
                "searchCltrMnmtNoYn": "Y",
                "srchBidPerdBgngDt": (now - timedelta(days=7)).strftime("%Y-%m-%d"),
                "srchBidPerdEndDt": future_180,
                "srchSortType": "ASC",
            },
            timeout=15,
        )
        r_act.raise_for_status()
        j_act = r_act.json()
        active_rounds = j_act.get("cltrInfVOList") or []
    except Exception as exc:
        errors.append(f"진행목록 조회 실패: {exc}")

    try:
        r_rslt = sess.post(
            ONBID_BID_RESULT_URL,
            data={
                "pageIndex": "1",
                "srchOpbdBgdd": past_365,
                "srchOpbdEndd": today_ymd,
                "srchCltrMnmtNo": clean_no,
                "srchSortType": "DESC",
            },
            timeout=15,
        )
        r_rslt.raise_for_status()
        j_rslt = r_rslt.json()
        bid_results = j_rslt.get("cltrBidRsltClgInfVOList") or []
    except Exception as exc:
        errors.append(f"입찰결과 조회 실패: {exc}")

    if errors and not active_rounds and not bid_results:
        return {
            "ok": False,
            "mng_no": clean_no,
            "is_closed": False,
            "live_status": "확인실패",
            "reason": " / ".join(errors),
            "active_rounds": [],
            "bid_results": [],
            "verified_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        }

    # Check if any bid result has a terminal win/cancel status
    latest_win: dict[str, Any] | None = None
    for br in bid_results:
        st_nm = str(br.get("pbctStatNm") or "")
        if any(k in st_nm for k in TERMINAL_ONBID_KEYWORDS):
            latest_win = br
            break

    # Pick earliest active round if present
    active_pbanc_nos = {str(a.get("onbidPbancNo") or "") for a in active_rounds if a.get("onbidPbancNo")}
    same_notice_closed = False
    if latest_win and active_pbanc_nos:
        win_pbanc = str(latest_win.get("onbidPbancNo") or "")
        if win_pbanc and win_pbanc in active_pbanc_nos:
            same_notice_closed = True

    is_closed = False
    live_status = "진행중"
    reason = ""
    prior_win_notice = ""
    earliest_round: dict[str, Any] | None = None

    if not active_rounds or same_notice_closed:
        is_closed = True
        if latest_win:
            st_nm = str(latest_win.get("pbctStatNm") or "낙찰")
            exct_dt = str(latest_win.get("pbctExctDt") or latest_win.get("pbctExctPrcsDt") or "")[:16]
            bid_amt = str(latest_win.get("onbidBidAmt") or "-")
            live_status = "낙찰/종결"
            reason = f"온비드 실웹 확인: {st_nm} (개찰 {exct_dt}, 낙찰가 {bid_amt}원)"
        else:
            live_status = "목록제외(종결·취소)"
            reason = "온비드 실웹 진행 목록에서 제외됨 (낙찰·공매취소·종결)"
    else:
        # Sort active rounds ascending by bid end date / pbctCdtnNo
        def _round_sort_key(a: dict[str, Any]) -> tuple[str, int]:
            end_dt = _fmt_dt(a.get("cltrBidEndDt") or a.get("pbctDdlnDt") or "")
            return (end_dt or "9999-99-99 99:99", _safe_int(a.get("pbctCdtnNo"), 999999999))

        active_rounds_sorted = sorted(active_rounds, key=_round_sort_key)
        earliest_round = active_rounds_sorted[0]
        st_nm = str(earliest_round.get("pbancPbctCltrStatNm") or "입찰준비중")
        live_status = "준비중" if "준비" in st_nm else ("진행중" if "진행" in st_nm else st_nm)
        lowst = _safe_int(earliest_round.get("lowstBidPrc"), 0)
        reason = f"온비드 실웹 확인: {st_nm} (최저입찰가 {lowst:,}원, 예정 {len(active_rounds_sorted)}회차)"
        if latest_win:
            exct_dt = str(latest_win.get("pbctExctDt") or latest_win.get("pbctExctPrcsDt") or "")[:10]
            bid_amt = str(latest_win.get("onbidBidAmt") or "-")
            prior_win_notice = (
                f"주의: 이전 공고(개찰 {exct_dt})에서 {bid_amt}원 '{latest_win.get('pbctStatNm')}' 이력이 있으며, "
                f"현재 신규 공고로 재공매({st_nm} · 최저가 {lowst:,}원) 진행 중입니다."
            )

    return {
        "ok": True,
        "mng_no": clean_no,
        "is_closed": is_closed,
        "live_status": live_status,
        "reason": reason,
        "prior_win_notice": prior_win_notice,
        "earliest_round": earliest_round,
        "active_rounds": active_rounds,
        "bid_results": bid_results[:10],
        "verified_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }


def _fetch_onbid_api_rounds(mng_no: str, api_key: str) -> list[dict[str, Any]]:
    if not api_key:
        return []
    try:
        r = requests.get(
            ONBID_DETAIL_URL,
            params={"serviceKey": unquote(api_key), "cltrMngNo": mng_no, "resultType": "json", "numOfRows": "30"},
            timeout=15,
        )
        r.raise_for_status()
        body = (r.json().get("response") or r.json()).get("body") or {}
        items = (body.get("items") or {}).get("item") or []
        if isinstance(items, dict):
            items = [items]
        return items
    except Exception as exc:
        logger.warning("Onbid detail API fetch failed for %s: %s", mng_no, exc)
        return []


def _render_spec_a4_pdf(html_content: str, out_pdf_path: Path) -> bool:
    chrome = _find_chrome()
    if not chrome:
        return False
    try:
        from playwright.sync_api import sync_playwright

        out_pdf_path.parent.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, executable_path=chrome)
            page = browser.new_page()
            page.set_content(html_content, wait_until="load")
            page.pdf(
                path=str(out_pdf_path),
                format="A4",
                print_background=True,
                margin={"top": "15mm", "bottom": "15mm", "left": "15mm", "right": "15mm"},
            )
            browser.close()
        return out_pdf_path.exists() and out_pdf_path.stat().st_size > 1000
    except Exception as exc:
        logger.warning("Onbid spec A4 PDF render failed: %s", exc)
        return False


def _build_spec_html(
    mng_no: str,
    prop: dict[str, Any],
    api_rounds: list[dict[str, Any]],
    live_info: dict[str, Any],
    share_info: dict[str, Any],
) -> tuple[str, str]:
    """Return (a4_html, plain_text_summary) for 공매재산명세서."""
    d0 = api_rounds[0] if api_rounds else {}
    addr = str(d0.get("onbidCltrNm") or prop.get("address") or "-")
    org = str(d0.get("rqstOrgNm") or prop.get("court_name") or "-")
    prpt_div = str(d0.get("prptDivNm") or "압류재산")
    ctgr = f"{d0.get('cltrUsgMclsCtgrNm') or ''} / {d0.get('cltrUsgSclsCtgrNm') or ''}".strip(" /") or str(prop.get("property_type") or "-")
    apsl_amt = _safe_int(d0.get("apslEvlAmt"), prop.get("appraisal_price") or 0)
    evc = str(d0.get("evcRsbyTrgtCont") or "매수인")
    dtbt = str(d0.get("dtbtRqrEdtmCont") or "-")
    loc_vnty = str(d0.get("locVntyPscdCont") or "-")
    utlz = str(d0.get("utlzPscdCont") or "-")
    icdl = str(d0.get("icdlCdtnCont") or "").strip()
    pytn = str(d0.get("pytnMtrsCont") or "").strip()
    note_body = pytn or icdl or "기재된 특이 유의사항 없음"
    rgst_list = d0.get("rgstPrmrInfList") or []
    apsl_list = d0.get("apslEvlClgList") or []
    bid_results = live_info.get("bid_results") or []

    share_badge = (
        f"공유지분 매각 ({share_info.get('share_ratio') or '지분비율 원문 확인'}) — {share_info.get('excerpt', '')}"
        if share_info.get("is_share")
        else "공유지분 특이사항 없음 (전체 매각 추정 — 원문 확인 권장)"
    )

    # Rounds table rows
    rounds_rows_html = []
    for rd in api_rounds[:10]:
        nsq = str(rd.get("pbctNsq") or "-")
        pbct_no = str(rd.get("pbctNo") or "-")
        bg = _fmt_dt(rd.get("cltrBidBgngDt") or "")
        ed = _fmt_dt(rd.get("cltrBidEndDt") or "")
        mp = _safe_int(rd.get("lowstBidPrcIndctCont"), 0)
        ratio = f"{round(mp / apsl_amt * 100)}%" if apsl_amt > 0 and mp > 0 else "-"
        rounds_rows_html.append(
            f"<tr><td>{html.escape(nsq)}회차</td><td>{html.escape(pbct_no)}</td>"
            f"<td>{html.escape(bg)} ~ {html.escape(ed)}</td>"
            f"<td style='text-align:right;font-weight:700;'>{mp:,}원 ({ratio})</td></tr>"
        )
    if not rounds_rows_html:
        rounds_rows_html.append("<tr><td colspan='4' style='text-align:center;color:#64748b;'>예정 회차 정보 없음</td></tr>")

    # Registry rows
    rgst_rows_html = []
    for rg in rgst_list[:20]:
        rgst_rows_html.append(
            f"<tr><td>{html.escape(_fmt_dt(rg.get('rgstYmd') or ''))}</td>"
            f"<td>{html.escape(str(rg.get('irstDivNm') or '-'))}</td>"
            f"<td>{html.escape(str(rg.get('cltrInprNm') or '-'))}</td>"
            f"<td style='text-align:right;'>{_safe_int(rg.get('inprStngAmt'), 0):,}원</td></tr>"
        )
    if not rgst_rows_html:
        rgst_rows_html.append("<tr><td colspan='4' style='text-align:center;color:#64748b;'>API 제공 등기 권리 내역 없음 (등기부등본 직접 확인 필요)</td></tr>")

    # Bid result history rows
    rslt_rows_html = []
    for br in bid_results[:8]:
        rslt_rows_html.append(
            f"<tr><td>{html.escape(str(br.get('pbctExctDt') or '')[:16])}</td>"
            f"<td>{html.escape(str(br.get('pbctNo') or '-'))}</td>"
            f"<td><b>{html.escape(str(br.get('pbctStatNm') or '-'))}</b></td>"
            f"<td style='text-align:right;'>{_safe_int(br.get('lowstBidPrc'), 0):,}원</td>"
            f"<td style='text-align:right;'>{html.escape(str(br.get('onbidBidAmt') or '-'))}</td></tr>"
        )

    prior_win_html = ""
    if live_info.get("prior_win_notice"):
        prior_win_html = (
            f"<div style='background:#fffbeb;border:1.5px solid #f59e0b;border-radius:8px;padding:10px 14px;margin-bottom:14px;color:#92400e;font-weight:700;'>"
            f"⚠ {html.escape(live_info['prior_win_notice'])}</div>"
        )
    if live_info.get("is_closed"):
        prior_win_html = (
            f"<div style='background:#fef2f2;border:1.5px solid #ef4444;border-radius:8px;padding:10px 14px;margin-bottom:14px;color:#991b1b;font-weight:700;'>"
            f"🔴 {html.escape(live_info.get('reason') or '이미 낙찰·종결된 물건입니다')}</div>"
        )

    gen_time = datetime.now().strftime("%Y-%m-%d %H:%M")
    a4_html = f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8" />
<style>
  body {{ font-family: 'Malgun Gothic', '맑은 고딕', sans-serif; color: #0f172a; font-size: 11.5px; line-height: 1.55; margin: 0; }}
  h1 {{ font-size: 18px; margin: 0 0 4px 0; color: #1e3a8a; border-bottom: 2px solid #1e3a8a; padding-bottom: 6px; }}
  .sub {{ font-size: 10.5px; color: #475569; margin-bottom: 12px; }}
  h2 {{ font-size: 13px; color: #1e293b; margin: 14px 0 6px 0; padding-left: 8px; border-left: 3.5px solid #2563eb; }}
  table {{ width: 100%; border-collapse: collapse; margin-bottom: 10px; page-break-inside: avoid; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 5px 8px; vertical-align: top; }}
  th {{ background: #f1f5f9; font-weight: 700; text-align: left; width: 18%; }}
  .note-box {{ background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 6px; padding: 9px 11px; white-space: pre-wrap; }}
  .share-box {{ background: {'#fef2f2' if share_info.get('is_share') else '#f0fdf4'}; border: 1px solid {'#fca5a5' if share_info.get('is_share') else '#bbf7d0'}; border-radius: 6px; padding: 8px 11px; font-weight: 700; color: {'#991b1b' if share_info.get('is_share') else '#166534'}; }}
</style>
</head>
<body>
  <h1>온비드 공매재산명세서 ({html.escape(mng_no)})</h1>
  <div class="sub">실시간 확인시각: {gen_time} · 상태: <b>{html.escape(str(live_info.get('live_status') or prop.get('status') or '-'))}</b> · 집행기관: {html.escape(org)}</div>
  {prior_win_html}

  <h2>1. 공매재산 기본 내역</h2>
  <table>
    <tr><th>물건관리번호</th><td>{html.escape(mng_no)}</td><th>재산구분</th><td>{html.escape(prpt_div)}</td></tr>
    <tr><th>소재지</th><td colspan="3"><b>{html.escape(addr)}</b></td></tr>
    <tr><th>용도 / 지목</th><td>{html.escape(ctgr)}</td><th>감정평가액</th><td><b>{apsl_amt:,}원</b></td></tr>
    <tr><th>토지 / 건물 면적</th><td>토지 {prop.get('land_area_m2') or 0}㎡ / 건물 {prop.get('building_area_m2') or 0}㎡</td><th>배분요구종기</th><td>{html.escape(dtbt)}</td></tr>
    <tr><th>명도책임</th><td>{html.escape(evc)}</td><th>감정평가 건수</th><td>{len(apsl_list)}건</td></tr>
  </table>

  <h2>2. 공유지분(지분매각) 정밀 판별</h2>
  <div class="share-box">{html.escape(share_badge)}</div>

  <h2>3. 공매 입찰 예정 회차 내역</h2>
  <table>
    <tr><th style="width:14%;">회차</th><th style="width:18%;">공매번호</th><th style="width:42%;">입찰기간</th><th style="width:26%;text-align:right;">최저입찰가 (비율)</th></tr>
    {''.join(rounds_rows_html)}
  </table>

  <h2>4. 위치·이용현황 및 입찰 유의사항 (임대차·인수조건)</h2>
  <table>
    <tr><th>위치 및 부근현황</th><td>{html.escape(loc_vnty)}</td></tr>
    <tr><th>이용현황</th><td>{html.escape(utlz)}</td></tr>
  </table>
  <div class="note-box">{html.escape(note_body)}</div>

  <h2>5. 등기 권리관계 (온비드 공매정보 기준)</h2>
  <table>
    <tr><th style="width:18%;">등기일자</th><th style="width:22%;">권리종류</th><th style="width:36%;">권리자</th><th style="width:24%;text-align:right;">설정금액</th></tr>
    {''.join(rgst_rows_html)}
  </table>

  {f'''<h2>6. 과거 개찰·입찰 결과 이력 (온비드 실웹)</h2>
  <table>
    <tr><th style="width:22%;">개찰일시</th><th style="width:16%;">공매번호</th><th style="width:16%;">결과</th><th style="width:23%;text-align:right;">최저입찰가</th><th style="width:23%;text-align:right;">낙찰가</th></tr>
    {''.join(rslt_rows_html)}
  </table>''' if rslt_rows_html else ''}
</body>
</html>"""

    plain_summary = (
        f"[온비드 공매재산명세서 ({mng_no})]\n"
        f"실시간 상태: {live_info.get('live_status')} ({live_info.get('reason')})\n"
        f"지분판별: {share_badge}\n"
        f"소재지: {addr}\n"
        f"위치현황: {loc_vnty}\n"
        f"이용현황: {utlz}\n"
        f"명도책임: {evc} / 배분요구종기: {dtbt}\n"
        f"유의사항/부대조건:\n{note_body}\n"
    )
    return a4_html, plain_summary


def sync_onbid_property_docs(
    prop_id: int,
    *,
    force: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Run live Onbid status check + generate/cache 공매재산명세서.pdf + cross-scan share rights."""
    ensure_directories()
    ONBID_DOCS_DIR.mkdir(parents=True, exist_ok=True)
    prop = get_property(prop_id, db_path=db_path)
    if not prop:
        return {"ok": False, "error": "물건을 찾을 수 없습니다."}

    case_number = str(prop.get("case_number") or "")
    if not case_number.startswith("온비드-"):
        return {"ok": False, "error": "온비드 공매 물건이 아닙니다."}
    mng_no = case_number.replace("온비드-", "", 1).strip()

    # 1. Live status verification on onbid.co.kr
    live_info = verify_onbid_live_status(mng_no)

    # 2. Fetch Onbid detail Open API rounds & ensure 감정평가서 PDFs are attached
    api_key = (get_setting("onbid_api_key", "", db_path=db_path) or os.getenv("ONBID_API_KEY", "") or "").strip()
    if api_key:
        try:
            prop = fetch_onbid_detail_and_attach(prop, api_key, db_path=db_path) or prop
        except Exception as exc:
            logger.warning("Onbid detail attach failed for %s: %s", case_number, exc)
    api_rounds = _fetch_onbid_api_rounds(mng_no, api_key)

    # Pick earliest upcoming round from api_rounds to fix any far-future round overwrite
    now_ymdh = datetime.now().strftime("%Y-%m-%d %H:%M")
    earliest_api: dict[str, Any] | None = None
    if api_rounds:
        upcoming_api = []
        for rd in api_rounds:
            ed = _fmt_dt(rd.get("cltrBidEndDt") or "")
            if not ed or ed >= now_ymdh:
                upcoming_api.append((ed or "9999-99-99 99:99", str(rd.get("pbctNsq") or "999").zfill(4), rd))
        if upcoming_api:
            upcoming_api.sort(key=lambda x: (x[0], x[1]))
            earliest_api = upcoming_api[0][2]
        else:
            earliest_api = api_rounds[0]

    # 3. Cross-scan share (공유지분) across raw_text + API icdl/pytn + saved 감정평가서 PDFs
    api_notes = "\n".join(
        str(earliest_api.get(k) or "")
        for k in ("onbidCltrNm", "icdlCdtnCont", "pytnMtrsCont", "utlzPscdCont")
        if earliest_api
    )
    # Strip any prior self-generated [온비드 공매재산명세서] and [지분 판별 근거] sections before share scanning
    base_raw_for_scan = re.sub(r"\[온비드 공매재산명세서[\s\S]*$", "", str(prop.get("raw_text") or ""))
    base_raw_for_scan = re.sub(r"\[지분 판별 근거\][^\n]*\n?", "", base_raw_for_scan).strip()
    pdf_text = _extract_pdf_text_for_property(prop)
    combined_scan_text = "\n".join([base_raw_for_scan, api_notes, pdf_text])
    share_info = detect_co_ownership_share(combined_scan_text)
    if not share_info.get("is_share"):
        # 이미 저장된 온비드 등기권리목록 '공유자' 등재 또는 국토부 VWorld 공유인수(2명↑) 교차 판별
        try:
            from backend.share_backfill import find_share_evidence
            from backend.parcel_intel import _fetch_possession_attr, _resolve_vworld_key

            _pnu = str(prop.get("pnu") or "").strip()
            _vk = _resolve_vworld_key("")
            _pos = _fetch_possession_attr(_pnu, _vk) if (_vk and len(_pnu) == 19) else None
            _sres = find_share_evidence(
                {**prop, "registry_analysis": json.dumps(prop.get("registry_analysis") or {}, ensure_ascii=False)
                 if isinstance(prop.get("registry_analysis"), dict) else (prop.get("registry_analysis") or "")},
                _pos,
            )
            if _sres.get("is_share"):
                share_info = {"is_share": True, "share_ratio": _sres.get("ratio") or "", "excerpt": _sres.get("evidence") or ""}
        except Exception as _sh_exc:
            logger.debug("share cross-check skipped: %s", _sh_exc)

    # 3b. Automatically analyze Onbid's official free registry list (rgstPrmrInfList) if present!
    if earliest_api and (earliest_api.get("rgstPrmrInfList") or []):
        rgst_lines: list[str] = []
        for rg in (earliest_api.get("rgstPrmrInfList") or []):
            if not isinstance(rg, dict):
                continue
            ymd = _fmt_dt(rg.get("rgstYmd") or "")
            div = str(rg.get("irstDivNm") or "압류").strip()
            holder = str(rg.get("cltrInprNm") or "-").strip()
            amt = _safe_int(rg.get("inprStngAmt"), 0)
            rgst_lines.append(f"{ymd} {div} 권리자:{holder} 설정금액:{amt:,}원")
            if "공유자" in div and not share_info.get("is_share"):
                share_info = {
                    "is_share": True,
                    "share_ratio": share_info.get("share_ratio") or "",
                    "excerpt": f"온비드 공식 등기권리목록에 권리종류 '공유자({holder})' 등재 → 타 공유자 존재(지분 매각)",
                }
        if rgst_lines:
            try:
                reg_res = analyze_registry_text(
                    "\n".join(rgst_lines),
                    prop,
                    source_label="온비드 공식 등기권리목록",
                )
                if reg_res.get("entries"):
                    save_registry_analysis(prop_id, reg_res, db_path=db_path)
            except Exception as reg_exc:
                logger.debug("Onbid registry analysis save skipped: %s", reg_exc)

    # 4. Generate & cache 공매재산명세서.pdf (if not cached or force=True)
    safe_case = re.sub(r"[^0-9A-Za-z가-힣_-]+", "_", case_number).strip("._")[:80] or f"onbid_{prop_id}"
    out_pdf = ONBID_DOCS_DIR / safe_case / "공매재산명세서.pdf"
    a4_html, plain_summary = _build_spec_html(mng_no, prop, api_rounds, live_info, share_info)

    pdf_created = out_pdf.exists() and out_pdf.stat().st_size > 1000
    need_regen_pdf = force or not pdf_created or (share_info.get("is_share") and int(prop.get("is_share") or 0) == 0)
    if need_regen_pdf:
        pdf_created = _render_spec_a4_pdf(a4_html, out_pdf)

    spec_url = f"/media/onbid_docs/{safe_case}/공매재산명세서.pdf"
    if pdf_created:
        existing_urls = {str(d.get("url") or "") for d in (prop.get("documents") or [])}
        if spec_url not in existing_urls:
            add_property_document(
                prop_id,
                {
                    "doc_type": "재산명세서",
                    "filename": "공매재산명세서.pdf",
                    "url": spec_url,
                    "uploaded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                },
                db_path=db_path,
            )

    # 5. Update DB with accurate earliest round, live status, share flag, and re-analyzed signal
    target_db = db_path or DB_PATH
    new_raw = str(prop.get("raw_text") or "")
    if "[온비드 공매재산명세서" not in new_raw:
        new_raw = (new_raw + "\n\n" + plain_summary).strip()
    elif force:
        new_raw = re.sub(r"\[온비드 공매재산명세서[\s\S]*$", "", new_raw).strip() + "\n\n" + plain_summary

    updated_min_price = prop.get("min_price") or 0
    updated_sale_date = prop.get("sale_date") or ""
    updated_bid_close = prop.get("bid_close_at") or ""
    updated_fail = prop.get("fail_count") or 0
    updated_status = prop.get("status") or "진행중"

    if live_info.get("is_closed"):
        updated_status = live_info.get("live_status") or "낙찰/종결"
    elif earliest_api:
        mp = _safe_int(earliest_api.get("lowstBidPrcIndctCont"), 0)
        if mp > 0:
            updated_min_price = mp
        ed_full = _fmt_dt(earliest_api.get("cltrBidEndDt") or "")
        if len(ed_full) >= 10:
            updated_sale_date = ed_full[:10]
            updated_bid_close = ed_full if len(ed_full) >= 16 else f"{ed_full[:10]} 23:59"
        updated_fail = _safe_int(earliest_api.get("usbdNft"), updated_fail)
        if live_info.get("ok") and live_info.get("live_status"):
            updated_status = live_info["live_status"]

    new_is_share = 1 if (share_info.get("is_share") or int(prop.get("is_share") or 0) == 1) else 0
    share_ev = str(share_info.get("excerpt") or prop.get("share_evidence") or "").strip() if new_is_share else str(prop.get("share_evidence") or "").strip()
    meta = {
        "case_number": case_number,
        "source": prop.get("source") or "온비드공매",
        "title": prop.get("title") or "",
        "region": prop.get("region") or "",
        "address": prop.get("address") or "",
        "property_type": prop.get("property_type") or "기타",
        "appraisal_price": prop.get("appraisal_price") or 0,
        "min_price": updated_min_price,
        "fail_count": updated_fail,
        "court_name": prop.get("court_name") or "",
        "sale_date": updated_sale_date,
        "bid_close_at": updated_bid_close,
        "land_area_m2": prop.get("land_area_m2") or 0,
        "building_area_m2": prop.get("building_area_m2") or 0,
        "status": updated_status,
        "is_share": new_is_share,
        "farmland_cert_required": prop.get("farmland_cert_required", -1),
        "has_road_access": prop.get("has_road_access", -1),
        "road_status": prop.get("road_status") or "정보 미기재",
        "road_side_raw": prop.get("road_side_raw") or "",
        "occupancy_note": prop.get("occupancy_note") or "",
        "pnu": prop.get("pnu") or "",
        "last_seen_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "live_verified_at": live_info.get("verified_at"),
    }
    analysis = analyze_property_text(
        raw_text=new_raw,
        metadata=meta,
        use_gemini=False,
    )
    # Guarantee 공유지분 tag if detected from cross-scan
    sp_rights = list(analysis.get("special_rights") or [])
    if share_info.get("is_share"):
        share_tag = f"공유지분({share_info['share_ratio']})" if share_info.get("share_ratio") else "공유지분"
        if not any("공유지분" in r or "지분" in r for r in sp_rights):
            sp_rights.insert(0, share_tag)
        analysis["special_rights"] = sp_rights

    upsert_property({**meta, **analysis, "raw_text": new_raw}, db_path=db_path)

    # Also persist live_verified_at & winning-bid info explicitly
    win_price = 0
    win_rate = 0.0
    bid_cnt = 0
    closed_dt = ""
    closed_rsn = ""
    if live_info.get("is_closed"):
        closed_rsn = str(live_info.get("reason") or "")
        for br in (live_info.get("bid_results") or []):
            st_nm = str(br.get("pbctStatNm") or "")
            if any(k in st_nm for k in TERMINAL_ONBID_KEYWORDS):
                win_price = _safe_int(br.get("onbidBidAmt"), 0)
                try:
                    win_rate = float(str(br.get("rateRow1") or "0").replace(",", "").strip() or 0)
                except ValueError:
                    win_rate = 0.0
                if win_rate <= 0 and win_price > 0 and (prop.get("appraisal_price") or 0) > 0:
                    win_rate = round(win_price * 100.0 / float(prop["appraisal_price"]), 1)
                bid_cnt = _safe_int(br.get("totalBid"), 0)
                closed_dt = str(br.get("pbctExctDt") or br.get("pbctExctPrcsDt") or "")[:10]
                break
        if not closed_dt:
            closed_dt = datetime.now().strftime("%Y-%m-%d")

    conn = sqlite3.connect(target_db)
    conn.execute(
        """
        UPDATE properties
           SET live_verified_at = ?, status = ?, min_price = ?, sale_date = ?, bid_close_at = ?, is_share = ?,
               share_checked = 1,
               share_evidence = CASE WHEN ? != '' THEN ? ELSE share_evidence END,
               winning_bid_price = CASE WHEN ? > 0 THEN ? ELSE winning_bid_price END,
               winning_bid_rate = CASE WHEN ? > 0 THEN ? ELSE winning_bid_rate END,
               bidder_count = CASE WHEN ? > 0 THEN ? ELSE bidder_count END,
               closed_date = CASE WHEN ? != '' THEN ? ELSE closed_date END,
               closed_reason = CASE WHEN ? != '' THEN ? ELSE closed_reason END
         WHERE id = ?
        """,
        (
            live_info.get("verified_at"),
            updated_status,
            updated_min_price,
            updated_sale_date,
            updated_bid_close,
            new_is_share,
            share_ev, share_ev,
            win_price, win_price,
            win_rate, win_rate,
            bid_cnt, bid_cnt,
            closed_dt, closed_dt,
            closed_rsn, closed_rsn,
            prop_id,
        ),
    )
    conn.commit()
    conn.close()

    return {
        "ok": True,
        "property_id": prop_id,
        "case_number": case_number,
        "is_closed": live_info.get("is_closed", False),
        "status": updated_status,
        "live_status": live_info.get("live_status"),
        "reason": live_info.get("reason"),
        "prior_win_notice": live_info.get("prior_win_notice") or "",
        "verified_at": live_info.get("verified_at"),
        "winning_bid_price": win_price,
        "winning_bid_rate": win_rate,
        "bidder_count": bid_cnt,
        "closed_date": closed_dt,
        "min_price": updated_min_price,
        "sale_date": updated_sale_date,
        "spec_pdf_created": pdf_created,
        "spec_pdf_size": out_pdf.stat().st_size if pdf_created else 0,
        "spec_pdf_url": spec_url if pdf_created else "",
        "share_detected": share_info.get("is_share", False),
        "share_ratio": share_info.get("share_ratio") or "",
        "share_excerpt": share_info.get("excerpt") or "",
        "property": get_property(prop_id, db_path=db_path),
    }


def sync_onbid_awarded_results(
    days: int = 14,
    include_cancelled: bool = False,
    max_awarded_pages: int = 25,
    max_cancel_pages: int = 8,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Fast nationwide Onbid live bid-result sweep with 100% live active-round cross-verification.

    1) Scans recent nationwide Onbid awarded results (srchBidRsltType=0010, 낙찰/낙찰(우선매수)).
    2) Matches against local DB Onbid real-estate management numbers (usually ~50-100 candidates).
    3) Cross-verifies EVERY matched candidate against ONBID_ACTIVE_LIST_URL:
       - ONLY closes if no newer re-auction notice is active (same notice closed OR active_rounds empty).
       - Preserves genuine live re-auctions (재공매) with 0 false closures!
    """
    import time as _time

    target_db = db_path or DB_PATH
    now = datetime.now()
    today_ymd = now.strftime("%Y-%m-%d")
    bg_awarded = (now - timedelta(days=max(1, int(days)))).strftime("%Y-%m-%d")
    bg_cancel = (now - timedelta(days=min(7, max(1, int(days))))).strftime("%Y-%m-%d")
    future_180 = (now + timedelta(days=180)).strftime("%Y-%m-%d")
    past_7 = (now - timedelta(days=7)).strftime("%Y-%m-%d")
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    conn = sqlite3.connect(target_db)
    conn.row_factory = sqlite3.Row
    try:
        db_rows = conn.execute(
            """
            SELECT id, case_number, status, appraisal_price, winning_bid_price
              FROM properties
             WHERE source = '온비드공매'
               AND (asset_category IS NULL OR asset_category = '' OR asset_category = '부동산')
            """
        ).fetchall()
        by_mng: dict[str, dict[str, Any]] = {}
        for r in db_rows:
            cn = str(r["case_number"] or "").strip()
            mng = re.sub(r"^온비드-", "", cn)
            if mng:
                by_mng[mng] = dict(r)
    finally:
        conn.close()

    if not by_mng:
        return {
            "ok": True,
            "scanned_awarded": 0,
            "scanned_cancelled": 0,
            "newly_closed": 0,
            "skipped_reauction": 0,
            "backfilled_winning_info": 0,
            "message": "로컬 DB에 점검할 온비드 부동산 물건이 없습니다.",
        }

    sess = requests.Session()
    sess.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "X-Requested-With": "XMLHttpRequest",
            "Referer": "https://www.onbid.co.kr/",
        }
    )

    candidates: dict[str, dict[str, Any]] = {}
    scanned_awarded = 0
    scanned_cancelled = 0
    errors: list[str] = []

    def _scan_type(rslt_code: str, bg_dt: str, max_pages: int, status_label: str) -> int:
        scanned = 0
        total_pages = max_pages
        for page_idx in range(1, max_pages + 1):
            if page_idx > total_pages:
                break
            try:
                resp = sess.post(
                    ONBID_BID_RESULT_URL,
                    data={
                        "pageIndex": str(page_idx),
                        "pageUnit": "100",
                        "srchCltrType": "0001",
                        "srchOpbdBgdd": bg_dt,
                        "srchOpbdEndd": today_ymd,
                        "srchBidRsltType": rslt_code,
                        "srchSortType": "DESC",
                    },
                    timeout=18,
                )
                resp.raise_for_status()
                j = resp.json()
            except Exception as exc:
                errors.append(f"code={rslt_code} p={page_idx}: {exc}")
                break

            pinfo = j.get("paginationInfo") or {}
            tpc = _safe_int(pinfo.get("totalPageCount"), 1)
            total_pages = min(max_pages, max(1, tpc))
            rows = j.get("cltrBidRsltClgInfVOList") or []
            if not rows:
                break
            scanned += len(rows)

            for br in rows:
                mng = str(br.get("scrnIndctCltrMngNo") or br.get("cltrMnmtNo") or "").strip()
                if not mng or mng not in by_mng:
                    continue
                if mng in candidates and candidates[mng]["status"] == "낙찰/종결":
                    continue
                st_nm = str(br.get("pbctStatNm") or ("낙찰" if rslt_code == "0010" else "취소")).strip()
                exct_dt = str(br.get("pbctExctDt") or br.get("pbctExctPrcsDt") or "")[:16]
                win_amt = _safe_int(br.get("onbidBidAmt"), 0)
                bid_cnt = _safe_int(br.get("totalBid"), 0)
                win_pbanc = str(br.get("onbidPbancNo") or "").strip()
                try:
                    rate_val = float(str(br.get("rateRow1") or "0").replace(",", "").strip() or 0)
                except ValueError:
                    rate_val = 0.0
                apsl = int(by_mng[mng].get("appraisal_price") or 0)
                if win_amt > 0 and apsl > 0:
                    rate_val = round(win_amt * 100.0 / float(apsl), 1)
                amt_txt = f"{win_amt:,}원" if win_amt > 0 else "-"
                bid_txt = f", 응찰 {bid_cnt}명" if bid_cnt > 0 else ""
                reason = f"온비드 실웹 확인: {st_nm} (개찰 {exct_dt}, 낙찰가 {amt_txt}{bid_txt})"
                candidates[mng] = {
                    "id": by_mng[mng]["id"],
                    "case_number": by_mng[mng]["case_number"],
                    "prev_status": str(by_mng[mng].get("status") or ""),
                    "status": status_label,
                    "win_pbanc": win_pbanc,
                    "winning_bid_price": win_amt,
                    "winning_bid_rate": rate_val,
                    "bidder_count": bid_cnt,
                    "closed_date": exct_dt[:10] if exct_dt else today_ymd,
                    "closed_reason": reason,
                }
            if page_idx < total_pages:
                _time.sleep(0.15)
        return scanned

    scanned_awarded = _scan_type("0010", bg_awarded, max_awarded_pages, "낙찰/종결")
    if include_cancelled:
        scanned_cancelled = _scan_type("0012", bg_cancel, max_cancel_pages, "공매취소/종결")

    # Cross-verify EVERY candidate against live ONBID_ACTIVE_LIST_URL so re-auctioned listings are NEVER falsely closed!
    confirmed_updates: list[dict[str, Any]] = []
    skipped_reauction = 0
    for mng, cand in candidates.items():
        try:
            r_act = sess.post(
                ONBID_ACTIVE_LIST_URL,
                data={
                    "pageIndex": "1",
                    "srchCltrMnmtNo": mng,
                    "searchCltrMnmtNoYn": "Y",
                    "srchBidPerdBgngDt": past_7,
                    "srchBidPerdEndDt": future_180,
                    "srchSortType": "ASC",
                },
                timeout=12,
            )
            r_act.raise_for_status()
            act_rounds = (r_act.json() or {}).get("cltrInfVOList") or []
            active_pbancs = {str(a.get("onbidPbancNo") or "").strip() for a in act_rounds if a.get("onbidPbancNo")}
            same_notice = bool(cand["win_pbanc"] and cand["win_pbanc"] in active_pbancs)
            if not act_rounds or same_notice:
                confirmed_updates.append(cand)
            else:
                skipped_reauction += 1
        except Exception as exc:
            errors.append(f"verify {mng}: {exc}")
        _time.sleep(0.08)

    newly_closed = 0
    backfilled = 0
    sample_closed: list[dict[str, Any]] = []

    if confirmed_updates:
        conn = sqlite3.connect(target_db)
        try:
            for upd in confirmed_updates:
                was_closed = any(k in upd["prev_status"] for k in ("낙찰", "종결", "취소", "마감", "목록제외"))
                if not was_closed:
                    newly_closed += 1
                else:
                    backfilled += 1
                conn.execute(
                    """
                    UPDATE properties
                       SET status = ?,
                           winning_bid_price = CASE WHEN ? > 0 THEN ? ELSE winning_bid_price END,
                           winning_bid_rate = CASE WHEN ? > 0 THEN ? ELSE winning_bid_rate END,
                           bidder_count = CASE WHEN ? > 0 THEN ? ELSE bidder_count END,
                           closed_date = ?,
                           closed_reason = ?,
                           live_verified_at = ?
                     WHERE id = ?
                    """,
                    (
                        upd["status"],
                        upd["winning_bid_price"], upd["winning_bid_price"],
                        upd["winning_bid_rate"], upd["winning_bid_rate"],
                        upd["bidder_count"], upd["bidder_count"],
                        upd["closed_date"],
                        upd["closed_reason"],
                        now_iso,
                        upd["id"],
                    ),
                )
                if len(sample_closed) < 10:
                    sample_closed.append(
                        {
                            "case_number": upd["case_number"],
                            "status": upd["status"],
                            "winning_bid_price": upd["winning_bid_price"],
                            "winning_bid_rate": upd["winning_bid_rate"],
                            "bidder_count": upd["bidder_count"],
                            "closed_date": upd["closed_date"],
                        }
                    )
            conn.commit()
        finally:
            conn.close()

    return {
        "ok": True,
        "days": days,
        "scanned_awarded": scanned_awarded,
        "scanned_cancelled": scanned_cancelled,
        "candidates_checked": len(candidates),
        "newly_closed": newly_closed,
        "backfilled_winning_info": backfilled,
        "skipped_reauction": skipped_reauction,
        "total_confirmed_closed": len(confirmed_updates),
        "sample_closed": sample_closed,
        "errors": errors,
        "message": (
            f"온비드 최근 {days}일 실웹 개찰결과({scanned_awarded:,}건) + 진행목록 교차검증 완료: "
            f"확정 낙찰·종결 {len(confirmed_updates)}건 격리 (재공매 진행중 {skipped_reauction}건 보호)"
        ),
    }
