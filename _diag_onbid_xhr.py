from __future__ import annotations

import json
from playwright.sync_api import sync_playwright

CHROME_EXE = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, executable_path=CHROME_EXE)
    page = browser.new_page(viewport={"width": 1440, "height": 900})

    captured = []
    def _on_req(req):
        if "CltrBidRsltController/cltrBidRsltClg.do" in req.url or "CltrClbtCltrClgController" in req.url:
            captured.append((req.url, req.method, req.post_data))
    page.on("request", _on_req)

    # 1. Open Bid Results page and capture its XHR payload structure
    page.goto("https://www.onbid.co.kr/op/cltrpbancinf/bidrsltmng/cltrbidrslt/CltrBidRsltController/mvmnCltrBidRsltClg.do", wait_until="networkidle", timeout=30000)
    page.wait_for_timeout(1000)
    print("BID_RSLT_CAPTURED_REQS:", captured[:3])

    # Inspect all inputs in search form on bid result page
    all_inp = page.eval_on_selector_all(
        "input[type='text']",
        "els => els.map(e => ({id: e.id, name: e.name, ph: e.placeholder, label: e.closest('td,div,li')?.previousElementSibling?.innerText?.trim() || ''}))"
    )
    print("ALL_RSLT_INPUTS:", [x for x in all_inp if x["id"] not in ("mainSwd", "srchTopSwd", "sch01", "srchMobTopSwd")][:15])

    # Now use page.evaluate fetch() with the same session to query cltrBidRsltClg.do for 2026-03237-001 and 2025-18314-001!
    for mng_no in ("2026-03237-001", "2025-18314-001"):
        res_txt = page.evaluate("""async (mngNo) => {
            const resp = await fetch('/op/cltrpbancinf/bidrsltmng/cltrbidrslt/CltrBidRsltController/cltrBidRsltClg.do', {
                method: 'POST',
                headers: {'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8', 'X-Requested-With': 'XMLHttpRequest'},
                body: new URLSearchParams({
                    cltrMngNo: mngNo,
                    srchCltrMngNo: mngNo,
                    cltrMnmtNo: mngNo,
                    pageIndex: '1',
                    recordCountPerPage: '20',
                    opbdBgdd: '2026-01-01',
                    opbdEndd: '2026-12-31'
                }).toString()
            });
            return (await resp.text()).slice(0, 1200);
        }""", mng_no)
        print(f"\n=== BID_RSLT_FETCH({mng_no}) ===")
        print(res_txt[:900])

    # 2. Open Real Estate List page and capture its XHR payload structure
    captured.clear()
    page.goto("https://www.onbid.co.kr/op/cltrpbancinf/clbtcltrclg/cltrclbtcltrclg/CltrClbtCltrClgController/mvmnCltrRlstClg.do", wait_until="networkidle", timeout=30000)
    page.wait_for_timeout(1200)
    print("\nRLST_LIST_CAPTURED_REQS:", captured[:5])
    browser.close()
