"""Agent 1's production plan for a project: direction, script outline, storyboard and schedule."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.agents.input_builder import project_brief
from app.auth.rbac import CurrentUser, require_viewer
from app.db.base import get_db
from app.db.models import AgentOutput, Project, Task
from app.planning.production import build_plan
from app.research.report import approved_for_agents
from app.workflow.stages import WorkflowStage

router = APIRouter(prefix="/projects/{project_id}/plan", tags=["plan"])


class PlanOut(BaseModel):
    project_id: str
    project_name: str
    task_id: Optional[str]
    made_at: Optional[str]
    plan: Optional[Dict[str, Any]]
    # What step 1 stored when it ran. The plan above is rebuilt from the same rules with the research approved now:
    # step 1 runs as soon as the project is made, before any research can be approved.
    stored_research_version: Optional[int]


@router.get("", response_model=PlanOut)
def get_plan(project_id: str, user: CurrentUser = Depends(require_viewer), db: Session = Depends(get_db)):
    project = db.get(Project, project_id)
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    task = (
        db.query(Task)
        .filter(Task.project_id == project_id, Task.stage == int(WorkflowStage.PROJECT_INTAKE), Task.output_id.isnot(None))
        .order_by(Task.created_at.desc(), Task.id.desc())
        .first()
    )
    output = db.get(AgentOutput, task.output_id) if task else None
    stored = (output.output_json or {}).get("production_plan") if output else None
    stored_report = ((stored or {}).get("direction") or {}).get("research_report") or {}
    # The plan is made by fixed rules at $0, so rebuilding it here gives what step 1 would make now.
    plan = build_plan(project_brief(project), approved_for_agents(db, project_id)) if stored is not None else None
    return PlanOut(
        project_id=project.id, project_name=project.name, task_id=task.id if task else None,
        made_at=output.created_at.isoformat() if output else None, plan=plan,
        stored_research_version=stored_report.get("version") if isinstance(stored_report, dict) else None,
    )
