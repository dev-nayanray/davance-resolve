"""Test configuration — shared fixtures.

Tests use an in-memory SQLite database (fast, no Docker required) and a
fake Redis. The app's `init_db()` creates the schema from the models, so
the same models run against SQLite (dev/test) and PostgreSQL (production).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# Make the backend package importable from the tests directory.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

# Force test settings BEFORE importing the app.
os.environ["DATABASE_URL"] = "sqlite:///./test_davance.db"
os.environ["REDIS_FAKE"] = "true"
os.environ["JWT_SECRET"] = "test-secret-not-for-production"
os.environ["CONTROLLER_SERVICE_TOKEN"] = "test-service-token"
os.environ["APP_ENV"] = "test"
os.environ["LLM_PROVIDER"] = "mock"


@pytest.fixture(scope="function")
def db():
    """Provide a fresh database session per test (tables created + dropped)."""
    from app.config import get_settings
    get_settings.cache_clear()
    from app.db.base import Base, SessionLocal, engine, init_db

    init_db()
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
        # On SQLite the circular FK (tasks↔agent_outputs) makes drop_all emit a
        # warning and sometimes fail; dispose the engine and remove the file
        # instead. The next test gets a fresh DB via init_db().
        engine.dispose()
        import os
        for f in ("test_davance.db",):
            if os.path.exists(f):
                try:
                    os.remove(f)
                except OSError:
                    pass


@pytest.fixture(scope="function")
def client(db):
    """Provide a FastAPI TestClient backed by the test database."""
    from app.main import create_app

    app = create_app()
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="function")
def owner_token(db):
    """Create an owner user and return a valid JWT access token."""
    from app.auth.jwt import create_access_token
    from app.auth.password import hash_password
    from app.db.models import User, UserRole

    user = User(email="owner@example.com", role=UserRole.OWNER, hashed_password=hash_password("test1234"))
    db.add(user)
    db.commit()
    db.refresh(user)
    return create_access_token(user.id, user.email, user.role.value), user.id


@pytest.fixture(scope="function")
def editor_token(db):
    """Create an editor user and return a valid JWT access token."""
    from app.auth.jwt import create_access_token
    from app.auth.password import hash_password
    from app.db.models import User, UserRole

    user = User(email="editor@example.com", role=UserRole.EDITOR, hashed_password=hash_password("test1234"))
    db.add(user)
    db.commit()
    db.refresh(user)
    return create_access_token(user.id, user.email, user.role.value), user.id


@pytest.fixture(scope="function")
def viewer_token(db):
    """Create a viewer user and return a valid JWT access token."""
    from app.auth.jwt import create_access_token
    from app.auth.password import hash_password
    from app.db.models import User, UserRole

    user = User(email="viewer@example.com", role=UserRole.VIEWER, hashed_password=hash_password("test1234"))
    db.add(user)
    db.commit()
    db.refresh(user)
    return create_access_token(user.id, user.email, user.role.value), user.id
