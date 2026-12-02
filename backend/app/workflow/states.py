"""Task states and project states.

These enums are the single source of truth for state names across the
backend, the dashboard, and the tests. Do NOT invent states elsewhere.

Task states (13) — per-task, transitioned only by the workflow engine:
    PENDING             The task is created but not yet ready to run
                        (waiting on dependencies or approvals).
    QUEUED              Dependencies satisfied; enqueued for a worker.
    RUNNING             A worker has picked up the task and is executing.
    SUCCEEDED           The task completed successfully; output committed.
    WAITING_APPROVAL    The task produced an artifact that needs owner sign-off.
    APPROVED            Owner approved the artifact.
    CHANGES_REQUESTED   Owner requested changes; task returns to its agent.
    REJECTED            Owner rejected; task is terminal unless re-opened.
    FAILED              The task failed (retries exhausted).
    BLOCKED             An upstream condition blocks the task (rights, media).
    NEEDS_REVIEW        Retries/corrections exhausted; owner must intervene.
    SUPERSEDED          A new version of an upstream artifact replaced this task.
    CANCELLED           Owner cancelled the task.

Project states (17) — per-project, rollup of task states for the dashboard:
    CREATED, MEDIA_RECEIVED, ANALYZING, PLANNING, EDITING, COLOR, FUSION,
    AUDIO, RIGHTS_REVIEW, QC, EXPORTING, READY_FOR_APPROVAL, APPROVED,
    PUBLISHED, COMPLETED, FAILED, NEEDS_REVIEW
"""
from __future__ import annotations

from enum import Enum


class TaskStatus(str, Enum):
    PENDING = "PENDING"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    APPROVED = "APPROVED"
    CHANGES_REQUESTED = "CHANGES_REQUESTED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    SUPERSEDED = "SUPERSEDED"
    CANCELLED = "CANCELLED"


class ProjectStatus(str, Enum):
    CREATED = "CREATED"
    MEDIA_RECEIVED = "MEDIA_RECEIVED"
    ANALYZING = "ANALYZING"
    PLANNING = "PLANNING"
    EDITING = "EDITING"
    COLOR = "COLOR"
    FUSION = "FUSION"
    AUDIO = "AUDIO"
    RIGHTS_REVIEW = "RIGHTS_REVIEW"
    QC = "QC"
    EXPORTING = "EXPORTING"
    READY_FOR_APPROVAL = "READY_FOR_APPROVAL"
    APPROVED = "APPROVED"
    PUBLISHED = "PUBLISHED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    NEEDS_REVIEW = "NEEDS_REVIEW"


# Terminal task states (no further transition out without owner action).
TERMINAL_STATES = frozenset(
    {
        TaskStatus.SUCCEEDED,
        TaskStatus.APPROVED,
        TaskStatus.REJECTED,
        TaskStatus.FAILED,
        TaskStatus.NEEDS_REVIEW,
        TaskStatus.SUPERSEDED,
        TaskStatus.CANCELLED,
    }
)

# States that block downstream progress until resolved.
BLOCKING_STATES = frozenset(
    {TaskStatus.WAITING_APPROVAL, TaskStatus.BLOCKED, TaskStatus.NEEDS_REVIEW}
)
