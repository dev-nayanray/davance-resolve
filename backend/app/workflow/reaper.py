"""Zombie-worker reaper.

A RUNNING task whose heartbeat is older than `WORKER_HEARTBEAT_TIMEOUT_SECONDS`
(default 90s) is treated as a zombie — the worker crashed or was killed.
The reaper moves it back to QUEUED so another worker can pick it up.

This runs as a long-lived process (`python -m app.workflow.reaper`) in
Docker Compose. In dev it can be run on a schedule.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from loguru import logger

from app.config import get_settings
from app.db.base import SessionLocal
from app.db.models import Event, Task
from app.workflow.states import TaskStatus


def reap_once() -> int:
    """Reap zombie tasks once. Returns the number of tasks re-queued."""
    settings = get_settings()
    timeout = settings.WORKER_HEARTBEAT_TIMEOUT_SECONDS
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=timeout)
    reaped = 0
    db = SessionLocal()
    try:
        zombies = (
            db.query(Task)
            .filter(Task.status == TaskStatus.RUNNING, Task.heartbeat_at < cutoff)
            .all()
        )
        for z in zombies:
            old = z.status
            z.status = TaskStatus.QUEUED
            z.updated_at = datetime.now(timezone.utc)
            db.add(
                Event(
                    project_id=z.project_id,
                    task_id=z.id,
                    event_type="task_transition",
                    from_state=old.value,
                    to_state=TaskStatus.QUEUED.value,
                    by="reaper",
                    reason=f"heartbeat older than {timeout}s",
                )
            )
            reaped += 1
            logger.warning(f"reaped zombie task {z.id} (project {z.project_id})")
        db.commit()
    finally:
        db.close()
    return reaped


def main() -> None:  # pragma: no cover - long-running process
    """Run the reaper in a loop, sleeping 30s between sweeps."""
    logger.info("reaper started")
    while True:
        try:
            n = reap_once()
            if n:
                logger.info(f"reaped {n} zombie task(s)")
        except Exception as exc:  # noqa: BLE001
            logger.exception(f"reaper error: {exc!r}")
        time.sleep(30)


if __name__ == "__main__":  # pragma: no cover
    main()
