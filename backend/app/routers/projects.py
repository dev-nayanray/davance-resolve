"""Projects router — create, list, get, advance."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.auth.rbac import CurrentUser, require_editor, require_viewer
from app.db.base import get_db
from app.db.models import Project, Task
from app.workflow import machine
from app.workflow.states import ProjectStatus, TaskStatus

router = APIRouter(prefix="/projects", tags=["projects"])


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.strip().lower())
    s = re.sub(r"-+", "-", s).strip("-")
    return s or "project"


class CreateProjectRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    slug: Optional[str] = None
    type: str = Field(description="youtube_essay | short | documentary | ...")
    brief: Optional[Dict[str, Any]] = None
    target_platforms: Optional[Dict[str, Any]] = None
    target_duration: Optional[int] = Field(default=None, ge=1, description="seconds")
    aspect_ratio: Optional[str] = None
    frame_rate: Optional[float] = None
    resolution: Optional[str] = None

    @field_validator("aspect_ratio")
    @classmethod
    def _check_ar(cls, v):
        if v is None:
            return v
        if not re.match(r"^\d+:\d+$", v):
            raise ValueError("aspect_ratio must be like '16:9'")
        return v


class ProjectResponse(BaseModel):
    id: str
    name: str
    slug: str
    type: str
    status: str
    owner_id: Optional[int] = None
    target_platforms: Optional[Dict[str, Any]] = None
    target_duration: Optional[int] = None
    aspect_ratio: Optional[str] = None
    frame_rate: Optional[float] = None
    resolution: Optional[str] = None
    brief: Optional[Dict[str, Any]] = None
    created_at: str
    updated_at: str


class TaskSummary(BaseModel):
    id: str
    stage: int
    stage_name: str
    agent_id: Optional[str] = None
    status: str
    retry_count: int
    cost_usd: float
    error: Optional[str] = None
    heartbeat_at: Optional[str] = None


class ProjectDetailResponse(ProjectResponse):
    tasks: List[TaskSummary] = []


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(
    req: CreateProjectRequest,
    user: CurrentUser = Depends(require_editor),
    db: Session = Depends(get_db),
):
    """Create a new project. Editor or owner only."""
    slug = req.slug or _slugify(req.name)
    existing = db.query(Project).filter(Project.slug == slug).first()
    if existing is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "slug already in use")
    project = machine.create_project(
        db,
        name=req.name,
        slug=slug,
        project_type=req.type,
        owner_id=user.id,
        brief=req.brief,
        target_platforms=req.target_platforms,
        target_duration=req.target_duration,
        aspect_ratio=req.aspect_ratio,
        frame_rate=req.frame_rate,
        resolution=req.resolution,
    )
    # Auto-advance: move the first task from PENDING to QUEUED.
    machine.advance(db, project.id)
    db.refresh(project)
    return _project_to_response(project)


@router.get("", response_model=List[ProjectResponse])
def list_projects(
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
    status_filter: Optional[str] = None,
):
    """List projects. Viewer+ can read."""
    q = db.query(Project)
    if status_filter:
        try:
            ps = ProjectStatus(status_filter)
            q = q.filter(Project.status == ps)
        except ValueError:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"unknown status {status_filter}")
    projects = q.order_by(Project.created_at.desc()).all()
    return [_project_to_response(p) for p in projects]


@router.get("/{project_id}", response_model=ProjectDetailResponse)
def get_project(
    project_id: str,
    user: CurrentUser = Depends(require_viewer),
    db: Session = Depends(get_db),
):
    """Get a project with its task graph."""
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    resp = _project_to_response(project)
    tasks = db.query(Task).filter(Task.project_id == project_id).order_by(Task.stage.asc()).all()
    resp["tasks"] = [
        TaskSummary(
            id=t.id,
            stage=t.stage,
            stage_name=t.stage_name,
            agent_id=t.agent_id,
            status=t.status.value,
            retry_count=t.retry_count,
            cost_usd=t.cost_usd,
            error=t.error,
            heartbeat_at=t.heartbeat_at.isoformat() if t.heartbeat_at else None,
        )
        for t in tasks
    ]
    return resp


@router.post("/{project_id}/advance", response_model=Dict[str, Any])
def advance_project(
    project_id: str,
    user: CurrentUser = Depends(require_editor),
    db: Session = Depends(get_db),
):
    """Advance the project's workflow. Editor+ can trigger."""
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    result = machine.advance(db, project_id)
    return result


def _project_to_response(p: Project) -> ProjectResponse:
    return ProjectResponse(
        id=p.id,
        name=p.name,
        slug=p.slug,
        type=p.type,
        status=p.status.value,
        owner_id=p.owner_id,
        target_platforms=p.target_platforms,
        target_duration=p.target_duration,
        aspect_ratio=p.aspect_ratio,
        frame_rate=p.frame_rate,
        resolution=p.resolution,
        brief=p.brief,
        created_at=p.created_at.isoformat(),
        updated_at=p.updated_at.isoformat(),
    )
