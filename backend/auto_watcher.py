"""Background folder auto-watcher (경매_투입함 + optional Downloads) and direct PDF URL importer."""

from __future__ import annotations

import logging
import re
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import requests

from backend.config import DOCS_DIR, DROPBOX_DIR, ensure_directories
from backend.database import add_property_document, add_property_photos, get_property
from backend.ingest_dropbox import (
    SUPPORTED_EXTENSIONS,
    detect_doc_type,
    extract_images_from_pdf,
    extract_text_from_file,
    ingest_single_file,
)

logger = logging.getLogger(__name__)

AUCTION_FILENAME_KEYWORDS: tuple[str, ...] = (
    "타경",
    "매각",
    "감정평가",
    "감정",
    "평가서",
    "현황조사",
    "명세서",
    "재산명세",
    "공고",
    "온비드",
    "경매",
    "공매",
    "등기",
    "등기사항",
    "건축물대장",
    "kapanet",
    "iros",
)

_MAX_RECENT_EVENTS = 20
_DEFAULT_POLL_INTERVAL = 2.0
_RECENT_DOWNLOADS_WINDOW_SECONDS = 600.0  # 10 minutes before startup


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sanitize_filename(name: str, default_ext: str = ".pdf") -> str:
    base = Path(name or f"url_import_{int(time.time())}{default_ext}").name
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", Path(base).stem).strip(" .")
    suffix = Path(base).suffix.lower() or default_ext
    if not stem:
        stem = f"url_import_{int(time.time())}"
    if default_ext and suffix != default_ext:
        suffix = default_ext
    return f"{stem}{suffix}"


def _sanitize_case_dir(case_number: str, fallback: str = "unknown_case") -> str:
    cleaned = re.sub(r"[^0-9A-Za-z가-힣_-]+", "_", (case_number or "").strip()).strip("._")
    return cleaned[:80] if cleaned else fallback


def is_auction_pdf_filename(filename: str) -> bool:
    """Return True if filename is a .pdf matching Korean court-auction/Onbid/iros keywords or case numbers."""
    path = Path(filename or "")
    if path.suffix.lower() != ".pdf":
        return False
    name = path.name
    lower_name = name.lower()
    if any(kw in lower_name or kw in name for kw in AUCTION_FILENAME_KEYWORDS):
        return True
    return bool(re.search(r"20\d{2}[-_]\d{4,6}|20\d{2}0130\d{4,}", name))


class AutoWatcher:
    """Lightweight thread-safe polling watcher for 경매_투입함/ and optional Downloads/."""

    def __init__(
        self,
        dropbox_dir: Path | None = None,
        downloads_dir: Path | None = None,
        db_path: Path | None = None,
        watch_downloads: bool = False,
        poll_interval: float = _DEFAULT_POLL_INTERVAL,
        recent_downloads_window_seconds: float = _RECENT_DOWNLOADS_WINDOW_SECONDS,
    ) -> None:
        self._dropbox_dir: Path = Path(dropbox_dir) if dropbox_dir is not None else DROPBOX_DIR
        self._downloads_dir: Path = (
            Path(downloads_dir) if downloads_dir is not None else (Path.home() / "Downloads")
        )
        self._db_path: Path | None = Path(db_path) if db_path is not None else None
        self._watch_downloads: bool = bool(watch_downloads)
        self._poll_interval: float = max(0.2, float(poll_interval))
        self._recent_downloads_window: float = max(0.0, float(recent_downloads_window_seconds))

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._running: bool = False
        self._started_at: float = time.time()
        self._downloads_snapshotted: bool = False

        # Maps resolved path string -> (mtime_ns, size)
        self._seen_dropbox: dict[str, tuple[int, int]] = {}
        self._seen_downloads: dict[str, tuple[int, int]] = {}
        self._recent_events: list[dict[str, Any]] = []
        self._total_auto_imported: int = 0
        self._last_scheduled_slot: str = ""

    def _snapshot_old_downloads(self, reference_time: float | None = None) -> None:
        """Record existing old PDFs in Downloads so startup/toggle does not bulk-import old files."""
        ref_ts = reference_time if reference_time is not None else time.time()
        cutoff_ts = ref_ts - self._recent_downloads_window
        dl_dir = self._downloads_dir
        if not dl_dir.exists() or not dl_dir.is_dir():
            with self._lock:
                self._downloads_snapshotted = True
            return

        snapshot: dict[str, tuple[int, int]] = {}
        try:
            for entry in dl_dir.iterdir():
                if not entry.is_file() or not is_auction_pdf_filename(entry.name):
                    continue
                try:
                    st = entry.stat()
                except OSError:
                    continue
                if st.st_mtime < cutoff_ts:
                    snapshot[str(entry.resolve())] = (st.st_mtime_ns, st.st_size)
        except OSError:
            logger.debug("Unable to scan Downloads directory for initial snapshot: %s", dl_dir)

        with self._lock:
            for key, sig in snapshot.items():
                self._seen_downloads.setdefault(key, sig)
            self._downloads_snapshotted = True

    def mark_seen_dropbox(self, file_path: Path) -> None:
        """Mark a file in DROPBOX_DIR as already processed to avoid redundant re-ingestion."""
        try:
            resolved = Path(file_path).resolve()
            st = resolved.stat()
        except OSError:
            return
        with self._lock:
            self._seen_dropbox[str(resolved)] = (st.st_mtime_ns, st.st_size)

    def start(self) -> None:
        """Start the background polling thread (idempotent)."""
        with self._lock:
            if self._running and self._thread is not None and self._thread.is_alive():
                return
            self._started_at = time.time()
            self._stop_event.clear()

        self._dropbox_dir.mkdir(parents=True, exist_ok=True)
        self._snapshot_old_downloads(reference_time=self._started_at)

        with self._lock:
            self._running = True
            self._thread = threading.Thread(
                target=self._run_loop,
                name="auction-auto-watcher",
                daemon=True,
            )
            self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Stop the background polling thread cleanly."""
        self._stop_event.set()
        with self._lock:
            thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        with self._lock:
            self._running = False
            self._thread = None

    def set_watch_downloads(self, enabled: bool) -> None:
        """Enable or disable watching the Downloads folder for auction/Onbid PDFs."""
        flag = bool(enabled)
        need_snapshot = False
        with self._lock:
            self._watch_downloads = flag
            if flag and not self._downloads_snapshotted:
                need_snapshot = True
        if need_snapshot:
            self._snapshot_old_downloads(reference_time=time.time())

    def get_status(self) -> dict[str, Any]:
        """Return current watcher status and recent auto-import events."""
        with self._lock:
            is_alive = bool(self._running and self._thread is not None and self._thread.is_alive())
            return {
                "running": is_alive,
                "watch_dropbox": True,
                "watch_downloads": self._watch_downloads,
                "dropbox_dir": str(self._dropbox_dir),
                "downloads_dir": str(self._downloads_dir),
                "recent_events": [dict(ev) for ev in self._recent_events],
                "total_auto_imported": self._total_auto_imported,
            }

    def _record_event(
        self,
        *,
        filename: str,
        case_number: str,
        source_folder: str,
        extracted_photos: int,
    ) -> None:
        event = {
            "filename": filename,
            "case_number": case_number,
            "source_folder": source_folder,
            "extracted_photos": int(extracted_photos),
            "timestamp": _now_iso(),
        }
        with self._lock:
            self._recent_events.insert(0, event)
            if len(self._recent_events) > _MAX_RECENT_EVENTS:
                del self._recent_events[_MAX_RECENT_EVENTS:]
            self._total_auto_imported += 1

    def _poll_dropbox(self) -> int:
        if not self._dropbox_dir.exists() or not self._dropbox_dir.is_dir():
            return 0

        imported = 0
        try:
            entries = sorted(
                (
                    p
                    for p in self._dropbox_dir.iterdir()
                    if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
                ),
                key=lambda p: p.name,
            )
        except OSError:
            return 0

        for file_path in entries:
            try:
                resolved = file_path.resolve()
                st = resolved.stat()
            except OSError:
                continue

            if st.st_size <= 0:
                continue

            key = str(resolved)
            sig = (st.st_mtime_ns, st.st_size)

            with self._lock:
                if self._seen_dropbox.get(key) == sig:
                    continue
                # Mark before ingesting to prevent tight retry loops on corrupted files
                self._seen_dropbox[key] = sig

            try:
                item = ingest_single_file(file_path=resolved, db_path=self._db_path)
                photos = item.get("photos") if isinstance(item, dict) else []
                case_no = str(item.get("case_number") or "") if isinstance(item, dict) else ""
                self._record_event(
                    filename=resolved.name,
                    case_number=case_no,
                    source_folder="경매_투입함",
                    extracted_photos=len(photos) if isinstance(photos, list) else 0,
                )
                imported += 1
            except Exception:
                logger.exception("AutoWatcher failed to ingest dropbox file: %s", resolved.name)

        return imported

    def _poll_downloads(self) -> int:
        with self._lock:
            enabled = self._watch_downloads
        if not enabled:
            return 0

        dl_dir = self._downloads_dir
        if not dl_dir.exists() or not dl_dir.is_dir():
            return 0

        imported = 0
        try:
            entries = sorted(
                (
                    p
                    for p in dl_dir.iterdir()
                    if p.is_file() and is_auction_pdf_filename(p.name)
                ),
                key=lambda p: p.name,
            )
        except OSError:
            return 0

        self._dropbox_dir.mkdir(parents=True, exist_ok=True)

        for src_path in entries:
            try:
                resolved_src = src_path.resolve()
                st = resolved_src.stat()
            except OSError:
                continue

            if st.st_size <= 0:
                continue

            src_key = str(resolved_src)
            src_sig = (st.st_mtime_ns, st.st_size)

            with self._lock:
                if self._seen_downloads.get(src_key) == src_sig:
                    continue
                self._seen_downloads[src_key] = src_sig

            dest_path = self._dropbox_dir / resolved_src.name
            try:
                # Copy into DROPBOX_DIR if not already present with identical size
                if not dest_path.exists() or dest_path.stat().st_size != st.st_size:
                    shutil.copy2(resolved_src, dest_path)

                dest_resolved = dest_path.resolve()
                dest_st = dest_resolved.stat()
                with self._lock:
                    self._seen_dropbox[str(dest_resolved)] = (dest_st.st_mtime_ns, dest_st.st_size)

                item = ingest_single_file(file_path=dest_resolved, db_path=self._db_path)
                photos = item.get("photos") if isinstance(item, dict) else []
                case_no = str(item.get("case_number") or "") if isinstance(item, dict) else ""
                self._record_event(
                    filename=dest_resolved.name,
                    case_number=case_no,
                    source_folder="Downloads",
                    extracted_photos=len(photos) if isinstance(photos, list) else 0,
                )
                imported += 1
            except Exception:
                logger.exception("AutoWatcher failed to import Downloads PDF: %s", resolved_src.name)

        return imported

    def _maybe_run_scheduled_sync(self) -> None:
        """When 자동수집 ON, run polite incremental bankruptcy/court sync at 09:00 and 18:00 local time."""
        with self._lock:
            enabled = self._watch_downloads
        if not enabled:
            return
        now_local = datetime.now()
        if now_local.hour not in (9, 18):
            return
        slot = f"{now_local.strftime('%Y-%m-%d')}-{now_local.hour:02d}"
        with self._lock:
            if self._last_scheduled_slot == slot:
                return
            self._last_scheduled_slot = slot

        def _bg() -> None:
            try:
                from backend.ingest_bankruptcy import sync_all_bankruptcy
                from backend.ingest_courtauction import sync_courtauction_playwright
                from backend.ingest_madangs import get_effective_madangs_key, sync_madangs_auctions
                from backend.database import get_setting

                # Local 0-won Court Auction safe auto-sync (enforces 6-hour cooldown internally)
                ca_regs = (get_setting("courtauction_regions", "서울", db_path=self._db_path) or "서울").strip()
                try:
                    ca_cap = int(get_setting("courtauction_max_items", "200", db_path=self._db_path) or "200")
                except ValueError:
                    ca_cap = 200
                sync_courtauction_playwright(
                    regions=ca_regs,
                    max_items=min(500, max(5, ca_cap)),
                    is_scheduled=True,
                    db_path=self._db_path,
                )

                sync_all_bankruptcy(max_notices=15, use_gemini=True, db_path=self._db_path)
                if get_effective_madangs_key(db_path=self._db_path):
                    raw_regs = (get_setting("madangs_regions", "", db_path=self._db_path) or "").strip()
                    reg_list = [r.strip() for r in raw_regs.split(",") if r.strip()] if raw_regs else []
                    try:
                        cap = int(get_setting("madangs_max_items", "50", db_path=self._db_path) or "50")
                    except ValueError:
                        cap = 50
                    sync_madangs_auctions(regions=reg_list, max_items=cap, db_path=self._db_path)
            except Exception:
                logger.exception("Scheduled incremental sync error")

        threading.Thread(target=_bg, name="daily-incremental-sync", daemon=True).start()

    def scan_once(self) -> int:
        """Run one synchronous poll cycle over dropbox and (if enabled) Downloads."""
        count = self._poll_dropbox()
        count += self._poll_downloads()
        self._maybe_run_scheduled_sync()
        return count

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.scan_once()
            except Exception:
                logger.exception("AutoWatcher poll cycle encountered an unexpected error")
            self._stop_event.wait(self._poll_interval)


# Module-level singleton used by FastAPI lifespan & endpoints
auto_watcher = AutoWatcher()


def _extract_filename_from_response(url: str, headers: Any) -> str:
    content_disp = str(headers.get("content-disposition") or "")
    if content_disp:
        m_utf8 = re.search(r"filename\*\s*=\s*(?:UTF-8''|utf-8'')([^;\r\n]+)", content_disp)
        if m_utf8:
            return _sanitize_filename(unquote(m_utf8.group(1).strip().strip('"')))
        m_plain = re.search(r'filename\s*=\s*"?([^";\r\n]+)"?', content_disp)
        if m_plain:
            return _sanitize_filename(unquote(m_plain.group(1).strip()))

    parsed = urlparse(url)
    url_name = Path(unquote(parsed.path or "")).name
    if url_name:
        return _sanitize_filename(url_name)
    return _sanitize_filename(f"url_import_{int(time.time())}.pdf")


def fetch_pdf_from_url(
    url: str,
    doc_type: str = "",
    prop_id: int | None = None,
    dropbox_dir: Path | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Download a PDF directly from an http(s) URL, save into 경매_투입함/, and attach or ingest it."""
    clean_url = (url or "").strip()
    parsed = urlparse(clean_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("유효한 http:// 또는 https:// PDF URL을 입력해 주세요.")

    origin = f"{parsed.scheme}://{parsed.netloc}/"
    req_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": "application/pdf,application/octet-stream,*/*;q=0.8",
        "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8",
        "Referer": origin,
    }

    sess = requests.Session()
    try:
        response = sess.get(clean_url, timeout=20, headers=req_headers, allow_redirects=True)
        # If target site requires an active session cookie (returns HTML/403 on cold request),
        # warm up the origin once to receive standard public session cookies and retry.
        first_head = (response.content or b"")[:512].lstrip().lower()
        if response.status_code in (401, 403) or first_head.startswith((b"<!doctype html", b"<html")):
            try:
                sess.get(origin, timeout=10, headers=req_headers)
                response = sess.get(clean_url, timeout=20, headers=req_headers, allow_redirects=True)
            except requests.RequestException:
                pass
        response.raise_for_status()
    except requests.RequestException as exc:
        raise ValueError(f"URL에서 PDF를 다운로드하지 못했습니다: {exc}") from exc

    content = response.content or b""
    if not content:
        raise ValueError("다운로드된 파일이 비어 있습니다.")

    content_type = str(response.headers.get("content-type") or "").lower()
    head = content[:1024].lstrip()
    is_pdf_magic = head.startswith(b"%PDF-")
    is_html = head.lower().startswith((b"<!doctype html", b"<html", b"<?xml"))
    is_pdf_header = ("pdf" in content_type) and not is_html
    is_pdf_url = unquote(parsed.path or "").lower().endswith(".pdf") and not is_html

    if not (is_pdf_magic or is_pdf_header or (is_pdf_url and b"%PDF" in content[:4096])):
        raise ValueError("PDF 파일이 아닙니다. 직접 다운로드 가능한 PDF URL을 입력해 주세요.")

    ensure_directories()
    target_dropbox = Path(dropbox_dir) if dropbox_dir is not None else DROPBOX_DIR
    target_dropbox.mkdir(parents=True, exist_ok=True)

    safe_filename = _extract_filename_from_response(clean_url, response.headers)
    dropbox_dest = target_dropbox / safe_filename
    dropbox_dest.write_bytes(content)

    # Prevent background watcher from immediately double-ingesting the fetched file
    auto_watcher.mark_seen_dropbox(dropbox_dest)

    if prop_id is not None:
        existing = get_property(prop_id, db_path=db_path)
        if not existing:
            raise LookupError(f"물건(ID={prop_id})을 찾을 수 없습니다.")

        case_number = str(existing.get("case_number") or f"prop_{prop_id}")
        safe_case = _sanitize_case_dir(case_number, fallback=f"prop_{prop_id}")
        doc_dir = DOCS_DIR / safe_case
        doc_dir.mkdir(parents=True, exist_ok=True)
        dest_doc_path = doc_dir / safe_filename
        dest_doc_path.write_bytes(content)

        resolved_doc_type = (doc_type or "").strip()
        if not resolved_doc_type:
            extracted_text = ""
            try:
                extracted_text = extract_text_from_file(dest_doc_path)
            except Exception:
                extracted_text = ""
            resolved_doc_type = detect_doc_type(safe_filename, extracted_text)

        photo_urls = extract_images_from_pdf(dest_doc_path, case_number)
        if photo_urls:
            add_property_photos(prop_id, photo_urls, db_path=db_path)

        doc_entry = {
            "doc_type": resolved_doc_type,
            "filename": safe_filename,
            "url": f"/media/docs/{safe_case}/{safe_filename}",
            "uploaded_at": _now_iso(),
        }
        updated = add_property_document(prop_id, doc_entry, db_path=db_path) or existing
        return {
            "status": "ok",
            "mode": "attached",
            "filename": safe_filename,
            "property": updated,
            "document": doc_entry,
            "extracted_photos": len(photo_urls),
        }

    item = ingest_single_file(file_path=dropbox_dest, db_path=db_path)
    photos = item.get("photos") if isinstance(item, dict) else []
    return {
        "status": "ok",
        "mode": "ingested",
        "filename": safe_filename,
        "item": item,
        "property": item,
        "extracted_photos": len(photos) if isinstance(photos, list) else 0,
    }
