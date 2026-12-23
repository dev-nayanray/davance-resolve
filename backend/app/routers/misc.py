"""Agent configs + errors + events + controller poll router.

Agent configs are read-only for viewers; only the owner can edit them.
The controller-poll endpoint is for the editing workstation's Resolve
Controller (HTTPS polling with a service token).

The controller flow:
  1. GET /controller/pending_commands  (controller polls with service token)
  2. POST /controller/result           (controller posts the result)
  3. POST /controller/heartbeat         (liveness, and what the workstation probe verified)
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.auth.service_token import require_service_token, service_token_ok
from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.agents.a08_real import ATTRIBUTION_LICENSES, NON_COMMERCIAL_LICENSES, RECOGNIZED_LICENSES
from app.agents.catalog import COMPONENTS, LEGACY_AGENTS, SUB_AGENTS, Component, agent_status
from app.auth.rbac import CurrentUser, get_current_user, require_owner, require_viewer
from app.config import get_settings
from app.db.base import get_db
from app.db.models import AgentConfig, AgentOutput, AgentSetting, Error, Event, Project, Task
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


class CostLine(BaseModel):
    key: str
    label: str
    cost_usd: float
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0


class CostsResponse(BaseModel):
    total_usd: float
    ai_calls: int
    providers: List[str] = Field(description="AI providers that were used; 'mock' costs nothing")
    by_project: List[CostLine]
    by_agent: List[CostLine]
    by_model: List[CostLine]
    caps: List[Dict[str, Any]] = Field(description="Cost limit per project for each worker that has one")
    ai_month: Dict[str, Any] = Field(default_factory=dict, description="This calendar month's AI spending against the monthly limit")


def _ai_month(db: Session) -> Dict[str, Any]:
    from app.ai.budget import month_summary

    settings = get_settings()
    summary = month_summary(db, settings.AI_MONTHLY_LIMIT_USD)
    summary["provider"] = settings.LLM_PROVIDER
    summary["model"] = settings.LLM_MODEL if settings.LLM_PROVIDER != "mock" else None
    return summary


@dashboard_router.get("/costs", response_model=CostsResponse)
def costs(user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)):
    """What the AI and the agents have cost, from the recorded usage of every result."""
    names = {p.id: p.name for p in db.query(Project.id, Project.name)}
    lines: Dict[str, Dict[str, CostLine]] = {"project": {}, "agent": {}, "model": {}}

    def add(kind: str, key: str, label: str, cost: float, usage: Dict[str, Any]) -> None:
        line = lines[kind].setdefault(key, CostLine(key=key, label=label, cost_usd=0.0))
        line.cost_usd += cost
        line.calls += int(usage.get("calls") or 0)
        line.prompt_tokens += int(usage.get("prompt_tokens") or 0)
        line.completion_tokens += int(usage.get("completion_tokens") or 0)

    for output in db.query(AgentOutput.project_id, AgentOutput.agent_id, AgentOutput.cost_usd, AgentOutput.output_json):
        usage = (output.output_json or {}).get("ai_usage") or {}
        cost = float(output.cost_usd or 0.0)
        add("project", output.project_id, names.get(output.project_id, output.project_id), cost, usage)
        mapped = ", ".join(COMPONENTS[c].name for c in LEGACY_AGENTS.get(output.agent_id, ()) if c in COMPONENTS)
        add("agent", output.agent_id, f"{output.agent_id} · {mapped}" if mapped else output.agent_id, cost, usage)
        if usage:
            model = f"{usage.get('provider') or '?'} / {usage.get('model') or '?'}"
            add("model", model, model, cost, usage)
    from app.db.models import ResearchReport
    from app.research.report import RULES_LABEL

    for report in db.query(ResearchReport).filter(ResearchReport.status == "DONE"):
        if not report.made_by or report.made_by == RULES_LABEL:
            continue  # made by the built-in rules: no AI call, nothing to count
        usage = {"calls": 1}
        add("project", report.project_id, names.get(report.project_id, report.project_id), float(report.cost_usd or 0.0), usage)
        add("agent", "research", "Research (Agent 1 · Research and fact checking)", float(report.cost_usd or 0.0), usage)
        add("model", report.made_by, report.made_by, float(report.cost_usd or 0.0), usage)
    ordered = {k: sorted(v.values(), key=lambda line: (-line.cost_usd, line.label)) for k, v in lines.items()}
    caps = [
        {"agent_id": c.agent_id, "cost_cap_per_project_usd": c.cost_cap_per_project_usd}
        for c in db.query(AgentConfig).filter(AgentConfig.is_active.is_(True)).order_by(AgentConfig.agent_id)
        if c.cost_cap_per_project_usd is not None
    ]
    return CostsResponse(
        total_usd=sum(line.cost_usd for line in ordered["project"]),
        ai_calls=sum(line.calls for line in ordered["model"]),
        providers=sorted({line.key.split(" / ")[0] for line in ordered["model"]}),
        by_project=ordered["project"], by_agent=ordered["agent"], by_model=ordered["model"], caps=caps,
        ai_month=_ai_month(db),
    )


class ControllerReport(BaseModel):
    """What one controller last said about its workstation (sent with its heartbeat)."""

    controller_id: str
    last_seen_at: datetime
    verified: bool = False
    stand_in: bool = False
    problems: List[str] = []
    verified_version: Optional[str] = None
    running_version: Optional[str] = None
    edition: Optional[str] = None
    connected: bool = False
    probe_generated_at: Optional[str] = None
    checks: Dict[str, str] = {}
    features: Dict[str, str] = {}
    path_map: bool = False


class ResolveStatusResponse(BaseModel):
    commands: Dict[str, int]
    last_claimed_at: Optional[datetime] = None
    last_finished_at: Optional[datetime] = None
    last_error: Optional[str] = None
    resolve_api_verified: bool = False
    controllers: List[ControllerReport] = []


def _controller_reports(db: Session) -> List[ControllerReport]:
    from app.db.models import ControllerHeartbeat

    reports = []
    for row in db.query(ControllerHeartbeat).order_by(ControllerHeartbeat.last_seen_at.desc()).limit(5):
        status_ = row.status if isinstance(row.status, dict) else {}
        known = {k: status_[k] for k in ControllerReport.model_fields if k in status_ and k not in {"controller_id", "last_seen_at", "stand_in"}}
        try:
            report = ControllerReport(controller_id=row.controller_id, last_seen_at=row.last_seen_at, **known)
        except Exception:  # noqa: BLE001 - a malformed report is shown as unverified, never trusted
            report = ControllerReport(controller_id=row.controller_id, last_seen_at=row.last_seen_at,
                                      problems=["the controller sent a report this server cannot read"])
        report.stand_in = "STAND-IN" in str(report.edition or "")
        reports.append(report)
    return reports


@dashboard_router.get("/resolve", response_model=ResolveStatusResponse)
def resolve_status(user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)):
    """What the backend knows about the Resolve controller: only its command queue.

    The controller has no inbound port, so the backend cannot ask it whether
    it is running. The last time it picked up a command is the only sign of life.
    """
    from sqlalchemy import func

    from app.db.models import ControllerCommand, ControllerCommandStatus

    counts = {s.value: 0 for s in ControllerCommandStatus}
    for state, count in db.query(ControllerCommand.status, func.count()).group_by(ControllerCommand.status):
        counts[state.value] = count
    controllers = _controller_reports(db)
    last_failed = (
        db.query(ControllerCommand)
        .filter(ControllerCommand.status == ControllerCommandStatus.FAILED)
        .order_by(ControllerCommand.updated_at.desc())
        .first()
    )
    return ResolveStatusResponse(
        commands=counts,
        last_claimed_at=db.query(func.max(ControllerCommand.claimed_at)).scalar(),
        last_finished_at=db.query(func.max(ControllerCommand.completed_at)).scalar(),
        last_error=last_failed.error if last_failed else None,
        # Verified only when the most recent controller says its probe passed on a real Resolve.
        resolve_api_verified=bool(controllers and controllers[0].verified and not controllers[0].stand_in),
        controllers=controllers,
    )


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


# ─── Media previews ─────────────────────────────────────────────────────────

media_router = APIRouter(prefix="/media", tags=["media"])


@media_router.get("/preview")
def media_preview(p: str, e: int, s: str):
    """Serve a file from a signed preview link (see app.media.preview). No login: the link is the permission."""
    import os

    from fastapi.responses import FileResponse

    from app.media.preview import MEDIA_TYPES, verify

    path = verify(p, e, s)
    if path is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "this preview link is invalid or has expired")
    if not os.path.isfile(path):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "the file is no longer there")
    media_type = MEDIA_TYPES.get(os.path.splitext(path)[1].lower())
    if media_type is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "not a media file")
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "private, max-age=600"})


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
    if not service_token_ok(x_service_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid service token")


class ControllerHeartbeatRequest(BaseModel):
    status: Dict[str, Any] = Field(default_factory=dict)


@controller_router.post("/heartbeat", response_model=ControllerHeartbeatResponse, dependencies=[Depends(require_service_token)])
def controller_heartbeat_report(
    req: ControllerHeartbeatRequest,
    x_service_token: Optional[str] = Header(default=None),
    x_controller_id: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """The controller says it is alive, and what its workstation probe verified."""
    _require_service_token(x_service_token)
    from app.db.models import ControllerHeartbeat

    controller_id = (x_controller_id or "controller")[:128]
    if len(json.dumps(req.status, default=str)) > 20000:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "heartbeat report is too large")
    row = db.get(ControllerHeartbeat, controller_id)
    if row is None:
        row = ControllerHeartbeat(controller_id=controller_id, last_seen_at=datetime.now(timezone.utc))
        db.add(row)
    row.last_seen_at = datetime.now(timezone.utc)
    row.status = req.status
    db.commit()
    return _heartbeat_response(db, verified=bool(req.status.get("verified")))


@controller_router.get("/heartbeat", response_model=ControllerHeartbeatResponse, dependencies=[Depends(require_service_token)])
def controller_heartbeat(
    x_service_token: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    """Backend reachability and command-queue depth for the controller (older controllers)."""
    _require_service_token(x_service_token)
    return _heartbeat_response(db, verified=False)


def _heartbeat_response(db: Session, *, verified: bool) -> ControllerHeartbeatResponse:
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
        resolve_api_verified=verified,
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


@controller_router.get("/pending_commands", response_model=PendingCommandsResponse, dependencies=[Depends(require_service_token)])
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


@controller_router.post("/result", status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_service_token)])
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
