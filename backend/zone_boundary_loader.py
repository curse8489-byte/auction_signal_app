"""Official UD602 Redevelopment Zone Boundary Loader & SQLite Spatial Index.

Scans `APP_ROOT / "구역경계_투입함"` recursively for `.zip` (including nested
`.zip` archives), `.shp`, and `.geojson`/`.json` files, reprojects projected
coordinates (e.g. `EPSG:5186` Korea 2000 / Central Belt 2010) to `EPSG:4326`
via `pyproj`, detects `.dbf` encoding (`cp949` / `euc-kr` / `utf-8`) without
mojibake, computes full and simplified geometries + bounding boxes, and persists
everything into `APP_ROOT / "data" / "ud602_zones.sqlite"`.
"""
from __future__ import annotations

from contextlib import closing
import hashlib
import io
import json
import logging
import math
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any
import zipfile

from backend.config import APP_ROOT, DATA_DIR
from backend.vector_zones import point_in_geojson_geometry

logger = logging.getLogger(__name__)

ZONE_DROPBOX_DIR: Path = APP_ROOT / "구역경계_투입함"
UD602_DB_PATH: Path = DATA_DIR / "ud602_zones.sqlite"

_README_NAME = "README_넣는법.txt"
_README_CONTENT = """[구역경계 투입함 사용 안내]

1. 국토교통부/지자체 정비구역(LSMD_CONT_UD602) 또는 공공데이터포털에서
   다운로드한 공식 구역 경계 파일을 이 폴더(구역경계_투입함)에 그대로 넣어주세요.

2. 지원 파일 형식:
   - .zip (중첩 .zip 포함, 내부 .shp/.dbf/.shx/.prj/.cpg 또는 .geojson 자동 인식)
   - .shp (+ .dbf / .shx / .prj 세트)
   - .geojson / .json

3. 반영 방법:
   - 파일을 넣은 뒤 지도 화면을 이동하거나 새로고침하면
     SQLite 공간 인덱스가 자동 동기화되어 지도에 즉시 표시됩니다.
"""

_SUPPORTED_EXTS = {".zip", ".shp", ".geojson", ".json"}
_SYNC_LOCK = threading.Lock()
_TRANSFORMER_CACHE: dict[str, Any] = {}
_LAST_SIG_LOCK = threading.Lock()
_LAST_VERIFIED_SIG: str = ""

_REGION_RULES: tuple[tuple[str, str], ...] = (
    ("강원특별자치도", "강원"),
    ("전북특별자치도", "전북"),
    ("전남광주통합특별시", "전남"),
    ("서울특별시", "서울"),
    ("인천광역시", "인천"),
    ("부산광역시", "부산"),
    ("대구광역시", "대구"),
    ("대전광역시", "대전"),
    ("울산광역시", "울산"),
    ("광주광역시", "광주"),
    ("세종특별자치시", "세종"),
    ("제주특별자치도", "제주"),
    ("경기도", "경기"),
    ("충청북도", "충북"),
    ("충청남도", "충남"),
    ("전라북도", "전북"),
    ("전라남도", "전남"),
    ("경상북도", "경북"),
    ("경상남도", "경남"),
    ("서울", "서울"),
    ("경기", "경기"),
    ("인천", "인천"),
    ("부산", "부산"),
    ("대구", "대구"),
    ("대전", "대전"),
    ("울산", "울산"),
    ("세종", "세종"),
    ("강원", "강원"),
    ("충북", "충북"),
    ("충남", "충남"),
    ("전북", "전북"),
    ("전남", "전남"),
    ("경북", "경북"),
    ("경남", "경남"),
    ("제주", "제주"),
    ("광주", "광주"),
)

_SGG_DISTRICT_MAP: dict[str, str] = {
    "11110": "종로구",
    "11140": "중구",
    "11170": "용산구",
    "11200": "성동구",
    "11215": "광진구",
    "11230": "동대문구",
    "11260": "중랑구",
    "11290": "성북구",
    "11305": "강북구",
    "11320": "도봉구",
    "11350": "노원구",
    "11380": "은평구",
    "11410": "서대문구",
    "11440": "마포구",
    "11470": "양천구",
    "11500": "강서구",
    "11530": "구로구",
    "11545": "금천구",
    "11560": "영등포구",
    "11590": "동작구",
    "11620": "관악구",
    "11650": "서초구",
    "11680": "강남구",
    "11710": "송파구",
    "11740": "강동구",
}


def ensure_zone_dropbox() -> Path:
    """Ensure `구역경계_투입함/` and `README_넣는법.txt` exist."""
    ZONE_DROPBOX_DIR.mkdir(parents=True, exist_ok=True)
    readme_path = ZONE_DROPBOX_DIR / _README_NAME
    if not readme_path.exists():
        readme_path.write_text(_README_CONTENT, encoding="utf-8")
    return ZONE_DROPBOX_DIR


try:
    ensure_zone_dropbox()
except Exception:
    pass


def _extract_region_from_name(source_name: str) -> str:
    text = str(source_name or "")
    for token, canonical in _REGION_RULES:
        if token in text:
            return canonical
    return "기타"


def _connect_db() -> sqlite3.Connection:
    UD602_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(UD602_DB_PATH), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ud602_zones (
            id TEXT PRIMARY KEY,
            region TEXT NOT NULL,
            district TEXT NOT NULL DEFAULT '',
            sgg_code TEXT NOT NULL DEFAULT '',
            mnum TEXT NOT NULL DEFAULT '',
            name TEXT NOT NULL,
            project_type TEXT NOT NULL,
            category TEXT NOT NULL,
            stage TEXT NOT NULL DEFAULT '',
            ntf_date TEXT NOT NULL DEFAULT '',
            min_lat REAL NOT NULL,
            max_lat REAL NOT NULL,
            min_lng REAL NOT NULL,
            max_lng REAL NOT NULL,
            centroid_lat REAL NOT NULL,
            centroid_lng REAL NOT NULL,
            geom_json TEXT NOT NULL,
            geom_simple_json TEXT NOT NULL,
            source_file TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_ud602_bbox ON ud602_zones (min_lat, max_lat, min_lng, max_lng)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_ud602_region ON ud602_zones (region)"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    conn.commit()


def _compute_dropbox_signature(dropbox_dir: Path) -> tuple[str, list[Path]]:
    files: list[Path] = []
    if dropbox_dir.exists():
        for p in sorted(dropbox_dir.rglob("*"), key=lambda x: str(x).lower()):
            if (
                p.is_file()
                and not p.name.startswith(".")
                and p.suffix.lower() in _SUPPORTED_EXTS
            ):
                files.append(p)
    h = hashlib.sha256()
    for p in files:
        try:
            st = p.stat()
            rel = str(p.relative_to(dropbox_dir)).replace("\\", "/")
            h.update(f"{rel}|{st.st_mtime_ns}|{st.st_size}\n".encode("utf-8"))
        except OSError:
            continue
    return h.hexdigest(), files


def _get_transformer(src_crs: Any) -> Any | None:
    try:
        from pyproj import Transformer
    except ImportError:
        return None
    cache_key = str(src_crs)
    cached = _TRANSFORMER_CACHE.get(cache_key)
    if cached is not None:
        return cached
    transformer = Transformer.from_crs(src_crs, "EPSG:4326", always_xy=True)
    _TRANSFORMER_CACHE[cache_key] = transformer
    return transformer


def _parse_prj_crs(prj_text: str | None) -> Any:
    if not prj_text or not prj_text.strip():
        return "EPSG:5186"
    try:
        from pyproj import CRS

        crs = CRS.from_wkt(prj_text.strip())
        epsg = crs.to_epsg()
        if epsg:
            return f"EPSG:{epsg}"
        return crs
    except Exception:
        return "EPSG:5186"


def _extract_epsg_from_crs_obj(crs_obj: Any) -> str | None:
    if not isinstance(crs_obj, dict):
        return None
    props = crs_obj.get("properties")
    if not isinstance(props, dict):
        return None
    name = str(props.get("name") or "").strip()
    if not name:
        return None
    m = re.search(r"EPSG(?:::+|/)(\d{4,6})", name, re.IGNORECASE)
    if m:
        return f"EPSG:{m.group(1)}"
    if "CRS84" in name.upper():
        return "EPSG:4326"
    return None


def _iter_ring_points(geometry: dict[str, Any]) -> list[tuple[float, float]]:
    gtype = geometry.get("type")
    coords = geometry.get("coordinates")
    pts: list[tuple[float, float]] = []
    if not isinstance(coords, list):
        return pts
    if gtype == "Polygon":
        rings = coords
    elif gtype == "MultiPolygon":
        rings = [ring for poly in coords if isinstance(poly, list) for ring in poly]
    else:
        return pts
    for ring in rings:
        if not isinstance(ring, list):
            continue
        for pt in ring:
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                try:
                    pts.append((float(pt[0]), float(pt[1])))
                except (TypeError, ValueError):
                    continue
    return pts


def _looks_projected(pts: list[tuple[float, float]]) -> bool:
    for x, y in pts:
        if abs(x) > 180.0 or abs(y) > 90.0:
            return True
    return False


def _transform_ring_batch(ring: list[Any], transformer: Any) -> list[list[float]] | None:
    xs: list[float] = []
    ys: list[float] = []
    for pt in ring:
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            continue
        try:
            x = float(pt[0])
            y = float(pt[1])
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(x) and math.isfinite(y)):
            continue
        xs.append(x)
        ys.append(y)
    if len(xs) < 3:
        return None
    lngs, lats = transformer.transform(xs, ys)
    out: list[list[float]] = []
    for lng, lat in zip(lngs, lats):
        flng = float(lng)
        flat = float(lat)
        if not (math.isfinite(flng) and math.isfinite(flat)):
            continue
        if not (-180.0 <= flng <= 180.0 and -90.0 <= flat <= 90.0):
            return None
        out.append([round(flng, 6), round(flat, 6)])
    if len(out) < 3:
        return None
    if out[0] != out[-1]:
        out.append(list(out[0]))
    return out


def _normalize_ring_wgs84(ring: list[Any]) -> list[list[float]] | None:
    out: list[list[float]] = []
    for pt in ring:
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            continue
        try:
            lng = float(pt[0])
            lat = float(pt[1])
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(lng) and math.isfinite(lat)):
            continue
        if not (-180.0 <= lng <= 180.0 and -90.0 <= lat <= 90.0):
            return None
        out.append([round(lng, 6), round(lat, 6)])
    if len(out) < 3:
        return None
    if out[0] != out[-1]:
        out.append(list(out[0]))
    return out


def _normalize_wgs84_geometry(
    geometry: dict[str, Any] | None,
    src_crs: Any = "EPSG:5186",
) -> dict[str, Any] | None:
    if not isinstance(geometry, dict):
        return None
    gtype = geometry.get("type")
    coords = geometry.get("coordinates")
    if gtype not in ("Polygon", "MultiPolygon") or not isinstance(coords, list):
        return None

    pts = _iter_ring_points(geometry)
    if len(pts) < 3:
        return None

    needs_reproj = _looks_projected(pts)
    transformer = _get_transformer(src_crs or "EPSG:5186") if needs_reproj else None
    if needs_reproj and transformer is None:
        return None

    def _conv_ring(ring: list[Any]) -> list[list[float]] | None:
        if needs_reproj:
            return _transform_ring_batch(ring, transformer)
        return _normalize_ring_wgs84(ring)

    if gtype == "Polygon":
        new_rings: list[list[list[float]]] = []
        for ring in coords:
            if not isinstance(ring, list):
                continue
            nr = _conv_ring(ring)
            if nr is None:
                if not new_rings:
                    return None
                continue
            new_rings.append(nr)
        if not new_rings:
            return None
        return {"type": "Polygon", "coordinates": new_rings}

    new_polys: list[list[list[list[float]]]] = []
    for poly in coords:
        if not isinstance(poly, list):
            continue
        new_rings = []
        for ring in poly:
            if not isinstance(ring, list):
                continue
            nr = _conv_ring(ring)
            if nr is None:
                if not new_rings:
                    new_rings = []
                    break
                continue
            new_rings.append(nr)
        if new_rings:
            new_polys.append(new_rings)
    if not new_polys:
        return None
    return {"type": "MultiPolygon", "coordinates": new_polys}


def _simplify_ring(ring: list[list[float]], threshold: int = 40) -> list[list[float]]:
    if len(ring) <= threshold:
        return ring
    step = max(2, math.ceil(len(ring) / threshold))
    sampled = ring[::step]
    if len(sampled) < 3:
        sampled = ring[:3]
    if sampled[0] != sampled[-1]:
        sampled.append(list(sampled[0]))
    return sampled


def _simplify_geometry(geom: dict[str, Any], threshold: int = 40) -> dict[str, Any]:
    gtype = geom.get("type")
    coords = geom.get("coordinates") or []
    if gtype == "Polygon":
        return {
            "type": "Polygon",
            "coordinates": [_simplify_ring(r, threshold) for r in coords],
        }
    if gtype == "MultiPolygon":
        return {
            "type": "MultiPolygon",
            "coordinates": [
                [_simplify_ring(r, threshold) for r in poly] for poly in coords
            ],
        }
    return geom


def _geometry_bounds_and_centroid(
    geom: dict[str, Any],
) -> tuple[float, float, float, float, float, float] | None:
    gtype = geom.get("type")
    coords = geom.get("coordinates") or []
    min_lng = float("inf")
    max_lng = float("-inf")
    min_lat = float("inf")
    max_lat = float("-inf")

    best_area = -1.0
    best_center: tuple[float, float] | None = None

    def _scan_poly(poly_rings: list[list[list[float]]]) -> None:
        nonlocal min_lng, max_lng, min_lat, max_lat, best_area, best_center
        if not poly_rings:
            return
        outer = poly_rings[0]
        if not outer:
            return
        oxs = [pt[0] for pt in outer]
        oys = [pt[1] for pt in outer]
        lo_x, hi_x = min(oxs), max(oxs)
        lo_y, hi_y = min(oys), max(oys)
        area = (hi_x - lo_x) * (hi_y - lo_y)
        if area > best_area:
            best_area = area
            best_center = ((lo_y + hi_y) / 2.0, (lo_x + hi_x) / 2.0)
        for ring in poly_rings:
            for pt in ring:
                x, y = pt[0], pt[1]
                if x < min_lng:
                    min_lng = x
                if x > max_lng:
                    max_lng = x
                if y < min_lat:
                    min_lat = y
                if y > max_lat:
                    max_lat = y

    if gtype == "Polygon":
        _scan_poly(coords)
    elif gtype == "MultiPolygon":
        for poly in coords:
            _scan_poly(poly)

    if best_center is None or not math.isfinite(min_lat):
        return None
    return (
        round(min_lat, 6),
        round(max_lat, 6),
        round(min_lng, 6),
        round(max_lng, 6),
        round(best_center[0], 6),
        round(best_center[1], 6),
    )


def _clean_ntf_date(raw_val: Any) -> str:
    text = str(raw_val or "").strip()
    if text.endswith(".0"):
        text = text[:-2]
    digits = re.sub(r"[^0-9]", "", text)
    if len(digits) == 8:
        return digits
    return text if text and text.lower() not in ("none", "null", "nan") else ""


def _clean_sgg_oid(raw_val: Any) -> str:
    if raw_val is None:
        return ""
    text = str(raw_val).strip()
    if not text or text.lower() in ("none", "null", "nan"):
        return ""
    if text.endswith(".0"):
        text = text[:-2]
    return text


def _build_zone_row(
    geometry: dict[str, Any] | None,
    props: dict[str, Any],
    region: str,
    idx: int,
    source_file: str,
    src_crs: Any = "EPSG:5186",
) -> dict[str, Any] | None:
    norm_geom = _normalize_wgs84_geometry(geometry, src_crs=src_crs)
    if norm_geom is None:
        return None
    stats = _geometry_bounds_and_centroid(norm_geom)
    if stats is None:
        return None
    min_lat, max_lat, min_lng, max_lng, c_lat, c_lng = stats

    alias = str(props.get("ALIAS") or props.get("name") or props.get("zone_name") or "").strip()
    remark = str(props.get("REMARK") or props.get("remark") or "").strip()
    col_adm_se = str(props.get("COL_ADM_SE") or "").strip()
    sgg_oid = _clean_sgg_oid(props.get("SGG_OID"))
    sgg_code = col_adm_se or sgg_oid
    mnum = str(props.get("MNUM") or "").strip()

    name = alias or remark or f"{region} 정비구역 ({sgg_code or idx})"
    ntf_date = _clean_ntf_date(props.get("NTFDATE"))

    if "재건축" in name:
        project_type = "재건축"
    elif "재개발" in name or "촉진" in name:
        project_type = "재개발"
    elif "주거환경" in name:
        project_type = "주거환경개선"
    else:
        project_type = "정비구역"

    if len(ntf_date) == 8:
        date_fmt = f"{ntf_date[:4]}.{ntf_date[4:6]}.{ntf_date[6:8]}"
        category = f"{project_type} · 고시 {date_fmt}"
        stage = f"고시 {date_fmt}"
    else:
        category = project_type
        stage = ""

    district = _SGG_DISTRICT_MAP.get(col_adm_se, "")
    simple_geom = _simplify_geometry(norm_geom, threshold=40)

    zone_id = f"ud602_{region}_{idx}"
    return {
        "id": zone_id,
        "region": region,
        "district": district,
        "sgg_code": sgg_code,
        "mnum": mnum,
        "name": name,
        "project_type": project_type,
        "category": category,
        "stage": stage,
        "ntf_date": ntf_date,
        "min_lat": min_lat,
        "max_lat": max_lat,
        "min_lng": min_lng,
        "max_lng": max_lng,
        "centroid_lat": c_lat,
        "centroid_lng": c_lng,
        "geom_json": json.dumps(norm_geom, ensure_ascii=False, separators=(",", ":")),
        "geom_simple_json": json.dumps(simple_geom, ensure_ascii=False, separators=(",", ":")),
        "source_file": source_file,
    }


def _candidate_encodings(cpg_text: str | None) -> list[str]:
    cpg_clean = (cpg_text or "").strip().lower().replace("_", "-")
    order: list[str] = []
    if cpg_clean in ("utf-8", "utf8", "65001"):
        order.extend(["utf-8", "cp949", "euc-kr"])
    elif cpg_clean in ("euc-kr", "euckr", "cp949", "ms949", "ks_c_5601-1987", "949"):
        # cp949 is a superset of euc-kr; test cp949 first so extended Hangul never produces \ufffd
        order.extend(["cp949", "euc-kr", "utf-8"])
    else:
        if cpg_clean:
            order.append(cpg_clean)
        order.extend(["cp949", "euc-kr", "utf-8"])
    deduped: list[str] = []
    for enc in order:
        if enc and enc not in deduped:
            deduped.append(enc)
    return deduped


def _pick_shapefile_encoding(
    shp_bytes: bytes | None,
    dbf_bytes: bytes | None,
    shx_bytes: bytes | None,
    shp_path: Path | None,
    cpg_text: str | None,
) -> str:
    try:
        import shapefile  # type: ignore[import-not-found]
    except ImportError:
        return "cp949"

    candidates = _candidate_encodings(cpg_text)
    for enc in candidates:
        try:
            kwargs: dict[str, Any] = {"encoding": enc, "encodingErrors": "strict"}
            if shp_path is not None:
                kwargs["shp"] = str(shp_path)
            else:
                if shp_bytes is not None:
                    kwargs["shp"] = io.BytesIO(shp_bytes)
                if dbf_bytes is not None:
                    kwargs["dbf"] = io.BytesIO(dbf_bytes)
                if shx_bytes is not None:
                    kwargs["shx"] = io.BytesIO(shx_bytes)
            with shapefile.Reader(**kwargs) as sf:
                has_mojibake = False
                for rec in sf.iterRecords():
                    for val in rec:
                        if isinstance(val, str) and "\ufffd" in val:
                            has_mojibake = True
                            break
                    if has_mojibake:
                        break
                if not has_mojibake:
                    return enc
        except Exception:
            continue
    return candidates[0] if candidates else "cp949"


def _parse_shapefile_rows(
    shp_bytes: bytes | None,
    dbf_bytes: bytes | None,
    shx_bytes: bytes | None,
    shp_path: Path | None,
    prj_text: str | None,
    cpg_text: str | None,
    region: str,
    source_label: str,
    start_idx: int,
) -> list[dict[str, Any]]:
    try:
        import shapefile  # type: ignore[import-not-found]
    except ImportError:
        logger.warning("pyshp (`shapefile`) is not installed; skipping %s", source_label)
        return []

    src_crs = _parse_prj_crs(prj_text)
    enc = _pick_shapefile_encoding(shp_bytes, dbf_bytes, shx_bytes, shp_path, cpg_text)

    kwargs: dict[str, Any] = {"encoding": enc, "encodingErrors": "replace"}
    if shp_path is not None:
        kwargs["shp"] = str(shp_path)
    else:
        if shp_bytes is not None:
            kwargs["shp"] = io.BytesIO(shp_bytes)
        if dbf_bytes is not None:
            kwargs["dbf"] = io.BytesIO(dbf_bytes)
        if shx_bytes is not None:
            kwargs["shx"] = io.BytesIO(shx_bytes)

    rows: list[dict[str, Any]] = []
    idx = start_idx
    try:
        with shapefile.Reader(**kwargs) as sf:
            for sr in sf.iterShapeRecords():
                if getattr(sr.shape, "shapeType", 0) == 0:
                    continue
                geom = getattr(sr.shape, "__geo_interface__", None)
                if not isinstance(geom, dict):
                    continue
                rec_dict = sr.record.as_dict() if hasattr(sr.record, "as_dict") else {}
                row = _build_zone_row(
                    geometry=geom,
                    props=rec_dict,
                    region=region,
                    idx=idx,
                    source_file=source_label,
                    src_crs=src_crs,
                )
                if row is not None:
                    rows.append(row)
                    idx += 1
    except Exception as exc:
        logger.warning("Failed to parse shapefile %s: %s", source_label, exc)
    return rows


def _parse_geojson_bytes(
    raw_bytes: bytes,
    source_label: str,
    region: str,
    start_idx: int,
) -> list[dict[str, Any]]:
    text = ""
    for enc in ("utf-8-sig", "utf-8", "cp949", "euc-kr"):
        try:
            text = raw_bytes.decode(enc)
            if "\ufffd" not in text:
                break
        except UnicodeDecodeError:
            continue
    if not text:
        text = raw_bytes.decode("utf-8", errors="replace")

    try:
        data = json.loads(text)
    except Exception:
        return []
    if not isinstance(data, dict):
        return []

    src_crs = _extract_epsg_from_crs_obj(data.get("crs")) or "EPSG:4326"
    dtype = data.get("type")
    raw_features: list[dict[str, Any]] = []
    if dtype == "FeatureCollection" and isinstance(data.get("features"), list):
        raw_features = [f for f in data["features"] if isinstance(f, dict)]
    elif dtype == "Feature":
        raw_features = [data]
    elif dtype in ("Polygon", "MultiPolygon"):
        raw_features = [{"type": "Feature", "geometry": data, "properties": {}}]

    rows: list[dict[str, Any]] = []
    idx = start_idx
    for feat in raw_features:
        props = feat.get("properties")
        row = _build_zone_row(
            geometry=feat.get("geometry"),
            props=props if isinstance(props, dict) else {},
            region=region,
            idx=idx,
            source_file=source_label,
            src_crs=src_crs,
        )
        if row is not None:
            rows.append(row)
            idx += 1
    return rows


def _parse_zip_bytes_recursive(
    zip_bytes: bytes,
    archive_name: str,
    region_counters: dict[str, int],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        zf_ctx = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
    except Exception as exc:
        logger.warning("Failed to open zip archive %s: %s", archive_name, exc)
        return rows

    with zf_ctx as zf:
        names = sorted(zf.namelist(), key=lambda n: n.lower())
        lower_lookup = {n.lower(): n for n in names}

        # 1. Recurse into nested .zip archives
        for name in names:
            if name.lower().endswith(".zip"):
                nested_bytes = zf.read(name)
                nested_label = f"{archive_name}/{Path(name).name}"
                rows.extend(
                    _parse_zip_bytes_recursive(nested_bytes, nested_label, region_counters)
                )

        # 2. Parse GeoJSON entries inside this zip
        for name in names:
            if name.lower().endswith((".geojson", ".json")):
                region = _extract_region_from_name(f"{archive_name}/{name}")
                start_idx = region_counters.get(region, 1)
                parsed = _parse_geojson_bytes(
                    zf.read(name),
                    source_label=f"{archive_name}/{Path(name).name}",
                    region=region,
                    start_idx=start_idx,
                )
                region_counters[region] = start_idx + len(parsed)
                rows.extend(parsed)

        # 3. Parse Shapefile entries inside this zip
        for shp_name in names:
            if not shp_name.lower().endswith(".shp"):
                continue
            stem = shp_name[:-4]
            dbf_name = lower_lookup.get((stem + ".dbf").lower())
            shx_name = lower_lookup.get((stem + ".shx").lower())
            prj_name = lower_lookup.get((stem + ".prj").lower())
            cpg_name = lower_lookup.get((stem + ".cpg").lower())

            prj_text = (
                zf.read(prj_name).decode("utf-8", errors="replace") if prj_name else None
            )
            cpg_text = (
                zf.read(cpg_name).decode("utf-8", errors="replace").strip()
                if cpg_name
                else None
            )
            region = _extract_region_from_name(f"{archive_name}/{shp_name}")
            start_idx = region_counters.get(region, 1)
            parsed = _parse_shapefile_rows(
                shp_bytes=zf.read(shp_name),
                dbf_bytes=zf.read(dbf_name) if dbf_name else None,
                shx_bytes=zf.read(shx_name) if shx_name else None,
                shp_path=None,
                prj_text=prj_text,
                cpg_text=cpg_text,
                region=region,
                source_label=f"{archive_name}/{Path(shp_name).name}",
                start_idx=start_idx,
            )
            region_counters[region] = start_idx + len(parsed)
            rows.extend(parsed)

    return rows


def sync_ud602_to_sqlite(force: bool = False) -> dict[str, Any]:
    """Recursively scan `구역경계_투입함/` and sync UD602 zones into `data/ud602_zones.sqlite`."""
    global _LAST_VERIFIED_SIG
    t0 = time.perf_counter()
    dropbox_dir = ensure_zone_dropbox()
    sig, files = _compute_dropbox_signature(dropbox_dir)

    if not force:
        with _LAST_SIG_LOCK:
            if _LAST_VERIFIED_SIG == sig and UD602_DB_PATH.exists():
                return {
                    "synced": False,
                    "cached": True,
                    "signature": sig,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                }

    with _SYNC_LOCK:
        with closing(_connect_db()) as conn:
            _init_schema(conn)
            if not force:
                row = conn.execute(
                    "SELECT value FROM meta WHERE key = 'source_signature'"
                ).fetchone()
                total_row = conn.execute("SELECT COUNT(*) FROM ud602_zones").fetchone()
                existing_total = int(total_row[0]) if total_row else 0
                if row is not None and str(row["value"]) == sig and (existing_total > 0 or not files):
                    with _LAST_SIG_LOCK:
                        _LAST_VERIFIED_SIG = sig
                    region_rows = conn.execute(
                        "SELECT region, COUNT(*) AS cnt FROM ud602_zones GROUP BY region ORDER BY cnt DESC"
                    ).fetchall()
                    return {
                        "synced": False,
                        "cached": True,
                        "signature": sig,
                        "total": existing_total,
                        "by_region": {str(r["region"]): int(r["cnt"]) for r in region_rows},
                        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    }

        # Parse all supported files
        all_rows: list[dict[str, Any]] = []
        region_counters: dict[str, int] = {}

        for path in files:
            ext = path.suffix.lower()
            rel_name = str(path.relative_to(dropbox_dir)).replace("\\", "/")
            if ext == ".zip":
                try:
                    zip_bytes = path.read_bytes()
                    all_rows.extend(
                        _parse_zip_bytes_recursive(zip_bytes, rel_name, region_counters)
                    )
                except Exception as exc:
                    logger.warning("Failed reading zip %s: %s", rel_name, exc)
            elif ext == ".shp":
                prj_path = path.with_suffix(".prj")
                cpg_path = path.with_suffix(".cpg")
                prj_text = (
                    prj_path.read_text(encoding="utf-8", errors="replace")
                    if prj_path.exists()
                    else None
                )
                cpg_text = (
                    cpg_path.read_text(encoding="utf-8", errors="replace").strip()
                    if cpg_path.exists()
                    else None
                )
                region = _extract_region_from_name(rel_name)
                start_idx = region_counters.get(region, 1)
                parsed = _parse_shapefile_rows(
                    shp_bytes=None,
                    dbf_bytes=None,
                    shx_bytes=None,
                    shp_path=path,
                    prj_text=prj_text,
                    cpg_text=cpg_text,
                    region=region,
                    source_label=rel_name,
                    start_idx=start_idx,
                )
                region_counters[region] = start_idx + len(parsed)
                all_rows.extend(parsed)
            elif ext in (".geojson", ".json"):
                try:
                    region = _extract_region_from_name(rel_name)
                    start_idx = region_counters.get(region, 1)
                    parsed = _parse_geojson_bytes(
                        path.read_bytes(),
                        source_label=rel_name,
                        region=region,
                        start_idx=start_idx,
                    )
                    region_counters[region] = start_idx + len(parsed)
                    all_rows.extend(parsed)
                except Exception as exc:
                    logger.warning("Failed reading geojson %s: %s", rel_name, exc)

        by_region: dict[str, int] = {}
        for r in all_rows:
            reg = r["region"]
            by_region[reg] = by_region.get(reg, 0) + 1

        with closing(_connect_db()) as conn:
            _init_schema(conn)
            conn.execute("DELETE FROM ud602_zones")
            conn.executemany(
                """
                INSERT INTO ud602_zones (
                    id, region, district, sgg_code, mnum, name,
                    project_type, category, stage, ntf_date,
                    min_lat, max_lat, min_lng, max_lng,
                    centroid_lat, centroid_lng,
                    geom_json, geom_simple_json, source_file
                ) VALUES (
                    :id, :region, :district, :sgg_code, :mnum, :name,
                    :project_type, :category, :stage, :ntf_date,
                    :min_lat, :max_lat, :min_lng, :max_lng,
                    :centroid_lat, :centroid_lng,
                    :geom_json, :geom_simple_json, :source_file
                )
                """,
                all_rows,
            )
            conn.execute(
                """
                INSERT INTO meta (key, value) VALUES ('source_signature', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (sig,),
            )
            conn.execute(
                """
                INSERT INTO meta (key, value) VALUES ('total_zones', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (str(len(all_rows)),),
            )
            conn.commit()

        with _LAST_SIG_LOCK:
            _LAST_VERIFIED_SIG = sig

        return {
            "synced": True,
            "cached": False,
            "signature": sig,
            "total": len(all_rows),
            "by_region": by_region,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }


def _extract_viewport_props(
    properties: list[dict[str, Any]] | None,
    lo_lat: float,
    lo_lng: float,
    hi_lat: float,
    hi_lng: float,
) -> list[tuple[int, float, float, dict[str, Any]]]:
    out: list[tuple[int, float, float, dict[str, Any]]] = []
    for p in properties or []:
        if not isinstance(p, dict) or p.get("id") is None:
            continue
        try:
            plat = float(p.get("lat") or 0.0)
            plng = float(p.get("lng") or 0.0)
            pid = int(p["id"])
        except (KeyError, TypeError, ValueError):
            continue
        if lo_lat <= plat <= hi_lat and lo_lng <= plng <= hi_lng:
            out.append((pid, plat, plng, p))
    return out


def query_ud602_polygons_by_bbox(
    min_lat: float,
    min_lng: float,
    max_lat: float,
    max_lng: float,
    properties: list[dict[str, Any]] | None = None,
    simplify: bool = False,
) -> dict[str, Any]:
    """Query UD602 polygons intersecting viewport bbox and match properties via BBox + PIP."""
    sync_ud602_to_sqlite(force=False)

    lo_lat, hi_lat = sorted((float(min_lat), float(max_lat)))
    lo_lng, hi_lng = sorted((float(min_lng), float(max_lng)))

    geom_col = "geom_simple_json" if simplify else "geom_json"
    with closing(_connect_db()) as conn:
        _init_schema(conn)
        rows = conn.execute(
            f"""
            SELECT id, region, district, sgg_code, mnum, name,
                   project_type, category, stage, ntf_date,
                   min_lat, max_lat, min_lng, max_lng,
                   centroid_lat, centroid_lng,
                   geom_json, {geom_col} AS out_geom_json,
                   source_file
              FROM ud602_zones
             WHERE max_lat >= ? AND min_lat <= ?
               AND max_lng >= ? AND min_lng <= ?
             LIMIT 400
            """,
            (lo_lat, hi_lat, lo_lng, hi_lng),
        ).fetchall()

    viewport_props = _extract_viewport_props(properties, lo_lat, lo_lng, hi_lat, hi_lng)

    features: list[dict[str, Any]] = []
    for row in rows:
        z_min_lat = float(row["min_lat"])
        z_max_lat = float(row["max_lat"])
        z_min_lng = float(row["min_lng"])
        z_max_lng = float(row["max_lng"])

        # Fast BBox pre-filter on properties before running ray-casting PIP
        cand_props = [
            (pid, plat, plng)
            for pid, plat, plng, _ in viewport_props
            if z_min_lat <= plat <= z_max_lat and z_min_lng <= plng <= z_max_lng
        ]

        out_geom = json.loads(row["out_geom_json"])
        pip_geom = json.loads(row["geom_json"]) if simplify and cand_props else out_geom

        matched_ids: list[int] = [
            pid
            for pid, plat, plng in cand_props
            if point_in_geojson_geometry(plng, plat, pip_geom)
        ]

        ptype = str(row["project_type"] or "정비구역")
        style_type = "reconst" if ptype == "재건축" else "redev"
        zone_id = str(row["id"])

        features.append(
            {
                "type": "Feature",
                "id": zone_id,
                "geometry": out_geom,
                "properties": {
                    "id": zone_id,
                    "zone_id": zone_id,
                    "name": str(row["name"]),
                    "region": str(row["region"]),
                    "district": str(row["district"] or ""),
                    "sgg_code": str(row["sgg_code"] or ""),
                    "mnum": str(row["mnum"] or ""),
                    "project_type": ptype,
                    "category": str(row["category"]),
                    "stage": str(row["stage"] or ""),
                    "ntf_date": str(row["ntf_date"] or ""),
                    "layer": "LSMD_CONT_UD602",
                    "layer_label": "국토부 도시계획 정비구역(UD602)",
                    "source": "ud602_official_shp",
                    "source_file": str(row["source_file"] or ""),
                    "zone_style_type": style_type,
                    "area_m2": "",
                    "centroid": [float(row["centroid_lat"]), float(row["centroid_lng"])],
                    "property_ids": matched_ids,
                    "property_count": len(matched_ids),
                },
            }
        )

    features.sort(
        key=lambda f: (
            -int((f.get("properties") or {}).get("property_count") or 0),
            str((f.get("properties") or {}).get("name") or ""),
        )
    )
    with_items_count = sum(
        1 for f in features if int((f.get("properties") or {}).get("property_count") or 0) > 0
    )

    return {
        "type": "FeatureCollection",
        "features": features,
        "count": len(features),
        "with_items_count": with_items_count,
        "source": "ud602_official_shp",
    }


def query_ud602_zones_list(
    region: str = "서울",
    source: str = "",
    project_type: str = "",
    only_with_items: bool = False,
    properties: list[dict[str, Any]] | None = None,
    stage: str = "",
) -> dict[str, Any]:
    """Query UD602 zones from SQLite and match live properties via BBox + PIP."""
    sync_ud602_to_sqlite(force=False)

    eff_region = (region or "").strip()
    if eff_region in ("전체", "all"):
        eff_region = ""
    eff_source = (source or "").strip()
    if eff_source in ("전체", "all"):
        eff_source = ""
    elif eff_source == "경매":
        eff_source = "대법원경매"
    elif eff_source == "공매":
        eff_source = "온비드공매"
    eff_ptype = (project_type or "").strip()
    if eff_ptype in ("전체", "all"):
        eff_ptype = ""
    eff_stage = (stage or "").strip()
    if eff_stage in ("전체", "all"):
        eff_stage = ""

    clauses: list[str] = []
    params: list[Any] = []
    if eff_region:
        clauses.append("region = ?")
        params.append(eff_region)
    if eff_ptype:
        if eff_ptype == "정비구역":
            clauses.append("project_type = ?")
            params.append(eff_ptype)
        else:
            clauses.append("(project_type = ? OR name LIKE ?)")
            params.extend([eff_ptype, f"%{eff_ptype}%"])
    if eff_stage:
        clauses.append("(stage LIKE ? OR category LIKE ?)")
        params.extend([f"%{eff_stage}%", f"%{eff_stage}%"])

    sql = (
        "SELECT id, region, district, sgg_code, name, project_type, category, "
        "stage, ntf_date, min_lat, max_lat, min_lng, max_lng, "
        "centroid_lat, centroid_lng, geom_json "
        "FROM ud602_zones"
    )
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)

    with closing(_connect_db()) as conn:
        _init_schema(conn)
        rows = conn.execute(sql, params).fetchall()

    # Pre-filter valid coordinate properties (and source if provided)
    valid_props: list[tuple[int, float, float, dict[str, Any]]] = []
    for p in properties or []:
        if not isinstance(p, dict) or p.get("id") is None:
            continue
        if eff_source:
            psrc = str(p.get("source") or "").strip()
            if eff_source in ("파산재산", "파산자재산"):
                if psrc not in ("파산재산", "파산자재산"):
                    continue
            elif psrc != eff_source:
                continue
        try:
            plat = float(p.get("lat") or 0.0)
            plng = float(p.get("lng") or 0.0)
            pid = int(p["id"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (32.0 < plat < 39.5 and 124.0 < plng < 132.0):
            continue
        valid_props.append((pid, plat, plng, p))

    zones_out: list[dict[str, Any]] = []
    matched_items_by_id: dict[int, dict[str, Any]] = {}
    district_map: dict[tuple[str, str], dict[str, Any]] = {}

    for row in rows:
        z_min_lat = float(row["min_lat"])
        z_max_lat = float(row["max_lat"])
        z_min_lng = float(row["min_lng"])
        z_max_lng = float(row["max_lng"])

        cand_props = [
            (pid, plat, plng, p)
            for pid, plat, plng, p in valid_props
            if z_min_lat <= plat <= z_max_lat and z_min_lng <= plng <= z_max_lng
        ]

        z_items: list[dict[str, Any]] = []
        if cand_props:
            geom = json.loads(row["geom_json"])
            for pid, plat, plng, p in cand_props:
                if point_in_geojson_geometry(plng, plat, geom):
                    item_copy = dict(p)
                    item_copy["redev_zone_id"] = str(row["id"])
                    item_copy["redev_zone_name"] = str(row["name"])
                    z_items.append(item_copy)
                    if pid not in matched_items_by_id:
                        matched_items_by_id[pid] = item_copy

        if only_with_items and not z_items:
            continue

        z_region = str(row["region"])
        z_district = str(row["district"] or "")
        z_name = str(row["name"])
        z_entry = {
            "id": str(row["id"]),
            "name": z_name,
            "region": z_region,
            "district": z_district,
            "sgg_code": str(row["sgg_code"] or ""),
            "project_type": str(row["project_type"]),
            "category": str(row["category"]),
            "stage": str(row["stage"] or ""),
            "ntf_date": str(row["ntf_date"] or ""),
            "lat": float(row["centroid_lat"]),
            "lng": float(row["centroid_lng"]),
            "item_count": len(z_items),
            "items": z_items,
            "summary": f"{z_region} {z_district} · {row['category']}".strip(" ·"),
        }
        zones_out.append(z_entry)

        dkey = (z_region, z_district or z_region)
        d_entry = district_map.setdefault(
            dkey,
            {
                "region": z_region,
                "district": z_district or z_region,
                "zone_count": 0,
                "item_count": 0,
            },
        )
        d_entry["zone_count"] += 1
        d_entry["item_count"] += len(z_items)

    zones_out.sort(key=lambda z: (-int(z["item_count"]), str(z["name"])))
    districts_out = sorted(
        district_map.values(),
        key=lambda d: (-int(d["item_count"]), -int(d["zone_count"]), d["region"], d["district"]),
    )
    items_out = list(matched_items_by_id.values())

    return {
        "zones": zones_out,
        "districts": districts_out,
        "total_items": len(items_out),
        "items": items_out,
        "source": "ud602_official_shp",
    }


def load_custom_boundary_features(
    min_lat: float,
    min_lng: float,
    max_lat: float,
    max_lng: float,
) -> list[dict[str, Any]]:
    """Backward-compatible helper returning UD602 polygon features intersecting bbox."""
    fc = query_ud602_polygons_by_bbox(
        min_lat=min_lat,
        min_lng=min_lng,
        max_lat=max_lat,
        max_lng=max_lng,
        properties=[],
        simplify=False,
    )
    return list(fc.get("features") or [])
