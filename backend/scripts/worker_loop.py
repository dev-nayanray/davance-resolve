"""Reliable in-process worker execution engine.

The worker claims tasks atomically with a per-attempt token, builds inputs
through the shared builder, executes by workflow stage, sends periodic
heartbeats from independent database sessions, publishes a freshness-based
health marker, and handles SIGTERM/SIGINT without claiming new work.
"""

from __future__ import annotations

import os
import queue
import signal
import socket
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Callable, Optional

from loguru import logger
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.db.base import SessionLocal
from app.db.models import Task
from app.workflow import machine
from app.workflow.execution import ExecutionResult, execute_task
from app.workflow.health import remove_health_marker, write_health_marker
from app.workflow.states import TaskStatus

WORKER_AGENT_IDS = [
    "A01", "A02", "A03", "A04", "A05", "A06", "A07", "A08", "A09", "A10", "A11",
]


@dataclass(frozen=True)
class _ClaimSnapshot:
    task_id: str
    project_id: str
    stage: int
    agent_id: Optional[str]
    input_version: Optional[str]
    claim_token: Optional[str]


def _snapshot(task: Task) -> _ClaimSnapshot:
    return _ClaimSnapshot(
        task_id=task.id,
        project_id=task.project_id,
        stage=task.stage,
        agent_id=task.agent_id,
        input_version=task.input_version,
        claim_token=task.claim_token,
    )


def _factory_for(db: Session) -> Callable[[], Session]:
    if db.bind is not None:
        return sessionmaker(bind=db.bind, autoflush=False, autocommit=False)
    return SessionLocal


def _write_health(
    health_file: Optional[str],
    *,
    worker_id: str,
    state: str,
    task_id: Optional[str] = None,
) -> None:
    if not health_file:
        return
    try:
        write_health_marker(
            health_file,
            service="worker",
            worker_id=worker_id,
            state=state,
            current_task_id=task_id,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"worker health marker update failed: {exc!r}")


def _heartbeat_once(
    session_factory: Callable[[], Session],
    snapshot: _ClaimSnapshot,
    worker_id: str,
) -> bool:
    """Heartbeat with a fresh, independent session."""
    db = session_factory()
    try:
        return machine.heartbeat(
            db,
            snapshot.task_id,
            claim_token=snapshot.claim_token,
            worker_id=worker_id,
        )
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning(f"heartbeat for task {snapshot.task_id} failed: {exc!r}")
        return False
    finally:
        db.close()


class _HeartbeatThread(threading.Thread):
    def __init__(
        self,
        *,
        session_factory: Callable[[], Session],
        snapshot: _ClaimSnapshot,
        worker_id: str,
        interval: float,
        health_file: Optional[str],
    ):
        super().__init__(daemon=True, name=f"heartbeat-{snapshot.task_id[:8]}")
        self.session_factory = session_factory
        self.snapshot = snapshot
        self.worker_id = worker_id
        self.interval = interval
        self.health_file = health_file
        self.stop_event = threading.Event()
        self.ownership_lost = threading.Event()

    def run(self) -> None:
        while not self.stop_event.wait(self.interval):
            _write_health(
                self.health_file,
                worker_id=self.worker_id,
                state="executing",
                task_id=self.snapshot.task_id,
            )
            if not _heartbeat_once(self.session_factory, self.snapshot, self.worker_id):
                self.ownership_lost.set()
                logger.warning(f"worker lost ownership of task {self.snapshot.task_id}")
                return

    def stop(self) -> None:
        self.stop_event.set()


def _reconcile_pending_projects(db: Session, *, limit: int = 50) -> None:
    """Advance projects with pending work so downstream tasks cannot stall."""
    project_ids = [
        row[0]
        for row in db.query(Task.project_id)
        .filter(Task.status == TaskStatus.PENDING)
        .distinct()
        .limit(limit)
        .all()
    ]
    db.rollback()
    for project_id in project_ids:
        try:
            machine.advance(db, project_id)
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            logger.warning(f"advance reconciliation for {project_id} failed: {exc!r}")


def _finish_execution(
    db: Session,
    snapshot: _ClaimSnapshot,
    result: ExecutionResult,
    *,
    worker_id: str,
) -> None:
    try:
        if result.ok:
            completed = machine.complete_task(
                db,
                snapshot.task_id,
                output_json=result.output_json,
                agent_id=snapshot.agent_id or "A01",
                config_version="0.1.0",
                input_version=snapshot.input_version or "v1",
                prompt_tokens=result.prompt_tokens,
                completion_tokens=result.completion_tokens,
                cost_usd=result.cost_usd,
                validation_status=result.validation_status,
                claim_token=snapshot.claim_token,
            )
            logger.info(
                f"worker {worker_id} task {snapshot.task_id[:8]} -> {completed.status.value}"
            )
        else:
            failed = machine.fail_task(
                db,
                snapshot.task_id,
                error_type=result.error_type,
                message=result.error or "agent failed",
                context={"agent_id": snapshot.agent_id, "stage": snapshot.stage},
                agent_id=snapshot.agent_id or "system",
                claim_token=snapshot.claim_token,
                retryable=result.retryable,
            )
            logger.warning(
                f"worker {worker_id} task {snapshot.task_id[:8]} -> {failed.status.value}: {result.error}"
            )
    except machine.OwnershipLostError:
        db.rollback()
        logger.warning(f"worker {worker_id} no longer owns task {snapshot.task_id}; result discarded")
        return
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.exception(f"finishing task {snapshot.task_id} failed: {exc!r}")
        # Try to record a retryable infrastructure failure only if this
        # worker still owns the claim. If completion actually committed,
        # fail_task will reject the non-RUNNING task.
        try:
            machine.fail_task(
                db,
                snapshot.task_id,
                error_type="completion_error",
                message=repr(exc),
                context={"agent_id": snapshot.agent_id, "stage": snapshot.stage},
                agent_id=snapshot.agent_id or "system",
                claim_token=snapshot.claim_token,
                retryable=True,
            )
        except Exception:
            db.rollback()
        return

    try:
        machine.advance(db, snapshot.project_id)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        logger.warning(f"advance after task {snapshot.task_id} failed: {exc!r}")


def run_worker_once(
    db: Session,
    worker_id: str = "worker",
    *,
    session_factory: Optional[Callable[[], Session]] = None,
    health_file: Optional[str] = None,
) -> bool:
    """Claim and execute one task synchronously. Returns True if processed."""
    settings = get_settings()
    factory = session_factory or _factory_for(db)
    marker = health_file if health_file is not None else settings.WORKER_HEALTH_FILE
    _reconcile_pending_projects(db)
    task = machine.claim_next_task(db, worker_id=worker_id)
    if task is None:
        _write_health(marker, worker_id=worker_id, state="idle")
        return False
    snapshot = _snapshot(task)
    logger.info(
        f"worker {worker_id} claimed task {snapshot.task_id[:8]} "
        f"(stage {snapshot.stage}, agent {snapshot.agent_id})"
    )
    _write_health(marker, worker_id=worker_id, state="executing", task_id=snapshot.task_id)
    heartbeat = _HeartbeatThread(
        session_factory=factory,
        snapshot=snapshot,
        worker_id=worker_id,
        interval=settings.WORKER_HEARTBEAT_INTERVAL_SECONDS,
        health_file=marker,
    )
    heartbeat.start()
    try:
        # Re-read the claimed row in the execution session. The heartbeat
        # thread uses separate sessions and never shares this one.
        claimed = db.get(Task, snapshot.task_id)
        result = execute_task(db, claimed, session_factory=factory)
    finally:
        heartbeat.stop()
        heartbeat.join(timeout=2.0)
    _finish_execution(db, snapshot, result, worker_id=worker_id)
    _write_health(marker, worker_id=worker_id, state="idle")
    return True


def _execute_in_thread(
    session_factory: Callable[[], Session],
    snapshot: _ClaimSnapshot,
    result_queue: "queue.Queue[ExecutionResult]",
) -> None:
    db = session_factory()
    try:
        task = db.get(Task, snapshot.task_id)
        if task is None:
            result = ExecutionResult(
                ok=False,
                error="claimed task disappeared before execution",
                error_type="execution_error",
                retryable=False,
            )
        else:
            result = execute_task(db, task, session_factory=session_factory)
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        result = ExecutionResult(
            ok=False,
            error=f"execution_error: {exc!r}",
            error_type="execution_error",
            retryable=True,
        )
    finally:
        db.close()
    result_queue.put(result)


def _run_research(db: Session, identity: str) -> bool:
    """Run one waiting research report. A failure is recorded on the report, never raised."""
    from app.research.report import run_next

    try:
        return run_next(db, identity) is not None
    except Exception:  # noqa: BLE001
        logger.exception("research report run failed")
        db.rollback()
        return False


def run_worker_loop(
    poll_interval: Optional[float] = None,
    worker_id: Optional[str] = None,
    max_iterations: Optional[int] = None,
    *,
    stop_event: Optional[threading.Event] = None,
    session_factory: Callable[[], Session] = SessionLocal,
    health_file: Optional[str] = None,
    shutdown_grace_seconds: Optional[float] = None,
) -> None:
    """Run the supervised worker loop until stopped or max_iterations."""
    settings = get_settings()
    poll = settings.WORKER_POLL_INTERVAL_SECONDS if poll_interval is None else poll_interval
    grace = (
        settings.WORKER_SHUTDOWN_GRACE_SECONDS
        if shutdown_grace_seconds is None
        else shutdown_grace_seconds
    )
    identity = worker_id or f"worker-{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    marker = health_file if health_file is not None else settings.WORKER_HEALTH_FILE
    stop = stop_event or threading.Event()
    iteration = 0
    logger.info(f"worker {identity} starting (poll_interval={poll:g}s)")
    try:
        while not stop.is_set() and (max_iterations is None or iteration < max_iterations):
            iteration += 1
            db = session_factory()
            try:
                _reconcile_pending_projects(db)
                if stop.is_set():
                    break
                task = machine.claim_next_task(db, worker_id=identity)
                if task is None:
                    # No workflow step is waiting: run one waiting research report, if any.
                    if _run_research(db, identity):
                        continue
                    _write_health(marker, worker_id=identity, state="idle")
                    # Wake periodically to refresh health even if poll is long.
                    stop.wait(min(poll, settings.WORKER_HEARTBEAT_INTERVAL_SECONDS))
                    continue
                snapshot = _snapshot(task)
            finally:
                db.close()

            logger.info(
                f"worker {identity} claimed task {snapshot.task_id[:8]} "
                f"(stage {snapshot.stage}, agent {snapshot.agent_id})"
            )
            _write_health(marker, worker_id=identity, state="executing", task_id=snapshot.task_id)
            result_queue: "queue.Queue[ExecutionResult]" = queue.Queue(maxsize=1)
            thread = threading.Thread(
                target=_execute_in_thread,
                args=(session_factory, snapshot, result_queue),
                daemon=True,
                name=f"execute-{snapshot.task_id[:8]}",
            )
            thread.start()
            shutdown_deadline: Optional[float] = None
            released_for_shutdown = False
            while thread.is_alive():
                wait_seconds = min(settings.WORKER_HEARTBEAT_INTERVAL_SECONDS, 1.0)
                thread.join(timeout=wait_seconds)
                if not thread.is_alive():
                    break
                _write_health(
                    marker, worker_id=identity, state="executing", task_id=snapshot.task_id
                )
                if not _heartbeat_once(session_factory, snapshot, identity):
                    logger.warning(f"worker {identity} lost ownership of {snapshot.task_id}")
                    # Let the execution finish; completion will be rejected
                    # by claim-token validation and cannot overwrite the
                    # replacement attempt.
                if stop.is_set():
                    if shutdown_deadline is None:
                        shutdown_deadline = time.monotonic() + grace
                        logger.info(
                            f"worker {identity} shutting down; waiting up to {grace:g}s for current task"
                        )
                    elif time.monotonic() >= shutdown_deadline:
                        release_db = session_factory()
                        try:
                            released_for_shutdown = machine.release_task(
                                release_db,
                                snapshot.task_id,
                                claim_token=snapshot.claim_token,
                                reason="worker shutdown grace expired",
                            )
                        finally:
                            release_db.close()
                        logger.warning(
                            f"worker {identity} released task {snapshot.task_id} for shutdown: "
                            f"{released_for_shutdown}"
                        )
                        break
            if released_for_shutdown:
                break
            if thread.is_alive():
                # Ownership was lost or shutdown handling broke out; do not
                # claim more work in this process.
                break
            try:
                result = result_queue.get_nowait()
            except queue.Empty:
                result = ExecutionResult(
                    ok=False,
                    error="execution thread ended without a result",
                    error_type="execution_error",
                    retryable=True,
                )
            finish_db = session_factory()
            try:
                _finish_execution(finish_db, snapshot, result, worker_id=identity)
            finally:
                finish_db.close()
            _write_health(marker, worker_id=identity, state="idle")
    finally:
        _write_health(marker, worker_id=identity, state="stopped")
        if marker:
            remove_health_marker(marker)
        logger.info(f"worker {identity} stopped")


def main() -> int:
    """Entry point for ``python -m scripts.worker_loop``."""
    settings = get_settings()
    poll_interval = float(
        os.environ.get("WORKER_POLL_INTERVAL", settings.WORKER_POLL_INTERVAL_SECONDS)
    )
    stop = threading.Event()

    def _handle_signal(signum, _frame):  # noqa: ANN001
        if stop.is_set():
            logger.warning(f"worker received second signal {signum}; exiting")
            raise SystemExit(128 + int(signum))
        logger.info(f"worker received signal {signum}; shutting down gracefully")
        stop.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    run_worker_loop(poll_interval=poll_interval, stop_event=stop)
    return 0


if __name__ == "__main__":
    sys.exit(main())
