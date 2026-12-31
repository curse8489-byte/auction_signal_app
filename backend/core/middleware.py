"""Commercial Security Headers, Request Tracing, Rate Limiting & Safe Global Exception Handling."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections import defaultdict, deque
from typing import Callable

from fastapi import FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from backend.core.logging_config import redact_secrets

logger = logging.getLogger("auction.access")
err_logger = logging.getLogger("auction.error")


class _SlidingWindowRateLimiter:
    """In-memory per-IP sliding window rate limiter for heavy endpoints (AI, sync, uploads)."""

    def __init__(self, max_requests: int = 30, window_sec: float = 60.0) -> None:
        self.max_requests = max_requests
        self.window_sec = window_sec
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self.window_sec
        with self._lock:
            q = self._hits[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= self.max_requests:
                retry_after = max(1, int(self.window_sec - (now - q[0])))
                return False, retry_after
            q.append(now)
            # Prevent unbounded memory growth from random IPs
            if len(self._hits) > 5000:
                stale = [k for k, dq in self._hits.items() if not dq or dq[-1] < cutoff]
                for k in stale:
                    del self._hits[k]
            return True, 0


_HEAVY_LIMITER = _SlidingWindowRateLimiter(max_requests=30, window_sec=60.0)
_HEAVY_PATH_KEYWORDS = ("/ai-report", "/deep-ai-report", "/ask-ai", "/dropbox/upload", "/sync/")


class CommercialGuardMiddleware(BaseHTTPMiddleware):
    """Adds Request-ID, latency header, security headers, access logging, and heavy-API rate limiting."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        req_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
        request.state.request_id = req_id
        t0 = time.perf_counter()

        path = request.url.path or "/"
        client_ip = (
            (request.headers.get("CF-Connecting-IP") or "").strip()
            or (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
            or (request.client.host if request.client else "unknown")
        )

        # Rate-limit expensive AI / upload / sync endpoints per IP
        if request.method in ("POST", "PUT", "DELETE") and any(k in path for k in _HEAVY_PATH_KEYWORDS):
            allowed, retry_after = _HEAVY_LIMITER.allow(f"{client_ip}:{path}")
            if not allowed:
                err_logger.warning("Rate limit exceeded | req=%s ip=%s path=%s", req_id, client_ip, path)
                return JSONResponse(
                    status_code=429,
                    content={
                        "detail": "요청이 너무 많습니다. 잠시 후 다시 시도해 주세요.",
                        "request_id": req_id,
                        "retry_after_sec": retry_after,
                    },
                    headers={"Retry-After": str(retry_after), "X-Request-ID": req_id},
                )

        response = await call_next(request)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)

        # Standard commercial security headers (safe for same-origin PDF iframe & Leaflet tiles)
        response.headers.setdefault("X-Request-ID", req_id)
        response.headers.setdefault("X-Process-Time-Ms", str(elapsed_ms))
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")

        if path.startswith("/api/"):
            log_fn = err_logger.warning if response.status_code >= 400 else logger.info
            log_fn(
                "req=%s ip=%s %s %s -> %s (%.1fms)",
                req_id,
                client_ip,
                request.method,
                redact_secrets(path),
                response.status_code,
                elapsed_ms,
            )
        return response


def register_commercial_guards(app: FastAPI) -> None:
    """Attach GZip compression, CommercialGuardMiddleware, and safe global 500 exception handler."""
    app.add_middleware(GZipMiddleware, minimum_size=1000)
    app.add_middleware(CommercialGuardMiddleware)

    @app.exception_handler(Exception)
    async def _unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        req_id = getattr(request.state, "request_id", uuid.uuid4().hex[:12])
        err_logger.exception(
            "Unhandled server error | req=%s %s %s | %s",
            req_id,
            request.method,
            redact_secrets(request.url.path),
            redact_secrets(str(exc)),
        )
        return JSONResponse(
            status_code=500,
            content={
                "detail": "서버 처리 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.",
                "request_id": req_id,
            },
            headers={"X-Request-ID": req_id},
        )
