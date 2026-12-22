"""What may leave the system, and when: the owner's approvals decide it.

- The delivery zip (it holds the video) can be downloaded only after the owner approved the package it belongs to.
- "Manually delivered" can be recorded only after the owner's publish approval.
- Before the owner approves the final render, only the owner may download a render (to review it); editors and
  viewers watch it through the page's preview.

Each check looks at the newest decision gate of the project. A new version of the work (a revision, a restart) makes
a new gate, so an approval of an older version does not open the newer one.
"""
from __future__ import annotations

from typing import Optional, Tuple

from sqlalchemy.orm import Session

from app.db.models import AgentOutput, Approval, ApprovalDecision, Task, TaskStatus
from app.workflow.stages import WorkflowStage


class NotApproved(Exception):
    """The owner has not approved what this action needs. The message says what is missing."""


def _latest(db: Session, project_id: str, stage: WorkflowStage) -> Optional[Task]:
    return (
        db.query(Task)
        .filter(Task.project_id == project_id, Task.stage == int(stage))
        .order_by(Task.created_at.desc(), Task.id.desc())
        .first()
    )


def gate_approval(db: Session, project_id: str, gate: WorkflowStage) -> Optional[Approval]:
    """The owner's approval on the project's newest `gate`, or None if that gate is not approved."""
    task = _latest(db, project_id, gate)
    if task is None or task.status != TaskStatus.APPROVED or task.approval_id is None:
        return None
    approval = db.get(Approval, task.approval_id)
    if approval is None or approval.decision != ApprovalDecision.APPROVE:
        return None
    return approval


def _approved_output(db: Session, approval: Approval) -> Optional[AgentOutput]:
    ref = approval.artifact_ref or ""
    if not ref.startswith("agent_outputs:"):
        return None
    try:
        return db.get(AgentOutput, int(ref.split(":", 1)[1]))
    except ValueError:
        return None


def approved_package(db: Session, project_id: str) -> Tuple[Approval, AgentOutput]:
    """The package the owner approved, newest version. Raises NotApproved."""
    approval = gate_approval(db, project_id, WorkflowStage.PACKAGE_APPROVAL)
    if approval is None:
        raise NotApproved("the publishing package has not been approved yet: the owner approves it on the Review page")
    output = _approved_output(db, approval)
    if output is None or output.project_id != project_id:
        raise NotApproved("the approved package could not be found")
    return approval, output


def approved_publish(db: Session, project_id: str) -> Tuple[Approval, AgentOutput]:
    """The package the owner approved for publishing. Raises NotApproved."""
    approved_package(db, project_id)
    approval = gate_approval(db, project_id, WorkflowStage.PUBLISH_APPROVAL)
    if approval is None:
        raise NotApproved("publishing has not been approved: the owner gives the publish approval on the Review page")
    output = _approved_output(db, approval)
    if output is None or output.project_id != project_id:
        raise NotApproved("the package approved for publishing could not be found")
    return approval, output


def final_render_approved(db: Session, project_id: str) -> bool:
    return gate_approval(db, project_id, WorkflowStage.FINAL_RENDER_APPROVAL) is not None
