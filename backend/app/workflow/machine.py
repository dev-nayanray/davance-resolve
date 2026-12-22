"""The deterministic workflow state machine.

This module is the ONLY component that transitions task state. The LLM
never decides workflow state. `advance(project_id)`:

  1. Reads the project's tasks.
  2. For each PENDING task, checks if its dependencies are SUCCEEDED and
     its approval gates (if any) are APPROVED for the exact artifact
     version the task references.
  3. If ready, transitions the task to QUEUED and enqueues it for a worker.
  4. Workers call `complete_task()` / `fail_task()` to record results.

SUPERSEDED cascade: when an approved artifact changes (a new version is
committed), all downstream tasks whose `input_version` referenced the old
version are marked SUPERSEDED and re-created with the new input version.

Idempotency: every task has an `idempotency_key` derived from
`(project_id, stage, input_version)`. Re-running with the same key returns
the existing task; no duplicate work is done.
"""
from __future__ import annotations

import math
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import (
    AgentOutput,
    Approval,
    ApprovalDecision,
    Error,
    Event,
    Project,
    ProjectAsset,
    QCStatus,
    Render,
    RenderStatus,
    RightsState,
    Task,
    User,
    UserRole,
)
from app.workflow.states import BLOCKING_STATES, TERMINAL_STATES, ProjectStatus, TaskStatus
from app.workflow.modes import (
    CREATIVE_GATES,
    OperatingMode,
    effective_mode,
    needs_owner_look,
)
from app.workflow.stages import (
    APPROVAL_GATES,
    WorkflowStage,
    final_stage,
    first_stage,
    pipeline_stages,
    stage_agents,
    stage_dependencies,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# Why a ready task is not running. Shown to the owner as written.
HOLD_OWNER_START = "waiting for the owner to start it"
HOLD_NO_MEDIA = "waiting for footage: import media into the project"
HOLD_PAUSED = "the project is paused by the owner"
HOLD_LOCKED = "someone is working on this step by hand"
STOPPABLE_STATES = frozenset({TaskStatus.PENDING, TaskStatus.QUEUED, TaskStatus.RUNNING})

# Task states the owner can retry without changing anything upstream.
RETRYABLE_STATES = frozenset(
    {TaskStatus.FAILED, TaskStatus.BLOCKED, TaskStatus.NEEDS_REVIEW, TaskStatus.REJECTED, TaskStatus.CANCELLED}
)

APPROVAL_TYPE_BY_GATE: Dict[WorkflowStage, str] = {
    WorkflowStage.EDITING_PLAN_APPROVAL: "editing_plan",
    WorkflowStage.COLOR_APPROVAL: "color_grade",
    WorkflowStage.AUDIO_APPROVAL: "audio_mix",
    WorkflowStage.FINAL_RIGHTS_REVIEW: "final_rights_review",
    WorkflowStage.FINAL_RENDER_APPROVAL: "final_render",
    WorkflowStage.PACKAGE_APPROVAL: "package",
    WorkflowStage.PUBLISH_APPROVAL: "publish",
    WorkflowStage.PHOTO_PLAN_APPROVAL: "photo_plan",
    WorkflowStage.PHOTO_EDIT_APPROVAL: "photo_edit",
    WorkflowStage.PHOTO_FINAL_APPROVAL: "photo_final",
}


class OwnershipLostError(ValueError):
    """The caller's task claim is no longer the active attempt."""


class DomainBlockedError(ValueError):
    """A schema-valid output failed a production domain interlock."""


def _backoff_seconds(attempt: int) -> float:
    settings = get_settings()
    base = max(0.0, settings.TASK_RETRY_BACKOFF_BASE_SECONDS)
    cap = max(0.0, settings.TASK_RETRY_BACKOFF_MAX_SECONDS)
    if base == 0 or cap == 0:
        return 0.0
    return min(cap, base * (2 ** max(0, attempt - 1)))


def finite_json(value: Any) -> Any:
    """Replace NaN/Infinity with None: PostgreSQL JSON rejects them, SQLite does not."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {key: finite_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [finite_json(item) for item in value]
    return value


def _clear_claim(task: Task) -> None:
    task.claimed_by = None
    task.claim_token = None
    task.claimed_at = None
    task.heartbeat_at = None


def _record_event(
    db: Session,
    *,
    project_id: Optional[str],
    task_id: Optional[str],
    event_type: str,
    from_state: Optional[str] = None,
    to_state: Optional[str] = None,
    by: str = "system",
    reason: Optional[str] = None,
) -> None:
    """Append an audit event. Events are append-only."""
    db.add(
        Event(
            project_id=project_id,
            task_id=task_id,
            event_type=event_type,
            from_state=from_state,
            to_state=to_state,
            by=by,
            reason=reason,
        )
    )


def _idempotency_key(project_id: str, stage: WorkflowStage, input_version: str = "") -> str:
    """Derive a stable idempotency key from (project, stage, input_version).

    The same key always maps to the same task — re-running a stage with the
    same input returns the existing task and does no duplicate work.
    """
    return f"{project_id}:stage{int(stage)}:{input_version or 'default'}"


def create_project(
    db: Session,
    *,
    name: str,
    slug: str,
    project_type: str,
    owner_id: Optional[int] = None,
    brief: Optional[Dict[str, Any]] = None,
    target_platforms: Optional[Dict[str, Any]] = None,
    target_duration: Optional[int] = None,
    aspect_ratio: Optional[str] = None,
    frame_rate: Optional[float] = None,
    resolution: Optional[str] = None,
    operating_mode: str = OperatingMode.HYBRID.value,
) -> Project:
    """Create a new project and its Project Intake task (stage 1).

    The project starts with a single PENDING task at stage 1 (Project Intake).
    `advance(project_id)` will move it to QUEUED, then a worker runs A01 to
    produce the project brief.
    """
    project_id = str(uuid.uuid4())
    project = Project(
        id=project_id,
        name=name,
        slug=slug,
        type=project_type,
        status=ProjectStatus.CREATED,
        owner_id=owner_id,
        brief=brief,
        target_platforms=target_platforms,
        target_duration=target_duration,
        aspect_ratio=aspect_ratio,
        frame_rate=frame_rate,
        resolution=resolution,
        operating_mode=operating_mode,
    )
    db.add(project)
    db.flush()  # populate project.id is the UUID; relationships need the row to exist

    # Create the first task: Project Intake (stage 1), or Photo Intake for a photo project.
    stage = first_stage(project_type)
    task = Task(
        id=str(uuid.uuid4()),
        project_id=project_id,
        stage=int(stage),
        stage_name=stage.name,
        agent_id=stage_agents(stage)[0],
        status=TaskStatus.PENDING,
        idempotency_key=_idempotency_key(project_id, stage),
        input_version="initial",
    )
    db.add(task)
    db.flush()  # flush the task so the event FK is satisfiable
    _record_event(
        db,
        project_id=project_id,
        task_id=task.id,
        event_type="project_created",
        to_state=ProjectStatus.CREATED.value,
        by=str(owner_id) if owner_id else "system",
    )
    db.commit()
    db.refresh(project)
    return project


def _dependency_tasks_satisfied(db: Session, task: Task) -> bool:
    """Return True if all dependency-stage tasks for `task` are satisfied.

    A dependency is satisfied when the latest task for that dependency stage
    in the same project is SUCCEEDED. For approval-gate stages (which never
    run an agent), the dependency is satisfied when the gate task is APPROVED.
    For SELF-GATE stages (stage 11, Final Rights Review), the dependency is
    satisfied when the task is SUCCEEDED AND an APPROVE exists on its output.
    A SUPERSEDED task does not count.
    """
    stage = WorkflowStage(task.stage)
    deps = stage_dependencies(stage)
    if not deps:
        return True
    gate_stages = set(APPROVAL_GATES.keys())
    self_gate_stages = {s for s, g in APPROVAL_GATES.items() if s == g}
    for dep_stage in deps:
        latest = (
            db.query(Task)
            .filter(Task.project_id == task.project_id, Task.stage == int(dep_stage))
            .order_by(Task.created_at.desc(), Task.id.desc())
            .first()
        )
        if latest is None:
            return False
        if dep_stage in self_gate_stages:
            # Self-gate: the agent ran (SUCCEEDED) AND the owner approved
            # (→ APPROVED). Either SUCCEEDED or APPROVED means the agent ran.
            if latest.status not in {TaskStatus.SUCCEEDED, TaskStatus.APPROVED}:
                return False
            # Check for an APPROVE on this task's output.
            output = db.get(AgentOutput, latest.output_id) if latest.output_id else None
            artifact_version = (
                (output.artifact_version or output.input_version)
                if output is not None
                else latest.input_version
            ) or "default"
            approval = (
                db.query(Approval)
                .filter(
                    Approval.project_id == task.project_id,
                    Approval.approval_type == "final_rights_review",
                    Approval.artifact_ref == f"agent_outputs:{latest.output_id}",
                    Approval.artifact_version == artifact_version,
                    Approval.decision == ApprovalDecision.APPROVE,
                )
                .order_by(Approval.decided_at.desc())
                .first()
            )
            if approval is None:
                return False
        elif dep_stage in gate_stages:
            # Pure gate dependency: satisfied when APPROVED.
            if latest.status != TaskStatus.APPROVED:
                return False
        else:
            # Agent dependency: satisfied when SUCCEEDED.
            if latest.status != TaskStatus.SUCCEEDED:
                return False
    return True


def _artifact_stage(gate: WorkflowStage) -> WorkflowStage:
    """The stage whose output a gate decides on.

    Publish approval gates the package-approval gate; the artifact is still the
    publishing package, so gates are followed until a working stage is found.
    """
    stage = APPROVAL_GATES[gate]
    while stage in APPROVAL_GATES and APPROVAL_GATES[stage] != stage:
        stage = APPROVAL_GATES[stage]
    return stage


def output_version(output: AgentOutput) -> str:
    return output.artifact_version or output.input_version or "default"


def gate_artifact(db: Session, gate_task: Task) -> Optional[AgentOutput]:
    """The exact output a decision on `gate_task` applies to, or None if there is none yet."""
    stage = _artifact_stage(WorkflowStage(gate_task.stage))
    latest = (
        db.query(Task)
        .filter(
            Task.project_id == gate_task.project_id,
            Task.stage == int(stage),
            Task.status.in_([TaskStatus.SUCCEEDED, TaskStatus.APPROVED]),
        )
        .order_by(Task.created_at.desc(), Task.id.desc())
        .first()
    )
    return db.get(AgentOutput, latest.output_id) if latest is not None and latest.output_id else None


def is_awaiting_decision(db: Session, task: Task) -> bool:
    """True when the owner can decide on this gate right now."""
    stage = WorkflowStage(task.stage)
    if stage not in APPROVAL_GATES:
        return False
    if APPROVAL_GATES[stage] == stage:  # self-gate: the agent has run, the decision is open
        return task.status == TaskStatus.SUCCEEDED
    return task.status == TaskStatus.WAITING_APPROVAL


def _approval_gate_satisfied(db: Session, task: Task) -> tuple[bool, str]:
    """Return (satisfied, reason).

    A gate requires an APPROVE for the exact artifact version produced by the
    upstream stage. If no approval exists yet, the gate is WAITING_APPROVAL.
    """
    stage = WorkflowStage(task.stage)
    if stage not in APPROVAL_GATES:
        return True, "no gate"
    output = gate_artifact(db, task)
    if output is None:
        return False, f"no approved artifact for stage {_artifact_stage(stage).name}"
    approval = (
        db.query(Approval)
        .filter(
            Approval.project_id == task.project_id,
            Approval.approval_type == APPROVAL_TYPE_BY_GATE[stage],
            Approval.artifact_ref == f"agent_outputs:{output.id}",
            Approval.artifact_version == output_version(output),
            Approval.decision == ApprovalDecision.APPROVE,
        )
        .order_by(Approval.decided_at.desc())
        .first()
    )
    if approval is None:
        return False, "awaiting owner approval"
    return True, "approved"


def _hold_reason(db: Session, project: Project, task: Task) -> Optional[str]:
    """Why a task whose dependencies are satisfied must not run yet, or None."""
    from app.agents.permissions import component_for_task, is_enabled

    if project.paused_at is not None:
        return HOLD_PAUSED
    if lock_is_active(task):
        return HOLD_LOCKED
    component = component_for_task(task)
    if not is_enabled(db, component):
        return f"{component.name} is switched off by the owner"
    if task.hold_reason == HOLD_NO_MEDIA and not has_media(db, project.id):
        return HOLD_NO_MEDIA
    if not task.owner_started and effective_mode(db, project, task, component.id) == OperatingMode.MANUAL:
        return HOLD_OWNER_START
    return None


def has_media(db: Session, project_id: str) -> bool:
    return db.query(ProjectAsset.id).filter(ProjectAsset.project_id == project_id).first() is not None


def _unqueue(db: Session, task: Task, reason: str) -> bool:
    """Take a QUEUED task back to PENDING unless a worker has just claimed it."""
    result = db.execute(
        update(Task)
        .where(Task.id == task.id, Task.status == TaskStatus.QUEUED)
        .values(status=TaskStatus.PENDING, hold_reason=reason, updated_at=_utcnow())
        .execution_options(synchronize_session=False)
    )
    db.refresh(task)
    if result.rowcount != 1:
        return False
    _record_event(
        db, project_id=task.project_id, task_id=task.id, event_type="task_transition",
        from_state=TaskStatus.QUEUED.value, to_state=TaskStatus.PENDING.value, reason=reason,
    )
    return True


def _automatic_approval(db: Session, project: Project, gate_task: Task) -> Optional[AgentOutput]:
    """In AUTO mode, the output this creative gate may approve by itself."""
    from app.agents.catalog import COMPONENT_BY_STAGE

    gate = WorkflowStage(gate_task.stage)
    if gate not in CREATIVE_GATES:
        return None
    component = COMPONENT_BY_STAGE[_artifact_stage(gate)]
    if effective_mode(db, project, gate_task, component.id) != OperatingMode.AUTO:
        return None
    output = gate_artifact(db, gate_task)
    if output is None or ".rev" in output_version(output):
        return None  # the owner asked for this revision, so the owner checks it
    return output if needs_owner_look(output.output_json or {}) is None else None


def advance(db: Session, project_id: str) -> Dict[str, Any]:
    """Advance the project: transition ready PENDING tasks to QUEUED.

    This is the main entry point of the state machine. It is idempotent:
    calling it multiple times has the same effect as calling it once.

    Returns a summary dict: {advanced: int, blocked: list, waiting: list}.
    """
    project = db.get(Project, project_id)
    if project is None:
        raise ValueError(f"project {project_id} not found")

    advanced = 0
    blocked: List[str] = []
    waiting: List[str] = []

    pending_tasks = (
        db.query(Task)
        .filter(
            Task.project_id == project_id,
            Task.status.in_([TaskStatus.PENDING, TaskStatus.WAITING_APPROVAL, TaskStatus.QUEUED]),
        )
        .order_by(Task.stage.asc(), Task.created_at.asc(), Task.id.asc())
        .all()
    )
    automatic: List[tuple[str, AgentOutput]] = []

    for task in pending_tasks:
        if task.status == TaskStatus.QUEUED:
            # Already released; only a changed setting can take it back.
            hold = _hold_reason(db, project, task)
            if hold and _unqueue(db, task, hold):
                blocked.append(task.id)
            continue
        deps_ok = _dependency_tasks_satisfied(db, task)
        # For self-gate stages (gate stage == gated stage), the agent must run
        # FIRST (to produce the artifact), THEN the owner approves. So we skip
        # the gate check for self-gates and move to QUEUED. The gate check
        # applies to DOWNSTREAM stages (which depend on the self-gate).
        stage = WorkflowStage(task.stage)
        is_self_gate = stage in APPROVAL_GATES and APPROVAL_GATES[stage] == stage
        if is_self_gate:
            gate_ok, gate_reason = True, "self-gate (agent runs first)"
        else:
            gate_ok, gate_reason = _approval_gate_satisfied(db, task)

        if not deps_ok:
            # Still waiting on dependencies — leave PENDING.
            continue
        if not gate_ok:
            # Transition to WAITING_APPROVAL (if not already) and stop.
            if task.status != TaskStatus.WAITING_APPROVAL:
                _transition_task(db, task, TaskStatus.WAITING_APPROVAL, reason=gate_reason)
            output = _automatic_approval(db, project, task)
            if output is not None:
                automatic.append((APPROVAL_TYPE_BY_GATE[stage], output))
            else:
                waiting.append(task.id)
            continue
        hold = _hold_reason(db, project, task) if stage_agents(stage) else None
        if hold:
            if task.hold_reason != hold:
                task.hold_reason = hold
                _record_event(db, project_id=project_id, task_id=task.id, event_type="task_held", reason=hold)
            blocked.append(task.id)
            continue
        # Dependencies and gates satisfied → enqueue.
        task.hold_reason = None
        _transition_task(db, task, TaskStatus.QUEUED, reason="dependencies satisfied")
        advanced += 1

    # Update project status as a rollup of task states.
    _refresh_project_status(db, project)
    db.commit()

    if automatic:
        for approval_type, output in automatic:
            record_approval(
                db, project_id=project_id, approval_type=approval_type,
                artifact_ref=f"agent_outputs:{output.id}", artifact_version=output_version(output),
                decision=ApprovalDecision.APPROVE, comments="Approved automatically (AUTO mode)",
            )
        following = advance(db, project_id)
        return {
            "advanced": advanced + following["advanced"],
            "blocked": blocked + following["blocked"],
            "waiting": waiting + following["waiting"],
        }
    return {"advanced": advanced, "blocked": blocked, "waiting": waiting}


def _transition_task(
    db: Session, task: Task, new_status: TaskStatus, *, reason: Optional[str] = None, by: str = "system"
) -> None:
    """Transition a task to a new status and record an audit event.

    Validates the transition is legal (no transitions out of terminal states
    except owner-initiated re-open).
    """
    old = task.status
    # Terminal states can transition to APPROVED (for self-gate stages where
    # the agent runs first, then the owner approves the SUCCEEDED output).
    allowed = {TaskStatus.PENDING, TaskStatus.QUEUED, TaskStatus.APPROVED, TaskStatus.SUPERSEDED}
    if APPROVAL_GATES.get(WorkflowStage(task.stage)) == task.stage and old == TaskStatus.SUCCEEDED:
        # A self-gate is decided on after its agent has finished.
        allowed |= {TaskStatus.CHANGES_REQUESTED, TaskStatus.REJECTED}
    if old in TERMINAL_STATES and new_status not in allowed:
        # Terminal states cannot transition except via explicit re-open (PENDING/QUEUED),
        # an owner decision on a self-gate, or a newer version (SUPERSEDED).
        raise ValueError(f"illegal transition {old.value} → {new_status.value} for task {task.id}")
    task.status = new_status
    task.updated_at = _utcnow()
    if new_status == TaskStatus.RUNNING:
        task.heartbeat_at = _utcnow()
    else:
        # A claim token authorizes exactly one RUNNING attempt. Retain
        # claimed_by/claimed_at as provenance, but invalidate the token as
        # soon as the attempt leaves RUNNING.
        task.claim_token = None
        task.heartbeat_at = None
        if new_status in {TaskStatus.PENDING, TaskStatus.QUEUED, TaskStatus.WAITING_APPROVAL}:
            task.claimed_by = None
            task.claimed_at = None
    _record_event(
        db,
        project_id=task.project_id,
        task_id=task.id,
        event_type="task_transition",
        from_state=old.value,
        to_state=new_status.value,
        by=by,
        reason=reason,
    )


def start_task(db: Session, task_id: str, worker_id: str = "worker") -> Optional[Task]:
    """Atomically claim one QUEUED task for a new worker attempt.

    The claim is a conditional UPDATE constrained by task ID, QUEUED
    status, and retry availability. Exactly one concurrent caller can
    transition the row to RUNNING. The returned task carries the unique
    ``claim_token`` for this attempt.
    """
    now = _utcnow()
    claim_token = uuid.uuid4().hex
    stmt = (
        update(Task)
        .where(
            Task.id == task_id,
            Task.status == TaskStatus.QUEUED,
            or_(Task.available_at.is_(None), Task.available_at <= now),
        )
        .values(
            status=TaskStatus.RUNNING,
            claimed_by=worker_id,
            claim_token=claim_token,
            claimed_at=now,
            heartbeat_at=now,
            available_at=None,
            attempt_count=Task.attempt_count + 1,
            updated_at=now,
        )
        .execution_options(synchronize_session=False)
    )
    result = db.execute(stmt)
    if result.rowcount != 1:
        db.rollback()
        return None
    db.expire_all()
    task = db.get(Task, task_id)
    if task is None:  # pragma: no cover - row was just updated
        db.rollback()
        return None
    _record_event(
        db,
        project_id=task.project_id,
        task_id=task.id,
        event_type="task_transition",
        from_state=TaskStatus.QUEUED.value,
        to_state=TaskStatus.RUNNING.value,
        by=worker_id,
        reason=f"worker claimed attempt {task.attempt_count}",
    )
    db.commit()
    db.refresh(task)
    return task


def claim_next_task(
    db: Session,
    *,
    worker_id: str,
    agent_id: Optional[str] = None,
) -> Optional[Task]:
    """Claim the oldest available QUEUED task, retrying lost races."""
    now = _utcnow()
    query = db.query(Task.id).filter(
        Task.status == TaskStatus.QUEUED,
        Task.agent_id.isnot(None),
        or_(Task.available_at.is_(None), Task.available_at <= now),
    )
    if agent_id is not None:
        query = query.filter(Task.agent_id == agent_id)
    candidate_ids = [
        row[0]
        for row in query.order_by(Task.updated_at.asc(), Task.created_at.asc(), Task.id.asc())
        .limit(50)
        .all()
    ]
    # Release the read transaction before conditional updates. This is
    # particularly important for SQLite and for PostgreSQL row visibility.
    db.rollback()
    for task_id in candidate_ids:
        claimed = start_task(db, task_id, worker_id=worker_id)
        if claimed is not None:
            return claimed
    return None


def heartbeat(
    db: Session,
    task_id: str,
    *,
    claim_token: Optional[str] = None,
    worker_id: Optional[str] = None,
) -> bool:
    """Update a RUNNING task heartbeat only for its active claim."""
    task = db.get(Task, task_id)
    if task is None or task.status != TaskStatus.RUNNING:
        return False
    expected_token = claim_token if claim_token is not None else task.claim_token
    if not expected_token:
        return False
    now = _utcnow()
    stmt = (
        update(Task)
        .where(
            Task.id == task_id,
            Task.status == TaskStatus.RUNNING,
            Task.claim_token == expected_token,
        )
        .values(heartbeat_at=now, updated_at=now)
        .execution_options(synchronize_session=False)
    )
    if worker_id is not None:
        stmt = stmt.where(Task.claimed_by == worker_id)
    result = db.execute(stmt)
    if result.rowcount != 1:
        db.rollback()
        return False
    db.commit()
    return True


def release_task(
    db: Session,
    task_id: str,
    *,
    claim_token: str,
    reason: str = "worker shutdown",
    delay_seconds: float = 0.0,
) -> bool:
    """Conditionally release a RUNNING claim back to QUEUED.

    Used for graceful shutdown after the grace period. A stale worker
    cannot release a replacement attempt because the token must match.
    """
    task = db.get(Task, task_id)
    if task is None:
        return False
    now = _utcnow()
    available_at = now + timedelta(seconds=max(0.0, delay_seconds)) if delay_seconds else None
    stmt = (
        update(Task)
        .where(
            Task.id == task_id,
            Task.status == TaskStatus.RUNNING,
            Task.claim_token == claim_token,
        )
        .values(
            status=TaskStatus.QUEUED,
            claimed_by=None,
            claim_token=None,
            claimed_at=None,
            heartbeat_at=None,
            available_at=available_at,
            updated_at=now,
        )
        .execution_options(synchronize_session=False)
    )
    result = db.execute(stmt)
    if result.rowcount != 1:
        db.rollback()
        return False
    _record_event(
        db,
        project_id=task.project_id,
        task_id=task_id,
        event_type="task_transition",
        from_state=TaskStatus.RUNNING.value,
        to_state=TaskStatus.QUEUED.value,
        by="worker",
        reason=reason,
    )
    db.commit()
    return True


def _domain_block_reason(task: Task, output_json: Dict[str, Any]) -> Optional[str]:
    """Return a production interlock reason for schema-valid bad output."""
    stage = WorkflowStage(task.stage)
    if stage in {WorkflowStage.PRE_RENDER_QC, WorkflowStage.POST_RENDER_QC}:
        if output_json.get("qc_status") == "FAIL":
            return "QC FAIL blocks downstream workflow"
        if output_json.get("delivery_readiness") == "NOT_READY":
            return "QC delivery readiness is NOT_READY"
    if stage in {WorkflowStage.RIGHTS_INTAKE, WorkflowStage.FINAL_RIGHTS_REVIEW}:
        report = output_json.get("rights_report") or []
        states = {
            str(item.get("rights_state", "")).upper()
            for item in report
            if isinstance(item, dict)
        }
        if "BLOCKED" in states:
            return "BLOCKED rights block downstream workflow"
        if stage == WorkflowStage.FINAL_RIGHTS_REVIEW and "PENDING" in states:
            return "PENDING rights block final rights approval"
    if stage in {WorkflowStage.MEDIA_SCAN, WorkflowStage.FOOTAGE_ANALYSIS}:
        inventory = output_json.get("media_inventory") or []
        usable = [
            item
            for item in inventory
            if isinstance(item, dict)
            and float(((item.get("duration_seconds") or {}).get("value") or 0)) > 0
            and not item.get("duplicate_of")
        ]
        if not usable:
            return "no usable media inventory"
    if stage == WorkflowStage.EDITING_PLAN and not (output_json.get("shots") or []):
        return "editing plan contains no shots"
    if stage == WorkflowStage.AUDIO:
        audio_qc = output_json.get("audio_qc") or {}
        if isinstance(audio_qc, dict) and audio_qc.get("status") == "SKIPPED":
            return "audio stage was skipped"
    if stage in {WorkflowStage.SOCIAL_PUBLISHING_PACKAGE, WorkflowStage.PUBLISHING_OR_MANUAL}:
        if not (output_json.get("platform_packages") or []):
            return "publishing package contains no platform packages"
        if not output_json.get("manual_delivery_path"):
            return "manual delivery package was not produced"
    if stage == WorkflowStage.COLOR and not output_json.get("color_correction_plan"):
        return "color plan is empty"
    if stage == WorkflowStage.FUSION and not output_json.get("fusion_workflow"):
        return "fusion plan is empty"
    if stage == WorkflowStage.THUMBNAIL:
        thumbnails = output_json.get("thumbnails") or []
        if len(thumbnails) != 3:
            return "thumbnail stage must produce exactly three variations"
        if any(not isinstance(item, dict) or item.get("error") for item in thumbnails):
            return "thumbnail generation reported an error"
    if stage == WorkflowStage.SEO:
        if not output_json.get("titles") or not output_json.get("description"):
            return "SEO package is incomplete"
    if stage == WorkflowStage.RENDER:
        report = output_json.get("final_report") or {}
        if report.get("render_status") != RenderStatus.COMPLETED.value:
            return "render stage did not produce a verified completed render"
        if not report.get("render_id") or not report.get("sha256"):
            return "render stage output lacks verified render metadata"
    if stage == WorkflowStage.FINAL_DELIVERY:
        report = output_json.get("final_report") or {}
        if not report.get("delivery_report_path") or not report.get("delivery_zip_path"):
            return "final delivery report/ZIP was not produced"
    return None


def complete_task(
    db: Session,
    task_id: str,
    *,
    output_json: Dict[str, Any],
    agent_id: str,
    config_version: str,
    input_version: Optional[str] = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    cost_usd: float = 0.0,
    validation_status: str = "VALID",
    claim_token: Optional[str] = None,
) -> Task:
    """Record an output for the active claim and transition the task.

    Production worker/HTTP callers must pass ``claim_token``. The optional
    token preserves trusted in-process callers and older tests, while the
    conditional ownership check prevents a recovered worker from completing
    a replacement attempt when it presents its old token.

    Domain failures are stored for owner review but transition to BLOCKED
    and do not create downstream work.
    """
    task = db.get(Task, task_id)
    if task is None:
        raise ValueError(f"task {task_id} not found")
    if task.status != TaskStatus.RUNNING:
        raise ValueError(f"task {task_id} is not RUNNING (is {task.status.value})")
    if claim_token is not None and task.claim_token != claim_token:
        raise OwnershipLostError(f"task {task_id} claim ownership was lost")
    if task.agent_id is not None and agent_id != task.agent_id:
        raise ValueError(f"agent_id mismatch for task {task_id}: {agent_id} != {task.agent_id}")

    effective_input_version = input_version or task.input_version or "default"
    output_json = finite_json(output_json)
    output = AgentOutput(
        project_id=task.project_id,
        task_id=task.id,
        agent_id=agent_id,
        config_version=config_version,
        input_version=effective_input_version,
        artifact_version=effective_input_version,
        output_json=output_json,
        validation_status=validation_status,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cost_usd=cost_usd,
    )
    db.add(output)
    db.flush()

    # Re-check ownership in the same transaction before committing. The
    # conditional update also prevents a concurrent reaper/reclaim from
    # being overwritten by this completion.
    now = _utcnow()
    block_reason = _domain_block_reason(task, output_json)
    new_status = TaskStatus.BLOCKED if block_reason else TaskStatus.SUCCEEDED
    stmt = (
        update(Task)
        .where(Task.id == task_id, Task.status == TaskStatus.RUNNING)
        .values(
            status=new_status,
            output_id=output.id,
            input_version=effective_input_version,
            cost_usd=Task.cost_usd + cost_usd,
            error=block_reason,
            claim_token=None,
            heartbeat_at=None,
            available_at=None,
            updated_at=now,
        )
        .execution_options(synchronize_session=False)
    )
    if claim_token is not None:
        stmt = stmt.where(Task.claim_token == claim_token)
    result = db.execute(stmt)
    if result.rowcount != 1:
        db.rollback()
        raise OwnershipLostError(f"task {task_id} claim ownership was lost")
    db.expire_all()
    task = db.get(Task, task_id)
    _record_event(
        db,
        project_id=task.project_id,
        task_id=task.id,
        event_type="task_transition",
        from_state=TaskStatus.RUNNING.value,
        to_state=new_status.value,
        by=agent_id,
        reason=block_reason or "output committed",
    )
    if block_reason:
        db.add(
            Error(
                project_id=task.project_id,
                task_id=task.id,
                error_type="domain_blocked",
                message=block_reason,
                context={"stage": task.stage, "agent_id": agent_id, "output_id": output.id},
                retry_count=task.retry_count,
            )
        )
        project = db.get(Project, task.project_id)
        if project is not None:
            _refresh_project_status(db, project)
    else:
        _create_downstream_tasks(db, task)
    # Persist authoritative rights states and render QC status in the same
    # transaction as the agent output. Downstream render validation reads
    # both the report and the asset/render rows.
    stage = WorkflowStage(task.stage)
    if stage in {WorkflowStage.RIGHTS_INTAKE, WorkflowStage.FINAL_RIGHTS_REVIEW}:
        for item in output_json.get("rights_report") or []:
            if not isinstance(item, dict):
                continue
            try:
                state = RightsState(str(item.get("rights_state", "")).upper())
            except ValueError:
                continue
            asset = (
                db.query(ProjectAsset)
                .filter(
                    ProjectAsset.project_id == task.project_id,
                    ProjectAsset.file_path == item.get("asset_ref"),
                )
                .first()
            )
            if asset is not None:
                asset.rights_state = state
                if item.get("evidence_pointer"):
                    asset.evidence_pointer = item["evidence_pointer"]
    if stage == WorkflowStage.POST_RENDER_QC:
        metadata = output_json.get("render_metadata") or {}
        render = None
        if isinstance(metadata, dict) and metadata.get("render_id"):
            render = db.get(Render, metadata["render_id"])
        if render is None:
            from app.render.dispatcher import main_renders

            render = (
                main_renders(db.query(Render).filter(
                    Render.project_id == task.project_id,
                    Render.status == RenderStatus.COMPLETED,
                ))
                .order_by(Render.version.desc(), Render.id.desc())
                .first()
            )
        if render is not None and render.project_id == task.project_id:
            try:
                render.qc_status = QCStatus(str(output_json.get("qc_status", "")).upper())
            except ValueError:
                pass
    db.commit()
    db.refresh(task)
    return task


def _create_downstream_tasks(db: Session, completed: Task) -> None:
    """Create PENDING tasks for the stages that depend on `completed`'s stage.

    For stages with multiple agents (THUMBNAIL_SEO: A09 + A10), one task per
    agent is created. For parallel branches (COLOR, FUSION, AUDIO all depend
    on RESOLVE_TIMELINE), each branch gets its own task — but only after all
    of them are SUCCEEDED does the next stage (FINAL_RIGHTS_REVIEW) unblock.

    Idempotency: if a task with the same (project, stage, input_version, agent)
    already exists, it is NOT recreated. This handles the case where multiple
    upstream stages complete and both try to create the same downstream task.
    """
    completed_stage = WorkflowStage(completed.stage)

    for stage in WorkflowStage:
        if completed_stage in stage_dependencies(stage):
            base_key = _idempotency_key(completed.project_id, stage, completed.input_version or "default")
            agents = stage_agents(stage)
            if not agents:
                # Approval-gate stage: single task with no agent.
                existing = db.query(Task).filter(Task.idempotency_key == base_key).first()
                if existing is not None:
                    continue
                db.add(
                    Task(
                        id=str(uuid.uuid4()),
                        project_id=completed.project_id,
                        stage=int(stage),
                        stage_name=stage.name,
                        agent_id=None,
                        status=TaskStatus.PENDING,
                        idempotency_key=base_key,
                        input_version=completed.input_version or "default",
                    )
                )
            else:
                for agent_id in agents:
                    full_key = f"{base_key}:{agent_id}"
                    existing = db.query(Task).filter(Task.idempotency_key == full_key).first()
                    if existing is not None:
                        continue
                    db.add(
                        Task(
                            id=str(uuid.uuid4()),
                            project_id=completed.project_id,
                            stage=int(stage),
                            stage_name=stage.name,
                            agent_id=agent_id,
                            status=TaskStatus.PENDING,
                            idempotency_key=full_key,
                            input_version=completed.input_version or "default",
                        )
                    )


def fail_task(
    db: Session,
    task_id: str,
    *,
    error_type: str,
    message: str,
    context: Optional[Dict[str, Any]] = None,
    agent_id: str = "system",
    max_retries: Optional[int] = None,
    claim_token: Optional[str] = None,
    retryable: bool = True,
) -> Task:
    """Record failure for the active RUNNING claim.

    Retryable failures return to QUEUED with exponential backoff through
    ``available_at``. Non-retryable/input/domain failures require review.
    A stale worker presenting an old claim token cannot fail the
    replacement attempt, and terminal tasks cannot be requeued by failure.
    """
    task = db.get(Task, task_id)
    if task is None:
        raise ValueError(f"task {task_id} not found")
    if task.status != TaskStatus.RUNNING:
        raise ValueError(f"task {task_id} is not RUNNING (is {task.status.value})")
    if claim_token is not None and task.claim_token != claim_token:
        raise OwnershipLostError(f"task {task_id} claim ownership was lost")

    if error_type == "waiting_for_media" and task.claim_token:
        # Nothing has gone wrong: the project is simply empty so far.
        hold_task(db, task_id, claim_token=task.claim_token, reason=HOLD_NO_MEDIA)
        db.refresh(task)
        return task

    settings = get_settings()
    effective_max_retries = max_retries if max_retries is not None else settings.MAX_RETRIES
    new_retry_count = task.retry_count + 1
    if not retryable:
        new_status = TaskStatus.NEEDS_REVIEW
        available_at = None
        reason = f"non-retryable failure: {error_type}"
    elif new_retry_count < effective_max_retries:
        new_status = TaskStatus.QUEUED
        delay = _backoff_seconds(new_retry_count)
        available_at = _utcnow() + timedelta(seconds=delay) if delay else None
        reason = f"retry {new_retry_count}/{effective_max_retries} after {delay:g}s backoff"
    else:
        new_status = (
            TaskStatus.NEEDS_REVIEW if task.correction_count >= 2 else TaskStatus.FAILED
        )
        available_at = None
        reason = "retries exhausted"

    now = _utcnow()
    stmt = (
        update(Task)
        .where(Task.id == task_id, Task.status == TaskStatus.RUNNING)
        .values(
            status=new_status,
            retry_count=new_retry_count,
            error=f"{error_type}: {message}",
            claimed_by=None,
            claim_token=None,
            claimed_at=None,
            heartbeat_at=None,
            available_at=available_at,
            updated_at=now,
        )
        .execution_options(synchronize_session=False)
    )
    if claim_token is not None:
        stmt = stmt.where(Task.claim_token == claim_token)
    result = db.execute(stmt)
    if result.rowcount != 1:
        db.rollback()
        raise OwnershipLostError(f"task {task_id} claim ownership was lost")

    db.add(
        Error(
            project_id=task.project_id,
            task_id=task.id,
            error_type=error_type,
            message=message,
            context=context,
            retry_count=new_retry_count,
        )
    )
    _record_event(
        db,
        project_id=task.project_id,
        task_id=task.id,
        event_type="task_transition",
        from_state=TaskStatus.RUNNING.value,
        to_state=new_status.value,
        by=agent_id,
        reason=reason,
    )
    db.expire_all()
    task = db.get(Task, task_id)
    project = db.get(Project, task.project_id)
    if project is not None:
        _refresh_project_status(db, project)
    db.commit()
    db.refresh(task)
    return task


def block_task(
    db: Session,
    task_id: str,
    *,
    error_type: str,
    message: str,
    context: Optional[Dict[str, Any]] = None,
    agent_id: str = "system",
    claim_token: Optional[str] = None,
) -> Task:
    """Move an active claim to BLOCKED without retrying identical input."""
    return fail_task(
        db,
        task_id,
        error_type=error_type,
        message=message,
        context=context,
        agent_id=agent_id,
        claim_token=claim_token,
        retryable=False,
    )


def record_approval(
    db: Session,
    *,
    project_id: str,
    approval_type: str,
    artifact_ref: str,
    artifact_version: str,
    decision: ApprovalDecision,
    comments: Optional[str] = None,
    decided_by: Optional[int] = None,
    redo_stage: Optional[WorkflowStage] = None,
) -> Approval:
    """Record an owner decision for an exact artifact version.

    With REQUEST_CHANGES, `redo_stage` names an earlier working step to run again instead of the gate's own artifact
    step (for example the SEO step when the package's text must change). It must be a step the artifact depends on.

    Identical concurrent decisions are idempotent: the database unique
    constraint and gate-row lock ensure only one approval/downstream
    transition wins. The artifact must belong to the project and its
    recorded version must match the decision.
    """
    gate_stage_map = {
        "editing_plan": WorkflowStage.EDITING_PLAN_APPROVAL,
        "color_grade": WorkflowStage.COLOR_APPROVAL,
        "audio_mix": WorkflowStage.AUDIO_APPROVAL,
        "final_rights_review": WorkflowStage.FINAL_RIGHTS_REVIEW,
        "final_render": WorkflowStage.FINAL_RENDER_APPROVAL,
        "package": WorkflowStage.PACKAGE_APPROVAL,
        "publish": WorkflowStage.PUBLISH_APPROVAL,
        "photo_plan": WorkflowStage.PHOTO_PLAN_APPROVAL,
        "photo_edit": WorkflowStage.PHOTO_EDIT_APPROVAL,
        "photo_final": WorkflowStage.PHOTO_FINAL_APPROVAL,
    }
    gate_stage = gate_stage_map.get(approval_type)
    if gate_stage is None:
        raise ValueError(f"unknown approval_type {approval_type!r}")
    if redo_stage is not None:
        artifact_stage = _artifact_stage(gate_stage)
        if decision != ApprovalDecision.REQUEST_CHANGES:
            raise ValueError("a step to redo can only be given with a change request")
        if not stage_agents(redo_stage) or (
            redo_stage != artifact_stage and artifact_stage not in _stages_after(redo_stage)
        ):
            raise ValueError(f"{redo_stage.name} is not a step that {artifact_stage.name} is built from")
    if db.get(Project, project_id) is None:
        raise ValueError(f"project {project_id} not found")

    existing = (
        db.query(Approval)
        .filter(
            Approval.project_id == project_id,
            Approval.approval_type == approval_type,
            Approval.artifact_ref == artifact_ref,
            Approval.artifact_version == artifact_version,
            Approval.decision == decision,
        )
        .first()
    )
    if existing is not None:
        return existing

    # Validate agent-output artifacts. Publish approval historically
    # references the package-approval artifact, which is also represented
    # as an agent_outputs row in the workflow tests/service layer.
    if artifact_ref.startswith("agent_outputs:"):
        try:
            output_id = int(artifact_ref.split(":", 1)[1])
        except (IndexError, ValueError) as exc:
            raise ValueError(f"invalid artifact_ref {artifact_ref!r}") from exc
        output = db.get(AgentOutput, output_id)
        if output is None or output.project_id != project_id:
            raise ValueError("approval artifact does not belong to project")
        recorded_version = output.artifact_version or output.input_version or "default"
        if recorded_version != artifact_version:
            raise ValueError(
                f"approval artifact version mismatch: {artifact_version!r} != {recorded_version!r}"
            )
        if decision == ApprovalDecision.APPROVE:
            output_json = output.output_json or {}
            if output_json.get("qc_status") == "FAIL":
                raise DomainBlockedError("cannot approve a QC FAIL artifact")
            rights_report = output_json.get("rights_report") or []
            rights_states = {
                str(item.get("rights_state", "")).upper()
                for item in rights_report
                if isinstance(item, dict)
            }
            if approval_type == "final_rights_review" and rights_states & {"PENDING", "BLOCKED"}:
                raise DomainBlockedError("cannot approve final rights with PENDING/BLOCKED assets")

    gate_query = (
        db.query(Task)
        .filter(Task.project_id == project_id, Task.stage == int(gate_stage))
        .order_by(Task.created_at.desc(), Task.id.desc())
    )
    # PostgreSQL row lock serializes concurrent decisions. SQLite has no
    # equivalent syntax; its unique constraint still prevents duplicates.
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        gate_query = gate_query.with_for_update()
    gate_task = gate_query.first()
    if gate_task is None:
        raise ValueError(f"approval gate {gate_stage.name} does not exist for project")
    if gate_task.status == TaskStatus.APPROVED and decision == ApprovalDecision.APPROVE:
        # Another transaction may have won after the existing-row check.
        existing = (
            db.query(Approval)
            .filter(
                Approval.project_id == project_id,
                Approval.approval_type == approval_type,
                Approval.artifact_ref == artifact_ref,
                Approval.artifact_version == artifact_version,
                Approval.decision == decision,
            )
            .first()
        )
        if existing is not None:
            return existing
    if gate_task.status not in {
        TaskStatus.PENDING,
        TaskStatus.WAITING_APPROVAL,
        TaskStatus.SUCCEEDED,  # final-rights self-gate
    }:
        raise ValueError(
            f"approval gate {gate_stage.name} is {gate_task.status.value}, not awaiting a decision"
        )

    approval = Approval(
        project_id=project_id,
        approval_type=approval_type,
        artifact_ref=artifact_ref,
        artifact_version=artifact_version,
        decision=decision,
        comments=comments,
        decided_by=decided_by,
    )
    db.add(approval)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = (
            db.query(Approval)
            .filter(
                Approval.project_id == project_id,
                Approval.approval_type == approval_type,
                Approval.artifact_ref == artifact_ref,
                Approval.artifact_version == artifact_version,
                Approval.decision == decision,
            )
            .first()
        )
        if existing is not None:
            return existing
        raise

    gate_task.approval_id = approval.id
    if decision == ApprovalDecision.APPROVE:
        _transition_task(db, gate_task, TaskStatus.APPROVED, by=str(decided_by or "system"), reason=comments or "owner approved")
        _create_downstream_tasks(db, gate_task)
    elif decision == ApprovalDecision.REQUEST_CHANGES:
        _transition_task(
            db, gate_task, TaskStatus.CHANGES_REQUESTED, by=str(decided_by), reason="owner requested changes"
        )
        _reopen_stage(
            db, project_id, redo_stage or _artifact_stage(gate_stage), by=str(decided_by),
            reason=f"owner requested changes: {comments}" if comments else "owner requested changes",
            keep_task_id=gate_task.id,
        )
    elif decision == ApprovalDecision.REJECT:
        _transition_task(db, gate_task, TaskStatus.REJECTED, by=str(decided_by), reason="owner rejected")

    _record_event(
        db,
        project_id=project_id,
        task_id=gate_task.id,
        event_type="approval",
        to_state=decision.value,
        by=str(decided_by) if decided_by else "system",
        reason=comments,
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = (
            db.query(Approval)
            .filter(
                Approval.project_id == project_id,
                Approval.approval_type == approval_type,
                Approval.artifact_ref == artifact_ref,
                Approval.artifact_version == artifact_version,
                Approval.decision == decision,
            )
            .first()
        )
        if existing is not None:
            return existing
        raise
    db.refresh(approval)
    return approval


def _stages_after(stage: WorkflowStage) -> set[WorkflowStage]:
    """Every stage that depends on `stage`, directly or through other stages."""
    found: set[WorkflowStage] = set()
    frontier = {stage}
    while frontier:
        frontier = {s for s in WorkflowStage if frontier & set(stage_dependencies(s))} - found
        found |= frontier
    return found


def _next_revision(db: Session, project_id: str, version: Optional[str]) -> str:
    """A version label not used in this project yet: "v1" → "v1.rev1" → "v1.rev2"."""
    used = 0
    for (existing,) in db.query(Task.input_version).filter(Task.project_id == project_id).distinct():
        tail = (existing or "").rpartition(".rev")[2]
        used = max(used, int(tail)) if ".rev" in (existing or "") and tail.isdigit() else used
    return f"{(version or 'default').split('.rev')[0]}.rev{used + 1}"


def _reopen_stage(
    db: Session, project_id: str, stage: WorkflowStage, *, by: str, reason: str, keep_task_id: Optional[str] = None
) -> None:
    """Run `stage` again as a new version and discard everything built on the old one.

    Old tasks and outputs are kept and marked SUPERSEDED; nothing is deleted.
    """
    after = _stages_after(stage)
    tasks = (
        db.query(Task)
        .filter(Task.project_id == project_id, Task.stage.in_([int(s) for s in after | {stage}]))
        .order_by(Task.created_at.desc(), Task.id.desc())
        .all()
    )
    running = [t for t in tasks if t.status == TaskStatus.RUNNING]
    if running:
        raise ValueError(f"{running[0].stage_name} is still running; wait for it to finish first")
    locked = [t for t in tasks if t.status != TaskStatus.SUPERSEDED and lock_is_active(t)]
    if locked:
        raise ValueError(f"{locked[0].stage_name} is being worked on by hand; release its lock first")
    current = next((t for t in tasks if t.stage == int(stage)), None)
    corrections = (current.correction_count if current else 0) + 1
    version = _next_revision(db, project_id, (current or tasks[0]).input_version)
    for task in tasks:
        if task.id != keep_task_id and task.status != TaskStatus.SUPERSEDED:
            _transition_task(db, task, TaskStatus.SUPERSEDED, by=by, reason=reason)
    for agent_id in stage_agents(stage):
        db.add(
            Task(
                id=str(uuid.uuid4()),
                project_id=project_id,
                stage=int(stage),
                stage_name=stage.name,
                agent_id=agent_id,
                status=TaskStatus.PENDING,
                idempotency_key=_idempotency_key(project_id, stage, version) + f":{agent_id}",
                input_version=version,
                correction_count=corrections,
                mode_override=current.mode_override if current else None,
                # Asking for the work to be redone is also the permission to start it.
                owner_started=True,
            )
        )


def restart_from_stage(db: Session, project_id: str, stage: WorkflowStage, *, by: str, reason: str) -> None:
    """Owner action: redo `stage` and everything after it as a new version."""
    project = db.get(Project, project_id)
    if project is None:
        raise ValueError(f"project {project_id} not found")
    if not stage_agents(stage):
        raise ValueError(f"{stage.name} is an owner decision, not work that can be redone")
    if db.query(Task.id).filter(Task.project_id == project_id, Task.stage == int(stage)).first() is None:
        raise ValueError(f"stage {stage.name} has not run yet")
    _reopen_stage(db, project_id, stage, by=by, reason=reason)
    _record_event(db, project_id=project_id, task_id=None, event_type="restart_from_stage", to_state=stage.name, by=by, reason=reason)
    db.commit()
    advance(db, project_id)


def retry_task(db: Session, task_id: str, *, by: str, reason: str = "owner retry") -> Task:
    """Owner action: run a stopped task again with the same input version.

    Use this after fixing the cause (a licence, a missing file, a setting). To
    change an earlier result, use `restart_from_stage`.
    """
    task = db.get(Task, task_id)
    if task is None:
        raise LookupError(f"task {task_id} not found")
    if task.status not in RETRYABLE_STATES:
        raise ValueError(f"{task.stage_name} is {task.status.value}; only a stopped task can be retried")
    newer = (
        db.query(Task.id)
        .filter(Task.project_id == task.project_id, Task.stage == task.stage, Task.agent_id == task.agent_id,
                Task.created_at > task.created_at)
        .first()
    )
    if newer is not None:
        raise ValueError(f"a newer version of {task.stage_name} exists; retry that one")
    _transition_task(db, task, TaskStatus.PENDING, by=by, reason=reason)
    task.retry_count = 0
    task.recovery_count = 0
    task.error = None
    task.hold_reason = None
    task.available_at = None
    task.owner_started = True
    db.commit()
    advance(db, task.project_id)
    db.refresh(task)
    return task


def start_held_task(db: Session, task_id: str, *, by: str) -> Task:
    """Owner action: start a task that MANUAL mode is holding."""
    task = db.get(Task, task_id)
    if task is None:
        raise LookupError(f"task {task_id} not found")
    if task.status != TaskStatus.PENDING or task.hold_reason != HOLD_OWNER_START:
        raise ValueError(f"{task.stage_name} is not waiting to be started")
    task.owner_started = True
    _record_event(db, project_id=task.project_id, task_id=task.id, event_type="task_started_by_owner", by=by)
    db.commit()
    advance(db, task.project_id)
    db.refresh(task)
    return task


def set_task_mode(db: Session, task_id: str, mode: Optional[str], *, by: str) -> Task:
    """Owner action: give one task its own operating mode, or None to follow the project."""
    task = db.get(Task, task_id)
    if task is None:
        raise LookupError(f"task {task_id} not found")
    _record_event(db, project_id=task.project_id, task_id=task.id, event_type="task_mode", from_state=task.mode_override, to_state=mode, by=by)
    task.mode_override = mode
    db.commit()
    advance(db, task.project_id)
    db.refresh(task)
    return task


def set_project_mode(db: Session, project_id: str, mode: str, *, by: str) -> Project:
    """Owner action: change how a project runs. Applies to everything not running yet."""
    project = db.get(Project, project_id)
    if project is None:
        raise LookupError(f"project {project_id} not found")
    _record_event(db, project_id=project_id, task_id=None, event_type="project_mode", from_state=project.operating_mode, to_state=mode, by=by)
    project.operating_mode = mode
    db.commit()
    advance(db, project_id)
    db.refresh(project)
    return project


def pause_project(db: Session, project_id: str, *, by: str, reason: str = "") -> Project:
    """Owner action: nothing new starts. A step that is already running finishes."""
    project = db.get(Project, project_id)
    if project is None:
        raise LookupError(f"project {project_id} not found")
    if project.paused_at is None:
        project.paused_at = _utcnow()
        _record_event(db, project_id=project_id, task_id=None, event_type="project_paused", by=by, reason=reason or None)
        db.commit()
    advance(db, project_id)
    db.refresh(project)
    return project


def resume_project(db: Session, project_id: str, *, by: str) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise LookupError(f"project {project_id} not found")
    if project.paused_at is not None:
        project.paused_at = None
        _record_event(db, project_id=project_id, task_id=None, event_type="project_resumed", by=by)
        db.commit()
    advance(db, project_id)
    db.refresh(project)
    return project


def stop_task(db: Session, task_id: str, *, by: str, reason: str) -> Task:
    """Owner action: cancel a step that has not finished. "Try again" runs it later.

    A running agent cannot be interrupted, so its claim is withdrawn: whatever
    it returns afterwards is refused, and nothing downstream starts.
    """
    task = db.get(Task, task_id)
    if task is None:
        raise LookupError(f"task {task_id} not found")
    if task.status not in STOPPABLE_STATES:
        raise ValueError(f"{task.stage_name} is {task.status.value}; only a step that has not finished can be stopped")
    previous = task.status
    result = db.execute(
        update(Task)
        .where(Task.id == task_id, Task.status == previous)
        .values(
            status=TaskStatus.CANCELLED, error=f"stopped by the owner: {reason}", claimed_by=None, claim_token=None,
            claimed_at=None, heartbeat_at=None, hold_reason=None, updated_at=_utcnow(),
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        db.rollback()
        raise ValueError(f"{task.stage_name} changed while stopping it; look again")
    _record_event(
        db, project_id=task.project_id, task_id=task_id, event_type="task_transition",
        from_state=previous.value, to_state=TaskStatus.CANCELLED.value, by=by, reason=f"stopped by the owner: {reason}",
    )
    db.commit()
    db.refresh(task)
    project = db.get(Project, task.project_id)
    _refresh_project_status(db, project)
    db.commit()
    return task


def assign_task(db: Session, task_id: str, user_id: Optional[int], *, by: str) -> Task:
    """Owner action: name the person responsible for a step, or None."""
    task = db.get(Task, task_id)
    if task is None:
        raise LookupError(f"task {task_id} not found")
    if user_id is not None:
        user = db.get(User, user_id)
        if user is None or not user.is_active or user.role not in (UserRole.OWNER, UserRole.EDITOR):
            raise ValueError("a step can be assigned to an active owner or editor only")
    _record_event(
        db, project_id=task.project_id, task_id=task_id, event_type="task_assigned",
        from_state=str(task.assigned_to) if task.assigned_to else None, to_state=str(user_id) if user_id else None, by=by,
    )
    task.assigned_to = user_id
    db.commit()
    db.refresh(task)
    return task


def hold_task(db: Session, task_id: str, *, claim_token: str, reason: str) -> bool:
    """Give a claimed task back to PENDING because it cannot run yet. Not a failure."""
    task = db.get(Task, task_id)
    result = db.execute(
        update(Task)
        .where(Task.id == task_id, Task.status == TaskStatus.RUNNING, Task.claim_token == claim_token)
        .values(
            status=TaskStatus.PENDING, hold_reason=reason, claimed_by=None, claim_token=None,
            claimed_at=None, heartbeat_at=None, updated_at=_utcnow(),
        )
        .execution_options(synchronize_session=False)
    )
    if task is None or result.rowcount != 1:
        db.rollback()
        return False
    _record_event(
        db, project_id=task.project_id, task_id=task_id, event_type="task_transition",
        from_state=TaskStatus.RUNNING.value, to_state=TaskStatus.PENDING.value, reason=reason,
    )
    db.commit()
    return True


def _refresh_project_status(db: Session, project: Project) -> None:
    """Compute project rollup from the latest task for each stage.

    Historical failed/superseded attempts do not permanently fail a project
    after a correction succeeds. Approved gates count as complete.
    """
    tasks = (
        db.query(Task)
        .filter(Task.project_id == project.id)
        .order_by(Task.stage.asc(), Task.created_at.asc(), Task.id.asc())
        .all()
    )
    if not tasks:
        return
    latest_by_stage: Dict[int, Task] = {}
    for task in tasks:
        latest_by_stage[task.stage] = task
    # A superseded stage has not been redone yet, so it says nothing about the project.
    latest_by_stage = {s: t for s, t in latest_by_stage.items() if t.status != TaskStatus.SUPERSEDED}
    latest = list(latest_by_stage.values())
    statuses = {t.status for t in latest}
    final_delivery = latest_by_stage.get(int(final_stage(project.type)))
    if final_delivery is not None and final_delivery.status in {
        TaskStatus.SUCCEEDED,
        TaskStatus.APPROVED,
    }:
        project.status = ProjectStatus.COMPLETED
    elif TaskStatus.FAILED in statuses or TaskStatus.REJECTED in statuses:
        project.status = ProjectStatus.FAILED
    elif TaskStatus.NEEDS_REVIEW in statuses or TaskStatus.BLOCKED in statuses:
        project.status = ProjectStatus.NEEDS_REVIEW
    elif latest and all(
        t.status in {TaskStatus.SUCCEEDED, TaskStatus.APPROVED} for t in latest
    ) and len(latest_by_stage) == len(pipeline_stages(project.type)):
        project.status = ProjectStatus.COMPLETED
    elif any(t.status == TaskStatus.WAITING_APPROVAL for t in latest) and TaskStatus.RUNNING not in statuses:
        project.status = ProjectStatus.READY_FOR_APPROVAL
    elif statuses & {TaskStatus.RUNNING, TaskStatus.QUEUED}:
        active = [t for t in latest if t.status == TaskStatus.RUNNING] or [t for t in latest if t.status == TaskStatus.QUEUED]
        stage = WorkflowStage(max(active, key=lambda t: t.stage).stage)
        stage_to_proj = {
            WorkflowStage.MEDIA_SCAN: ProjectStatus.MEDIA_RECEIVED,
            WorkflowStage.FOOTAGE_ANALYSIS: ProjectStatus.ANALYZING,
            WorkflowStage.EDITING_PLAN: ProjectStatus.PLANNING,
            WorkflowStage.RESOLVE_TIMELINE: ProjectStatus.EDITING,
            WorkflowStage.COLOR: ProjectStatus.COLOR,
            WorkflowStage.FUSION: ProjectStatus.FUSION,
            WorkflowStage.AUDIO: ProjectStatus.AUDIO,
            WorkflowStage.FINAL_RIGHTS_REVIEW: ProjectStatus.RIGHTS_REVIEW,
            WorkflowStage.PRE_RENDER_QC: ProjectStatus.QC,
            WorkflowStage.POST_RENDER_QC: ProjectStatus.QC,
            WorkflowStage.RENDER: ProjectStatus.EXPORTING,
            WorkflowStage.PUBLISHING_OR_MANUAL: ProjectStatus.PUBLISHED,
            WorkflowStage.PHOTO_INTAKE: ProjectStatus.ANALYZING,
            WorkflowStage.PHOTO_COLOR: ProjectStatus.COLOR,
            WorkflowStage.PHOTO_RETOUCH: ProjectStatus.EDITING,
            WorkflowStage.PHOTO_COMPOSITE: ProjectStatus.EDITING,
            WorkflowStage.PHOTO_DESIGN: ProjectStatus.EDITING,
            WorkflowStage.PHOTO_EXPORT: ProjectStatus.EXPORTING,
            WorkflowStage.PHOTO_QC: ProjectStatus.QC,
        }
        # A recovered project must not keep showing the failure it recovered from.
        stopped = project.status in {ProjectStatus.FAILED, ProjectStatus.NEEDS_REVIEW}
        project.status = stage_to_proj.get(stage, ProjectStatus.CREATED if stopped else project.status)
    elif project.status in {ProjectStatus.FAILED, ProjectStatus.NEEDS_REVIEW}:
        project.status = ProjectStatus.CREATED


# ─── manual-work lock ─────────────────────────────────────────────────────

# A step can be locked before it runs, or after it stopped. Not while an agent
# is running it (stop it first), and not once its result is done or replaced.
LOCKABLE_STATES = frozenset({TaskStatus.PENDING, TaskStatus.QUEUED}) | RETRYABLE_STATES


def _as_utc(value: Optional[datetime]) -> Optional[datetime]:
    """SQLite returns naive datetimes; they are stored as UTC."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def lock_is_active(task: Task, now: Optional[datetime] = None) -> bool:
    expires = _as_utc(task.lock_expires_at)
    return task.locked_by is not None and expires is not None and expires > (now or _utcnow())


def lock_info(db: Session, task: Task) -> Optional[Dict[str, Any]]:
    """Who is working on this step by hand, until when. None when it is not locked (or the lock expired)."""
    if not lock_is_active(task):
        return None
    holder = db.get(User, task.locked_by)
    return {
        "user_id": task.locked_by,
        "name": (holder.display_name or holder.email) if holder else None,
        "since": _as_utc(task.locked_at).isoformat() if task.locked_at else None,
        "expires_at": _as_utc(task.lock_expires_at).isoformat(),
        "note": task.lock_note,
    }


def lock_task(db: Session, task_id: str, *, user_id: int, note: str = "", hours: Optional[float] = None) -> Task:
    """Mark a step as being worked on by hand. Locking it again renews the lock.

    Permission (owner, or the editor the step is assigned to) is checked by the caller.
    """
    task = db.get(Task, task_id)
    if task is None:
        raise LookupError(f"task {task_id} not found")
    if not stage_agents(WorkflowStage(task.stage)):
        raise ValueError(f"{task.stage_name} is an owner decision, not work that can be done by hand")
    if task.status == TaskStatus.RUNNING:
        raise ValueError(f"{task.stage_name} is running; stop it before working on it by hand")
    if task.status not in LOCKABLE_STATES:
        raise ValueError(f"{task.stage_name} is {task.status.value}; only a step that has not finished can be locked")
    if lock_is_active(task) and task.locked_by != user_id:
        raise PermissionError(f"{task.stage_name} is already locked by someone else")
    now = _utcnow()
    renewing = lock_is_active(task, now)
    task.locked_by = user_id
    task.locked_at = task.locked_at if renewing else now
    task.lock_expires_at = now + timedelta(hours=hours or get_settings().MANUAL_LOCK_HOURS)
    task.lock_note = (note or "").strip()[:500] or None
    _record_event(
        db, project_id=task.project_id, task_id=task.id, event_type="task_lock_renewed" if renewing else "task_locked",
        by=str(user_id), reason=task.lock_note,
    )
    db.commit()
    advance(db, task.project_id)  # a QUEUED step goes back to waiting
    db.refresh(task)
    return task


def unlock_task(db: Session, task_id: str, *, user_id: int, is_owner: bool) -> Task:
    """Release a lock. Only its holder or the owner may; an expired lock may be cleared by anyone allowed to lock."""
    task = db.get(Task, task_id)
    if task is None:
        raise LookupError(f"task {task_id} not found")
    if task.locked_by is None:
        return task
    if lock_is_active(task) and task.locked_by != user_id and not is_owner:
        raise PermissionError("only the person holding the lock, or the owner, can release it")
    _record_event(
        db, project_id=task.project_id, task_id=task.id, event_type="task_unlocked", by=str(user_id),
        from_state=str(task.locked_by),
    )
    task.locked_by = task.locked_at = task.lock_expires_at = task.lock_note = None
    db.commit()
    advance(db, task.project_id)
    db.refresh(task)
    return task
