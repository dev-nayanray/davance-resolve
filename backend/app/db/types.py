"""Portable JSON type: JSONB on PostgreSQL, JSON elsewhere.

Production deploys on PostgreSQL 16 and benefits from JSONB (binary
storage, indexable, GIN indexes). Dev/tests run on SQLite (no Docker) and
use plain JSON. The models declare this type so they work identically in
both environments.
"""
from __future__ import annotations

from sqlalchemy import JSON
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.types import TypeDecorator


class JsonBIfPostgresElseJson(TypeDecorator):
    """A JSON type that uses JSONB on PostgreSQL and JSON on other dialects.

    This lets the same model definition run on SQLite (dev/test) and
    PostgreSQL (production) without conditional imports.
    """

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect):  # type: ignore[override]
        if dialect.name == "postgresql":
            return dialect.type_descriptor(JSONB())
        return dialect.type_descriptor(JSON())
