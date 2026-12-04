"""Application configuration loaded from environment variables.

Secrets are NEVER logged and NEVER stored in the database. They are read
from the environment (or Docker secrets) at process startup and held in
the `settings` singleton for the lifetime of the process.
"""
from __future__ import annotations

from functools import lru_cache
from typing import List

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration. All fields have safe defaults for development."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── Database ────────────────────────────────────────────────────────
    # Default to SQLite so the backend can run without Docker. Production
    # overrides this with the Postgres URL from docker-compose.yml.
    DATABASE_URL: str = "sqlite:///./davance.db"

    # ── Redis ────────────────────────────────────────────────────────────
    REDIS_URL: str = "redis://localhost:6379/0"
    # When True, use an in-memory fakeredis instead of a real Redis
    # (used by tests and by no-Docker dev runs).
    REDIS_FAKE: bool = False

    # ── Auth ────────────────────────────────────────────────────────────
    JWT_SECRET: str = "change-me-to-a-long-random-string"
    JWT_ACCESS_TTL_MINUTES: int = 30
    JWT_REFRESH_TTL_DAYS: int = 7

    # ── LLM (shared AI client) ──────────────────────────────────────────
    # Phase 2 uses the mock provider; Phase 3 configures a real provider.
    LLM_PROVIDER: str = "mock"
    LLM_MODEL: str = "mock-1"
    LLM_API_KEY: str = ""  # never logged

    # ── Resolve Controller (editing workstation) ───────────────────────
    CONTROLLER_SERVICE_TOKEN: str = "change-me-to-a-long-random-string"

    # ── CORS ────────────────────────────────────────────────────────────
    CORS_ORIGINS: str = "http://localhost:3000"

    # ── App ─────────────────────────────────────────────────────────────
    APP_ENV: str = "development"
    APP_LOG_LEVEL: str = "INFO"

    # ── Workflow ────────────────────────────────────────────────────────
    # A RUNNING task whose heartbeat is older than this (seconds) is
    # treated as a zombie by the reaper and re-queued.
    WORKER_HEARTBEAT_TIMEOUT_SECONDS: int = 90
    # Max retries before a task moves to FAILED (then to NEEDS_REVIEW
    # after 2 failed correction rounds).
    MAX_RETRIES: int = 3

    @field_validator("CORS_ORIGINS")
    @classmethod
    def _split_cors(cls, v: str) -> str:
        return v.strip()

    @property
    def cors_origins_list(self) -> List[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached settings singleton. Tests call `get_settings.cache_clear()`
    after monkeypatching env vars."""
    settings = Settings()
    # Task 09: Fail production startup if placeholder credentials are detected.
    if settings.APP_ENV == "production":
        _validate_production_secrets(settings)
    return settings


# Task 09: Placeholder values that must NOT be used in production.
_PLACEHOLDER_VALUES = {
    "change-me-to-a-long-random-string",
    "changeme",
    "test-secret-not-for-production",
    "test-service-token",
    "dev-secret-32-bytes-long-enough!!",
    "dev-token",
}


def _validate_production_secrets(settings: Settings) -> None:
    """Fail production startup if placeholder or weak credentials are detected."""
    errors: List[str] = []
    if settings.JWT_SECRET in _PLACEHOLDER_VALUES:
        errors.append("JWT_SECRET is a placeholder — set a strong 32+ byte random string")
    if len(settings.JWT_SECRET) < 32:
        errors.append(f"JWT_SECRET is too short ({len(settings.JWT_SECRET)} bytes) — use 32+ bytes")
    if settings.CONTROLLER_SERVICE_TOKEN in _PLACEHOLDER_VALUES:
        errors.append("CONTROLLER_SERVICE_TOKEN is a placeholder — set a strong random token")
    if len(settings.CONTROLLER_SERVICE_TOKEN) < 32:
        errors.append(f"CONTROLLER_SERVICE_TOKEN is too short ({len(settings.CONTROLLER_SERVICE_TOKEN)} chars) — use 32+ chars")
    if settings.DATABASE_URL.startswith("sqlite"):
        errors.append("DATABASE_URL is SQLite — use PostgreSQL in production")
    if errors:
        import sys
        print("\n" + "=" * 60, file=sys.stderr)
        print("PRODUCTION STARTUP FAILED — SECURITY VALIDATION ERRORS:", file=sys.stderr)
        print("=" * 60, file=sys.stderr)
        for e in errors:
            print(f"  ✗ {e}", file=sys.stderr)
        print("\nFix these in your .env or environment variables.", file=sys.stderr)
        print("=" * 60, file=sys.stderr)
        raise SystemExit(1)
