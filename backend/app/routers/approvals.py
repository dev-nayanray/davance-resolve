"""Approvals router — owner approves / requests changes / rejects artifacts."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.rbac import CurrentUser, require_owner
from app.db.base import get_db
from app.db.models import Approval, ApprovalDecision, Project, Task
from app.media.preview import build_previews
from app.workflow import machine
from app.workflow.stages import APPROVAL_GATES, WorkflowStage
from app.workflow.states import TaskStatus

router = APIRouter(prefix="/approvals", tags=["approvals"])


class ApprovalRequest(BaseModel):
    project_id: str
    approval_type: str = Field(description="editing_plan|color_grade|audio_mix|final_rights_review|final_render|package|publish|photo_plan|photo_edit|photo_final")
    artifact_ref: str = Field(description="e.g. 'agent_outputs:42'")
    artifact_version: str = Field(description="exact version being approved")
    decision: str = Field(description="APPROVE|REQUEST_CHANGES|REJECT")
    comments: Optional[str] = None


class ApprovalResponse(BaseModel):
    id: int
    project_id: str
    approval_type: str
    artifact_ref: str
    artifact_version: str
    decision: str
    comments: Optional[str] = None
    decided_by: Optional[int] = None
    decided_at: str


@router.post("", response_model=ApprovalResponse, status_code=status.HTTP_201_CREATED)
def record_approval(
    req: ApprovalRequest,
    user: CurrentUser = Depends(require_owner),
    db: Session = Depends(get_db),
):
    """Record an owner approval decision. Owner only — RBAC enforced."""
    if req.decision == "REQUEST_CHANGES" and not (req.comments or "").strip():
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "say what should change")
    if req.decision not in {"APPROVE", "REQUEST_CHANGES", "REJECT"}:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "decision must be APPROVE|REQUEST_CHANGES|REJECT")
    try:
        decision = ApprovalDecision(req.decision)
    except ValueError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid decision")
    try:
        approval = machine.record_approval(
            db,
            project_id=req.project_id,
            approval_type=req.approval_type,
            artifact_ref=req.artifact_ref,
            artifact_version=req.artifact_version,
            decision=decision,
            comments=req.comments,
            decided_by=user.id,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    machine.advance(db, req.project_id)
    return _approval_to_response(approval)


class PendingApproval(BaseModel):
    """One decision the owner can make now. Post these fields back to record it."""

    project_id: str
    project_name: str
    task_id: str
    stage: int
    stage_name: str
    approval_type: str
    artifact_ref: str
    artifact_version: str
    summary: str
    warnings: List[str]
    details: Dict[str, Any] = Field(description="The result being approved, as the agent produced it")
    previews: List[Dict[str, Any]] = Field(default_factory=list, description="Frames, audio, video or images to look at; links expire after an hour")
    waiting_since: str


@router.get("/pending", response_model=List[PendingApproval])
def list_pending_approvals(
    project_id: Optional[str] = None,
    user: CurrentUser = Depends(require_owner),
    db: Session = Depends(get_db),
):
    """Everything waiting for an owner decision, oldest first."""
    query = (
        db.query(Task)
        .filter(
            Task.stage.in_([int(s) for s in APPROVAL_GATES]),
            Task.status.in_([TaskStatus.WAITING_APPROVAL, TaskStatus.SUCCEEDED]),
        )
        .order_by(Task.updated_at.asc(), Task.id.asc())
    )
    if project_id:
        query = query.filter(Task.project_id == project_id)
    pending = []
    for task in query.all():
        output = machine.gate_artifact(db, task) if machine.is_awaiting_decision(db, task) else None
        if output is None:
            continue
        result = output.output_json or {}
        project = db.get(Project, task.project_id)
        approval_type = machine.APPROVAL_TYPE_BY_GATE[WorkflowStage(task.stage)]
        pending.append(PendingApproval(
            project_id=task.project_id,
            project_name=project.name,
            task_id=task.id,
            stage=task.stage,
            stage_name=task.stage_name,
            approval_type=approval_type,
            artifact_ref=f"agent_outputs:{output.id}",
            artifact_version=machine.output_version(output),
            summary=result.get("summary") or "",
            warnings=[w for w in result.get("warnings") or [] if w],
            details=result,
            previews=build_previews(db, project, approval_type, result),
            waiting_since=task.updated_at.isoformat(),
        ))
    return pending


@router.get("", response_model=List[ApprovalResponse])
def list_approvals(
    project_id: Optional[str] = None,
    user: CurrentUser = Depends(require_owner),
    db: Session = Depends(get_db),
):
    """List approvals, optionally filtered by project."""
    q = db.query(Approval)
    if project_id:
        q = q.filter(Approval.project_id == project_id)
    rows = q.order_by(Approval.decided_at.desc()).all()
    return [_approval_to_response(a) for a in rows]


def _approval_to_response(a: Approval) -> ApprovalResponse:
    return ApprovalResponse(
        id=a.id,
        project_id=a.project_id,
        approval_type=a.approval_type,
        artifact_ref=a.artifact_ref,
        artifact_version=a.artifact_version,
        decision=a.decision.value,
        comments=a.comments,
        decided_by=a.decided_by,
        decided_at=a.decided_at.isoformat(),
    )
