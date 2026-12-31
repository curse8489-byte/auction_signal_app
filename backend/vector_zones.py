"""Backend Vector GeoJSON Proxy for VWorld WFS Redevelopment Zones + Point-in-Polygon.

Strictly obeys no-fabrication rule:
- Fetches ONLY real official government vector polygons from VWorld WFS
  (`lt_c_upisuq171` 정비/도시계획구역, `lt_c_ub901` 시장정비구역).
- Never fabricates polygon coordinates or project stages.
- Performs exact Ray-Casting Point-in-Polygon to count real properties inside each polygon.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests

VWORLD_WFS_URL = "https://api.vworld.kr/req/wfs"


def _point_in_ring(lng: float, lat: float, ring: list[list[float]]) -> bool:
    """Standard ray-casting point-in-polygon check for a single linear ring."""
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > lat) != (yj > lat)) and (
            lng < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi
        ):
            inside = not inside
        j = i
    return inside


def _point_in_polygon_coords(lng: float, lat: float, poly_coords: list[Any]) -> bool:
    if not poly_coords:
        return False
    if not _point_in_ring(lng, lat, poly_coords[0]):
        return False
    # Check interior holes
    for hole in poly_coords[1:]:
        if _point_in_ring(lng, lat, hole):
            return False
    return True


def point_in_geojson_geometry(lng: float, lat: float, geometry: dict[str, Any] | None) -> bool:
    if not geometry:
        return False
    gtype = geometry.get("type")
    coords = geometry.get("coordinates") or []
    if gtype == "Polygon":
        return _point_in_polygon_coords(lng, lat, coords)
    if gtype == "MultiPolygon":
        for poly in coords:
            if _point_in_polygon_coords(lng, lat, poly):
                return True
    return False


def _ring_bbox_center(ring: list[list[float]]) -> tuple[float, float, float]:
    """Return (center_lat, center_lng, approx_area) for a ring."""
    if not ring:
        return (0.0, 0.0, 0.0)
    xs = [pt[0] for pt in ring]
    ys = [pt[1] for pt in ring]
    area = (max(xs) - min(xs)) * (max(ys) - min(ys))
    return ((min(ys) + max(ys)) / 2.0, (min(xs) + max(xs)) / 2.0, area)


def geometry_centroid(geometry: dict[str, Any] | None) -> tuple[float, float] | None:
    if not geometry:
        return None
    gtype = geometry.get("type")
    coords = geometry.get("coordinates") or []
    best: tuple[float, float, float] | None = None
    if gtype == "Polygon" and coords:
        best = _ring_bbox_center(coords[0])
    elif gtype == "MultiPolygon":
        for poly in coords:
            if poly and poly[0]:
                cand = _ring_bbox_center(poly[0])
                if best is None or cand[2] > best[2]:
                    best = cand
    if best is None:
        return None
    return (round(best[0], 6), round(best[1], 6))


def _fetch_wfs_layer(
    typename: str,
    min_lat: float,
    min_lng: float,
    max_lat: float,
    max_lng: float,
    vworld_key: str,
    max_features: int = 35,
) -> list[dict[str, Any]]:
    try:
        resp = requests.get(
            VWORLD_WFS_URL,
            params={
                "service": "WFS",
                "version": "2.0.0",
                "request": "GetFeature",
                "typename": typename,
                "output": "application/json",
                "srsname": "EPSG:4326",
                "bbox": f"{min_lat},{min_lng},{max_lat},{max_lng},EPSG:4326",
                "maxFeatures": str(max_features),
                "key": vworld_key,
            },
            timeout=6,
        )
        if resp.status_code != 200:
            return []
        data = resp.json()
        return list(data.get("features") or [])
    except Exception:
        return []


def fetch_vector_redev_geojson(
    min_lat: float,
    min_lng: float,
    max_lat: float,
    max_lng: float,
    vworld_key: str,
    properties: list[dict[str, Any]],
) -> dict[str, Any]:
    """Fetch real VWorld WFS GeoJSON polygons for the viewport and run Point-in-Polygon."""
    if not vworld_key:
        return {"type": "FeatureCollection", "features": [], "source": "no_vworld_key"}

    # Pre-filter candidate properties inside viewport bbox for fast PIP
    bbox_props = [
        p
        for p in properties
        if min_lat <= float(p.get("lat") or 0) <= max_lat
        and min_lng <= float(p.get("lng") or 0) <= max_lng
    ]

    layers = ("lt_c_upisuq171", "lt_c_ub901")
    raw_features: list[tuple[str, dict[str, Any]]] = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = {
            pool.submit(
                _fetch_wfs_layer, tn, min_lat, min_lng, max_lat, max_lng, vworld_key, 35
            ): tn
            for tn in layers
        }
        for fut, tn in futs.items():
            for feat in fut.result():
                raw_features.append((tn, feat))

    out_features: list[dict[str, Any]] = []
    for tn, feat in raw_features:
        geom = feat.get("geometry")
        props = feat.get("properties") or {}
        if not geom:
            continue
        centroid = geometry_centroid(geom)
        if not centroid:
            continue

        # Honest attributes ONLY from official VWorld WFS response (no fabricated stages!)
        if tn == "lt_c_ub901":
            name = (props.get("remark") or props.get("uname") or "시장정비구역").strip()
            category = (props.get("uname") or "시장정비구역").strip()
            if props.get("dyear"):
                category = f"{category} · 고시 {props.get('dyear')}년"
        else:
            name = (props.get("dgm_nm") or props.get("atr_nam") or props.get("lcl_nam") or "정비구역").strip()
            category = (props.get("atr_nam") or props.get("lcl_nam") or "정비구역").strip()
            if category == name:
                category = "정비구역"

        # Exact Point-in-Polygon containment check
        matched_ids: list[int] = []
        for p in bbox_props:
            plat = float(p.get("lat") or 0)
            plng = float(p.get("lng") or 0)
            if point_in_geojson_geometry(plng, plat, geom):
                matched_ids.append(int(p["id"]))

        out_features.append({
            "type": "Feature",
            "id": str(feat.get("id") or f"{tn}_{len(out_features)}"),
            "geometry": geom,
            "properties": {
                "name": name,
                "category": category,
                "layer": tn,
                "area_m2": props.get("dgm_ar") or "",
                "centroid": [centroid[0], centroid[1]],
                "property_ids": matched_ids,
                "property_count": len(matched_ids),
            },
        })

    return {
        "type": "FeatureCollection",
        "features": out_features,
        "count": len(out_features),
        "source": "vworld_wfs",
    }
