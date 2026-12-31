from __future__ import annotations

import json
import os
import py_compile
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

APP_DIR = Path(r"C:\Users\sh\Desktop\06_AI_개발\auction_signal_app")
CHROME_EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
sys.path.insert(0, str(APP_DIR))

for f in [
    APP_DIR / "backend" / "ingest_dropbox.py",
    APP_DIR / "backend" / "auto_watcher.py",
    APP_DIR / "backend" / "courtauction_docs.py",
    APP_DIR / "backend" / "signal_engine.py",
    APP_DIR / "backend" / "ingest_onbid.py",
    APP_DIR / "backend" / "main.py",
]:
    py_compile.compile(str(f), doraise=True)
print("SYNTAX_ALL_6_OK", flush=True)

from backend.config import DB_PATH, DOCS_DIR, DROPBOX_DIR
from backend.courtauction_docs import sync_court_docs_for_property
from backend.database import get_property, get_setting, set_setting
from backend.ingest_dropbox import ingest_single_file
from backend.ingest_onbid import sync_onbid
from backend.signal_engine import analyze_property_text


def main() -> None:
    # Enable watch_downloads=1 in DB settings as well so restarts keep it ON
    set_setting("watch_downloads", "1")

    # === TEST 1: AUTO-ATTACH PDF FROM 경매_투입함 TO EXISTING CASE (ZERO DUPLICATES) ===
    print("\n=== [TEST 1] DROPBOX AUTO-ATTACH TO EXISTING CASE ===", flush=True)
    conn = sqlite3.connect(DB_PATH)
    row_104599 = conn.execute("SELECT id, case_number, documents FROM properties WHERE case_number LIKE '%2025타경104599(2)%'").fetchone()
    total_before = conn.execute("SELECT COUNT(*) FROM properties").fetchone()[0]
    conn.close()
    if row_104599:
        pid_t = row_104599[0]
        import pymupdf
        DROPBOX_DIR.mkdir(parents=True, exist_ok=True)
        test_pdf = DROPBOX_DIR / "2025타경104599(2)_감정평가서_자동테스트.pdf"
        doc = pymupdf.open()
        pg = doc.new_page()
        pg.insert_text((40, 60), "감정평가서 서울중앙지방법원 2025타경104599(2) 적선동 80")
        doc.save(str(test_pdf))
        doc.close()

        attached = ingest_single_file(test_pdf)
        conn = sqlite3.connect(DB_PATH)
        total_after = conn.execute("SELECT COUNT(*) FROM properties").fetchone()[0]
        conn.close()
        attached_docs = attached.get("documents") or []
        found_test_doc = [d for d in attached_docs if "자동테스트" in str(d.get("filename") or "")]
        print(
            f"TEST1_AUTO_ATTACH: target_id={pid_t}, returned_id={attached.get('id')}, "
            f"duplicates_created={total_after - total_before}, doc_attached={bool(found_test_doc)}, "
            f"doc_type={found_test_doc[0].get('doc_type') if found_test_doc else None}",
            flush=True,
        )
        # Clean up test PDF and test document entry cleanly
        test_pdf.unlink(missing_ok=True)
        conn = sqlite3.connect(DB_PATH)
        r_clean = conn.execute("SELECT documents, raw_text FROM properties WHERE id = ?", (pid_t,)).fetchone()
        if r_clean:
            docs_clean = [d for d in json.loads(r_clean[0] or "[]") if "자동테스트" not in str(d.get("filename") or "")]
            raw_clean = str(r_clean[1] or "").split("[자동첨부 문서:")[0].strip()
            conn.execute("UPDATE properties SET documents = ?, raw_text = ? WHERE id = ?", (json.dumps(docs_clean, ensure_ascii=False), raw_clean, pid_t))
            conn.commit()
        conn.close()
        for fp in (DOCS_DIR / "서울중앙_2025타경104599_2").glob("*자동테스트*"):
            fp.unlink(missing_ok=True)

    # === TEST 2: LIVE D-2 매각물건명세서.pdf CAPTURE (전주 2025타경31996(3)) ===
    print("\n=== [TEST 2] LIVE D-2 매각물건명세서.pdf CAPTURE (전주 2025타경31996(3)) ===", flush=True)
    conn = sqlite3.connect(DB_PATH)
    row_jj = conn.execute("SELECT id, case_number, sale_date FROM properties WHERE case_number LIKE '%31996(3)%'").fetchone()
    conn.close()
    if row_jj:
        jj_res = sync_court_docs_for_property(row_jj[0], force=True)
        print(
            "TEST2_JEONJU_SPEC:",
            json.dumps(
                {
                    "id": row_jj[0],
                    "case": row_jj[1],
                    "sale_date": row_jj[2],
                    "ok": jj_res.get("ok"),
                    "doc_results": jj_res.get("doc_results"),
                    "saved_files": jj_res.get("saved_files"),
                },
                ensure_ascii=False,
            ),
            flush=True,
        )

    # === TEST 3: FULL ONBID ALL-PAGES MULTI-ROUND & SAFE SWEEP ===
    print("\n=== [TEST 3] FULL ONBID ALL-PAGES MULTI-ROUND & SAFE SWEEP ===", flush=True)
    conn = sqlite3.connect(DB_PATH)
    far_before = conn.execute("SELECT COUNT(*) FROM properties WHERE source='온비드공매' AND sale_date >= '2027-02-01'").fetchone()[0]
    conn.close()
    onbid_key = (get_setting("onbid_api_key", "") or get_setting("data_go_kr_key", "") or "").strip()
    ob_res = sync_onbid(api_key=onbid_key, max_items=15000, use_gemini=False) if onbid_key else {}
    conn = sqlite3.connect(DB_PATH)
    far_after = conn.execute("SELECT COUNT(*) FROM properties WHERE source='온비드공매' AND sale_date >= '2027-02-01'").fetchone()[0]
    ob_statuses = conn.execute("SELECT status, COUNT(*) FROM properties WHERE source='온비드공매' GROUP BY status ORDER BY COUNT(*) DESC").fetchall()
    conn.close()
    print(
        f"TEST3_ONBID_SWEEP: far_2027_02={far_before} -> {far_after}, "
        f"imported={ob_res.get('imported')}, updated_existing={ob_res.get('updated_existing')}, "
        f"swept_closed={ob_res.get('swept_closed')}, statuses={ob_statuses}",
        flush=True,
    )

    # === TEST 4: FULL DB GRADE & LEGAL RECALIBRATION (KILL B-74 CLONE BUG!) ===
    print("\n=== [TEST 4] FULL DB GRADE & LEGAL RECALIBRATION ===", flush=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    b74_before = conn.execute("SELECT COUNT(*) FROM properties WHERE signal_grade='B' AND signal_score=74").fetchone()[0]
    grade_dist_before = conn.execute("SELECT signal_grade, COUNT(*) FROM properties GROUP BY signal_grade").fetchall()

    all_rows = conn.execute(
        "SELECT id, title, address, property_type, appraisal_price, min_price, fail_count, sale_date, "
        "road_status, is_share, farmland_cert_required, documents, raw_text, special_rights FROM properties"
    ).fetchall()
    updates = []
    for r in all_rows:
        try:
            docs_list = json.loads(r["documents"] or "[]")
        except Exception:
            docs_list = []
        meta = {
            "title": r["title"] or "",
            "address": r["address"] or "",
            "property_type": r["property_type"] or "",
            "appraisal_price": r["appraisal_price"] or 0,
            "min_price": r["min_price"] or 0,
            "fail_count": r["fail_count"] or 0,
            "sale_date": r["sale_date"] or "",
            "road_status": r["road_status"] or "",
            "is_share": r["is_share"] or 0,
            "farmland_cert_required": r["farmland_cert_required"] if r["farmland_cert_required"] is not None else -1,
            "documents": docs_list,
        }
        an = analyze_property_text(r["raw_text"] or "", metadata=meta, use_gemini=False)
        # Preserve explicit is_share=1 as 공유지분 tag if detected earlier from PDFs
        sp = list(an["special_rights"])
        if meta["is_share"] and not any("지분" in x for x in sp):
            sp.insert(0, "공유지분")
        # Normalize legacy '지분' -> '공유지분'
        sp = ["공유지분" if x == "지분" else x for x in sp]
        updates.append(
            (
                json.dumps(sp, ensure_ascii=False),
                an["signal_grade"],
                an["signal_score"],
                an["signal_summary"],
                json.dumps(an["signal_reasons"], ensure_ascii=False),
                r["id"],
            )
        )
    conn.executemany(
        "UPDATE properties SET special_rights=?, signal_grade=?, signal_score=?, signal_summary=?, signal_reasons=? WHERE id=?",
        updates,
    )
    conn.commit()
    b74_after = conn.execute("SELECT COUNT(*) FROM properties WHERE signal_grade='B' AND signal_score=74").fetchone()[0]
    grade_dist_after = conn.execute("SELECT signal_grade, COUNT(*) FROM properties GROUP BY signal_grade").fetchall()
    # Check the 2 screenshot cases specifically!
    sample_check = conn.execute(
        "SELECT case_number, signal_grade, signal_score, special_rights FROM properties "
        "WHERE case_number LIKE '%30401(2)%' OR case_number LIKE '%710(2)%' OR case_number LIKE '%31996(3)%'"
    ).fetchall()
    conn.close()
    print(f"TEST4_GRADES: B74_before={b74_before} -> B74_after={b74_after}", flush=True)
    print(f"  dist_before={grade_dist_before}", flush=True)
    print(f"  dist_after={grade_dist_after}", flush=True)
    print(f"  screenshot_cases={[(x[0], x[1], x[2], x[3]) for x in sample_check]}", flush=True)

    # === TEST 5: HEADLESS CHROME FINAL SMOKE CHECK (PORT 8781) ===
    print("\n=== [TEST 5] HEADLESS CHROME FINAL SMOKE CHECK ===", flush=True)
    env = os.environ.copy()
    env["AUCTION_APP_PORT"] = "8781"
    env["AUCTION_NO_BROWSER"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "8781"],
        cwd=str(APP_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        for _ in range(30):
            try:
                with urllib.request.urlopen("http://127.0.0.1:8781/api/watcher/status", timeout=2) as resp:
                    if resp.status == 200:
                        watcher_st = json.loads(resp.read().decode("utf-8"))
                        break
            except Exception:
                time.sleep(0.5)

        from playwright.sync_api import sync_playwright
        page_errors = []
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, executable_path=CHROME_EXE)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.goto("http://127.0.0.1:8781/", wait_until="domcontentloaded", timeout=20000)
            page.wait_for_selector("tbody tr[data-id]", timeout=15000)
            rows_cnt = page.locator("tbody tr[data-id]").count()
            browser.close()
        print(
            "TEST5_CHROME:",
            json.dumps(
                {
                    "watcher_running": watcher_st.get("running"),
                    "watch_downloads_default_on": watcher_st.get("watch_downloads"),
                    "rows_rendered": rows_cnt,
                    "page_errors": page_errors,
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()


if __name__ == "__main__":
    main()
