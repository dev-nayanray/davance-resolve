"""RBAC dependencies for FastAPI.

Roles:
    owner   — full control; the ONLY role that can APPROVE or PUBLISH.
    editor  — execute and fix tasks (transition FAILED→QUEUED after a fix;
              cannot approve).
    viewer  — read-only.
    service — restricted worker/controller access (controller-poll,
              task-consume); CANNOT log in via the dashboard.

`require_role(*roles)` returns a dependency that allows any of the given
roles. `require_owner` is a shortcut for the owner-only endpoints
(approvals, publish, agent config edits).
"""
from __future__ import annotations

from typing import Callable, Optional, Sequence

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.auth.jwt import decode_token
from app.db.base import get_db
from app.db.models import User, UserRole

_bearer = HTTPBearer(auto_error=False)


class CurrentUser:
    """Lightweight authenticated-user context passed to route handlers."""

    __slots__ = ("id", "email", "role", "db_user")

    def __init__(self, id: int, email: str, role: str, db_user: Optional[User] = None):
        self.id = id
        self.email = email
        self.role = role
        self.db_user = db_user

    @property
    def is_owner(self) -> bool:
        return self.role == UserRole.OWNER.value

    @property
    def is_editor(self) -> bool:
        return self.role == UserRole.EDITOR.value

    @property
    def is_viewer(self) -> bool:
        return self.role == UserRole.VIEWER.value

    @property
    def is_service(self) -> bool:
        return self.role == UserRole.SERVICE.value


def get_current_user(
    creds: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
    db: Session = Depends(get_db),
) -> CurrentUser:
    """Resolve the bearer token to a CurrentUser. 401 if missing/invalid."""
    if creds is None or creds.scheme.lower() != "bearer" or not creds.credentials:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing bearer token")
    try:
        payload = decode_token(creds.credentials)
    except Exception:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")
    if payload.get("type") != "access":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong token type")

    try:
        user_id = int(payload["sub"])
    except (KeyError, ValueError):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token subject")

    email = payload.get("email", "")
    role = payload.get("role", "")
    db_user = db.get(User, user_id)
    if db_user is None or not db_user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User not found or inactive")
    # Trust the DB role (token role may be stale if changed recently).
    return CurrentUser(id=user_id, email=email, role=db_user.role.value, db_user=db_user)


def require_role(*roles: UserRole) -> Callable:
    """Dependency factory: allow any of the given roles; 403 otherwise."""

    allowed = {r.value for r in roles}

    def _dep(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        if user.role not in allowed:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                f"Requires one of: {', '.join(sorted(allowed))} (you are {user.role})",
            )
        return user

    return _dep


# Common role dependencies
require_owner = require_role(UserRole.OWNER)
require_editor = require_role(UserRole.OWNER, UserRole.EDITOR)
require_viewer = require_role(UserRole.OWNER, UserRole.EDITOR, UserRole.VIEWER)


def require_service_or_owner(
    token: Optional[str] = None,
    user: Optional[CurrentUser] = None,
) -> CurrentUser:
    """Allow either the controller service token OR an owner JWT.

    Used by the controller-poll endpoint. The controller presents a static
    service token; the dashboard (owner) can also poll for debugging.
    """
    raise NotImplementedError  # implemented inline in the controller router
