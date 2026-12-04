"""HTTP worker endpoints with claim-token ownership.

Claim returns the shared agent input and a per-attempt claim token.
Heartbeat, complete, and fail must present that token. Complete executes
through the same stage-aware execution service as the in-process worker,
heartbeats from an independent session while it runs, and advances the
workflow afterwards.
"""

from __future__ import annotations

import re
import threading
from typing import Any, Callable, Dict, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session, sessionmaker

from app.agents.input_builder import AgentInputValidationError, build_agent_input
from app.auth.rbac import get_db
from app.config import get_settings
from app.db.base import SessionLocal
from app.db.models import Task
from app.workflow import machine
from app.workflow.execution import execute_task
from app.workflow.states import TaskStatus

router = APIRouter(prefix="/workers", tags=["workers"])


def _clean_worker_id(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    cleaned = re.sub(r"[^A-Za-z0-9_.:@-]", "-", value.strip())[:128]
    return cleaned or None


def _service_or_editor_auth(
    x_service_token: Optional[str] = Header(default=None),
    authorization: Optional[str] = Header(default=None),
    x_worker_id: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
) -> str:
    """Allow the controller service token or an editor JWT."""
    settings = get_settings()
    worker_id = _clean_worker_id(x_worker_id)
    if x_service_token and x_service_token == settings.CONTROLLER_SERVICE_TOKEN:
        return worker_id or "service"
    if authorization and authorization.lower().startswith("bearer "):
        try:
            from app.auth.jwt import decode_token

            payload = decode_token(authorization.split(" ", 1)[1])
            if payload.get("type") != "access":
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong token type")
            if payload.get("role", "") not in {"owner", "editor"}:
                raise HTTPException(status.HTTP_403_FORBIDDEN, "Editor+ required")
            identity = payload.get("email", "user")
            return f"{identity}:{worker_id}" if worker_id else identity
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token")
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing service token or bearer token")


def _factory_for(db: Session) -> Callable[[], Session]:
    if db.bind is not None:
        return sessionmaker(bind=db.bind, autoflush=False, autocommit=False)
    return SessionLocal


def _reconcile_pending(db: Session) -> None:
    project_ids = [
        row[0]
        for row in db.query(Task.project_id)
        .filter(Task.status == TaskStatus.PENDING)
        .distinct()
        .limit(50)
        .all()
    ]
    db.rollback()
    for project_id in project_ids:
        try:
            machine.advance(db, project_id)
        except Exception:
            db.rollback()


class ClaimResponse(BaseModel):
    task_id: str
    project_id: str
    stage: int
    stage_name: str
    agent_id: str
    input_version: Optional[str] = None
    worker_id: str
    claim_token: str
    input_data: Dict[str, Any]


@router.get("/claim", response_model=Optional[ClaimResponse])
def claim_task(
    agent_id: str,
    auth: str = Depends(_service_or_editor_auth),
    db: Session = Depends(get_db),
):
    """Atomically claim the oldest available task for an agent."""
    _reconcile_pending(db)
    claimed = machine.claim_next_task(db, worker_id=auth, agent_id=agent_id)
    if claimed is None:
        return None
    try:
        input_data = build_agent_input(db, claimed)
    except AgentInputValidationError as exc:
        machine.fail_task(
            db,
            claimed.id,
            error_type="input_validation",
            message=str(exc),
            context={"agent_id": claimed.agent_id, "stage": claimed.stage},
            agent_id=claimed.agent_id or "system",
            claim_token=claimed.claim_token,
            retryable=False,
        )
        machine.advance(db, claimed.project_id)
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    return ClaimResponse(
        task_id=claimed.id,
        project_id=claimed.project_id,
        stage=claimed.stage,
        stage_name=claimed.stage_name,
        agent_id=claimed.agent_id or agent_id,
        input_version=claimed.input_version,
        worker_id=auth,
        claim_token=claimed.claim_token or "",
        input_data=input_data,
    )


class HeartbeatRequest(BaseModel):
    claim_token: Optional[str] = None
    worker_id: Optional[str] = None


class HeartbeatResponse(BaseModel):
    ok: bool


@router.post("/{task_id}/heartbeat", response_model=HeartbeatResponse)
def heartbeat(
    task_id: str,
    req: Optional[HeartbeatRequest] = None,
    auth: str = Depends(_service_or_editor_auth),
    x_claim_token: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Heartbeat only the active claim attempt."""
    claim_token = (req.claim_token if req else None) or x_claim_token
    worker_id = _clean_worker_id(req.worker_id if req else None) or auth
    if not claim_token:
        raise HTTPException(status.HTTP_409_CONFLICT, "claim_token is required")
    ok = machine.heartbeat(db, task_id, claim_token=claim_token, worker_id=worker_id)
    if not ok:
        raise HTTPException(status.HTTP_409_CONFLICT, "task claim is not active")
    return HeartbeatResponse(ok=True)


class CompleteRequest(BaseModel):
    agent_id: str
    config_version: str = "0.1.0"
    input_version: Optional[str] = None
    claim_token: Optional[str] = None
    worker_id: Optional[str] = None


class CompleteResponse(BaseModel):
    task_id: str
    status: str
    output_id: Optional[int] = None


class _HeartbeatThread(threading.Thread):
    def __init__(
        self,
        *,
        factory: Callable[[], Session],
        task_id: str,
        claim_token: Optional[str],
        worker_id: str,
        interval: float,
    ):
        super().__init__(daemon=True)
        self.factory = factory
        self.task_id = task_id
        self.claim_token = claim_token
        self.worker_id = worker_id
        self.interval = interval
        self.stop_event = threading.Event()

    def run(self) -> None:
        while not self.stop_event.wait(self.interval):
            db = self.factory()
            try:
                if not machine.heartbeat(
                    db,
                    self.task_id,
                    claim_token=self.claim_token,
                    worker_id=self.worker_id,
                ):
                    return
            except Exception:
                db.rollback()
                return
            finally:
                db.close()

    def stop(self) -> None:
        self.stop_event.set()


@router.post("/{task_id}/complete", response_model=CompleteResponse)
def complete_task(
    task_id: str,
    req: CompleteRequest,
    auth: str = Depends(_service_or_editor_auth),
    x_claim_token: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Execute the claimed stage and commit/fail it under claim ownership."""
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found")
    if task.status != TaskStatus.RUNNING:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"task is {task.status.value}, not RUNNING"
        )
    if task.agent_id != req.agent_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "agent_id mismatch")
    claim_token = req.claim_token or x_claim_token
    if task.claim_token and claim_token != task.claim_token:
        raise HTTPException(status.HTTP_409_CONFLICT, "claim_token mismatch")
    worker_id = _clean_worker_id(req.worker_id) or auth
    if task.claimed_by and worker_id != task.claimed_by:
        raise HTTPException(status.HTTP_409_CONFLICT, "worker_id does not own this claim")

    factory = _factory_for(db)
    heartbeat_thread = _HeartbeatThread(
        factory=factory,
        task_id=task.id,
        claim_token=claim_token,
        worker_id=worker_id,
        interval=get_settings().WORKER_HEARTBEAT_INTERVAL_SECONDS,
    )
    heartbeat_thread.start()
    try:
        result = execute_task(db, task, session_factory=factory)
    finally:
        heartbeat_thread.stop()
        heartbeat_thread.join(timeout=2.0)

    try:
        if not result.ok:
            failed = machine.fail_task(
                db,
                task_id,
                error_type=result.error_type,
                message=result.error or "agent failed",
                context={"agent_id": req.agent_id, "stage": task.stage},
                agent_id=req.agent_id,
                claim_token=claim_token,
                retryable=result.retryable,
            )
            machine.advance(db, failed.project_id)
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                f"agent failed: {result.error}",
            )
        completed = machine.complete_task(
            db,
            task_id,
            output_json=result.output_json,
            agent_id=req.agent_id,
            config_version=req.config_version,
            input_version=req.input_version or task.input_version or "v1",
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            cost_usd=result.cost_usd,
            validation_status=result.validation_status,
            claim_token=claim_token,
        )
    except machine.OwnershipLostError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    machine.advance(db, completed.project_id)
    return CompleteResponse(
        task_id=completed.id,
        status=completed.status.value,
        output_id=completed.output_id,
    )


class FailRequest(BaseModel):
    error_type: str
    message: str
    context: Optional[Dict[str, Any]] = None
    agent_id: str = "system"
    claim_token: Optional[str] = None
    worker_id: Optional[str] = None
    retryable: bool = True


@router.post("/{task_id}/fail", response_model=Dict[str, Any])
def fail_task(
    task_id: str,
    req: FailRequest,
    auth: str = Depends(_service_or_editor_auth),
    x_claim_token: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Record failure only for the active claim attempt."""
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found")
    claim_token = req.claim_token or x_claim_token
    if task.claim_token and claim_token != task.claim_token:
        raise HTTPException(status.HTTP_409_CONFLICT, "claim_token mismatch")
    worker_id = _clean_worker_id(req.worker_id) or auth
    if task.claimed_by and worker_id != task.claimed_by:
        raise HTTPException(status.HTTP_409_CONFLICT, "worker_id does not own this claim")
    try:
        failed = machine.fail_task(
            db,
            task_id,
            error_type=req.error_type,
            message=req.message,
            context=req.context,
            agent_id=req.agent_id,
            claim_token=claim_token,
            retryable=req.retryable,
        )
    except machine.OwnershipLostError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    machine.advance(db, failed.project_id)
    return {"task_id": failed.id, "status": failed.status.value, "retry_count": failed.retry_count}
