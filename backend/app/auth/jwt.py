"""JWT token creation and verification.

Access tokens are short-lived (30 min default) and carry the user id,
email, and role. Refresh tokens are long-lived (7 days default) and carry
only the user id; they are rotated on each refresh.

Tokens are HS256-signed using `settings.JWT_SECRET`. The secret MUST be
set to a strong random value in production (see .env.example).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

import jwt

from app.config import get_settings

_ALGORITHM = "HS256"


def create_access_token(
    user_id: int,
    email: str,
    role: str,
    expires_minutes: Optional[int] = None,
) -> str:
    """Create a short-lived access token."""
    settings = get_settings()
    ttl = expires_minutes if expires_minutes is not None else settings.JWT_ACCESS_TTL_MINUTES
    now = datetime.now(timezone.utc)
    payload: Dict[str, Any] = {
        "sub": str(user_id),
        "email": email,
        "role": role,
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=ttl)).timestamp()),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=_ALGORITHM)


def create_refresh_token(user_id: int, expires_days: Optional[int] = None) -> str:
    """Create a long-lived refresh token (rotated on each use)."""
    settings = get_settings()
    ttl = expires_days if expires_days is not None else settings.JWT_REFRESH_TTL_DAYS
    now = datetime.now(timezone.utc)
    payload: Dict[str, Any] = {
        "sub": str(user_id),
        "type": "refresh",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(days=ttl)).timestamp()),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=_ALGORITHM)


def decode_token(token: str) -> Dict[str, Any]:
    """Decode and verify a JWT. Raises `jwt.PyJWTError` on failure."""
    settings = get_settings()
    return jwt.decode(token, settings.JWT_SECRET, algorithms=[_ALGORITHM])
