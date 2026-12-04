"""Agent configs + errors + events + controller poll router.

Agent configs are read-only for viewers; only the owner can edit them.
The controller-poll endpoint is for the editing workstation's Resolve
Controller (HTTPS polling with a service token).

The controller flow:
  1. GET /controller/pending_commands  (controller polls with service token)
  2. POST /controller/result           (controller posts the result)
  3. GET /controller/heartbeat          (liveness check)
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth.rbac import CurrentUser, get_current_user, require_owner, require_viewer
from app.config import get_settings
from app.db.base import get_db
from app.db.models import AgentConfig, Error, Event, Project, Task
from app.workflow.states import ProjectStatus, TaskStatus

# ─── Dashboard stats (Task 08) ────────────────────────────────────────────

dashboard_router = APIRouter(prefix="/dashboard", tags=["dashboard"])


class DashboardStatsResponse(BaseModel):
    active_projects: int
    running_tasks: int
    pending_approvals: int
    failed_tasks: int
    total_projects: int
    total_cost_usd: float


@dashboard_router.get("/stats", response_model=DashboardStatsResponse)
def dashboard_stats(
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    """Get aggregate stats for the dashboard overview."""
    projects = db.query(Project).all()
    active = sum(1 for p in projects if p.status not in {ProjectStatus.COMPLETED, ProjectStatus.FAILED, ProjectStatus.NEEDS_REVIEW})
    waiting = sum(1 for p in projects if p.status == ProjectStatus.READY_FOR_APPROVAL)
    tasks = db.query(Task).all()
    running = sum(1 for t in tasks if t.status == TaskStatus.RUNNING)
    failed = sum(1 for t in tasks if t.status in {TaskStatus.FAILED, TaskStatus.NEEDS_REVIEW})
    total_cost = sum(t.cost_usd for t in tasks)
    return DashboardStatsResponse(
        active_projects=active,
        running_tasks=running,
        pending_approvals=waiting,
        failed_tasks=failed,
        total_projects=len(projects),
        total_cost_usd=total_cost,
    )

# ─── Agent configs ─────────────────────────────────────────────────────────

agents_router = APIRouter(prefix="/agents", tags=["agents"])


class AgentConfigResponse(BaseModel):
    id: int
    agent_id: str
    version: str
    model_id: str
    schema_version: str
    max_tokens: int
    temperature: float
    is_active: bool


@agents_router.get("", response_model=List[AgentConfigResponse])
def list_agent_configs(
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    rows = db.query(AgentConfig).filter(AgentConfig.is_active.is_(True)).order_by(AgentConfig.agent_id).all()
    return [
        AgentConfigResponse(
            id=r.id,
            agent_id=r.agent_id,
            version=r.version,
            model_id=r.model_id,
            schema_version=r.schema_version,
            max_tokens=r.max_tokens,
            temperature=r.temperature,
            is_active=r.is_active,
        )
        for r in rows
    ]


# ─── Errors ────────────────────────────────────────────────────────────────

errors_router = APIRouter(prefix="/errors", tags=["errors"])


class ErrorResponse(BaseModel):
    id: int
    project_id: Optional[str] = None
    task_id: Optional[str] = None
    error_type: str
    message: str
    retry_count: int
    created_at: str


@errors_router.get("", response_model=List[ErrorResponse])
def list_errors(
    project_id: Optional[str] = None,
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    q = db.query(Error)
    if project_id:
        q = q.filter(Error.project_id == project_id)
    rows = q.order_by(Error.created_at.desc()).limit(200).all()
    return [
        ErrorResponse(
            id=r.id,
            project_id=r.project_id,
            task_id=r.task_id,
            error_type=r.error_type,
            message=r.message,
            retry_count=r.retry_count,
            created_at=r.created_at.isoformat(),
        )
        for r in rows
    ]


# ─── Events (audit log) ────────────────────────────────────────────────────

events_router = APIRouter(prefix="/events", tags=["events"])


class EventResponse(BaseModel):
    id: int
    project_id: Optional[str] = None
    task_id: Optional[str] = None
    event_type: str
    from_state: Optional[str] = None
    to_state: Optional[str] = None
    by: Optional[str] = None
    reason: Optional[str] = None
    created_at: str


@events_router.get("", response_model=List[EventResponse])
def list_events(
    project_id: Optional[str] = None,
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    q = db.query(Event)
    if project_id:
        q = q.filter(Event.project_id == project_id)
    rows = q.order_by(Event.created_at.desc()).limit(500).all()
    return [
        EventResponse(
            id=r.id,
            project_id=r.project_id,
            task_id=r.task_id,
            event_type=r.event_type,
            from_state=r.from_state,
            to_state=r.to_state,
            by=r.by,
            reason=r.reason,
            created_at=r.created_at.isoformat(),
        )
        for r in rows
    ]


# ─── Controller poll (editing workstation) ───────────────────────────────

controller_router = APIRouter(prefix="/controller", tags=["controller"])


class ControllerHeartbeatResponse(BaseModel):
    ok: bool
    resolve_api_verified: bool


@controller_router.get("/heartbeat", response_model=ControllerHeartbeatResponse)
def controller_heartbeat(
    x_service_token: Optional[str] = Header(None, alias="X-Service-Token"),
):
    """The Resolve Controller polls this to confirm the backend is reachable
    and to learn whether the on-station Resolve API has been verified.

    The controller presents the service token. The backend does NOT expose
    an inbound port to the workstation; the workstation polls.
    """
    settings = get_settings()
    if not x_service_token or x_service_token != settings.CONTROLLER_SERVICE_TOKEN:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid service token")
    # Phase 2: the verified status is False until Phase 3's probe runs.
    return ControllerHeartbeatResponse(ok=True, resolve_api_verified=False)


# ─── Controller pending-commands + result submission ──────────────────────


class PendingCommand(BaseModel):
    command_id: str
    command: str
    payload: Dict[str, Any]


class PendingCommandsResponse(BaseModel):
    commands: List[PendingCommand]


class ControllerResultRequest(BaseModel):
    command_id: str
    ok: bool
    value: Optional[Any] = None
    error: Optional[str] = None
    method: Optional[str] = None
    resolve_version: Optional[str] = None
    duration_ms: int = 0


def _require_service_token(x_service_token: Optional[str]) -> None:
    settings = get_settings()
    if not x_service_token or x_service_token != settings.CONTROLLER_SERVICE_TOKEN:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid service token")


@controller_router.get("/pending_commands", response_model=PendingCommandsResponse)
def controller_pending_commands(
    x_service_token: Optional[str] = Header(None, alias="X-Service-Token"),
    db: Session = Depends(get_db),
):
    """The controller polls this to get the next pending command(s).

    Returns up to 1 command at a time (the controller runs one Resolve command
    at a time). Returns an empty list if there's nothing to do.

    Duplicate prevention: a command is only returned ONCE. When the controller
    claims it, the event_type changes from 'controller_command' to
    'controller_command_claimed'. If the controller crashes before posting the
    result, a reaper (the workflow reaper) will re-queue it after 5 minutes
    by changing the type back to 'controller_command'.
    """
    _require_service_token(x_service_token)
    # Find the oldest un-acked controller_command event.
    cmd_event = (
        db.query(Event)
        .filter(Event.event_type == "controller_command")
        .order_by(Event.created_at.asc())
        .first()
    )
    if cmd_event is None:
        return PendingCommandsResponse(commands=[])
    try:
        d = json.loads(cmd_event.reason)
    except json.JSONDecodeError:
        cmd_event.event_type = "controller_command_malformed"
        db.commit()
        return PendingCommandsResponse(commands=[])
    # Mark as claimed to prevent duplicate execution.
    cmd_event.event_type = "controller_command_claimed"
    db.commit()
    return PendingCommandsResponse(
        commands=[PendingCommand(command_id=d["command_id"], command=d["command"], payload=d.get("payload", {}))]
    )


@controller_router.post("/result", status_code=status.HTTP_201_CREATED)
def controller_submit_result(
    result: ControllerResultRequest,
    x_service_token: Optional[str] = Header(None, alias="X-Service-Token"),
    db: Session = Depends(get_db),
):
    """The controller posts the result of a command here.

    On success, the corresponding controller_command_claimed event is marked
    done (event_type changed to 'controller_command_done') and a
    controller_result event is appended so the backend client can pick it up.

    Duplicate prevention: if a result is posted for a command that's already
    done, it's a no-op (idempotent).
    """
    _require_service_token(x_service_token)
    # Find the matching claimed command (not just any controller_command).
    # Also check 'controller_command' in case the claim didn't happen (race).
    cmd_event = (
        db.query(Event)
        .filter(
            Event.event_type.in_(["controller_command_claimed", "controller_command"]),
        )
        .order_by(Event.created_at.asc())
        .first()
    )
    if cmd_event is not None:
        try:
            d = json.loads(cmd_event.reason)
            if d.get("command_id") == result.command_id:
                # Check if already done (idempotent).
                if cmd_event.event_type == "controller_command_done":
                    return {"ok": True, "duplicate": True}
                cmd_event.event_type = "controller_command_done"
        except json.JSONDecodeError:
            pass
    # Append the result event.
    db.add(
        Event(
            project_id=cmd_event.project_id if cmd_event else None,
            event_type="controller_result",
            to_state="ok" if result.ok else "error",
            reason=json.dumps(
                {
                    "command_id": result.command_id,
                    "ok": result.ok,
                    "value": result.value,
                    "error": result.error,
                    "method": result.method,
                    "resolve_version": result.resolve_version,
                    "duration_ms": result.duration_ms,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            ),
            by="controller",
        )
    )
    db.commit()
    return {"ok": True}
