"""Commercial Authentication Security: scrypt Password Hashing & HS256 JWT Tokens.

- Zero C-compiler build issues on Windows/Linux (uses stdlib hashlib.scrypt + hmac + secrets).
- Passwords are NEVER stored or logged in plaintext; each user gets a unique 16-byte random salt.
- JWT signing secret is read from AUTH_JWT_SECRET (.env) or auto-generated locally in data/.jwt_secret.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any

from backend.config import DATA_DIR

_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_JWT_SECRET_FILE = DATA_DIR / ".jwt_secret"
_DEFAULT_TOKEN_TTL_SEC = 7 * 24 * 3600  # 7 days


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode((data + pad).encode("ascii"))


def _get_jwt_secret() -> bytes:
    env_sec = (os.getenv("AUTH_JWT_SECRET", "") or "").strip()
    if env_sec:
        return env_sec.encode("utf-8")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if _JWT_SECRET_FILE.exists():
        stored = _JWT_SECRET_FILE.read_text(encoding="utf-8").strip()
        if stored:
            return stored.encode("utf-8")
    generated = secrets.token_urlsafe(48)
    _JWT_SECRET_FILE.write_text(generated, encoding="utf-8")
    return generated.encode("utf-8")


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using salted scrypt (OWASP memory-hard KDF)."""
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(
        plain_password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64url_encode(salt)}${_b64url_encode(dk)}"


def verify_password(plain_password: str, stored_hash: str) -> bool:
    """Constant-time verification of a plaintext password against a stored scrypt hash."""
    try:
        parts = str(stored_hash or "").split("$")
        if len(parts) != 6 or parts[0] != "scrypt":
            return False
        n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
        salt = _b64url_decode(parts[4])
        expected = _b64url_decode(parts[5])
        actual = hashlib.scrypt(
            plain_password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
        )
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def create_access_token(
    *,
    user_id: int,
    email: str,
    role: str = "user",
    plan: str = "free",
    ttl_sec: int = _DEFAULT_TOKEN_TTL_SEC,
) -> str:
    """Issue a signed HS256 JWT access token."""
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": str(user_id),
        "email": email,
        "role": role,
        "plan": plan,
        "iat": now,
        "exp": now + max(60, int(ttl_sec)),
    }
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(_get_jwt_secret(), signing_input, hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


def decode_access_token(token: str) -> dict[str, Any] | None:
    """Verify HS256 signature and expiration; return claims dict or None if invalid/expired."""
    try:
        parts = str(token or "").strip().split(".")
        if len(parts) != 3:
            return None
        h_b64, p_b64, s_b64 = parts
        signing_input = f"{h_b64}.{p_b64}".encode("ascii")
        expected_sig = hmac.new(_get_jwt_secret(), signing_input, hashlib.sha256).digest()
        actual_sig = _b64url_decode(s_b64)
        if not hmac.compare_digest(actual_sig, expected_sig):
            return None
        payload = json.loads(_b64url_decode(p_b64).decode("utf-8"))
        if int(payload.get("exp") or 0) < int(time.time()):
            return None
        return payload
    except Exception:
        return None
