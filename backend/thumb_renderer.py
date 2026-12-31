"""Property Thumbnail Resolver & VWorld Satellite + Cadastral Parcel Renderer.

Priority order for get_or_render_property_thumb(prop, vworld_key):
1. Real local site photo from prop["photos"] (>1KB valid image) -> immediate return.
2. Disk-cached satellite+cadastral thumbnail at data/thumbs/prop_{id}.jpg (>1KB).
3. Live rendered 240x168 JPEG combining VWorld Satellite WMTS (z=17) + VWorld LP_PA_CBND_BUBUN
   WMS cadastral boundaries + crisp red-white location pin + subtle bottom-left '위성·지적도' pill.
4. One-time VWorld geocoding if coordinates are missing (persists lat/lng/pnu back to SQLite).
5. Compact 240x168 Pillow fallback card showing property type & region (never 404!).
"""

from __future__ import annotations

import io
import json
import logging
import math
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import requests
from PIL import Image, ImageDraw, ImageFont

from backend.config import APP_ROOT, DATA_DIR, DB_PATH, DOCS_DIR, PHOTOS_DIR
from backend.database import get_setting
from backend.gov_apis import fetch_vworld_geocode_and_pnu

logger = logging.getLogger(__name__)

THUMBS_DIR: Path = DATA_DIR / "thumbs"
COURT_DOCS_DIR: Path = DATA_DIR / "court_docs"
ONBID_DOCS_DIR: Path = DATA_DIR / "onbid_docs"
UPLOADS_DIR: Path = DATA_DIR / "uploads"

THUMB_W = 240
THUMB_H = 168
WMTS_ZOOM = 17
_TILE_SIZE = 256
_ORIGIN_SHIFT = 20037508.342789244
_TIMEOUT = 8
_HEADERS = {"User-Agent": "AuctionSignalLocalApp/1.0"}


def _resolve_vworld_key(vworld_key: str = "") -> str:
    k = (vworld_key or "").strip()
    if k:
        return k
    env_k = (os.getenv("VWORLD_API_KEY", "") or "").strip()
    if env_k:
        return env_k
    try:
        return (get_setting("vworld_api_key", "") or "").strip()
    except Exception:
        return ""


def _is_valid_korea_coord(lat: float, lng: float) -> bool:
    return 32.0 < lat < 39.5 and 124.0 < lng < 132.5


def _load_korean_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        ["C:/Windows/Fonts/malgunbd.ttf", "C:/Windows/Fonts/malgun.ttf"]
        if bold
        else ["C:/Windows/Fonts/malgun.ttf", "C:/Windows/Fonts/malgunbd.ttf"]
    )
    for fp in candidates:
        if os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _parse_photos_list(raw_photos: Any) -> list[str]:
    if isinstance(raw_photos, list):
        return [str(x).strip() for x in raw_photos if str(x).strip()]
    if isinstance(raw_photos, str) and raw_photos.strip():
        try:
            parsed = json.loads(raw_photos)
            if isinstance(parsed, list):
                return [str(x).strip() for x in parsed if str(x).strip()]
        except json.JSONDecodeError:
            return [raw_photos.strip()]
    return []


def _resolve_local_photo_path(photo_ref: str) -> Path | None:
    """Map /court-docs/..., /media/photos/..., /photos/..., /uploads/... or absolute path under data/ to a local Path."""
    ref = unquote((photo_ref or "").strip()).split("?", 1)[0]
    if not ref or ref.startswith(("http://", "https://", "data:")):
        return None

    candidate: Path | None = None
    if ref.startswith("/court-docs/"):
        candidate = COURT_DOCS_DIR / ref[len("/court-docs/") :].lstrip("/")
    elif ref.startswith("/media/photos/"):
        candidate = PHOTOS_DIR / ref[len("/media/photos/") :].lstrip("/")
    elif ref.startswith("/photos/"):
        candidate = PHOTOS_DIR / ref[len("/photos/") :].lstrip("/")
    elif ref.startswith("/media/docs/"):
        candidate = DOCS_DIR / ref[len("/media/docs/") :].lstrip("/")
    elif ref.startswith("/media/onbid_docs/"):
        candidate = ONBID_DOCS_DIR / ref[len("/media/onbid_docs/") :].lstrip("/")
    elif ref.startswith("/uploads/"):
        candidate = UPLOADS_DIR / ref[len("/uploads/") :].lstrip("/")
        if not candidate.exists():
            candidate = APP_ROOT / "uploads" / ref[len("/uploads/") :].lstrip("/")
    else:
        p = Path(ref)
        if p.is_absolute():
            candidate = p
        else:
            candidate = DATA_DIR / ref.lstrip("/")

    if candidate is None:
        return None

    try:
        resolved = candidate.resolve()
        data_root = DATA_DIR.resolve()
        app_root = APP_ROOT.resolve()
        # Ensure resolved path stays within data/ or app root
        if not (str(resolved).startswith(str(data_root)) or str(resolved).startswith(str(app_root))):
            return None
        if resolved.is_file() and resolved.stat().st_size > 1024:
            return resolved
    except OSError:
        return None
    return None


def _read_local_photo_as_jpeg(path: Path) -> bytes | None:
    try:
        raw = path.read_bytes()
        if len(raw) <= 1024:
            return None
        # Fast path: valid JPEG bytes directly
        if raw[:3] == b"\xff\xd8\xff":
            return raw
        # Convert PNG / WEBP / BMP cleanly to JPEG
        with Image.open(io.BytesIO(raw)) as img:
            rgb = img.convert("RGB")
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=85, optimize=True)
            data = buf.getvalue()
            return data if len(data) > 1024 else None
    except Exception:
        return None


def invalidate_property_thumb(prop_id: int | str) -> bool:
    """Remove cached satellite/cadastral fallback thumbnail so real site photo takes effect immediately."""
    try:
        p = THUMBS_DIR / f"prop_{int(prop_id)}.jpg"
        if p.exists():
            p.unlink()
            return True
    except Exception:
        pass
    return False


def _latlng_to_global_pixel(lat: float, lng: float, zoom: int) -> tuple[float, float]:
    n = float(2**zoom)
    world_px = _TILE_SIZE * n
    x_px = (lng + 180.0) / 360.0 * world_px
    lat_rad = math.radians(max(-85.0511, min(85.0511, lat)))
    y_px = (1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * world_px
    return x_px, y_px


def _global_pixel_to_3857(x_px: float, y_px: float, zoom: int) -> tuple[float, float]:
    world_px = _TILE_SIZE * float(2**zoom)
    mx = (x_px / world_px) * (2.0 * _ORIGIN_SHIFT) - _ORIGIN_SHIFT
    my = _ORIGIN_SHIFT - (y_px / world_px) * (2.0 * _ORIGIN_SHIFT)
    return mx, my


def _fetch_wmts_tile(tx: int, ty: int, zoom: int, vworld_key: str) -> Image.Image | None:
    url = f"https://api.vworld.kr/req/wmts/1.0.0/{vworld_key}/Satellite/{zoom}/{ty}/{tx}.jpeg"
    try:
        resp = requests.get(url, headers=_HEADERS, timeout=_TIMEOUT)
        if resp.status_code == 200 and len(resp.content) > 500:
            return Image.open(io.BytesIO(resp.content)).convert("RGBA")
    except Exception:
        pass
    return None


def _fetch_cadastral_wms(
    minx: float,
    miny: float,
    maxx: float,
    maxy: float,
    width: int,
    height: int,
    vworld_key: str,
) -> Image.Image | None:
    try:
        resp = requests.get(
            "https://api.vworld.kr/req/wms",
            params={
                "service": "WMS",
                "request": "GetMap",
                "version": "1.3.0",
                "layers": "lp_pa_cbnd_bubun",
                "styles": "lp_pa_cbnd_bubun",
                "crs": "EPSG:3857",
                "bbox": f"{minx:.4f},{miny:.4f},{maxx:.4f},{maxy:.4f}",
                "width": str(width),
                "height": str(height),
                "format": "image/png",
                "transparent": "TRUE",
                "key": vworld_key,
                "domain": "localhost",
            },
            headers=_HEADERS,
            timeout=_TIMEOUT,
        )
        ct = (resp.headers.get("content-type") or "").lower()
        if resp.status_code == 200 and "image" in ct and len(resp.content) > 200:
            return Image.open(io.BytesIO(resp.content)).convert("RGBA")
    except Exception:
        pass
    return None


def _draw_location_pin(canvas: Image.Image, cx: int, cy: int) -> None:
    """Draw a crisp antialiased red-white teardrop pin pointing exactly at (cx, cy)."""
    scale = 2
    ow, oh = canvas.size
    overlay = Image.new("RGBA", (ow * scale, oh * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    sx, sy = cx * scale, cy * scale
    r = 10 * scale
    head_cy = sy - 16 * scale

    # Soft ground shadow
    draw.ellipse(
        [sx - 7 * scale, sy - 2 * scale, sx + 7 * scale, sy + 3 * scale],
        fill=(0, 0, 0, 110),
    )
    # White outer teardrop silhouette
    draw.polygon(
        [
            (sx, sy),
            (sx - int(r * 0.92), head_cy + int(r * 0.45)),
            (sx + int(r * 0.92), head_cy + int(r * 0.45)),
        ],
        fill=(255, 255, 255, 255),
    )
    draw.ellipse(
        [sx - r - 2 * scale, head_cy - r - 2 * scale, sx + r + 2 * scale, head_cy + r + 2 * scale],
        fill=(255, 255, 255, 255),
    )
    # Crisp crimson-red fill
    ir = r - 1 * scale
    draw.polygon(
        [
            (sx, sy - 2 * scale),
            (sx - int(ir * 0.85), head_cy + int(ir * 0.35)),
            (sx + int(ir * 0.85), head_cy + int(ir * 0.35)),
        ],
        fill=(225, 29, 72, 255),
    )
    draw.ellipse(
        [sx - ir, head_cy - ir, sx + ir, head_cy + ir],
        fill=(225, 29, 72, 255),
    )
    # Inner white bullseye dot
    dr = 4 * scale
    draw.ellipse(
        [sx - dr, head_cy - dr, sx + dr, head_cy + dr],
        fill=(255, 255, 255, 255),
    )

    down = overlay.resize((ow, oh), Image.Resampling.LANCZOS)
    canvas.alpha_composite(down)


def _draw_pill_label(canvas: Image.Image, text: str = "위성·지적도") -> None:
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font = _load_korean_font(11, bold=True)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]

    pad_x, pad_y = 7, 4
    x0 = 7
    y1 = canvas.size[1] - 7
    y0 = y1 - th - pad_y * 2
    x1 = x0 + tw + pad_x * 2

    draw.rounded_rectangle(
        [x0, y0, x1, y1],
        radius=6,
        fill=(15, 23, 42, 188),
        outline=(255, 255, 255, 95),
        width=1,
    )
    draw.text((x0 + pad_x, y0 + pad_y - 1), text, font=font, fill=(248, 250, 252, 255))
    canvas.alpha_composite(overlay)


def _render_satellite_cadastral_jpeg(lat: float, lng: float, vworld_key: str) -> bytes | None:
    """Fetch VWorld Satellite WMTS (z=17) + LP_PA_CBND_BUBUN WMS overlay and render a crisp 240x168 JPEG."""
    px, py = _latlng_to_global_pixel(lat, lng, WMTS_ZOOM)
    left_px = px - THUMB_W / 2.0
    top_px = py - THUMB_H / 2.0
    right_px = left_px + THUMB_W
    bottom_px = top_px + THUMB_H

    tx_min = int(math.floor(left_px / _TILE_SIZE))
    tx_max = int(math.floor((right_px - 1) / _TILE_SIZE))
    ty_min = int(math.floor(top_px / _TILE_SIZE))
    ty_max = int(math.floor((bottom_px - 1) / _TILE_SIZE))

    # Exact EPSG:3857 bbox matching the 240x168 pixel crop
    minx, maxy = _global_pixel_to_3857(left_px, top_px, WMTS_ZOOM)
    maxx, miny = _global_pixel_to_3857(right_px, bottom_px, WMTS_ZOOM)

    tile_coords = [(tx, ty) for tx in range(tx_min, tx_max + 1) for ty in range(ty_min, ty_max + 1)]

    with ThreadPoolExecutor(max_workers=min(5, len(tile_coords) + 1)) as pool:
        tile_futs = {(tx, ty): pool.submit(_fetch_wmts_tile, tx, ty, WMTS_ZOOM, vworld_key) for tx, ty in tile_coords}
        wms_fut = pool.submit(_fetch_cadastral_wms, minx, miny, maxx, maxy, THUMB_W, THUMB_H, vworld_key)

        tiles: dict[tuple[int, int], Image.Image] = {}
        for coord, fut in tile_futs.items():
            img = fut.result()
            if img is not None:
                tiles[coord] = img
        wms_img = wms_fut.result()

    if not tiles:
        return None

    stitch_w = (tx_max - tx_min + 1) * _TILE_SIZE
    stitch_h = (ty_max - ty_min + 1) * _TILE_SIZE
    stitched = Image.new("RGBA", (stitch_w, stitch_h), (24, 34, 48, 255))
    for (tx, ty), img in tiles.items():
        stitched.paste(img, ((tx - tx_min) * _TILE_SIZE, (ty - ty_min) * _TILE_SIZE))

    crop_x = int(round(left_px - tx_min * _TILE_SIZE))
    crop_y = int(round(top_px - ty_min * _TILE_SIZE))
    canvas = stitched.crop((crop_x, crop_y, crop_x + THUMB_W, crop_y + THUMB_H)).convert("RGBA")

    if wms_img is not None:
        if wms_img.size != (THUMB_W, THUMB_H):
            wms_img = wms_img.resize((THUMB_W, THUMB_H), Image.Resampling.BILINEAR)
        canvas.alpha_composite(wms_img)

    # Pin dead-center on exact (lat, lng)
    _draw_location_pin(canvas, THUMB_W // 2, THUMB_H // 2)
    _draw_pill_label(canvas, "위성·지적도" if wms_img is not None else "위성지도")

    buf = io.BytesIO()
    canvas.convert("RGB").save(buf, format="JPEG", quality=86, optimize=True)
    return buf.getvalue()


def _render_fallback_card_jpeg(prop: dict[str, Any]) -> bytes:
    """Render a sleek 240x168 fallback card when neither real photos nor coordinates are available."""
    img = Image.new("RGB", (THUMB_W, THUMB_H), (22, 33, 52))
    draw = ImageDraw.Draw(img)

    # Subtle vertical slate gradient
    for y in range(THUMB_H):
        t = y / max(1, THUMB_H - 1)
        r = int(20 + 16 * t)
        g = int(31 + 22 * t)
        b = int(50 + 30 * t)
        draw.line([(0, y), (THUMB_W, y)], fill=(r, g, b))

    # Subtle blueprint grid lines
    for gx in range(24, THUMB_W, 24):
        draw.line([(gx, 0), (gx, THUMB_H)], fill=(42, 58, 84))
    for gy in range(24, THUMB_H, 24):
        draw.line([(0, gy), (THUMB_W, gy)], fill=(42, 58, 84))

    ptype = str(prop.get("property_type") or "부동산").strip()[:12]
    region = str(prop.get("region") or "").strip()[:10]
    source = str(prop.get("source") or "").strip()[:10]
    case_no = str(prop.get("case_number") or "").strip()[:22]

    font_badge = _load_korean_font(12, bold=True)
    font_main = _load_korean_font(17, bold=True)
    font_sub = _load_korean_font(11, bold=False)

    # Top-left source badge
    badge_txt = source or "경공매"
    bb = draw.textbbox((0, 0), badge_txt, font=font_badge)
    bw = bb[2] - bb[0]
    draw.rounded_rectangle([12, 12, 12 + bw + 14, 34], radius=6, fill=(37, 99, 235))
    draw.text((19, 15), badge_txt, font=font_badge, fill=(255, 255, 255))

    # Center property type & region
    center_title = f"{region} · {ptype}" if region else ptype
    tb = draw.textbbox((0, 0), center_title, font=font_main)
    tw = tb[2] - tb[0]
    draw.text(((THUMB_W - tw) // 2, 68), center_title, font=font_main, fill=(241, 245, 249))

    if case_no:
        cb = draw.textbbox((0, 0), case_no, font=font_sub)
        cw = cb[2] - cb[0]
        draw.text(((THUMB_W - cw) // 2, 98), case_no, font=font_sub, fill=(148, 163, 184))

    footer_txt = "위치 확인 전 · 공고 원문 참조"
    fb = draw.textbbox((0, 0), footer_txt, font=font_sub)
    fw = fb[2] - fb[0]
    draw.text(((THUMB_W - fw) // 2, 138), footer_txt, font=font_sub, fill=(100, 116, 139))

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85, optimize=True)
    return buf.getvalue()


def _save_geocoded_coords_to_db(prop_id: Any, lat: float, lng: float, pnu: str = "", db_path: Path | None = None) -> None:
    if not prop_id:
        return
    try:
        pid = int(prop_id)
    except (TypeError, ValueError):
        return
    target = str(db_path or DB_PATH)
    try:
        conn = sqlite3.connect(target)
        try:
            if pnu and len(pnu) == 19 and pnu.isdigit():
                conn.execute(
                    "UPDATE properties SET lat = ?, lng = ?, coord_verified = 1, pnu = CASE WHEN pnu = '' OR pnu IS NULL THEN ? ELSE pnu END WHERE id = ?",
                    (lat, lng, pnu, pid),
                )
            else:
                conn.execute(
                    "UPDATE properties SET lat = ?, lng = ?, coord_verified = 1 WHERE id = ?",
                    (lat, lng, pid),
                )
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:
        logger.debug("Failed to persist geocoded coords for prop_id=%s: %s", prop_id, exc)


def _is_plausible_geocode_address(address: str) -> bool:
    addr = (address or "").strip()
    if len(addr) < 6:
        return False
    if any(bad in addr for bad in ("관할 (", "파산관재인", "법률사무소", "변호사", "법무사", "사용본거지", "선적항")):
        return False
    return any(ch.isdigit() for ch in addr)


def get_or_render_property_thumb(
    prop: dict[str, Any],
    vworld_key: str = "",
    *,
    db_path: Path | None = None,
) -> tuple[bytes, str]:
    """Return (jpeg_bytes, 'image/jpeg') for a property card thumbnail.

    1. Real local photo from prop['photos'] (>1KB) -> immediate return.
    2. Disk cache data/thumbs/prop_{id}.jpg (>1KB) -> immediate return.
    3. VWorld Satellite WMTS (z=17) + LP_PA_CBND_BUBUN WMS cadastral overlay + pin + pill -> cached to disk.
    4. One-time geocode if coords missing (saved back to DB) -> render.
    5. Clean 240x168 Pillow fallback card (never 404).
    """
    # 1. Check real local site photos first
    for ref in _parse_photos_list(prop.get("photos")):
        local_path = _resolve_local_photo_path(ref)
        if local_path is not None:
            img_bytes = _read_local_photo_as_jpeg(local_path)
            if img_bytes:
                return (img_bytes, "image/jpeg")

    prop_id = prop.get("id")
    cache_path: Path | None = None
    if prop_id is not None:
        try:
            THUMBS_DIR.mkdir(parents=True, exist_ok=True)
            cache_path = THUMBS_DIR / f"prop_{int(prop_id)}.jpg"
            if cache_path.is_file() and cache_path.stat().st_size > 1024:
                return (cache_path.read_bytes(), "image/jpeg")
        except Exception:
            cache_path = None

    key = _resolve_vworld_key(vworld_key)
    try:
        lat = float(prop.get("lat") or 0.0)
        lng = float(prop.get("lng") or 0.0)
    except (TypeError, ValueError):
        lat, lng = 0.0, 0.0

    # 3. Try one-time geocode if coordinates are missing/invalid
    if not _is_valid_korea_coord(lat, lng) and key:
        address = str(prop.get("address") or "").strip()
        if _is_plausible_geocode_address(address):
            geo = fetch_vworld_geocode_and_pnu(address, key)
            if geo.get("ok"):
                try:
                    glat = float(geo.get("lat") or 0.0)
                    glng = float(geo.get("lng") or 0.0)
                except (TypeError, ValueError):
                    glat, glng = 0.0, 0.0
                if _is_valid_korea_coord(glat, glng):
                    lat, lng = glat, glng
                    _save_geocoded_coords_to_db(prop_id, lat, lng, str(geo.get("pnu") or ""), db_path=db_path)

    # 4. Render crisp 240x168 VWorld Satellite + Cadastral JPEG
    if _is_valid_korea_coord(lat, lng) and key:
        rendered = _render_satellite_cadastral_jpeg(lat, lng, key)
        if rendered and len(rendered) > 1024:
            if cache_path is not None:
                try:
                    cache_path.write_bytes(rendered)
                except Exception:
                    pass
            return (rendered, "image/jpeg")

    # 5. Clean compact fallback card (never broken 404)
    fallback = _render_fallback_card_jpeg(prop)
    # Only cache fallback to disk if property genuinely has no coordinates (not on transient network error)
    if cache_path is not None and not _is_valid_korea_coord(lat, lng):
        try:
            cache_path.write_bytes(fallback)
        except Exception:
            pass
    return (fallback, "image/jpeg")
