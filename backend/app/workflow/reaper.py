"""Zombie-worker and controller-command recovery.

A RUNNING task whose heartbeat is older than the configured timeout is
recovered conditionally: the update only succeeds if the row still has the
same claim token and stale heartbeat observed by the reaper. Healthy
long-running tasks that keep heartbeating are therefore never reclaimed.
Recovery is bounded and backed off so a repeatedly crashing task cannot
loop forever or leave a project silently stuck.

The same sweep expires stale Resolve controller command leases. Expired
commands return to PENDING with an incremented attempt count; result
correlation remains exact by command ID and claim token.
"""

from __future__ import annotations

import signal
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from loguru import logger
from sqlalchemy import or_, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.base import SessionLocal
from app.db.models import (
    ControllerCommand,
    ControllerCommandStatus,
    Event,
    Project,
    Render,
    RenderStatus,
    Task,
)
from app.workflow import machine
from app.workflow.health import remove_health_marker, write_health_marker
from app.workflow.states import TaskStatus


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def reap_once(
    db: Optional[Session] = None,
    *,
    session_factory: Callable[[], Session] = SessionLocal,
    now: Optional[datetime] = None,
) -> int:
    """Recover stale task claims once. Returns tasks requeued/failed."""
    settings = get_settings()
    timeout = settings.WORKER_HEARTBEAT_TIMEOUT_SECONDS
    current = now or _utcnow()
    cutoff = current - timedelta(seconds=timeout)
    own_session = db is None
    session = db or session_factory()
    recovered = 0
    stale_condition = or_(
        Task.heartbeat_at < cutoff,
        (
            Task.heartbeat_at.is_(None)
            & or_(Task.claimed_at < cutoff, Task.updated_at < cutoff)
        ),
    )
    try:
        candidates = (
            session.query(Task)
            .filter(Task.status == TaskStatus.RUNNING, stale_condition)
            .order_by(Task.heartbeat_at.asc(), Task.updated_at.asc(), Task.id.asc())
            .all()
        )
        snapshots = [
            (task.id, task.project_id, task.claim_token, task.recovery_count, task.correction_count)
            for task in candidates
        ]
        session.rollback()

        for task_id, project_id, claim_token, recovery_count, correction_count in snapshots:
            new_recovery_count = recovery_count + 1
            exhausted = new_recovery_count > settings.TASK_MAX_RECOVERIES
            if exhausted:
                new_status = (
                    TaskStatus.NEEDS_REVIEW if correction_count >= 2 else TaskStatus.FAILED
                )
                available_at = None
                reason = (
                    f"worker heartbeat older than {timeout:g}s; recovery limit "
                    f"{settings.TASK_MAX_RECOVERIES} exceeded"
                )
            else:
                new_status = TaskStatus.QUEUED
                delay = machine._backoff_seconds(new_recovery_count)
                available_at = current + timedelta(seconds=delay) if delay else None
                reason = (
                    f"worker heartbeat older than {timeout:g}s; recovery "
                    f"{new_recovery_count}/{settings.TASK_MAX_RECOVERIES}"
                )

            stmt = (
                update(Task)
                .where(Task.id == task_id, Task.status == TaskStatus.RUNNING, stale_condition)
                .values(
                    status=new_status,
                    claimed_by=None,
                    claim_token=None,
                    claimed_at=None,
                    heartbeat_at=None,
                    available_at=available_at,
                    recovery_count=new_recovery_count,
                    error=reason if exhausted else None,
                    updated_at=current,
                )
                .execution_options(synchronize_session=False)
            )
            if claim_token is not None:
                stmt = stmt.where(Task.claim_token == claim_token)
            else:
                stmt = stmt.where(Task.claim_token.is_(None))
            result = session.execute(stmt)
            if result.rowcount != 1:
                session.rollback()
                continue
            session.add(
                Event(
                    project_id=project_id,
                    task_id=task_id,
                    event_type="task_transition",
                    from_state=TaskStatus.RUNNING.value,
                    to_state=new_status.value,
                    by="reaper",
                    reason=reason,
                )
            )
            _close_interrupted_renders(session, project_id, task_id, current)
            session.commit()
            recovered += 1
            logger.warning(f"recovered stale task {task_id} -> {new_status.value}")
            try:
                machine.advance(session, project_id)
            except Exception as exc:  # noqa: BLE001
                session.rollback()
                logger.warning(f"advance after reaping {task_id} failed: {exc!r}")
                project = session.get(Project, project_id)
                if project is not None:
                    machine._refresh_project_status(session, project)
                    session.commit()

        _expire_controller_commands(session, now=current)
        return recovered
    finally:
        if own_session:
            session.close()


# A render in one of these states was being driven by the worker that died. Nothing will ever move it on.
IN_FLIGHT_RENDERS = (
    RenderStatus.PENDING,
    RenderStatus.QUEUED,
    RenderStatus.ADDING_JOB,
    RenderStatus.QUEUED_IN_RESOLVE,
    RenderStatus.RENDERING,
    RenderStatus.VERIFYING,
    RenderStatus.CANCEL_REQUESTED,
)
INTERRUPTED = (
    "interrupted: the worker stopped (power cut or crash) during this render; its file is not trusted "
    "and the next attempt makes a new version"
)


def _close_interrupted_renders(session: Session, project_id: str, task_id: str, now: datetime) -> int:
    """Mark the reclaimed task's unfinished renders FAILED, so the retry makes a new version.

    Without this the retry finds the old render under the same idempotency key, still "VERIFYING", and
    refuses forever. The old file is left where it is (never overwritten, never delivered).
    """
    rows = (
        session.query(Render)
        .filter(Render.task_id == task_id, Render.status.in_(IN_FLIGHT_RENDERS))
        .all()
    )
    for render in rows:
        session.add(
            Event(
                project_id=project_id,
                task_id=task_id,
                event_type="render_interrupted",
                from_state=render.status.value,
                to_state=RenderStatus.FAILED.value,
                by="reaper",
                reason=f"render {render.filename}: {INTERRUPTED}",
            )
        )
        render.status = RenderStatus.FAILED
        render.error = INTERRUPTED
        render.updated_at = now
    return len(rows)


def _expire_controller_commands(session: Session, *, now: datetime) -> int:
    """Return expired claimed controller commands to PENDING."""
    expired = (
        session.query(ControllerCommand)
        .filter(
            ControllerCommand.status == ControllerCommandStatus.CLAIMED,
            ControllerCommand.lease_expires_at.isnot(None),
            ControllerCommand.lease_expires_at < now,
        )
        .all()
    )
    snapshots = [(row.id, row.project_id, row.claim_token, row.attempt_count, row.command) for row in expired]
    session.rollback()
    count = 0
    for command_id, project_id, claim_token, attempt_count, command in snapshots:
        # Only read-only commands are safe to requeue automatically. A
        # claimed mutating command may already have executed before its
        # acknowledgement was lost, so it requires reconciliation.
        read_only = command in {"ping", "render_status", "validate_template"}
        new_status = (
            ControllerCommandStatus.PENDING if read_only else ControllerCommandStatus.EXPIRED
        )
        stmt = (
            update(ControllerCommand)
            .where(
                ControllerCommand.id == command_id,
                ControllerCommand.status == ControllerCommandStatus.CLAIMED,
                ControllerCommand.lease_expires_at < now,
            )
            .values(
                status=new_status,
                claimed_by=None,
                claim_token=None,
                claimed_at=None,
                lease_expires_at=None,
                attempt_count=attempt_count + 1,
                error=("controller command lease expired; requeued" if read_only else "controller command lease expired after claim; execution outcome ambiguous"),
                updated_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        if claim_token is not None:
            stmt = stmt.where(ControllerCommand.claim_token == claim_token)
        else:
            stmt = stmt.where(ControllerCommand.claim_token.is_(None))
        result = session.execute(stmt)
        if result.rowcount != 1:
            session.rollback()
            continue
        session.add(
            Event(
                project_id=project_id,
                event_type="controller_command_lease_expired",
                from_state=ControllerCommandStatus.CLAIMED.value,
                to_state=new_status.value,
                by="reaper",
                reason=command_id,
            )
        )
        session.commit()
        count += 1
    return count


def run_reaper_loop(
    *,
    interval: Optional[float] = None,
    max_iterations: Optional[int] = None,
    stop_event: Optional[threading.Event] = None,
    health_file: Optional[str] = None,
    reaper_id: Optional[str] = None,
) -> None:
    settings = get_settings()
    poll_interval = settings.REAPER_INTERVAL_SECONDS if interval is None else interval
    marker = health_file or settings.REAPER_HEALTH_FILE
    identity = reaper_id or f"reaper-{uuid.uuid4().hex[:8]}"
    stop = stop_event or threading.Event()
    iteration = 0
    logger.info(f"{identity} started (interval={poll_interval:g}s)")
    try:
        while not stop.is_set() and (max_iterations is None or iteration < max_iterations):
            iteration += 1
            write_health_marker(marker, service="reaper", worker_id=identity, state="running")
            try:
                recovered = reap_once()
                if recovered:
                    logger.info(f"recovered {recovered} stale task(s)")
            except Exception as exc:  # noqa: BLE001
                logger.exception(f"reaper error: {exc!r}")
            write_health_marker(marker, service="reaper", worker_id=identity, state="idle")
            if max_iterations is not None and iteration >= max_iterations:
                break
            stop.wait(poll_interval)
    finally:
        try:
            write_health_marker(marker, service="reaper", worker_id=identity, state="stopped")
        finally:
            remove_health_marker(marker)


def main() -> None:  # pragma: no cover - long-running process
    stop = threading.Event()

    def _handle_signal(signum, _frame):  # noqa: ANN001
        logger.info(f"reaper received signal {signum}; shutting down")
        stop.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    run_reaper_loop(stop_event=stop)


if __name__ == "__main__":  # pragma: no cover
    main()
