"""SQLAlchemy 2 declarative base, engine, and session factory.

The engine is created lazily from `settings.DATABASE_URL`. Tests override
`DATABASE_URL` to a SQLite in-memory or file path; production uses the
Postgres URL from docker-compose.

`get_db()` is a FastAPI dependency that yields a session and rolls back
on exception (commits are explicit in the service layer).
"""
from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker, Session

from app.config import get_settings


_settings = get_settings()

# SQLite needs check_same_thread=False for FastAPI's threadpool, and
# foreign_keys=ON for proper cascade behavior.
connect_args = {}
if _settings.DATABASE_URL.startswith("sqlite"):
    connect_args["check_same_thread"] = False

engine = create_engine(
    _settings.DATABASE_URL,
    pool_pre_ping=True,
    connect_args=connect_args,
    future=True,
)


@event.listens_for(engine, "connect")
def _enable_sqlite_fk(dbapi_conn, _record):  # pragma: no cover - sqlite only
    """Enable FK enforcement on SQLite (default is off)."""
    if _settings.DATABASE_URL.startswith("sqlite"):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


class Base(DeclarativeBase):
    """Declarative base for all models."""

    pass


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency: yield a session, rollback on error, always close."""
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_db() -> None:
    """Create all tables. Used by tests and by the dev server on first run.

    Production uses Alembic migrations (`alembic upgrade head`); this helper
    is for the no-Docker dev path and for the test suite.
    """
    from app.db import models  # noqa: F401  (ensure models are imported)
    Base.metadata.create_all(bind=engine)
