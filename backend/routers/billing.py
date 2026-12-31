"""Commercial Billing & Subscription Router (Phase 3 — PortOne / TossPayments Ready).

- Provides subscription plans (`GET /api/billing/plans`), checkout session creation (`POST /api/billing/checkout`),
  current user subscription status (`GET /api/billing/me`), and HMAC-verified PG webhook receiver
  (`POST /api/billing/webhook/portone`).
- Uses `PORTONE_WEBHOOK_SECRET` from `.env` for webhook signature verification.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from backend.database import _connect
from backend.routers.auth import require_current_user

router = APIRouter(prefix="/api/billing", tags=["billing"])

PLANS: dict[str, dict[str, Any]] = {
    "free": {
        "code": "free",
        "name": "무료 기본",
        "price_krw": 0,
        "period_days": 0,
        "features": ["전국 경·공매 검색 및 필터", "지도검색·재개발 구역 조회", "기본 1차 권리분석·건축물대장 무료 조회"],
    },
    "pro_monthly": {
        "code": "pro_monthly",
        "name": "프로 월간 구독",
        "price_krw": 29000,
        "period_days": 30,
        "features": [
            "AI 다차원 권리·도로·허가·수익 심층 리포트 무제한",
            "물건 전용 AI Q&A 및 실전 해결·주의 가이드",
            "관심지역·관심물건 서류 자동보강 우선 큐",
            "PDF 스캔본 OCR 자동 권리분석",
        ],
    },
    "pro_yearly": {
        "code": "pro_yearly",
        "name": "프로 연간 구독 (2개월 무료)",
        "price_krw": 290000,
        "period_days": 365,
        "features": [
            "프로 월간 구독 전체 기능 포함",
            "연간 2개월 할인 (월 24,166원)",
        ],
    },
}


def ensure_subscriptions_table() -> None:
    conn = _connect()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                provider TEXT DEFAULT 'portone',
                plan_code TEXT NOT NULL,
                status TEXT DEFAULT 'pending',
                amount_krw INTEGER DEFAULT 0,
                merchant_uid TEXT UNIQUE,
                pg_tx_id TEXT DEFAULT '',
                started_at TEXT DEFAULT '',
                expires_at TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_subs_user_status ON subscriptions(user_id, status)")
        conn.commit()
    finally:
        conn.close()


ensure_subscriptions_table()


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class CheckoutRequest(BaseModel):
    plan_code: str = Field(..., pattern="^(pro_monthly|pro_yearly)$")
    provider: str = Field(default="portone", pattern="^(portone|tosspayments)$")


@router.get("/plans")
def api_billing_plans() -> dict[str, Any]:
    return {
        "ok": True,
        "pg_configured": bool((os.getenv("PORTONE_API_SECRET", "") or os.getenv("TOSS_SECRET_KEY", "")).strip()),
        "plans": list(PLANS.values()),
    }


@router.get("/me")
def api_billing_me(user: dict[str, Any] = Depends(require_current_user)) -> dict[str, Any]:
    conn = _connect()
    try:
        rows = conn.execute(
            """
            SELECT id, provider, plan_code, status, amount_krw, merchant_uid, started_at, expires_at, created_at
              FROM subscriptions
             WHERE user_id = ?
             ORDER BY id DESC
             LIMIT 10
            """,
            (int(user["id"]),),
        ).fetchall()
        subs = [dict(r) for r in rows]
    finally:
        conn.close()
    return {"ok": True, "current_plan": user.get("plan") or "free", "subscriptions": subs}


@router.post("/checkout")
def api_billing_checkout(
    payload: CheckoutRequest,
    user: dict[str, Any] = Depends(require_current_user),
) -> dict[str, Any]:
    plan = PLANS.get(payload.plan_code)
    if not plan:
        raise HTTPException(status_code=400, detail="유효하지 않은 요금제입니다.")

    merchant_uid = f"ord_{user['id']}_{secrets.token_hex(6)}"
    now = _now_iso()
    conn = _connect()
    try:
        conn.execute(
            """
            INSERT INTO subscriptions (user_id, provider, plan_code, status, amount_krw, merchant_uid, created_at)
            VALUES (?, ?, ?, 'pending', ?, ?, ?)
            """,
            (int(user["id"]), payload.provider, plan["code"], int(plan["price_krw"]), merchant_uid, now),
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "ok": True,
        "merchant_uid": merchant_uid,
        "provider": payload.provider,
        "plan_code": plan["code"],
        "plan_name": plan["name"],
        "amount_krw": plan["price_krw"],
        "buyer_email": user.get("email"),
        "buyer_name": user.get("display_name"),
        "pg_ready": bool((os.getenv("PORTONE_STORE_ID", "") or os.getenv("TOSS_CLIENT_KEY", "")).strip()),
    }


@router.post("/webhook/portone")
async def api_billing_webhook_portone(
    request: Request,
    x_portone_signature: str | None = Header(default=None),
) -> dict[str, Any]:
    """HMAC-SHA256 verified PG webhook that activates subscription & upgrades user plan."""
    body = await request.body()
    secret = (os.getenv("PORTONE_WEBHOOK_SECRET", "") or "").strip()
    if not secret:
        raise HTTPException(status_code=503, detail="PORTONE_WEBHOOK_SECRET 미설정")

    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    if not x_portone_signature or not hmac.compare_digest(x_portone_signature.strip(), expected):
        raise HTTPException(status_code=401, detail="유효하지 않은 웹훅 서명입니다.")

    data = await request.json()
    merchant_uid = str(data.get("merchant_uid") or "").strip()
    tx_id = str(data.get("tx_id") or data.get("imp_uid") or "").strip()
    status = str(data.get("status") or "").lower()
    if not merchant_uid:
        raise HTTPException(status_code=400, detail="merchant_uid 누락")

    conn = _connect()
    try:
        row = conn.execute(
            "SELECT id, user_id, plan_code, amount_krw FROM subscriptions WHERE merchant_uid = ?",
            (merchant_uid,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="주문 정보를 찾을 수 없습니다.")
        if status in ("paid", "completed", "done"):
            plan = PLANS.get(str(row["plan_code"]), PLANS["pro_monthly"])
            now_dt = datetime.now(timezone.utc)
            exp_dt = now_dt + timedelta(days=int(plan.get("period_days") or 30))
            conn.execute(
                "UPDATE subscriptions SET status='active', pg_tx_id=?, started_at=?, expires_at=? WHERE id=?",
                (tx_id, now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"), exp_dt.strftime("%Y-%m-%dT%H:%M:%SZ"), int(row["id"])),
            )
            conn.execute("UPDATE users SET plan='pro' WHERE id=?", (int(row["user_id"]),))
            conn.commit()
            return {"ok": True, "activated": True, "merchant_uid": merchant_uid}
        elif status in ("cancelled", "failed", "refunded"):
            conn.execute("UPDATE subscriptions SET status=? WHERE id=?", (status, int(row["id"])))
            conn.commit()
            return {"ok": True, "activated": False, "status": status}
    finally:
        conn.close()
    return {"ok": True, "ignored": True}
