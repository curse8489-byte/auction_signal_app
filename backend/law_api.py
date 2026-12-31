"""National Law Information Center (법제처 국가법령정보센터 DRF Open API) Adapter + Local Cache.

- Zero crash when LAW_API_OC is not configured: cleanly returns live_connected=False so callers
  fall back seamlessly to local legal_kb precedents + municipal slope ordinances.
- When LAW_API_OC is set in .env or app_settings, fetches live municipal ordinances (target=ordin)
  and Supreme Court precedents (target=prec) with a 7-day local disk cache under data/law_cache/.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

import requests

from backend.config import DATA_DIR

LAW_CACHE_DIR = DATA_DIR / "law_cache"
_DRF_SEARCH_URL = "https://www.law.go.kr/DRF/lawSearch.do"
_CACHE_TTL_SEC = 7 * 24 * 3600
_TIMEOUT_SEC = 6


def _get_effective_law_oc(explicit_oc: str = "") -> str:
    oc = (explicit_oc or "").strip()
    if oc:
        return oc
    try:
        from backend.database import get_setting

        db_oc = (get_setting("law_api_oc", "") or "").strip()
        if db_oc:
            return db_oc
    except Exception:
        pass
    return (os.getenv("LAW_API_OC", "") or "").strip()


def _cache_read(cache_key: str) -> dict[str, Any] | None:
    try:
        p = LAW_CACHE_DIR / f"{cache_key}.json"
        if not p.exists():
            return None
        if (time.time() - p.stat().st_mtime) > _CACHE_TTL_SEC:
            return None
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def _cache_write(cache_key: str, payload: dict[str, Any]) -> None:
    try:
        LAW_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        p = LAW_CACHE_DIR / f"{cache_key}.json"
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _search_drf(target: str, query: str, oc: str, display: int = 3) -> list[dict[str, str]]:
    clean_q = (query or "").strip()
    if not clean_q or not oc:
        return []
    key = hashlib.sha1(f"{target}:{clean_q}:{display}".encode("utf-8")).hexdigest()[:20]
    cached = _cache_read(key)
    if cached is not None:
        return cached.get("items") or []

    items: list[dict[str, str]] = []
    try:
        resp = requests.get(
            _DRF_SEARCH_URL,
            params={
                "OC": oc,
                "target": target,
                "type": "JSON",
                "display": str(display),
                "query": clean_q,
            },
            timeout=_TIMEOUT_SEC,
        )
        if resp.status_code != 200:
            return []
        data = resp.json()
        if target == "ordin":
            root = data.get("OrdinSearch") or {}
            raw_list = root.get("law") or []
            if isinstance(raw_list, dict):
                raw_list = [raw_list]
            for row in raw_list[:display]:
                if not isinstance(row, dict):
                    continue
                items.append(
                    {
                        "name": str(row.get("자치법규명") or "").strip(),
                        "org": str(row.get("지자체기관명") or "").strip(),
                        "effective_date": str(row.get("시행일자") or "").strip(),
                        "link": f"https://www.law.go.kr{row.get('자치법규상세링크')}"
                        if row.get("자치법규상세링크")
                        else "",
                    }
                )
        elif target == "prec":
            root = data.get("PrecSearch") or {}
            raw_list = root.get("prec") or []
            if isinstance(raw_list, dict):
                raw_list = [raw_list]
            for row in raw_list[:display]:
                if not isinstance(row, dict):
                    continue
                items.append(
                    {
                        "case_no": str(row.get("사건번호") or "").strip(),
                        "title": str(row.get("사건명") or "").strip(),
                        "court": str(row.get("법원명") or "").strip(),
                        "date": str(row.get("선고일자") or "").strip(),
                        "link": f"https://www.law.go.kr{row.get('판례상세링크')}"
                        if row.get("판례상세링크")
                        else "",
                    }
                )
        _cache_write(key, {"items": items})
    except Exception:
        return []
    return items


def fetch_live_law_context(
    prop: dict[str, Any],
    *,
    ordinance_query: str = "",
    oc_id: str = "",
) -> dict[str, Any]:
    """Fetch live municipal ordinances & Supreme Court precedents via law.go.kr DRF API if LAW_API_OC is set."""
    oc = _get_effective_law_oc(oc_id)
    if not oc:
        return {
            "live_connected": False,
            "reason": "법제처 LAW_API_OC 미설정 (내장 판례·지자체 조례 기준 사용)",
            "ordinances": [],
            "precedents": [],
        }

    ord_q = (ordinance_query or str(prop.get("ordinance_query") or "")).strip()
    rights = [str(r).strip() for r in (prop.get("special_rights") or []) if str(r).strip()]
    prec_q = f"경매 {rights[0]}" if rights else f"부동산 경매 {prop.get('property_type') or ''}".strip()

    ordinances = _search_drf("ordin", ord_q, oc, display=3) if ord_q else []
    precedents = _search_drf("prec", prec_q, oc, display=3) if prec_q else []

    return {
        "live_connected": True,
        "reason": "법제처 Open API 실시간 조회 완료",
        "ordinances": ordinances,
        "precedents": precedents,
    }
