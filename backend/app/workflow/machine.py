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
)
from app.workflow.states import BLOCKING_STATES, TERMINAL_STATES, ProjectStatus, TaskStatus
from app.workflow.stages import (
    APPROVAL_GATES,
    WorkflowStage,
    stage_dependencies,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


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
    )
    db.add(project)
    db.flush()  # populate project.id is the UUID; relationships need the row to exist

    # Create the first task: Project Intake (stage 1).
    stage = WorkflowStage.PROJECT_INTAKE
    task = Task(
        id=str(uuid.uuid4()),
        project_id=project_id,
        stage=int(stage),
        stage_name=stage.name,
        agent_id="A01",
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


def _approval_gate_satisfied(db: Session, task: Task) -> tuple[bool, str]:
    """Return (satisfied, reason).

    A gate stage (06, 11, 15, 18, 19) requires the owner to have APPROVED
    the exact artifact version produced by the upstream stage. If no
    approval exists yet, the gate is WAITING_APPROVAL.
    """
    stage = WorkflowStage(task.stage)
    if stage not in APPROVAL_GATES:
        return True, "no gate"
    gated_stage = APPROVAL_GATES[stage]
    # Publish approval gates the package-approval gate; the underlying
    # artifact is still the social publishing package output. Resolve one
    # level so the exact package artifact/version is checked.
    artifact_stage = gated_stage
    if gated_stage in APPROVAL_GATES and APPROVAL_GATES[gated_stage] != gated_stage:
        artifact_stage = APPROVAL_GATES[gated_stage]
    artifact_task = (
        db.query(Task)
        .filter(
            Task.project_id == task.project_id,
            Task.stage == int(artifact_stage),
            Task.status.in_([TaskStatus.SUCCEEDED, TaskStatus.APPROVED]),
        )
        .order_by(Task.created_at.desc(), Task.id.desc())
        .first()
    )
    if artifact_task is None or artifact_task.output_id is None:
        return False, f"no approved artifact for stage {artifact_stage.name}"
    output = db.get(AgentOutput, artifact_task.output_id)
    artifact_version = (
        (output.artifact_version or output.input_version)
        if output is not None
        else artifact_task.input_version
    ) or "default"
    approval_type_by_gate = {
        WorkflowStage.EDITING_PLAN_APPROVAL: "editing_plan",
        WorkflowStage.COLOR_APPROVAL: "color_grade",
        WorkflowStage.AUDIO_APPROVAL: "audio_mix",
        WorkflowStage.FINAL_RIGHTS_REVIEW: "final_rights_review",
        WorkflowStage.FINAL_RENDER_APPROVAL: "final_render",
        WorkflowStage.PACKAGE_APPROVAL: "package",
        WorkflowStage.PUBLISH_APPROVAL: "publish",
    }
    approval = (
        db.query(Approval)
        .filter(
            Approval.project_id == task.project_id,
            Approval.approval_type == approval_type_by_gate[stage],
            Approval.artifact_ref == f"agent_outputs:{artifact_task.output_id}",
            Approval.artifact_version == artifact_version,
            Approval.decision == ApprovalDecision.APPROVE,
        )
        .order_by(Approval.decided_at.desc())
        .first()
    )
    if approval is None:
        return False, "awaiting owner approval"
    return True, "approved"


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
            Task.status.in_([TaskStatus.PENDING, TaskStatus.WAITING_APPROVAL]),
        )
        .order_by(Task.stage.asc(), Task.created_at.asc(), Task.id.asc())
        .all()
    )

    for task in pending_tasks:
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
            waiting.append(task.id)
            continue
        # Dependencies and gates satisfied → enqueue.
        _transition_task(db, task, TaskStatus.QUEUED, reason="dependencies satisfied")
        advanced += 1

    # Update project status as a rollup of task states.
    _refresh_project_status(db, project)
    db.commit()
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
    if old in TERMINAL_STATES and new_status not in {TaskStatus.PENDING, TaskStatus.QUEUED, TaskStatus.APPROVED}:
        # Terminal states cannot transition except via explicit re-open (PENDING/QUEUED)
        # or approval (APPROVED for self-gates).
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
            render = (
                db.query(Render)
                .filter(
                    Render.project_id == task.project_id,
                    Render.status == RenderStatus.COMPLETED,
                )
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
    from app.workflow.stages import stage_agents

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
) -> Approval:
    """Record an owner decision for an exact artifact version.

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
    }
    gate_stage = gate_stage_map.get(approval_type)
    if gate_stage is None:
        raise ValueError(f"unknown approval_type {approval_type!r}")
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
        _transition_task(db, gate_task, TaskStatus.APPROVED, by=str(decided_by), reason="owner approved")
        _create_downstream_tasks(db, gate_task)
    elif decision == ApprovalDecision.REQUEST_CHANGES:
        _transition_task(
            db, gate_task, TaskStatus.CHANGES_REQUESTED, by=str(decided_by), reason="owner requested changes"
        )
        _supersede_upstream(db, gate_task, gate_stage)
    elif decision == ApprovalDecision.REJECT:
        _transition_task(db, gate_task, TaskStatus.REJECTED, by=str(decided_by), reason="owner rejected")

    _record_event(
        db,
        project_id=project_id,
        task_id=gate_task.id,
        event_type="approval",
        to_state=decision.value,
        by=str(decided_by) if decided_by else "owner",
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


def _supersede_upstream(db: Session, gate_task: Task, gate_stage: WorkflowStage) -> None:
    """On REQUEST_CHANGES, mark the upstream artifact's downstream tasks SUPERSEDED.

    The upstream agent task is re-created in PENDING with a new input_version,
    so it will re-run and produce a new artifact version. Tasks that depended
    on the old version are marked SUPERSEDED.
    """
    gated_stage = APPROVAL_GATES.get(gate_stage)
    if gated_stage is None:
        return
    upstream = (
        db.query(Task)
        .filter(
            Task.project_id == gate_task.project_id,
            Task.stage == int(gated_stage),
            Task.status == TaskStatus.SUCCEEDED,
        )
        .order_by(Task.created_at.desc())
        .first()
    )
    if upstream is None:
        return
    upstream.correction_count += 1
    # Re-open the upstream agent task to produce a new version.
    new_version = f"{upstream.input_version or 'default'}.rev{upstream.correction_count}"
    # Mark the old downstream tasks SUPERSEDED (they referenced the old version).
    downstreams = (
        db.query(Task)
        .filter(
            Task.project_id == gate_task.project_id,
            Task.input_version == upstream.input_version,
            Task.id != upstream.id,
            Task.id != gate_task.id,  # don't supersede the gate task itself
            Task.status.in_([TaskStatus.PENDING, TaskStatus.QUEUED, TaskStatus.WAITING_APPROVAL]),
        )
        .all()
    )
    for ds in downstreams:
        _transition_task(db, ds, TaskStatus.SUPERSEDED, reason="upstream artifact changed")
    # Re-create the upstream agent task in PENDING with the new input version.
    from app.workflow.stages import stage_agents

    agents = stage_agents(gated_stage)
    for agent_id in agents:
        key = _idempotency_key(gate_task.project_id, gated_stage, new_version) + f":{agent_id}"
        existing = db.query(Task).filter(Task.idempotency_key == key).first()
        if existing is not None:
            continue
        db.add(
            Task(
                id=str(uuid.uuid4()),
                project_id=gate_task.project_id,
                stage=int(gated_stage),
                stage_name=gated_stage.name,
                agent_id=agent_id,
                status=TaskStatus.PENDING,
                idempotency_key=key,
                input_version=new_version,
                correction_count=upstream.correction_count,
            )
        )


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
    latest = list(latest_by_stage.values())
    statuses = {t.status for t in latest}
    final_delivery = latest_by_stage.get(int(WorkflowStage.FINAL_DELIVERY))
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
    ) and len(latest_by_stage) == len(WorkflowStage):
        project.status = ProjectStatus.COMPLETED
    elif any(t.status == TaskStatus.RUNNING for t in latest):
        running = max((t for t in latest if t.status == TaskStatus.RUNNING), key=lambda t: t.stage)
        stage = WorkflowStage(running.stage)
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
        }
        project.status = stage_to_proj.get(stage, project.status)
    elif any(t.status == TaskStatus.WAITING_APPROVAL for t in latest):
        project.status = ProjectStatus.READY_FOR_APPROVAL
