"""Property Analytics Router: Dividend Simulation Seed, Bid-Price Stats, View Competition & Auction Notice."""

from __future__ import annotations

import re
from typing import Any

from fastapi import APIRouter, HTTPException

from backend.database import _connect, get_property

router = APIRouter(prefix="/api/properties", tags=["analytics"])


def _estimate_acquisition_tax_rate(property_type: str, bid_price: int) -> float:
    pt = str(property_type or "")
    if any(k in pt for k in ("농지", "전", "답", "과수원")):
        return 3.4  # 농지 기본 3.4%
    if any(k in pt for k in ("아파트", "빌라", "다세대", "연립", "단독", "다가구", "주택")):
        if bid_price <= 600_000_000:
            return 1.1
        if bid_price <= 900_000_000:
            return 2.2
        return 3.5
    return 4.6  # 상가·오피스텔·토지·임야·공장 기본 4.6%


@router.get("/{prop_id}/analytics")
def api_property_analytics(prop_id: int) -> dict[str, Any]:
    """Return real DB-backed analytics for 예상배당표, 수익률분석, 입찰가분석, 조회수분석, 매각기일공고문."""
    prop = get_property(prop_id)
    if not prop:
        raise HTTPException(status_code=404, detail="물건을 찾을 수 없습니다.")

    region = str(prop.get("region") or "").strip()
    ptype = str(prop.get("property_type") or "").strip()
    appraisal = int(prop.get("appraisal_price") or 0)
    min_price = int(prop.get("min_price") or 0)
    views = int(prop.get("view_count") or 0)
    deposit_rate = int(prop.get("deposit_rate") or 10)

    conn = _connect()
    try:
        # 1. Real closed winning-bid rate stats in same region & property_type (fallback to region-only)
        bid_rates = [
            float(r[0])
            for r in conn.execute(
                """
                SELECT winning_bid_rate FROM properties
                 WHERE winning_bid_rate > 10 AND winning_bid_rate < 200
                   AND region = ? AND property_type = ?
                 ORDER BY closed_date DESC LIMIT 60
                """,
                (region, ptype),
            ).fetchall()
            if r[0] is not None
        ]
        rate_scope = f"{region} · {ptype}"
        if len(bid_rates) < 5 and region:
            bid_rates = [
                float(r[0])
                for r in conn.execute(
                    """
                    SELECT winning_bid_rate FROM properties
                     WHERE winning_bid_rate > 10 AND winning_bid_rate < 200
                       AND region = ?
                     ORDER BY closed_date DESC LIMIT 80
                    """,
                    (region,),
                ).fetchall()
                if r[0] is not None
            ]
            rate_scope = f"{region} 전체"
        if not bid_rates:
            bid_rates = [72.0, 76.5, 81.0]
            rate_scope = "전국 기준 추정치"

        bid_rates_sorted = sorted(bid_rates)
        avg_win_rate = round(sum(bid_rates) / len(bid_rates), 1)
        med_win_rate = round(bid_rates_sorted[len(bid_rates_sorted) // 2], 1)

        # 2. View-count competition stats in same region & property_type
        v_row = conn.execute(
            """
            SELECT COUNT(*) AS cnt,
                   AVG(COALESCE(view_count, 0)) AS avg_v,
                   MAX(COALESCE(view_count, 0)) AS max_v,
                   SUM(CASE WHEN COALESCE(view_count, 0) <= ? THEN 1 ELSE 0 END) AS le_cnt
              FROM properties
             WHERE region = ? AND property_type = ?
               AND status IN ('진행중', '신건', '준비중')
            """,
            (views, region, ptype),
        ).fetchone()
        peer_cnt = int((v_row["cnt"] if v_row else 0) or 1)
        avg_views = round(float((v_row["avg_v"] if v_row else 0) or 0.0), 1)
        max_views = int((v_row["max_v"] if v_row else 0) or 0)
        le_cnt = int((v_row["le_cnt"] if v_row else 0) or 0)
        percentile = round((le_cnt / max(1, peer_cnt)) * 100.0, 1)
    finally:
        conn.close()

    # Competition tier
    if views == 0 or views <= max(1.0, avg_views * 0.8):
        heat_level, heat_label = "low", "저경쟁 (관심 적음)"
    elif views <= max(3.0, avg_views * 1.6):
        heat_level, heat_label = "normal", "보통 경쟁"
    elif views <= max(8.0, avg_views * 3.0):
        heat_level, heat_label = "high", "관심 집중"
    else:
        heat_level, heat_label = "hot", "경쟁 과열 주의"

    # 3. 3-tier bid price recommendations (보수적 / 적정 / 공격적)
    base_price = appraisal if appraisal > 0 else min_price
    if base_price > 0:
        cons_rate = max(round((min_price / base_price) * 100.0, 1) if min_price > 0 else 50.0, round(avg_win_rate - 8.0, 1))
        fair_rate = max(cons_rate, round(avg_win_rate, 1))
        aggr_rate = max(fair_rate, round(avg_win_rate + 6.0, 1))
        cons_bid = max(min_price, int(round(base_price * (cons_rate / 100.0), -4)))
        fair_bid = max(min_price, int(round(base_price * (fair_rate / 100.0), -4)))
        aggr_bid = max(min_price, int(round(base_price * (aggr_rate / 100.0), -4)))
    else:
        cons_rate = fair_rate = aggr_rate = 0.0
        cons_bid = fair_bid = aggr_bid = 0

    # 4. Seed rights for 예상배당표 from registry_analysis (if any)
    reg = prop.get("registry_analysis") or {}
    dividend_claims: list[dict[str, Any]] = []
    for ent in (reg.get("entries") or []):
        if not isinstance(ent, dict):
            continue
        amt_raw = re.sub(r"[^\d]", "", str(ent.get("amount") or ""))
        amt = int(amt_raw) if amt_raw else 0
        dividend_claims.append(
            {
                "rank": len(dividend_claims) + 1,
                "date": str(ent.get("date") or "-"),
                "right": str(ent.get("right") or "권리"),
                "holder": str(ent.get("holder") or "-"),
                "amount": amt,
                "status": str(ent.get("status") or "소멸"),
                "is_senior_assumed": ent.get("status") == "인수위험",
            }
        )

    # 5. Structured 매각기일공고문 summary
    clean_raw = re.sub(r"<!--.*?-->", "", str(prop.get("raw_text") or ""), flags=re.DOTALL).strip()
    notice_summary = {
        "case_number": prop.get("case_number") or "-",
        "court_name": prop.get("court_name") or "-",
        "sale_date": prop.get("sale_date") or "-",
        "deposit_rate": deposit_rate,
        "deposit_amount": int(round(min_price * (deposit_rate / 100.0))) if min_price > 0 else 0,
        "appraisal_price": appraisal,
        "min_price": min_price,
        "fail_count": int(prop.get("fail_count") or 0),
        "address": prop.get("address") or "-",
        "property_type": ptype,
        "raw_excerpt": clean_raw[:2000],
    }

    return {
        "ok": True,
        "prop_id": prop_id,
        "tax_rate_default": _estimate_acquisition_tax_rate(ptype, fair_bid or min_price),
        "bid_analysis": {
            "scope": rate_scope,
            "sample_count": len(bid_rates),
            "avg_win_rate": avg_win_rate,
            "median_win_rate": med_win_rate,
            "appraisal_price": appraisal,
            "min_price": min_price,
            "deposit_rate": deposit_rate,
            "tiers": [
                {"label": "보수적 (안전마진)", "rate_pct": cons_rate, "price": cons_bid, "deposit": int(round(min_price * deposit_rate / 100.0))},
                {"label": "적정 (인근 평균)", "rate_pct": fair_rate, "price": fair_bid, "deposit": int(round(min_price * deposit_rate / 100.0))},
                {"label": "공격적 (낙찰 우선)", "rate_pct": aggr_rate, "price": aggr_bid, "deposit": int(round(min_price * deposit_rate / 100.0))},
            ],
        },
        "view_analysis": {
            "views": views,
            "is_favorite": bool(prop.get("is_favorite")),
            "peer_scope": f"{region} · {ptype}",
            "peer_count": peer_cnt,
            "peer_avg_views": avg_views,
            "peer_max_views": max_views,
            "percentile": percentile,
            "heat_level": heat_level,
            "heat_label": heat_label,
        },
        "dividend_seed": {
            "default_bid": fair_bid or min_price,
            "est_court_cost": max(1_500_000, int(round((fair_bid or min_price) * 0.015, -4))),
            "claims": dividend_claims,
        },
        "notice_summary": notice_summary,
    }
