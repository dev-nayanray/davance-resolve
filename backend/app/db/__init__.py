"""Database package — SQLAlchemy 2 models, session factory, Base.

The models use a portable JSON type that maps to JSONB on PostgreSQL
(indexable, binary storage) and to JSON on SQLite (for dev/test without
Docker). This keeps the models identical across environments while letting
production benefit from Postgres JSONB.
"""
from __future__ import annotations

from app.db.base import Base, engine, SessionLocal, get_db
from app.db import models  # noqa: F401  (register all models on Base.metadata)

__all__ = ["Base", "engine", "SessionLocal", "get_db"]
