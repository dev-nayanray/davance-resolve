"""The eight work statuses shown to the owner.

A status is always derived from what happened, never typed in by an agent:
work that merely finished is "COMPLETED — NOT VERIFIED", only a passed check
makes it "VERIFIED", and only an owner decision makes it "OWNER APPROVED".
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Dict, Optional

from app.workflow.stages import WorkflowStage
from app.workflow.states import TaskStatus


class WorkStatus(str, Enum):
    NOT_STARTED = "NOT STARTED"
    IN_PROGRESS = "IN PROGRESS"
    COMPLETED_NOT_VERIFIED = "COMPLETED — NOT VERIFIED"
    TESTING = "TESTING"
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    NEEDS_REVISION = "NEEDS REVISION"
    OWNER_APPROVED = "OWNER APPROVED"


_QC_STAGES = {int(WorkflowStage.PRE_RENDER_QC), int(WorkflowStage.POST_RENDER_QC)}

_BY_TASK_STATUS = {
    TaskStatus.PENDING: WorkStatus.NOT_STARTED,
    TaskStatus.QUEUED: WorkStatus.IN_PROGRESS,
    TaskStatus.RUNNING: WorkStatus.IN_PROGRESS,
    TaskStatus.SUCCEEDED: WorkStatus.COMPLETED_NOT_VERIFIED,
    TaskStatus.WAITING_APPROVAL: WorkStatus.COMPLETED_NOT_VERIFIED,
    TaskStatus.APPROVED: WorkStatus.OWNER_APPROVED,
    TaskStatus.CHANGES_REQUESTED: WorkStatus.NEEDS_REVISION,
    TaskStatus.REJECTED: WorkStatus.NEEDS_REVISION,
    TaskStatus.BLOCKED: WorkStatus.NEEDS_REVISION,
    TaskStatus.NEEDS_REVIEW: WorkStatus.NEEDS_REVISION,
    TaskStatus.FAILED: WorkStatus.FAILED,
    TaskStatus.SUPERSEDED: WorkStatus.NEEDS_REVISION,
    TaskStatus.CANCELLED: WorkStatus.NOT_STARTED,
}


def task_work_status(
    stage: int,
    status: TaskStatus,
    output_json: Optional[Dict[str, Any]] = None,
    *,
    approved_by_owner: bool = False,
    approved_automatically: bool = False,
) -> WorkStatus:
    """The owner-facing status of one task.

    `approved_by_owner` / `approved_automatically` describe an approval recorded
    for this task's result. An automatic approval (AUTO mode) is not the owner's.
    """
    if approved_by_owner:
        return WorkStatus.OWNER_APPROVED
    if status == TaskStatus.APPROVED and approved_automatically:
        return WorkStatus.COMPLETED_NOT_VERIFIED
    if stage in _QC_STAGES:
        if status in {TaskStatus.QUEUED, TaskStatus.RUNNING}:
            return WorkStatus.TESTING
        verdict = (output_json or {}).get("qc_status")
        if status == TaskStatus.SUCCEEDED and verdict in {"PASS", "PASS_WITH_WARNINGS"}:
            return WorkStatus.VERIFIED
        if status == TaskStatus.BLOCKED and verdict == "FAIL":
            return WorkStatus.FAILED
    return _BY_TASK_STATUS[status]
