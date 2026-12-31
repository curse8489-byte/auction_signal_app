"""User Authentication & Account Management Router (scrypt Password Hashing + JWT)."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from backend.core.security import create_access_token, decode_access_token, hash_password, verify_password
from backend.database import _connect

router = APIRouter(prefix="/api/auth", tags=["auth"])

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def ensure_users_table() -> None:
    conn = _connect()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                display_name TEXT DEFAULT '',
                role TEXT DEFAULT 'user',
                plan TEXT DEFAULT 'free',
                is_active INTEGER DEFAULT 1,
                created_at TEXT NOT NULL,
                last_login_at TEXT DEFAULT ''
            )
            """
        )
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email ON users(email)")
        conn.commit()
    finally:
        conn.close()


ensure_users_table()


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=120)
    password: str = Field(..., min_length=8, max_length=128)
    display_name: str = Field(default="", max_length=60)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=120)
    password: str = Field(..., min_length=1, max_length=128)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _extract_bearer(authorization: str | None) -> str:
    raw = (authorization or "").strip()
    if raw.lower().startswith("bearer "):
        return raw[7:].strip()
    return ""


def get_current_user_optional(authorization: str | None = Header(default=None)) -> dict[str, Any] | None:
    token = _extract_bearer(authorization)
    if not token:
        return None
    claims = decode_access_token(token)
    if not claims or not claims.get("sub"):
        return None
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT id, email, display_name, role, plan, is_active, created_at, last_login_at FROM users WHERE id = ?",
            (int(claims["sub"]),),
        ).fetchone()
        if not row or not int(row["is_active"] or 0):
            return None
        return dict(row)
    finally:
        conn.close()


def require_current_user(user: dict[str, Any] | None = Depends(get_current_user_optional)) -> dict[str, Any]:
    if not user:
        raise HTTPException(status_code=401, detail="로그인이 필요합니다. 유효한 인증 토큰을 전달해 주세요.")
    return user


@router.post("/register")
def api_auth_register(payload: RegisterRequest) -> dict[str, Any]:
    email = payload.email.strip().lower()
    if not _EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="올바른 이메일 형식을 입력해 주세요.")
    if len(payload.password) < 8:
        raise HTTPException(status_code=400, detail="비밀번호는 최소 8자 이상이어야 합니다.")

    pw_hash = hash_password(payload.password)
    display_name = payload.display_name.strip() or email.split("@")[0]
    now = _now_iso()

    conn = _connect()
    try:
        cur = conn.execute(
            """
            INSERT INTO users (email, password_hash, display_name, role, plan, is_active, created_at, last_login_at)
            VALUES (?, ?, ?, 'user', 'free', 1, ?, ?)
            """,
            (email, pw_hash, display_name, now, now),
        )
        conn.commit()
        uid = int(cur.lastrowid)
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="이미 가입된 이메일 주소입니다.")
    finally:
        conn.close()

    token = create_access_token(user_id=uid, email=email, role="user", plan="free")
    return {
        "ok": True,
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": uid,
            "email": email,
            "display_name": display_name,
            "role": "user",
            "plan": "free",
        },
    }


@router.post("/login")
def api_auth_login(payload: LoginRequest) -> dict[str, Any]:
    email = payload.email.strip().lower()
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT id, email, password_hash, display_name, role, plan, is_active FROM users WHERE email = ?",
            (email,),
        ).fetchone()
        if not row or not verify_password(payload.password, str(row["password_hash"] or "")):
            raise HTTPException(status_code=401, detail="이메일 또는 비밀번호가 올바르지 않습니다.")
        if not int(row["is_active"] or 0):
            raise HTTPException(status_code=403, detail="비활성화된 계정입니다.")
        now = _now_iso()
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now, int(row["id"])))
        conn.commit()
        uid = int(row["id"])
        role = str(row["role"] or "user")
        plan = str(row["plan"] or "free")
        display_name = str(row["display_name"] or "")
    finally:
        conn.close()

    token = create_access_token(user_id=uid, email=email, role=role, plan=plan)
    return {
        "ok": True,
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": uid,
            "email": email,
            "display_name": display_name,
            "role": role,
            "plan": plan,
        },
    }


@router.get("/me")
def api_auth_me(user: dict[str, Any] = Depends(require_current_user)) -> dict[str, Any]:
    return {"ok": True, "user": user}
