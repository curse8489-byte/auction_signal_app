"""Commercial Readiness Test Suite: Security Headers, Request Tracing, Secret Redaction, Routers & Data Integrity."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.core.logging_config import LOGS_DIR, redact_secrets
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


if __name__ == "__main__":
    test_secret_redaction()
    test_security_headers_and_request_tracing()
    test_system_integrity_and_logs()
    test_migrated_routers_still_work()
    print("ALL COMMERCIAL READINESS PHASE-1 TESTS PASSED!")
