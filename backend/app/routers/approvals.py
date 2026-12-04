"""Approvals router — owner approves / requests changes / rejects artifacts."""
from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.rbac import CurrentUser, require_owner
from app.db.base import get_db
from app.db.models import Approval, ApprovalDecision
from app.workflow import machine

router = APIRouter(prefix="/approvals", tags=["approvals"])


class ApprovalRequest(BaseModel):
    project_id: str
    approval_type: str = Field(description="editing_plan|color_grade|audio_mix|final_rights_review|final_render|package|publish")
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
