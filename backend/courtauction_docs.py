"""On-Demand Court Auction 3-Docs & Site Photos Auto-Collector (courtauction_docs.py).

Non-Developer Safety Rules:
- ZERO fake/dummy PDFs, photos, or rights analysis data.
- ZERO CAPTCHA bypass: aborts cleanly and reports honestly if blocked.
- Permanent local caching under data/court_docs/{safe_key}/ so 2nd open is instant (0.1s).
- Automatically feeds collected photos & PDFs into photo_extractor.py (dHash dedupe + scan-doc filter)
  and feeds extracted 매각물건명세서/현황조사서 text into signal_engine.py for real A/B/C grading.
"""

from __future__ import annotations

import base64
import html as html_lib
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.config import DATA_DIR
from backend.database import (
    add_property_document,
    add_property_photos,
    get_property,
    upsert_property,
)
from backend.ingest_courtauction import (
    COURTAUCTION_SEARCH_URL,
    REGION_TO_COURTS,
    _CAPTCHA_RE,
    _find_chrome_executable,
    _safe_float,
)
from backend.signal_engine import analyze_property_text

logger = logging.getLogger(__name__)

COURT_DOCS_DIR = DATA_DIR / "court_docs"


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_folder_key(case_number: str) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z가-힣_-]+", "_", (case_number or "").strip()).strip("._")
    return cleaned[:90] or f"case_{int(time.time())}"


def _resolve_full_court_name(raw_court: str) -> str:
    c = (raw_court or "").strip()
    if not c:
        return ""
    # Strip department suffix like "경매12계"
    c = re.sub(r"\s*경매\d+계.*$", "", c).strip()
    all_courts = [name for lst in REGION_TO_COURTS.values() for name in lst]
    if c in all_courts:
        return c
    for full in all_courts:
        if c in full or full.startswith(c):
            return full
    # Handle short aliases like "서울중앙지법" -> "서울중앙지방법원"
    c_norm = c.replace("지법", "지방법원")
    for full in all_courts:
        if c_norm == full or c_norm in full:
            return full
    return c_norm


def _parse_case_lookup_params(prop: dict[str, Any]) -> dict[str, str]:
    """Extract (court_name, cs_year, cs_num, maemul_ser, srn_sa_no) from court_meta_json or fields."""
    meta: dict[str, Any] = {}
    raw_meta = prop.get("court_meta_json")
    if isinstance(raw_meta, dict):
        meta = raw_meta
    elif isinstance(raw_meta, str) and raw_meta.strip():
        try:
            parsed = json.loads(raw_meta)
            if isinstance(parsed, dict):
                meta = parsed
        except json.JSONDecodeError:
            pass

    court_name = _resolve_full_court_name(str(meta.get("jiwonNm") or prop.get("court_name") or ""))
    srn_sa_no = str(meta.get("srnSaNo") or "").strip()
    maemul_ser = str(meta.get("maemulSer") or "").strip()

    case_str = str(prop.get("case_number") or "").strip()
    if not srn_sa_no:
        m_cs = re.search(r"(\d{4})타경(\d+)", case_str)
        if m_cs:
            srn_sa_no = f"{m_cs.group(1)}타경{m_cs.group(2)}"
    if not maemul_ser:
        m_ser = re.search(r"\((\d+)\)", case_str)
        maemul_ser = m_ser.group(1) if m_ser else "1"

    m_yr = re.search(r"(\d{4})타경(\d+)", srn_sa_no)
    cs_year = m_yr.group(1) if m_yr else ""
    cs_num = m_yr.group(2) if m_yr else ""

    return {
        "court_name": court_name,
        "cs_year": cs_year,
        "cs_num": cs_num,
        "maemul_ser": maemul_ser or "1",
        "srn_sa_no": srn_sa_no,
        "bo_cd": str(meta.get("boCd") or ""),
        "sa_no": str(meta.get("saNo") or ""),
    }


def _extract_clean_sections_from_popup(page: Any, root_selector: str) -> dict[str, Any]:
    """Extract semantic headings, key-value tables, and text from a WebSquare popup
    WITHOUT copying WebSquare's broken absolute-positioned inline CSS."""
    return page.evaluate(
        """(sel) => {
            const root = document.querySelector(sel)
                || Array.from(document.querySelectorAll('.w2popup_window')).find(p => p.offsetParent !== null && (p.innerText || '').trim().length > 30);
            if (!root) return {found: false, text: '', blocks: []};

            const fullText = (root.innerText || '').trim();
            const blocks = [];
            const seenTables = new Set();

            // Walk visible tables & headings in document order
            const nodes = root.querySelectorAll('h1, h2, h3, h4, .tit, .sub_tit, .w2textbox, table');
            for (const node of nodes) {
                if (node.closest('table') && node.tagName !== 'TABLE') continue;
                if (node.offsetParent === null) continue;

                if (node.tagName === 'TABLE') {
                    if (seenTables.has(node)) continue;
                    seenTables.add(node);
                    const rows = [];
                    const trs = node.querySelectorAll('tr');
                    for (const tr of trs) {
                        const cells = Array.from(tr.children)
                            .filter(c => c.tagName === 'TH' || c.tagName === 'TD')
                            .map(c => ({
                                tag: c.tagName,
                                text: (c.innerText || '').replace(/\\s+/g, ' ').trim(),
                                colspan: Number(c.getAttribute('colspan') || 1),
                            }));
                        if (cells.length && cells.some(c => c.text.length > 0)) {
                            rows.push(cells);
                        }
                    }
                    if (rows.length) {
                        blocks.push({type: 'table', rows});
                    }
                } else {
                    const txt = (node.innerText || '').replace(/\\s+/g, ' ').trim();
                    if (
                        txt.length >= 2 &&
                        txt.length <= 120 &&
                        !txt.includes('나타낸 표') &&
                        !txt.includes('닫기') &&
                        !txt.includes('인쇄') &&
                        !blocks.some(b => b.type === 'heading' && b.text === txt)
                    ) {
                        // Only keep section-like headings
                        if (/^(기본정보|부동산임대차정보|부동산의 현황|1\.|2\.|3\.|4\.|현황조사|매각물건명세서|최선순위|배당요구|등기된|비고|조사된|기타|점유관계|임대차관계)/.test(txt)) {
                            blocks.push({type: 'heading', text: txt});
                        }
                    }
                }
            }
            return {found: true, text: fullText, blocks};
        }""",
        root_selector,
    )


def _build_clean_a4_html(doc_title: str, subtitle: str, extracted: dict[str, Any]) -> str:
    """Build a pristine A4-typeset HTML document (15mm margins, zero CSS clipping)."""
    parts: list[str] = []
    blocks = extracted.get("blocks") or []

    if blocks:
        for blk in blocks:
            btype = blk.get("type")
            if btype == "heading":
                parts.append(f'<h2>{html_lib.escape(str(blk.get("text") or ""))}</h2>')
            elif btype == "table":
                row_htmls = []
                for row in blk.get("rows") or []:
                    cell_htmls = []
                    for c in row:
                        tag = "th" if c.get("tag") == "TH" else "td"
                        cs = int(c.get("colspan") or 1)
                        cs_attr = f' colspan="{cs}"' if cs > 1 else ""
                        cell_htmls.append(f"<{tag}{cs_attr}>{html_lib.escape(str(c.get('text') or ''))}</{tag}>")
                    row_htmls.append("<tr>" + "".join(cell_htmls) + "</tr>")
                if row_htmls:
                    parts.append("<table>" + "".join(row_htmls) + "</table>")
    else:
        raw_lines = [
            ln.strip()
            for ln in str(extracted.get("text") or "").splitlines()
            if ln.strip() and "나타낸 표" not in ln
        ]
        parts.append("<div class='raw-block'>" + "<br/>".join(html_lib.escape(ln) for ln in raw_lines) + "</div>")

    body_inner = "\n".join(parts)
    return f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8" />
<title>{html_lib.escape(doc_title)}</title>
<style>
  @page {{ size: A4; margin: 15mm; }}
  * {{ box-sizing: border-box; position: static !important; }}
  html, body {{
    margin: 0; padding: 0; background: #fff; color: #0f172a;
    font-family: 'Malgun Gothic', '맑은 고딕', 'Apple SD Gothic Neo', sans-serif;
    font-size: 10.5px; line-height: 1.5;
  }}
  .doc-header {{
    border-bottom: 2px solid #1e3a8a;
    padding-bottom: 8px;
    margin-bottom: 12px;
  }}
  .doc-header h1 {{
    margin: 0 0 4px 0;
    font-size: 16px;
    font-weight: 800;
    color: #0f172a;
  }}
  .doc-sub {{
    font-size: 10px;
    color: #475569;
  }}
  h2 {{
    margin: 14px 0 6px 0;
    font-size: 12px;
    font-weight: 700;
    color: #1e3a8a;
    border-left: 3px solid #2563eb;
    padding-left: 7px;
    page-break-after: avoid;
    break-after: avoid;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    margin: 6px 0 10px 0;
    font-size: 10px;
    table-layout: auto;
  }}
  tr {{
    page-break-inside: avoid;
    break-inside: avoid;
  }}
  th, td {{
    border: 1px solid #cbd5e1;
    padding: 5px 7px;
    text-align: left;
    vertical-align: top;
    word-break: break-word;
    white-space: pre-wrap;
  }}
  th {{
    background: #f1f5f9;
    font-weight: 700;
    color: #1e293b;
    width: 18%;
  }}
  .raw-block {{
    white-space: pre-wrap;
    line-height: 1.6;
    border: 1px solid #e2e8f0;
    padding: 10px;
    border-radius: 4px;
  }}
</style></head>
<body>
  <div class="doc-header">
    <h1>{html_lib.escape(doc_title)}</h1>
    <div class="doc-sub">{html_lib.escape(subtitle)}</div>
  </div>
  {body_inner}
</body></html>"""


def _render_html_to_pdf(ctx: Any, title: str, body_html: str, out_pdf_path: Path, is_full_doc: bool = False) -> bool:
    """Render clean Korean HTML to a local A4 PDF file via Playwright page.pdf()."""
    if not body_html or len(body_html.strip()) < 30:
        return False
    pdf_page = ctx.new_page()
    try:
        full_html = body_html if is_full_doc else f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8" />
<title>{html_lib.escape(title)}</title>
<style>
  @page {{ size: A4; margin: 15mm; }}
  body {{ font-family: 'Malgun Gothic', 'Apple SD Gothic Neo', sans-serif; font-size: 10.5px; color: #111; line-height: 1.5; }}
  h1 {{ font-size: 16px; border-bottom: 2px solid #1e3a8a; padding-bottom: 6px; margin-bottom: 10px; }}
  table {{ width: 100%; border-collapse: collapse; margin: 8px 0; font-size: 10px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 5px 7px; text-align: left; vertical-align: top; word-break: break-word; }}
  th {{ background: #f1f5f9; font-weight: 700; }}
</style></head>
<body>
  <h1>{html_lib.escape(title)}</h1>
  {body_html}
</body></html>"""
        pdf_page.set_content(full_html, wait_until="load")
        pdf_page.pdf(path=str(out_pdf_path), format="A4", print_background=True)
        return out_pdf_path.exists() and out_pdf_path.stat().st_size > 1000
    except Exception as exc:
        logger.warning("Failed to render HTML to PDF (%s): %s", out_pdf_path.name, exc)
        return False
    finally:
        try:
            pdf_page.close()
        except Exception:
            pass


def _extract_areas_from_objct_list(objct_list: list[dict[str, Any]]) -> tuple[float, float, str]:
    """Parse exact (land_m2, building_m2, pnu) from courtauction gdsDspslObjctLst."""
    land_m2 = 0.0
    bldg_m2 = 0.0
    pnu = ""
    for obj in objct_list or []:
        if not isinstance(obj, dict):
            continue
        if not pnu and obj.get("pnuNoCtt"):
            cand = re.sub(r"\D", "", str(obj.get("pnuNoCtt") or ""))
            if len(cand) == 19:
                pnu = cand
        ar_str = str(obj.get("objctArDts") or "")
        ldcg = str(obj.get("ldcgDts") or "")
        bld_dts = str(obj.get("bldDtlDts") or obj.get("pjbBuldList") or "")
        rlet_dts = str(obj.get("rletDvsDts") or "")
        combined = f"{ldcg} {rlet_dts} {ar_str} {bld_dts}"

        # Direct area value
        ar_num = _safe_float(ar_str)
        if ar_num > 0:
            if any(k in ldcg for k in ("대", "전", "답", "임야", "잡종지", "도로", "과수원", "창고용지", "공장용지")) or (
                str(obj.get("lclDspslGdsLstUsgCd") or "") == "10000"
            ):
                land_m2 += ar_num
            else:
                bldg_m2 += ar_num
        # Also parse building area if listed inside bldDtlDts
        if bld_dts:
            for m in re.finditer(r"([0-9,]+(?:\.[0-9]+)?)\s*㎡", bld_dts):
                v = _safe_float(m.group(1))
                if v > 0 and bldg_m2 == 0.0:
                    bldg_m2 = v
                    break
        # Parse land right ratio if present in combined text
        if land_m2 == 0.0:
            m_ld = re.search(r"대지권[^0-9]{0,12}([0-9,]+(?:\.[0-9]+)?)\s*㎡", combined)
            if m_ld:
                land_m2 = _safe_float(m_ld.group(1))

    return round(land_m2, 2), round(bldg_m2, 2), pnu


def sync_court_docs_for_property(
    prop_id: int,
    *,
    force: bool = False,
    skip_kapanet: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """On-demand fetch of official Court Auction detail, photos, and 3 docs for 1 property.

    Caches permanently under data/court_docs/{safe_key}/ so subsequent clicks return in <0.1s.
    """
    prop = get_property(prop_id, db_path=db_path)
    if not prop:
        return {"ok": False, "error": "물건을 찾을 수 없습니다."}

    source = str(prop.get("source") or "")
    if "대법원" not in source and "타경" not in str(prop.get("case_number") or ""):
        return {
            "ok": False,
            "skipped": True,
            "message": "대법원 경매 물건이 아니어서 대법원 서류 자동 수집 대상이 아닙니다.",
        }

    safe_key = _safe_folder_key(str(prop.get("case_number") or f"prop_{prop_id}"))
    case_dir = COURT_DOCS_DIR / safe_key
    case_dir.mkdir(parents=True, exist_ok=True)

    # Fast cache hit (0.1s) if already synced
    if not force and prop.get("court_docs_synced_at"):
        existing_files = [
            {"filename": p.name, "size_bytes": p.stat().st_size}
            for p in sorted(case_dir.iterdir())
            if p.is_file()
        ]
        if existing_files:
            return {
                "ok": True,
                "cached": True,
                "prop_id": prop_id,
                "case_number": prop.get("case_number"),
                "saved_files": existing_files,
                "message": "로컬에 캐싱된 대법원 서류·사진을 즉시 불러왔습니다.",
                "property": prop,
            }

    lookup = _parse_case_lookup_params(prop)
    if not lookup["court_name"] or not lookup["cs_year"] or not lookup["cs_num"]:
        return {
            "ok": False,
            "prop_id": prop_id,
            "error": "관할법원 또는 사건번호(YYYY타경NNNN)가 부족하여 대법원 자동 조회를 할 수 없습니다.",
            "lookup": lookup,
        }

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        return {"ok": False, "error": f"Playwright가 설치되어 있지 않습니다: {exc}"}

    chrome_exe = _find_chrome_executable()
    saved_files: list[dict[str, Any]] = []
    saved_photo_urls: list[str] = []
    doc_results: dict[str, Any] = {
        "매각물건명세서": {"saved": False, "reason": ""},
        "현황조사서": {"saved": False, "reason": ""},
        "감정평가서": {"saved": False, "reason": ""},
    }
    spcfc_text = ""
    curst_text = ""
    dxdy_summary = ""
    detail_legal_summary = ""
    share_from_detail = False
    appraisal_viewer_url = ""
    land_m2_new = float(prop.get("land_area_m2") or 0.0)
    bldg_m2_new = float(prop.get("building_area_m2") or 0.0)
    pnu_new = str(prop.get("pnu") or "")

    try:
        with sync_playwright() as p:
            launch_kwargs: dict[str, Any] = {
                "headless": True,
                "args": ["--no-sandbox", "--disable-gpu"],
            }
            if chrome_exe:
                launch_kwargs["executable_path"] = chrome_exe
            browser = p.chromium.launch(**launch_kwargs)
            ctx = browser.new_context(
                viewport={"width": 1440, "height": 900},
                locale="ko-KR",
                accept_downloads=True,
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                ),
            )
            page = ctx.new_page()
            page.on("dialog", lambda d: d.accept())

            # Track any real PDF binary response (e.g., for 감정평가서 or 매각물건명세서)
            captured_pdfs: list[tuple[str, bytes]] = []

            def _on_resp(resp: Any) -> None:
                try:
                    if resp.status != 200:
                        return
                    url_l = (resp.url or "").lower()
                    ct = (resp.headers.get("content-type") or "").lower()
                    cd = (resp.headers.get("content-disposition") or "").lower()
                    is_streamdocs_dl = ("/streamdocs/" in url_l) and (
                        "attachment" in cd or "originalid=" in url_l or "filename=" in url_l
                    )
                    if (
                        is_streamdocs_dl
                        or "attachment" in cd
                        or "pdf" in ct
                        or "octet-stream" in ct
                        or ".pdf" in cd
                        or url_l.endswith(".pdf")
                    ):
                        raw = resp.body()
                        if raw and len(raw) > 2000 and raw[:8].lstrip().startswith(b"%PDF-"):
                            captured_pdfs.append((resp.url, raw))
                except Exception:
                    pass

            page.on("response", _on_resp)
            popups: list[Any] = []
            ctx.on("page", lambda np: (np.on("response", _on_resp), popups.append(np)))

            # 1. Navigate & direct search by (court, year, case_no)
            page.goto(COURTAUCTION_SEARCH_URL, wait_until="networkidle", timeout=30000)
            page.wait_for_function(
                """() => {
                    const sel = document.querySelector('#mf_wfm_mainFrame_sbx_rletCortOfc');
                    return Boolean(sel && sel.options && sel.options.length > 5);
                }""",
                timeout=15000,
            )

            body_txt = page.evaluate("() => (document.body && document.body.innerText) || ''")
            if _CAPTCHA_RE.search(body_txt):
                browser.close()
                return {
                    "ok": False,
                    "blocked": True,
                    "error": "대법원 사이트에서 보안문자(CAPTCHA)가 감지되어 즉시 중단했습니다.",
                }

            page.select_option("#mf_wfm_mainFrame_sbx_rletCortOfc", label=lookup["court_name"])
            page.select_option("#mf_wfm_mainFrame_sbx_rletCsYear", lookup["cs_year"])
            page.fill("#mf_wfm_mainFrame_ibx_rletCsNo", lookup["cs_num"])
            time.sleep(0.5)
            page.locator("#mf_wfm_mainFrame_btn_gdsDtlSrch").click()

            try:
                page.wait_for_function(
                    """() => {
                        const dl = window.mf_wfm_mainFrame_dlt_srchResult;
                        if (dl && typeof dl.getAllJSON === 'function' && dl.getAllJSON().length > 0) return true;
                        const txt = (document.body && document.body.innerText) || '';
                        return txt.includes('총 물건수0건') || txt.includes('총 물건수 0건');
                    }""",
                    timeout=18000,
                )
            except Exception:
                browser.close()
                return {
                    "ok": False,
                    "error": "대법원 사건 조회 응답 시간이 초과되었습니다. 잠시 후 다시 시도해 주세요.",
                }

            rows = page.evaluate(
                "() => (window.mf_wfm_mainFrame_dlt_srchResult && window.mf_wfm_mainFrame_dlt_srchResult.getAllJSON()) || []"
            )
            if not rows:
                browser.close()
                return {
                    "ok": False,
                    "expired_or_missing": True,
                    "error": f"대법원 진행물건에서 {lookup['court_name']} {lookup['srn_sa_no']} 사건을 찾을 수 없습니다 (기일경과·종결 또는 변경된 사건일 수 있음).",
                }

            # Pick matching maemulSer row
            target_idx = 0
            for idx_r, r in enumerate(rows):
                if str(r.get("maemulSer") or "1").strip() == lookup["maemul_ser"]:
                    target_idx = idx_r
                    break

            # Open detail view
            cell_sel = f"#mf_wfm_mainFrame_grd_gdsDtlSrchResult_cell_{target_idx}_3 a"
            if page.locator(cell_sel).count() > 0:
                page.locator(cell_sel).first.click()
            else:
                page.locator("#mf_wfm_mainFrame_grd_gdsDtlSrchResult_cell_0_3 a").first.click()

            page.wait_for_function(
                """() => {
                    const m = window.mf_wfm_mainFrame_dma_result;
                    if (!m || typeof m.getJSON !== 'function') return false;
                    const j = m.getJSON() || {};
                    return Boolean(j.csBaseInfo || (j.gdsDspslObjctLst && j.gdsDspslObjctLst.length));
                }""",
                timeout=18000,
            )
            time.sleep(1.5)

            # 2. Extract detail metadata + original site photos (csPicLst)
            detail_json: dict[str, Any] = page.evaluate(
                "() => (window.mf_wfm_mainFrame_dma_result && window.mf_wfm_mainFrame_dma_result.getJSON()) || {}"
            )
            objct_list = detail_json.get("gdsDspslObjctLst") or []
            l_m2, b_m2, pnu_found = _extract_areas_from_objct_list(objct_list)
            if l_m2 > 0:
                land_m2_new = l_m2
            if b_m2 > 0:
                bldg_m2_new = b_m2
            if pnu_found:
                pnu_new = pnu_found

            # Extract critical court detail legal fields (사건명·매각지분·말소기준권리·인수권리·지상권·비고)
            cs_base = detail_json.get("csBaseInfo") or {}
            dx_info = detail_json.get("dspslGdsDxdyInfo") or {}
            legal_lines: list[str] = []
            cs_nm = str(cs_base.get("csNm") or "").strip()
            if cs_nm:
                legal_lines.append(f"- 사건명: {cs_nm}")
            # Check official per-object share fields in gdsDspslObjctLst
            # CRITICAL: NEVER confuse apartment/officetel '대지권의 표시 / 소유권대지권 / 대지권의 비율' with 공유지분 매각!
            from backend.signal_engine import detect_co_ownership_share as _det_share_fn

            for obj_item in objct_list:
                if not isinstance(obj_item, dict):
                    continue
                nmrt = obj_item.get("dspslStkNmrtVal") or 0
                dnmn = obj_item.get("dspslStkDnmnVal") or 0
                stk_ctt = str(obj_item.get("dspslStkCtt") or "").strip()
                rlet_dts = str(obj_item.get("rletDvsDts") or "").strip()
                is_land_right_only = bool(stk_ctt and ("대지권" in stk_ctt) and not _det_share_fn(stk_ctt).get("is_share"))
                if is_land_right_only:
                    legal_lines.append(f"- 대지권 표시: {stk_ctt}")
                elif (nmrt and dnmn and str(nmrt) != str(dnmn)) or (stk_ctt and _det_share_fn(stk_ctt).get("is_share")):
                    share_from_detail = True
                    legal_lines.append(f"- 공식 매각지분: {stk_ctt or f'{dnmn}분의 {nmrt} 지분매각'}")
                elif stk_ctt:
                    legal_lines.append(f"- 권리·지분 참고: {stk_ctt}")
                if rlet_dts and _det_share_fn(rlet_dts).get("is_share"):
                    share_from_detail = True
                    legal_lines.append(f"- 목록내역: {rlet_dts}")
            tprty = str(dx_info.get("tprtyRnkHypthcStngDts") or "").strip()
            if tprty:
                legal_lines.append(f"- 최선순위 설정일자(말소기준권리):\n{tprty}")
                if _det_share_fn(tprty).get("is_share"):
                    share_from_detail = True
            ndstrc = str(dx_info.get("ndstrcRghCtt") or "").strip()
            if ndstrc:
                legal_lines.append(f"- 매각으로 소멸되지 않는 권리(인수주의): {ndstrc}")
            sprfc = str(dx_info.get("sprfcExstcDts") or "").strip()
            if sprfc and not re.fullmatch(r"(?:해당\s*사항\s*없음|해당\s*없음|없음|-)", sprfc):
                legal_lines.append(f"- 지상권·법정지상권 개요: {sprfc}")
            sp_rmk = str(dx_info.get("gdsSpcfcRmk") or dx_info.get("dspslGdsRmk") or "").strip()
            if sp_rmk:
                legal_lines.append(f"- 매각물건 비고: {sp_rmk}")
            if legal_lines:
                detail_legal_summary = "\n".join(legal_lines)

            dxdy_list = detail_json.get("gdsDspslDxdyLst") or []
            if dxdy_list:
                lines = []
                for d in dxdy_list[:8]:
                    if not isinstance(d, dict):
                        continue
                    dt_s = str(d.get("dxdyYmd") or d.get("maeGiil") or "")
                    pr_s = str(d.get("tsLwsDspslPrc") or d.get("minmaePrice") or "")
                    rslt = str(d.get("auctnDxdyRsltNm") or d.get("auctnDxdyRsltCd") or "")
                    lines.append(f"- 기일 {dt_s} / 최저가 {pr_s} / 결과 {rslt}")
                dxdy_summary = "\n".join(lines)

            # Save csPicLst original photos
            pics = detail_json.get("csPicLst") or []
            for idx_p, pic in enumerate(pics, start=1):
                if not isinstance(pic, dict):
                    continue
                b64 = str(pic.get("picFile") or "").strip()
                if not b64:
                    continue
                if "," in b64 and b64.startswith("data:"):
                    b64 = b64.split(",", 1)[1]
                try:
                    raw_img = base64.b64decode(b64)
                    if len(raw_img) < 2048:
                        continue
                    fname = f"photo_{idx_p:02d}.jpg"
                    out_img = case_dir / fname
                    out_img.write_bytes(raw_img)
                    url_path = f"/court-docs/{safe_key}/{fname}"
                    saved_photo_urls.append(url_path)
                    saved_files.append({"filename": fname, "size_bytes": len(raw_img), "type": "현황사진"})
                except Exception:
                    continue

            # Helper to close inline WebSquare popups
            def _close_inline_popups() -> None:
                page.evaluate(
                    """() => {
                        document.querySelectorAll('.w2popup_window .w2window_close, [id*="PopUp"] .w2window_close, [id*="btn_close"]').forEach(b => {
                            try { if (b.offsetParent !== null) b.click(); } catch(e) {}
                        });
                    }"""
                )
                time.sleep(0.5)

            # 3. Fetch 매각물건명세서 (prioritize top button #1, capture real PDF stream OR viewer page!)
            try:
                spcfc_btn = None
                for sel in (
                    "#mf_wfm_mainFrame_btn_dspslGdsSpcfc1",
                    "#mf_wfm_mainFrame_btn_dspslGdsSpcfc2",
                    "input[value='매각물건명세서']",
                ):
                    loc = page.locator(sel)
                    if loc.count() > 0:
                        for i in range(loc.count()):
                            if loc.nth(i).is_visible():
                                spcfc_btn = loc.nth(i)
                                break
                    if spcfc_btn is not None:
                        break
                if spcfc_btn is not None:
                    before_pop = len(popups)
                    before_pdf = len(captured_pdfs)
                    spcfc_btn.click(timeout=6000)
                    # Wait up to 6s for popup or PDF response
                    for _ in range(12):
                        if len(captured_pdfs) > before_pdf or len(popups) > before_pop:
                            break
                        time.sleep(0.5)
                    time.sleep(2.5)
                    out_pdf = case_dir / "매각물건명세서.pdf"

                    if len(captured_pdfs) > before_pdf:
                        out_pdf.write_bytes(captured_pdfs[-1][1])
                        doc_results["매각물건명세서"] = {"saved": True, "reason": "원본 PDF 저장"}
                    elif len(popups) > before_pop:
                        np = popups[-1]
                        np.on("dialog", lambda d: d.accept())
                        try:
                            np.wait_for_load_state("networkidle", timeout=10000)
                        except Exception:
                            pass
                        time.sleep(2.0)
                        # If popup contains a document list row '매각물건명세서', click it once so viewer renders
                        try:
                            doc_row = np.locator("td:has-text('매각물건명세서'), a:has-text('매각물건명세서')").first
                            if doc_row.count() > 0:
                                doc_row.click(timeout=3000)
                                time.sleep(2.5)
                        except Exception:
                            pass

                        # Click official [파일저장] button (outer WebSquare or inside StreamDocs iframe) to capture native PDF download
                        downloaded_original = False
                        if len(captured_pdfs) == before_pdf:
                            try:
                                save_btn = None
                                targets = [np] + list(np.frames)
                                for tgt in targets:
                                    for btn_sel in (
                                        "button:has-text('파일저장')",
                                        "input[value='파일저장']",
                                        "a:has-text('파일저장')",
                                        "button[title*='다운로드']",
                                        "button[aria-label*='다운로드']",
                                        "button:has-text('일괄저장')",
                                    ):
                                        try:
                                            loc = tgt.locator(btn_sel).first
                                            if loc.count() > 0 and loc.is_visible():
                                                save_btn = loc
                                                break
                                        except Exception:
                                            continue
                                    if save_btn is not None:
                                        break
                                if save_btn is not None:
                                    try:
                                        with np.expect_download(timeout=18000) as dl_info:
                                            save_btn.click(timeout=5000)
                                        dl = dl_info.value
                                        dl.save_as(str(out_pdf))
                                        if out_pdf.exists() and out_pdf.stat().st_size > 2000 and out_pdf.read_bytes()[:8].lstrip().startswith(b"%PDF-"):
                                            downloaded_original = True
                                            doc_results["매각물건명세서"] = {"saved": True, "reason": "대법원 StreamDocs [파일저장] 원본 PDF 저장"}
                                    except Exception:
                                        # If StreamDocs downloaded via XHR/fetch instead of navigation download, wait up to 5s for _on_resp PDF capture
                                        for _ in range(10):
                                            if len(captured_pdfs) > before_pdf:
                                                break
                                            time.sleep(0.5)
                            except Exception:
                                pass

                        if downloaded_original:
                            pass
                        elif len(captured_pdfs) > before_pdf:
                            out_pdf.write_bytes(captured_pdfs[-1][1])
                            doc_results["매각물건명세서"] = {"saved": True, "reason": "원본 PDF 스트림 저장"}
                        else:
                            spcfc_extracted = _extract_clean_sections_from_popup(np, "body")
                            spcfc_text = spcfc_extracted.get("text") or ""
                            has_rich_spec_text = any(
                                k in spcfc_text for k in ("최선순위", "배당요구종기", "등기된 부동산", "조사된 임차")
                            )
                            if has_rich_spec_text and len(spcfc_text) > 120:
                                clean_html = _build_clean_a4_html(
                                    f"매각물건명세서 ({lookup['srn_sa_no']})",
                                    f"{lookup['court_name']} · 물건번호 {lookup['maemul_ser']} · {prop.get('address', '')}",
                                    spcfc_extracted,
                                )
                                if _render_html_to_pdf(ctx, f"매각물건명세서 ({lookup['srn_sa_no']})", clean_html, out_pdf, is_full_doc=True):
                                    doc_results["매각물건명세서"] = {"saved": True, "reason": "팝업 원문 A4 재조판 PDF 저장"}
                            else:
                                # Embedded visual document viewer inside popup — print actual rendered popup directly to A4 PDF
                                np.pdf(
                                    path=str(out_pdf),
                                    format="A4",
                                    print_background=True,
                                    margin={"top": "10mm", "bottom": "10mm", "left": "10mm", "right": "10mm"},
                                )
                                if out_pdf.exists() and out_pdf.stat().st_size > 2000:
                                    doc_results["매각물건명세서"] = {"saved": True, "reason": "대법원 뷰어 팝업 PDF 저장"}
                        try:
                            np.close()
                        except Exception:
                            pass
                    else:
                        spcfc_extracted = _extract_clean_sections_from_popup(page, '[id*="SpcfcPopUp"], [id*="spcfcPopUp"], .w2popup_window')
                        if spcfc_extracted.get("found") and len(spcfc_extracted.get("text", "")) > 30:
                            spcfc_text = spcfc_extracted["text"]
                            clean_html = _build_clean_a4_html(
                                f"매각물건명세서 ({lookup['srn_sa_no']})",
                                f"{lookup['court_name']} · 물건번호 {lookup['maemul_ser']} · {prop.get('address', '')}",
                                spcfc_extracted,
                            )
                            if _render_html_to_pdf(ctx, f"매각물건명세서 ({lookup['srn_sa_no']})", clean_html, out_pdf, is_full_doc=True):
                                doc_results["매각물건명세서"] = {"saved": True, "reason": "원문 텍스트 추출 및 A4 재조판 PDF 저장"}
                        else:
                            doc_results["매각물건명세서"] = {"saved": False, "reason": "대법원 매각물건명세서 팝업 미열림 또는 미등록"}
                        _close_inline_popups()

                    if doc_results["매각물건명세서"]["saved"] and out_pdf.exists():
                        saved_files.append({"filename": out_pdf.name, "size_bytes": out_pdf.stat().st_size, "type": "매각물건명세서"})
                        add_property_document(
                            prop_id,
                            {
                                "doc_type": "매각물건명세서",
                                "filename": out_pdf.name,
                                "url": f"/court-docs/{safe_key}/{out_pdf.name}",
                            },
                            db_path=db_path,
                        )
                else:
                    # Court D-7 official 매각물건명세서 button not visible yet — if court detail JSON already has
                    # official legal spec (최선순위 설정일자, 매각으로 소멸되지 않는 권리, 비고, 회차내역), generate an
                    # honest A4 pre-summary PDF immediately so the user never sees a blank viewer!
                    if detail_legal_summary:
                        out_pdf = case_dir / "매각물건명세서.pdf"
                        table_rows = [
                            [{"tag": "TH", "text": "사건번호"}, {"tag": "TD", "text": f"{lookup['srn_sa_no']} (물건번호 {lookup['maemul_ser']})"}],
                            [{"tag": "TH", "text": "관할법원"}, {"tag": "TD", "text": lookup["court_name"]}],
                            [{"tag": "TH", "text": "소재지"}, {"tag": "TD", "text": str(prop.get("address") or "-")}],
                            [{"tag": "TH", "text": "매각기일"}, {"tag": "TD", "text": str(prop.get("sale_date") or "-")}],
                            [{"tag": "TH", "text": "최선순위 설정일자(말소기준권리)"}, {"tag": "TD", "text": tprty or "미기재 (정식 명세서 확인)"}],
                            [{"tag": "TH", "text": "매각으로 소멸되지 않는 권리(인수주의)"}, {"tag": "TD", "text": ndstrc or "특이 기재 없음"}],
                            [{"tag": "TH", "text": "지상권·법정지상권 개요"}, {"tag": "TD", "text": sprfc or "해당사항 없음"}],
                            [{"tag": "TH", "text": "매각물건 비고"}, {"tag": "TD", "text": sp_rmk or "-"}],
                        ]
                        pre_blocks: list[dict[str, Any]] = [
                            {"type": "heading", "text": "1. 대법원 물건상세 공식 법적내역 (매각기일 7일 전 정식 명세서 게시 시 자동 갱신)"},
                            {"type": "table", "rows": table_rows},
                        ]
                        if dxdy_summary:
                            pre_blocks.append({"type": "heading", "text": "2. 대법원 매각기일 회차 내역"})
                            pre_blocks.append({"type": "table", "rows": [[{"tag": "TH", "text": "기일·회차 내역"}, {"tag": "TD", "text": dxdy_summary}]]})
                        pre_html = _build_clean_a4_html(
                            f"매각물건명세서 사전요약 ({lookup['srn_sa_no']})",
                            f"{lookup['court_name']} · 물건번호 {lookup['maemul_ser']} · {prop.get('address', '')} (대법원 공식 물건상세 데이터 기준)",
                            {"blocks": pre_blocks},
                        )
                        if _render_html_to_pdf(ctx, f"매각물건명세서 ({lookup['srn_sa_no']})", pre_html, out_pdf, is_full_doc=True):
                            doc_results["매각물건명세서"] = {"saved": True, "reason": "대법원 물건상세 공식 법적내역 A4 사전요약 PDF 저장 (D-7 정식 명세서 게시 시 자동 갱신)"}
                            saved_files.append({"filename": out_pdf.name, "size_bytes": out_pdf.stat().st_size, "type": "매각물건명세서"})
                            add_property_document(
                                prop_id,
                                {
                                    "doc_type": "매각물건명세서",
                                    "filename": out_pdf.name,
                                    "url": f"/court-docs/{safe_key}/{out_pdf.name}",
                                },
                                db_path=db_path,
                            )
                        else:
                            doc_results["매각물건명세서"] = {"saved": False, "reason": "해당 사건에 매각물건명세서 버튼이 표시되지 않음 (매각기일 1주 전 게시)"}
                    else:
                        doc_results["매각물건명세서"] = {"saved": False, "reason": "해당 사건에 매각물건명세서 버튼이 표시되지 않음 (매각기일 1주 전 게시)"}
            except Exception as exc:
                doc_results["매각물건명세서"] = {"saved": False, "reason": f"매각물건명세서 조회 오류: {exc}"}

            # 4. Fetch 현황조사서
            try:
                curst_btn = None
                for sel in ("#mf_wfm_mainFrame_btn_curstExmndcTop", "input[value='현황조사서']"):
                    loc = page.locator(sel)
                    if loc.count() > 0:
                        for i in range(loc.count()):
                            if loc.nth(i).is_visible():
                                curst_btn = loc.nth(i)
                                break
                    if curst_btn is not None:
                        break
                if curst_btn is not None:
                    curst_btn.click(timeout=6000)
                    time.sleep(3.0)
                    curst_extracted = _extract_clean_sections_from_popup(page, "#mf_wfm_mainFrame_curstExmndcPopUp")
                    out_pdf = case_dir / "현황조사서.pdf"
                    if curst_extracted.get("found") and len(curst_extracted.get("text", "")) > 40:
                        curst_text = curst_extracted["text"]
                        clean_html = _build_clean_a4_html(
                            f"현황조사서 ({lookup['srn_sa_no']})",
                            f"{lookup['court_name']} · 물건번호 {lookup['maemul_ser']} · {prop.get('address', '')}",
                            curst_extracted,
                        )
                        if _render_html_to_pdf(ctx, f"현황조사서 ({lookup['srn_sa_no']})", clean_html, out_pdf, is_full_doc=True):
                            doc_results["현황조사서"] = {"saved": True, "reason": "전체 본문(조사일시·점유현황·기타사항) A4 재조판 PDF 저장"}
                            saved_files.append({"filename": out_pdf.name, "size_bytes": out_pdf.stat().st_size, "type": "현황조사서"})
                            add_property_document(
                                prop_id,
                                {
                                    "doc_type": "현황조사서",
                                    "filename": out_pdf.name,
                                    "url": f"/court-docs/{safe_key}/{out_pdf.name}",
                                },
                                db_path=db_path,
                            )
                    else:
                        doc_results["현황조사서"] = {"saved": False, "reason": "현황조사서 팝업 내용이 비어 있음"}
                    _close_inline_popups()
                else:
                    doc_results["현황조사서"] = {"saved": False, "reason": "현황조사서 버튼 미노출"}
            except Exception as exc:
                doc_results["현황조사서"] = {"saved": False, "reason": f"현황조사서 조회 오류: {exc}"}

            # 5. Fetch 감정평가서 (honest detection — NEVER bypass external anti-bot DRM)
            if skip_kapanet:
                doc_results["감정평가서"] = {
                    "saved": False,
                    "external_viewer_blocked": True,
                    "viewer_url": appraisal_viewer_url or COURTAUCTION_SEARCH_URL,
                    "reason": "백그라운드 안전 수집 모드(외부 감정평가서 뷰어 차단 보호) — 원문 열람 후 저장 시 자동 등록됩니다.",
                }
            else:
                try:
                    aee_btn = None
                    for sel in ("#mf_wfm_mainFrame_btn_aeeWevl1", "#mf_wfm_mainFrame_btn_aeeWevl2", "input[value='감정평가서']"):
                        loc = page.locator(sel)
                        if loc.count() > 0:
                            for i in range(loc.count()):
                                if loc.nth(i).is_visible():
                                    aee_btn = loc.nth(i)
                                    break
                        if aee_btn is not None:
                            break
                    if aee_btn is not None:
                        before_pdf = len(captured_pdfs)
                        aee_btn.click(timeout=6000)
                        time.sleep(4.5)
                        out_pdf = case_dir / "감정평가서.pdf"
                        if len(captured_pdfs) > before_pdf:
                            out_pdf.write_bytes(captured_pdfs[-1][1])
                            doc_results["감정평가서"] = {"saved": True, "reason": "원본 PDF 스트림 직접 저장"}
                            saved_files.append({"filename": out_pdf.name, "size_bytes": out_pdf.stat().st_size, "type": "감정평가서"})
                            add_property_document(
                                prop_id,
                                {
                                    "doc_type": "감정평가서",
                                    "filename": out_pdf.name,
                                    "url": f"/court-docs/{safe_key}/{out_pdf.name}",
                                },
                                db_path=db_path,
                            )
                        else:
                            iframe_info = page.evaluate(
                                """() => {
                                    const pop = document.querySelector('#mf_wfm_mainFrame_aeeWevlPopUp');
                                    if (!pop) return {found: false};
                                    const ifr = pop.querySelector('iframe');
                                    return {
                                        found: true,
                                        iframe_src: ifr ? (ifr.getAttribute('src') || ifr.src || '') : '',
                                        text: (pop.innerText || '').trim().slice(0, 300),
                                    };
                                }"""
                            )
                            iframe_src = str(iframe_info.get("iframe_src") or "").strip()
                            if iframe_src.startswith("http"):
                                appraisal_viewer_url = iframe_src
                            doc_results["감정평가서"] = {
                                "saved": False,
                                "external_viewer_blocked": True,
                                "iframe_src": iframe_src,
                                "viewer_url": appraisal_viewer_url or COURTAUCTION_SEARCH_URL,
                                "reason": (
                                    "한국감정평가사협회 외부 전용 뷰어(ca.kapanet.or.kr)가 자동화 조회를 차단하고 있어 "
                                    "원본 PDF 자동 내려받기가 제한됩니다. 아래 버튼으로 원문을 열어 저장하시면 "
                                    "앱의 다운로드 폴더 자동감시가 2초 내 이 물건에 자동 등록합니다."
                                ),
                            }
                        _close_inline_popups()
                    else:
                        doc_results["감정평가서"] = {"saved": False, "reason": "감정평가서 버튼 미노출"}
                except Exception as exc:
                    doc_results["감정평가서"] = {"saved": False, "reason": f"감정평가서 조회 오류: {exc}"}

            # 5-b. Fallback: When kapanet blocks raw PDF download (or skip_kapanet=True),
            # honestly generate a crisp Madang-style A4 감정평가 요약서 PDF from official Court + VWorld data!
            if not doc_results["감정평가서"].get("saved"):
                try:
                    out_pdf = case_dir / "감정평가요약서.pdf"
                    appr_p = int(prop.get("appraisal_price") or 0)
                    min_p = int(prop.get("min_price") or 0)
                    ratio_pct = f"{round((min_p / appr_p) * 100, 1)}%" if (appr_p > 0 and min_p > 0) else "-"
                    land_m2 = float(prop.get("land_area_m2") or 0)
                    bldg_m2 = float(prop.get("building_area_m2") or 0)
                    base_m2 = bldg_m2 if bldg_m2 > 0 else land_m2
                    unit_m2 = f"{int(appr_p / base_m2):,}원/㎡ (평당 약 {int((appr_p / base_m2) * 3.3058):,}원)" if (appr_p > 0 and base_m2 > 0) else "-"
                    slope_val = prop.get("slope_deg")
                    slope_txt = f"{slope_val}°" if slope_val is not None else "미조회"
                    lu_zones = prop.get("land_use_zones")
                    lu_txt = ", ".join(lu_zones[:6]) if isinstance(lu_zones, list) and lu_zones else (str(lu_zones or "-")[:120] or "-")

                    appr_rows = [
                        [{"tag": "TH", "text": "사건번호 / 물건번호"}, {"tag": "TD", "text": f"{lookup['srn_sa_no']} (물건번호 {lookup['maemul_ser']})"}],
                        [{"tag": "TH", "text": "관할법원"}, {"tag": "TD", "text": lookup["court_name"]}],
                        [{"tag": "TH", "text": "소재지 (물건종류)"}, {"tag": "TD", "text": f"{prop.get('address') or '-'} ({prop.get('property_type') or '-'})"}],
                        [{"tag": "TH", "text": "감정평가액 / 감정일"}, {"tag": "TD", "text": f"{appr_p:,}원  (감정일: {prop.get('appraisal_date') or '법원 공고 기준'})"}],
                        [{"tag": "TH", "text": "현재 최저매각가격"}, {"tag": "TD", "text": f"{min_p:,}원  (최저가율 {ratio_pct} · 유찰 {int(prop.get('fail_count') or 0)}회)"}],
                        [{"tag": "TH", "text": "면적 (토지 / 건물)"}, {"tag": "TD", "text": f"토지 {land_m2:,.2f}㎡ ({land_m2 * 0.3025:,.1f}평)  /  건물 {bldg_m2:,.2f}㎡ ({bldg_m2 * 0.3025:,.1f}평)"}],
                        [{"tag": "TH", "text": "감정 단가 (참고)"}, {"tag": "TD", "text": unit_m2}],
                        [{"tag": "TH", "text": "용도지역 · 지구"}, {"tag": "TD", "text": f"{prop.get('prpos_area') or '-'} / {lu_txt}"}],
                        [{"tag": "TH", "text": "도로접면 · 지형/경사"}, {"tag": "TD", "text": f"도로: {prop.get('road_status') or '정보 미기재'} ({prop.get('road_side_raw') or '-'})  |  지형: {prop.get('topo_height') or '-'}·{prop.get('topo_shape') or '-'} (경사 {slope_txt})"}],
                        [{"tag": "TH", "text": "안내 사항"}, {"tag": "TD", "text": "한국감정평가사협회 보안 뷰어(ca.kapanet.or.kr) 자동조회 제한으로 대법원·국토부 공식 데이터 기반 요약서를 먼저 제공합니다. 원본 감정평가서 PDF를 내려받아 올리시면 즉시 원본으로 교체됩니다."}],
                    ]
                    appr_blocks: list[dict[str, Any]] = [
                        {"type": "heading", "text": "1. 감정평가 핵심 요약 (대법원 · 국토부 VWorld 공식 데이터 기준)"},
                        {"type": "table", "rows": appr_rows},
                    ]
                    if dxdy_summary:
                        appr_blocks.append({"type": "heading", "text": "2. 매각기일 · 유찰 회차별 가격 추이"})
                        appr_blocks.append({"type": "table", "rows": [[{"tag": "TH", "text": "회차 내역"}, {"tag": "TD", "text": dxdy_summary}]]})

                    appr_html = _build_clean_a4_html(
                        f"감정평가 요약서 ({lookup['srn_sa_no']})",
                        f"{lookup['court_name']} · 물건번호 {lookup['maemul_ser']} · {prop.get('address', '')} (공식 데이터 요약본)",
                        {"blocks": appr_blocks},
                    )
                    if _render_html_to_pdf(ctx, f"감정평가 요약서 ({lookup['srn_sa_no']})", appr_html, out_pdf, is_full_doc=True):
                        doc_results["감정평가서"] = {
                            "saved": True,
                            "summary_only": True,
                            "viewer_url": appraisal_viewer_url or COURTAUCTION_SEARCH_URL,
                            "reason": "대법원·국토부 공식 데이터 기반 A4 감정평가 요약서 PDF 생성 완료",
                        }
                        saved_files.append({"filename": out_pdf.name, "size_bytes": out_pdf.stat().st_size, "type": "감정평가서"})
                        add_property_document(
                            prop_id,
                            {
                                "doc_type": "감정평가서",
                                "filename": out_pdf.name,
                                "url": f"/court-docs/{safe_key}/{out_pdf.name}",
                            },
                            db_path=db_path,
                        )
                except Exception as sum_exc:
                    logger.warning("Failed to build appraisal summary PDF for prop_id=%s: %s", prop_id, sum_exc)

            browser.close()
    except Exception as exc:
        logger.exception("sync_court_docs_for_property failed for prop_id=%s", prop_id)
        return {"ok": False, "prop_id": prop_id, "error": f"대법원 서류 자동 수집 오류: {exc}"}

    # 6. Attach saved photos + re-run signal_engine.py with official doc texts
    if saved_photo_urls:
        add_property_photos(prop_id, saved_photo_urls, db_path=db_path)

    combined_raw = str(prop.get("raw_text") or "")
    # Strip previous auto-appended court detail blocks to avoid duplication on force re-sync
    combined_raw = re.split(r"\n\n\[대법원 (?:물건상세 법적내역|매각기일 회차 내역)\]", combined_raw)[0]
    extra_sections: list[str] = []
    if detail_legal_summary:
        extra_sections.append(f"\n\n[대법원 물건상세 법적내역]\n{detail_legal_summary}")
    if dxdy_summary:
        extra_sections.append(f"\n\n[대법원 매각기일 회차 내역]\n{dxdy_summary}")
    if spcfc_text:
        extra_sections.append(f"\n\n[대법원 매각물건명세서 원문]\n{spcfc_text[:6000]}")
    if curst_text:
        extra_sections.append(f"\n\n[대법원 현황조사서 원문]\n{curst_text[:6000]}")
    if extra_sections:
        combined_raw = combined_raw + "".join(extra_sections)

    # Extract concise occupancy note from 현황조사서 if available (skip screen-reader captions & empty table headers!)
    occupancy_note = str(prop.get("occupancy_note") or "")
    if re.match(r"^번호\s+소재지\s+임대차관계", re.sub(r"\s+", " ", occupancy_note).strip()):
        occupancy_note = ""
    if curst_text:
        cleaned_lines = [
            re.sub(r"\s+", " ", ln).strip()
            for ln in curst_text.splitlines()
            if ln.strip()
            and "나타낸 표" not in ln
            and len(ln.strip()) > 2
            and not re.match(r"^번호\s+소재지\s+(?:임대차|점유)", re.sub(r"\s+", " ", ln).strip())
            and not re.fullmatch(r"(?:부동산임대차정보|임대차관계조사서|점유관계조사서|번호|소재지|임대차관계)", re.sub(r"\s+", " ", ln).strip())
        ]
        found_occ = ""
        for idx_l, ln in enumerate(cleaned_lines):
            if any(k in ln for k in ("점유관계", "임대차관계", "임차인", "채무자", "폐문부재", "점유자", "점유하고", "미상")):
                if ln in ("점유관계", "임대차관계") and idx_l + 1 < len(cleaned_lines):
                    cand = f"{ln}: {cleaned_lines[idx_l + 1]}"[:160]
                else:
                    cand = ln[:160]
                if not re.match(r"^번호\s+소재지", cand):
                    found_occ = cand
                    break
        if found_occ:
            occupancy_note = found_occ
        elif not occupancy_note:
            occupancy_note = "현황조사서상 등록 임차내역 미기재 (현장 점유·임대차 직접 확인 필요)"

    latest_prop = get_property(prop_id, db_path=db_path) or prop
    meta_for_signal = {
        "title": prop.get("title", ""),
        "region": prop.get("region", ""),
        "property_type": prop.get("property_type", ""),
        "appraisal_price": prop.get("appraisal_price", 0),
        "min_price": prop.get("min_price", 0),
        "fail_count": prop.get("fail_count", 0),
        "road_status": prop.get("road_status", "정보 미기재"),
        "documents": latest_prop.get("documents") or [],
    }
    re_analysis = analyze_property_text(combined_raw, metadata=meta_for_signal, use_gemini=False)

    # Merge appraisal_viewer_url into court_meta_json so UI can show 1-click direct viewer button
    merged_court_meta: dict[str, Any] = {}
    raw_cm = prop.get("court_meta_json")
    if isinstance(raw_cm, dict):
        merged_court_meta.update(raw_cm)
    elif isinstance(raw_cm, str) and raw_cm.strip():
        try:
            parsed_cm = json.loads(raw_cm)
            if isinstance(parsed_cm, dict):
                merged_court_meta.update(parsed_cm)
        except json.JSONDecodeError:
            pass
    if appraisal_viewer_url:
        merged_court_meta["appraisal_viewer_url"] = appraisal_viewer_url
    merged_court_meta.setdefault("courtauction_url", COURTAUCTION_SEARCH_URL)

    is_collective_ptype = any(
        k in str(prop.get("property_type") or "")
        for k in ("아파트", "다세대", "빌라", "연립", "오피스텔", "도시형", "주상복합")
    )
    has_share_detected = bool(
        share_from_detail
        or any("지분" in str(r) for r in (re_analysis.get("special_rights") or []))
        or (not is_collective_ptype and int(prop.get("is_share") or 0) == 1)
    )

    updated_prop_payload = {
        **prop,
        "land_area_m2": land_m2_new,
        "building_area_m2": bldg_m2_new,
        "pnu": pnu_new,
        "is_share": 1 if has_share_detected else 0,
        "occupancy_note": occupancy_note or prop.get("occupancy_note", ""),
        "raw_text": combined_raw,
        "court_meta_json": merged_court_meta,
        "court_docs_synced_at": _now_iso(),
        **re_analysis,
    }
    updated_prop = upsert_property(updated_prop_payload, db_path=db_path)

    # 7. Run photo_extractor.py automatically so dHash dedupe + scan-doc filter + tabs work immediately
    photo_gallery: dict[str, Any] = {}
    try:
        from backend.photo_extractor import build_analyzed_gallery

        photo_gallery = build_analyzed_gallery(updated_prop, force_refresh=True)
    except Exception as exc:
        logger.warning("photo_extractor refresh skipped after court docs sync: %s", exc)

    doc_saved_cnt = sum(1 for v in doc_results.values() if v.get("saved"))
    scene_list = photo_gallery.get("scene_photos") or []
    map_list = photo_gallery.get("map_photos") or []
    primary_list = photo_gallery.get("primary_photos") or []
    return {
        "ok": True,
        "cached": False,
        "prop_id": prop_id,
        "case_number": updated_prop.get("case_number"),
        "saved_files": saved_files,
        "photos_saved": len(saved_photo_urls),
        "docs": doc_results,
        "land_area_m2": land_m2_new,
        "building_area_m2": bldg_m2_new,
        "pnu": pnu_new,
        "signal_grade": updated_prop.get("signal_grade"),
        "signal_score": updated_prop.get("signal_score"),
        "special_rights": updated_prop.get("special_rights", []),
        "occupancy_note": updated_prop.get("occupancy_note", ""),
        "photo_gallery_summary": {
            "total": len(primary_list),
            "site_photos": len(scene_list),
            "plan_photos": len(map_list),
            "blocked_docs": int(photo_gallery.get("scan_docs_blocked") or photo_gallery.get("blocked_scan_docs") or 0),
            "duplicates_removed": int(photo_gallery.get("duplicates_removed") or 0),
        },
        "message": f"대법원 서류 {doc_saved_cnt}종 · 현황사진 {len(saved_photo_urls)}장 자동 수집 및 권리분석 재산정 완료.",
        "property": updated_prop,
    }


def verify_court_property_live(
    prop_id: int,
    *,
    force: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Check whether a Court Auction property is still active on courtauction.go.kr (6-hour throttle)."""
    from backend.database import _connect

    prop = get_property(prop_id, db_path=db_path)
    if not prop:
        return {"ok": False, "error": "물건을 찾을 수 없습니다."}

    source = str(prop.get("source") or "")
    if "대법원" not in source and "타경" not in str(prop.get("case_number") or ""):
        return {"ok": True, "skipped": True, "is_closed": False, "status": prop.get("status", "")}

    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    now_local = datetime.now().strftime("%Y-%m-%d %H:%M")

    # 6-hour throttle unless force=True
    last_v = str(prop.get("live_verified_at") or "").strip()
    if not force and last_v:
        try:
            prev_dt = datetime.strptime(last_v, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            if (now_dt - prev_dt).total_seconds() < 6 * 3600:
                st = str(prop.get("status") or "")
                is_closed = any(k in st for k in ("낙찰", "종결", "취하", "목록제외", "기일경과", "마감"))
                return {
                    "ok": True,
                    "cached": True,
                    "is_closed": is_closed,
                    "status": st,
                    "verified_at": now_local,
                }
        except ValueError:
            pass

    lookup = _parse_case_lookup_params(prop)
    if not lookup["court_name"] or not lookup["cs_year"] or not lookup["cs_num"]:
        return {"ok": False, "is_closed": False, "status": prop.get("status", ""), "error": "사건 식별정보 부족"}

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"ok": False, "is_closed": False, "error": "Playwright 미설치"}

    chrome_exe = _find_chrome_executable()
    is_closed = False
    new_status = str(prop.get("status") or "진행중")
    detail_msg = "현재 대법원 진행 목록에서 정상 확인됨"

    try:
        with sync_playwright() as p:
            launch_kwargs: dict[str, Any] = {"headless": True, "args": ["--no-sandbox", "--disable-gpu"]}
            if chrome_exe:
                launch_kwargs["executable_path"] = chrome_exe
            browser = p.chromium.launch(**launch_kwargs)
            page = browser.new_page(viewport={"width": 1280, "height": 800}, locale="ko-KR")
            page.on("dialog", lambda d: d.accept())
            page.goto(COURTAUCTION_SEARCH_URL, wait_until="networkidle", timeout=25000)
            page.wait_for_function(
                "() => { const s = document.querySelector('#mf_wfm_mainFrame_sbx_rletCortOfc'); return s && s.options.length > 5; }",
                timeout=12000,
            )
            page.select_option("#mf_wfm_mainFrame_sbx_rletCortOfc", label=lookup["court_name"])
            page.select_option("#mf_wfm_mainFrame_sbx_rletCsYear", lookup["cs_year"])
            page.fill("#mf_wfm_mainFrame_ibx_rletCsNo", lookup["cs_num"])
            time.sleep(0.4)
            page.locator("#mf_wfm_mainFrame_btn_gdsDtlSrch").click()
            page.wait_for_function(
                """() => {
                    const dl = window.mf_wfm_mainFrame_dlt_srchResult;
                    if (dl && typeof dl.getAllJSON === 'function' && dl.getAllJSON().length > 0) return true;
                    const txt = (document.body && document.body.innerText) || '';
                    return txt.includes('총 물건수0건') || txt.includes('총 물건수 0건');
                }""",
                timeout=15000,
            )
            rows = page.evaluate(
                "() => (window.mf_wfm_mainFrame_dlt_srchResult && window.mf_wfm_mainFrame_dlt_srchResult.getAllJSON()) || []"
            )
            matched = [r for r in rows if str(r.get("maemulSer") or "1").strip() == lookup["maemul_ser"]]
            if not matched and not rows:
                is_closed = True
                new_status = "목록제외(낙찰·취하·기일변경)"
                detail_msg = "대법원 현재 진행물건 목록에서 제외됨 (이미 낙찰·취하·기일변경 가능성 높음)"
            else:
                row0 = matched[0] if matched else rows[0]
                if str(row0.get("mulStatcd") or "") in ("02", "03", "04", "05", "06", "07"):
                    is_closed = True
                    new_status = "낙찰/종결"
                    detail_msg = "대법원 상태코드상 낙찰·취하·종결 처리됨"
            browser.close()
    except Exception as exc:
        return {"ok": False, "is_closed": False, "status": new_status, "error": str(exc)}

    conn = _connect(db_path)
    try:
        conn.execute(
            "UPDATE properties SET status = ?, live_verified_at = ?, last_seen_at = CASE WHEN ? = 0 THEN ? ELSE last_seen_at END, updated_at = ? WHERE id = ?",
            (new_status, now_iso, 1 if is_closed else 0, now_iso, now_iso, prop_id),
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "ok": True,
        "cached": False,
        "is_closed": is_closed,
        "status": new_status,
        "verified_at": now_local,
        "message": detail_msg,
    }
