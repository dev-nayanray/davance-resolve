"""Application configuration loaded from environment variables.

Secrets are NEVER logged and NEVER stored in the database. They are read
from the environment (or Docker secrets) at process startup and held in
the `settings` singleton for the lifetime of the process.
"""
from __future__ import annotations

from typing import Optional

from functools import lru_cache
from typing import List

from pydantic import field_validator, model_validator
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
    # The dashboard keeps its refresh token in an httpOnly cookie. Secure
    # cookies need HTTPS (or localhost). None: secure when APP_ENV=production.
    AUTH_COOKIE_SECURE: Optional[bool] = None
    # Requests per minute for one signed-in person; unsigned requests count per address.
    # Folder with the owner's .cube LUT files (read only). Unset: only Resolve's built-in LUTs are listed.
    LUT_LIBRARY_DIR: Optional[str] = None
    # How long a manual-work lock lasts unless its holder renews it.
    MANUAL_LOCK_HOURS: float = 4.0
    RATE_LIMIT_PER_USER: int = 600
    RATE_LIMIT_PER_ADDRESS: int = 300
    # Failed sign-ins per account within 15 minutes before that account is paused.
    LOGIN_FAILURES_PER_ACCOUNT: int = 5

    # ── LLM (shared AI client) ──────────────────────────────────────────
    # Phase 2 uses the mock provider; Phase 3 configures a real provider.
    LLM_PROVIDER: str = "mock"
    LLM_MODEL: str = "mock-1"
    LLM_API_KEY: str = ""  # never logged
    # Spending limit for a real AI provider, in US dollars per calendar month (UTC).
    # A real provider will not start while this is 0: you set the limit, not the code.
    AI_MONTHLY_LIMIT_USD: float = 0.0
    # Prices per million tokens, for a model the built-in price list does not know.
    # Without a price the limit cannot be enforced, so the provider will not start.
    LLM_PRICE_INPUT_PER_MTOK: float = 0.0
    LLM_PRICE_OUTPUT_PER_MTOK: float = 0.0

    # ── Research ────────────────────────────────────────────────────────
    # Fetching from Wikipedia is free and needs no key, but it is an outside call: off until you switch it on.
    # Agent 2 makes a small H.264 proxy of each video in 08_Proxy_Media (originals are only read).
    MEDIA_PROXIES_ENABLED: bool = True
    RESEARCH_WIKIPEDIA_ENABLED: bool = False
    RESEARCH_WIKIPEDIA_LANGUAGE: str = "en"
    # A research report still RUNNING after this many seconds is handed to the next worker.
    RESEARCH_RUN_TIMEOUT_SECONDS: float = 900.0

    # ── Resolve Controller (editing workstation) ───────────────────────
    CONTROLLER_SERVICE_TOKEN: str = "change-me-to-a-long-random-string"

    # ── CORS ────────────────────────────────────────────────────────────
    CORS_ORIGINS: str = "http://localhost:3000"

    # ── App ─────────────────────────────────────────────────────────────
    APP_ENV: str = "development"
    APP_LOG_LEVEL: str = "INFO"

    # ── Workflow / worker reliability ───────────────────────────────────
    # A RUNNING task whose heartbeat is older than this (seconds) is
    # treated as a zombie by the reaper and recovered.
    WORKER_HEARTBEAT_TIMEOUT_SECONDS: float = 90.0
    # Periodic task heartbeat while an agent or render is executing. This
    # must remain comfortably below the zombie timeout.
    WORKER_HEARTBEAT_INTERVAL_SECONDS: float = 10.0
    WORKER_POLL_INTERVAL_SECONDS: float = 2.0
    # JSON health markers contain worker identity, state, current task and
    # a timestamp. Health checks validate freshness, not mere existence.
    WORKER_HEALTH_FILE: str = "/tmp/worker_alive"
    WORKER_HEALTH_STALE_SECONDS: float = 45.0
    WORKER_SHUTDOWN_GRACE_SECONDS: float = 30.0
    REAPER_INTERVAL_SECONDS: float = 30.0
    REAPER_HEALTH_FILE: str = "/tmp/reaper_alive"
    REAPER_HEALTH_STALE_SECONDS: float = 90.0
    # Max retries before a task moves to FAILED (then to NEEDS_REVIEW
    # after 2 failed correction rounds).
    MAX_RETRIES: int = 3
    TASK_RETRY_BACKOFF_BASE_SECONDS: float = 5.0
    TASK_RETRY_BACKOFF_MAX_SECONDS: float = 300.0
    # Maximum number of times a crashed/expired task claim may be recovered
    # before it requires owner review.
    TASK_MAX_RECOVERIES: int = 3

    # ── Resolve controller / render lifecycle ───────────────────────────
    CONTROLLER_COMMAND_LEASE_SECONDS: float = 300.0
    # auto: Resolve in production, mock elsewhere. mock/resolve force the
    # path explicitly and keep test rendering separate from production.
    RENDER_MODE: str = "auto"
    # Threads for the local (ffmpeg) render. 0 = ffmpeg's own choice. Each encoder thread needs its own memory, so a
    # small number (2) keeps a render going on a machine that is short of memory, at some cost in speed.
    FFMPEG_THREADS: int = 0
    # Speech recognition (optional `transcription` extra): the faster-whisper model, downloaded once (free) and run
    # on this machine. tiny (~75 MB) is fastest; small (~480 MB) is the default for usable word times.
    WHISPER_MODEL: str = "small"
    RENDER_COMMAND_ACK_TIMEOUT_SECONDS: float = 300.0
    RENDER_TIMEOUT_SECONDS: float = 4 * 60 * 60.0
    RENDER_STATUS_POLL_INTERVAL_SECONDS: float = 5.0
    RENDER_CANCEL_TIMEOUT_SECONDS: float = 300.0

    @model_validator(mode="after")
    def _validate_reliability_settings(self) -> "Settings":
        if self.WORKER_HEARTBEAT_INTERVAL_SECONDS <= 0:
            raise ValueError("WORKER_HEARTBEAT_INTERVAL_SECONDS must be positive")
        if self.WORKER_HEARTBEAT_TIMEOUT_SECONDS <= self.WORKER_HEARTBEAT_INTERVAL_SECONDS * 2:
            raise ValueError(
                "WORKER_HEARTBEAT_TIMEOUT_SECONDS must be more than twice "
                "WORKER_HEARTBEAT_INTERVAL_SECONDS"
            )
        if self.WORKER_POLL_INTERVAL_SECONDS <= 0:
            raise ValueError("WORKER_POLL_INTERVAL_SECONDS must be positive")
        if self.WORKER_HEALTH_STALE_SECONDS <= self.WORKER_HEARTBEAT_INTERVAL_SECONDS:
            raise ValueError("WORKER_HEALTH_STALE_SECONDS must exceed the heartbeat interval")
        if self.REAPER_INTERVAL_SECONDS <= 0 or self.REAPER_HEALTH_STALE_SECONDS <= self.REAPER_INTERVAL_SECONDS:
            raise ValueError("Reaper health staleness must exceed the reaper interval")
        if self.MAX_RETRIES < 1 or self.TASK_MAX_RECOVERIES < 1:
            raise ValueError("MAX_RETRIES and TASK_MAX_RECOVERIES must be at least 1")
        if self.TASK_RETRY_BACKOFF_BASE_SECONDS < 0 or self.TASK_RETRY_BACKOFF_MAX_SECONDS < 0:
            raise ValueError("Task retry backoff values cannot be negative")
        if self.RENDER_MODE.lower() not in {"auto", "mock", "resolve"}:
            raise ValueError("RENDER_MODE must be auto, mock, or resolve")
        self.RENDER_MODE = self.RENDER_MODE.lower()
        if min(
            self.CONTROLLER_COMMAND_LEASE_SECONDS,
            self.RENDER_COMMAND_ACK_TIMEOUT_SECONDS,
            self.RENDER_TIMEOUT_SECONDS,
            self.RENDER_STATUS_POLL_INTERVAL_SECONDS,
            self.RENDER_CANCEL_TIMEOUT_SECONDS,
        ) <= 0:
            raise ValueError("Controller/render timeout and poll values must be positive")
        return self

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
    # Phase 12 security review: sign-in cookies are sent with cross-site requests from the listed origins.
    if any(origin == "*" or "*" in origin for origin in settings.cors_origins_list):
        errors.append("CORS_ORIGINS contains '*' — list the dashboard's own address(es); any site could act as you")
    if settings.AUTH_COOKIE_SECURE is False:
        errors.append("AUTH_COOKIE_SECURE is false — the sign-in cookie must only travel over HTTPS in production")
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
