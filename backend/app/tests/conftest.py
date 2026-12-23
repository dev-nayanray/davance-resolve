"""Test configuration — shared fixtures.

Default unit tests use a disposable SQLite file. When TEST_DATABASE_URL is
set, the entire suite runs against that database instead; PostgreSQL CI
sets it to a real PostgreSQL 16 service after running Alembic migrations.
PostgreSQL-marked tests fail if TEST_DATABASE_URL is absent or non-Postgres
rather than silently falling back to SQLite.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# Make the backend package importable from the tests directory.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

# Force test settings BEFORE importing the app. TEST_DATABASE_URL selects
# the real PostgreSQL integration database when present.
_test_database_url = os.environ.get("TEST_DATABASE_URL")
os.environ["DATABASE_URL"] = _test_database_url or "sqlite:///./test_davance.db"
os.environ["REDIS_FAKE"] = "true"
os.environ["JWT_SECRET"] = "test-secret-not-for-production"
os.environ["CONTROLLER_SERVICE_TOKEN"] = "test-service-token"
os.environ["APP_ENV"] = "test"
os.environ["LLM_PROVIDER"] = "mock"
os.environ.setdefault("RENDER_MODE", "mock")
# Fast, deterministic reliability timing for unit tests. Production defaults
# remain 10s heartbeat / 90s zombie timeout / exponential retry backoff.
os.environ.setdefault("WORKER_HEARTBEAT_INTERVAL_SECONDS", "0.1")
os.environ.setdefault("WORKER_HEARTBEAT_TIMEOUT_SECONDS", "2")
os.environ.setdefault("WORKER_HEALTH_STALE_SECONDS", "1")
os.environ.setdefault("REAPER_INTERVAL_SECONDS", "0.1")
os.environ.setdefault("REAPER_HEALTH_STALE_SECONDS", "1")
os.environ.setdefault("TASK_RETRY_BACKOFF_BASE_SECONDS", "0")
os.environ.setdefault("TASK_RETRY_BACKOFF_MAX_SECONDS", "0")


def _is_postgres_test_db() -> bool:
    return bool(_test_database_url and _test_database_url.startswith(("postgresql://", "postgresql+")))


def _truncate_postgres() -> None:
    if not _is_postgres_test_db():
        return
    from sqlalchemy import text
    from app.db.base import Base, engine
    from app.db import models  # noqa: F401

    table_names = [table.name for table in reversed(Base.metadata.sorted_tables)]
    if not table_names:
        return
    with engine.begin() as connection:
        connection.execute(
            text(
                "TRUNCATE TABLE "
                + ", ".join(f'"{name}"' for name in table_names)
                + " RESTART IDENTITY CASCADE"
            )
        )


@pytest.fixture(scope="function", autouse=True)
def _no_speech_recognition_unless_asked(request, monkeypatch):
    """Speech recognition is off in tests unless a test is marked `whisper`, so results do not depend on whether
    the optional transcription extra happens to be installed on the machine."""
    if request.node.get_closest_marker("whisper") is None:
        monkeypatch.setattr("app.voice.transcripts.whisper_available", lambda: False)
    yield


@pytest.fixture(scope="function", autouse=True)
def _postgres_isolation():
    """Isolate tests when the suite runs against shared PostgreSQL."""
    if _is_postgres_test_db():
        from app.db.base import init_db

        init_db()
        _truncate_postgres()
    yield
    if _is_postgres_test_db():
        _truncate_postgres()


@pytest.fixture(scope="function")
def db():
    """Provide a fresh database session per test (tables created + dropped)."""
    from app.config import get_settings
    get_settings.cache_clear()
    from app.db.base import Base, SessionLocal, engine, init_db

    if not _is_postgres_test_db() and os.path.exists("test_davance.db"):
        # A run that was killed leaves its file behind (Windows keeps it locked
        # until the process ends); start each test from an empty database.
        engine.dispose()
        try:
            os.remove("test_davance.db")
        except OSError:
            pass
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
        if not _is_postgres_test_db():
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
