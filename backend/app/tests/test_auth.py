"""Auth + RBAC tests — JWT, role enforcement, endpoint protection."""
from __future__ import annotations

from app.auth.jwt import create_access_token, decode_token
from app.auth.password import hash_password, verify_password


def test_password_hash_and_verify():
    """hash_password + verify_password round-trip correctly."""
    h = hash_password("secret123")
    assert h != "secret123"
    assert verify_password("secret123", h) is True
    assert verify_password("wrong", h) is False


def test_jwt_create_and_decode(db):
    """A JWT encodes the user id, email, role, and type."""
    token = create_access_token(42, "user@example.com", "owner")
    payload = decode_token(token)
    assert payload["sub"] == "42"
    assert payload["email"] == "user@example.com"
    assert payload["role"] == "owner"
    assert payload["type"] == "access"


def test_login_returns_tokens(client, db):
    """POST /auth/login returns access + refresh tokens for a valid user."""
    from app.auth.password import hash_password
    from app.db.models import User, UserRole

    db.add(User(email="login@example.com", role=UserRole.OWNER, hashed_password=hash_password("test1234")))
    db.commit()
    resp = client.post("/auth/login", json={"email": "login@example.com", "password": "test1234"})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "access_token" in data
    assert "refresh_token" in data
    assert data["token_type"] == "bearer"
    assert data["role"] == "owner"


def test_login_rejects_bad_password(client, db):
    """A wrong password returns 401."""
    from app.auth.password import hash_password
    from app.db.models import User, UserRole

    db.add(User(email="bad@example.com", role=UserRole.OWNER, hashed_password=hash_password("correct")))
    db.commit()
    resp = client.post("/auth/login", json={"email": "bad@example.com", "password": "wrong"})
    assert resp.status_code == 401


def test_protected_endpoint_requires_token(client):
    """GET /auth/me without a token returns 401."""
    resp = client.get("/auth/me")
    assert resp.status_code == 401


def test_viewer_cannot_approve(client, db, viewer_token):
    """A viewer cannot POST to /approvals (owner-only)."""
    token, _ = viewer_token
    resp = client.post(
        "/approvals",
        json={
            "project_id": "00000000-0000-0000-0000-000000000000",
            "approval_type": "editing_plan",
            "artifact_ref": "agent_outputs:1",
            "artifact_version": "v1",
            "decision": "APPROVE",
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403


def test_owner_can_approve(client, db, owner_token):
    """An owner can POST to /approvals (returns 404 for unknown project, but NOT 403)."""
    token, _ = owner_token
    # Create a real project first.
    resp = client.post(
        "/projects",
        json={"name": "Auth Test", "type": "youtube_essay"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 201, resp.text
    project_id = resp.json()["id"]
    # Approving with a made-up artifact_ref returns 201 (we don't validate the ref in the router).
    resp = client.post(
        "/approvals",
        json={
            "project_id": project_id,
            "approval_type": "editing_plan",
            "artifact_ref": "agent_outputs:1",
            "artifact_version": "v1",
            "decision": "APPROVE",
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 201, resp.text


def test_editor_can_create_project(client, editor_token):
    """An editor can create a project."""
    token, _ = editor_token
    resp = client.post(
        "/projects",
        json={"name": "Editor Project", "type": "youtube_essay"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 201, resp.text


def test_viewer_can_list_projects(client, viewer_token):
    """A viewer can list projects (read-only)."""
    token, _ = viewer_token
    resp = client.get("/projects", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200, resp.text
    assert resp.json() == []
