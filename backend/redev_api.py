"""Official UD602 Redevelopment Polygon Proxy + VWorld Cadastral Parcel Loader.

Strictly obeys no-fabrication rule:
- Delegates redevelopment zone polygons directly to the local SQLite spatial
  index built from official `LSMD_CONT_UD602` shapefiles (`구역경계_투입함/`)
  via `backend.zone_boundary_loader.query_ud602_polygons_by_bbox`.
- Queries VWorld `LP_PA_CBND_BUBUN` continuous cadastral parcel polygons
  (`POINT(lng lat)`) for items in zones lacking an official boundary polygon.
- Uses a persistent local SQLite parcel cache (`data/redev_polygon_cache.sqlite`,
  24-hour TTL) that NEVER caches empty or error responses.
- Never fabricates polygon coordinates or project stages.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import threading
import time
from typing import Any

import requests

from backend.config import DATA_DIR
from backend.vector_zones import geometry_centroid, point_in_geojson_geometry
from backend.zone_boundary_loader import query_ud602_polygons_by_bbox

VWORLD_DATA_URL = "https://api.vworld.kr/req/data"
CACHE_DB_PATH: Path = DATA_DIR / "redev_polygon_cache.sqlite"
_CACHE_TTL_SECONDS = 24 * 60 * 60  # 24 hours
_REQUEST_TIMEOUT_SECONDS = 8

_CACHE_LOCK = threading.Lock()
_SCHEMA_READY = False
# In-memory hot layer backed by persistent SQLite cache
_MEM_PARCEL_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def _ensure_cache_db(conn: sqlite3.Connection) -> None:
    global _SCHEMA_READY
    if _SCHEMA_READY:
        return
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS polygon_cache (
            cache_key TEXT PRIMARY KEY,
            payload_json TEXT NOT NULL,
            updated_at REAL NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS parcel_cache (
            cache_key TEXT PRIMARY KEY,
            payload_json TEXT NOT NULL,
            updated_at REAL NOT NULL
        )
        """
    )
    conn.commit()
    _SCHEMA_READY = True


def _connect_cache_db() -> sqlite3.Connection:
    CACHE_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(CACHE_DB_PATH), timeout=5.0)
    _ensure_cache_db(conn)
    return conn


def fetch_redev_polygons(
    min_lat: float,
    min_lng: float,
    max_lat: float,
    max_lng: float,
    vworld_key: str,
    properties: list[dict[str, Any]],
    simplify: bool = False,
) -> dict[str, Any]:
    """Return official UD602 redevelopment polygons intersecting the viewport with PIP property counts."""
    _ = vworld_key  # Kept for signature compatibility; polygons come strictly from local UD602 SQLite.
    return query_ud602_polygons_by_bbox(
        min_lat=min_lat,
        min_lng=min_lng,
        max_lat=max_lat,
        max_lng=max_lng,
        properties=properties,
        simplify=simplify,
    )


def _get_cached_parcel(cache_key: str) -> dict[str, Any] | None:
    now = time.time()
    with _CACHE_LOCK:
        mem_hit = _MEM_PARCEL_CACHE.get(cache_key)
        if mem_hit is not None:
            ts, feat = mem_hit
            if now - ts <= _CACHE_TTL_SECONDS and feat.get("geometry"):
                return feat
            _MEM_PARCEL_CACHE.pop(cache_key, None)

        try:
            with closing(_connect_cache_db()) as conn:
                row = conn.execute(
                    "SELECT payload_json, updated_at FROM parcel_cache WHERE cache_key = ?",
                    (cache_key,),
                ).fetchone()
                if not row:
                    return None
                payload_json, updated_at = row
                if now - float(updated_at) > _CACHE_TTL_SECONDS:
                    conn.execute("DELETE FROM parcel_cache WHERE cache_key = ?", (cache_key,))
                    conn.commit()
                    return None
                feat = json.loads(payload_json)
                if not isinstance(feat, dict) or not feat.get("geometry"):
                    return None
                _MEM_PARCEL_CACHE[cache_key] = (float(updated_at), feat)
                return feat
        except Exception:
            return None


def _set_cached_parcel(cache_key: str, feature: dict[str, Any]) -> None:
    # NEVER cache empty/invalid parcel responses
    if not isinstance(feature, dict) or not feature.get("geometry"):
        return
    now = time.time()
    serialized = json.dumps(feature, ensure_ascii=False)
    with _CACHE_LOCK:
        _MEM_PARCEL_CACHE[cache_key] = (now, feature)
        try:
            with closing(_connect_cache_db()) as conn:
                conn.execute(
                    """
                    INSERT INTO parcel_cache (cache_key, payload_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(cache_key) DO UPDATE SET
                        payload_json = excluded.payload_json,
                        updated_at = excluded.updated_at
                    """,
                    (cache_key, serialized, now),
                )
                conn.commit()
        except Exception:
            pass





def _fetch_single_parcel_from_vworld(
    item: dict[str, Any],
    vworld_key: str,
) -> tuple[str, dict[str, Any] | None]:
    """Query VWorld `LP_PA_CBND_BUBUN` by `POINT(lng lat)` for a single property item."""
    pid = item["id"]
    lat = float(item["lat"])
    lng = float(item["lng"])
    cache_key = f"parcel:{pid}:{round(lat, 6):.6f},{round(lng, 6):.6f}"

    cached = _get_cached_parcel(cache_key)
    if cached is not None:
        return (cache_key, cached)

    try:
        resp = requests.get(
            VWORLD_DATA_URL,
            params={
                "service": "data",
                "request": "GetFeature",
                "data": "LP_PA_CBND_BUBUN",
                "key": vworld_key,
                "format": "json",
                "crs": "EPSG:4326",
                "domain": "http://localhost",
                "size": "5",
                "geomFilter": f"POINT({lng} {lat})",
            },
            timeout=_REQUEST_TIMEOUT_SECONDS,
        )
        if resp.status_code != 200:
            return (cache_key, None)
        payload = resp.json()
        response_obj = payload.get("response") or {}
        if str(response_obj.get("status") or "").upper() != "OK":
            return (cache_key, None)
        features = (
            response_obj.get("result", {})
            .get("featureCollection", {})
            .get("features")
            or []
        )
        if not features:
            return (cache_key, None)

        chosen: dict[str, Any] | None = None
        for feat in features:
            geom = feat.get("geometry")
            if geom and geom.get("type") in ("Polygon", "MultiPolygon"):
                if point_in_geojson_geometry(lng, lat, geom):
                    chosen = feat
                    break
                if chosen is None:
                    chosen = feat

        if chosen is None or not chosen.get("geometry"):
            return (cache_key, None)

        geom = chosen["geometry"]
        props = chosen.get("properties") or {}
        pnu = str(props.get("pnu") or "").strip()
        jibun = str(props.get("jibun") or "").strip()
        addr = str(props.get("addr") or item.get("address") or "").strip()
        centroid = geometry_centroid(geom)

        out_feat = {
            "type": "Feature",
            "id": f"parcel_{pid}_{pnu or 'lot'}",
            "geometry": geom,
            "properties": {
                "property_id": pid,
                "pnu": pnu,
                "jibun": jibun,
                "addr": addr,
                "source": "vworld_cadastral_parcel",
                "centroid": [centroid[0], centroid[1]] if centroid else [round(lat, 6), round(lng, 6)],
            },
        }
        _set_cached_parcel(cache_key, out_feat)
        return (cache_key, out_feat)
    except Exception:
        return (cache_key, None)


def fetch_parcel_polygons(
    items: list[dict[str, Any]],
    vworld_key: str,
) -> dict[str, Any]:
    """Query VWorld `LP_PA_CBND_BUBUN` continuous cadastral parcel polygons for up to 10 items."""
    cleaned_key = (vworld_key or "").strip()
    if not cleaned_key:
        return {
            "type": "FeatureCollection",
            "features": [],
            "count": 0,
            "source": "no_vworld_key",
        }

    valid_items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for it in items or []:
        if not isinstance(it, dict) or it.get("id") is None:
            continue
        pid_str = str(it["id"])
        if pid_str in seen_ids:
            continue
        try:
            lat = float(it.get("lat") or 0.0)
            lng = float(it.get("lng") or 0.0)
        except (TypeError, ValueError):
            continue
        if not (32.0 < lat < 39.5 and 124.0 < lng < 132.0):
            continue
        seen_ids.add(pid_str)
        valid_items.append(
            {
                "id": it["id"],
                "lat": lat,
                "lng": lng,
                "address": it.get("address") or "",
            }
        )
        if len(valid_items) >= 10:
            break

    if not valid_items:
        return {
            "type": "FeatureCollection",
            "features": [],
            "count": 0,
            "source": "vworld_cadastral_parcel",
        }

    out_features: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=min(5, len(valid_items))) as pool:
        futs = [
            pool.submit(_fetch_single_parcel_from_vworld, item, cleaned_key)
            for item in valid_items
        ]
        for fut in futs:
            _, feat = fut.result()
            if feat is not None:
                out_features.append(feat)

    return {
        "type": "FeatureCollection",
        "features": out_features,
        "count": len(out_features),
        "source": "vworld_cadastral_parcel",
    }
