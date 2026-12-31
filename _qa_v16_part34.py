from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

APP_DIR = Path(r"C:\Users\sh\Desktop\06_AI_개발\auction_signal_app")
CHROME_EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
sys.path.insert(0, str(APP_DIR))

from backend.config import DB_PATH
from backend.database import get_property
from backend.onbid_docs import _extract_pdf_text_for_property
from backend.signal_engine import detect_co_ownership_share


def main() -> None:
    print("=== [TEST 3] BATCH SHARE RESCAN ON EXISTING ONBID PDFs ===", flush=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cols = [r[1] for r in conn.execute("PRAGMA table_info(properties)").fetchall()]
    doc_col = "documents_json" if "documents_json" in cols else "documents"
    sr_col = "special_rights_json" if "special_rights_json" in cols else "special_rights"
    rows = conn.execute(
        f"SELECT id, case_number FROM properties WHERE source LIKE '%온비드%' AND {doc_col} LIKE '%.pdf%'"
    ).fetchall()
    scanned = 0
    newly_tagged = 0
    already_tagged = 0
    for r in rows:
        prop = get_property(r["id"])
        if not prop:
            continue
        scanned += 1
        pdf_txt = _extract_pdf_text_for_property(prop)
        sh = detect_co_ownership_share((prop.get("raw_text") or "") + "\n" + pdf_txt)
        if sh["is_share"]:
            cur_rights = list(prop.get("special_rights") or [])
            has_tag = any("공유지분" in x or "지분" in x for x in cur_rights)
            if not has_tag or not prop.get("is_share"):
                tag = f"공유지분({sh['share_ratio']})" if sh.get("share_ratio") else "공유지분"
                if not has_tag:
                    cur_rights.insert(0, tag)
                conn.execute(
                    f"UPDATE properties SET is_share = 1, {sr_col} = ? WHERE id = ?",
                    (json.dumps(cur_rights, ensure_ascii=False), r["id"]),
                )
                newly_tagged += 1
            else:
                already_tagged += 1
    conn.commit()
    conn.close()
    print(f"BATCH_SHARE_RESCAN: scanned_with_pdf={scanned}, newly_tagged_share={newly_tagged}, already_tagged={already_tagged}", flush=True)

    print("\n=== [TEST 4] HEADLESS CHROME UI CHECK (온비드-2025-18314-001) ===", flush=True)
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
                with urllib.request.urlopen("http://127.0.0.1:8781/api/properties?limit=2", timeout=2) as resp:
                    if resp.status == 200:
                        break
            except Exception:
                time.sleep(0.5)

        from playwright.sync_api import sync_playwright

        page_errors: list[str] = []
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, executable_path=CHROME_EXE)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.goto("http://127.0.0.1:8781/", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector("tbody tr[data-id]", timeout=15000)

            page.fill("#searchInput", "2025-18314-001")
            page.click("#btnSearch")
            page.wait_for_timeout(1500)
            page.locator("tbody tr[data-id]").first.click()
            page.wait_for_selector("#detailPageBody .madang-summary-header", timeout=15000)
            page.wait_for_timeout(1500)

            sidebar_text = page.locator("#sidebarFavMenuCard").inner_text()
            has_jaesan = "재산명세서(공매)" in sidebar_text
            has_gongmae_notice = "공매공고문" in sidebar_text
            has_hyunhwang = "현황조사서" in sidebar_text
            grade_badges = page.locator("#detailPageBody .grade-badge, #detailPageBody .grade-pill-solid").all_inner_texts()
            footer_grade_texts = page.locator("#detailPageBody .media-card-footer span").all_inner_texts()
            has_contradiction = any("미분석" in g for g in grade_badges) and any("C등급" in f for f in footer_grade_texts)
            browser.close()

        print(
            "CHROME_QA_V16:",
            json.dumps(
                {
                    "has_jaesan_menu": has_jaesan,
                    "has_gongmae_notice_menu": has_gongmae_notice,
                    "has_hyunhwang_menu_should_be_false": has_hyunhwang,
                    "grade_badges": grade_badges,
                    "footer_grade_texts": footer_grade_texts,
                    "has_grade_contradiction": has_contradiction,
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
