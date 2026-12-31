"""Photo deduplication, appraisal PDF image extraction, and relevance classification."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageStat

try:
    import pymupdf as fitz  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    import fitz  # type: ignore[import-not-found]

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]

try:
    from backend.config import APP_ROOT, DOCS_DIR, PHOTOS_DIR
except ImportError:  # pragma: no cover
    APP_ROOT = Path(__file__).resolve().parent.parent
    DOCS_DIR = APP_ROOT / "data" / "docs"
    PHOTOS_DIR = APP_ROOT / "data" / "photos"

logger = logging.getLogger(__name__)

_GALLERY_CACHE_VERSION = "v2"

MIN_IMAGE_DIM = 250
MIN_ASPECT_RATIO = 0.28
MAX_ASPECT_RATIO = 3.5
MIN_RENDERED_BBOX_PT = 100.0
DHASH_MAX_HAMMING = 5
TRIM_THRESHOLD = 18

MAIN_WEB_MAX_DIM = 1400
MAIN_WEB_JPEG_QUALITY = 82
THUMB_WIDTH = 220
THUMB_JPEG_QUALITY = 70

DOC_BLOCKER_KEYWORDS: tuple[str, ...] = (
    "감정평가표",
    "감정평가명세표",
    "감정평가요약",
    "산출근거",
    "평가액",
    "유의사항",
    "목차",
    "표지",
    "특기사항",
    "토지감정평가명세표",
    "감정평가서",
)
DOC_KEEP_KEYWORDS: tuple[str, ...] = (
    "사진용지",
    "현장사진",
    "위치도",
    "지적개황도",
    "건물개황도",
    "개황도",
    "주변현황",
    "주위환경",
    "전경",
)

PHOTO_SHEET_KEYWORDS: tuple[str, ...] = (
    "사진용지",
    "현장사진",
    "주변현황",
    "주위환경",
    "진입도로",
    "전경",
)
MAP_SHEET_KEYWORDS: tuple[str, ...] = (
    "광역위치도",
    "상세위치도",
    "위치도",
    "지적및건물개황도",
    "지적개황도",
    "건물개황도",
    "내부구조도",
    "호별배치도",
    "배치도",
    "개황도",
)
RENDER_FALLBACK_KEYWORDS: tuple[str, ...] = (
    "사진용지",
    "현장사진",
    "주변현황",
    "진입도로",
    "위치도",
    "지적개황도",
    "건물개황도",
    "내부구조도",
    "전경",
)
REGIONAL_COMMON_KEYWORDS: tuple[str, ...] = (
    "위치도",
    "지적개황도",
    "건물개황도",
    "주변현황",
    "주위환경",
    "전경",
    "진입도로",
)


def _sanitize_case_dir(case_number: str, fallback_id: Any = "unknown") -> str:
    cleaned = re.sub(r"[^0-9A-Za-z가-힣_-]+", "_", (case_number or "").strip()).strip("._")
    return cleaned[:80] or f"prop_{fallback_id}"


def _parse_json_list(val: Any) -> list[Any]:
    if isinstance(val, list):
        return val
    if isinstance(val, str) and val.strip():
        try:
            parsed = json.loads(val)
            return parsed if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            return []
    return []


def _get_pixel_data(img: Image.Image) -> list[Any]:
    getter = getattr(img, "get_flattened_data", None)
    if callable(getter):
        return list(getter())
    return list(img.getdata())


def _trim_borders(img: Image.Image, threshold: int = TRIM_THRESHOLD) -> Image.Image:
    """Trim uniform outer borders using corner background color difference."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    if w < 16 or h < 16:
        return rgb

    corners = [
        rgb.getpixel((0, 0)),
        rgb.getpixel((w - 1, 0)),
        rgb.getpixel((0, h - 1)),
        rgb.getpixel((w - 1, h - 1)),
    ]
    bg_color = max(set(corners), key=corners.count)
    bg = Image.new("RGB", rgb.size, bg_color)
    diff = ImageChops.difference(rgb, bg).convert("L")
    mask = diff.point(lambda px: 255 if px > threshold else 0)
    bbox = mask.getbbox()
    if not bbox:
        return rgb

    cw = bbox[2] - bbox[0]
    ch = bbox[3] - bbox[1]
    if cw >= max(16, int(w * 0.25)) and ch >= max(16, int(h * 0.25)):
        return rgb.crop(bbox)
    return rgb


def _dhash64_from_image(gray_or_rgb: Image.Image) -> int:
    gray = gray_or_rgb.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
    pixels = _get_pixel_data(gray)
    bits = 0
    for y in range(8):
        row = pixels[y * 9 : (y + 1) * 9]
        for x in range(8):
            if row[x] > row[x + 1]:
                bits |= 1 << (y * 8 + x)
    return bits


def _compute_dhash64(img: Image.Image) -> int:
    """Compute 64-bit difference hash after trimming uniform borders."""
    trimmed = _trim_borders(img, threshold=TRIM_THRESHOLD)
    return _dhash64_from_image(trimmed)


def _hamming_distance(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def _compute_image_stats(img: Image.Image) -> dict[str, float]:
    """Compute near-white ratio, mean saturation, and RGB stddev."""
    rgb = img.convert("RGB")
    sample = rgb.resize((120, 120), Image.Resampling.BILINEAR) if max(rgb.size) > 240 else rgb
    pixels = _get_pixel_data(sample)
    total = max(1, len(pixels))
    near_white = sum(1 for r, g, b in pixels if r > 235 and g > 235 and b > 235) / total

    hsv_pixels = _get_pixel_data(sample.convert("HSV"))
    mean_sat = sum(s for _, s, _ in hsv_pixels) / total

    stat = ImageStat.Stat(sample)
    mean_std = sum(stat.stddev) / 3.0
    return {
        "near_white": near_white,
        "mean_sat": mean_sat,
        "mean_std": mean_std,
    }


def _passes_photo_filter(
    img: Image.Image,
    compact_page_text: str = "",
    rendered_bbox: tuple[float, float, float, float] | None = None,
) -> tuple[bool, str]:
    """Reject logos, stamps, banners, blank masks, and text/table pages."""
    w, h = img.size
    if w < MIN_IMAGE_DIM or h < MIN_IMAGE_DIM:
        return False, f"too_small:{w}x{h}"

    ratio = w / max(1, h)
    if ratio > MAX_ASPECT_RATIO or ratio < MIN_ASPECT_RATIO:
        return False, f"extreme_aspect:{ratio:.2f}"

    if rendered_bbox is not None:
        bw = abs(rendered_bbox[2] - rendered_bbox[0])
        bh = abs(rendered_bbox[3] - rendered_bbox[1])
        if bw < MIN_RENDERED_BBOX_PT or bh < MIN_RENDERED_BBOX_PT:
            return False, f"small_pdf_bbox:{bw:.1f}x{bh:.1f}pt"

    stats = _compute_image_stats(img)
    if stats["near_white"] > 0.985 or stats["mean_std"] < 3.0:
        return False, f"blank_image:white={stats['near_white']:.3f},std={stats['mean_std']:.1f}"

    is_diagram_page = any(kw in compact_page_text for kw in MAP_SHEET_KEYWORDS)
    if stats["near_white"] > 0.88 and stats["mean_sat"] < 15.0:
        if not (is_diagram_page and stats["mean_std"] >= 5.0):
            return (
                False,
                f"text_or_table:white={stats['near_white']:.3f},sat={stats['mean_sat']:.1f}",
            )

    return True, "ok"


def _is_certificate_or_cover_page(compact_text: str) -> bool:
    if "전자서명" in compact_text and "증명서" in compact_text:
        return True
    if "서명해쉬" in compact_text and "서명자정보" in compact_text:
        return True
    return False


def _compute_visual_scan_metrics(img: Image.Image) -> tuple[float, float, float, float]:
    """Return (aspect_hw, white_ratio, colorful_ratio, val_std) on a 200px-wide RGB sample."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    aspect_hw = h / max(1, w)
    sample_w = 200
    sample_h = max(1, int(round(h * (sample_w / max(1, w)))))
    sampled = rgb.resize((sample_w, sample_h), Image.Resampling.BILINEAR)

    if np is not None:
        arr = np.asarray(sampled, dtype=np.int16)
        white_mask = (arr[:, :, 0] >= 225) & (arr[:, :, 1] >= 225) & (arr[:, :, 2] >= 225)
        white_ratio = float(white_mask.mean())

        diff = arr.max(axis=2) - arr.min(axis=2)
        red_mask = (arr[:, :, 0] > 150) & (arr[:, :, 1] < 110) & (arr[:, :, 2] < 110)
        red_ratio = float(red_mask.mean())
        if red_ratio < 0.02:
            colorful_ratio = float(((diff > 28) & (~red_mask)).mean())
        else:
            colorful_ratio = float((diff > 28).mean())

        val_std = float(arr.mean(axis=2).std())
        return aspect_hw, white_ratio, colorful_ratio, val_std

    pixels = _get_pixel_data(sampled)
    total = max(1, len(pixels))
    white_cnt = 0
    red_cnt = 0
    color_non_red = 0
    color_all = 0
    for r, g, b in pixels:
        if r >= 225 and g >= 225 and b >= 225:
            white_cnt += 1
        is_red = r > 150 and g < 110 and b < 110
        if is_red:
            red_cnt += 1
        if max(r, g, b) - min(r, g, b) > 28:
            color_all += 1
            if not is_red:
                color_non_red += 1
    red_ratio = red_cnt / total
    colorful_ratio = (color_non_red / total) if red_ratio < 0.02 else (color_all / total)
    val_std = float(ImageStat.Stat(sampled.convert("L")).stddev[0])
    return aspect_hw, white_cnt / total, colorful_ratio, val_std


def _is_scanned_document_visual(img: Image.Image, category: str = "") -> tuple[bool, str]:
    """Visual Pillow/NumPy blocker for portrait A4 scanned text/table pages."""
    if category == "위치·지적도":
        return False, "map_page"

    aspect_hw, white_ratio, colorful_ratio, _val_std = _compute_visual_scan_metrics(img)
    if 1.22 <= aspect_hw <= 1.60 and white_ratio >= 0.62 and colorful_ratio < 0.05:
        return True, f"a4_scan_doc:hw={aspect_hw:.2f},wr={white_ratio:.2f},cr={colorful_ratio:.3f}"
    if aspect_hw > 1.05 and white_ratio >= 0.72 and colorful_ratio < 0.08:
        return True, f"portrait_scan_doc:hw={aspect_hw:.2f},wr={white_ratio:.2f},cr={colorful_ratio:.3f}"
    return False, "ok"


def _is_scanned_document_page(
    page: Any,
    compact_text: str,
    category: str,
    raw_img_count: int = 0,
) -> tuple[bool, str]:
    """Zero-cost keyword + computer-vision blocker for scanned appraisal document pages."""
    if _is_certificate_or_cover_page(compact_text):
        return True, "certificate_or_cover"

    has_blocker_kw = any(kw in compact_text for kw in DOC_BLOCKER_KEYWORDS)
    has_keep_kw = any(kw in compact_text for kw in DOC_KEEP_KEYWORDS)
    if has_blocker_kw and not has_keep_kw:
        return True, "keyword_doc_page"

    if category == "위치·지적도":
        return False, "map_page"

    # When OCR text explicitly tags a photo sheet with multiple embedded photo XObjects,
    # inspect individual XObjects rather than blocking the whole page frame.
    if any(kw in compact_text for kw in PHOTO_SHEET_KEYWORDS) and raw_img_count >= 2:
        return False, "explicit_photo_sheet_multi_xobj"

    try:
        rect = page.rect
        page_w = max(1.0, float(rect.width))
        scale = 200.0 / page_w
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        rendered = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        blocked, reason = _is_scanned_document_visual(rendered, category=category)
        if blocked:
            return True, reason
    except Exception:
        pass

    return False, "ok"


def _extract_address_tokens(address: str) -> tuple[list[str], list[str]]:
    """Extract dong/ri tokens and jibun tokens from Korean address."""
    addr = (address or "").strip()
    if not addr:
        return [], []

    dong_ri = re.findall(r"[가-힣0-9]{1,8}(?:동|리|가)\b", addr)
    # Remove administrative city/province/gu suffixes that end in 동/리? Keep unique order.
    seen_dr: list[str] = []
    for tok in dong_ri:
        if tok not in seen_dr:
            seen_dr.append(tok)

    jibuns = re.findall(r"(?:산\s*)?\d+(?:-\d+)?", addr)
    seen_jb: list[str] = []
    for jb in jibuns:
        norm = re.sub(r"\s+", "", jb)
        if norm and norm not in seen_jb:
            seen_jb.append(norm)
    return seen_dr, seen_jb


def _classify_page(compact_text: str, raw_text: str, doc_label: str, page_num: int) -> tuple[str, str]:
    """Return (category, caption) for a PDF page."""
    sheet_label = ""
    category = "참고이미지"

    if any(kw in compact_text for kw in ("사진용지", "현장사진", "주변현황", "주위환경", "진입도로", "전경")):
        category = "현장사진"
        if "사진용지" in compact_text:
            if "본건전경" in compact_text or "전경" in compact_text:
                sheet_label = "사진용지(전경)"
            elif "주위환경" in compact_text or "주변현황" in compact_text:
                sheet_label = "사진용지(주위환경)"
            else:
                sheet_label = "사진용지"
        elif "현장사진" in compact_text:
            sheet_label = "현장사진"
        elif "진입도로" in compact_text:
            sheet_label = "진입도로"
        elif "주변현황" in compact_text or "주위환경" in compact_text:
            sheet_label = "주변현황"
        else:
            sheet_label = "본건 전경"
    elif any(kw in compact_text for kw in MAP_SHEET_KEYWORDS):
        category = "위치·지적도"
        if "광역위치도" in compact_text:
            sheet_label = "광역위치도"
        elif "상세위치도" in compact_text:
            sheet_label = "상세위치도"
        elif "위치도" in compact_text:
            sheet_label = "위치도"
        elif "지적및건물개황도" in compact_text:
            sheet_label = "지적·건물개황도"
        elif "지적개황도" in compact_text:
            sheet_label = "지적개황도"
        elif "건물개황도" in compact_text:
            sheet_label = "건물개황도"
        elif "내부구조도" in compact_text:
            sheet_label = "내부구조도"
        elif "호별배치도" in compact_text or "배치도" in compact_text:
            sheet_label = "배치도"
        else:
            sheet_label = "개황도"
    else:
        sheet_label = "첨부이미지"

    caption = f"{doc_label} · {sheet_label} p.{page_num}"
    return category, caption


def _detect_other_symbol(
    has_multiple_symbols: bool,
    page_text: str,
    compact_text: str,
    prop_dong_ri: list[str],
    prop_jibuns: list[str],
) -> bool:
    """Detect whether a page clearly belongs to another property symbol in a multi-symbol PDF."""
    if not has_multiple_symbols:
        return False

    if any(kw in compact_text for kw in REGIONAL_COMMON_KEYWORDS):
        return False

    mentions_prop_jibun = any(jb in compact_text for jb in prop_jibuns) if prop_jibuns else False
    mentions_prop_dr = any(dr in compact_text for dr in prop_dong_ri) if prop_dong_ri else False
    if mentions_prop_jibun:
        return False

    other_jibuns = [
        re.sub(r"\s+", "", jb)
        for jb in re.findall(r"(?:산\s*)?\d+-\d+", page_text)
    ]
    # Filter out appraisal report numbers like 2026-14504 or 2607-027
    real_jibuns = [jb for jb in other_jibuns if not re.match(r"^(?:19|20)\d{2}-|^\d{4}-", jb)]
    has_different_jibun = any(jb not in prop_jibuns for jb in real_jibuns)

    page_dong_ri = re.findall(r"[가-힣]{1,6}(?:동|리|가)\b", page_text)
    has_different_dr = any(
        dr not in prop_dong_ri and dr not in ("사진용지", "위치도", "개황도")
        for dr in page_dong_ri
    )

    if (has_different_jibun or (has_different_dr and not mentions_prop_dr)) and not mentions_prop_jibun:
        return True
    return False


def _split_composite_page_image(img: Image.Image) -> list[Image.Image]:
    """Split a scanned/composite photo sheet into 2~4 sub-photos if clear white gaps exist."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    if np is None:
        return [rgb]

    arr = np.asarray(rgb)
    # Near-white mask
    is_white = (arr[:, :, 0] > 238) & (arr[:, :, 1] > 238) & (arr[:, :, 2] > 238)

    def _find_segments(white_ratio_1d: Any, total_len: int, min_gap: int, min_seg: int) -> list[tuple[int, int]]:
        is_gap = white_ratio_1d > 0.97
        # Find non-gap segments separated by gaps >= min_gap
        gaps: list[tuple[int, int]] = []
        in_gap = False
        start = 0
        for idx, val in enumerate(is_gap):
            if val and not in_gap:
                in_gap = True
                start = idx
            elif not val and in_gap:
                in_gap = False
                if idx - start >= min_gap:
                    gaps.append((start, idx))
        if in_gap and total_len - start >= min_gap:
            gaps.append((start, total_len))

        # Split using interior gaps only
        cuts = [0]
        for g_start, g_end in gaps:
            if g_start > min_seg and (total_len - g_end) > min_seg:
                cuts.append((g_start + g_end) // 2)
        cuts.append(total_len)

        segs: list[tuple[int, int]] = []
        for i in range(len(cuts) - 1):
            a, b = cuts[i], cuts[i + 1]
            if b - a >= min_seg:
                segs.append((a, b))
        return segs

    row_white = is_white.mean(axis=1)
    y_segs = _find_segments(row_white, h, min_gap=max(14, int(h * 0.015)), min_seg=MIN_IMAGE_DIM)

    crops: list[Image.Image] = []
    for y0, y1 in y_segs:
        sub_white = is_white[y0:y1, :]
        col_white = sub_white.mean(axis=0)
        x_segs = _find_segments(col_white, w, min_gap=max(14, int(w * 0.015)), min_seg=MIN_IMAGE_DIM)
        for x0, x1 in x_segs:
            sub = _trim_borders(rgb.crop((x0, y0, x1, y1)), threshold=18)
            ok, _ = _passes_photo_filter(sub)
            if ok:
                crops.append(sub)

    if 2 <= len(crops) <= 4:
        return crops
    return [rgb]


def _resolve_doc_path(doc: dict[str, Any], safe_case: str) -> Path | None:
    url = str(doc.get("url") or "").strip()
    filename = str(doc.get("filename") or "").strip()

    if url.startswith("/media/docs/"):
        rel = urllib.parse.unquote(url[len("/media/docs/") :]).lstrip("/")
        candidate = DOCS_DIR / rel
        if candidate.exists():
            return candidate
    if url.startswith("/court-docs/"):
        rel = urllib.parse.unquote(url[len("/court-docs/") :]).lstrip("/")
        candidate = APP_ROOT / "data" / "court_docs" / rel
        if candidate.exists():
            return candidate

    if filename:
        candidate = DOCS_DIR / safe_case / filename
        if candidate.exists():
            return candidate
    return None


def _is_appraisal_doc(doc: dict[str, Any]) -> bool:
    doc_type = str(doc.get("doc_type") or "").strip()
    filename = str(doc.get("filename") or "").strip()
    return doc_type == "감정평가서" or "감정평가" in filename


def _ext_from_pil(img: Image.Image, fallback: str = "jpg") -> str:
    fmt = (img.format or "").upper()
    if fmt == "JPEG":
        return "jpg"
    if fmt in {"PNG", "WEBP", "BMP", "GIF"}:
        return fmt.lower()
    return fallback


def _to_rgb_for_jpeg(img: Image.Image) -> Image.Image:
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        return bg
    return img.convert("RGB")


def _save_web_and_thumb_jpeg(
    img: Image.Image,
    main_path: Path,
    thumb_path: Path,
    overwrite: bool = False,
) -> tuple[int, int, int, int]:
    """Save 2-tier web JPEG (max<=1400, q=82) and lightweight thumbnail JPEG (w=220, q=70)."""
    main_path.parent.mkdir(parents=True, exist_ok=True)
    thumb_path.parent.mkdir(parents=True, exist_ok=True)

    rgb = _to_rgb_for_jpeg(img)
    w, h = rgb.size
    max_dim = max(w, h)
    if max_dim > MAIN_WEB_MAX_DIM:
        scale = MAIN_WEB_MAX_DIM / float(max_dim)
        main_w = max(1, int(round(w * scale)))
        main_h = max(1, int(round(h * scale)))
        main_img = rgb.resize((main_w, main_h), Image.Resampling.LANCZOS)
    else:
        main_w, main_h = w, h
        main_img = rgb

    if overwrite or not main_path.exists() or main_path.stat().st_size <= 0:
        main_img.save(main_path, format="JPEG", quality=MAIN_WEB_JPEG_QUALITY, optimize=True)

    if main_w > THUMB_WIDTH:
        thumb_h = max(1, int(round(main_h * (THUMB_WIDTH / float(main_w)))))
        thumb_img = main_img.resize((THUMB_WIDTH, thumb_h), Image.Resampling.LANCZOS)
    else:
        thumb_img = main_img

    if overwrite or not thumb_path.exists() or thumb_path.stat().st_size <= 0:
        thumb_img.save(thumb_path, format="JPEG", quality=THUMB_JPEG_QUALITY, optimize=True)

    return main_w, main_h, main_path.stat().st_size, thumb_path.stat().st_size


def _load_onbid_or_local_photo(
    raw_url: str,
    idx: int,
    cache_dir: Path,
    safe_case: str,
    force_refresh: bool,
) -> dict[str, Any] | None:
    url = (raw_url or "").strip()
    if not url:
        return None

    img_bytes: bytes | None = None
    served_url = url
    stem_base = f"local_{idx:02d}_{hashlib.md5(url.encode('utf-8')).hexdigest()[:12]}"

    is_court_photo = False
    if url.startswith("/media/photos/"):
        rel = urllib.parse.unquote(url[len("/media/photos/") :]).lstrip("/")
        local_path = PHOTOS_DIR / rel
        if local_path.exists():
            img_bytes = local_path.read_bytes()
    elif url.startswith("/court-docs/"):
        is_court_photo = True
        rel = urllib.parse.unquote(url[len("/court-docs/") :]).lstrip("/")
        local_path = APP_ROOT / "data" / "court_docs" / rel
        if local_path.exists():
            img_bytes = local_path.read_bytes()
    elif url.startswith("http://") or url.startswith("https://"):
        url_hash = hashlib.md5(url.encode("utf-8")).hexdigest()[:12]
        stem_base = f"onbid_{idx:02d}_{url_hash}"
        cache_dir.mkdir(parents=True, exist_ok=True)
        existing_matches = sorted(
            p for p in cache_dir.glob(f"{stem_base}.*")
            if not p.stem.endswith("_web") and not p.stem.endswith("_thumb")
        )
        if existing_matches and not force_refresh:
            cached_file = existing_matches[0]
            img_bytes = cached_file.read_bytes()
            served_url = f"/media/photos/cache/{safe_case}/{cached_file.name}"
        else:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            try:
                with urllib.request.urlopen(req, timeout=15) as resp:
                    img_bytes = resp.read()
            except Exception as exc:
                logger.warning("Failed to fetch remote photo %s: %s", url, exc)
                return None

            try:
                with Image.open(io.BytesIO(img_bytes)) as im_probe:
                    ext = _ext_from_pil(im_probe, fallback="jpg")
            except Exception:
                return None

            cached_name = f"{stem_base}.{ext}"
            (cache_dir / cached_name).write_bytes(img_bytes)
            served_url = f"/media/photos/cache/{safe_case}/{cached_name}"
    else:
        return None

    if not img_bytes:
        return None

    try:
        with Image.open(io.BytesIO(img_bytes)) as im:
            im.load()
            rgb = _to_rgb_for_jpeg(im)
            w, h = rgb.size
            trimmed = _trim_borders(rgb, threshold=TRIM_THRESHOLD)
            dhash_trimmed = _dhash64_from_image(trimmed)
            dhash_raw = _dhash64_from_image(rgb)
            trimmed_area_ratio = (trimmed.width * trimmed.height) / max(1, w * h)
    except Exception as exc:
        logger.warning("Failed to decode image from %s: %s", url, exc)
        return None

    web_name = f"{stem_base}_web.jpg"
    thumb_name = f"{stem_base}_thumb.jpg"
    return {
        "url": f"/media/photos/cache/{safe_case}/{web_name}",
        "thumb_url": f"/media/photos/cache/{safe_case}/{thumb_name}",
        "original_url": url,
        "caption": "대법원 현황사진" if is_court_photo else "온비드 원본",
        "category": "현장사진" if is_court_photo else "참고이미지",
        "width": w,
        "height": h,
        "area": w * h,
        "file_bytes": len(img_bytes),
        "file_kb": round(len(img_bytes) / 1024.0, 1),
        "thumb_kb": 0.0,
        "source_doc": "온비드 원본",
        "page": None,
        "is_onbid_origin": True,
        "is_thumbnail_url": "downloadImageKind=THNL_NM" in url,
        "is_other_symbol": False,
        "dhash_trimmed": dhash_trimmed,
        "dhash_raw": dhash_raw,
        "trimmed_area_ratio": trimmed_area_ratio,
        "source_order": idx,
        "_raw_bytes": img_bytes,
        "_main_path": cache_dir / web_name,
        "_thumb_path": cache_dir / thumb_name,
        "_legacy_url": served_url,
    }


def _extract_pdf_photos(
    pdf_path: Path,
    doc_idx: int,
    doc_filename: str,
    appraisal_dir: Path,
    safe_case: str,
    prop_dong_ri: list[str],
    prop_jibuns: list[str],
    force_refresh: bool,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    doc_label = f"감정평가서{doc_idx}"
    extracted_items: list[dict[str, Any]] = []
    report_items: list[dict[str, Any]] = []
    total_pages = 0
    blocked_doc_count = 0

    appraisal_dir.mkdir(parents=True, exist_ok=True)
    if force_refresh:
        for old in appraisal_dir.glob(f"doc{doc_idx}_*"):
            try:
                old.unlink()
            except OSError:
                pass

    with fitz.open(str(pdf_path)) as doc:
        total_pages = len(doc)
        full_text = "\n".join(page.get_text() or "" for page in doc)
        symbol_nums = set(re.findall(r"기호\s*(?:\(|\[)?(\d+)(?:\)|\])?", full_text))
        has_multiple_symbols = len(symbol_nums) >= 2

        seen_page_xrefs: set[int] = set()

        for page_idx, page in enumerate(doc):
            page_num = page_idx + 1
            page_text = page.get_text() or ""
            compact_text = re.sub(r"\s+", "", page_text)

            category, caption = _classify_page(compact_text, page_text, doc_label, page_num)
            raw_imgs = page.get_images(full=True)

            is_blocked_doc, _block_reason = _is_scanned_document_page(
                page=page,
                compact_text=compact_text,
                category=category,
                raw_img_count=len(raw_imgs),
            )
            if is_blocked_doc:
                blocked_doc_count += 1
                continue

            is_other = _detect_other_symbol(
                has_multiple_symbols=has_multiple_symbols,
                page_text=page_text,
                compact_text=compact_text,
                prop_dong_ri=prop_dong_ri,
                prop_jibuns=prop_jibuns,
            )

            # Map xref -> rendered bbox on this page
            bbox_by_xref: dict[int, tuple[float, float, float, float]] = {}
            try:
                for info in page.get_image_info(xrefs=True):
                    xr = int(info.get("xref") or 0)
                    bb = info.get("bbox")
                    if xr > 0 and bb and len(bb) == 4:
                        bbox_by_xref[xr] = (float(bb[0]), float(bb[1]), float(bb[2]), float(bb[3]))
            except Exception:
                bbox_by_xref = {}

            smask_xrefs = {int(info[1]) for info in raw_imgs if len(info) > 1 and int(info[1] or 0) > 0}
            non_smask_imgs = [
                info for info in raw_imgs
                if int(info[0]) not in smask_xrefs and int(info[0]) not in seen_page_xrefs
            ]

            def _emit_pdf_image(
                pil_img: Image.Image,
                item_stem: str,
                item_category: str,
                item_caption: str,
                extraction_mode: str,
                seq_num: int,
                raw_bytes: bytes | None = None,
            ) -> None:
                rgb_img = _to_rgb_for_jpeg(pil_img)
                iw, ih = rgb_img.size
                trimmed = _trim_borders(rgb_img, threshold=TRIM_THRESHOLD)
                dhash_trimmed = _dhash64_from_image(trimmed)
                dhash_raw = _dhash64_from_image(rgb_img)
                trimmed_area_ratio = (trimmed.width * trimmed.height) / max(1, iw * ih)

                filename = f"{item_stem}.jpg"
                thumb_filename = f"{item_stem}_thumb.jpg"
                url = f"/media/photos/appraisal/{safe_case}/{filename}"
                thumb_url = f"/media/photos/appraisal/{safe_case}/{thumb_filename}"

                if raw_bytes is None:
                    buf = io.BytesIO()
                    rgb_img.save(buf, format="JPEG", quality=92)
                    raw_bytes = buf.getvalue()

                item = {
                    "url": url,
                    "thumb_url": thumb_url,
                    "filename": filename,
                    "caption": item_caption,
                    "category": item_category,
                    "width": iw,
                    "height": ih,
                    "area": iw * ih,
                    "file_bytes": len(raw_bytes),
                    "file_kb": round(len(raw_bytes) / 1024.0, 1),
                    "thumb_kb": 0.0,
                    "source_doc": doc_filename,
                    "page": page_num,
                    "is_onbid_origin": False,
                    "is_thumbnail_url": False,
                    "is_other_symbol": is_other,
                    "extraction_mode": extraction_mode,
                    "dhash_trimmed": dhash_trimmed,
                    "dhash_raw": dhash_raw,
                    "trimmed_area_ratio": trimmed_area_ratio,
                    "source_order": 1000 + doc_idx * 1000 + page_num * 20 + seq_num,
                    "_raw_bytes": raw_bytes,
                    "_main_path": appraisal_dir / filename,
                    "_thumb_path": appraisal_dir / thumb_filename,
                }
                extracted_items.append(item)
                report_items.append(
                    {
                        "url": url,
                        "thumb_url": thumb_url,
                        "filename": filename,
                        "page": page_num,
                        "category": item_category,
                        "caption": item_caption,
                        "width": iw,
                        "height": ih,
                        "extraction_mode": extraction_mode,
                        "is_other_symbol": is_other,
                    }
                )

            page_valid_count = 0
            for img_seq, img_info in enumerate(non_smask_imgs, start=1):
                xref = int(img_info[0])

                try:
                    extracted = doc.extract_image(xref)
                except Exception:
                    continue
                if not extracted or not extracted.get("image"):
                    continue

                img_bytes = extracted["image"]
                try:
                    with Image.open(io.BytesIO(img_bytes)) as im:
                        im.load()
                        w, h = im.size
                        is_single_portrait_sheet = (
                            len(non_smask_imgs) == 1
                            and category != "위치·지적도"
                            and 1.20 <= (h / max(1, w)) <= 1.65
                        )
                        if is_single_portrait_sheet:
                            sub_images = _split_composite_page_image(im)
                            if len(sub_images) >= 2:
                                seen_page_xrefs.add(xref)
                                sub_cat = "현장사진" if category == "참고이미지" else category
                                sub_cap = f"{doc_label} · 사진용지 p.{page_num}" if category == "참고이미지" else caption
                                for sub_idx, sub_im in enumerate(sub_images, start=1):
                                    ok_sub, _ = _passes_photo_filter(sub_im, compact_page_text=compact_text)
                                    if not ok_sub:
                                        continue
                                    page_valid_count += 1
                                    _emit_pdf_image(
                                        pil_img=sub_im,
                                        item_stem=f"doc{doc_idx}_p{page_num:02d}_x{xref}_s{sub_idx:02d}",
                                        item_category=sub_cat,
                                        item_caption=sub_cap,
                                        extraction_mode="xobject_split",
                                        seq_num=sub_idx,
                                    )
                                continue

                        ok, _reason = _passes_photo_filter(
                            im,
                            compact_page_text=compact_text,
                            rendered_bbox=bbox_by_xref.get(xref),
                        )
                        if not ok:
                            continue

                        item_cat = category
                        item_cap = caption
                        if item_cat == "참고이미지" and not compact_text:
                            aspect_hw, wr, cr, val_std = _compute_visual_scan_metrics(im)
                            if aspect_hw > 1.05 and wr >= 0.72 and cr >= 0.08 and val_std < 32.0:
                                item_cat = "위치·지적도"
                                item_cap = f"{doc_label} · 위치·지적도 p.{page_num}"

                        seen_page_xrefs.add(xref)
                        page_valid_count += 1
                        _emit_pdf_image(
                            pil_img=im,
                            item_stem=f"doc{doc_idx}_p{page_num:02d}_x{xref}",
                            item_category=item_cat,
                            item_caption=item_cap,
                            extraction_mode="xobject",
                            seq_num=img_seq,
                            raw_bytes=img_bytes,
                        )
                except Exception:
                    continue

            # Part (B): Composite/scanned sheet fallback when XObject yielded 0 valid photos
            if page_valid_count == 0 and any(kw in compact_text for kw in RENDER_FALLBACK_KEYWORDS):
                pix = page.get_pixmap(dpi=180, alpha=False)
                rendered = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                sub_images = _split_composite_page_image(rendered)
                split_mode = "page_split" if len(sub_images) > 1 else "page_render"

                for sub_idx, sub_im in enumerate(sub_images, start=1):
                    ok, _ = _passes_photo_filter(sub_im, compact_page_text=compact_text)
                    if not ok:
                        continue
                    _emit_pdf_image(
                        pil_img=sub_im,
                        item_stem=f"doc{doc_idx}_p{page_num:02d}_r{sub_idx:02d}",
                        item_category=category,
                        item_caption=caption,
                        extraction_mode=split_mode,
                        seq_num=sub_idx,
                    )

    return extracted_items, {
        "filename": doc_filename,
        "doc_index": doc_idx,
        "pages": total_pages,
        "blocked_doc_count": blocked_doc_count,
        "extracted_count": len(report_items),
        "items": report_items,
    }


def _match_distance(a: dict[str, Any], b: dict[str, Any]) -> int:
    dist_trimmed = _hamming_distance(a["dhash_trimmed"], b["dhash_trimmed"])
    # For white-background line drawings (cadastral maps) without thick outer borders,
    # slight JPEG noise can shift trim_borders by 1~3px; verify raw dHash too.
    if a.get("trimmed_area_ratio", 1.0) >= 0.70 and b.get("trimmed_area_ratio", 1.0) >= 0.70:
        dist_raw = _hamming_distance(a["dhash_raw"], b["dhash_raw"])
        return min(dist_trimmed, dist_raw)
    return dist_trimmed


def _merge_metadata(winner: dict[str, Any], loser: dict[str, Any]) -> None:
    """Propagate richer PDF category/caption/page metadata onto winner if winner is generic Onbid."""
    if winner.get("is_onbid_origin") and not loser.get("is_onbid_origin"):
        if loser.get("category") in ("현장사진", "위치·지적도"):
            winner["category"] = loser["category"]
        if loser.get("caption"):
            winner["caption"] = loser["caption"]
        if loser.get("source_doc"):
            winner["source_doc"] = loser["source_doc"]
        if loser.get("page") is not None:
            winner["page"] = loser["page"]
        winner["is_other_symbol"] = bool(loser.get("is_other_symbol"))
    elif not winner.get("is_other_symbol") and loser.get("is_other_symbol"):
        pass


def _deduplicate_candidates(
    candidates: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int, list[dict[str, Any]]]:
    """Deduplicate visually identical images (Hamming <= 5), keeping highest-resolution image."""
    kept: list[dict[str, Any]] = []
    dedup_details: list[dict[str, Any]] = []

    for cand in candidates:
        matched_idx: int | None = None
        matched_dist = 999
        for idx, existing in enumerate(kept):
            dist = _match_distance(cand, existing)
            if dist <= DHASH_MAX_HAMMING:
                matched_idx = idx
                matched_dist = dist
                break

        if matched_idx is None:
            kept.append(cand)
            continue

        existing = kept[matched_idx]
        # Prefer strictly higher pixel area; tie-break: PDF-tagged item > higher bytes > non-thumbnail
        cand_rank = (
            cand["area"],
            0 if cand.get("is_onbid_origin") else 1,
            0 if cand.get("is_thumbnail_url") else 1,
            cand.get("file_bytes", 0),
        )
        exist_rank = (
            existing["area"],
            0 if existing.get("is_onbid_origin") else 1,
            0 if existing.get("is_thumbnail_url") else 1,
            existing.get("file_bytes", 0),
        )

        if cand_rank > exist_rank:
            _merge_metadata(cand, existing)
            kept[matched_idx] = cand
            winner, loser = cand, existing
        else:
            _merge_metadata(existing, cand)
            winner, loser = existing, cand

        dedup_details.append(
            {
                "removed_url": loser.get("original_url") or loser["url"],
                "removed_source": (
                    f"{loser['source_doc']} p.{loser['page']}"
                    if loser.get("page")
                    else loser["source_doc"]
                ),
                "removed_size": f"{loser['width']}x{loser['height']}",
                "kept_url": winner["url"],
                "kept_source": (
                    f"{winner['source_doc']} p.{winner['page']}"
                    if winner.get("page")
                    else winner["source_doc"]
                ),
                "kept_size": f"{winner['width']}x{winner['height']}",
                "hamming_distance": matched_dist,
            }
        )

    return kept, len(dedup_details), dedup_details


def _sort_key(item: dict[str, Any]) -> tuple[int, int]:
    cat = item.get("category")
    if cat == "현장사진":
        tier = 0
    elif cat == "참고이미지" and item.get("is_onbid_origin"):
        tier = 1
    elif cat == "위치·지적도":
        tier = 2
    else:
        tier = 3
    return (tier, int(item.get("source_order") or 0))


def _materialize_kept_photo(item: dict[str, Any], overwrite: bool = False) -> None:
    """Write 2-tier lightweight web JPEG (<=1400px) and thumbnail JPEG (220px) for kept items."""
    raw_bytes = item.pop("_raw_bytes", None)
    main_path = item.pop("_main_path", None)
    thumb_path = item.pop("_thumb_path", None)
    item.pop("_legacy_url", None)

    if not isinstance(main_path, Path) or not isinstance(thumb_path, Path):
        return

    if not overwrite and main_path.exists() and main_path.stat().st_size > 0 and thumb_path.exists() and thumb_path.stat().st_size > 0:
        try:
            with Image.open(main_path) as im_main:
                mw, mh = im_main.size
            item["width"] = mw
            item["height"] = mh
            item["area"] = mw * mh
            item["file_bytes"] = main_path.stat().st_size
            item["file_kb"] = round(main_path.stat().st_size / 1024.0, 1)
            item["thumb_kb"] = round(thumb_path.stat().st_size / 1024.0, 1)
            return
        except Exception:
            pass

    if raw_bytes is None:
        return

    try:
        with Image.open(io.BytesIO(raw_bytes)) as im:
            im.load()
            mw, mh, main_bytes, thumb_bytes = _save_web_and_thumb_jpeg(
                im,
                main_path=main_path,
                thumb_path=thumb_path,
                overwrite=True,
            )
        item["width"] = mw
        item["height"] = mh
        item["area"] = mw * mh
        item["file_bytes"] = main_bytes
        item["file_kb"] = round(main_bytes / 1024.0, 1)
        item["thumb_kb"] = round(thumb_bytes / 1024.0, 1)
    except Exception as exc:
        logger.warning("Failed to materialize web/thumb JPEG for %s: %s", item.get("url"), exc)


def _serialize_photo(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "url": item["url"],
        "thumb_url": item.get("thumb_url") or item["url"],
        "caption": item["caption"],
        "category": item["category"],
        "width": item["width"],
        "height": item["height"],
        "file_kb": item.get("file_kb", round(item.get("file_bytes", 0) / 1024.0, 1)),
        "thumb_kb": item.get("thumb_kb", 0.0),
        "source_doc": item["source_doc"],
        "page": item["page"],
    }


def build_analyzed_gallery(prop: dict[str, Any], force_refresh: bool = False) -> dict[str, Any]:
    """Build deduplicated, classified, ordered photo gallery from Onbid URLs & all appraisal PDFs."""
    case_number = str(prop.get("case_number") or f"prop_{prop.get('id', 'unknown')}")
    safe_case = _sanitize_case_dir(case_number, fallback_id=prop.get("id", "unknown"))

    cache_dir = PHOTOS_DIR / "cache" / safe_case
    appraisal_dir = PHOTOS_DIR / "appraisal" / safe_case

    raw_photos = _parse_json_list(prop.get("photos"))
    raw_docs = _parse_json_list(prop.get("documents"))
    address = str(prop.get("address") or "")
    prop_dong_ri, prop_jibuns = _extract_address_tokens(address)

    # Fast persistent JSON cache check (invalidates automatically when cache version, photos, or PDFs change)
    doc_sig = []
    for d in raw_docs:
        if isinstance(d, dict) and _is_appraisal_doc(d):
            p = _resolve_doc_path(d, safe_case)
            doc_sig.append((str(d.get("filename") or ""), p.stat().st_size if (p and p.exists()) else 0))
    sig_str = json.dumps(
        {"v": _GALLERY_CACHE_VERSION, "p": len(raw_photos), "d": doc_sig},
        sort_keys=True,
        ensure_ascii=False,
    )
    gallery_cache_file = appraisal_dir / "gallery_cache.json"
    if not force_refresh and gallery_cache_file.exists():
        try:
            cached_obj = json.loads(gallery_cache_file.read_text(encoding="utf-8"))
            if (
                isinstance(cached_obj, dict)
                and cached_obj.get("_sig") == sig_str
                and "scene_photos" in cached_obj
                and "map_photos" in cached_obj
            ):
                # Verify all cached local web & thumb files still exist and are non-empty
                all_ok = True
                for item in (cached_obj.get("primary_photos", []) + cached_obj.get("other_photos", [])):
                    for key in ("url", "thumb_url"):
                        u = str(item.get(key) or "")
                        if u.startswith("/media/photos/"):
                            fp = PHOTOS_DIR / u[len("/media/photos/"):]
                            if not fp.exists() or fp.stat().st_size <= 0:
                                all_ok = False
                                break
                    if not all_ok:
                        break
                if all_ok and (cached_obj.get("primary_photos") or cached_obj.get("blocked_doc_count", 0) >= 0):
                    cached_obj.pop("_sig", None)
                    return cached_obj
        except Exception:
            pass

    candidates: list[dict[str, Any]] = []

    # 1. Inspect existing / remote Onbid photo URLs in parallel (fast & validated via Pillow)
    valid_raw_pairs = [
        (idx, photo_url.strip())
        for idx, photo_url in enumerate(raw_photos)
        if isinstance(photo_url, str) and photo_url.strip()
    ]
    if valid_raw_pairs:
        def _fetch_one(pair: tuple[int, str]) -> dict[str, Any] | None:
            return _load_onbid_or_local_photo(
                raw_url=pair[1],
                idx=pair[0],
                cache_dir=cache_dir,
                safe_case=safe_case,
                force_refresh=force_refresh,
            )

        with ThreadPoolExecutor(max_workers=6) as pool:
            for loaded in pool.map(_fetch_one, valid_raw_pairs):
                if loaded is not None:
                    candidates.append(loaded)

    # 2. Extract images from ALL attached 감정평가서 PDFs
    pdf_report: list[dict[str, Any]] = []
    pdf_extracted_count = 0
    blocked_doc_count = 0
    appraisal_doc_idx = 0

    for doc_entry in raw_docs:
        if not isinstance(doc_entry, dict) or not _is_appraisal_doc(doc_entry):
            continue
        pdf_path = _resolve_doc_path(doc_entry, safe_case)
        if pdf_path is None or not pdf_path.exists():
            continue

        appraisal_doc_idx += 1
        doc_filename = str(doc_entry.get("filename") or pdf_path.name)
        items, report = _extract_pdf_photos(
            pdf_path=pdf_path,
            doc_idx=appraisal_doc_idx,
            doc_filename=doc_filename,
            appraisal_dir=appraisal_dir,
            safe_case=safe_case,
            prop_dong_ri=prop_dong_ri,
            prop_jibuns=prop_jibuns,
            force_refresh=force_refresh,
        )
        candidates.extend(items)
        pdf_extracted_count += len(items)
        blocked_doc_count += int(report.get("blocked_doc_count") or 0)
        pdf_report.append(report)

    # 3. Visual deduplication (dHash 64-bit after border trim, Hamming <= 5)
    deduped, dedup_removed, dedup_details = _deduplicate_candidates(candidates)

    # 4. Clean category split: scene_photos, map_photos, other_photos, primary_photos
    scene_raw: list[dict[str, Any]] = []
    map_raw: list[dict[str, Any]] = []
    other_raw: list[dict[str, Any]] = []

    for it in deduped:
        if it.get("is_other_symbol"):
            other_raw.append(it)
            continue
        cat = it.get("category")
        if cat == "위치·지적도":
            map_raw.append(it)
        elif cat == "현장사진" or it.get("is_onbid_origin"):
            scene_raw.append(it)

    scene_raw.sort(key=_sort_key)
    map_raw.sort(key=_sort_key)
    other_raw.sort(key=_sort_key)

    # Materialize 2-tier lightweight web & thumb JPEGs for kept items (rewrite on v2 cache rebuild)
    kept_items = scene_raw + map_raw + other_raw
    for it in kept_items:
        _materialize_kept_photo(it, overwrite=True)
    # Free temporary raw bytes on any unkept items
    for it in deduped:
        it.pop("_raw_bytes", None)
        it.pop("_main_path", None)
        it.pop("_thumb_path", None)
        it.pop("_legacy_url", None)

    scene_serialized = [_serialize_photo(it) for it in scene_raw]
    map_serialized = [_serialize_photo(it) for it in map_raw]
    other_serialized = [_serialize_photo(it) for it in other_raw]
    primary_serialized = scene_serialized + map_serialized

    result = {
        "case_number": case_number,
        "scene_photos": scene_serialized,
        "map_photos": map_serialized,
        "primary_photos": primary_serialized,
        "other_photos": other_serialized,
        "blocked_doc_count": blocked_doc_count,
        "dedup_removed": dedup_removed,
        "dedup_details": dedup_details,
        "pdf_extracted_count": pdf_extracted_count,
        "pdf_report": pdf_report,
    }
    try:
        appraisal_dir.mkdir(parents=True, exist_ok=True)
        gallery_cache_file.write_text(
            json.dumps({**result, "_sig": sig_str}, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception:
        pass
    return result
