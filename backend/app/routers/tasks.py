"""Owner control over single tasks: start a held task, retry a stopped one, set its mode."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth.rbac import CurrentUser, require_owner
from app.db.base import get_db
from app.db.models import Task
from app.workflow import machine
from app.workflow.modes import OperatingMode

router = APIRouter(prefix="/tasks", tags=["tasks"])


class TaskActionResponse(BaseModel):
    id: str
    project_id: str
    stage_name: str
    status: str
    mode_override: Optional[str] = None
    hold_reason: Optional[str] = None


class TaskModeRequest(BaseModel):
    mode: Optional[OperatingMode] = None  # null: follow the project again


def _response(task: Task) -> TaskActionResponse:
    return TaskActionResponse(
        id=task.id, project_id=task.project_id, stage_name=task.stage_name,
        status=task.status.value, mode_override=task.mode_override, hold_reason=task.hold_reason,
    )


def _owner_action(action, *args, **kwargs) -> TaskActionResponse:
    try:
        return _response(action(*args, **kwargs))
    except LookupError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "task not found") from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.post("/{task_id}/start", response_model=TaskActionResponse)
def start_task(task_id: str, user: CurrentUser = Depends(require_owner), db: Session = Depends(get_db)):
    """Start a task that MANUAL mode is holding."""
    return _owner_action(machine.start_held_task, db, task_id, by=str(user.id))


@router.post("/{task_id}/retry", response_model=TaskActionResponse)
def retry_task(task_id: str, user: CurrentUser = Depends(require_owner), db: Session = Depends(get_db)):
    """Run a failed, blocked or rejected task again after its cause was fixed."""
    return _owner_action(machine.retry_task, db, task_id, by=str(user.id))


@router.patch("/{task_id}/mode", response_model=TaskActionResponse)
def set_task_mode(
    task_id: str, req: TaskModeRequest, user: CurrentUser = Depends(require_owner), db: Session = Depends(get_db)
):
    """Give one task its own operating mode."""
    if req.mode == OperatingMode.CUSTOM:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "CUSTOM applies to a whole project; choose AUTO, MANUAL or HYBRID")
    return _owner_action(machine.set_task_mode, db, task_id, req.mode.value if req.mode else None, by=str(user.id))
