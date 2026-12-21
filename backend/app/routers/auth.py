"""Auth router — login, refresh, me."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

import threading
import time
from collections import defaultdict, deque

from fastapi import APIRouter, Cookie, Depends, HTTPException, Response, status
from pydantic import BaseModel, EmailStr
from sqlalchemy.orm import Session

from app.auth.jwt import create_access_token, create_refresh_token, decode_token
from app.auth.password import verify_password
from app.auth.rbac import CurrentUser, get_current_user
from app.db.base import get_db
from app.config import get_settings
from app.db.models import User, UserRole

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    role: str


class RefreshRequest(BaseModel):
    refresh_token: Optional[str] = None  # the dashboard sends the cookie instead


REFRESH_COOKIE = "davance_refresh"
_FAILURE_WINDOW = 15 * 60
_failures: dict[str, deque] = defaultdict(deque)
_failures_lock = threading.Lock()


def _set_refresh_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    secure = settings.AUTH_COOKIE_SECURE
    if secure is None:
        secure = settings.APP_ENV == "production"
    response.set_cookie(
        REFRESH_COOKIE, token, max_age=settings.JWT_REFRESH_TTL_DAYS * 86400, httponly=True,
        secure=secure, samesite="strict", path="/",
    )


def _recent_failures(email: str) -> deque:
    attempts = _failures[email]
    while attempts and time.time() - attempts[0] > _FAILURE_WINDOW:
        attempts.popleft()
    return attempts


class MeResponse(BaseModel):
    id: int
    email: str
    role: str
    display_name: Optional[str] = None


@router.post("/login", response_model=TokenResponse)
def login(req: LoginRequest, response: Response, db: Session = Depends(get_db)):
    """Email + password login. Returns tokens and sets the refresh cookie.

    After repeated wrong passwords the account is paused for 15 minutes, so
    guessing is slow without letting one person lock out everyone else.
    """
    email = req.email.lower()
    with _failures_lock:
        if len(_recent_failures(email)) >= get_settings().LOGIN_FAILURES_PER_ACCOUNT:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed sign-ins for this account. Try again in 15 minutes.",
                headers={"Retry-After": str(_FAILURE_WINDOW)},
            )
    user = db.query(User).filter(User.email == req.email).first()
    if (
        user is None or not user.is_active or user.role == UserRole.SERVICE
        or not verify_password(req.password, user.hashed_password)
    ):
        with _failures_lock:
            _failures[email].append(time.time())
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid credentials")
    with _failures_lock:
        _failures.pop(email, None)
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    access = create_access_token(user.id, user.email, user.role.value)
    refresh = create_refresh_token(user.id)
    _set_refresh_cookie(response, refresh)
    return TokenResponse(access_token=access, refresh_token=refresh, role=user.role.value)


@router.post("/refresh", response_model=TokenResponse)
def refresh(
    response: Response,
    req: Optional[RefreshRequest] = None,
    cookie_token: Optional[str] = Cookie(default=None, alias=REFRESH_COOKIE),
    db: Session = Depends(get_db),
):
    """Rotate a refresh token (from the body or the cookie) into a new pair."""
    token = (req.refresh_token if req else None) or cookie_token
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    try:
        payload = decode_token(token)
    except Exception:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid refresh token")
    if payload.get("type") != "refresh":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong token type")
    try:
        user_id = int(payload["sub"])
    except (KeyError, ValueError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token subject")
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User not found or inactive")
    access = create_access_token(user.id, user.email, user.role.value)
    new_refresh = create_refresh_token(user.id)
    _set_refresh_cookie(response, new_refresh)
    return TokenResponse(access_token=access, refresh_token=new_refresh, role=user.role.value)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response):
    """Forget the refresh cookie in this browser."""
    response.delete_cookie(REFRESH_COOKIE, path="/")
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/me", response_model=MeResponse)
def me(user: CurrentUser = Depends(get_current_user)):
    """Return the authenticated user's profile."""
    return MeResponse(id=user.id, email=user.email, role=user.role, display_name=user.db_user.display_name if user.db_user else None)
