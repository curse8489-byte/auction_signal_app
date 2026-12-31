"""Fast parallel MOLIT VWorld Land-Use Zone & PrposArea (용도지역·지역지구등) indexer.

Populates REAL official VWorld `getLandUseAttr` data into SQLite columns:
- `prpos_area` (e.g. 계획관리지역, 생산관리지역, 보전관리지역, 농림지역, 자연녹지지역, 제1종일반주거지역...)
- `land_use_zones` (pipe-delimited official list, e.g. 가축사육제한구역|준보전산지|자연보전권역...)
- `land_use_checked` (1 when actually verified against MOLIT VWorld API, 0 otherwise)

Zero fake/estimated values: if VWorld returns empty for a parcel, `land_use_checked` stays 0.
"""

from __future__ import annotations

import os
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import requests

from backend.config import DB_PATH
from backend.database import _REAL_ESTATE_ONLY_SQL, _connect, init_db
from backend.pnu_resolver import normalize_pnu

_PRPOS_KEYWORDS = (
    "계획관리지역", "생산관리지역", "보전관리지역", "농림지역", "자연환경보전지역",
    "자연녹지지역", "생산녹지지역", "보전녹지지역",
    "제1종전용주거지역", "제2종전용주거지역", "제1종일반주거지역", "제2종일반주거지역",
    "제3종일반주거지역", "준주거지역",
    "중심상업지역", "일반상업지역", "근린상업지역", "유통상업지역",
    "전용공업지역", "일반공업지역", "준공업지역", "도시지역", "관리지역",
)


def _get_vworld_key() -> str:
    vk = (os.getenv("VWORLD_API_KEY") or "").strip()
    if vk:
        return vk
    env_p = Path(__file__).resolve().parent.parent / ".env"
    if env_p.exists():
        for ln in env_p.read_text(encoding="utf-8", errors="ignore").splitlines():
            if ln.strip().startswith("VWORLD_API_KEY="):
                return ln.split("=", 1)[1].strip().strip('"').strip("'")
    try:
        conn = _connect()
        row = conn.execute("SELECT value FROM app_settings WHERE key='vworld_api_key'").fetchone()
        conn.close()
        if row and row[0]:
            return str(row[0]).strip()
    except Exception:
        pass
    return ""


def _pick_primary_prpos(zone_names: list[str]) -> str:
    for kw in _PRPOS_KEYWORDS:
        for z in zone_names:
            if kw in z:
                return kw
    for z in zone_names:
        if z.endswith("지역") and "제한" not in z and "보호" not in z:
            return z
    return ""


def fetch_land_use_for_pnu(pnu: str, vworld_key: str, session: requests.Session | None = None) -> tuple[str, str, int]:
    """Return (prpos_area, land_use_zones_joined, checked_flag) from official MOLIT VWorld getLandUseAttr."""
    if not pnu or len(pnu) != 19 or not vworld_key:
        return "", "", 0
    sess = session or requests
    cand_pnus = [pnu]
    alt = "2" if pnu[10] == "1" else ("1" if pnu[10] == "2" else "")
    if alt:
        cand_pnus.append(pnu[:10] + alt + pnu[11:])

    for cp in cand_pnus:
        try:
            r = sess.get(
                "https://api.vworld.kr/ned/data/getLandUseAttr",
                params={
                    "pnu": cp,
                    "format": "json",
                    "numOfRows": "50",
                    "pageNo": "1",
                    "key": vworld_key,
                    "domain": "localhost",
                },
                timeout=8,
            )
            if r.status_code != 200:
                continue
            j = r.json() or {}
            fields = ((j.get("landUses") or {}).get("field")) or []
            if isinstance(fields, dict):
                fields = [fields]
            names = sorted({
                str(f.get("prposAreaDstrcCodeNm") or "").strip()
                for f in fields
                if str(f.get("prposAreaDstrcCodeNm") or "").strip()
            })
            if names:
                prpos = _pick_primary_prpos(names)
                return prpos, " | ".join(names), 1
        except Exception:
            continue
    return "", "", 0


def index_land_use_zones_batch(
    *,
    only_land_types: bool = True,
    max_items: int | None = None,
    max_workers: int = 16,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Batch-index official MOLIT VWorld land-use zones for unchecked active real-estate parcels."""
    init_db(db_path)
    vk = _get_vworld_key()
    if not vk:
        return {"ok": False, "error": "VWORLD_API_KEY가 설정되어 있지 않습니다."}

    conn = _connect(db_path)
    type_sql = "AND property_type IN ('임야','토지','농지','대지')" if only_land_types else ""
    limit_sql = f"LIMIT {int(max_items)}" if max_items else ""
    rows = conn.execute(
        f"""
        SELECT id, pnu, address, source FROM properties
        WHERE ({_REAL_ESTATE_ONLY_SQL})
          AND status NOT IN ('낙찰','낙찰/종결','매각','입찰마감','입찰마감/종결','종결','취소','취하','기각','목록제외','목록제외(낙찰·취하·기일변경)')
          AND COALESCE(land_use_checked, 0) = 0
          AND length(COALESCE(pnu, '')) = 19
          {type_sql}
        ORDER BY id ASC
        {limit_sql}
        """
    ).fetchall()
    conn.close()

    total = len(rows)
    if total == 0:
        return {"ok": True, "total_queued": 0, "indexed": 0, "gachuk_yes": 0, "gachuk_no": 0}

    t0 = time.perf_counter()
    indexed = 0
    gachuk_yes = 0
    gachuk_no = 0
    pending_updates: list[tuple[str, str, int, int]] = []

    def _worker(item: tuple[int, str, str, str]) -> tuple[int, str, str, int]:
        pid, pnu_raw, addr, src = item
        std_pnu = normalize_pnu(pnu_raw, addr, src) or pnu_raw
        prpos, zones_str, chk = fetch_land_use_for_pnu(std_pnu, vk)
        return pid, prpos, zones_str, chk

    work_items = [(int(r["id"]), str(r["pnu"] or ""), str(r["address"] or ""), str(r["source"] or "")) for r in rows]

    def _flush(buf: list[tuple[str, str, int, int]]) -> None:
        if not buf:
            return
        wconn = _connect(db_path)
        try:
            wconn.executemany(
                "UPDATE properties SET prpos_area = ?, land_use_zones = ?, land_use_checked = ? WHERE id = ?",
                buf,
            )
            wconn.commit()
        finally:
            wconn.close()
        buf.clear()

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = [pool.submit(_worker, it) for it in work_items]
        for fut in as_completed(futs):
            try:
                pid, prpos, zones_str, chk = fut.result()
                if chk:
                    indexed += 1
                    if "가축사육제한" in zones_str:
                        gachuk_yes += 1
                    else:
                        gachuk_no += 1
                    pending_updates.append((prpos, zones_str, 1, pid))
                    if len(pending_updates) >= 100:
                        _flush(pending_updates)
            except Exception:
                continue

    _flush(pending_updates)
    elapsed = round(time.perf_counter() - t0, 2)
    return {
        "ok": True,
        "total_queued": total,
        "indexed": indexed,
        "gachuk_yes": gachuk_yes,
        "gachuk_no": gachuk_no,
        "elapsed_sec": elapsed,
    }


if __name__ == "__main__":
    res = index_land_use_zones_batch(only_land_types=True, max_workers=16)
    print("LAND_USE_INDEX_RESULT:", res)
