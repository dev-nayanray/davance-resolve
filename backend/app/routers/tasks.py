"""Tasks: list and inspect them, and the owner's controls over a single task.

Start and Try again are open to the owner and to the editor the task is
assigned to. Stop, mode and assignment are owner-only.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.agents.catalog import COMPONENT_BY_STAGE, COMPONENTS
from app.auth.rbac import CurrentUser, require_editor, require_owner, require_viewer
from app.db.base import get_db
from app.db.models import AgentOutput, Error, Event, Project, Task, User
from app.routers.projects import owner_approvals, work_status_label
from app.workflow import machine
from app.workflow.modes import OperatingMode
from app.workflow.stages import WorkflowStage
from app.workflow.states import TaskStatus

router = APIRouter(prefix="/tasks", tags=["tasks"])


class LockInfo(BaseModel):
    user_id: int
    name: Optional[str] = None
    since: Optional[str] = None
    expires_at: str
    note: Optional[str] = None


class LockRequest(BaseModel):
    note: str = Field(default="", max_length=500)
    hours: Optional[float] = Field(default=None, gt=0, le=72)


class TaskActionResponse(BaseModel):
    id: str
    project_id: str
    stage_name: str
    status: str
    mode_override: Optional[str] = None
    hold_reason: Optional[str] = None
    assigned_to: Optional[int] = None
    lock: Optional[LockInfo] = None


class TaskModeRequest(BaseModel):
    mode: Optional[OperatingMode] = None  # null: follow the project again


class StopRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class AssignRequest(BaseModel):
    user_id: Optional[int] = None  # null: nobody


class TaskListItem(BaseModel):
    id: str
    project_id: str
    project_name: str
    stage: int
    stage_name: str
    responsible: Optional[str] = None
    status: str
    work_status: str
    assigned_to: Optional[int] = None
    cost_usd: float
    error: Optional[str] = None
    hold_reason: Optional[str] = None
    lock: Optional[LockInfo] = None
    updated_at: str


class EventItem(BaseModel):
    event_type: str
    from_state: Optional[str] = None
    to_state: Optional[str] = None
    by: Optional[str] = None
    reason: Optional[str] = None
    created_at: str


class VersionItem(BaseModel):
    id: str
    status: str
    input_version: Optional[str] = None
    created_at: str


class TaskDetail(TaskListItem):
    agent_id: Optional[str] = None
    input_version: Optional[str] = None
    retry_count: int
    attempt_count: int
    mode_override: Optional[str] = None
    created_at: str
    output: Optional[Dict[str, Any]] = Field(default=None, description="What the agent produced, as stored")
    events: List[EventItem]
    errors: List[EventItem]
    versions: List[VersionItem] = Field(description="Every version of this step, oldest first")


def _response(task: Task, db: Optional[Session] = None) -> TaskActionResponse:
    return TaskActionResponse(
        id=task.id, project_id=task.project_id, stage_name=task.stage_name, status=task.status.value,
        mode_override=task.mode_override, hold_reason=task.hold_reason, assigned_to=task.assigned_to,
        lock=machine.lock_info(db, task) if db is not None else None,
    )


def _owner_action(action, *args, **kwargs) -> TaskActionResponse:
    try:
        return _response(action(*args, **kwargs))
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found") from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


def _owner_or_assignee(db: Session, task_id: str, user: CurrentUser) -> None:
    if user.is_owner:
        return
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found")
    if task.assigned_to != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "only the owner or the editor this step is assigned to")


def _responsible(task: Task) -> Optional[str]:
    component = COMPONENT_BY_STAGE.get(WorkflowStage(task.stage))
    return component.name if component else "Owner decision"


def _list_item(
    db: Session, task: Task, project_name: str, outputs: Dict[int, AgentOutput], approved: Dict[str, bool]
) -> Dict[str, Any]:
    """The same status label the project page shows, including who approved the result."""
    return dict(
        id=task.id, project_id=task.project_id, project_name=project_name, stage=task.stage, stage_name=task.stage_name,
        responsible=_responsible(task), status=task.status.value,
        work_status=work_status_label(db, task, outputs, approved),
        assigned_to=task.assigned_to, cost_usd=task.cost_usd, error=task.error,
        hold_reason=task.hold_reason if task.status == TaskStatus.PENDING else None,
        lock=machine.lock_info(db, task), updated_at=task.updated_at.isoformat(),
    )


@router.get("", response_model=List[TaskListItem])
def list_tasks(
    component: Optional[str] = Query(default=None, description="catalogue id, e.g. agent-07"),
    task_status: Optional[str] = Query(default=None, alias="status"),
    assigned_to_me: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    """Tasks across all projects, newest first."""
    query = db.query(Task, Project.name).join(Project, Project.id == Task.project_id)
    if component:
        if component not in COMPONENTS:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "agent not found")
        query = query.filter(Task.stage.in_([int(s) for s in COMPONENTS[component].stages] or [-1]))
    if task_status:
        try:
            query = query.filter(Task.status == TaskStatus(task_status))
        except ValueError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"unknown status {task_status}") from exc
    if assigned_to_me:
        query = query.filter(Task.assigned_to == user.id)
    rows = query.order_by(Task.updated_at.desc(), Task.id.desc()).limit(limit).all()
    output_ids = [t.output_id for t, _ in rows if t.output_id]
    outputs = {o.id: o for o in db.query(AgentOutput).filter(AgentOutput.id.in_(output_ids or [-1]))}
    approved = owner_approvals(db, list({t.project_id for t, _ in rows}))
    return [TaskListItem(**_list_item(db, t, name, outputs, approved)) for t, name in rows]


def _event(row) -> EventItem:
    if isinstance(row, Error):
        return EventItem(event_type=row.error_type, reason=row.message, created_at=row.created_at.isoformat())
    return EventItem(
        event_type=row.event_type, from_state=row.from_state, to_state=row.to_state, by=row.by, reason=row.reason,
        created_at=row.created_at.isoformat(),
    )


@router.get("/{task_id}", response_model=TaskDetail)
def get_task(task_id: str, user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)):
    """One task with its result, its history and its other versions."""
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found")
    output = db.get(AgentOutput, task.output_id) if task.output_id else None
    versions = (
        db.query(Task).filter(Task.project_id == task.project_id, Task.stage == task.stage)
        .order_by(Task.created_at.asc(), Task.id.asc()).all()
    )
    return TaskDetail(
        **_list_item(db, task, db.get(Project, task.project_id).name, {output.id: output} if output else {},
                     owner_approvals(db, [task.project_id])),
        agent_id=task.agent_id, input_version=task.input_version, retry_count=task.retry_count,
        attempt_count=task.attempt_count, mode_override=task.mode_override, created_at=task.created_at.isoformat(),
        output=output.output_json if output else None,
        events=[_event(e) for e in db.query(Event).filter(Event.task_id == task_id).order_by(Event.id.asc()).limit(300)],
        errors=[_event(e) for e in db.query(Error).filter(Error.task_id == task_id).order_by(Error.id.asc()).limit(100)],
        versions=[
            VersionItem(id=v.id, status=v.status.value, input_version=v.input_version, created_at=v.created_at.isoformat())
            for v in versions
        ],
    )


class CompareChange(BaseModel):
    path: str
    change: str
    before: Any = None
    after: Any = None


class CompareResponse(BaseModel):
    before_id: str
    after_id: str
    before_version: Optional[str] = None
    after_version: Optional[str] = None
    changes: List[CompareChange]
    total_changes: int
    unchanged: int


@router.get("/{task_id}/compare", response_model=CompareResponse)
def compare_versions(
    task_id: str,
    other: str = Query(..., description="the other version of the same step"),
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    """What changed between two versions of one step. The older one is "before".

    To go back to an older version, start again from that step (it makes a new version; nothing is deleted).
    """
    from app.workflow.compare import compare

    first, second = db.get(Task, task_id), db.get(Task, other)
    if first is None or second is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found")
    if (first.project_id, first.stage) != (second.project_id, second.stage):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "only two versions of the same step can be compared")
    before, after = sorted((first, second), key=lambda t: (t.created_at, t.id))
    outputs = [db.get(AgentOutput, t.output_id) if t.output_id else None for t in (before, after)]
    result = compare(*(o.output_json if o else None for o in outputs))
    return CompareResponse(
        before_id=before.id, after_id=after.id, before_version=before.input_version, after_version=after.input_version,
        **result,
    )


@router.post("/{task_id}/start", response_model=TaskActionResponse)
def start_task(task_id: str, user: CurrentUser = Depends(require_editor), db: Session = Depends(get_db)):
    """Start a task that MANUAL mode is holding."""
    _owner_or_assignee(db, task_id, user)
    return _owner_action(machine.start_held_task, db, task_id, by=str(user.id))


@router.post("/{task_id}/retry", response_model=TaskActionResponse)
def retry_task(task_id: str, user: CurrentUser = Depends(require_editor), db: Session = Depends(get_db)):
    """Run a failed, blocked, rejected or stopped task again after its cause was fixed."""
    _owner_or_assignee(db, task_id, user)
    return _owner_action(machine.retry_task, db, task_id, by=str(user.id))


@router.post("/{task_id}/stop", response_model=TaskActionResponse)
def stop_task(task_id: str, req: StopRequest, user: CurrentUser = Depends(require_owner), db: Session = Depends(get_db)):
    """Cancel a step that has not finished. A running agent's late result is refused."""
    return _owner_action(machine.stop_task, db, task_id, by=str(user.id), reason=req.reason)


@router.post("/{task_id}/lock", response_model=TaskActionResponse)
def lock_task(task_id: str, req: LockRequest, user: CurrentUser = Depends(require_editor), db: Session = Depends(get_db)):
    """Say "I am working on this step by hand": no agent runs it until the lock is released or expires.

    The owner may lock any step; an editor only a step assigned to them. Locking again renews the lock.
    """
    _owner_or_assignee(db, task_id, user)
    try:
        return _response(machine.lock_task(db, task_id, user_id=user.id, note=req.note, hours=req.hours), db)
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found") from exc
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.delete("/{task_id}/lock", response_model=TaskActionResponse)
def unlock_task(task_id: str, user: CurrentUser = Depends(require_editor), db: Session = Depends(get_db)):
    """Release a lock: its holder or the owner. The step then runs as usual."""
    try:
        return _response(machine.unlock_task(db, task_id, user_id=user.id, is_owner=user.is_owner), db)
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found") from exc
    except PermissionError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc


@router.patch("/{task_id}/assign", response_model=TaskActionResponse)
def assign_task(task_id: str, req: AssignRequest, user: CurrentUser = Depends(require_owner), db: Session = Depends(get_db)):
    """Make an editor responsible for a step. That editor may then start or retry it."""
    return _owner_action(machine.assign_task, db, task_id, req.user_id, by=str(user.id))


@router.patch("/{task_id}/mode", response_model=TaskActionResponse)
def set_task_mode(
    task_id: str, req: TaskModeRequest, user: CurrentUser = Depends(require_owner), db: Session = Depends(get_db)
):
    """Give one task its own operating mode."""
    if req.mode == OperatingMode.CUSTOM:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "CUSTOM applies to a whole project; choose AUTO, MANUAL or HYBRID")
    return _owner_action(machine.set_task_mode, db, task_id, req.mode.value if req.mode else None, by=str(user.id))


# ─── People ───────────────────────────────────────────────────────────────

users_router = APIRouter(prefix="/users", tags=["users"])


class UserItem(BaseModel):
    id: int
    email: str
    role: str
    display_name: Optional[str] = None


@users_router.get("", response_model=List[UserItem])
def list_users(user: CurrentUser = Depends(require_owner), db: Session = Depends(get_db)):
    """Active people who can sign in to the dashboard. Owner only."""
    rows = db.query(User).filter(User.is_active.is_(True)).order_by(User.email).all()
    return [
        UserItem(id=u.id, email=u.email, role=u.role.value, display_name=u.display_name)
        for u in rows if u.role.value != "service"
    ]
