"""Free VWorld Place/Address Search Resolver (vworld_search.py).

Uses the official Korean Government VWorld Search API (`https://api.vworld.kr/req/search`)
with the user's existing free `VWORLD_API_KEY` + in-memory LRU cache to resolve:
- Subway stations & landmarks (e.g. '강남역', '판교역', '검단사거리역', '홍대입구역')
- Abbreviated Korean districts/dongs (e.g. '인천 금곡', '인천 서구 금곡', '분당 정자')
into exact WGS84 coordinates (lat, lng) and official administrative addresses so the search
engine can accurately query nearby auction properties when exact text match is 0 or POI-based.
"""

from __future__ import annotations

import math
import re
from typing import Any

import requests

_SEARCH_CACHE: dict[str, dict[str, Any]] = {}
_CACHE_MAX = 512
_TIMEOUT = 4.0
_HEADERS = {"User-Agent": "AuctionSignalLocalApp/1.0"}

_POI_SUFFIX_RE = re.compile(
    r"(?:역|IC|나들목|터미널|공항|대학교|대학|초교|초등학교|중학교|고등학교|공원|해수욕장|항|시장|신도시|테크노밸리|산업단지|산단)$"
)


def is_poi_or_station_token(token: str) -> bool:
    t = (token or "").strip()
    return bool(t and len(t) >= 2 and _POI_SUFFIX_RE.search(t))


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Compute great-circle distance in kilometers between two WGS84 points."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return r * 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def resolve_location_via_vworld(
    query: str,
    vworld_key: str,
    region_hints: list[str] | None = None,
) -> dict[str, Any]:
    """Resolve a Korean place/station/dong query into exact (lat, lng, address) via free VWorld API."""
    q_clean = re.sub(r"\s+", " ", (query or "").strip())
    key = (vworld_key or "").strip()
    if not q_clean or not key:
        return {"ok": False, "reason": "검색어 또는 VWorld 키 없음"}

    cache_key = f"{q_clean}|{'|'.join(region_hints or [])}"
    if cache_key in _SEARCH_CACHE:
        return dict(_SEARCH_CACHE[cache_key])

    # Try place search first (works reliably for '인천 금곡', '강남역', '판교역', etc.), then address geocode
    best: dict[str, Any] | None = None
    try:
        resp = requests.get(
            "https://api.vworld.kr/req/search",
            params={
                "service": "search",
                "request": "search",
                "version": "2.0",
                "crs": "EPSG:4326",
                "query": q_clean,
                "type": "place",
                "format": "json",
                "size": "8",
                "key": key,
            },
            headers=_HEADERS,
            timeout=_TIMEOUT,
        )
        if resp.status_code == 200:
            data = resp.json()
            if data.get("response", {}).get("status") == "OK":
                items = data.get("response", {}).get("result", {}).get("items") or []
                hints = [str(h).strip() for h in (region_hints or []) if str(h).strip()]
                # Prefer items matching region_hints and having parcel/road address
                scored: list[tuple[int, dict[str, Any]]] = []
                for idx, it in enumerate(items):
                    addr_obj = it.get("address") or {}
                    parcel = str(addr_obj.get("parcel") or "").strip()
                    road = str(addr_obj.get("road") or "").strip()
                    addr = parcel or road
                    pt = it.get("point") or {}
                    try:
                        lng = float(pt.get("x") or 0)
                        lat = float(pt.get("y") or 0)
                    except (TypeError, ValueError):
                        continue
                    if not (32.0 < lat < 40.0 and 123.0 < lng < 133.0):
                        continue
                    score = 0
                    if hints and any(h in addr for h in hints):
                        score += 50
                    if addr:
                        score += 20
                    title = str(it.get("title") or "").strip()
                    if q_clean.replace(" ", "") in title.replace(" ", ""):
                        score += 15
                    scored.append((score * 100 - idx, {"title": title, "address": addr, "lat": lat, "lng": lng}))
                if scored:
                    scored.sort(key=lambda x: x[0], reverse=True)
                    top = scored[0][1]
                    best = {
                        "ok": True,
                        "source": "VWorld Search API",
                        "query": q_clean,
                        "title": top["title"],
                        "address": top["address"],
                        "lat": top["lat"],
                        "lng": top["lng"],
                    }
    except Exception:
        best = None

    # Fallback: VWorld Address Geocode API (great for full '인천 서구 금곡동' or street names)
    if best is None:
        for addr_type in ("parcel", "road"):
            try:
                resp = requests.get(
                    "https://api.vworld.kr/req/address",
                    params={
                        "service": "address",
                        "request": "getcoord",
                        "version": "2.0",
                        "crs": "epsg:4326",
                        "address": q_clean,
                        "refine": "true",
                        "simple": "false",
                        "format": "json",
                        "type": addr_type,
                        "key": key,
                    },
                    headers=_HEADERS,
                    timeout=_TIMEOUT,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if data.get("response", {}).get("status") == "OK":
                        pt = data["response"]["result"]["point"]
                        refined = data["response"].get("refined", {}).get("text", q_clean)
                        best = {
                            "ok": True,
                            "source": "VWorld Address API",
                            "query": q_clean,
                            "title": refined,
                            "address": refined,
                            "lat": float(pt["y"]),
                            "lng": float(pt["x"]),
                        }
                        break
            except Exception:
                continue

    res = best or {"ok": False, "query": q_clean, "reason": "VWorld 위치 검색 결과 없음"}
    if len(_SEARCH_CACHE) >= _CACHE_MAX:
        _SEARCH_CACHE.clear()
    _SEARCH_CACHE[cache_key] = dict(res)
    return res
