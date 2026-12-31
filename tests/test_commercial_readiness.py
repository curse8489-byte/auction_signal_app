"""Commercial Readiness Test Suite: Security Headers, Request Tracing, Secret Redaction, Routers & Data Integrity."""

from __future__ import annotations

from pathlib import Path
from fastapi.testclient import TestClient

from backend.core.db_adapter import get_db_status, translate_placeholders
from backend.core.logging_config import LOGS_DIR, redact_secrets
from backend.core.security import create_access_token, decode_access_token, hash_password, verify_password
from backend.database import _connect
from backend.main import app


def test_secret_redaction() -> None:
    sample = "Failed GET https://api.test/x?serviceKey=SECRET123456&api_key=AIzaSyABCDEFGHIJKLMNOPQRSTUVWXYZ1234567"
    redacted = redact_secrets(sample)
    assert "SECRET123456" not in redacted
    assert "AIzaSyABCDEF" not in redacted
    assert "serviceKey=***" in redacted


def test_security_headers_and_request_tracing() -> None:
    client = TestClient(app)
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.headers.get("X-Request-ID")
    assert r.headers.get("X-Process-Time-Ms")
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    assert r.headers.get("X-Frame-Options") == "SAMEORIGIN"
    assert r.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"


def test_system_integrity_and_logs() -> None:
    client = TestClient(app)
    r = client.get("/api/system/integrity")
    assert r.status_code == 200
    data = r.json()
    assert data["active_real_estate"] > 0
    assert data["zero_price_anomalies"] == 0
    assert data["coord_coverage_pct"] >= 98.0
    assert (LOGS_DIR / "app.log").exists()


def test_migrated_routers_still_work() -> None:
    client = TestClient(app)
    r_enr = client.get("/api/enricher/status")
    assert r_enr.status_code == 200
    assert "coverage" in r_enr.json()

    r_ask = client.post("/api/properties/1046/ask-ai", json={"question": "허가 가능 용도는?", "history": []})
    assert r_ask.status_code == 200
    assert r_ask.json().get("ok") is True


def test_phase2_auth_encryption_and_postgres_readiness() -> None:
    # 1. scrypt password hashing & constant-time verification
    h1 = hash_password("StrongPass!2026")
    h2 = hash_password("StrongPass!2026")
    assert h1.startswith("scrypt$") and h1 != h2  # unique random salt per hash
    assert verify_password("StrongPass!2026", h1) is True
    assert verify_password("WrongPass", h1) is False

    # 2. JWT sign + tamper detection
    tok = create_access_token(user_id=999, email="tester@example.com", role="user", plan="pro")
    claims = decode_access_token(tok)
    assert claims and claims["sub"] == "999" and claims["plan"] == "pro"
    assert decode_access_token(tok[:-3] + "XXX") is None

    # 3. Full /api/auth/register -> /login -> /me flow (with DB cleanup)
    test_email = "phase2_qa_test@example.com"
    conn = _connect()
    conn.execute("DELETE FROM users WHERE email = ?", (test_email,))
    conn.commit()
    conn.close()

    client = TestClient(app)
    try:
        r_reg = client.post("/api/auth/register", json={"email": test_email, "password": "TestPassword123!", "display_name": "QA테스터"})
        assert r_reg.status_code == 200
        reg_data = r_reg.json()
        assert reg_data["ok"] and reg_data["access_token"]
        assert "password_hash" not in reg_data["user"]

        r_dup = client.post("/api/auth/register", json={"email": test_email, "password": "TestPassword123!"})
        assert r_dup.status_code == 409

        r_bad = client.post("/api/auth/login", json={"email": test_email, "password": "WrongPassword!"})
        assert r_bad.status_code == 401

        r_login = client.post("/api/auth/login", json={"email": test_email, "password": "TestPassword123!"})
        assert r_login.status_code == 200
        token = r_login.json()["access_token"]

        r_me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert r_me.status_code == 200
        assert r_me.json()["user"]["email"] == test_email
        assert "password_hash" not in r_me.json()["user"]
    finally:
        conn = _connect()
        conn.execute("DELETE FROM users WHERE email = ?", (test_email,))
        conn.commit()
        conn.close()

    # 4. PostgreSQL adapter & DDL schema check
    db_st = get_db_status()
    assert db_st["migration_ready"] is True
    assert translate_placeholders("SELECT * FROM users WHERE id = ?", "postgresql") == "SELECT * FROM users WHERE id = %s"
    schema_sql = Path("backend/migrations/postgres_schema.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS users" in schema_sql
    assert "CREATE TABLE IF NOT EXISTS subscriptions" in schema_sql
    assert "CREATE TABLE IF NOT EXISTS properties" in schema_sql


def test_phase3_billing_plans_and_checkout() -> None:
    client = TestClient(app)
    r_plans = client.get("/api/billing/plans")
    assert r_plans.status_code == 200
    plans = r_plans.json().get("plans") or []
    assert len(plans) == 3

    # Unauthenticated checkout must return 401
    r_unauth = client.post("/api/billing/checkout", json={"plan_code": "pro_monthly", "provider": "portone"})
    assert r_unauth.status_code == 401


if __name__ == "__main__":
    test_secret_redaction()
    test_security_headers_and_request_tracing()
    test_system_integrity_and_logs()
    test_migrated_routers_still_work()
    test_phase2_auth_encryption_and_postgres_readiness()
    test_phase3_billing_plans_and_checkout()
    print("ALL COMMERCIAL READINESS PHASE-1, 2 & 3 TESTS PASSED!")
