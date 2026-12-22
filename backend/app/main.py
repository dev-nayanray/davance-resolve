"""FastAPI application factory.

Wires all routers, CORS, and the startup event that creates the database
tables in dev mode (production uses `alembic upgrade head`).
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger

from app.config import get_settings
from app.routers.approvals import router as approvals_router
from app.routers.auth import router as auth_router
from app.routers.health import router as health_router
from app.routers.library import router as library_router
from app.routers.misc import (
    agents_router,
    controller_router,
    dashboard_router,
    errors_router,
    media_router,
    events_router,
)
from app.routers.projects import router as projects_router
from app.routers.publishing import router as publishing_router
from app.routers.renders import router as renders_router
from app.routers.research import library_router as research_library_router, router as research_router
from app.routers.plan import router as plan_router
from app.routers.edit import router as edit_router
from app.routers.finish import router as finish_router
from app.routers.photos import router as photos_router
from app.routers.review import router as review_router
from app.routers.shots import agreement_router as shots_agreement_router, router as shots_router
from app.routers.tasks import router as tasks_router, users_router
from app.routers.workers import router as workers_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    logger.info(f"Davance backend starting (env={settings.APP_ENV})")
    # In dev (SQLite), create tables on startup for convenience.
    # In production, the docker-compose command runs `alembic upgrade head`
    # before starting uvicorn, so this is a no-op (tables already exist).
    if settings.DATABASE_URL.startswith("sqlite"):
        from app.db.base import init_db

        init_db()
        logger.info("SQLite tables created")
    yield
    logger.info("Davance backend shutting down")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Davance Resolve with AI Assistant",
        version="0.2.0",
        description="AI-assisted video production platform backend (Phase 2).",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Task 09: Rate limiting middleware.
    from app.auth.security import RateLimitMiddleware
    app.add_middleware(RateLimitMiddleware)
    # Task 09: Log redaction.
    from app.auth.security import setup_log_redaction
    setup_log_redaction()
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(dashboard_router)
    app.include_router(projects_router)
    app.include_router(renders_router)
    app.include_router(publishing_router)
    app.include_router(approvals_router)
    app.include_router(workers_router)
    app.include_router(tasks_router)
    app.include_router(users_router)
    app.include_router(media_router)
    app.include_router(library_router)
    app.include_router(research_router)
    app.include_router(research_library_router)
    app.include_router(shots_router)
    app.include_router(edit_router)
    app.include_router(finish_router)
    app.include_router(review_router)
    app.include_router(photos_router)
    app.include_router(plan_router)
    app.include_router(shots_agreement_router)
    app.include_router(agents_router)
    app.include_router(errors_router)
    app.include_router(events_router)
    app.include_router(controller_router)
    return app


app = create_app()
