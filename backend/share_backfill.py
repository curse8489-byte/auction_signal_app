"""공유지분(지분매각) 정밀 판별 & 고속 병렬 백필 (v36).

근거 우선순위 (가짜 추정 금지 — 100% 실제 공적 근거만 사용):
  1) 온비드 공식 등기권리목록(rgstPrmrInfList)에 권리종류 '공유자'가 등재 → 타 공유자 존재(확정 지분매각)
  2) 원문(물건명·비고·감정평가서·명세서)에 '공유지분/지분매각/소유권의 일부/(공유자) N분의 M' 명시
  3) 국토부 VWorld 토지·임야대장(getPossessionAttr) 소유자 2명 이상 (raw cnrsPsnCo >= 1 → 총 소유자 = cnrsPsnCo + 1명):
     - 온비드 압류재산(비집합건물): 체납자 소유분 압류 공매 → is_share=1 (공유지분 · 소유자 N명)
     - 온비드 신탁·일반재산 / 대법원경매(비집합건물): 전체매각·공동담보 가능성 있으므로 is_share 강제 금지,
       대신 share_evidence에 '공유 필지(소유자 N명) — 원문 지분/전체 여부 확인' 정직 경고 저장
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from backend.config import DB_PATH

logger = logging.getLogger(__name__)

INACTIVE_STATUSES = (
    "낙찰", "낙찰/종결", "매각", "입찰마감", "입찰마감/종결", "종결", "취소", "취하", "기각",
    "목록제외", "목록제외(낙찰·취하·기일변경)", "목록제외(종결·취소)",
)

_COLLECTIVE_TYPES = ("아파트", "다세대", "빌라", "연립", "오피스텔", "도시형", "주상복합", "집합")
_COLLECTIVE_ADDR_RE = re.compile(
    r"(?:제?\d+\s*층\s*제?\d+\s*호|\d+\s*동\s*\d+\s*호|제\d+\s*호|상가\d*동|"
    r"아파트|오피스텔|지식산업센터|구분상가|집합건물|타운하우스|콘도미니엄)"
)
_EVIDENCE_HEADER = "[지분 판별 근거]"
_ONBID_TABLE_COOWNER_RE = re.compile(r"\|\s*공유자\s*\|")


def _ensure_columns(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(properties)")}
    if "share_checked" not in cols:
        conn.execute("ALTER TABLE properties ADD COLUMN share_checked INTEGER NOT NULL DEFAULT 0")
    if "share_evidence" not in cols:
        conn.execute("ALTER TABLE properties ADD COLUMN share_evidence TEXT NOT NULL DEFAULT ''")
    conn.commit()


def _is_onbid(row: dict[str, Any]) -> bool:
    src = str(row.get("source") or "")
    cn = str(row.get("case_number") or "")
    return "온비드" in src or cn.startswith("온비드")


def _is_onbid_seized(row: dict[str, Any]) -> bool:
    if not _is_onbid(row):
        return False
    blob = f"{row.get('title') or ''} {str(row.get('raw_text') or '')[:400]}"
    if "압류재산" in blob:
        return True
    if any(k in blob for k in ("신탁", "기타일반재산", "이용기관")):
        return False
    return True


def _is_collective(row: dict[str, Any]) -> bool:
    pt = str(row.get("property_type") or "")
    if any(t in pt for t in _COLLECTIVE_TYPES):
        return True
    addr_title = f"{row.get('address') or ''} {row.get('title') or ''}"
    return bool(_COLLECTIVE_ADDR_RE.search(addr_title))


def onbid_registry_coowner_evidence(registry_json: str, raw_text: str) -> str:
    """온비드 공식 등기권리목록에 '공유자'가 권리종류로 등재되어 있으면 근거 문자열 반환."""
    try:
        reg = json.loads(registry_json or "{}") if isinstance(registry_json, str) else (registry_json or {})
    except Exception:
        reg = {}
    for ent in (reg.get("entries") or []):
        if not isinstance(ent, dict):
            continue
        right = str(ent.get("right") or "")
        note = str(ent.get("note") or "")
        if "공유자" in right:
            return f"온비드 공식 등기권리목록에 권리종류 '공유자({ent.get('holder') or '-'})' 등재"
        m = re.search(r"공유자\s*권리자\s*:\s*([^\s]+)", note)
        if m:
            return f"온비드 공식 등기권리목록에 권리종류 '공유자({m.group(1)})' 등재"
    raw = str(raw_text or "")
    m2 = re.search(r"공유자\s*권리자\s*:\s*([^\s]+)", raw)
    if m2:
        return f"온비드 공식 등기권리목록에 권리종류 '공유자({m2.group(1)})' 등재"
    if _ONBID_TABLE_COOWNER_RE.search(raw):
        return "온비드 공식 등기권리목록에 권리종류 '공유자' 등재"
    return ""


def _strip_self_generated(raw: str) -> str:
    txt = re.sub(r"\[온비드 공매재산명세서[\s\S]*$", "", str(raw or ""))
    txt = re.sub(r"\[지분 판별 근거\][^\n]*\n?", "", txt)
    return txt


def find_share_evidence(row: dict[str, Any], possession: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return {is_share, ratio, co_owners, evidence, warn} using only real official evidence."""
    from backend.signal_engine import detect_co_ownership_share

    raw = str(row.get("raw_text") or "")
    title = str(row.get("title") or "")
    co = int((possession or {}).get("cnrsPsnCo") or 0)
    posesn = str((possession or {}).get("posesnSeCodeNm") or "").strip()

    # 1) 온비드 공식 등기권리목록 '공유자'
    if _is_onbid(row):
        ev = onbid_registry_coowner_evidence(row.get("registry_analysis") or "", raw)
        if ev:
            det = detect_co_ownership_share(_strip_self_generated(raw))
            extra_co = f" · 국토부 대장 소유자 {co}명" if co >= 2 else ""
            return {
                "is_share": True,
                "ratio": det.get("share_ratio") or (f"소유자 {co}명" if co >= 2 else ""),
                "co_owners": co,
                "evidence": ev + extra_co + " → 타 공유자 존재(지분 매각)",
                "warn": "",
            }

    # 2) 원문 명시 (제목 + 비고 + 감정평가서/명세서)
    det = detect_co_ownership_share(title + "\n" + _strip_self_generated(raw))
    if det.get("is_share"):
        extra_co = f" · 국토부 대장 소유자 {co}명" if co >= 2 else ""
        return {
            "is_share": True,
            "ratio": det.get("share_ratio") or (f"소유자 {co}명" if co >= 2 else ""),
            "co_owners": co,
            "evidence": f"원문 기재: '{det.get('excerpt', '')[:70]}'{extra_co}",
            "warn": "",
        }

    # 3) 국토부 VWorld 토지·임야대장 소유자 2명 이상 (비집합건물)
    if co >= 2 and not _is_collective(row):
        msg = f"국토부 VWorld 토지·임야대장 소유자 {co}명 공유 필지({posesn or '개인/법인'})"
        if _is_onbid_seized(row):
            return {
                "is_share": True,
                "ratio": f"소유자 {co}명",
                "co_owners": co,
                "evidence": msg + " → 압류재산 지분 매각(공매재산명세서 지분비율 확인)",
                "warn": "",
            }
        return {
            "is_share": False,
            "ratio": "",
            "co_owners": co,
            "evidence": "",
            "warn": f"공유 필지({msg}) — 지분매각/전체매각 여부 매각명세서·등기 확인 필수",
        }

    return {"is_share": False, "ratio": "", "co_owners": co, "evidence": "", "warn": ""}


def _apply_share(conn: sqlite3.Connection, row: dict[str, Any], res: dict[str, Any]) -> None:
    from backend.signal_engine import analyze_property_text

    ratio = res.get("ratio") or ""
    evidence = res.get("evidence") or ""
    tag = f"공유지분({ratio})" if ratio else "공유지분"
    raw = str(row.get("raw_text") or "")
    raw = re.sub(r"\[지분 판별 근거\][^\n]*\n?", "", raw)
    # Also fix any previously written false negative line inside raw_text
    raw = raw.replace(
        "지분판별: 공유지분 특이사항 없음 (전체 매각 추정 — 원문 확인 권장)",
        f"지분판별: 공유지분 매각 — {evidence}",
    )
    ev_line = f"{_EVIDENCE_HEADER} 공유지분 매각 — {evidence}"
    new_raw = ev_line + "\n" + raw.lstrip()

    try:
        rights = json.loads(row.get("special_rights") or "[]")
        if not isinstance(rights, list):
            rights = []
    except Exception:
        rights = []

    updates: dict[str, Any] = {
        "is_share": 1,
        "raw_text": new_raw,
        "share_evidence": evidence,
        "share_checked": 1,
    }

    if str(row.get("analysis_engine") or "rule") == "rule":
        meta = {k: row.get(k) for k in (
            "case_number", "source", "title", "region", "address", "property_type", "appraisal_price",
            "min_price", "fail_count", "court_name", "sale_date", "land_area_m2", "building_area_m2",
            "status", "farmland_cert_required", "has_road_access", "road_status", "road_side_raw",
            "occupancy_note", "pnu",
        )}
        meta["is_share"] = 1
        try:
            ana = analyze_property_text(raw_text=new_raw, metadata=meta, use_gemini=False)
            new_rights = [r for r in (ana.get("special_rights") or []) if r]
            for r in rights:
                if r not in new_rights and "지분" not in str(r):
                    new_rights.append(r)
            # Ensure rich share tag (with ratio or co-owner count) is first
            new_rights = [r for r in new_rights if not (str(r) == "공유지분" and tag != "공유지분")]
            if not any("지분" in str(r) for r in new_rights):
                new_rights.insert(0, tag)
            updates.update({
                "special_rights": json.dumps(new_rights, ensure_ascii=False),
                "signal_grade": ana.get("signal_grade") or row.get("signal_grade"),
                "signal_score": ana.get("signal_score") if ana.get("signal_score") is not None else row.get("signal_score"),
                "signal_summary": ana.get("signal_summary") or row.get("signal_summary"),
                "signal_reasons": json.dumps(ana.get("signal_reasons") or [], ensure_ascii=False),
                "precedents": json.dumps(ana.get("precedents") or [], ensure_ascii=False),
                "checklist": json.dumps(ana.get("checklist") or [], ensure_ascii=False),
            })
        except Exception as exc:
            logger.warning("share re-analysis failed for %s: %s", row.get("case_number"), exc)

    if "special_rights" not in updates:
        rights = [r for r in rights if not (str(r) == "공유지분" and tag != "공유지분")]
        if not any("지분" in str(r) for r in rights):
            rights.insert(0, tag)
        updates["special_rights"] = json.dumps(rights, ensure_ascii=False)

    sets = ", ".join(f"{k} = ?" for k in updates)
    conn.execute(f"UPDATE properties SET {sets} WHERE id = ?", [*updates.values(), row["id"]])


def backfill_share_flags(
    db_path: str | None = None,
    use_vworld: bool = True,
    onbid_seized_only_vworld: bool = True,
    max_vworld: int = 2000,
    workers: int = 8,
    fix_coords: bool = False,
    only_ids: list[int] | None = None,
) -> dict[str, Any]:
    from backend.parcel_intel import _fetch_possession_attr, _resolve_pnu_and_coords, _resolve_vworld_key

    conn = sqlite3.connect(str(db_path or DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    _ensure_columns(conn)
    vkey = _resolve_vworld_key("") if use_vworld else ""

    ph = ",".join("?" for _ in INACTIVE_STATUSES)
    sql = f"SELECT * FROM properties WHERE status NOT IN ({ph})"
    params: list[Any] = list(INACTIVE_STATUSES)
    if only_ids:
        sql += f" AND id IN ({','.join('?' for _ in only_ids)})"
        params += list(only_ids)
    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]

    stats: dict[str, Any] = {
        "scanned": len(rows),
        "newly_share": 0,
        "updated_evidence": 0,
        "by_onbid_registry": 0,
        "by_text": 0,
        "by_vworld": 0,
        "court_coowned_warn": 0,
        "vworld_calls": 0,
        "coords_fixed": 0,
        "samples": [],
    }

    # Phase 1: Fast local text + Onbid registry check on ALL active rows
    vworld_candidates: list[dict[str, Any]] = []
    for row in rows:
        res = find_share_evidence(row, None)
        if res["is_share"]:
            was_share = int(row.get("is_share") or 0) == 1
            if not was_share or not str(row.get("share_evidence") or "").strip():
                _apply_share(conn, row, res)
                if not was_share:
                    stats["newly_share"] += 1
                    ev = res["evidence"]
                    if ev.startswith("온비드 공식"):
                        stats["by_onbid_registry"] += 1
                    else:
                        stats["by_text"] += 1
                    if len(stats["samples"]) < 15:
                        stats["samples"].append(f"{row.get('case_number')} | {row.get('address')} | {ev}")
                else:
                    stats["updated_evidence"] += 1
            continue

        # Queue for VWorld possession check
        pnu = str(row.get("pnu") or "").strip()
        if (
            use_vworld and vkey
            and int(row.get("share_checked") or 0) == 0
            and len(pnu) == 19 and pnu.isdigit()
            and not _is_collective(row)
            and (not onbid_seized_only_vworld or _is_onbid_seized(row))
        ):
            vworld_candidates.append(row)

    conn.commit()

    # Phase 2: Concurrent VWorld getPossessionAttr check (8 threads, zero DB lock contention)
    target_cands = vworld_candidates[:max_vworld]
    if target_cands and vkey:
        def _query_one(r: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], tuple[float, float] | None]:
            pnu = str(r.get("pnu") or "").strip()
            pos = _fetch_possession_attr(pnu, vkey)
            coords: tuple[float, float] | None = None
            if fix_coords and not (float(r.get("lat") or 0) and float(r.get("lng") or 0)):
                try:
                    _p, la, ln = _resolve_pnu_and_coords(r, vkey)
                    if 32.0 < la < 39.5 and 124.0 < ln < 132.5:
                        coords = (la, ln)
                except Exception:
                    pass
            return r, pos, coords

        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futs = [pool.submit(_query_one, r) for r in target_cands]
            for idx, fut in enumerate(as_completed(futs), 1):
                try:
                    row, pos, coords = fut.result()
                except Exception:
                    continue
                stats["vworld_calls"] += 1
                if coords:
                    conn.execute("UPDATE properties SET lat = ?, lng = ?, coord_verified = 1 WHERE id = ?", (coords[0], coords[1], row["id"]))
                    stats["coords_fixed"] += 1
                res = find_share_evidence(row, pos)
                if res["is_share"]:
                    was_share = int(row.get("is_share") or 0) == 1
                    _apply_share(conn, row, res)
                    if not was_share:
                        stats["newly_share"] += 1
                        stats["by_vworld"] += 1
                        if len(stats["samples"]) < 15:
                            stats["samples"].append(f"{row.get('case_number')} | {row.get('address')} | {res['evidence']}")
                else:
                    if res.get("warn"):
                        stats["court_coowned_warn"] += 1
                    conn.execute(
                        "UPDATE properties SET share_checked = 1, share_evidence = ? WHERE id = ?",
                        (res.get("warn") or "", row["id"]),
                    )
                if idx % 100 == 0:
                    conn.commit()
        conn.commit()

    conn.close()
    return stats


if __name__ == "__main__":
    import sys
    out = backfill_share_flags(use_vworld="--no-vworld" not in sys.argv)
    print(json.dumps(out, ensure_ascii=False, indent=2))
