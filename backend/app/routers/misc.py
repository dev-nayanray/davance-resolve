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

from app.agents.a08_real import ATTRIBUTION_LICENSES, NON_COMMERCIAL_LICENSES, RECOGNIZED_LICENSES
from app.agents.catalog import COMPONENTS, LEGACY_AGENTS, SUB_AGENTS, Component, agent_status
from app.auth.rbac import CurrentUser, get_current_user, require_owner, require_viewer
from app.config import get_settings
from app.db.base import get_db
from app.db.models import AgentConfig, AgentSetting, Error, Event, Project, Task
from app.workflow import machine
from app.workflow.modes import OperatingMode
from app.workflow.qc_status import WorkStatus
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
    tasks = db.query(Task).all()
    waiting = sum(1 for t in tasks if machine.is_awaiting_decision(db, t))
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


class LicenceResponse(BaseModel):
    id: str
    needs_attribution: bool
    non_commercial: bool


@dashboard_router.get("/licences", response_model=List[LicenceResponse])
def recognised_licences(user: CurrentUser = Depends(require_viewer)):
    """The licences the rights check accepts. Anything else stays PENDING."""
    return [
        LicenceResponse(id=name, needs_attribution=name in ATTRIBUTION_LICENSES, non_commercial=name in NON_COMMERCIAL_LICENSES)
        for name in sorted(RECOGNIZED_LICENSES, key=str.lower)
    ]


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


class SubAgentResponse(BaseModel):
    id: str
    name: str
    status: str
    evidence: Optional[str] = None
    note: Optional[str] = None


class CatalogEntryResponse(BaseModel):
    id: str
    name: str
    group: str
    role: str
    status: str
    note: Optional[str] = None
    enabled: bool
    can_disable: bool
    mode: Optional[str] = None
    stages: List[str]
    may_write_to: List[str]
    uses_ai: bool
    legacy_ids: List[str]
    sub_agents: List[SubAgentResponse]


class AgentSettingRequest(BaseModel):
    """Only the fields that are sent are changed; null clears a mode or verdict."""

    enabled: Optional[bool] = None
    mode: Optional[OperatingMode] = None
    owner_verdict: Optional[WorkStatus] = None
    note: Optional[str] = None


def _catalog_entry(component: Component, settings: Dict[str, AgentSetting]) -> CatalogEntryResponse:
    own = settings.get(component.id)

    def status_of(catalog_id: str, built: WorkStatus) -> str:
        setting = settings.get(catalog_id)
        return setting.owner_verdict if setting and setting.owner_verdict else built.value

    return CatalogEntryResponse(
        id=component.id,
        name=component.name,
        group=component.group,
        role=component.role,
        status=status_of(component.id, agent_status(component)),
        note=component.note,
        enabled=own.enabled if own else True,
        can_disable=not component.is_shared,
        mode=own.mode if own else None,
        stages=[s.name for s in sorted(component.stages)],
        may_write_to=sorted(component.writes),
        uses_ai=component.uses_ai,
        legacy_ids=[old for old, new in LEGACY_AGENTS.items() if component.id in new],
        sub_agents=[
            SubAgentResponse(id=s.id, name=s.name, status=status_of(s.id, s.status), evidence=s.evidence, note=s.note)
            for s in component.sub_agents
        ],
    )


def _settings(db: Session) -> Dict[str, AgentSetting]:
    return {s.catalog_id: s for s in db.query(AgentSetting).all()}


@agents_router.get("/catalog", response_model=List[CatalogEntryResponse])
def agent_catalog(user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)):
    """The 18 main agents with their sub-agents, then the 18 shared components."""
    settings = _settings(db)
    return [_catalog_entry(c, settings) for c in COMPONENTS.values()]


@agents_router.patch("/catalog/{catalog_id:path}", response_model=CatalogEntryResponse)
def update_agent_setting(
    catalog_id: str,
    req: AgentSettingRequest,
    user: CurrentUser = Depends(require_owner),
    db: Session = Depends(get_db),
):
    """Switch an agent on or off, set its mode, or record the owner's verdict. Owner only."""
    main = COMPONENTS.get(catalog_id.split("/")[0]) if catalog_id in SUB_AGENTS else COMPONENTS.get(catalog_id)
    if main is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "agent not found")
    sent = req.model_fields_set
    if {"enabled", "mode"} & sent and catalog_id in SUB_AGENTS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "switch or set the mode on the main agent")
    if req.enabled is False and main.is_shared:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"{main.name} protects your projects and cannot be switched off")
    if req.mode == OperatingMode.CUSTOM:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "CUSTOM applies to a project; choose AUTO, MANUAL or HYBRID")
    if req.owner_verdict not in {None, WorkStatus.OWNER_APPROVED, WorkStatus.NEEDS_REVISION}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "the owner can set OWNER APPROVED or NEEDS REVISION")
    setting = db.get(AgentSetting, catalog_id)
    if setting is None:
        setting = AgentSetting(catalog_id=catalog_id)
        db.add(setting)
    if "enabled" in sent and req.enabled is not None:
        setting.enabled = req.enabled
    if "mode" in sent:
        setting.mode = req.mode.value if req.mode else None
    if "owner_verdict" in sent:
        setting.owner_verdict = req.owner_verdict.value if req.owner_verdict else None
    if "note" in sent:
        setting.note = req.note
    setting.updated_by = user.id
    db.add(Event(
        event_type="agent_setting", by=str(user.id),
        reason=f"{catalog_id}: " + ", ".join(f"{k}={v}" for k, v in req.model_dump(mode="json", include=sent).items()),
    ))
    db.commit()
    # Apply it to work that is ready but not running yet.
    for (project_id,) in (
        db.query(Task.project_id).filter(Task.status.in_([TaskStatus.PENDING, TaskStatus.QUEUED])).distinct().all()
    ):
        machine.advance(db, project_id)
    return _catalog_entry(main, _settings(db))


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
    pending_commands: int = 0
    claimed_commands: int = 0


def _require_service_token(x_service_token: Optional[str]) -> None:
    settings = get_settings()
    if not x_service_token or x_service_token != settings.CONTROLLER_SERVICE_TOKEN:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid service token")


@controller_router.get("/heartbeat", response_model=ControllerHeartbeatResponse)
def controller_heartbeat(
    x_service_token: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Backend reachability and command-queue depth for the controller.

    ``resolve_api_verified`` remains False from the backend's perspective
    until a structured workstation acceptance report is recorded; the
    controller itself fails closed without its local verified report.
    """
    _require_service_token(x_service_token)
    from app.db.models import ControllerCommand, ControllerCommandStatus

    pending = (
        db.query(ControllerCommand)
        .filter(ControllerCommand.status == ControllerCommandStatus.PENDING)
        .count()
    )
    claimed = (
        db.query(ControllerCommand)
        .filter(ControllerCommand.status == ControllerCommandStatus.CLAIMED)
        .count()
    )
    return ControllerHeartbeatResponse(
        ok=True,
        resolve_api_verified=False,
        pending_commands=pending,
        claimed_commands=claimed,
    )


class PendingCommand(BaseModel):
    command_id: str
    command: str
    payload: Dict[str, Any]
    claim_token: str
    attempt_count: int
    lease_expires_at: Optional[str] = None


class PendingCommandsResponse(BaseModel):
    commands: List[PendingCommand]


class ControllerResultRequest(BaseModel):
    command_id: str
    claim_token: Optional[str] = None
    controller_id: str = "resolve-controller"
    ok: bool
    value: Optional[Any] = None
    error: Optional[str] = None
    method: Optional[str] = None
    resolve_version: Optional[str] = None
    duration_ms: int = 0


@controller_router.get("/pending_commands", response_model=PendingCommandsResponse)
def controller_pending_commands(
    x_service_token: Optional[str] = Header(default=None),
    x_controller_id: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Atomically claim at most one pending Resolve command.

    The response carries a claim token and lease. If the controller
    crashes, the reaper returns the command to PENDING after lease expiry.
    """
    _require_service_token(x_service_token)
    from app.resolve.client import claim_next_command

    controller_id = x_controller_id if isinstance(x_controller_id, str) and x_controller_id else "resolve-controller"
    claimed = claim_next_command(db, controller_id=controller_id)
    if claimed is None:
        return PendingCommandsResponse(commands=[])
    return PendingCommandsResponse(commands=[PendingCommand(**claimed)])


@controller_router.post("/result", status_code=status.HTTP_201_CREATED)
def controller_submit_result(
    result: ControllerResultRequest,
    x_service_token: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Record an exact, claim-token-bound controller result idempotently."""
    _require_service_token(x_service_token)
    from app.resolve.client import ResolveCommandError, ResolveResult, submit_command_result

    try:
        return submit_command_result(
            db,
            ResolveResult(
                command_id=result.command_id,
                ok=result.ok,
                value=result.value,
                error=result.error,
                method=result.method,
                resolve_version=result.resolve_version,
                duration_ms=result.duration_ms,
            ),
            claim_token=result.claim_token,
            controller_id=result.controller_id,
        )
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except ResolveCommandError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
