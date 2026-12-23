"""The service token of the Resolve controller and the publisher worker (machines, not people).

Checked as a dependency, so a request without it is refused before its body is even read (Phase 12 security review),
and compared in constant time.
"""
from __future__ import annotations

import hmac
from typing import Optional

from fastapi import Header, HTTPException, status

from app.config import get_settings


def service_token_ok(token: Optional[str]) -> bool:
    expected = get_settings().CONTROLLER_SERVICE_TOKEN
    return bool(token) and bool(expected) and hmac.compare_digest(token.encode(), expected.encode())


def require_service_token(x_service_token: Optional[str] = Header(default=None, alias="X-Service-Token")) -> None:
    if not service_token_ok(x_service_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid service token")
