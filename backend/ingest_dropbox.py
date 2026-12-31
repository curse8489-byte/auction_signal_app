from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from urllib.parse import quote

from backend.config import (
    DEFAULT_RATE_LIMIT_SECONDS,
    DOCS_DIR,
    DROPBOX_DIR,
    PHOTOS_DIR,
    ensure_directories,
)
from backend.database import (
    _connect,
    add_property_document,
    add_property_photos,
    get_property,
    get_setting,
    save_registry_analysis,
    upsert_property,
)
from backend.gov_apis import auto_enrich_land_road
from backend.registry_analyzer import analyze_registry_text
from backend.signal_engine import analyze_property_text

logger = logging.getLogger(__name__)

SUPPORTED_EXTENSIONS = {".pdf", ".txt"}

REGION_PATTERNS: list[tuple[str, str]] = [
    ("광주", r"전남광주통합특별시\s+(?:동구|서구|남구|북구|광산구)"),
    ("전남", r"전남광주통합특별시"),
    ("서울", r"서울(?:특별시|시)?"),
    ("경기", r"경기(?:도)?"),
    ("인천", r"인천(?:광역시|시)?"),
    ("부산", r"부산(?:광역시|시)?"),
    ("대구", r"대구(?:광역시|시)?"),
    ("대전", r"대전(?:광역시|시)?"),
    ("광주", r"광주(?:광역시|시)?"),
    ("울산", r"울산(?:광역시|시)?"),
    ("세종", r"세종(?:특별자치시|시)?"),
    ("강원", r"강원(?:특별자치도|도)?"),
    ("충북", r"충(?:청북|북)도?"),
    ("충남", r"충(?:청남|남)도?"),
    ("전북", r"전(?:라북|북)(?:특별자치도|도)?"),
    ("전남", r"전(?:라남|남)도?"),
    ("경북", r"경(?:상북|북)도?"),
    ("경남", r"경(?:상남|남)도?"),
    ("제주", r"제주(?:특별자치도|도)?"),
]

PROPERTY_TYPE_KEYWORDS: list[tuple[str, list[str]]] = [
    ("아파트", ["아파트", "주상복합"]),
    ("오피스텔", ["오피스텔"]),
    ("근린상가", ["근린생활시설", "근린상가", "상가", "점포", "근린시설", "판매시설"]),
    ("지식산업센터", ["지식산업센터", "아파트형공장"]),
    ("다세대/빌라", ["다세대", "연립주택", "빌라", "도시형생활주택"]),
    ("단독/다가구", ["단독주택", "다가구주택", "다가구", "전원주택"]),
    ("공장/창고", ["공장", "창고", "물류"]),
    ("농지", ["농지", "과수원"]),
    ("토지", ["대지", "임야", "토지", "잡종지"]),
]

_FARMLAND_STRICT_RE = re.compile(
    r"농지|과수원|농취증|농지취득자격증명"
    r"|지목\s*[:：]?\s*(?:전|답)(?=$|[\s,·/()\[\]])"
    r"|\(\s*(?:전|답)\s*\)"
    r"|(?:^|[\s,·/])(?:전|답)(?=$|[\s,·/])"
)


_EASYOCR_LOCK = threading.Lock()
_EASYOCR_READER: Any = None


def _open_pymupdf():
    try:
        import pymupdf as fitz  # type: ignore[import-not-found]
        return fitz
    except ImportError:
        import fitz  # type: ignore[import-not-found]
        return fitz


def _get_easyocr_reader() -> Any:
    """Lazy-load Korean+English EasyOCR reader (CPU, local 0-won)."""
    global _EASYOCR_READER
    if _EASYOCR_READER is not None:
        return _EASYOCR_READER
    with _EASYOCR_LOCK:
        if _EASYOCR_READER is None:
            import easyocr  # type: ignore[import-not-found]

            _EASYOCR_READER = easyocr.Reader(["ko", "en"], gpu=False, verbose=False)
    return _EASYOCR_READER


def _ocr_pdf_document(doc: Any, max_pages: int = 8) -> tuple[str, int, str]:
    """Run local EasyOCR on image/scanned PDF pages (capped to max_pages for responsiveness)."""
    try:
        import io
        import numpy as np
        from PIL import Image

        fitz = _open_pymupdf()
        reader = _get_easyocr_reader()
    except Exception as exc:
        return "", 0, f"OCR 초기화 실패: {exc}"

    pages_text: list[str] = []
    ocr_count = 0
    limit = min(len(doc), max(1, int(max_pages)))
    mat = fitz.Matrix(2.0, 2.0)

    for idx in range(limit):
        try:
            page = doc[idx]
            pix = page.get_pixmap(matrix=mat, alpha=False)
            img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
            lines = reader.readtext(np.array(img), detail=0, paragraph=True)
            joined = "\n".join(str(line).strip() for line in lines if str(line).strip()).strip()
            if joined:
                pages_text.append(joined)
            ocr_count += 1
        except Exception as exc:
            logger.warning("OCR failed on page %s: %s", idx + 1, exc)

    return "\n\n".join(pages_text).strip(), ocr_count, ""


def extract_text_with_meta(
    file_path: Path,
    enable_ocr_fallback: bool = True,
    max_ocr_pages: int = 8,
) -> dict[str, Any]:
    """Extract text from .pdf (with automatic EasyOCR fallback for scanned PDFs) or .txt."""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"파일을 찾을 수 없습니다: {path}")

    ext = path.suffix.lower()
    if ext == ".pdf":
        try:
            fitz = _open_pymupdf()
        except ImportError as exc:
            raise RuntimeError(
                "PDF 분석을 위해 PyMuPDF 패키지가 필요합니다. `pip install PyMuPDF` 후 다시 시도하세요."
            ) from exc

        pages: list[str] = []
        page_count = 0
        is_scanned = False
        used_ocr = False
        ocr_pages = 0
        ocr_error = ""

        with fitz.open(str(path)) as doc:
            page_count = len(doc)
            for page in doc:
                page_text = page.get_text("text") or ""
                if page_text.strip():
                    pages.append(page_text.strip())

            embedded_text = "\n\n".join(pages).strip()
            embedded_len = len(re.sub(r"\s+", "", embedded_text))
            avg_per_page = embedded_len / max(1, page_count)

            # Detect scanned/image-only PDF when embedded text is missing or near-empty
            if page_count > 0 and (embedded_len < 40 or (page_count >= 2 and avg_per_page < 15)):
                is_scanned = True
                if enable_ocr_fallback:
                    ocr_text, ocr_pages, ocr_error = _ocr_pdf_document(doc, max_pages=max_ocr_pages)
                    if ocr_text and len(ocr_text) > len(embedded_text):
                        embedded_text = ocr_text
                        used_ocr = True

        return {
            "text": embedded_text,
            "char_count": len(embedded_text),
            "page_count": page_count,
            "is_scanned": is_scanned,
            "used_ocr": used_ocr,
            "ocr_pages": ocr_pages,
            "ocr_error": ocr_error,
        }

    if ext == ".txt":
        raw_bytes = path.read_bytes()
        decoded = ""
        for encoding in ("utf-8-sig", "utf-8", "cp949", "euc-kr"):
            try:
                decoded = raw_bytes.decode(encoding).strip()
                break
            except UnicodeDecodeError:
                continue
        if not decoded and raw_bytes:
            decoded = raw_bytes.decode("utf-8", errors="replace").strip()
        return {
            "text": decoded,
            "char_count": len(decoded),
            "page_count": 1,
            "is_scanned": False,
            "used_ocr": False,
            "ocr_pages": 0,
            "ocr_error": "",
        }

    raise ValueError(f"지원하지 않는 파일 형식입니다: {ext} (.pdf, .txt만 지원)")


def extract_text_from_file(file_path: Path) -> str:
    """Extract plain text from a .pdf (via PyMuPDF + OCR fallback) or .txt file."""
    return str(extract_text_with_meta(file_path, enable_ocr_fallback=True).get("text") or "")


def _sanitize_case_dir(case_number: str) -> str:
    """Sanitize a case number into a safe directory name for photo/document storage."""
    cleaned = re.sub(r"[^0-9A-Za-z가-힣_-]+", "_", (case_number or "").strip()).strip("._")
    return cleaned[:80] if cleaned else "unknown_case"


def detect_doc_type(filename: str, text: str = "") -> str:
    """Detect Korean auction document category from filename and optional extracted text."""
    fname = (filename or "").strip()
    snippet = (text or "")[:2500]

    # 1. Filename-first detection (highest precision)
    filename_rules: list[tuple[str, tuple[str, ...]]] = [
        ("매각물건명세서", ("매각물건명세서", "물건명세서", "매각명세서")),
        ("감정평가서", ("감정평가서", "감정평가표", "감정평가")),
        ("현황조사서", ("현황조사서", "현황조사")),
        ("공고문&첨부파일", ("입찰공고", "매각공고", "공매공고", "체비지", "공고문", "공고")),
        ("등기부등본", ("등기사항전부증명서", "등기부등본", "등기부", "등기사항")),
        ("건축물대장", ("건축물대장", "집합건축물대장", "일반건축물대장")),
    ]
    for doc_type, keywords in filename_rules:
        if any(kw in fname for kw in keywords):
            return doc_type

    # 2. Content header detection
    text_rules: list[tuple[str, tuple[str, ...]]] = [
        ("매각물건명세서", ("매각물건명세서", "물건명세서")),
        ("감정평가서", ("감정평가서", "감정평가표", "감정평가액 산출")),
        ("현황조사서", ("부동산현황조사서", "현황조사서", "집행관 현황조사")),
        ("공고문&첨부파일", ("입찰공고", "매각공고", "공매공고", "체비지", "공고문")),
        ("등기부등본", ("등기사항전부증명서", "등기부등본", "갑구", "을구")),
        ("건축물대장", ("건축물대장", "집합건축물대장", "일반건축물대장")),
    ]
    for doc_type, keywords in text_rules:
        if any(kw in snippet for kw in keywords):
            return doc_type

    # 3. Default: auction court document falls back to 매각물건명세서, otherwise 기타문서
    if re.search(r"타경|최저매각가격|배당요구종기|매각기일", snippet):
        return "매각물건명세서"
    return "기타문서"


def extract_images_from_pdf(
    file_path: Path,
    case_number: str,
    photos_dir: Path | None = None,
) -> list[str]:
    """Extract embedded real photos (>=120x120) from a PDF, deduplicated by MD5, capped at 20."""
    path = Path(file_path)
    if not path.exists() or path.suffix.lower() != ".pdf":
        return []

    try:
        import pymupdf as fitz  # type: ignore[import-not-found]
    except ImportError:
        try:
            import fitz  # PyMuPDF
        except ImportError:
            logger.warning("PyMuPDF is not installed; skipping PDF image extraction for %s", path.name)
            return []

    safe_dir = _sanitize_case_dir(case_number)
    base_dir = Path(photos_dir) if photos_dir is not None else PHOTOS_DIR
    target_dir = base_dir / safe_dir

    saved_urls: list[str] = []
    seen_hashes: set[str] = set()
    seen_xrefs: set[int] = set()
    max_photos = 20

    try:
        with fitz.open(str(path)) as doc:
            for page in doc:
                if len(saved_urls) >= max_photos:
                    break
                for img_info in page.get_images(full=True):
                    if len(saved_urls) >= max_photos:
                        break
                    xref = img_info[0]
                    if xref in seen_xrefs:
                        continue
                    seen_xrefs.add(xref)

                    try:
                        extracted = doc.extract_image(xref)
                    except Exception:
                        continue
                    if not extracted:
                        continue

                    img_bytes = extracted.get("image")
                    width = int(extracted.get("width", 0) or 0)
                    height = int(extracted.get("height", 0) or 0)
                    if not img_bytes or width < 120 or height < 120:
                        continue

                    digest = hashlib.md5(img_bytes).hexdigest()
                    if digest in seen_hashes:
                        continue
                    seen_hashes.add(digest)

                    raw_ext = str(extracted.get("ext") or "png").lower().lstrip(".")
                    ext = "jpg" if raw_ext == "jpeg" else (raw_ext or "png")
                    if not re.fullmatch(r"[a-z0-9]{2,5}", ext):
                        ext = "png"

                    target_dir.mkdir(parents=True, exist_ok=True)
                    idx = len(saved_urls) + 1
                    filename = f"photo_{idx:02d}.{ext}"
                    (target_dir / filename).write_bytes(img_bytes)
                    saved_urls.append(f"/media/photos/{safe_dir}/{filename}")
    except Exception:
        logger.exception("Failed to extract images from PDF %s", path.name)

    return saved_urls


def parse_korean_money(text: str) -> int | None:
    """Parse Korean currency expressions like '2억 4,500만원', '2억4500만', '245,000,000원' into KRW int."""
    if not text:
        return None

    cleaned = text.replace(",", "").strip()

    # Pattern 1: e.g. 2억 4500만원, 2억4500만, 2억원, 2억 4천만원
    m_eok = re.search(
        r"(\d+(?:\.\d+)?)\s*억(?:\s*(\d+(?:\.\d+)?)\s*천)?(?:\s*(\d+(?:\.\d+)?)\s*만)?\s*원?",
        cleaned,
    )
    if m_eok:
        eok_val = float(m_eok.group(1)) * 100_000_000
        cheon_val = float(m_eok.group(2)) * 10_000_000 if m_eok.group(2) else 0.0
        man_val = float(m_eok.group(3)) * 10_000 if m_eok.group(3) else 0.0
        total = int(round(eok_val + cheon_val + man_val))
        if total > 0:
            return total

    # Pattern 2: e.g. 4500만원, 4500만
    m_man = re.search(r"(\d+(?:\.\d+)?)\s*만\s*원?", cleaned)
    if m_man:
        total = int(round(float(m_man.group(1)) * 10_000))
        if total > 0:
            return total

    # Pattern 3: e.g. 245000000원 or 245000000 (at least 6 digits to avoid years/dates)
    m_won = re.search(r"(?:금\s*)?(\d{6,13})\s*원?", cleaned)
    if m_won:
        total = int(m_won.group(1))
        if total >= 1_000_000:
            return total

    return None


def _extract_labeled_price(text: str, labels: list[str]) -> int | None:
    label_group = "|".join(labels)
    pattern = re.compile(
        rf"(?:{label_group})\s*[:：]?\s*(?:금\s*)?([^\n\r()]{{2,32}})",
        re.IGNORECASE,
    )
    for match in pattern.finditer(text):
        snippet = match.group(1)
        val = parse_korean_money(snippet)
        if val and val >= 1_000_000:
            return val
    return None


def _extract_region(text: str, filename: str) -> str:
    combined = f"{text[:1500]}\n{filename}"
    for region_name, pat in REGION_PATTERNS:
        if re.search(pat, combined):
            return region_name
    return "기타"


def _extract_address(text: str, region: str) -> str:
    # 1. Look for explicit address label
    m_label = re.search(
        r"(?:물건\s*소재지|소재지|부동산의\s*표시|주소)\s*[:：]?\s*([^\n\r]{6,100})",
        text,
    )
    if m_label:
        addr = m_label.group(1).strip()
        addr = re.sub(r"\s+", " ", addr)
        if len(addr) >= 6:
            return addr

    # 2. Look for line starting with Korean province/city name
    for _, pat in REGION_PATTERNS:
        m_addr = re.search(
            rf"({pat}\s+[가-힣0-9]+(?:시|군|구)\s+[^\n\r,]{{4,70}})",
            text,
        )
        if m_addr:
            return re.sub(r"\s+", " ", m_addr.group(1)).strip()

    return f"{region} 소재 경매물건" if region != "기타" else "소재지 확인 필요"


def _extract_property_type(text: str, filename: str) -> str:
    # Guard: catch non-real-estate bankruptcy/movable asset notices (노트북, 차량, 채권, 기계기구 등)
    fname_head = f"{filename}\n{text[:400]}"
    if re.search(r"노트북|컴퓨터|서버장비|매출채권|임대차보증금반환채권|특허권|상표권|비상장주식|출자증권|차량매각|기계기구", fname_head) and not re.search(
        r"토지|임야|아파트|다세대|빌라|오피스텔|근린생활시설|상가|단독주택|건물\s*소재지",
        fname_head,
    ):
        return "비부동산(채권·동산)"

    # Prefer explicit label first
    m_label = re.search(r"(?:물건\s*종류|물건\s*용도|용도|종별|지목)\s*[:：]?\s*([^\n\r]{1,25})", text)
    if m_label:
        val = m_label.group(1).strip()
        if _FARMLAND_STRICT_RE.search(val):
            return "농지"
        for ptype, kws in PROPERTY_TYPE_KEYWORDS:
            if any(kw in val for kw in kws):
                return ptype

    combined = f"{filename}\n{text[:2000]}"
    # Check building types first; then farmland (전/답/과수원/농지); then general land
    for ptype, kws in PROPERTY_TYPE_KEYWORDS:
        if ptype == "농지":
            if _FARMLAND_STRICT_RE.search(combined):
                return "농지"
            continue
        if any(kw in combined for kw in kws):
            return ptype
    return "부동산"


def _extract_court_name(text: str, filename: str, source: str) -> str:
    combined = f"{text[:2000]}\n{filename}"
    m_court = re.search(
        r"([가-힣]{2,6})(?:지방법원|지법)(?:\s*([가-힣]{2,4}지원))?",
        combined,
    )
    if m_court:
        base = f"{m_court.group(1)}지법"
        branch = (m_court.group(2) or "").strip()
        return f"{base} {branch}" if branch else base

    m_branch = re.search(r"([가-힣]{2,4}지원)\b", combined)
    if m_branch:
        return m_branch.group(1)

    if source == "온비드공매" or "캠코" in combined or "한국자산관리공사" in combined:
        return "캠코(온비드)"
    return ""


def _extract_sale_date(text: str) -> str:
    # Prefer explicit auction/sale date labels
    m_date = re.search(
        r"(?:매각\s*기일|입찰\s*기일|매각\s*일자|입찰\s*일자|입찰\s*마감일?|경매\s*기일)\s*[:：]?\s*"
        r"(20\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})\s*일?",
        text,
    )
    if m_date:
        year, month, day = int(m_date.group(1)), int(m_date.group(2)), int(m_date.group(3))
        if 1 <= month <= 12 and 1 <= day <= 31:
            return f"{year:04d}-{month:02d}-{day:02d}"
    return ""


def _extract_area_m2(text: str, label_pattern: str) -> float:
    m_area = re.search(
        rf"(?:{label_pattern})\s*[:：]?\s*(?:약\s*)?([0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:㎡|m2|m²|제곱미터)",
        text,
        re.IGNORECASE,
    )
    if not m_area:
        return 0.0
    try:
        return round(float(m_area.group(1).replace(",", "")), 2)
    except ValueError:
        return 0.0


def _extract_farmland_cert_required(text: str, filename: str) -> int:
    """Return 0 if 농취증 불요/미필요/면제, 1 if 필요/제출, else -1."""
    combined = f"{text}\n{filename}"
    if not re.search(r"농취증|농지취득자격증명", combined):
        return -1

    # Check explicit negation first (e.g. '농취증 제출 불요', '농취증 필요 없음', '농취증 면제')
    neg_pattern = (
        r"(?:농취증|농지취득자격증명(?:원)?)\s*(?:제출\s*)?(?:이\s*|은\s*|을\s*)?"
        r"(?:불요|불필요|미필요|면제|필요\s*없|없음|해당\s*없|제외|미대상|요하지\s*않)"
        r"|(?:불요|불필요|미필요|면제)\s*[:：]?\s*(?:농취증|농지취득자격증명)"
    )
    if re.search(neg_pattern, combined):
        return 0

    pos_pattern = (
        r"(?:농취증|농지취득자격증명(?:원)?)\s*(?:을\s*|이\s*|은\s*)?(?:제출\s*)?"
        r"(?:필요|필수|제출|요함|요구|미제출|반려|보증금\s*몰수)"
    )
    if re.search(pos_pattern, combined):
        return 1

    return -1


def _extract_has_road_access(text: str, filename: str) -> int:
    """Return 0 if 맹지 detected (not negated), else 1."""
    combined = f"{text}\n{filename}"
    if re.search(r"맹지\s*(?:가\s*|는\s*)?(?:아님|아니며|아니고|해당\s*없|해소|탈출|제외)|비\s*맹지", combined):
        return 1
    if re.search(r"맹지|도로\s*미접면|접도\s*없음|진입로\s*없음", combined):
        return 0
    return 1


def _extract_is_share(text: str, filename: str) -> int:
    """Return 1 if 지분 매각 detected (not negated), else 0."""
    combined = f"{text}\n{filename}"
    # Strip 대지지분 / 대지권지분 so apartment land-share wording does not false-positive
    sanitized = re.sub(r"대지(?:권)?\s*지분", "", combined)
    if re.search(r"지분\s*(?:매각\s*)?(?:아님|아니며|아니고|제외|없음|전부\s*매각)|지분\s*아닌\s*전체", sanitized):
        return 0
    if re.search(
        r"(?:공유\s*)?지분\s*(?:매각|경매|입찰|일부|물건|소유권)"
        r"|지분\s*\d+\s*/\s*\d+"
        r"|\d+\s*분의\s*\d+\s*지분"
        r"|일부\s*지분|지분\s*일부",
        sanitized,
    ):
        return 1
    return 0


def parse_auction_metadata(text: str, filename: str) -> dict[str, Any]:
    """Regex-extract structured auction metadata from raw Korean court document text."""
    combined = f"{text}\n{filename}"

    # Case number (e.g. 2025타경10482)
    m_case = re.search(r"(20\d{2})\s*타경\s*(\d{3,7})", combined)
    if m_case:
        case_number = f"{m_case.group(1)}타경{m_case.group(2)}"
    else:
        m_onbid = re.search(r"(온비드[-_]?\d{4}[-_]?\d{3,7})", combined)
        if m_onbid:
            case_number = m_onbid.group(1)
        else:
            stem = re.sub(r"[^0-9A-Za-z가-힣_-]+", "_", Path(filename).stem).strip("_")
            case_number = f"투입함-{stem[:24]}" if stem else "투입함-미상"

    appraisal_price = _extract_labeled_price(
        text, ["감정평가액", "감정가격", "감정가", "평가액"]
    )
    min_price = _extract_labeled_price(
        text, ["최저매각가격", "매각최저가", "최저입찰가", "최저가"]
    )

    # Fallback if only one price or unlabeled Korean money exists
    if appraisal_price is None and min_price is not None:
        appraisal_price = int(round(min_price * 1.25))
    elif min_price is None and appraisal_price is not None:
        min_price = appraisal_price
    elif appraisal_price is None and min_price is None:
        # Try scanning filename or text for any money amount
        fallback_val = parse_korean_money(filename) or parse_korean_money(text[:1000])
        if fallback_val:
            min_price = fallback_val
            appraisal_price = int(round(fallback_val * 1.3))
        else:
            appraisal_price = 0
            min_price = 0

    # Fail count (유찰 횟수)
    fail_count: int | None = None
    m_fail = re.search(r"유찰\s*(\d{1,2})\s*회|(\d{1,2})\s*회\s*유찰|유찰횟수\s*[:：]?\s*(\d{1,2})", text)
    if m_fail:
        for grp in m_fail.groups():
            if grp is not None:
                fail_count = int(grp)
                break
    if fail_count is None:
        if appraisal_price > 0 and min_price > 0:
            ratio = min_price / appraisal_price
            if ratio <= 0.42:
                fail_count = 4
            elif ratio <= 0.52:
                fail_count = 3
            elif ratio <= 0.66:
                fail_count = 2
            elif ratio <= 0.85:
                fail_count = 1
            else:
                fail_count = 0
        else:
            fail_count = 0

    region = _extract_region(text, filename)
    address = _extract_address(text, region)
    property_type = _extract_property_type(text, filename)

    # Build concise, readable title
    short_loc = address.split()
    if len(short_loc) >= 3:
        loc_part = " ".join(short_loc[:3])
    elif region != "기타":
        loc_part = region
    else:
        loc_part = Path(filename).stem[:20]

    title = f"{loc_part} {property_type} ({case_number})"
    source = "온비드공매" if "온비드" in combined or "공매" in filename else "대법원경매"
    court_name = _extract_court_name(text, filename, source)
    sale_date = _extract_sale_date(text)
    land_area_m2 = _extract_area_m2(text, r"토지\s*면적|토지|대지\s*면적|대지권\s*면적|대지권|대지|농지\s*면적|임야\s*면적")
    building_area_m2 = _extract_area_m2(text, r"건물\s*면적|건물|전용\s*면적|연면적|건축\s*면적")
    farmland_cert_required = _extract_farmland_cert_required(text, filename)
    has_road_access = _extract_has_road_access(text, filename)
    is_share = _extract_is_share(text, filename)

    return {
        "case_number": case_number,
        "source": source,
        "title": title,
        "region": region,
        "address": address,
        "property_type": property_type,
        "appraisal_price": int(appraisal_price),
        "min_price": int(min_price),
        "fail_count": int(fail_count),
        "court_name": court_name,
        "sale_date": sale_date,
        "land_area_m2": land_area_m2,
        "building_area_m2": building_area_m2,
        "farmland_cert_required": farmland_cert_required,
        "has_road_access": has_road_access,
        "is_share": is_share,
    }


def _resolve_rate_limit(db_path: Path | None = None) -> float:
    raw = get_setting("rate_limit_seconds", str(DEFAULT_RATE_LIMIT_SECONDS), db_path=db_path)
    try:
        val = float(raw)
        return max(1.0, val)
    except (TypeError, ValueError):
        return float(DEFAULT_RATE_LIMIT_SECONDS)


def _find_matching_existing_property_ids(
    filename: str,
    raw_text: str,
    parsed_case_number: str,
    parsed_address: str,
    db_path: Path | None = None,
) -> list[int]:
    """Match an uploaded/dropped PDF against existing DB properties so it auto-attaches instead of duplicating."""
    blob = f"{filename}\n{(raw_text or '')[:3000]}"
    matched_ids: list[int] = []
    with _connect(db_path) as conn:
        # 1. Onbid management number (e.g., 2025-18314-001)
        m_onbid = re.search(r"(20\d{2}-\d{4,6}-\d{3})", blob)
        if m_onbid:
            rows = conn.execute(
                "SELECT id FROM properties WHERE case_number = ? OR case_number LIKE ?",
                (f"온비드-{m_onbid.group(1)}", f"%{m_onbid.group(1)}%"),
            ).fetchall()
            matched_ids = [int(r[0]) for r in rows]
            if matched_ids:
                return matched_ids

        # 2. Court Auction case number (e.g., 2025타경104599 or 2025타경104599(2))
        m_court = re.search(r"(20\d{2}타경\d{2,7})(?:\s*[\(\[]\s*(\d+)\s*[\)\]])?", blob)
        if not m_court and parsed_case_number:
            m_court = re.search(r"(20\d{2}타경\d{2,7})(?:\s*[\(\[]\s*(\d+)\s*[\)\]])?", parsed_case_number)
        if m_court:
            core_no = m_court.group(1)
            item_no = m_court.group(2)
            rows = conn.execute(
                "SELECT id, case_number FROM properties WHERE case_number LIKE ? ORDER BY id ASC",
                (f"%{core_no}%",),
            ).fetchall()
            if rows:
                if item_no:
                    exact = [int(r[0]) for r in rows if f"({item_no})" in str(r[1])]
                    if exact:
                        return exact
                return [int(r[0]) for r in rows[:10]]

        # 3. Fallback: exact parcel address match (e.g., '삼랑리 565-1' or '적선동 80')
        addr_src = parsed_address or blob[:600]
        m_parcel = re.search(r"([가-힣]{2,8}(?:동|리|가))\s+(\d{1,5}(?:-\d{1,5})?)", addr_src)
        if m_parcel:
            dong, jibun = m_parcel.group(1), m_parcel.group(2)
            rows = conn.execute(
                "SELECT id FROM properties WHERE address LIKE ? AND address LIKE ? LIMIT 5",
                (f"%{dong}%", f"%{jibun}%"),
            ).fetchall()
            if rows:
                return [int(r[0]) for r in rows]
    return []


def ingest_single_file(
    file_path: Path,
    db_path: Path | None = None,
    use_gemini: bool = False,
    gemini_api_key: str = "",
) -> dict[str, Any]:
    """Extract, parse, analyze, and auto-attach a dropped PDF/TXT to existing property (or upsert new)."""
    path = Path(file_path)
    extract_meta = extract_text_with_meta(path, enable_ocr_fallback=True)
    raw_text = str(extract_meta.get("text") or "")
    metadata = parse_auction_metadata(raw_text, path.name)
    doc_type = detect_doc_type(path.name, raw_text)
    rate_limit = _resolve_rate_limit(db_path=db_path)

    # Smart Auto-Attach: if this PDF belongs to an existing property in DB, attach directly without creating duplicates!
    existing_ids = _find_matching_existing_property_ids(
        path.name,
        raw_text,
        str(metadata.get("case_number") or ""),
        str(metadata.get("address") or ""),
        db_path=db_path,
    )
    if existing_ids:
        primary_prop: dict[str, Any] | None = None
        total_extracted_photos = 0
        final_doc_type = doc_type
        safe_fname = re.sub(r'[<>:"/\\|?#%&\x00-\x1f]+', "_", path.name).strip(" .") or "uploaded.pdf"
        for pid in existing_ids:
            existing = get_property(pid, db_path=db_path)
            if not existing:
                continue
            case_no = str(existing.get("case_number") or f"prop_{pid}")
            safe_case = _sanitize_case_dir(case_no)
            doc_dir = DOCS_DIR / safe_case
            doc_dir.mkdir(parents=True, exist_ok=True)
            dest_doc_path = doc_dir / safe_fname
            try:
                if path.resolve() != dest_doc_path.resolve():
                    shutil.copy2(path, dest_doc_path)
            except Exception:
                pass

            # Use Onbid doc_type '재산명세서' when attaching a spec doc to an Onbid property
            eff_doc_type = doc_type
            if ("온비드" in str(existing.get("source") or "") or case_no.startswith("온비드-")) and doc_type == "매각물건명세서":
                eff_doc_type = "재산명세서"
            final_doc_type = eff_doc_type

            encoded_url = f"/media/docs/{quote(safe_case)}/{quote(safe_fname)}"
            doc_entry = {
                "doc_type": eff_doc_type,
                "filename": safe_fname,
                "url": encoded_url,
                "uploaded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            add_property_document(pid, doc_entry, db_path=db_path)

            if path.suffix.lower() == ".pdf":
                try:
                    photo_urls = extract_images_from_pdf(dest_doc_path, case_no)
                    if photo_urls:
                        total_extracted_photos += len(photo_urls)
                        add_property_photos(pid, photo_urls, db_path=db_path)
                except Exception:
                    pass

            if eff_doc_type == "등기부등본" and raw_text.strip():
                try:
                    reg_res = analyze_registry_text(raw_text, existing, source_label="등기부등본 PDF")
                    save_registry_analysis(pid, reg_res, db_path=db_path)
                except Exception:
                    pass

            # Merge PDF text and re-run legal analysis immediately
            cur_raw = str(existing.get("raw_text") or "")
            marker = f"[자동첨부 문서: {eff_doc_type} · {safe_fname}]"
            merged_raw = (cur_raw + f"\n\n{marker}\n" + raw_text[:12000]).strip() if (raw_text.strip() and marker not in cur_raw) else cur_raw
            refreshed = get_property(pid, db_path=db_path) or existing
            re_an = analyze_property_text(
                raw_text=merged_raw,
                metadata=refreshed,
                use_gemini=use_gemini,
                gemini_api_key=gemini_api_key,
                rate_limit_seconds=rate_limit,
            )
            upsert_property({**refreshed, **re_an, "raw_text": merged_raw}, db_path=db_path)
            if primary_prop is None:
                primary_prop = get_property(pid, db_path=db_path) or refreshed

        if primary_prop is not None:
            primary_prop = dict(primary_prop)
            primary_prop["_upload_meta"] = {
                "doc_type": final_doc_type,
                "matched_existing": True,
                "matched_count": len(existing_ids),
                "char_count": int(extract_meta.get("char_count") or 0),
                "page_count": int(extract_meta.get("page_count") or 0),
                "is_scanned": bool(extract_meta.get("is_scanned")),
                "used_ocr": bool(extract_meta.get("used_ocr")),
                "ocr_error": str(extract_meta.get("ocr_error") or ""),
                "extracted_photos": total_extracted_photos,
            }
            return primary_prop

    vworld_key = (get_setting("vworld_api_key", "", db_path=db_path) or os.getenv("VWORLD_API_KEY", "") or "").strip()
    road_info = auto_enrich_land_road(
        metadata.get("address", ""),
        metadata.get("pnu", ""),
        metadata.get("property_type", ""),
        vworld_key,
    )
    if road_info["pnu"]:
        metadata["pnu"] = road_info["pnu"]
    if road_info["road_status"] != "정보 미기재":
        metadata["road_status"] = road_info["road_status"]
        metadata["road_side_raw"] = road_info["road_side_raw"]
        metadata["has_road_access"] = road_info["has_road_access"]
    elif metadata.get("has_road_access") == 0:
        metadata["road_status"] = "맹지"
        metadata["road_side_raw"] = ""
    else:
        metadata["road_status"] = "정보 미기재"
        metadata["road_side_raw"] = ""
    if metadata.get("farmland_cert_required", -1) == -1 and road_info["farmland_cert_required"] != -1:
        metadata["farmland_cert_required"] = road_info["farmland_cert_required"]

    analysis = analyze_property_text(
        raw_text=raw_text,
        metadata=metadata,
        use_gemini=use_gemini,
        gemini_api_key=gemini_api_key,
        rate_limit_seconds=rate_limit,
    )

    extracted_photos: list[str] = []
    documents: list[dict[str, str]] = []
    safe_fname = re.sub(r'[<>:"/\\|?#%&\x00-\x1f]+', "_", path.name).strip(" .") or "uploaded.pdf"
    if path.suffix.lower() == ".pdf":
        extracted_photos = extract_images_from_pdf(path, metadata["case_number"])
        safe_case = _sanitize_case_dir(metadata["case_number"])
        doc_dir = DOCS_DIR / safe_case
        doc_dir.mkdir(parents=True, exist_ok=True)
        dest_doc_path = doc_dir / safe_fname
        if path.resolve() != dest_doc_path.resolve():
            shutil.copy2(path, dest_doc_path)
        documents.append(
            {
                "doc_type": doc_type,
                "filename": safe_fname,
                "url": f"/media/docs/{quote(safe_case)}/{quote(safe_fname)}",
                "uploaded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        )

    record: dict[str, Any] = {
        **metadata,
        **analysis,
        "raw_text": raw_text,
        "source_file": path.name,
        "photos": extracted_photos,
        "documents": documents,
    }

    upload_meta = {
        "doc_type": doc_type,
        "matched_existing": False,
        "matched_count": 0,
        "char_count": int(extract_meta.get("char_count") or 0),
        "page_count": int(extract_meta.get("page_count") or 0),
        "is_scanned": bool(extract_meta.get("is_scanned")),
        "used_ocr": bool(extract_meta.get("used_ocr")),
        "ocr_error": str(extract_meta.get("ocr_error") or ""),
        "extracted_photos": len(extracted_photos),
    }

    upserted = upsert_property(record, db_path=db_path)
    if isinstance(upserted, dict):
        result_obj = dict(upserted)
        result_obj["_upload_meta"] = upload_meta
        return result_obj
    if isinstance(upserted, int):
        fetched = get_property(upserted, db_path=db_path)
        if fetched:
            result_obj = dict(fetched)
            result_obj["_upload_meta"] = upload_meta
            return result_obj
        record["id"] = upserted
    record["_upload_meta"] = upload_meta
    return record


def scan_dropbox(
    dropbox_dir: Path | None = None,
    db_path: Path | None = None,
    use_gemini: bool = False,
    gemini_api_key: str = "",
) -> dict[str, Any]:
    """Scan all .pdf and .txt files in 경매_투입함/ and upsert analyzed items into SQLite."""
    ensure_directories()
    target_dir = Path(dropbox_dir) if dropbox_dir is not None else DROPBOX_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    candidate_files = sorted(
        [
            p
            for p in target_dir.iterdir()
            if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
        ],
        key=lambda p: p.name,
    )

    imported_files: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    for file_path in candidate_files:
        try:
            item = ingest_single_file(
                file_path=file_path,
                db_path=db_path,
                use_gemini=use_gemini,
                gemini_api_key=gemini_api_key,
            )
            imported_files.append(
                {
                    "filename": file_path.name,
                    "id": item.get("id"),
                    "case_number": item.get("case_number"),
                    "signal_grade": item.get("signal_grade"),
                    "signal_score": item.get("signal_score"),
                    "title": item.get("title"),
                }
            )
        except Exception as exc:
            logger.exception("Failed to ingest dropbox file %s", file_path.name)
            errors.append({"filename": file_path.name, "error": str(exc)})

    return {
        "scanned": len(candidate_files),
        "imported": len(imported_files),
        "files": imported_files,
        "errors": errors,
    }
