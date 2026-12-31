"""Comprehensive QA & Integration Verification test suite for auction_signal_app."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import requests

APP_ROOT = Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from backend.config import DROPBOX_DIR
from backend.database import (
    delete_property,
    get_property,
    get_setting,
    get_stats,
    init_db,
    search_properties,
    set_setting,
    update_checklist,
)
from backend.ingest_dropbox import (
    extract_text_from_file,
    ingest_single_file,
    parse_auction_metadata,
    parse_korean_money,
    scan_dropbox,
)
from backend.ingest_onbid import sync_onbid
from backend.signal_engine import RateLimiter, analyze_property_text


class TestDatabaseAndSeed(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "test_auction.db"
        init_db(self.db_path)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_seed_count_and_indexes(self) -> None:
        stats = get_stats(self.db_path)
        self.assertEqual(stats["total"], 22)
        self.assertGreaterEqual(stats["by_grade"]["A"], 3)
        self.assertGreaterEqual(stats["by_grade"]["B"], 2)
        self.assertGreaterEqual(stats["by_grade"]["C"], 2)
        self.assertGreaterEqual(len(stats["by_special_right"]), 12)

        conn = sqlite3.connect(str(self.db_path))
        try:
            indexes = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='properties'"
                ).fetchall()
            }
        finally:
            conn.close()

        expected_indexes = {
            "idx_properties_grade_price",
            "idx_properties_region_grade",
            "idx_properties_source_grade",
            "idx_properties_score",
        }
        self.assertTrue(expected_indexes.issubset(indexes), f"Missing indexes: {expected_indexes - indexes}")

    def test_cross_filter_under_100ms(self) -> None:
        t0 = time.perf_counter()
        results = search_properties(
            grades=["A", "B"],
            max_price=300_000_000,
            special_right="유치권",
            sort_by="grade_price",
            db_path=self.db_path,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        self.assertLess(elapsed_ms, 100.0, f"Cross-filter took {elapsed_ms:.2f}ms (>= 100ms)")
        self.assertGreaterEqual(len(results), 3)
        for item in results:
            self.assertIn(item["signal_grade"], ("A", "B"))
            self.assertLessEqual(item["min_price"], 300_000_000)
            self.assertIn("유치권", item["special_rights"])

        # Verify Grade A seed cases were not wrongly downgraded
        by_case = {r["case_number"]: r for r in results}
        self.assertEqual(by_case["2024타경51842"]["signal_grade"], "A")
        self.assertEqual(by_case["2024타경109215"]["signal_grade"], "A")
        self.assertEqual(by_case["2024타경33419"]["signal_grade"], "B")

    def test_checklist_settings_and_delete(self) -> None:
        all_items = search_properties(db_path=self.db_path)
        target = all_items[0]
        prop_id = target["id"]

        new_checklist = [
            {"id": 1, "text": "항목 1", "checked": True},
            {"id": 2, "text": "항목 2", "checked": False},
            {"id": 3, "text": "항목 3", "checked": True},
        ]
        updated = update_checklist(prop_id, new_checklist, db_path=self.db_path)
        self.assertIsNotNone(updated)
        self.assertEqual(updated["checklist"], new_checklist)

        set_setting("rate_limit_seconds", "20.0", db_path=self.db_path)
        self.assertEqual(get_setting("rate_limit_seconds", db_path=self.db_path), "20.0")

        self.assertTrue(delete_property(prop_id, db_path=self.db_path))
        self.assertIsNone(get_property(prop_id, db_path=self.db_path))


class TestSignalEngine(unittest.TestCase):
    def test_grade_a_post_seizure_and_vacant(self) -> None:
        raw_text = (
            "공사대금 9,000만원 유치권 신고 있음. "
            "경매개시결정 기입등기 이후 점유를 개시하였으며 현장 방문 당시 폐문부재 및 공실 상태. "
            "공사계약서 및 세금계산서 등 증빙서류를 법원에 제출하지 않음."
        )
        res = analyze_property_text(
            raw_text=raw_text,
            metadata={
                "region": "경기",
                "property_type": "근린상가",
                "appraisal_price": 300_000_000,
                "min_price": 180_000_000,
                "fail_count": 2,
            },
            use_gemini=False,
        )
        self.assertEqual(res["signal_grade"], "A")
        self.assertGreaterEqual(res["signal_score"], 80)
        self.assertIn("유치권", res["special_rights"])
        self.assertEqual(len(res["checklist"]), 3)
        self.assertGreaterEqual(len(res["precedents"]), 2)
        self.assertIn("law.go.kr", res["ordinance_url"])

    def test_grade_b_uncertain_with_high_fail_count(self) -> None:
        raw_text = (
            "시공사로부터 공사대금 1억 2,000만원 과다 유치권 신고가 접수되었으나 성립 여부 불명. "
            "법원 기록 열람 및 현장 조사 필요."
        )
        res = analyze_property_text(
            raw_text=raw_text,
            metadata={
                "region": "서울",
                "property_type": "다세대주택",
                "appraisal_price": 400_000_000,
                "min_price": 204_800_000,
                "fail_count": 3,
            },
            use_gemini=False,
        )
        self.assertEqual(res["signal_grade"], "B")
        self.assertGreaterEqual(res["signal_score"], 55)
        self.assertLessEqual(res["signal_score"], 79)
        self.assertEqual(len(res["checklist"]), 3)

    def test_grade_c_confirmed_lawful_occupancy_and_contract(self) -> None:
        raw_text = (
            "유치권자 OO건설이 경매개시 전부터 경비원 상주하며 적법 점유 확인됨. "
            "공사계약서 및 세금계산서 완비, 공사대금 2억 5,000만원 확정판결 존재하여 근거 명확."
        )
        res = analyze_property_text(
            raw_text=raw_text,
            metadata={
                "region": "부산",
                "property_type": "근린상가",
                "appraisal_price": 500_000_000,
                "min_price": 320_000_000,
                "fail_count": 2,
            },
            use_gemini=False,
        )
        self.assertEqual(res["signal_grade"], "C")
        self.assertLessEqual(res["signal_score"], 54)
        self.assertEqual(len(res["checklist"]), 3)

    def test_rate_limiter_enforces_min_interval(self) -> None:
        limiter = RateLimiter(min_interval=0.15)
        first_sleep = limiter.wait()
        self.assertEqual(first_sleep, 0.0)

        t0 = time.monotonic()
        second_sleep = limiter.wait()
        elapsed = time.monotonic() - t0
        self.assertGreaterEqual(second_sleep, 0.10)
        self.assertGreaterEqual(elapsed, 0.12)


class TestDropboxAndParsers(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmpdir.name)
        self.db_path = self.tmp_dir / "dropbox_test.db"
        init_db(self.db_path)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_korean_money_parser(self) -> None:
        self.assertEqual(parse_korean_money("3억 5,000만원"), 350_000_000)
        self.assertEqual(parse_korean_money("2억1000만"), 210_000_000)
        self.assertEqual(parse_korean_money("245,000,000원"), 245_000_000)
        self.assertEqual(parse_korean_money("8,500만원"), 85_000_000)

    def test_sample_txt_dropbox_scan(self) -> None:
        sample_file = DROPBOX_DIR / "샘플_2025타경10482_유치권_A등급.txt"
        self.assertTrue(sample_file.exists(), f"Missing sample file: {sample_file}")

        item = ingest_single_file(sample_file, db_path=self.db_path, use_gemini=False)
        self.assertEqual(item["case_number"], "2025타경10482")
        self.assertEqual(item["region"], "경기")
        self.assertEqual(item["appraisal_price"], 350_000_000)
        self.assertEqual(item["min_price"], 210_000_000)
        self.assertEqual(item["fail_count"], 2)
        self.assertEqual(item["special_rights"], ["유치권"])
        self.assertEqual(item["signal_grade"], "A")
        self.assertGreaterEqual(item["signal_score"], 80)

    def test_generated_korean_pdf_extraction_and_ingest(self) -> None:
        import fitz  # PyMuPDF

        pdf_path = self.tmp_dir / "2025타경77701_인천_유치권_테스트.pdf"
        lines = [
            "사건번호: 2025타경77701",
            "소재지: 인천광역시 연수구 송도동 123-4 1층 101호",
            "물건종류: 근린상가",
            "감정평가액: 4억 2,000만원",
            "최저매각가격: 2억 1,000만원",
            "유찰횟수: 유찰 3회",
            "비고: 경매개시결정 기입등기 이후 점유 개시 및 유치권 신고됨.",
            "현황조사서: 3회 방문 모두 폐문부재 및 공실 상태이며 소명자료 미제출.",
        ]

        doc = fitz.open()
        page = doc.new_page()
        malgun = Path(r"C:\Windows\Fonts\malgun.ttf")
        if malgun.exists():
            page.insert_font(fontname="kr", fontfile=str(malgun))
            font_kw = {"fontname": "kr"}
        else:
            font_kw = {"fontname": "korea"}

        y = 72
        for line in lines:
            page.insert_text((50, y), line, fontsize=11, **font_kw)
            y += 22
        doc.save(str(pdf_path))
        doc.close()

        extracted = extract_text_from_file(pdf_path)
        self.assertIn("2025타경77701", extracted)
        self.assertIn("폐문부재", extracted)

        meta = parse_auction_metadata(extracted, pdf_path.name)
        self.assertEqual(meta["case_number"], "2025타경77701")
        self.assertEqual(meta["region"], "인천")
        self.assertEqual(meta["appraisal_price"], 420_000_000)
        self.assertEqual(meta["min_price"], 210_000_000)
        self.assertEqual(meta["fail_count"], 3)

        scan_res = scan_dropbox(dropbox_dir=self.tmp_dir, db_path=self.db_path, use_gemini=False)
        self.assertEqual(scan_res["scanned"], 1)
        self.assertEqual(scan_res["imported"], 1)
        self.assertEqual(scan_res["errors"], [])
        self.assertEqual(scan_res["files"][0]["case_number"], "2025타경77701")
        self.assertEqual(scan_res["files"][0]["signal_grade"], "A")


class TestOnbidDemoSync(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "onbid_test.db"
        init_db(self.db_path)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_onbid_demo_sync(self) -> None:
        res = sync_onbid(api_key="", db_path=self.db_path, use_gemini=False)
        self.assertEqual(res["mode"], "demo")
        self.assertEqual(res["imported"], 2)
        self.assertEqual(len(res["items"]), 2)

        by_case = {it["case_number"]: it for it in res["items"]}
        self.assertEqual(by_case["온비드-2026-88102"]["signal_grade"], "A")
        self.assertEqual(by_case["온비드-2026-88219"]["signal_grade"], "B")


class TestLiveFastAPIIntegration(unittest.TestCase):
    PORT = 18765
    BASE_URL = f"http://127.0.0.1:{PORT}"
    server = None
    thread = None

    @classmethod
    def setUpClass(cls) -> None:
        import threading
        import uvicorn
        from backend.main import app as fastapi_app

        config = uvicorn.Config(
            fastapi_app,
            host="127.0.0.1",
            port=cls.PORT,
            log_level="warning",
        )
        cls.server = uvicorn.Server(config)
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()

        deadline = time.time() + 10.0
        last_err: Exception | None = None
        while time.time() < deadline:
            if cls.server.started:
                try:
                    r = requests.get(f"{cls.BASE_URL}/api/health", timeout=2.0)
                    if r.status_code == 200:
                        return
                except Exception as exc:
                    last_err = exc
            time.sleep(0.15)

        cls.tearDownClass()
        raise RuntimeError(f"Uvicorn did not become healthy in time: {last_err}")

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.server is not None:
            cls.server.should_exit = True
        if cls.thread is not None and cls.thread.is_alive():
            cls.thread.join(timeout=5)
        cls.server = None
        cls.thread = None

    def test_frontend_and_health(self) -> None:
        r_index = requests.get(f"{self.BASE_URL}/", timeout=5)
        self.assertEqual(r_index.status_code, 200)
        self.assertIn("부동산 경공매 전권리 공략 시그널", r_index.text)

        r_rights = requests.get(f"{self.BASE_URL}/api/meta/rights", timeout=5)
        self.assertEqual(r_rights.status_code, 200)
        self.assertEqual(len(r_rights.json()["rights"]), 12)

        r_js = requests.get(f"{self.BASE_URL}/static/app.js", timeout=5)
        self.assertEqual(r_js.status_code, 200)
        self.assertIn("/api/properties", r_js.text)

        r_health = requests.get(f"{self.BASE_URL}/api/health", timeout=5)
        self.assertEqual(r_health.status_code, 200)
        self.assertEqual(r_health.json()["status"], "ok")

    def test_stats_and_cross_filter_api(self) -> None:
        r_stats = requests.get(f"{self.BASE_URL}/api/stats", timeout=5)
        self.assertEqual(r_stats.status_code, 200)
        stats = r_stats.json()
        self.assertGreaterEqual(stats["total"], 8)
        for key in ("by_grade", "by_source", "by_region", "by_special_right"):
            self.assertIn(key, stats)

        r_props = requests.get(
            f"{self.BASE_URL}/api/properties",
            params={
                "grades": "A,B",
                "max_price": "300000000",
                "special_right": "유치권",
                "sort_by": "grade_price",
            },
            timeout=5,
        )
        self.assertEqual(r_props.status_code, 200)
        payload = r_props.json()
        self.assertIn("items", payload)
        self.assertIn("count", payload)
        self.assertIn("elapsed_ms", payload)
        self.assertLess(payload["elapsed_ms"], 100.0)
        self.assertGreaterEqual(payload["count"], 3)

        first = payload["items"][0]
        r_detail = requests.get(f"{self.BASE_URL}/api/properties/{first['id']}", timeout=5)
        self.assertEqual(r_detail.status_code, 200)
        detail = r_detail.json()
        self.assertEqual(detail["id"], first["id"])

        # Test PATCH checklist & restore
        orig_checklist = detail["checklist"]
        toggled = [
            {**c, "checked": (not c.get("checked", False)) if i == 0 else c.get("checked", False)}
            for i, c in enumerate(orig_checklist)
        ]
        r_patch = requests.patch(
            f"{self.BASE_URL}/api/properties/{first['id']}/checklist",
            json={"checklist": toggled},
            timeout=5,
        )
        self.assertEqual(r_patch.status_code, 200)
        self.assertEqual(r_patch.json()["checklist"], toggled)

        # Restore original checklist
        r_restore = requests.patch(
            f"{self.BASE_URL}/api/properties/{first['id']}/checklist",
            json={"checklist": orig_checklist},
            timeout=5,
        )
        self.assertEqual(r_restore.status_code, 200)

    def test_dropbox_scan_upload_and_cleanup(self) -> None:
        r_scan = requests.post(f"{self.BASE_URL}/api/dropbox/scan", timeout=10)
        self.assertEqual(r_scan.status_code, 200)
        scan_data = r_scan.json()
        self.assertGreaterEqual(scan_data["scanned"], 1)
        self.assertGreaterEqual(scan_data["imported"], 1)
        self.assertEqual(scan_data["errors"], [])

        # Upload a temporary txt file, verify, then delete property + temp file
        temp_filename = "_qa_temp_2025타경99991.txt"
        temp_content = (
            "사건번호: 2025타경99991\n"
            "소재지: 서울특별시 마포구 합정동 333-1 1층\n"
            "물건종류: 근린상가\n"
            "감정평가액: 3억원\n"
            "최저매각가격: 1억 8,000만원\n"
            "유찰횟수: 유찰 2회\n"
            "비고: 경매개시결정 기입등기 이후 점유 개시, 폐문부재 및 공실 상태로 유치권 신고됨.\n"
        ).encode("utf-8")

        uploaded_id = None
        uploaded_path = DROPBOX_DIR / temp_filename
        try:
            r_up = requests.post(
                f"{self.BASE_URL}/api/dropbox/upload",
                files={"file": (temp_filename, temp_content, "text/plain")},
                timeout=10,
            )
            self.assertEqual(r_up.status_code, 200)
            up_data = r_up.json()
            self.assertEqual(up_data["status"], "ok")
            self.assertEqual(up_data["item"]["case_number"], "2025타경99991")
            self.assertEqual(up_data["item"]["signal_grade"], "A")
            uploaded_id = up_data["item"]["id"]
        finally:
            if uploaded_id is not None:
                requests.delete(f"{self.BASE_URL}/api/properties/{uploaded_id}", timeout=5)
            if uploaded_path.exists():
                uploaded_path.unlink()

    def test_onbid_sync_and_settings_api(self) -> None:
        r_onbid = requests.post(f"{self.BASE_URL}/api/onbid/sync", timeout=10)
        self.assertEqual(r_onbid.status_code, 200)
        onbid_data = r_onbid.json()
        self.assertIn(onbid_data["mode"], ("demo", "live"))
        self.assertGreaterEqual(onbid_data["imported"], 2)

        r_get_set = requests.get(f"{self.BASE_URL}/api/settings", timeout=5)
        self.assertEqual(r_get_set.status_code, 200)
        orig_settings = r_get_set.json()
        for key in (
            "gemini_api_key_masked",
            "onbid_api_key_masked",
            "has_gemini_key",
            "has_onbid_key",
            "rate_limit_seconds",
            "open_law_mcp_url",
            "dropbox_dir",
        ):
            self.assertIn(key, orig_settings)

        orig_rate = orig_settings["rate_limit_seconds"]
        try:
            r_post_set = requests.post(
                f"{self.BASE_URL}/api/settings",
                json={"rate_limit_seconds": 18},
                timeout=5,
            )
            self.assertEqual(r_post_set.status_code, 200)
            self.assertEqual(r_post_set.json()["rate_limit_seconds"], 18.0)
        finally:
            requests.post(
                f"{self.BASE_URL}/api/settings",
                json={"rate_limit_seconds": orig_rate},
                timeout=5,
            )

    def test_nl_search_calendar_and_favorite(self) -> None:
        # Natural-language query: "1억 이하의 농지인데 농취증이 필요없음"
        r_nl = requests.get(
            f"{self.BASE_URL}/api/properties",
            params={"nl_query": "1억 이하의 농지인데 농취증이 필요없음"},
            timeout=5,
        )
        self.assertEqual(r_nl.status_code, 200)
        nl_data = r_nl.json()
        self.assertIn("parsed_query", nl_data)
        self.assertEqual(nl_data["parsed_query"]["max_price"], 100_000_000)
        self.assertFalse(nl_data["parsed_query"]["farmland_cert_required"])
        case_nos = {it["case_number"] for it in nl_data["items"]}
        self.assertIn("2026타경4102", case_nos)
        self.assertIn("온비드-2026-91204", case_nos)
        self.assertNotIn("2026타경5219", case_nos)

        # Calendar endpoint
        r_cal = requests.get(
            f"{self.BASE_URL}/api/calendar",
            params={"year": 2026, "month": 12},
            timeout=5,
        )
        self.assertEqual(r_cal.status_code, 200)
        cal = r_cal.json()
        self.assertEqual(cal["year"], 2026)
        self.assertEqual(cal["month"], 12)
        self.assertIn("2026-12-23", cal["days"])

        # Favorite toggle endpoint
        first_id = nl_data["items"][0]["id"]
        orig_fav = nl_data["items"][0]["is_favorite"]
        r_fav = requests.post(
            f"{self.BASE_URL}/api/properties/{first_id}/favorite", timeout=5
        )
        self.assertEqual(r_fav.status_code, 200)
        self.assertNotEqual(r_fav.json()["is_favorite"], orig_fav)
        # Toggle back to restore state
        requests.post(f"{self.BASE_URL}/api/properties/{first_id}/favorite", timeout=5)

        # PNU direct deep-link & Redevelopment zones endpoint
        self.assertEqual(len(nl_data["items"][0]["pnu"]), 19)
        self.assertIn(
            "luLandDet.jsp?pnu=",
            nl_data["items"][0]["portal_links"]["tojieum"],
        )
        r_redev = requests.get(f"{self.BASE_URL}/api/redev/zones", timeout=5)
        self.assertEqual(r_redev.status_code, 200)
        redev = r_redev.json()
        self.assertEqual(len(redev["zones"]), 12)
        self.assertGreaterEqual(redev["total_items"], 4)


if __name__ == "__main__":
    unittest.main()
