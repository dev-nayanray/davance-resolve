"""Security middleware — rate limiting + log redaction (Task 09).

Rate limiting:
  - Per-IP limits on auth endpoints (login, refresh).
  - Per-token limits on controller/worker endpoints.
  - Configurable via environment variables.

Log redaction:
  - Filters that strip known secret patterns from log messages.
  - Prevents accidental exposure of API keys, tokens, passwords.
"""
from __future__ import annotations

import re
import sys
import time
from collections import defaultdict
from typing import Callable, Dict, Optional

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from loguru import logger


# ─── Rate limiting ────────────────────────────────────────────────────────


def _client_key(request: Request) -> str:
    """Who is asking: the signed-in user if the token is valid, otherwise the address.

    The dashboard reaches the API through its own proxy, so every browser has
    the same address. Counting per user keeps one busy person (or many tabs)
    from blocking everyone else.
    """
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        try:
            from app.auth.jwt import decode_token

            payload = decode_token(header[7:].strip())
            if payload.get("type") == "access" and payload.get("sub"):
                return f"user:{payload['sub']}"
        except Exception:  # noqa: BLE001 - an invalid token is counted per address
            pass
    return f"addr:{request.client.host if request.client else 'unknown'}"


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Simple in-memory rate limiter, per signed-in user or per address.

    For production with multiple workers, use a Redis-backed limiter (slowapi).
    For a single-process backend, this is sufficient.

    Limits:
      - /auth/login: 5 requests per 60s per IP.
      - /auth/refresh: 10 requests per 60s per IP.
      - All other endpoints: RATE_LIMIT_PER_USER per user, RATE_LIMIT_PER_ADDRESS otherwise.
    Wrong passwords are limited per account in the login route.
    """

    def __init__(
        self, app, login_limit: int = 30, refresh_limit: int = 60, global_limit: Optional[int] = None, window: int = 60,
        user_limit: Optional[int] = None, address_limit: Optional[int] = None,
    ):
        super().__init__(app)
        from app.config import get_settings

        settings = get_settings()
        self.login_limit = login_limit
        self.refresh_limit = refresh_limit
        self.global_limit = global_limit
        self.user_limit = user_limit or settings.RATE_LIMIT_PER_USER
        self.address_limit = address_limit or settings.RATE_LIMIT_PER_ADDRESS
        self.window = window
        self._counts: Dict[str, Dict[str, list]] = defaultdict(lambda: {"login": [], "refresh": [], "global": []})

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        client_ip = _client_key(request)
        path = request.url.path
        now = time.time()

        # Clean old entries; forget callers that have gone quiet.
        for key in list(self._counts):
            for bucket in self._counts[key]:
                self._counts[key][bucket] = [t for t in self._counts[key][bucket] if now - t < self.window]
            if not any(self._counts[key].values()):
                del self._counts[key]

        # Determine the bucket.
        if path == "/auth/login":
            bucket = "login"
            limit = self.login_limit
        elif path == "/auth/refresh":
            bucket = "refresh"
            limit = self.refresh_limit
        else:
            bucket = "global"
            limit = self.global_limit or (self.user_limit if client_ip.startswith("user:") else self.address_limit)

        # Check the limit.
        if len(self._counts[client_ip][bucket]) >= limit:
            return JSONResponse(
                status_code=429,
                content={"detail": "Rate limit exceeded. Try again later."},
                headers={"Retry-After": str(self.window)},
            )

        # Record the request.
        self._counts[client_ip][bucket].append(now)

        return await call_next(request)


# ─── Log redaction ────────────────────────────────────────────────────────


# Patterns that look like secrets — will be replaced with [REDACTED] in logs.
_SECRET_PATTERNS = [
    # API keys (sk-..., key-..., etc.)
    re.compile(r'(sk-[a-zA-Z0-9]{20,})', re.IGNORECASE),
    re.compile(r'(key-[a-zA-Z0-9]{20,})', re.IGNORECASE),
    # Bearer tokens
    re.compile(r'(Bearer\s+[a-zA-Z0-9\-._~+\/=]{20,})', re.IGNORECASE),
    # Passwords in URLs (postgresql://user:password@host)
    re.compile(r'(://[^:\s]+:)([^@\s]+)(@)', re.IGNORECASE),
    # JWT tokens (eyJ...)
    re.compile(r'(eyJ[a-zA-Z0-9\-._~+\/+=]{20,})', re.IGNORECASE),
    # Generic long hex strings (likely SHA-256 or API keys)
    re.compile(r'([a-f0-9]{64})', re.IGNORECASE),
]


def redact_secrets(message: str) -> str:
    """Replace known secret patterns in a log message with [REDACTED]."""
    for pattern in _SECRET_PATTERNS:
        if pattern.groups > 1:
            # Multi-group pattern (e.g., URL passwords).
            message = pattern.sub(r'\1[REDACTED]\3', message)
        else:
            message = pattern.sub('[REDACTED]', message)
    return message


class RedactingFilter:
    """Loguru filter that redacts secrets from log messages."""

    def __init__(self):
        self._original = None

    def __call__(self, record):
        record["message"] = redact_secrets(record["message"])
        return True


def setup_log_redaction() -> None:
    """Redact secrets from the loguru output that is actually written.

    Loguru filters are per-sink and every sink receives its own copy of the
    record, so a filter only protects the sink it is attached to. Replace the
    default (unfiltered) stderr handler with an equivalent filtering one;
    attaching the filter to an extra sink leaves the real logs untouched.
    """
    logger.remove()
    logger.add(sys.stderr, filter=RedactingFilter())
